"""申报闸关闸：截止后禁止再改申报并允许正式出清。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from auth import AuthHeader, require_dispatcher
from db import connect, gate_is_closed, now_iso, write_audit, write_history

router = APIRouter(tags=["gates"])


@router.get("/api/gates")
def list_gates(authorization: AuthHeader):
    from auth import require_user

    require_user(authorization)
    with connect() as conn:
        rows = conn.execute(
            """SELECT gs.period_id, dp.period_code, md.trade_date, gs.state, gs.closed_by, gs.closed_at,
                      dp.demand_mwh, dp.hour_start, dp.hour_end
               FROM gate_states gs
               JOIN delivery_periods dp ON dp.id=gs.period_id
               JOIN market_days md ON md.id=dp.market_day_id
               ORDER BY md.trade_date, dp.hour_start"""
        ).fetchall()
    return {"items": [dict(r) for r in rows]}


@router.post("/api/gates/{period_id}/close")
def close_gate(period_id: int, authorization: AuthHeader):
    user = require_dispatcher(authorization)
    with connect() as conn:
        per = conn.execute(
            "SELECT id, gate_state FROM delivery_periods WHERE id=?", (period_id,)
        ).fetchone()
        if not per:
            raise HTTPException(404, "交割时段不存在")
        if gate_is_closed(conn, period_id):
            raise HTTPException(409, "申报闸已关闭")
        conn.execute(
            "UPDATE delivery_periods SET gate_state='closed' WHERE id=?",
            (period_id,),
        )
        conn.execute(
            """INSERT INTO gate_states(period_id,state,closed_by,closed_at)
               VALUES (?,?,?,?)
               ON CONFLICT(period_id) DO UPDATE SET state='closed', closed_by=excluded.closed_by,
                 closed_at=excluded.closed_at""",
            (period_id, "closed", user, now_iso()),
        )
        write_history(conn, "gate_states", period_id, "state", "open", "closed", user)
        write_audit(conn, user, "关申报闸", f"period:{period_id}", {})
        conn.commit()
    return {"period_id": period_id, "state": "closed"}