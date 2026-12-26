from __future__ import annotations

from typing import Any, Dict, List, Sequence, Tuple

from ..core.enums import TrendRegime
from ..core.indicators import (
    causal_volatility_state,
    ma_cohesion_state,
    polyfit_curvature,
)
from ..core.models import Bi, TypeReport
from ..core.time_utils import format_dt
from .chan_rules import (
    classify_divergence_evolution,
    classify_zhongyin,
    compute_bi_state,
    multi_interpretation,
    same_level_decomposition,
    zs_relation,
)
from .context import AnalysisContext


# ---- czsc structural pattern ports (pure functions over a Bi sequence) ----

def _zs_from_bis(bis: Sequence[Bi]) -> Dict[str, Any]:
    """czsc ZS::new over a Bi slice (first three bis define ZG/ZD)."""
    first3 = bis[:3]
    zg = min(b.high for b in first3)
    zd = max(b.low for b in first3)
    gg = max(b.high for b in bis)
    dd = min(b.low for b in bis)
    valid = zg >= zd and all(
        (b.high <= zg and b.high >= zd) or (b.low <= zg and b.low >= zd) or (b.high >= zg and b.low <= zd)
        for b in bis
    )
    return {"zg": zg, "zd": zd, "gg": gg, "dd": dd, "valid": valid}


def is_symmetry_zs(bis: Sequence[Bi], threshold: float = 0.3) -> bool:
    """czsc is_symmetry_zs: odd bi count, valid overlap, power CV <= threshold."""
    n = len(bis)
    if n < 3 or n % 2 == 0:
        return False
    zs = _zs_from_bis(bis)
    max_low = max(b.low for b in bis)
    min_high = min(b.high for b in bis)
    if zs["zd"] > zs["zg"] or max_low > min_high:
        return False
    powers = [b.power_price for b in bis]
    mean = sum(powers) / n
    if mean <= 1e-12:
        return False
    var = sum((p - mean) ** 2 for p in powers) / n
    return (var ** 0.5) / abs(mean) <= threshold


def three_bi_pattern(bis: Sequence[Bi]) -> str:
    """cxt_three_bi_V230618 on the last 3 confirmed bis."""
    if len(bis) < 3:
        return "数据不足"
    bi1, bi2, bi3 = bis[-3], bis[-2], bis[-1]
    if bi3.is_down:
        if bi3.low > bi1.high:
            return "向下不重合"
        if bi2.low < bi3.low < bi1.high < bi2.high:
            return "向下奔走型"
        if bi1.high > bi3.high and bi1.low < bi3.low:
            return "向下收敛"
        if bi1.high < bi3.high and bi1.low > bi3.low:
            return "向下扩张"
        if bi3.low < bi1.low and bi3.high < bi1.high:
            return "向下盘背" if bi3.power_price < bi1.power_price else "向下无背"
        return "其他"
    if bi3.high < bi1.low:
        return "向上不重合"
    if bi2.low < bi1.low < bi3.high < bi2.high:
        return "向上奔走型"
    if bi1.high > bi3.high and bi1.low < bi3.low:
        return "向上收敛"
    if bi1.high < bi3.high and bi1.low > bi3.low:
        return "向上扩张"
    if bi3.low > bi1.low and bi3.high > bi1.high:
        return "向上盘背" if bi3.power_price < bi1.power_price else "向上无背"
    return "其他"


