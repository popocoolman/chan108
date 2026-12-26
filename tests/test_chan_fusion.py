from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from chan_fusion import (
    BiasStance,
    BspType,
    ChanConfig,
    ChanEngine,
    Freq,
    StockAnalyzer,
    TrendRegime,
    dataframe_to_bars,
    load_csv,
    load_tdx_day,
)
from chan_fusion.core.resampler import resample_bars
from chan_fusion.loaders import DEFAULT_TDX_DIR

TDX_DIR = Path(os.environ.get("CHAN_FUSION_TDX_DIR", str(DEFAULT_TDX_DIR)))
HAS_TDX = (TDX_DIR / "Vipdoc" / "sh" / "lday" / "sh600519.day").exists()
FIXTURE_1M = Path(__file__).parent / "data" / "sh600519_1m.csv"
requires_tdx = pytest.mark.skipif(not HAS_TDX, reason="需要本地通达信日线数据（真实行情）用于验证")


def _load_1m_df():
    """Real 1-minute bars (600519, 2026-12-11 ~ 2026-12-24, 2400 bars from TDX)."""
    return load_csv(FIXTURE_1M, freq="1m", symbol="sh600519")


@pytest.fixture(scope="module")
def bars_600519():
    df = load_tdx_day("sh600519", tdx_dir=TDX_DIR, last_n=600)
    return dataframe_to_bars(df, freq=Freq.D, symbol="sh600519")


@requires_tdx
def test_tdx_loader_returns_real_bars():
    df = load_tdx_day("sh600519", tdx_dir=TDX_DIR, last_n=120)
    assert len(df) == 120
    assert list(df.columns)[:8] == ["dt", "open", "high", "low", "close", "volume", "amount", "symbol"]
    assert (df["high"] >= df["low"]).all()
    assert df["dt"].is_monotonic_increasing
    assert str(df["dt"].iloc[-1].date()) == "2026-12-24"


@requires_tdx
def test_engine_structure_invariants(bars_600519):
    eng = ChanEngine(symbol="sh600519", freq=Freq.D).run(bars_600519)
    assert len(eng.raw_bars) == 600
    assert len(eng.merged_bars) > 100
    assert len(eng.fx_list) > 50
    assert len(eng.bi_list) >= 10
    assert len(eng.seg_list) >= 3

    sure = eng.finished_bis
    assert len(sure) >= 10
    for i in range(len(sure) - 1):
        assert sure[i].direction != sure[i + 1].direction
        assert sure[i].end_raw.idx < sure[i + 1].end_raw.idx
    for bi in sure:
        assert bi.begin_raw.idx <= bi.end_raw.idx
        if bi.is_up:
            assert bi.end_val > bi.begin_val
        else:
            assert bi.end_val < bi.begin_val
        assert 0.0 <= bi.snr <= 1.0
        assert 0.0 <= bi.rsq <= 1.0

    for i in range(len(eng.seg_list) - 1):
        assert eng.seg_list[i].direction != eng.seg_list[i + 1].direction
    for z in eng.valid_zs_list:
        assert z.zd < z.zg
        assert z.dd <= z.zd and z.zg <= z.gg
        assert z.line_count >= 2
        assert not z.is_one_bi_zs

    for bsp in eng.bs_points:
        assert bsp.types
        assert bsp.is_buy == bsp.line.is_down
        assert bsp.price > 0
    assert eng.ubi is not None
    assert eng.ubi.raw_len >= 1


@requires_tdx
def test_batch_equals_incremental(bars_600519):
    batch = ChanEngine(symbol="sh600519", freq=Freq.D).run(bars_600519)
    inc = ChanEngine(symbol="sh600519", freq=Freq.D)
    for bar in bars_600519:
        inc.feed(bar)
    inc.finalize()
    assert [b.idx for b in batch.bi_list] == [b.idx for b in inc.bi_list]
    assert [(b.direction, b.begin_raw.idx, b.end_raw.idx) for b in batch.bi_list] == [
        (b.direction, b.begin_raw.idx, b.end_raw.idx) for b in inc.bi_list
    ]
    assert [(z.zd, z.zg, z.dd, z.gg) for z in batch.zs_list] == [(z.zd, z.zg, z.dd, z.gg) for z in inc.zs_list]
    assert len(batch.seg_list) == len(inc.seg_list)


@requires_tdx
def test_truncation_invariance_no_lookahead(bars_600519):
    full = ChanEngine(symbol="sh600519", freq=Freq.D).run(bars_600519)
    full_sure = [(b.idx, b.direction.value, b.begin_raw.idx, b.end_raw.idx) for b in full.finished_bis]
    for cut in (200, 300, 450):
        sub = ChanEngine(symbol="sh600519", freq=Freq.D).run(bars_600519[:cut])
        sub_sure = [(b.idx, b.direction.value, b.begin_raw.idx, b.end_raw.idx) for b in sub.finished_bis]
        for rec in sub_sure:
            if rec[0] < len(full_sure) and full_sure[rec[0]][3] <= cut - 15:
                assert rec == full_sure[rec[0]], f"cut={cut} 确认笔被未来数据改变: {rec}"


