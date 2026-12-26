from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..core.enums import BiasStance, Direction, SignalCategory
from ..core.models import AnalysisReport, SignalItem
from .chan_rules import bi_state_relation, boll_bandwidth_percentile, compute_bi_state
from .context import AnalysisContext

_REVERSAL_CATS = {
    SignalCategory.CHAN_BSP,
    SignalCategory.CHAN_SEG_BSP,
    SignalCategory.DIVERGENCE,
    SignalCategory.BI_END,
}
_BULL_STR = {BiasStance.BULLISH.value, BiasStance.CAUTIOUS_BULLISH.value}
_BEAR_STR = {BiasStance.BEARISH.value, BiasStance.CAUTIOUS_BEARISH.value}


def fresh_signal(report: AnalysisReport, recent: int) -> Optional[Dict[str, Any]]:
    """Most recent fresh reversal-type signal (BSP / divergence / bi-end) of one level."""
    cands = [
        s
        for s in report.opportunities.items + report.risks.items
        if s.category in _REVERSAL_CATS and s.bars_ago is not None and s.bars_ago <= recent
    ]
    if not cands:
        return None
    cands.sort(key=lambda s: (s.bars_ago, -s.score))
    s = cands[0]
    return {
        "code": s.code,
        "name": s.name,
        "direction": s.direction,
        "bars_ago": s.bars_ago,
        "price_anchor": s.price_anchor,
        "category": s.category.value,
    }


def leg_direction(ctx: AnalysisContext) -> Optional[Direction]:
    """Direction of the currently forming leg (unfinished Bi, else last confirmed Bi)."""
    ubi = ctx.ubi
    if ubi is not None and ubi.raw_len >= 2:
        return ubi.direction
    if ctx.sure_bis:
        return ctx.sure_bis[-1].direction
    return None


def leg_momentum_divergence(ctx: AnalysisContext, rate_th: float = 0.9) -> Tuple[bool, Optional[float]]:
    """Whether the unfinished leg's MACD area is shrinking vs the previous same-direction Bi."""
    ubi = ctx.ubi
    if ubi is None or len(ubi.raw_bars) < 3 or not ctx.sure_bis:
        return False, None
    prev = next((b for b in reversed(ctx.sure_bis) if b.direction == ubi.direction), None)
    if prev is None:
        return False, None
    prev_area = prev.power_metric("area")
    if prev_area <= 1e-6:
        return False, None
    cur_area = 0.0
    for b in ubi.raw_bars:
        m = b.ind.macd
        if (ubi.direction == Direction.DOWN and m < 0) or (ubi.direction == Direction.UP and m > 0):
            cur_area += abs(m)
    rate = cur_area / prev_area
    return rate <= rate_th, rate


