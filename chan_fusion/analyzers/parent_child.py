from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..core.enums import BspType, Direction
from ..core.models import ParentChildReport
from ..core.time_utils import format_dt
from .chan_rules import bi_state_relation, compute_bi_state
from .context import AnalysisContext

# =====================================================================
# 父级—次级递归分析（108课原文口径）
#   - 第17/18课：父级别走势中枢 = 至少三个连续次级别走势类型重叠；
#     任何级别走势类型至少由三段以上次级别走势类型构成。
#   - 第20课：第三类买卖点 = 次级别走势离开中枢 + 次级别走势回试不回。
#   - 第24/29/37课：背驰按级别比较 A/B/C 段；父级别背驰段内部由次级别走势构成。
#   - 第53课：用某级别显微镜时，次级别已完成走势先被当作线段（无内部结构）。
#   - 第61课：区间套——大级别背驰段→次级别找背驰段→逐级收缩；
#     小级别力度扩张则背驰段不成立；背驰必须创新高/新低。
#   - 第89课：父级别背驰后必先出现一个次级别中枢（中阴）。
#   - 第91课：父/子级别笔状态表里关系联立过滤。
# =====================================================================


def _in_range(dt: datetime, t0: datetime, t1: datetime, daily_parent: bool) -> bool:
    if daily_parent:
        d = dt.date()
        return t0.date() <= d <= t1.date()
    return t0 <= dt <= t1


def _frac_in_range(dt: datetime, t0: datetime, t1: datetime, daily_parent: bool) -> float:
    if daily_parent:
        a, b, x = t0.date().toordinal(), t1.date().toordinal(), dt.date().toordinal()
    else:
        a, b, x = t0.timestamp(), t1.timestamp(), dt.timestamp()
    if b <= a:
        return 1.0
    return max(0.0, min(1.0, (x - a) / (b - a)))


def _fmt(dt: datetime, daily: bool) -> str:
    return format_dt(dt, daily)


def _macd_area_between(ctx: AnalysisContext, start_idx: int, end_idx: int, direction: Direction) -> float:
    if end_idx < start_idx:
        return 0.0
    total = 0.0
    for bar in ctx.raw_bars[start_idx : end_idx + 1]:
        m = bar.ind.macd
        if direction == Direction.UP and m > 0:
            total += m
        elif direction == Direction.DOWN and m < 0:
            total += -m
    return total


def _child_bars_in_range(child_ctx: AnalysisContext, t0: datetime, t1: datetime, daily_parent: bool) -> List[Any]:
    return [b for b in child_ctx.raw_bars if _in_range(b.dt, t0, t1, daily_parent)]


def _child_zs_in_range(child_ctx: AnalysisContext, t0: datetime, t1: datetime, daily_parent: bool) -> List[Any]:
    out = []
    for z in child_ctx.valid_zs:
        zs_dt = z.begin_line.begin_raw.dt
        ze_dt = z.end_line.end_raw.dt
        if _in_range(zs_dt, t0, t1, daily_parent) or _in_range(ze_dt, t0, t1, daily_parent):
            out.append(z)
    return out


def _child_trend_in_range(child_ctx: AnalysisContext, t0: datetime, t1: datetime, daily_parent: bool) -> str:
    zs_in = _child_zs_in_range(child_ctx, t0, t1, daily_parent)
    if len(zs_in) >= 2:
        z1, z2 = zs_in[-2], zs_in[-1]
        if z2.dd > z1.gg:
            return "次级别上涨趋势(≥2中枢)"
        if z2.gg < z1.dd:
            return "次级别下跌趋势(≥2中枢)"
        return "次级别中枢扩张/盘整"
    if len(zs_in) == 1:
        return "次级别盘整(1中枢)"
    segs = [s for s in child_ctx.segs if _in_range(s.begin_raw.dt, t0, t1, daily_parent) or _in_range(s.end_raw.dt, t0, t1, daily_parent)]
    if len(segs) >= 3:
        return "次级别单边上涨" if segs[-1].is_up else "次级别单边下跌"
    return "次级别走势未完成"