def five_bi_pattern(bis: Sequence[Bi]) -> str:
    """cxt_five_bi_V230619 on the last 5 confirmed bis."""
    if len(bis) < 5:
        return "数据不足"
    bi1, bi2, bi3, bi4, bi5 = bis[-5], bis[-4], bis[-3], bis[-2], bis[-1]
    max_high = max(b.high for b in (bi1, bi2, bi3, bi4, bi5))
    min_low = min(b.low for b in (bi1, bi2, bi3, bi4, bi5))
    if bi1.is_down:
        if (
            min(bi2.high, bi4.high) > max(bi2.low, bi4.low)
            and max_high == bi1.high
            and bi5.power_price < bi1.power_price
            and ((min_low == bi3.low and bi5.low < bi1.low) or min_low == bi5.low)
        ):
            return "aAb式底背驰"
        if (
            max_high == bi1.high
            and min_low == bi5.low
            and bi4.high < bi2.low
            and bi5.power_price < max(bi3.power_price, bi1.power_price)
        ):
            return "类趋势底背驰"
        if (
            min_low == bi1.low
            and bi5.high > min(bi1.high, bi2.high)
            and min(bi1.high, bi2.high) > bi5.low
            and bi5.low > bi1.low
        ) or (
            min_low == bi3.low
            and bi5.high > bi3.high
            and bi3.high > bi5.low
            and bi5.low > bi3.low
        ):
            return "上颈线突破"
        if (
            max_high == bi5.high
            and bi5.high > bi5.low
            and bi5.low > max(bi1.high, bi3.high)
            and min(bi1.high, bi3.high) > max(bi1.low, bi3.low)
            and max(bi1.low, bi3.low) > min_low
        ):
            return "类三买"
        return "其他"
    if (
        min(bi2.high, bi4.high) > max(bi2.low, bi4.low)
        and min_low == bi1.low
        and bi5.power_price < bi1.power_price
        and ((max_high == bi3.high and bi5.high > bi1.high) or max_high == bi5.high)
    ):
        return "aAb式顶背驰"
    if (
        min_low == bi1.low
        and max_high == bi5.high
        and bi5.power_price < max(bi1.power_price, bi3.power_price)
        and bi4.low > bi2.high
    ):
        return "类趋势顶背驰"
    if (
        max_high == bi1.high
        and bi5.low < max(bi1.low, bi2.low)
        and max(bi1.low, bi2.low) < bi5.high
        and bi5.high < max_high
    ) or (
        max_high == bi3.high
        and bi5.low < bi3.low
        and bi3.low < bi5.high
        and bi5.high < max_high
    ):
        return "下颈线突破"
    if (
        min_low == bi5.low
        and bi5.low < bi5.high
        and bi5.high < min(bi1.low, bi3.low)
        and min(bi1.low, bi3.low) < max(bi1.low, bi3.low)
        and max(bi1.low, bi3.low) < min(bi1.high, bi3.high)
        and min(bi1.high, bi3.high) < max_high
    ):
        return "类三卖"
    return "其他"


def seven_bi_pattern(bis: Sequence[Bi]) -> str:
    """cxt_seven_bi_V230620 on the last 7 confirmed bis."""
    if len(bis) < 7:
        return "数据不足"
    b = bis[-7:]
    bi1, bi2, bi3, bi4, bi5, bi6, bi7 = b
    max_high = max(x.high for x in b)
    min_low = min(x.low for x in b)
    if bi7.is_down:
        if bi1.high == max_high and bi7.low == min_low:
            if (
                min(bi2.high, bi4.high) > max(bi2.low, bi4.low)
                and max(bi2.low, bi4.low) > bi6.high
                and bi7.power_price < bi5.power_price
            ):
                return "aAbcd式底背驰"
            if (
                bi2.low > min(bi4.high, bi6.high)
                and max(bi4.low, bi6.low) < min(bi4.high, bi6.high)
                and bi7.power_price < bi1.high - bi3.low
            ):
                return "abcAd式底背驰"
            if (
                min(bi2.high, bi4.high, bi6.high) > max(bi2.low, bi4.low, bi6.low)
                and bi7.power_price < bi1.power_price
            ):
                return "aAb式底背驰"
            if (
                bi2.low > bi4.high
                and bi4.low > bi6.high
                and bi7.power_price < max(bi5.power_price, bi3.power_price, bi1.power_price)
            ):
                return "类趋势底背驰"
            return "其他"
        if (
            bi4.low == min_low
            and min(bi1.high, bi3.high) > max(bi1.low, bi3.low)
            and min(bi5.high, bi7.high) > max(bi5.low, bi7.low)
            and max(bi4.high, bi6.high) > min(bi3.high, bi4.high)
            and max(bi1.low, bi3.low) < max(bi5.high, bi7.high)
        ):
            return "向上中枢完成"
        if (
            min(bi1.low, bi3.low) == min_low
            and max(bi5.high, bi7.high) == max_high
            and min(bi5.low, bi7.low) > max(bi1.high, bi3.high)
            and min(bi1.high, bi3.high) > max(bi1.low, bi3.low)
        ):
            return "类三买"
        return "其他"
    if bi1.low == min_low and bi7.high == max_high:
        if (
            bi6.low > min(bi2.high, bi4.high)
            and min(bi2.high, bi4.high) > max(bi2.low, bi4.low)
            and bi7.power_price < bi5.power_price
        ):
            return "aAbcd式顶背驰"
        if (
            min(bi4.high, bi6.high) > max(bi4.low, bi6.low)
            and max(bi4.low, bi6.low) > bi2.high
            and bi7.power_price < bi3.high - bi1.low
        ):
            return "abcAd式顶背驰"
        if (
            min(bi2.high, bi4.high, bi6.high) > max(bi2.low, bi4.low, bi6.low)
            and bi7.power_price < bi1.power_price
        ):
            return "aAb式顶背驰"
        if (
            bi2.high < bi4.low
            and bi4.high < bi6.low
            and bi7.power_price < max(bi5.power_price, bi3.power_price, bi1.power_price)
        ):
            return "类趋势顶背驰"
        return "其他"
    if (
        bi4.high == max_high
        and min(bi1.high, bi3.high) > max(bi1.low, bi3.low)
        and min(bi5.high, bi7.high) > max(bi5.low, bi7.low)
        and min(bi4.low, bi6.low) < max(bi3.low, bi4.low)
        and min(bi1.high, bi3.high) > min(bi5.low, bi7.low)
    ):
        return "向下中枢完成"
    if (
        min(bi5.low, bi7.low) == min_low
        and max(bi1.high, bi3.high) == max_high
        and max(bi7.high, bi5.high) < min(bi1.low, bi3.low)
        and min(bi1.high, bi3.high) > max(bi1.low, bi3.low)
    ):
        return "类三卖"
    return "其他"


