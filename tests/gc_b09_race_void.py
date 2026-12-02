# -*- coding: utf-8 -*-
"""gridclear-bugfix-09 争用失败测：抢「作废补记卡位」不得双成。

场景夹具「作废结算仍被审计补记」的并发面：
    结算已作废（settlement_voids 侧账在册）-> 多个请求同时抢
    「作废补记卡位:settlement:<id>」发起审计补记。

旧写法（作废核验与补记插入不在同一事务、卡位 check-then-insert 非原子）
下，两个并发请求会同时穿过核验、各自落一条正式补记 —— 即“双成”，
作废键被审计链重新唤活。

本文件用**真实 HTTP 并发**（守护线程内起 uvicorn + httpx + Barrier）：
- ``test_race_dual_requests_void_slot``：Barrier(2) 并发双请求抢卡位，
  断言绝无双成（两个都必须 409，补记 0 行、卡位 0 残留）；
- ``test_race_gc_b09_void_audit``：同名主争用测，128（>110）个请求
  同时抢同一作废键卡位，断言全部拒绝且库内无任何脏行；
- ``test_race_live_key_all_supplements_land``：对照，有效键并发补记
  必须全部落正，证明卡位串行化不会误杀合法写。

``race_gc_b09_void_audit()`` 同时是可独立运行的争用场景入口
（``python tests/gc_b09_race_void.py``），与
``scripts/race_gc_b09_void_audit.py`` 的 HTTP 双请求压测互为表里。
任何用例都不得 skip。
"""
from __future__ import annotations

import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import uvicorn

_BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

import db as db_module
from app import app
from db import connect, init_db

RACE_TOTAL = 128  # 大于 110：重压抢卡位
DUAL_TOTAL = 2
SUPPLEMENT_ACTION = "审计补记"


# ---------------------------------------------------------------------------
# 真实 in-process HTTP 服务（线程内 uvicorn，临时库）
# ---------------------------------------------------------------------------
def _free_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class RaceServer:
    """在守护线程里跑 uvicorn，供 httpx 发真实并发请求。"""

    def __init__(self, db_path: Path):
        self._original_db_path = db_module.DB_PATH
        db_module.DB_PATH = str(db_path)
        init_db()
        self.port = _free_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        config = uvicorn.Config(
            app,
            host="127.0.0.1",
            port=self.port,
            log_level="critical",
            lifespan="off",
        )
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(
            target=self.server.run, name="gc-b09-uvicorn", daemon=True
        )

    def __enter__(self) -> "RaceServer":
        self.thread.start()
        deadline = time.time() + 20
        while not self.server.started and time.time() < deadline:
            time.sleep(0.02)
        assert self.server.started, "race uvicorn 未能启动"
        health_deadline = time.time() + 20
        while time.time() < health_deadline:
            try:
                r = httpx.get(self.base_url + "/api/health", timeout=2)
                if r.status_code == 200:
                    break
            except Exception:
                time.sleep(0.05)
        else:  # pragma: no cover - 启动失败时给出明确信息
            raise AssertionError("race uvicorn /api/health 不可达")
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=15)
        db_module.DB_PATH = self._original_db_path

    def post(self, path: str, **kwargs):
        return httpx.post(self.base_url + path, timeout=30, **kwargs)

    def get(self, path: str, **kwargs):
        return httpx.get(self.base_url + path, timeout=30, **kwargs)


@pytest.fixture()
def race_env(tmp_path):
    server = RaceServer(tmp_path / "gc_b09_race.db")
    with server:
        token = server.post(
            "/api/login",
            json={"username": "dispatcher", "password": "grid123"},
        ).json()["token"]
        headers = {"Authorization": f"Bearer {token}"}
        yield SimpleNamespace(server=server, headers=headers)


def _period_id(server: RaceServer, headers: dict, period_index: int) -> int:
    periods = server.get("/api/market/periods", headers=headers).json()["items"]
    assert len(periods) > period_index, "种子时段不足"
    return periods[period_index]["id"]


