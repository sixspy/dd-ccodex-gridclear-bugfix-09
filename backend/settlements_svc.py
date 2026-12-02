"""结算流水：正式须已封存快照；支持草案与升正；gridclear-bugfix-09 支持结算作废侧账。"""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from auth import AuthHeader, require_dispatcher
from db import (
    SETTLEMENT_KEY_PREFIX,
    SETTLEMENT_VOID_ACTION,
    connect,
    now_iso,
    parse_settlement_key,
    settlement_key_for_entry,
    sealed_snapshot_for_period,
    write_audit,
)

router = APIRouter(tags=["settlements"])


class FormalPostIn(BaseModel):
    period_id: int


class DraftIn(BaseModel):
    period_id: int
    unit_code: str
    energy_mwh: float
    price_yuan_mwh: float


class PromoteIn(BaseModel):
    period_id: int


class VoidSettlementIn(BaseModel):
    entry_id: int | None = None
    settlement_key: str | None = None
    reason: str = "结算作废"


class VoidReasonIn(BaseModel):
    reason: str = "结算作废"


def _amount(energy: float, price: float) -> float:
    return round(energy * price, 2)


@router.get("/api/settlements/ledger")
def ledger(authorization: AuthHeader):
    from auth import require_user

    require_user(authorization)
    with connect() as conn:
        rows = conn.execute(
            """SELECT se.*, dp.period_code, md.trade_date,
                      CASE WHEN v.settlement_key IS NOT NULL THEN 1 ELSE 0 END AS voided,
                      v.void_reason, v.voided_by, v.voided_at
               FROM settlement_entries se
               JOIN delivery_periods dp ON dp.id=se.period_id
               JOIN market_days md ON md.id=dp.market_day_id
               LEFT JOIN settlement_voids v
                      ON v.settlement_key = ? || se.id
               ORDER BY se.id DESC LIMIT 200""",
            (SETTLEMENT_KEY_PREFIX,),
        ).fetchall()
    return {"items": [dict(r) for r in rows]}


@router.get("/api/settlements/voids")
def list_voids(authorization: AuthHeader):
    """作废侧账另册检索：gridclear-bugfix-09。"""
    from auth import require_user

    require_user(authorization)
    with connect() as conn:
        rows = conn.execute(
            """SELECT v.settlement_key, v.entry_id, v.period_id, v.unit_code,
                      v.void_reason, v.voided_by, v.voided_at,
                      dp.period_code, md.trade_date
               FROM settlement_voids v
               LEFT JOIN delivery_periods dp ON dp.id=v.period_id
               LEFT JOIN market_days md ON md.id=dp.market_day_id
               ORDER BY v.voided_at DESC, v.entry_id DESC"""
        ).fetchall()
    return {"items": [dict(r) for r in rows]}


@router.post("/api/settlements/draft")
def draft_settlement(body: DraftIn, authorization: AuthHeader):
    user = require_dispatcher(authorization)
    amt = _amount(body.energy_mwh, body.price_yuan_mwh)
    with connect() as conn:
        if not conn.execute(
            "SELECT id FROM delivery_periods WHERE id=?", (body.period_id,)
        ).fetchone():
            raise HTTPException(404, "交割时段不存在")
        cur = conn.execute(
            """INSERT INTO settlement_entries(period_id,unit_code,energy_mwh,price_yuan_mwh,
               amount_yuan,entry_kind,snapshot_id,created_at,created_by)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (
                body.period_id,
                body.unit_code,
                body.energy_mwh,
                body.price_yuan_mwh,
                amt,
                "draft",
                None,
                now_iso(),
                user,
            ),
        )
        write_audit(conn, user, "结算草案", f"period:{body.period_id}", {"id": cur.lastrowid})
        conn.commit()
    return {"id": cur.lastrowid, "entry_kind": "draft", "amount_yuan": amt}


@router.post("/api/settlements/promote")
def promote_drafts(body: PromoteIn, authorization: AuthHeader):
    user = require_dispatcher(authorization)
    with connect() as conn:
        sealed = sealed_snapshot_for_period(conn, body.period_id)
        if not sealed:
            raise HTTPException(409, "无已封存出清快照，不可升正")
        drafts = conn.execute(
            """SELECT id, unit_code, energy_mwh, price_yuan_mwh, amount_yuan
               FROM settlement_entries WHERE period_id=? AND entry_kind='draft'""",
            (body.period_id,),
        ).fetchall()
        if not drafts:
            raise HTTPException(404, "无可升正草案")
        promoted = 0
        for d in drafts:
            conn.execute(
                """UPDATE settlement_entries SET entry_kind='formal', snapshot_id=?, created_by=?
                   WHERE id=?""",
                (sealed["id"], user, d["id"]),
            )
            promoted += 1
        write_audit(
            conn,
            user,
            "草案升正",
            f"period:{body.period_id}",
            {"count": promoted, "snapshot_id": sealed["id"]},
        )
        conn.commit()
    return {"promoted": promoted, "snapshot_id": sealed["id"]}


@router.post("/api/settlements/post_formal")
def post_formal(body: FormalPostIn, authorization: AuthHeader):
    user = require_dispatcher(authorization)
    with connect() as conn:
        sealed = sealed_snapshot_for_period(conn, body.period_id)
        if not sealed:
            raise HTTPException(409, "未封存边际出清快照，禁止正式结算回写")

        before = conn.execute(
            """SELECT COUNT(*) c, COALESCE(SUM(energy_mwh),0) e
               FROM settlement_entries WHERE period_id=? AND entry_kind='formal'""",
            (body.period_id,),
        ).fetchone()

        detail = json.loads(sealed["detail_json"])
        slices = detail.get("slices") or []
        if not slices:
            raise HTTPException(400, "封存快照无出清段")

        inserted = 0
        for sl in slices:
            energy = float(sl["cleared_mwh"])
            price = float(sealed["marginal_price"])
            conn.execute(
                """INSERT INTO settlement_entries(period_id,unit_code,energy_mwh,price_yuan_mwh,
                   amount_yuan,entry_kind,snapshot_id,created_at,created_by)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    body.period_id,
                    sl["unit_code"],
                    energy,
                    price,
                    _amount(energy, price),
                    "formal",
                    sealed["id"],
                    now_iso(),
                    user,
                ),
            )
            inserted += 1

        after = conn.execute(
            """SELECT COUNT(*) c, COALESCE(SUM(energy_mwh),0) e
               FROM settlement_entries WHERE period_id=? AND entry_kind='formal'""",
            (body.period_id,),
        ).fetchone()

        write_audit(
            conn,
            user,
            "正式结算入账",
            f"period:{body.period_id}",
            {"inserted": inserted, "snapshot_id": sealed["id"]},
        )
        conn.commit()

    return {
        "inserted": inserted,
        "formal_rows_before": before["c"],
        "formal_rows_after": after["c"],
        "formal_mwh_before": before["e"],
        "formal_mwh_after": after["e"],
        "snapshot_id": sealed["id"],
    }


