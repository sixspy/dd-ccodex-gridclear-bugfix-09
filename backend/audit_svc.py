"""出清台审计：按动作分组检索、时段留痕，以及 gridclear-bugfix-09 审计补记。

补记写口采用「落库甲写法」：作废态核验与审计补记在同一个 BEGIN IMMEDIATE
事务内完成，并原子抢「作废补记卡位」；结算已作废则整笔事务失败回滚，
正式补记区无新行、补记审计痕无新行、卡位无残留。读侧对引用作废键的
补记/补记日志统一判定 ``voided_blocked / effective=false``，防止操作
审计页把脏补记显示成有效（mirage 假通）。
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from auth import AuthHeader, require_dispatcher, require_user
from db import (
    SUPPLEMENT_ACTION,
    connect,
    now_iso,
    parse_settlement_key,
    settlement_key_for_entry,
    void_card_key,
    write_audit,
)

router = APIRouter(tags=["audit"])

_CLEARING_ACTIONS = frozenset(
    {
        "关申报闸",
        "跑出清",
        "封存出清快照",
        "正式结算入账",
        "草案升正",
        "阻塞锁定",
        "正式偏差考核",
        "结算作废",
        SUPPLEMENT_ACTION,
    }
)


class SupplementIn(BaseModel):
    settlement_key: str | None = None
    entry_id: int | None = None
    note: str = ""
    content: str | None = None  # note 的兼容别名


def _rows_to_items(rows) -> list[dict]:
    out = []
    for r in rows:
        item = dict(r)
        if item.get("detail_json"):
            # 保持 JSON 字符串，由前端按需解析
            pass
        out.append(item)
    return out


def _void_key_set(conn, keys: set[str]) -> set[str]:
    """批量查哪些结算键已在作废侧账在册。"""
    keys = {k for k in keys if k}
    if not keys:
        return set()
    placeholders = ",".join("?" * len(keys))
    rows = conn.execute(
        f"SELECT settlement_key FROM settlement_voids WHERE settlement_key IN ({placeholders})",
        tuple(keys),
    ).fetchall()
    return {r["settlement_key"] for r in rows}


def _annotate_supplement_logs(conn, items: list[dict]) -> None:
    """操作审计 feed 守卫：审计补记行若挂作废键，必须判失效而非有效。"""
    targets = {
        it.get("target")
        for it in items
        if it.get("action") == SUPPLEMENT_ACTION and it.get("target")
    }
    voided = _void_key_set(conn, targets)
    for it in items:
        if it.get("action") != SUPPLEMENT_ACTION or not it.get("target"):
            continue
        if it["target"] in voided:
            it["key_voided"] = 1
            it["effective"] = False
            it["display_state"] = "voided_blocked"
        else:
            it["key_voided"] = 0
            it["effective"] = True
            it["display_state"] = "effective"


def _resolve_supplement_key(body: SupplementIn) -> tuple[str, int]:
    entry_id = body.entry_id
    if entry_id is None and body.settlement_key:
        entry_id = parse_settlement_key(body.settlement_key)
        if entry_id is None:
            raise HTTPException(
                400, "settlement_key 须形如 settlement:<结算流水id>"
            )
    if entry_id is None:
        raise HTTPException(400, "须提供 entry_id 或 settlement_key")
    return settlement_key_for_entry(int(entry_id)), int(entry_id)


@router.get("/api/audit/supplements")
def list_supplements(
    authorization: AuthHeader,
    settlement_key: str | None = None,
    include_voided: bool = Query(False),
    limit: int = Query(100, ge=1, le=300),
):
    """审计补记正式区检索。

    默认只返回未挂作废键的有效补记（补强核对零九：作废键搜空）；
    ``include_voided=true`` 时连旧脏/回溯失效行一起返回，但每行带
    ``display_state='voided_blocked'`` 与 ``effective=false``。
    """
    require_user(authorization)
    clauses: list[str] = []
    params: list = []
    if settlement_key and settlement_key.strip():
        clauses.append("s.settlement_key=?")
        params.append(settlement_key.strip())
    if not include_voided:
        clauses.append("v.settlement_key IS NULL")
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = f"""
        SELECT s.*,
               CASE WHEN v.settlement_key IS NOT NULL THEN 1 ELSE 0 END AS key_voided,
               CASE WHEN v.settlement_key IS NOT NULL
                    THEN 'voided_blocked' ELSE 'effective' END AS display_state
        FROM audit_supplements s
        LEFT JOIN settlement_voids v ON v.settlement_key = s.settlement_key
        {where}
        ORDER BY s.id DESC LIMIT ?
    """
    params.append(limit)
    with connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    items = []
    for r in rows:
        item = dict(r)
        item["effective"] = item["key_voided"] == 0
        items.append(item)
    return {
        "items": items,
        "filter": {
            "settlement_key": settlement_key,
            "include_voided": bool(include_voided),
        },
    }


@router.post("/api/audit/supplements")
def create_supplement(body: SupplementIn, authorization: AuthHeader):
    """对结算键挂审计补记（gridclear-bugfix-09 修复写口）。

    甲写法：作废态核验、卡位占用、补记落行、补记审计痕在同一事务；
    结算已作废（侧账在册）即 409 且整笔回滚，正式补记无新行。
    """
    user = require_dispatcher(authorization)
    note = (body.note or body.content or "").strip()
    if not note:
        raise HTTPException(400, "审计补记内容不能为空")
    key, entry_id = _resolve_supplement_key(body)

    with connect() as conn:
        # 立即取得 RESERVED 写锁：与结算作废事务及其他补记事务串行化
        conn.execute("BEGIN IMMEDIATE")

        entry = conn.execute(
            "SELECT id, period_id, unit_code, entry_kind "
            "FROM settlement_entries WHERE id=?",
            (entry_id,),
        ).fetchone()
        if not entry:
            raise HTTPException(404, f"结算键 {key} 不存在")

        # —— 作废态核验（与补记键同事务，拒绝点）——
        voided = conn.execute(
            "SELECT voided_at, voided_by FROM settlement_voids "
            "WHERE settlement_key=?",
            (key,),
        ).fetchone()
        if voided:
            raise HTTPException(
                409,
                f"结算 {key} 已作废（{voided['voided_at']} 由 {voided['voided_by']} "
                f"记入作废侧账），禁止再挂审计补记",
            )

        # —— 抢「作废补记卡位」：原子插卡，claim_token 唯一标识本次占用 ——
        card_key = void_card_key(key)
        claim_token = uuid.uuid4().hex
        conn.execute(
            """INSERT INTO supplement_cards(
                   card_key, settlement_key, holder, claim_token, claimed_at)
               VALUES (?,?,?,?,?)""",
            (card_key, key, user, claim_token, now_iso()),
        )

        supplement_key = f"audit-supplement:{uuid.uuid4().hex[:12]}"
        cur = conn.execute(
            """INSERT INTO audit_supplements(
                   supplement_key, settlement_key, entry_id, period_id, note,
                   status, created_by, created_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (
                supplement_key,
                key,
                entry["id"],
                entry["period_id"],
                note,
                "formal",
                user,
                now_iso(),
            ),
        )
        supplement_id = cur.lastrowid
        write_audit(
            conn,
            user,
            SUPPLEMENT_ACTION,
            key,
            {
                "supplement_id": supplement_id,
                "supplement_key": supplement_key,
                "note": note,
            },
        )
        # 释卡与落补记同一事务提交：卡位只保护临界区，用后即释、无残留
        conn.execute(
            "DELETE FROM supplement_cards WHERE card_key=? AND claim_token=?",
            (card_key, claim_token),
        )
        conn.commit()

    return {
        "id": supplement_id,
        "supplement_key": supplement_key,
        "settlement_key": key,
        "entry_id": entry_id,
        "status": "formal",
        "effective": True,
        "display_state": "effective",
    }