def range_oscillation(bis: Sequence[Bi], th: float = 2.0) -> str:
    """cxt_range_oscillation_V230620: consecutive bis whose centers stay within th%."""
    if len(bis) < 12:
        return "数据不足"
    sel = bis[-12:]
    centers: List[float] = []
    count = 1
    for bi in reversed(sel):
        centers.append((bi.high + bi.low) * 0.5)
        if len(centers) > 1:
            lo = min(centers)
            amp = (max(centers) - lo) / lo * 100.0 if lo > 0 else 100.0
            if amp < th:
                count += 1
            else:
                break
    if count != 1:
        return f"{count}笔震荡({'向上' if sel[-1].is_up else '向下'})"
    return "其他"


def zdy_zs_pattern(bis: Sequence[Bi]) -> str:
    """zdy_zs_V230423: N-bis structure with a valid middle pivot."""
    if len(bis) < 7:
        return "其他"
    for n in (9, 7, 5):
        sel = bis[-n:]
        if len(sel) != n:
            continue
        bi1 = sel[0]
        zs = _zs_from_bis(sel[1 : n - 1])
        if not (zs["valid"] and zs["zg"] - zs["zd"] > (bi1.high - bi1.low) / 3.0):
            continue
        min_low = min(b.low for b in sel)
        max_high = max(b.high for b in sel)
        if bi1.is_up and bi1.low == min_low and sel[-1].high == max_high:
            return f"上涨({n}笔)"
        if bi1.is_down and bi1.high == max_high and sel[-1].low == min_low:
            return f"下跌({n}笔)"
    return "其他"


def zdy_zs_space(bis: Sequence[Bi]) -> str:
    """zdy_zs_space_V230421: pivot entry/exit space symmetry over N bis."""
    if len(bis) < 7:
        return "其他"
    for n in (9, 7, 5):
        sel = bis[-n:]
        if len(sel) != n:
            continue
        zs = _zs_from_bis(sel[1 : n - 1])
        if not zs["valid"]:
            continue
        bi1, bi2 = sel[0], sel[-1]
        min_low = min(b.low for b in sel)
        max_high = max(b.high for b in sel)
        if bi1.is_up and bi1.low == min_low and bi2.high == max_high and bi2.high - zs["zg"] >= zs["zd"] - bi1.low:
            return f"上涨({n}笔)"
        if bi1.is_down and bi1.high == max_high and bi2.low == min_low and zs["zd"] - bi2.low >= bi1.high - zs["zg"]:
            return f"下跌({n}笔)"
    return "其他"


# ---- context-based classifiers ----

