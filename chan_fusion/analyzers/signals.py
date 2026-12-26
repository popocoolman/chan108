from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..core.enums import BspType, Direction, SignalCategory
from ..core.models import Bi, BSPoint, SignalItem
from ..core.time_utils import format_dt
from .chan_rules import (
    classify_divergence_evolution,
    classify_gaps,
    classify_zhongyin,
    compute_bi_state,
    same_level_decomposition,
    zs_monitor,
)
from .context import AnalysisContext
from .structure import (
    _zs_from_bis,
    five_bi_pattern,
    is_symmetry_zs,
    seven_bi_pattern,
    three_bi_pattern,
    zdy_zs_pattern,
    zdy_zs_space,
)


# ---- shared helpers ----

_BSP_LABELS: Dict[BspType, Tuple[str, float, str]] = {
    BspType.T1: ("一买", 84.0, "向下离开段背驰形成的转折买点（含趋势/盘整背驰，按有无中枢分类）"),
    BspType.T1P: ("类一买", 68.0, "无中枢回退的盘整背驰类一买（有中枢的盘整背驰归 T1）"),
    BspType.T2: ("二买", 78.0, "一买后首次回抽不破前低（严格第101课须跟随有效一类买点）"),
    BspType.T2S: ("类二买", 66.0, "二买后同向重叠回抽（严格第101课须跟随结构有效二买）"),
    BspType.T3A: ("三买(3a)", 74.0, "离开中枢后回抽不破ZG"),
    BspType.T3B: ("三买(3b)", 66.0, "中枢突破后的回抽确认"),
}
_BSP_SELL_LABELS: Dict[BspType, str] = {
    BspType.T1: "一卖",
    BspType.T1P: "类一卖",
    BspType.T2: "二卖",
    BspType.T2S: "类二卖",
    BspType.T3A: "三卖(3a)",
    BspType.T3B: "三卖(3b)",
}


def freshness(score: float, bars_ago: Optional[int], recent: int, floor: float = 0.35) -> float:
    """Decay a signal's strength with age (bars beyond the fresh window)."""
    if bars_ago is None or bars_ago <= recent:
        return score
    span = max(1, recent * 8)
    factor = max(floor, 1.0 - (bars_ago - recent) / span)
    return score * factor


def _ubi_len(ctx: AnalysisContext) -> int:
    """czsc bars_ubi analog: merged bars after the last confirmed Bi end."""
    ubi = ctx.ubi
    if ubi is None:
        return 0
    return max(0, ubi.merged_len - 1)


def _interior_volume(bi: Bi) -> float:
    """czsc BI.get_power_volume: volume of raw bars excluding endpoints."""
    bars = bi.raw_bars
    if len(bars) <= 2:
        return 0.0
    return sum(b.volume for b in bars[1:-1])


def _mk(
    code: str,
    name: str,
    category: SignalCategory,
    direction: str,
    score: float,
    confidence: str,
    description: str,
    source: str,
    price_anchor: Optional[float] = None,
    stop_loss: Optional[float] = None,
    target_price: Optional[float] = None,
    bars_ago: Optional[int] = None,
    meta: Optional[Dict[str, Any]] = None,
) -> SignalItem:
    score = max(0.0, min(100.0, float(score)))
    return SignalItem(
        code=code,
        name=name,
        category=category,
        direction=direction,
        score=score,
        confidence=confidence,
        description=description,
        source_repo=source,
        price_anchor=price_anchor,
        stop_loss=stop_loss,
        target_price=target_price,
        bars_ago=bars_ago,
        meta=meta or {},
    )


# =====================================================================
# 1. chan.py BSP (笔级别 + 线段级别 1/1p/2/2s/3a/3b)
# =====================================================================

def _bsp_item(ctx: AnalysisContext, bsp: BSPoint, zhongyin: Optional[Dict[str, Any]] = None) -> Optional[SignalItem]:
    if not bsp.types:
        return None
    primary = bsp.types[0]
    label, base, meaning = _BSP_LABELS[primary]
    if not bsp.is_buy:
        label = _BSP_SELL_LABELS[primary]
        meaning = meaning.replace("买点", "卖点").replace("二买", "二卖").replace("类二买", "类二卖").replace("一买", "一卖").replace("类一买", "类一卖").replace("三买", "三卖")
    bars_ago = ctx.bars_ago(bsp.raw_bar.idx)
    score = base + (8.0 if bsp.is_seg_bsp else 0.0)
    feats = dict(bsp.features)
    div_rate = feats.get("divergence_rate")
    if div_rate is not None and div_rate >= 0:
        score *= 1.0 + 0.12 * (1.0 - min(div_rate, 1.0))
    # 第27/37课：趋势背驰强于盘整背驰；盘整背驰形成的类一买仅在大级别才有类一买意义
    if bsp.divergence_kind == "趋势背驰":
        score += 4.0
    elif bsp.divergence_kind == "盘整背驰" and primary == BspType.T1:
        score -= 6.0
    # 第24/25课：标准背驰要求B段中枢把黄白线回拉到0轴附近
    zero_pb = feats.get("macd_zero_pullback")
    if zero_pb is not None and primary == BspType.T1:
        if zero_pb >= 1.0:
            score += 2.0
        elif bsp.divergence_kind == "趋势背驰":
            score -= 2.0
    score = freshness(score, bars_ago, ctx.config.recent_bsp_bars)
    # 第62/65/101课：所在笔/线段仍是最后一笔（可被延伸/峰值更新推翻）的买卖点只算待确认，评分折价
    if not bsp.is_sure:
        score *= 0.85
    # 第101课：中阴状态结束后只存在第三类买卖点与中枢震荡买卖点，不再存在第一、二类买卖点；
    # 在中阴结束（出现同向第三类买卖点）之后才出现的一/二类买卖点降级处理。
    post_zhongyin = bool(
        zhongyin
        and zhongyin.get("ended")
        and zhongyin.get("end_bar_idx") is not None
        and bsp.raw_bar.idx > int(zhongyin["end_bar_idx"])
        and primary in (BspType.T1, BspType.T1P, BspType.T2, BspType.T2S)
    )
    if post_zhongyin:
        score *= 0.65
    prefix = "线段" if bsp.is_seg_bsp else "笔"
    level = "线段级别" if bsp.is_seg_bsp else "笔级别"
    extra = []
    if bsp.divergence_kind:
        extra.append(bsp.divergence_kind)
    if div_rate is not None and div_rate >= 0:
        extra.append(f"力度比{div_rate:.2f}")
    if zero_pb is not None:
        if zero_pb >= 1.0:
            extra.append("黄白线回拉0轴")
        elif "dif_pullback_ratio" in feats:
            extra.append(f"黄白线回拉0轴不足(距轴比{feats['dif_pullback_ratio']:.2f})")
    if "retrace_rate" in feats:
        extra.append(f"回抽比例{feats['retrace_rate']:.2f}")
    if "bsp2s_lv" in feats:
        extra.append(f"类二买级别{int(feats['bsp2s_lv'])}")
    if "zs_height_pct" in feats:
        extra.append(f"中枢高度{feats['zs_height_pct'] * 100:.1f}%")
    if "zs_lines" in feats and primary in (BspType.T3A, BspType.T3B):
        extra.append(f"三买结构{int(feats['zs_lines']) + 2}段(中枢{int(feats['zs_lines'])}段+离开+回抽)")
    # 第21/53/61课：第二、三类买卖点重合（力度值得关注）
    if BspType.T2 in bsp.types and any(t in (BspType.T3A, BspType.T3B) for t in bsp.types):
        extra.append("二三类买卖点重合")
        score += 4.0
    # 第101课：二类买卖点应是一类买卖点后的次级别回抽结束点（类二类跟随有效二类）。
    # 默认严格口径下 attach_bsp 已保证关联有效一类；仅显式关闭开关（旧宽松口径）或异常时才会缺失。
    if primary in (BspType.T2, BspType.T2S) and bsp.relate_bsp1_idx is None:
        bsp_conf = (
            ctx.config.get_seg_bsp_conf(bsp.is_buy)
            if bsp.is_seg_bsp
            else ctx.config.get_bi_bsp_conf(bsp.is_buy)
        )
        if primary is BspType.T2:
            strict_assoc = bool(bsp_conf.bsp2_follow_1)
        else:
            strict_assoc = bool(bsp_conf.bsp2_follow_1 and bsp_conf.bsp2s_follow_2)
        if strict_assoc:
            extra.append("未关联一类买卖点（严格第101课口径异常：二类买点B2应跟随有效一类买点B1，类二买点B2S应跟随有效二类买点B2）")
        else:
            extra.append("未关联一类买卖点（宽松口径：第101课严格口径要求二类买点B2跟随有效一类买点B1、类二买点B2S跟随有效二类买点B2；可设bsp2_follow_1/bsp2s_follow_2=True）")
        score *= 0.9
    if post_zhongyin:
        extra.append("第101课：中阴已结束，此一二类买卖点降级（只认第三类买卖点/中枢震荡买卖点）")
    extra_txt = "，".join(extra)
    desc = f"{level}{label}：{meaning}" + (f"（{extra_txt}）" if extra_txt else "")
    desc += f"，信号位于{format_dt(bsp.raw_bar.dt, ctx.is_daily_or_higher)}，距今{bars_ago}根K线"
    if not bsp.is_sure:
        desc += "（待确认：所在笔/线段仍可延伸）"
    stop = bsp.price * (0.995 if bsp.is_buy else 1.005)
    confidence = "confirmed" if (bsp.is_sure and bsp.line.is_sure and not post_zhongyin) else "tentative"
    return _mk(
        code=f"chan_{'seg_' if bsp.is_seg_bsp else ''}bsp_{primary.value}",
        name=f"{prefix}{label}",
        category=SignalCategory.CHAN_SEG_BSP if bsp.is_seg_bsp else SignalCategory.CHAN_BSP,
        direction="bullish" if bsp.is_buy else "bearish",
        score=score,
        confidence=confidence,
        description=desc,
        source="chan.py",
        price_anchor=bsp.price,
        stop_loss=stop,
        bars_ago=bars_ago,
        meta={
            "types": [t.value for t in bsp.types],
            "is_seg_bsp": bsp.is_seg_bsp,
            "is_sure": bsp.is_sure,
            "line_idx": bsp.line.idx,
            "line_direction": bsp.line.direction.value,
            "divergence_kind": bsp.divergence_kind,
            "zs_cnt_before": bsp.zs_cnt_before,
            "features": feats,
        },
    )


def collect_bsp_signals(ctx: AnalysisContext) -> List[SignalItem]:
    items: List[SignalItem] = []
    zy = classify_zhongyin(ctx)
    for bsp in ctx.engine.bs_points:
        it = _bsp_item(ctx, bsp, zy)
        if it is not None:
            items.append(it)
    for bsp in ctx.engine.seg_bs_points:
        it = _bsp_item(ctx, bsp, zy)
        if it is not None:
            items.append(it)
    return items


# =====================================================================
# 2. czsc 背驰类 (DIVERGENCE)
# =====================================================================

