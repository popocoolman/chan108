from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from ..core.indicators import percentile_rank
from ..core.models import PositionReport, SRZone
from ..core.time_utils import format_dt
from .chan_rules import classify_gaps, zs_monitor
from .context import AnalysisContext

_ZONE_ZH = {
    "above_gg": "中枢上方(GG之上，离开段)",
    "above_zg": "中枢上沿上方(ZG~GG)",
    "upper_half": "中枢上半区(ZZ~ZG)",
    "lower_half": "中枢下半区(ZD~ZZ)",
    "below_zd": "中枢下沿下方(DD~ZD)",
    "below_dd": "中枢下方(DD之下)",
    "no_pivot": "暂无有效中枢",
}


def classify_pivot_zone(close: float, z) -> str:
    """Classify price position relative to a pivot (czsc ZD/ZG/ZZ/DD/GG).

    第33课：中枢9段升级后按更大级别中枢区间(effective_zd/effective_zg)定位。
    """
    if z is None:
        return "no_pivot"
    zd = z.effective_zd
    zg = z.effective_zg
    zz = z.effective_zz
    if close > z.gg:
        return "above_gg"
    if close > zg:
        return "above_zg"
    if close >= zz:
        return "upper_half"
    if close >= zd:
        return "lower_half"
    if close >= z.dd:
        return "below_zd"
    return "below_dd"


def _zs_dict(z) -> Dict[str, Any]:
    bounds = z.upgrade_bounds()
    return {
        "idx": z.idx,
        "zd": round(z.zd, 4),
        "zg": round(z.zg, 4),
        "zz": round(z.zz, 4),
        "effective_zd": round(z.effective_zd, 4),
        "effective_zg": round(z.effective_zg, 4),
        "effective_zz": round(z.effective_zz, 4),
        "dd": round(z.dd, 4),
        "gg": round(z.gg, 4),
        "height_pct": round(z.height_pct * 100.0, 2),
        "amplitude_pct": round(z.amplitude_pct * 100.0, 2),
        "line_count": z.line_count,
        "extension_count": z.extension_count,
        "is_expanded": z.is_expanded,
        "is_level_upgraded": z.is_level_upgraded,
        "upgrade_bounds": None if bounds is None else [round(bounds[0], 4), round(bounds[1], 4)],
        "is_sure": z.is_sure,
        "is_seg_zs": z.is_seg_zs,
        "is_symmetry": z.is_symmetry,
        "space_ratio": None if z.space_ratio is None else round(z.space_ratio, 4),
        "sdt": format_dt(z.sdt),
        "edt": format_dt(z.edt),
    }


def _zone_dict(z: SRZone) -> Dict[str, Any]:
    return {
        "kind": z.kind,
        "price": round(z.price, 4),
        "low": round(z.low, 4),
        "high": round(z.high, 4),
        "distance_pct": round(z.distance_pct, 2),
        "strength": round(z.strength, 1),
        "sources": list(z.sources),
        "description": z.description,
    }


def _gap_dict(g) -> Dict[str, Any]:
    return {
        "kind": g.kind,
        "low": round(g.low, 4),
        "high": round(g.high, 4),
        "delta_pct": round(g.delta_pct * 100.0, 2),
        "dt": format_dt(g.dt),
        "bar_idx": g.bar_idx,
    }


def _dif_layer(ctx: AnalysisContext, w: int = 100, t: float = 30.0) -> Tuple[str, float]:
    """Port of czsc tas_dif_layer_V241010 (DIF three-layer classification)."""
    difs = [b.ind.dif for b in ctx.raw_bars[-w:]]
    last = difs[-1] if difs else 0.0
    if len(ctx.raw_bars) < w + 50 or not difs:
        return "数据不足", last
    r = max(abs(x) for x in difs) / 100.0
    if last < 0 and abs(last) > r * t:
        return "空头远离", last
    if last > 0 and abs(last) > r * t:
        return "多头远离", last
    return "零轴附近", last


def _boll_state(ctx: AnalysisContext) -> Tuple[Optional[float], str]:
    ind = ctx.last_bar.ind
    width = ind.boll_up - ind.boll_low
    pos_pct = ((ctx.close - ind.boll_low) / width * 100.0) if width > 1e-12 else None
    std = (ind.boll_up - ind.boll_mid) / 2.0
    if std <= 1e-12:
        return pos_pct, ""
    side = "多头" if ctx.close >= ind.boll_mid else "空头"
    if ctx.close >= ind.boll_mid + 2.764 * std or ctx.close <= ind.boll_mid - 2.764 * std:
        power = "极强"
    elif ctx.close >= ind.boll_mid + 2.0 * std or ctx.close <= ind.boll_mid - 2.0 * std:
        power = "超强"
    elif ctx.close >= ind.boll_mid + 1.382 * std or ctx.close <= ind.boll_mid - 1.382 * std:
        power = "强势"
    else:
        power = "弱势"
    return pos_pct, f"{side}·{power}"


