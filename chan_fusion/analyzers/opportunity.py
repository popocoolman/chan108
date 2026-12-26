from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from ..core.enums import SignalCategory, TrendRegime
from ..core.models import OpportunityReport, SignalItem
from .context import AnalysisContext
from .scoring import context_bias, regime_tilt

_CATEGORY_WEIGHT: Dict[SignalCategory, float] = {
    SignalCategory.CHAN_SEG_BSP: 1.0,
    SignalCategory.CHAN_BSP: 1.0,
    SignalCategory.DIVERGENCE: 0.85,
    SignalCategory.BI_END: 0.75,
    SignalCategory.PIVOT: 0.7,
    SignalCategory.PATTERN: 0.65,
    SignalCategory.BREAKOUT: 0.65,
    SignalCategory.VOLUME_PRICE: 0.5,
    SignalCategory.INDICATOR: 0.45,
    SignalCategory.MTF_RESONANCE: 0.75,
}

_STRUCTURAL_CATS = {
    SignalCategory.CHAN_SEG_BSP,
    SignalCategory.CHAN_BSP,
    SignalCategory.DIVERGENCE,
    SignalCategory.BI_END,
    SignalCategory.PIVOT,
    SignalCategory.PATTERN,
    SignalCategory.BREAKOUT,
}


def _category_scores(bullish: List[SignalItem]) -> Dict[SignalCategory, float]:
    grouped: Dict[SignalCategory, List[float]] = {}
    for s in bullish:
        grouped.setdefault(s.category, []).append(s.score)
    out: Dict[SignalCategory, float] = {}
    for cat, scores in grouped.items():
        scores.sort(reverse=True)
        val = scores[0] + (0.12 * scores[1] if len(scores) > 1 else 0.0)
        out[cat] = min(100.0, val)
    return out


def _target_and_stop(
    ctx: AnalysisContext, best: SignalItem
) -> Tuple[Optional[float], Optional[float], Optional[float], Optional[float]]:
    close = ctx.close
    anchor = best.price_anchor if best.price_anchor is not None else close
    base_low = anchor if anchor <= close else close
    entry_low = base_low * 0.995
    entry_high = close * 1.005
    if entry_high <= entry_low:
        entry_high = entry_low * 1.01

    stop = best.stop_loss
    if stop is None or stop >= entry_low:
        stop = entry_low * 0.985
    if stop >= entry_low:
        stop = entry_low * 0.97

    target: Optional[float] = None
    for z in ctx.resistances:
        if z.price > close * 1.01:
            target = z.price
            break
    if target is None and ctx.active_zs is not None and close < ctx.active_zs.zg:
        # 仅当现价仍靠近最后中枢时，才把 ZG 作为目标；避免陈旧中枢给出远离现价的目标位
        if close >= ctx.active_zs.dd * 0.9:
            target = ctx.active_zs.zg
    if target is None:
        atr = ctx.last_bar.ind.atr
        target = close + (2.0 * atr if atr > 0 else close * 0.05)

    entry_mid = (entry_low + entry_high) * 0.5
    rr = None
    if target is not None and entry_mid > stop:
        rr = (target - entry_mid) / (entry_mid - stop)
    return (entry_low, entry_high), stop, target, rr


def build_opportunity_report(
    ctx: AnalysisContext,
    signals: List[SignalItem],
    regime: TrendRegime,
) -> OpportunityReport:
    """【维度3：机会】Aggregate bullish setups with confluence, trend and context.

    评分与风险维度同源对称：结构强度*0.80 + 多类别共振(上限16) + 走势倾斜 + 环境修正，
    不再用 risk_score 二次扣分（风险与机会的净差由 compute_bias 统一计算）。
    """
    bullish = [s for s in signals if s.direction == "bullish" and s.category in _CATEGORY_WEIGHT]
    ctx_bias, bear_notes, bull_notes = context_bias(ctx)
    tilt = regime_tilt(regime)
    if not bullish:
        raw = max(0.0, min(100.0, tilt + ctx_bias))
        if raw <= 0.0:
            return OpportunityReport(
                score=0.0,
                level="none",
                level_zh="暂无机会",
                primary_setup="未检测到多头结构信号",
                items=[],
                summary="当前未检测到多头结构信号，暂无结构性机会。",
            )
        return OpportunityReport(
            score=raw,
            level="weak",
            level_zh="弱机会",
            primary_setup="未检测到多头结构信号（仅走势类型/环境顺风）",
            items=[],
            summary=f"未检测到多头结构信号，仅走势类型/环境顺风修正 {raw:+.1f}。",
        )

    cat_scores = _category_scores(bullish)
    structural = max((v for k, v in cat_scores.items() if k in _STRUCTURAL_CATS), default=0.0)

    extra_cats = [k for k, v in cat_scores.items() if v >= 50.0]
    confluence_bonus = min(16.0, max(0.0, 5.0 * (len(extra_cats) - 1))) if structural > 0 else 0.0

    raw = structural * 0.80 + confluence_bonus + tilt + ctx_bias
    score = max(0.0, min(100.0, raw))

    if score >= 70:
        level, level_zh = "strong", "强机会"
    elif score >= 50:
        level, level_zh = "moderate", "中等机会"
    elif score >= 28:
        level, level_zh = "weak", "弱机会"
    else:
        level, level_zh = "none", "机会不足"

    bullish.sort(key=lambda s: (s.score, -(s.bars_ago or 0)), reverse=True)
    best = bullish[0]
    primary = best.description

    entry_zone, stop, target, rr = _target_and_stop(ctx, best)
    if level == "none":
        entry_zone, stop, target, rr = None, None, None, None

    report = OpportunityReport(
        score=score,
        level=level,
        level_zh=level_zh,
        primary_setup=primary,
        suggested_entry_zone=entry_zone,
        suggested_stop_loss=stop,
        suggested_target=target,
        risk_reward_ratio=rr,
        items=bullish,
    )

    parts = [f"机会评分{score:.1f}({level_zh})", f"核心驱动：{best.name}"]
    if len(extra_cats) > 1:
        parts.append(f"多类别共振{len(extra_cats)}类")
    if ctx_bias > 0 and bull_notes:
        parts.append("环境顺风：" + "；".join(bull_notes[:2]))
    elif ctx_bias < 0 and bear_notes:
        parts.append("环境逆风：" + "；".join(bear_notes[:2]))
    if entry_zone is not None:
        parts.append(f"结构参考区[{entry_zone[0]:.2f},{entry_zone[1]:.2f}]")
    if stop is not None:
        parts.append(f"防守位{stop:.2f}")
    if target is not None:
        parts.append(f"目标位{target:.2f}")
    if rr is not None:
        parts.append(f"盈亏比{rr:.2f}")
    report.summary = "；".join(parts) + "。"
    return report
