-- 001_core: raw inputs, analysis jobs/results, model-call trace.
-- Review/report tables arrive in 002 (Phase 2).
-- Timestamps are ISO-8601 UTC strings. JSON columns hold JSON text.

-- ---------------------------------------------------------------------------
-- Raw inputs. Original IDs are preserved unchanged. raw_json keeps the source
-- record verbatim (including fields we do not model), so nothing is lost.
-- ---------------------------------------------------------------------------

-- dataset_id = sha256 of the canonical input contents: importing identical
-- files twice resolves to the same dataset (idempotent import).
CREATE TABLE datasets (
    dataset_id      TEXT PRIMARY KEY,
    run_id          TEXT NOT NULL,
    brand           TEXT,
    prompt_count    INTEGER NOT NULL CHECK (prompt_count >= 0),
    response_count  INTEGER NOT NULL CHECK (response_count >= 0),
    citation_count  INTEGER NOT NULL CHECK (citation_count >= 0),
    error_count     INTEGER NOT NULL CHECK (error_count >= 0),
    imported_by     TEXT NOT NULL,
    imported_at     TEXT NOT NULL
);

CREATE TABLE prompts (
    dataset_id  TEXT NOT NULL REFERENCES datasets(dataset_id) ON DELETE CASCADE,
    prompt_id   TEXT NOT NULL,
    run_id      TEXT NOT NULL,
    text        TEXT NOT NULL CHECK (length(text) > 0),
    raw_json    TEXT NOT NULL,
    PRIMARY KEY (dataset_id, prompt_id)
);

CREATE TABLE responses (
    dataset_id           TEXT NOT NULL,
    response_id          TEXT NOT NULL,
    prompt_id            TEXT NOT NULL,
    run_id               TEXT NOT NULL,
    engine               TEXT NOT NULL CHECK (engine IN ('aimode', 'chatgpt', 'gemini')),
    engine_name          TEXT,
    model_version        TEXT,            -- NULL = unknown. Never filled in.
    answer_text          TEXT NOT NULL CHECK (length(answer_text) > 0),
    answer_markdown      TEXT,            -- second view of the same response, not a 2nd observation
    capture_status       TEXT NOT NULL,
    provider_timestamp   TEXT,
    archive_stored_at    TEXT,
    settings_json        TEXT NOT NULL,   -- force_web_search null != false: kept verbatim
    capture_route        TEXT,
    provider_api_version TEXT,
    provider_task_id     TEXT,
    raw_json             TEXT NOT NULL,
    PRIMARY KEY (dataset_id, response_id),
    FOREIGN KEY (dataset_id, prompt_id) REFERENCES prompts(dataset_id, prompt_id) ON DELETE CASCADE
);
CREATE INDEX idx_responses_prompt ON responses(dataset_id, prompt_id);
CREATE INDEX idx_responses_engine ON responses(dataset_id, engine);

-- One row per returned citation occurrence (2,439 expected). No dedup at storage
-- level: dedup rules are applied at analysis/aggregation time and disclosed.
CREATE TABLE citations (
    dataset_id        TEXT NOT NULL,
    citation_id       TEXT NOT NULL,
    response_id       TEXT NOT NULL,
    prompt_id         TEXT NOT NULL,
    engine            TEXT NOT NULL CHECK (engine IN ('aimode', 'chatgpt', 'gemini')),
    position          INTEGER NOT NULL CHECK (position >= 1),   -- source field "order"
    citation_type     TEXT NOT NULL CHECK (citation_type IN ('inline_hyperlink', 'sources_panel')),
    url               TEXT NOT NULL CHECK (length(url) > 0),    -- fragments/tracking params preserved
    domain            TEXT,
    title             TEXT,
    source_name       TEXT,
    publication_date  TEXT,                                     -- NULL = unknown
    raw_json          TEXT NOT NULL,
    PRIMARY KEY (dataset_id, citation_id),
    FOREIGN KEY (dataset_id, response_id) REFERENCES responses(dataset_id, response_id) ON DELETE CASCADE
);
CREATE INDEX idx_citations_response ON citations(dataset_id, response_id);

-- Rows rejected at import. One bad record must not erase valid ones.
CREATE TABLE import_errors (
    error_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    dataset_id  TEXT NOT NULL REFERENCES datasets(dataset_id) ON DELETE CASCADE,
    file_name   TEXT NOT NULL,
    line_no     INTEGER,
    reason      TEXT NOT NULL,
    raw_excerpt TEXT                       -- truncated; bounded size
);

-- ---------------------------------------------------------------------------
-- Prompt categories (own inference, versioned). Production labels are not used.
-- ---------------------------------------------------------------------------
CREATE TABLE prompt_categories (
    dataset_id        TEXT NOT NULL,
    prompt_id         TEXT NOT NULL,
    category_version  TEXT NOT NULL,
    branded           INTEGER NOT NULL CHECK (branded IN (0, 1)),   -- deterministic: names Kasparro
    intent            TEXT NOT NULL,
    rationale         TEXT,
    execution_mode    TEXT NOT NULL,
    model             TEXT,
    created_at        TEXT NOT NULL,
    PRIMARY KEY (dataset_id, prompt_id, category_version),
    FOREIGN KEY (dataset_id, prompt_id) REFERENCES prompts(dataset_id, prompt_id) ON DELETE CASCADE
);

