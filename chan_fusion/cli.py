from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from .analyzers.analyzer import StockAnalyzer
from .core.enums import Freq
from .loaders import (
    DEFAULT_TDX_DIR,
    dataframe_to_bars,
    fetch_akshare,
    list_tdx_day_files,
    load_csv,
    load_tdx_day,
    load_tdx_minute,
)
from .pytdx_loader import child_freq_for, fetch_many_pytdx_bars, fetch_pytdx_bars

# 多级别递归构造所需的全历史阶梯（1m 翻页取尽；5m/15m/30m/60m/D/W/M 全量）
_FULL_LADDER: Sequence[Freq] = (
    Freq.M1,
    Freq.M5,
    Freq.M15,
    Freq.M30,
    Freq.M60,
    Freq.D,
    Freq.W,
    Freq.M,
)


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="chan-fusion",
        description="纯K线缠论个股分析（chan.py 结构引擎 + czsc 量化信号融合）",
    )
    sub = p.add_subparsers(dest="command", required=True)

    a = sub.add_parser("analyze", help="分析单只个股（位置/类型/机会/风险）")
    src = a.add_mutually_exclusive_group(required=True)
    src.add_argument("--tdx", help="通达信代码，如 sh600519 / sz000001 / 600519（本地日线 .day）")
    src.add_argument("--tdx-minute", help="本地通达信分钟文件（.lc1/.lc5），配合 --freq 1m 或 5m")
    src.add_argument("--csv", help="K线CSV文件路径（支持分钟/日线）")
    src.add_argument("--akshare", help="AkShare代码，如 600519")
    a.add_argument("--tdx-dir", default=str(DEFAULT_TDX_DIR), help="通达信安装目录")
    a.add_argument(
        "--data-source",
        choices=("auto", "pytdx", "local"),
        default="auto",
        help="--tdx 数据来源：auto=pytdx优先失败回退本地，pytdx=强制联网pytdx，local=仅本地.day文件",
    )
    a.add_argument("--symbol", default="", help="证券代码（CSV/默认输出用）")
    a.add_argument("--freq", default="1d", help="K线周期，如 1d/1w/1m/5m/15m/30m/60m")
    a.add_argument("--last", type=int, default=600, help="仅取最近N根K线（0=全部；分钟数据建议 2400 以上）")
    a.add_argument(
        "--levels",
        default="",
        help="多级别共振周期，如 1m,5m,15m,30m,60m,1d 或 1d,1w,1M（留空按默认阶梯）",
    )
    a.add_argument(
        "--daily-tdx",
        default="",
        help="分钟基础周期下用本地通达信日线补充日线级别（如 sh600519），使 1m~日线 六级联立",
    )
    a.add_argument("--multi-level", action="store_true", help="启用多级别共振分析")
    a.add_argument("--json", action="store_true", help="输出JSON")
    a.add_argument("--out", default="", help="报告输出文件路径")

    s = sub.add_parser("scan", help="批量扫描本地通达信日线，按综合评分排序")
    s.add_argument("--tdx-dir", default=str(DEFAULT_TDX_DIR), help="通达信安装目录")
    s.add_argument("--freq", default="1d", help="K线周期（扫描仅支持日线）")
    s.add_argument("--last", type=int, default=400, help="每只股票取最近N根K线")
    s.add_argument("--min-bars", type=int, default=120, help="最少K线数量")
    s.add_argument("--limit", type=int, default=0, help="仅扫描前N只（0=全部）")
    s.add_argument("--workers", type=int, default=1, help="并行进程数")
    s.add_argument("--top", type=int, default=30, help="输出前N只")
    s.add_argument("--sort", choices=["net", "opportunity", "risk"], default="net", help="排序字段")
    s.add_argument("--json", action="store_true", help="输出JSON")
    s.add_argument("--out", default="", help="结果CSV输出路径")
    return p


def _load_source(args: argparse.Namespace):
    freq = Freq.parse(args.freq)
    last_n = args.last if args.last and args.last > 0 else None
    source = getattr(args, "data_source", "auto")
    if args.tdx:
        if source in ("auto", "pytdx"):
            try:
                df = fetch_pytdx_bars(args.tdx, freq=freq, last_n=last_n if last_n is not None else 600)
                symbol = args.symbol or str(df["symbol"].iloc[0])
                return df, symbol, freq
            except Exception as exc:
                if source == "pytdx":
                    raise
                print(f"[提示] pytdx 获取 {args.tdx} {freq.label} 失败，回退本地通达信: {exc}", file=sys.stderr)
        df = load_tdx_day(args.tdx, tdx_dir=args.tdx_dir, last_n=last_n)
        symbol = args.symbol or str(df["symbol"].iloc[0])
        return df, symbol, freq
    if args.tdx_minute:
        if source in ("auto", "pytdx"):
            try:
                df = fetch_pytdx_bars(args.tdx_minute, freq=freq, last_n=last_n if last_n is not None else 800)
                symbol = args.symbol or str(df["symbol"].iloc[0])
                return df, symbol, freq
            except Exception as exc:
                if source == "pytdx":
                    raise
                print(f"[提示] pytdx 获取 {args.tdx_minute} {freq.label} 失败，回退本地分钟文件: {exc}", file=sys.stderr)
        df = load_tdx_minute(args.tdx_minute, freq=freq, tdx_dir=args.tdx_dir, last_n=last_n)
        symbol = args.symbol or str(df["symbol"].iloc[0])
        return df, symbol, freq
    if args.csv:
        df = load_csv(args.csv, freq=freq, symbol=args.symbol or None)
        if last_n:
            df = df.tail(last_n).reset_index(drop=True)
        return df, args.symbol or str(df["symbol"].iloc[0]), freq
    df = fetch_akshare(args.akshare, freq=freq)
    if last_n:
        df = df.tail(last_n).reset_index(drop=True)
    return df, args.symbol or str(args.akshare), freq


