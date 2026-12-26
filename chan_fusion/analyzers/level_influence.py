from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..core.enums import BspType, Direction, SignalCategory, TrendRegime
from ..core.models import AnalysisReport, LevelInfluenceReport, SignalItem
from ..core.time_utils import format_dt
from .chan_rules import bi_state_relation, compute_bi_state
from .context import AnalysisContext
from .parent_child import (
    _analyze_pair,
    _child_bars_in_range,
    _child_bsp_in_range,
    _child_divergence_in_range,
)
from .propagation import fresh_signal, leg_direction, leg_momentum_divergence

# =====================================================================
# 多级别父级—次级互相影响（1m / 5m / 15m / 30m / 60m / 日线）
# 原文依据：
#   - 第17/18课：父级别走势中枢 = 至少三个连续次级别走势类型重叠；
#     走势分解定理二：任何级别走势类型至少由三段以上次级别走势类型构成。
#   - 第20课：中枢扩张/延伸/新生；第三类买卖点由次级别离开+次级别回试不回构成。
#   - 第24/29/37课：背驰按级别比较；父级别背驰段内部由次级别走势构成。
#   - 第44课：小背驰-大转折定理（必要条件：大级别最后次级别中枢出现第三类买卖点）。
#   - 第53课：用某级别显微镜时，次级别已完成走势先被当作线段。
#   - 第61课：区间套——大级别背驰段→次级别背驰段逐级收缩；力度扩张则背驰段不成立。
#   - 第89课：父级别背驰后必先出现次级别中枢（中阴）。
#   - 第91课：父/子笔状态表里关系联立。
#   - 第102课：任何高级别的改变都必须先从低级别开始。
# =====================================================================


def _latest_bsp(ctx: AnalysisContext) -> Optional[Any]:
    cands = list(ctx.engine.bs_points) + list(ctx.engine.seg_bs_points)
    if not cands:
        return None
    cands.sort(key=lambda b: (b.raw_bar.idx, 1 if b.is_seg_bsp else 0), reverse=True)
    return cands[0]


def _fresh_bsp(ctx: AnalysisContext, recent: int) -> Optional[Any]:
    cands = list(ctx.engine.bs_points) + list(ctx.engine.seg_bs_points)
    fresh = [b for b in cands if ctx.bars_ago(b.raw_bar.idx) <= recent]
    if not fresh:
        return None
    fresh.sort(key=lambda b: (b.raw_bar.idx, 1 if b.is_seg_bsp else 0), reverse=True)
    return fresh[0]


def _bsp_label(b: Any) -> str:
    t = b.types[0].value if b.types else ""
    return ("※" if b.is_seg_bsp else "") + ("B" if b.is_buy else "S") + t


def _bsp_brief(ctx: AnalysisContext, b: Optional[Any]) -> Optional[Dict[str, Any]]:
    if b is None:
        return None
    daily = not ctx.freq.is_intraday
    return {
        "label": _bsp_label(b),
        "type_str": b.type_str,
        "is_buy": bool(b.is_buy),
        "price": round(float(b.price), 3),
        "dt": format_dt(b.raw_bar.dt, daily),
        "bars_ago": ctx.bars_ago(b.raw_bar.idx),
        "divergence_kind": b.divergence_kind,
        "is_seg": bool(b.is_seg_bsp),
        "sure": bool(b.is_sure),
    }


def _level_state(report: AnalysisReport, ctx: AnalysisContext) -> Dict[str, Any]:
    bs = compute_bi_state(ctx)
    leg = leg_direction(ctx)
    div, rate = leg_momentum_divergence(ctx)
    lb = _latest_bsp(ctx)
    z = ctx.active_zs
    return {
        "freq": ctx.freq.label,
        "freq_seconds": ctx.freq.seconds,
        "as_of": report.as_of,
        "close": round(float(report.current_price), 3),
        "trend": report.structure_type.regime_zh,
        "bias": report.bias.value,
        "bias_zh": report.bias_zh,
        "net_score": round(float(report.net_score), 2),
        "pivot_zone": report.position.pivot_zone_zh,
        "bi_state": bs.get("state", ""),
        "bi_state_zh": bs.get("state_zh", ""),
        "bi_dir_num": bs.get("dir_num", 0),
        "leg_direction": None if leg is None else leg.value,
        "leg_direction_zh": None if leg is None else leg.zh,
        "leg_divergence": bool(div),
        "leg_divergence_rate": None if rate is None else round(rate, 3),
        "latest_bsp": _bsp_brief(ctx, lb),
        "active_zs": None
        if z is None
        else {
            "idx": z.idx,
            "zd": round(float(z.zd), 3),
            "zg": round(float(z.zg), 3),
            "dd": round(float(z.dd), 3),
            "gg": round(float(z.gg), 3),
            "lines": z.line_count,
        },
    }