def _sig_bi_divergence(ctx: AnalysisContext) -> List[SignalItem]:
    """Last confirmed Bi vs previous same-direction Bi: new extreme + shrinking MACD area."""
    bis = ctx.sure_bis
    if len(bis) < 3:
        return []
    last = bis[-1]
    same = [b for b in bis[:-1] if b.direction == last.direction]
    if not same:
        return []
    prev = same[-1]
    rate_th = ctx.config.bi_buy_conf.divergence_rate if last.is_down else ctx.config.bi_sell_conf.divergence_rate
    if rate_th > 100:
        rate_th = 0.9
    area_last = last.power_metric("area")
    area_prev = prev.power_metric("area")
    rate = area_last / max(area_prev, 1e-9)
    peak_last, peak_prev = last.macd_peak(), prev.macd_peak()
    peak_rate = (peak_last / peak_prev) if peak_prev > 1e-6 and peak_last > 1e-6 else None
    peak_txt = f"（峰值比{peak_rate:.2f}）" if peak_rate is not None else ""
    bars_ago = ctx.bars_ago(last.end_raw.idx)
    if last.is_down and last.low <= prev.low and rate <= rate_th:
        desc = (
            f"笔背驰(底背驰)：向下笔#{last.idx}创新低{last.low:.2f}，MACD面积仅为前一下跌笔#{prev.idx}的{rate:.2f}倍"
            f"{peak_txt}，力度衰竭"
        )
        return [
            _mk(
                code="czsc_bi_divergence_bull",
                name="笔背驰(底背驰)",
                category=SignalCategory.DIVERGENCE,
                direction="bullish",
                score=freshness(74.0, bars_ago, ctx.config.recent_bsp_bars),
                confidence="confirmed",
                description=desc,
                source="czsc",
                price_anchor=last.low,
                stop_loss=last.low * 0.995,
                bars_ago=bars_ago,
                meta={"rate": round(rate, 4), "macd_peak_rate": None if peak_rate is None else round(peak_rate, 4), "prev_bi_idx": prev.idx},
            )
        ]
    if last.is_up and last.high >= prev.high and rate <= rate_th:
        desc = (
            f"笔背驰(顶背驰)：向上笔#{last.idx}创新高{last.high:.2f}，MACD面积仅为前一上涨笔#{prev.idx}的{rate:.2f}倍"
            f"{peak_txt}，力度衰竭"
        )
        return [
            _mk(
                code="czsc_bi_divergence_bear",
                name="笔背驰(顶背驰)",
                category=SignalCategory.DIVERGENCE,
                direction="bearish",
                score=freshness(74.0, bars_ago, ctx.config.recent_bsp_bars),
                confidence="confirmed",
                description=desc,
                source="czsc",
                price_anchor=last.high,
                stop_loss=last.high * 1.005,
                bars_ago=bars_ago,
                meta={"rate": round(rate, 4), "macd_peak_rate": None if peak_rate is None else round(peak_rate, 4), "prev_bi_idx": prev.idx},
            )
        ]
    return []


def _sig_zdy_macd_bc(ctx: AnalysisContext, th: float = 50.0) -> List[SignalItem]:
    """Port of czsc zdy_macd_bc_V230422: pivot + MACD area divergence over N bis."""
    bis = ctx.sure_bis
    if len(bis) < 7 or _ubi_len(ctx) > 7:
        return []
    for n in (9, 7, 5):
        if len(bis) < n:
            continue
        sel = bis[-n:]
        mid = sel[1 : n - 1]
        zs = _zs_from_bis(mid)
        if not zs["valid"]:
            continue
        bi1, bi2 = sel[0], sel[-1]
        raw1 = bi1.raw_bars
        raw2 = bi2.raw_bars
        inner1 = raw1[1:-1] if len(raw1) > 2 else raw1
        inner2 = raw2[1:-1] if len(raw2) > 2 else raw2
        if not inner1 or not inner2 or len(raw1) < 2 or len(raw2) < 2:
            continue
        if bi1.is_up:
            area1 = sum(b.ind.macd for b in inner1 if b.ind.macd > 0)
            area2 = sum(b.ind.macd for b in inner2 if b.ind.macd > 0)
        else:
            area1 = sum(b.ind.macd for b in inner1 if b.ind.macd < 0)
            area2 = sum(b.ind.macd for b in inner2 if b.ind.macd < 0)
        if area2 > area1 * th / 100.0:
            continue
        dif1 = raw1[-2].ind.dif
        dif2 = raw2[-2].ind.dif
        # DIF over the middle pivot's end fractals
        zs_difs: List[float] = []
        for mb_bi in mid:
            fx = ctx.bi_end_fx(mb_bi)
            if fx is None:
                continue
            zs_difs.extend(b.ind.dif for b in fx.raw_bars)
        if not zs_difs:
            continue
        min_low = min(b.low for b in sel)
        max_high = max(b.high for b in sel)
        bars_ago = ctx.bars_ago(bi2.end_raw.idx)
        if bi1.is_up and bi1.low == min_low and bi2.high == max_high:
            dif_zero = min(zs_difs)
            if dif_zero < 0.0 and dif1 > dif2 > 0.0:
                return [
                    _mk(
                        code="czsc_zdy_macd_bc_bear",
                        name=f"MACD面积背驰(上涨{n}笔)",
                        category=SignalCategory.DIVERGENCE,
                        direction="bearish",
                        score=freshness(76.0, bars_ago, ctx.config.recent_bsp_bars),
                        confidence="confirmed",
                        description=(
                            f"上涨{n}笔结构：中枢DIF位于零轴下方({dif_zero:.3f})，末笔创新高但MACD面积收缩，"
                            f"末笔DIF({dif2:.3f})低于首笔DIF({dif1:.3f})，顶背驰"
                        ),
                        source="czsc",
                        price_anchor=bi2.high,
                        stop_loss=bi2.high * 1.005,
                        bars_ago=bars_ago,
                        meta={"n": n, "area1": round(area1, 4), "area2": round(area2, 4), "dif1": round(dif1, 4), "dif2": round(dif2, 4)},
                    )
                ]
        if bi1.is_down and bi1.high == max_high and bi2.low == min_low:
            dif_zero = max(zs_difs)
            if dif_zero > 0.0 and dif1 < dif2 < 0.0:
                return [
                    _mk(
                        code="czsc_zdy_macd_bc_bull",
                        name=f"MACD面积背驰(下跌{n}笔)",
                        category=SignalCategory.DIVERGENCE,
                        direction="bullish",
                        score=freshness(76.0, bars_ago, ctx.config.recent_bsp_bars),
                        confidence="confirmed",
                        description=(
                            f"下跌{n}笔结构：中枢DIF位于零轴上方({dif_zero:.3f})，末笔创新低但MACD面积收缩，"
                            f"末笔DIF({dif2:.3f})高于首笔DIF({dif1:.3f})，底背驰"
                        ),
                        source="czsc",
                        price_anchor=bi2.low,
                        stop_loss=bi2.low * 0.995,
                        bars_ago=bars_ago,
                        meta={"n": n, "area1": round(area1, 4), "area2": round(area2, 4), "dif1": round(dif1, 4), "dif2": round(dif2, 4)},
                    )
                ]
    return []


def _sig_tas_macd_bc(ctx: AnalysisContext, n: int = 3, m: int = 50) -> List[SignalItem]:
    """Port of czsc tas_macd_bc_V221201: recent n-bar vs reference m-bar MACD divergence."""
    bars = ctx.raw_bars
    if len(bars) < n + m:
        return []
    m_bars = bars[-(n + m) : -n]
    n_bars = bars[-n:]
    m_macd = [b.ind.macd for b in m_bars]
    n_macd = [b.ind.macd for b in n_bars]
    n_last = n_macd[-1]
    n_prev = n_macd[-2] if len(n_macd) > 1 else 0.0
    out: List[SignalItem] = []
    if n_last > n_prev:
        if min(b.close for b in n_bars) < min(b.close for b in m_bars) and min(n_macd) > min(m_macd):
            out.append(
                _mk(
                    code="czsc_tas_macd_bc_bull",
                    name="MACD底部背驰",
                    category=SignalCategory.DIVERGENCE,
                    direction="bullish",
                    score=68.0,
                    confidence="confirmed",
                    description=f"近{n}根K线价格创新低但MACD柱最小值抬高（{min(n_macd):.4f} > {min(m_macd):.4f}），底背驰",
                    source="czsc",
                    price_anchor=min(b.low for b in n_bars),
                    stop_loss=min(b.low for b in n_bars) * 0.995,
                    bars_ago=0,
                    meta={"n": n, "m": m},
                )
            )
    elif n_last < n_prev:
        if max(b.close for b in n_bars) > max(b.close for b in m_bars) and max(n_macd) < max(m_macd):
            out.append(
                _mk(
                    code="czsc_tas_macd_bc_bear",
                    name="MACD顶部背驰",
                    category=SignalCategory.DIVERGENCE,
                    direction="bearish",
                    score=68.0,
                    confidence="confirmed",
                    description=f"近{n}根K线价格创新高但MACD柱最大值走低（{max(n_macd):.4f} < {max(m_macd):.4f}），顶背驰",
                    source="czsc",
                    price_anchor=max(b.high for b in n_bars),
                    stop_loss=max(b.high for b in n_bars) * 1.005,
                    bars_ago=0,
                    meta={"n": n, "m": m},
                )
            )
    return out


# =====================================================================
# 3. czsc 笔结束辅助 (BI_END)
# =====================================================================

def _sig_bi_end_104(ctx: AnalysisContext, th: float = 50.0, period: int = 5) -> List[SignalItem]:
    """Port of cxt_bi_end_V230104: three-bar reversal + MA5 threshold at Bi end."""
    bis = ctx.sure_bis
    bars = ctx.raw_bars
    if len(bis) < 3 or len(bars) < 3 or _ubi_len(ctx) >= 7:
        return []
    bar1, bar2, bar3 = bars[-3], bars[-2], bars[-1]
    ma = bar3.ind.mas.get(period)
    if ma is None:
        return []
    last_bi = bis[-1]
    lows_min = min(bar1.low, bar2.low, bar3.low)
    highs_max = max(bar1.high, bar2.high, bar3.high)
    out: List[SignalItem] = []
    if last_bi.is_down and lows_min == last_bi.low:
        if bar1.close > bar1.open and bar2.close > bar2.open and bar3.close > bar3.open and ma * (1.0 + th / 10000.0) < bar3.close:
            out.append(
                _mk(
                    code="czsc_bi_end_104_bull",
                    name="三连阳站上均线(笔结束辅助)",
                    category=SignalCategory.BI_END,
                    direction="bullish",
                    score=66.0,
                    confidence="tentative",
                    description=f"向下笔#{last_bi.idx}末端出现三连阳，收盘{bar3.close:.2f}高于MA{period}({ma:.2f}) {th:.0f}BP以上，笔结束看多",
                    source="czsc",
                    price_anchor=last_bi.low,
                    stop_loss=last_bi.low * 0.995,
                    bars_ago=0,
                    meta={"ma_period": period, "th_bp": th},
                )
            )
    if last_bi.is_up and highs_max == last_bi.high:
        if bar1.close < bar1.open and bar2.close < bar2.open and bar3.close < bar3.open and ma * (1.0 - th / 10000.0) > bar3.close:
            out.append(
                _mk(
                    code="czsc_bi_end_104_bear",
                    name="三连阴跌破均线(笔结束辅助)",
                    category=SignalCategory.BI_END,
                    direction="bearish",
                    score=66.0,
                    confidence="tentative",
                    description=f"向上笔#{last_bi.idx}末端出现三连阴，收盘{bar3.close:.2f}低于MA{period}({ma:.2f}) {th:.0f}BP以上，笔结束看空",
                    source="czsc",
                    price_anchor=last_bi.high,
                    stop_loss=last_bi.high * 1.005,
                    bars_ago=0,
                    meta={"ma_period": period, "th_bp": th},
                )
            )
    return out


