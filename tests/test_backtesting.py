from __future__ import annotations

import json
from pathlib import Path

import pytest

from chan_fusion import ChanConfig, Freq, dataframe_to_bars, load_csv
from chan_fusion.core.enums import Direction
from chan_fusion.core.resampler import resample_bars
from backtesting.engine import BacktestConfig, run_backtest
from backtesting.evaluate import aggregate_results
from backtesting.qfnative import metrics as perf_metrics
from backtesting.qfnative import self_test
from backtesting.report import render_markdown
from backtesting.signals import replay_causal_signals

FIXTURE = Path(__file__).parent / "data" / "sh600519_1m.csv"


def _real_5m_bars():
    df = load_csv(FIXTURE, freq="1m", symbol="sh600519")
    m1 = dataframe_to_bars(df, freq=Freq.M1, symbol="sh600519")
    return resample_bars(m1, Freq.M5, drop_unfinished=False)


def test_qfnative_native_backtest_core_and_metrics():
    """quant_system 复制过来的 Rust 回测内核与绩效指标可用。"""
    assert self_test() == 8
    curve = [100.0, 120.0, 90.0, 110.0]
    assert perf_metrics.max_drawdown(curve) == pytest.approx(0.25, abs=1e-9)
    assert perf_metrics.total_return(curve) == pytest.approx(0.10, abs=1e-9)
    pnls = perf_metrics.round_trip_pnls(
        [
            {"side": "buy", "qty": 100, "price": 10.0, "fee": 5.0},
            {"side": "sell", "qty": 100, "price": 12.0, "fee": 6.0},
        ]
    )
    assert len(pnls) == 1
    assert pnls[0] == pytest.approx(189.0, abs=1e-6)


def test_causal_signal_replay_real_5m():
    """真实分钟快照：逐 bar 因果回放产生信号，且信号不早于原始转折 K 线。"""
    bars = _real_5m_bars()
    events, stats, _eng = replay_causal_signals(bars, sure_only=True, confirm_bars=1)
    assert events, "真实5分钟数据应产生缠论买卖点信号"
    for e in events:
        assert e.exec_bar == e.signal_bar + 1
        assert e.raw_bar <= e.signal_bar
        assert e.delay_bars == e.signal_bar - e.raw_bar
        assert e.label.startswith(("B", "S", "※"))
        assert e.is_sure is True
    assert stats["events"] == len(events)
    assert 0.0 <= stats["repaint_sure_rate"] <= 1.0
    assert stats["seen_sure"] >= stats["final_sure"]


def test_backtest_real_5m_no_lookahead_and_report():
    """真实分钟快照回测：次日开盘成交、无未来函数、指标与报告一致。"""
    bars = _real_5m_bars()
    cfg = BacktestConfig(
        initial_cash=1_000_000.0,
        position_pct=1.0,
        include_seg_bsp=True,
        sure_only=True,
        confirm_bars=1,
        max_delay_bars=10,
        max_price_deviation_pct=0.08,
        exec_mode="legacy",
    )
    # 本测试验证撮合/成交/无未来函数链路（非信号口径）：显式用旧宽松二类口径 + legacy 执行口径，
    # 因为默认已切换为第101课严格二类 + 108课交易程序（chan 只按第24课提前确认一买入场，
    # 该2400根1m合成5m样本在严格口径下无提前确认一买成交）。
    loose = ChanConfig.from_dict({"bsp2_follow_1": False, "bsp2s_follow_2": False})
    res = run_backtest(bars, "sh600519", Freq.M5, "fixture-1m-resampled", cfg, chan_config=loose)
    assert res.bar_count == len(bars)
    assert res.fills, "真实样本应产生成交"
    assert res.trades, "真实样本应产生已平仓交易"
    for t in res.trades:
        assert t["exit_bar"] > t["entry_bar"]
        assert t["qty"] % 100 == 0
        assert t["entry_price"] > 0 and t["exit_price"] > 0
        # 成交时间必须晚于信号确认 K 线时间（无未来函数）
        assert t["entry_dt"] > t["entry_signal_dt"]
    # 权益曲线与汇总一致
    first_eq = res.equity_curve[0]["equity"]
    last_eq = res.equity_curve[-1]["equity"]
    assert first_eq == pytest.approx(cfg.initial_cash, abs=1e-6)
    assert last_eq == pytest.approx(res.summary["rust"]["final_equity"], abs=0.05)
    assert res.metrics["total_return"] == pytest.approx(last_eq / first_eq - 1.0, abs=1e-6)
    assert res.summary["strategy_total_return"] == pytest.approx(res.metrics["total_return"] * 100.0, abs=1e-3)
    # 事件研究
    assert res.event_study["by_label"]
    for g in res.event_study["by_label"].values():
        assert g["count"] >= 0 and "horizons" in g
    # 各类买卖点独立复现统计（仿图口径）
    from backtesting.evaluate import TYPE_CATEGORY_ORDER

    cats = res.type_stats["categories"]
    assert set(cats.keys()) == set(TYPE_CATEGORY_ORDER)
    assert res.type_stats["trade_count"] > 0
    assert res.type_stats["trades"]
    for cat in TYPE_CATEGORY_ORDER:
        g = cats[cat]
        assert g["success"] + g["fail"] == g["count"]
        if g["count"] > 0:
            assert g["avg_mfe_pct"] >= 0.0
            assert g["avg_mae_pct"] <= 1e-6
            assert "by_level" in g
    # 聚合与报告
    agg = aggregate_results([res])
    assert agg["summary"]["symbols"] == 1
    assert agg["summary"]["pooled_trades"]["trades"] == len(res.trades)
    assert agg["event_by_label"]
    assert set(agg["type_stats"]["categories"].keys()) == set(TYPE_CATEGORY_ORDER)
    assert "meta" in agg["type_stats"]
    md = render_markdown([res], agg, {"generated_at": "test", "freq": "5m", "source": "fixture", "last": len(bars), "initial_cash": cfg.initial_cash, "position_pct": 1.0, "config": cfg.to_dict()})
    assert "# 缠论买卖点回测评估报告" in md
    assert "不构成任何投资建议" in md
    assert "信号重绘与确认延迟" in md
    json.dumps({"aggregate": agg, "result": res.to_dict()}, ensure_ascii=False)