def build_formal_key(server: RaceServer, headers: dict, period_index: int = 0):
    """走 关闸→正式出清→封存→正式入账 链，返回 (pid, entry_id, key)，不作废。"""
    pid = _period_id(server, headers, period_index)
    assert server.post(f"/api/gates/{pid}/close", headers=headers).status_code == 200
    run = server.post(
        "/api/clearings/run",
        headers=headers,
        json={"period_id": pid, "run_mode": "formal"},
    )
    assert run.status_code == 200, run.text
    snap_id = run.json()["snapshot_id"]
    assert server.post(f"/api/snapshots/{snap_id}/seal", headers=headers).status_code == 200
    post = server.post(
        "/api/settlements/post_formal", headers=headers, json={"period_id": pid}
    )
    assert post.status_code == 200, post.text
    ledger = server.get("/api/settlements/ledger", headers=headers).json()["items"]
    formal = [
        r for r in ledger if r["period_id"] == pid and r["entry_kind"] == "formal"
    ]
    assert formal, "正式结算链后须有 formal 行"
    entry_id = formal[0]["id"]
    return pid, entry_id, f"settlement:{entry_id}"


def build_voided_key(server: RaceServer, headers: dict, period_index: int = 0):
    """正式结算后再作废，返回 (pid, entry_id, void_key)。"""
    pid, entry_id, key = build_formal_key(server, headers, period_index)
    voided = server.post(
        "/api/settlements/void",
        headers=headers,
        json={"entry_id": entry_id, "reason": "race 卡位夹具：结算作废"},
    )
    assert voided.status_code == 200, voided.text
    return pid, entry_id, key


def _fire_supplement(base_url: str, key: str, headers: dict, barrier, idx: int) -> dict:
    barrier.wait(timeout=30)
    try:
        resp = httpx.post(
            base_url + "/api/audit/supplements",
            headers=headers,
            json={"settlement_key": key, "note": f"race-补记-{idx:03d}"},
            timeout=60,
        )
        return {"idx": idx, "status": resp.status_code, "success": resp.status_code == 200}
    except Exception as exc:  # 并发环境下连接异常也算未成功，但必须可见
        return {"idx": idx, "status": 0, "success": False, "error": repr(exc)}


def run_slot_race(server: RaceServer, headers: dict, key: str, total: int) -> dict:
    """让 total 个线程在 Barrier 后同时抢同一结算键的补记卡位。

    每个请求一个线程（而非固定小线程池），保证 Barrier(total) 的所有等待方
    都能同时到达并释放，制造真实的同刻争用。
    """
    barrier = threading.Barrier(total)
    results: list[dict | None] = [None] * total

    def worker(i: int) -> None:
        results[i] = _fire_supplement(server.base_url, key, headers, barrier, i)

    threads = [
        threading.Thread(target=worker, args=(i,), name=f"gc-b09-race-{i}")
        for i in range(total)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=90)
    results = [r for r in results if r is not None]
    return {
        "total": total,
        "completed": len(results),
        "success": sum(1 for r in results if r["success"]),
        "rejected_409": sum(1 for r in results if r["status"] == 409),
        "other": [r for r in results if r["status"] not in (200, 409)],
        "statuses": sorted(r["status"] for r in results),
        "results": results,
    }


def key_counts(key: str) -> dict:
    with connect() as conn:
        return {
            "supplements_key": conn.execute(
                "SELECT COUNT(*) c FROM audit_supplements WHERE settlement_key=?",
                (key,),
            ).fetchone()["c"],
            "supplements_all": conn.execute(
                "SELECT COUNT(*) c FROM audit_supplements"
            ).fetchone()["c"],
            "supplement_logs": conn.execute(
                "SELECT COUNT(*) c FROM audit_logs WHERE action=? AND target=?",
                (SUPPLEMENT_ACTION, key),
            ).fetchone()["c"],
            "cards_key": conn.execute(
                "SELECT COUNT(*) c FROM supplement_cards WHERE settlement_key=?",
                (key,),
            ).fetchone()["c"],
            "voids_key": conn.execute(
                "SELECT COUNT(*) c FROM settlement_voids WHERE settlement_key=?",
                (key,),
            ).fetchone()["c"],
        }