def _sig_bi_end_224(ctx: AnalysisContext) -> List[SignalItem]:
    """Port of cxt_bi_end_V230224: end-fractal shadow ratio + volume vs Bi mean."""
    bis = ctx.sure_bis
    if len(bis) <= 3 or _ubi_len(ctx) >= 7:
        return []
    last_bi = bis[-1]
    fx = ctx.bi_end_fx(last_bi)
    if fx is None:
        return []
    bi_bars = last_bi.raw_bars
    fx_bars = fx.raw_bars
    if not bi_bars or not fx_bars:
        return []
    bi_vol_mean = sum(b.volume for b in bi_bars) / len(bi_bars)
    fx_vol_mean = sum(b.volume for b in fx_bars) / len(fx_bars)
    if bi_vol_mean <= 0:
        return []

    def _upper(b):
        return max(0.0, b.high - max(b.open, b.close))

    def _lower(b):
        return max(0.0, min(b.open, b.close) - b.low)

    bar1 = min(fx_bars[1:] or fx_bars, key=lambda b: b.low)
    bar2 = max(fx_bars[1:] or fx_bars, key=lambda b: b.high)
    out: List[SignalItem] = []
    if _upper(bar1) > _lower(bar1) * 2.0 and fx_vol_mean > bi_vol_mean * 2.0:
        out.append(
            _mk(
                code="czsc_bi_end_224_bear",
                name="长上影放量(笔结束辅助)",
                category=SignalCategory.BI_END,
                direction="bearish",
                score=62.0,
                confidence="tentative",
                description=f"笔#{last_bi.idx}末端分型长上影(上影是下影2倍以上)且分型均量为笔均量的{fx_vol_mean / bi_vol_mean:.2f}倍，见顶信号",
                source="czsc",
                price_anchor=bar1.high,
                stop_loss=bar1.high * 1.005,
                bars_ago=ctx.bars_ago(bar1.idx),
                meta={"fx_vol_ratio": round(fx_vol_mean / bi_vol_mean, 3)},
            )
        )
    if 2.0 * _upper(bar2) < _lower(bar2) and fx_vol_mean < bi_vol_mean * 0.618:
        out.append(
            _mk(
                code="czsc_bi_end_224_bull",
                name="长下影缩量(笔结束辅助)",
                category=SignalCategory.BI_END,
                direction="bullish",
                score=62.0,
                confidence="tentative",
                description=f"笔#{last_bi.idx}末端分型长下影(下影是上影2倍以上)且分型均量缩至笔均量的{fx_vol_mean / bi_vol_mean:.2f}倍，见底信号",
                source="czsc",
                price_anchor=bar2.low,
                stop_loss=bar2.low * 0.995,
                bars_ago=ctx.bars_ago(bar2.idx),
                meta={"fx_vol_ratio": round(fx_vol_mean / bi_vol_mean, 3)},
            )
        )
    return out


def _sig_bi_end_312(ctx: AnalysisContext) -> List[SignalItem]:
    """Port of cxt_bi_end_V230312: MACD histogram recovery inside the end fractal."""
    bis = ctx.sure_bis
    if len(bis) < 3 or _ubi_len(ctx) >= 7:
        return []
    last_bi = bis[-1]
    fx = ctx.bi_end_fx(last_bi)
    if fx is None:
        return []
    fx_bars = fx.raw_bars
    if not fx_bars:
        return []
    macd1 = fx_bars[-1].ind.macd
    macd2 = fx_bars[0].ind.macd
    bars_ago = ctx.bars_ago(fx_bars[-1].idx)
    if last_bi.is_down and macd1 > macd2:
        return [
            _mk(
                code="czsc_bi_end_312_bull",
                name="MACD柱收敛(笔结束辅助)",
                category=SignalCategory.BI_END,
                direction="bullish",
                score=62.0,
                confidence="tentative",
                description=f"向下笔#{last_bi.idx}末端分型MACD柱由{macd2:.4f}收敛至{macd1:.4f}，绿柱缩短，看多",
                source="czsc",
                price_anchor=last_bi.low,
                stop_loss=last_bi.low * 0.995,
                bars_ago=bars_ago,
                meta={"macd_start": round(macd2, 5), "macd_end": round(macd1, 5)},
            )
        ]
    if last_bi.is_up and macd1 < macd2:
        return [
            _mk(
                code="czsc_bi_end_312_bear",
                name="MACD柱收敛(笔结束辅助)",
                category=SignalCategory.BI_END,
                direction="bearish",
                score=62.0,
                confidence="tentative",
                description=f"向上笔#{last_bi.idx}末端分型MACD柱由{macd2:.4f}回落至{macd1:.4f}，红柱缩短，看空",
                source="czsc",
                price_anchor=last_bi.high,
                stop_loss=last_bi.high * 1.005,
                bars_ago=bars_ago,
                meta={"macd_start": round(macd2, 5), "macd_end": round(macd1, 5)},
            )
        ]
    return []


def _sig_bi_end_815(ctx: AnalysisContext) -> List[SignalItem]:
    """Port of cxt_bi_end_V230815: quick reverse break of the last Bi extreme."""
    bis = ctx.sure_bis
    if len(bis) < 5 or _ubi_len(ctx) >= 5 or not ctx.raw_bars:
        return []
    bi = bis[-1]
    last_bar = ctx.raw_bars[-1]
    if bi.is_up and last_bar.low < bi.low:
        return [
            _mk(
                code="czsc_bi_end_815_bear",
                name="快速反向突破(笔结束)",
                category=SignalCategory.BI_END,
                direction="bearish",
                score=64.0,
                confidence="tentative",
                description=f"向上笔#{bi.idx}刚结束即被跌破起点低点{bi.low:.2f}，笔结束确认看空",
                source="czsc",
                price_anchor=bi.low,
                stop_loss=bi.high * 1.005,
                bars_ago=0,
            )
        ]
    if bi.is_down and last_bar.high > bi.high:
        return [
            _mk(
                code="czsc_bi_end_815_bull",
                name="快速反向突破(笔结束)",
                category=SignalCategory.BI_END,
                direction="bullish",
                score=64.0,
                confidence="tentative",
                description=f"向下笔#{bi.idx}刚结束即被突破起点高点{bi.high:.2f}，笔结束确认看多",
                source="czsc",
                price_anchor=bi.high,
                stop_loss=bi.low * 0.995,
                bars_ago=0,
            )
        ]
    return []


def _sig_ubi_end(ctx: AnalysisContext) -> List[SignalItem]:
    """Port of cxt_ubi_end_V230816: unfinished Bi extension count (new highs/lows)."""
    ubi = ctx.ubi
    if ubi is None or len(ubi.fxs) <= 2 or ubi.raw_len <= 5:
        return []
    last_bar = ctx.raw_bars[-1]
    if ubi.direction == Direction.UP:
        tops = [f for f in ubi.fxs if f.mark.value == "top"]
        if not tops:
            return []
        cnt = 1
        cur = tops[0]
        for fx in tops[1:]:
            if fx.high > cur.high:
                cnt += 1
                cur = fx
        if last_bar.high > cur.high:
            return [
                _mk(
                    code="czsc_ubi_end_high",
                    name=f"未完成笔第{cnt + 1}次新高",
                    category=SignalCategory.BI_END,
                    direction="neutral",
                    score=46.0,
                    confidence="tentative",
                    description=f"未完成向上笔内部顶分型依次抬高，当前为第{cnt + 1}次新高，笔仍在延伸",
                    source="czsc",
                    price_anchor=last_bar.high,
                    bars_ago=0,
                    meta={"new_high_count": cnt + 1},
                )
            ]
    if ubi.direction == Direction.DOWN:
        bots = [f for f in ubi.fxs if f.mark.value == "bottom"]
        if not bots:
            return []
        cnt = 1
        cur = bots[0]
        for fx in bots[1:]:
            if fx.low < cur.low:
                cnt += 1
                cur = fx
        if last_bar.low < cur.low:
            return [
                _mk(
                    code="czsc_ubi_end_low",
                    name=f"未完成笔第{cnt + 1}次新低",
                    category=SignalCategory.BI_END,
                    direction="neutral",
                    score=46.0,
                    confidence="tentative",
                    description=f"未完成向下笔内部底分型依次降低，当前为第{cnt + 1}次新低，笔仍在延伸",
                    source="czsc",
                    price_anchor=last_bar.low,
                    bars_ago=0,
                    meta={"new_low_count": cnt + 1},
                )
            ]
    return []


# =====================================================================
# 4. czsc 均线辅助二/三买卖 & 趋势跟随 (CHAN_BSP)
# =====================================================================

def _ma_at(bar, period: int) -> Optional[float]:
    return bar.ind.mas.get(period)


def _sig_second_bs_320(ctx: AnalysisContext, period: int = 21) -> List[SignalItem]:
    """Port of cxt_second_bs_V230320: MA21-assisted second buy/sell."""
    bis = ctx.sure_bis
    if len(bis) < 7:
        return []
    b1, _, b3, _, b5 = bis[-5], bis[-4], bis[-3], bis[-2], bis[-1]
    b1_fx = ctx.bi_end_fx(b1)
    b3_fx = ctx.bi_end_fx(b3)
    b5_fxa = ctx.bi_begin_fx(b5)
    b5_fxb = ctx.bi_end_fx(b5)
    if any(fx is None for fx in (b1_fx, b3_fx, b5_fxa, b5_fxb)):
        return []
    b1_bars, b3_bars = b1_fx.raw_bars, b3_fx.raw_bars
    b5_a_bars, b5_b_bars = b5_fxa.raw_bars, b5_fxb.raw_bars
    if min(len(b1_bars), len(b3_bars), len(b5_a_bars), len(b5_b_bars)) < 2:
        return []
    b1_ma = _ma_at(b1_bars[-2], period)
    b3_ma = _ma_at(b3_bars[-2], period)
    b5_ma_a = _ma_at(b5_a_bars[-2], period)
    b5_ma_b = _ma_at(b5_b_bars[-2], period)
    if any(v is None for v in (b1_ma, b3_ma, b5_ma_a, b5_ma_b)):
        return []
    bars_ago = ctx.bars_ago(b5.end_raw.idx)
    if b5.is_down and b1.low < b1_ma and b3.low < b3_ma and b5_ma_a < b5_ma_b:
        return [
            _mk(
                code="czsc_second_bs_320_bull",
                name="二买(MA21辅助)",
                category=SignalCategory.CHAN_BSP,
                direction="bullish",
                score=freshness(68.0, bars_ago, ctx.config.recent_bsp_bars),
                confidence="confirmed",
                description=(
                    f"前两笔回撤均偏离MA{period}下方，最新向下笔#{b5.idx}终点均线回升(MA{period} {b5_ma_a:.2f}→{b5_ma_b:.2f})，"
                    f"不破前低{b1.low:.2f}，构成二买辅助信号"
                ),
                source="czsc",
                price_anchor=b5.low,
                stop_loss=b5.low * 0.995,
                bars_ago=bars_ago,
                meta={"ma_period": period, "b1_low": b1.low, "b5_low": b5.low},
            )
        ]
    if b5.is_up and b1.high > b1_ma and b3.high > b3_ma and b5_ma_a > b5_ma_b:
        return [
            _mk(
                code="czsc_second_bs_320_bear",
                name="二卖(MA21辅助)",
                category=SignalCategory.CHAN_BSP,
                direction="bearish",
                score=freshness(68.0, bars_ago, ctx.config.recent_bsp_bars),
                confidence="confirmed",
                description=(
                    f"前两笔反弹均偏离MA{period}上方，最新向上笔#{b5.idx}终点均线回落(MA{period} {b5_ma_a:.2f}→{b5_ma_b:.2f})，"
                    f"不破前高{b1.high:.2f}，构成二卖辅助信号"
                ),
                source="czsc",
                price_anchor=b5.high,
                stop_loss=b5.high * 1.005,
                bars_ago=bars_ago,
                meta={"ma_period": period, "b1_high": b1.high, "b5_high": b5.high},
            )
        ]
    return []


