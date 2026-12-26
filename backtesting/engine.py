from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from chan_fusion import Freq, RawBar
from chan_fusion.config import ChanConfig
from chan_fusion.core.time_utils import format_dt

from .evaluate import compute_event_study, evaluate_type_trades
from .lesson_filter import build_lesson_filter
from .qfnative import NativeError, metrics as perf_metrics
from .qfnative.backtest import Backtest, from_nanos
from .signals import SignalEvent, replay_causal_signals


@dataclass
class BacktestConfig:
    """缠论买卖点回测配置（A 股多头、T+1、次日开盘成交）。"""

    initial_cash: float = 1_000_000.0
    position_pct: float = 1.0       # 每次买入使用可用资金比例
    fee_buffer: float = 0.97        # 资金预估缓冲，防止次日开盘跳高导致资金不足
    share: float = 0.25             # 单笔最多吃掉成交量比例（Rust 撮合）
    slippage_ticks: int = 1         # 市价单滑点（tick）
    include_seg_bsp: bool = True    # 是否纳入线段级买卖点
    sure_only: bool = True          # 仅交易确认的买卖点（is_sure）
    confirm_bars: int = 3           # 信号连续可见 N 根 K 线后才确认（回测校正默认3）
    max_delay_bars: Optional[int] = 10          # 确认延迟超过 N 根 K 线视为过期信号（不再追）
    max_price_deviation_pct: Optional[float] = 0.08  # 信号确认时收盘价相对 BSP 标注价偏离上限
    min_lines_after: int = 1         # 买卖点所在笔/线段之后至少还需 N 条线才算确认（1=下一笔存在）
    filter_post_zhongyin: bool = True  # 第101课：中阴结束后过滤一二类买卖点（回测校正）
    buy_types: Optional[Set[str]] = None
    sell_types: Optional[Set[str]] = None
    exit_on_sell_bsp: bool = True
    stop_loss_pct: Optional[float] = None
    take_profit_pct: Optional[float] = None
    max_hold_bars: Optional[int] = None
    allow_reentry: bool = True
    check_adjustment: bool = True
    period_secs: Optional[int] = None
    eval_horizon: int = 60            # 各类买卖点独立复现交易的最大持有 K 线数
    type_notional: float = 100000.0   # 各类买卖点独立复现交易的每笔名义本金
    lesson_filter: str = ""           # 第106/107/93课规则买点过滤，如 "107"、"106"、"107+106"、"all"；空=不过滤
    eval_hold_until_opposite: bool = False  # 第17课：独立复现持有至反向买卖点（次级别走势完成），不用 eval_horizon 强制平仓
    early_divergence_exit: bool = False     # 第24课：MACD柱伸长变慢时按已出现面积×2提前判背驰，提前确认买卖点
    # 108课交易程序（默认）：
    # - 入场：第24课提前背驰确认——未完成笔上的一买条件成立、笔已具跨度、MACD 绿柱缩短且未创新低，
    #   当根收盘确认、次日开盘入场（第41课「买点买，不追涨」）；
    # - 止损：买点笔低点（结构失效价），盘中跌破即买点失败，次日开盘离场（第29/41课）；
    # - 卖出：同级别（笔级）确认卖点，次日开盘离场（第45课「同级别买卖点」、第54课「宁愿卖早」）；
    # - 同级别：只用笔级买卖点交易，线段级买卖点仅作展示/上下文（第45/52课「固定操作级别」）。
    # exec_mode="legacy" 回退旧口径（确认笔+confirm_bars 入场、任意卖点平仓、无结构止损），用于复现历史基线。
    exec_mode: str = "chan"
    structural_stop: bool = True      # chan 模式：跌破买点笔低点/高点（结构失效）即离场
    chan_sell_confirm: int = 1        # chan 模式：同级别卖点连续可见 N 根即离场（第54课「宁愿卖早，决不卖晚」）
    # chan 模式买点价格偏离上限：None=不限制。第24课提前确认已在转折点入场，
    # 实证强反弹 bar 的高溢价反而是确认信号（holdout120 溢价>12% 的 13 笔均值为正），
    # 旧的 8% 偏离过滤会砍掉右侧最强的一批；legacy 模式仍用 max_price_deviation_pct。
    chan_max_price_deviation_pct: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["buy_types"] = sorted(self.buy_types) if self.buy_types else None
        d["sell_types"] = sorted(self.sell_types) if self.sell_types else None
        return d