# ---------------------------------------------------------------------------
# pytest 用例（全部执行，禁止 skip）
# ---------------------------------------------------------------------------
def test_race_dual_requests_void_slot_no_double_success(race_env):
    """并发双请求抢作废补记卡位：禁止双成（旧 bug 下两个 200 + 两行脏补记）。"""
    server, headers = race_env.server, race_env.headers
    _pid, _eid, key = build_voided_key(server, headers, period_index=0)

    report = run_slot_race(server, headers, key, DUAL_TOTAL)
    assert report["total"] == 2
    # 双成是本测要钉死的缺陷症状：作废键上成功数必须为 0
    assert report["success"] == 0, report
    assert report["rejected_409"] == 2, report
    assert report["other"] == [], report

    counts = key_counts(key)
    assert counts["supplements_key"] == 0, counts
    assert counts["supplement_logs"] == 0, counts
    assert counts["cards_key"] == 0, counts
    assert counts["voids_key"] == 1, counts


def test_race_gc_b09_void_audit(race_env):
    """主争用测：128(>110) 并发抢同一作废补记卡位，全部同事务拒绝、库内搜空。"""
    server, headers = race_env.server, race_env.headers
    _pid, _eid, key = build_voided_key(server, headers, period_index=0)

    report = run_slot_race(server, headers, key, RACE_TOTAL)

    assert report["total"] == RACE_TOTAL
    # 任何一个 200 都意味着作废键被审计链重新唤活（双成/多成）
    assert report["success"] == 0, f"出现成功补记: {report['success']} 例"
    assert report["rejected_409"] == RACE_TOTAL, report
    assert report["other"] == [], report

    counts = key_counts(key)
    assert counts["supplements_key"] == 0, counts
    assert counts["supplements_all"] == 0, counts
    assert counts["supplement_logs"] == 0, counts
    assert counts["cards_key"] == 0, counts
    assert counts["voids_key"] == 1, counts

    # 读侧检索同样搜空
    search = httpx.get(
        server.base_url + "/api/audit/supplements",
        headers=headers,
        params={"settlement_key": key},
        timeout=10,
    ).json()
    assert search["items"] == []


def test_race_live_key_all_supplements_land(race_env):
    """对照：未作废结算键并发补记应全部落正，卡位串行化不得误杀合法写。"""
    server, headers = race_env.server, race_env.headers
    _pid, _eid, live_key = build_formal_key(server, headers, period_index=1)

    total = 16
    report = run_slot_race(server, headers, live_key, total)
    assert report["success"] == total, report
    assert report["rejected_409"] == 0, report
    with connect() as conn:
        n = conn.execute(
            "SELECT COUNT(*) c FROM audit_supplements WHERE settlement_key=?",
            (live_key,),
        ).fetchone()["c"]
        cards = conn.execute(
            "SELECT COUNT(*) c FROM supplement_cards WHERE settlement_key=?",
            (live_key,),
        ).fetchone()["c"]
    assert n == total
    assert cards == 0  # 卡位用后即释，无残留


# ---------------------------------------------------------------------------
# 可独立运行的同名争用场景（供 python tests/gc_b09_race_void.py 直接跑）
# ---------------------------------------------------------------------------
def race_gc_b09_void_audit(total: int = RACE_TOTAL) -> dict:
    """自举临时库 + in-process uvicorn 跑作废补记卡位争用，返回报告。"""
    original_path = db_module.DB_PATH
    tmpdir = tempfile.mkdtemp(prefix="gc_b09_race_")
    db_path = Path(tmpdir) / "race.db"
    db_module.DB_PATH = str(db_path)
    try:
        with RaceServer(db_path) as server:
            token = server.post(
                "/api/login",
                json={"username": "dispatcher", "password": "grid123"},
            ).json()["token"]
            headers = {"Authorization": f"Bearer {token}"}
            _pid, _eid, key = build_voided_key(server, headers)
            report = run_slot_race(server, headers, key, total)
            report["counts"] = key_counts(key)
            report["settlement_key"] = key
            return report
    finally:
        db_module.DB_PATH = original_path


if __name__ == "__main__":
    rep = race_gc_b09_void_audit()
    print("race_gc_b09_void_audit report:")
    for k in ("settlement_key", "total", "success", "rejected_409", "other"):
        print(f"  {k} = {rep[k]}")
    print(f"  counts = {rep['counts']}")
    if rep["success"] != 0 or rep["counts"]["supplements_key"] != 0:
        raise SystemExit(1)
    print("OK: 作废补记卡位争用无双成、无脏键")
