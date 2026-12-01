import pytest
from fastapi.testclient import TestClient

from app import app
from db import init_db


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    monkeypatch.setattr("db.DB_PATH", tmp_path / "t.db")
    init_db()
    yield


def _auth(c: TestClient, user="dispatcher", password="grid123") -> dict:
    tok = c.post("/api/login", json={"username": user, "password": password}).json()[
        "token"
    ]
    return {"Authorization": "Bearer " + tok}


def _first_open_period(c: TestClient) -> int:
    periods = c.get("/api/market/periods", headers=_auth(c)).json()["items"]
    return periods[0]["id"]


def test_health_and_seed():
    c = TestClient(app)
    h = c.get("/api/health").json()
    assert h["product"] == "电力现货出清台"
    assert h["units"] >= 4
    assert h["bids"] >= 5
    assert "scada_meter_bridge" in h["meta"]["stubs"]


def test_formal_settlement_without_sealed_snapshot_409():
    c = TestClient(app)
    h = _auth(c)
    pid = _first_open_period(c)
    assert c.post(f"/api/gates/{pid}/close", headers=h).status_code == 200
    run = c.post(
        "/api/clearings/run",
        headers=h,
        json={"period_id": pid, "run_mode": "formal"},
    ).json()
    assert run["snapshot_id"] > 0
    # 未封存
    post = c.post("/api/settlements/post_formal", headers=h, json={"period_id": pid})
    assert post.status_code == 409


def test_formal_settlement_after_seal():
    c = TestClient(app)
    h = _auth(c)
    pid = _first_open_period(c)
    c.post(f"/api/gates/{pid}/close", headers=h)
    run = c.post(
        "/api/clearings/run",
        headers=h,
        json={"period_id": pid, "run_mode": "formal"},
    ).json()
    snap_id = run["snapshot_id"]
    assert c.post(f"/api/snapshots/{snap_id}/seal", headers=h).status_code == 200
    post = c.post("/api/settlements/post_formal", headers=h, json={"period_id": pid})
    assert post.status_code == 200
    body = post.json()
    assert body["inserted"] >= 1
    assert body["formal_mwh_after"] > body["formal_mwh_before"]


def test_formal_clearing_blocked_before_gate_close():
    c = TestClient(app)
    h = _auth(c)
    pid = _first_open_period(c)
    resp = c.post(
        "/api/clearings/run",
        headers=h,
        json={"period_id": pid, "run_mode": "formal"},
    )
    assert resp.status_code == 409


def test_trial_clearing_before_gate_close():
    c = TestClient(app)
    h = _auth(c)
    pid = _first_open_period(c)
    resp = c.post(
        "/api/clearings/run",
        headers=h,
        json={"period_id": pid, "run_mode": "trial"},
    )
    assert resp.status_code == 200
    assert resp.json()["persisted_formal_snapshot"] is False


def test_trial_snapshot_cannot_seal():
    c = TestClient(app)
    h = _auth(c)
    pid = _first_open_period(c)
    run = c.post(
        "/api/clearings/run",
        headers=h,
        json={"period_id": pid, "run_mode": "trial"},
    ).json()
    seal = c.post(f"/api/snapshots/{run['snapshot_id']}/seal", headers=h)
    assert seal.status_code == 409


def test_congestion_lock_blocks_formal_imbalance():
    c = TestClient(app)
    h = _auth(c)
    pid = _first_open_period(c)
    blocked = c.post(
        "/api/imbalance/assess_formal",
        headers=h,
        json={"period_id": pid, "assessed_mwh": 12.5, "penalty_yuan": 3000},
    )
    assert blocked.status_code == 409
    c.post(f"/api/congestion/{pid}/lock", headers=h, json={"remark": "断面越限"})
    ok = c.post(
        "/api/imbalance/assess_formal",
        headers=h,
        json={"period_id": pid, "assessed_mwh": 12.5, "penalty_yuan": 3000},
    )
    assert ok.status_code == 200


def test_settlement_draft_and_promote():
    c = TestClient(app)
    h = _auth(c)
    pid = _first_open_period(c)
    c.post(f"/api/gates/{pid}/close", headers=h)
    run = c.post(
        "/api/clearings/run",
        headers=h,
        json={"period_id": pid, "run_mode": "formal"},
    ).json()
    c.post(f"/api/snapshots/{run['snapshot_id']}/seal", headers=h)
    assert (
        c.post(
            "/api/settlements/draft",
            headers=h,
            json={
                "period_id": pid,
                "unit_code": "U-TH-01",
                "energy_mwh": 10,
                "price_yuan_mwh": 300,
            },
        ).status_code
        == 200
    )
    promo = c.post("/api/settlements/promote", headers=h, json={"period_id": pid})
    assert promo.status_code == 200
    assert promo.json()["promoted"] >= 1


def test_viewer_cannot_close_gate():
    c = TestClient(app)
    pid = _first_open_period(c)
    vh = _auth(c, "viewer", "view123")
    assert c.post(f"/api/gates/{pid}/close", headers=vh).status_code == 403