@router.get("/api/audit/logs")
def audit_logs(
    authorization: AuthHeader,
    limit: int = Query(80, ge=1, le=300),
    action: str | None = None,
    actor: str | None = None,
):
    require_user(authorization)
    clauses = ["1=1"]
    params: list = []
    if action:
        clauses.append("action=?")
        params.append(action)
    if actor:
        clauses.append("actor=?")
        params.append(actor)
    sql = (
        "SELECT * FROM audit_logs WHERE "
        + " AND ".join(clauses)
        + " ORDER BY id DESC LIMIT ?"
    )
    params.append(limit)
    with connect() as conn:
        rows = conn.execute(sql, params).fetchall()
        items = _rows_to_items(rows)
        # gridclear-bugfix-09 读侧守卫：作废键上的补记日志不得显示成有效
        _annotate_supplement_logs(conn, items)
    return {"items": items, "filter": {"action": action, "actor": actor}}


@router.get("/api/audit/history")
def change_history(authorization: AuthHeader, table: str | None = None, limit: int = 80):
    require_user(authorization)
    limit = max(1, min(limit, 300))
    with connect() as conn:
        if table:
            rows = conn.execute(
                """SELECT * FROM change_history WHERE table_name=?
                   ORDER BY id DESC LIMIT ?""",
                (table, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM change_history ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
    return {"items": _rows_to_items(rows), "table": table}


@router.get("/api/audit/clearing_summary")
def clearing_action_summary(authorization: AuthHeader, trade_date: str | None = None):
    """按出清相关动作聚合，供监察页快速浏览。"""
    require_user(authorization)
    with connect() as conn:
        if trade_date:
            periods = conn.execute(
                """SELECT dp.id FROM delivery_periods dp
                   JOIN market_days md ON md.id=dp.market_day_id
                   WHERE md.trade_date=?""",
                (trade_date,),
            ).fetchall()
            if not periods:
                raise HTTPException(404, "交易日无时段")
            period_ids = tuple(p["id"] for p in periods)
            placeholders = ",".join("?" * len(period_ids))
            rows = conn.execute(
                f"""SELECT action, COUNT(*) cnt FROM audit_logs
                    WHERE action IN ({",".join("?"*len(_CLEARING_ACTIONS))})
                    AND (target LIKE 'period:%' AND CAST(substr(target,8) AS INTEGER) IN ({placeholders}))
                    GROUP BY action ORDER BY cnt DESC""",
                (*_CLEARING_ACTIONS, *period_ids),
            ).fetchall()
        else:
            rows = conn.execute(
                f"""SELECT action, COUNT(*) cnt FROM audit_logs
                    WHERE action IN ({",".join("?"*len(_CLEARING_ACTIONS))})
                    GROUP BY action ORDER BY cnt DESC""",
                tuple(_CLEARING_ACTIONS),
            ).fetchall()
    return {"items": [dict(r) for r in rows], "trade_date": trade_date}