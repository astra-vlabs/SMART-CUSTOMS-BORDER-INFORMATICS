import json

import pytest
from fastapi.testclient import TestClient

import customs.api as api


@pytest.fixture(scope="module")
def client(snapshot, monkeypatch_module):
    # Serve the small test snapshot (round-tripped through JSON like the real artifact).
    from customs.pipeline import _json_default

    data = json.loads(json.dumps(snapshot, default=_json_default))
    monkeypatch_module.setattr(api, "snapshot", lambda: data)
    return TestClient(api.app)


@pytest.fixture(scope="module")
def monkeypatch_module():
    mp = pytest.MonkeyPatch()
    yield mp
    mp.undo()


def test_overview(client):
    body = client.get("/api/overview").json()
    assert body["meta"]["post"] == "Beitbridge"
    assert body["summary"]["open_declarations"] == (
        body["summary"]["high_risk"] + body["summary"]["medium_risk"] + body["summary"]["low_risk"]
    )


def test_queue_filter_and_sort(client):
    items = client.get("/api/queue").json()
    risks = [i["risk"] for i in items]
    assert risks == sorted(risks, reverse=True)
    high = client.get("/api/queue", params={"tier": "high"}).json()
    assert all(i["tier"] == "high" for i in high)
    assert client.get("/api/queue", params={"tier": "bogus"}).status_code == 422


def test_declaration_detail_has_explanations(client):
    first = client.get("/api/queue").json()[0]["decl_id"]
    d = client.get(f"/api/declarations/{first}").json()
    assert d["clearance_explanation"] and d["risk_explanation"]["components"]
    assert client.get("/api/declarations/NOPE").status_code == 404


def test_traffic_and_models(client):
    assert len(client.get("/api/traffic").json()["forecast"]) == 72
    assert "anomaly" in client.get("/api/models").json()["models"]


def test_dashboard_is_served(client):
    r = client.get("/")
    assert r.status_code == 200 and "Customs Command" in r.text
    assert client.get("/static/app.js").status_code == 200