@dataclass
class BacktestResult:
    symbol: str
    freq: str
    source: str
    start_dt: str
    end_dt: str
    bar_count: int
    config: Dict[str, Any]
    summary: Dict[str, Any]
    metrics: Dict[str, Any]
    benchmark: Dict[str, Any]
    trades: List[Dict[str, Any]] = field(default_factory=list)
    fills: List[Dict[str, Any]] = field(default_factory=list)
    equity_curve: List[Dict[str, Any]] = field(default_factory=list)
    signals: List[Dict[str, Any]] = field(default_factory=list)
    signal_stats: Dict[str, Any] = field(default_factory=dict)
    event_study: Dict[str, Any] = field(default_factory=dict)
    type_stats: Dict[str, Any] = field(default_factory=dict)
    open_position: Optional[Dict[str, Any]] = None
    rejects: List[Dict[str, Any]] = field(default_factory=list)
    adjust_warnings: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _periods_per_year(freq: Freq) -> int:
    if freq.is_intraday and freq.minutes:
        return int(round(252 * (240.0 / float(freq.minutes))))
    return 252


def _calc_buy_qty(cash: float, price: float, position_pct: float, fee_buffer: float) -> int:
    if cash <= 0 or price <= 0:
        return 0
    budget = cash * max(0.0, min(1.0, position_pct)) * max(0.0, min(1.0, fee_buffer))
    # 预留约 0.2% 费用/滑点缓冲
    qty = int(budget / (price * 1.002)) // 100 * 100
    return max(0, qty)


def _ev_get(ev: Optional[Dict[str, Any]], key: str, default: Any = "") -> Any:
    if not ev:
        return default
    return ev.get(key, default)


def _ev_tradable(ev: Optional[Dict[str, Any]], close: float, cfg: BacktestConfig) -> bool:
    """信号是否仍在可执行窗口内：确认延迟/价格偏离不能过大（避免用很久以前的 BSP 追单）。"""
    if not ev:
        return False
    if cfg.max_delay_bars is not None and int(ev.get("delay_bars", 0)) > int(cfg.max_delay_bars):
        return False
    if cfg.max_price_deviation_pct is not None:
        p = float(ev.get("price", 0.0) or 0.0)
        if p > 0 and abs(close - p) / p > float(cfg.max_price_deviation_pct):
            return False
    return True


def _synthetic_event(bar_idx: int, dt: str, label: str, price: float) -> Dict[str, Any]:
    return {
        "signal_bar": bar_idx,
        "exec_bar": bar_idx + 1,
        "is_buy": False,
        "types": [label],
        "label": label,
        "price": round(float(price), 3),
        "raw_bar": bar_idx,
        "raw_dt": dt,
        "signal_dt": dt,
        "delay_bars": 0,
        "is_seg": False,
        "is_sure": True,
        "divergence_kind": "",
        "line_idx": -1,
        "zs_cnt_before": None,
        "confirm_bars": 0,
        "visible_streak": 0,
    }