def bi_trend_channel(bis: Sequence[Bi], n: int = 4, th: float = 2.0) -> str:
    """cxt_bi_trend_V230824: N-bis median-price drift channel."""
    if len(bis) < n + 2:
        return "数据不足"
    sel = bis[-n:]
    means = [(b.low + b.high) * 0.5 for b in sel]
    avg = sum(means) / n
    if avg <= 0:
        return "数据不足"
    ratio = means[0] / avg * 100.0
    if ratio > 100.0 + th:
        return "向下"
    if ratio < 100.0 - th:
        return "向上"
    return "横盘"


def overlap_balance(bis: Sequence[Bi], close: float) -> str:
    """cxt_overlap_V240526: how many of the last 9 bis' end fractals contain close."""
    if len(bis) < 11:
        return "数据不足"
    sel = bis[-9:]
    top_cnt = sum(1 for b in sel if b.is_up and b.end_mb.low <= close <= b.end_mb.high)
    bot_cnt = sum(1 for b in sel if b.is_down and b.end_mb.low <= close <= b.end_mb.high)
    return f"顶重合{top_cnt}次/底重合{bot_cnt}次"


def low_trend_state(ctx: AnalysisContext, n: int = 13, th: float = 300.0) -> str:
    """tas_low_trend_V230627: persistent 阴跌/小阳 pattern with violent-bar filter."""
    bars = ctx.raw_bars
    if len(bars) < n + 8:
        return "无"
    sel = bars[-(n + 5) :]
    if len(sel) < n + 5:
        return "无"
    solid = [abs(b.close / b.open - 1.0) * 10000.0 for b in sel[5:] if b.open > 0]
    violent = sum(1 for x in solid if x > th)
    if violent > max(0.2 * n, 3.0):
        return "无"
    min_count = 0
    max_count = 0
    for i in range(5, len(sel)):
        w5 = sel[:i]
        min_close = min(b.close for b in w5)
        max_close = max(b.close for b in w5)
        if sel[i].low <= min_close:
            min_count += 1
        if sel[i].high >= max_close:
            max_count += 1
    if min_count >= 0.8 * n:
        return "阴跌趋势"
    if max_count >= 0.8 * n:
        return "小阳趋势"
    return "无"


def boll_cc_state(ctx: AnalysisContext, sp: float = 400.0) -> str:
    """tas_boll_cc_V230312: BOLL rail + bias(bp) state."""
    ind = ctx.last_bar.ind
    mid = ind.boll_mid
    if mid <= 1e-12:
        return "数据不足"
    bias_bp = (ctx.close / mid - 1.0) * 10000.0
    if ctx.close < ind.boll_up and bias_bp < -sp:
        return "看空(轨道下方偏离)"
    if ctx.close > ind.boll_low and bias_bp > sp:
        return "看多(轨道上方偏离)"
    return "轨道内运行"


def ma_alignment(ctx: AnalysisContext, seq: Sequence[int] = (5, 10, 20)) -> str:
    """tas_ma_system_V230513: MA alignment state."""
    if len(ctx.raw_bars) < max(seq) + 10:
        return "数据不足"
    mas = ctx.last_bar.ind.mas
    vals = [mas.get(p) for p in seq]
    if any(v is None for v in vals):
        return "数据不足"
    if all(vals[i] > vals[i + 1] for i in range(len(vals) - 1)):
        return "多头排列"
    if all(vals[i] < vals[i + 1] for i in range(len(vals) - 1)):
        return "空头排列"
    return "均线缠绕"


def tnr_regime(tnr: float) -> str:
    if tnr >= 0.6:
        return "强趋势"
    if tnr >= 0.35:
        return "趋势"
    return "震荡"


