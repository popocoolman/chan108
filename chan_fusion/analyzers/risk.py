from __future__ import annotations

from typing import Dict, List, Optional

from ..core.enums import RiskLevel, SignalCategory, TrendRegime
from ..core.models import RiskReport, SignalItem
from .context import AnalysisContext
from .scoring import context_bias, regime_tilt

_CATEGORY_WEIGHT: Dict[SignalCategory, float] = {
    SignalCategory.CHAN_SEG_BSP: 1.0,
    SignalCategory.CHAN_BSP: 1.0,
    SignalCategory.DIVERGENCE: 0.85,
    SignalCategory.BI_END: 0.7,
    SignalCategory.PIVOT: 0.65,
    SignalCategory.PATTERN: 0.6,
    SignalCategory.BREAKOUT: 0.6,
    SignalCategory.VOLUME_PRICE: 0.5,
    SignalCategory.INDICATOR: 0.45,
    SignalCategory.MTF_RESONANCE: 0.75,
}
# 不确定性/数据质量提示：保留在风险清单中展示，但不计入方向性风险评分与共振加成
_UNCERTAINTY_CATS = {SignalCategory.STRUCTURE_RISK, SignalCategory.DATA_RISK}
_WARNING_DISCOUNT = 0.85  # 非方向性 warning 信号在评分中的折价
# 与机会维度保持一致：只有结构类信号可决定结构强度，指标/量价/多级别只参与共振加成
_STRUCTURAL_CATS = {
    SignalCategory.CHAN_SEG_BSP,
    SignalCategory.CHAN_BSP,
    SignalCategory.DIVERGENCE,
    SignalCategory.BI_END,
    SignalCategory.PIVOT,
    SignalCategory.PATTERN,
    SignalCategory.BREAKOUT,
}


def _category_scores(risky: List[SignalItem]) -> Dict[SignalCategory, float]:
    grouped: Dict[SignalCategory, List[float]] = {}
    for s in risky:
        score = s.score * (_WARNING_DISCOUNT if s.direction == "warning" else 1.0)
        grouped.setdefault(s.category, []).append(score)
    out: Dict[SignalCategory, float] = {}
    for cat, scores in grouped.items():
        scores.sort(reverse=True)
        val = scores[0] + (0.12 * scores[1] if len(scores) > 1 else 0.0)
        out[cat] = min(100.0, val)
    return out


def _structural_defense(ctx: AnalysisContext) -> Optional[float]:
    """Nearest structural level below the current price (invalidation reference)."""
    close = ctx.close
    candidates: List[float] = []
    z = ctx.active_zs
    if z is not None:
        candidates.extend([z.dd, z.zd, z.zz, z.zg])
    seg = ctx.current_seg
    if seg is not None and seg.is_up:
        candidates.append(seg.begin_val)
    if ctx.sure_bis:
        candidates.extend(b.low for b in ctx.sure_bis[-3:])
    below = [c for c in candidates if 0 < c < close]
    if not below:
        return None
    return max(below)


def build_risk_report(ctx: AnalysisContext, signals: List[SignalItem], regime: TrendRegime) -> RiskReport:
    """【维度4：风险】Aggregate directional bearish signals + symmetric context.

    评分与机会维度同源对称：方向性风险结构强度*0.80 + 多类别共振(上限16) - 走势倾斜 - 环境修正；
    虚拟笔/线段未确认/数据质量等不确定性提示保留在 items 中展示，但不计入方向性评分。
    """
    all_risky = [
        s
        for s in signals
        if s.direction in ("bearish", "warning")
        and (s.category in _CATEGORY_WEIGHT or s.category in _UNCERTAINTY_CATS)
    ]
    directional = [s for s in all_risky if s.category in _CATEGORY_WEIGHT]
    uncertainty = [s for s in all_risky if s.category in _UNCERTAINTY_CATS]
    cat_scores = _category_scores(directional)
    structural = max((v for k, v in cat_scores.items() if k in _STRUCTURAL_CATS), default=0.0)

    extra_cats = [k for k, v in cat_scores.items() if v >= 50.0]
    confluence_bonus = min(16.0, max(0.0, 5.0 * (len(extra_cats) - 1))) if structural > 0 else 0.0

    ctx_bias, bear_notes, bull_notes = context_bias(ctx)
    tilt = regime_tilt(regime)
    score = max(0.0, min(100.0, structural * 0.80 + confluence_bonus - tilt - ctx_bias))

    if score >= 78:
        level = RiskLevel.CRITICAL
    elif score >= 56:
        level = RiskLevel.HIGH
    elif score >= 34:
        level = RiskLevel.MEDIUM
    else:
        level = RiskLevel.LOW

    directional.sort(key=lambda s: (s.score, -(s.bars_ago or 0)), reverse=True)
    all_risky.sort(key=lambda s: (s.score, -(s.bars_ago or 0)), reverse=True)
    if directional:
        primary = directional[0].description
    elif all_risky:
        primary = all_risky[0].description
    elif bear_notes:
        primary = bear_notes[0]
    else:
        primary = "未检测到显著空头结构信号"

    defense = _structural_defense(ctx)
    invalidation = defense
    structural_stop = defense * 0.995 if defense is not None else None
    has_repaint = any(s.code in ("structure_virtual_bi", "structure_unsure_seg") for s in signals)

    report = RiskReport(
        score=score,
        level=level,
        level_zh=level.zh,
        primary_risk=primary,
        invalidation_price=invalidation,
        structural_stop_price=structural_stop,
        has_repaint_risk=has_repaint,
        items=all_risky,
    )

    parts = [f"风险评分{score:.1f}({level.zh})"]
    if directional:
        parts.append(f"首要风险：{directional[0].name}")
    elif all_risky:
        parts.append(f"首要提示：{all_risky[0].name}")
    if extra_cats:
        parts.append(f"风险类别{len(extra_cats)}类")
    if ctx_bias < 0 and bear_notes:
        parts.extend(bear_notes[:2])
    elif ctx_bias > 0 and bull_notes:
        parts.append("环境顺风：" + "；".join(bull_notes[:2]))
    if uncertainty:
        parts.append(f"不确定性/数据提示{len(uncertainty)}条（保留展示，不计入方向评分）")
    if invalidation is not None:
        parts.append(f"结构失效位{invalidation:.2f}")
    if has_repaint:
        parts.append("存在笔/线段重绘风险")
    report.summary = "；".join(parts) + "。"
    return report