def _sig_third_bs_318(ctx: AnalysisContext, period: int = 34) -> List[SignalItem]:
    """Port of cxt_third_bs_V230318: MA34-assisted third buy/sell after pivot exit."""
    bis = ctx.sure_bis
    if len(bis) < 7:
        return []
    b1, _, b3, _, b5 = bis[-5], bis[-4], bis[-3], bis[-2], bis[-1]
    zs_zd = max(b1.low, b3.low)
    zs_zg = min(b1.high, b3.high)
    if zs_zd > zs_zg:
        return []
    f1, f3, f5 = ctx.bi_end_fx(b1), ctx.bi_end_fx(b3), ctx.bi_end_fx(b5)
    if any(fx is None for fx in (f1, f3, f5)):
        return []
    bars1, bars3, bars5 = f1.raw_bars, f3.raw_bars, f5.raw_bars
    if not bars1 or not bars3 or not bars5:
        return []
    ma_1 = _ma_at(bars1[-1], period)
    ma_3 = _ma_at(bars3[-1], period)
    ma_5 = _ma_at(bars5[-1], period)
    if any(v is None for v in (ma_1, ma_3, ma_5)):
        return []
    bars_ago = ctx.bars_ago(b5.end_raw.idx)
    if b5.is_down and b5.low > zs_zg and ma_5 > ma_3 > ma_1:
        return [
            _mk(
                code="czsc_third_bs_318_bull",
                name="三买(MA34辅助)",
                category=SignalCategory.CHAN_BSP,
                direction="bullish",
                score=freshness(70.0, bars_ago, ctx.config.recent_bsp_bars),
                confidence="confirmed",
                description=(
                    f"前3笔中枢区间[{zs_zd:.2f},{zs_zg:.2f}]，向下笔#{b5.idx}回抽低点{b5.low:.2f}高于ZG，"
                    f"MA{period}依次抬升({ma_1:.2f}→{ma_3:.2f}→{ma_5:.2f})，构成三买辅助信号"
                ),
                source="czsc",
                price_anchor=b5.low,
                stop_loss=zs_zg * 0.995,
                bars_ago=bars_ago,
                meta={"ma_period": period, "zs_zd": zs_zd, "zs_zg": zs_zg},
            )
        ]
    if b5.is_up and b5.high < zs_zd and ma_5 < ma_3 < ma_1:
        return [
            _mk(
                code="czsc_third_bs_318_bear",
                name="三卖(MA34辅助)",
                category=SignalCategory.CHAN_BSP,
                direction="bearish",
                score=freshness(70.0, bars_ago, ctx.config.recent_bsp_bars),
                confidence="confirmed",
                description=(
                    f"前3笔中枢区间[{zs_zd:.2f},{zs_zg:.2f}]，向上笔#{b5.idx}反抽高点{b5.high:.2f}低于ZD，"
                    f"MA{period}依次下行({ma_1:.2f}→{ma_3:.2f}→{ma_5:.2f})，构成三卖辅助信号"
                ),
                source="czsc",
                price_anchor=b5.high,
                stop_loss=zs_zd * 1.005,
                bars_ago=bars_ago,
                meta={"ma_period": period, "zs_zd": zs_zd, "zs_zg": zs_zg},
            )
        ]
    return []


def _sig_trend_follow_526(ctx: AnalysisContext) -> List[SignalItem]:
    """Port of cxt_bs_V240526: strong pen + shallow pullback trend-following BS."""
    bis = ctx.sure_bis
    if len(bis) < 11:
        return []
    sel = bis[-7:]
    b2, b1 = sel[-2], sel[-1]
    max_pp = max(b.power_price for b in sel)
    max_pv = max(_interior_volume(b) for b in sel)
    max_slope = max(abs(b.slope) for b in sel)
    if b2.snr < 0.7 or (b2.power_price < max_pp and _interior_volume(b2) < max_pv and b2.slope < max_slope):
        return []
    bars_ago = ctx.bars_ago(b1.end_raw.idx)
    if b2.is_up and b1.is_down and 0.1 * b2.power_price < b1.power_price < 0.7 * b2.power_price:
        return [
            _mk(
                code="czsc_trend_follow_526_bull",
                name="强笔后浅回撤(趋势跟随)",
                category=SignalCategory.CHAN_BSP,
                direction="bullish",
                score=freshness(64.0, bars_ago, ctx.config.recent_bsp_bars),
                confidence="confirmed",
                description=(
                    f"强上涨笔#{b2.idx}(SNR {b2.snr:.2f}，力度{b2.power_price:.2f})后回撤笔#{b1.idx}力度"
                    f"{b1.power_price:.2f}，为强笔的{b1.power_price / max(b2.power_price, 1e-9) * 100:.0f}%，浅回撤买点"
                ),
                source="czsc",
                price_anchor=b1.low,
                stop_loss=b1.low * 0.995,
                bars_ago=bars_ago,
                meta={"strong_bi": b2.idx, "retrace_ratio": round(b1.power_price / max(b2.power_price, 1e-9), 4)},
            )
        ]
    if b2.is_down and b1.is_up and 0.2 * b2.power_price < b1.power_price < 0.7 * b2.power_price:
        return [
            _mk(
                code="czsc_trend_follow_526_bear",
                name="强笔后浅反弹(趋势跟随)",
                category=SignalCategory.CHAN_BSP,
                direction="bearish",
                score=freshness(64.0, bars_ago, ctx.config.recent_bsp_bars),
                confidence="confirmed",
                description=(
                    f"强下跌笔#{b2.idx}(SNR {b2.snr:.2f}，力度{b2.power_price:.2f})后反弹笔#{b1.idx}力度"
                    f"{b1.power_price:.2f}，为强笔的{b1.power_price / max(b2.power_price, 1e-9) * 100:.0f}%，浅反弹卖点"
                ),
                source="czsc",
                price_anchor=b1.high,
                stop_loss=b1.high * 1.005,
                bars_ago=bars_ago,
                meta={"strong_bi": b2.idx, "retrace_ratio": round(b1.power_price / max(b2.power_price, 1e-9), 4)},
            )
        ]
    return []


def _sig_trend_follow_527(ctx: AnalysisContext) -> List[SignalItem]:
    """Port of cxt_bs_V240527: strong last pen + shallow UBI pullback."""
    bis = ctx.sure_bis
    if len(bis) < 11:
        return []
    sel = bis[-7:]
    b1 = sel[-1]
    max_pp = max(b.power_price for b in sel)
    max_pv = max(_interior_volume(b) for b in sel)
    max_slope = max(abs(b.slope) for b in sel)
    if b1.snr < 0.7 or (b1.power_price < max_pp and _interior_volume(b1) < max_pv and b1.slope < max_slope):
        return []
    ubi = ctx.ubi
    if ubi is None or len(ubi.raw_bars) < 7:
        return []
    ubi_pp = max(b.high for b in ubi.raw_bars) - min(b.low for b in ubi.raw_bars)
    if b1.is_up and 0.1 * b1.power_price < ubi_pp < 0.7 * b1.power_price:
        return [
            _mk(
                code="czsc_trend_follow_527_bull",
                name="强笔后未完成笔浅回撤(趋势跟随)",
                category=SignalCategory.CHAN_BSP,
                direction="bullish",
                score=62.0,
                confidence="tentative",
                description=(
                    f"强上涨笔#{b1.idx}(SNR {b1.snr:.2f})后当前未完成向下笔振幅{ubi_pp:.2f}，"
                    f"为强笔的{ubi_pp / max(b1.power_price, 1e-9) * 100:.0f}%，浅回撤买点"
                ),
                source="czsc",
                price_anchor=min(b.low for b in ubi.raw_bars),
                stop_loss=b1.low * 0.995,
                bars_ago=0,
                meta={"strong_bi": b1.idx, "ubi_power": round(ubi_pp, 4)},
            )
        ]
    if b1.is_down and 0.2 * b1.power_price < ubi_pp < 0.7 * b1.power_price:
        return [
            _mk(
                code="czsc_trend_follow_527_bear",
                name="强笔后未完成笔浅反弹(趋势跟随)",
                category=SignalCategory.CHAN_BSP,
                direction="bearish",
                score=62.0,
                confidence="tentative",
                description=(
                    f"强下跌笔#{b1.idx}(SNR {b1.snr:.2f})后当前未完成向上笔振幅{ubi_pp:.2f}，"
                    f"为强笔的{ubi_pp / max(b1.power_price, 1e-9) * 100:.0f}%，浅反弹卖点"
                ),
                source="czsc",
                price_anchor=max(b.high for b in ubi.raw_bars),
                stop_loss=b1.high * 1.005,
                bars_ago=0,
                meta={"strong_bi": b1.idx, "ubi_power": round(ubi_pp, 4)},
            )
        ]
    return []


# =====================================================================
# 5. czsc 多笔形态 / 中枢结构 / 决策区域 (PATTERN, PIVOT)
# =====================================================================

def _pattern_direction(label: str) -> str:
    if any(k in label for k in ("底背驰", "类三买", "上颈线突破")):
        return "bullish"
    if any(k in label for k in ("顶背驰", "类三卖", "下颈线突破")):
        return "bearish"
    if "向上" in label:
        return "bullish"
    if "向下" in label:
        return "bearish"
    return "neutral"


def _pattern_score(label: str) -> float:
    if "背驰" in label:
        return 72.0
    if "类三" in label:
        return 68.0
    if "颈线" in label:
        return 64.0
    if "中枢完成" in label:
        return 62.0
    return 54.0