def _turning_note(p_freq: str, c_freq: str, p_state: Dict[str, Any], c_state: Dict[str, Any]) -> str:
    ps = p_state.get("state", "")
    cs = c_state.get("state", "")
    if ps == "(1,0)" and cs == "(1,1)":
        return f"第102课：父级{p_freq}顶分型构造(1,0)，但次级别{c_freq}仍(1,1)向上延伸→高级别转折尚未从低级别开始"
    if ps == "(-1,0)" and cs == "(-1,1)":
        return f"第102课：父级{p_freq}底分型构造(-1,0)，但次级别{c_freq}仍(-1,1)向下延伸→高级别转折尚未从低级别开始"
    if ps == "(1,1)" and cs == "(-1,1)":
        return f"第91/102课：次级别{c_freq}已转(-1,1)向下笔（低级别先动），父级{p_freq}(1,1)将转(1,0)"
    if ps == "(-1,1)" and cs == "(1,1)":
        return f"第91/102课：次级别{c_freq}已转(1,1)向上笔（低级别先动），父级{p_freq}(-1,1)将转(-1,0)"
    return ""


def _pair_influence(
    parent_report: AnalysisReport,
    parent_ctx: AnalysisContext,
    child_report: AnalysisReport,
    child_ctx: AnalysisContext,
) -> Dict[str, Any]:
    pair = _analyze_pair(parent_ctx, child_ctx, parent_report, child_report, max_legs=3, max_bsps=4)
    p_state = pair["parent_child_bi_state"]["parent"]
    c_state = pair["parent_child_bi_state"]["child"]
    rel = pair["parent_child_bi_state"]["relation"]
    p_regime = parent_report.structure_type.regime
    p_bias = parent_report.bias_zh
    p_leg = leg_direction(parent_ctx)
    c_leg = leg_direction(child_ctx)
    p_freq = parent_ctx.freq.label
    c_freq = child_ctx.freq.label

    # 父级 → 次级别 约束
    if p_regime in (TrendRegime.TREND_UP, TrendRegime.SINGLE_UP) and p_leg == Direction.UP:
        code = "support_long"
        constraint = f"父级{p_freq}({pair['parent_trend']}/{p_bias})向上延伸：次级别回调按回踩对待，次级别买点可信度提升"
    elif p_regime in (TrendRegime.TREND_DOWN, TrendRegime.SINGLE_DOWN) and p_leg == Direction.DOWN:
        code = "restrict_long"
        constraint = f"父级{p_freq}({pair['parent_trend']}/{p_bias})向下延伸：次级别反弹仅按反弹对待（逆父级）"
    elif p_regime in (TrendRegime.TREND_DOWN, TrendRegime.SINGLE_DOWN):
        code = "restrict_long"
        constraint = f"父级{p_freq}({pair['parent_trend']}/{p_bias})偏空：次级别多头信号仅按反弹对待"
    elif p_regime in (TrendRegime.TREND_UP, TrendRegime.SINGLE_UP):
        code = "support_long"
        constraint = f"父级{p_freq}({pair['parent_trend']}/{p_bias})偏多：次级别回调按回踩对待"
    elif p_state.get("phase") == 0:
        code = "turning"
        constraint = f"父级{p_freq}处于{p_state.get('state_zh')}：次级别需出现反向笔确认父级转折（第91/102课）"
    else:
        code = "neutral"
        constraint = f"父级{p_freq}({pair['parent_trend']}/{p_bias})中枢震荡：次级别按中枢震荡/第三类买卖点处理"

    # 次级别 → 父级 影响：优先父级买卖点，其次父级当前笔/线段
    bsps = pair["parent_bsps"]
    legs = pair["parent_legs"]
    latest_bsp = bsps[0] if bsps else None
    latest_leg = next((x for x in legs if x.get("level") == "bi"), legs[-1] if legs else None)
    child_div = latest_bsp["child_divergence"] if latest_bsp else (latest_leg.get("child_divergence") if latest_leg else {})
    child_bsp = latest_bsp["child_bsp"] if latest_bsp else (latest_leg.get("child_bsp") if latest_leg else None)
    direction = "neutral"
    mutual_state = "父子结构待确认"
    note = constraint
    if latest_bsp is not None:
        direction = "bullish" if latest_bsp["is_buy"] else "bearish"
        if latest_bsp["confirmed"]:
            mutual_state = "区间套确认（次级别→父级别买卖点）"
        elif child_div.get("kind") == "力度扩张":
            mutual_state = "父子确认偏弱/背驰段不成立"
        elif child_div.get("kind") in ("趋势背驰", "盘整背驰", "笔背驰"):
            mutual_state = "次级别背驰，父级别买卖点待次级别买卖点确认"
        else:
            mutual_state = "父级别买卖点尚未得到次级别背驰确认"
        note = latest_bsp["detail"]
    elif latest_leg is not None:
        kind = child_div.get("kind", "数据不足")
        leg_dir = latest_leg["dir"]
        if kind in ("趋势背驰", "盘整背驰", "笔背驰"):
            direction = "bullish" if leg_dir == "down" else "bearish"
            mutual_state = f"次级别{kind}→父级别当前{'向下' if leg_dir == 'down' else '向上'}笔/线段酝酿买卖点"
            note = latest_leg.get("text", "")
        elif kind == "力度扩张":
            mutual_state = "次级别力度扩张→父级别当前笔/线段尚未背驰"
            note = latest_leg.get("text", "")
        else:
            mutual_state = f"次级别{kind}→父级别当前笔/线段未背驰"
            note = latest_leg.get("text", constraint)

    turning = _turning_note(p_freq, c_freq, p_state, c_state)
    if turning:
        mutual_state = f"{mutual_state}；{turning}"

    # 递归构成校验（第17/18课）
    pv = pair["parent_pivot"]
    recursive = {
        "parent_freq": p_freq,
        "child_freq": c_freq,
        "status": "insufficient",
        "note": "父级别暂无有效中枢",
        "child_zs_count": 0,
        "child_segs": 0,
    }
    if pv:
        ok = pv["child_zs_count"] >= 1 or pv["child_segs"] >= 3
        recursive.update(
            {
                "status": "ok" if ok else "insufficient",
                "note": pv["note"],
                "child_zs_count": pv["child_zs_count"],
                "child_segs": pv["child_segs"],
                "child_overlap": pv.get("child_overlap"),
            }
        )

    # 次级别新鲜信号（用于顺/逆父级判断）
    c_fresh = fresh_signal(child_report, child_ctx.config.recent_bsp_bars)

    return {
        "parent_freq": p_freq,
        "child_freq": c_freq,
        "parent_trend": pair["parent_trend"],
        "child_trend": pair["child_trend"],
        "parent_leg": None if p_leg is None else p_leg.zh,
        "child_leg": None if c_leg is None else c_leg.zh,
        "constraint_code": code,
        "parent_constraint": constraint,
        "mutual_state": mutual_state,
        "direction": direction,
        "note": note,
        "turning_note": turning,
        "parent_bsp": latest_bsp,
        "child_divergence": child_div,
        "child_bsp": child_bsp,
        "child_fresh": c_fresh,
        "bi_state_relation": rel,
        "parent_bi_state": p_state,
        "child_bi_state": c_state,
        "recursive": recursive,
    }