def _fetch_full_levels(symbol: str) -> Dict[Freq, List[Any]]:
    """并行获取多级别递归构造所需的全历史K线（1m 翻页取尽，其余全量）。

    单台服务器一个线程由 ``fetch_many_pytdx_bars`` 内部保证；批量失败时
    逐级重试并跳过失败级别（已成功的级别在缓存中，不会重复取数）。
    """
    tasks = [(symbol, tf, 0) for tf in _FULL_LADDER]
    dfs: List[Any] = []
    try:
        dfs = list(fetch_many_pytdx_bars(tasks, full=True))
    except Exception as exc:
        print(f"[提示] 批量获取全历史各级别失败，改为逐级获取: {exc}", file=sys.stderr)
        dfs = []
        for tf in _FULL_LADDER:
            try:
                dfs.append(fetch_pytdx_bars(symbol, freq=tf, last_n=0))
            except Exception as exc2:
                print(f"[提示] pytdx 获取 {tf.label} 全历史失败，跳过该级别: {exc2}", file=sys.stderr)
                dfs.append(None)
    out: Dict[Freq, List[Any]] = {}
    for tf, d in zip(_FULL_LADDER, dfs):
        if d is None or getattr(d, "empty", True):
            continue
        try:
            out[tf] = dataframe_to_bars(d, freq=tf, symbol=symbol)
        except Exception as exc:
            print(f"[提示] 解析 {tf.label} 全历史K线失败，跳过该级别: {exc}", file=sys.stderr)
    return out


def _cmd_analyze(args: argparse.Namespace) -> int:
    df, symbol, freq = _load_source(args)
    levels = [x.strip() for x in args.levels.split(",") if x.strip()] or None
    multi = bool(args.multi_level or levels)
    extra_bars: Dict[Any, List[Any]] = {}
    if args.daily_tdx:
        ddf = load_tdx_day(args.daily_tdx, tdx_dir=args.tdx_dir, last_n=None)
        extra_bars[Freq.D] = dataframe_to_bars(ddf, freq=Freq.D, symbol=args.daily_tdx)
    data_source = getattr(args, "data_source", "auto")
    full_bars: Dict[Any, List[Any]] = {}
    parent_child_bars: Dict[Any, List[Any]] = {}
    # 多级别：联网数据源下一次性并行取全历史各级别（1m 翻页、其余全量），
    # 供 analyzer 从最低级别向上递归构造父级别笔/线段/中枢（次级别线段→父级笔）。
    if multi and data_source != "local" and (args.tdx or args.tdx_minute):
        try:
            full_bars = _fetch_full_levels(symbol)
        except Exception as exc:
            print(f"[提示] 全历史级别获取异常，回退旧多级别取数: {exc}", file=sys.stderr)
            full_bars = {}
    if multi and not full_bars:
        # 兼容旧路径（本地日线/离线/CSV/批量失败）：按旧计划取少量高级别与次级别
        if args.tdx and data_source != "local" and freq in (Freq.D, Freq.W):
            higher_plan = [(Freq.W, 600), (Freq.M, 240)] if freq == Freq.D else [(Freq.M, 240)]
            for tf, cnt in higher_plan:
                try:
                    hdf = fetch_pytdx_bars(symbol, freq=tf, last_n=cnt)
                    extra_bars[tf] = dataframe_to_bars(hdf, freq=tf, symbol=symbol)
                except Exception as exc:
                    print(f"[提示] pytdx 获取高级别 {tf.label} 失败，跳过该级别: {exc}", file=sys.stderr)
        last = args.last or 600
        lower_plan: List[tuple] = []
        if freq == Freq.D:
            lower_plan = [
                (Freq.M60, min(2000, max(800, last * 3))),
                (Freq.M30, min(4000, max(1200, last * 6))),
                (Freq.M15, min(1600, max(800, last * 2))),
                (Freq.M5, min(1600, max(800, last * 2))),
                (Freq.M1, min(1600, max(1200, last * 2))),
            ]
        elif freq == Freq.W:
            lower_plan = [(Freq.D, min(1200, max(400, last * 4))), (Freq.M60, 1200), (Freq.M30, 1600), (Freq.M15, 800), (Freq.M5, 800), (Freq.M1, 800)]
        elif freq == Freq.M:
            lower_plan = [(Freq.W, min(600, max(200, last * 4))), (Freq.D, min(1600, max(600, last * 10))), (Freq.M60, 1200), (Freq.M30, 1600)]
        else:
            cf = child_freq_for(freq)
            if cf is not None and cf != freq:
                lower_plan = [(cf, min(2400, max(400, last * 4)))]
        for cf, cnt in lower_plan:
            try:
                cdf = fetch_pytdx_bars(symbol, freq=cf, last_n=cnt)
                parent_child_bars[cf] = dataframe_to_bars(cdf, freq=cf, symbol=symbol)
            except Exception as exc:
                print(f"[提示] pytdx 获取次级别 {cf.label} 失败，跳过该级别: {exc}", file=sys.stderr)
    analyzer = StockAnalyzer()
    report = analyzer.analyze_df(
        df,
        symbol=symbol,
        freq=freq,
        multi_level=multi,
        levels=levels,
        extra_level_bars=extra_bars or None,
        parent_child_bars=parent_child_bars or None,
        full_level_bars=full_bars or None,
    )
    if args.json:
        text = json.dumps(report.to_dict(), ensure_ascii=False, indent=2)
    else:
        text = report.to_markdown()
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"报告已写入: {out}")
    else:
        print(text)
    return 0