def _sig_patterns(ctx: AnalysisContext) -> List[SignalItem]:
    """cxt_three/five/seven_bi patterns, zdy_zs, double_zs, range oscillation.

    Unlike upstream czsc (which hard-gates on bars_ubi length), patterns are
    always reported and aged via bars_ago freshness decay.
    """
    bis = ctx.sure_bis
    out: List[SignalItem] = []
    if not bis:
        return out
    last_end_idx = bis[-1].end_raw.idx
    bars_ago = ctx.bars_ago(last_end_idx)

    for code, name, label in (
        ("czsc_three_bi", "三笔形态", three_bi_pattern(bis)),
        ("czsc_five_bi", "五笔形态", five_bi_pattern(bis)),
        ("czsc_seven_bi", "七笔形态", seven_bi_pattern(bis)),
    ):
        if label in ("其他", "数据不足", ""):
            continue
        direction = _pattern_direction(label)
        out.append(
            _mk(
                code=code,
                name=f"{name}: {label}",
                category=SignalCategory.PATTERN,
                direction=direction,
                score=freshness(_pattern_score(label), bars_ago, ctx.config.recent_bsp_bars),
                confidence="confirmed",
                description=f"最近确认笔构成{name}「{label}」",
                source="czsc",
                price_anchor=bis[-1].end_val,
                bars_ago=bars_ago,
                meta={"pattern": label, "bi_count": len(bis)},
            )
        )

    for code, name, label in (
        ("czsc_zdy_zs", "中枢形态", zdy_zs_pattern(bis)),
        ("czsc_zdy_zs_space", "中枢空间", zdy_zs_space(bis)),
    ):
        if label == "其他":
            continue
        direction = "bullish" if label.startswith("上涨") else "bearish"
        out.append(
            _mk(
                code=code,
                name=f"{name}: {label}",
                category=SignalCategory.PIVOT,
                direction=direction,
                score=freshness(64.0, bars_ago, ctx.config.recent_bsp_bars),
                confidence="confirmed",
                description=f"最近确认笔构成{name}结构「{label}」",
                source="czsc",
                price_anchor=bis[-1].end_val,
                bars_ago=bars_ago,
                meta={"pattern": label},
            )
        )

    # cxt_double_zs_V230311
    if len(bis) >= 7:
        sel = bis[-20:]
        zss = _get_zs_seq(sel)
        if len(zss) >= 2 and len(zss[-2]["bis"]) >= 2 and len(zss[-1]["bis"]) >= 2:
            zs1, zs2 = zss[-2], zss[-1]
            ts1 = zs2["bis"][-1].merged_len
            ts2 = zs2["bis"][-2].merged_len
            last_bi = sel[-1]
            if last_bi.is_down and ts1 >= ts2 * 2 and zs1["gg"] > zs2["gg"]:
                out.append(
                    _mk(
                        code="czsc_double_zs_bull",
                        name="双中枢衰竭(看多)",
                        category=SignalCategory.PIVOT,
                        direction="bullish",
                        score=freshness(66.0, bars_ago, ctx.config.recent_bsp_bars),
                        confidence="confirmed",
                        description=f"双中枢结构：后中枢内部末笔时长{ts1}≥前笔{ts2}的2倍且中枢下移衰竭，看多",
                        source="czsc",
                        price_anchor=last_bi.low,
                        stop_loss=last_bi.low * 0.995,
                        bars_ago=bars_ago,
                        meta={"ts1": ts1, "ts2": ts2},
                    )
                )
            if last_bi.is_up and ts1 >= ts2 * 2 and zs1["dd"] < zs2["dd"]:
                out.append(
                    _mk(
                        code="czsc_double_zs_bear",
                        name="双中枢衰竭(看空)",
                        category=SignalCategory.PIVOT,
                        direction="bearish",
                        score=freshness(66.0, bars_ago, ctx.config.recent_bsp_bars),
                        confidence="confirmed",
                        description=f"双中枢结构：后中枢内部末笔时长{ts1}≥前笔{ts2}的2倍且中枢上移衰竭，看空",
                        source="czsc",
                        price_anchor=last_bi.high,
                        stop_loss=last_bi.high * 1.005,
                        bars_ago=bars_ago,
                        meta={"ts1": ts1, "ts2": ts2},
                    )
                )

    # byi_symmetry_zs_V221107
    for i in (7, 5, 3):
        if len(bis) >= i and is_symmetry_zs(bis[-i:], 0.3):
            direction = "bullish" if bis[-1].is_down else "bearish"
            out.append(
                _mk(
                    code="czsc_symmetry_zs",
                    name=f"对称中枢({i}笔)",
                    category=SignalCategory.PATTERN,
                    direction=direction,
                    score=freshness(58.0, bars_ago, ctx.config.recent_bsp_bars),
                    confidence="confirmed",
                    description=f"最近{i}笔构成对称中枢(力度变异系数≤0.3)，末笔{'向下' if bis[-1].is_down else '向上'}",
                    source="czsc",
                    price_anchor=bis[-1].end_val,
                    bars_ago=bars_ago,
                    meta={"bi_count": i},
                )
            )
            break
    return out


def _get_zs_seq(bis: Sequence[Bi]) -> List[Dict[str, Any]]:
    """czsc get_zs_seq: sequentially merge consecutive bis into pivots."""
    zss: List[Dict[str, Any]] = []
    for bi in bis:
        if not zss:
            zss.append({"bis": [bi], **_zs_from_bis([bi])})
            continue
        last = zss[-1]
        separated = (bi.is_up and bi.high < last["zd"]) or (bi.is_down and bi.low > last["zg"])
        if separated:
            zss.append({"bis": [bi], **_zs_from_bis([bi])})
        else:
            new_bis = last["bis"] + [bi]
            zss[-1] = {"bis": new_bis, **_zs_from_bis(new_bis)}
    return zss


def _unique_prices(bars: Sequence[Any]) -> List[float]:
    prices = sorted(set(v for b in bars for v in (b.open, b.close, b.high, b.low)))
    return prices


def _sig_decisions(ctx: AnalysisContext) -> List[SignalItem]:
    """Ports of cxt_decision_V240526 / V240612 / V240613 / V240614 (决策区域)."""
    out: List[SignalItem] = []
    raw = ctx.raw_bars
    bis = ctx.sure_bis
    close = ctx.close

    # V240526: fractal-area price-layer decision
    if len(raw) >= 120 and bis:
        prices = _unique_prices(raw[-100:])
        bi = bis[-1]
        if bi.is_up:
            in_count = sum(1 for x in prices if close <= x <= bi.end_mb.high)
            if in_count <= 9:
                out.append(
                    _mk(
                        code="czsc_decision_526",
                        name="决策区域: 开空(分型区域)",
                        category=SignalCategory.PATTERN,
                        direction="bearish",
                        score=58.0,
                        confidence="confirmed",
                        description=f"向上笔末端收盘距顶分型上沿{bi.end_mb.high:.2f}仅剩{in_count}个价位层(≤9)，分型区域承压",
                        source="czsc",
                        price_anchor=bi.end_mb.high,
                        stop_loss=bi.end_mb.high * 1.005,
                        bars_ago=ctx.bars_ago(bi.end_raw.idx),
                        meta={"in_count": in_count},
                    )
                )
        elif bi.is_down:
            in_count = sum(1 for x in prices if bi.end_mb.low <= x <= close)
            if in_count <= 9:
                out.append(
                    _mk(
                        code="czsc_decision_526",
                        name="决策区域: 开多(分型区域)",
                        category=SignalCategory.PATTERN,
                        direction="bullish",
                        score=58.0,
                        confidence="confirmed",
                        description=f"向下笔末端收盘距底分型下沿{bi.end_mb.low:.2f}仅剩{in_count}个价位层(≤9)，分型区域获支撑",
                        source="czsc",
                        price_anchor=bi.end_mb.low,
                        stop_loss=bi.end_mb.low * 0.995,
                        bars_ago=ctx.bars_ago(bi.end_raw.idx),
                        meta={"in_count": in_count},
                    )
                )

    # V240612: W10 N9 high/low decision range
    if len(raw) >= 120:
        w, n = 10, 9
        prices = _unique_prices(raw[-100:])
        if prices:
            w_bars = raw[-w:]
            max_high = max(b.high for b in w_bars)
            min_low = min(b.low for b in w_bars)
            last = raw[-1]
            low_upper = sorted(x for x in prices if x >= min_low)
            high_lower = sorted((x for x in prices if x <= max_high), reverse=True)
            if low_upper and high_lower:
                low_range = low_upper[n] if len(low_upper) > n else low_upper[-1]
                high_range = high_lower[n] if len(high_lower) > n else high_lower[-1]
                if close < low_range and last.low != min_low:
                    out.append(
                        _mk(
                            code="czsc_decision_612",
                            name="决策区域: 开多(高低点低区)",
                            category=SignalCategory.PATTERN,
                            direction="bullish",
                            score=56.0,
                            confidence="confirmed",
                            description=f"收盘{close:.2f}落入近10根低点上方第9档{low_range:.2f}之下的低区，且未创新低",
                            source="czsc",
                            price_anchor=min_low,
                            stop_loss=min_low * 0.995,
                            bars_ago=0,
                            meta={"low_range": low_range, "high_range": high_range},
                        )
                    )
                if close > high_range and last.high != max_high:
                    out.append(
                        _mk(
                            code="czsc_decision_612",
                            name="决策区域: 开空(高低点高区)",
                            category=SignalCategory.PATTERN,
                            direction="bearish",
                            score=56.0,
                            confidence="confirmed",
                            description=f"收盘{close:.2f}落入近10根高点下方第9档{high_range:.2f}之上的高区，且未创新高",
                            source="czsc",
                            price_anchor=max_high,
                            stop_loss=max_high * 1.005,
                            bars_ago=0,
                            meta={"low_range": low_range, "high_range": high_range},
                        )
                    )

    # V240613 / V240614: volume-pen decision zones
    if len(bis) >= 6 and _ubi_len(ctx) <= 7:
        sel = bis[-4:]
        vols = [_interior_volume(b) for b in sel]
        max_vol = max(vols)
        last_bi = sel[-1]
        if max_vol > 0 and _interior_volume(last_bi) == max_vol:
            min_low = min(b.low for b in sel)
            max_high = max(b.high for b in sel)
            bars_ago = ctx.bars_ago(last_bi.end_raw.idx)
            if last_bi.is_down and last_bi.low != min_low:
                out.append(
                    _mk(
                        code="czsc_decision_613",
                        name="决策区域: 开多(放量未创新低)",
                        category=SignalCategory.PATTERN,
                        direction="bullish",
                        score=60.0,
                        confidence="confirmed",
                        description=f"近4笔中最后一笔(向下#{last_bi.idx})放量最大但未创新低，放量承接",
                        source="czsc",
                        price_anchor=last_bi.low,
                        stop_loss=min_low * 0.995,
                        bars_ago=bars_ago,
                        meta={"max_vol": round(max_vol, 2)},
                    )
                )
            if last_bi.is_up and last_bi.high != max_high:
                out.append(
                    _mk(
                        code="czsc_decision_613",
                        name="决策区域: 开空(放量未创新高)",
                        category=SignalCategory.PATTERN,
                        direction="bearish",
                        score=60.0,
                        confidence="confirmed",
                        description=f"近4笔中最后一笔(向上#{last_bi.idx})放量最大但未创新高，放量滞涨",
                        source="czsc",
                        price_anchor=last_bi.high,
                        stop_loss=max_high * 1.005,
                        bars_ago=bars_ago,
                        meta={"max_vol": round(max_vol, 2)},
                    )
                )
            if last_bi.is_down and last_bi.low == min_low:
                out.append(
                    _mk(
                        code="czsc_decision_614",
                        name="决策区域: 放量新低(开多观察)",
                        category=SignalCategory.PATTERN,
                        direction="bullish",
                        score=54.0,
                        confidence="tentative",
                        description=f"近4笔中最后一笔(向下#{last_bi.idx})放量创新低，空头动能释放",
                        source="czsc",
                        price_anchor=last_bi.low,
                        stop_loss=last_bi.low * 0.99,
                        bars_ago=bars_ago,
                        meta={"max_vol": round(max_vol, 2)},
                    )
                )
            if last_bi.is_up and last_bi.high == max_high:
                out.append(
                    _mk(
                        code="czsc_decision_614",
                        name="决策区域: 放量新高(开空观察)",
                        category=SignalCategory.PATTERN,
                        direction="bearish",
                        score=54.0,
                        confidence="tentative",
                        description=f"近4笔中最后一笔(向上#{last_bi.idx})放量创新高，多头动能释放",
                        source="czsc",
                        price_anchor=last_bi.high,
                        stop_loss=last_bi.high * 1.01,
                        bars_ago=bars_ago,
                        meta={"max_vol": round(max_vol, 2)},
                    )
                )
    return out


# =====================================================================
# 6. 量价 (VOLUME_PRICE)
# =====================================================================

def _sig_vol_ti_suo(ctx: AnalysisContext) -> List[SignalItem]:
    """Port of vol_ti_suo_V221216: three-bar volume ladder + price move."""
    bars = ctx.raw_bars
    if len(bars) < 5:
        return []
    b1, b2, b3 = bars[-1], bars[-2], bars[-3]
    if b1.volume > b2.volume > b3.volume:
        vol_state = "梯量"
    elif b1.volume < b2.volume < b3.volume:
        vol_state = "缩量"
    else:
        return []
    close_max = max(b2.close, b3.close)
    close_min = min(b2.close, b3.close)
    if b1.close < close_min and b1.close < b1.open:
        price_state = "价跌"
    elif b1.close > close_max and b1.close > b1.open:
        price_state = "价升"
    else:
        price_state = "价平"
    if vol_state == "梯量" and price_state == "价升":
        direction, score = "bullish", 58.0
    elif vol_state == "梯量" and price_state == "价跌":
        direction, score = "bearish", 60.0
    elif vol_state == "缩量" and price_state == "价跌":
        direction, score = "bullish", 50.0
    elif vol_state == "缩量" and price_state == "价升":
        direction, score = "neutral", 44.0
    else:
        direction, score = "neutral", 40.0
    return [
        _mk(
            code="czsc_vol_ti_suo",
            name=f"{vol_state}{price_state}",
            category=SignalCategory.VOLUME_PRICE,
            direction=direction,
            score=score,
            confidence="confirmed",
            description=f"最近三根K线成交量呈{vol_state}，价格{price_state}",
            source="czsc",
            price_anchor=b1.close,
            bars_ago=0,
            meta={"vol_state": vol_state, "price_state": price_state},
        )
    ]