def test_pytdx_daily_backtest_real():
    """pytdx 真实日线回测（sz002104）；无网络自动跳过。"""
    from chan_fusion.pytdx_loader import fetch_pytdx_bars

    try:
        df = fetch_pytdx_bars("sz002104", freq="1d", last_n=300)
    except Exception as exc:
        pytest.skip(f"pytdx 不可用: {exc}")
    bars = dataframe_to_bars(df, freq=Freq.D, symbol="sz002104")
    res = run_backtest(bars, "sz002104", Freq.D, "pytdx", BacktestConfig())
    assert res.bar_count >= 250
    assert res.signal_stats["events"] > 0
    assert res.event_study["by_label"]
    assert "strategy_total_return" in res.summary
    assert res.metrics["points"] >= 250
    json.dumps(res.to_dict(), ensure_ascii=False)


def test_evaluate_type_trades_hold_until_opposite():
    """第17课：hold_until_opposite=True 时不再因 eval_horizon 强制平仓，持有至反向买卖点。"""
    from datetime import datetime, timedelta
    from chan_fusion import RawBar
    from backtesting.evaluate import evaluate_type_trades

    base = datetime(2024, 1, 1)
    bars = [
        RawBar(idx=i, dt=base + timedelta(days=i), open=10.0 + i * 0.1, high=10.5 + i * 0.1,
               low=9.5 + i * 0.1, close=10.2 + i * 0.1, volume=1000.0)
        for i in range(10)
    ]
    events = [
        {"signal_bar": 0, "exec_bar": 1, "is_buy": True, "types": ["1"], "label": "B1",
         "price": 10.2, "delay_bars": 0},
        {"signal_bar": 8, "exec_bar": 9, "is_buy": False, "types": ["1"], "label": "S1",
         "price": 11.0, "delay_bars": 0},
    ]
    default = evaluate_type_trades(bars, events, max_hold_bars=3)
    held = evaluate_type_trades(bars, events, max_hold_bars=3, hold_until_opposite=True)
    buy_default = next(t for t in default["trades"] if t["is_buy"])
    buy_held = next(t for t in held["trades"] if t["is_buy"])
    assert buy_default["exit_kind"] == "horizon"
    assert buy_default["hold_bars"] == 2
    assert buy_held["exit_kind"] == "opposite_bsp"
    assert buy_held["hold_bars"] == 8
    assert held["meta"]["hold_until_opposite"] is True
    assert default["meta"]["hold_until_opposite"] is False
    # 无反向买卖点时持有至数据末根收盘
    only_buy = evaluate_type_trades(bars, events[:1], max_hold_bars=3, hold_until_opposite=True)
    assert only_buy["trades"][0]["exit_kind"] == "end_of_data"
    assert only_buy["trades"][0]["hold_bars"] == 8


