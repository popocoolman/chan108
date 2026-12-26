from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..core.enums import BiasStance, SignalCategory, TrendRegime
from ..core.models import AnalysisReport, MultiLevelReport, SignalItem
from .context import AnalysisContext
from .propagation import (
    build_bi_state_relations,
    build_propagation,
    build_top_down,
    composite_view,
    level_state,
)

_BULLISH = {BiasStance.BULLISH, BiasStance.CAUTIOUS_BULLISH}
_BEARISH = {BiasStance.BEARISH, BiasStance.CAUTIOUS_BEARISH}


def _latest_bsp(report: AnalysisReport) -> Optional[Dict[str, Any]]:
    bsps = [
        s
        for s in report.opportunities.items + report.risks.items
        if s.category in (SignalCategory.CHAN_BSP, SignalCategory.CHAN_SEG_BSP)
    ]
    if not bsps:
        return None
    fresh = min(bsps, key=lambda s: s.bars_ago if s.bars_ago is not None else 10**9)
    return {
        "name": fresh.name,
        "direction": fresh.direction,
        "bars_ago": fresh.bars_ago,
        "price_anchor": fresh.price_anchor,
    }


def _snapshot(report: AnalysisReport, ctx: AnalysisContext) -> Dict[str, Any]:
    return {
        "freq": ctx.freq.label,
        "as_of": report.as_of,
        "bar_count": report.bar_count,
        "close": report.current_price,
        "bias": report.bias.value,
        "bias_zh": report.bias_zh,
        "net_score": round(report.net_score, 2),
        "regime": report.structure_type.regime.value,
        "regime_zh": report.structure_type.regime_zh,
        "pivot_zone_zh": report.position.pivot_zone_zh,
        "opportunity_score": round(report.opportunities.score, 1),
        "risk_score": round(report.risks.score, 1),
        "latest_bsp": _latest_bsp(report),
    }


def _zs_resonance(entries: Sequence[Tuple[AnalysisReport, AnalysisContext]]) -> str:
    """Find the widest pivot overlap shared by at least two levels."""
    intervals: List[Tuple[str, float, float]] = []
    for report, ctx in entries:
        az = report.position.active_zs
        if az and az.get("zd") is not None and az.get("zg") is not None:
            intervals.append((ctx.freq.label, float(az["zd"]), float(az["zg"])))
    if len(intervals) < 2:
        return "无"
    best: Optional[Tuple[int, float, float, List[str]]] = None
    for _, lo_c, _ in intervals:
        cover = [(lbl, zd, zg) for lbl, zd, zg in intervals if zd <= lo_c < zg]
        if len(cover) < 2:
            continue
        hi_c = min(zg for _, _, zg in cover)
        if hi_c <= lo_c:
            continue
        cand = (len(cover), lo_c, hi_c, [lbl for lbl, _, _ in cover])
        if best is None or (cand[0], cand[2] - cand[1]) > (best[0], best[2] - best[1]):
            best = cand
    if best is None:
        return "无"
    cnt, lo, hi, labels = best
    return f"多级别中枢重叠[{lo:.2f},{hi:.2f}]({cnt}个级别: {'/'.join(labels)})"


def _interval_nesting(entries: Sequence[Tuple[AnalysisReport, AnalysisContext]]) -> List[str]:
    out: List[str] = []
    for i in range(len(entries) - 1):
        hi_rep, hi_ctx = entries[i + 1]
        lo_rep, lo_ctx = entries[i]
        hs, ls = hi_ctx.current_seg, lo_ctx.current_seg
        if hs is None or ls is None:
            missing = "/".join(
                ctx.freq.label for ctx, seg in ((lo_ctx, ls), (hi_ctx, hs)) if seg is None
            )
            out.append(f"{missing}暂无有效线段，未形成区间套比较")
            continue
        h_lo, h_hi = min(hs.begin_val, hs.end_val), max(hs.begin_val, hs.end_val)
        l_lo, l_hi = min(ls.begin_val, ls.end_val), max(ls.begin_val, ls.end_val)
        if l_lo >= h_lo * 0.999 and l_hi <= h_hi * 1.001:
            span = h_hi - h_lo
            pos = (l_hi - h_lo) / span * 100.0 if span > 1e-12 else 0.0
            out.append(
                f"{lo_ctx.freq.label}线段[{l_lo:.2f},{l_hi:.2f}]嵌套于{hi_ctx.freq.label}线段[{h_lo:.2f},{h_hi:.2f}]内，"
                f"处于{pos:.1f}%分位"
            )
        else:
            out.append(
                f"{lo_ctx.freq.label}线段[{l_lo:.2f},{l_hi:.2f}]超出{hi_ctx.freq.label}线段[{h_lo:.2f},{h_hi:.2f}]范围，未形成嵌套"
            )
    return out