def _sig_vol_gao_di(ctx: AnalysisContext) -> List[SignalItem]:
    """Port of vol_gao_di_V221218: high/low volume bar in shrinking windows."""
    bars = ctx.raw_bars
    for n in (10, 9, 8, 7, 6):
        sel = bars[-n:]
        if len(sel) != n or len(sel) <= 5:
            continue
        max_vol = max(b.volume for b in sel)
        min_vol = min(b.volume for b in sel)
        last, prev = sel[-1], sel[-2]
        if abs(last.volume - max_vol) <= 1e-9:
            label, direction, score = "高量柱", "neutral", 52.0
        elif abs(prev.volume - max_vol) <= 1e-9 and last.volume < prev.volume * 0.5:
            label, direction, score = "高量黄金柱", "bullish", 55.0
        elif abs(last.volume - min_vol) <= 1e-9:
            label, direction, score = "低量柱", "neutral", 46.0
        else:
            continue
        return [
            _mk(
                code="czsc_vol_gao_di",
                name=f"{label}({n}K)",
                category=SignalCategory.VOLUME_PRICE,
                direction=direction,
                score=score,
                confidence="confirmed",
                description=f"最近{n}根K线中出现{label}",
                source="czsc",
                price_anchor=last.close,
                bars_ago=0,
                meta={"window": n, "label": label},
            )
        ]
    return []


def _sig_vol_window(ctx: AnalysisContext) -> List[SignalItem]:
    """Port of vol_window_V230731: volume layer extremes within recent window."""
    bars = ctx.raw_bars
    m, w, n_layers = 30, 5, 10
    if len(bars) < m + 1:
        return []
    sample = [b.volume for b in bars[-m:]]
    window = bars[-w:]
    s_sorted = sorted(sample)
    layers = []
    for b in window:
        rank = sum(1 for v in s_sorted if v <= b.volume) / len(s_sorted)
        layers.append(min(n_layers - 1, int(rank * n_layers)))
    hi_layer, lo_layer = max(layers), min(layers)
    out: List[SignalItem] = []
    if hi_layer >= n_layers - 1:
        out.append(
            _mk(
                code="czsc_vol_window_high",
                name="窗口能量: 高量层",
                category=SignalCategory.VOLUME_PRICE,
                direction="neutral",
                score=50.0,
                confidence="confirmed",
                description=f"近{w}根K线出现30日成交量最高分层(N{hi_layer + 1})",
                source="czsc",
                price_anchor=ctx.close,
                bars_ago=0,
                meta={"hi_layer": hi_layer + 1, "lo_layer": lo_layer + 1},
            )
        )
    if lo_layer <= 1:
        out.append(
            _mk(
                code="czsc_vol_window_low",
                name="窗口能量: 低量层",
                category=SignalCategory.VOLUME_PRICE,
                direction="neutral",
                score=46.0,
                confidence="confirmed",
                description=f"近{w}根K线出现30日成交量最低分层(N{lo_layer + 1})",
                source="czsc",
                price_anchor=ctx.close,
                bars_ago=0,
                meta={"hi_layer": hi_layer + 1, "lo_layer": lo_layer + 1},
            )
        )
    return out


# =====================================================================
# 7. 指标类 (INDICATOR): DIF层 / BOLL强弱 / KDJ极值 / RSI / Demark
# =====================================================================

def _sig_dif_layer(ctx: AnalysisContext) -> List[SignalItem]:
    """tas_dif_layer_V241010 state as an indicator signal."""
    from .position import _dif_layer

    layer, dif = _dif_layer(ctx)
    if layer == "数据不足":
        return []
    direction = {"多头远离": "bullish", "空头远离": "bearish", "零轴附近": "neutral"}[layer]
    score = 56.0 if layer != "零轴附近" else 40.0
    return [
        _mk(
            code="czsc_dif_layer",
            name=f"DIF分层: {layer}",
            category=SignalCategory.INDICATOR,
            direction=direction,
            score=score,
            confidence="confirmed",
            description=f"MACD DIF={dif:.4f}，处于{layer}状态",
            source="czsc",
            price_anchor=ctx.close,
            bars_ago=0,
            meta={"layer": layer, "dif": round(dif, 6)},
        )
    ]


def _sig_boll_power(ctx: AnalysisContext) -> List[SignalItem]:
    """tas_boll_power_V221112: BOLL side + Fibonacci band strength."""
    from .position import _boll_state

    _, power = _boll_state(ctx)
    if not power:
        return []
    side, level = power.split("·")
    direction = "bullish" if side == "多头" else "bearish"
    score = 52.0 if level in ("强势", "超强", "极强") else 36.0
    return [
        _mk(
            code="czsc_boll_power",
            name=f"BOLL强弱: {power}",
            category=SignalCategory.INDICATOR,
            direction=direction,
            score=score,
            confidence="confirmed",
            description=f"收盘位于BOLL中轨{'上方' if side == '多头' else '下方'}，轨道强度「{level}」",
            source="czsc",
            price_anchor=ctx.close,
            bars_ago=0,
            meta={"side": side, "level": level},
        )
    ]


def _sig_kdj_extreme(ctx: AnalysisContext, th: float = 10.0) -> List[SignalItem]:
    """Port of tas_kdj_evc_V221201: consecutive KDJ extreme count in [5, 8)."""
    bars = ctx.raw_bars
    c1, c2 = 5, 8
    if len(bars) < 3 + c2:
        return []
    ks = [b.ind.kdj_k for b in bars[-(3 + c2) :]]
    long_flags = [x < th for x in ks]
    short_flags = [x > 100.0 - th for x in ks]

    def _count_last(flags: List[bool]) -> int:
        cnt = 0
        for f in reversed(flags):
            if f:
                cnt += 1
            else:
                break
        return cnt

    lc = _count_last(long_flags) if long_flags[-1] else 0
    sc = _count_last(short_flags) if short_flags[-1] else 0
    out: List[SignalItem] = []
    if c2 > lc >= c1:
        out.append(
            _mk(
                code="czsc_kdj_extreme_bull",
                name=f"KDJ低位钝化(C{lc})",
                category=SignalCategory.INDICATOR,
                direction="bullish",
                score=56.0,
                confidence="confirmed",
                description=f"KDJ K值连续{lc}根低于{th:.0f}，短线超卖钝化",
                source="czsc",
                price_anchor=min(b.low for b in bars[-lc:]),
                bars_ago=0,
                meta={"count": lc},
            )
        )
    if c2 > sc >= c1:
        out.append(
            _mk(
                code="czsc_kdj_extreme_bear",
                name=f"KDJ高位钝化(C{sc})",
                category=SignalCategory.INDICATOR,
                direction="bearish",
                score=56.0,
                confidence="confirmed",
                description=f"KDJ K值连续{sc}根高于{100 - th:.0f}，短线超买钝化",
                source="czsc",
                price_anchor=max(b.high for b in bars[-sc:]),
                bars_ago=0,
                meta={"count": sc},
            )
        )
    return out


def _sig_rsi_state(ctx: AnalysisContext, th: float = 20.0) -> List[SignalItem]:
    """Port of tas_rsi_base_V230227: RSI(6) overbought/oversold with direction."""
    bars = ctx.raw_bars
    if len(bars) < 2:
        return []
    rsi = bars[-1].ind.rsi_short
    prev = bars[-2].ind.rsi_short
    trend = "向上" if rsi >= prev else "向下"
    if rsi <= th:
        return [
            _mk(
                code="czsc_rsi_oversold",
                name="RSI超卖",
                category=SignalCategory.INDICATOR,
                direction="bullish",
                score=54.0,
                confidence="confirmed",
                description=f"RSI6={rsi:.1f}≤{th:.0f}，处于超卖区且{trend}",
                source="czsc",
                price_anchor=ctx.close,
                bars_ago=0,
                meta={"rsi": round(rsi, 2), "trend": trend},
            )
        ]
    if rsi >= 100.0 - th:
        return [
            _mk(
                code="czsc_rsi_overbought",
                name="RSI超买",
                category=SignalCategory.INDICATOR,
                direction="bearish",
                score=54.0,
                confidence="confirmed",
                description=f"RSI6={rsi:.1f}≥{100 - th:.0f}，处于超买区且{trend}",
                source="czsc",
                price_anchor=ctx.close,
                bars_ago=0,
                meta={"rsi": round(rsi, 2), "trend": trend},
            )
        ]
    return []


def _sig_demark(ctx: AnalysisContext) -> List[SignalItem]:
    """chan.py Demark TD9/TD13 completions in the recent window."""
    out: List[SignalItem] = []
    seen = set()
    for bar in ctx.raw_bars[-15:]:
        for ev in bar.ind.demark_events:
            typ = ev.get("type")
            idx = ev.get("idx")
            direction = ev.get("dir")
            if typ == "setup" and idx == 9:
                key = ("td9", direction, bar.idx)
                if key in seen:
                    continue
                seen.add(key)
                is_bottom = direction == "down"
                out.append(
                    _mk(
                        code=f"chan_demark_td9_{direction}",
                        name=f"TD9{'底' if is_bottom else '顶'}结构",
                        category=SignalCategory.INDICATOR,
                        direction="bullish" if is_bottom else "bearish",
                        score=52.0,
                        confidence="confirmed",
                        description=f"{'下降' if is_bottom else '上升'}TD9结构在{format_dt(bar.dt, ctx.is_daily_or_higher)}完成",
                        source="chan.py",
                        price_anchor=bar.low if is_bottom else bar.high,
                        bars_ago=ctx.bars_ago(bar.idx),
                        meta={"event": ev},
                    )
                )
            elif typ == "countdown" and idx == 13:
                key = ("td13", direction, bar.idx)
                if key in seen:
                    continue
                seen.add(key)
                is_bottom = direction == "down"
                out.append(
                    _mk(
                        code=f"chan_demark_td13_{direction}",
                        name=f"TD13{'底' if is_bottom else '顶'}衰竭",
                        category=SignalCategory.INDICATOR,
                        direction="bullish" if is_bottom else "bearish",
                        score=58.0,
                        confidence="confirmed",
                        description=f"{'下降' if is_bottom else '上升'}TD13计数完成，趋势衰竭信号",
                        source="chan.py",
                        price_anchor=bar.low if is_bottom else bar.high,
                        bars_ago=ctx.bars_ago(bar.idx),
                        meta={"event": ev},
                    )
                )
    return out


# =====================================================================
# 8. 突破类 (BREAKOUT)
# =====================================================================

def _sig_channel_breakout(ctx: AnalysisContext, n: int = 20) -> List[SignalItem]:
    """Port of xl_bar_trend_V240331: n-bar channel breakout."""
    bars = ctx.raw_bars
    if len(bars) < n + 1:
        return []
    prev = bars[-(n + 1) : -1]
    last = bars[-1]
    hh = max(b.high for b in prev)
    ll = min(b.low for b in prev)
    if last.high > hh:
        return [
            _mk(
                code="czsc_channel_breakout_bull",
                name=f"{n}日通道向上突破",
                category=SignalCategory.BREAKOUT,
                direction="bullish",
                score=62.0,
                confidence="confirmed",
                description=f"最新最高价{last.high:.2f}突破前{n}根最高价{hh:.2f}",
                source="czsc",
                price_anchor=hh,
                stop_loss=hh * 0.99,
                bars_ago=0,
                meta={"window": n, "level": round(hh, 4)},
            )
        ]
    if last.low < ll:
        return [
            _mk(
                code="czsc_channel_breakout_bear",
                name=f"{n}日通道向下突破",
                category=SignalCategory.BREAKOUT,
                direction="bearish",
                score=62.0,
                confidence="confirmed",
                description=f"最新最低价{last.low:.2f}跌破前{n}根最低价{ll:.2f}",
                source="czsc",
                price_anchor=ll,
                stop_loss=ll * 1.01,
                bars_ago=0,
                meta={"window": n, "level": round(ll, 4)},
            )
        ]
    return []