def _child_divergence_in_range(
    child_ctx: AnalysisContext,
    t0: datetime,
    t1: datetime,
    direction: Direction,
    daily_parent: bool,
    rate_th: float = 0.9,
) -> Dict[str, Any]:
    """在父级别一笔/一段的时间范围内，判断次级别同向走势是否背驰（第24/29/37/61课）。"""
    segs = [
        s
        for s in child_ctx.segs
        if s.direction == direction
        and (_in_range(s.begin_raw.dt, t0, t1, daily_parent) or _in_range(s.end_raw.dt, t0, t1, daily_parent))
    ]
    zs_in = _child_zs_in_range(child_ctx, t0, t1, daily_parent)
    if len(segs) >= 2:
        prev, last = segs[-2], segs[-1]
        area_prev = _macd_area_between(child_ctx, prev.begin_raw.idx, prev.end_raw.idx, direction)
        area_last = _macd_area_between(child_ctx, last.begin_raw.idx, last.end_raw.idx, direction)
        if area_prev <= 1e-9:
            area_prev = max(prev.power_metric("area"), 1e-9)
        if area_last <= 1e-9:
            area_last = max(last.power_metric("area"), 1e-9)
        rate = area_last / max(area_prev, 1e-9)
        if direction == Direction.DOWN:
            new_extreme = last.low <= prev.low
        else:
            new_extreme = last.high >= prev.high
        non_overlap = False
        if len(zs_in) >= 2:
            z1, z2 = zs_in[-2], zs_in[-1]
            non_overlap = (z2.gg < z1.dd) or (z2.dd > z1.gg)
        if not new_extreme:
            kind = "无背驰"
        elif rate > 1.0:
            kind = "力度扩张"
        elif rate <= rate_th:
            kind = "趋势背驰" if non_overlap else "盘整背驰"
        else:
            kind = "无背驰"
        return {
            "kind": kind,
            "rate": round(rate, 3),
            "new_extreme": bool(new_extreme),
            "basis": f"次级别线段{len(segs)}段",
            "zs_count": len(zs_in),
        }

    bis = [
        b
        for b in child_ctx.bis
        if b.direction == direction
        and (_in_range(b.begin_raw.dt, t0, t1, daily_parent) or _in_range(b.end_raw.dt, t0, t1, daily_parent))
    ]
    if len(bis) >= 2:
        prev, last = bis[-2], bis[-1]
        area_prev = prev.power_metric("area")
        area_last = last.power_metric("area")
        rate = area_last / max(area_prev, 1e-9)
        new_extreme = (last.low <= prev.low) if direction == Direction.DOWN else (last.high >= prev.high)
        if not new_extreme:
            kind = "无背驰"
        elif rate > 1.0:
            kind = "力度扩张"
        elif rate <= rate_th:
            kind = "笔背驰"
        else:
            kind = "无背驰"
        return {
            "kind": kind,
            "rate": round(rate, 3),
            "new_extreme": bool(new_extreme),
            "basis": f"次级别笔{len(bis)}笔",
            "zs_count": len(zs_in),
        }
    return {
        "kind": "数据不足",
        "rate": None,
        "new_extreme": False,
        "basis": "次级别结构不足",
        "zs_count": len(zs_in),
    }


def _child_bsp_in_range(
    child_ctx: AnalysisContext,
    t0: datetime,
    t1: datetime,
    is_buy: bool,
    parent_price: float,
    parent_dt: datetime,
    daily_parent: bool,
) -> Optional[Dict[str, Any]]:
    cands = []
    for b in list(child_ctx.engine.bs_points) + list(child_ctx.engine.seg_bs_points):
        if b.is_buy != is_buy:
            continue
        if not _in_range(b.raw_bar.dt, t0, t1, daily_parent):
            continue
        frac = _frac_in_range(b.raw_bar.dt, t0, t1, daily_parent)
        cands.append((b, frac))
    if not cands:
        return None
    late = [x for x in cands if x[1] >= 0.55]
    pool = late or cands

    def _key(item: Tuple[Any, float]) -> Tuple[float, float, float]:
        b, _frac = item
        dt_gap = abs((parent_dt - b.raw_bar.dt).total_seconds())
        price_gap = abs(b.price - parent_price) / max(parent_price, 1e-9)
        return (dt_gap, price_gap, -b.raw_bar.idx)

    b, frac = min(pool, key=_key)
    t = b.types[0].value if b.types else ""
    label = ("※" if b.is_seg_bsp else "") + ("B" if b.is_buy else "S") + t
    return {
        "label": label,
        "type_str": b.type_str,
        "is_buy": bool(b.is_buy),
        "price": round(float(b.price), 3),
        "dt": _fmt(b.raw_bar.dt, daily_parent),
        "divergence_kind": b.divergence_kind,
        "is_seg": bool(b.is_seg_bsp),
        "sure": bool(b.is_sure),
        "frac_in_parent_leg": round(frac, 3),
    }


