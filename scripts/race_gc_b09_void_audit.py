#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gridclear-bugfix-09 审计并发脚本：并发双请求抢「作废补记卡位」。

用途
----
对「结算已作废、仍试图挂审计补记」的缺陷做真实 HTTP 争用复现/回归：

1. 登录出清调度，走 关闸→正式出清→封存→正式结算入账 链，取最新正式结算键
   ``settlement:<id>`` 并调用作废入口写入作废侧账；
2. 先发 **并发双请求**（Barrier(2) 同刻释放）抢同一卡位，钉死“双成”；
3. 再发 ``--total``（默认 120，>110）个并发请求重压同一作废键；
4. 读侧核验：默认补记检索对该键搜空、作废侧账在册。

正确行为（甲写法）：所有补记请求均 409（作废态核验与补记同事务拒绝），
正式补记 0 行、补记审计痕 0 行、卡位无残留；脚本以退出码 0 报告通过。

用法
----
    # 对已起栈（本地 uvicorn :8000 或 docker :12534）压测：
    python scripts/race_gc_b09_void_audit.py --base-url http://127.0.0.1:8000
    python scripts/race_gc_b09_void_audit.py --base-url http://127.0.0.1:12534

    # 零依赖自举：临时库 + 线程内 uvicorn 跑完整场景（CI/自检）：
    python scripts/race_gc_b09_void_audit.py --selfcheck