def classify_regime(ctx: AnalysisContext) -> Tuple[TrendRegime, int]:
    """Fused trend/consolidation classification from segments + pivots.

    Returns (regime, pivot_count_in_current_segment).
    """
    bis = ctx.sure_bis
    seg = ctx.current_seg
    if len(bis) < 3 or seg is None:
        return TrendRegime.INSUFFICIENT, 0
    zs_in_seg = ctx.zs_in_seg(seg.idx)
    n_in_seg = len(zs_in_seg)

    if n_in_seg >= 2:
        # 第33课：最后一个中枢延伸超5段(共9段)已升级为更大级别中枢，
        # 本级别不再与其前一个本级别中枢直接构成趋势，按更大级别中枢盘整处理。
        if zs_in_seg[-1].is_level_upgraded:
            return TrendRegime.PIVOT_CONSOLIDATION, n_in_seg
        z1, z2 = zs_in_seg[-2], zs_in_seg[-1]
        # 第18/20课：趋势中的中枢之间必须绝对不存在重叠（包括任何瞬间波动）。
        # 第20课中枢中心定理二：后DD>前GG=上涨及其延续；后GG<前DD=下跌及其延续；
        # 其余（区间或波动重叠）=形成高级别中枢（扩张/延伸），不是趋势。
        if z2.dd > z1.gg:
            return TrendRegime.TREND_UP, n_in_seg
        if z2.gg < z1.dd:
            return TrendRegime.TREND_DOWN, n_in_seg
        return TrendRegime.PIVOT_CONSOLIDATION, n_in_seg

    if n_in_seg == 1:
        if zs_in_seg[-1].is_level_upgraded:
            return TrendRegime.PIVOT_CONSOLIDATION, n_in_seg
        if zs_in_seg[-1].is_symmetry:
            return TrendRegime.SYMMETRY_CONSOLIDATION, n_in_seg
        return (TrendRegime.SINGLE_UP if seg.is_up else TrendRegime.SINGLE_DOWN), n_in_seg

    # 当前线段内无中枢：按第18/20课先检查全级别最后两个有效中枢是否构成同向不重叠趋势。
    # 第18课：某完成走势类型至少包含两个以上依次同向中枢即为趋势；不能因当前线段内暂无新中枢
    # 就把已经存在的两个同向中枢趋势降级为“单边(未成趋势)”。
    valid = ctx.valid_zs
    if valid and valid[-1].is_level_upgraded and valid[-1].effective_zd <= ctx.close <= valid[-1].effective_zg:
        # 第33课：9段升级后的更大级别中枢区间内震荡
        return TrendRegime.PIVOT_CONSOLIDATION, n_in_seg
    if len(valid) >= 2:
        z1, z2 = valid[-2], valid[-1]
        # 第20课定理二：后DD>前GG=上涨延续；后GG<前DD=下跌延续；其余为重叠/转折。
        # 若现价已跌破最后中枢DD（或升破GG），原趋势结构已破坏，只能按转折/反向单边处理。
        if z2.dd > z1.gg:
            if ctx.close < z2.dd:
                return (TrendRegime.SINGLE_DOWN if seg.is_down else TrendRegime.TRANSITION), n_in_seg
            return (TrendRegime.TREND_UP if seg.is_up else TrendRegime.TRANSITION), n_in_seg
        if z2.gg < z1.dd:
            if ctx.close > z2.gg:
                return (TrendRegime.SINGLE_UP if seg.is_up else TrendRegime.TRANSITION), n_in_seg
            return (TrendRegime.TREND_DOWN if seg.is_down else TrendRegime.TRANSITION), n_in_seg
    if len(seg.line_list) >= 3:
        return (TrendRegime.SINGLE_UP if seg.is_up else TrendRegime.SINGLE_DOWN), n_in_seg
    if len(valid) == 1:
        return (TrendRegime.SINGLE_UP if seg.is_up else TrendRegime.SINGLE_DOWN), n_in_seg
    return TrendRegime.TRANSITION, n_in_seg


def _zs_brief(z: Any) -> Dict[str, Any]:
    bounds = z.upgrade_bounds()
    return {
        "idx": z.idx,
        "zd": round(z.zd, 4),
        "zg": round(z.zg, 4),
        "effective_zd": round(z.effective_zd, 4),
        "effective_zg": round(z.effective_zg, 4),
        "dd": round(z.dd, 4),
        "gg": round(z.gg, 4),
        "line_count": z.line_count,
        "extension_count": z.extension_count,
        "is_expanded": z.is_expanded,
        "is_level_upgraded": z.is_level_upgraded,
        "upgrade_bounds": None if bounds is None else [round(bounds[0], 4), round(bounds[1], 4)],
    }


def _zs_relation_summary(ctx: AnalysisContext) -> str:
    seg = ctx.current_seg
    zs_seq = ctx.zs_in_seg(seg.idx) if seg is not None else []
    if len(zs_seq) < 2:
        zs_seq = ctx.valid_zs
    if len(zs_seq) < 2:
        return ""
    rel = zs_relation(zs_seq[-2], zs_seq[-1])
    return f"{rel['kind']}（{rel['zh']}；中枢#{zs_seq[-2].idx}→#{zs_seq[-1].idx}）"