def test_early_divergence_macd_area_x2():
    """第24课：柱伸长力度变慢 + 已出现面积×2 < 前一同向笔面积 → 提前背驰。"""
    from types import SimpleNamespace
    from datetime import datetime
    from chan_fusion import RawBar
    from chan_fusion.core.models import IndicatorSnapshot
    from backtesting.signals import _early_divergence

    def _raw(idx, macd):
        return RawBar(idx=idx, dt=datetime(2024, 1, 1), open=10.0, high=10.5, low=9.5, close=10.2,
                      ind=IndicatorSnapshot(macd=macd))

    class _Bi:
        def __init__(self, direction, area):
            self.direction = direction
            self._area = area

        def power_metric(self, algo):
            return self._area

    eng = SimpleNamespace(
        bi_list=[_Bi(Direction.UP, 100.0), _Bi(Direction.DOWN, 10.0)],
        ubi=SimpleNamespace(direction=Direction.UP, raw_bars=[_raw(0, 1.0), _raw(1, 2.0), _raw(2, 1.0)]),
    )
    edge = _early_divergence(eng)
    assert edge == (False, "盘整背驰")  # 向上未完成笔 → 提前卖点
    # 面积×2 不小于A段 → 不成立
    eng2 = SimpleNamespace(
        bi_list=eng.bi_list,
        ubi=SimpleNamespace(direction=Direction.UP, raw_bars=[_raw(0, 20.0), _raw(1, 40.0), _raw(2, 30.0)]),
    )
    assert _early_divergence(eng2) is None
    # 柱仍伸长 → 不成立
    eng3 = SimpleNamespace(
        bi_list=eng.bi_list,
        ubi=SimpleNamespace(direction=Direction.UP, raw_bars=[_raw(0, 1.0), _raw(1, 2.0), _raw(2, 3.0)]),
    )
    assert _early_divergence(eng3) is None
    # 向下未完成笔 → 提前买点
    eng4 = SimpleNamespace(
        bi_list=[_Bi(Direction.DOWN, 100.0), _Bi(Direction.UP, 10.0)],
        ubi=SimpleNamespace(direction=Direction.DOWN, raw_bars=[_raw(0, -1.0), _raw(1, -2.0), _raw(2, -1.0)]),
    )
    assert _early_divergence(eng4) == (True, "盘整背驰")


def test_replay_causal_signals_early_divergence_real_5m():
    """真实分钟快照：early_divergence=True 会补充 B1e/S1e 提前背驰事件，默认关闭不影响既有信号。"""
    bars = _real_5m_bars()
    base_events, _, _ = replay_causal_signals(bars, sure_only=True, confirm_bars=1)
    ed_events, stats, _ = replay_causal_signals(bars, sure_only=True, confirm_bars=1, early_divergence=True)
    early = [e for e in ed_events if e.label.endswith("e")]
    assert early, "真实样本应产生提前背驰事件"
    assert not [e for e in base_events if e.label.endswith("e")]
    for e in early:
        assert e.exec_bar == e.signal_bar + 1
        assert e.delay_bars == 0
        assert e.divergence_kind == "盘整背驰"
        assert e.types == ["1"]
    assert stats["events"] == len(ed_events)
    json.dumps(stats, ensure_ascii=False)