def _chain_confirmations(
    entries: Sequence[Tuple[AnalysisReport, AnalysisContext]],
    focus_freq: Optional[Any],
) -> Tuple[List[Dict[str, Any]], str, int, Optional[Dict[str, Any]]]:
    idx = len(entries) - 1
    if focus_freq is not None:
        for i, (rep, ctx) in enumerate(entries):
            if ctx.freq == focus_freq:
                idx = i
                break
    focus_rep, focus_ctx = entries[idx]
    bsp = _latest_bsp(focus_ctx)
    if bsp is None:
        return [], "聚焦级别暂无买卖点", 0, None
    daily_parent = not focus_ctx.freq.is_intraday
    t0 = bsp.line.begin_raw.dt
    t1 = bsp.line.end_raw.dt
    direction = bsp.line.direction
    focus_brief = _bsp_brief(focus_ctx, bsp)
    out: List[Dict[str, Any]] = []
    depth = 0
    consecutive = True
    for j in range(idx - 1, -1, -1):
        _rep_c, ctx_c = entries[j]
        child_bars = _child_bars_in_range(ctx_c, t0, t1, daily_parent)
        if not child_bars:
            out.append(
                {
                    "freq": ctx_c.freq.label,
                    "status": "次级别数据未覆盖该父级别买卖点区间",
                    "covered": False,
                    "confirmed": False,
                    "child_divergence": {},
                    "child_bsp": None,
                }
            )
            consecutive = False
            continue
        div = _child_divergence_in_range(ctx_c, t0, t1, direction, daily_parent)
        cb = _child_bsp_in_range(ctx_c, t0, t1, bsp.is_buy, float(bsp.price), bsp.raw_bar.dt, daily_parent)
        div_ok = div["kind"] in ("趋势背驰", "盘整背驰", "笔背驰")
        confirmed = bool(div_ok and cb is not None)
        if confirmed:
            status = "区间套确认（次级别背驰+买卖点）"
        elif div_ok:
            status = "次级别背驰，待次级别买卖点确认"
        elif div["kind"] == "力度扩张":
            status = "次级别力度扩张，背驰段不成立"
        else:
            status = f"次级别{div['kind']}，未确认"
        out.append(
            {
                "freq": ctx_c.freq.label,
                "status": status,
                "covered": True,
                "confirmed": confirmed,
                "child_divergence": div,
                "child_bsp": cb,
            }
        )
        if confirmed and consecutive:
            depth += 1
        else:
            consecutive = False

    if out and out[0].get("covered") and out[0].get("child_divergence", {}).get("kind") == "力度扩张":
        chain_status = "次级别力度扩张，父级别背驰段不成立"
    elif depth > 0:
        chain_status = f"区间套逐级确认（{depth}级：{'→'.join([focus_ctx.freq.label] + [x['freq'] for x in out[:depth]])}）"
    elif any(x.get("confirmed") for x in out):
        chain_status = "区间套部分确认"
    else:
        chain_status = "区间套待次级别确认"
    if not bsp.is_sure:
        chain_status = "待确认买卖点；" + chain_status
    return out, chain_status, depth, focus_brief


