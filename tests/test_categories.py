"""category_v1: integrity of the hand-assigned intent file and its use in report aggregates."""
import re
import sqlite3

from fastapi.testclient import TestClient

from app.main import create_app
from app.report import categories
from tests.test_review import A, R, dataset, new_report, settings


def test_category_file_is_complete_and_consistent():
    doc = categories.load()
    assert doc["category_version"] == "category_v1" == categories.CATEGORY_VERSION
    ids = sorted(doc["assignments"])
    assert ids == [f"kasparro:ai_shortlisting:{n:03d}" for n in range(1, 51)]      # all 50, once each
    assert set(doc["assignments"].values()) <= set(doc["intents"])
    assert all(len(v) > 20 for v in doc["intents"].values())                       # each intent is defined
    assert all(re.fullmatch(r"[a-z_]+", k) for k in doc["intents"])


def test_branded_flag_is_computed_from_text_not_stored():
    assert categories.is_branded("does KASPARRO work?") and not categories.is_branded("which tool is best?")
    assert "branded" not in str(categories.load()["assignments"])


def test_unknown_prompt_is_reported_unmapped_not_dropped():
    assert categories.intent_of("p1") == categories.UNMAPPED


def test_report_has_intent_cells_with_denominators_and_low_n_flag(tmp_path):
    with TestClient(create_app(settings(tmp_path))) as c:
        ds = c.post("/datasets", json=dataset(), headers=A).json()["dataset_id"]
        aid = c.post("/analyses", json={"dataset_id": ds}, headers=A).json()["analysis_id"]
        assert c.app.state.executor.wait_idle(60)
        rid, _ = new_report(c, aid)
        cont = c.get(f"/reports/{rid}", headers=R).json()["latest"]["content"]
        cells = cont["aggregates"]["cells"]
        cell = cells["chatgpt/intent:unmapped"]
        assert cell["eligible"] == 1 and cell["successful"] == 1 and cell["denominator_for_rates"] == 1
        assert cell["low_n"] is True                      # 1 < 5: flagged as indicative only
        assert cells["all/intent:unmapped"]["successful"] == 3
        assert cells["all/branded_intent:unmapped"]["successful"] == 3      # the one prompt names Kasparro
        assert "all/unbranded" not in cells
        assert cont["provenance"]["category_version"] == "category_v1"
        assert cont["aggregates"]["intents"]["efficacy_trust"]["prompts"] == 13
    # the assignments used are persisted next to the dataset, with how they were made
    con = sqlite3.connect(tmp_path / "rev.db")
    row = con.execute("SELECT category_version, branded, intent, execution_mode FROM prompt_categories").fetchone()
    assert row == ("category_v1", 1, "unmapped", "manual")
