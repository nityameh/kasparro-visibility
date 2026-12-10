from dataclasses import replace

from fastapi.testclient import TestClient

from app.config import load_settings
from app.main import create_app


def test_health_ok_without_auth(tmp_path):
    s = replace(load_settings(tmp_path / "none.env"), database_path=str(tmp_path / "h.db"),
                analyst_token="a", reviewer_token="b")
    with TestClient(create_app(s)) as c:
        r = c.get("/health")
    assert r.status_code == 200 and r.json()["status"] == "ok" and r.json()["database"] == "ok"
