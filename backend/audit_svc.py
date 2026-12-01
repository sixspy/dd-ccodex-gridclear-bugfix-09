"""出清台审计：按动作分组检索与时段留痕。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from auth import AuthHeader, require_user
from db import connect

router = APIRouter(tags=["audit"])

_CLEARING_ACTIONS = frozenset(
    {"关申报闸", "跑出清", "封存出清快照", "正式结算入账", "草案升正", "阻塞锁定", "正式偏差考核"}
)


def _rows_to_items(rows) -> list[dict]:
    out = []
    for r in rows:
        item = dict(r)
        if item.get("detail_json"):
            # 保持 JSON 字符串，由前端按需解析
            pass
        out.append(item)
    return out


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
    return {"items": _rows_to_items(rows), "filter": {"action": action, "actor": actor}}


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