@requires_tdx
def test_report_dimensions_and_serialization(bars_600519):
    df = load_tdx_day("sh600519", tdx_dir=TDX_DIR, last_n=600)
    analyzer = StockAnalyzer()
    rep = analyzer.analyze_df(df, symbol="sh600519", freq="1d", multi_level=True)

    assert rep.symbol == "sh600519"
    assert rep.freq == "1d"
    assert rep.as_of == "2026-12-24"
    assert rep.bar_count == 600
    assert rep.current_price > 0
    assert isinstance(rep.bias, BiasStance)
    assert -100.0 <= rep.net_score <= 100.0

    pos = rep.position
    assert pos.pivot_zone in {
        "above_gg", "above_zg", "upper_half", "lower_half", "below_zd", "below_dd", "no_pivot",
    }
    assert pos.pivot_zone_zh
    assert pos.bi_status
    assert pos.ubi_raw_len >= 1
    assert pos.price_percentile_60 is not None and 0.0 <= pos.price_percentile_60 <= 100.0
    assert pos.nearest_support is not None and pos.nearest_resistance is not None
    assert pos.nearest_support["price"] < rep.current_price <= pos.nearest_resistance["price"]

    st = rep.structure_type
    assert isinstance(st.regime, TrendRegime)
    assert st.regime_zh
    assert st.three_bi_pattern
    assert st.last_bi_quality and "snr" in st.last_bi_quality

    opp = rep.opportunities
    risk = rep.risks
    assert 0.0 <= opp.score <= 100.0
    assert opp.level in {"strong", "moderate", "weak", "none"}
    assert 0.0 <= risk.score <= 100.0
    assert risk.level_zh
    assert rep.decision_boundaries
    assert rep.element_counts["raw_bars"] == 600
    assert rep.element_counts["bi"] >= 10

    # Multi-level resonance over real data (daily + weekly resampled)
    ml = rep.multi_level
    assert ml is not None
    assert "1d" in ml.levels and "1w" in ml.levels
    assert ml.alignment_state
    assert len(ml.per_level_snapshot) == len(ml.levels)
    assert ml.per_level_snapshot[0]["freq"] == "1d"

    # JSON-safe and deterministic
    payload = json.dumps(rep.to_dict(), ensure_ascii=False)
    assert len(payload) > 1000
    rep2 = analyzer.analyze_df(df, symbol="sh600519", freq="1d", multi_level=True)
    assert rep.to_dict() == rep2.to_dict()

    md = rep.to_markdown()
    for section in (
        "## 一、位置",
        "## 二、类型",
        "## 三、机会",
        "## 四、风险",
        "## 五、多级别联立（逐级传导与大级别约束）",
        "## 六、完全分类边界",
    ):
        assert section in md
    txt = rep.to_text()
    assert "【一、位置】" in txt and "【四、风险】" in txt


@requires_tdx
def test_report_on_multiple_real_stocks():
    analyzer = StockAnalyzer()
    for code in ("sz000001", "sh601318", "sz300102", "sh603116"):
        df = load_tdx_day(code, tdx_dir=TDX_DIR, last_n=400)
        rep = analyzer.analyze_df(df, symbol=code, freq="1d")
        assert rep.bar_count == 400
        assert rep.raw_summary
        d = rep.to_dict()
        json.dumps(d, ensure_ascii=False)
        # Scores must stay bounded and bias consistent with net score sign rules
        assert 0.0 <= rep.opportunities.score <= 100.0
        assert 0.0 <= rep.risks.score <= 100.0
        if rep.bias == BiasStance.BULLISH:
            assert rep.net_score >= 35.0
        if rep.bias == BiasStance.BEARISH:
            assert rep.net_score <= -35.0


def test_config_overrides_and_validation():
    cfg = ChanConfig.from_dict({"bi_strict": False, "divergence_rate-buy": 0.85, "seg_algo": "chan"})
    assert cfg.bi_strict is False
    assert cfg.bi_buy_conf.divergence_rate == 0.85
    with pytest.raises(ValueError):
        ChanConfig.from_dict({"no_such_key": 1})
    with pytest.raises(ValueError):
        ChanConfig.from_dict({"max_bs2_rate": 1.5})


def test_analyzer_rejects_empty_input():
    with pytest.raises(ValueError):
        StockAnalyzer().analyze([], symbol="EMPTY", freq="1d")


def test_resample_minute_ladder_real_data():
    """真实 1 分钟数据重采样为 5m/15m/30m/60m，验证 OHLCV 聚合口径。"""
    df = _load_1m_df()
    bars = dataframe_to_bars(df, freq=Freq.M1, symbol="sh600519")
    assert len(bars) == 2400
    assert len({b.dt.strftime("%Y-%m-%d") for b in bars}) == 10

    m5 = resample_bars(bars, Freq.M5, drop_unfinished=True)
    m15 = resample_bars(bars, Freq.M15)
    m30 = resample_bars(bars, Freq.M30)
    m60 = resample_bars(bars, Freq.M60)
    assert (len(m5), len(m15), len(m30), len(m60)) == (480, 160, 80, 40)

    # 第一根 5 分钟线由 09:31~09:35 五根 1 分钟线合成
    assert m5[0].dt.strftime("%H:%M") == "09:35"
    first5 = bars[:5]
    assert m5[0].open == first5[0].open
    assert m5[0].close == first5[-1].close
    assert m5[0].high == max(b.high for b in first5)
    assert m5[0].low == min(b.low for b in first5)
    assert abs(m5[0].volume - sum(b.volume for b in first5)) < 1e-3
    assert abs(sum(b.volume for b in m5) - sum(b.volume for b in bars)) < 1e-2

    # A股时段：60 分钟每日 4 根（10:30/11:30/14:00/15:00）
    per_day = {}
    for b in m60:
        per_day.setdefault(b.dt.strftime("%Y-%m-%d"), []).append(b.dt.strftime("%H:%M"))
    assert all(len(v) == 4 for v in per_day.values())
    assert next(iter(per_day.values())) == ["10:30", "11:30", "14:00", "15:00"]
    assert m15[0].dt.strftime("%H:%M") == "09:45"
    assert m30[0].dt.strftime("%H:%M") == "10:00"