-- ---------------------------------------------------------------------------
-- Analysis. A run is unique per (dataset, config): re-POSTing the same config
-- returns the existing run (reuse); changing any config part yields a new
-- config_hash and therefore a deliberate recompute.
-- ---------------------------------------------------------------------------
CREATE TABLE analysis_runs (
    analysis_id     TEXT PRIMARY KEY,
    dataset_id      TEXT NOT NULL REFERENCES datasets(dataset_id),
    config_hash     TEXT NOT NULL,
    config_json     TEXT NOT NULL,         -- prompt/model/scoring/category versions + mode
    execution_mode  TEXT NOT NULL CHECK (execution_mode IN ('live_local', 'live_hosted', 'replay', 'stub')),
    status          TEXT NOT NULL CHECK (status IN ('queued', 'running', 'completed', 'cancelled')),
    created_by      TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    started_at      TEXT,
    finished_at     TEXT,
    UNIQUE (dataset_id, config_hash)
);

-- Every analysis_runs row has one job per response: all 150 are accounted for.
CREATE TABLE analysis_jobs (
    analysis_id      TEXT NOT NULL REFERENCES analysis_runs(analysis_id) ON DELETE CASCADE,
    dataset_id       TEXT NOT NULL,
    response_id      TEXT NOT NULL,
    status           TEXT NOT NULL CHECK (status IN ('pending', 'running', 'done', 'failed', 'skipped')),
    attempts         INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    lease_owner      TEXT,                 -- worker id; lets a restarted worker reclaim
    lease_expires_at TEXT,                 -- expired lease on 'running' => reclaimable
    reason           TEXT,                 -- required for failed/skipped
    updated_at       TEXT NOT NULL,
    PRIMARY KEY (analysis_id, response_id),
    FOREIGN KEY (dataset_id, response_id) REFERENCES responses(dataset_id, response_id),
    CHECK (status NOT IN ('failed', 'skipped') OR reason IS NOT NULL)
);
CREATE INDEX idx_jobs_claim ON analysis_jobs(analysis_id, status, lease_expires_at);

-- Result per (response, config). A failed analysis is stored as failed with NO score;
-- the CHECK below makes "failure recorded as a 0-score observation" unrepresentable.
CREATE TABLE response_results (
    result_id           INTEGER PRIMARY KEY AUTOINCREMENT,
    dataset_id          TEXT NOT NULL,
    response_id         TEXT NOT NULL,
    config_hash         TEXT NOT NULL,
    status              TEXT NOT NULL CHECK (status IN ('ok', 'failed', 'skipped')),
    execution_mode      TEXT NOT NULL CHECK (execution_mode IN ('live_local', 'live_hosted', 'replay', 'stub')),
    model               TEXT,
    prompt_version      TEXT NOT NULL,
    scoring_version     TEXT NOT NULL,
    -- labels (NULL when status != 'ok')
    kasparro_status     TEXT CHECK (kasparro_status IN ('absent', 'mentioned', 'recommended')),
    negative            INTEGER CHECK (negative IN (0, 1)),
    recommendation_rank INTEGER CHECK (recommendation_rank >= 1),
    competitors_json    TEXT,
    own_domain_cited    INTEGER CHECK (own_domain_cited IN (0, 1)),
    -- score and how it was built
    components_json     TEXT,              -- per-component value/points/observable
    score               REAL CHECK (score >= 0 AND score <= 100),
    score_coverage      REAL CHECK (score_coverage >= 0 AND score_coverage <= 1),
    flags_json          TEXT,              -- e.g. partial, verifier warnings
    evidence_json       TEXT,              -- exact quotes + char offsets, verified
    failure_reason      TEXT,
    latency_ms          INTEGER CHECK (latency_ms >= 0),
    created_at          TEXT NOT NULL,
    UNIQUE (dataset_id, response_id, config_hash),
    FOREIGN KEY (dataset_id, response_id) REFERENCES responses(dataset_id, response_id) ON DELETE CASCADE,
    CHECK (
        (status = 'ok' AND score IS NOT NULL AND kasparro_status IS NOT NULL AND negative IS NOT NULL)
        OR
        (status IN ('failed', 'skipped') AND score IS NULL AND failure_reason IS NOT NULL)
    )
);
CREATE INDEX idx_results_lookup ON response_results(dataset_id, config_hash, status);

-- Trace of every model call (retries included): supports latency/cost reporting and
-- the honest "exactly-once" caveat (a call can be billed and still lose its result).
CREATE TABLE model_calls (
    call_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    analysis_id     TEXT NOT NULL REFERENCES analysis_runs(analysis_id) ON DELETE CASCADE,
    dataset_id      TEXT NOT NULL,
    response_id     TEXT NOT NULL,
    attempt         INTEGER NOT NULL CHECK (attempt >= 1),
    execution_mode  TEXT NOT NULL CHECK (execution_mode IN ('live_local', 'live_hosted', 'replay', 'stub')),
    model           TEXT,
    outcome         TEXT NOT NULL CHECK (outcome IN ('ok', 'timeout', 'empty', 'malformed', 'invalid', 'error')),
    error_detail    TEXT,
    output_chars    INTEGER CHECK (output_chars >= 0),
    latency_ms      INTEGER CHECK (latency_ms >= 0),
    started_at      TEXT NOT NULL,
    FOREIGN KEY (dataset_id, response_id) REFERENCES responses(dataset_id, response_id) ON DELETE CASCADE
);
CREATE INDEX idx_calls_response ON model_calls(analysis_id, response_id);
