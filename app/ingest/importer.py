"""Validate and import prompts/responses/citations.

Policy
- Idempotent: dataset_id is the SHA-256 of the canonical record contents, so importing
  identical data again returns the existing dataset and writes nothing.
- Partial failure: a bad record is reported in import_errors (with file, line, reason)
  and skipped; valid records still load. If NOTHING valid remains, the import is
  rejected and nothing is stored.
- Referential integrity is checked in code first, so the user gets a readable reason
  rather than a database error: responses need a known prompt, citations a known response.
- Bounded: per-line size, record count and stored-error count are capped.
- Sources are untrusted data: nothing in a record is interpreted, only validated and stored.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from pydantic import BaseModel, ValidationError

from app.db.connection import transaction

from .models import CitationIn, PromptIn, ResponseIn

MAX_LINE_CHARS = 200_000
MAX_RECORDS_PER_FILE = 20_000
MAX_STORED_ERRORS = 500
MAX_EXCERPT_CHARS = 300

FILES = ("prompts", "responses", "citations")


class ImportRejected(Exception):
    """No valid records, or input too large. Nothing was stored."""

    def __init__(self, message: str, errors: list[dict] | None = None):
        super().__init__(message)
        self.errors = errors or []


@dataclass
class ParsedDataset:
    prompts: list[tuple[PromptIn, str]] = field(default_factory=list)       # (model, raw_json)
    responses: list[tuple[ResponseIn, str]] = field(default_factory=list)
    citations: list[tuple[CitationIn, str]] = field(default_factory=list)
    errors: list[dict] = field(default_factory=list)
    error_total: int = 0
    content_hash: str = ""


@dataclass
class ImportResult:
    dataset_id: str
    created: bool
    prompt_count: int
    response_count: int
    citation_count: int
    error_count: int
    errors: list[dict]

    def as_dict(self) -> dict:
        return self.__dict__.copy()


# ---------------------------------------------------------------------------
# parsing + validation (pure: no database)
# ---------------------------------------------------------------------------

def _excerpt(text: str) -> str:
    return text if len(text) <= MAX_EXCERPT_CHARS else text[:MAX_EXCERPT_CHARS] + "...[truncated]"


def _canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _add_error(p: ParsedDataset, file_name: str, line_no: int | None, reason: str, raw: str) -> None:
    p.error_total += 1
    if len(p.errors) < MAX_STORED_ERRORS:
        p.errors.append({"file": file_name, "line": line_no, "reason": reason, "excerpt": _excerpt(raw)})


def _validate(model: type[BaseModel], obj: Any) -> tuple[BaseModel | None, str | None]:
    if not isinstance(obj, dict):
        return None, "record is not a JSON object"
    try:
        return model.model_validate(obj), None
    except ValidationError as exc:
        first = exc.errors()[0]
        loc = ".".join(str(x) for x in first["loc"]) or "record"
        return None, f"{loc}: {first['msg']}"


def parse_records(raw: dict[str, list[tuple[int, str] | Any]]) -> ParsedDataset:
    """raw maps file name -> list of (line_no, text) for jsonl sources, or of objects for inline.

    Returns validated records plus every rejection reason. Never raises on bad data.
    """
    p = ParsedDataset()
    hasher = hashlib.sha256()
    models: dict[str, type[BaseModel]] = {"prompts": PromptIn, "responses": ResponseIn, "citations": CitationIn}
    id_field = {"prompts": "prompt_id", "responses": "response_id", "citations": "citation_id"}
    accepted: dict[str, list[tuple[BaseModel, str]]] = {k: [] for k in FILES}
    seen: dict[str, set[str]] = {k: set() for k in FILES}

    for name in FILES:
        items = raw.get(name, [])
        if len(items) > MAX_RECORDS_PER_FILE:
            raise ImportRejected(f"{name}: more than {MAX_RECORDS_PER_FILE} records")
        for idx, item in enumerate(items, start=1):
            line_no, payload = item if isinstance(item, tuple) else (idx, item)
            if isinstance(payload, str):
                text = payload.strip()
                if not text:
                    continue
                if len(text) > MAX_LINE_CHARS:
                    _add_error(p, name, line_no, f"line exceeds {MAX_LINE_CHARS} characters", text)
                    hasher.update(f"{name}:oversize:{hashlib.sha256(text.encode()).hexdigest()}\n".encode())
                    continue
                try:
                    obj = json.loads(text)
                except json.JSONDecodeError as exc:
                    _add_error(p, name, line_no, f"invalid JSON: {exc.msg}", text)
                    hasher.update(f"{name}:invalid:{text}\n".encode())
                    continue
            else:
                obj = payload
            canon = _canonical(obj)
            hasher.update(f"{name}:{canon}\n".encode())

            model, err = _validate(models[name], obj)
            if err:
                _add_error(p, name, line_no, err, canon)
                continue
            rid = getattr(model, id_field[name])
            if rid in seen[name]:
                _add_error(p, name, line_no, f"duplicate {id_field[name]}: {rid}", canon)
                continue
            seen[name].add(rid)
            accepted[name].append((model, canon))

    # referential + run consistency checks (readable reasons instead of FK errors)
    prompt_ids = {m.prompt_id for m, _ in accepted["prompts"]}
    run_ids = [m.run_id for m, _ in accepted["prompts"]]
    run_id = max(set(run_ids), key=run_ids.count) if run_ids else None

    for m, raw_json in accepted["prompts"]:
        if m.run_id != run_id:
            _add_error(p, "prompts", None, f"run_id {m.run_id} differs from dataset run_id {run_id}", raw_json)
        else:
            p.prompts.append((m, raw_json))
    valid_prompts = {m.prompt_id for m, _ in p.prompts}

    for m, raw_json in accepted["responses"]:
        if m.prompt_id not in valid_prompts:
            _add_error(p, "responses", None, f"unknown prompt_id: {m.prompt_id}", raw_json)
        elif m.run_id != run_id:
            _add_error(p, "responses", None, f"run_id {m.run_id} differs from dataset run_id {run_id}", raw_json)
        else:
            p.responses.append((m, raw_json))
    valid_responses = {m.response_id: m for m, _ in p.responses}

    for m, raw_json in accepted["citations"]:
        parent = valid_responses.get(m.response_id)
        if parent is None:
            _add_error(p, "citations", None, f"unknown response_id: {m.response_id}", raw_json)
        elif parent.prompt_id != m.prompt_id or parent.engine != m.engine:
            _add_error(p, "citations", None, "prompt_id/engine do not match the cited response", raw_json)
        else:
            p.citations.append((m, raw_json))

    p.content_hash = hasher.hexdigest()
    return p


def read_pack_dir(pack_dir: str | Path) -> dict[str, list[tuple[int, str]]]:
    """Read the three jsonl files from a pack directory (read-only)."""
    base = Path(pack_dir) / "data"
    out: dict[str, list[tuple[int, str]]] = {}
    for name in FILES:
        path = base / f"{name}.jsonl"
        if not path.is_file():
            raise ImportRejected(f"missing file: {path.name}")
        text = path.read_text(encoding="utf-8")
        out[name] = [(i, line) for i, line in enumerate(text.splitlines(), start=1)]
    return out


# ---------------------------------------------------------------------------
# persistence
# ---------------------------------------------------------------------------

def _existing(conn, dataset_id: str) -> ImportResult | None:
    row = conn.execute("SELECT * FROM datasets WHERE dataset_id = ?", (dataset_id,)).fetchone()
    if row is None:
        return None
    errors = [
        {"file": r["file_name"], "line": r["line_no"], "reason": r["reason"], "excerpt": r["raw_excerpt"]}
        for r in conn.execute(
            "SELECT file_name, line_no, reason, raw_excerpt FROM import_errors WHERE dataset_id = ? ORDER BY error_id",
            (dataset_id,),
        )
    ]
    return ImportResult(dataset_id, False, row["prompt_count"], row["response_count"],
                        row["citation_count"], row["error_count"], errors)


def import_dataset(conn, parsed: ParsedDataset, actor: str, brand: str = "Kasparro",
                   now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> ImportResult:
    """Persist a parsed dataset atomically. Re-importing identical content is a no-op."""
    if not parsed.prompts and not parsed.responses:
        raise ImportRejected("no valid records to import", parsed.errors)

    dataset_id = parsed.content_hash
    found = _existing(conn, dataset_id)  # fast path, re-checked inside the transaction
    if found:
        return found

    run_id = parsed.prompts[0][0].run_id if parsed.prompts else parsed.responses[0][0].run_id
    with transaction(conn):  # BEGIN IMMEDIATE serialises concurrent importers
        found = _existing(conn, dataset_id)
        if found:
            return found
        conn.execute(
            "INSERT INTO datasets VALUES (?,?,?,?,?,?,?,?,?)",
            (dataset_id, run_id, brand, len(parsed.prompts), len(parsed.responses),
             len(parsed.citations), parsed.error_total, actor, now().isoformat()),
        )
        conn.executemany(
            "INSERT INTO prompts VALUES (?,?,?,?,?)",
            [(dataset_id, m.prompt_id, m.run_id, m.text, raw) for m, raw in parsed.prompts],
        )
        conn.executemany(
            "INSERT INTO responses (dataset_id,response_id,prompt_id,run_id,engine,engine_name,model_version,"
            "answer_text,answer_markdown,capture_status,provider_timestamp,archive_stored_at,settings_json,"
            "capture_route,provider_api_version,provider_task_id,raw_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(dataset_id, m.response_id, m.prompt_id, m.run_id, m.engine, m.engine_name, m.model_version,
              m.answer_text, m.answer_markdown, m.capture_status, m.provider_timestamp, m.archive_stored_at,
              _canonical(m.settings), m.capture_route, m.provider_api_version, m.provider_task_id, raw)
             for m, raw in parsed.responses],
        )
        conn.executemany(
            "INSERT INTO citations (dataset_id,citation_id,response_id,prompt_id,engine,position,citation_type,"
            "url,domain,title,source_name,publication_date,raw_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(dataset_id, m.citation_id, m.response_id, m.prompt_id, m.engine, m.order, m.citation_type,
              m.url, m.domain, m.title, m.source_name, m.publication_date, raw)
             for m, raw in parsed.citations],
        )
        conn.executemany(
            "INSERT INTO import_errors (dataset_id,file_name,line_no,reason,raw_excerpt) VALUES (?,?,?,?,?)",
            [(dataset_id, e["file"], e["line"], e["reason"], e["excerpt"]) for e in parsed.errors],
        )
    return ImportResult(dataset_id, True, len(parsed.prompts), len(parsed.responses),
                        len(parsed.citations), parsed.error_total, parsed.errors)
