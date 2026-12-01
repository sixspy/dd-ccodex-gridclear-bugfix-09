"""偏差考核：正式入账须先有阻塞锁。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from auth import AuthHeader, require_dispatcher
from db import congestion_is_locked, connect, now_iso, write_audit

router = APIRouter(tags=["imbalance"])


class AssessFormalIn(BaseModel):
    period_id: int
    assessed_mwh: float
    penalty_yuan: float


class AssessDraftIn(BaseModel):
    period_id: int
    assessed_mwh: float
    penalty_yuan: float


@router.get("/api/imbalance/list")
def list_assessments(authorization: AuthHeader):
    from auth import require_user

    require_user(authorization)
    with connect() as conn:
        rows = conn.execute(
            """SELECT ia.*, dp.period_code, md.trade_date
               FROM imbalance_assessments ia
               JOIN delivery_periods dp ON dp.id=ia.period_id
               JOIN market_days md ON md.id=dp.market_day_id
               ORDER BY ia.id DESC"""
        ).fetchall()
    return {"items": [dict(r) for r in rows]}


@router.post("/api/imbalance/draft")
def assess_draft(body: AssessDraftIn, authorization: AuthHeader):
    user = require_dispatcher(authorization)
    with connect() as conn:
        cur = conn.execute(
            """INSERT INTO imbalance_assessments(period_id,assessed_mwh,penalty_yuan,
               assessment_kind,created_at,created_by)
               VALUES (?,?,?,?,?,?)""",
            (
                body.period_id,
                body.assessed_mwh,
                body.penalty_yuan,
                "draft",
                now_iso(),
                user,
            ),
        )
        write_audit(conn, user, "考核草案", f"period:{body.period_id}", {})
        conn.commit()
    return {"id": cur.lastrowid, "assessment_kind": "draft"}


@router.post("/api/imbalance/assess_formal")
def assess_formal(body: AssessFormalIn, authorization: AuthHeader):
    user = require_dispatcher(authorization)
    with connect() as conn:
        if not congestion_is_locked(conn, body.period_id):
            raise HTTPException(409, "阻塞段未锁定，禁止正式偏差考核入账")
        cur = conn.execute(
            """INSERT INTO imbalance_assessments(period_id,assessed_mwh,penalty_yuan,
               assessment_kind,created_at,created_by)
               VALUES (?,?,?,?,?,?)""",
            (
                body.period_id,
                body.assessed_mwh,
                body.penalty_yuan,
                "formal",
                now_iso(),
                user,
            ),
        )
        write_audit(conn, user, "正式偏差考核", f"period:{body.period_id}", {})
        conn.commit()
    return {"id": cur.lastrowid, "assessment_kind": "formal"}