def test_default_intraday_ladder_analysis():
    """1m 基础周期默认启用 1m/5m/15m/30m/60m 五级联立（日线样本不足自动跳过）。"""
    df = _load_1m_df()
    rep = StockAnalyzer().analyze_df(df, symbol="sh600519", freq="1m", multi_level=True)
    assert rep.freq == "1m"
    assert rep.bar_count == 2400
    ml = rep.multi_level
    assert ml is not None
    assert ml.levels == ["1m", "5m", "15m", "30m", "60m"]
    assert len(ml.per_level_snapshot) == 5
    assert ml.per_level_snapshot[0]["bar_count"] == 2400
    assert ml.alignment_state
    assert len(ml.interval_nesting) == 4


@requires_tdx
def test_six_level_joint_analysis_real_data():
    """1m/5m/15m/30m/60m/1d 六级共同分析（日线用本地真实日线补充长历史）。"""
    df = _load_1m_df()
    ddf = load_tdx_day("sh600519", tdx_dir=TDX_DIR, last_n=500)
    extra = {Freq.D: dataframe_to_bars(ddf, freq=Freq.D, symbol="sh600519")}
    rep = StockAnalyzer().analyze_df(
        df,
        symbol="sh600519",
        freq="1m",
        multi_level=True,
        levels=["1m", "5m", "15m", "30m", "60m", "1d"],
        extra_level_bars=extra,
    )
    ml = rep.multi_level
    assert ml is not None
    assert ml.levels == ["1m", "5m", "15m", "30m", "60m", "1d"]
    snaps = {s["freq"]: s for s in ml.per_level_snapshot}
    assert set(snaps) == {"1m", "5m", "15m", "30m", "60m", "1d"}
    assert snaps["1m"]["bar_count"] == 2400
    assert snaps["5m"]["bar_count"] == 480
    assert snaps["15m"]["bar_count"] == 160
    assert snaps["30m"]["bar_count"] == 80
    assert snaps["60m"]["bar_count"] == 40
    assert snaps["1d"]["bar_count"] == 500  # 来自本地真实日线，而非10天分钟重采样
    assert ml.alignment_state and ml.macd_resonance
    assert len(ml.interval_nesting) == 5
    json.dumps(rep.to_dict(), ensure_ascii=False)


def test_stepwise_synthesis_matches_direct():
    """逐级合成 1m→5m→15m→30m→60m 与直接从 1m 重采样结果一致（桶边界嵌套）。"""
    df = _load_1m_df()
    bars = dataframe_to_bars(df, freq=Freq.M1, symbol="sh600519")
    m5 = resample_bars(bars, Freq.M5, drop_unfinished=False)
    m15_step = resample_bars(m5, Freq.M15, drop_unfinished=False)
    m15_direct = resample_bars(bars, Freq.M15, drop_unfinished=False)
    assert len(m15_step) == len(m15_direct) == 160
    for a, b in zip(m15_step, m15_direct):
        assert a.dt == b.dt
        assert abs(a.open - b.open) < 1e-9 and abs(a.close - b.close) < 1e-9
        assert abs(a.high - b.high) < 1e-9 and abs(a.low - b.low) < 1e-9
        assert abs(a.volume - b.volume) < 1e-2
    m30_step = resample_bars(m15_step, Freq.M30, drop_unfinished=False)
    m30_direct = resample_bars(bars, Freq.M30, drop_unfinished=False)
    assert len(m30_step) == len(m30_direct) == 80
    assert all(a.dt == b.dt and abs(a.close - b.close) < 1e-9 for a, b in zip(m30_step, m30_direct))
    m60_step = resample_bars(m30_step, Freq.M60, drop_unfinished=False)
    m60_direct = resample_bars(bars, Freq.M60, drop_unfinished=False)
    assert len(m60_step) == len(m60_direct) == 40
    assert all(a.dt == b.dt and abs(a.high - b.high) < 1e-9 for a, b in zip(m60_step, m60_direct))


