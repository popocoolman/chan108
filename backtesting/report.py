from __future__ import annotations

from typing import Any, Dict, List, Sequence

from .evaluate import TYPE_CATEGORY_ORDER


def _pct(v: Any, digits: int = 2) -> str:
    try:
        return f"{float(v):+.{digits}f}%"
    except Exception:
        return "-"


def _num(v: Any, digits: int = 2) -> str:
    try:
        return f"{float(v):.{digits}f}"
    except Exception:
        return "-"


def _table(headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> List[str]:
    out = ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |"]
    for row in rows:
        out.append("| " + " | ".join(str(x) for x in row) + " |")
    return out


def render_markdown(results: Sequence[Any], agg: Dict[str, Any], meta: Dict[str, Any]) -> str:
    L: List[str] = []
    L.append("# 缠论买卖点回测评估报告")
    L.append("")
    L.append(f"- 生成时间：{meta.get('generated_at', '')}")
    L.append(f"- 数据源：{meta.get('source', '')} ｜ 周期：{meta.get('freq', '')} ｜ 每标的 K 线数上限：{meta.get('last', '')}")
    L.append(f"- 标的数：{len(results)} ｜ 初始资金：{_num(meta.get('initial_cash', 0), 0)} 元 ｜ 单次仓位：{_num(float(meta.get('position_pct', 1.0)) * 100, 0)}%")
    L.append(
        "- 执行口径：逐 bar 因果回放（signal_bar 收盘确认）→ **下一根 K 线开盘价成交**；"
        "A 股多头、整手 100 股、T+1、涨跌停/资金不足拒单、单笔最多成交量 25%、1 tick 滑点；"
        "费用由 Rust 撮合内核按 A 股佣金/印花税/过户费计算。"
    )
    cfg = meta.get("config", {})
    L.append(
        f"- 信号口径：仅确认买卖点={'是' if cfg.get('sure_only', True) else '否'}，纳入线段级={'是' if cfg.get('include_seg_bsp', True) else '否'}，"
        f"确认连续可见根数={cfg.get('confirm_bars', 1)}；信号时效过滤：延迟≤{cfg.get('max_delay_bars')}根且价格偏离≤{cfg.get('max_price_deviation_pct')}；"
        f"买入类型={cfg.get('buy_types') or '全部'}；卖出规则：卖出信号={'是' if cfg.get('exit_on_sell_bsp', True) else '否'}"
        + (f"，止损={cfg.get('stop_loss_pct')}" if cfg.get("stop_loss_pct") else "")
        + (f"，止盈={cfg.get('take_profit_pct')}" if cfg.get("take_profit_pct") else "")
        + (f"，最长持有={cfg.get('max_hold_bars')}根" if cfg.get("max_hold_bars") else "")
    )
    L.append("")
    L.append("> 本报告仅用于检验 108 课缠论结构与买卖点实现的历史盈亏表现，不构成任何投资建议。")
    L.append("")

    s = agg.get("summary", {})
    pt = s.get("pooled_trades", {})
    L.append("## 一、总体结果")
    L.append("")
    rows = [
        ["标的数", s.get("symbols", 0)],
        ["策略平均总收益", _pct(s.get("mean_total_return"))],
        ["策略收益中位数", _pct(s.get("median_total_return"))],
        ["策略平均年化", _pct(s.get("mean_annual_return"))],
        ["平均最大回撤", _pct(-abs(float(s.get("mean_max_drawdown", 0.0))))],
        ["平均夏普", _num(s.get("mean_sharpe"), 3)],
        ["买入持有基准平均收益", _pct(s.get("mean_benchmark_return"))],
        ["平均超额收益（策略-基准）", _pct(s.get("mean_excess_return"))],
        ["正收益标的数", f"{s.get('positive_symbols', 0)} / {s.get('symbols', 0)}"],
        ["跑赢基准标的数", f"{s.get('outperform_symbols', 0)} / {s.get('symbols', 0)}"],
        ["合并交易笔数", pt.get("trades", 0)],
        ["交易胜率", f"{float(pt.get('win_rate', 0.0)) * 100:.2f}%"],
        ["盈亏比（Profit Factor）", _num(pt.get("profit_factor"), 2)],
        ["平均每笔收益", _pct(pt.get("avg_return_pct"))],
        ["平均持有 K 线数", _num(pt.get("avg_hold_bars"), 1)],
        ["未平仓持仓数", s.get("open_positions", 0)],
        ["拒单数", s.get("total_rejects", 0)],
        ["疑似未复权跳空数", s.get("adjust_suspects", 0)],
    ]
    L.extend(_table(["指标", "数值"], rows))
    L.append("")

    L.append("## 二、分标的表现")
    L.append("")
    sym_rows = []
    for r in agg.get("symbols", []):
        sym_rows.append(
            [
                r["symbol"],
                r["start_dt"],
                r["end_dt"],
                r["bar_count"],
                _pct(r["total_return"]),
                _pct(r["annual_return"]),
                _pct(-abs(float(r["max_drawdown"]))),
                _num(r["sharpe"], 3),
                _pct(r["benchmark_return"]),
                _pct(r["excess_return"]),
                r["trades"],
                f"{float(r['win_rate']) * 100:.1f}%",
                _num(r["profit_factor"], 2),
                _pct(r["avg_trade_return"]),
            ]
        )
    L.extend(
        _table(
            ["标的", "开始", "结束", "K线", "总收益", "年化", "最大回撤", "夏普", "基准收益", "超额", "交易数", "胜率", "盈亏比", "平均每笔"],
            sym_rows,
        )
    )
    L.append("")

    L.append("## 三、买卖点信号质量（事件研究）")
    L.append("")
    L.append(
        "口径：信号在 signal_bar 收盘确认，下一根开盘入场，持有 h 根收盘；"
        "买点取原始收益、卖点取方向调整后收益（卖后下跌为正）。`edge` 为相对全样本无条件同期收益的超额。"
    )
    L.append("")
    baseline = agg.get("event_baseline", {})
    if baseline:
        L.append("**无条件基准（每个交易日次日开盘持有 h 根）**")
        L.append("")
        base_rows = [[h, _pct(v.get("avg_return_pct")), f"{float(v.get('win_rate', 0.0)) * 100:.2f}%"] for h, v in sorted(baseline.items(), key=lambda x: int(x[0]))]
        L.extend(_table(["持有K线", "平均收益", "上涨概率"], base_rows))
        L.append("")
    ev = agg.get("event_by_label", {})
    if ev:
        ev_rows = []
        for key, g in sorted(ev.items(), key=lambda x: (not bool(x[1].get("is_buy")), x[0])):
            hs = g.get("horizons", {})
            def _h(h: str, field: str) -> str:
                return _pct(hs.get(h, {}).get(field)) if hs.get(h) else "-"
            def _w(h: str) -> str:
                return f"{float(hs.get(h, {}).get('win_rate', 0.0)) * 100:.1f}%" if hs.get(h) else "-"
            ev_rows.append(
                [
                    g.get("label", key),
                    g.get("level", ""),
                    "买点" if g.get("is_buy") else "卖点",
                    g.get("count", 0),
                    _h("1", "avg_favorable_pct"),
                    _h("3", "avg_favorable_pct"),
                    _h("5", "avg_favorable_pct"),
                    _h("10", "avg_favorable_pct"),
                    _h("20", "avg_favorable_pct"),
                    _w("5"),
                    _h("5", "edge_pct"),
                    _h("10", "edge_pct"),
                ]
            )
        L.extend(
            _table(
                ["信号", "级别", "方向", "样本数", "1日", "3日", "5日", "10日", "20日", "5日胜率", "5日edge", "10日edge"],
                ev_rows,
            )
        )
        L.append("")

    # ---- 四、各类买卖点复现统计（仿图） ----
    L.append("## 四、各类买卖点复现统计（仿图口径）")
    L.append("")
    tmeta = (agg.get("type_stats", {}) or {}).get("meta", {}) if isinstance(agg.get("type_stats"), dict) else {}
    L.append(
        "口径：按第12/19/20/21/27/29课分类（一类买点=趋势背驰转折、类一买/盘整背驰、二买=一买后首次次级别回抽、"
        "类二买=二买后同向重叠回抽、三买=离开中枢后回抽不破ZG、类三买=突破后回抽确认）；每个因果确认信号独立开一笔交易："
        "买点做多，卖点按方向调整（卖后下跌为盈利）；signal_bar 次日开盘入场，之后首个可交易反向买卖点次日开盘平仓，"
        "否则持有至 " + str(tmeta.get("horizon", cfg.get("eval_horizon", 60))) + " 根 K 线收盘；"
        f"每笔名义本金 {_num(tmeta.get('notional', cfg.get('type_notional', 100000)), 0)} 元，已扣佣金/印花税/过户费与 1 tick 滑点。"
        "「回吐比例」=亏损/盈利；「盈亏比」=平均盈利/平均亏损。背驰行为一类/类一类买卖点中 divergence_kind 的子集。"
        f"仅统计满足时效过滤（延迟≤{tmeta.get('max_delay_bars', 10)}根、价格偏离≤{tmeta.get('max_price_deviation_pct', 0.08)}）的可交易信号；"
        "线段级 BSP 常因确认延迟较长被过滤，表中显示 '-'。"
    )
    L.append("")
    ts = agg.get("type_stats", {}) or {}
    cats = ts.get("categories", {}) if isinstance(ts, dict) else {}
    rows = []
    for cat in TYPE_CATEGORY_ORDER:
        g = cats.get(cat) or {}
        rows.append(
            [
                cat,
                g.get("success", 0),
                g.get("fail", 0),
                f"{float(g.get('win_rate', 0.0)) * 100:.2f}%",
                _num(g.get("gross_profit", 0.0), 0),
                _num(g.get("gross_loss", 0.0), 0),
                _num(g.get("net_profit", 0.0), 0),
                f"{float(g.get('give_back_ratio', 0.0)) * 100:.2f}%",
                _num(g.get("avg_profit", 0.0), 2),
                _num(g.get("avg_loss", 0.0), 2),
                _num(g.get("payoff", 0.0), 4) if g.get("count", 0) else "0",
            ]
        )
    L.extend(
        _table(
            ["买卖点", "成功", "失败", "胜率", "盈利", "亏损", "净利润", "回吐比例", "平均盈利", "平均亏损", "盈亏比"],
            rows,
        )
    )
    L.append("")
    L.append("### 各类买卖点潜在收益（MFE/MAE 与级别拆分）")
    L.append("")
    pot_rows = []
    for cat in TYPE_CATEGORY_ORDER:
        g = cats.get(cat) or {}
        bl = g.get("by_level") or {}
        def _lv(lvl: str) -> str:
            x = bl.get(lvl)
            if not x:
                return "-"
            return f"{x.get('count', 0)}/{float(x.get('win_rate', 0.0)) * 100:.0f}%/{_pct(x.get('avg_return_pct'))}"
        pot_rows.append(
            [
                cat,
                g.get("count", 0),
                _num(g.get("avg_hold_bars", 0.0), 1),
                _pct(g.get("avg_return_pct", 0.0)),
                _pct(g.get("median_return_pct", 0.0)),
                _pct(g.get("avg_mfe_pct", 0.0)),
                _pct(g.get("avg_mae_pct", 0.0)),
                _num(g.get("mfe_mae_ratio", 0.0), 2),
                _pct(g.get("max_win_pct", 0.0)),
                _pct(g.get("max_loss_pct", 0.0)),
                _lv("笔级"),
                _lv("线段级"),
            ]
        )
    L.extend(
        _table(
            ["买卖点", "样本", "平均持有K线", "平均收益", "中位收益", "平均MFE", "平均MAE", "MFE/MAE", "最大单笔盈利", "最大单笔亏损", "笔级(样本/胜率/均收益)", "线段级(样本/胜率/均收益)"],
            pot_rows,
        )
    )
    L.append("")
    L.append("> 说明：MFE=持仓期间最大有利变动（买点为最大上涨，卖点为最大下跌）；MAE=最大不利变动（负数）。MFE/MAE 衡量“潜在收益/潜在风险”的比值，与实际平仓盈亏不同。")
    L.append("")

    L.append("## 五、交易盈亏归因")
    L.append("")
    L.append("### 按买入信号（entry）")
    L.append("")
    te = agg.get("trades_by_entry", {})
    if te:
        rows = [
            [k, v["trades"], f"{v['win_rate'] * 100:.1f}%", _num(v["profit_factor"], 2), _pct(v["avg_return_pct"]), _num(v["total_pnl"], 0), _num(v["avg_hold_bars"], 1)]
            for k, v in sorted(te.items(), key=lambda x: -x[1]["trades"])
        ]
        L.extend(_table(["买入信号", "交易数", "胜率", "盈亏比", "平均每笔收益", "总盈亏(元)", "平均持有K线"], rows))
    else:
        L.append("（无已平仓交易）")
    L.append("")
    L.append("### 按卖出信号/原因（exit）")
    L.append("")
    tx = agg.get("trades_by_exit", {})
    if tx:
        rows = [
            [k, v["trades"], f"{v['win_rate'] * 100:.1f}%", _num(v["profit_factor"], 2), _pct(v["avg_return_pct"]), _num(v["total_pnl"], 0), _num(v["avg_hold_bars"], 1)]
            for k, v in sorted(tx.items(), key=lambda x: -x[1]["trades"])
        ]
        L.extend(_table(["卖出信号/原因", "交易数", "胜率", "盈亏比", "平均每笔收益", "总盈亏(元)", "平均持有K线"], rows))
    else:
        L.append("（无已平仓交易）")
    L.append("")

    open_rows = []
    for r in results:
        op = r.open_position
        if op:
            open_rows.append(
                [
                    r.symbol,
                    op.get("entry_dt", ""),
                    op.get("entry_label", ""),
                    _num(op.get("entry_price"), 3),
                    _num(op.get("last_close"), 3),
                    op.get("qty", 0),
                    _pct(op.get("unrealized_pct")),
                    _num(op.get("unrealized_pnl"), 0),
                ]
            )
    if open_rows:
        L.append("### 期末未平仓持仓（浮盈亏计入期末权益，不计入已平仓交易统计）")
        L.append("")
        L.extend(
            _table(
                ["标的", "建仓日", "买入信号", "成本价", "期末收盘", "股数", "浮动盈亏", "浮动盈亏(元)"],
                open_rows,
            )
        )
        L.append("")

    L.append("## 六、信号重绘与确认延迟")
    L.append("")
    rp = s.get("signal_repaint", {})
    delays = [r.signal_stats.get("avg_delay_bars", 0.0) for r in results if r.signal_stats.get("events", 0) > 0]
    rows = [
        ["全部曾出现 BSP 数（含未确认）", rp.get("seen_all", 0)],
        ["最终保留 BSP 数", rp.get("seen_all", 0) - rp.get("repaint_all", 0)],
        ["全部重绘消失数", rp.get("repaint_all", 0)],
        ["全部重绘率", f"{float(rp.get('repaint_all_rate', 0.0)) * 100:.1f}%"],
        ["确认 BSP 曾出现数", rp.get("seen_sure", 0)],
        ["确认 BSP 最终保留数", rp.get("final_sure", 0)],
        ["确认 BSP 重绘数", rp.get("repaint_sure", 0)],
        ["确认 BSP 重绘率", f"{float(rp.get('repaint_sure_rate', 0.0)) * 100:.1f}%"],
        ["平均确认延迟（signal_bar - raw_bar）", f"{sum(delays) / len(delays):.2f} 根" if delays else "-"],
    ]
    L.extend(_table(["指标", "数值"], rows))
    L.append("")

    # ---- 自动解读 ----
    L.append("## 七、结论与解读")
    L.append("")
    bullets: List[str] = []
    mean_tr = float(s.get("mean_total_return", 0.0))
    mean_bm = float(s.get("mean_benchmark_return", 0.0))
    mean_ex = float(s.get("mean_excess_return", 0.0))
    bullets.append(
        f"策略平均总收益 {_pct(mean_tr)}，同期买入持有基准平均 {_pct(mean_bm)}，平均超额 {_pct(mean_ex)}；"
        f"{s.get('positive_symbols', 0)}/{s.get('symbols', 0)} 个标的为正收益，{s.get('outperform_symbols', 0)}/{s.get('symbols', 0)} 跑赢基准。"
    )
    if pt.get("trades", 0) > 0:
        bullets.append(
            f"合并 {pt.get('trades', 0)} 笔已平仓交易，胜率 {float(pt.get('win_rate', 0.0)) * 100:.1f}%，"
            f"盈亏比 {_num(pt.get('profit_factor'), 2)}，平均每笔 {_pct(pt.get('avg_return_pct'))}，平均持有 {_num(pt.get('avg_hold_bars'), 1)} 根 K 线。"
        )
    else:
        bullets.append("样本期内没有产生已平仓交易（可能信号过少或 T+1/资金/整手限制导致无法成交）。")
    # 有效/无效买卖点（样本数 >= 2 且 5 日 favorable 均值）
    good, bad = [], []
    for key, g in ev.items():
        hs = g.get("horizons", {})
        if int(g.get("count", 0)) >= 2 and hs.get("5"):
            v = float(hs["5"].get("avg_favorable_pct", 0.0))
            (good if v > 0 else bad).append((key, g.get("count", 0), v, float(hs["5"].get("edge_pct", 0.0))))
    if good:
        good.sort(key=lambda x: -x[2])
        bullets.append(
            "5 日方向收益为正的买卖点："
            + "；".join(f"{k}（n={n}，{_pct(v)}，edge {_pct(e)}）" for k, n, v, e in good[:5])
            + "。"
        )
    if bad:
        bad.sort(key=lambda x: x[2])
        bullets.append(
            "5 日方向收益为负的买卖点："
            + "；".join(f"{k}（n={n}，{_pct(v)}，edge {_pct(e)}）" for k, n, v, e in bad[:5])
            + "。"
        )
    if te:
        best_entry = max(te.items(), key=lambda x: x[1]["avg_return_pct"])
        worst_entry = min(te.items(), key=lambda x: x[1]["avg_return_pct"])
        bullets.append(
            f"交易归因：平均每笔收益最高的买入信号为 {best_entry[0]}（{best_entry[1]['trades']}笔，{_pct(best_entry[1]['avg_return_pct'])}），"
            f"最低为 {worst_entry[0]}（{worst_entry[1]['trades']}笔，{_pct(worst_entry[1]['avg_return_pct'])}）。"
        )
    active = [(c, cats.get(c)) for c in TYPE_CATEGORY_ORDER if (cats.get(c) or {}).get("count", 0) > 0]
    if active:
        by_mfe = sorted(active, key=lambda x: -float(x[1].get("avg_mfe_pct", 0.0)))
        by_ratio = sorted(active, key=lambda x: -float(x[1].get("mfe_mae_ratio", 0.0)))
        by_net = sorted(
            [x for x in active if float(x[1].get("net_profit", 0.0)) > 0],
            key=lambda x: -float(x[1].get("net_profit", 0.0)),
        )
        worst_net = sorted(active, key=lambda x: float(x[1].get("net_profit", 0.0)))
        bullets.append(
            "平均潜在收益（MFE）最高："
            + "；".join(
                f"{c}（样本{g['count']}，MFE {_pct(g['avg_mfe_pct'])}，MAE {_pct(g['avg_mae_pct'])}，"
                f"胜率 {float(g['win_rate']) * 100:.1f}%，盈亏比 {_num(g['payoff'], 2)}）"
                for c, g in by_mfe[:5]
            )
            + "。"
        )
        bullets.append(
            "潜在收益/风险比（MFE/MAE）最高："
            + "；".join(
                f"{c}（MFE/MAE {_num(g['mfe_mae_ratio'], 2)}，平均收益 {_pct(g['avg_return_pct'])}，样本 {g['count']}）"
                for c, g in by_ratio[:5]
            )
            + "。"
        )
        if by_net:
            bullets.append(
                "净利润贡献最高："
                + "；".join(f"{c}（净利润 {_num(g['net_profit'], 0)} 元，样本 {g['count']}）" for c, g in by_net[:4])
                + "。"
            )
        if worst_net and float(worst_net[0][1].get("net_profit", 0.0)) < 0:
            bullets.append(
                "净亏损最大："
                + "；".join(f"{c}（净利润 {_num(g['net_profit'], 0)} 元，样本 {g['count']}）" for c, g in worst_net[:3])
                + "。"
            )
        bullets.append(
            "与 108 课理论对照：理论上，一类买点（趋势背驰）位于下跌趋势末端，潜在反转空间/盈亏比最大但确认最难、失败率最高；"
            "二类买点由次级别相应走势的一买构成（第19/20课买卖点定律一），安全性较高；第三类买点是中枢扩张或新生（第21课），"
            "比第一、二类后知后觉但可避开盘整时间。上表按实际样本盈亏列出各类型差异，零样本类型表示本样本期内未出现可交易确认信号。"
        )
    bullets.append(
        f"信号稳定性：确认 BSP 重绘率 {float(rp.get('repaint_sure_rate', 0.0)) * 100:.1f}%，"
        f"平均确认延迟 {f'{sum(delays) / len(delays):.2f}' if delays else '-'} 根 K 线；"
        "回测使用 signal_bar（首次可见）而非 raw_bar（原始转折点）执行，避免未来函数。"
    )
    bullets.append(
        "局限：使用通达信原始不复权行情，除权除息可能造成跳变（见 adjust_suspects）；样本期与标的数量有限；"
        "未考虑停牌、涨跌停无法成交的精确盘口、分红与融券做空；结果仅用于检验 108 课结构实现，不构成投资建议。"
    )
    for b in bullets:
        L.append(f"- {b}")
    L.append("")
    return "\n".join(L)
