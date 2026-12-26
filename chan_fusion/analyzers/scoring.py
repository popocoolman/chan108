from __future__ import annotations

from typing import List, Tuple

from ..core.enums import BiasStance, RiskLevel, SignalCategory, TrendRegime
from ..core.models import OpportunityReport, PositionReport, RiskReport, TypeReport
from .context import AnalysisContext


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def regime_tilt(regime: TrendRegime) -> float:
    """走势类型方向倾斜（正=偏多，负=偏空）；机会评分 +tilt、风险评分 -tilt，两侧对称。"""
    return {
        TrendRegime.TREND_UP: 6.0,
        TrendRegime.SINGLE_UP: 3.0,
        TrendRegime.TREND_DOWN: -6.0,
        TrendRegime.SINGLE_DOWN: -3.0,
    }.get(regime, 0.0)


def context_bias(ctx: AnalysisContext) -> Tuple[float, List[str], List[str]]:
    """市场环境对称修正（[-12, 12]，正=偏多顺风，负=偏空逆风）。

    机会评分加 +bias，风险评分加 -bias：同一环境条件只修正一次且两侧对称，
    避免旧实现里“风险单边加 context_add + 机会再乘 0.25*risk_score”造成的重复计分。
    """
    bias = 0.0
    bear_notes: List[str] = []
    bull_notes: List[str] = []
    ind = ctx.last_bar.ind
    if ind.boll_up_2764 > 0 and ctx.close > ind.boll_up_2764:
        bias -= 6.0
        bear_notes.append("价格突破BOLL 2.764σ上轨，短线过热")
    if ind.boll_low_2764 > 0 and ctx.close < ind.boll_low_2764:
        bias += 6.0
        bull_notes.append("价格跌破BOLL 2.764σ下轨，短线超跌")
    chip = ctx.chip
    if chip.get("available") and chip.get("profit_ratio") is not None:
        pr = chip["profit_ratio"] * 100.0
        if pr > 85.0:
            bias -= 4.0
            bear_notes.append(f"筹码获利盘{pr:.1f}%>85%，兑现抛压较大")
        elif pr < 15.0:
            bias -= 2.0
            bear_notes.append(f"筹码获利盘仅{pr:.1f}%，上方套牢盘密集")
    if ind.rsi_short >= 85.0:
        bias -= 4.0
        bear_notes.append(f"RSI6={ind.rsi_short:.1f}严重超买")
    elif ind.rsi_short <= 15.0:
        bias += 4.0
        bull_notes.append(f"RSI6={ind.rsi_short:.1f}严重超卖")
    z = ctx.active_zs
    if z is not None:
        # 只对“近期发生”的跌破/突破做环境修正：若价格已长期远离最后中枢，
        # 该结构事实已体现在线段/走势类型中，不应反复计入环境分。
        window = max(10, ctx.config.recent_bsp_bars * 2)
        recent = ctx.raw_bars[-window:]
        prior = recent[:-1] if len(recent) > 1 else []
        if ctx.close < z.dd and any(b.close >= z.dd for b in prior):
            bias -= 6.0
            bear_notes.append(f"近期跌破中枢最低DD({z.dd:.2f})，中枢结构走弱")
        elif ctx.close > z.gg and any(b.close <= z.gg for b in prior):
            bias += 4.0
            bull_notes.append(f"近期站上中枢最高GG({z.gg:.2f})，离开段走强")
    bias = _clamp(bias, -12.0, 12.0)
    return bias, bear_notes, bull_notes


def compute_bias(
    opportunity: OpportunityReport,
    risk: RiskReport,
) -> Tuple[BiasStance, float]:
    """Combine opportunity and risk scores into bias & net score (symmetric, no double penalty)."""
    net = _clamp(opportunity.score - risk.score, -100.0, 100.0)

    if net >= 35.0:
        bias = BiasStance.BULLISH
    elif net >= 15.0:
        bias = BiasStance.CAUTIOUS_BULLISH
    elif net <= -35.0:
        bias = BiasStance.BEARISH
    elif net <= -15.0:
        bias = BiasStance.CAUTIOUS_BEARISH
    else:
        bias = BiasStance.NEUTRAL
    # 极高风险时不允许给出偏多倾向（但不改变 net_score 与阈值的严格对应）
    if risk.level == RiskLevel.CRITICAL and bias in (BiasStance.BULLISH, BiasStance.CAUTIOUS_BULLISH):
        bias = BiasStance.NEUTRAL
    return bias, net


def confidence_note(ctx: AnalysisContext, structure: TypeReport) -> str:
    n = ctx.bar_count
    if n < 60:
        base = f"样本不足60根K线(当前{n}根)，结构结论置信度低"
    elif n < 120:
        base = f"样本中等(当前{n}根)，中枢与线段确认度一般"
    else:
        base = (
            f"样本充足(当前{n}根K线，{len(ctx.sure_bis)}笔确认/{len(ctx.segs)}线段/"
            f"{len(ctx.valid_zs)}个有效中枢)"
        )
    notes = [base, f"结构类型：{structure.regime_zh}"]
    if not structure.current_seg_is_sure:
        notes.append("当前线段未确认，存在重绘风险")
    if ctx.bis and not ctx.bis[-1].is_sure:
        notes.append("最后一笔为虚拟笔")
    return "；".join(notes)