def _amv_position(ctx: AnalysisContext) -> str:
    amv30, amv120 = ctx.amv
    close = ctx.close
    if amv30 is None and amv120 is None:
        return "数据不足"
    parts = []
    if amv30 is not None:
        parts.append(f"30日AMV {amv30:.2f}(现价在其{'上方' if close > amv30 else '下方'})")
    if amv120 is not None:
        parts.append(f"120日AMV {amv120:.2f}(现价在其{'上方' if close > amv120 else '下方'})")
    if amv30 is not None and amv120 is not None:
        if close > amv30 > amv120:
            parts.append("短中期成本多头排列")
        elif close < amv30 < amv120:
            parts.append("短中期成本空头排列")
        elif amv30 >= amv120:
            parts.append("成本中枢上移")
        else:
            parts.append("成本中枢下移")
    return "，".join(parts)


def _nearest_gaps(ctx: AnalysisContext) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    close = ctx.close
    up_above = [g for g in ctx.gaps if g.kind == "up" and not g.is_covered and g.low > close]
    down_below = [g for g in ctx.gaps if g.kind == "down" and not g.is_covered and g.high < close]
    up = min(up_above, key=lambda g: g.low) if up_above else None
    down = max(down_below, key=lambda g: g.high) if down_below else None
    return (None if up is None else _gap_dict(up)), (None if down is None else _gap_dict(down))


