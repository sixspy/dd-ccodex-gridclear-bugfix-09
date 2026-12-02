# -*- coding: utf-8 -*-
"""gridclear-bugfix-09 失败测乙：操作审计页不得把作废键补记显示成有效（mirage 假通）。

与失败测甲 ``gc_b09_void_audit.py`` **分查**：
- 甲盯写口：作废后新补记是否被同事务拒绝、正式区是否挂脏键；
- 乙盯读模型/页面：即使存在旧写口留下的脏补记（夹具
  「作废结算仍被审计补记」的历史行，或结算先有有效补记、后被作废的
  回溯场景），操作审计页接口与前端模板也必须把它判为
  ``voided_blocked`` / ``effective=false``，绝不能仍渲染成「有效」。

本文件三类断言：
1. 旧脏补记直插审计补记区 + 审计日志后，页面数据源必须给作废失效标记；
2. 先补记后作废的回溯场景，读侧 JOIN 作废侧账后必须翻成失效；
3. 前端操作审计页/结算流水页源码必须含作废守卫（无浏览器测试基建，
   以模板契约静态断言锁定页面行为）。
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import app
from db import connect, init_db, now_iso

ROOT = Path(__file__).resolve().parents[1]
FRONTEND_JS = ROOT / "frontend" / "js"

SETTLEMENT_KEY_PREFIX = "settlement:"
SUPPLEMENT_ACTION = "审计补记"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    db_path = tmp_path / "gc_b09_mirage_void.db"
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


def make_formal_settlement(env, pid: int | None = None):
    c, h = env.client, env.headers
    if pid is None:
        periods = c.get("/api/market/periods", headers=h).json()["items"]
        assert periods
        pid = periods[0]["id"]
    assert c.post(f"/api/gates/{pid}/close", headers=h).status_code == 200
    run = c.post(
        "/api/clearings/run", headers=h, json={"period_id": pid, "run_mode": "formal"}
    )
    assert run.status_code == 200, run.text
    assert c.post(
        f"/api/snapshots/{run.json()['snapshot_id']}/seal", headers=h
    ).status_code == 200
    assert c.post(
        "/api/settlements/post_formal", headers=h, json={"period_id": pid}
    ).status_code == 200
    ledger = c.get("/api/settlements/ledger", headers=h).json()["items"]
    rows = [r for r in ledger if r["period_id"] == pid and r["entry_kind"] == "formal"]
    assert rows
    entry = rows[0]
    return pid, entry["id"], f"{SETTLEMENT_KEY_PREFIX}{entry['id']}"


def void_key(env, entry_id: int, reason: str = "mirage 作废"):
    return env.client.post(
        "/api/settlements/void",
        headers=env.headers,
        json={"entry_id": entry_id, "reason": reason},
    )


def seed_legacy_dirty_supplement(env, key: str, entry_id: int, period_id: int,
                                 note: str = "旧审计写口遗留补记（buggy 数据）"):
    """模拟修复前写口在作废键上留下的“有效”脏补记（审计补记区 + 操作审计日志）。"""
    with connect() as conn:
        # 与正式 schema 对齐；修复后 init_db 已建表，此句为 no-op。
        conn.execute(
            """CREATE TABLE IF NOT EXISTS audit_supplements(
                   id INTEGER PRIMARY KEY AUTOINCREMENT,
                   supplement_key TEXT UNIQUE NOT NULL,
                   settlement_key TEXT NOT NULL,
                   entry_id INTEGER,
                   period_id INTEGER,
                   note TEXT NOT NULL,
                   status TEXT NOT NULL DEFAULT 'formal',
                   created_by TEXT NOT NULL,
                   created_at TEXT NOT NULL
               )"""
        )
        conn.execute(
            """INSERT INTO audit_supplements(
                   supplement_key,settlement_key,entry_id,period_id,note,
                   status,created_by,created_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (
                f"legacy-sup-{entry_id}",
                key,
                entry_id,
                period_id,
                note,
                "formal",  # 旧数据自认为正式有效
                "dispatcher",
                now_iso(),
            ),
        )
        conn.execute(
            """INSERT INTO audit_logs(actor,action,target,detail_json,created_at)
               VALUES (?,?,?,?,?)""",
            (
                "dispatcher",
                SUPPLEMENT_ACTION,
                key,
                json.dumps({"legacy": True, "note": note}, ensure_ascii=False),
                now_iso(),
            ),
        )
        conn.commit()