def _sig_atr_break(ctx: AnalysisContext, th: float = 30.0, period: int = 5) -> List[SignalItem]:
    """Port of tas_atr_break_V230424: ATR-normalized breakout of the recent range."""
    bars = ctx.raw_bars
    if len(bars) < period + 1:
        return []
    sel = bars[-period:]
    hh = max(b.high for b in sel)
    ll = min(b.low for b in sel)
    atr = ctx.last_bar.ind.atr
    thf = th / 10.0
    close = ctx.close
    if hh - thf * atr > close and close > ll + thf * atr:
        return []
    if close > ll + thf * atr:
        return [
            _mk(
                code="czsc_atr_break_bull",
                name="ATR突破(看多)",
                category=SignalCategory.BREAKOUT,
                direction="bullish",
                score=58.0,
                confidence="confirmed",
                description=f"收盘{close:.2f}向上突破近{period}根区间(ATR阈值{thf:.1f}倍)",
                source="czsc",
                price_anchor=ll,
                stop_loss=ll,
                bars_ago=0,
                meta={"atr": round(atr, 4), "thf": thf},
            )
        ]
    if close < hh - thf * atr:
        return [
            _mk(
                code="czsc_atr_break_bear",
                name="ATR突破(看空)",
                category=SignalCategory.BREAKOUT,
                direction="bearish",
                score=58.0,
                confidence="confirmed",
                description=f"收盘{close:.2f}向下跌破近{period}根区间(ATR阈值{thf:.1f}倍)",
                source="czsc",
                price_anchor=hh,
                stop_loss=hh,
                bars_ago=0,
                meta={"atr": round(atr, 4), "thf": thf},
            )
        ]
    return []


# =====================================================================
# 9. 支撑压力位信号 (PIVOT)
# =====================================================================

def _sig_sr_pressure(ctx: AnalysisContext, w: int = 20, n: int = 5) -> List[SignalItem]:
    """Port of pressure_support_V240530: dense-overlap key bar ± n price layers."""
    raw = ctx.raw_bars
    if len(raw) < w + 10:
        return []
    bars = raw[-w:]
    counts = []
    for i, bi in enumerate(bars):
        cnt = 0
        for j, bj in enumerate(bars):
            if i == j:
                continue
            if max(bi.low, bj.low) < min(bi.high, bj.high):
                cnt += 1
        counts.append(cnt)
    max_cnt = max(counts)
    if max_cnt < 0.5 * w:
        return []
    key_idx = counts.index(max_cnt)
    key_bar = bars[key_idx]
    prices = _unique_prices(raw)
    try:
        high_idx = prices.index(key_bar.high)
        low_idx = prices.index(key_bar.low)
    except ValueError:
        return []
    if high_idx < n or low_idx < n or high_idx + n >= len(prices) or low_idx + n >= len(prices):
        return []
    close = ctx.close
    p_h, p_l = prices[high_idx + n], prices[high_idx - n]
    if p_h > close > p_l:
        return [
            _mk(
                code="czsc_sr_pressure",
                name="密集压力位",
                category=SignalCategory.PIVOT,
                direction="bearish",
                score=58.0,
                confidence="confirmed",
                description=f"关键重叠K线高点{key_bar.high:.2f}上方第{n}档压力区间[{p_l:.2f},{p_h:.2f}]，现价处于其中",
                source="czsc",
                price_anchor=p_h,
                stop_loss=p_h * 1.005,
                bars_ago=0,
                meta={"key_high": key_bar.high, "p_l": p_l, "p_h": p_h},
            )
        ]
    s_h, s_l = prices[low_idx + n], prices[low_idx - n]
    if s_h > close > s_l:
        return [
            _mk(
                code="czsc_sr_support",
                name="密集支撑位",
                category=SignalCategory.PIVOT,
                direction="bullish",
                score=58.0,
                confidence="confirmed",
                description=f"关键重叠K线低点{key_bar.low:.2f}下方第{n}档支撑区间[{s_l:.2f},{s_h:.2f}]，现价处于其中",
                source="czsc",
                price_anchor=s_l,
                stop_loss=s_l * 0.995,
                bars_ago=0,
                meta={"key_low": key_bar.low, "s_l": s_l, "s_h": s_h},
            )
        ]
    return []


def _sig_snr_sr(ctx: AnalysisContext, n: int = 7) -> List[SignalItem]:
    """Port of cxt_overlap_V240612: SNR-smooth pen fractal support/resistance."""
    bis = ctx.sure_bis
    if len(bis) < n + 2 or _ubi_len(ctx) > 7:
        return []
    sel = bis[-n:]
    candidates = [b for b in sel if len(b.raw_bars) >= 9]
    if not candidates:
        return []
    smooth = max(candidates, key=lambda b: b.snr)
    if smooth.snr < 0.7:
        return []
    if smooth.is_down:
        fxg, fxd = ctx.bi_begin_fx(smooth), ctx.bi_end_fx(smooth)
    else:
        fxg, fxd = ctx.bi_end_fx(smooth), ctx.bi_begin_fx(smooth)
    last_bi = bis[-1]
    if fxg is None or fxd is None:
        return []
    out: List[SignalItem] = []
    overlap_g = not (max(fxg.low, last_bi.end_mb.low) >= min(fxg.high, last_bi.end_mb.high))
    overlap_d = not (max(fxd.low, last_bi.end_mb.low) >= min(fxd.high, last_bi.end_mb.high))
    if last_bi.is_down:
        if overlap_g:
            out.append(
                _mk(
                    code="czsc_snr_sr_support",
                    name="顺畅笔顶分型支撑",
                    category=SignalCategory.PIVOT,
                    direction="bullish",
                    score=freshness(60.0, ctx.bars_ago(last_bi.end_raw.idx), ctx.config.recent_bsp_bars),
                    confidence="confirmed",
                    description=f"SNR={smooth.snr:.2f}的顺畅笔#{smooth.idx}顶分型区间与最新向下笔终点分型重叠，构成支撑",
                    source="czsc",
                    price_anchor=fxg.high,
                    stop_loss=fxg.low * 0.995,
                    bars_ago=ctx.bars_ago(last_bi.end_raw.idx),
                    meta={"smooth_bi": smooth.idx, "snr": round(smooth.snr, 4)},
                )
            )
        if overlap_d:
            out.append(
                _mk(
                    code="czsc_snr_sr_support",
                    name="顺畅笔底分型支撑",
                    category=SignalCategory.PIVOT,
                    direction="bullish",
                    score=freshness(60.0, ctx.bars_ago(last_bi.end_raw.idx), ctx.config.recent_bsp_bars),
                    confidence="confirmed",
                    description=f"SNR={smooth.snr:.2f}的顺畅笔#{smooth.idx}底分型区间与最新向下笔终点分型重叠，构成支撑",
                    source="czsc",
                    price_anchor=fxd.low,
                    stop_loss=fxd.low * 0.995,
                    bars_ago=ctx.bars_ago(last_bi.end_raw.idx),
                    meta={"smooth_bi": smooth.idx, "snr": round(smooth.snr, 4)},
                )
            )
    else:
        if overlap_g:
            out.append(
                _mk(
                    code="czsc_snr_sr_resistance",
                    name="顺畅笔顶分型压力",
                    category=SignalCategory.PIVOT,
                    direction="bearish",
                    score=freshness(60.0, ctx.bars_ago(last_bi.end_raw.idx), ctx.config.recent_bsp_bars),
                    confidence="confirmed",
                    description=f"SNR={smooth.snr:.2f}的顺畅笔#{smooth.idx}顶分型区间与最新向上笔终点分型重叠，构成压力",
                    source="czsc",
                    price_anchor=fxg.high,
                    stop_loss=fxg.high * 1.005,
                    bars_ago=ctx.bars_ago(last_bi.end_raw.idx),
                    meta={"smooth_bi": smooth.idx, "snr": round(smooth.snr, 4)},
                )
            )
        if overlap_d:
            out.append(
                _mk(
                    code="czsc_snr_sr_resistance",
                    name="顺畅笔底分型压力",
                    category=SignalCategory.PIVOT,
                    direction="bearish",
                    score=freshness(60.0, ctx.bars_ago(last_bi.end_raw.idx), ctx.config.recent_bsp_bars),
                    confidence="confirmed",
                    description=f"SNR={smooth.snr:.2f}的顺畅笔#{smooth.idx}底分型区间与最新向上笔终点分型重叠，构成压力",
                    source="czsc",
                    price_anchor=fxd.low,
                    stop_loss=fxd.low * 1.005,
                    bars_ago=ctx.bars_ago(last_bi.end_raw.idx),
                    meta={"smooth_bi": smooth.idx, "snr": round(smooth.snr, 4)},
                )
            )
    return out


# =====================================================================
# 10. 结构风险 (STRUCTURE_RISK): 虚拟笔 / 线段未确认 / 背驰结构
# =====================================================================

def _sig_structure_risk(ctx: AnalysisContext) -> List[SignalItem]:
    out: List[SignalItem] = []
    bis = ctx.bis
    if bis and not bis[-1].is_sure:
        out.append(
            _mk(
                code="structure_virtual_bi",
                name="虚拟笔(未确认)",
                category=SignalCategory.STRUCTURE_RISK,
                direction="warning",
                score=60.0,
                confidence="warning",
                description="最后一笔为虚拟笔(未确认)，后续K线可能使其延伸或重绘",
                source="chan.py",
                price_anchor=bis[-1].end_val,
                bars_ago=ctx.bars_ago(bis[-1].end_raw.idx),
                meta={"bi_idx": bis[-1].idx},
            )
        )
    seg = ctx.current_seg
    if seg is not None and not seg.is_sure:
        out.append(
            _mk(
                code="structure_unsure_seg",
                name="线段未确认",
                category=SignalCategory.STRUCTURE_RISK,
                direction="warning",
                score=55.0,
                confidence="warning",
                description=f"当前{'向上' if seg.is_up else '向下'}线段尚未确认(由特征序列分型推断)，存在重绘可能",
                source="chan.py",
                price_anchor=seg.end_val,
                bars_ago=ctx.bars_ago(seg.end_raw.idx),
                meta={"seg_idx": seg.idx},
            )
        )
    return out


# =====================================================================
# 11. 108课原文规则派生信号
# =====================================================================