def _leg_child_info(
    parent_ctx: AnalysisContext,
    child_ctx: AnalysisContext,
    leg: Any,
    daily_parent: bool,
    rate_th: float = 0.9,
) -> Dict[str, Any]:
    t0 = leg.begin_raw.dt
    t1 = leg.end_raw.dt
    direction = leg.direction
    child_bars = _child_bars_in_range(child_ctx, t0, t1, daily_parent)
    child_bi = [
        b for b in child_ctx.bis
        if _in_range(b.begin_raw.dt, t0, t1, daily_parent) or _in_range(b.end_raw.dt, t0, t1, daily_parent)
    ]
    child_seg = [
        s for s in child_ctx.segs
        if _in_range(s.begin_raw.dt, t0, t1, daily_parent) or _in_range(s.end_raw.dt, t0, t1, daily_parent)
    ]
    child_zs = _child_zs_in_range(child_ctx, t0, t1, daily_parent)
    if not child_bars:
        return {
            "dir": direction.value,
            "s_dt": _fmt(t0, daily_parent),
            "e_dt": _fmt(t1, daily_parent),
            "s_p": round(float(leg.begin_val), 3),
            "e_p": round(float(leg.end_val), 3),
            "child_covered": False,
            "child_bars": 0,
            "child_bi": 0,
            "child_seg": 0,
            "child_zs": 0,
            "child_trend": "次级别数据未覆盖",
            "child_divergence": {"kind": "数据不足", "rate": None, "new_extreme": False, "basis": "无次级别K线", "zs_count": 0},
            "child_bsp": None,
            "confirmed": False,
            "text": "次级别数据未覆盖该父级别区间",
        }
    div = _child_divergence_in_range(child_ctx, t0, t1, direction, daily_parent, rate_th=rate_th)
    child_bsp = _child_bsp_in_range(child_ctx, t0, t1, direction == Direction.DOWN, float(leg.end_val), t1, daily_parent)
    trend = _child_trend_in_range(child_ctx, t0, t1, daily_parent)
    div_ok = div["kind"] in ("趋势背驰", "盘整背驰", "笔背驰")
    confirmed = bool(div_ok and child_bsp is not None)
    text = (
        f"父级{('向下' if direction == Direction.DOWN else '向上')}笔/段[{_fmt(t0, daily_parent)}~{_fmt(t1, daily_parent)}] "
        f"内部次级别：{len(child_bars)}根K线/{len(child_bi)}笔/{len(child_seg)}线段/{len(child_zs)}中枢，{trend}；"
        f"次级别{div['kind']}"
        + (f"(力度比{div['rate']:.2f})" if div["rate"] is not None else "")
        + (f"，次级别{child_bsp['label']}@{child_bsp['price']:.2f}" if child_bsp else "，无次级别同向买卖点")
    )
    return {
        "dir": direction.value,
        "s_dt": _fmt(t0, daily_parent),
        "e_dt": _fmt(t1, daily_parent),
        "s_p": round(float(leg.begin_val), 3),
        "e_p": round(float(leg.end_val), 3),
        "child_covered": True,
        "child_bars": len(child_bars),
        "child_bi": len(child_bi),
        "child_seg": len(child_seg),
        "child_zs": len(child_zs),
        "child_trend": trend,
        "child_divergence": div,
        "child_bsp": child_bsp,
        "confirmed": confirmed,
        "text": text,
    }


