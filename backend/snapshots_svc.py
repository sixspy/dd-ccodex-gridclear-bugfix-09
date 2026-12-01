"""出清快照封存：封存后方许正式结算回写。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from auth import AuthHeader, require_dispatcher
from db import connect, now_iso, write_audit, write_history

router = APIRouter(tags=["snapshots"])


@router.get("/api/snapshots")
def list_snapshots(authorization: AuthHeader):
    from auth import require_user

    require_user(authorization)
    with connect() as conn:
        rows = conn.execute(
            """SELECT cs.*, dp.period_code, md.trade_date, cr.run_mode
               FROM clearing_snapshots cs
               JOIN delivery_periods dp ON dp.id=cs.period_id
               JOIN market_days md ON md.id=dp.market_day_id
               JOIN clearing_runs cr ON cr.id=cs.run_id
               ORDER BY cs.id DESC"""
        ).fetchall()
    return {"items": [dict(r) for r in rows]}


@router.post("/api/snapshots/{snapshot_id}/seal")
def seal_snapshot(snapshot_id: int, authorization: AuthHeader):
    user = require_dispatcher(authorization)
    with connect() as conn:
        snap = conn.execute(
            "SELECT * FROM clearing_snapshots WHERE id=?",
            (snapshot_id,),
        ).fetchone()
        if not snap:
            raise HTTPException(404, "出清快照不存在")
        if snap["snapshot_status"] == "trial":
            raise HTTPException(409, "试算快照不可封存")
        if snap["snapshot_status"] == "sealed":
            raise HTTPException(409, "快照已封存")
        conn.execute(
            """UPDATE clearing_snapshots SET snapshot_status='sealed', sealed_at=?, sealed_by=?
               WHERE id=?""",
            (now_iso(), user, snapshot_id),
        )
        write_history(
            conn,
            "clearing_snapshots",
            snapshot_id,
            "snapshot_status",
            snap["snapshot_status"],
            "sealed",
            user,
        )
        write_audit(conn, user, "封存出清快照", f"snapshot:{snapshot_id}", {})
        conn.commit()
    return {"id": snapshot_id, "snapshot_status": "sealed"}