def test_early_reversal_trigger_lesson24():
    """第24课提前背驰确认：有效笔跨度 + 已出现面积×2 < A段 + MACD柱缩短 + 未创新低。"""
    from types import SimpleNamespace
    from datetime import datetime
    from chan_fusion import RawBar
    from chan_fusion.core.models import IndicatorSnapshot
    from backtesting.signals import _early_reversal_trigger

    def _bars(macds, lows):
        return [
            RawBar(idx=i, dt=datetime(2024, 1, 1), open=10.0, high=10.5, low=lows[i], close=10.2,
                   ind=IndicatorSnapshot(macd=macds[i]))
            for i in range(len(macds))
        ]

    eng = SimpleNamespace(config=SimpleNamespace(bi_min_merged_len=5))
    bsp = SimpleNamespace(
        line=SimpleNamespace(merged_len=5),
        types=[SimpleNamespace(value="1")],
        features={"divergence_rate": 0.4},
    )
    bars = _bars([-2.0, -1.0], [10.0, 10.0])
    assert _early_reversal_trigger(eng, bsp, bars, 1) is True  # 绿柱缩短 + 未创新低 + 面积×2<A
    bsp_hi = SimpleNamespace(line=bsp.line, types=bsp.types, features={"divergence_rate": 0.8})
    assert _early_reversal_trigger(eng, bsp_hi, bars, 1) is False  # 面积×2 不小于 A 段
    bsp_short = SimpleNamespace(line=SimpleNamespace(merged_len=3), types=bsp.types, features=bsp.features)
    assert _early_reversal_trigger(eng, bsp_short, bars, 1) is False  # 笔跨度不足（次级别走势未成形）
    assert _early_reversal_trigger(eng, bsp, _bars([-2.0, -1.0], [10.0, 9.8]), 1) is False  # 当根创新低
    assert _early_reversal_trigger(eng, bsp, _bars([-1.0, -2.0], [10.0, 10.0]), 1) is False  # 绿柱仍伸长
    bsp_t2 = SimpleNamespace(line=bsp.line, types=[SimpleNamespace(value="2")], features={})
    assert _early_reversal_trigger(eng, bsp_t2, bars, 1) is True  # 非一买不做面积×2限制


def _tdx_dir_or_none():
    import os
    from chan_fusion.loaders import DEFAULT_TDX_DIR

    d = Path(os.environ.get("CHAN_FUSION_TDX_DIR", str(DEFAULT_TDX_DIR)))
    return d if (d / "Vipdoc" / "sh" / "lday" / "sh600000.day").exists() else None


def test_chan_exec_real_daily():
    """108课交易程序：第24课提前确认一买入场（B1e）+ 结构止损 + 同级别卖点；legacy 可回退。"""
    from chan_fusion import ChanConfig, Freq, dataframe_to_bars, load_tdx_day

    tdx_dir = _tdx_dir_or_none()
    if tdx_dir is None:
        pytest.skip("需要本地通达信日线数据（真实行情）用于验证")
    df = load_tdx_day("sh600000", tdx_dir=tdx_dir, last_n=600)
    bars = dataframe_to_bars(df, freq=Freq.D, symbol="sh600000")
    events, stats, _ = replay_causal_signals(
        bars, config=ChanConfig(), sure_only=True, confirm_bars=1, buy_types={"1"},
        min_lines_after=1, filter_post_zhongyin=True, early_trigger=True,
    )
    early = [e for e in events if e.early]
    assert early, "真实日线应产生第24课提前确认一买"
    assert stats["early_events"] == len(early)
    for e in early:
        assert e.is_buy and e.is_sure is False and e.exec_bar == e.signal_bar + 1
        assert e.types == ["1"] and e.label == "B1e"
        assert 0 < e.stop_price <= e.price + 1e-6
        assert e.delay_bars == e.signal_bar - e.raw_bar
    base_events, base_stats, _ = replay_causal_signals(
        bars, config=ChanConfig(), sure_only=True, confirm_bars=1, buy_types={"1"},
        min_lines_after=1, filter_post_zhongyin=True,
    )
    assert not [e for e in base_events if e.early] and base_stats["early_events"] == 0

    res = run_backtest(bars, "sh600000", Freq.D, "local-tdx", BacktestConfig(), chan_config=ChanConfig())
    assert res.trades, "chan 模式应产生交易"
    for t in res.trades:
        assert t["entry_label"] == "B1e"                 # 只按第24课提前确认一买入场
        assert t["exit_bar"] > t["entry_bar"]
        assert t["exit_reason"] in ("struct_stop", "sell_bsp")
        assert t["entry_dt"] > t["entry_signal_dt"]       # 无未来函数
    assert any(t["exit_reason"] == "struct_stop" for t in res.trades), "该样本应触发结构止损（第29/41课）"
    # 关闭结构止损后不再出现结构止损离场；legacy 模式不产生 B1e 入场（向后兼容）
    res_nostop = run_backtest(
        bars, "sh600000", Freq.D, "local-tdx", BacktestConfig(structural_stop=False), chan_config=ChanConfig()
    )
    assert not any(t["exit_reason"] == "struct_stop" for t in res_nostop.trades)
    res_legacy = run_backtest(
        bars, "sh600000", Freq.D, "local-tdx", BacktestConfig(exec_mode="legacy"), chan_config=ChanConfig()
    )
    assert all(t["entry_label"] != "B1e" for t in res_legacy.trades)
    json.dumps(res.to_dict(), ensure_ascii=False)