def _analyze_pair(
    parent_ctx: AnalysisContext,
    child_ctx: AnalysisContext,
    parent_report: Any,
    child_report: Any,
    max_legs: int = 5,
    max_bsps: int = 6,
) -> Dict[str, Any]:
    daily_parent = not parent_ctx.freq.is_intraday
    parent_trend = getattr(getattr(parent_report, "structure_type", None), "regime_zh", "")
    child_trend = getattr(getattr(child_report, "structure_type", None), "regime_zh", "")

    # ---- 父级别最近笔/线段 与 次级别内部结构（递归构成） ----
    legs: List[Dict[str, Any]] = []
    segs = list(parent_ctx.segs)[-3:]
    for s in segs:
        info = _leg_child_info(parent_ctx, child_ctx, s, daily_parent)
        info.update({"level": "seg", "idx": s.idx, "sure": bool(s.is_sure)})
        legs.append(info)
    bis = list(parent_ctx.bis)[-max_legs:]
    for b in bis:
        info = _leg_child_info(parent_ctx, child_ctx, b, daily_parent)
        info.update({"level": "bi", "idx": b.idx, "sure": bool(b.is_sure)})
        legs.append(info)

    # ---- 父级别买卖点 与 次级别背驰/买卖点确认（区间套） ----
    parent_bsps_raw = list(parent_ctx.engine.bs_points) + list(parent_ctx.engine.seg_bs_points)
    # 按时间新→旧展示；待确认买卖点仍保留在首位，但在 status 中标明“待确认”
    parent_bsps_raw.sort(key=lambda b: (b.raw_bar.idx, 1 if b.is_seg_bsp else 0), reverse=True)
    # 同一K线/价位的笔级与线段级买卖点合并展示（优先线段级）
    deduped: List[Any] = []
    seen_keys = set()
    for b in parent_bsps_raw:
        key = (b.raw_bar.dt, round(float(b.price), 2), bool(b.is_buy))
        if key in seen_keys:
            continue
        seen_keys.add(key)
        deduped.append(b)
    parent_bsps: List[Dict[str, Any]] = []
    for b in deduped[:max_bsps]:
        t0 = b.line.begin_raw.dt
        t1 = b.line.end_raw.dt
        direction = b.line.direction
        child_bars = _child_bars_in_range(child_ctx, t0, t1, daily_parent)
        child_div = _child_divergence_in_range(child_ctx, t0, t1, direction, daily_parent)
        child_bsp = _child_bsp_in_range(child_ctx, t0, t1, b.is_buy, float(b.price), b.raw_bar.dt, daily_parent)
        t = b.types[0].value if b.types else ""
        label = ("※" if b.is_seg_bsp else "") + ("B" if b.is_buy else "S") + t
        is_t1 = any(x in (BspType.T1, BspType.T1P) for x in b.types)
        div_ok = child_div["kind"] in ("趋势背驰", "盘整背驰", "笔背驰")
        if not b.is_sure:
            status = "父级别买卖点待确认（所在笔/线段仍可延伸）"
            confirmed = False
        elif not child_bars:
            status = "次级别数据未覆盖该父级别买卖点区间"
            confirmed = False
        elif is_t1:
            if div_ok and child_bsp is not None:
                status = "次级别背驰→父级别买卖点确认（区间套成立）"
                confirmed = True
            elif div_ok:
                status = "次级别背驰，父级别买卖点待次级别买卖点确认"
                confirmed = False
            elif child_div["kind"] == "力度扩张":
                status = "次级别力度扩张，父级别背驰段不成立"
                confirmed = False
            else:
                status = "次级别未背驰，父级别买卖点待确认"
                confirmed = False
        else:
            if child_bsp is not None:
                if child_div["kind"] in ("趋势背驰", "盘整背驰", "笔背驰"):
                    status = f"次级别背驰+{child_bsp['label']}确认父级别{label}（区间套成立）"
                    confirmed = True
                elif child_div["kind"] == "力度扩张":
                    status = f"次级别{child_bsp['label']}同向，但次级别力度扩张（父级别{label}确认偏弱）"
                    confirmed = False
                else:
                    status = f"次级别{child_bsp['label']}同向确认父级别{label}（区间套成立）"
                    confirmed = True
            else:
                status = f"次级别未出现同向买卖点，父级别{label}待确认"
                confirmed = False
        detail = (
            f"父级别{label}@{float(b.price):.2f}（{_fmt(b.raw_bar.dt, daily_parent)}，"
            f"{b.divergence_kind or '结构买卖点'}）→ 次级别{child_div['kind']}"
            + (f"(力度比{child_div['rate']:.2f})" if child_div["rate"] is not None else "")
            + (f" + 次级别{child_bsp['label']}@{child_bsp['price']:.2f}" if child_bsp else "")
            + f"：{status}"
        )
        parent_bsps.append(
            {
                "label": label,
                "type_str": b.type_str,
                "is_buy": bool(b.is_buy),
                "price": round(float(b.price), 3),
                "dt": _fmt(b.raw_bar.dt, daily_parent),
                "bars_ago": parent_ctx.bars_ago(b.raw_bar.idx),
                "divergence_kind": b.divergence_kind,
                "is_seg": bool(b.is_seg_bsp),
                "sure": bool(b.is_sure),
                "leg_s_dt": _fmt(t0, daily_parent),
                "leg_e_dt": _fmt(t1, daily_parent),
                "child_bars": len(child_bars),
                "child_divergence": child_div,
                "child_bsp": child_bsp,
                "confirmed": confirmed,
                "status": status,
                "detail": detail,
            }
        )

    # ---- 父级别中枢的次级别构成 ----
    parent_pivot: Optional[Dict[str, Any]] = None
    z = parent_ctx.active_zs
    if z is not None:
        zt0 = z.begin_line.begin_raw.dt
        zt1 = z.end_line.end_raw.dt
        czs = _child_zs_in_range(child_ctx, zt0, zt1, daily_parent)
        csegs = [
            s for s in child_ctx.segs
            if _in_range(s.begin_raw.dt, zt0, zt1, daily_parent) or _in_range(s.end_raw.dt, zt0, zt1, daily_parent)
        ]
        child_zs_payload = [
            {"idx": x.idx, "zd": round(x.zd, 3), "zg": round(x.zg, 3), "dd": round(x.dd, 3), "gg": round(x.gg, 3), "lines": x.line_count}
            for x in czs
        ]
        overlap = None
        if czs:
            lo = max(x.zd for x in czs)
            hi = min(x.zg for x in czs)
            if hi > lo:
                overlap = [round(lo, 3), round(hi, 3)]
        note = (
            f"父级别中枢#{z.idx}[ZD {z.zd:.2f}, ZG {z.zg:.2f}] 由次级别走势类型构成："
            f"区间内次级别线段{len(csegs)}段、次级别中枢{len(czs)}个"
            + (f"，次级别中枢重叠区间[{overlap[0]:.2f},{overlap[1]:.2f}]" if overlap else "")
        )
        parent_pivot = {
            "idx": z.idx,
            "zd": round(z.zd, 3),
            "zg": round(z.zg, 3),
            "dd": round(z.dd, 3),
            "gg": round(z.gg, 3),
            "lines": z.line_count,
            "s_dt": _fmt(zt0, daily_parent),
            "e_dt": _fmt(zt1, daily_parent),
            "child_segs": len(csegs),
            "child_zs_count": len(czs),
            "child_zs": child_zs_payload[:8],
            "child_overlap": overlap,
            "note": note,
        }

    # ---- 父/子笔状态表里关系（第91课） ----
    p_state = compute_bi_state(parent_ctx)
    c_state = compute_bi_state(child_ctx)
    rel = bi_state_relation(c_state, p_state)

    return {
        "parent_freq": parent_ctx.freq.label,
        "child_freq": child_ctx.freq.label,
        "parent_trend": parent_trend,
        "child_trend": child_trend,
        "parent_pivot": parent_pivot,
        "parent_legs": legs,
        "parent_bsps": parent_bsps,
        "parent_child_bi_state": {
            "parent": p_state,
            "child": c_state,
            "relation": rel,
        },
    }