@requires_tdx
def test_bidirectional_multi_level_influence_real_data():
    """真实数据验证：小→大逐级传导链 + 大→小约束 + 区间套。"""
    df = _load_1m_df()
    ddf = load_tdx_day("sh600519", tdx_dir=TDX_DIR, last_n=500)
    extra = {Freq.D: dataframe_to_bars(ddf, freq=Freq.D, symbol="sh600519")}
    rep = StockAnalyzer().analyze_df(
        df,
        symbol="sh600519",
        freq="1m",
        multi_level=True,
        levels=["1m", "5m", "15m", "30m", "60m", "1d"],
        extra_level_bars=extra,
    )
    ml = rep.multi_level
    assert ml is not None
    # 小→大：5 对相邻级别传导链
    assert len(ml.propagation_chain) == 5
    assert [c["from"] for c in ml.propagation_chain] == ["1m", "5m", "15m", "30m", "60m"]
    assert [c["to"] for c in ml.propagation_chain] == ["5m", "15m", "30m", "60m", "1d"]
    assert all(c["note"] for c in ml.propagation_chain)
    assert 1 <= ml.transmission_depth <= 6
    assert ml.small_to_large_warning
    # 大→小：每个小级别都有来自最大级别的约束
    assert len(ml.top_down_constraints) == 5
    assert all(c["constraint_from"] == "1d" for c in ml.top_down_constraints)
    assert all(c["text"] for c in ml.top_down_constraints)
    # 快照包含双向影响字段
    for snap in ml.per_level_snapshot:
        for key in ("last_bar_complete", "current_leg", "fresh_signal", "upward_influence", "downward_constraint"):
            assert key in snap
    assert ml.composite_view
    md = rep.to_markdown()
    assert "### 逐级传导（小→大）" in md
    assert "### 大级别约束（大→小）" in md
    json.dumps(rep.to_dict(), ensure_ascii=False)


def test_in_progress_higher_bar_reflects_small_level():
    """小级别进行中时，大级别最后一根K线为“进行中”并实时包含小级别最新价。"""
    df = _load_1m_df()
    ts = df["dt"].dt.strftime("%Y-%m-%d %H:%M")
    last_day = ts.iloc[-1][:10]
    keep = (ts.str[:10] < last_day) | ((ts.str[:10] == last_day) & (ts.str[11:16] <= "10:07"))
    cut = df.loc[keep].reset_index(drop=True)
    assert ts.iloc[0][:10] <= str(cut["dt"].iloc[-1])[:10]
    assert cut["dt"].iloc[-1].strftime("%H:%M") == "10:07"
    rep = StockAnalyzer().analyze_df(
        cut, symbol="sh600519", freq="1m", multi_level=True, levels=["1m", "5m", "15m", "30m"]
    )
    ml = rep.multi_level
    snaps = {s["freq"]: s for s in ml.per_level_snapshot}
    assert snaps["1m"]["last_bar_complete"] is True
    for lv in ("5m", "15m", "30m"):
        assert snaps[lv]["last_bar_complete"] is False
        assert snaps[lv]["close"] == pytest.approx(rep.current_price, abs=1e-6)


# =====================================================================
# 108课原文结构规则验证（全部基于真实行情，无 mock / 无模拟数据）
# =====================================================================

@requires_tdx
def test_chan108_bi_state_and_pivot_monitor_real_daily():
    """第91课笔四状态 + 第92课中枢震荡监视器 Z/Zn + 第77课缺口分类。"""
    df = load_tdx_day("sh600519", tdx_dir=TDX_DIR, last_n=600)
    rep = StockAnalyzer().analyze_df(df, symbol="sh600519", freq="1d")
    st = rep.structure_type
    bs = st.bi_state
    assert bs["available"] is True
    assert bs["state"] in {"(1,1)", "(1,0)", "(-1,1)", "(-1,0)"}
    assert bs["phase"] in (0, 1)
    assert bs["next_states"]
    assert bs["direction"] in {"up", "down"}
    if bs["state"] == "(1,1)":
        assert bs["next_states"] == ["(1,0)"]
    if bs["state"] == "(-1,0)":
        assert set(bs["next_states"]) == {"(-1,1)", "(1,1)"}
    # 第91课四状态只允许固定转移：(1,1)→(1,0)；(1,0)→(1,1)/(-1,1)；(-1,1)→(-1,0)；(-1,0)→(-1,1)/(1,1)
    from chan_fusion.analyzers.chan_rules import bi_state_transition_allowed

    assert bi_state_transition_allowed("(1,1)", "(1,0)") is True
    assert bi_state_transition_allowed("(1,1)", "(-1,1)") is False
    assert bi_state_transition_allowed("(1,0)", "(1,1)") is True
    assert bi_state_transition_allowed("(1,0)", "(-1,1)") is True
    assert bi_state_transition_allowed("(-1,1)", "(-1,0)") is True
    assert bi_state_transition_allowed("(-1,0)", "(1,1)") is True
    assert bi_state_transition_allowed("(-1,0)", "(-1,1)") is True
    assert bi_state_transition_allowed("(-1,0)", "(1,0)") is False

    mon = rep.position.pivot_monitor
    assert mon["available"] is True
    z = rep.position.active_zs
    assert mon["zn_count"] == z["line_count"]
    assert mon["z"] == pytest.approx((z["zd"] + z["zg"]) * 0.5, abs=1e-3)
    assert mon["last_zn"] == mon["zn_list"][-1]
    assert mon["bias"] in {"偏强", "偏弱", "中性"}
    if mon["last_zn"] > mon["z"]:
        assert mon["bias"] == "偏强"
    elif mon["last_zn"] < mon["z"]:
        assert mon["bias"] == "偏弱"
    assert "震荡中轴Z=" in mon["text"]

    for g in rep.position.gap_classification:
        assert g["gap_type"] in {"突破性缺口", "中继性缺口", "衰竭性缺口", "普通缺口"}
        if g["gap_type"] in ("中继性缺口", "衰竭性缺口"):
            assert isinstance(g["post_cover_new_extreme"], bool)
            assert g["is_covered"] is True