def _small_to_large(
    entries: Sequence[Tuple[AnalysisReport, AnalysisContext]],
    focus_ctx: AnalysisContext,
) -> Dict[str, Any]:
    small_ctx = entries[0][1]
    recent = max(small_ctx.config.recent_bsp_bars, 10)
    sb = _fresh_bsp(small_ctx, recent)
    s_state = compute_bi_state(small_ctx)
    direction: Optional[str] = None
    from_desc = ""
    if sb is not None:
        direction = "bullish" if sb.is_buy else "bearish"
        from_desc = f"{small_ctx.freq.label}{_bsp_label(sb)}@{float(sb.price):.2f}（{small_ctx.bars_ago(sb.raw_bar.idx)}根前）"
    elif s_state.get("phase") == 0:
        # 向下笔底分型构造→潜在向上转折；向上笔顶分型构造→潜在向下转折
        direction = "bullish" if s_state.get("dir_num") == -1 else "bearish"
        from_desc = f"{small_ctx.freq.label}{s_state.get('state_zh')}"
    if direction is None:
        return {
            "active": False,
            "direction": "neutral",
            "from_level": small_ctx.freq.label,
            "to_level": focus_ctx.freq.label,
            "leg_divergence": False,
            "leg_divergence_rate": None,
            "necessary_condition_met": False,
            "detail": "最小级别暂无新鲜转折信号（无新鲜买卖点、无分型构造）",
        }
    div, rate = leg_momentum_divergence(focus_ctx)
    need_buy = direction == "bullish"
    focus_all = list(focus_ctx.engine.bs_points) + list(focus_ctx.engine.seg_bs_points)
    t3 = [
        b
        for b in focus_all
        if any(t in (BspType.T3A, BspType.T3B) for t in b.types) and focus_ctx.bars_ago(b.raw_bar.idx) <= 60
    ]
    cond_met = any(b.is_buy == need_buy for b in t3)
    focus_idx = next((i for i, (_r, c) in enumerate(entries) if c.freq == focus_ctx.freq), None)
    if not cond_met and focus_idx is not None and focus_idx >= 1:
        c_ctx = entries[focus_idx - 1][1]
        c_all = list(c_ctx.engine.bs_points) + list(c_ctx.engine.seg_bs_points)
        ct3 = [
            b
            for b in c_all
            if any(t in (BspType.T3A, BspType.T3B) for t in b.types) and c_ctx.bars_ago(b.raw_bar.idx) <= 40
        ]
        cond_met = any(b.is_buy == need_buy for b in ct3)
    leg = leg_direction(focus_ctx)
    dzh = "偏多" if direction == "bullish" else "偏空"
    detail = (
        f"小转大观察：{from_desc}（{dzh}）→ 聚焦级别{focus_ctx.freq.label}当前"
        f"{leg.zh if leg is not None else '-'}笔力度{'衰减' if div else '未衰减'}"
    )
    if rate is not None:
        detail += f"（面积比{rate:.2f}）"
    detail += (
        f"；第44课必要条件（{focus_ctx.freq.label}最后一个次级别中枢出现第三类"
        f"{'买点' if need_buy else '卖点'}）：{'已满足' if cond_met else '未满足（仅预警）'}"
    )
    return {
        "active": bool(div),
        "direction": direction,
        "from_level": small_ctx.freq.label,
        "to_level": focus_ctx.freq.label,
        "leg_divergence": bool(div),
        "leg_divergence_rate": None if rate is None else round(rate, 3),
        "necessary_condition_met": bool(cond_met),
        "detail": detail,
    }