def _zs_upgrade_summary(ctx: AnalysisContext) -> str:
    zs_seq = list(ctx.valid_zs)
    if not zs_seq:
        return ""
    last = zs_seq[-1]
    parts: List[str] = []
    if last.is_expanded:
        parts.append(f"中枢#{last.idx}由{len(last.sub_zs_list)}个同级别中枢扩张合并（第20课级别扩张）")
    if last.is_level_upgraded:
        b = last.upgrade_bounds()
        b_txt = f"，升级后区间[{b[0]:.2f},{b[1]:.2f}]" if b is not None else ""
        parts.append(
            f"中枢#{last.idx}已延伸{last.line_count}段（形成3段+延伸{last.extension_count}段，"
            f"超过第33课5段延伸上限），构成更大级别中枢{b_txt}"
        )
    elif last.extension_count >= 3:
        parts.append(
            f"中枢#{last.idx}已延伸{last.extension_count}段（共{last.line_count}段），"
            f"接近第33课9段升级阈值（还差{max(0, 9 - last.line_count)}段）"
        )
    return "；".join(parts)


def _last_bi_quality(ctx: AnalysisContext) -> Dict[str, Any]:
    bis = ctx.sure_bis
    if not bis:
        return {}
    bi = bis[-1]
    fx = ctx.bi_end_fx(bi)
    return {
        "idx": bi.idx,
        "direction": bi.direction.value,
        "sdt": format_dt(bi.sdt, ctx.is_daily_or_higher),
        "edt": format_dt(bi.edt, ctx.is_daily_or_higher),
        "high": round(bi.high, 4),
        "low": round(bi.low, 4),
        "power_price": round(bi.power_price, 4),
        "amp_pct": round(bi.amp_pct * 100.0, 2),
        "change_pct": round(bi.change_pct * 100.0, 2),
        "raw_len": bi.raw_len,
        "merged_len": bi.merged_len,
        "snr": round(bi.snr, 4),
        "rsq": round(bi.rsq, 4),
        "slope": round(bi.slope, 4),
        "slope_pct": round(bi.slope_pct * 100.0, 3),
        "angle_deg": round(bi.angle_deg, 2),
        "acceleration": round(bi.acceleration, 6),
        "macd_peak": round(bi.macd_peak(), 4),
        "macd_area": round(bi.macd_area(), 4),
        "power_volume": round(bi.power_volume, 2),
        "volume_avg": round(bi.volume_avg, 2),
        "fake_bi_count": len(bi.fake_bis),
        "end_fx_power": fx.power.value if fx is not None else "",
        "end_fx_overlap": bool(fx.has_overlap) if fx is not None else False,
    }


def _last_fx_summary(ctx: AnalysisContext, n: int = 3) -> str:
    fxs = ctx.alt_fxs[-n:]
    if not fxs:
        return "暂无分型"
    parts: List[str] = []
    for fx in fxs:
        txt = f"{fx.power.value}{fx.mark.zh}({format_dt(fx.dt, ctx.is_daily_or_higher)}, {fx.price:.2f})"
        if fx is fxs[-1] and fx.power_reason:
            txt += f"[{fx.power_reason}]"
        parts.append(txt)
    return " → ".join(parts)


