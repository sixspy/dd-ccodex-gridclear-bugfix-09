from fastapi.testclient import TestClient

from app import app
from db import init_db


def test_scada_stub_501(tmp_path, monkeypatch):
    monkeypatch.setattr("db.DB_PATH", tmp_path / "t.db")
    init_db()
    c = TestClient(app)
    tok = c.post(
        "/api/login", json={"username": "dispatcher", "password": "grid123"}
    ).json()["token"]
    h = {"Authorization": "Bearer " + tok}
    r = c.post(
        "/api/stubs/scada_meter_bridge/pull",
        headers=h,
        json={"meter_ids": ["M-001"]},
    )
    assert r.status_code == 501


def test_cim_stub_501(tmp_path, monkeypatch):
    monkeypatch.setattr("db.DB_PATH", tmp_path / "t.db")
    init_db()
    c = TestClient(app)
    tok = c.post(
        "/api/login", json={"username": "dispatcher", "password": "grid123"}
    ).json()["token"]
    h = {"Authorization": "Bearer " + tok}
    r = c.get("/api/stubs/cim_topology_bridge/nodes", headers=h)
    assert r.status_code == 501