环境变量 ``GRIDCLEAR_BASE_URL`` 可覆盖默认地址。
"""
from __future__ import annotations

import argparse
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

DEFAULT_BASE_URL = os.environ.get("GRIDCLEAR_BASE_URL", "http://127.0.0.1:8000")
RACE_TOTAL = 120  # 大于 110：重压抢卡位
DUAL_TOTAL = 2
REQUEST_TIMEOUT = 60.0


def log(msg: str) -> None:
    print(f"[race-b09] {msg}", flush=True)


def free_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def wait_health(base_url: str, timeout: float = 30.0) -> None:
    deadline = time.time() + timeout
    last_err = None
    while time.time() < deadline:
        try:
            r = httpx.get(base_url + "/api/health", timeout=3)
            if r.status_code == 200:
                return
        except Exception as exc:  # 服务还没起来
            last_err = exc
        time.sleep(0.2)
    raise RuntimeError(f"服务健康检查失败: {base_url} ({last_err!r})")


def login_headers(client: httpx.Client) -> dict:
    r = client.post(
        "/api/login",
        json={"username": "dispatcher", "password": "grid123"},
        timeout=15,
    )
    r.raise_for_status()
    token = r.json()["token"]
    return {"Authorization": f"Bearer {token}"}


def build_voided_key(client: httpx.Client, headers: dict) -> str:
    """造夹具：正式结算 -> 作废，返回作废结算键。"""
    periods = client.get("/api/market/periods", headers=headers, timeout=15).json()["items"]
    if not periods:
        raise RuntimeError("种子数据无交割时段")
    pid = periods[0]["id"]

    close = client.post(f"/api/gates/{pid}/close", headers=headers, timeout=15)
    if close.status_code == 409 and "已关闭" in close.text:
        log(f"时段 {pid} 申报闸此前已关闭，继续")
    else:
        close.raise_for_status()

    run = client.post(
        "/api/clearings/run",
        headers=headers,
        json={"period_id": pid, "run_mode": "formal"},
        timeout=30,
    )
    run.raise_for_status()
    snapshot_id = run.json()["snapshot_id"]

    seal = client.post(f"/api/snapshots/{snapshot_id}/seal", headers=headers, timeout=15)
    seal.raise_for_status()

    post = client.post(
        "/api/settlements/post_formal",
        headers=headers,
        json={"period_id": pid},
        timeout=30,
    )
    post.raise_for_status()

    ledger = client.get("/api/settlements/ledger", headers=headers, timeout=15).json()["items"]
    formal = [
        row for row in ledger if row["period_id"] == pid and row["entry_kind"] == "formal"
    ]
    if not formal:
        raise RuntimeError("正式结算链后未找到 formal 流水行")
    entry_id = formal[0]["id"]  # ledger 按 id DESC
    key = f"settlement:{entry_id}"

    voided = client.post(
        "/api/settlements/void",
        headers=headers,
        json={"entry_id": entry_id, "reason": "race_gc_b09_void_audit 并发夹具作废"},
        timeout=15,
    )
    voided.raise_for_status()
    log(f"夹具就绪：正式结算 {key} 已作废入侧账")
    return key


def _one_request(base_url: str, headers: dict, key: str, barrier, idx: int) -> dict:
    barrier.wait(timeout=60)
    try:
        r = httpx.post(
            base_url + "/api/audit/supplements",
            headers=headers,
            json={"settlement_key": key, "note": f"race-b09-补记-{idx:03d}"},
            timeout=REQUEST_TIMEOUT,
        )
        return {"idx": idx, "status": r.status_code, "ok": r.status_code == 200,
                "detail": _safe_detail(r)}
    except Exception as exc:
        return {"idx": idx, "status": 0, "ok": False, "error": repr(exc)}


def _safe_detail(resp: httpx.Response) -> str:
    try:
        return str(resp.json().get("detail", ""))[:120]
    except Exception:
        return resp.text[:120]


def fire_race(base_url: str, headers: dict, key: str, total: int, tag: str) -> dict:
    """total 个线程在 Barrier 后同刻发起补记，返回统计。"""
    barrier = threading.Barrier(total)
    results: list[dict | None] = [None] * total

    def worker(i: int) -> None:
        results[i] = _one_request(base_url, headers, key, barrier, i)

    threads = [
        threading.Thread(target=worker, args=(i,), name=f"race-{tag}-{i}", daemon=True)
        for i in range(total)
    ]
    started = time.time()
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)
    elapsed = time.time() - started
    rows = [r for r in results if r is not None]
    stats = {
        "tag": tag,
        "total": total,
        "completed": len(rows),
        "success": sum(1 for r in rows if r["ok"]),
        "rejected_409": sum(1 for r in rows if r["status"] == 409),
        "non_409": [r for r in rows if r["status"] not in (200, 409)],
        "elapsed_s": round(elapsed, 2),
        "sample_detail": next((r.get("detail") for r in rows if r.get("detail")), ""),
    }
    log(
        f"[{tag}] 并发 {stats['total']} 完成 {stats['completed']} 用时 {stats['elapsed_s']}s "
        f"双成/成功={stats['success']} 409拒绝={stats['rejected_409']} "
        f"异常={len(stats['non_409'])}"
    )
    if stats["sample_detail"]:
        log(f"[{tag}] 拒绝样例: {stats['sample_detail']}")
    return stats


def verify_reads(client: httpx.Client, headers: dict, key: str) -> list[str]:
    """读侧补强核对：作废键在补记检索里搜空，侧账在册。"""
    problems: list[str] = []
    search = client.get(
        "/api/audit/supplements", headers=headers, params={"settlement_key": key}, timeout=15
    )
    search.raise_for_status()
    items = search.json().get("items", [])
    if items:
        problems.append(f"默认补记检索作废键 {key} 命中 {len(items)} 行（必须搜空）")

    incl = client.get(
        "/api/audit/supplements",
        headers=headers,
        params={"settlement_key": key, "include_voided": "true"},
        timeout=15,
    ).json().get("items", [])
    effective_dirty = [r for r in incl if r.get("effective") is True]
    if effective_dirty:
        problems.append(f"include_voided 视图仍有 {len(effective_dirty)} 行被判有效（假通）")

    voids = client.get("/api/settlements/voids", headers=headers, timeout=15).json()["items"]
    if not any(v.get("settlement_key") == key for v in voids):
        problems.append(f"作废侧账 settlement_voids 查无 {key}（侧账另册失败）")

    logs = client.get(
        "/api/audit/logs", headers=headers,
        params={"action": "审计补记", "limit": 300}, timeout=15,
    ).json()["items"]
    dirty_logs = [a for a in logs if a.get("target") == key and a.get("display_state") != "voided_blocked"]
    if dirty_logs:
        problems.append(f"操作审计 feed 中 {key} 的补记日志未被标 voided_blocked: {len(dirty_logs)} 条")
    return problems


def run_http(base_url: str, total: int) -> bool:
    wait_health(base_url)
    with httpx.Client(base_url=base_url, timeout=30) as client:
        headers = login_headers(client)
        key = build_voided_key(client, headers)

        dual = fire_race(base_url, headers, key, DUAL_TOTAL, "dual")
        stress = fire_race(base_url, headers, key, total, "stress")

        problems = verify_reads(client, headers, key)

    ok = (
        dual["success"] == 0
        and dual["rejected_409"] == DUAL_TOTAL
        and not dual["non_409"]
        and stress["success"] == 0
        and stress["rejected_409"] == total
        and not stress["non_409"]
        and not problems
    )
    log("=" * 64)
    log(f"结算键: {key}")
    log(f"双请求抢卡位: 成功={dual['success']}（必须 0，禁止双成）")
    log(f"{total} 并发重压: 成功={stress['success']}（必须 0），409={stress['rejected_409']}")
    for p in problems:
        log(f"读侧核对问题: {p}")
    if ok:
        log("PASS: 作废补记卡位争用无双成；作废键在审计补记中搜空；页面读侧无假通。")
    else:
        log("FAIL: 作废补记卡位存在双成/脏键/假通，请检查同事务拒绝与卡位实现。")
    return ok


def run_selfcheck(total: int) -> bool:
    """自举临时库 + 线程内 uvicorn，无需外部栈即可验证。"""
    import db as db_module
    from app import app
    from db import init_db
    import uvicorn

    tmpdir = Path(tempfile.mkdtemp(prefix="gc_b09_race_script_"))
    db_path = tmpdir / "race_selfcheck.db"
    original = db_module.DB_PATH
    db_module.DB_PATH = str(db_path)
    init_db()
    port = free_port()
    config = uvicorn.Config(
        app, host="127.0.0.1", port=port, log_level="error", lifespan="off"
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="gc-b09-script-uvicorn", daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{port}"
    try:
        return run_http(base_url, total)
    finally:
        server.should_exit = True
        thread.join(timeout=15)
        db_module.DB_PATH = original


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="gridclear-bugfix-09 作废补记卡位并发争用脚本"
    )
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help="目标栈地址（默认 %(default)s）")
    parser.add_argument("--total", type=int, default=RACE_TOTAL, help="重压并发请求数（默认 120，>110）")
    parser.add_argument("--selfcheck", action="store_true", help="自举临时库与 in-process 服务")
    args = parser.parse_args(argv)

    if args.total < DUAL_TOTAL:
        parser.error("--total 至少为 2")
    try:
        ok = run_selfcheck(args.total) if args.selfcheck else run_http(args.base_url, args.total)
    except Exception as exc:
        log(f"脚本执行异常: {type(exc).__name__}: {exc}")
        return 2
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