def build_multi_level_report(
    entries: Sequence[Tuple[AnalysisReport, AnalysisContext]],
    level_meta: Optional[Dict[str, Dict[str, Any]]] = None,
) -> MultiLevelReport:
    """跨周期双向联立：小→大逐级传导 + 大→小约束（区间套/中枢共振/大中枢小停顿）."""
    ordered = sorted(entries, key=lambda x: x[1].freq.seconds)
    labels = [ctx.freq.label for _, ctx in ordered]
    meta_map = level_meta or {}
    snapshots = [_snapshot(rep, ctx) for rep, ctx in ordered]

    # ---- 逐级状态：小→大传导 & 大→小约束 ----
    states = [level_state(rep, ctx, meta_map.get(ctx.freq.label)) for rep, ctx in ordered]
    chain, depth, s2l_warning, prop_items = build_propagation(states)
    constraints, qjt, td_items = build_top_down(states)
    bi_state_relations, bs_items = build_bi_state_relations(states)
    for snap, st in zip(snapshots, states):
        snap["last_bar_complete"] = st["last_bar_complete"]
        snap["current_leg"] = st["leg_direction_zh"] or "-"
        snap["bi_state"] = st.get("bi_state_code", "")
        snap["bi_state_zh"] = st.get("bi_state_zh", "")
        snap["boll_bw_pct"] = st.get("boll_bw_pct")
        snap["fresh_signal"] = (
            f"{st['fresh_signal']['name']}({st['fresh_signal']['bars_ago']}根前)"
            if st["fresh_signal"] is not None
            else "-"
        )
        snap["upward_influence"] = ""
        snap["downward_constraint"] = ""
    for c in chain:
        for snap in snapshots:
            if snap["freq"] == c["to"]:
                if c["transmitted"] is True:
                    snap["upward_influence"] = f"受{c['from']}传导：{c['note']}"
                elif c["small_signal"]:
                    snap["upward_influence"] = f"{c['from']}信号未传导：{c['note']}"
    for cons in constraints:
        for snap in snapshots:
            if snap["freq"] == cons["level"]:
                snap["downward_constraint"] = cons["text"]

    biases = [rep.bias for rep, _ in ordered]
    largest = biases[-1]
    smallest = biases[0]
    total = len(biases)
    bull_cnt = sum(1 for b in biases if b in _BULLISH)
    bear_cnt = sum(1 for b in biases if b in _BEARISH)
    if bull_cnt == total:
        alignment = "多头共振"
    elif bear_cnt == total:
        alignment = "空头共振"
    elif largest in _BEARISH and smallest in _BULLISH:
        alignment = "大小背离(大级别空/小级别多)"
    elif largest in _BULLISH and smallest in _BEARISH:
        alignment = "大小背离(大级别多/小级别空)"
    elif total >= 3 and bull_cnt >= 0.7 * total:
        alignment = "多头占优(多数级别偏多)"
    elif total >= 3 and bear_cnt >= 0.7 * total:
        alignment = "空头占优(多数级别偏空)"
    else:
        alignment = "震荡分化"

    zs_res = _zs_resonance(ordered)
    nesting = _interval_nesting(ordered)

    hi_rep = ordered[-1][0]
    lo_rep = ordered[0][0]
    hi_regime = hi_rep.structure_type.regime
    lo_regime = lo_rep.structure_type.regime
    vibrate = "无"
    if hi_regime in (TrendRegime.PIVOT_CONSOLIDATION, TrendRegime.SYMMETRY_CONSOLIDATION):
        if lo_regime in (TrendRegime.PIVOT_CONSOLIDATION, TrendRegime.SYMMETRY_CONSOLIDATION):
            vibrate = "大中枢小停顿(大小级别同时盘整)"
        elif any("区间震荡" in p for p in lo_rep.structure_type.multi_bi_patterns):
            vibrate = "大中枢小停顿(大级别中枢内小级别区间震荡)"

    difs = [ctx.last_bar.ind.dif for _, ctx in ordered]
    if all(d > 0 for d in difs):
        macd_res = "多级别MACD零轴上方"
    elif all(d < 0 for d in difs):
        macd_res = "多级别MACD零轴下方"
    else:
        macd_res = "MACD零轴分化"

    items: List[SignalItem] = []
    if alignment == "多头共振":
        items.append(
            SignalItem(
                code="mtf_bullish_resonance",
                name="多级别多头共振",
                category=SignalCategory.MTF_RESONANCE,
                direction="bullish",
                score=72.0,
                confidence="confirmed",
                description=f"{'/'.join(labels)} 各级别综合倾向一致偏多",
                source_repo="fused",
                bars_ago=0,
                meta={"levels": labels},
            )
        )
    elif alignment == "空头共振":
        items.append(
            SignalItem(
                code="mtf_bearish_resonance",
                name="多级别空头共振",
                category=SignalCategory.MTF_RESONANCE,
                direction="bearish",
                score=72.0,
                confidence="confirmed",
                description=f"{'/'.join(labels)} 各级别综合倾向一致偏空",
                source_repo="fused",
                bars_ago=0,
                meta={"levels": labels},
            )
        )
    elif alignment.startswith("大小背离"):
        direction = "warning" if "大级别空" in alignment else "neutral"
        items.append(
            SignalItem(
                code="mtf_divergence",
                name=alignment,
                category=SignalCategory.MTF_RESONANCE,
                direction=direction,
                score=58.0,
                confidence="confirmed",
                description=f"大小级别方向不一致：{alignment}，小级别行情受大级别约束",
                source_repo="fused",
                bars_ago=0,
                meta={"levels": labels},
            )
        )
    elif alignment.startswith("多头占优"):
        items.append(
            SignalItem(
                code="mtf_bullish_majority",
                name=alignment,
                category=SignalCategory.MTF_RESONANCE,
                direction="bullish",
                score=64.0,
                confidence="confirmed",
                description=f"{'/'.join(labels)} 多数级别偏多（{bull_cnt}/{total}）",
                source_repo="fused",
                bars_ago=0,
                meta={"levels": labels, "bull_cnt": bull_cnt, "total": total},
            )
        )
    elif alignment.startswith("空头占优"):
        items.append(
            SignalItem(
                code="mtf_bearish_majority",
                name=alignment,
                category=SignalCategory.MTF_RESONANCE,
                direction="bearish",
                score=64.0,
                confidence="confirmed",
                description=f"{'/'.join(labels)} 多数级别偏空（{bear_cnt}/{total}）",
                source_repo="fused",
                bars_ago=0,
                meta={"levels": labels, "bear_cnt": bear_cnt, "total": total},
            )
        )
    if zs_res != "无":
        items.append(
            SignalItem(
                code="mtf_zs_resonance",
                name="多级别中枢重叠",
                category=SignalCategory.PIVOT,
                direction="neutral",
                score=55.0,
                confidence="confirmed",
                description=zs_res,
                source_repo="fused",
                bars_ago=0,
            )
        )
    if vibrate != "无":
        items.append(
            SignalItem(
                code="mtf_vibrate",
                name="大中枢小停顿",
                category=SignalCategory.PATTERN,
                direction="neutral",
                score=52.0,
                confidence="confirmed",
                description=vibrate,
                source_repo="fused",
                bars_ago=0,
            )
        )

    items.extend(prop_items)
    items.extend(td_items)
    items.extend(bs_items)

    # 第90课：低级别中阴 + 高级别BOLL收口 → 中阴结束时间提示
    zy_idx = [idx for idx, s in enumerate(states) if s.get("zhongyin", {}).get("active")]
    zy_levels = [states[idx] for idx in zy_idx]
    squeeze_pick: Optional[Tuple[int, Dict[str, Any]]] = None
    for idx in zy_idx:
        # 第90课：一个5分钟的中阴过程对应看30分钟BOLL（约高2~3个级别）
        for cand in states[idx + 2 : idx + 4]:
            if cand.get("boll_bw_pct") is not None and cand["boll_bw_pct"] <= 20.0:
                squeeze_pick = (idx, cand)
                break
        if squeeze_pick is not None:
            break
    if squeeze_pick is None:
        for idx in zy_idx:
            for cand in states[idx + 1 :]:
                if cand.get("boll_bw_pct") is not None and cand["boll_bw_pct"] <= 20.0:
                    squeeze_pick = (idx, cand)
                    break
            if squeeze_pick is not None:
                break
    zy_hint = ""
    if zy_levels:
        zy_txt = "、".join(
            f"{s['freq']}{s['zhongyin'].get('stage', '')}"
            + (f"/{s['zhongyin']['health']}" if s["zhongyin"].get("health") else "")
            for s in zy_levels
        )
        if squeeze_pick is not None:
            zy_i, sq = squeeze_pick
            zy_hint = (
                f"中阴提示：{zy_txt}；{sq['freq']}BOLL带宽处于低{sq['boll_bw_pct']:.0f}%分位（收口），"
                f"中阴结束时间临近（第90课：{states[zy_i]['freq']}中阴对应看{sq['freq']}BOLL收口）"
            )
            items.append(
                SignalItem(
                    code="mtf_zhongyin_boll",
                    name="中阴+高级别BOLL收口",
                    category=SignalCategory.MTF_RESONANCE,
                    direction="neutral",
                    score=55.0,
                    confidence="confirmed",
                    description=zy_hint,
                    source_repo="fused",
                    bars_ago=0,
                    meta={"zhongyin_levels": [s["freq"] for s in zy_levels], "boll_level": sq["freq"]},
                )
            )
        else:
            zy_hint = f"中阴提示：{zy_txt}"

    view = composite_view(states, alignment, depth, s2l_warning, qjt)
    if zy_hint:
        view = f"{view} {zy_hint}" if view else zy_hint

    report = MultiLevelReport(
        levels=labels,
        alignment_state=alignment,
        zs_resonance=zs_res,
        vibrate_signal=vibrate,
        macd_resonance=macd_res,
        interval_nesting=nesting,
        per_level_snapshot=snapshots,
        propagation_chain=chain,
        transmission_depth=depth,
        small_to_large_warning=s2l_warning,
        top_down_constraints=constraints,
        qjt_confirmations=qjt,
        bi_state_relations=bi_state_relations,
        zhongyin_hint=zy_hint,
        composite_view=view,
        items=items,
    )
    summary_parts = [f"级别：{'/'.join(labels)}", f"排列：{alignment}", f"中枢：{zs_res}", f"MACD：{macd_res}"]
    if vibrate != "无":
        summary_parts.append(vibrate)
    if depth > 0:
        summary_parts.append(f"逐级传导深度{depth}级")
    if s2l_warning != "无":
        summary_parts.append(s2l_warning)
    if zy_hint:
        summary_parts.append(zy_hint)
    confirmed = [q for q in qjt if q.startswith("区间套确认")]
    if confirmed:
        summary_parts.append(confirmed[0])
    elif nesting:
        summary_parts.append(nesting[0])
    report.summary = "；".join(summary_parts) + "。"
    return report