@requires_tdx
def test_chan108_zs_relation_and_regime_theorem_real():
    """第18/20课：趋势中枢间不得有任何波动重叠；中枢中心定理二关系判定。"""
    from chan_fusion.analyzers.chan_rules import zs_relation
    from chan_fusion.analyzers.context import AnalysisContext
    from chan_fusion.analyzers.structure import classify_regime

    for code in ("sh600519", "sz000001", "sh601318"):
        df = load_tdx_day(code, tdx_dir=TDX_DIR, last_n=400)
        bars = dataframe_to_bars(df, freq=Freq.D, symbol=code)
        eng = ChanEngine(symbol=code, freq=Freq.D).run(bars)
        ctx = AnalysisContext(eng, symbol=code, freq=Freq.D)
        regime, _ = classify_regime(ctx)
        seg = ctx.current_seg
        zs_seq = ctx.zs_in_seg(seg.idx) if seg is not None else []
        if len(zs_seq) < 2:
            zs_seq = ctx.valid_zs
        if regime == TrendRegime.TREND_UP and len(zs_seq) >= 2:
            assert zs_seq[-1].dd > zs_seq[-2].gg
        if regime == TrendRegime.TREND_DOWN and len(zs_seq) >= 2:
            assert zs_seq[-1].gg < zs_seq[-2].dd
        valid = ctx.valid_zs
        for z1, z2 in zip(valid, valid[1:]):
            rel = zs_relation(z1, z2)
            if z2.gg < z1.dd:
                assert rel["kind"] == "下跌延续"
            elif z2.dd > z1.gg:
                assert rel["kind"] == "上涨延续"
            elif (z2.zg < z1.zd and z2.gg >= z1.dd) or (z2.zd > z1.zg and z2.dd <= z1.gg):
                assert rel["kind"] == "高级别中枢"
            else:
                assert rel["kind"] == "重叠"
        for z in valid:
            if z.line_count >= 9:
                assert z.is_level_upgraded is True
                b = z.upgrade_bounds()
                if b is not None:
                    assert b[0] < b[1]


@requires_tdx
def test_chan108_bsp_divergence_kind_real():
    """第27/37课：第一类买卖点必须区分趋势背驰 / 盘整背驰，且趋势背驰须创新高/新低。"""
    for code in ("sh600519", "sz000001", "sh601318", "sz300102"):
        df = load_tdx_day(code, tdx_dir=TDX_DIR, last_n=500)
        bars = dataframe_to_bars(df, freq=Freq.D, symbol=code)
        eng = ChanEngine(symbol=code, freq=Freq.D).run(bars)
        for bsp in list(eng.bs_points) + list(eng.seg_bs_points):
            if BspType.T1 in bsp.types:
                assert bsp.divergence_kind in {"趋势背驰", "盘整背驰"}
                assert bsp.zs_cnt_before >= 1
                if bsp.divergence_kind == "趋势背驰":
                    assert bsp.zs_cnt_before >= 2
                    assert bsp.features.get("new_extreme") == 1.0
            if BspType.T1P in bsp.types:
                assert bsp.divergence_kind == "盘整背驰"


@requires_tdx
def test_chan108_same_level_decomposition_real():
    """第38-40课：同级别分解 Ai 与 Ai+2 盘整背驰比较 + 机械规则。"""
    df = load_tdx_day("sh600519", tdx_dir=TDX_DIR, last_n=600)
    rep = StockAnalyzer().analyze_df(df, symbol="sh600519", freq="1d")
    sld = rep.structure_type.same_level_decomposition
    if sld.get("available"):
        assert sld["ai_count"] >= 3
        assert sld["current_rule"]
        for ai in sld["ai_list"]:
            assert ai["direction"] in {"up", "down"}
            assert ai["high"] >= ai["low"]
            assert ai["macd_area"] >= 0.0
        for cmp_ in sld["comparisons"]:
            assert cmp_["ai2"] == cmp_["ai"] + 2
            assert cmp_["rate"] >= 0.0
            assert bool(cmp_["signal"]) == bool(cmp_["is_consolidation_divergence"])
            if cmp_["is_consolidation_divergence"]:
                assert cmp_["new_extreme"] is True
                assert cmp_["rate"] <= 0.9
        # 已确认线段方向必然交替（同级别分解序列基本性质）
        dirs = [ai["direction"] for ai in sld["ai_list"]]
        assert all(dirs[i] != dirs[i + 1] for i in range(len(dirs) - 1))