def _high_to_low(
    entries: Sequence[Tuple[AnalysisReport, AnalysisContext]],
    focus_ctx: AnalysisContext,
    pair_relations: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    constraints = []
    for rel in pair_relations:
        constraints.append(
            {
                "level": rel["child_freq"],
                "from": rel["parent_freq"],
                "code": rel["constraint_code"],
                "text": rel["parent_constraint"],
            }
        )
    f_state = compute_bi_state(focus_ctx)
    focus_idx = next((i for i, (_r, c) in enumerate(entries) if c.freq == focus_ctx.freq), None)
    parts = [f"聚焦级别{focus_ctx.freq.label}笔状态{f_state.get('state', '-')}（{f_state.get('state_zh', '')}）"]
    if focus_idx is not None and focus_idx >= 1:
        c_ctx = entries[focus_idx - 1][1]
        c_state = compute_bi_state(c_ctx)
        rel = bi_state_relation(c_state, f_state)
        parts.append(f"次级别{c_ctx.freq.label}笔状态{c_state.get('state', '-')}（{c_state.get('state_zh', '')}）")
        parts.append(f"表里关系：{rel['relation']}（{rel['note']}）")
    return {"constraints": constraints, "summary": "；".join(parts)}


def build_level_influence(
    entries: Sequence[Tuple[AnalysisReport, AnalysisContext]],
    focus_freq: Optional[Any] = None,
) -> LevelInfluenceReport:
    """构建多级别父级—次级互相影响报告（按频率升序 entries）。"""
    ordered = sorted(entries, key=lambda x: x[1].freq.seconds)
    if not ordered:
        return LevelInfluenceReport(levels=[], composite="无可用级别")
    labels = [ctx.freq.label for _rep, ctx in ordered]
    level_states = [_level_state(rep, ctx) for rep, ctx in ordered]

    pair_relations: List[Dict[str, Any]] = []
    for i in range(len(ordered) - 1):
        c_rep, c_ctx = ordered[i]
        p_rep, p_ctx = ordered[i + 1]
        pair_relations.append(_pair_influence(p_rep, p_ctx, c_rep, c_ctx))
    pair_relations.reverse()  # 大级别→小级别 展示（如 1d→60m、60m→30m ...）

    # 聚焦级别：优先指定（如日线），否则取最大级别
    focus_idx = len(ordered) - 1
    if focus_freq is not None:
        for i, (_r, c) in enumerate(ordered):
            if c.freq == focus_freq:
                focus_idx = i
                break
    focus_rep, focus_ctx = ordered[focus_idx]

    chain, chain_status, chain_depth, focus_bsp_brief = _chain_confirmations(ordered, focus_freq)
    s2l = _small_to_large(ordered, focus_ctx)
    h2l = _high_to_low(ordered, focus_ctx, pair_relations)
    recursive_checks = [
        {
            "parent_freq": rel["parent_freq"],
            "child_freq": rel["child_freq"],
            "status": rel["recursive"]["status"],
            "note": rel["recursive"]["note"],
        }
        for rel in pair_relations
    ]

    # ---- 信号项（进入多级别共振/评分） ----
    items: List[SignalItem] = []
    seen = set()

    def _add(item: SignalItem) -> None:
        key = (item.code, item.direction, item.name)
        if key in seen:
            return
        seen.add(key)
        items.append(item)

    for rel in pair_relations:
        p_f, c_f = rel["parent_freq"], rel["child_freq"]
        pb = rel.get("parent_bsp")
        anchor = None if not pb else pb["price"]
        ago = None if not pb else pb.get("bars_ago")
        ms = rel["mutual_state"]
        if pb is not None and pb.get("confirmed"):
            _add(
                SignalItem(
                    code="li_parent_child_confirm",
                    name=f"{p_f}↔{c_f} 区间套确认",
                    category=SignalCategory.MTF_RESONANCE,
                    direction=rel["direction"],
                    score=66.0,
                    confidence="confirmed",
                    description=rel["note"],
                    source_repo="fused",
                    price_anchor=anchor,
                    bars_ago=ago,
                    meta={"parent": p_f, "child": c_f, "bsp": pb["label"]},
                )
            )
        elif pb is not None and ("偏弱" in ms or "不成立" in ms):
            _add(
                SignalItem(
                    code="li_parent_child_weak",
                    name=f"{p_f}↔{c_f} 父子确认偏弱",
                    category=SignalCategory.MTF_RESONANCE,
                    direction="warning",
                    score=58.0,
                    confidence="confirmed",
                    description=rel["note"],
                    source_repo="fused",
                    price_anchor=anchor,
                    bars_ago=ago,
                    meta={"parent": p_f, "child": c_f},
                )
            )
        elif "酝酿买卖点" in ms or "待次级别买卖点确认" in ms:
            _add(
                SignalItem(
                    code="li_child_divergence",
                    name=f"{c_f}→{p_f} 次级别背驰",
                    category=SignalCategory.MTF_RESONANCE,
                    direction=rel["direction"],
                    score=60.0,
                    confidence="tentative",
                    description=rel["note"],
                    source_repo="fused",
                    price_anchor=anchor,
                    bars_ago=ago,
                    meta={"parent": p_f, "child": c_f},
                )
            )
        if rel.get("turning_note") and ("尚未从低级别开始" in rel["turning_note"] or "低级别先动" in rel["turning_note"]):
            _add(
                SignalItem(
                    code="li_turning_consistency",
                    name=f"{p_f}↔{c_f} 笔状态表里",
                    category=SignalCategory.MTF_RESONANCE,
                    direction="warning",
                    score=56.0,
                    confidence="confirmed",
                    description=rel["turning_note"],
                    source_repo="fused",
                    bars_ago=0,
                    meta={"parent": p_f, "child": c_f},
                )
            )
        cf = rel.get("child_fresh")
        if cf is not None:
            if rel["constraint_code"] == "restrict_long" and cf.get("direction") == "bullish":
                _add(
                    SignalItem(
                        code="li_against_parent",
                        name=f"{c_f}逆父级反弹",
                        category=SignalCategory.MTF_RESONANCE,
                        direction="warning",
                        score=56.0,
                        confidence="confirmed",
                        description=f"{rel['parent_constraint']}；次级别{c_f}{cf['name']}仅按反弹对待",
                        source_repo="fused",
                        price_anchor=cf.get("price_anchor"),
                        bars_ago=cf.get("bars_ago"),
                        meta={"parent": p_f, "child": c_f},
                    )
                )
            elif rel["constraint_code"] == "support_long" and cf.get("direction") == "bullish":
                _add(
                    SignalItem(
                        code="li_with_parent",
                        name=f"{c_f}顺父级回踩买点",
                        category=SignalCategory.MTF_RESONANCE,
                        direction="bullish",
                        score=56.0,
                        confidence="confirmed",
                        description=f"{rel['parent_constraint']}；次级别{c_f}{cf['name']}可信度提升",
                        source_repo="fused",
                        price_anchor=cf.get("price_anchor"),
                        bars_ago=cf.get("bars_ago"),
                        meta={"parent": p_f, "child": c_f},
                    )
                )

    if focus_bsp_brief is not None and focus_bsp_brief.get("sure") and chain_depth > 0:
        _add(
            SignalItem(
                code="li_chain_confirm",
                name=f"{focus_ctx.freq.label}六级别区间套确认({chain_depth}级)",
                category=SignalCategory.MTF_RESONANCE,
                direction="bullish" if focus_bsp_brief["is_buy"] else "bearish",
                score=70.0,
                confidence="confirmed",
                description=f"{focus_ctx.freq.label}{focus_bsp_brief['label']}@{focus_bsp_brief['price']:.2f}：{chain_status}",
                source_repo="fused",
                price_anchor=focus_bsp_brief["price"],
                bars_ago=focus_bsp_brief.get("bars_ago"),
                meta={"depth": chain_depth, "focus": focus_ctx.freq.label},
            )
        )
    elif focus_bsp_brief is not None and focus_bsp_brief.get("sure") and "不成立" in chain_status:
        _add(
            SignalItem(
                code="li_chain_invalid",
                name=f"{focus_ctx.freq.label}区间套不成立",
                category=SignalCategory.MTF_RESONANCE,
                direction="warning",
                score=62.0,
                confidence="confirmed",
                description=f"{focus_ctx.freq.label}{focus_bsp_brief['label']}：{chain_status}",
                source_repo="fused",
                price_anchor=focus_bsp_brief["price"],
                bars_ago=focus_bsp_brief.get("bars_ago"),
                meta={"focus": focus_ctx.freq.label},
            )
        )
    if s2l.get("active"):
        _add(
            SignalItem(
                code="li_small_to_large",
                name="小转大观察",
                category=SignalCategory.MTF_RESONANCE,
                direction=s2l["direction"],
                score=62.0,
                confidence="tentative" if not s2l.get("necessary_condition_met") else "confirmed",
                description=s2l["detail"],
                source_repo="fused",
                bars_ago=0,
                meta={
                    "from": s2l["from_level"],
                    "to": s2l["to_level"],
                    "necessary_condition_met": s2l["necessary_condition_met"],
                },
            )
        )

    # ---- 综合描述 ----
    state_txt = " / ".join(
        f"{st['freq']}{st['bi_state']}" for st in level_states
    )
    key_pairs = [rel for rel in pair_relations if rel.get("parent_bsp") is not None or rel.get("turning_note")]
    pair_txt = "；".join(
        f"{r['parent_freq']}→{r['child_freq']}：{r['mutual_state']}" for r in key_pairs[:5]
    )
    parts = [f"级别状态（小→大）：{state_txt}"]
    if pair_txt:
        parts.append(pair_txt)
    if focus_bsp_brief is not None:
        parts.append(f"{focus_ctx.freq.label}最近买卖点{focus_bsp_brief['label']}：{chain_status}")
    else:
        parts.append(f"{focus_ctx.freq.label}暂无买卖点")
    parts.append(s2l.get("detail", ""))
    parts.append(h2l.get("summary", ""))
    composite = "；".join(x for x in parts if x) + "。"

    return LevelInfluenceReport(
        levels=labels,
        level_states=level_states,
        pair_relations=pair_relations,
        chain_confirmations=chain,
        chain_status=chain_status,
        chain_depth=chain_depth,
        small_to_large=s2l,
        high_to_low=h2l,
        recursive_checks=recursive_checks,
        composite=composite,
        items=items,
    )
