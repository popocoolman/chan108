from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from chan_fusion import RawBar

DEFAULT_HORIZONS = (1, 3, 5, 10, 20)

# 仿图中的买卖点类型顺序（一类/类一类/二类/类二类/三类/类三类/背驰）
TYPE_CATEGORY_ORDER = [
    "一类买点", "类一类买点", "二类买点", "类二类买点", "三类买点", "类三类买点",
    "下跌盘整背驰", "下跌趋势背驰",
    "一类卖点", "类一类卖点", "二类卖点", "类二类卖点", "三类卖点", "类三类卖点",
    "上涨盘整背驰", "上涨趋势背驰",
]
_TYPE_BASE = {"1": "一类", "1p": "类一类", "2": "二类", "2s": "类二类", "3a": "三类", "3b": "类三类"}


def _ev_dict(ev: Any) -> Dict[str, Any]:
    return ev if isinstance(ev, dict) else ev.to_dict()


def bsp_type_category(ev: Dict[str, Any]) -> str:
    is_buy = bool(ev.get("is_buy", True))
    types = ev.get("types") or []
    t = str(types[0]) if types else ""
    base = _TYPE_BASE.get(t, t or "未知")
    return f"{base}{'买' if is_buy else '卖'}点"


def bsp_divergence_category(ev: Dict[str, Any]) -> Optional[str]:
    div = str(ev.get("divergence_kind") or "")
    is_buy = bool(ev.get("is_buy", True))
    if div == "趋势背驰":
        return "下跌趋势背驰" if is_buy else "上涨趋势背驰"
    if div == "盘整背驰":
        return "下跌盘整背驰" if is_buy else "上涨盘整背驰"
    return None


def _fees_ratio(is_buy: bool, commission_rate: float = 0.00025, min_commission: float = 5.0,
                stamp_duty: float = 0.0005, transfer_fee: float = 0.00001, notional: float = 100000.0) -> float:
    commission = max(notional * commission_rate, min_commission)
    transfer = notional * transfer_fee
    stamp = notional * stamp_duty
    if is_buy:
        total = (commission + transfer) + (commission + transfer + stamp)
    else:
        total = (commission + transfer + stamp) + (commission + transfer)
    return total / max(notional, 1e-9)


