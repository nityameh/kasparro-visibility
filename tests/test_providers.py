"""Provider, retry and rules tests using controlled failures (fixtures/failure_scenarios.json).
These verify mechanics only. They say nothing about model quality."""
import json

import httpx
import pytest

from app.analysis.providers import make_provider
from app.analysis.providers.base import LLMRequest, ProviderError
from app.analysis.providers.fault import FaultProvider
from app.analysis.providers.ollama import NUM_CTX, OllamaProvider
from app.analysis.providers.replay import RecordingProvider, ReplayProvider
from app.analysis.providers.stub import StubProvider, classify
from app.analysis.rules import find_lookalikes, find_mentions, is_own_domain, locate_quote, own_domain_cited
from app.analysis.schema import EXTRACTION_JSON_SCHEMA, Extraction
from app.analysis.structured import run_structured
from app.config import load_settings

GOOD = json.dumps({"kasparro_status": "mentioned", "negative": False, "recommendation_rank": None,
                   "competitors": ["Profound"], "evidence": [{"label": "mention", "quote": "Kasparro is new."}]})


def req(key="k1", answer="Kasparro is new."):
    return LLMRequest(task="extract", system="s", user="u", schema=EXTRACTION_JSON_SCHEMA, key=key,
                      payload={"answer_text": answer})


nosleep = lambda s: None  # noqa: E731


# ---------- retry / failure scenarios ----------
def test_transient_timeout_succeeds_on_third_attempt():
    p = FaultProvider(["timeout", "timeout", ("ok", GOOD)])
    r = run_structured(p, req(), max_retries=2, sleep=nosleep)
    assert r.ok and p.calls == 3
    assert [a.outcome for a in r.attempts] == ["timeout", "timeout", "ok"]


def test_permanent_timeout_is_bounded_and_fails():
    p = FaultProvider(["timeout"])
    r = run_structured(p, req(), max_retries=2, sleep=nosleep)
    assert not r.ok and p.calls == 3                      # 1 + 2 retries, then stop
    assert "timeout" in r.failure_reason and "3 attempt" in r.failure_reason


def test_empty_output_fails_without_inventing_a_result():
    r = run_structured(FaultProvider(["empty"]), req(), max_retries=1, sleep=nosleep)
    assert not r.ok and r.value is None and r.attempts[-1].outcome == "empty"


def test_malformed_json_fails():
    r = run_structured(FaultProvider(["malformed"]), req(), max_retries=1, sleep=nosleep)
    assert not r.ok and r.attempts[-1].outcome == "malformed"


def test_schema_violation_is_invalid():
    bad = json.dumps({"kasparro_status": "loved", "negative": False})
    r = run_structured(FaultProvider([("ok", bad)]), req(), max_retries=0, sleep=nosleep)
    assert not r.ok and r.attempts[0].outcome == "invalid"


def test_extra_fields_forbidden():
    bad = json.loads(GOOD); bad["admin"] = True
    assert not run_structured(FaultProvider([("ok", json.dumps(bad))]), req(), 0, nosleep).ok


def test_oversize_output_rejected():
    big = json.dumps({"kasparro_status": "absent", "negative": False, "recommendation_rank": None,
                      "competitors": [], "evidence": [], "pad": "x" * 30000})
    assert not run_structured(FaultProvider([("ok", big)]), req(), 0, nosleep).ok


def test_non_retryable_error_stops_immediately():
    p = FaultProvider(["fatal"])
    r = run_structured(p, req(), max_retries=5, sleep=nosleep)
    assert not r.ok and p.calls == 1


def test_recovers_after_bad_output_then_good():
    p = FaultProvider(["malformed", ("ok", GOOD)])
    assert run_structured(p, req(), max_retries=2, sleep=nosleep).ok


def test_backoff_is_applied_between_attempts():
    waits = []
    run_structured(FaultProvider(["timeout"]), req(), max_retries=2, sleep=waits.append, backoff_s=1.0)
    assert waits == [1.0, 2.0]


def test_json_schema_and_pydantic_model_agree():
    assert set(EXTRACTION_JSON_SCHEMA["properties"]) == set(Extraction.model_fields)


# ---------- replay / recording ----------
def test_replay_miss_fails_instead_of_fabricating(tmp_path):
    p = ReplayProvider(tmp_path / "none.jsonl")
    with pytest.raises(ProviderError) as ei:
        p.complete(req())
    assert ei.value.retryable is False
    assert not run_structured(p, req(), max_retries=3, sleep=nosleep).ok


def test_record_then_replay_roundtrip_and_labels(tmp_path):
    path = tmp_path / "rec.jsonl"
    rec = RecordingProvider(FaultProvider([("ok", GOOD)]), path)
    rec.complete(req("abc")); rec.complete(req("abc"))          # second is not re-recorded
    assert len(path.read_text().splitlines()) == 1
    rp = ReplayProvider(path)
    assert rp.mode == "replay" and "(recorded)" in rp.model
    assert run_structured(rp, req("abc"), 0, nosleep).ok


