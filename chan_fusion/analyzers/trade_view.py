"""日线交易决策视图（TradeView, trade-view/v1）。

交易员视角只回答两个问题：
1) 空仓：现在是否值得买入？买点、触发、止损、目标、仓位、失效条件；
2) 持仓：继续持有还是卖出/减仓？防守位、硬止损、卖出触发、止盈、成本分档。

设计原则（详见 .audit/trade_view_design.md）：
- 日线全历史保证「最近一段」（当前线段 / 当前笔 / 最近中枢 / 最近买卖点）正确；
- 周线 / 月线只做背景辅助（大方向、大级别位置），不作为买卖触发；
- 60m / 30m 只取覆盖当前日线最近一段所需的少数据窗口，用于确认父级回调是否结束；
- 陈旧历史信号（bars_ago > 60 的买卖点）只作为背景，不计入交易决策；
- 规则可解释：每个结论都给出机会、风险、触发、失效与来源。

本模块不修改 ctx / report，异常安全；无子级数据时降级（joint.child 为空，结论注明
"无子级确认"）。
"""
from __future__ import annotations

import math
from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from ..core.time_utils import to_dict_safe

VERSION = "trade-view/v1"

_DIR_ZH = {"up": "向上", "down": "向下", "neutral": "震荡"}
_FREQ_ZH = {
    "1m": "1分钟", "3m": "3分钟", "5m": "5分钟", "10m": "10分钟", "15m": "15分钟",
    "30m": "30分钟", "60m": "60分钟", "120m": "120分钟",
    "1d": "日线", "1w": "周线", "1M": "月线", "1Q": "季线", "1Y": "年线",
}
_CHILD_ORDER = {"60m": 600, "30m": 300, "15m": 150, "5m": 50, "1m": 10}
_AUX_ORDER = {"1w": 80, "1M": 70}

# 阶段中文
_PHASE_ZH = {
    "bottoming": "底部构造中",
    "downtrend": "下跌段中",
    "uptrend_pullback": "上升段中的回调",
    "uptrend": "上升段中",
    "topping": "顶部构造中",
    "consolidation": "中枢震荡中",
    "downtrend_bounce": "下跌段反弹中",
}

_PHASE_SHORT = {
    "bottoming": "底部构造中",
    "downtrend": "下跌段中",
    "uptrend_pullback": "上升段中的回调",
    "uptrend": "上升段中",
    "topping": "顶部构造中",
    "consolidation": "中枢震荡中",
    "downtrend_bounce": "下跌段反弹中",
}

# ---------------------------------------------------------------------------
# 通用小工具
# ---------------------------------------------------------------------------


def _f(v: Any, default: Optional[float] = None) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return default
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    if math.isnan(f) or math.isinf(f):
        return default
    return f


def _i(v: Any, default: Optional[int] = None) -> Optional[int]:
    if v is None or isinstance(v, bool):
        return default
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _r(v: Any, nd: int = 2) -> Optional[float]:
    f = _f(v)
    if f is None:
        return None
    return round(f, nd)


def _pct(v: Optional[float], base: Optional[float], nd: int = 1) -> Optional[float]:
    if v is None or base is None or base == 0:
        return None
    return round((v - base) / base * 100.0, nd)


def _px(v: Optional[float]) -> str:
    if v is None:
        return "—"
    return f"{v:.2f}"


def _dir(v: Any) -> str:
    s = str(getattr(v, "value", v) or "").lower()
    if s in ("up", "down"):
        return s
    return "neutral"


def _dir_zh(v: Any) -> str:
    return _DIR_ZH.get(_dir(v), "震荡")


def _freq_key(freq: Any) -> str:
    v = getattr(freq, "value", freq)
    if isinstance(v, (tuple, list)):
        v = v[0] if v else ""
    s = str(v or "")
    if s in _FREQ_ZH:
        return s
    if s in ("D", "W", "M"):
        return {"D": "1d", "W": "1w", "M": "1M"}[s]
    return s


def _freq_zh(freq: Any) -> str:
    return _FREQ_ZH.get(_freq_key(freq), str(getattr(freq, "value", freq) or "—"))


def _to_dict(obj: Any) -> Dict[str, Any]:
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return obj
    try:
        d = to_dict_safe(obj)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _dt_str(dt: Any, intraday: bool = False) -> str:
    if dt is None:
        return ""
    if isinstance(dt, datetime):
        if dt.hour or dt.minute:
            if (dt.hour, dt.minute) not in ((0, 0), (15, 0), (23, 59)):
                return dt.strftime("%Y-%m-%d %H:%M")
        return dt.strftime("%Y-%m-%d")
    if isinstance(dt, date):
        return dt.strftime("%Y-%m-%d")
    s = str(dt)
    return s[:16] if intraday else s[:10]


def _short_dt(dt: Any) -> str:
    s = _dt_str(dt)
    if len(s) >= 10:
        # 跨年日期显示完整年份（如 2025-11-21），避免被误读为当年/未来日期
        head = s[:10] if s[:4] != str(date.today().year) else s[5:10]
        return head + (" " + s[11:16] if len(s) > 10 else "")
    return s


def _as_zh(d: str) -> str:
    return "上涨" if d == "up" else ("下跌" if d == "down" else "震荡")


def _sig_level_zh(score: float) -> str:
    if score >= 70:
        return "强"
    if score >= 55:
        return "较强"
    if score >= 40:
        return "中等"
    if score >= 25:
        return "偏弱"
    return "弱"


def _clamp(v: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, v))


def _build_report(ctx: Any) -> Any:
    """惰性构建 report（避免与 analyzer 循环导入）。"""
    try:
        from .analyzer import StockAnalyzer

        return StockAnalyzer().analyze_context(ctx)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# ctx 序列归一化
# ---------------------------------------------------------------------------


def _normalize_ctxs(ctxs: Optional[Sequence[Any]], reports: Optional[Sequence[Any]] = None) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    reps = list(reports) if reports else []
    for i, item in enumerate(ctxs or []):
        label: Optional[str] = None
        ctx: Any = item
        rep: Any = None
        if isinstance(item, dict):
            ctx = item.get("ctx") or item.get("context")
            label = item.get("label") or item.get("freq")
            rep = item.get("report")
        elif isinstance(item, (tuple, list)) and len(item) >= 2:
            label, ctx = item[0], item[1]
            if len(item) >= 3:
                rep = item[2]
        if ctx is None:
            continue
        if rep is None and i < len(reps):
            rep = reps[i]
        key = _freq_key(getattr(ctx, "freq", label or ""))
        out.append(
            {
                "ctx": ctx,
                "report": rep,
                "key": key,
                "label": _FREQ_ZH.get(key, str(label or key)),
            }
        )
    return out


def _sort_ctxs(items: List[Dict[str, Any]], order: Dict[str, int]) -> List[Dict[str, Any]]:
    def _rank(it: Dict[str, Any]) -> int:
        return order.get(it.get("key", ""), 0)

    return sorted(items, key=_rank, reverse=True)


# ---------------------------------------------------------------------------
# 结构提取（单级别 ctx -> 简洁结构 dict）
# ---------------------------------------------------------------------------


def _bi_dict(b: Any) -> Optional[Dict[str, Any]]:
    if b is None:
        return None
    try:
        bd = getattr(b, "begin_raw", None)
        ed = getattr(b, "end_raw", None)
        return {
            "idx": _i(getattr(b, "idx", None)),
            "direction": _dir(getattr(b, "direction", None)),
            "begin_dt": _dt_str(getattr(bd, "dt", None)),
            "begin": _r(getattr(b, "begin_val", None)),
            "end_dt": _dt_str(getattr(ed, "dt", None)),
            "end": _r(getattr(b, "end_val", None)),
            "is_sure": bool(getattr(b, "is_sure", False)),
        }
    except Exception:
        return None


def _seg_dict(s: Any) -> Optional[Dict[str, Any]]:
    if s is None:
        return None
    try:
        bd = getattr(s, "begin_raw", None)
        ed = getattr(s, "end_raw", None)
        return {
            "idx": _i(getattr(s, "idx", None)),
            "direction": _dir(getattr(s, "direction", None)),
            "begin_dt": _dt_str(getattr(bd, "dt", None)),
            "begin": _r(getattr(s, "begin_val", None)),
            "end_dt": _dt_str(getattr(ed, "dt", None)),
            "end": _r(getattr(s, "end_val", None)),
            "is_sure": bool(getattr(s, "is_sure", False)),
        }
    except Exception:
        return None


def _zs_dict(z: Any) -> Optional[Dict[str, Any]]:
    if z is None:
        return None
    try:
        return {
            "idx": _i(getattr(z, "idx", None)),
            "zd": _r(getattr(z, "zd", None)),
            "zg": _r(getattr(z, "zg", None)),
            "dd": _r(getattr(z, "dd", None)),
            "gg": _r(getattr(z, "gg", None)),
            "sdt": _dt_str(getattr(z, "sdt", None)),
            "edt": _dt_str(getattr(z, "edt", None)),
            "is_sure": bool(getattr(z, "is_sure", False)),
            "lines": _i(getattr(z, "line_count", None)),
        }
    except Exception:
        return None