def run_backtest(
    bars: Sequence[RawBar],
    symbol: str,
    freq: Freq | str,
    source: str = "pytdx",
    config: Optional[BacktestConfig] = None,
    chan_config: Optional[ChanConfig] = None,
) -> BacktestResult:
    """对一段真实 K 线运行缠论买卖点回测。

    执行口径：
    - 信号：逐 bar 因果回放，signal_bar 收盘确认；
    - 成交：下一根 K 线开盘价（Rust 撮合，含 1 tick 滑点）；
    - A 股规则：整手 100 股、T+1、涨跌停/资金不足拒绝、单笔最多成交量 25%；
    - 费用：Rust 内核默认 A 股佣金/印花税/过户费；
    - 多头单标的、不追加资金；默认卖出信号平仓，可附加止损/止盈/最长持有。
    """
    f = Freq.parse(freq)
    cfg = config or BacktestConfig()
    if not bars:
        raise ValueError("K线数据为空，无法回测")
    chan = str(cfg.exec_mode).lower() == "chan"
    trade_cfg = replace(cfg, max_price_deviation_pct=cfg.chan_max_price_deviation_pct) if chan else cfg
    # 108课交易程序：第53课「有第一类买点时第一类最佳」、第27课「盘整背驰类买点只适用周线以上」
    # → 笔级默认只做一买（T1）；显式 buy_types 可覆盖。
    replay_buy_types = cfg.buy_types
    if chan and replay_buy_types is None:
        replay_buy_types = {"1"}

    events, signal_stats, _eng = replay_causal_signals(
        bars,
        config=chan_config,
        include_seg=cfg.include_seg_bsp,
        sure_only=cfg.sure_only,
        confirm_bars=max(1, int(cfg.chan_sell_confirm)) if chan else cfg.confirm_bars,
        buy_types=replay_buy_types,
        sell_types=cfg.sell_types,
        min_lines_after=cfg.min_lines_after,
        filter_post_zhongyin=cfg.filter_post_zhongyin,
        signal_filter=build_lesson_filter(cfg.lesson_filter),
        early_divergence=cfg.early_divergence_exit,
        early_trigger=chan,
    )
    if cfg.lesson_filter:
        signal_stats["lesson_filter"] = cfg.lesson_filter
    events_dicts = [e.to_dict() for e in events]
    buy_map: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    sell_map: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    for e in events_dicts:
        if chan:
            if e.get("is_seg"):
                continue  # 同级别：只用笔级买卖点交易
            if e["is_buy"] and not e.get("early"):
                continue  # 第24课：买点只在未完成笔提前确认时入场（不追已确认的高位）
        (buy_map if e["is_buy"] else sell_map)[e["signal_bar"]].append(e)

    bt = Backtest(
        initial_cash=cfg.initial_cash,
        share=cfg.share,
        slippage_ticks=cfg.slippage_ticks,
        check_adjustment=cfg.check_adjustment,
    )
    bt.add_symbol(symbol)

    period = int(cfg.period_secs or f.seconds or 86400)
    n = len(bars)
    daily = not f.is_intraday

    open_qty = 0.0
    open_cost = 0.0
    entry_price = 0.0
    entry_bar = -1
    entry_dt: Optional[datetime] = None
    entry_date = None
    entry_event: Optional[Dict[str, Any]] = None
    pos_stop = 0.0
    sell_proceeds = 0.0
    trades: List[Dict[str, Any]] = []
    rejects: List[Dict[str, Any]] = []
    skipped_stale = 0
    pending: Optional[Dict[str, Any]] = None
    last_fill_idx = 0

    for i, bar in enumerate(bars):
        bt.on_bar(
            symbol,
            bar.dt,
            None,
            period,
            bar.open,
            bar.high,
            bar.low,
            bar.close,
            bar.volume,
            bar.amount,
        )
        fills_now = bt.fills()
        new_fills = fills_now[last_fill_idx:]
        last_fill_idx = len(fills_now)
        if new_fills:
            for fill in new_fills:
                side = fill["side"]
                qty = float(fill["qty"])
                price = float(fill["price"])
                fee = float(fill["fee"])
                fill_dt = from_nanos(int(fill["ts"]))
                if side == "buy":
                    if open_qty <= 1e-9:
                        entry_bar = i
                        entry_dt = fill_dt
                        entry_date = fill_dt.date()
                        entry_event = pending.get("event") if pending else None
                        open_cost = 0.0
                        sell_proceeds = 0.0
                        pos_stop = float(_ev_get(entry_event, "stop_price", 0.0) or 0.0)
                    open_qty += qty
                    open_cost += price * qty + fee
                    entry_price = open_cost / open_qty if open_qty > 0 else 0.0
                else:
                    if open_qty <= 1e-9:
                        continue
                    sold = min(qty, open_qty)
                    sell_proceeds += price * sold - fee * (sold / qty if qty > 0 else 1.0)
                    open_qty -= sold
                    if open_qty <= 1e-6:
                        pnl = sell_proceeds - open_cost
                        ret = pnl / open_cost if open_cost > 0 else 0.0
                        trades.append(
                            {
                                "entry_dt": format_dt(entry_dt, daily) if entry_dt else "",
                                "exit_dt": format_dt(fill_dt, daily),
                                "entry_bar": entry_bar,
                                "exit_bar": i,
                                "hold_bars": i - entry_bar,
                                "entry_label": _ev_get(entry_event, "label", "?"),
                                "entry_types": _ev_get(entry_event, "types", []),
                                "entry_is_seg": bool(_ev_get(entry_event, "is_seg", False)),
                                "entry_divergence": _ev_get(entry_event, "divergence_kind", ""),
                                "entry_signal_dt": _ev_get(entry_event, "signal_dt", ""),
                                "entry_raw_dt": _ev_get(entry_event, "raw_dt", ""),
                                "entry_delay_bars": _ev_get(entry_event, "delay_bars", 0),
                                "exit_label": _ev_get(pending.get("event") if pending else None, "label", "?"),
                                "exit_types": _ev_get(pending.get("event") if pending else None, "types", []),
                                "exit_reason": pending.get("reason", "sell_bsp") if pending else "sell_bsp",
                                "entry_price": round(entry_price, 4),
                                "exit_price": round(price, 4),
                                "qty": round(sold, 2),
                                "pnl": round(pnl, 2),
                                "return_pct": round(ret * 100.0, 4),
                                "fees": round(fee, 2),
                            }
                        )
                        open_qty = 0.0
                        open_cost = 0.0
                        entry_bar = -1
                        entry_dt = None
                        entry_date = None
                        entry_event = None
                        sell_proceeds = 0.0
                        pos_stop = 0.0
            pending = None
        elif pending is not None:
            # 上一根提交的委托在本次 on_bar 未成交：资金/涨跌停/T+1 拒绝
            rejects.append(
                {
                    "bar": i,
                    "side": pending.get("side"),
                    "qty": pending.get("qty"),
                    "reason": "rust_engine_no_fill",
                    "label": _ev_get(pending.get("event"), "label", ""),
                }
            )
            pending = None

        held = float(bt.position_qty(symbol))
        if held <= 1e-6 and open_qty <= 1e-6 and pending is None:
            if cfg.allow_reentry or not trades:
                evs = buy_map.get(i) or []
                if evs:
                    tradable = [e for e in evs if _ev_tradable(e, float(bar.close), trade_cfg)]
                    if not tradable:
                        skipped_stale += 1
                    else:
                        ev = tradable[0]
                        qty = _calc_buy_qty(bt.cash(), float(bar.close), cfg.position_pct, cfg.fee_buffer)
                        if qty >= 100:
                            try:
                                bt.buy(symbol, qty)
                                pending = {"side": "buy", "event": ev, "bar": i, "qty": qty}
                            except NativeError as exc:
                                rejects.append(
                                    {
                                        "bar": i,
                                        "side": "buy",
                                        "qty": qty,
                                        "reason": str(exc),
                                        "label": ev.get("label", ""),
                                    }
                                )
        elif held > 1e-6 and pending is None:
            exit_ev: Optional[Dict[str, Any]] = None
            reason = ""
            sell_evs = sell_map.get(i) or []
            # chan 模式：同级别卖点是趋势转折警告，不按「过期/偏离」丢弃（第54课「宁愿卖早，决不卖晚」）
            sell_tradable = sell_evs if chan else [e for e in sell_evs if _ev_tradable(e, float(bar.close), cfg)]
            if sell_evs and not sell_tradable:
                skipped_stale += 1
            # 108课：结构失效优先——买点笔低点（第29/41课「买点失败就离场」），T+1 当根不入
            if (
                chan
                and cfg.structural_stop
                and pos_stop > 0.0
                and entry_bar >= 0
                and i > entry_bar
                and float(bar.low) < pos_stop
            ):
                exit_ev = _synthetic_event(i, format_dt(bar.dt, daily), "结构止损", float(bar.close))
                reason = "struct_stop"
            elif cfg.exit_on_sell_bsp and sell_tradable:
                exit_ev = sell_tradable[0]
                reason = "sell_bsp"
            elif (
                cfg.stop_loss_pct is not None
                and entry_price > 0
                and float(bar.close) <= entry_price * (1.0 - cfg.stop_loss_pct)
            ):
                exit_ev = _synthetic_event(i, format_dt(bar.dt, daily), "止损", float(bar.close))
                reason = "stop_loss"
            elif (
                cfg.take_profit_pct is not None
                and entry_price > 0
                and float(bar.close) >= entry_price * (1.0 + cfg.take_profit_pct)
            ):
                exit_ev = _synthetic_event(i, format_dt(bar.dt, daily), "止盈", float(bar.close))
                reason = "take_profit"
            elif cfg.max_hold_bars is not None and entry_bar >= 0 and (i - entry_bar) >= cfg.max_hold_bars:
                exit_ev = _synthetic_event(i, format_dt(bar.dt, daily), "持有到期", float(bar.close))
                reason = "max_hold"
            if exit_ev is not None:
                # 分钟级别 T+1：若下一根仍在同一交易日，推迟到下一交易日再卖
                next_date = bars[i + 1].dt.date() if i + 1 < n else None
                if f.is_intraday and next_date is not None and entry_date is not None and next_date <= entry_date:
                    exit_ev = None
            if exit_ev is not None:
                qty_sell = int(held // 100 * 100) or int(held)
                try:
                    bt.sell(symbol, qty_sell)
                    pending = {"side": "sell", "event": exit_ev, "bar": i, "qty": qty_sell, "reason": reason}
                except NativeError as exc:
                    rejects.append(
                        {
                            "bar": i,
                            "side": "sell",
                            "qty": qty_sell,
                            "reason": str(exc),
                            "label": exit_ev.get("label", ""),
                        }
                    )

    # 未平仓持仓
    open_position = None
    if open_qty > 1e-6:
        last_close = float(bars[-1].close)
        unrealized = open_qty * last_close - open_cost
        open_position = {
            "qty": round(open_qty, 2),
            "entry_dt": format_dt(entry_dt, daily) if entry_dt else "",
            "entry_label": _ev_get(entry_event, "label", "?"),
            "entry_price": round(entry_price, 4),
            "last_close": round(last_close, 4),
            "unrealized_pnl": round(unrealized, 2),
            "unrealized_pct": round((unrealized / open_cost * 100.0) if open_cost > 0 else 0.0, 4),
        }

    curve_raw = bt.equity_curve()
    equity_curve: List[Dict[str, Any]] = []
    curve_vals: List[float] = []
    for ts_ns, eq in curve_raw:
        dt = from_nanos(int(ts_ns))
        equity_curve.append({"dt": format_dt(dt, daily), "equity": round(float(eq), 2)})
        curve_vals.append(float(eq))
    if not curve_vals:
        curve_vals = [cfg.initial_cash, cfg.initial_cash]

    fills_raw = bt.fills()
    fills_payload = []
    for fl in fills_raw:
        dt = from_nanos(int(fl["ts"]))
        fills_payload.append(
            {
                "dt": format_dt(dt, daily),
                "side": fl["side"],
                "qty": round(float(fl["qty"]), 2),
                "price": round(float(fl["price"]), 4),
                "fee": round(float(fl["fee"]), 2),
            }
        )

    years = max((bars[-1].dt - bars[0].dt).days / 365.25, 1.0 / 252.0)
    ppy = _periods_per_year(f)
    strat_metrics = perf_metrics.summarize(
        curve_vals, periods_per_year=ppy, risk_free=0.0, fills=fills_raw, years=years
    )
    first_close = float(bars[0].close)
    bench_curve = [cfg.initial_cash * (float(b.close) / first_close) for b in bars]
    bench_metrics = perf_metrics.summarize(
        bench_curve, periods_per_year=ppy, risk_free=0.0, years=years
    )

    # 交易层面统计（用自建 trades，含信号标签）
    pnls = [t["pnl"] for t in trades]
    rets = [t["return_pct"] / 100.0 for t in trades]
    wins = [p for p in pnls if p > 0]
    losses = [-p for p in pnls if p < 0]
    gross_win = sum(wins)
    gross_loss = sum(losses)
    trade_stats = {
        "trades": len(trades),
        "win_rate": round(len(wins) / len(trades), 4) if trades else 0.0,
        "profit_factor": round(gross_win / gross_loss, 4) if gross_loss > 0 else (999.0 if gross_win > 0 else 0.0),
        "avg_return_pct": round(sum(rets) / len(rets) * 100.0, 4) if rets else 0.0,
        "median_return_pct": round(sorted(rets)[len(rets) // 2] * 100.0, 4) if rets else 0.0,
        "avg_win_pct": (
            round(sum(r for r in rets if r > 0) / max(1, len([r for r in rets if r > 0])) * 100.0, 4)
            if any(r > 0 for r in rets)
            else 0.0
        ),
        "avg_loss_pct": round(sum(r for r in rets if r < 0) / max(1, len([r for r in rets if r < 0])) * 100.0, 4) if any(r < 0 for r in rets) else 0.0,
        "total_pnl": round(sum(pnls), 2),
        "avg_hold_bars": round(sum(t["hold_bars"] for t in trades) / len(trades), 2) if trades else 0.0,
    }

    rust_summary = bt.summary()
    summary = {
        "rust": rust_summary,
        "strategy_total_return": round(float(strat_metrics["total_return"]) * 100.0, 4),
        "strategy_annual_return": round(float(strat_metrics["annual_return"]) * 100.0, 4),
        "strategy_max_drawdown": round(float(strat_metrics["max_drawdown"]) * 100.0, 4),
        "strategy_sharpe": round(float(strat_metrics["sharpe"]), 4),
        "benchmark_total_return": round(float(bench_metrics["total_return"]) * 100.0, 4),
        "benchmark_annual_return": round(float(bench_metrics["annual_return"]) * 100.0, 4),
        "benchmark_max_drawdown": round(float(bench_metrics["max_drawdown"]) * 100.0, 4),
        "excess_total_return": round((float(strat_metrics["total_return"]) - float(bench_metrics["total_return"])) * 100.0, 4),
        "excess_annual_return": round((float(strat_metrics["annual_return"]) - float(bench_metrics["annual_return"])) * 100.0, 4),
        "trade_stats": trade_stats,
        "open_position": open_position,
        "skipped_stale_signals": skipped_stale,
        "rejects": len(rejects),
        "adjust_suspects": len(bt.adjust_warnings()),
        "years": round(years, 4),
        "periods_per_year": ppy,
    }

    result = BacktestResult(
        symbol=symbol,
        freq=f.label,
        source=source,
        start_dt=format_dt(bars[0].dt, daily),
        end_dt=format_dt(bars[-1].dt, daily),
        bar_count=n,
        config=cfg.to_dict(),
        summary=summary,
        metrics={k: (round(v, 6) if isinstance(v, float) else v) for k, v in strat_metrics.items()},
        benchmark={k: (round(v, 6) if isinstance(v, float) else v) for k, v in bench_metrics.items()},
        trades=trades,
        fills=fills_payload,
        equity_curve=equity_curve,
        signals=events_dicts,
        signal_stats=signal_stats,
        event_study=compute_event_study(bars, events_dicts),
        type_stats=evaluate_type_trades(
            bars,
            events_dicts,
            max_hold_bars=cfg.eval_horizon,
            notional=cfg.type_notional,
            max_delay_bars=cfg.max_delay_bars,
            max_price_deviation_pct=cfg.max_price_deviation_pct,
            hold_until_opposite=cfg.eval_hold_until_opposite,
        ),
        open_position=open_position,
        rejects=rejects,
        adjust_warnings=list(bt.adjust_warnings()),
    )
    return result