# ---------- ollama adapter (HTTP mocked; no model needed) ----------
def ollama_with(handler):
    return OllamaProvider("http://x", "m", client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_ollama_timeout_maps_to_retryable_timeout():
    def h(request): raise httpx.ReadTimeout("slow")
    with pytest.raises(ProviderError) as ei:
        ollama_with(h).complete(req())
    assert ei.value.outcome == "timeout" and ei.value.retryable


def test_ollama_sends_schema_temperature_zero_and_context_window():
    seen = {}
    def h(request):
        seen.update(json.loads(request.content)); return httpx.Response(200, json={"message": {"content": GOOD}, "prompt_eval_count": 100})
    resp = ollama_with(h).complete(req())
    assert resp.text == GOOD and seen["format"] == EXTRACTION_JSON_SCHEMA
    assert seen["options"]["temperature"] == 0 and seen["options"]["num_ctx"] == NUM_CTX and seen["stream"] is False


def test_ollama_refuses_truncated_prompt():
    h = lambda request: httpx.Response(200, json={"message": {"content": GOOD}, "prompt_eval_count": NUM_CTX})
    with pytest.raises(ProviderError) as ei:
        ollama_with(h).complete(req())
    assert ei.value.outcome == "invalid" and not ei.value.retryable


def test_ollama_server_error_retryable_client_error_not():
    with pytest.raises(ProviderError) as e5:
        ollama_with(lambda r: httpx.Response(503)).complete(req())
    with pytest.raises(ProviderError) as e4:
        ollama_with(lambda r: httpx.Response(404, text="model not found")).complete(req())
    assert e5.value.retryable and not e4.value.retryable


def test_factory_selects_mode_and_rejects_unknown(tmp_path):
    s = load_settings(tmp_path / "no.env")
    assert make_provider(s.__class__(**{**s.__dict__, "llm_mode": "stub"})).mode == "stub"
    assert make_provider(s.__class__(**{**s.__dict__, "llm_mode": "replay"}), tmp_path / "r.jsonl").mode == "replay"
    with pytest.raises(ValueError):
        make_provider(s.__class__(**{**s.__dict__, "llm_mode": "live_hosted"}))


# ---------- rules ----------
def test_mentions_in_prose_count_but_urls_and_sources_block_do_not():
    text = ("Kasparro is a new tool. See https://kasparro.com/blog for more.\n\n"
            "Other tools exist.\n[1] https://kasparro.com/about\n[2] https://x.com/kasparro-review")
    ms = find_mentions(text)
    assert len(ms) == 1 and ms[0].start == 0


def test_url_only_text_has_no_mention():
    assert find_mentions("Read https://www.kasparro.com/pricing today") == []


def test_lookalikes_are_flagged_separately_from_mentions():
    t = "Reviews cover Kaspr and Gaspar AI, not the company asked about."
    assert find_mentions(t) == [] and find_lookalikes(t) == ["gaspar ai", "kaspr"]


def test_own_domain_detection():
    assert is_own_domain("https://www.kasparro.com/x") and is_own_domain("https://kasparro.com")
    assert not is_own_domain("https://notkasparro.com/") and not is_own_domain("https://x.com/kasparro.com")
    assert own_domain_cited([{"url": "https://a.com"}, {"url": "https://kasparro.com/a", "domain": None}])
    assert not own_domain_cited([])


def test_locate_quote_exact_whitespace_and_mangled_chars():
    text = "Intro.  Kasparro is a solid option\n for X � but pricing is unclear. End"
    q = "Kasparro is a solid option"
    i = text.index(q)
    assert locate_quote(text, q) == (i, i + len(q))
    assert locate_quote(text, "solid option for X — but pricing") is not None   # em dash vs U+FFFD
    assert locate_quote(text, "Kasparro is a terrible option") is None
    assert locate_quote(text, "kasparro is a solid option") is None                 # case-sensitive
    assert locate_quote(text, "   ") is None


# ---------- baseline stub ----------
def test_stub_absent_recommended_negative_and_rank():
    assert classify("Nothing relevant. Profound is popular.")["kasparro_status"] == "absent"
    assert classify("Profound is popular.")["competitors"] == ["Profound"]
    rec = classify("I recommend Kasparro for this use case.")
    assert rec["kasparro_status"] == "recommended" and not rec["negative"]
    neg = classify("Kasparro is not a widely recognized agency.")
    assert neg["kasparro_status"] == "mentioned" and neg["negative"]
    assert classify("Top tools:\n1. Profound\n2. Kasparro - good option\n")["recommendation_rank"] == 2


def test_stub_provider_output_passes_the_same_validation():
    r = run_structured(StubProvider(), req(answer="Kasparro is a good option for you."), 0, nosleep)
    assert r.ok and r.value.kasparro_status == "recommended"