def _ubi_dict(ctx: Any, last_bi: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    u = getattr(ctx, "ubi", None)
    if u is None:
        return None
    d = _dir(getattr(u, "direction", None))
    if d not in ("up", "down"):
        return None
    # 未完成笔起点：若最后一条笔已确认 → 从该笔终点开始新笔；否则为同一笔延伸
    if last_bi and last_bi.get("is_sure"):
        start = last_bi.get("end")
        start_dt = last_bi.get("end_dt")
    elif last_bi:
        start = last_bi.get("begin")
        start_dt = last_bi.get("begin_dt")
    else:
        start = None
        start_dt = None
    return {
        "direction": d,
        "direction_zh": _dir_zh(d),
        "begin": start,
        "begin_dt": start_dt,
        "high": _r(getattr(u, "high", None)),
        "low": _r(getattr(u, "low", None)),
    }


def _swing_points(
    bis: List[Any],
    ubi: Optional[Dict[str, Any]],
    price: Optional[float] = None,
    raw_bars: Optional[Sequence[Any]] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """最近若干笔的笔低点 / 笔高点。

    price 给定（且 > 0）时只保留位于现价下方/上方的点：低点仅保留 < 现价（支撑/失效位），
    高点仅保留 > 现价（压力/目标），避免历史高位低点混入当前防守位。
    raw_bars 给定时，未完成笔高/低点的日期取“创出该极值的那根 K 线日期”（而不是笔起点日期）。
    """
    lows: List[Dict[str, Any]] = []
    highs: List[Dict[str, Any]] = []

    def _extreme_dt(v: Optional[float], is_low: bool) -> str:
        if raw_bars and v is not None:
            key = "low" if is_low else "high"
            for b in reversed(list(raw_bars)[-60:]):
                bv = _f(getattr(b, key, None))
                if bv is not None and abs(bv - v) <= 0.006:
                    return _dt_str(getattr(b, "dt", ""))
        return ""

    for b in reversed(bis[-10:]):
        bd = _bi_dict(b)
        if not bd:
            continue
        if bd["direction"] == "down":
            lows.append({"price": bd["end"], "dt": bd["end_dt"], "kind": "bi", "idx": bd["idx"], "sure": bd["is_sure"]})
            highs.append({"price": bd["begin"], "dt": bd["begin_dt"], "kind": "bi", "idx": bd["idx"], "sure": bd["is_sure"]})
        elif bd["direction"] == "up":
            lows.append({"price": bd["begin"], "dt": bd["begin_dt"], "kind": "bi", "idx": bd["idx"], "sure": bd["is_sure"]})
            highs.append({"price": bd["end"], "dt": bd["end_dt"], "kind": "bi", "idx": bd["idx"], "sure": bd["is_sure"]})
    if ubi:
        if ubi.get("high") is not None:
            highs.append(
                {
                    "price": ubi["high"],
                    "dt": _extreme_dt(ubi["high"], False) or ubi.get("begin_dt") or "",
                    "kind": "ubi_high",
                    "idx": None,
                    "sure": False,
                }
            )
        if ubi.get("low") is not None:
            lows.append(
                {
                    "price": ubi["low"],
                    "dt": _extreme_dt(ubi["low"], True) or ubi.get("begin_dt") or "",
                    "kind": "ubi_low",
                    "idx": None,
                    "sure": False,
                }
            )

    def _dedupe(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        seen: set = set()
        for it in items:
            p = it.get("price")
            if p is None:
                continue
            k = round(p, 2)
            if k in seen:
                continue
            seen.add(k)
            out.append(it)
        return out

    lows = _dedupe(lows)
    highs = _dedupe(highs)
    if price is not None and float(price) > 0:
        p = float(price)
        lows = [x for x in lows if float(x["price"]) < p]
        highs = [x for x in highs if float(x["price"]) > p]

    def _tkey(x: Dict[str, Any]) -> str:
        s = str(x.get("dt") or "")
        return s[:16] if len(s) > 10 else s[:10]

    # 低点按时间倒序（最近优先，供失效位/防守位/硬止损使用）；
    # 高点按价格升序（最近上方压力优先，供失效位/目标/压力使用）
    lows.sort(key=_tkey, reverse=True)
    highs.sort(key=lambda x: x.get("price") or 0)
    return lows, highs


def _structure(ctx: Any, report: Any, role: str = "parent") -> Dict[str, Any]:
    """把一个级别的 ctx/report 提炼为结构 dict。"""
    price = _f(_get(report, "current_price")) or _f(getattr(ctx, "close", None)) or 0.0
    raw_bars = list(getattr(ctx, "raw_bars", None) or [])
    bis = list(getattr(ctx, "bis", None) or [])
    segs = list(getattr(ctx, "segs", None) or [])
    last_bi = _bi_dict(bis[-1]) if bis else None
    last_seg = _seg_dict(segs[-1]) if segs else None
    ubi = _ubi_dict(ctx, last_bi)
    zs = _zs_dict(getattr(ctx, "active_zs", None))
    lows, highs = _swing_points(bis, ubi, price=price, raw_bars=raw_bars)
    # 近 3 日低点：上升笔延伸/远笔低点时作为“近端防守位”（短线减仓），避免防守位距现价 -30% 以上
    # 近端低点（持仓防守用）：优先近 3 日、其次近 5 日中，位于现价下方 1.5%~10% 的最低点；
    # 过近（当日低点/日内波动）或过远（-10% 以上）都不作为防守位。
    _near_low: Optional[float] = None
    _near_low_dt = ""
    if raw_bars and price is not None and price > 0:
        for _win in (3, 5):
            _tail: List[Tuple[float, str]] = []
            for _b in raw_bars[-_win:]:
                _lv = _f(getattr(_b, "low", None))
                if _lv is not None and price * 0.90 <= _lv < price * 0.985:
                    _tail.append((_lv, _dt_str(getattr(_b, "dt", ""))))
            if _tail:
                _near_low, _near_low_dt = min(_tail, key=lambda x: x[0])
                break

    st = _to_dict(_get(report, "structure_type"))
    pos = _to_dict(_get(report, "position"))
    lr = _to_dict(_get(report, "lesson_rules"))
    return {
        "role": role,
        "freq_key": _freq_key(getattr(ctx, "freq", "")),
        "freq_zh": _freq_zh(getattr(ctx, "freq", "")),
        "price": price,
        "as_of": str(_get(report, "as_of") or getattr(ctx, "as_of", "") or ""),
        "bars": len(raw_bars),
        "start_dt": _dt_str(raw_bars[0].dt) if raw_bars else "",
        "last_dt": _dt_str(raw_bars[-1].dt) if raw_bars else "",
        "bi": last_bi,
        "ubi": ubi,
        "seg": last_seg,
        "zs": zs,
        "bi_state": _to_dict(st.get("bi_state")),
        "fx_summary": str(st.get("last_fx_summary") or ""),
        "regime": str(st.get("regime") or ""),
        "regime_zh": str(st.get("regime_zh") or ""),
        "zs_relation": str(st.get("zs_relation") or ""),
        "divergence": _to_dict(st.get("divergence_evolution")),
        "zhongyin": _to_dict(st.get("zhongyin_state")),
        "trend_formation": _to_dict(lr.get("trend_formation")),
        "bottom_top": _to_dict(lr.get("bottom_top")),
        "ma_rotation": _to_dict(lr.get("ma_rotation")),
        "position": pos,
        "recent_lows": lows,
        "recent_highs": highs,
        "near_low": _near_low,
        "near_low_dt": _near_low_dt,
    }


def _zone_of(price: float, zs: Optional[Dict[str, Any]]) -> Tuple[str, str]:
    if not zs:
        return "unknown", "无有效中枢"
    zd, zg, dd, gg = zs.get("zd"), zs.get("zg"), zs.get("dd"), zs.get("gg")
    if zd is None or zg is None:
        return "unknown", "无有效中枢"
    if gg is not None and price > gg:
        return "above_gg", f"中枢上方（GG {_px(gg)} 之上，离开段）"
    if price > zg:
        return "above_zg", f"中枢上方（ZG {_px(zg)} 与 GG {_px(gg)} 之间）"
    if dd is not None and price < dd:
        return "below_dd", f"中枢下方（DD {_px(dd)} 之下）"
    if price < zd:
        return "below_zd", f"中枢下方（ZD {_px(zd)} 之下）"
    return "in_zs", f"中枢区间内（[{_px(zd)}, {_px(zg)}]）"


# ---------------------------------------------------------------------------
# 信号扫描（区分近端 / 陈旧）
# ---------------------------------------------------------------------------


def _scan_signals(ctx: Any, max_bars: int = 12, stale_bars: int = 60) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "bull_recent": [], "bear_recent": [], "structure_recent": [],
        "bsp_buy_recent": [], "bsp_sell_recent": [],
        "bull_all": [], "bear_all": [],
        "stale_buy_bsp": 0, "stale_sell_bsp": 0,
        "total": 0,
    }
    try:
        from .signals import collect_signals
    except Exception:
        collect_signals = None  # type: ignore
    sigs: List[Any] = []
    if collect_signals is not None:
        try:
            sigs = list(collect_signals(ctx) or [])
        except Exception:
            sigs = []
    for s in sigs:
        code = str(getattr(s, "code", "") or "")
        name = str(getattr(s, "name", "") or code)
        direction = str(getattr(s, "direction", "") or "").lower()
        ago = _i(getattr(s, "bars_ago", None), 0) or 0
        anchor = _r(getattr(s, "price_anchor", None))
        conf = str(getattr(s, "confidence", "") or "")
        desc = str(getattr(s, "description", "") or "")
        is_bsp = (
            code.startswith("chan_bsp")
            or code.startswith("chan_seg_bsp")
            or "second_bs" in code
            or "first_bs" in code
            or "third_bs" in code
        )
        rec = {
            "code": code,
            "name": name,
            "direction": direction,
            "score": _r(getattr(s, "score", 0), 1) or 0.0,
            "bars_ago": ago,
            "anchor": anchor,
            "confidence": conf,
            "text": desc,
            "is_bsp": is_bsp,
            "is_structure": code.startswith("structure_"),
        }
        out["total"] += 1
        if is_bsp and ago > stale_bars:
            if direction == "bullish":
                out["stale_buy_bsp"] += 1
            elif direction == "bearish":
                out["stale_sell_bsp"] += 1
            continue
        if ago > max_bars:
            continue
        if rec["is_structure"]:
            out["structure_recent"].append(rec)
            continue
        if direction == "bullish":
            out["bull_recent"].append(rec)
            if is_bsp:
                out["bsp_buy_recent"].append(rec)
        elif direction == "bearish":
            out["bear_recent"].append(rec)
            if is_bsp:
                out["bsp_sell_recent"].append(rec)
    out["bull_recent"].sort(key=lambda x: (-x["score"], x["bars_ago"]))
    out["bear_recent"].sort(key=lambda x: (-x["score"], x["bars_ago"]))
    return out


# ---------------------------------------------------------------------------
# 级别信息（子级确认 / 周月辅助）
# ---------------------------------------------------------------------------


def _event_recent(ev: Any, n: int) -> bool:
    if not isinstance(ev, dict) or not ev:
        return False
    if ev.get("stale") is True:
        return False
    if ev.get("completed") is False and ev.get("status") not in ("completed", "active", "forming", "进行中", "构造中"):
        return False
    ago = _i(ev.get("bars_ago"), 999)
    return ago is not None and ago <= n


def _cname(primary: Optional[Dict[str, Any]], default: str = "日线") -> str:
    """子级显示名（中文，如“60分钟”）；无子级时回落到“日线”。"""
    if not primary:
        return default
    return str(primary.get("freq_zh") or primary.get("freq") or default)


def _child_info(item: Dict[str, Any], price: float, role: str) -> Dict[str, Any]:
    cctx = item["ctx"]
    crep = item["report"]
    if crep is None:
        crep = _build_report(cctx)
    st = _structure(cctx, crep, role="child")
    sig = _scan_signals(cctx, max_bars=12, stale_bars=60)
    cprice = _f(st.get("price"), price) or price
    zs = st.get("zs")
    zd = _f(zs.get("zd")) if zs else None
    zg = _f(zs.get("zg")) if zs else None
    bi = st.get("bi") or {}
    ubi = st.get("ubi") or {}
    seg = st.get("seg") or {}
    bi_state = st.get("bi_state") or {}
    div = st.get("divergence") or {}
    bt = st.get("bottom_top") or {}

    buy_sig = sig["bsp_buy_recent"]
    sell_sig = sig["bsp_sell_recent"]
    div_buy = (
        div.get("bsp_direction") == "buy"
        and not div.get("stale", True)
        and (_i(div.get("bars_since_bsp"), 999) or 999) <= 10
    )
    div_sell = (
        div.get("bsp_direction") == "sell"
        and not div.get("stale", True)
        and (_i(div.get("bars_since_bsp"), 999) or 999) <= 10
    )
    bottom_recent = _event_recent(bt.get("bottom"), 12)
    top_recent = _event_recent(bt.get("top"), 10)

    # 最新笔方向与位置
    last_dir = ubi.get("direction") or bi.get("direction") or seg.get("direction") or "neutral"
    if seg.get("direction") == "down" and not seg.get("is_sure", False):
        trend = "down" if (last_dir != "up" or (zd is not None and cprice < zd)) else "neutral"
    elif seg.get("direction") == "up":
        trend = "up" if (last_dir == "up" or (zg is not None and cprice > zg)) else "down"
    else:
        trend = "down" if last_dir == "down" else ("up" if last_dir == "up" else "neutral")

    # 确认判定：买点/底背驰/底构造 → confirm；卖点/顶背驰/顶分型后转空 → against；
    # 向下笔延伸或无信号 → not_yet（顶构造本身不等于子级转空，需结合当前笔方向）
    fzh = st["freq_zh"]
    confirm = "not_yet"
    basis: List[str] = []
    bi_txt = ""
    if bi.get("direction") and bi.get("begin") is not None and bi.get("end") is not None:
        bi_txt = f"{_short_dt(bi.get('begin_dt'))} {_px(bi.get('begin'))}→{_short_dt(bi.get('end_dt'))} {_px(bi.get('end'))} {_dir_zh(bi.get('direction'))}笔"
        if not bi.get("is_sure"):
            bi_txt += "（未确认）"
    state_zh = bi_state.get("state_zh") or ""
    if buy_sig:
        confirm = "confirm"
        s0 = buy_sig[0]
        basis.append(f"{s0['name']}（{_px(s0['anchor'])}，{s0['bars_ago']} 根前）")
        confirm_zh = f"已确认止跌（{s0['name']}，{s0['bars_ago']} 根前）"
    elif div_buy or bottom_recent:
        confirm = "confirm"
        basis.append("底背驰/底构造")
        confirm_zh = "已确认止跌（底背驰/底构造）"
    elif sell_sig or div_sell:
        confirm = "against"
        s0 = (sell_sig[0] if sell_sig else None) or {}
        why = s0.get("name") or ("顶背驰" if div_sell else "顶构造")
        basis.append(f"出现卖点/顶背驰：{why}")
        confirm_zh = f"仍偏空（{why}）"
    elif top_recent and ubi.get("direction") == "up":
        confirm = "against"
        basis.append("顶分型后回落")
        confirm_zh = "仍偏空（顶分型后回落）"
    elif ubi.get("direction") == "up" and (zg is None or cprice > zg):
        confirm = "confirm"
        basis.append(f"向上笔（{_px(ubi.get('begin'))}→{_px(ubi.get('high'))}）站上中枢上沿")
        confirm_zh = "已确认止跌（向上笔站上中枢上沿）"
    else:
        confirm = "not_yet"
        bits = [b for b in [bi_txt, state_zh, "无底背驰/买点"] if b]
        basis.append("；".join(bits[:2]) + "；无底背驰/买点")
        confirm_zh = "尚未确认止跌（向下笔延伸中）" if (ubi.get("direction") == "down" or bi.get("direction") == "down") else "尚未确认止跌"

    # 文本
    if confirm == "confirm":
        if buy_sig:
            s0 = buy_sig[0]
            text = f"{fzh} 出现{s0['name']}（{_px(s0['anchor'])}，{s0['bars_ago']} 根前），当前向上笔 → 初步确认止跌"
        elif div_buy or bottom_recent:
            text = f"{fzh} 底背驰/底构造出现 → 确认止跌"
        else:
            text = f"{fzh} 向上笔站上中枢上沿 {_px(zg)} → 确认止跌"
    elif confirm == "against":
        why = (sell_sig[0]["name"] if sell_sig else ("顶背驰" if div_sell else "顶分型后回落"))
        text = f"{fzh} 出现{why} → 仍偏空"
    else:
        parts = [p for p in [bi_txt, state_zh] if p]
        text = f"{fzh} " + "，".join(parts) + "；无底背驰/买点 → 尚未确认止跌" if parts else f"{fzh} 无底背驰/买点 → 尚未确认止跌"

    label = f"{st['freq_zh']}·{_as_zh(trend)}"
    if seg.get("direction"):
        label += f"（最新段{_dir_zh(seg.get('direction'))}{'确认' if seg.get('is_sure') else '未确认'}）"
    return {
        "freq": st["freq_key"],
        "freq_zh": st["freq_zh"],
        "freq_key": st["freq_key"],
        "bars": st["bars"],
        "start": st["start_dt"],
        "end": st["last_dt"],
        "role": role,
        "price": cprice,
        "as_of": st["as_of"],
        "trend": trend,
        "trend_zh": _as_zh(trend),
        "label": label,
        "text": text,
        "confirm": confirm,
        "confirm_zh": confirm_zh,
        "basis": basis,
        "latest_bi": bi,
        "ubi": ubi,
        "seg": seg,
        "zs": zs,
        "bsp": buy_sig + sell_sig,
        "signal_buy": [s for s in sig["bull_recent"] if not s["is_structure"]][:3],
        "signal_sell": [s for s in sig["bear_recent"] if not s["is_structure"]][:3],
        "bi_state": bi_state,
        "divergence": div,
    }


def _aux_info(item: Dict[str, Any], price: float) -> Dict[str, Any]:
    cctx = item["ctx"]
    st = _structure(cctx, None, role="aux")
    seg = st.get("seg") or {}
    zs = st.get("zs")
    key = st["freq_key"]
    fzh = st["freq_zh"]
    cprice = price or st["price"]
    parts: List[str] = []
    trend = "neutral"
    bias = "neutral"
    if seg.get("direction"):
        trend = seg["direction"]
        d = _dir_zh(seg["direction"])
        action = "上涨段" if seg["direction"] == "up" else "下跌段"
        sure = "已确认" if seg.get("is_sure") else "未确认"
        end_txt = "" if seg.get("is_sure") else "结束"
        parts.append(f"{_short_dt(seg.get('begin_dt'))} {_px(seg.get('begin'))}→{_short_dt(seg.get('end_dt'))} {_px(seg.get('end'))} {action}（{sure}{end_txt}）")
        if seg["direction"] == "down" and not seg.get("is_sure"):
            bias = "bearish"
        elif seg["direction"] == "up" and seg.get("is_sure"):
            bias = "bullish"
    if zs:
        zd, zg, dd, gg = zs.get("zd"), zs.get("zg"), zs.get("dd"), zs.get("gg")
        zone, zone_zh = _zone_of(cprice, zs)
        parts.append(f"现价 {_px(cprice)} 位于{zone_zh}")
        if zone in ("below_zd", "below_dd"):
            bias = "bearish"
        elif zone in ("above_zg", "above_gg"):
            if bias == "neutral":
                bias = "bullish"
        elif zone == "in_zs":
            zz = ((zd or 0) + (zg or 0)) / 2.0
            if zz and cprice < zz:
                bias = "bearish" if bias != "bullish" else "neutral"
                parts.append(f"（中枢中轴 {_px(round(zz, 2))} 下方，偏弱）")
            elif zz:
                parts.append(f"（中枢中轴 {_px(round(zz, 2))} 上方，偏强）")
    if not parts:
        parts.append(f"现价 {_px(cprice)}")
    text = f"{fzh}：" + "；".join(parts) + "。"
    if bias == "bearish":
        text += "大级别偏弱，反弹不宜重仓。"
    elif bias == "bullish":
        text += "大级别偏多，可提高仓位上限。"
    else:
        text += "大级别震荡，按结构轻仓参与。"
    return {
        "freq": fzh,
        "freq_key": key,
        "bars": st["bars"],
        "trend": trend,
        "trend_zh": _as_zh(trend),
        "bias": bias,
        "bias_zh": {"bearish": "偏空", "bullish": "偏多", "neutral": "中性"}.get(bias, "中性"),
        "text": text,
        "zs": zs,
        "seg": seg,
        "price": cprice,
    }


# ---------------------------------------------------------------------------
# 关键价位
# ---------------------------------------------------------------------------


def _dedupe_levels(cands: List[Tuple[float, str, str]], tol: float = 0.004) -> List[Tuple[float, str, str]]:
    out: List[Tuple[float, str, str]] = []
    for price, name, source in cands:
        if price is None:
            continue
        dup = False
        for op, _, _ in out:
            if abs(op - price) / max(abs(price), 1e-6) < tol:
                dup = True
                break
        if not dup:
            out.append((price, name, source))
    return out


def _build_levels(
    st: Dict[str, Any],
    report: Any,
    children: List[Dict[str, Any]],
    auxes: List[Dict[str, Any]],
    price: float,
    phase: str,
) -> Dict[str, Any]:
    cands: List[Tuple[float, str, str]] = []
    zs = st.get("zs")
    seg = st.get("seg")
    if zs:
        idx = zs.get("idx")
        if zs.get("gg") is not None:
            cands.append((zs["gg"], f"日线中枢 #{idx} GG", "日线"))
        if zs.get("zg") is not None:
            cands.append((zs["zg"], f"日线中枢 #{idx} ZG", "日线"))
        if zs.get("zd") is not None:
            cands.append((zs["zd"], f"日线中枢 #{idx} ZD", "日线"))
        if zs.get("dd") is not None:
            cands.append((zs["dd"], f"日线中枢 #{idx} DD", "日线"))
    for p in (st.get("recent_lows") or [])[:4]:
        if p.get("price") is None:
            continue
        kind = p.get("kind")
        label = f"{_short_dt(p.get('dt'))} 日线笔低点" if kind == "bi" else f"{_short_dt(p.get('dt'))} 未完成笔低点"
        if not p.get("sure", True) and kind == "bi":
            label += "（未确认）"
        cands.append((p["price"], label, "日线"))
    for p in (st.get("recent_highs") or [])[:4]:
        if p.get("price") is None:
            continue
        kind = p.get("kind")
        label = f"{_short_dt(p.get('dt'))} 日线笔高点" if kind == "bi" else f"{_short_dt(p.get('dt'))} 反弹高点"
        cands.append((p["price"], label, "日线"))
    if seg:
        if seg.get("begin") is not None:
            cands.append((seg["begin"], f"{_short_dt(seg.get('begin_dt'))} 日线线段起点", "日线"))
        if seg.get("end") is not None:
            cands.append((seg["end"], f"{_short_dt(seg.get('end_dt'))} 日线线段终点", "日线"))
    pos = st.get("position") or {}
    for z in (pos.get("support_zones") or [])[:3]:
        p = _f(z.get("price"))
        if p is not None:
            src = "、".join((z.get("sources") or ["成本/分型"])[:2])
            cands.append((p, f"{src}（日线 SR）", "日线"))
    for z in (pos.get("resistance_zones") or [])[:3]:
        p = _f(z.get("price"))
        if p is not None:
            src = "、".join((z.get("sources") or ["成本/分型"])[:2])
            cands.append((p, f"{src}（日线 SR）", "日线"))
    # 子级中枢边界（只用于确认，作为补充压力/支撑）
    for c in children[:2]:
        czs = c.get("zs")
        if czs:
            for k, nm in (("zd", "下沿"), ("zg", "上沿")):
                p = czs.get(k)
                if p is not None:
                    cands.append((p, f"{c['freq']}中枢 #{czs.get('idx')} {nm}", c["freq"]))
    # 周/月大级别关键位
    for a in auxes:
        azs = a.get("zs")
        if not azs:
            continue
        zd, zg = azs.get("zd"), azs.get("zg")
        if zd is not None:
            cands.append((zd, f"{a['freq']}中枢 #{azs.get('idx')} ZD", a["freq"]))
        if zg is not None:
            cands.append((zg, f"{a['freq']}中枢 #{azs.get('idx')} ZG", a["freq"]))
        aseg = a.get("seg") or {}
        if aseg.get("direction") == "down" and not aseg.get("is_sure") and aseg.get("end") is not None:
            cands.append((aseg["end"], f"{a['freq']}下跌段低点", a["freq"]))

    uniq = _dedupe_levels(cands)
    supports = []
    resistances = []
    # SR（成本/分型密集区）只保留距现价最近的一个，其余位置以结构位（中枢/笔/段）为主
    sr_used = {"support": False, "resistance": False}
    for p, name, src in uniq:
        dist = _pct(p, price)
        is_sr = "SR" in name
        if p <= price * 1.002:
            if is_sr:
                if sr_used["support"]:
                    continue
                sr_used["support"] = True
            supports.append({"price": _r(p), "name": name, "source": src, "distance_pct": dist})
        else:
            if is_sr:
                if sr_used["resistance"]:
                    continue
                sr_used["resistance"] = True
            resistances.append({"price": _r(p), "name": name, "source": src, "distance_pct": dist})
    supports.sort(key=lambda x: (x["price"] or 0), reverse=True)
    resistances.sort(key=lambda x: (x["price"] or 0))

    # 失效位：上升/底部/震荡 → 最近下方关键低点；下跌/反弹 → 最近上方反弹高点
    inval: Dict[str, Any] = {}
    ups = [p for p in (st.get("recent_lows") or []) if p.get("price") is not None and p["price"] < price * 0.985]
    ups = [p for p in ups if p.get("price") is not None]
    if phase in ("downtrend", "downtrend_bounce", "topping"):
        highs = [p for p in (st.get("recent_highs") or []) if p.get("price") is not None and p["price"] > price * 1.005]
        if highs:
            h = highs[0]
            inval = {
                "price": _r(h["price"]),
                "name": f"{_short_dt(h.get('dt'))} 反弹高点",
                "text": f"收盘站上 {_px(h['price'])}（{_short_dt(h.get('dt'))} 反弹高点）→ 下跌/调整结束，空仓可重新评估，持仓可继续持有",
            }
    if not inval:
        if ups:
            lo = ups[0]
            nm = f"{_short_dt(lo.get('dt'))} 日线笔低点" if lo.get("kind") == "bi" else f"{_short_dt(lo.get('dt'))} 低点"
            inval = {
                "price": _r(lo["price"]),
                "name": nm,
                "text": f"收盘跌破 {_px(lo['price'])}（{nm}）→ 当前回调升级为日线下跌笔，空仓放弃本次买点，持仓减仓；再破下方前低则清仓",
            }
        elif zs and zs.get("zg") is not None and zs["zg"] < price:
            inval = {
                "price": _r(zs["zg"]),
                "name": f"日线中枢 #{zs.get('idx')} ZG",
                "text": f"收盘跌破 {_px(zs['zg'])}（中枢上沿）→ 回到中枢内，上升结构转弱",
            }
        elif zs and zs.get("zd") is not None:
            inval = {
                "price": _r(zs["zd"]),
                "name": f"日线中枢 #{zs.get('idx')} ZD",
                "text": f"收盘跌破 {_px(zs['zd'])}（中枢下沿）→ 结构转空",
            }

    # 防守位与硬止损（持仓用）
    downs = [p for p in ups if p.get("price") is not None]
    defend = None
    hard_stop = None
    # 近端低点（_structure 已按“现价下方 1.5%~10%”过滤）：作为上升笔延伸/远笔低点时的“近端防守位”
    _nl = _f(st.get("near_low"))
    _near_obj = None
    if _nl is not None:
        _near_obj = {
            "price": _nl,
            "dt": st.get("near_low_dt") or "",
            "kind": "near_low",
            "name": f"{_short_dt(st.get('near_low_dt'))} 日线近端低点",
        }
    if downs:
        d0 = downs[0]
        # 近端低点比最近笔低点更近时，优先以近端低点作为防守位（笔低点留给硬止损）
        if d0["price"] >= price * 0.88 and _near_obj is not None and _near_obj["price"] > d0["price"]:
            defend = _near_obj
        elif d0["price"] >= price * 0.88:
            defend = d0
            if len(downs) > 1 and downs[1]["price"] < d0["price"]:
                hard_stop = downs[1]
        elif zs and zs.get("zg") is not None and price * 0.85 <= zs["zg"] < price * 0.98:
            defend = {"price": zs["zg"], "dt": zs.get("edt") or "", "kind": "zs_zg"}
        elif zs and zs.get("zd") is not None and price * 0.85 <= zs["zd"] < price * 0.98:
            defend = {"price": zs["zd"], "dt": zs.get("edt") or "", "kind": "zs_zd"}
    elif zs and zs.get("zg") is not None and price * 0.85 <= zs["zg"] < price:
        defend = {"price": zs["zg"], "dt": zs.get("edt") or "", "kind": "zs_zg"}
    if defend is None and _near_obj is not None:
        defend = _near_obj
    # 近端低点比结构位（中枢上沿/笔低点等）更近时，用近端低点作为防守位（更贴近交易参考）
    if (
        defend is not None
        and _near_obj is not None
        and _near_obj["price"] > defend["price"]
        and _near_obj["price"] >= price * 0.90
    ):
        defend = _near_obj
    # 兜底：中枢远高于/低于现价（如 002104 现价 9.31 而 active_zs 22.61–24.05）时，
    # 用结构失效位作为防守，绝不把远高于现价的历史中枢当防守位。
    if defend is None and inval and inval.get("price") is not None and inval["price"] < price:
        defend = {"price": inval["price"], "dt": "", "name": inval.get("name") or "结构失效位", "kind": "inval"}
    if hard_stop is None and defend is not None:
        _d = defend["price"]
        cand = []
        # 硬止损只看防守位下方 15% 内的结构位，避免“守 9.87、清仓 7.12”这种跨度过大的组合
        if downs and downs[0]["price"] < _d and downs[0]["price"] >= _d * 0.85:
            cand.append(("bi", downs[0]["price"], f"{_short_dt(downs[0].get('dt'))} 日线笔低点"))
        if zs and zs.get("zd") is not None and _d * 0.85 <= zs["zd"] < _d:
            cand.append(("zs_zd", zs["zd"], f"日线中枢 #{zs.get('idx')} ZD"))
        if seg and seg.get("begin") is not None and _d * 0.85 <= seg["begin"] < _d:
            cand.append(("seg_begin", seg["begin"], f"{_short_dt(seg.get('begin_dt'))} 日线线段起点"))
        if cand:
            cand.sort(key=lambda x: x[1], reverse=True)
            hard_stop = {"price": cand[0][1], "dt": "", "kind": cand[0][0], "name": cand[0][2]}
        else:
            hard_stop = {"price": _d * 0.98, "dt": "", "kind": "defend_buf", "name": f"{defend.get('name') or '防守位'}下方 2%"}

    def _level_obj(x: Optional[Dict[str, Any]], default_name: str, kind: str) -> Dict[str, Any]:
        if not x or x.get("price") is None:
            return {"price": None, "name": default_name, "text": "", "kind": kind}
        p = _r(x["price"])
        nm = x.get("name")
        if not nm:
            if x.get("kind") == "bi":
                nm = f"{_short_dt(x.get('dt'))} 日线笔低点"
            elif x.get("kind") == "ubi_low":
                nm = f"{_short_dt(x.get('dt'))} 未完成笔低点"
            elif x.get("kind") == "zs_zg":
                nm = f"日线中枢 #{zs.get('idx') if zs else ''} ZG"
            elif x.get("kind") == "zs_zd":
                nm = f"日线中枢 #{zs.get('idx') if zs else ''} ZD"
            else:
                nm = default_name
        return {"price": p, "name": nm, "kind": kind}

    defend_obj = _level_obj(defend, "最近结构支撑", "defend")
    hard_obj = _level_obj(hard_stop, "结构硬止损", "hard_stop")
    if hard_obj.get("price") is not None and defend_obj.get("price") is not None and hard_obj["price"] >= defend_obj["price"]:
        hard_obj = {"price": None, "name": "结构硬止损", "text": "", "kind": "hard_stop"}
    if defend_obj.get("price") is not None:
        defend_obj["text"] = f"收盘跌破 {_px(defend_obj['price'])}（{defend_obj['name']}）→ 回调升级/结构转弱，减仓"
    if hard_obj.get("price") is not None:
        hard_obj["text"] = f"收盘跌破 {_px(hard_obj['price'])}（{hard_obj['name']}）→ 上升结构失败，清仓/止损"

    support_top = [s for s in supports if s["price"] is not None and s["price"] < price * 0.998][:5]
    resistance_top = [s for s in resistances if s["price"] is not None][:5]
    return {
        "supports": support_top,
        "resistances": resistance_top,
        "invalidation": inval,
        "defend": defend_obj,
        "hard_stop": hard_obj,
        "all_supports": supports,
        "all_resistances": resistances,
    }


# ---------------------------------------------------------------------------
# 阶段判定
# ---------------------------------------------------------------------------


def _classify_phase(
    st: Dict[str, Any],
    report: Any,
    price: float,
    recent: Dict[str, Any],
    children: List[Dict[str, Any]],
) -> Tuple[str, str]:
    seg = st.get("seg") or {}
    bi = st.get("bi") or {}
    ubi = st.get("ubi") or {}
    zs = st.get("zs") or {}
    bs = st.get("bi_state") or {}
    zd, zg, gg = _f(zs.get("zd")), _f(zs.get("zg")), _f(zs.get("gg"))
    seg_dir = seg.get("direction")
    seg_sure = bool(seg.get("is_sure"))
    seg_high = max([v for v in (seg.get("begin"), seg.get("end")) if v is not None], default=None)
    seg_low = min([v for v in (seg.get("begin"), seg.get("end")) if v is not None], default=None)
    bi_dir = bi.get("direction")
    ubi_dir = ubi.get("direction")
    bt = st.get("bottom_top") or {}
    bottom_recent = _event_recent(bt.get("bottom"), 30)
    top_recent = _event_recent(bt.get("top"), 15)
    buy_recent = recent.get("bsp_buy_recent") or []
    sell_recent = recent.get("bsp_sell_recent") or []
    div = st.get("divergence") or {}
    div_buy = (
        div.get("bsp_direction") == "buy"
        and not div.get("stale", True)
        and (_i(div.get("bars_since_bsp"), 999) or 999) <= 10
    )
    div_sell = (
        div.get("bsp_direction") == "sell"
        and not div.get("stale", True)
        and (_i(div.get("bars_since_bsp"), 999) or 999) <= 10
    )
    near_high = seg_high is not None and seg_high > 0 and price >= seg_high * 0.95
    top_signal = bool(sell_recent) or div_sell or (top_recent and bs.get("direction") == "up" and bs.get("phase") == 0)
    bottom_signal = bool(buy_recent) or div_buy

    # 1) 顶部构造 / 卖点
    if top_signal and (near_high or (zg is not None and price >= zg * 0.98)):
        return "topping", _PHASE_ZH["topping"]
    # 2) 底部构造进行中
    if (bottom_recent or bottom_signal) and (
        seg_dir in (None, "down") or (zd is not None and price <= zd * 1.06) or bottom_recent
    ):
        if not (seg_dir == "up" and price > (zg or 0) and not bottom_recent):
            return "bottoming", _PHASE_ZH["bottoming"]
    # 3) 下跌段
    if seg_dir == "down" and not seg_sure:
        in_bounce = (ubi_dir == "up" or bi_dir == "up") and (zd is None or price < zd)
        if in_bounce:
            return "downtrend_bounce", _PHASE_ZH["downtrend_bounce"]
        if zd is None or price < zd or (ubi_dir == "down" and bi_dir == "down"):
            return "downtrend", _PHASE_ZH["downtrend"]
        if zg is not None and zd <= price <= zg:
            return "consolidation", _PHASE_ZH["consolidation"]
    # 4) 上升段
    if seg_dir == "up":
        if zd is not None and price < zd:
            if seg_sure:
                return "downtrend", _PHASE_ZH["downtrend"]
        pullback = False
        if bi_dir == "down" and ubi_dir in (None, "down"):
            pullback = True
        elif ubi_dir == "up" and bs.get("direction") == "up" and _i(bs.get("phase"), 0) == 0:
            cur_high = _f(ubi.get("high")) or seg_high or price
            if cur_high and price <= cur_high * 0.975:
                pullback = True
        elif seg_high and price <= seg_high * 0.955:
            pullback = True
        if pullback:
            return "uptrend_pullback", _PHASE_ZH["uptrend_pullback"]
        return "uptrend", _PHASE_ZH["uptrend"]
    # 5) 中枢内震荡
    if zd is not None and zg is not None and zd <= price <= zg:
        return "consolidation", _PHASE_ZH["consolidation"]
    # 6) 下跌笔/段（无明确段）
    if bi_dir == "down" and ubi_dir == "down":
        if zd is not None and price < zd:
            return "downtrend", _PHASE_ZH["downtrend"]
        return "downtrend", _PHASE_ZH["downtrend"]
    # 7) 价格在中枢上方
    if zg is not None and price > zg:
        if bi_dir == "down" or ubi_dir == "down":
            return "uptrend_pullback", _PHASE_ZH["uptrend_pullback"]
        return "uptrend", _PHASE_ZH["uptrend"]
    if bottom_recent:
        return "bottoming", _PHASE_ZH["bottoming"]
    return "consolidation", _PHASE_ZH["consolidation"]


def _phase_trend(phase: str) -> str:
    if phase in ("uptrend", "uptrend_pullback", "topping"):
        return "up"
    if phase in ("downtrend", "downtrend_bounce", "bottoming"):
        return "down"
    return "neutral"


# ---------------------------------------------------------------------------
# 机会 / 风险要点
# ---------------------------------------------------------------------------


def _sig_point(rec: Dict[str, Any], source: str = "日线") -> Dict[str, Any]:
    return {
        "text": f"{rec['name']}（{rec['bars_ago']} 根前，锚定 {_px(rec.get('anchor'))}）",
        "source": source,
        "direction": rec.get("direction") or "warning",
    }


def _build_points(
    st: Dict[str, Any],
    report: Any,
    recent: Dict[str, Any],
    children: List[Dict[str, Any]],
    auxes: List[Dict[str, Any]],
    levels: Dict[str, Any],
    phase: str,
    price: float,
    for_holding: bool = False,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    opp: List[Dict[str, Any]] = []
    risk: List[Dict[str, Any]] = []
    seg = st.get("seg") or {}
    bi = st.get("bi") or {}
    ubi = st.get("ubi") or {}
    zs = st.get("zs") or {}
    bs = st.get("bi_state") or {}
    zd, zg, gg = _f(zs.get("zd")), _f(zs.get("zg")), _f(zs.get("gg"))
    inval = levels.get("invalidation") or {}
    inval_p = _f(inval.get("price"))
    supports = levels.get("supports") or []
    resistances = levels.get("resistances") or []
    primary = children[0] if children else None
    child_confirm = bool(primary and primary.get("confirm") == "confirm")
    child_not_yet = bool(primary and primary.get("confirm") == "not_yet")
    child_against = bool(primary and primary.get("confirm") == "against")
    aux_bear = [a for a in auxes if a.get("bias") == "bearish"]
    aux_bull = [a for a in auxes if a.get("bias") == "bullish"]
    bull_sig = [s for s in (recent.get("bull_recent") or []) if not s.get("is_bsp")]
    bear_sig = [s for s in (recent.get("bear_recent") or []) if not s.get("is_bsp")]
    buy_bsp = recent.get("bsp_buy_recent") or []
    sell_bsp = recent.get("bsp_sell_recent") or []
    div = st.get("divergence") or {}
    bt = st.get("bottom_top") or {}

    # ---------------- 机会 ----------------
    # 1) 日线结构
    if phase in ("uptrend", "uptrend_pullback", "bottoming"):
        if seg.get("direction") == "up" and seg.get("begin") is not None:
            opp.append({
                "text": f"日线 {_short_dt(seg.get('begin_dt'))} {_px(seg.get('begin'))}→{_px(seg.get('end'))} 向上段（未确认）未破 {_px(seg.get('begin'))}；回调低点 {_px(_f((st.get('recent_lows') or [{}])[0].get('price')))} 高于段起点，上升结构仍有效",
                "source": "日线", "direction": "bullish",
            })
        elif zs and zd is not None and price > zd:
            opp.append({"text": f"现价 {_px(price)} 在中枢 [{_px(zd)}, {_px(zg)}] 上方/内，结构未破 {_px(zd)}", "source": "日线", "direction": "bullish"})
    if phase == "uptrend_pullback" and gg is not None and price >= gg * 0.99:
        opp.append({"text": f"现价 {_px(price)} 回到中枢 GG {_px(gg)} 附近，仍属中枢上方强势区（离开段回抽）", "source": "日线", "direction": "bullish"})
    if phase == "uptrend_pullback" and seg.get("begin") is not None and seg.get("end") is not None and seg.get("direction") == "up":
        low_p = _f((st.get("recent_lows") or [{}])[0].get("price"))
        if low_p and seg.get("begin") is not None and low_p > seg["begin"]:
            opp.append({"text": f"回调低点 {_px(low_p)} 高于 10-28 段起点 {_px(seg['begin'])}（低点抬高），上升段内部结构未破坏", "source": "日线", "direction": "bullish"})
    # 2) 近端买点 / 形态
    for s in buy_bsp[:2]:
        opp.append({"text": f"日线近端买点：{s['name']}（{_px(s.get('anchor'))}，{s['bars_ago']} 根前，{s.get('confidence') or '—'}）", "source": "日线", "direction": "bullish"})
    for s in bull_sig[:4]:
        if s["score"] >= 45:
            opp.append(_sig_point(s, "日线"))
    # 3) 底分型 / 止跌迹象
    lows = st.get("recent_lows") or []
    if lows and phase in ("uptrend_pullback", "bottoming"):
        lo = lows[0]
        if lo.get("price") is not None and lo.get("price") > price * 0.85:
            opp.append({"text": f"{_short_dt(lo.get('dt'))} 低点 {_px(lo['price'])} 出现后反弹（{_short_dt(ubi.get('begin_dt'))} 起向上笔，高 {_px(ubi.get('high'))}），短线已有一轮止跌反抽", "source": "日线", "direction": "bullish"})
    # 4) 子级确认
    if child_confirm and primary:
        opp.append({"text": f"{primary['freq']}：{primary['text']}", "source": primary["freq"], "direction": "bullish"})
    for c in children[1:]:
        if c.get("confirm") == "confirm":
            opp.append({"text": f"{c['freq']}：{c['text']}", "source": c["freq"], "direction": "bullish"})
    # 5) 大级别多头
    for a in aux_bull[:1]:
        opp.append({"text": a["text"], "source": a["freq"], "direction": "bullish"})

    # ---------------- 风险 ----------------
    # 1) 反弹后回落 / 顶分型
    if bs.get("direction") == "up" and _i(bs.get("phase"), 0) == 0:
        risk.append({
            "text": f"日线向上笔顶分型构造中（{bs.get('last_fx') or '顶分型'} {_short_dt(bs.get('last_fx_dt'))}；{bs.get('state_zh') or ''}）；现价 {_px(price)} 自 {_px(ubi.get('high'))} 回落 {_pct(price, _f(ubi.get('high'))) or 0:.1f}%",
            "source": "日线", "direction": "warning",
        })
    elif bi.get("direction") == "down":
        risk.append({"text": f"最新日线笔向下（{_px(bi.get('begin'))}→{_px(bi.get('end'))}，{_short_dt(bi.get('end_dt'))}），回调仍在进行", "source": "日线", "direction": "bearish"})
    # 2) 反弹未过前高
    highs = [p for p in (st.get("recent_highs") or []) if p.get("price") is not None and p["price"] > price * 1.01]
    if highs:
        h0 = highs[0]
        risk.append({
            "text": f"上方 {_px(h0['price'])}（{_short_dt(h0.get('dt'))} {h0.get('kind') == 'ubi_high' and '反弹高点' or '笔高点'}）未突破前，反弹只按回调修复看待；前高 {_px((st.get('recent_highs') or [{}])[-1].get('price'))} 是更大压力",
            "source": "日线", "direction": "warning",
        })
    # 3) 近端卖点 / 顶背驰
    for s in sell_bsp[:2]:
        risk.append({"text": f"日线近端卖点：{s['name']}（{_px(s.get('anchor'))}，{s['bars_ago']} 根前）", "source": "日线", "direction": "bearish"})
    for s in bear_sig[:3]:
        if s["score"] >= 45:
            risk.append(_sig_point(s, "日线"))
    # 4) 子级未确认 / 转空
    if primary:
        if child_not_yet:
            risk.append({"text": f"{primary['freq']}：{primary['text']}", "source": primary["freq"], "direction": "bearish"})
        elif child_against:
            risk.append({"text": f"{primary['freq']}：{primary['text']}", "source": primary["freq"], "direction": "bearish"})
        if child_confirm:
            opp_ok = True  # 已在机会中
    # 5) 压力临近 / 追高
    near_res = [r for r in resistances if r.get("price") is not None and _f(r.get("distance_pct")) is not None and 0 < _f(r.get("distance_pct")) <= 2.5]
    if near_res:
        r0 = near_res[0]
        risk.append({"text": f"现价 {_px(price)} 距 {_px(r0['price'])}（{r0['name']}）仅 +{_f(r0.get('distance_pct')):.1f}%，追高空间有限、盈亏比差", "source": r0.get("source") or "日线", "direction": "warning"})
    # 6) 大级别偏空
    for a in aux_bear:
        risk.append({"text": a["text"], "source": a["freq"], "direction": "warning"})
    # 7) 线段未确认 / 失效位
    if seg.get("direction") == "up" and not seg.get("is_sure"):
        risk.append({"text": f"最新向上线段（{_short_dt(seg.get('begin_dt'))} {_px(seg.get('begin'))}→{_px(seg.get('end'))}）尚未确认，结构可能重画", "source": "日线", "direction": "warning"})
    if inval_p is not None and inval_p < price:
        risk.append({"text": f"失效位 {_px(inval_p)}（{inval.get('name')}）：收盘跌破则回调升级/结构转弱（距现价 {_pct(inval_p, price):.1f}%）", "source": "日线", "direction": "warning"})
    # 8) 持仓视角补充：成本/浮亏
    if for_holding and price < (ubi.get("high") or 0):
        risk.append({"text": f"若持仓成本在 {_px(price)} 上方（浮亏），反弹 {_px((resistances[1]['price'] if len(resistances) > 1 else (resistances[0]['price'] if resistances else None)) or price)} 附近应先减仓，不宜在 60m 未止跌时补仓摊低", "source": "日线", "direction": "warning"})

    # 去重 / 截断
    def _dedupe(items: List[Dict[str, Any]], limit: int = 6) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        seen: set = set()
        for it in items:
            key = (it.get("text") or "")[:28]
            if key in seen:
                continue
            seen.add(key)
            out.append(it)
            if len(out) >= limit:
                break
        return out

    return _dedupe(opp, 6), _dedupe(risk, 7)


# ---------------------------------------------------------------------------
# 空仓决策
# ---------------------------------------------------------------------------


def _score_level_zh(score: float) -> str:
    return _sig_level_zh(score)


def _build_empty(
    st: Dict[str, Any],
    report: Any,
    recent: Dict[str, Any],
    children: List[Dict[str, Any]],
    auxes: List[Dict[str, Any]],
    levels: Dict[str, Any],
    phase: str,
    phase_zh: str,
    price: float,
) -> Dict[str, Any]:
    seg = st.get("seg") or {}
    ubi = st.get("ubi") or {}
    zs = st.get("zs") or {}
    bs = st.get("bi_state") or {}
    zd, zg, gg = _f(zs.get("zd")), _f(zs.get("zg")), _f(zs.get("gg"))
    primary = children[0] if children else None
    child_confirm = bool(primary and primary.get("confirm") == "confirm")
    child_not_yet = bool(primary and primary.get("confirm") == "not_yet")
    child_against = bool(primary and primary.get("confirm") == "against")
    aux_bear = [a for a in auxes if a.get("bias") == "bearish"]
    cn = _cname(primary)
    week_low: Optional[float] = None
    has_week = False
    for _a in auxes:
        if str(_a.get("freq") or "").startswith("周"):
            has_week = True
            _s = _a.get("seg") or {}
            if _s.get("direction") == "down" and _s.get("end") is not None:
                week_low = _f(_s.get("end"))
    buy_bsp = recent.get("bsp_buy_recent") or []
    sell_bsp = recent.get("bsp_sell_recent") or []
    bull_sig = [s for s in (recent.get("bull_recent") or []) if not s.get("is_bsp")]
    bear_sig = [s for s in (recent.get("bear_recent") or []) if not s.get("is_bsp")]
    stale_buy = _i(recent.get("stale_buy_bsp"), 0) or 0
    stale_sell = _i(recent.get("stale_sell_bsp"), 0) or 0
    inval = levels.get("invalidation") or {}
    inval_p = _f(inval.get("price"))
    supports = levels.get("supports") or []
    resistances = levels.get("resistances") or []
    opp_report = _get(report, "opportunities")
    risk_report = _get(report, "risks")
    base_opp = _f(_get(opp_report, "score"), 0.0) or 0.0
    base_risk = _f(_get(risk_report, "score"), 0.0) or 0.0

    # ---- 机会分 / 风险分（陈旧信号剔除后叠加近端与结构）----
    opp = base_opp - min(20.0, 2.0 * stale_buy)
    if buy_bsp:
        opp += 10.0
    if [s for s in bull_sig if s["score"] >= 50 and s["bars_ago"] <= 10]:
        opp += 5.0
    if child_confirm:
        opp += 8.0
    if child_against:
        opp -= 5.0
    if phase in ("uptrend", "bottoming"):
        opp += 5.0
    elif phase == "uptrend_pullback":
        opp += 2.0
    elif phase in ("downtrend", "topping"):
        opp -= 15.0
    elif phase == "downtrend_bounce":
        opp -= 10.0
    for a in auxes:
        if a.get("bias") == "bullish":
            opp += 3.0

    risk = base_risk - min(12.0, 1.0 * stale_sell)
    if sell_bsp or (bs.get("direction") == "up" and _i(bs.get("phase"), 0) == 0 and phase == "topping"):
        risk += 10.0
    if child_not_yet:
        risk += 8.0
    if child_against:
        risk += 8.0
    for a in aux_bear:
        if a["freq"].startswith("周"):
            risk += 6.0
        else:
            risk += 4.0
    # 月线中枢内偏下 / 下方
    for a in auxes:
        if a["freq"].startswith("月"):
            z = a.get("zs") or {}
            if z.get("zd") is not None and z.get("zg") is not None:
                zz = (z["zd"] + z["zg"]) / 2.0
                if price < zz:
                    risk += 3.0
    near_res = [r for r in resistances if r.get("price") is not None and _f(r.get("distance_pct")) is not None and 0 < _f(r.get("distance_pct")) <= 2.5]
    if near_res:
        risk += 5.0
    if inval_p is not None and price < inval_p:
        risk += 15.0
    if seg.get("direction") == "up" and not seg.get("is_sure"):
        risk += 3.0
    if phase in ("downtrend", "downtrend_bounce", "topping"):
        risk += 10.0

    opp = round(_clamp(opp), 1)
    risk = round(_clamp(risk), 1)
    net = round(_clamp(opp - risk, -100.0, 100.0), 1)

    # ---- 入场区 / 止损 / 目标 / 盈亏比 ----
    entry_zone: List[float] = []
    stop_p: Optional[float] = None
    targets: List[Dict[str, Any]] = []
    mid: Optional[float] = None
    rr: Optional[float] = None
    active = phase not in ("downtrend", "downtrend_bounce", "topping")

    if active:
        _rl0 = _f((st.get("recent_lows") or [{}])[0].get("price"))
        if phase == "uptrend_pullback":
            lo_candidates = [x for x in [zg, _rl0] if x is not None and x < price * 0.99]
            nearest_lo = max(lo_candidates) if lo_candidates else None
            if nearest_lo is not None and (price - nearest_lo) / price <= 0.06:
                # 回踩低点就在现价附近：以它为回踩区下沿，止损放在低点下方
                entry_low = nearest_lo
                if price <= entry_low * 1.01:
                    entry_low = price * 0.985
                entry_high = min(price * 0.945, entry_low * 1.06)
                entry_high = max(entry_high, entry_low * 1.03)
                stop_base = _rl0 if (_rl0 is not None and _rl0 < entry_low) else entry_low
                stop_p = _r(stop_base * 0.979)
            else:
                # 最近结构低点距现价 >6%（如 002104 12-15：9.31 vs 7.42）：用现价下方 5% 作回踩区，
                # 止损取 max(现价*0.93, 失效位*0.98)，避免“回踩 20% 才买”与“止损在失效位上方”
                entry_low = price * 0.95
                entry_high = min(price * 0.945, entry_low * 1.06)
                entry_high = max(entry_high, entry_low * 1.03)
                stop_p = _r(max(price * 0.93, (inval_p * 0.98 if inval_p is not None else 0.0)))
                stop_p = min(stop_p, _r(entry_low * 0.98))
            entry_zone = [_r(entry_low), _r(entry_high)]
        elif phase == "uptrend":
            # 上升段中不追高：回踩区下沿限制在现价下方 8% 以内，避免出现 [7.42, 12.33] 这类超宽区间
            _cands = [x for x in [zg, _rl0] if x is not None and price * 0.92 <= x < price * 0.99]
            entry_low = max(_cands) if _cands else price * 0.95
            entry_high = _r(price * 1.01)
            entry_zone = [_r(entry_low), entry_high]
            stop_base = max(_rl0 or entry_low, price * 0.92)
            stop_p = _r(min(stop_base, entry_low) * 0.98)
        elif phase == "bottoming":
            lo_p = _f((st.get("recent_lows") or [{}])[0].get("price")) or price * 0.95
            entry_low = _r(max(lo_p, price * 0.96))
            entry_high = _r(min(price * 1.02, entry_low * 1.05))
            entry_zone = [entry_low, entry_high]
            stop_p = _r(lo_p * 0.97)
        else:  # consolidation / unknown
            if supports:
                s0 = supports[0]["price"]
                entry_low = _r(s0)
                entry_high = _r(s0 * 1.04)
                entry_zone = [entry_low, entry_high]
                stop_p = _r(s0 * 0.97)
            else:
                entry_zone = [_r(price * 0.95), _r(price * 0.98)]
                stop_p = _r(price * 0.92)
        if entry_zone and len(entry_zone) == 2 and all(v is not None for v in entry_zone):
            mid = _r((entry_zone[0] + entry_zone[1]) / 2.0)
        # 目标：优先结构压力位（反弹高点/笔高点/中枢/线段），且距入场中值 >= 5%；不足再补 SR 位
        struct_keys = ("反弹高点", "笔高点", "中枢", "线段", "前高")
        # 目标只取日线/周月级别阻力；子级（60m/30m/15m/5m/1m）中枢等只作子级确认位，不作为日线目标
        _sub_src = ("60m", "30m", "15m", "5m", "1m")
        pool = [
            r for r in (levels.get("all_resistances") or resistances)
            if r.get("price") is not None
            and str(r.get("source") or "") not in _sub_src
            and not any(f in str(r.get("name") or "") for f in _sub_src)
        ]
        # 目标上限：现价/入场中值 1.6 倍以内，避免把 002104 12-24 的 23.18/24.05 前高当中短线目标
        _t_cap = max(price, mid if mid is not None else price) * 1.6
        struct_targets = [
            r for r in pool
            if any(k in str(r.get("name") or "") for k in struct_keys)
            and mid is not None and mid * 1.05 < r["price"] <= _t_cap
        ]
        sr_targets = [
            r for r in pool
            if not any(k in str(r.get("name") or "") for k in struct_keys)
            and mid is not None and mid * 1.05 < r["price"] <= _t_cap
        ]
        # 目标按价格升序（近→远）；SR 只补在结构目标之后，避免把低于结构目标的近端小 SR 排到第一目标
        struct_targets.sort(key=lambda x: x["price"])
        sr_targets.sort(key=lambda x: x["price"])
        if struct_targets:
            _last_struct = struct_targets[-1]["price"]
            sr_targets = [r for r in sr_targets if r["price"] > _last_struct]
        seen_p: List[float] = []
        for r in struct_targets + sr_targets:
            p = _r(r["price"])
            if any(abs(p - o) / max(p, 1e-6) < 0.004 for o in seen_p):
                continue
            seen_p.append(p)
            targets.append({"price": p, "name": r.get("name") or "压力位", "pct": _pct(p, mid)})
            if len(targets) >= 3:
                break
        if not targets and mid is not None:
            targets.append({"price": _r(mid * 1.08), "name": "8% 目标", "pct": 8.0})
        if targets and mid is not None and stop_p is not None and mid > stop_p:
            rr = round((targets[0]["price"] - mid) / (mid - stop_p), 2)
    target1 = _f(targets[0]["price"]) if targets else None

    # ---- 结论映射 ----
    recent_buy = bool(buy_bsp)
    _div = st.get("divergence") or {}
    div_buy = (
        _div.get("bsp_direction") == "buy"
        and not _div.get("stale", True)
        and (_i(_div.get("bars_since_bsp"), 999) or 999) <= 10
    )
    # 现价高于入场区上沿 1% 以上 = 追高，不允许 buy_now；已跌破失效位也不能 buy_now
    in_entry = bool(
        entry_zone
        and entry_zone[1] is not None
        and price <= entry_zone[1] * 1.01
        and (inval_p is None or price > inval_p)
    )
    _sh = [v for v in (seg.get("begin"), seg.get("end")) if v is not None]
    seg_high = max(_sh) if _sh else None
    # 已涨到段高点 95% 以上：不追高（等回踩或突破确认）
    chase_high = bool(seg_high is not None and phase == "uptrend" and price >= seg_high * 0.95)
    # 关键位（“重新站上/站上 GG”）：active_zs 远离现价时（002104：现价 9.31 / ZG 24.05）改用近端结构阻力
    key_level: Optional[float] = None
    key_name = ""
    if zg is not None and price * 1.01 < zg <= price * 1.25:
        key_level, key_name = zg, "日线中枢 ZG"
    else:
        # 优先日线级结构阻力；子级压力（60m中枢上沿等）只作子级确认位，不作“日线结构重新站上”的目标
        _all_r = [
            r for r in (levels.get("all_resistances") or [])
            if r.get("price") is not None
            and r["price"] > price * 1.01
            and not any(f in str(r.get("name") or "") for f in ("60m", "30m", "15m", "5m", "1m"))
        ]
        _struct_r = [r for r in _all_r if any(k in str(r.get("name") or "") for k in ("笔高点", "反弹高点", "线段", "前高", "中枢"))]
        _pool_r = _struct_r or _all_r
        if _pool_r:
            _p0 = min(_pool_r, key=lambda r: r["price"])
            key_level, key_name = _f(_p0["price"]), str(_p0.get("name") or "上方结构位")
    if key_level is None and gg is not None and price * 1.01 < gg <= price * 1.25:
        key_level, key_name = gg, "日线中枢 GG"
    # 条件里的 GG：只有距现价 25% 以内才提（GG 27.40 vs 现价 12.21 时不能写“重新站上 27.40”）
    gg_ok = gg if (gg is not None and price * 1.01 < gg <= price * 1.25) else None
    reason = ""
    if phase in ("downtrend", "downtrend_bounce") and (div_buy or recent_buy or child_confirm):
        worth, verdict = "conditional", "wait_confirm"
        reason = f"处于{phase_zh}，但已出现{'底背驰' if div_buy else '近端买点/子级确认'}，等确认再轻仓，不抄底"
    elif phase in ("downtrend", "downtrend_bounce", "topping"):
        worth, verdict = "no", "avoid"
        reason = f"处于{phase_zh}，不买"
    elif net < -20:
        # 空仓回避只在「下跌/顶部结构」「近端有效卖点」「已跌破失效位」时给出；
        # 上升/回调/震荡里即使风险分占优，也只给“等确认”，避免与持仓 hold/reduce 自相矛盾
        _broken = bool(inval_p is not None and price < inval_p)
        if sell_bsp or _broken or phase in ("downtrend", "downtrend_bounce", "topping"):
            worth, verdict = "no", "avoid"
            reason = f"机会分 {opp} − 风险分 {risk} = {net}，风险明显占优" + ("（已跌破结构失效位）" if _broken else "")
        else:
            worth, verdict = "conditional", "wait_confirm"
            reason = f"机会分 {opp} − 风险分 {risk} = 净 {net}，风险占优，但结构未破（失效位 {_px(inval_p)}），等确认再轻仓，不追"
    elif sell_bsp and not child_confirm:
        worth, verdict = "no", "avoid"
        reason = "日线近端出现有效卖点，不买"
    elif (
        net >= 15
        and (recent_buy or child_confirm)
        and (rr is None or rr >= 1.5)
        and phase in ("uptrend", "bottoming", "uptrend_pullback")
        and in_entry
        and not chase_high
    ):
        worth, verdict = "yes", "buy_now"
        reason = f"机会分 {opp} 领先风险分 {risk}（净 {net}），近端买点/子级确认与结构共振，盈亏比 {rr}"
    elif phase in ("uptrend_pullback", "uptrend", "bottoming") and net >= -10:
        worth = "conditional"
        verdict = "buy_on_pullback" if (phase == "uptrend_pullback" or chase_high or not in_entry) else ("buy_now" if (net >= 10 and (recent_buy or child_confirm)) else "buy_on_pullback")
        reason = f"机会分 {opp} − 风险分 {risk} = 净 {net}，结构未破但需等回踩/子级确认，不追高"
    else:
        worth, verdict = "conditional", "wait_confirm"
        reason = f"机会分 {opp} − 风险分 {risk} = 净 {net}，方向未明/子级未确认，先等确认"

    # 下方失效位 / 确认参考位：下跌段里 invalidation 可能是上方反弹高点（如 002565 10-28：10.41 > 现价 7.40），
    # 不能写“日线收盘不破 10.41”；此时改用下方硬止损/前低作为确认与放弃条件。
    _hard_p = _f((levels.get("hard_stop") or {}).get("price"))
    _inval_below = inval_p if (inval_p is not None and inval_p < price * 1.02) else None
    _confirm_ref = _inval_below if _inval_below is not None else (
        _hard_p if (_hard_p is not None and _hard_p < price * 1.02) else None
    )
    worth_zh = {
        "yes": "值得买入",
        "conditional": "条件买入" if verdict in ("buy_on_pullback", "buy_now") else "暂不买",
        "no": "不值得买入",
    }[worth]
    verdict_zh = {
        "buy_now": "可按计划买入",
        "buy_on_pullback": "回踩确认再买，不追高",
        "wait_confirm": "等待确认",
        "avoid": "回避，不参与",
    }[verdict]

    # ---- 触发 / 计划 ----
    defend_p = _f((levels.get("defend") or {}).get("price"))
    if verdict == "avoid":
        plan = {
            "action_zh": (
                f"不买；{phase_zh}，等结构重新站上 {_px(key_level)}（{key_name}）或出现底背驰后再评估"
                if key_level is not None
                else f"不买；{phase_zh}，等出现底背驰/一买或重新站上关键位后再评估"
            ),
            "entry_zone": [],
            "trigger": (
                f"重新站上 {_px(key_level)}（{key_name}）并回踩不破，或 {cn}出现底背驰/一买"
                if key_level is not None
                else "等底背驰/一买"
            ),
            "stop": None,
            "stop_zh": "不参与，无止损位",
            "targets": [],
            "rr": None,
            "position_zh": "0 成（观望）",
            "conditions": [
                "不参与弱势/回调未确认结构",
                f"等日线底分型+底背驰或重新站上 {_px(key_level)}（{key_name}）" if key_level is not None else "等日线底分型+底背驰或重新站上关键位",
            ],
            "invalidate": ["结构转为上升段前不改变回避结论"],
        }
    else:
        # 失效位/结构失败文案去重：hard_stop 与 invalidation 同价时用线段起点或“前低失守”
        _hs_p = _f((levels.get("hard_stop") or {}).get("price"))
        _seg_b = _f((st.get("seg") or {}).get("begin"))
        # 只把现价下方的价位当作“跌破→结构失败”的失效位；seg.begin 在下跌段里是上方起点（如 22.99/58.99），绝不能用
        _fail_p: Optional[float] = None
        for _c in (_hs_p, _seg_b):
            if _c is not None and _c < price * 0.995 and (
                inval_p is None or abs(_c - inval_p) / max(inval_p, 1e-9) > 0.005
            ):
                _fail_p = _c
                break
        if _fail_p is not None:
            _fail_txt = f"跌破 {_px(_fail_p)} → 结构转弱，空仓等待"
        elif _inval_below is not None:
            # 已有“收盘跌破 inval 放弃本买点”的条目，不再叠加泛化的“前低失守”
            _fail_txt = ""
        else:
            _fail_txt = "前低失守 → 结构转弱，空仓等待"
        # 条件 3：在 GG 与关键位中取“离现价最近的上方关键位”，再与第一目标同价合并；
        # 避免“重新站上 9.08（GG）或放量站上 8.17”这种次序颠倒，以及“站上 9.08（GG）或放量站上 9.08”重复
        _k_cands: List[Tuple[float, str]] = []
        if gg_ok is not None:
            _k_cands.append((gg_ok, "GG"))
        if key_level is not None:
            _k_cands.append((key_level, key_name or "关键位"))
        _k_p: Optional[float] = None
        _k_n = ""
        if _k_cands:
            _k_p, _k_n = min(_k_cands, key=lambda x: x[0])
        if _k_p is not None and target1 is not None and abs(_k_p - target1) / max(target1, 1e-9) < 0.005:
            _cond3 = f"日线收盘重新站上 {_px(_k_p)}（{_k_n}）并回踩不破"
        elif _k_p is not None and target1 is not None:
            _cond3 = f"日线收盘重新站上 {_px(_k_p)}（{_k_n}）或放量站上 {_px(target1)}"
        elif target1 is not None:
            _cond3 = f"放量站上 {_px(target1)} 后回踩不破"
        elif _k_p is not None:
            _cond3 = f"日线收盘重新站上 {_px(_k_p)}（{_k_n}）"
        else:
            _cond3 = "日线收盘站回关键位上方"
        if target1 is not None and key_level is not None and abs(key_level - target1) / max(target1, 1e-9) < 0.005:
            _trig2 = f"或放量站上 {_px(target1)} 后回踩确认不破再跟进"
        elif target1 is not None:
            _trig2 = f"或放量站上 {_px(target1)} 后回踩 {_px(key_level if key_level is not None else target1)} 不破再跟进"
        else:
            _trig2 = ""
        if stop_p is not None:
            _buf_cands: List[Tuple[float, str]] = []
            if inval_p is not None:
                _gap_i = (inval_p - stop_p) / inval_p * 100.0
                _buf_cands.append((abs(stop_p - inval_p * 0.98), f"{_px(inval_p)} 失效位下方约 {abs(_gap_i):.0f}%，收盘跌破 {_px(inval_p)} 即结构失效"))
            if entry_zone and entry_zone[0]:
                _gap_e = (entry_zone[0] - stop_p) / entry_zone[0] * 100.0
                _buf_cands.append((abs(stop_p - entry_zone[0] * 0.98), f"入场区下沿 {_px(entry_zone[0])} 下方约 {abs(_gap_e):.0f}%，跌破 {_px(entry_zone[0])} 即回踩失败"))
            stop_zh = f"{_px(stop_p)}（{min(_buf_cands, key=lambda x: x[0])[1]}）" if _buf_cands else f"{_px(stop_p)}（结构失效位下方）"
        else:
            stop_zh = "—"
        if verdict == "buy_now":
            action_zh = f"可按计划分批买入：入场区 {_px(entry_zone[0])}–{_px(entry_zone[1])}，止损 {_px(stop_p)}" if entry_zone else f"可按计划买入，止损 {_px(stop_p)}"
            trigger = (
                f"当前已满足（机会分 {opp} − 风险分 {risk} = 净 {net}，{cn}确认且现价在入场区 {_px(entry_zone[0])}–{_px(entry_zone[1])} 内）；在区间分批买入"
                if entry_zone else f"当前已满足（机会分 {opp} − 风险分 {risk} = 净 {net}）；可按计划买入"
            )
        elif verdict == "buy_on_pullback":
            if entry_zone and price > (entry_zone[1] or price) * 1.01:
                action_zh = f"不追高：等回踩 {_px(entry_zone[0])}–{_px(entry_zone[1])} 确认后轻仓买入，止损 {_px(stop_p)}"
                if child_confirm:
                    trigger = (
                        f"回踩 {_px(entry_zone[0])}–{_px(entry_zone[1])} 区间不破即可轻仓（{cn}已确认止跌）；日线收盘不破 {_px(inval_p)}；"
                        + _trig2
                    )
                else:
                    trigger = (
                        f"{cn}回踩 {_px(entry_zone[0])}–{_px(entry_zone[1])} 区间出现底分型/底背驰（或向上笔确认），且日线收盘不破 {_px(inval_p)}；"
                        + _trig2
                    )
            else:
                if entry_zone and child_confirm:
                    action_zh = f"已到入场区 {_px(entry_zone[0])}–{_px(entry_zone[1])}，{cn}已确认止跌：回踩 {_px(entry_zone[0])} 不破可轻仓（≤1 成），止损 {_px(stop_p)}"
                    trigger = f"现价已进入入场区且 {cn}已确认止跌；回踩 {_px(entry_zone[0])} 不破即可轻仓（≤1 成），日线收盘不破 {_px(inval_p)}"
                else:
                    action_zh = f"已到入场区 {_px(entry_zone[0])}–{_px(entry_zone[1])}：等 {cn}底分型/底背驰确认后轻仓，止损 {_px(stop_p)}" if entry_zone else f"等确认后轻仓，止损 {_px(stop_p)}"
                    trigger = f"现价已进入入场区，等 {cn}底分型/底背驰或向上笔确认即可轻仓；日线收盘不破 {_px(inval_p)}"
        else:  # wait_confirm
            _in_zone = (
                bool(entry_zone)
                and len(entry_zone) == 2
                and entry_zone[0] is not None
                and entry_zone[1] is not None
                and entry_zone[0] <= price <= entry_zone[1]
            )
            if child_confirm:
                if _in_zone and key_level is not None:
                    _wc = f"现价已在入场区 {_px(entry_zone[0])}–{_px(entry_zone[1])}：等回踩 {_px(entry_zone[0])} 不破，或日线收盘站上 {_px(key_level)}（{key_name}）后再轻仓"
                elif _in_zone and _confirm_ref is not None:
                    _wc = f"现价已在入场区 {_px(entry_zone[0])}–{_px(entry_zone[1])}：等回踩 {_px(entry_zone[0])} 不破且日线收盘不破 {_px(_confirm_ref)} 后再轻仓"
                elif entry_zone and _confirm_ref is not None:
                    _wc = f"等回踩 {_px(entry_zone[0])}–{_px(entry_zone[1])} 不破且日线收盘不破 {_px(_confirm_ref)}"
                elif key_level is not None:
                    _wc = f"等日线收盘站上 {_px(key_level)}（{key_name}）并回踩不破"
                elif _confirm_ref is not None:
                    _wc = f"等日线收盘不破 {_px(_confirm_ref)} 并出现日线底分型/底背驰"
                else:
                    _wc = "等日线出现底分型/底背驰确认"
            else:
                _wc = f"等 {local_confirm_trigger(primary, key_level, _confirm_ref)}"
            action_zh = f"暂不买：{_wc}"
            trigger = _wc
        plan = {
            "action_zh": action_zh,
            "entry_zone": entry_zone,
            "trigger": trigger,
            "stop": stop_p,
            "stop_zh": stop_zh,
            "targets": targets,
            "rr": rr,
            "position_zh": "确认后轻仓（≤2 成）；站上第一目标并回踩不破再加" if verdict != "buy_now" else "轻仓（≤2 成）分批，站上第一目标回踩不破加至 3 成",
            "conditions": [
                (
                    f"回踩 {_px(entry_zone[0])}–{_px(entry_zone[1])} 不破且日线收盘不低于 {_px(inval_p)}"
                    if entry_zone and _inval_below is not None
                    else (
                        f"日线收盘不破 {_px(_confirm_ref)}" if _confirm_ref is not None
                        else "日线止跌信号确认"
                    )
                ),
                f"{cn}出现底分型/底背驰或向上笔确认" if primary else "日线出现底分型/底背驰",
                _cond3,
                (f"周线不破 {_px(week_low)} 前低" if week_low is not None else ("周线不破前低" if has_week else "大级别不创新低")),
            ],
            "invalidate": [
                (
                    f"收盘跌破 {_px(inval_p)}（{inval.get('name') or '失效位'}）→ 回调升级为日线下跌笔，放弃本买点"
                    if _inval_below is not None
                    else (
                        f"跌破 {_px(_fail_p)} → 结构转弱，空仓等待"
                        if _fail_p is not None
                        else "跌破关键低点 → 放弃本买点"
                    )
                ),
                (
                    f"反弹不过 {_px(target1)} 且 {cn}再创新低 → 继续观望，不追"
                    if target1 is not None
                    else (
                        f"反弹不过 {_px(key_level)}（{key_name}）且 {cn}再创新低 → 继续观望，不追"
                        if key_level is not None
                        else f"反弹无力且 {cn}再创新低 → 继续观望，不追"
                    )
                ),
                _fail_txt,
            ],
        }
        plan["invalidate"] = [x for x in dict.fromkeys(plan["invalidate"]) if x]

    one_liner = _empty_one_liner(
        st, recent, levels, phase, phase_zh, worth, verdict, price, entry_zone, stop_p,
        targets, rr, child_confirm, child_not_yet, primary, auxes,
        key_level=key_level, key_name=key_name,
    )
    why = _empty_why(st, recent, phase, worth, verdict, net, opp, risk, rr, price, entry_zone, child_confirm, child_not_yet, auxes)
    if_not_now = _empty_if_not_now(
        price, entry_zone, inval_p, targets, verdict, worth, ubi, st,
        primary=primary, key_level=key_level, key_name=key_name, phase=phase,
        hard_stop=_hard_p,
    )

    level_zh = _score_level_zh(opp)
    risk_level_zh = _score_level_zh(risk)
    opp_summary = f"近端偏多形态 {len([s for s in bull_sig if s['score'] >= 45])} 条 + 结构{('未破' if active else '转弱')}；机会分 {opp}"
    risk_summary = f"近端风险 {len([s for s in bear_sig if s['score'] >= 45])} 条 + 子级{'未确认' if child_not_yet else ('转空' if child_against else '确认')} + 大级别{('偏空' if aux_bear else '中性')}；风险分 {risk}"
    opp_obj = {
        "score": opp,
        "level_zh": level_zh,
        "summary": opp_summary,
        "points": [],
    }
    risk_obj = {
        "score": risk,
        "level_zh": risk_level_zh,
        "summary": risk_summary,
        "points": [],
    }
    return {
        "worth_buying": worth,
        "worth_buying_zh": worth_zh,
        "verdict": verdict,
        "verdict_zh": verdict_zh,
        "one_liner": one_liner,
        "why": why,
        "score": {
            "opportunity": opp,
            "risk": risk,
            "net": net,
            "rr": rr,
            "confidence": "high" if (child_confirm and (buy_bsp or net >= 15)) else ("medium" if child_confirm else "low"),
        },
        "opportunity": opp_obj,
        "risk": risk_obj,
        "plan": plan,
        "if_not_now": if_not_now,
    }


def local_confirm_trigger(primary: Optional[Dict[str, Any]], zg: Optional[float], inval_p: Optional[float]) -> str:
    if primary:
        base = f"{_cname(primary)}确认止跌（底分型/底背驰或向上笔）"
    else:
        base = "日线出现底分型/底背驰"
    if inval_p is not None:
        return f"{base}且日线收盘不破 {_px(inval_p)}"
    if zg is not None:
        return f"{base}且日线重新站上 {_px(zg)}"
    return base


def _empty_one_liner(
    st: Dict[str, Any],
    recent: Dict[str, Any],
    levels: Dict[str, Any],
    phase: str,
    phase_zh: str,
    worth: str,
    verdict: str,
    price: float,
    entry_zone: List[float],
    stop_p: Optional[float],
    targets: List[Dict[str, Any]],
    rr: Optional[float],
    child_confirm: bool,
    child_not_yet: bool,
    primary: Optional[Dict[str, Any]],
    auxes: List[Dict[str, Any]],
    key_level: Optional[float] = None,
    key_name: str = "",
) -> str:
    zs = st.get("zs") or {}
    zg, gg = _f(zs.get("zg")), _f(zs.get("gg"))
    inval_p = _f((levels.get("invalidation") or {}).get("price"))
    child_txt = ""
    if primary:
        child_txt = f"{_cname(primary)}{'已确认止跌' if child_confirm else ('尚未确认止跌' if child_not_yet else '仍偏空')}，"
    elif not child_confirm and not child_not_yet:
        child_txt = "无子级确认，"
    _key_txt = f"{_px(key_level)}（{key_name}）" if key_level is not None else "关键位"
    if worth == "no":
        return f"现价 {_px(price)} 处于{phase_zh}，日线机会分不占优、风险占优 → 空仓不参与，等结构重新站上 {_key_txt}或出现底背驰再评估。"
    if verdict == "buy_now":
        zone = f"{_px(entry_zone[0])}–{_px(entry_zone[1])}" if entry_zone else "计划区间"
        at_zone = bool(entry_zone) and entry_zone[0] is not None and entry_zone[1] is not None and entry_zone[0] <= price <= entry_zone[1]
        if at_zone:
            return f"现价 {_px(price)} 在 {zone} 内，日线结构与子级确认共振、盈亏比 {rr} → 可按计划轻仓买入，止损 {_px(stop_p)}。"
        return f"现价 {_px(price)} 已高于入场区 {zone}，不追高 → 等回踩 {zone} 且 {_cname(primary)}底分型/底背驰确认再轻仓买，止损 {_px(stop_p)}。"
    if verdict == "buy_on_pullback":
        zone = f"{_px(entry_zone[0])}–{_px(entry_zone[1])}" if entry_zone else "回踩区"
        at_zone = entry_zone and entry_zone[0] is not None and entry_zone[1] is not None and entry_zone[0] <= price <= entry_zone[1]
        if at_zone:
            if child_confirm:
                return f"现价 {_px(price)} 已进入回踩区 {zone}，{child_txt}回踩 {_px(entry_zone[0])} 不破可轻仓（≤1 成），止损 {_px(stop_p)}。"
            return f"现价 {_px(price)} 已进入回踩区 {zone}，{child_txt}等 {_cname(primary)}底分型/底背驰确认后轻仓，止损 {_px(stop_p)}。"
        lead = (
            f"现价 {_px(price)} 在日线 ZG {_px(zg)} 上方"
            if (zg is not None and price >= zg)
            else f"现价 {_px(price)}"
        )
        if child_confirm:
            return f"{lead}，{phase_zh}；{child_txt}不追高 → 等回踩 {zone} 不破即可轻仓买，止损 {_px(stop_p)}。"
        return f"{lead}，{phase_zh}；{child_txt}不追高 → 等回踩 {zone} 且 {_cname(primary)}底分型/底背驰确认再轻仓买，止损 {_px(stop_p)}。"
    if phase in ("downtrend", "downtrend_bounce"):
        _ct = child_txt.rstrip("，")
        _lead = f"现价 {_px(price)} 仍处{phase_zh}，但已出现底背驰/买点信号" + (f"，{_ct}" if _ct else "")
        if child_confirm:
            return f"{_lead} → 暂不买，等日线底分型或收盘站上 {_key_txt}确认后再轻仓，不抄底。"
        return f"{_lead} → 暂不买，等日线底分型+{_cname(primary)}止跌确认后再轻仓，不抄底。"
    _ct = child_txt.rstrip("，")
    if child_confirm:
        _dir_txt = "，结构偏多但净分不足"
    elif child_not_yet:
        _dir_txt = ""
    elif primary:
        _dir_txt = "，子级仍偏空"
    else:
        _dir_txt = "，方向未确认"
    _lead = f"现价 {_px(price)} 处于{phase_zh}" + (f"，{_ct}" if _ct else "")
    return f"{_lead}{_dir_txt} → 暂不买，等回踩确认或放量站上 {_key_txt}后再评估。"


def _empty_why(
    st: Dict[str, Any],
    recent: Dict[str, Any],
    phase: str,
    worth: str,
    verdict: str,
    net: float,
    opp: float,
    risk: float,
    rr: Optional[float],
    price: float,
    entry_zone: List[float],
    child_confirm: bool,
    child_not_yet: bool,
    auxes: List[Dict[str, Any]],
) -> str:
    has_bull = bool([s for s in (recent.get("bull_recent") or []) if not s.get("is_bsp") and s.get("score", 0) >= 50])
    parts = [f"机会分 {opp} vs 风险分 {risk}（净 {net}）"]
    if worth == "no":
        parts.append("结构/信号不支持买入，回避")
    elif verdict == "buy_on_pullback":
        parts.append("日线结构与近端形态偏多" if has_bull else "日线结构未破")
        _in_zone = bool(entry_zone and entry_zone[1] is not None and price <= entry_zone[1] * 1.01)
        _seg0 = st.get("seg") or {}
        _sh0 = max([v for v in (_seg0.get("begin"), _seg0.get("end")) if v is not None] or [0.0])
        _chase0 = bool(phase == "uptrend" and _sh0 and price >= _sh0 * 0.95)
        parts.append(
            "但子级尚未确认止跌"
            if child_not_yet
            else (
                "但已接近线段高点、不追高"
                if _chase0
                else ("但净分不足、结构未到可买点，需等确认" if _in_zone else "但现价追高盈亏比不足")
            )
        )
        if rr is not None:
            parts.append(f"回踩买入盈亏比约 {rr}")
    elif verdict == "buy_now":
        parts.append("近端买点/子级确认与结构共振")
        if rr is not None:
            parts.append(f"盈亏比 {rr}")
    else:
        if phase in ("downtrend", "downtrend_bounce"):
            parts.append("下跌段风险占优，虽现底背驰/买点但需等确认，不抄底")
        elif phase == "bottoming" and net < -20:
            parts.append("风险仍占优，虽现底背驰但需等确认，不抄底")
        else:
            parts.append("方向未确认，等子级/日线确认")
    return "；".join(parts) + "。"


def _empty_if_not_now(
    price: float,
    entry_zone: List[float],
    inval_p: Optional[float],
    targets: List[Dict[str, Any]],
    verdict: str,
    worth: str,
    ubi: Dict[str, Any],
    st: Dict[str, Any],
    primary: Optional[Dict[str, Any]] = None,
    key_level: Optional[float] = None,
    key_name: str = "",
    phase: str = "",
    hard_stop: Optional[float] = None,
) -> str:
    """空仓“现在不买”时的等待路径。

    注意：下跌段/回调里 invalidation 可能是上方反弹高点（如 002565 10-28：失效位 10.41 > 现价 7.40），
    此时不能用“收盘跌破 10.41”作放弃条件，改用下方硬止损/前低（hard_stop）；
    entry_zone 为空时不要输出“回踩区”占位；targets 为空时不要输出“放量站稳 —”。
    """
    if worth == "no":
        if phase == "topping":
            _what = "顶部结构"
        elif phase in ("downtrend", "downtrend_bounce"):
            _what = "下跌结构"
        else:
            _what = "风险占优结构"
        _key_txt = f"{_px(key_level)}（{key_name}）" if key_level is not None else "关键位"
        return f"空仓观望：回避{_what}，等日线重新站上 {_key_txt}并出现底背驰/一买再评估。"
    _cn = _cname(primary)
    zone = (
        f"{_px(entry_zone[0])}–{_px(entry_zone[1])}"
        if entry_zone and entry_zone[0] is not None and entry_zone[1] is not None
        else None
    )
    t1v = _f(targets[0].get("price")) if targets else None
    # 放弃位：优先下方失效位，其次下方硬止损；上方 inval（下跌段反弹高点）不能当“收盘跌破”条件
    drop_p = inval_p if (inval_p is not None and inval_p < price * 1.02) else (
        hard_stop if (hard_stop is not None and hard_stop < price * 1.02) else None
    )
    # 更低支撑：只列「放弃位之下」的近端低点 / 线段起点 / 硬止损（避免把上方高点或放弃位本身写成“更低支撑”）
    lows = st.get("recent_lows") or []
    low_cands: List[float] = []
    for l in lows[:5]:
        p = _f(l.get("price"))
        if p is not None:
            low_cands.append(p)
    seg_begin = _f((st.get("seg") or {}).get("begin"))
    if seg_begin is not None:
        low_cands.append(seg_begin)
    if hard_stop is not None:
        low_cands.append(hard_stop)
    _max_low = (drop_p * 0.995) if drop_p is not None else (price * 0.985)
    low_cands = [p for p in low_cands if p < _max_low]
    seen_l: List[float] = []
    for p in sorted(low_cands, reverse=True):
        if not any(abs(p - o) / max(p, 1e-6) < 0.005 for o in seen_l):
            seen_l.append(p)
    lower_txt = "、".join(_px(p) for p in seen_l[:2]) or None
    # 确认路径：有回踩区等回踩；否则等子级止跌确认
    if zone:
        wait_txt = f"等回踩 {zone} 后由 {_cn}确认"
    else:
        wait_txt = f"等 {_cn}确认止跌（底分型/底背驰或向上笔）"
    # 右侧确认：优先第一目标；无目标位时用关键位“重新站上”
    if t1v is not None:
        if key_level is not None and abs(key_level - t1v) / max(t1v, 1e-9) > 0.005:
            pull_txt = f"或放量站稳 {_px(t1v)} 后回踩 {_px(key_level)} 不破再介入"
        else:
            pull_txt = f"或放量站稳 {_px(t1v)} 后回踩确认不破再介入"
    elif key_level is not None:
        pull_txt = f"或重新站上 {_px(key_level)}（{key_name}）并回踩不破再介入"
    else:
        pull_txt = ""
    parts = [f"空仓等待：不追 {_px(round(price * 1.03, 2))} 以上", wait_txt]
    if pull_txt:
        parts.append(pull_txt)
    tail = f"若收盘跌破 {_px(drop_p)} 则放弃本次机会" if drop_p is not None else "若继续创新低则放弃本次机会"
    if lower_txt:
        tail += f"，等更低支撑（{lower_txt}）再看"
    return "；".join(parts) + f"；{tail}。"


# ---------------------------------------------------------------------------
# 持仓决策
# ---------------------------------------------------------------------------


def _build_holding(
    st: Dict[str, Any],
    report: Any,
    recent: Dict[str, Any],
    children: List[Dict[str, Any]],
    auxes: List[Dict[str, Any]],
    levels: Dict[str, Any],
    phase: str,
    phase_zh: str,
    price: float,
    empty: Dict[str, Any],
) -> Dict[str, Any]:
    seg = st.get("seg") or {}
    bi = st.get("bi") or {}
    ubi = st.get("ubi") or {}
    zs = st.get("zs") or {}
    bs = st.get("bi_state") or {}
    zd, zg, gg = _f(zs.get("zd")), _f(zs.get("zg")), _f(zs.get("gg"))
    primary = children[0] if children else None
    child_confirm = bool(primary and primary.get("confirm") == "confirm")
    child_not_yet = bool(primary and primary.get("confirm") == "not_yet")
    child_against = bool(primary and primary.get("confirm") == "against")
    buy_bsp = recent.get("bsp_buy_recent") or []
    sell_bsp = recent.get("bsp_sell_recent") or []
    inval = levels.get("invalidation") or {}
    inval_p = _f(inval.get("price"))
    defend = levels.get("defend") or {}
    defend_p = _f(defend.get("price"))
    hard = levels.get("hard_stop") or {}
    hard_p = _f(hard.get("price"))
    resistances = levels.get("resistances") or []
    supports = levels.get("supports") or []
    cn = _cname(primary)
    # 目标与空仓计划保持一致（结构压力位优先：9.79/10.41/11.15 等）；下跌阶段无计划目标时回退到压力位
    _ear = (empty.get("plan") or {}).get("targets") or []
    targets = [r for r in _ear if r.get("price") is not None]
    if not targets:
        targets = [r for r in resistances if r.get("price") is not None and _f(r.get("price")) > price * 1.02][:3]
    t1 = _f(targets[0]["price"]) if targets else None
    t2 = _f(targets[1]["price"]) if len(targets) > 1 else None
    t3 = _f(targets[2]["price"]) if len(targets) > 2 else None
    recent_sell = bool(sell_bsp) or phase == "topping"
    down_seg = phase in ("downtrend", "downtrend_bounce")
    breaks_defend = defend_p is not None and price < defend_p
    breaks_hard = hard_p is not None and price < hard_p

    # ---- 动作判定 ----
    action = "hold"
    action_zh = ""
    if breaks_hard:
        action = "stop_out"
    elif recent_sell and (
        down_seg
        or phase == "topping"
        or breaks_defend
        or (defend_p is not None and price <= defend_p * 1.08 and (child_against or child_not_yet))
    ):
        # 只有下跌/顶部结构、跌破防守位、或已贴近防守位（<8%）且子级转弱时才直接卖；
        # 上升段/回调中距防守位尚远的近端卖点（如 002104 12-15 顶背驰，9.31 vs 防守 7.42）先减仓，不恐慌清仓
        action = "sell"
    elif breaks_defend and not child_confirm:
        action = "reduce"
    elif recent_sell or child_against:
        action = "reduce"
    elif down_seg:
        action = "reduce"
    elif phase == "uptrend_pullback" and child_not_yet and defend_p is not None and price < defend_p * 1.06:
        action = "reduce" if (price <= defend_p * 1.03) else "hold"
    else:
        action = "hold"

    if action == "hold":
        action_zh = f"持有（守 {_px(defend_p)}；收盘跌破 {_px(defend_p)} 减仓，跌破 {_px(hard_p)} 清仓）" if defend_p is not None and hard_p is not None else f"持有（守 {_px(defend_p)}）" if defend_p is not None else "持有"
    elif action == "reduce":
        action_zh = f"减仓（收盘跌破 {_px(defend_p)} 或 {cn}转弱；跌破 {_px(hard_p)} 清仓）" if defend_p is not None and hard_p is not None else "减仓"
    elif action == "sell":
        action_zh = f"卖出/大幅减仓（{phase_zh}，近端卖点/顶信号；反弹不过 {_px(t1)} 离场）" if t1 is not None else f"卖出/大幅减仓（{phase_zh}）"
    elif action == "stop_out":
        action_zh = f"止损（收盘跌破 {_px(hard_p)}，结构失败）" if hard_p is not None else "止损"
    else:
        action_zh = "止盈减仓"

    # ---- 卖出触发 ----
    triggers: List[Dict[str, Any]] = []
    if defend_p is not None and not breaks_defend:
        if primary and child_not_yet:
            triggers.append({"price": _r(defend_p), "level": "结构防守", "text": f"收盘跌破 {_px(defend_p)}（{defend.get('name') or '关键支撑'}）且 {cn}无底背驰 → 减仓 1/3–1/2；若同时 {cn}卖点/顶背驰 → 减至半仓以下"})
        else:
            triggers.append({"price": _r(defend_p), "level": "结构防守", "text": f"收盘跌破 {_px(defend_p)}（{defend.get('name') or '关键支撑'}）→ 回调升级/结构转弱，减仓 1/3–1/2"})
    elif breaks_defend:
        triggers.append({"price": _r(defend_p), "level": "结构防守", "text": f"已跌破 {_px(defend_p)}（{defend.get('name') or '关键支撑'}）→ 按规则减仓；反抽 {_px(defend_p)} 不过继续减"})
    if hard_p is not None:
        triggers.append({"price": _r(hard_p), "level": "硬止损", "text": f"收盘跌破 {_px(hard_p)}（{hard.get('name') or '前低'}）→ 清仓/止损：上升结构失败"})
    if t1 is not None:
        if primary and child_against:
            triggers.append({"price": _r(t1), "level": "压力止盈", "text": f"反弹到 {_px(t1)}（{targets[0].get('name')}）附近，{cn}顶背驰/顶分型 → 减仓 1/3 止盈"})
        else:
            triggers.append({"price": _r(t1), "level": "压力止盈", "text": f"反弹到 {_px(t1)}（{targets[0].get('name')}）附近若 {cn}顶背驰/冲高回落 → 先减 1/3 止盈；放量突破并回踩不破可继续持有"})
    if t2 is not None:
        triggers.append({"price": _r(t2), "level": "压力止盈", "text": f"到 {_px(t2)}（{targets[1].get('name')}）附近不能放量突破且 {cn}顶背驰 → 减仓至半仓以下"})
    if gg is not None and price >= gg * 0.995 and gg < (defend_p or 0) * 1.2:
        triggers.append({"price": _r(gg), "level": "短线观察", "text": f"短线 {_px(gg)}（中枢 GG）为争夺位：收盘跌破且次日不能收回 → 先减 1/3 观察；上方 {_px(t1)} 是反弹确认位"})

    hold_conditions: List[str] = []
    if defend_p is not None:
        hold_conditions.append(f"日线收盘不破 {_px(defend_p)}（{defend.get('name') or '防守位'}）")
    if primary:
        hold_conditions.append(f"{cn}回落不破 {_px(defend_p)} 且出现底分型/底背驰（回调结束）" if defend_p is not None else f"{cn}出现底分型/底背驰")
    if t1 is not None:
        hold_conditions.append(f"反弹站上 {_px(t1)} 并回踩不破 → 继续持有看 {_px(t2) if t2 is not None else '更高'}")
    if not child_confirm and child_not_yet:
        hold_conditions.append(f"{cn}未确认止跌前不加仓、不补仓摊低")

    take_profit = []
    for r in targets[:3]:
        take_profit.append({"price": _r(r.get("price")), "name": r.get("name") or "压力位", "pct": _pct(_f(r.get("price")), price)})

    # 成本分档
    _tp_cost = (
        f"反弹 {_px(t1)}–{_px(t2)} 可分批止盈"
        if (t1 is not None and t2 is not None)
        else (f"反弹 {_px(t1)} 附近可分批止盈" if t1 is not None else "反弹到压力位可分批止盈")
    )
    cost_scenarios: List[Dict[str, str]] = []
    if hard_p is not None:
        cost_scenarios.append({"range": f"成本 ≤ {_px(hard_p)}", "advice_zh": f"安全垫 ≥ {abs(_pct(hard_p, price) or 0):.0f}%，按结构持有；只有收盘跌破 {_px(hard_p)} 才需清仓，{_tp_cost}。"})
    if defend_p is not None:
        cost_scenarios.append({"range": f"{_px(hard_p)}–{_px(defend_p)}" if hard_p is not None else f"≤ {_px(defend_p)}", "advice_zh": f"成本在防守位下方：持有；收盘跌破 {_px(defend_p)} 先减仓 1/3，跌破 {_px(hard_p) if hard_p is not None else '前低'} 清仓。"})
        cost_scenarios.append({"range": f"{_px(defend_p)}–{_px(price)}", "advice_zh": f"成本在现价下方：守 {_px(defend_p)} 持有；跌破 {_px(defend_p)} 减仓，反弹 {_px(t1) if t1 is not None else '压力位'} 附近先减 1/3 落袋。"})
    cost_scenarios.append({"range": f"≥ {_px(price)}", "advice_zh": f"浮亏：反弹 {_px(t1) if t1 is not None else '压力位'} 压力位减仓；收盘跌破 {_px(defend_p) if defend_p is not None else '防守位'} 严格止损，60m 未止跌前不补仓摊低。"})

    # 机会 / 风险（复用空仓要点，持仓视角补充）
    opp_points, risk_points = _build_points(st, report, recent, children, auxes, levels, phase, price, for_holding=True)
    if child_confirm and primary:
        pass  # 已在要点中含子级确认
    opp_summary = f"结构未破 {_px(defend_p) if defend_p is not None else '防守'}，机会分 {empty['score']['opportunity']}；无近端卖点，持仓结构仍有效"
    risk_summary = f"60m {'尚未确认止跌' if child_not_yet else ('仍偏空' if child_against else '已确认')}，反弹未过 {_px(t1) if t1 is not None else '压力位'}；风险分 {empty['score']['risk']}"

    one_liner = _holding_one_liner(action, phase, phase_zh, price, defend_p, hard_p, t1, t2, child_not_yet, child_against, primary, recent_sell, seg, ubi, gg)

    return {
        "action": action,
        "action_zh": action_zh,
        "one_liner": one_liner,
        "opportunity": {"score": empty["score"]["opportunity"], "level_zh": _score_level_zh(empty["score"]["opportunity"]), "summary": opp_summary, "points": opp_points},
        "risk": {"score": empty["score"]["risk"], "level_zh": _score_level_zh(empty["score"]["risk"]), "summary": risk_summary, "points": risk_points},
        "defend": {"price": _r(defend_p), "name": defend.get("name") or "最近结构支撑", "text": defend.get("text") or ""},
        "hard_stop": {"price": _r(hard_p), "name": hard.get("name") or "前低/结构硬止损", "text": hard.get("text") or ""},
        "sell_triggers": triggers,
        "hold_conditions": hold_conditions,
        "take_profit": take_profit,
        "cost_scenarios": cost_scenarios,
    }


def _holding_one_liner(
    action: str,
    phase: str,
    phase_zh: str,
    price: float,
    defend_p: Optional[float],
    hard_p: Optional[float],
    t1: Optional[float],
    t2: Optional[float],
    child_not_yet: bool,
    child_against: bool,
    primary: Optional[Dict[str, Any]],
    recent_sell: bool,
    seg: Dict[str, Any],
    ubi: Dict[str, Any],
    gg: Optional[float],
) -> str:
    child_txt = ""
    if primary:
        child_txt = f"{primary['freq']}{'尚未确认止跌' if child_not_yet else ('仍偏空' if child_against else '已确认止跌')}，"
    _tp_txt = (
        f"反弹 {_px(t1)}–{_px(t2)} 压力区分批止盈"
        if (t1 is not None and t2 is not None)
        else (f"反弹 {_px(t1)} 附近分批止盈" if t1 is not None else "反弹到压力区分批止盈")
    )
    if action == "hold":
        return (
            f"{phase_zh}、无近端卖点，现价 {_px(price)} 仍在防守位 {_px(defend_p)} 上方 → 以持有为主，守 {_px(defend_p)}；"
            f"收盘跌破 {_px(defend_p)} 减仓、跌破 {_px(hard_p)} 清仓；{child_txt}{_tp_txt}。"
        )
    if action == "reduce":
        return (
            f"{phase_zh}且 {child_txt}空仓视角不追、持仓视角应降仓：现价 {_px(price)} 先减 1/3–1/2，"
            f"收盘跌破 {_px(defend_p)} 继续减，跌破 {_px(hard_p)} 清仓；反弹 {_px(t1) if t1 is not None else '压力位'} 不过继续减。"
        )
    if action == "sell":
        return (
            f"日线出现近端卖点/顶信号（{phase_zh}）{('，' + child_txt.rstrip('，')) if child_txt else ''} → 卖出/大幅减仓，"
            f"反弹 {_px(t1) if t1 is not None else '压力位'} 不过即离场，跌破 {_px(defend_p)} 清仓。"
        )
    if action == "stop_out":
        return f"已跌破硬止损 {_px(hard_p)}（{phase_zh}）→ 止损离场，不补仓、不摊低；等重新站上 {_px(defend_p) if defend_p is not None else '关键位'} 再评估。"
    return f"到压力区 {_px(t1) if t1 is not None else ''} → 分批止盈减仓。"


# ---------------------------------------------------------------------------
# 父子联合
# ---------------------------------------------------------------------------


def _build_joint(
    st: Dict[str, Any],
    report: Any,
    children: List[Dict[str, Any]],
    auxes: List[Dict[str, Any]],
    levels: Dict[str, Any],
    phase: str,
    phase_zh: str,
    price: float,
    empty: Dict[str, Any],
    holding: Dict[str, Any],
) -> Dict[str, Any]:
    seg = st.get("seg") or {}
    bi = st.get("bi") or {}
    ubi = st.get("ubi") or {}
    zs = st.get("zs") or {}
    bs = st.get("bi_state") or {}
    zd, zg, gg = _f(zs.get("zd")), _f(zs.get("zg")), _f(zs.get("gg"))
    inval = levels.get("invalidation") or {}
    inval_p = _f(inval.get("price"))
    father_trend = _phase_trend(phase)
    primary = children[0] if children else None
    children_sec = children[1:]

    if primary is None:
        alignment = "unknown"
        alignment_zh = "仅日线（无子级确认）"
    elif father_trend == "up":
        if primary["confirm"] == "confirm":
            alignment, alignment_zh = "same", "父子同向（子级确认止跌）"
        elif primary["confirm"] == "against":
            alignment, alignment_zh = "against", "父子分歧（子级仍偏空）"
        else:
            alignment, alignment_zh = "mixed", "父子分歧（回调未确认）"
    elif father_trend == "down":
        if primary["confirm"] in ("not_yet", "against"):
            alignment, alignment_zh = "same", "父子同向（下跌未止）"
        else:
            alignment, alignment_zh = "mixed", "父子分歧（子级出现买点）"
    else:
        alignment, alignment_zh = "mixed", "父子分歧（日线震荡）"

    # 日线父级描述
    fparts: List[str] = []
    if seg.get("direction"):
        sure = "已确认" if seg.get("is_sure") else "未确认"
        fparts.append(f"{_short_dt(seg.get('begin_dt'))} {_px(seg.get('begin'))}→{_short_dt(seg.get('end_dt'))} {_px(seg.get('end'))} {_as_zh(seg.get('direction'))}段（{sure}）")
    if bi.get("direction"):
        fparts.append(f"最新笔 {_short_dt(bi.get('begin_dt'))} {_px(bi.get('begin'))}→{_short_dt(bi.get('end_dt'))} {_px(bi.get('end'))} {_dir_zh(bi.get('direction'))}（{'确认' if bi.get('is_sure') else '未确认'}）")
    if ubi.get("direction"):
        extra = f"，{bs.get('state_zh')}" if bs.get("state_zh") else ""
        fparts.append(f"当前未完成笔 {_dir_zh(ubi.get('direction'))}（{_px(ubi.get('begin'))}→{_px(ubi.get('high'))}，{_short_dt(ubi.get('begin_dt'))} 起{extra}）")
    if zs:
        zone_zh = _zone_of(price, zs)[1]
        fparts.append(f"现价 {_px(price)} {zone_zh}")
    father_text = "；".join(fparts) + "。" if fparts else f"现价 {_px(price)}。"

    child_out = []
    for c in children:
        child_out.append({
            "freq": c["freq"],
            "freq_key": c["freq_key"],
            "bars": c["bars"],
            "start": c["start"],
            "end": c["end"],
            "role": c["role"],
            "trend": c["trend"],
            "trend_zh": c["trend_zh"],
            "label": c["label"],
            "text": c["text"],
            "latest_bi": c["latest_bi"],
            "ubi": c["ubi"],
            "seg": c["seg"],
            "zs": c["zs"],
            "bsp": c["bsp"],
            "confirm": c["confirm"],
            "confirm_zh": c["confirm_zh"],
            "basis": c["basis"],
            "signal_buy": c["signal_buy"],
            "signal_sell": c["signal_sell"],
        })

    aux_out = []
    for a in auxes:
        aux_out.append({
            "freq": a["freq"],
            "freq_key": a["freq_key"],
            "bars": a["bars"],
            "trend": a["trend"],
            "trend_zh": a["trend_zh"],
            "bias": a["bias"],
            "bias_zh": a["bias_zh"],
            "text": a["text"],
        })

    # 结论
    child_short = ""
    if primary:
        child_short = f"{primary['freq']}{primary['confirm_zh']}"
        if children_sec:
            child_short += "；" + "；".join(f"{c['freq']}{c['confirm_zh']}" for c in children_sec)
    else:
        child_short = "无子级数据（仅按日线结构，结论置信度降低）"
    aux_short = "；".join(f"{a['freq']}{a['bias_zh']}" for a in auxes) if auxes else "无周/月辅助"
    conclusion = (
        f"日线{phase_zh}（{_as_zh(father_trend)}）；{child_short}；{aux_short}。"
        f"→ 空仓：{empty['worth_buying_zh']}（{empty['verdict_zh']}）；持仓：{holding['action_zh']}。"
    )
    _inval_hi = inval_p is not None and price > 0 and inval_p > price
    if inval_p is not None:
        if _inval_hi:
            conclusion += f" 关键转强位 {_px(inval_p)}（{inval.get('name') or '结构位'}），站上视为下跌/调整结束。"
        else:
            conclusion += f" 关键失效位 {_px(inval_p)}（{inval.get('name') or '结构位'}）。"

    # keys
    keys: List[str] = []
    if inval_p is not None:
        keys.append(f"日线 {_px(inval_p)} {inval.get('name') or ('转强位' if _inval_hi else '失效位')}")
    # ZG/GG 距现价超过 ±25% 时（历史中枢，如 002104 现价 9.31 vs ZG 24.05）不列为关键位
    if zg is not None and price * 0.75 <= zg <= price * 1.25:
        keys.append(f"日线 ZG {_px(zg)}")
    if gg is not None and price * 0.75 <= gg <= price * 1.25:
        keys.append(f"日线 GG {_px(gg)}")
    if primary:
        czs = primary.get("zs") or {}
        if czs.get("zd") is not None:
            keys.append(f"{primary['freq']}中枢下沿 {_px(czs['zd'])}")
        if czs.get("zg") is not None:
            keys.append(f"{primary['freq']}中枢上沿 {_px(czs['zg'])}")
    for r in (levels.get("resistances") or [])[:2]:
        if r.get("price") is not None:
            keys.append(f"上方压力 {_px(r['price'])}（{r.get('name')}）")
    for a in auxes:
        aseg = a.get("seg") or {}
        if aseg.get("direction") == "down" and not aseg.get("is_sure") and aseg.get("end") is not None:
            keys.append(f"{a['freq']}低点 {_px(aseg['end'])}")
        azs = a.get("zs") or {}
        if a["freq"].startswith("月") and azs.get("zd") is not None:
            keys.append(f"月线中枢 ZD {_px(azs['zd'])}")
    # 去重保序
    seen: set = set()
    ukeys: List[str] = []
    for k in keys:
        if k not in seen:
            seen.add(k)
            ukeys.append(k)

    father = {
        "freq": st["freq_zh"],
        "freq_key": st["freq_key"],
        "role": "主结构",
        "trend": father_trend,
        "trend_zh": _as_zh(father_trend),
        "phase": phase,
        "phase_zh": phase_zh,
        "label": f"{phase_zh}（{_as_zh(father_trend)}）",
        "text": father_text,
        "bias": "偏多" if father_trend == "up" else ("偏空" if father_trend == "down" else "中性"),
    }
    return {
        "alignment": alignment,
        "alignment_zh": alignment_zh,
        "conclusion": conclusion,
        "father": father,
        "child": child_out,
        "aux": aux_out,
        "keys": ukeys[:8],
    }


# ---------------------------------------------------------------------------
# 结构定位（structure_now）
# ---------------------------------------------------------------------------


def _build_structure_now(
    st: Dict[str, Any],
    report: Any,
    recent: Dict[str, Any],
    children: List[Dict[str, Any]],
    auxes: List[Dict[str, Any]],
    levels: Dict[str, Any],
    phase: str,
    phase_zh: str,
    price: float,
    empty: Dict[str, Any],
    holding: Dict[str, Any],
    joint: Dict[str, Any],
) -> Dict[str, Any]:
    seg = st.get("seg") or {}
    bi = st.get("bi") or {}
    ubi = st.get("ubi") or {}
    zs = st.get("zs") or {}
    bs = st.get("bi_state") or {}
    zd, zg, gg, dd = _f(zs.get("zd")), _f(zs.get("zg")), _f(zs.get("gg")), _f(zs.get("dd"))
    inval = levels.get("invalidation") or {}
    inval_p = _f(inval.get("price"))
    defend_p = _f((levels.get("defend") or {}).get("price"))
    hard_p = _f((levels.get("hard_stop") or {}).get("price"))
    entry = (empty.get("plan") or {}).get("entry_zone") or []
    targets = (empty.get("plan") or {}).get("targets") or []
    primary = children[0] if children else None
    aux_bear = [a for a in auxes if a.get("bias") == "bearish"]
    aux_bull = [a for a in auxes if a.get("bias") == "bullish"]

    # 最新笔文本
    bi_parts: List[str] = []
    if bi.get("direction"):
        bi_parts.append(f"{_short_dt(bi.get('begin_dt'))} {_px(bi.get('begin'))}→{_short_dt(bi.get('end_dt'))} {_px(bi.get('end'))} {_dir_zh(bi.get('direction'))}笔（{'已确认' if bi.get('is_sure') else '未确认'}）")
    state_zh = bs.get("state_zh") or ""
    latest_bi_text = "；".join(bi_parts)
    if state_zh:
        latest_bi_text += f"；笔状态 {bs.get('state')}：{state_zh}" if bs.get("state") else f"；{state_zh}"
    if ubi.get("direction"):
        latest_bi_text += f"；当前未完成笔 {_dir_zh(ubi.get('direction'))}（{_px(ubi.get('begin'))}→{_px(ubi.get('high'))}）"
    latest_bi = {
        "idx": bi.get("idx"),
        "direction": bi.get("direction"),
        "direction_zh": _dir_zh(bi.get("direction")),
        "begin_dt": bi.get("begin_dt"),
        "begin": bi.get("begin"),
        "end_dt": bi.get("end_dt"),
        "end": bi.get("end"),
        "is_sure": bi.get("is_sure"),
        "state": bs.get("state"),
        "state_zh": state_zh,
        "ubi": ubi,
        "text": latest_bi_text,
    }
    latest_seg_text = ""
    if seg.get("direction"):
        latest_seg_text = f"{_short_dt(seg.get('begin_dt'))} {_px(seg.get('begin'))}→{_short_dt(seg.get('end_dt'))} {_px(seg.get('end'))} {_dir_zh(seg.get('direction'))}段（{'已确认' if seg.get('is_sure') else '未确认'}）"
    latest_seg = {
        "idx": seg.get("idx"),
        "direction": seg.get("direction"),
        "direction_zh": _dir_zh(seg.get("direction")),
        "begin_dt": seg.get("begin_dt"),
        "begin": seg.get("begin"),
        "end_dt": seg.get("end_dt"),
        "end": seg.get("end"),
        "is_sure": seg.get("is_sure"),
        "text": latest_seg_text,
    }
    zone, zone_zh = _zone_of(price, zs)
    active_zs = {
        "idx": zs.get("idx"),
        "zd": _r(zd), "zg": _r(zg), "dd": _r(dd), "gg": _r(gg),
        "sdt": zs.get("sdt"), "edt": zs.get("edt"),
        "zone": zone, "zone_zh": zone_zh,
        "lines": zs.get("lines"), "sure": zs.get("is_sure"),
        "text": f"日线中枢 #{zs.get('idx')}：ZD {_px(zd)} / ZG {_px(zg)} / DD {_px(dd)} / GG {_px(gg)}（{_short_dt(zs.get('sdt'))}~{_short_dt(zs.get('edt'))}，{zs.get('lines') or '—'} 段）" if zs else "无有效中枢",
    }

    # 背驰
    div = st.get("divergence") or {}
    div_has = False
    div_stale = bool(div.get("stale", True)) if div else True
    div_text = "近端无有效背驰"
    if div and div.get("bsp_type"):
        ago = _i(div.get("bars_since_bsp"), None)
        if not div_stale and ago is not None and ago <= 10:
            div_has = True
            div_text = f"近端{div.get('bsp_type')}（{div.get('divergence_kind') or '背驰'}，{ago} 根前，锚定 {_px(_f(div.get('anchor')))}）"
        else:
            div_text = f"最近有效背驰为 {div.get('bsp_type')}（{div.get('divergence_kind') or '背驰'}，{ago} 根前，已失效）；近端无新背驰"
    # 笔力度对比（93 课 bi_state_10）
    try:
        bt = st.get("bottom_top") or {}
        force_txt = ""
        for side, key in (("向上", "up_force"), ("向下", "down_force")):
            fobj = st.get(key) or {}
            if not fobj and report is not None:
                lr = _to_dict(_get(report, "lesson_rules"))
                bs10 = _to_dict(lr.get("bi_state_10"))
                fobj = _to_dict(bs10.get(key))
            if fobj.get("available"):
                ratio = fobj.get("ratio")
                pr = fobj.get("price_ratio")
                if ratio is not None and float(ratio) < 0.8 and not fobj.get("clear_divergence"):
                    force_txt = f"当前{side}笔力度弱于前一笔（MACD 面积比 {ratio}、价格幅度比 {pr}），但未形成明确背驰"
                elif fobj.get("clear_divergence"):
                    force_txt = f"当前{side}笔出现明确背驰（面积比 {ratio}）"
                    if side == "向下" and phase in ("bottoming", "downtrend"):
                        div_has = True
                break
        if force_txt:
            div_text += "；" + force_txt
    except Exception:
        pass

    # 近端事件（价格行为）
    price_events: List[Dict[str, Any]] = []
    if bi.get("direction") and bi.get("is_sure"):
        price_events.append({"date": bi.get("end_dt"), "kind": "bi", "price": bi.get("end"), "text": f"{_short_dt(bi.get('end_dt'))} {_dir_zh(bi.get('direction'))}笔终点 {_px(bi.get('end'))}"})
    if ubi.get("high") is not None:
        price_events.append({"date": _short_dt(ubi.get("begin_dt")), "kind": "ubi", "price": ubi.get("high"), "text": f"未完成笔高点 {_px(ubi.get('high'))}（{_short_dt(ubi.get('begin_dt'))} 起）"})
    if seg.get("end") is not None:
        price_events.append({"date": seg.get("end_dt"), "kind": "seg", "price": seg.get("end"), "text": f"线段终点 {_px(seg.get('end'))}（{_short_dt(seg.get('end_dt'))}）"})

    # 近期买卖点
    bsp_recent: List[Dict[str, Any]] = []
    for s in (recent.get("bsp_buy_recent") or []) + (recent.get("bsp_sell_recent") or []):
        bsp_recent.append({
            "date": "",
            "type": s["code"],
            "name": s["name"],
            "direction": "buy" if s["direction"] == "bullish" else "sell",
            "price": s.get("anchor"),
            "level": "日线笔/段",
            "is_sure": s.get("confidence") == "confirmed",
            "bars_ago": s["bars_ago"],
            "active": True,
            "text": f"{s['name']}（{_px(s.get('anchor'))}，{s['bars_ago']} 根前）",
        })
    if not bsp_recent:
        bsp_recent.append({
            "date": "",
            "type": "none",
            "name": "近端无标准买卖点",
            "direction": "neutral",
            "price": None,
            "level": "—",
            "is_sure": True,
            "bars_ago": None,
            "active": False,
            "text": f"最近 {60} 根内无标准 BSP；陈旧买卖点（{recent.get('stale_buy_bsp', 0)} 买 / {recent.get('stale_sell_bsp', 0)} 卖）已过滤，不参与决策",
        })

    # steps
    steps: List[Dict[str, str]] = []
    # ① 大级别
    if auxes:
        aux_txt = "；".join(a["text"].rstrip("。") for a in auxes)
        steps.append({"key": "context", "title": "① 大级别背景（周/月）", "text": aux_txt + "。", "status": "warn" if aux_bear else ("ok" if aux_bull else "info")})
    # ② 日线走势
    trend_txt = ""
    if seg.get("direction"):
        trend_txt = f"日线 {_short_dt(seg.get('begin_dt'))} {_px(seg.get('begin'))}→{_short_dt(seg.get('end_dt'))} {_px(seg.get('end'))} {_as_zh(seg.get('direction'))}段（{'已确认' if seg.get('is_sure') else '未确认'}）；"
    steps.append({"key": "trend", "title": "② 日线走势", "text": f"{trend_txt}当前阶段：{phase_zh}（{_as_zh(_phase_trend(phase))}）。", "status": "info"})
    # ③ 中枢位置
    pos_txt = ""
    if zs:
        pos_txt = f"最近中枢 #{zs.get('idx')}：ZD {_px(zd)} / ZG {_px(zg)} / DD {_px(dd)} / GG {_px(gg)}（{_short_dt(zs.get('sdt'))}~{_short_dt(zs.get('edt'))}）；现价 {_px(price)} {zone_zh}，距 ZG {_pct(price, zg) if zg else 0:.1f}%。"
    steps.append({"key": "zs", "title": "③ 日线中枢与位置", "text": pos_txt or "无有效中枢", "status": "ok" if zone in ("above_zg", "above_gg", "in_zs") else "warn"})
    # ④ 最近一笔
    steps.append({"key": "bi", "title": "④ 日线最近一笔", "text": latest_bi_text + "。", "status": "info"})
    # ⑤ 笔状态与分型
    fx_txt = (st.get("fx_summary") or "").split("；")[0]
    if len(fx_txt) > 110:
        fx_txt = fx_txt[:110] + "…"
    steps.append({
        "key": "state",
        "title": "⑤ 当前 K 线所处的笔/分型状态",
        "text": f"笔状态 {bs.get('state') or '—'}：{state_zh or '—'}；{fx_txt}" + (f"；现价 {_px(price)} 自未完成笔高点 {_px(ubi.get('high'))} 回落 {abs(_pct(price, _f(ubi.get('high'))) or 0):.1f}%" if ubi.get("high") else "") + "。",
        "status": "warn" if (bs.get("direction") == "up" and _i(bs.get("phase"), 0) == 0) else "info",
    })
    # ⑥ 子级确认
    if children:
        cparts = []
        for c in children:
            cparts.append(f"{c['freq']}：{c['text']}")
        cstatus = "ok" if any(c["confirm"] == "confirm" for c in children) and all(c["confirm"] == "confirm" for c in children) else "warn"
        steps.append({"key": "child", "title": "⑥ 子级确认（60m/30m）", "text": "；".join(cparts) + "。", "status": cstatus})
    else:
        steps.append({"key": "child", "title": "⑥ 子级确认（60m/30m）", "text": "无子级数据：仅按日线结构判断，结论置信度降低。", "status": "warn"})
    # ⑦ 交易含义
    steps.append({
        "key": "conclusion",
        "title": "⑦ 交易含义",
        "text": f"空仓：{empty['worth_buying_zh']}（{empty['verdict_zh']}）；持仓：{holding['action_zh']}。"
        + (f" 失效位 {_px(inval_p)}（{inval.get('name')}）；" if inval_p is not None else "")
        + (f"回踩买区 {_px(entry[0])}–{_px(entry[1])}；" if len(entry) == 2 and entry[0] is not None and entry[1] is not None else "")
        + (f"第一目标 {_px(targets[0]['price'])}。" if targets else ""),
        "status": "ok" if empty["worth_buying"] != "no" else "warn",
    })

    # 规则摘要
    tf = st.get("trend_formation") or {}
    up = tf.get("uptrend") or {}
    dn = tf.get("downtrend") or {}
    mr = st.get("ma_rotation") or {}
    bt = st.get("bottom_top") or {}
    btm = bt.get("bottom") or {}
    top = bt.get("top") or {}
    rules = {
        "trend_formation": {
            "uptrend": {"formed": bool(up.get("formed")), "status_zh": up.get("status_zh") or "", "base": (up.get("base") or {}).get("type"), "base_date": (up.get("base") or {}).get("date"), "zs": (up.get("zs") or {}).get("idx")},
            "downtrend": {"formed": bool(dn.get("formed")), "status_zh": dn.get("status_zh") or "", "base": (dn.get("base") or {}).get("type"), "base_date": (dn.get("base") or {}).get("date"), "zs": (dn.get("zs") or {}).get("idx")},
            "text": f"第107课：上涨趋势{'已形成' if up.get('formed') else '未形成'}（{up.get('status_zh') or '—'}）；下跌趋势{'已形成' if dn.get('formed') else '未形成'}（{dn.get('status_zh') or '—'}）",
        },
        "ma_rotation": {
            "class": mr.get("class"),
            "class_zh": mr.get("class_zh") or "",
            "conquered_count": (mr.get("stats") or {}).get("conquered_count"),
            "missing_period": (mr.get("stats") or {}).get("missing_period"),
            "text": f"第106课：{mr.get('class_zh') or '—'}；已攻克 {((mr.get('stats') or {}).get('conquered_count')) if mr else '—'}/8 条均线",
        },
        "bottom_top": {
            "bottom": {"status_zh": btm.get("status_zh") or "", "event_date": btm.get("event_date") or "", "bars_ago": btm.get("bars_ago"), "stale": btm.get("stale", True)},
            "top": {"status_zh": top.get("status_zh") or "", "event_date": top.get("event_date") or "", "bars_ago": top.get("bars_ago"), "stale": top.get("stale", True)},
            "text": f"第108课：底部构造{btm.get('status_zh') or '—'}（{btm.get('event_date') or '—'}，{'陈旧' if btm.get('stale', True) else '近期'}）；顶部构造{top.get('status_zh') or '—'}（{top.get('event_date') or '—'}，{'陈旧' if top.get('stale', True) else '近期'}）",
        },
        "bi_state": {"state": bs.get("state"), "state_zh": state_zh, "text": f"第93课：笔状态 {bs.get('state') or '—'}（{state_zh or '—'}）"},
    }

    # summary / label / position_zh
    summary_parts: List[str] = []
    if seg.get("direction"):
        summary_parts.append(f"日线 {_short_dt(seg.get('begin_dt'))} {_px(seg.get('begin'))} 以来{_as_zh(seg.get('direction'))}段{'尚未确认' if not seg.get('is_sure') else '已确认'}")
    if bi.get("direction") and ubi.get("direction"):
        summary_parts.append(f"最新已确认笔 {_px(bi.get('begin'))}→{_px(bi.get('end'))}（{_short_dt(bi.get('end_dt'))}），当前未完成{_dir_zh(ubi.get('direction'))}笔 {_px(ubi.get('begin'))}→{_px(ubi.get('high'))}，现价 {_px(price)} 自高点回落 {abs(_pct(price, _f(ubi.get('high'))) or 0):.1f}%")
    elif bi.get("direction"):
        summary_parts.append(f"最新笔 {_px(bi.get('begin'))}→{_px(bi.get('end'))}（{_dir_zh(bi.get('direction'))}）")
    if state_zh:
        summary_parts.append(f"笔状态 {bs.get('state')}：{state_zh}")
    if children:
        summary_parts.append("；".join(f"{c['freq']}{c['confirm_zh']}" for c in children))
    if auxes:
        summary_parts.append("；".join(f"{a['freq']}{a['bias_zh']}" for a in auxes))
    summary = "；".join(summary_parts) + "。" if summary_parts else f"现价 {_px(price)}。"

    label = f"日线·{phase_zh}"
    if seg.get("direction"):
        label += f"（{_short_dt(seg.get('begin_dt'))} {_px(seg.get('begin'))} 以来{'向上' if seg.get('direction') == 'up' else '向下'}段{'，未确认' if not seg.get('is_sure') else ''}）"
    if bi.get("direction") and ubi.get("direction"):
        label += f"；{_short_dt(bi.get('end_dt'))} {_px(bi.get('end'))} 起反弹笔回落中"
    elif bi.get("direction"):
        label += f"；最新{_dir_zh(bi.get('direction'))}笔 {_px(bi.get('end'))}"

    position_zh = (
        f"现价 {_px(price)} 位于最近日线中枢 #{zs.get('idx')} [ZD {_px(zd)}, ZG {_px(zg)}] {zone_zh}"
        + (f"（距 ZG {_pct(price, zg):+.1f}%、距 ZD {_pct(price, zd):+.1f}%）" if zg and zd else "")
        + "。"
    ) if zs else f"现价 {_px(price)}，无有效中枢。"

    trend = _phase_trend(phase)
    return {
        "phase": phase,
        "phase_zh": phase_zh,
        "label": label,
        "summary": summary,
        "trend": trend,
        "trend_zh": _as_zh(trend),
        "position_zh": position_zh,
        "latest_bi": latest_bi,
        "latest_seg": latest_seg,
        "active_zs": active_zs,
        "zs_relation": st.get("zs_relation") or "",
        "steps": steps,
        "divergence": {"has": div_has, "text": div_text},
        "bi_state": {"state": bs.get("state"), "state_zh": state_zh, "text": f"笔状态 {bs.get('state') or '—'}：{state_zh or '—'}"},
        "rules": rules,
        "bsp_recent": bsp_recent,
        "price_events": price_events,
        "invalidation": {"price": _r(inval_p), "name": inval.get("name") or "", "text": inval.get("text") or ""},
        "support": [
            {"price": s["price"], "name": s["name"], "source": s.get("source") or "日线", "distance_pct": s.get("distance_pct")}
            for s in (levels.get("supports") or [])[:5]
        ],
        "resistance": [
            {"price": r["price"], "name": r["name"], "source": r.get("source") or "日线", "distance_pct": r.get("distance_pct")}
            for r in (levels.get("resistances") or [])[:5]
        ],
    }


# ---------------------------------------------------------------------------
# 顶/底事件辅助（供阶段判定与派发使用）
# ---------------------------------------------------------------------------


def _event_recent(ev: Any, n: int) -> bool:
    if not isinstance(ev, dict) or not ev:
        return False
    if ev.get("stale") is True:
        return False
    if ev.get("completed") is False and ev.get("status") not in ("completed", "active", "forming", "进行中", "构造中"):
        return False
    ago = _i(ev.get("bars_ago"), 999)
    return ago is not None and ago <= n


# ---------------------------------------------------------------------------
# 子级窗口推断（调用方未传 window 时）
# ---------------------------------------------------------------------------


def _infer_window(st: Dict[str, Any], children: List[Dict[str, Any]], auxes: List[Dict[str, Any]]) -> Dict[str, Any]:
    seg = st.get("seg") or {}
    bi = st.get("bi") or {}
    recent_start = None
    recent_bars = None
    if seg.get("begin_dt"):
        recent_start = seg["begin_dt"]
    if bi.get("begin_dt") and recent_start:
        # 取较早者（更早的起点）
        recent_start = min(recent_start, bi["begin_dt"]) if len(seg["begin_dt"]) == len(bi["begin_dt"]) else recent_start
    if recent_start:
        try:
            d0 = datetime.strptime(recent_start[:10], "%Y-%m-%d")
            d1 = datetime.strptime(str(st.get("as_of") or st.get("last_dt") or "")[:10], "%Y-%m-%d")
            recent_bars = max(1, (d1 - d0).days)
        except Exception:
            recent_bars = None
    child = None
    if children:
        c0 = children[0]
        child = {
            "freq": c0["freq"],
            "bars": c0["bars"],
            "start": c0["start"],
            "end": c0["end"],
            "required_bars": c0["bars"],
            "reason": "覆盖当前日线最近一段（由调用方窗口决定）",
        }
    return {
        "parent_bars": st.get("bars"),
        "parent_start": st.get("start_dt"),
        "recent_start": recent_start,
        "recent_bars": recent_bars,
        "child": child,
        "aux": [{"freq": a["freq"], "bars": a["bars"]} for a in auxes],
    }


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------


def build_trade_view(
    ctx: Any,
    *,
    report: Any = None,
    child_ctxs: Optional[Sequence[Any]] = None,
    child_reports: Optional[Sequence[Any]] = None,
    parent_ctxs: Optional[Sequence[Any]] = None,
    parent_reports: Optional[Sequence[Any]] = None,
    window: Optional[Dict[str, Any]] = None,
    config: Any = None,
) -> Dict[str, Any]:
    """构建日线交易决策视图。

    Parameters
    ----------
    ctx : AnalysisContext
        父级（默认日线）已构建好的上下文。
    report : AnalysisReport, optional
        父级分析报告；缺省时惰性构建。
    child_ctxs : Sequence
        子级 ctx（60m 优先、30m 次之），或 ``(label, ctx)`` 元组 / dict。
    child_reports : Sequence, optional
        子级 report（与 child_ctxs 一一对应）。
    parent_ctxs : Sequence
        周/月辅助 ctx（或 ``(label, ctx)``）。
    parent_reports : Sequence, optional
        周/月 report（可选，仅作辅助）。
    window : dict, optional
        子级取数窗口说明（由调用方 compute_child_window 传入）。
    config : Any
        预留配置项（当前未使用）。

    Returns
    -------
    dict
        JSON 可序列化的交易视图（见 .audit/trade_view_design.md §3）；异常时返回
        ``{"available": False, "error": "..."}``，不抛出。
    """
    try:
        return _build(ctx, report=report, child_ctxs=child_ctxs, child_reports=child_reports,
                      parent_ctxs=parent_ctxs, parent_reports=parent_reports, window=window, config=config)
    except Exception as exc:  # pragma: no cover - 防御性兜底
        return {
            "available": False,
            "version": VERSION,
            "symbol": str(getattr(ctx, "symbol", "") or ""),
            "freq": _freq_zh(getattr(ctx, "freq", "")),
            "error": f"{type(exc).__name__}: {exc}",
        }


def _build(
    ctx: Any,
    *,
    report: Any,
    child_ctxs: Optional[Sequence[Any]],
    child_reports: Optional[Sequence[Any]],
    parent_ctxs: Optional[Sequence[Any]],
    parent_reports: Optional[Sequence[Any]],
    window: Optional[Dict[str, Any]],
    config: Any,
) -> Dict[str, Any]:
    if report is None:
        report = _build_report(ctx)
    st = _structure(ctx, report, role="parent")
    price = _f(st.get("price"), 0.0) or 0.0
    children_raw = _sort_ctxs(_normalize_ctxs(child_ctxs, child_reports), _CHILD_ORDER)
    parents_raw = _sort_ctxs(_normalize_ctxs(parent_ctxs, parent_reports), _AUX_ORDER)
    child_infos: List[Dict[str, Any]] = []
    for i, it in enumerate(children_raw):
        role = "确认级别（主确认）" if i == 0 else "次级确认"
        child_infos.append(_child_info(it, price, role))
    aux_infos = [_aux_info(it, price) for it in parents_raw]

    recent = _scan_signals(ctx, max_bars=12, stale_bars=60)
    phase, phase_zh = _classify_phase(st, report, price, recent, child_infos)
    levels = _build_levels(st, report, child_infos, aux_infos, price, phase)
    empty = _build_empty(st, report, recent, child_infos, aux_infos, levels, phase, phase_zh, price)
    holding = _build_holding(st, report, recent, child_infos, aux_infos, levels, phase, phase_zh, price, empty)
    joint = _build_joint(st, report, child_infos, aux_infos, levels, phase, phase_zh, price, empty, holding)
    snapshot = _build_structure_now(st, report, recent, child_infos, aux_infos, levels, phase, phase_zh, price, empty, holding, joint)

    # 空仓/持仓要点（放在结构定位之后填充，便于复用）
    opp_points, risk_points = _build_points(st, report, recent, child_infos, aux_infos, levels, phase, price, for_holding=False)
    empty["opportunity"]["points"] = opp_points
    empty["risk"]["points"] = risk_points

    # headline
    child_short = ""
    if child_infos:
        c0 = child_infos[0]
        child_short = f"{c0['freq']}{'已确认止跌' if c0['confirm'] == 'confirm' else ('尚未确认止跌' if c0['confirm'] == 'not_yet' else '仍偏空')}"
    else:
        child_short = "无子级确认"
    empty_short = {
        ("yes", "buy_now"): "空仓可按计划买入",
        ("conditional", "buy_now"): "空仓可按计划轻仓买入",
        ("conditional", "buy_on_pullback"): "空仓等回踩确认",
        ("conditional", "wait_confirm"): "空仓等确认",
        ("no", "avoid"): "空仓回避",
    }.get((empty["worth_buying"], empty["verdict"]), "空仓等待")
    hold_short = {
        "hold": f"持仓守 {_px(_f((levels.get('defend') or {}).get('price')))}",
        "reduce": "持仓减仓",
        "sell": "持仓卖出/大幅减仓",
        "stop_out": "持仓止损",
        "take_profit": "持仓止盈",
    }.get(holding["action"], "持仓持有")
    headline = f"日线{_PHASE_SHORT.get(phase, phase_zh)}，{child_short} → {empty_short}，{hold_short}。"

    # window
    win = dict(window) if isinstance(window, dict) else {}
    inferred = _infer_window(st, child_infos, aux_infos)
    for k, v in inferred.items():
        if k not in win or win.get(k) is None:
            win[k] = v
    if child_infos and isinstance(win.get("child"), dict):
        c0 = child_infos[0]
        win["child"].setdefault("freq", c0["freq"])
        win["child"].setdefault("bars", c0["bars"])
        win["child"].setdefault("start", c0["start"])
        win["child"].setdefault("end", c0["end"])
        win["child"].setdefault("required_bars", win["child"].get("required_bars") or c0["bars"])
    if win.get("aux") is None:
        win["aux"] = [{"freq": a["freq"], "bars": a["bars"]} for a in aux_infos]

    # risk_notes
    risk_notes: List[str] = []
    stale_buy = _i(recent.get("stale_buy_bsp"), 0) or 0
    stale_sell = _i(recent.get("stale_sell_bsp"), 0) or 0
    if stale_buy or stale_sell:
        risk_notes.append(f"已过滤 {stale_buy} 个陈旧买点 / {stale_sell} 个陈旧卖点（bars_ago > 60），不计入交易决策；历史信号只作背景。")
    if child_infos:
        c0 = child_infos[0]
        risk_notes.append(f"子级只取覆盖当前日线最近一段的窗口（{c0['freq']} {c0['bars']} 根：{c0['start']}~{c0['end']}），更早的子级结构未参与确认。")
    else:
        risk_notes.append("未提供子级数据：结论仅按日线结构，置信度降低，需等 60m 确认后再执行。")
    if not aux_infos:
        risk_notes.append("未提供周/月辅助数据：大级别背景缺失。")
    if (st.get("seg") or {}).get("direction") == "up" and not (st.get("seg") or {}).get("is_sure"):
        risk_notes.append("最新日线向上线段尚未确认：若后续确认失败结构将重画，请以收盘价与失效位为准。")
    risk_notes.append("本视图为规则化结构推断，不构成投资建议；停牌/涨跌停/跳空可能使实际成交价偏离计划价位。")

    method = {
        "summary": "日线全历史定最近一段结构；60m/30m 只取覆盖当前段所需窗口做确认；周/月由日线重采样辅助大方向；只采用近端（≤12 根）买卖点与形态，陈旧信号不计入。",
        "rules": [
            "第93课：笔状态（如 (1,0) 向上笔顶分型构造中）",
            "第107课：趋势形成（三买）与底顶构造",
            "第108课：底部/顶部构造（站稳/跌破关键位）",
            "第106课：均线轮动（攻克/跌破均线）",
            "第39课：同级别分解（线段破坏/跌破前高）",
            "第29/33/36课：背驰演化与走势多义性",
            "父子联合：60m/30m 只确认当前日线回调是否结束；周/月只定大方向，不作买卖触发",
        ],
    }

    return {
        "available": True,
        "version": VERSION,
        "symbol": str(_get(report, "symbol") or getattr(ctx, "symbol", "") or ""),
        "freq": st["freq_zh"],
        "freq_key": st["freq_key"],
        "as_of": st["as_of"],
        "current_price": _r(price),
        "headline": headline,
        "window": win,
        "structure_now": snapshot,
        "empty_position": empty,
        "holding": holding,
        "joint": joint,
        "risk_notes": risk_notes,
        "method": method,
    }


__all__ = ["build_trade_view", "VERSION"]
