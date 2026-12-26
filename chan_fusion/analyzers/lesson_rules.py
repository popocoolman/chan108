from __future__ import annotations

"""108 课原文补充规则（第 46/93/106/107/108 课）。

本模块集中实现此前未落地的原文口径，全部为纯 K 线、因果、无未来函数：

- 第 46 课：每日走势分类（8 根 30 分钟 K 线 → 一个中枢 / 两个中枢 / 没有中枢）。
- 第 93 课：(1,0) / (-1,0) 之后的两种情形与同向两段力度比较（见顶/见底信号）。
- 第 106 课：均线系统轮动分类（9 类）与缠中说禅板块强弱指标来源。
- 第 107 课：上升/下降趋势形成的最精确定义（第一中枢后第三类买卖点 + 非背驰类向上/向下）。
- 第 108 课：底部/顶部构造（第一类买点 → 所引发中枢的第一个第三类买卖点；分型区间辅助）。

这些函数只依赖 K 线、笔、线段、中枢、买卖点等既有结构，返回值均为普通 dict，
方便报告层、Web 层与扫描层按需展示；不改变既有函数签名与行为。
"""

from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from ..core.enums import BspType, Direction, Freq, FxType
from .context import AnalysisContext


def _f(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if v != v:  # NaN
        return None
    return v


def _date_of(bar: Any) -> str:
    dt = getattr(bar, "dt", None)
    if isinstance(dt, datetime):
        return dt.strftime("%Y-%m-%d")
    return str(dt)[:10] if dt is not None else ""


def _bar_dict(bar: Any) -> Dict[str, Any]:
    return {
        "dt": getattr(bar, "dt", None),
        "date": _date_of(bar),
        "open": float(getattr(bar, "open", 0.0) or 0.0),
        "high": float(getattr(bar, "high", 0.0) or 0.0),
        "low": float(getattr(bar, "low", 0.0) or 0.0),
        "close": float(getattr(bar, "close", 0.0) or 0.0),
    }


# =====================================================================
# 第 106 课：均线系统与轮动分类
# =====================================================================

MA_ROTATION_PERIODS: Tuple[int, ...] = (5, 13, 21, 34, 55, 89, 144, 233)


def _sma(values: Sequence[float], period: int) -> List[Optional[float]]:
    """简单移动平均；不足 period 根处返回 None（与通达信 MA 口径一致）。"""
    n = len(values)
    out: List[Optional[float]] = [None] * n
    if period <= 0 or n == 0:
        return out
    s = 0.0
    for i, v in enumerate(values):
        s += float(v)
        if i >= period:
            s -= float(values[i - period])
        if i >= period - 1:
            out[i] = s / period
    return out


def _ma_class_label(cls: int, periods: Sequence[int]) -> str:
    if cls <= 1:
        return "第1类·全部均线之下（最弱）"
    if cls >= len(periods) + 1:
        return f"第{len(periods) + 1}类·全部均线曾攻克（最强）"
    return f"第{cls}类·已攻克{periods[0]}~{periods[cls - 2]}日线，受制于{periods[cls - 1]}日线"


def classify_ma_rotation_arrays(
    highs: Sequence[float],
    closes: Sequence[float],
    lows: Optional[Sequence[float]] = None,
    ma_periods: Sequence[int] = MA_ROTATION_PERIODS,
    lookback: int = 60,
    dates: Optional[Sequence[Any]] = None,
) -> Dict[str, Any]:
    """第106课：按“本次反弹目前为止未曾攻克的最小周期均线”把走势分成 9 类。

    口径（第106课原文）：
    - 均线系统 5/13/21/34/55/89/144/233，8 条均线对应 9 类；
    - “本次反弹”起点取最近 ``lookback`` 根 K 线内的最低点（最低价，若提供 low）；
    - “攻克”= 自反弹起点以来任一根 K 线收盘站上该均线（close > MA）；
      另以“触及”（high >= MA）作辅助参考，对应原文“碰/触及均线”的表述；
    - 最小周期均线未攻克即定类：从 5 日线起连续攻克 N 条 → 第 N+1 类；
      一条未攻克 → 第1类；全部攻克 → 第9类。
    - 第9类不要求当前仍在所有均线之上（第106课：“最厉害的不一定完全在所有均线之上”），
      因为攻克是反弹过程中“曾站上”的累计事实。

    返回字段：available / class / class_zh / periods / ma_values / conquered / touched /
    above_now / anchor / anchor_date / stats / note。
    """
    periods = [int(p) for p in ma_periods]
    hs = [float(x) for x in highs]
    cs = [float(x) for x in closes]
    ls = [float(x) for x in lows] if lows is not None else cs
    n = len(cs)
    base = {
        "available": False,
        "class": 0,
        "class_zh": "数据不足",
        "periods": periods,
        "ma_values": {},
        "conquered": {},
        "touched": {},
        "above_now": {},
        "anchor": None,
        "anchor_date": "",
        "stats": {},
        "note": "第106课：均线系统5/13/21/34/55/89/144/233，按本次反弹未曾攻克的最小周期均线分为9类。",
    }
    if n < 20:
        base["note"] = f"K线仅{n}根，不足以计算均线轮动分类（至少20根）"
        return base

    ma_series: Dict[int, List[Optional[float]]] = {p: _sma(cs, p) for p in periods}

    # 反弹起点：最近 lookback 根内最低价（出现多次取最后一次，即最近的低点）
    start = max(0, n - max(2, int(lookback)))
    anchor_idx = start
    anchor_low = ls[start]
    for i in range(start, n):
        if ls[i] <= anchor_low:
            anchor_low = ls[i]
            anchor_idx = i
    # 若最低点就是最后一根，则当前尚未反弹，所有均线均未攻克 → 第1类
    conquered: Dict[str, bool] = {}
    touched: Dict[str, bool] = {}
    above_now: Dict[str, bool] = {}
    ma_values: Dict[str, Optional[float]] = {}
    for p in periods:
        series = ma_series[p]
        last_ma = series[-1]
        ma_values[str(p)] = None if last_ma is None else round(float(last_ma), 4)
        above_now[str(p)] = bool(last_ma is not None and cs[-1] > last_ma + 1e-12)
        hit_close = False
        hit_touch = False
        for i in range(anchor_idx, n):
            mv = series[i]
            if mv is None:
                continue
            if cs[i] > mv + 1e-12:
                hit_close = True
            if hs[i] >= mv - 1e-12:
                hit_touch = True
        conquered[str(p)] = hit_close
        touched[str(p)] = hit_touch

    cls = 1
    for p in periods:
        if conquered[str(p)]:
            cls += 1
        else:
            break
    cls = min(cls, len(periods) + 1)

    anchor_date = ""
    if dates is not None and 0 <= anchor_idx < len(dates):
        d = dates[anchor_idx]
        anchor_date = d.strftime("%Y-%m-%d") if isinstance(d, datetime) else str(d)[:10]
    elif dates is None:
        anchor_date = ""

    missing_period = None
    for p in periods:
        if not conquered[str(p)]:
            missing_period = p
            break
    stats = {
        "bars": n,
        "conquered_count": sum(1 for p in periods if conquered[str(p)]),
        "touched_count": sum(1 for p in periods if touched[str(p)]),
        "missing_period": missing_period,
        "anchor_low": round(float(anchor_low), 4),
        "anchor_bars_ago": n - 1 - anchor_idx,
        "lookback": int(lookback),
        "insufficient_long_ma": any(ma_values[str(p)] is None for p in periods),
    }
    note = (
        "第106课：本次反弹（近{lb}根最低点）以来，收盘曾站上的最小周期均线决定类别；"
        "8条均线→9类；第9类=全部曾攻克（不要求当前仍在所有均线上）。"
    ).format(lb=int(lookback))
    if stats["insufficient_long_ma"]:
        note += "部分长周期均线因历史不足未计算，类别上限受限。"
    return {
        "available": True,
        "class": cls,
        "class_zh": _ma_class_label(cls, periods),
        "periods": periods,
        "ma_values": ma_values,
        "conquered": conquered,
        "touched": touched,
        "above_now": above_now,
        "anchor": anchor_date or None,
        "anchor_date": anchor_date,
        "stats": stats,
        "note": note,
    }


def classify_ma_rotation(
    ctx: AnalysisContext,
    ma_periods: Sequence[int] = MA_ROTATION_PERIODS,
    lookback: int = 60,
) -> Dict[str, Any]:
    """第106课：对 AnalysisContext 做均线轮动分类（使用原始 K 线）。"""
    bars = ctx.raw_bars
    if not bars:
        return classify_ma_rotation_arrays([], [], None, ma_periods, lookback)
    highs = [b.high for b in bars]
    lows = [b.low for b in bars]
    closes = [b.close for b in bars]
    dates = [b.dt for b in bars]
    out = classify_ma_rotation_arrays(highs, closes, lows, ma_periods, lookback, dates)
    if out.get("available"):
        # 补充类别的通俗说明，便于报告直接引用
        cls = out["class"]
        out["short_zh"] = "全均线下" if cls == 1 else (
            "全均线曾攻克" if cls == len(ma_periods) + 1 else f"站上{ma_periods[cls - 2]}日线"
        )
    return out


# =====================================================================
# 第 46 课：每日走势分类（8 根 30 分钟 K 线）
# =====================================================================


def _triplet_ranges(bars: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """相邻 3 根 30 分钟 K 线的重叠区间；无重叠（hi <= lo）不算中枢。"""
    out: List[Dict[str, Any]] = []
    n = len(bars)
    for i in range(n - 2):
        lo = max(bars[i]["low"], bars[i + 1]["low"], bars[i + 2]["low"])
        hi = min(bars[i]["high"], bars[i + 1]["high"], bars[i + 2]["high"])
        if hi > lo + 1e-9:
            out.append({"lo": lo, "hi": hi, "start": i, "end": i + 2, "bars": [i, i + 1, i + 2]})
    return out


def _merge_pivot_clusters(triplets: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """把相邻重叠的三连音区间合并为日线中枢候选；返回按时间排序的簇。"""
    clusters: List[Dict[str, Any]] = []
    for tr in triplets:
        if not clusters:
            clusters.append(
                {
                    "lo": tr["lo"],
                    "hi": tr["hi"],
                    "triplets": [tr],
                    "bars": sorted(set(tr["bars"])),
                }
            )
            continue
        cur = clusters[-1]
        # 与当前簇区间有重叠（严格大于下沿、严格小于上沿）则并入同一中枢
        if tr["lo"] < cur["hi"] - 1e-9 and cur["lo"] < tr["hi"] - 1e-9:
            cur["lo"] = min(cur["lo"], tr["lo"])
            cur["hi"] = max(cur["hi"], tr["hi"])
            cur["triplets"].append(tr)
            cur["bars"] = sorted(set(cur["bars"]) | set(tr["bars"]))
        else:
            clusters.append(
                {
                    "lo": tr["lo"],
                    "hi": tr["hi"],
                    "triplets": [tr],
                    "bars": sorted(set(tr["bars"])),
                }
            )
    return clusters


def _single_side_gap(p1: Dict[str, Any], p2: Dict[str, Any]) -> Tuple[Optional[str], Optional[Tuple[float, float]]]:
    """两中枢不重叠时返回方向与单边区间（上例：p1 在下方 p2 在上方）。"""
    if p1["hi"] < p2["lo"] - 1e-9:
        return "up", (p1["hi"], p2["lo"])
    if p2["hi"] < p1["lo"] - 1e-9:
        return "down", (p2["hi"], p1["lo"])
    return None, None


def _bar_in_gap(bar: Dict[str, Any], gap: Tuple[float, float]) -> bool:
    """该 30 分钟 K 线是否有部分区间落在单边区间内。"""
    return bar["high"] > gap[0] + 1e-9 and bar["low"] < gap[1] - 1e-9


def _close_pos(close: float, low: float, high: float) -> float:
    if high - low <= 1e-12:
        return 0.5
    return max(0.0, min(1.0, (close - low) / (high - low)))


def _classify_one_pivot(
    bars: Sequence[Dict[str, Any]], pivot: Dict[str, Any]
) -> Dict[str, Any]:
    n = len(bars)
    d_high = max(b["high"] for b in bars)
    d_low = min(b["low"] for b in bars)
    close = bars[-1]["close"]
    high_idx = max(range(n), key=lambda i: bars[i]["high"])
    low_idx = min(range(n), key=lambda i: bars[i]["low"])
    first_high = max(b["high"] for b in bars[: min(3, n)])
    first_low = min(b["low"] for b in bars[: min(3, n)])
    high_in_first3 = first_high >= d_high - 1e-9
    low_in_first3 = first_low <= d_low + 1e-9
    pos = _close_pos(close, d_low, d_high)
    p_lo, p_hi = pivot["lo"], pivot["hi"]

    if high_in_first3:
        base = "弱平衡市"
        if pos <= 0.12:
            sub = "最弱（低点收）"
        elif close < p_lo - 1e-9:
            sub = "次弱（收在中枢之下）"
        elif close <= p_hi + 1e-9:
            sub = "一般（收在中枢）"
        else:
            sub = "最强（收在高点附近）"
    elif low_in_first3:
        base = "强平衡市"
        if pos >= 0.88:
            sub = "最强（高点收）"
        elif close > p_hi + 1e-9:
            sub = "次强（收在中枢之上）"
        elif close >= p_lo - 1e-9:
            sub = "一般（收在中枢）"
        else:
            sub = "最弱（收在低点附近）"
    else:
        base = "转折平衡市"
        if close > p_hi + 1e-9:
            sub = "偏强（收在中枢之上）"
        elif close >= p_lo - 1e-9:
            sub = "中性（收在中枢）"
        else:
            sub = "偏弱（收在中枢之下）"

    pivot_from_first3 = any(tr["start"] == 0 for tr in pivot["triplets"])
    note = (
        "第46课：只有1个中枢=典型平衡市；"
        + ("前三根30分钟出现当天高点→弱平衡市；" if high_in_first3 else "")
        + ("前三根30分钟出现当天低点→强平衡市；" if low_in_first3 and not high_in_first3 else "")
        + ("前三根未出现当天高低点→转折平衡市；" if not high_in_first3 and not low_in_first3 else "")
        + ("中枢位置不一定是前三根30分钟的重叠（原文允许）。" if not pivot_from_first3 else "")
    )
    return {
        "type": "one_pivot",
        "type_zh": "一个中枢",
        "balance": base,
        "subtype": sub,
        "label": f"{base}·{sub}",
        "strength_note": "平衡市；强弱按收盘相对中枢与当天高低点的位置划分。",
        "pivots": [
            {"lo": round(p_lo, 4), "hi": round(p_hi, 4), "bars": [b + 1 for b in pivot["bars"]]}
        ],
        "first3_high": bool(high_in_first3),
        "first3_low": bool(low_in_first3),
        "day_high_idx": high_idx + 1,
        "day_low_idx": low_idx + 1,
        "close_pos": round(pos, 4),
        "close_vs_pivot": "上方" if close > p_hi + 1e-9 else ("下方" if close < p_lo - 1e-9 else "中枢内"),
        "note": note,
    }


def _classify_two_pivots(
    bars: Sequence[Dict[str, Any]],
    p1: Dict[str, Any],
    p2: Dict[str, Any],
    direction: str,
    gap: Tuple[float, float],
    side_bars: Sequence[int],
) -> Dict[str, Any]:
    n = len(bars)
    close = bars[-1]["close"]
    gap_lo, gap_hi = gap
    bar8_crosses = False
    if n >= 8:
        bar8 = bars[7]
        bar8_crosses = _bar_in_gap(bar8, gap)
    if direction == "up":
        if close > p2["hi"] + 1e-9:
            sub = "最强（收在第二中枢上方）"
        elif close >= p2["lo"] - 1e-9:
            sub = "偏强（收在第二中枢内）"
        elif close >= gap_lo - 1e-9:
            sub = "中性（收在单边区间）"
        elif close >= p1["lo"] - 1e-9:
            sub = "偏弱（收在第一中枢内）"
        else:
            sub = "最弱（收在第一中枢下方）"
        if bar8_crosses and close < p1["lo"] - 1e-9:
            sub = "最弱（第8根穿越单边区间，收在第一中枢下方）"
        base = "两个中枢·向上"
        note = (
            "第46课：两中枢不重叠，单边区间在第4/5根30分钟K线；"
            "向上时最强=收在第二中枢上方，最弱=第8根穿越单边区间且收在第一中枢下方。"
        )
    else:
        if close < p2["lo"] - 1e-9:
            sub = "最强（收在第二中枢下方）"
        elif close <= p2["hi"] + 1e-9:
            sub = "偏强（收在第二中枢内）"
        elif close <= gap_hi + 1e-9:
            sub = "中性（收在单边区间）"
        elif close <= p1["hi"] + 1e-9:
            sub = "偏弱（收在第一中枢内）"
        else:
            sub = "最弱（收在第一中枢上方）"
        if bar8_crosses and close > p1["hi"] + 1e-9:
            sub = "最弱（第8根穿越单边区间，收在第一中枢上方）"
        base = "两个中枢·向下"
        note = (
            "第46课：两中枢不重叠，单边区间在第4/5根30分钟K线；"
            "向下时最强=收在第二中枢下方，最弱=第8根穿越单边区间且收在第一中枢上方。"
        )
    return {
        "type": "two_pivot",
        "type_zh": "两个中枢",
        "direction": direction,
        "balance": base,
        "subtype": sub,
        "label": f"{base}·{sub}",
        "strength_note": "出现单边走势，变盘时间在中午收盘前后30分钟；单边区间是其后走势的关键位置。",
        "pivots": [
            {"lo": round(p1["lo"], 4), "hi": round(p1["hi"], 4), "bars": [b + 1 for b in p1["bars"]]},
            {"lo": round(p2["lo"], 4), "hi": round(p2["hi"], 4), "bars": [b + 1 for b in p2["bars"]]},
        ],
        "single_side": {
            "low": round(gap_lo, 4),
            "high": round(gap_hi, 4),
            "bar_indices": [b + 1 for b in side_bars],
            "bar8_crosses": bool(bar8_crosses),
        },
        "close_pos": round(_close_pos(close, min(b["low"] for b in bars), max(b["high"] for b in bars)), 4),
        "note": note,
    }


def _classify_day_bars(day_bars: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """对单日 30 分钟 K 线做第46课分类（内部函数，入参为按时间排序的 bar dict）。"""
    n = len(day_bars)
    dt = day_bars[0]["dt"] if day_bars else None
    date_txt = _date_of(day_bars[0]) if day_bars else ""
    base: Dict[str, Any] = {
        "available": False,
        "date": date_txt,
        "bar_count": n,
        "complete": n >= 8,
        "type": "",
        "type_zh": "",
        "label": "数据不足",
        "pivots": [],
        "note": "第46课：一天4小时=8根30分钟K线；3根相邻30分钟重叠为一个日中枢。",
    }
    if n < 3:
        base["note"] = f"当日仅{n}根30分钟K线，不足以判定日中枢（至少3根）"
        return base

    d_high = max(b["high"] for b in day_bars)
    d_low = min(b["low"] for b in day_bars)
    close = day_bars[-1]["close"]
    open_ = day_bars[0]["open"]
    base.update(
        {
            "available": True,
            "day_high": round(d_high, 4),
            "day_low": round(d_low, 4),
            "open": round(open_, 4),
            "close": round(close, 4),
            "change_pct": round((close / open_ - 1.0) * 100.0, 3) if open_ > 1e-9 else 0.0,
        }
    )

    triplets = _triplet_ranges(day_bars)
    if not triplets:
        direction = "up" if close >= open_ else "down"
        flat_board = (d_high - d_low) <= 1e-9
        if flat_board:
            label = "没有中枢·一字板（全天无波动）"
            subtype = "一字板"
            strength_note = (
                "全天8根30分钟K线同价、无任何重叠，形式归入“没有中枢”；"
                "一字板无实际换手与中枢意义，不能按“最强单边”理解，需结合封单/消息面。"
            )
        else:
            label = "没有中枢·最强单边上涨" if direction == "up" else "没有中枢·最强单边下跌"
            subtype = "最强单边"
            strength_note = "8根30分钟K线中没有任何相邻3根重叠，属最强单边走势；在日线中枢内出现时需警惕骗线。"
        base.update(
            {
                "type": "no_pivot",
                "type_zh": "没有中枢",
                "direction": direction,
                "balance": "单边走势",
                "subtype": subtype,
                "label": label,
                "strength_note": strength_note,
                "note": (
                    "第46课：没有中枢=最强单边走势，出现该走势的日K线具有重要意义；"
                    "在第三类买卖点后出现，大级别强势趋势的可能性极大；在大级别日线中枢中出现则更可能是骗线。"
                ),
                "pivot_count": 0,
            }
        )
        if n < 8:
            base["note"] += f"（当前仅{n}根30分钟K线，日线未完成，结论为盘中 tentative）"
        return base

    clusters = _merge_pivot_clusters(triplets)
    pivot_info = lambda c: {"lo": c["lo"], "hi": c["hi"], "triplets": c["triplets"], "bars": c["bars"]}

    # 两中枢：不重叠，且第4/5根30分钟K线含单边区间
    two_candidates: List[Dict[str, Any]] = []
    side_positions = [i for i in (3, 4) if i < n]
    for i in range(len(clusters)):
        for j in range(i + 1, len(clusters)):
            p1, p2 = clusters[i], clusters[j]
            direction, gap = _single_side_gap(p1, p2)
            if direction is None or gap is None:
                continue
            side = [k for k in side_positions if _bar_in_gap(day_bars[k], gap)]
            if not side:
                continue
            # 单边K线不应从属任何一个中枢（不在两中枢的三连音集合中）
            side = [k for k in side if k not in p1["bars"] and k not in p2["bars"]] or side
            two_candidates.append(
                {"p1": p1, "p2": p2, "direction": direction, "gap": gap, "side": side}
            )

    if two_candidates:
        # 优先选择中枢跨度最大、单边区间最清晰的一对
        best = max(two_candidates, key=lambda c: (c["p1"]["hi"] - c["p1"]["lo"]) + (c["p2"]["hi"] - c["p2"]["lo"]))
        out = _classify_two_pivots(
            day_bars,
            pivot_info(best["p1"]),
            pivot_info(best["p2"]),
            best["direction"],
            best["gap"],
            best["side"],
        )
        out["pivot_count"] = 2
        out["bar_count"] = n
        out["complete"] = n >= 8
        if n < 8:
            out["note"] += f"（当前仅{n}根30分钟K线，日线未完成，结论为盘中 tentative）"
        base.update(out)
        return base

    if len(clusters) == 1:
        out = _classify_one_pivot(day_bars, clusters[0])
    else:
        # 多个不重叠簇但缺少第4/5根单边区间：按原文优先并入同一中枢（不满足两中枢定义）
        merged = {
            "lo": min(c["lo"] for c in clusters),
            "hi": max(c["hi"] for c in clusters),
            "triplets": [t for c in clusters for t in c["triplets"]],
            "bars": sorted(set(b for c in clusters for b in c["bars"])),
        }
        out = _classify_one_pivot(day_bars, merged)
        out["note"] += "（存在两个不重叠的三连音区间，但单边区间不在第4/5根30分钟K线上，按原文不构成“两个中枢”，归入一个中枢处理）"

    out["pivot_count"] = 1
    out["bar_count"] = n
    out["complete"] = n >= 8
    if n < 8:
        out["note"] += f"（当前仅{n}根30分钟K线，日线未完成，结论为盘中 tentative）"
    base.update(out)
    return base


def classify_daily_from_30m(
    bars: Iterable[Any],
    day: Optional[str] = None,
    history: int = 5,
) -> Dict[str, Any]:
    """第46课：用 30 分钟 K 线对交易日做每日走势分类。

    ``bars`` 可为 RawBar 序列或含 dt/open/high/low/close 的 dict 序列；
    ``day`` 形如 "2026-12-24"，缺省取最后一个交易日；``history`` 控制附带最近 N 个交易日的分类摘要。
    """
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for b in bars:
        bd = _bar_dict(b)
        d = bd["date"]
        if not d:
            continue
        grouped.setdefault(d, []).append(bd)
    base: Dict[str, Any] = {
        "available": False,
        "date": day or "",
        "bar_count": 0,
        "complete": False,
        "type": "",
        "type_zh": "",
        "label": "数据不足",
        "pivots": [],
        "recent": [],
        "note": "第46课：每日走势分类需要当日30分钟K线（8根为完整交易日）。",
    }
    if not grouped:
        return base
    days_sorted = sorted(grouped.keys())
    target = day if day in grouped else (day if day is None else None)
    if target is None:
        target = days_sorted[-1]
    if target not in grouped:
        base["date"] = str(day)
        base["note"] = f"未找到 {day} 的30分钟K线"
        return base
    ordered = sorted(grouped[target], key=lambda x: x["dt"])
    latest = _classify_day_bars(ordered)
    latest["date"] = target
    latest["recent"] = []
    if history and history > 0:
        recent_days = days_sorted[-int(history):]
        for d in recent_days:
            if d == target:
                continue
            one = _classify_day_bars(sorted(grouped[d], key=lambda x: x["dt"]))
            latest["recent"].append(
                {
                    "date": d,
                    "type": one.get("type", ""),
                    "type_zh": one.get("type_zh", ""),
                    "label": one.get("label", ""),
                    "close": one.get("close"),
                    "bar_count": one.get("bar_count", 0),
                    "complete": one.get("complete", False),
                }
            )
    latest["available"] = bool(latest.get("available"))
    return latest


# =====================================================================
# 第 108 课：底部 / 顶部构造
# =====================================================================


def _raw_idx_of_bsp(bsp: Any) -> int:
    try:
        return int(bsp.raw_bar.idx)
    except Exception:
        return -1


def _line_idx_of_bsp(bsp: Any) -> int:
    try:
        return int(bsp.line.idx)
    except Exception:
        return -1


# 买卖点类型别名：内部枚举值为 "1"/"1p"/"2"/"2s"/"3a"/"3b"（不区分买卖方向），
# 调用方习惯写 B1/B1P/S1/S1P 等带方向前缀的别名，这里统一归一化。
_BSP_TYPE_ALIASES: Dict[str, str] = {
    "B1": "1", "B1P": "1P", "S1": "1", "S1P": "1P",
    "B2": "2", "B2S": "2S", "S2": "2", "S2S": "2S",
    "B3": "3A", "B3A": "3A", "B3B": "3B",
    "S3": "3A", "S3A": "3A", "S3B": "3B",
    "T1": "1", "T1P": "1P", "T2": "2", "T2S": "2S",
    "T3A": "3A", "T3B": "3B",
}


def _bsp_has_type(bsp: Any, *names: str) -> bool:
    types = getattr(bsp, "types", None) or []
    wanted = {_BSP_TYPE_ALIASES.get(n.upper(), n.upper()) for n in names}
    for t in types:
        val = getattr(t, "value", str(t))
        norm = str(val).upper()
        if norm in wanted or _BSP_TYPE_ALIASES.get(norm, norm) in wanted:
            return True
    return False


def _bsp_a_short(bsp: Any) -> Dict[str, Any]:
    """买卖点摘要（供 108/107/93 共用）。"""
    return {
        "type": getattr(bsp, "type_str", ""),
        "is_buy": bool(getattr(bsp, "is_buy", True)),
        "price": round(float(getattr(bsp, "price", 0.0) or 0.0), 4),
        "raw_idx": _raw_idx_of_bsp(bsp),
        "date": _date_of(bsp.raw_bar) if getattr(bsp, "raw_bar", None) is not None else "",
        "line_idx": _line_idx_of_bsp(bsp),
        "is_sure": bool(getattr(bsp, "is_sure", True)),
        "is_seg_bsp": bool(getattr(bsp, "is_seg_bsp", False)),
        "divergence_kind": getattr(bsp, "divergence_kind", ""),
    }


def _zs_a_short(zs: Any) -> Dict[str, Any]:
    return {
        "idx": getattr(zs, "idx", -1),
        "zd": round(float(zs.zd), 4),
        "zg": round(float(zs.zg), 4),
        "dd": round(float(zs.dd), 4),
        "gg": round(float(zs.gg), 4),
        "begin_line_idx": getattr(getattr(zs, "begin_line", None), "idx", -1),
        "end_line_idx": getattr(getattr(zs, "end_line", None), "idx", -1),
        "begin_raw_idx": getattr(getattr(getattr(zs, "begin_line", None), "begin_raw", None), "idx", -1),
        "end_raw_idx": getattr(getattr(getattr(zs, "end_line", None), "end_raw", None), "idx", -1),
        "line_count": len(getattr(zs, "lines", []) or []),
        "begin_date": _date_of(zs.begin_line.begin_raw) if getattr(zs, "begin_line", None) is not None else "",
        "end_date": _date_of(zs.end_line.end_raw) if getattr(zs, "end_line", None) is not None else "",
    }


def _all_bsps(ctx: AnalysisContext) -> List[Any]:
    eng = getattr(ctx, "engine", None)
    bsps = getattr(eng, "bs_points", None)
    if bsps is None:
        bsps = getattr(eng, "bsp_list", None)
    if bsps is None:
        try:
            bsps = ctx.bs_points  # type: ignore[attr-defined]
        except Exception:
            bsps = []
    return list(bsps or [])


def _triggered_zs(ctx: AnalysisContext, base_bsp: Any) -> Optional[Any]:
    """第108课：基准买卖点所引发的第一个中枢（其后第一个中枢）。"""
    b_line = _line_idx_of_bsp(base_bsp)
    b_raw = _raw_idx_of_bsp(base_bsp)
    zs_list = list(ctx.valid_zs or [])
    if not zs_list:
        return None
    # 优先：中枢起始笔严格在基准笔之后（B1 结束一笔，下一笔起开始构造中枢）
    for z in zs_list:
        bz_line = getattr(getattr(z, "begin_line", None), "idx", -1)
        bz_raw = getattr(getattr(getattr(z, "begin_line", None), "begin_raw", None), "idx", -1)
        ez_raw = getattr(getattr(getattr(z, "end_line", None), "end_raw", None), "idx", -1)
        if bz_line > b_line and ez_raw > b_raw:
            return z
    # 回退：中枢开始时间在基准买卖点之后（允许与基准同笔/同段）
    for z in zs_list:
        bz_raw = getattr(getattr(getattr(z, "begin_line", None), "begin_raw", None), "idx", -1)
        ez_raw = getattr(getattr(getattr(z, "end_line", None), "end_raw", None), "idx", -1)
        if bz_raw >= b_raw and ez_raw > b_raw:
            return z
    return None


def _zs_for_t3(ctx: AnalysisContext, t3: Any) -> Optional[Any]:
    """把第三类买卖点归属到它所离开的中枢（第107课“第一中枢后第三类买卖点”）。

    - 三类买/卖点 A 型（T3A）：b3 = zs.line_out + 1，故 t3 所在笔紧接 line_out；
    - 三类买/卖点 B 型（T3B）：b3 在 bsp1 之后，中枢 line_out 早于 b3；
    - 回退：取 t3 之前最近结束的中枢。
    """
    line_idx = _line_idx_of_bsp(t3)
    zs_list = list(ctx.valid_zs or [])
    # T3A 精确匹配
    for z in zs_list:
        out = getattr(z, "line_out", None)
        if out is not None and getattr(out, "idx", -1) == line_idx - 1:
            return z
    # T3B / 回退：t3 之前最近结束的中枢
    best = None
    best_end = -1
    for z in zs_list:
        out = getattr(z, "line_out", None)
        end_line = getattr(out, "idx", getattr(getattr(z, "end_line", None), "idx", -1))
        if end_line < line_idx and end_line > best_end:
            best_end = end_line
            best = z
    return best


def _t3_events(ctx: AnalysisContext, after_raw: int, after_line: int = -1) -> List[Any]:
    """基准点之后的三类买卖点，按时间排序。"""
    out: List[Any] = []
    for b in _all_bsps(ctx):
        if _raw_idx_of_bsp(b) <= after_raw:
            continue
        if _bsp_has_type(b, "T3A", "T3B", "3A", "3B"):
            out.append(b)
    out.sort(key=lambda x: (_raw_idx_of_bsp(x), _line_idx_of_bsp(x)))
    return out


def _first_t3_for_zs(ctx: AnalysisContext, base: Any, zs: Optional[Any]) -> Tuple[Optional[Any], List[Any]]:
    """第108课：基准点所引发中枢第一次走出的第三类买卖点。

    返回 (首个 T3, 全部 T3 列表)；若 T3 位于该中枢结束之后视为“走出该中枢”。
    """
    base_raw = _raw_idx_of_bsp(base)
    t3s = _t3_events(ctx, base_raw)
    zs_end_raw = -1
    zs_end_line = -1
    if zs is not None:
        zs_end_raw = getattr(getattr(getattr(zs, "end_line", None), "end_raw", None), "idx", -1)
        zs_end_line = getattr(getattr(zs, "end_line", None), "idx", -1)
    out_of_zs: List[Any] = []
    for t in t3s:
        tr = _raw_idx_of_bsp(t)
        tl = _line_idx_of_bsp(t)
        if zs is None:
            out_of_zs.append(t)
        elif tr > zs_end_raw and tl >= zs_end_line:
            out_of_zs.append(t)
    if out_of_zs:
        return out_of_zs[0], t3s
    # 回退：中枢尚未结束或 T3 与中枢结束同笔时，取基准点后第一个 T3 并标注
    return (t3s[0] if t3s else None), t3s


def _fractal_dict(fx: Any) -> Optional[Dict[str, Any]]:
    if fx is None:
        return None
    return {
        "mark": getattr(getattr(fx, "mark", None), "value", str(getattr(fx, "mark", ""))),
        "high": round(float(fx.high), 4),
        "low": round(float(fx.low), 4),
        "price": round(float(fx.price), 4),
        "date": _date_of(fx.end_raw) if getattr(fx, "end_raw", None) is not None else "",
        "raw_idx": getattr(getattr(fx, "end_raw", None), "idx", -1),
    }


def _signal_verdict_108(
    *,
    is_bottom: bool,
    first_t3: Optional[Any],
    fx: Optional[Dict[str, Any]],
    close: float,
    last_low: float,
    last_high: float,
    zs: Optional[Any],
) -> Dict[str, Any]:
    """把“T3 先后 + 分型区间 + 当前价”归并为 108 课构造状态。"""
    side = "底" if is_bottom else "顶"
    out: Dict[str, Any] = {
        "status": "constructing",
        "status_zh": f"{side}部构造中",
        "failed": False,
        "completed": False,
        "fractal_break": False,
        "fractal_stand": False,
        "signal": "wait",
        "signal_zh": "等待",
        "action": "",
        "note": "",
    }

    # 1) 第三类买卖点路径（第108课精确定义）
    if first_t3 is not None:
        t3_is_buy = bool(getattr(first_t3, "is_buy", True))
        out["first_t3"] = _bsp_a_short(first_t3)
        if is_bottom:
            if t3_is_buy:
                out.update(
                    status="completed",
                    status_zh="底部构造完成（第三类买点出现）",
                    completed=True,
                    signal="buy",
                    signal_zh="底部完成·可参与",
                    action="第三类买点已确认底部构造完成并展开新行情；按第三类买点纪律操作，不追高。",
                    note="第108课：第一类买点后，所引发中枢先走出第三类买点 → 底部构造最终完成，展开新行情。",
                )
            else:
                out.update(
                    status="failed",
                    status_zh="底部构造失败（第三类卖点先出现）",
                    failed=True,
                    signal="avoid",
                    signal_zh="底部失败·回避",
                    action="第三类卖点先出现，底部构造失败，原第一类买点失效；反弹离场/不抄底。",
                    note="第108课：第一类买点后，所引发中枢先走出第三类卖点 → 底部构造失败。",
                )
        else:
            if not t3_is_buy:
                out.update(
                    status="completed",
                    status_zh="顶部构造完成（第三类卖点出现）",
                    completed=True,
                    signal="sell",
                    signal_zh="顶部完成·离场",
                    action="第三类卖点已确认顶部构造完成并展开新跌势；反弹结束，离场/做空按纪律。",
                    note="第108课：第一类卖点后，所引发中枢先走出第三类卖点 → 顶部构造最终完成。",
                )
            else:
                out.update(
                    status="failed",
                    status_zh="顶部构造失败（第三类买点先出现）",
                    failed=True,
                    signal="avoid",
                    signal_zh="顶部失败·空头回避",
                    action="第三类买点先出现，顶部构造失败，原第一类卖点失效；空头离场/不追空。",
                    note="第108课：第一类卖点后，所引发中枢先走出第三类买点 → 顶部构造失败。",
                )
        out["path"] = "t3"
        return out

    # 2) 分型区间路径（T3 尚未出现时的辅助判断）
    out["path"] = "fractal"
    if fx is not None:
        hi, lo = float(fx["high"]), float(fx["low"])
        out["fractal"] = fx
        if is_bottom:
            if close < lo - 1e-9:
                out.update(
                    status="failed",
                    status_zh="底分型跌破·底部失败",
                    failed=True,
                    fractal_break=True,
                    signal="avoid",
                    signal_zh="跌破分型低点·回避",
                    action="收盘跌破底分型区间最低点，底分型失败；不抄底，等待新的底分型/第一类买点。",
                    note="第108课：底分型区间最低点被跌破 → 底分型失败、底部构造失败。",
                )
            elif close > hi + 1e-9:
                out.update(
                    status="completed",
                    status_zh="站住分型上沿·底部成功",
                    completed=True,
                    fractal_stand=True,
                    signal="buy",
                    signal_zh="站住上沿·可参与",
                    action="有效站住底分型区间上边沿，底部构造成功并至少展开一笔向上；回抽不破上沿可参与。",
                    note="第108课：有效站住底分型区间上边沿 → 底部构造成功并至少展开一笔向上。",
                )
            elif last_low < lo - 1e-9:
                out.update(
                    status="constructing",
                    status_zh="下探失败·底部构造中",
                    signal="buy",
                    signal_zh="下探失败·试多",
                    action="盘中下探底分型低点后收回区间内（下探失败），可在控制仓位下试多；收盘再破低点则失败。",
                    note="第108课：不在底部区间内买，而在区间下探失败时买；收盘跌破分型低点仍按失败处理。",
                )
            else:
                out.update(
                    status="constructing",
                    status_zh="底分型区间内·底部构造中",
                    signal="wait",
                    signal_zh="区间内不买·等待",
                    action="价格仍在底分型区间内，区间内不买；等待下探失败或站住上沿，或等所引发中枢的第三类买卖点。",
                    note="第108课：底部构造是区间过程；区间内不买，等第三类买卖点确认或下探失败。",
                )
        else:
            if close > hi + 1e-9:
                out.update(
                    status="failed",
                    status_zh="顶分型突破·顶部失败",
                    failed=True,
                    fractal_break=True,
                    signal="avoid",
                    signal_zh="突破分型高点·空头回避",
                    action="收盘突破顶分型区间最高点，顶分型失败；空头回避/离场，等待新的顶分型或第一类卖点。",
                    note="第108课：顶分型区间最高点被突破 → 顶分型失败、顶部构造失败。",
                )
            elif close < lo - 1e-9:
                out.update(
                    status="completed",
                    status_zh="跌破分型下沿·顶部成功",
                    completed=True,
                    fractal_stand=True,
                    signal="sell",
                    signal_zh="跌破下沿·离场",
                    action="有效跌破顶分型区间下边沿，顶部构造成功并至少展开一笔向下；反抽不破下沿应离场。",
                    note="第108课：有效跌破顶分型区间下边沿 → 顶部构造成功并至少展开一笔向下。",
                )
            elif last_high > hi + 1e-9:
                out.update(
                    status="constructing",
                    status_zh="反抽失败·顶部构造中",
                    signal="sell",
                    signal_zh="反抽失败·试空",
                    action="盘中反抽顶分型高点后回落区间内（反抽失败），可控制仓位试空；收盘再破高点则失败。",
                    note="第108课：顶部构造区间内不追空，反抽失败时才是卖点。",
                )
            else:
                out.update(
                    status="constructing",
                    status_zh="顶分型区间内·顶部构造中",
                    signal="wait",
                    signal_zh="区间内不追空·等待",
                    action="价格仍在顶分型区间内，区间内不操作；等待反抽失败或跌破下沿，或等所引发中枢的第三类买卖点。",
                    note="第108课：顶部构造是区间过程；区间内不追空，等第三类买卖点确认或反抽失败。",
                )
    else:
        out.update(
            status="watching",
            status_zh=f"{side}部构造观察（无有效分型与第三类买卖点）",
            signal="wait",
            signal_zh="等待结构",
            action=f"暂无有效第一类买卖点/分型，等待{side}部结构形成。",
            note=f"第108课：{side}部构造需第一类买卖点或分型区间作为观察锚点。",
        )

    # 中枢辅助：标注所引发中枢与现价位置
    if zs is not None:
        out["zs"] = _zs_a_short(zs)
        out["price_vs_zs"] = (
            "中枢上方" if close > zs.zg + 1e-9 else ("中枢下方" if close < zs.zd - 1e-9 else "中枢内")
        )
    return out


def classify_bottom_construction(ctx: AnalysisContext) -> Dict[str, Any]:
    """第108课：底部构造的完整过程。

    定义：第一类买点出现后，到该买点所引发中枢第一次走出第三类买卖点前，都是底部构造过程。
    - 先出现第三类卖点 → 构造失败；
    - 先出现第三类买点 → 构造最终完成并展开新行情；
    - 分型辅助：底分型区间 [low, high]，收盘跌破 low=failed，有效站住 high=成功；
      区间内不买，下探失败（盘中破低收回）才是买点。
    若窗口内没有 B1/B1p，则回退到最近底分型路径并明确标注。
    """
    close = float(ctx.close)
    last_bar = ctx.raw_bars[-1]
    bsps = _all_bsps(ctx)
    b1s = [b for b in bsps if getattr(b, "is_buy", False) and _bsp_has_type(b, "B1", "B1P")]
    b1s.sort(key=lambda x: _raw_idx_of_bsp(x))
    base: Dict[str, Any] = {
        "available": False,
        "type": "bottom",
        "type_zh": "底部构造",
        "status": "watching",
        "status_zh": "底部构造观察",
        "failed": False,
        "completed": False,
        "signal": "wait",
        "signal_zh": "等待",
        "action": "",
        "note": "",
        "close": round(close, 4),
        "date": _date_of(last_bar),
        "bars_ago": 0,
        "event_date": "",
        "stale": False,
        "b1": None,
        "zs": None,
        "first_t3": None,
        "t3_events": [],
        "fractal": None,
        "path": "none",
        "level": "未定级",
        "level_zh": "结构不足",
    }

    fx = ctx.last_fx(FxType.BOTTOM)
    fx_d = _fractal_dict(fx)

    if b1s:
        b1 = b1s[-1]
        # 优先：第一类买点之后仍需有“所引发中枢”或 T3；若 B1 之后已走完整个构造则以其为基准
        zs = _triggered_zs(ctx, b1)
        first_t3, t3s = _first_t3_for_zs(ctx, b1, zs)
        verdict = _signal_verdict_108(
            is_bottom=True,
            first_t3=first_t3,
            fx=fx_d,
            close=close,
            last_low=float(last_bar.low),
            last_high=float(last_bar.high),
            zs=zs,
        )
        base.update(verdict)
        event = first_t3 if first_t3 is not None else b1
        event_age = max(0, ctx.last_idx - _raw_idx_of_bsp(event))
        base.update(
            available=True,
            b1=_bsp_a_short(b1),
            b1_date=_date_of(b1.raw_bar),
            bars_ago=event_age,
            event_date=_date_of(event.raw_bar),
            # 事件年龄即构造基准（T3 优先、否则 B1/S1）的年龄：无论是否出现 T3，
            # 超过 20 根都应视为陈旧，避免旧日事件被标注为“近期”。
            stale=bool(event_age > 20),
            first_t3=_bsp_a_short(first_t3) if first_t3 is not None else None,
            t3_events=[_bsp_a_short(t) for t in t3s],
            zs=_zs_a_short(zs) if zs is not None else None,
            # 第三类买卖点已出现时构造状态由 T3 决定，不再附带与事件无关的“最新分型”
            fractal=fx_d if first_t3 is None else None,
            path="t3" if first_t3 is not None and verdict.get("path") == "t3" else "b1_constructing",
        )
        # 级别：第一类买点为线段级别或中枢含多笔时提高级别
        if getattr(b1, "is_seg_bsp", False):
            base["level"] = "线段级别"
            base["level_zh"] = "线段级别底部（较大级别）"
        elif zs is not None and len(getattr(zs, "lines", []) or []) >= 5:
            base["level"] = "中枢级别"
            base["level_zh"] = "中枢延伸级别底部"
        else:
            base["level"] = "笔级别"
            base["level_zh"] = "笔级别底部（小级别）"
        if zs is None and first_t3 is None:
            base["note"] = (base.get("note") or "") + " 基准 B1 后尚未形成所引发中枢，按分型区间辅助观察。"
        return base

    # 无 B1/B1p：回退到最近底分型
    if fx_d is not None:
        verdict = _signal_verdict_108(
            is_bottom=True,
            first_t3=None,
            fx=fx_d,
            close=close,
            last_low=float(last_bar.low),
            last_high=float(last_bar.high),
            zs=None,
        )
        base.update(verdict)
        base.update(
            available=True,
            fractal=fx_d,
            path="fractal_only",
            bars_ago=max(0, ctx.last_idx - int(fx_d.get("raw_idx", ctx.last_idx))),
            note=(
                "窗口内未出现第一类买点（B1/B1p），按第108课分型区间路径观察："
                "底分型区间 [low, high]，收盘跌破 low=失败，有效站住 high=成功，区间内不买。"
            ),
        )
        # 级别按最近底分型所在笔/段近似
        base["level"] = "分型级别"
        base["level_zh"] = "底分型辅助（无第一类买点，级别待确认）"
        base["event_date"] = fx_d.get("date", "")
        base["stale"] = bool(int(base.get("bars_ago", 0)) > 20)
        return base

    base["note"] = "窗口内既无第一类买点，也无有效底分型，底部构造暂无法确认。"
    return base


def classify_top_construction(ctx: AnalysisContext) -> Dict[str, Any]:
    """第108课：顶部构造（第一类卖点→所引发中枢→首个第三类买卖点；分型区间辅助）。"""
    close = float(ctx.close)
    last_bar = ctx.raw_bars[-1]
    bsps = _all_bsps(ctx)
    s1s = [b for b in bsps if (not getattr(b, "is_buy", True)) and _bsp_has_type(b, "S1", "S1P")]
    s1s.sort(key=lambda x: _raw_idx_of_bsp(x))
    base: Dict[str, Any] = {
        "available": False,
        "type": "top",
        "type_zh": "顶部构造",
        "status": "watching",
        "status_zh": "顶部构造观察",
        "failed": False,
        "completed": False,
        "signal": "wait",
        "signal_zh": "等待",
        "action": "",
        "note": "",
        "close": round(close, 4),
        "date": _date_of(last_bar),
        "bars_ago": 0,
        "event_date": "",
        "stale": False,
        "s1": None,
        "zs": None,
        "first_t3": None,
        "t3_events": [],
        "fractal": None,
        "path": "none",
        "level": "未定级",
        "level_zh": "结构不足",
    }

    fx = ctx.last_fx(FxType.TOP)
    fx_d = _fractal_dict(fx)

    if s1s:
        s1 = s1s[-1]
        zs = _triggered_zs(ctx, s1)
        first_t3, t3s = _first_t3_for_zs(ctx, s1, zs)
        verdict = _signal_verdict_108(
            is_bottom=False,
            first_t3=first_t3,
            fx=fx_d,
            close=close,
            last_low=float(last_bar.low),
            last_high=float(last_bar.high),
            zs=zs,
        )
        base.update(verdict)
        event = first_t3 if first_t3 is not None else s1
        event_age = max(0, ctx.last_idx - _raw_idx_of_bsp(event))
        base.update(
            available=True,
            s1=_bsp_a_short(s1),
            s1_date=_date_of(s1.raw_bar),
            bars_ago=event_age,
            event_date=_date_of(event.raw_bar),
            # 事件年龄即构造基准（T3 优先、否则 B1/S1）的年龄：无论是否出现 T3，
            # 超过 20 根都应视为陈旧，避免旧日事件被标注为“近期”。
            stale=bool(event_age > 20),
            first_t3=_bsp_a_short(first_t3) if first_t3 is not None else None,
            t3_events=[_bsp_a_short(t) for t in t3s],
            zs=_zs_a_short(zs) if zs is not None else None,
            # 第三类买卖点已出现时构造状态由 T3 决定，不再附带与事件无关的“最新分型”
            fractal=fx_d if first_t3 is None else None,
            path="t3" if first_t3 is not None and verdict.get("path") == "t3" else "s1_constructing",
        )
        if getattr(s1, "is_seg_bsp", False):
            base["level"] = "线段级别"
            base["level_zh"] = "线段级别顶部（较大级别）"
        elif zs is not None and len(getattr(zs, "lines", []) or []) >= 5:
            base["level"] = "中枢级别"
            base["level_zh"] = "中枢延伸级别顶部"
        else:
            base["level"] = "笔级别"
            base["level_zh"] = "笔级别顶部（小级别）"
        if zs is None and first_t3 is None:
            base["note"] = (base.get("note") or "") + " 基准 S1 后尚未形成所引发中枢，按分型区间辅助观察。"
        return base

    if fx_d is not None:
        verdict = _signal_verdict_108(
            is_bottom=False,
            first_t3=None,
            fx=fx_d,
            close=close,
            last_low=float(last_bar.low),
            last_high=float(last_bar.high),
            zs=None,
        )
        base.update(verdict)
        base.update(
            available=True,
            fractal=fx_d,
            path="fractal_only",
            bars_ago=max(0, ctx.last_idx - int(fx_d.get("raw_idx", ctx.last_idx))),
            note=(
                "窗口内未出现第一类卖点（S1/S1p），按第108课分型区间路径观察："
                "顶分型区间 [low, high]，收盘突破 high=失败，有效跌破 low=成功，区间内不追空。"
            ),
        )
        base["level"] = "分型级别"
        base["level_zh"] = "顶分型辅助（无第一类卖点，级别待确认）"
        base["event_date"] = fx_d.get("date", "")
        base["stale"] = bool(int(base.get("bars_ago", 0)) > 20)
        return base

    base["note"] = "窗口内既无第一类卖点，也无有效顶分型，顶部构造暂无法确认。"
    return base


def classify_bottom_top(ctx: AnalysisContext) -> Dict[str, Any]:
    """第108课：底部构造 + 顶部构造合并视图（供结构报告与 Web 直接展示）。"""
    bottom = classify_bottom_construction(ctx)
    top = classify_top_construction(ctx)
    # 当前更贴近哪个：以最近一次构造事件（完成T3或分型）距今K线数决定
    b_age = int(bottom.get("bars_ago", 9999))
    t_age = int(top.get("bars_ago", 9999))
    active = "bottom" if b_age <= t_age else "top"
    active_side = bottom if active == "bottom" else top
    active_zh = "底部构造（最新）" if active == "bottom" else "顶部构造（最新）"
    close = float(ctx.close)
    text = (
        f"底部：{bottom.get('status_zh', '')}（最近事件距今 {b_age} 根K线）；"
        f"顶部：{top.get('status_zh', '')}（最近事件距今 {t_age} 根K线）。"
        f"现价 {close:.2f}。当前以{active_zh}为观察重点。"
        "第108课：底部/顶部都是区间构造过程，区间内不操作，等所引发中枢的第三类买卖点确认，或分型区间下探/反抽失败。"
    )
    if active_side.get("stale"):
        text += (
            f"（注：最近一次构造事件距今 {active_side.get('bars_ago')} 根K线，已属历史结构，"
            "仅作背景，当前操作以有效趋势/最近中枢为准。）"
        )
    return {
        "available": bool(bottom.get("available") or top.get("available")),
        "bottom": bottom,
        "top": top,
        "active": active,
        "active_zh": active_zh,
        "active_status_zh": active_side.get("status_zh", ""),
        "active_signal": active_side.get("signal", "wait"),
        "active_signal_zh": active_side.get("signal_zh", "等待"),
        "active_action": active_side.get("action", ""),
        "active_stale": bool(active_side.get("stale")),
        "text": text,
    }


# =====================================================================
# 第 107 课：趋势形成的最精确定义
# =====================================================================


def _seg_macd_sum(ctx: AnalysisContext, seg: Any) -> float:
    """线段同向 MACD 面积（与 chan_rules._seg_macd_area 同口径，独立实现避免循环依赖）。"""
    total = 0.0
    try:
        for bar in ctx.raw_bars[int(seg.begin_raw.idx) : int(seg.end_raw.idx) + 1]:
            m = getattr(getattr(bar, "ind", None), "macd", 0.0) or 0.0
            if seg.is_up and m > 0:
                total += float(m)
            elif seg.is_down and m < 0:
                total += -float(m)
    except Exception:
        return 0.0
    return total


def _direction_trend_107(ctx: AnalysisContext, up: bool) -> Dict[str, Any]:
    """第107课：上升（或下降）趋势形成判定。

    上升趋势形成 = 第一中枢后出现第三类买点并形成非背驰类向上。
    下降趋势形成 = 第一中枢后出现第三类卖点并形成非背驰类向下。
    说明：若窗口内无第一类买卖点，“第一中枢”以引发该第三类买卖点的最近中枢近似。
    """
    bsps = _all_bsps(ctx)
    label = "上升趋势" if up else "下降趋势"
    base: Dict[str, Any] = {
        "available": False,
        "direction": "up" if up else "down",
        "direction_zh": "向上" if up else "向下",
        "formed": False,
        "formed_zh": f"{label}未形成",
        "non_divergent": False,
        "ended": False,
        "ended_by": "",
        "superseded": False,
        "superseded_by": "",
        "status": "not_formed",
        "status_zh": f"未形成（等待第一中枢后的第三类{'买' if up else '卖'}点）",
        "close": round(float(ctx.close), 4),
        "base": None,
        "zs": None,
        "t3": None,
        "post_divergence": None,
        "post_t3_sell": None,
        "opposite_t3": None,
        "base_source": "",
        "note": "",
    }

    # 1) 找第一类买卖点作为“第一中枢”起点；没有则回退到最近中枢
    if up:
        firsts = [b for b in bsps if getattr(b, "is_buy", False) and _bsp_has_type(b, "B1", "B1P")]
    else:
        firsts = [b for b in bsps if (not getattr(b, "is_buy", True)) and _bsp_has_type(b, "S1", "S1P")]
    firsts.sort(key=lambda x: _raw_idx_of_bsp(x))
    first = firsts[-1] if firsts else None
    zs: Optional[Any] = None
    base_source = ""
    if first is not None:
        zs = _triggered_zs(ctx, first)
        base_source = "第一类买卖点→所引发中枢"
        base["base"] = _bsp_a_short(first)
    if zs is None:
        # 回退：取最近一个同向 T3 所归属的中枢（T3A 归属 line_out= t3 前一笔者；T3B 归属此前最近中枢）
        candidates = []
        for t in _t3_events(ctx, -1):
            if bool(getattr(t, "is_buy", True)) != up:
                continue
            owner = _zs_for_t3(ctx, t)
            if owner is not None:
                candidates.append((owner, t))
        if candidates:
            zs, _ = candidates[-1]
            base_source = "最近同向第三类买卖点所归属中枢（窗口内无第一类买卖点，近似第一中枢）"
        elif ctx.active_zs is not None:
            zs = ctx.active_zs
            base_source = "当前最近中枢（近似第一中枢）"
    if zs is None:
        base["note"] = "窗口内无可用中枢，无法判定趋势形成（第107课需第一中枢 + 第三类买卖点）。"
        return base

    base["zs"] = _zs_a_short(zs)
    base["base_source"] = base_source
    base["available"] = True

    # 2) 中枢之后第一个同向第三类买卖点
    zs_end_raw = getattr(getattr(getattr(zs, "end_line", None), "end_raw", None), "idx", -1) if getattr(zs, "end_line", None) is not None else -1
    t3s = _t3_events(ctx, zs_end_raw)
    same_dir_t3 = [t for t in t3s if bool(getattr(t, "is_buy", True)) == up]
    if not same_dir_t3:
        base["status"] = "awaiting_t3"
        base["status_zh"] = f"未形成（中枢已出现，等待第三类{'买' if up else '卖'}点）"
        base["note"] = f"第107课：{label}形成需第一中枢后出现第三类{'买' if up else '卖'}点；目前尚未出现。"
        return base

    t3 = same_dir_t3[0]
    base["t3"] = _bsp_a_short(t3)
    t3_raw = _raw_idx_of_bsp(t3)

    # 3) 第三类买卖点之后是否出现反向第一类买卖点（背驰/转折）
    opposite_first = []
    for b in bsps:
        if _raw_idx_of_bsp(b) <= t3_raw:
            continue
        if up and (not getattr(b, "is_buy", True)) and _bsp_has_type(b, "S1", "S1P"):
            opposite_first.append(b)
        if (not up) and getattr(b, "is_buy", False) and _bsp_has_type(b, "B1", "B1P"):
            opposite_first.append(b)
    opposite_first.sort(key=lambda x: _raw_idx_of_bsp(x))
    post_t1 = opposite_first[0] if opposite_first else None

    # 3b) 第三类买卖点之后是否出现反向第三类买卖点（第107课“趋势扭转的信号”：
    #     反向第一类/趋势背驰或反向第三类买卖点；一旦出现且随后反向趋势形成，本方向趋势即结束）
    opposite_t3s = []
    for b in _t3_events(ctx, t3_raw):
        if bool(getattr(b, "is_buy", True)) == up:
            continue
        opposite_t3s.append(b)
    opposite_t3 = opposite_t3s[0] if opposite_t3s else None
    if opposite_t3 is not None:
        base["opposite_t3"] = _bsp_a_short(opposite_t3)

    # 4) 非背驰类向上/向下：T3 之后无反向第一类买卖点（或反向第一类为盘整背驰、
    #    且价格仍守住中枢/未回到中枢内），且 T3 后出现过新高/新低。
    last_bar = ctx.raw_bars[-1]
    after_bars = ctx.raw_bars[t3_raw:] if 0 <= t3_raw < len(ctx.raw_bars) else []
    post_extreme = None
    if after_bars:
        post_extreme = max(b.high for b in after_bars) if up else min(b.low for b in after_bars)
    back_into_zs = (float(last_bar.close) < zs.zg) if up else (float(last_bar.close) > zs.zd)

    opp_t3_raw = _raw_idx_of_bsp(opposite_t3) if opposite_t3 is not None else -1
    post_t1_raw = _raw_idx_of_bsp(post_t1) if post_t1 is not None else -1
    # 反向第三类买卖点出现在反向第一类之后（或窗口内无反向第一类）→ 本方向趋势被反回来/结束
    reversed_after = opposite_t3 is not None and (post_t1 is None or opp_t3_raw > post_t1_raw)

    if post_t1 is not None:
        base["post_divergence"] = _bsp_a_short(post_t1)
        kind = getattr(post_t1, "divergence_kind", "") or ""
        if kind == "趋势背驰":
            base.update(
                formed=True,
                formed_zh=f"{label}曾形成，已结束",
                non_divergent=False,
                ended=True,
                ended_by="趋势背驰（反向第一类买卖点）",
                status="formed_then_trend_divergence",
                status_zh=f"{label}曾形成，但已出现趋势背驰（趋势结束/警惕转折）",
                note=(
                    f"第107课：{label}曾形成（第一中枢后第三类{'买' if up else '卖'}点），"
                    "但随后出现趋势背驰的第一类反向买卖点，趋势随时可能被反回来；按背驰级别操作。"
                ),
            )
        elif reversed_after:
            base.update(
                formed=True,
                formed_zh=f"{label}曾形成，已结束",
                non_divergent=not back_into_zs,
                ended=True,
                ended_by=f"反向第三类{'卖' if up else '买'}点（被反回来）",
                status="formed_then_reversed",
                status_zh=f"{label}曾形成，随后盘整背驰并出现反向第三类{'卖' if up else '买'}点，趋势已结束（被反回来）",
                note=(
                    f"第107课：{label}在第三类{'买' if up else '卖'}点后曾形成非背驰类{'向上' if up else '向下'}，"
                    f"但随后出现盘整背驰，并走出反向第三类{'卖' if up else '买'}点（第108课：{'顶' if up else '底'}部构造完成），"
                    "该方向趋势已结束，按反向趋势/盘整重新分类。"
                ),
            )
        else:
            base.update(
                formed=True,
                formed_zh=f"{label}已形成",
                non_divergent=not back_into_zs,
                ended=False,
                ended_by="",
                status="formed_with_consolidation_divergence",
                status_zh=f"{label}形成中（第三类{'买' if up else '卖'}点后出现盘整背驰）",
                note=(
                    f"第107课：{label}在第三类{'买' if up else '卖'}点后已形成，但出现盘整背驰；"
                    + ("价格仍守中枢，按震荡处理。" if not back_into_zs else "价格回到中枢内，趋势力度减弱。")
                ),
            )
    elif back_into_zs:
        base.update(
            formed=False,
            formed_zh=f"{label}未形成",
            non_divergent=False,
            status="t3_failed",
            status_zh=f"第三类{'买' if up else '卖'}点后回到中枢·{label}未确认",
            note=(
                f"第107课：虽出现第三类{'买' if up else '卖'}点，但随后价格回到中枢区间内，"
                "未能形成非背驰类离开，趋势形成尚未确认。"
            ),
        )
    elif reversed_after:
        base.update(
            formed=True,
            formed_zh=f"{label}曾形成，已结束",
            non_divergent=True,
            ended=True,
            ended_by=f"反向第三类{'卖' if up else '买'}点（被反回来）",
            status="formed_then_reversed",
            status_zh=f"{label}曾形成，但已出现反向第三类{'卖' if up else '买'}点（趋势结束）",
            note=(
                f"第107课：第一中枢后出现第三类{'买' if up else '卖'}点并形成非背驰类{'向上' if up else '向下'}，"
                f"但随后出现反向第三类{'卖' if up else '买'}点，趋势已被反回来，该方向趋势结束。"
            ),
        )
    else:
        base.update(
            formed=True,
            formed_zh=f"{label}已形成",
            non_divergent=True,
            ended=False,
            ended_by="",
            status="formed",
            status_zh=f"{label}形成（第三类{'买' if up else '卖'}点 + 非背驰类{'向上' if up else '向下'}）",
            note=(
                f"第107课：第一中枢后出现第三类{'买' if up else '卖'}点，且尚未出现反向趋势背驰，"
                f"形成非背驰类{'向上' if up else '向下'}，{label}形成；未出现趋势扭转信号前可按趋势持有。"
            ),
        )
    if post_extreme is not None:
        base["post_extreme"] = round(float(post_extreme), 4)
    base["back_into_zs"] = bool(back_into_zs)
    return base


def classify_trend_formation(ctx: AnalysisContext) -> Dict[str, Any]:
    """第107课：上升趋势/下降趋势形成的最精确定义（合并视图）。

    返回 uptrend / downtrend / active / text；两条判定互相独立，可同时为“未形成”。
    """
    up = _direction_trend_107(ctx, up=True)
    down = _direction_trend_107(ctx, up=False)
    up_t3 = (up.get("t3") or {}).get("raw_idx", -1)
    down_t3 = (down.get("t3") or {}).get("raw_idx", -1)
    up_f, down_f = bool(up.get("formed")), bool(down.get("formed"))

    # 第107课：趋势是否“当前有效”按最近一次形成判定；先形成的旧趋势若随后被反向趋势
    # 反回来（反向第三类买卖点/趋势背驰），标记为已结束，不再算当前有效趋势。
    if up_f and down_f:
        if up_t3 > down_t3:
            later, older, later_key, older_key = up, down, "up", "down"
        elif down_t3 > up_t3:
            later, older, later_key, older_key = down, up, "down", "up"
        else:
            later = older = None
            later_key = older_key = ""
        if later is not None:
            older["superseded"] = True
            older["superseded_by"] = later_key
            if not older.get("ended"):
                older["ended"] = True
                older["ended_by"] = older.get("ended_by") or ("反向趋势形成（" + ("下降" if later_key == "down" else "上升") + "趋势）")
            active = "none" if later.get("ended") else later_key
        else:
            active = "both"
    elif up_f:
        active = "none" if up.get("ended") else "up"
    elif down_f:
        active = "none" if down.get("ended") else "down"
    else:
        active = "none"
    active_zh = {"up": "上升趋势", "down": "下降趋势", "both": "上升/下降趋势并存", "none": "无有效趋势"}.get(active, active)
    text = f"上升趋势：{up.get('status_zh', '')}；下降趋势：{down.get('status_zh', '')}。"
    text += f"当前有效趋势：{active_zh}。" if active != "none" else "当前无有效趋势（未形成或已结束）。"
    text += "第107课：趋势形成的最精确定义=第一中枢后出现第三类买卖点并形成非背驰类向上/向下；未形成前按盘整/反弹处理，不预测。"
    return {
        "available": bool(up.get("available") or down.get("available")),
        "uptrend": up,
        "downtrend": down,
        "active": active,
        "active_zh": active_zh,
        "text": text,
        "note": "第107课：上升趋势形成=第一中枢后出现第三类买点并形成非背驰类向上；下降趋势反之；趋势未扭转信号前可持有，否则随时可能被反回来。",
    }


# =====================================================================
# 第 93 课：(1,0) / (-1,0) 之后的两种可能
# =====================================================================


def _force_pairs_from(ctx: AnalysisContext, items: Sequence[Any], up: bool, source: str) -> Dict[str, Any]:
    """同向 N 段（笔或线段）的力度比较：MACD 面积 + 价格幅度，后段/前段。"""
    sure_count = sum(1 for x in items if bool(getattr(x, "is_sure", True)))
    if len(items) < 2:
        return {
            "available": False,
            "source": source,
            "count": len(items),
            "sure_count": sure_count,
            "ratio": None,
            "clear_divergence": False,
            "last": None,
            "prev": None,
        }
    prev, last = items[-2], items[-1]
    a_prev = _seg_macd_sum(ctx, prev)
    a_last = _seg_macd_sum(ctx, last)
    ratio = (a_last / a_prev) if a_prev > 1e-12 else None
    # 价格幅度比作为辅助（MACD 面积可能因零轴附近失真）
    p_prev = abs(float(prev.end_val) - float(prev.begin_val))
    p_last = abs(float(last.end_val) - float(last.begin_val))
    price_ratio = (p_last / p_prev) if p_prev > 1e-12 else None
    last_in_progress = not bool(getattr(last, "is_sure", True))
    # 当前段未确认时只给“进行中”的力度比，不把未完成段当成明确背驰
    clear = bool(
        (not last_in_progress)
        and ((ratio is not None and ratio < 0.9) or (ratio is None and price_ratio is not None and price_ratio < 0.85))
    )
    return {
        "available": True,
        "source": source,
        "count": len(items),
        "sure_count": sure_count,
        "last_in_progress": last_in_progress,
        "ratio": None if ratio is None else round(float(ratio), 4),
        "macd_area_prev": round(float(a_prev), 4),
        "macd_area_last": round(float(a_last), 4),
        "price_ratio": None if price_ratio is None else round(float(price_ratio), 4),
        "clear_divergence": clear,
        "last": {
            "begin": round(float(last.begin_val), 4),
            "end": round(float(last.end_val), 4),
            "begin_date": _date_of(last.begin_raw),
            "end_date": _date_of(last.end_raw),
            "is_sure": bool(getattr(last, "is_sure", True)),
        },
        "prev": {
            "begin": round(float(prev.begin_val), 4),
            "end": round(float(prev.end_val), 4),
            "begin_date": _date_of(prev.begin_raw),
            "end_date": _date_of(prev.end_raw),
            "is_sure": bool(getattr(prev, "is_sure", True)),
        },
    }


def _seg_force_pairs(ctx: AnalysisContext, up: bool) -> Dict[str, Any]:
    """同向已确认线段的力度比较（MACD 面积 + 价格幅度），后段/前段。

    保留该函数供旧调用/对照使用；第93课当前统一使用按“笔”比较的
    ``_bi_force_pairs``（状态 (1,0)/(-1,0) 本身就是笔级别定义）。
    """
    # 第93课：比较“两个同向线段（趋势段）的力度”。当前窗口内未确认线段也是走势的一部分，
    # 不能像旧实现那样只取 is_sure 线段（sz002104 仅 1 条 sure 上升段 → 永远不可用）。
    segs = [s for s in (ctx.segs or []) if bool(s.is_up) == up]
    return _force_pairs_from(ctx, segs, up, "seg")


class _UbiProxy:
    """未完成笔 ubi 的只读代理：提供与 Bi 相同的力度比较接口。"""

    def __init__(self, ubi: Any, up: bool) -> None:
        raw = list(getattr(ubi, "raw_bars", []) or [])
        self.is_up = bool(up)
        self.is_down = not self.is_up
        self.is_sure = False
        self.raw_bars = raw
        self.begin_raw = raw[0]
        self.end_raw = raw[-1]
        if self.is_up:
            self.begin_val = min(float(b.low) for b in raw)
            self.end_val = max(float(b.high) for b in raw)
        else:
            self.begin_val = max(float(b.high) for b in raw)
            self.end_val = min(float(b.low) for b in raw)


def _bi_force_pairs(ctx: AnalysisContext, up: bool) -> Dict[str, Any]:
    """同向笔的力度比较（MACD 面积 + 价格幅度），后段/前段。

    第93课的状态由第91课笔定理定义（(1,0) 是向上笔的顶分型构造，(-1,0) 反之），
    因此“区间上下两段的 (1,1)”应比较同向**笔**的力度，而不是线段的力度。
    当前未完成笔 ubi 与比较方向一致时，作为最后一段（is_sure=False）参与比较；
    这样在 (1,0) 当下即可给出“若市场选择延续”的力度预览。
    """
    bis: List[Any] = [b for b in (ctx.bis or []) if bool(b.is_up) == up]
    ubi = getattr(ctx, "ubi", None)
    raw = list(getattr(ubi, "raw_bars", []) or []) if ubi is not None else []
    if ubi is not None and raw:
        ubi_up = getattr(getattr(ubi, "direction", None), "value", "") == "up"
        if ubi_up == up:
            proxy = _UbiProxy(ubi, up)
            # 避免 ubi 与最后一笔指向同一终点时重复计入
            if not bis or int(bis[-1].end_raw.idx) != int(proxy.end_raw.idx):
                bis.append(proxy)
    return _force_pairs_from(ctx, bis, up, "bi")


def _state_10_scenario(ctx: AnalysisContext, up: bool, zs: Optional[Any], force: Dict[str, Any], has_t1: bool) -> Dict[str, Any]:
    """对 (1,0) 或 (-1,0) 给出第93课的两种可能。"""
    close = float(ctx.close)
    side = "顶" if up else "底"
    direction_zh = "上涨" if up else "下跌"
    cont_state = "(1,1)" if up else "(-1,1)"
    base_state = "(1,0)" if up else "(-1,0)"
    opp_state = "(-1,1)" if up else "(1,1)"
    out: Dict[str, Any] = {
        "direction": "up" if up else "down",
        "direction_zh": "向上" if up else "向下",
        "around_zs": None,
        "strong_oscillation": None,
        "clear_divergence": bool(force.get("clear_divergence") or has_t1),
        "scenario": "undetermined",
        "scenario_zh": f"{direction_zh}未确认背驰：等待市场选择 {cont_state} 或 {opp_state}",
        "force": force,
        "zs": _zs_a_short(zs) if zs is not None else None,
        "signal": "wait",
        "signal_zh": "等待",
        "note": "",
        "text": "",
    }
    if zs is not None:
        around = bool(zs.zd - 1e-9 <= close <= zs.zg + 1e-9)
        out["around_zs"] = around
        out["strong_oscillation"] = around
        out["price_vs_zs"] = (
            "围绕中枢" if around else ("中枢上方" if close > zs.zg + 1e-9 else "中枢下方")
        )
    # 情景一：出现明确背驰 → 完全确认原方向走势结束
    if out["clear_divergence"]:
        around = bool(out.get("around_zs"))
        out["scenario"] = "divergence_confirmed"
        if around:
            out["scenario_zh"] = f"情景一：{direction_zh}背驰确认结束，围绕最后中枢 → 强震荡"
            out["signal"] = "range"
            out["signal_zh"] = "强震荡·高抛低吸"
            out["note"] = (
                f"第93课：出现明确背驰，{direction_zh}结束已被确认；整个震荡区间以最后中枢为参考，"
                "当前价格围绕该中枢 → 强震荡，可按中枢震荡节奏操作；原趋势仓位应退出。"
            )
            out["text"] = f"背驰确认{side}部；现价围绕最后中枢，属强震荡（不排除直接转反向，但先按震荡处理）。"
        else:
            out["scenario"] = "divergence_confirmed"
            out["scenario_zh"] = f"情景一：{direction_zh}背驰确认结束，但价格远离最后中枢 → 弱震荡，最终转 {opp_state}"
            out["signal"] = "reverse"
            out["signal_zh"] = "弱震荡·转反向"
            out["note"] = (
                f"第93课：出现明确背驰，{direction_zh}结束已被确认；但价格并未围绕最后中枢，"
                f"属于弱震荡，最终都要变成 {opp_state}，一般确认后背驰段不参与，等反向结构。"
            )
            out["text"] = f"背驰确认{side}部，但未围绕最后中枢 → 弱震荡，最终转反向 {opp_state}。"
        return out

    # 情景二：背驰未确认 → 市场可能选 (1,1) 延续；比较 (1,0) 区间上下两段 (1,1) 同向笔力度
    force_ok = bool(force.get("available"))
    ratio = force.get("ratio") if force_ok else None
    p_ratio = force.get("price_ratio") if force_ok else None
    weaker = bool(
        (ratio is not None and ratio < 1.0) or (ratio is None and p_ratio is not None and p_ratio < 1.0)
    )
    out["scenario"] = "undetermined"
    out["compare_11"] = {
        "ratio": ratio,
        "price_ratio": p_ratio,
        "later_weaker": weaker,
        "source": force.get("source", ""),
        "signal_text": (
            f"后段力度/前段力度={ratio:.2f}（<1）→ 后段弱于前段，明确见{side}信号"
            if weaker and ratio is not None
            else (
                f"后段幅度/前段幅度={p_ratio:.2f}（<1）→ 后段弱于前段，明确见{side}信号"
                if weaker
                else (
                    f"后段力度/前段力度={ratio:.2f}（≥1）→ 后段不弱，趋势延续概率大"
                    if ratio is not None
                    else "同向笔不足两段，无法比较力度"
                )
            )
        ),
    }
    if weaker:
        out["signal"] = "sell" if up else "buy"
        out["signal_zh"] = f"明确见{side}信号·{'减仓/离场' if up else '关注抄底'}"
        out["scenario_zh"] = f"情景二：未确认背驰（可能选 {cont_state}）；但区间上下两段{cont_state}同向笔力度比较后段<前段 → 明确见{side}信号"
        out["note"] = (
            f"第93课：未出现明确背驰前，市场有 {cont_state}、{opp_state} 两种选择；若最终选择 {cont_state}，"
            f"比较 {base_state} 区间上下两段 {cont_state} 同向笔的力度，后一段力度小于前一段 → 明确见{side}信号，"
            "再配合区间套定位精确高点/低点。"
        )
        out["text"] = f"背驰未确认；同向两段笔力度后段<前段，出现明确见{side}信号（等待次级别区间套确认）。"
    elif not force_ok:
        out["signal"] = "hold" if up else "wait"
        out["signal_zh"] = "趋势延续·持有" if up else "下跌延续·等待"
        out["scenario_zh"] = f"情景二：未确认背驰，市场可能选择 {cont_state} 延续；同向笔不足两段，暂无法比较力度"
        out["note"] = (
            f"第93课：未出现明确背驰，市场可能选 {cont_state} 延续；但窗口内同向笔不足两段，"
            f"无法比较 {base_state} 区间上下两段 {cont_state} 的力度，暂不给出明确见{side}信号。"
        )
        out["text"] = f"背驰未确认；同向笔不足两段，暂无法比较力度，等待 {cont_state} 确认或转为反向。"
    else:
        out["signal"] = "hold" if up else "wait"
        out["signal_zh"] = "趋势延续·持有" if up else "下跌延续·等待"
        out["scenario_zh"] = f"情景二：未确认背驰，市场可能选择 {cont_state} 延续；后段力度不弱于前段"
        out["note"] = (
            f"第93课：未出现明确背驰，市场可能选 {cont_state} 延续；目前后段力度不弱于前段，"
            f"按原方向延续处理，但 {base_state} 只是警告，{('跌破最后中枢' if up else '升破最后中枢')}才转 {opp_state}。"
        )
        out["text"] = f"背驰未确认，后段力度不弱，原方向（{direction_zh}）延续概率大；等待 {cont_state} 确认或转为反向。"
    return out


def classify_bi_state_10(ctx: AnalysisContext) -> Dict[str, Any]:
    """第93课：(1,0) / (-1,0) 之后的两种可能。

    - (1,0)：上涨顶分型构造中（原向上笔可能结束）。若出现明确背驰 → 上涨结束确认：
      围绕最后中枢=强震荡；否则=弱震荡，最终变 (-1,1)。
      若背驰未确认 → 市场可能选 (1,1)；比较 (1,0) 区间上下两段 (1,1) 的
      **同向笔**力度，后段力度小于前段=明确见顶信号，再用区间套定位高点。
    - (-1,0)：镜像。
    - 若当前不是 (1,0)/(-1,0)，即市场已选择延续 (1,1)/(-1,1)，仍按第93课
      比较最近同向两笔力度（区间上下两段 (1,1) 的力度比较），给出见顶/见底信号参考；
      若两段同向笔之间并无对应的 (1,0)/(-1,0) 区间，则只作力度衰减参考。
    """
    from .chan_rules import compute_bi_state

    st = compute_bi_state(ctx)
    state = st.get("state", "")
    phase = int(st.get("phase", 1) or 0)
    dir_num = int(st.get("dir_num", 0) or 0)
    bsps = _all_bsps(ctx)
    zs_list = list(ctx.valid_zs or [])
    zs = zs_list[-1] if zs_list else None
    last_bar = ctx.raw_bars[-1]
    close = float(ctx.close)

    base: Dict[str, Any] = {
        "available": bool(st.get("available")),
        "state": state,
        "state_zh": st.get("state_zh", ""),
        "phase": phase,
        "is_10": bool(phase == 0 and dir_num in (1, -1)),
        "triggered": bool(phase == 0 and dir_num in (1, -1)),
        "direction": "up" if dir_num >= 0 else "down",
        "direction_zh": "向上" if dir_num >= 0 else "向下",
        "close": round(close, 4),
        "last_zs": _zs_a_short(zs) if zs is not None else None,
        "up_force": _bi_force_pairs(ctx, up=True),
        "down_force": _bi_force_pairs(ctx, up=False),
        "up_force_seg": _seg_force_pairs(ctx, up=True),
        "down_force_seg": _seg_force_pairs(ctx, up=False),
        "scenario": "none",
        "scenario_zh": "",
        "signal": "wait",
        "signal_zh": "等待",
        "note": "",
        "text": "",
        "key": None,
    }
    if not base["available"]:
        base["note"] = "笔状态数据不足，无法做第93课 (1,0)/(-1,0) 推演。"
        return base

    if base["is_10"]:
        up = dir_num == 1
        force = base["up_force"] if up else base["down_force"]
        # 是否有反向第一类买卖点（顶/底背驰确认）
        has_t1 = False
        for b in bsps:
            if not getattr(b, "is_sure", True):
                continue
            if _raw_idx_of_bsp(b) < ctx.last_idx - 15:
                continue
            if up and (not getattr(b, "is_buy", True)) and _bsp_has_type(b, "S1", "S1P"):
                has_t1 = True
                break
            if (not up) and getattr(b, "is_buy", False) and _bsp_has_type(b, "B1", "B1P"):
                has_t1 = True
                break
        # 最后中枢：优先取最近且已结束的中枢；否则用 active_zs
        if zs is not None and getattr(zs, "end_line", None) is not None:
            pass
        sc = _state_10_scenario(ctx, up=up, zs=zs, force=force, has_t1=has_t1)
        base.update(
            scenario=sc.get("scenario", "undetermined"),
            scenario_zh=sc.get("scenario_zh", ""),
            signal=sc.get("signal", "wait"),
            signal_zh=sc.get("signal_zh", "等待"),
            note=sc.get("note", ""),
            text=sc.get("text", ""),
            key=sc,
        )
        return base

    # 当前不在 (1,0)/(-1,0)：即 (1,1) 或 (-1,1)，市场已选择延续。
    # 第93课：若市场最终选择 (1,1)，比较 (1,0) 区间上下两段 (1,1) 的力度；
    # 后段力度小于前段 = 明确见顶信号（(-1,1) 镜像为见底信号）。当前向上笔延伸则
    # 最近风险点是“顶”；向下笔延伸则最近机会点是“底”。
    up_ref = dir_num >= 0
    force = base["up_force"] if up_ref else base["down_force"]
    cont_state = "(1,1)" if up_ref else "(-1,1)"
    base_state = "(1,0)" if up_ref else "(-1,0)"
    has_t1 = False
    for b in bsps:
        if not getattr(b, "is_sure", True):
            continue
        if _raw_idx_of_bsp(b) < ctx.last_idx - max(30, ctx.last_idx // 5):
            continue
        if up_ref and (not getattr(b, "is_buy", True)) and _bsp_has_type(b, "S1", "S1P"):
            has_t1 = True
            break
        if (not up_ref) and getattr(b, "is_buy", False) and _bsp_has_type(b, "B1", "B1P"):
            has_t1 = True
            break
    sc = _state_10_scenario(ctx, up=up_ref, zs=zs, force=force, has_t1=has_t1)
    base.update(
        scenario="not_10",
        scenario_zh=(
            f"当前为 {state}（{st.get('state_zh', '')}），市场已选择延续 {cont_state}；"
            f"按第93课比较 {base_state} 区间上下两段 {cont_state} 的同向笔力度"
        ),
        signal=sc.get("signal", "wait"),
        signal_zh=sc.get("signal_zh", "等待"),
        note=(
            f"{sc.get('note', '')}（当前笔状态 {state}，市场未转反向而选择延续；上述力度比较"
            "即第93课“明确见顶/见底信号”的比较，仍需次级别区间套确认；若两段同向笔之间并无"
            "对应的 (1,0)/(-1,0) 区间，则仅作力度衰减参考。）"
        ),
        text=(
            f"当前 {state}（市场选择延续 {cont_state}）；{sc.get('text', '')}"
            f" 最近同向两笔力度比见 key，作为{'见顶' if up_ref else '见底'}信号参考。"
        ),
        key=sc,
    )
    return base


def build_lesson_rules(ctx: AnalysisContext) -> Dict[str, Any]:
    """汇总额外原文规则（第46/93/106/107/108课）。

    第46课需要 30 分钟 K 线，由调用方通过 ``daily`` 参数传入或单独调用
    ``classify_daily_from_30m``；其余均基于当前周期 ctx。
    """
    return {
        "ma_rotation": classify_ma_rotation(ctx),
        "bi_state_10": classify_bi_state_10(ctx),
        "trend_formation": classify_trend_formation(ctx),
        "bottom_top": classify_bottom_top(ctx),
    }