def _scan_one(task: tuple) -> Optional[Dict[str, Any]]:
    code, tdx_dir, last_n, min_bars = task
    try:
        df = load_tdx_day(code, tdx_dir=tdx_dir, last_n=last_n)
        if len(df) < min_bars:
            return None
        report = StockAnalyzer().analyze_df(df, symbol=code, freq=Freq.D, check_quality=False)
        opp = report.opportunities
        return {
            "code": code,
            "close": report.current_price,
            "as_of": report.as_of,
            "bias": report.bias_zh,
            "net_score": round(report.net_score, 2),
            "regime": report.structure_type.regime_zh,
            "pivot_zone": report.position.pivot_zone_zh,
            "opportunity_score": round(opp.score, 1),
            "opportunity_level": opp.level_zh,
            "primary_setup": opp.primary_setup,
            "risk_score": round(report.risks.score, 1),
            "risk_level": report.risks.level_zh,
            "primary_risk": report.risks.primary_risk,
            "bars": report.bar_count,
        }
    except Exception:
        return None


def _cmd_scan(args: argparse.Namespace) -> int:
    files = list_tdx_day_files(args.tdx_dir)
    if args.limit and args.limit > 0:
        files = files[: args.limit]
    tasks = [(p.stem, args.tdx_dir, args.last, args.min_bars) for p in files]
    rows: List[Dict[str, Any]] = []
    total = len(tasks)
    if args.workers > 1:
        with ProcessPoolExecutor(max_workers=args.workers) as ex:
            for i, res in enumerate(ex.map(_scan_one, tasks, chunksize=16), start=1):
                if res is not None:
                    rows.append(res)
                if i % 200 == 0:
                    print(f"进度 {i}/{total}", file=sys.stderr)
    else:
        for i, task in enumerate(tasks, start=1):
            res = _scan_one(task)
            if res is not None:
                rows.append(res)
            if i % 200 == 0:
                print(f"进度 {i}/{total}", file=sys.stderr)

    key = {"net": "net_score", "opportunity": "opportunity_score", "risk": "risk_score"}[args.sort]
    rows.sort(key=lambda r: r[key], reverse=True)
    top_rows = rows[: args.top] if args.top > 0 else rows

    if args.out:
        import pandas as pd

        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(top_rows).to_csv(out, index=False, encoding="utf-8-sig")
        print(f"扫描结果已写入: {out}（有效 {len(rows)}/{total} 只）")
    if args.json:
        print(json.dumps(top_rows, ensure_ascii=False, indent=2))
    else:
        print(f"扫描完成：有效 {len(rows)}/{total} 只，按 {args.sort} 排序前 {len(top_rows)} 只")
        print(
            f"{'代码':<10}{'截止':<12}{'收盘':>9}{'倾向':<8}{'净分':>7}{'走势类型':<16}{'机会':>6}{'风险':>6}  {'核心驱动/首要风险'}"
        )
        for r in top_rows:
            detail = r["primary_setup"] if args.sort != "risk" else r["primary_risk"]
            print(
                f"{r['code']:<10}{r['as_of']:<12}{r['close']:>9.2f}{r['bias']:<8}{r['net_score']:>7.1f}{r['regime']:<16}"
                f"{r['opportunity_score']:>6.1f}{r['risk_score']:>6.1f}  {detail[:60]}"
            )
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "analyze":
        return _cmd_analyze(args)
    if args.command == "scan":
        return _cmd_scan(args)
    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