def build_type_report(ctx: AnalysisContext) -> TypeReport:
    """【维度2：类型】Trend / consolidation / pattern classification."""
    regime, pivot_in_seg = classify_regime(ctx)
    bis = ctx.sure_bis
    seg = ctx.current_seg
    segseg = ctx.segsegs[-1] if ctx.segsegs else None
    last_bi = bis[-1] if bis else None

    symmetry_hit = False
    for i in (7, 5, 3):
        if len(bis) >= i and is_symmetry_zs(bis[-i:], 0.3):
            symmetry_hit = True
            break

    multi_patterns: List[str] = []
    p7 = seven_bi_pattern(bis)
    if p7 not in ("其他", "数据不足"):
        multi_patterns.append(f"七笔形态: {p7}")
    osc = range_oscillation(bis)
    if osc not in ("其他", "数据不足"):
        multi_patterns.append(f"区间震荡: {osc}")
    zdy = zdy_zs_pattern(bis)
    if zdy != "其他":
        multi_patterns.append(f"中枢形态: {zdy}")
    zdy_sp = zdy_zs_space(bis)
    if zdy_sp != "其他":
        multi_patterns.append(f"中枢空间: {zdy_sp}")
    if symmetry_hit:
        multi_patterns.append("对称中枢: 是")

    tnr = ctx.last_bar.ind.tnr
    vol_state, vol_pct = causal_volatility_state(ctx.closes)
    curvature, _, _ = polyfit_curvature(ctx.closes, 20)
    bi_state = compute_bi_state(ctx)
    zs_rel = _zs_relation_summary(ctx)
    zs_up = _zs_upgrade_summary(ctx)
    sld = same_level_decomposition(ctx)
    div_evo = classify_divergence_evolution(ctx)
    zy = classify_zhongyin(ctx)
    multi = multi_interpretation(ctx)

    report = TypeReport(
        regime=regime,
        regime_zh=regime.zh,
        pivot_count_in_seg=pivot_in_seg,
        total_valid_zs_count=len(ctx.valid_zs),
        is_symmetry_zs=symmetry_hit,
        current_seg_dir=seg.direction.value if seg is not None else "",
        current_seg_is_sure=bool(seg.is_sure) if seg is not None else False,
        current_segseg_dir=segseg.direction.value if segseg is not None else "",
        current_bi_dir=last_bi.direction.value if last_bi is not None else "",
        current_bi_is_sure=bool(last_bi.is_sure) if last_bi is not None else False,
        last_fx_summary=_last_fx_summary(ctx),
        bi_trend_channel=bi_trend_channel(bis),
        overlap_balance_type=overlap_balance(bis, ctx.close),
        three_bi_pattern=three_bi_pattern(bis),
        five_bi_pattern=five_bi_pattern(bis),
        multi_bi_patterns=multi_patterns,
        ma_alignment=ma_alignment(ctx),
        ma_cohesion=ma_cohesion_state(ctx.raw_bars, (5, 13, 21, 34, 55)),
        boll_state=boll_cc_state(ctx),
        curvature_state=curvature,
        tnr_value=tnr,
        tnr_regime=tnr_regime(tnr),
        last_bi_quality=_last_bi_quality(ctx),
        volatility_state=vol_state,
        volatility_percentile=None if vol_pct is None else vol_pct * 100.0,
        low_trend_state=low_trend_state(ctx),
        bi_state=bi_state,
        zs_relation=zs_rel,
        zs_level_upgrade=zs_up,
        same_level_decomposition=sld,
        divergence_evolution=div_evo,
        zhongyin_state=zy,
        multi_interpretation=multi,
        associativity=multi.get("associativity", {}),
    )

    # ---- summary ----
    parts = [
        f"结构类型：{report.regime_zh}",
        f"当前线段{'向上' if report.current_seg_dir == 'up' else '向下' if report.current_seg_dir == 'down' else '缺失'}"
        f"({'确认' if report.current_seg_is_sure else '未确认'})",
        f"线段内中枢{pivot_in_seg}个/全级别有效中枢{report.total_valid_zs_count}个",
        f"笔形态：{report.three_bi_pattern}",
        f"均线：{report.ma_alignment}",
        f"BOLL：{report.boll_state}",
    ]
    if multi_patterns:
        parts.append("多笔结构：" + "；".join(multi_patterns))
    if bi_state.get("available"):
        parts.append(f"笔状态{bi_state['state']}（{bi_state['state_zh']}）")
    if zs_rel:
        parts.append(f"中枢关系：{zs_rel}")
    if zs_up:
        parts.append(zs_up)
    if sld.get("available"):
        parts.append(f"同级别分解（{sld.get('mode', '当前级别')}）：{sld['current_rule']}")
    if multi.get("available"):
        parts.append(f"走势多义性：{multi['summary']}")
    if div_evo.get("available"):
        parts.append(f"背驰后演化：{div_evo['stage']}（{div_evo['evolution']}）")
    if zy.get("active"):
        zy_txt = zy["stage"] + (f"/{zy['health']}" if zy.get("health") else "")
        parts.append(f"中阴阶段：{zy_txt}")
    if seg is not None and not seg.extremum_at_endpoint:
        parts.append(
            f"线段极值不在端点（实际[{seg.raw_low:.2f},{seg.raw_high:.2f}]），"
            f"按第78课标准化为端点区间[{seg.low:.2f},{seg.high:.2f}]"
        )
    report.summary = "；".join(parts) + "。"
    return report
