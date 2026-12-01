"""现货 merit-order 出清纯函数：量价段排序、边际电价、分段出清量。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class BidSegmentRow:
    """供给报价段（发电侧）。"""

    unit_code: str
    segment_no: int
    price: float
    quantity_mwh: float
    merit_key: tuple[float, int, str]


@dataclass(frozen=True)
class DemandSlice:
    """负荷需求（价格降序摘牌）。"""

    participant_key: str
    max_price: float
    demand_mwh: float


@dataclass(frozen=True)
class ClearedSlice:
    unit_code: str
    segment_no: int
    cleared_mwh: float
    offer_price: float


@dataclass(frozen=True)
class MeritOrderOutcome:
    marginal_price: float
    total_cleared_mwh: float
    uncleared_demand_mwh: float
    slices: tuple[ClearedSlice, ...]
    supply_stack: tuple[dict[str, Any], ...]
    demand_summary: dict[str, Any]
    algorithm_notes: tuple[str, ...]


def _normalize_supply(segments: list[dict[str, Any]]) -> list[BidSegmentRow]:
    rows: list[BidSegmentRow] = []
    for raw in segments:
        price = round(float(raw["price_yuan_mwh"]), 4)
        qty = round(float(raw["quantity_mwh"]), 4)
        if qty <= 0:
            continue
        unit = str(raw["unit_code"])
        seg_no = int(raw.get("segment_no", 1))
        rows.append(
            BidSegmentRow(
                unit_code=unit,
                segment_no=seg_no,
                price=price,
                quantity_mwh=qty,
                merit_key=(price, seg_no, unit),
            )
        )
    rows.sort(key=lambda r: r.merit_key)
    return rows


def _normalize_demand(demands: list[dict[str, Any]]) -> list[DemandSlice]:
    out: list[DemandSlice] = []
    for raw in demands:
        mp = round(float(raw.get("max_price_yuan_mwh", raw.get("price_cap", 1500))), 4)
        need = round(float(raw["demand_mwh"]), 4)
        if need <= 0:
            continue
        out.append(
            DemandSlice(
                participant_key=str(raw["participant_key"]),
                max_price=mp,
                demand_mwh=need,
            )
        )
    return out


def build_supply_stack(segments: list[dict[str, Any]]) -> tuple[dict[str, Any], ...]:
    """累计供给阶梯，供看板与审计复述。"""
    ordered = _normalize_supply(segments)
    cumulative = 0.0
    stack: list[dict[str, Any]] = []
    for row in ordered:
        cumulative += row.quantity_mwh
        stack.append(
            {
                "unit_code": row.unit_code,
                "segment_no": row.segment_no,
                "price_yuan_mwh": row.price,
                "segment_mwh": row.quantity_mwh,
                "cumulative_mwh": round(cumulative, 4),
            }
        )
    return tuple(stack)


def merit_order_clear(
    bid_segments: list[dict[str, Any]],
    demand_slices: list[dict[str, Any]],
    *,
    price_cap: float = 1500.0,
    price_floor: float = 0.0,
) -> MeritOrderOutcome:
    """
    按报价从低到高叠供，需求总量自上而下扣减，边际电价取最后成交段报价。
    若需求未能完全满足，边际电价抬至封顶价并记录未满足需求。
    """
    supply = _normalize_supply(bid_segments)
    demands = _normalize_demand(demand_slices)
    total_demand = round(sum(d.demand_mwh for d in demands), 4)
    notes: list[str] = []

    if not supply:
        notes.append("无有效报价段，出清量为零")
        return MeritOrderOutcome(
            marginal_price=price_floor,
            total_cleared_mwh=0.0,
            uncleared_demand_mwh=total_demand,
            slices=(),
            supply_stack=(),
            demand_summary={
                "total_demand_mwh": total_demand,
                "participants": len(demands),
            },
            algorithm_notes=tuple(notes),
        )

    remaining = total_demand
    cleared: list[ClearedSlice] = []
    marginal = price_floor

    for row in supply:
        if remaining <= 1e-9:
            break
        take = min(remaining, row.quantity_mwh)
        if take <= 1e-9:
            continue
        cleared.append(
            ClearedSlice(
                unit_code=row.unit_code,
                segment_no=row.segment_no,
                cleared_mwh=round(take, 4),
                offer_price=row.price,
            )
        )
        remaining = round(remaining - take, 4)
        marginal = row.price

    total_cleared = round(sum(c.cleared_mwh for c in cleared), 4)
    if remaining > 1e-6 and total_cleared > 0:
        marginal = min(price_cap, round(marginal + 1.0, 4))
        notes.append("需求超出可叠供量，边际电价按封顶规则抬升")

    affordable_demand = round(
        sum(d.demand_mwh for d in demands if d.max_price >= marginal), 4
    )
    if affordable_demand < total_demand - 1e-6:
        notes.append("部分购电主体报价上限低于边际电价，视为自愿未中标")

    stack = build_supply_stack(bid_segments)
    return MeritOrderOutcome(
        marginal_price=round(max(price_floor, min(price_cap, marginal)), 4),
        total_cleared_mwh=total_cleared,
        uncleared_demand_mwh=round(max(0.0, total_demand - total_cleared), 4),
        slices=tuple(cleared),
        supply_stack=stack,
        demand_summary={
            "total_demand_mwh": total_demand,
            "affordable_at_marginal": affordable_demand,
            "participants": len(demands),
        },
        algorithm_notes=tuple(notes),
    )


def replay_clearing_audit(
    outcome: MeritOrderOutcome,
) -> dict[str, Any]:
    """将出清结果整理为可落库、可前端复述的审计包。"""
    by_unit: dict[str, float] = {}
    for sl in outcome.slices:
        by_unit[sl.unit_code] = round(by_unit.get(sl.unit_code, 0.0) + sl.cleared_mwh, 4)
    return {
        "marginal_price_yuan_mwh": outcome.marginal_price,
        "total_cleared_mwh": outcome.total_cleared_mwh,
        "uncleared_demand_mwh": outcome.uncleared_demand_mwh,
        "unit_totals": by_unit,
        "segment_count": len(outcome.slices),
        "notes": list(outcome.algorithm_notes),
    }


def validate_segment_curve(segments: list[dict[str, Any]]) -> list[str]:
    """校验机组报价段单调性与重叠（母仓数据质量助检）。"""
    issues: list[str] = []
    by_unit: dict[str, list[tuple[int, float, float]]] = {}
    for raw in segments:
        unit = str(raw["unit_code"])
        seg = int(raw.get("segment_no", 1))
        price = float(raw["price_yuan_mwh"])
        qty = float(raw["quantity_mwh"])
        if qty <= 0:
            issues.append(f"{unit} 第{seg}段电量须大于零")
        by_unit.setdefault(unit, []).append((seg, price, qty))

    for unit, rows in by_unit.items():
        rows.sort(key=lambda x: x[0])
        last_price = -1.0
        for seg, price, qty in rows:
            if price < last_price - 1e-6:
                issues.append(f"{unit} 报价段须非递减，第{seg}段违反")
            last_price = price
        if len(rows) > 8:
            issues.append(f"{unit} 报价段过多，超过八段将难以调度核对")
    return issues