def level_state(
    report: AnalysisReport,
    ctx: AnalysisContext,
    meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Compact state of one level used by upward propagation and downward constraints."""
    recent = ctx.config.recent_bsp_bars
    leg = leg_direction(ctx)
    fresh = fresh_signal(report, recent)
    div, rate = leg_momentum_divergence(ctx)
    bs = compute_bi_state(ctx)
    bw_pct = boll_bandwidth_percentile(ctx)
    return {
        "freq": ctx.freq.label,
        "freq_seconds": ctx.freq.seconds,
        "close": report.current_price,
        "bias": report.bias.value,
        "bias_zh": report.bias_zh,
        "net_score": report.net_score,
        "regime_zh": report.structure_type.regime_zh,
        "pivot_zone": report.position.pivot_zone,
        "pivot_zone_zh": report.position.pivot_zone_zh,
        "leg_direction": None if leg is None else leg.value,
        "leg_direction_zh": None if leg is None else leg.zh,
        "last_sure_bi_direction": report.structure_type.current_bi_dir,
        "fresh_signal": fresh,
        "leg_divergence": bool(div),
        "leg_divergence_rate": None if rate is None else round(rate, 3),
        "bi_state": bs,
        "bi_state_code": bs.get("state", ""),
        "bi_state_zh": bs.get("state_zh", ""),
        "boll_bw_pct": None if bw_pct is None else round(bw_pct * 100.0, 1),
        "zhongyin": report.structure_type.zhongyin_state,
        "last_bar_complete": True if meta is None else bool(meta.get("last_bar_complete", True)),
        "source": "" if meta is None else str(meta.get("source", "")),
    }


def build_bi_state_relations(
    states: Sequence[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[SignalItem]]:
    """第91课 笔定理两重表里关系：相邻级别 (方向, 相位) 四状态联立过滤。"""
    relations: List[Dict[str, Any]] = []
    items: List[SignalItem] = []
    for i in range(len(states) - 1):
        small, big = states[i], states[i + 1]
        rel = bi_state_relation(small.get("bi_state", {}), big.get("bi_state", {}))
        relations.append(
            {
                "small": small["freq"],
                "big": big["freq"],
                "relation": rel["relation"],
                "severity": rel["severity"],
                "direction": rel["direction"],
                "note": rel["note"],
                "small_state": rel["small_state"],
                "big_state": rel["big_state"],
                "small_state_zh": rel["small_state_zh"],
                "big_state_zh": rel["big_state_zh"],
            }
        )
        if rel["severity"] == "warning":
            direction = rel["direction"] if rel["direction"] in ("bullish", "bearish") else "warning"
            items.append(
                SignalItem(
                    code="mtf_bi_state_warning",
                    name=f"笔状态表里: {rel['relation']}({small['freq']}→{big['freq']})",
                    category=SignalCategory.MTF_RESONANCE,
                    direction=direction,
                    score=58.0,
                    confidence="confirmed",
                    description=(
                        f"{big['freq']}{rel['big_state_zh']} + {small['freq']}{rel['small_state_zh']}：{rel['note']}"
                    ),
                    source_repo="fused",
                    bars_ago=0,
                    meta={
                        "small": small["freq"],
                        "big": big["freq"],
                        "big_state": rel["big_state"],
                        "small_state": rel["small_state"],
                    },
                )
            )
    return relations, items


def build_propagation(
    states: Sequence[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], int, str, List[SignalItem]]:
    """小→大逐级传导：小级别的新鲜转折信号是否已逐级传导至大级别。"""
    chain: List[Dict[str, Any]] = []
    for i in range(len(states) - 1):
        small, big = states[i], states[i + 1]
        fs = small["fresh_signal"]
        bf = big["fresh_signal"]
        transmitted: Optional[bool] = None
        note = ""
        if fs is not None:
            d = fs["direction"]
            dzh = "向上" if d == "bullish" else "向下" if d == "bearish" else d
            leg_match = (d == "bullish" and big["leg_direction"] == "up") or (
                d == "bearish" and big["leg_direction"] == "down"
            )
            if leg_match:
                transmitted = True
                note = f"{big['freq']}当前未完成笔已转向{dzh}"
            elif bf is not None and bf["direction"] == d:
                transmitted = True
                note = f"{big['freq']}同步出现同向信号：{bf['name']}"
            else:
                transmitted = False
                note = f"{big['freq']}仍处于{big['leg_direction_zh'] or '无方向'}笔延伸，{small['freq']}信号尚未传导"
        else:
            note = f"{small['freq']}无新鲜转折信号"
        chain.append(
            {
                "from": small["freq"],
                "to": big["freq"],
                "transmitted": transmitted,
                "note": note,
                "small_direction": None if fs is None else fs["direction"],
                "small_signal": None if fs is None else fs["name"],
                "big_leg_direction": big["leg_direction"],
                "big_fresh_signal": None if bf is None else bf["name"],
            }
        )

    # Transmission depth: consecutive levels from the smallest that agree on the reversal direction
    depth = 0
    d0: Optional[str] = None
    for st in states:
        fs = st["fresh_signal"]
        if depth == 0:
            if fs is None:
                break
            d0 = fs["direction"]
            depth = 1
        else:
            leg_match = (d0 == "bullish" and st["leg_direction"] == "up") or (
                d0 == "bearish" and st["leg_direction"] == "down"
            )
            if leg_match or (fs is not None and fs["direction"] == d0):
                depth += 1
            else:
                break

    items: List[SignalItem] = []
    warning = "无"
    smallest = states[0]
    largest = states[-1]
    fs0 = smallest["fresh_signal"]
    if fs0 is not None and len(states) >= 2:
        d = fs0["direction"]
        opp = "down" if d == "bullish" else "up"
        if largest["leg_direction"] == opp and largest["leg_divergence"]:
            rate = largest["leg_divergence_rate"]
            dzh = "偏多" if d == "bullish" else "偏空"
            # 第44课 小背驰-大转折定理：必要条件是大级别最后一个次级别中枢出现第三类买卖点
            lf = largest.get("fresh_signal")
            third_ok = bool(
                lf is not None
                and lf.get("category") in ("chan_bsp", "chan_seg_bsp")
                and ("3" in str(lf.get("code", "")) or "三" in str(lf.get("name", "")))
            )
            cond_txt = (
                f"大级别最后次级别中枢已出现{lf['name']}（必要条件满足）"
                if third_ok
                else "大级别最后次级别中枢尚未出现第三类买卖点（第44课必要条件未满足，仅预警）"
            )
            warning = (
                f"小转大预警：{smallest['freq']}{fs0['name']}（{dzh}）与{largest['freq']}当前"
                f"{largest['leg_direction_zh']}笔力度衰减(面积比{rate:.2f})并存，关注{largest['freq']}级别转折；{cond_txt}"
            )
            items.append(
                SignalItem(
                    code="mtf_small_to_large",
                    name="小转大预警",
                    category=SignalCategory.MTF_RESONANCE,
                    direction=d,
                    score=66.0,
                    confidence="tentative",
                    description=warning,
                    source_repo="fused",
                    price_anchor=fs0.get("price_anchor"),
                    bars_ago=fs0.get("bars_ago"),
                    meta={"from": smallest["freq"], "to": largest["freq"], "divergence_rate": rate},
                )
            )
    if depth >= 3 and depth < len(states):
        d0zh = "偏多" if d0 == "bullish" else "偏空"
        lv_txt = "/".join(s["freq"] for s in states[:depth])
        items.append(
            SignalItem(
                code="mtf_propagation_confirm",
                name=f"逐级传导确认({depth}级)",
                category=SignalCategory.MTF_RESONANCE,
                direction=d0 or "neutral",
                score=68.0,
                confidence="confirmed",
                description=f"自{states[0]['freq']}起 {lv_txt} 逐级同向传导（{d0zh}），共{depth}级确认，{states[depth]['freq']}尚未确认",
                source_repo="fused",
                bars_ago=0,
                meta={"depth": depth, "levels": [s["freq"] for s in states[:depth]]},
            )
        )
    return chain, depth, warning, items


def build_top_down(
    states: Sequence[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[str], List[SignalItem]]:
    """大→小约束：大级别方向/中枢/买卖点对小级别的许可与区间套定位。"""
    constraints: List[Dict[str, Any]] = []
    qjt: List[str] = []
    items: List[SignalItem] = []
    if len(states) < 2:
        return constraints, qjt, items
    largest = states[-1]

    for i in range(len(states) - 1):
        small = states[i]
        imm = states[i + 1]
        lb = largest["bias"]
        l_leg = largest["leg_direction"]
        l_zone = largest["pivot_zone"]
        if lb in _BEAR_STR and l_leg == "down":
            dcode = "restrict_long"
            text = (
                f"{largest['freq']}({largest['regime_zh']}/{largest['bias_zh']})空头延伸："
                f"{small['freq']}多头信号仅按反弹对待（逆大级别）"
            )
        elif lb in _BULL_STR and l_leg == "up":
            dcode = "support_long"
            text = (
                f"{largest['freq']}({largest['regime_zh']}/{largest['bias_zh']})多头延伸："
                f"{small['freq']}回调按回踩对待（顺大级别）"
            )
        elif lb in _BULL_STR and l_zone in ("below_dd", "below_zd", "lower_half"):
            dcode = "support_long"
            text = f"{largest['freq']}处于中枢下沿支撑区({largest['pivot_zone_zh']})，{small['freq']}买点可信度提升"
        elif lb in _BEAR_STR and l_zone in ("above_gg", "above_zg"):
            dcode = "restrict_long"
            text = f"{largest['freq']}处于中枢上方高位区({largest['pivot_zone_zh']})，{small['freq']}追多风险提升"
        else:
            dcode = "neutral"
            text = f"{largest['freq']}({largest['regime_zh']}/{largest['bias_zh']})对{small['freq']}无明确方向约束"

        rel = ""
        if imm["leg_direction"] and small["leg_direction"]:
            rel = "顺上一级" if imm["leg_direction"] == small["leg_direction"] else "逆上一级"
        if rel:
            text += f"；{imm['freq']}当前{imm['leg_direction_zh']}笔（{rel}）"
        constraints.append(
            {
                "level": small["freq"],
                "constraint_from": largest["freq"],
                "immediate_level": imm["freq"],
                "direction": dcode,
                "relation_to_immediate": rel,
                "text": text,
            }
        )
        fs = small["fresh_signal"]
        if dcode == "restrict_long" and fs is not None and fs["direction"] == "bullish":
            items.append(
                SignalItem(
                    code="mtf_against_large_level",
                    name="逆大级别反弹",
                    category=SignalCategory.MTF_RESONANCE,
                    direction="warning",
                    score=58.0,
                    confidence="confirmed",
                    description=f"{small['freq']}{fs['name']}处于{largest['freq']}空头约束下，仅按反弹对待",
                    source_repo="fused",
                    price_anchor=fs.get("price_anchor"),
                    bars_ago=fs.get("bars_ago"),
                    meta={"level": small["freq"], "constraint_from": largest["freq"]},
                )
            )

    # 区间套：大级别新鲜买卖点由次级别（或更小级别）同向信号确认（第61课）
    for j in range(1, len(states)):
        big = states[j]
        bf = big["fresh_signal"]
        if bf is None or bf["category"] not in ("chan_bsp", "chan_seg_bsp"):
            continue
        d = bf["direction"]
        big_anchor = bf.get("price_anchor")
        status = "pending"
        detail = ""
        confirm_level: Optional[Tuple[str, str]] = None
        for i in range(j - 1, -1, -1):
            sf = states[i]["fresh_signal"]
            if sf is None or sf["direction"] != d:
                continue
            small_anchor = sf.get("price_anchor")
            new_extreme = True
            if big_anchor is not None and small_anchor is not None:
                if d == "bullish":
                    new_extreme = small_anchor <= big_anchor * 1.001
                elif d == "bearish":
                    new_extreme = small_anchor >= big_anchor * 0.999
            rate = states[i].get("leg_divergence_rate")
            force_expanding = (
                states[i].get("leg_divergence") is False and rate is not None and rate > 1.0
            )
            confirm_level = (states[i]["freq"], sf["name"])
            if force_expanding:
                status = "invalid"
                detail = f"小级别力度仍在扩张(面积比{rate:.2f})"
            elif not new_extreme:
                status = "invalid"
                detail = "小级别未创新高/新低（第37/61课：背驰必须创新高/新低）"
            else:
                status = "confirmed"
                detail = "创新高且力度收缩" if d == "bearish" else "创新低且力度收缩"
            break
        if status == "confirmed" and confirm_level is not None:
            small_label, small_name = confirm_level
            txt = f"区间套确认：{big['freq']}{bf['name']} + {small_label}{small_name} 同向共振（{detail}）"
            qjt.append(txt)
            items.append(
                SignalItem(
                    code="mtf_qjt_confirm",
                    name="区间套确认",
                    category=SignalCategory.MTF_RESONANCE,
                    direction=d,
                    score=68.0,
                    confidence="confirmed",
                    description=f"{big['freq']}级别{bf['name']}由{small_label}级别{small_name}确认（大级别定位+小级别精确确认，{detail}）",
                    source_repo="fused",
                    price_anchor=bf.get("price_anchor"),
                    bars_ago=bf.get("bars_ago"),
                    meta={"big": big["freq"], "small": small_label},
                )
            )
        elif status == "invalid" and confirm_level is not None:
            small_label, small_name = confirm_level
            txt = f"区间套不成立：{big['freq']}{bf['name']} 与 {small_label}{small_name} 方向一致但{detail}"
            qjt.append(txt)
            items.append(
                SignalItem(
                    code="mtf_qjt_invalid",
                    name="区间套不成立",
                    category=SignalCategory.MTF_RESONANCE,
                    direction="warning",
                    score=56.0,
                    confidence="confirmed",
                    description=txt,
                    source_repo="fused",
                    price_anchor=bf.get("price_anchor"),
                    bars_ago=bf.get("bars_ago"),
                    meta={"big": big["freq"], "small": small_label, "reason": detail},
                )
            )
        else:
            qjt.append(
                f"区间套待确认：{big['freq']}{bf['name']}（{'偏多' if d == 'bullish' else '偏空'}）尚无更小级别同向信号确认"
            )
    return constraints, qjt, items


def composite_view(
    states: Sequence[Dict[str, Any]],
    alignment: str,
    depth: int,
    warning: str,
    qjt: Sequence[str],
) -> str:
    """综合多级别结论：大级别约束 + 小级别逐级传导 + 区间套确认状态。"""
    if len(states) < 2:
        return ""
    largest = states[-1]
    smallest = states[0]
    parts = [
        f"排列：{alignment}",
        f"大级别{largest['freq']}：{largest['bias_zh']}/{largest['regime_zh']}，当前{largest['leg_direction_zh'] or '-'}笔",
    ]
    if depth > 0:
        parts.append(f"小级别逐级传导深度{depth}级（起点{smallest['freq']}，{states[0]['fresh_signal']['name']}）")
    else:
        parts.append("小级别暂无新鲜转折信号可向上传导")
    if warning != "无":
        parts.append(warning)
    confirmed = [q for q in qjt if q.startswith("区间套确认")]
    invalid = [q for q in qjt if q.startswith("区间套不成立")]
    pending = [q for q in qjt if q.startswith("区间套待确认")]
    if confirmed:
        parts.append(f"区间套确认{len(confirmed)}组" + (f"，不成立{len(invalid)}组" if invalid else ""))
    elif invalid:
        parts.append(f"区间套不成立{len(invalid)}组")
    elif pending:
        parts.append(f"区间套待确认{len(pending)}组")
    else:
        parts.append("无大级别买卖点待区间套定位")
    return "；".join(parts) + "。"