def _sig_chan_rules(ctx: AnalysisContext) -> List[SignalItem]:
    """108课原文规则：防狼术 / 中枢震荡监视器 / 缺口分类 / 同级别分解 / 背驰演化 / 中阴 / 笔状态。"""
    out: List[SignalItem] = []

    # 第103课 防狼术：MACD 黄白线（DIF/DEA）均在0轴下方为空头主导，必须回避
    ind = ctx.last_bar.ind
    if ind.dif < 0 and ind.dea < 0:
        out.append(
            _mk(
                code="chan_macd_zero_below",
                name="MACD零轴下方(防狼术)",
                category=SignalCategory.INDICATOR,
                direction="bearish",
                score=50.0,
                confidence="confirmed",
                description=f"DIF {ind.dif:.4f} / DEA {ind.dea:.4f} 均在0轴下方，按第103课为空头主导区域",
                source="fused",
                price_anchor=ctx.close,
                bars_ago=0,
                meta={"dif": round(ind.dif, 6), "dea": round(ind.dea, 6)},
            )
        )
    elif ind.dif > 0 and ind.dea > 0:
        out.append(
            _mk(
                code="chan_macd_zero_above",
                name="MACD零轴上方(多头主导)",
                category=SignalCategory.INDICATOR,
                direction="bullish",
                score=50.0,
                confidence="confirmed",
                description=f"DIF {ind.dif:.4f} / DEA {ind.dea:.4f} 均在0轴上方，按第103课为多头主导区域",
                source="fused",
                price_anchor=ctx.close,
                bars_ago=0,
                meta={"dif": round(ind.dif, 6), "dea": round(ind.dea, 6)},
            )
        )

    # 第92课 中枢震荡监视器（仅对当前仍围绕该中枢震荡、未远离的中枢发信号）
    mon = zs_monitor(ctx.active_zs, ctx)
    if mon.get("available") and not mon.get("stale") and mon["bias"] in ("偏强", "偏弱"):
        is_strong = mon["bias"] == "偏强"
        out.append(
            _mk(
                code="chan_zs_monitor_strong" if is_strong else "chan_zs_monitor_weak",
                name=f"中枢震荡{mon['bias']}(Zn{'>' if is_strong else '<'}Z)",
                category=SignalCategory.PIVOT,
                direction="bullish" if is_strong else "bearish",
                score=50.0,
                confidence="confirmed",
                description=mon["text"],
                source="fused",
                price_anchor=ctx.close,
                bars_ago=0,
                meta={"bias": mon["bias"], "last_zn": mon["last_zn"], "z": mon["z"]},
            )
        )

    if mon.get("available") and not mon.get("stale") and mon.get("wedge"):
        is_up_wedge = "上升楔型" in mon["wedge"]
        out.append(
            _mk(
                code="chan_zs_wedge_up" if is_up_wedge else "chan_zs_wedge_down",
                name="中枢震荡上升楔型(诱多)" if is_up_wedge else "中枢震荡下降楔型(诱空)",
                category=SignalCategory.PIVOT,
                direction="bearish" if is_up_wedge else "bullish",
                score=52.0,
                confidence="confirmed",
                description=f"第92课：{mon['wedge']}（Zn={mon['zn_list'][-3:]}）",
                source="fused",
                price_anchor=ctx.close,
                bars_ago=0,
                meta={"wedge": mon["wedge"], "zn_tail": mon["zn_list"][-3:]},
            )
        )

    # 第33课：9段延伸升级为更大级别中枢（已在本级别分析与位置中生效）
    z_act = ctx.active_zs
    if z_act is not None and z_act.is_level_upgraded:
        ub = z_act.upgrade_bounds()
        ub_txt = f"[{ub[0]:.2f},{ub[1]:.2f}]" if ub is not None else "不可取重叠"
        out.append(
            _mk(
                code="chan_zs_level_upgrade",
                name="中枢9段升级为更大级别中枢",
                category=SignalCategory.PIVOT,
                direction="neutral",
                score=54.0,
                confidence="confirmed",
                description=(
                    f"第33课：中枢#{z_act.idx}已延伸{z_act.line_count}段(3+{z_act.extension_count})，"
                    f"超过5段延伸上限，构成更大级别中枢{ub_txt}，位置与走势类型按升级后区间判定"
                ),
                source="fused",
                price_anchor=ctx.close,
                bars_ago=0,
                meta={"zs_idx": z_act.idx, "lines": z_act.line_count, "upgrade_bounds": ub},
            )
        )

    # 第77课 缺口分类
    for g in classify_gaps(ctx)[-3:]:
        bars_ago = ctx.bars_ago(g["bar_idx"])
        if g["gap_type"] == "衰竭性缺口":
            direction = "bearish" if g["kind"] == "up" else "bullish"
            label = "上涨衰竭性缺口" if g["kind"] == "up" else "下跌衰竭性缺口"
            out.append(
                _mk(
                    code="chan_gap_exhaustion",
                    name=label,
                    category=SignalCategory.PATTERN,
                    direction=direction,
                    score=freshness(58.0, bars_ago, ctx.config.recent_bsp_bars),
                    confidence="confirmed",
                    description=(
                        f"第77课：{label}[{g['low']:.2f},{g['high']:.2f}]已回补且未创新"
                        f"{'高' if g['kind'] == 'up' else '低'}，原趋势转折信号"
                    ),
                    source="fused",
                    price_anchor=g["high"] if g["kind"] == "up" else g["low"],
                    bars_ago=bars_ago,
                    meta={"gap_type": g["gap_type"], "kind": g["kind"]},
                )
            )
        elif g["gap_type"] == "突破性缺口" and not g["is_covered"]:
            direction = "bullish" if g["kind"] == "up" else "bearish"
            out.append(
                _mk(
                    code="chan_gap_breakout",
                    name="未回补突破性缺口",
                    category=SignalCategory.BREAKOUT,
                    direction=direction,
                    score=freshness(56.0, bars_ago, ctx.config.recent_bsp_bars),
                    confidence="confirmed",
                    description=(
                        f"第77课：{'向上' if g['kind'] == 'up' else '向下'}突破性缺口"
                        f"[{g['low']:.2f},{g['high']:.2f}]尚未回补，强势延续"
                    ),
                    source="fused",
                    price_anchor=g["low"] if g["kind"] == "up" else g["high"],
                    bars_ago=bars_ago,
                    meta={"gap_type": g["gap_type"], "kind": g["kind"]},
                )
            )

    # 第38-40课 同级别分解
    sld = same_level_decomposition(ctx)
    last_cmp = sld.get("last_comparison") or {}
    if sld.get("available") and last_cmp.get("is_consolidation_divergence"):
        direction = "bullish" if last_cmp["direction"] == "up" else "bearish"
        name = "同级别分解底背驰" if direction == "bullish" else "同级别分解顶背驰"
        out.append(
            _mk(
                code="chan_same_level_divergence",
                name=name,
                category=SignalCategory.DIVERGENCE,
                direction=direction,
                score=62.0,
                confidence="confirmed",
                description=(
                    f"第38-40课：A{last_cmp['ai']}与A{last_cmp['ai2']}盘整背驰"
                    f"(力度比{last_cmp['rate']:.2f})，{sld['current_rule']}"
                ),
                source="fused",
                price_anchor=ctx.close,
                bars_ago=0,
                meta={"ai": last_cmp["ai"], "ai2": last_cmp["ai2"], "rate": last_cmp["rate"]},
            )
        )

    # 第29课 背驰后演化（第24/53课当下性：过久的历史背驰不再作为当前信号；其余按新鲜度衰减）
    evo = classify_divergence_evolution(ctx)
    if evo.get("available") and not evo.get("stale") and evo.get("stage") in ("最弱演化", "转折确认", "转折演化"):
        bars_ago = evo.get("bars_since_bsp")
        if evo["stage"] == "最弱演化":
            direction = "warning"
        else:
            direction = "bullish" if evo["bsp_direction"] == "buy" else "bearish"
        out.append(
            _mk(
                code="chan_divergence_evolution",
                name=f"背驰后演化: {evo['evolution']}",
                category=SignalCategory.DIVERGENCE,
                direction=direction,
                score=freshness(54.0 if evo["stage"] == "最弱演化" else 60.0, bars_ago, ctx.config.recent_bsp_bars),
                confidence="confirmed",
                description=f"第29课：{evo['detail']}",
                source="fused",
                price_anchor=evo.get("anchor"),
                bars_ago=bars_ago,
                meta={"stage": evo["stage"], "evolution": evo["evolution"]},
            )
        )

    # 第89/90/99课 中阴阶段
    zy = classify_zhongyin(ctx)
    if zy.get("active"):
        bars_ago = zy.get("bars_since_bsp")
        if zy.get("health") == "不健康":
            out.append(
                _mk(
                    code="chan_zhongyin_unhealthy",
                    name="中阴阶段不健康",
                    category=SignalCategory.STRUCTURE_RISK,
                    direction="warning",
                    score=freshness(60.0, bars_ago, ctx.config.recent_bsp_bars),
                    confidence="confirmed",
                    description=zy["detail"],
                    source="fused",
                    price_anchor=ctx.close,
                    bars_ago=bars_ago,
                    meta={"stage": zy["stage"], "health": zy["health"]},
                )
            )
        else:
            desc = zy["detail"] + (f"；{zy['boll_hint']}" if zy.get("boll_hint") else "")
            out.append(
                _mk(
                    code="chan_zhongyin_active",
                    name="中阴阶段",
                    category=SignalCategory.PIVOT,
                    direction="neutral",
                    score=freshness(48.0, bars_ago, ctx.config.recent_bsp_bars),
                    confidence="confirmed",
                    description=desc,
                    source="fused",
                    price_anchor=ctx.close,
                    bars_ago=bars_ago,
                    meta={"stage": zy["stage"], "health": zy.get("health", "")},
                )
            )

    # 第91课 笔状态：分型构造中
    bs = compute_bi_state(ctx)
    if bs.get("available") and bs.get("phase") == 0:
        direction = "bearish" if bs["dir_num"] == 1 else "bullish"
        out.append(
            _mk(
                code="chan_bi_fx_forming",
                name=f"笔状态{bs['state']}: {bs['state_zh']}",
                category=SignalCategory.BI_END,
                direction=direction,
                score=50.0,
                confidence="tentative",
                description=(
                    f"第91课笔定理：当前{bs['state_zh']}（最近分型{bs['last_fx']}），"
                    f"下一步只可能转向{'/'.join(bs['next_states'])}"
                ),
                source="fused",
                price_anchor=ctx.close,
                bars_ago=0,
                meta={"state": bs["state"], "phase": bs["phase"]},
            )
        )
    return out


# =====================================================================
# 汇总入口
# =====================================================================

def collect_signals(ctx: AnalysisContext) -> List[SignalItem]:
    """Run every fused signal extractor and return signals sorted by score desc."""
    items: List[SignalItem] = []
    items.extend(collect_bsp_signals(ctx))
    items.extend(_sig_bi_divergence(ctx))
    items.extend(_sig_zdy_macd_bc(ctx))
    items.extend(_sig_tas_macd_bc(ctx))
    items.extend(_sig_bi_end_104(ctx))
    items.extend(_sig_bi_end_224(ctx))
    items.extend(_sig_bi_end_312(ctx))
    items.extend(_sig_bi_end_815(ctx))
    items.extend(_sig_ubi_end(ctx))
    items.extend(_sig_second_bs_320(ctx))
    items.extend(_sig_third_bs_318(ctx))
    items.extend(_sig_trend_follow_526(ctx))
    items.extend(_sig_trend_follow_527(ctx))
    items.extend(_sig_patterns(ctx))
    items.extend(_sig_decisions(ctx))
    items.extend(_sig_vol_ti_suo(ctx))
    items.extend(_sig_vol_gao_di(ctx))
    items.extend(_sig_vol_window(ctx))
    items.extend(_sig_dif_layer(ctx))
    items.extend(_sig_boll_power(ctx))
    items.extend(_sig_kdj_extreme(ctx))
    items.extend(_sig_rsi_state(ctx))
    items.extend(_sig_demark(ctx))
    items.extend(_sig_channel_breakout(ctx))
    items.extend(_sig_atr_break(ctx))
    items.extend(_sig_sr_pressure(ctx))
    items.extend(_sig_snr_sr(ctx))
    items.extend(_sig_structure_risk(ctx))
    items.extend(_sig_chan_rules(ctx))
    items.sort(key=lambda s: (s.score, -(s.bars_ago or 0)), reverse=True)
    return items