@requires_tdx
def test_chan108_divergence_evolution_and_zhongyin_real():
    """第29课背驰后三种演化 + 第89/90/99课中阴阶段（真实多股验证）。"""
    for code in ("sh600519", "sz000001", "sh600036", "sz300102"):
        df = load_tdx_day(code, tdx_dir=TDX_DIR, last_n=400)
        rep = StockAnalyzer().analyze_df(df, symbol=code, freq="1d")
        evo = rep.structure_type.divergence_evolution
        assert "available" in evo
        if evo["available"]:
            assert evo["detail"]
            if evo["stage"].startswith("历史背驰"):
                assert evo.get("stale") is True
                assert evo["bars_since_bsp"] > 120
            else:
                assert evo["stage"] in {"待观察", "最弱演化", "转折演化", "转折确认", "无对应中枢"}
                assert evo.get("stale") is False
            if evo["stage"] == "最弱演化":
                assert evo["evolution"] == "最后中枢级别扩展"
        zy = rep.structure_type.zhongyin_state
        assert "active" in zy and zy["stage"]
        assert isinstance(zy.get("boll_hint", ""), str)
        if zy["active"]:
            assert zy["detail"]
            assert zy["health"] in {"待定", "健康", "不健康", "待确认"}
        if zy.get("boll_bandwidth_pct") is not None:
            assert 0.0 <= zy["boll_bandwidth_pct"] <= 100.0


@requires_tdx
def test_chan108_divergence_area_zero_pullback_and_multi_rules_real():
    """第24/25课面积背驰+黄白线回拉0轴；第33/36课多义性；第38-40课换档；第92课楔型字段。"""
    from chan_fusion.core.enums import PowerAlgo

    cfg = ChanConfig()
    assert cfg.bi_buy_conf.macd_algo == PowerAlgo.FULL_AREA
    assert cfg.bi_sell_conf.macd_algo == PowerAlgo.FULL_AREA

    for code in ("sh600519", "sz000001", "sh601318"):
        df = load_tdx_day(code, tdx_dir=TDX_DIR, last_n=600)
        bars = dataframe_to_bars(df, freq=Freq.D, symbol=code)
        eng = ChanEngine(symbol=code, freq=Freq.D).run(bars)
        for z in eng.valid_zs_list:
            assert z.effective_zd <= z.effective_zg
            if z.is_level_upgraded and z.upgrade_bounds() is not None:
                assert (z.effective_zd, z.effective_zg) == z.upgrade_bounds()
            else:
                assert (z.effective_zd, z.effective_zg) == (z.zd, z.zg)
        for bsp in list(eng.bs_points) + list(eng.seg_bs_points):
            if BspType.T1 in bsp.types:
                assert "macd_zero_pullback" in bsp.features
                assert "dif_pullback_ratio" in bsp.features
                assert bsp.features["macd_zero_pullback"] in (0.0, 1.0)

        rep = StockAnalyzer().analyze_df(df, symbol=code, freq="1d")
        st = rep.structure_type
        assert "items" in st.multi_interpretation
        sld = st.same_level_decomposition
        if sld.get("available"):
            assert sld.get("mode") in {"当前级别", "换档到上一级别"}
            assert sld.get("active_level") in {"线段", "递归线段"}
            assert isinstance(sld.get("base"), dict) and "current_rule" in sld["base"]
        mon = rep.position.pivot_monitor
        assert "wedge" in mon
        assert "ended" in st.zhongyin_state


@requires_tdx
def test_chan108_multi_level_bi_state_relations_real():
    """第91课跨级别笔状态表里关系 + 第90课中阴/BOLL收口提示（1m→日线六级真实数据）。"""
    df = _load_1m_df()
    ddf = load_tdx_day("sh600519", tdx_dir=TDX_DIR, last_n=500)
    extra = {Freq.D: dataframe_to_bars(ddf, freq=Freq.D, symbol="sh600519")}
    rep = StockAnalyzer().analyze_df(
        df,
        symbol="sh600519",
        freq="1m",
        multi_level=True,
        levels=["1m", "5m", "15m", "30m", "60m", "1d"],
        extra_level_bars=extra,
    )
    ml = rep.multi_level
    assert len(ml.bi_state_relations) == len(ml.levels) - 1
    for rel in ml.bi_state_relations:
        assert rel["small_state"] in {"(1,1)", "(1,0)", "(-1,1)", "(-1,0)"}
        assert rel["big_state"] in {"(1,1)", "(1,0)", "(-1,1)", "(-1,0)"}
        assert rel["relation"] and rel["note"]
        assert rel["severity"] in {"none", "watch", "warning"}
    for snap in ml.per_level_snapshot:
        assert snap["bi_state"] in {"(1,1)", "(1,0)", "(-1,1)", "(-1,0)"}
        assert snap["bi_state_zh"]
    for q in ml.qjt_confirmations:
        assert q.startswith(("区间套确认", "区间套待确认", "区间套不成立"))
    assert isinstance(ml.zhongyin_hint, str)
    json.dumps(rep.to_dict(), ensure_ascii=False)