# ---------------------------------------------------------------------------
# gridclear-bugfix-09：结算作废（侧账另册）
#
# 作废事实写入独立的 settlement_voids 侧账，并同事务留「结算作废」审计痕。
# 审计补记写口（audit_svc.create_supplement）在同一类 BEGIN IMMEDIATE 事务里
# 核验该侧账：在册即整笔失败回滚，正式补记无新行 —— 作废态与补记键同事务拒绝。
# ---------------------------------------------------------------------------
def void_entry(entry_id: int, reason: str, user: str) -> dict:
    reason = (reason or "结算作废").strip() or "结算作废"
    with connect() as conn:
        # 立即取写锁，与补记事务的卡位临界区串行化
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """SELECT id, period_id, unit_code, entry_kind
               FROM settlement_entries WHERE id=?""",
            (entry_id,),
        ).fetchone()
        if not row:
            raise HTTPException(404, f"结算流水不存在: {settlement_key_for_entry(entry_id)}")
        key = settlement_key_for_entry(row["id"])
        if row["entry_kind"] != "formal":
            raise HTTPException(
                409,
                f"仅正式结算可作废，当前条目性质为 {row['entry_kind']}",
            )
        dup = conn.execute(
            "SELECT settlement_key FROM settlement_voids WHERE settlement_key=?",
            (key,),
        ).fetchone()
        if dup:
            raise HTTPException(409, f"结算 {key} 已作废，不可重复作废")

        voided_at = now_iso()
        conn.execute(
            """INSERT INTO settlement_voids(settlement_key,entry_id,period_id,unit_code,
                   void_reason,voided_by,voided_at)
               VALUES (?,?,?,?,?,?,?)""",
            (
                key,
                row["id"],
                row["period_id"],
                row["unit_code"],
                reason,
                user,
                voided_at,
            ),
        )
        write_audit(
            conn,
            user,
            SETTLEMENT_VOID_ACTION,
            key,
            {"entry_id": row["id"], "period_id": row["period_id"], "reason": reason},
        )
        conn.commit()

    return {
        "settlement_key": key,
        "entry_id": row["id"],
        "period_id": row["period_id"],
        "voided": True,
        "void_reason": reason,
        "voided_by": user,
        "voided_at": voided_at,
    }


@router.post("/api/settlements/void")
def void_settlement(body: VoidSettlementIn, authorization: AuthHeader):
    """按 entry_id 或 settlement_key 作废正式结算（主入口）。"""
    user = require_dispatcher(authorization)
    entry_id = body.entry_id
    if entry_id is None and body.settlement_key:
        entry_id = parse_settlement_key(body.settlement_key)
    if entry_id is None:
        raise HTTPException(400, "须提供 entry_id 或合法 settlement_key（settlement:<id>）")
    return void_entry(int(entry_id), body.reason or "结算作废", user)


@router.post("/api/settlements/{entry_id}/void")
def void_settlement_by_path(
    entry_id: int,
    authorization: AuthHeader,
    body: VoidReasonIn | None = None,
):
    """路径式作废入口，与 /api/settlements/void 等价。"""
    user = require_dispatcher(authorization)
    reason = body.reason if body and body.reason else "结算作废"
    return void_entry(entry_id, reason, user)