def build_decision_boundaries(
    ctx: AnalysisContext,
    position: PositionReport,
    structure: TypeReport,
    opportunity: OpportunityReport,
    risk: RiskReport,
) -> List[str]:
    """完全分类：给出关键结构边界及其对应含义。"""
    out: List[str] = []
    z = ctx.active_zs
    if z is not None:
        zone = position.pivot_zone
        if zone in ("above_gg", "above_zg"):
            out.append(
                f"中枢边界：现价已站上中枢ZG {z.zg:.2f}（GG {z.gg:.2f}），回踩守住ZG则三买结构成立；跌破ZG则回到中枢震荡，下沿ZD {z.zd:.2f}"
            )
        elif zone in ("below_zd", "below_dd"):
            out.append(
                f"中枢边界：现价位于中枢ZD {z.zd:.2f} 下方（DD {z.dd:.2f}），反抽站回ZD则中枢震荡延续，否则下看DD {z.dd:.2f}"
            )
        elif zone == "no_pivot":
            pass
        else:
            out.append(
                f"中枢边界：上破ZG {z.zg:.2f} 则中枢上移，上看GG {z.gg:.2f}；下破ZD {z.zd:.2f} 则中枢下移，下看DD {z.dd:.2f}；中枢中轴ZZ {z.zz:.2f}"
            )
    ubi = ctx.ubi
    if ubi is not None and ubi.raw_len > 0:
        if ubi.direction.zh == "向下":
            out.append(
                f"未完成向下笔边界：下破 {ubi.low:.2f} 则笔延续，上破 {ubi.high:.2f} 则笔转折确认"
            )
        else:
            out.append(
                f"未完成向上笔边界：上破 {ubi.high:.2f} 则笔延续，下破 {ubi.low:.2f} 则笔转折确认"
            )
    seg = ctx.current_seg
    if seg is not None:
        if position.support_tl_price is not None or position.resistance_tl_price is not None:
            parts = []
            if position.support_tl_price is not None:
                parts.append(f"支撑趋势线 {position.support_tl_price:.2f}")
            if position.resistance_tl_price is not None:
                parts.append(f"压力趋势线 {position.resistance_tl_price:.2f}")
            out.append(
                f"线段趋势线：{' / '.join(parts)}，有效跌破或突破视为{('向上' if seg.is_up else '向下')}线段转折信号"
            )
        else:
            out.append(
                f"线段极值：{seg.begin_val:.2f} ~ {seg.end_val:.2f}，突破任一端点将改变当前{('向上' if seg.is_up else '向下')}线段结构"
            )
    fresh_bsp = [
        s
        for s in opportunity.items
        if s.category in (SignalCategory.CHAN_BSP, SignalCategory.CHAN_SEG_BSP)
        and s.bars_ago is not None
        and s.bars_ago <= ctx.config.recent_bsp_bars
    ]
    if fresh_bsp:
        b = fresh_bsp[0]
        if b.price_anchor is not None:
            out.append(
                f"买点防守：最近{b.name}位于 {b.price_anchor:.2f}，跌破则该买点结构失效"
            )
    if position.nearest_up_gap_above is not None:
        g = position.nearest_up_gap_above
        out.append(f"上方未回补缺口：[{g['low']:.2f},{g['high']:.2f}]，构成回补压力")
    if position.nearest_down_gap_below is not None:
        g = position.nearest_down_gap_below
        out.append(f"下方未回补缺口：[{g['low']:.2f},{g['high']:.2f}]，构成回踩支撑")
    if position.nearest_support is not None and position.nearest_resistance is not None:
        out.append(
            f"区间边界：下方最近支撑 {position.nearest_support['price']:.2f}，上方最近压力 {position.nearest_resistance['price']:.2f}"
        )
    if risk.invalidation_price is not None:
        out.append(f"结构失效位：{risk.invalidation_price:.2f}，跌破则当前结构判断失效，需按完全分类重新评估")
    # ---- 第20/33课：中枢关系与9段升级边界 ----
    if structure.zs_relation:
        out.append(f"中枢关系（第20课定理二）：{structure.zs_relation}；后DD>前GG为上涨延续，后GG<前DD为下跌延续，波动重叠则形成高级别中枢")
    if structure.zs_level_upgrade:
        out.append(f"中枢延伸（第33课）：{structure.zs_level_upgrade}")
    # ---- 第29课：背驰后三种演化边界（历史背驰不构成当前边界） ----
    evo = structure.divergence_evolution or {}
    if evo.get("available") and not evo.get("stale") and evo.get("zs"):
        ez = evo["zs"]
        out.append(
            f"背驰后演化（第29课）：{evo.get('evolution') or evo.get('stage')}；"
            f"仅触及DD {ez['dd']:.2f}→最后中枢级别扩展；回到[ZD {ez['zd']:.2f}, ZG {ez['zg']:.2f}]→更大级别盘整；"
            f"突破ZG/跌破ZD并回抽不回→反趋势（三买/三卖）"
        )
    # ---- 第89/90课：中阴阶段边界 ----
    zy = structure.zhongyin_state or {}
    if zy.get("active"):
        out.append(
            f"中阴阶段（第89/90课）：{zy.get('stage')}"
            + (f"/{zy.get('health')}" if zy.get("health") else "")
            + "；必先形成次级别中枢，向上/向下第三类买卖点结束震荡"
            + (f"；{zy['boll_hint']}" if zy.get("boll_hint") else "")
        )
    # ---- 第77课：衰竭性缺口边界 ----
    for g in reversed(position.gap_classification or []):
        if g.get("gap_type") == "衰竭性缺口":
            side = "上方" if g["kind"] == "up" else "下方"
            out.append(
                f"衰竭性缺口（第77课）：{side}[{g['low']:.2f},{g['high']:.2f}]已回补且未创新{'高' if g['kind'] == 'up' else '低'}，原趋势转折，至少引发较大级别调整"
            )
            break
    return out[:12]