@requires_tdx
def test_scoring_symmetric_and_uncertainty_excluded_real():
    """评分架构校验：机会/风险同源对称；不确定性/数据提示不进入方向评分；net=机会-风险。"""
    from chan_fusion.analyzers.context import AnalysisContext
    from chan_fusion.analyzers.opportunity import (
        _CATEGORY_WEIGHT as O_WEIGHT,
        _STRUCTURAL_CATS as O_STRUCT,
        _category_scores as o_cats,
    )
    from chan_fusion.analyzers.risk import (
        _STRUCTURAL_CATS as R_STRUCT,
        _UNCERTAINTY_CATS,
        _category_scores as r_cats,
    )
    from chan_fusion.analyzers.scoring import context_bias, regime_tilt

    saw_uncertainty = False
    for code in ("sz002104", "sh600519", "sz000001", "sh601318"):
        df = load_tdx_day(code, tdx_dir=TDX_DIR, last_n=600)
        bars = dataframe_to_bars(df, freq=Freq.D, symbol=code)
        eng = ChanEngine(symbol=code, freq=Freq.D).run(bars)
        ctx = AnalysisContext(eng, symbol=code, freq=Freq.D)
        rep = StockAnalyzer().analyze_df(df, symbol=code, freq="1d")
        cb, bear_notes, bull_notes = context_bias(ctx)
        tilt = regime_tilt(rep.structure_type.regime)
        assert -12.0 <= cb <= 12.0
        assert -6.0 <= tilt <= 6.0
        assert rep.net_score == pytest.approx(rep.opportunities.score - rep.risks.score, abs=1e-9)

        # 机会：结构强度*0.80 + 共振(上限16) + tilt + cb（不再二次扣风险分）
        o_expected = 0.0
        if rep.opportunities.items:
            oc = o_cats(rep.opportunities.items)
            ostr = max((v for k, v in oc.items() if k in O_STRUCT), default=0.0)
            oextra = [k for k, v in oc.items() if v >= 50.0]
            oconf = min(16.0, max(0.0, 5.0 * (len(oextra) - 1))) if ostr > 0 else 0.0
            o_expected = max(0.0, min(100.0, ostr * 0.80 + oconf + tilt + cb))
        else:
            o_expected = max(0.0, min(100.0, tilt + cb))
        assert rep.opportunities.score == pytest.approx(o_expected, abs=1e-6)

        # 风险：仅方向性信号参与；structure_risk / data_risk 不计入方向评分
        uncertainty = [s for s in rep.risks.items if s.category in _UNCERTAINTY_CATS]
        if uncertainty:
            saw_uncertainty = True
        directional = [s for s in rep.risks.items if s.category not in _UNCERTAINTY_CATS]
        rc = r_cats(directional)
        rstr = max((v for k, v in rc.items() if k in R_STRUCT), default=0.0)
        rextra = [k for k, v in rc.items() if v >= 50.0]
        rconf = min(16.0, max(0.0, 5.0 * (len(rextra) - 1))) if rstr > 0 else 0.0
        r_expected = max(0.0, min(100.0, rstr * 0.80 + rconf - tilt - cb))
        assert rep.risks.score == pytest.approx(r_expected, abs=1e-6)
        assert O_WEIGHT and O_STRUCT
    assert saw_uncertainty, "真实样本应包含虚拟笔/线段未确认等不确定性提示，用于验证其不计入方向评分"


@requires_tdx
def test_score_balance_across_real_dates():
    """真实多股多时点校验：机会与风险评分不再存在系统性单边偏高。"""
    codes = [
        "sh600519", "sz000001", "sh601318", "sz002104", "sh600036",
        "sz000858", "sh601166", "sz000333", "sh600276", "sz002415",
    ]
    analyzer = StockAnalyzer()
    diffs = []
    for cut in (450, 600):
        rows = []
        for code in codes:
            bars = dataframe_to_bars(load_tdx_day(code, tdx_dir=TDX_DIR, last_n=600), freq=Freq.D, symbol=code)
            if len(bars) < cut:
                continue
            rep = analyzer.analyze(bars[:cut], symbol=code, freq=Freq.D)
            rows.append((rep.opportunities.score, rep.risks.score))
        assert len(rows) >= 8
        avg_o = sum(r[0] for r in rows) / len(rows)
        avg_r = sum(r[1] for r in rows) / len(rows)
        diffs.append(avg_r - avg_o)
        # 修复前平均风险比机会高约20分；对称评分后应回到可解释区间
        assert abs(avg_r - avg_o) < 15.0
        for o, r in rows:
            assert 0.0 <= o <= 100.0 and 0.0 <= r <= 100.0
    # 不同时点差值应有正有负（或接近0），而非始终单边
    assert min(diffs) < 5.0


def test_parent_child_report_real_minute_data():
    """父级—次级递归：真实1分钟快照重采样 30m(父) + 5m(次级)，验证递归构成与区间套字段。"""
    df = _load_1m_df()
    m1 = dataframe_to_bars(df, freq=Freq.M1, symbol="sh600519")
    parent_bars = resample_bars(m1, Freq.M30, drop_unfinished=False)
    child_bars = resample_bars(m1, Freq.M5, drop_unfinished=False)
    assert len(parent_bars) == 80 and len(child_bars) == 480
    rep = StockAnalyzer().analyze(
        parent_bars,
        symbol="sh600519",
        freq=Freq.M30,
        multi_level=True,
        levels=["30m", "60m"],
        parent_child_bars={Freq.M5: child_bars},
    )
    pc = rep.parent_child
    assert pc is not None
    assert pc.parent_freq == "30m" and pc.child_freq == "5m"
    assert pc.parent_trend and pc.child_trend
    assert pc.parent_legs
    for leg in pc.parent_legs:
        assert leg["dir"] in {"up", "down"}
        assert leg["child_bars"] >= 0
        assert leg["child_divergence"]["kind"] in {
            "趋势背驰", "盘整背驰", "笔背驰", "无背驰", "力度扩张", "数据不足",
        }
    assert pc.linkage_status
    assert pc.recursive_chain
    bi_rel = pc.parent_child_bi_state
    assert bi_rel["parent"]["state"] and bi_rel["child"]["state"]
    assert bi_rel["relation"]["relation"]
    json.dumps(rep.to_dict(), ensure_ascii=False)


