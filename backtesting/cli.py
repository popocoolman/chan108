from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

from chan_fusion import Freq, dataframe_to_bars, load_csv, load_tdx_day, load_tdx_minute
from chan_fusion.loaders import _resolve_tdx_market, list_tdx_day_files
from chan_fusion.pytdx_loader import fetch_pytdx_bars

from .engine import BacktestConfig, run_backtest
from .evaluate import aggregate_results
from .report import render_markdown

DEFAULT_SYMBOLS = ["sh600519", "sz002104", "sz000001", "sh601318", "sz000858"]


def _normalize_symbol(symbol: str) -> str:
    text = str(symbol or "").strip().lower()
    try:
        market, digits = _resolve_tdx_market(text)
        return f"{market}{digits}"
    except Exception:
        return text


def _load_bars(symbol: str, freq: Freq, last: int, source: str, csv_path: Optional[str] = None):
    if source == "csv":
        if not csv_path:
            raise ValueError("--source csv 需要同时指定 --csv 文件")
        df = load_csv(csv_path, freq=freq, symbol=symbol or None)
        canonical = symbol or (str(df["symbol"].iloc[0]) if "symbol" in df.columns and not df.empty else "csv")
        return dataframe_to_bars(df, freq=freq, symbol=canonical), canonical, "csv"

    sym = _normalize_symbol(symbol)
    errors: List[str] = []
    if source in ("auto", "pytdx"):
        try:
            df = fetch_pytdx_bars(sym, freq=freq, last_n=last)
            canonical = str(df["symbol"].iloc[0]) if "symbol" in df.columns and not df.empty else sym
            return dataframe_to_bars(df, freq=freq, symbol=canonical), canonical, "pytdx"
        except Exception as exc:
            errors.append(f"pytdx: {exc}")
            if source == "pytdx":
                raise

    try:
        if freq == Freq.D:
            df = load_tdx_day(sym, last_n=last)
            canonical = str(df["symbol"].iloc[0]) if "symbol" in df.columns and not df.empty else sym
            return dataframe_to_bars(df, freq=freq, symbol=canonical), canonical, "local-tdx"
        if freq in (Freq.M1, Freq.M5):
            df = load_tdx_minute(sym, freq=freq.label, last_n=last)
            canonical = str(df["symbol"].iloc[0]) if "symbol" in df.columns and not df.empty else sym
            return dataframe_to_bars(df, freq=freq, symbol=canonical), canonical, "local-tdx-minute"
        raise ValueError("本地数据仅支持日线/1m/5m")
    except Exception as exc:
        errors.append(f"local: {exc}")
    raise RuntimeError(f"无法加载 {sym} {freq.label} 行情: " + "; ".join(errors))


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="缠论买卖点历史回测与盈亏评估（复用 quant_system Rust 撮合内核）")
    p.add_argument("--symbol", default="", help="单标的，如 sz002104 / 002104")
    p.add_argument("--symbols", default="", help="逗号分隔多标的，如 sh600519,sz002104,sz000001")
    p.add_argument("--scan-local", type=int, default=0, help="扫描本地通达信前 N 只股票（仅日线、本地数据）")
    p.add_argument("--freq", default="1d", help="周期：1m/5m/15m/30m/60m/1d")
    p.add_argument("--last", type=int, default=600, help="每只股票使用的最近 K 线数量")
    p.add_argument("--source", choices=("auto", "pytdx", "local", "csv"), default="auto", help="行情来源")
    p.add_argument("--csv", default="", help="CSV 文件（--source csv）")
    p.add_argument("--initial-cash", type=float, default=1_000_000.0)
    p.add_argument("--position-pct", type=float, default=1.0, help="每次买入使用资金比例 0~1")
    p.add_argument("--fee-buffer", type=float, default=0.97)
    p.add_argument("--share", type=float, default=0.25, help="单笔最多吃掉成交量比例")
    p.add_argument("--slippage-ticks", type=int, default=1)
    p.add_argument("--buy-types", default="", help="允许买入的 BSP 类型，如 1,1p,2,2s,3a,3b（默认全部）")
    p.add_argument("--sell-types", default="", help="允许卖出的 BSP 类型（默认全部）")
    p.add_argument("--no-seg-bsp", action="store_true", help="不纳入线段级买卖点")
    p.add_argument("--include-unsure", action="store_true", help="纳入未确认（is_sure=False）买卖点")
    p.add_argument("--confirm-bars", type=int, default=3, help="信号连续可见 N 根 K 线后才确认（回测校正默认3）")
    p.add_argument("--max-delay-bars", type=int, default=10, help="确认延迟超过 N 根 K 线视为过期信号（默认10；0=不过滤）")
    p.add_argument("--max-price-deviation", type=float, default=0.08, help="确认时收盘价相对 BSP 价偏离上限（默认0.08）")
    p.add_argument("--min-lines-after", type=int, default=1, help="买卖点所在笔/线段之后至少 N 条线才算确认（默认1）")
    p.add_argument("--no-filter-post-zhongyin", dest="filter_post_zhongyin", action="store_false", default=True, help="关闭第101课中阴结束后一二类买卖点过滤（默认开启）")
    p.add_argument("--lesson-filter", default="", help="第106/107/93课规则买点过滤：107（不追上升趋势）、106（均线第7类）、93（(1,0)顶分型构造中）、all，可用+连接；默认关闭")
    p.add_argument("--eval-horizon", type=int, default=60, help="各类买卖点独立复现交易的最大持有 K 线数（默认60）")
    p.add_argument("--eval-hold-until-opposite", action="store_true", help="第17课：独立复现持有至反向买卖点（次级别走势完成），不再因 eval-horizon 强制平仓")
    p.add_argument("--early-divergence-exit", action="store_true", help="第24课：MACD柱伸长变慢时按已出现面积×2提前判背驰，提前确认买卖点（提前平仓）")
    p.add_argument("--exec-mode", choices=("chan", "legacy"), default="chan", help="交易程序：chan=108课交易程序（第24课提前确认一买入场+结构止损+同级别卖点，默认）；legacy=旧口径（确认笔+confirm_bars 入场、任意卖点平仓、无结构止损）")
    p.add_argument("--type-notional", type=float, default=100000.0, help="各类买卖点独立复现交易的每笔名义本金（默认10万）")
    p.add_argument("--no-sell-exit", action="store_true", help="不用卖出信号平仓（需配合止损/止盈/最长持有）")
    p.add_argument("--stop-loss", type=float, default=None, help="止损比例，如 0.08")
    p.add_argument("--take-profit", type=float, default=None, help="止盈比例，如 0.20")
    p.add_argument("--max-hold", type=int, default=None, help="最长持有 K 线数")
    p.add_argument("--no-reentry", action="store_true", help="只做第一笔交易，平仓后不再开仓")
    p.add_argument("--no-check-adjust", action="store_true", help="关闭未复权跳空检测")
    p.add_argument("--out", default="backtest_report.md", help="Markdown 报告输出路径")
    p.add_argument("--json", default="", help="可选 JSON 输出路径")
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    argv = list(argv)
    if argv and argv[0] == "run":
        argv = argv[1:]
    args = _build_parser().parse_args(argv)
    freq = Freq.parse(args.freq)
    if args.scan_local > 0:
        symbols = [p.stem for p in list_tdx_day_files()[: args.scan_local]]
        source = "local"
        freq = Freq.D
    else:
        if args.symbols:
            symbols = [s.strip() for s in args.symbols.split(",") if s.strip()]
        elif args.symbol:
            symbols = [args.symbol.strip()]
        else:
            symbols = list(DEFAULT_SYMBOLS)
        source = args.source
    if source == "csv" and not args.csv:
        print("错误：--source csv 需要 --csv 文件", file=sys.stderr)
        return 2

    cfg = BacktestConfig(
        initial_cash=args.initial_cash,
        position_pct=args.position_pct,
        fee_buffer=args.fee_buffer,
        share=args.share,
        slippage_ticks=args.slippage_ticks,
        include_seg_bsp=not args.no_seg_bsp,
        sure_only=not args.include_unsure,
        confirm_bars=args.confirm_bars,
        max_delay_bars=None if args.max_delay_bars <= 0 else args.max_delay_bars,
        max_price_deviation_pct=None if args.max_price_deviation < 0 else args.max_price_deviation,
        min_lines_after=max(0, int(args.min_lines_after)),
        filter_post_zhongyin=args.filter_post_zhongyin,
        lesson_filter=args.lesson_filter,
        buy_types={x.strip() for x in args.buy_types.split(",") if x.strip()} or None,
        sell_types={x.strip() for x in args.sell_types.split(",") if x.strip()} or None,
        exit_on_sell_bsp=not args.no_sell_exit,
        stop_loss_pct=args.stop_loss,
        take_profit_pct=args.take_profit,
        max_hold_bars=args.max_hold,
        allow_reentry=not args.no_reentry,
        check_adjustment=not args.no_check_adjust,
        eval_horizon=args.eval_horizon,
        type_notional=args.type_notional,
        eval_hold_until_opposite=args.eval_hold_until_opposite,
        early_divergence_exit=args.early_divergence_exit,
        exec_mode=args.exec_mode,
    )

    results = []
    t0 = time.time()
    for sym in symbols:
        try:
            bars, canonical, src = _load_bars(sym, freq, args.last, source, args.csv or None)
            if not bars:
                raise ValueError("K线为空")
            res = run_backtest(bars, canonical, freq, src, cfg)
            results.append(res)
            s = res.summary
            ts = s.get("trade_stats", {})
            print(
                f"[{canonical}] {src} {len(bars)}根 | 策略 {s['strategy_total_return']:+.2f}% "
                f"基准 {s['benchmark_total_return']:+.2f}% 超额 {s['excess_total_return']:+.2f}% | "
                f"交易 {ts.get('trades', 0)} 胜率 {ts.get('win_rate', 0.0) * 100:.1f}% "
                f"盈亏比 {ts.get('profit_factor', 0.0):.2f} | 信号 {res.signal_stats.get('events', 0)}"
            )
        except Exception as exc:
            print(f"[{sym}] 失败: {exc}", file=sys.stderr)

    if not results:
        print("没有成功回测的标的", file=sys.stderr)
        return 1

    agg = aggregate_results(results)
    meta = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "freq": freq.label,
        "last": args.last,
        "source": source if args.scan_local == 0 else "local-tdx",
        "initial_cash": args.initial_cash,
        "position_pct": args.position_pct,
        "config": cfg.to_dict(),
        "elapsed_sec": round(time.time() - t0, 2),
    }
    md = render_markdown(results, agg, meta)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(md)
        print(f"报告已写入: {args.out}")
    if args.json:
        payload = {"meta": meta, "aggregate": agg, "results": [r.to_dict() for r in results]}
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        print(f"JSON 已写入: {args.json}")

    s = agg["summary"]
    pt = s["pooled_trades"]
    print(
        f"合计 {s['symbols']} 只：平均收益 {s['mean_total_return']:+.2f}%（基准 {s['mean_benchmark_return']:+.2f}%，"
        f"超额 {s['mean_excess_return']:+.2f}%），合并交易 {pt['trades']} 笔，胜率 {pt['win_rate'] * 100:.1f}%，"
        f"盈亏比 {pt['profit_factor']:.2f}，用时 {meta['elapsed_sec']}s"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