def build_position_report(ctx: AnalysisContext) -> PositionReport:
    """【维度1：位置】Price position within pivot / segment / stroke and cost structure."""
    close = ctx.close
    z = ctx.active_zs
    zone = classify_pivot_zone(close, z)

    report = PositionReport(
        current_price=close,
        as_of=ctx.as_of,
        freq=ctx.freq.label,
        pivot_zone=zone,
        pivot_zone_zh=_ZONE_ZH[zone],
        pivot_level_upgraded=bool(z is not None and z.is_level_upgraded and z.upgrade_bounds() is not None),
        active_zs=None if z is None else _zs_dict(z),
    )

    if z is not None:
        ezd, ezg, ezz = z.effective_zd, z.effective_zg, z.effective_zz
        report.distance_to_zd_pct = (close - ezd) / ezd * 100.0 if ezd else None
        report.distance_to_zz_pct = (close - ezz) / ezz * 100.0 if ezz else None
        report.distance_to_zg_pct = (close - ezg) / ezg * 100.0 if ezg else None

    # ---- segment position & trendlines ----
    seg = ctx.current_seg
    if seg is not None:
        span = abs(seg.end_val - seg.begin_val)
        if seg.is_up:
            retr = (seg.end_val - close) / span if span > 1e-12 else 0.0
            retr = min(1.0, max(0.0, retr))
            report.seg_position = f"向上线段中，自线段高点回撤{retr * 100.0:.1f}%"
        else:
            retr = (close - seg.end_val) / span if span > 1e-12 else 0.0
            retr = min(1.0, max(0.0, retr))
            report.seg_position = f"向下线段中，自线段低点反弹{retr * 100.0:.1f}%"
        if not seg.is_sure:
            report.seg_position += "（线段未确认）"
        report.seg_retracement_pct = retr * 100.0
        if seg.support_tl is not None:
            v = seg.support_tl.value_at(ctx.last_idx)
            report.support_tl_price = v if v > 0 else None
        if seg.resistance_tl is not None:
            v = seg.resistance_tl.value_at(ctx.last_idx)
            report.resistance_tl_price = v if v > 0 else None
    else:
        report.seg_position = "暂无有效线段"

    # ---- bi / ubi ----
    sure_bis = ctx.sure_bis
    if sure_bis:
        report.bi_direction = sure_bis[-1].direction.zh
    ubi = ctx.ubi
    if ubi is not None:
        report.ubi_direction = ubi.direction.zh
        report.ubi_merged_len = ubi.merged_len
        report.ubi_raw_len = ubi.raw_len
        if sure_bis:
            report.bi_status = (
                f"已确认{len(sure_bis)}笔，当前{ubi.direction.zh}笔未完成"
                f"({ubi.merged_len}根合并K/{ubi.raw_len}根原始K)"
            )
        else:
            report.bi_status = f"尚未形成确认笔，当前{ubi.direction.zh}笔延伸中({ubi.merged_len}根合并K)"
    else:
        report.bi_status = "无笔结构"

    # ---- range percentiles ----
    for window, attr in ((60, "price_percentile_60"), (120, "price_percentile_120"), (len(ctx.closes), "price_percentile_all")):
        vals = ctx.closes[-window:]
        pr = percentile_rank(vals, close)
        if pr is not None:
            setattr(report, attr, pr * 100.0)

    # ---- EMA20 bias & percentile ----
    ema20 = ctx.last_bar.ind.emas.get(20)
    if ema20 and ema20 > 0:
        bias = (close / ema20 - 1.0) * 100.0
        report.ema20_bias_pct = bias
        hist = [
            (b.close / b.ind.emas[20] - 1.0) * 100.0
            for b in ctx.raw_bars
            if 20 in b.ind.emas and b.ind.emas[20] > 0
        ]
        pr = percentile_rank(hist, bias)
        if pr is not None:
            report.ema20_bias_percentile = pr * 100.0

    # ---- DIF layer & BOLL ----
    report.dif_layer, report.dif_value = _dif_layer(ctx)
    report.boll_position_pct, report.boll_power = _boll_state(ctx)

    # ---- chip & cost ----
    chip = ctx.chip
    if chip.get("available"):
        if chip.get("profit_ratio") is not None:
            report.chip_profit_ratio = chip["profit_ratio"] * 100.0
        report.chip_poc_price = chip.get("poc_price")
        report.chip_concentration_70 = chip.get("concentration_70")
    report.amv_position = _amv_position(ctx)

    # ---- support / resistance ----
    supports, resistances = ctx.sr_zones
    report.support_zones = supports[:5]
    report.resistance_zones = resistances[:5]
    report.nearest_support = _zone_dict(supports[0]) if supports else None
    report.nearest_resistance = _zone_dict(resistances[0]) if resistances else None
    if supports and resistances:
        down_room = close - supports[0].price
        up_room = resistances[0].price - close
        report.rr_to_sr = up_room / down_room if down_room > 1e-9 else None

    # ---- gaps ----
    report.nearest_up_gap_above, report.nearest_down_gap_below = _nearest_gaps(ctx)

    # ---- 第92课 中枢震荡监视器 & 第77课 缺口分类 ----
    report.pivot_monitor = zs_monitor(z, ctx)
    report.gap_classification = classify_gaps(ctx)[-5:]

    # ---- summary ----
    parts = [f"现价{close:.2f}，位于{report.pivot_zone_zh}"]
    if report.pivot_level_upgraded and z is not None:
        parts.append(
            f"中枢#{z.idx}已9段升级为更大级别中枢[{z.effective_zd:.2f},{z.effective_zg:.2f}]（第33课）"
        )
    if report.distance_to_zd_pct is not None and report.distance_to_zg_pct is not None:
        parts.append(f"距ZD {report.distance_to_zd_pct:+.1f}% / 距ZG {report.distance_to_zg_pct:+.1f}%")
    if report.pivot_monitor.get("available"):
        pm = report.pivot_monitor
        if pm.get("stale"):
            parts.append(f"最近有效中枢已远离（结束于{pm.get('bars_since_end')}根K线前）")
        else:
            parts.append(f"中枢震荡{pm['bias']}（最新Zn {pm['last_zn']:.2f} vs Z {pm['z']:.2f}）")
    if seg is not None:
        parts.append(report.seg_position)
    if report.ubi_direction:
        parts.append(f"当前未完成{report.ubi_direction}笔({report.ubi_merged_len}根合并K)")
    if report.ema20_bias_pct is not None:
        parts.append(f"EMA20乖离{report.ema20_bias_pct:+.2f}%")
    if report.dif_layer and report.dif_layer != "数据不足":
        parts.append(f"DIF处于{report.dif_layer}")
    if report.chip_profit_ratio is not None:
        parts.append(f"筹码获利盘{report.chip_profit_ratio:.1f}%")
    if report.nearest_support and report.nearest_resistance:
        parts.append(
            f"最近支撑{report.nearest_support['price']:.2f}({report.nearest_support['distance_pct']:+.1f}%)，"
            f"最近压力{report.nearest_resistance['price']:.2f}({report.nearest_resistance['distance_pct']:+.1f}%)"
        )
    special_gaps = [g for g in report.gap_classification if g["gap_type"] in ("突破性缺口", "衰竭性缺口")]
    if special_gaps:
        g = special_gaps[-1]
        parts.append(f"最近{g['gap_type']}（{g['dt']}，[{g['low']:.2f},{g['high']:.2f}]）")
    report.summary = "；".join(parts) + "。"
    return report
