"""递归构造（次级别线段→父级笔/线段/中枢）离线测试。

使用确定性合成K线（5m/30m/日线同源价格路径），不依赖网络与本地行情文件。
真实行情端到端验证另见 README / report.md。
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta

import pytest

from chan_fusion.analyzers.analyzer import StockAnalyzer
from chan_fusion.analyzers.formatter import format_report_markdown, format_report_text
from chan_fusion.analyzers.recursive import (
    RECURSIVE_LADDER,
    RECURSIVE_PARENT,
    build_recursive_chain,
    build_recursive_level,
    build_recursive_report,
    summarize_chain,
)
from chan_fusion.core.engine import ChanEngine
from chan_fusion.core.enums import CHILD_FREQ_MAP, Direction, Freq
from chan_fusion.core.models import RawBar

T0 = datetime(2026, 1, 5, 9, 30)


def _price(minutes: float) -> float:
    return (
        10.0
        + 2.2 * math.sin(2 * math.pi * minutes / 720.0)
        + 0.9 * math.sin(2 * math.pi * minutes / 170.0)
        + 0.35 * math.sin(2 * math.pi * minutes / 61.0)
        + 0.0002 * minutes
    )


def _make_bars(freq: Freq, n: int, start_min: int, step_min: int, symbol: str = "TEST") -> list[RawBar]:
    out: list[RawBar] = []
    for i in range(n):
        t = start_min + i * step_min
        dt = T0 + timedelta(minutes=t)
        c = _price(t)
        o = _price(t - step_min) if i else c
        hi = max(o, c) + 0.06 + 0.03 * abs(math.sin(t / 37.0))
        lo = min(o, c) - 0.06 - 0.03 * abs(math.sin(t / 41.0))
        out.append(
            RawBar(
                idx=i,
                dt=dt,
                open=round(o, 3),
                high=round(hi, 3),
                low=round(lo, 3),
                close=round(c, 3),
                volume=1000.0 + i,
                amount=0.0,
                symbol=symbol,
                freq=freq,
            )
        )
    return out


@pytest.fixture(scope="module")
def synth():
    """5m 2400根（后段）、30m 800根（全段，5m只覆盖其中段）、日线 300根（覆盖30m前中段）。"""
    b5 = _make_bars(Freq.M5, 2400, start_min=1500, step_min=5)
    b30 = _make_bars(Freq.M30, 800, start_min=0, step_min=30)
    bD = _make_bars(Freq.D, 300, start_min=0, step_min=300)
    e5 = ChanEngine(symbol="TEST", freq=Freq.M5).run(b5)
    e30 = ChanEngine(symbol="TEST", freq=Freq.M30).run(b30)
    eD = ChanEngine(symbol="TEST", freq=Freq.D).run(bD)
    return {"b5": b5, "b30": b30, "bD": bD, "e5": e5, "e30": e30, "eD": eD}


def test_recursive_ladder_matches_child_freq_map():
    for parent, child in CHILD_FREQ_MAP.items():
        if parent == child:
            continue
        assert RECURSIVE_PARENT[parent] == child
        assert parent in RECURSIVE_LADDER
    # 递归阶梯自低向高：M5 必须在 M30 之前、M30 必须在日线之前
    assert RECURSIVE_LADDER.index(Freq.M5) < RECURSIVE_LADDER.index(Freq.M30) < RECURSIVE_LADDER.index(Freq.D)


def test_level_maps_child_segments_to_parent_bis(synth):
    e5, e30 = synth["e5"], synth["e30"]
    assert len(e5.seg_list) >= 3, "合成数据应产生足够的次级别线段"
    lv = build_recursive_level(e30, e5)
    assert lv is not None
    info = lv.info
    assert info["recursive"] is True
    assert info["parent_freq"] == e30.freq.label
    assert info["child_freq"] == e5.freq.label
    assert info["source"] == "recursive:5m→30m"
    assert info["child_seg_total"] == len(e5.seg_list)
    assert info["mapped_child_segs"] >= 1

    eng = lv.engine
    bis = eng.bi_list
    spl = info["splice"]
    assert len(bis) == spl["prefix_bis"] + spl["recursive_bis"] + spl["tail_bis"]
    assert len(bis) == info["bi_count"]
    assert spl["recursive_bis"] >= 1
    # 笔方向交替、端点均来自父级别真实K线
    p_raws = e30.raw_bars
    for i, b in enumerate(bis):
        assert b.begin_raw in p_raws and b.end_raw in p_raws
        assert b.begin_raw.idx < b.end_raw.idx
        if i:
            assert b.direction != bis[i - 1].direction
    # 递归笔是次级别线段的映射，且都落在递归覆盖区间内
    rec_bis = [b for b in bis if getattr(b, "recursive", False)]
    assert len(rec_bis) == spl["recursive_bis"]
    assert all(b.source_seg_idx is not None for b in rec_bis)
    cov = info["coverage"]
    first_bar = cov["recursive_first_bar"]
    last_bar = cov["recursive_last_bar"]
    assert first_bar == spl["recursive_first_bar"]
    assert last_bar == spl["recursive_last_bar"]
    assert cov["recursive_bars"] == last_bar - first_bar + 1
    assert cov["recursive_ratio"] == round(cov["recursive_bars"] / cov["bars_total"], 4)
    assert 0.0 < cov["recursive_ratio"] <= 1.0
    assert all(first_bar <= b.begin_raw.idx and b.end_raw.idx <= last_bar for b in rec_bis)
    # 5m 只覆盖 30m 中段 → 同时存在前段回退与尾段回退，且递归覆盖 < 100%
    assert cov["recursive_ratio"] < 0.999
    assert spl["prefix_bis"] > 0 and spl["tail_bis"] > 0
    assert cov["prefix_bars"] == spl["prefix_bars"] and cov["tail_bars"] == spl["tail_bars"]
    # 父级线段/中枢/买卖点都在递归笔上重新构造
    assert len(eng.seg_list) == info["seg_count"]
    assert len(eng.valid_zs_list) == info["valid_zs_count"]
    assert len(eng.bs_points) == info["bsp_count"]
    assert json.dumps(info, ensure_ascii=False, default=str)


def test_parent_engine_not_mutated(synth):
    e5, e30 = synth["e5"], synth["e30"]
    before = (
        len(e30.bi_list),
        len(e30.seg_list),
        len(e30.zs_list),
        len(e30.bs_points),
        e30.bi_list[0].end_raw.idx,
        e30.bi_list[-1].begin_raw.idx,
    )
    lv = build_recursive_level(e30, e5)
    assert lv is not None
    after = (
        len(e30.bi_list),
        len(e30.seg_list),
        len(e30.zs_list),
        len(e30.bs_points),
        e30.bi_list[0].end_raw.idx,
        e30.bi_list[-1].begin_raw.idx,
    )
    assert before == after
    assert lv.engine is not e30
    assert lv.engine.bi_list is not e30.bi_list


def test_chain_uses_recursive_child_engine(synth):
    e5, e30, eD = synth["e5"], synth["e30"], synth["eD"]
    chain = build_recursive_chain({Freq.M5: e5, Freq.M30: e30, Freq.D: eD})
    assert set(chain.levels) == {Freq.M30, Freq.D}
    assert chain.order == [Freq.M30, Freq.D]
    # M5 无次级别 1m → 跳过并记录原因，不抛异常
    assert "5m" in chain.skipped
    # 30m 级：由独立 5m 引擎递归
    lv30 = chain.levels[Freq.M30]
    assert lv30.info["child_seg_total"] == len(e5.seg_list)
    # 日线级：必须由“已递归的 30m 引擎”的线段递归，而不是独立 30m 的线段
    lvD = chain.levels[Freq.D]
    rec30_segs = len(lv30.engine.seg_list)
    indep30_segs = len(e30.seg_list)
    assert lvD.info["child_seg_total"] == rec30_segs
    if rec30_segs != indep30_segs:
        assert lvD.info["child_seg_total"] != indep30_segs
    assert lvD.info["parent_freq"] == "1d"
    # 报告结构
    rep = build_recursive_report(chain, base_level=lv30, base_freq=Freq.M30)
    assert rep["available"] is True
    assert rep["mode"] == "recursive"
    assert rep["base"]["parent_freq"] == "30m"
    assert "递归覆盖" in rep["summary"]
    assert [x["parent_code"] for x in rep["ladder"]] == ["30m", "D"]
    assert all(x["recursive"] for x in rep["ladder"])
    assert rep["ladder"][0]["coverage"]["recursive_ratio"] == lv30.info["coverage"]["recursive_ratio"]
    assert json.dumps(rep, ensure_ascii=False, default=str)
    assert "5m" in summarize_chain(chain)


def test_chain_and_report_degrade_gracefully(synth):
    e30 = synth["e30"]
    chain = build_recursive_chain({Freq.M30: e30})
    assert chain.levels == {}
    assert "30m" in chain.skipped
    rep = build_recursive_report(chain, base_level=None, base_freq=Freq.M30)
    assert rep["available"] is False
    assert rep["ladder"] == []
    assert rep["summary"]
    # 无次级别（次级别无有效线段）时 build_recursive_level 返回 None
    tiny = ChanEngine(symbol="TINY", freq=Freq.M5).run(_make_bars(Freq.M5, 8, 0, 5))
    assert build_recursive_level(e30, tiny) is None
    assert build_recursive_level(e30, None) is None
    assert build_recursive_level(None, synth["e5"]) is None


def test_analyzer_integrates_recursive_base_and_levels(synth):
    b5, b30, bD = synth["b5"], synth["b30"], synth["bD"]
    rep = StockAnalyzer().analyze(
        b30,
        symbol="TEST",
        freq=Freq.M30,
        multi_level=True,
        levels=["5m", "30m", "1d"],
        full_level_bars={Freq.M5: b5, Freq.M30: b30, Freq.D: bD},
    )
    rec = rep.recursive
    assert rec["available"] is True
    assert rec["mode"] == "recursive"
    assert rec["base"]["parent_freq"] == "30m"
    assert rec["base"]["recursive"] is True
    # 基础级别报告的结构统计 == 递归构造引擎的统计
    assert rec["base"]["bi_count"] == rep.element_counts["bi"]
    assert rec["base"]["seg_count"] == rep.element_counts["seg"]
    assert rec["base"]["valid_zs_count"] == rep.element_counts["valid_zs"]
    parents = {x["parent_code"] for x in rec["ladder"]}
    assert {"30m", "D"} <= parents
    # 多级别条目也来自递归链（严格因果，不改变 levels 顺序）
    assert rep.multi_level is not None
    assert rep.multi_level.levels == ["5m", "30m", "1d"]
    md = format_report_markdown(rep)
    assert "递归构造链" in md and "递归覆盖" in md and "回退" in md
    txt = format_report_text(rep)
    assert "递归构造链" in txt
    json.dumps(rep.to_dict(), ensure_ascii=False, default=str)


def test_analyzer_legacy_parent_child_bars_still_recursive(synth):
    """旧接口 parent_child_bars（仅次级别K线）也能触发基础级别递归，保持向后兼容。"""
    b5, b30 = synth["b5"], synth["b30"]
    rep = StockAnalyzer().analyze(
        b30,
        symbol="TEST",
        freq=Freq.M30,
        multi_level=True,
        levels=["5m", "30m"],
        parent_child_bars={Freq.M5: b5},
    )
    rec = rep.recursive
    assert rec["available"] is True
    assert rec["base"]["recursive"] is True
    assert rec["base"]["child_freq"] == "5m"
    assert rep.parent_child is not None
    assert rep.element_counts["bi"] == rec["base"]["bi_count"]


def test_analyzer_without_child_data_falls_back_independent():
    """无次级别数据时保持旧的独立构造行为，recursive 明确标记不可用。"""
    b30 = _make_bars(Freq.M30, 400, start_min=0, step_min=30)
    rep = StockAnalyzer().analyze(b30, symbol="TEST", freq=Freq.M30, multi_level=False)
    rec = rep.recursive
    assert rec["available"] is False
    assert rec["mode"] == "independent"
    assert json.dumps(rep.to_dict(), ensure_ascii=False, default=str)