def _agg_type_group(ts: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    n = len(ts)
    if n == 0:
        return {
            "count": 0, "success": 0, "fail": 0, "win_rate": 0.0,
            "gross_profit": 0.0, "gross_loss": 0.0, "net_profit": 0.0,
            "give_back_ratio": 0.0, "avg_profit": 0.0, "avg_loss": 0.0, "payoff": 0.0,
            "avg_return_pct": 0.0, "median_return_pct": 0.0,
            "avg_mfe_pct": 0.0, "avg_mae_pct": 0.0, "mfe_mae_ratio": 0.0,
            "avg_hold_bars": 0.0, "max_win_pct": 0.0, "max_loss_pct": 0.0,
            "avg_gain_to_exit_pct": 0.0,
        }
    wins = [t for t in ts if t["pnl_amount"] > 0]
    fails = [t for t in ts if t["pnl_amount"] <= 0]
    gross_profit = sum(t["pnl_amount"] for t in wins)
    gross_loss = -sum(t["pnl_amount"] for t in fails)
    net = gross_profit - gross_loss
    rets = [t["net_return_pct"] for t in ts]
    mfes = [t["mfe_pct"] for t in ts]
    maes = [t["mae_pct"] for t in ts]
    avg_mfe = _mean(mfes)
    avg_mae = _mean(maes)
    avg_win = gross_profit / len(wins) if wins else 0.0
    avg_loss = gross_loss / len(fails) if fails else 0.0
    payoff = (avg_win / avg_loss) if avg_loss > 0 else (999.0 if avg_win > 0 else 0.0)
    return {
        "count": n,
        "success": len(wins),
        "fail": len(fails),
        "win_rate": round(len(wins) / n, 4),
        "gross_profit": round(gross_profit, 2),
        "gross_loss": round(gross_loss, 2),
        "net_profit": round(net, 2),
        "give_back_ratio": round(gross_loss / gross_profit, 4) if gross_profit > 0 else 0.0,
        "avg_profit": round(avg_win, 2),
        "avg_loss": round(avg_loss, 2),
        "payoff": round(payoff, 4),
        "avg_return_pct": round(_mean(rets), 4),
        "median_return_pct": round(_median(rets), 4),
        "avg_mfe_pct": round(avg_mfe, 4),
        "avg_mae_pct": round(avg_mae, 4),
        "mfe_mae_ratio": round(avg_mfe / abs(avg_mae), 4) if abs(avg_mae) > 1e-9 else 0.0,
        "avg_hold_bars": round(_mean([t["hold_bars"] for t in ts]), 2),
        "max_win_pct": round(max(rets), 4),
        "max_loss_pct": round(min(rets), 4),
        "avg_gain_to_exit_pct": round(_mean(rets), 4),
    }


def evaluate_type_trades(
    bars: Sequence[RawBar],
    events: Sequence[Any],
    max_hold_bars: int = 60,
    notional: float = 100000.0,
    max_delay_bars: Optional[int] = 10,
    max_price_deviation_pct: Optional[float] = 0.08,
    tick: float = 0.01,
    hold_until_opposite: bool = False,
) -> Dict[str, Any]:
    """按买卖点类型独立复现交易（仿图统计表）。

    - 每个因果确认信号独立开一笔交易（买点做多；卖点做空/规避口径，方向调整后盈利为正）；
    - 入场：signal_bar 次日开盘（买加 1 tick 滑点 / 卖减 1 tick）；
    - 出场：之后首个可交易的反向买卖点次日开盘；否则持有至 max_hold_bars 根后的收盘；
      分钟级别遵守 T+1（出场日必须晚于入场日）；
    - ``hold_until_opposite=False``（默认）保持上述 60 根到期口径；设为 True 时按第17课
      「二类买点后必有第三段向上次级别走势」持有至反向买卖点（次级别走势完成）——
      不再因 max_hold_bars 强制平仓，若无反向买卖点则持有至数据末根收盘；
    - 费用：佣金 0.025%（最低5元）+ 过户费 0.001% + 印花税 0.05%（卖出）；
    - 金额口径：每笔按 notional 固定名义本金折算盈亏（与图中“盈利/亏损/净利润”同口径）。
    """
    n = len(bars)
    if n < 3 or not events:
        empty = {c: _agg_type_group([]) for c in TYPE_CATEGORY_ORDER}
        return {"meta": {"horizon": max_hold_bars, "notional": notional, "hold_until_opposite": bool(hold_until_opposite)}, "categories": empty, "by_level": {}}

    daily = not bars[0].freq.is_intraday if getattr(bars[0], "freq", None) else True
    fee_ratio = _fees_ratio(True, notional=notional)

    tradable: List[Dict[str, Any]] = []
    for raw in events:
        ev = _ev_dict(raw)
        sb = int(ev.get("signal_bar", -1))
        eb = int(ev.get("exec_bar", sb + 1))
        if sb < 0 or sb >= n or eb >= n:
            continue
        if max_delay_bars is not None and int(ev.get("delay_bars", 0)) > int(max_delay_bars):
            continue
        p = float(ev.get("price", 0.0) or 0.0)
        if max_price_deviation_pct is not None and p > 0:
            if abs(float(bars[sb].close) - p) / p > float(max_price_deviation_pct):
                continue
        tradable.append(ev)

    trades: List[Dict[str, Any]] = []
    for ev in tradable:
        entry_i = int(ev["exec_bar"])
        if entry_i >= n:
            continue
        is_buy = bool(ev.get("is_buy", True))
        entry_raw = float(bars[entry_i].open)
        if entry_raw <= 0:
            continue
        entry_px = entry_raw + tick if is_buy else entry_raw - tick
        if entry_px <= 0:
            continue
        entry_date = bars[entry_i].dt.date()

        exit_i: Optional[int] = None
        exit_kind = "horizon"
        for opp in tradable:
            if bool(opp.get("is_buy", True)) == is_buy:
                continue
            if int(opp.get("signal_bar", -1)) <= int(ev["signal_bar"]):
                continue
            oi = int(opp.get("exec_bar", -1))
            if oi <= entry_i or oi >= n:
                continue
            if not daily and bars[oi].dt.date() <= entry_date:
                continue
            exit_i = oi
            exit_kind = "opposite_bsp"
            break

        horizon_i = min(entry_i + max(1, int(max_hold_bars)) - 1, n - 1)
        if hold_until_opposite:
            # 第17课：持有至反向买卖点（次级别走势完成），不因 max_hold_bars 强制到期
            if exit_i is None:
                exit_i = n - 1
                exit_kind = "end_of_data"
        elif exit_i is None or exit_i > horizon_i:
            exit_i = horizon_i
            exit_kind = "horizon"
        if exit_kind == "horizon" and not daily and bars[exit_i].dt.date() <= entry_date:
            nxt = next((j for j in range(entry_i + 1, n) if bars[j].dt.date() > entry_date), None)
            exit_i = nxt if nxt is not None else n - 1
        if exit_i <= entry_i:
            exit_i = min(entry_i + 1, n - 1)
        if exit_kind in ("horizon", "end_of_data"):
            exit_raw = float(bars[exit_i].close)
        else:
            exit_raw = float(bars[exit_i].open)
        if exit_raw <= 0:
            continue
        exit_px = exit_raw - tick if is_buy else exit_raw + tick
        if exit_px <= 0:
            continue

        gross_ret = (exit_px - entry_px) / entry_px if is_buy else (entry_px - exit_px) / entry_px
        net_ret = gross_ret - fee_ratio
        pnl_amount = notional * net_ret

        highs = [float(bars[j].high) for j in range(entry_i, exit_i + 1)]
        lows = [float(bars[j].low) for j in range(entry_i, exit_i + 1)]
        if is_buy:
            mfe = max(highs) / entry_px - 1.0
            mae = min(lows) / entry_px - 1.0
        else:
            mfe = 1.0 - min(lows) / entry_px
            mae = 1.0 - max(highs) / entry_px

        cats = [bsp_type_category(ev)]
        dcat = bsp_divergence_category(ev)
        if dcat:
            cats.append(dcat)
        trades.append(
            {
                "categories": cats,
                "level": "线段级" if ev.get("is_seg") else "笔级",
                "is_buy": is_buy,
                "label": ev.get("label", ""),
                "signal_dt": ev.get("signal_dt", ""),
                "entry_dt": str(bars[entry_i].dt)[:19],
                "exit_dt": str(bars[exit_i].dt)[:19],
                "exit_kind": exit_kind,
                "entry_price": round(entry_px, 4),
                "exit_price": round(exit_px, 4),
                "net_return_pct": round(net_ret * 100.0, 4),
                "gross_return_pct": round(gross_ret * 100.0, 4),
                "pnl_amount": round(pnl_amount, 2),
                "mfe_pct": round(mfe * 100.0, 4),
                "mae_pct": round(mae * 100.0, 4),
                "hold_bars": exit_i - entry_i,
            }
        )

    categories = {cat: _agg_type_group([t for t in trades if cat in t["categories"]]) for cat in TYPE_CATEGORY_ORDER}
    by_level: Dict[str, Dict[str, Any]] = {}
    for cat in TYPE_CATEGORY_ORDER:
        by_level[cat] = {
            lvl: _agg_type_group([t for t in trades if cat in t["categories"] and t["level"] == lvl])
            for lvl in ("笔级", "线段级")
        }
        categories[cat]["by_level"] = {
            lvl: {
                "count": g["count"],
                "win_rate": g["win_rate"],
                "avg_return_pct": g["avg_return_pct"],
            }
            for lvl, g in by_level[cat].items()
            if g["count"] > 0
        }
    return {
        "meta": {
            "horizon": int(max_hold_bars),
            "notional": float(notional),
            "max_delay_bars": max_delay_bars,
            "max_price_deviation_pct": max_price_deviation_pct,
            "fee_ratio_round_trip": round(fee_ratio, 6),
            "hold_until_opposite": bool(hold_until_opposite),
            "note": "买点做多；卖点按方向调整（卖后下跌为盈利）；每笔独立、次日开盘成交、反向买卖点或到期收盘平仓；hold_until_opposite=True 时为反向买卖点或数据末根收盘",
        },
        "categories": categories,
        "by_level": by_level,
        "trade_count": len(trades),
        "trades": trades,
    }


def merge_type_stats(results: Sequence[Any]) -> Dict[str, Any]:
    """合并多个标的的 type_stats（优先用原始逐笔交易精确汇总，保留中位数）。"""
    all_trades: List[Dict[str, Any]] = []
    for r in results:
        ts = getattr(r, "type_stats", None) or {}
        all_trades.extend(ts.get("trades") or [])
    if all_trades:
        out: Dict[str, Any] = {}
        for cat in TYPE_CATEGORY_ORDER:
            sub = [t for t in all_trades if cat in t.get("categories", [])]
            g = _agg_type_group(sub)
            by_level: Dict[str, Any] = {}
            for lvl in ("笔级", "线段级"):
                lsub = [t for t in sub if t.get("level") == lvl]
                if lsub:
                    lg = _agg_type_group(lsub)
                    by_level[lvl] = {
                        "count": lg["count"],
                        "win_rate": lg["win_rate"],
                        "avg_return_pct": lg["avg_return_pct"],
                    }
            g["by_level"] = by_level
            out[cat] = g
        return out

    acc: Dict[str, Dict[str, Any]] = {}
    for cat in TYPE_CATEGORY_ORDER:
        acc[cat] = {
            "trades": [],
            "count": 0, "success": 0, "fail": 0,
            "gross_profit": 0.0, "gross_loss": 0.0, "net_profit": 0.0,
            "_ret_w": 0.0, "_mfe_w": 0.0, "_mae_w": 0.0, "_hold_w": 0.0,
            "max_win_pct": None, "max_loss_pct": None,
            "_by_level": {"笔级": [0, 0, 0.0], "线段级": [0, 0, 0.0]},
        }
    for r in results:
        ts = getattr(r, "type_stats", None) or {}
        for cat, g in (ts.get("categories") or {}).items():
            if cat not in acc:
                continue
            n = int(g.get("count", 0))
            if n <= 0:
                continue
            a = acc[cat]
            a["count"] += n
            a["success"] += int(g.get("success", 0))
            a["fail"] += int(g.get("fail", 0))
            a["gross_profit"] += float(g.get("gross_profit", 0.0))
            a["gross_loss"] += float(g.get("gross_loss", 0.0))
            a["net_profit"] += float(g.get("net_profit", 0.0))
            a["_ret_w"] += float(g.get("avg_return_pct", 0.0)) * n
            a["_mfe_w"] += float(g.get("avg_mfe_pct", 0.0)) * n
            a["_mae_w"] += float(g.get("avg_mae_pct", 0.0)) * n
            a["_hold_w"] += float(g.get("avg_hold_bars", 0.0)) * n
            mw = g.get("max_win_pct")
            ml = g.get("max_loss_pct")
            if mw is not None and (a["max_win_pct"] is None or mw > a["max_win_pct"]):
                a["max_win_pct"] = mw
            if ml is not None and (a["max_loss_pct"] is None or ml < a["max_loss_pct"]):
                a["max_loss_pct"] = ml
            for lvl in ("笔级", "线段级"):
                lg = ((ts.get("by_level") or {}).get(cat) or {}).get(lvl) or {}
                ln = int(lg.get("count", 0))
                if ln > 0:
                    a["_by_level"][lvl][0] += ln
                    a["_by_level"][lvl][1] += int(lg.get("success", 0))
                    a["_by_level"][lvl][2] += float(lg.get("avg_return_pct", 0.0)) * ln
    out: Dict[str, Any] = {}
    for cat, a in acc.items():
        n = a["count"]
        if n == 0:
            out[cat] = _agg_type_group([])
            out[cat]["by_level"] = {}
            continue
        gp, gl = a["gross_profit"], a["gross_loss"]
        wins = a["success"]
        fails = a["fail"]
        avg_win = gp / wins if wins else 0.0
        avg_loss = gl / fails if fails else 0.0
        by_level = {}
        for lvl, (ln, ls, lret) in a["_by_level"].items():
            if ln > 0:
                by_level[lvl] = {
                    "count": ln,
                    "win_rate": round(ls / ln, 4),
                    "avg_return_pct": round(lret / ln, 4),
                }
        out[cat] = {
            "count": n,
            "success": wins,
            "fail": fails,
            "win_rate": round(wins / n, 4),
            "gross_profit": round(gp, 2),
            "gross_loss": round(gl, 2),
            "net_profit": round(a["net_profit"], 2),
            "give_back_ratio": round(gl / gp, 4) if gp > 0 else 0.0,
            "avg_profit": round(avg_win, 2),
            "avg_loss": round(avg_loss, 2),
            "payoff": round(avg_win / avg_loss, 4) if avg_loss > 0 else (999.0 if avg_win > 0 else 0.0),
            "avg_return_pct": round(a["_ret_w"] / n, 4),
            "median_return_pct": 0.0,
            "avg_mfe_pct": round(a["_mfe_w"] / n, 4),
            "avg_mae_pct": round(a["_mae_w"] / n, 4),
            "mfe_mae_ratio": round((a["_mfe_w"] / n) / abs(a["_mae_w"] / n), 4) if abs(a["_mae_w"] / n) > 1e-9 else 0.0,
            "avg_hold_bars": round(a["_hold_w"] / n, 2),
            "max_win_pct": a["max_win_pct"],
            "max_loss_pct": a["max_loss_pct"],
            "by_level": by_level,
        }
    return out


def _mean(values: Sequence[float]) -> float:
    return sum(values) / float(len(values)) if values else 0.0


def _median(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    m = len(s) // 2
    return s[m] if len(s) % 2 == 1 else (s[m - 1] + s[m]) / 2.0


def _group_key(ev: Dict[str, Any]) -> Tuple[str, str]:
    label = str(ev.get("label", "?"))
    level = "线段级" if ev.get("is_seg") else "笔级"
    return label, level


def compute_event_study(
    bars: Sequence[RawBar],
    events: Sequence[Dict[str, Any]],
    horizons: Sequence[int] = DEFAULT_HORIZONS,
) -> Dict[str, Any]:
    """买卖点信号的事件研究：信号次日开盘入场、持有 h 根收盘的前瞻收益。

    对卖点取方向调整后收益（下跌为正），用于评估卖点是否真的规避了下跌；
    ``edge_pct`` 为相对全样本无条件同期收益的超额（已按方向调整）。
    """
    n = len(bars)
    if n < 3:
        return {"horizons": list(horizons), "baseline": {}, "by_label": {}, "by_type": {}}

    def _fwd(exec_idx: int, h: int) -> Optional[float]:
        if exec_idx >= n:
            return None
        entry = float(bars[exec_idx].open)
        end_idx = min(exec_idx + h - 1, n - 1)
        exit_px = float(bars[end_idx].close)
        if entry <= 0:
            return None
        return exit_px / entry - 1.0

    # 无条件基准：每个交易日次日开盘买入持有 h 根
    baseline: Dict[str, Dict[str, float]] = {}
    base_vals: Dict[int, List[float]] = {h: [] for h in horizons}
    for i in range(1, n - 1):
        for h in horizons:
            r = _fwd(i, h)
            if r is not None:
                base_vals[h].append(r)
    for h in horizons:
        vals = base_vals[h]
        baseline[str(h)] = {
            "avg_return_pct": round(_mean(vals) * 100.0, 4),
            "median_return_pct": round(_median(vals) * 100.0, 4),
            "win_rate": round(sum(1 for v in vals if v > 0) / len(vals), 4) if vals else 0.0,
        }

    rows: List[Dict[str, Any]] = []
    for ev in events:
        exec_idx = int(ev.get("exec_bar", int(ev.get("signal_bar", 0)) + 1))
        is_buy = bool(ev.get("is_buy", True))
        label = str(ev.get("label", "?"))
        level = "线段级" if ev.get("is_seg") else "笔级"
        types = ev.get("types") or []
        btype = str(types[0]) if types else "?"
        div = str(ev.get("divergence_kind") or "")
        for h in horizons:
            raw = _fwd(exec_idx, h)
            if raw is None:
                continue
            fav = raw if is_buy else -raw
            base_raw = baseline[str(h)]["avg_return_pct"] / 100.0
            base_fav = base_raw if is_buy else -base_raw
            rows.append(
                {
                    "label": label,
                    "level": level,
                    "type": btype,
                    "divergence": div,
                    "is_buy": is_buy,
                    "horizon": h,
                    "raw_return": raw,
                    "favorable_return": fav,
                    "edge": fav - base_fav,
                }
            )

    def _agg(rows_in: List[Dict[str, Any]]) -> Dict[str, Any]:
        out: Dict[str, Any] = {"count": 0, "horizons": {}}
        if not rows_in:
            return out
        ev_keys = {(r["label"], r["level"], r["is_buy"], r["horizon"]) for r in rows_in}
        out["count"] = len(ev_keys)
        for h in horizons:
            hs = [r for r in rows_in if r["horizon"] == h]
            if not hs:
                continue
            favs = [r["favorable_return"] for r in hs]
            raws = [r["raw_return"] for r in hs]
            edges = [r["edge"] for r in hs]
            out["horizons"][str(h)] = {
                "avg_raw_pct": round(_mean(raws) * 100.0, 4),
                "avg_favorable_pct": round(_mean(favs) * 100.0, 4),
                "median_favorable_pct": round(_median(favs) * 100.0, 4),
                "win_rate": round(sum(1 for x in favs if x > 0) / len(favs), 4),
                "edge_pct": round(_mean(edges) * 100.0, 4),
            }
        return out

    by_label: Dict[str, Any] = {}
    label_keys = sorted({(r["label"], r["level"], r["is_buy"]) for r in rows})
    for label, level, is_buy in label_keys:
        subset = [r for r in rows if r["label"] == label and r["level"] == level and r["is_buy"] == is_buy]
        key = f"{label}|{level}"
        by_label[key] = _agg(subset)
        by_label[key]["is_buy"] = is_buy
        by_label[key]["label"] = label
        by_label[key]["level"] = level

    by_type: Dict[str, Any] = {}
    type_keys = sorted({(r["type"], r["level"], r["is_buy"]) for r in rows})
    for btype, level, is_buy in type_keys:
        subset = [r for r in rows if r["type"] == btype and r["level"] == level and r["is_buy"] == is_buy]
        key = f"{'B' if is_buy else 'S'}{btype}|{level}"
        by_type[key] = _agg(subset)
        by_type[key]["is_buy"] = is_buy
        by_type[key]["type"] = btype
        by_type[key]["level"] = level

    return {
        "horizons": list(horizons),
        "baseline": baseline,
        "by_label": by_label,
        "by_type": by_type,
    }


def _pool_trades(results: Sequence[Any]) -> Dict[str, Any]:
    all_trades: List[Dict[str, Any]] = []
    for r in results:
        all_trades.extend(r.trades)
    if not all_trades:
        return {
            "trades": 0,
            "win_rate": 0.0,
            "profit_factor": 0.0,
            "avg_return_pct": 0.0,
            "median_return_pct": 0.0,
            "total_pnl": 0.0,
            "avg_hold_bars": 0.0,
        }
    pnls = [t["pnl"] for t in all_trades]
    rets = [t["return_pct"] / 100.0 for t in all_trades]
    wins = [p for p in pnls if p > 0]
    losses = [-p for p in pnls if p < 0]
    gw, gl = sum(wins), sum(losses)
    return {
        "trades": len(all_trades),
        "win_rate": round(len(wins) / len(all_trades), 4),
        "profit_factor": round(gw / gl, 4) if gl > 0 else (999.0 if gw > 0 else 0.0),
        "avg_return_pct": round(_mean(rets) * 100.0, 4),
        "median_return_pct": round(_median(rets) * 100.0, 4),
        "total_pnl": round(sum(pnls), 2),
        "avg_hold_bars": round(_mean([t["hold_bars"] for t in all_trades]), 2),
    }


def _trade_breakdown(results: Sequence[Any], key_field: str) -> Dict[str, Any]:
    grouped: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in results:
        for t in r.trades:
            key = str(t.get(key_field) or "?")
            grouped[key].append(t)
    out: Dict[str, Any] = {}
    for key, trades in sorted(grouped.items()):
        pnls = [t["pnl"] for t in trades]
        rets = [t["return_pct"] / 100.0 for t in trades]
        wins = [p for p in pnls if p > 0]
        losses = [-p for p in pnls if p < 0]
        gw, gl = sum(wins), sum(losses)
        out[key] = {
            "trades": len(trades),
            "win_rate": round(len(wins) / len(trades), 4),
            "profit_factor": round(gw / gl, 4) if gl > 0 else (999.0 if gw > 0 else 0.0),
            "avg_return_pct": round(_mean(rets) * 100.0, 4),
            "total_pnl": round(sum(pnls), 2),
            "avg_hold_bars": round(_mean([t["hold_bars"] for t in trades]), 2),
        }
    return out


def _merge_event_studies(results: Sequence[Any]) -> Dict[str, Any]:
    """合并各标的的 event_study（按 count 加权平均）。"""
    merged: Dict[str, Dict[str, Any]] = {}
    for r in results:
        es = getattr(r, "event_study", None) or {}
        for key, group in (es.get("by_label") or {}).items():
            dst = merged.setdefault(
                key,
                {
                    "count": 0,
                    "is_buy": group.get("is_buy"),
                    "label": group.get("label"),
                    "level": group.get("level"),
                    "horizons": {},
                },
            )
            n = int(group.get("count", 0))
            dst["count"] += n
            for h, stats in (group.get("horizons") or {}).items():
                hd = dst["horizons"].setdefault(
                    h,
                    {"_w": 0.0, "avg_raw_pct": 0.0, "avg_favorable_pct": 0.0, "win_rate": 0.0, "edge_pct": 0.0, "n": 0},
                )
                hd["_w"] += stats.get("avg_favorable_pct", 0.0) * n
                hd["avg_raw_pct"] += stats.get("avg_raw_pct", 0.0) * n
                hd["avg_favorable_pct"] += stats.get("avg_favorable_pct", 0.0) * n
                hd["win_rate"] += stats.get("win_rate", 0.0) * n
                hd["edge_pct"] += stats.get("edge_pct", 0.0) * n
                hd["n"] += n
    out: Dict[str, Any] = {}
    for key, group in merged.items():
        n = max(1, int(group["count"]))
        horizons = {}
        for h, hd in group["horizons"].items():
            horizons[h] = {
                "avg_raw_pct": round(hd["avg_raw_pct"] / n, 4),
                "avg_favorable_pct": round(hd["avg_favorable_pct"] / n, 4),
                "win_rate": round(hd["win_rate"] / n, 4),
                "edge_pct": round(hd["edge_pct"] / n, 4),
            }
        out[key] = {
            "count": group["count"],
            "is_buy": group["is_buy"],
            "label": group["label"],
            "level": group["level"],
            "horizons": horizons,
        }
    return out


def aggregate_results(results: Sequence[Any]) -> Dict[str, Any]:
    """跨标的总汇总：收益/回撤/夏普、交易统计、买卖点事件研究、重绘率。"""
    if not results:
        return {"symbols": [], "summary": {}, "trades_by_entry": {}, "trades_by_exit": {}, "event_by_label": {}}

    per_symbol = []
    for r in results:
        s = r.summary
        per_symbol.append(
            {
                "symbol": r.symbol,
                "freq": r.freq,
                "start_dt": r.start_dt,
                "end_dt": r.end_dt,
                "bar_count": r.bar_count,
                "total_return": s.get("strategy_total_return", 0.0),
                "annual_return": s.get("strategy_annual_return", 0.0),
                "max_drawdown": s.get("strategy_max_drawdown", 0.0),
                "sharpe": s.get("strategy_sharpe", 0.0),
                "benchmark_return": s.get("benchmark_total_return", 0.0),
                "excess_return": s.get("excess_total_return", 0.0),
                "trades": s.get("trade_stats", {}).get("trades", 0),
                "win_rate": s.get("trade_stats", {}).get("win_rate", 0.0),
                "profit_factor": s.get("trade_stats", {}).get("profit_factor", 0.0),
                "avg_trade_return": s.get("trade_stats", {}).get("avg_return_pct", 0.0),
                "signal_events": r.signal_stats.get("events", 0),
                "repaint_sure_rate": r.signal_stats.get("repaint_sure_rate", 0.0),
            }
        )

    totals = {
        "symbols": len(results),
        "mean_total_return": round(_mean([x["total_return"] for x in per_symbol]), 4),
        "median_total_return": round(_median([x["total_return"] for x in per_symbol]), 4),
        "mean_annual_return": round(_mean([x["annual_return"] for x in per_symbol]), 4),
        "mean_max_drawdown": round(_mean([x["max_drawdown"] for x in per_symbol]), 4),
        "mean_sharpe": round(_mean([x["sharpe"] for x in per_symbol]), 4),
        "mean_benchmark_return": round(_mean([x["benchmark_return"] for x in per_symbol]), 4),
        "mean_excess_return": round(_mean([x["excess_return"] for x in per_symbol]), 4),
        "positive_symbols": sum(1 for x in per_symbol if x["total_return"] > 0),
        "outperform_symbols": sum(1 for x in per_symbol if x["excess_return"] > 0),
        "pooled_trades": _pool_trades(results),
        "open_positions": sum(1 for r in results if r.open_position),
        "total_rejects": sum(len(r.rejects) for r in results),
        "adjust_suspects": sum(len(r.adjust_warnings) for r in results),
    }

    # 信号重绘汇总
    seen_sure = sum(r.signal_stats.get("seen_sure", 0) for r in results)
    final_sure = sum(r.signal_stats.get("final_sure", 0) for r in results)
    repaint_sure = sum(r.signal_stats.get("repaint_sure", 0) for r in results)
    seen_all = sum(r.signal_stats.get("seen_all", 0) for r in results)
    repaint_all = sum(r.signal_stats.get("repaint_all", 0) for r in results)
    totals["signal_repaint"] = {
        "seen_all": seen_all,
        "repaint_all": repaint_all,
        "repaint_all_rate": round(repaint_all / seen_all, 4) if seen_all else 0.0,
        "seen_sure": seen_sure,
        "final_sure": final_sure,
        "repaint_sure": repaint_sure,
        "repaint_sure_rate": round(repaint_sure / seen_sure, 4) if seen_sure else 0.0,
    }

    event_by_label = _merge_event_studies(results)
    # 合并基准（取平均）
    base_acc: Dict[str, List[Dict[str, float]]] = defaultdict(list)
    for r in results:
        es = getattr(r, "event_study", None) or {}
        for h, b in (es.get("baseline") or {}).items():
            base_acc[h].append(b)
    baseline: Dict[str, Any] = {}
    for h, items in base_acc.items():
        baseline[h] = {
            "avg_return_pct": round(_mean([x.get("avg_return_pct", 0.0) for x in items]), 4),
            "win_rate": round(_mean([x.get("win_rate", 0.0) for x in items]), 4),
        }

    merged_types = merge_type_stats(results)
    first_cfg = getattr(results[0], "config", {}) if results else {}
    type_meta = {
        "horizon": first_cfg.get("eval_horizon", 60),
        "notional": first_cfg.get("type_notional", 100000.0),
        "max_delay_bars": first_cfg.get("max_delay_bars", 10),
        "max_price_deviation_pct": first_cfg.get("max_price_deviation_pct", 0.08),
    }
    return {
        "symbols": per_symbol,
        "summary": totals,
        "trades_by_entry": _trade_breakdown(results, "entry_label"),
        "trades_by_exit": _trade_breakdown(results, "exit_label"),
        "event_by_label": event_by_label,
        "event_baseline": baseline,
        "type_stats": {"meta": type_meta, "categories": merged_types},
    }