def test_level_influence_ladder_real_minute_data():
    """多级别父级—次级互相影响：真实1分钟快照重采样 1m/5m/15m/30m/60m 五级联立。"""
    df = _load_1m_df()
    bars = dataframe_to_bars(df, freq=Freq.M1, symbol="sh600519")
    rep = StockAnalyzer().analyze(
        bars,
        symbol="sh600519",
        freq=Freq.M1,
        multi_level=True,
        levels=["1m", "5m", "15m", "30m", "60m"],
    )
    li = rep.level_influence
    assert li is not None
    assert li.levels == ["1m", "5m", "15m", "30m", "60m"]
    assert len(li.pair_relations) == 4
    for rel in li.pair_relations:
        assert rel["parent_constraint"] and rel["mutual_state"]
        assert rel["constraint_code"] in {"support_long", "restrict_long", "turning", "neutral"}
        assert rel["parent_freq"] in li.levels and rel["child_freq"] in li.levels
    assert len(li.level_states) == 5
    assert li.chain_status
    assert li.small_to_large and li.small_to_large.get("detail")
    assert li.high_to_low and li.high_to_low.get("summary")
    assert len(li.recursive_checks) == 4
    assert li.composite
    assert rep.net_score == pytest.approx(rep.opportunities.score - rep.risks.score, abs=1e-9)
    json.dumps(rep.to_dict(), ensure_ascii=False)


def test_pytdx_loader_and_parent_child_real():
    """pytdx 联网真实行情：sz002104 六级别（1m/5m/15m/30m/60m/日线）父级—次级互相影响；无网络自动跳过。"""
    from chan_fusion.pytdx_loader import fetch_pytdx_bars

    try:
        ddf = fetch_pytdx_bars("sz002104", freq="1d", last_n=600)
        cdf = fetch_pytdx_bars("sz002104", freq="30m", last_n=1600)
    except Exception as exc:
        pytest.skip(f"pytdx 不可用（无网络/服务器不可达）: {exc}")
    assert len(ddf) >= 300 and len(cdf) >= 600
    assert list(ddf.columns)[:8] == ["dt", "open", "high", "low", "close", "volume", "amount", "symbol"]
    assert ddf["dt"].is_monotonic_increasing and cdf["dt"].is_monotonic_increasing
    assert ddf["dt"].iloc[-1].date() >= cdf["dt"].iloc[-1].date()

    parent_bars = dataframe_to_bars(ddf, freq=Freq.D, symbol="sz002104")
    lower_bars = {Freq.M30: dataframe_to_bars(cdf, freq=Freq.M30, symbol="sz002104")}
    for cf, n in ((Freq.M60, 600), (Freq.M15, 600), (Freq.M5, 600), (Freq.M1, 600)):
        cdf2 = fetch_pytdx_bars("sz002104", freq=cf, last_n=n)
        lower_bars[cf] = dataframe_to_bars(cdf2, freq=cf, symbol="sz002104")
    rep = StockAnalyzer().analyze(
        parent_bars,
        symbol="sz002104",
        freq=Freq.D,
        multi_level=True,
        levels=["1d", "1w"],
        parent_child_bars=lower_bars,
    )
    pc = rep.parent_child
    assert pc is not None
    # 默认按相邻递归阶梯取 60m（第61/89课“日线次级别取30分钟”的示例口径保留为
    # LESSON_CHILD_FREQ_MAP / 显式 child=30m 调用）
    assert pc.parent_freq == "1d" and pc.child_freq == "60m"
    assert pc.parent_bsps, "父级别应有买卖点用于父子联动"
    for b in pc.parent_bsps:
        assert b["status"]
        assert b["child_divergence"]["kind"] in {
            "趋势背驰", "盘整背驰", "笔背驰", "无背驰", "力度扩张", "数据不足",
        }
    assert pc.parent_pivot is not None
    assert pc.parent_pivot["child_zs_count"] >= 0
    assert pc.linkage_status
    assert pc.summary

    li = rep.level_influence
    assert li is not None
    assert li.levels == ["1m", "5m", "15m", "30m", "60m", "1d"]
    assert len(li.pair_relations) == 5
    assert li.chain_status and li.composite
    assert li.small_to_large.get("detail") and li.high_to_low.get("summary")
    assert len(li.recursive_checks) == 5
    assert rep.net_score == pytest.approx(rep.opportunities.score - rep.risks.score, abs=1e-9)
    json.dumps(rep.to_dict(), ensure_ascii=False)