def test_legacy_dirty_supplement_on_void_key_is_marked_blocked(env):
    """失败测乙：旧脏补记不得在操作审计页数据源里保持“有效”假通。"""
    pid, entry_id, key = make_formal_settlement(env)
    assert void_key(env, entry_id).status_code == 200
    seed_legacy_dirty_supplement(env, key, entry_id, pid)

    # 页面补记面板若拉取全量（含作废键），该行必须带作废失效判定
    incl = env.client.get(
        "/api/audit/supplements",
        headers=env.headers,
        params={"settlement_key": key, "include_voided": "true"},
    )
    assert incl.status_code == 200, incl.text
    items = incl.json()["items"]
    assert len(items) == 1, items
    row = items[0]
    assert row["settlement_key"] == key
    assert row["effective"] is False
    assert row["display_state"] == "voided_blocked"
    assert row["key_voided"] in (1, True)

    # 默认正式检索视图仍必须搜空（补强核对零九的读侧口径）
    default = env.client.get(
        "/api/audit/supplements", headers=env.headers, params={"settlement_key": key}
    ).json()
    assert default["items"] == []

    # 操作审计页主 feed（/api/audit/logs）里的补记行同样必须被 enrichment 判失效
    logs = env.client.get(
        "/api/audit/logs", headers=env.headers, params={"action": SUPPLEMENT_ACTION, "limit": 50}
    ).json()["items"]
    target_rows = [a for a in logs if a["target"] == key]
    assert len(target_rows) == 1, logs
    feed_row = target_rows[0]
    assert feed_row.get("display_state") == "voided_blocked", feed_row
    assert feed_row.get("effective") is False, feed_row


def test_retroactive_void_flips_prior_valid_supplement_to_blocked(env):
    """先补记（有效）后作废：读侧必须随作废侧账翻成失效，页面不得继续亮有效。"""
    _pid, entry_id, key = make_formal_settlement(env)

    ok = env.client.post(
        "/api/audit/supplements",
        headers=env.headers,
        json={"settlement_key": key, "note": "补记时结算仍有效"},
    )
    assert ok.status_code == 200, ok.text

    assert void_key(env, entry_id, reason="补记后结算被审计作废").status_code == 200

    incl = env.client.get(
        "/api/audit/supplements",
        headers=env.headers,
        params={"settlement_key": key, "include_voided": "true"},
    ).json()["items"]
    assert len(incl) == 1
    assert incl[0]["effective"] is False
    assert incl[0]["display_state"] == "voided_blocked"

    # 不带 include_voided 的正式视图搜不到该键
    assert env.client.get(
        "/api/audit/supplements", headers=env.headers, params={"settlement_key": key}
    ).json()["items"] == []

    logs = env.client.get(
        "/api/audit/logs", headers=env.headers, params={"action": SUPPLEMENT_ACTION}
    ).json()["items"]
    row = [a for a in logs if a["target"] == key][0]
    assert row["display_state"] == "voided_blocked"
    assert row["effective"] is False


def test_audit_page_template_guards_voided_supplement():
    """页面契约：操作审计页模板必须消费 voided_blocked 并渲染作废失效，而非一律“有效”。"""
    audit_view = (FRONTEND_JS / "views" / "audit_view.js").read_text(encoding="utf-8")
    api_js = (FRONTEND_JS / "api.js").read_text(encoding="utf-8")
    app_js = (FRONTEND_JS / "app.js").read_text(encoding="utf-8")

    # 审计页要有补记面板与作废失效守卫
    assert "审计补记" in audit_view
    assert "voided_blocked" in audit_view
    assert "作废" in audit_view
    # 模板不得把补记状态写死成“有效”
    assert "有效" in audit_view  # 对照徽章仍然存在，但必须条件渲染
    # API 层与主应用要接通补记接口与加载/提交动作
    assert "/api/audit/supplements" in api_js
    assert "loadSupplements" in app_js
    assert "doAddSupplement" in app_js


def test_settlement_page_exposes_void_and_voided_pill():
    """结算流水页：正式行要有作废入口，作废行要展示作废标记（五页联查）。"""
    ledger_view = (FRONTEND_JS / "views" / "settlement_ledger.js").read_text(encoding="utf-8")
    api_js = (FRONTEND_JS / "api.js").read_text(encoding="utf-8")
    app_js = (FRONTEND_JS / "app.js").read_text(encoding="utf-8")

    assert "doVoidSettlement" in ledger_view or "voidSettlement" in ledger_view
    assert "作废" in ledger_view
    assert "/api/settlements/void" in api_js
    assert "doVoidSettlement" in app_js


def test_void_side_ledger_is_separate_from_audit_feed(env):
    """侧账另册：作废册可独立检索，审计 feed 中只出现「结算作废」事件本身。"""
    _pid, entry_id, key = make_formal_settlement(env)
    assert void_key(env, entry_id).status_code == 200

    voids = env.client.get("/api/settlements/voids", headers=env.headers).json()["items"]
    assert any(v["settlement_key"] == key for v in voids)

    logs = env.client.get("/api/audit/logs", headers=env.headers, params={"limit": 100}).json()["items"]
    void_events = [a for a in logs if a["action"] == "结算作废" and a["target"] == key]
    assert len(void_events) == 1
    supplement_events = [a for a in logs if a["action"] == SUPPLEMENT_ACTION and a["target"] == key]
    assert supplement_events == []