def build_parent_child_report(
    parent_ctx: AnalysisContext,
    child_ctx: AnalysisContext,
    parent_report: Any,
    child_report: Any,
    grandparent_ctx: Optional[AnalysisContext] = None,
    grandparent_report: Any = None,
) -> ParentChildReport:
    """构建父级—次级递归报告：父级别走势由次级别走势构成，次级别背驰确认父级别买卖点。"""
    pair = _analyze_pair(parent_ctx, child_ctx, parent_report, child_report)
    parent_bsps = pair["parent_bsps"]
    legs = pair["parent_legs"]

    # 联动结论：优先取最近的父级别买卖点；若无买卖点，则看父级别当前笔/线段内部的次级别背驰
    linkage_status = ""
    linkage_direction = "neutral"
    linkage_detail = ""
    if parent_bsps:
        latest = parent_bsps[0]
        linkage_status = latest["status"]
        linkage_direction = "bullish" if latest["is_buy"] else "bearish"
        linkage_detail = latest["detail"]
    else:
        latest_leg = next((x for x in legs if x.get("level") == "bi"), legs[-1] if legs else None)
        if latest_leg is not None:
            div = latest_leg.get("child_divergence", {})
            if div.get("kind") in ("趋势背驰", "盘整背驰", "笔背驰"):
                is_down_leg = latest_leg["dir"] == "down"
                linkage_status = "父级别暂无买卖点；当前父级别笔/线段内部出现次级别背驰（潜在父级别买卖点酝酿）"
                linkage_direction = "bullish" if is_down_leg else "bearish"
            elif div.get("kind") == "力度扩张":
                linkage_status = "父级别暂无买卖点；当前父级别笔/线段内部次级别力度扩张（尚未背驰）"
            else:
                linkage_status = "父级别暂无买卖点；当前父级别笔/线段内部次级别未背驰"
            linkage_detail = latest_leg.get("text", "")
        else:
            linkage_status = "父级别暂无买卖点与有效笔/线段"

    # 递归链：祖父级→父级→次级别
    chain: List[Dict[str, Any]] = []
    if grandparent_ctx is not None and grandparent_report is not None:
        gp_pair = _analyze_pair(grandparent_ctx, parent_ctx, grandparent_report, parent_report, max_legs=2, max_bsps=2)
        gp_bsps = gp_pair["parent_bsps"]
        if gp_bsps:
            g0 = gp_bsps[0]
            chain.append(
                {
                    "parent_freq": grandparent_ctx.freq.label,
                    "child_freq": parent_ctx.freq.label,
                    "parent_trend": gp_pair["parent_trend"],
                    "child_trend": gp_pair["child_trend"],
                    "status": g0["status"],
                    "child_divergence": g0["child_divergence"],
                    "parent_bsp": g0["label"],
                    "child_bsp": None if g0["child_bsp"] is None else g0["child_bsp"]["label"],
                    "note": g0["detail"],
                }
            )
        else:
            chain.append(
                {
                    "parent_freq": grandparent_ctx.freq.label,
                    "child_freq": parent_ctx.freq.label,
                    "parent_trend": gp_pair["parent_trend"],
                    "child_trend": gp_pair["child_trend"],
                    "status": "祖父级暂无买卖点",
                    "child_divergence": {},
                    "parent_bsp": "",
                    "child_bsp": "",
                    "note": f"{grandparent_ctx.freq.label}{gp_pair['parent_trend']}，次级别{parent_ctx.freq.label}{gp_pair['child_trend']}",
                }
            )
    chain.append(
        {
            "parent_freq": parent_ctx.freq.label,
            "child_freq": child_ctx.freq.label,
            "parent_trend": pair["parent_trend"],
            "child_trend": pair["child_trend"],
            "status": linkage_status,
            "child_divergence": parent_bsps[0]["child_divergence"] if parent_bsps else (legs[-1].get("child_divergence", {}) if legs else {}),
            "parent_bsp": parent_bsps[0]["label"] if parent_bsps else "",
            "child_bsp": None if (not parent_bsps or parent_bsps[0]["child_bsp"] is None) else parent_bsps[0]["child_bsp"]["label"],
            "note": linkage_detail,
        }
    )

    # 摘要
    parts = [
        f"父级别{parent_ctx.freq.label}：{pair['parent_trend'] or '-'}；次级别{child_ctx.freq.label}：{pair['child_trend'] or '-'}",
        f"联动：{linkage_status}",
    ]
    if parent_bsps:
        latest = parent_bsps[0]
        sure_txt = "" if latest.get("sure") else "·待确认"
        parts.append(f"最近父级别买卖点 {latest['label']}@{latest['price']:.2f}（距今{latest['bars_ago']}根{sure_txt}）")
    pv = pair["parent_pivot"]
    if pv:
        parts.append(f"父级别中枢#{pv['idx']}内含次级别中枢{pv['child_zs_count']}个/线段{pv['child_segs']}段")
    if chain and len(chain) > 1:
        parts.append("递归链：" + " → ".join([chain[0]["parent_freq"], chain[0]["child_freq"], chain[-1]["child_freq"]]))
    summary = "；".join(parts) + "。"

    return ParentChildReport(
        parent_freq=pair["parent_freq"],
        child_freq=pair["child_freq"],
        parent_trend=pair["parent_trend"],
        child_trend=pair["child_trend"],
        parent_pivot=pair["parent_pivot"],
        parent_legs=pair["parent_legs"],
        parent_bsps=pair["parent_bsps"],
        linkage_status=linkage_status,
        linkage_direction=linkage_direction,
        linkage_detail=linkage_detail,
        recursive_chain=chain,
        parent_child_bi_state=pair["parent_child_bi_state"],
        summary=summary,
    )
