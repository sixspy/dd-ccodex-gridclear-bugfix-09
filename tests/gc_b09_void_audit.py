# -*- coding: utf-8 -*-
"""gridclear-bugfix-09 失败测甲：作废结算键不得再挂审计补记（审计脏键）。

夹具「作废结算仍被审计补记」：
    关申报闸 -> 正式出清 -> 封存快照 -> 正式结算入账 -> 结算作废（侧账另册）
    -> 对原结算键 ``settlement:<entry_id>`` 发起审计补记。

本文件盯的是**写口脏键**（失败测甲）：
1. 作废态核验与审计补记必须在同一事务内完成；已作废则事务失败，
   正式补记区（audit_supplements）与补记审计留痕（audit_logs）都不得有新行；
2. 补强核对零九：作废结算键在审计补记里必须搜不到（接口检索 + 裸 SQL 双查）；
3. 作废事实另立侧账 settlement_voids，不与审计补记混册；
4. 对照：未作废的有效结算键，补记必须正常落正。

注意：本文件与 gc_b09_mirage_void.py（读侧假通）、gc_b09_race_void.py
（并发卡位双成）分查三个不同缺陷，禁止用单点改动“救齐三红”。
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import app
from db import connect, init_db

SETTLEMENT_KEY_PREFIX = "settlement:"
VOID_ACTION = "结算作废"
SUPPLEMENT_ACTION = "审计补记"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    db_path = tmp_path / "gc_b09_void_audit.db"
    monkeypatch.setattr("db.DB_PATH", db_path)
    init_db()
    client = TestClient(app)
    token = client.post(
        "/api/login", json={"username": "dispatcher", "password": "grid123"}
    ).json()["token"]
    return SimpleNamespace(
        client=client,
        token=token,
        headers={"Authorization": f"Bearer {token}"},
        db_path=db_path,
    )


def _first_period_id(env) -> int:
    periods = env.client.get("/api/market/periods", headers=env.headers).json()["items"]
    assert periods, "种子数据须至少有一个交割时段"
    return periods[0]["id"]


def make_formal_settlement(env, pid: int | None = None):
    """走完正式结算链，返回 (period_id, entry_id, settlement_key)。"""
    c, h = env.client, env.headers
    pid = pid if pid is not None else _first_period_id(env)

    close = c.post(f"/api/gates/{pid}/close", headers=h)
    assert close.status_code == 200, close.text

    run = c.post(
        "/api/clearings/run",
        headers=h,
        json={"period_id": pid, "run_mode": "formal"},
    )
    assert run.status_code == 200, run.text
    snapshot_id = run.json()["snapshot_id"]

    seal = c.post(f"/api/snapshots/{snapshot_id}/seal", headers=h)
    assert seal.status_code == 200, seal.text

    post = c.post(
        "/api/settlements/post_formal", headers=h, json={"period_id": pid}
    )
    assert post.status_code == 200, post.text

    ledger = c.get("/api/settlements/ledger", headers=h).json()["items"]
    formal_rows = [
        row
        for row in ledger
        if row["period_id"] == pid and row["entry_kind"] == "formal"
    ]
    assert formal_rows, "正式结算链后结算流水须有 formal 行"
    # ledger 按 id DESC 排序，[0] 即本次最新正式结算
    entry = formal_rows[0]
    return pid, entry["id"], f"{SETTLEMENT_KEY_PREFIX}{entry['id']}"


def void_settlement(env, entry_id: int, reason: str = "gridclear-b09 作废夹具"):
    return env.client.post(
        "/api/settlements/void",
        headers=env.headers,
        json={"entry_id": entry_id, "reason": reason},
    )


def post_supplement(env, payload: dict):
    return env.client.post("/api/audit/supplements", headers=env.headers, json=payload)


def scalar(sql: str, params: tuple = ()):
    with connect() as conn:
        return conn.execute(sql, params).fetchone()[0]


def test_fixture_void_ledger_separate_book(env):
    """夹具自检：作废动作落侧账 settlement_voids，并留「结算作废」审计痕。"""
    _pid, entry_id, key = make_formal_settlement(env)
    resp = void_settlement(env, entry_id)
    assert resp.status_code == 200, resp.text
    assert resp.json()["settlement_key"] == key
    assert scalar(
        "SELECT COUNT(*) FROM settlement_voids WHERE settlement_key=?", (key,)
    ) == 1
    assert scalar(
        "SELECT COUNT(*) FROM audit_logs WHERE action=? AND target=?",
        (VOID_ACTION, key),
    ) == 1
    # 侧账里不得混入审计补记
    assert scalar(
        "SELECT COUNT(*) FROM settlement_voids WHERE void_reason LIKE '%补记%'"
    ) == 0


def test_voided_key_supplement_rejected_in_same_transaction(env):
    """失败测甲核心：作废态核验与补记同事务，已作废则事务失败、正式补记无新行。"""
    _pid, entry_id, key = make_formal_settlement(env)
    assert void_settlement(env, entry_id).status_code == 200

    resp = post_supplement(
        env, {"settlement_key": key, "note": "结算已作废，仍试图挂审计补记"}
    )
    assert resp.status_code == 409, resp.text
    detail = resp.json().get("detail", "")
    assert "作废" in detail, f"拒绝信息须点明作废态: {detail!r}"

    # 正式补记区无该键、全表也无新行
    assert scalar(
        "SELECT COUNT(*) FROM audit_supplements WHERE settlement_key=?", (key,)
    ) == 0
    assert scalar("SELECT COUNT(*) FROM audit_supplements") == 0
    # 补记审计留痕随事务一并回滚，不得在 audit_logs 挂作废键
    assert scalar(
        "SELECT COUNT(*) FROM audit_logs WHERE action=? AND target=?",
        (SUPPLEMENT_ACTION, key),
    ) == 0
    # 作废补记卡位不得残留
    assert scalar(
        "SELECT COUNT(*) FROM supplement_cards WHERE settlement_key=?", (key,)
    ) == 0
    # 作废侧账原样保留一条
    assert scalar(
        "SELECT COUNT(*) FROM settlement_voids WHERE settlement_key=?", (key,)
    ) == 1


def test_void_key_must_search_empty_in_supplement_ledger(env):
    """补强核对零九：作废结算键在审计补记里必须搜不到，侧账另册。"""
    _pid, entry_id, key = make_formal_settlement(env)
    void_resp = void_settlement(env, entry_id)
    assert void_resp.status_code == 200

    # 用 entry_id 形态发起补记，同样必须被同事务拒绝
    blocked = post_supplement(env, {"entry_id": entry_id, "note": "换 entry_id 再挂"})
    assert blocked.status_code == 409, blocked.text

    # 检索接口按作废键精确搜：必须搜空
    search = env.client.get(
        "/api/audit/supplements", headers=env.headers, params={"settlement_key": key}
    )
    assert search.status_code == 200, search.text
    assert search.json()["items"] == []

    # 全量补记列表里也不得出现该键
    listing = env.client.get("/api/audit/supplements", headers=env.headers).json()["items"]
    assert all(item["settlement_key"] != key for item in listing)

    # 裸 SQL 兜底：补记表任何列都搜不到原键片段
    raw_hits = scalar(
        """SELECT COUNT(*) FROM audit_supplements
           WHERE settlement_key LIKE ? OR supplement_key LIKE ? OR note LIKE ?""",
        (f"%{key}%", f"%{key}%", f"%{key}%"),
    )
    assert raw_hits == 0

    # 同一键在作废侧账里清清楚楚在册（侧账另册）
    voids = env.client.get("/api/settlements/voids", headers=env.headers).json()["items"]
    assert any(v["settlement_key"] == key and v["voided_by"] == "dispatcher" for v in voids)


def test_supplement_on_live_settlement_lands_formal(env):
    """对照路径：有效结算键的审计补记正常落正式区，页面检索可见且 effective。"""
    _pid, _entry_id, key = make_formal_settlement(env)

    resp = post_supplement(env, {"settlement_key": key, "note": "结算有效期间的正常补记"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["settlement_key"] == key
    assert body["status"] == "formal"
    assert body["effective"] is True
    assert body["id"] > 0

    assert scalar(
        "SELECT COUNT(*) FROM audit_supplements WHERE settlement_key=?", (key,)
    ) == 1
    assert scalar(
        "SELECT COUNT(*) FROM audit_logs WHERE action=? AND target=?",
        (SUPPLEMENT_ACTION, key),
    ) == 1

    search = env.client.get(
        "/api/audit/supplements", headers=env.headers, params={"settlement_key": key}
    ).json()
    assert len(search["items"]) == 1
    assert search["items"][0]["effective"] is True
    assert search["items"][0]["display_state"] == "effective"


def test_supplement_write_requires_dispatcher(env):
    """审计补记是写口：只读账号 viewer 必须 403。"""
    _pid, _entry_id, key = make_formal_settlement(env)
    viewer_token = env.client.post(
        "/api/login", json={"username": "viewer", "password": "view123"}
    ).json()["token"]
    viewer_headers = {"Authorization": f"Bearer {viewer_token}"}
    resp = env.client.post(
        "/api/audit/supplements",
        headers=viewer_headers,
        json={"settlement_key": key, "note": "只读账号尝试补记"},
    )
    assert resp.status_code == 403
    assert scalar("SELECT COUNT(*) FROM audit_supplements") == 0


def test_duplicate_void_is_rejected_and_book_keeps_one(env):
    """重复作废不得制造第二条侧账，也不得放行后续补记。"""
    _pid, entry_id, key = make_formal_settlement(env)
    assert void_settlement(env, entry_id).status_code == 200
    again = void_settlement(env, entry_id, reason="重复作废")
    assert again.status_code == 409, again.text
    assert scalar(
        "SELECT COUNT(*) FROM settlement_voids WHERE settlement_key=?", (key,)
    ) == 1
    blocked = post_supplement(env, {"settlement_key": key, "note": "重复作废后再补记"})
    assert blocked.status_code == 409


def test_empty_note_and_unknown_key_rejected(env):
    """入参校验：空补记内容 400/422；不存在的结算键 404。"""
    _pid, entry_id, _key = make_formal_settlement(env)
    empty = post_supplement(env, {"entry_id": entry_id, "note": "   "})
    assert empty.status_code in (400, 422), empty.text

    missing = post_supplement(env, {"settlement_key": "settlement:999999", "note": "悬空键"})
    assert missing.status_code == 404, missing.text
    assert scalar("SELECT COUNT(*) FROM audit_supplements") == 0


def test_path_style_void_endpoint_also_guarded(env):
    """备选路由 POST /api/settlements/{entry_id}/void 与主入口等价。"""
    _pid, entry_id, key = make_formal_settlement(env)
    resp = env.client.post(
        f"/api/settlements/{entry_id}/void",
        headers=env.headers,
        json={"reason": "路径式作废"},
    )
    assert resp.status_code == 200, resp.text
    blocked = post_supplement(env, {"settlement_key": key, "note": "路径作废后补记"})
    assert blocked.status_code == 409
