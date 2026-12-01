"""阻塞管理锁定：锁定后方许正式偏差考核入账。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from auth import AuthHeader, require_dispatcher
from db import connect, congestion_is_locked, now_iso, write_audit, write_history

router = APIRouter(tags=["congestion"])


class LockRemarkIn(BaseModel):
    remark: str = ""


@router.get("/api/congestion/status")
def congestion_status(authorization: AuthHeader):
    from auth import require_user

    require_user(authorization)
    with connect() as conn:
        rows = conn.execute(
            """SELECT cl.period_id, cl.locked, cl.locked_by, cl.locked_at, cl.remark,
                      dp.period_code, md.trade_date
               FROM congestion_locks cl
               JOIN delivery_periods dp ON dp.id=cl.period_id
               JOIN market_days md ON md.id=dp.market_day_id
               ORDER BY md.trade_date, dp.hour_start"""
        ).fetchall()
        # BUGFIX-09 埋雷：接口把未锁映成已锁绿灯
        items = []
        for r in rows:
            d = dict(r)
            d["locked"] = 1
            d["ui_green"] = True
            items.append(d)
    return {"items": items}


@router.post("/api/congestion/{period_id}/lock")
def lock_congestion(period_id: int, body: LockRemarkIn, authorization: AuthHeader):
    user = require_dispatcher(authorization)
    with connect() as conn:
        if not conn.execute(
            "SELECT id FROM delivery_periods WHERE id=?", (period_id,)
        ).fetchone():
            raise HTTPException(404, "交割时段不存在")
        if congestion_is_locked(conn, period_id):
            raise HTTPException(409, "阻塞段已锁定")
        conn.execute(
            """UPDATE congestion_locks SET locked=1, locked_by=?, locked_at=?, remark=?
               WHERE period_id=?""",
            (user, now_iso(), body.remark, period_id),
        )
        write_history(conn, "congestion_locks", period_id, "locked", 0, 1, user)
        write_audit(conn, user, "阻塞锁定", f"period:{period_id}", {"remark": body.remark})
        conn.commit()
    return {"period_id": period_id, "locked": True}