"""第33/36课 结合律动态重组（associativity）测试。

覆盖：
1. 人工构造：5 段触发边界平移（第36课）并段、9 段延伸触发拆分升级更高级别中枢（第33课）、
   三子中枢无公共重叠时拆分被统一校验拒绝、a/c 吸收候选、跳空暴露/中枢内权重、平局保默认。
2. 真实样例：sh600519 日线 600 根（边界平移）与 1500 根（9 段拆分升级）；
   sh600519 1m 夹具（不依赖通达信）端到端接入 multi_interpretation / TypeReport / to_dict。
3. 统一校验：候选覆盖无遗漏无重叠、中枢定义（前三段重合/延伸线重叠/极值）、方向一致、
   相邻中枢 V5/V6、得分 = 各维度之和；旧 multi_interpretation 字段与旧文字项仍在。
4. 只读 ctx、确定性、无候选/异常输入不抛异常、max_candidates / include_rejected 选项。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from chan_fusion import (
    ChanEngine,
    Freq,
    StockAnalyzer,
    dataframe_to_bars,
    load_csv,
    load_tdx_day,
)
from chan_fusion.analyzers.associativity import (
    DEFAULT_MAX_CANDIDATES,
    WEIGHTS,
    reorganize_by_associativity,
)
from chan_fusion.analyzers.chan_rules import multi_interpretation
from chan_fusion.analyzers.context import AnalysisContext
from chan_fusion.loaders import DEFAULT_TDX_DIR

TDX_DIR = Path(os.environ.get("CHAN_FUSION_TDX_DIR", str(DEFAULT_TDX_DIR)))
HAS_TDX = (TDX_DIR / "Vipdoc" / "sh" / "lday" / "sh600519.day").exists()
FIXTURE_1M = Path(__file__).parent / "data" / "sh600519_1m.csv"
requires_tdx = pytest.mark.skipif(not HAS_TDX, reason="需要本地通达信日线数据（真实行情）用于验证")

REQUIRED_TOP_KEYS = {"available", "old", "new", "changed", "candidates", "summary"}
SCORE_DIMS = ("standard_units", "boundary_extremes", "direction_consistency", "extension", "coverage", "gaps")
EPS = 1e-6


# ---------------------------------------------------------------------------
# 人工构造辅助
# ---------------------------------------------------------------------------


def _mk_seg(idx: int, direction: str, low: float, high: float, begin_bar: int, end_bar: int):
    """构造仅含重组所需字段的线段（只读对象）。"""
    return SimpleNamespace(
        idx=idx,
        direction=direction,
        low=low,
        high=high,
        begin_val=low if direction == "up" else high,
        end_val=high if direction == "up" else low,
        begin_raw=SimpleNamespace(idx=begin_bar),
        end_raw=SimpleNamespace(idx=end_bar),
    )


def _mk_gap(bar_idx: int, kind: str = "up", covered: bool = False):
    return SimpleNamespace(
        bar_idx=bar_idx,
        kind=kind,
        low=1.0,
        high=2.0,
        delta_pct=1.0,
        is_covered=covered,
    )


def _fake_ctx(segs, gaps=None, zs_list=None):
    """最小只读 ctx：segs / gaps / engine.segzs_list；不含任何写接口。"""
    return SimpleNamespace(
        segs=list(segs),
        gaps=list(gaps or []),
        segsegs=[],
        engine=SimpleNamespace(segzs_list=list(zs_list or [])),
    )


def _dir(seg) -> str:
    return seg.direction


def _geo(segs, begin: int, end: int):
    """独立重算线段核心几何；非法返回 None。"""
    lines = list(segs[begin : end + 1])
    if len(lines) < 3 or len(lines) % 2 == 0:
        return None
    dirs = [_dir(s) for s in lines]
    if any(dirs[k] == dirs[k - 1] for k in range(1, len(dirs))) or dirs[0] != dirs[-1]:
        return None
    zd = max(s.low for s in lines[:3])
    zg = min(s.high for s in lines[:3])
    if not zg > zd + EPS:
        return None
    for off in range(4, len(lines), 2):
        if not (lines[off].high > zd and lines[off].low < zg):
            return None
    return {
        "zd": zd,
        "zg": zg,
        "dd": min(s.low for s in lines),
        "gg": max(s.high for s in lines),
    }


def _opp(d: str) -> str:
    return "down" if d == "up" else "up"


def _assert_candidate_valid(cand, segs):
    """独立于生产代码的统一校验：V1–V7、覆盖、评分、selected 标记。"""
    n = len(segs)
    assert cand["valid"] is True, f"{cand.get('id')} valid 标记应通过"
    assert isinstance(cand["reasons"], list) and cand["reasons"], f"{cand.get('id')} 应给出评分/规则理由"

    # V1 无遗漏无重叠铺满
    units = cand["units"]
    assert units and units[0]["begin_seg"] == 0
    expected = 0
    for u in units:
        assert u["begin_seg"] == expected, f"{cand['id']} 单元不连续：期望 {expected}，实际 {u['begin_seg']}"
        assert u["end_seg"] >= u["begin_seg"]
        assert u["seg_count"] == u["end_seg"] - u["begin_seg"] + 1
        expected = u["end_seg"] + 1
    assert expected == n, f"{cand['id']} 未覆盖到末段"

    # 覆盖摘要
    cov = cand["coverage"]
    assert cov["complete"] is True
    assert cov["begin_seg"] == 0 and cov["end_seg"] == n - 1
    assert cov["covered_seg_count"] == n and cov["seg_count"] == n

    # V2/V3/V4 中枢定义、吸收边界、方向一致
    pivot_units = [u for u in units if u["kind"] == "pivot"]
    for u in pivot_units:
        cb, ce = u["core_begin_seg"], u["core_end_seg"]
        assert u["begin_seg"] <= cb <= ce <= u["end_seg"]
        geo = _geo(segs, cb, ce)
        assert geo is not None, f"{cand['id']} 中枢{u['role']}核心 seg{cb}-{ce} 不满足中枢定义"
        p = u["pivot"]
        for k in ("zd", "zg", "dd", "gg"):
            assert p[k] == pytest.approx(geo[k], abs=0.011), f"{cand['id']} 中枢{u['role']} {k} 与重算不一致"
        assert p["zd"] < p["zg"]
        assert p["dd"] <= p["zd"] + EPS and p["zg"] <= p["gg"] + EPS
        assert p["core_seg_count"] == ce - cb + 1
        assert p["is_extended"] == (p["core_seg_count"] > 3)

        ab = list(u.get("absorbed_before", []))
        aa = list(u.get("absorbed_after", []))
        assert ab == list(range(cb - len(ab), cb)), f"{cand['id']} 吸收进入段不紧邻核心"
        assert aa == list(range(ce + 1, ce + 1 + len(aa))), f"{cand['id']} 吸收离开段不紧邻核心"
        assert u["begin_seg"] == cb - len(ab) and u["end_seg"] == ce + len(aa)
        for k in ab + aa:
            assert geo["dd"] - 1e-8 <= segs[k].low and segs[k].high <= geo["gg"] + 1e-8, (
                f"{cand['id']} 吸收段 seg{k} 超出波动区间 [DD, GG]"
            )

        # V4：中枢趋势方向 = 核心首段反向；进入/离开相邻段方向须与趋势同向
        td = p["trend_dir"]
        assert td == _opp(_dir(segs[cb])), f"{cand['id']} 中枢{u['role']}趋势方向应为核心首段反向"
        if cb > 0:
            assert _dir(segs[cb - 1]) == td, f"{cand['id']} 中枢{u['role']}进入段方向与趋势不一致"
        if ce + 1 < n:
            assert _dir(segs[ce + 1]) == td, f"{cand['id']} 中枢{u['role']}离开段方向与趋势不一致"

    # V5/V6 相邻中枢（拆分时对子中枢逐个校验，与 V7 并行）
    pivots = cand["pivots"]
    for j in range(len(pivots) - 1):
        A, B = pivots[j], pivots[j + 1]
        ta, tb = A["trend_dir"], B["trend_dir"]
        if ta != tb:
            continue
        if ta == "up":
            assert not (B["gg"] < A["dd"] - EPS), f"{cand['id']} V5 同向延续非法：{B['label']}整体低于{A['label']}"
            clean = B["dd"] > A["gg"] + EPS
        else:
            assert not (B["dd"] > A["gg"] + EPS), f"{cand['id']} V5 同向延续非法：{B['label']}整体高于{A['label']}"
            clean = B["gg"] < A["dd"] - EPS
        if clean:
            # V6：同向干净延续时，若两中枢间存在连接段，其净方向须与趋势一致
            a_idx = next((u["idx"] for u in units if u["kind"] == "pivot" and u["pivot"] is A), None)
            b_idx = next((u["idx"] for u in units if u["kind"] == "pivot" and u["pivot"] is B), None)
            if a_idx is not None and b_idx is not None:
                legs = [u for u in units if u["kind"] == "leg" and a_idx < u["idx"] < b_idx]
                for leg in legs:
                    assert leg["direction"] == ta, f"{cand['id']} V6 连接段净方向与同向趋势不一致"

    # 拆分候选：V7 三子中枢公共重叠 + 更高级别中枢
    higher = cand.get("higher_level_pivot")
    if higher is not None:
        subs = [p for p in pivots if p.get("in_higher_level_pivot")]
        assert len(subs) == 3, f"{cand['id']} 更高级别中枢应由3个子中枢构成"
        hzd = max(p["zd"] for p in subs)
        hzg = min(p["zg"] for p in subs)
        assert hzg > hzd + EPS, f"{cand['id']} 子中枢无公共重叠却标记为更高级别中枢"
        assert higher["zd"] == pytest.approx(hzd, abs=0.011)
        assert higher["zg"] == pytest.approx(hzg, abs=0.011)
        assert higher["dd"] == pytest.approx(min(p["dd"] for p in subs), abs=0.011)
        assert higher["gg"] == pytest.approx(max(p["gg"] for p in subs), abs=0.011)
        assert higher["is_level_upgraded"] is True
        assert higher["begin_seg"] == subs[0]["core_begin_seg"]
        assert higher["end_seg"] == subs[-1]["core_end_seg"]
        assert higher["line_count"] == higher["end_seg"] - higher["begin_seg"] + 1 >= 9

    # 评分：各维度之和 = 总分；各维度不超过权重
    detail = cand["score_detail"]
    assert set(detail.keys()) == set(SCORE_DIMS)
    for k in SCORE_DIMS:
        assert 0.0 - 1e-9 <= detail[k] <= WEIGHTS[k] + 1e-9, f"{cand['id']} {k} 超出权重范围"
    assert cand["score"] == pytest.approx(sum(detail.values()), abs=0.02)
    assert 0.0 <= cand["score"] <= 100.0 + 1e-9


def _assert_assoc_result(r, segs, max_candidates=DEFAULT_MAX_CANDIDATES):
    """公共返回契约 + 全部候选合法性 + old/new/selected 一致性。"""
    assert REQUIRED_TOP_KEYS.issubset(r.keys())
    assert isinstance(r["available"], bool)
    assert isinstance(r["changed"], bool)
    assert isinstance(r["summary"], str) and r["summary"]
    assert isinstance(r["candidates"], list)
    assert r["weights"] == WEIGHTS
    assert sum(WEIGHTS.values()) == pytest.approx(100.0)
    json.dumps(r, ensure_ascii=False)  # 纯 JSON

    if not r["available"]:
        assert r["old"] is None and r["new"] is None
        assert r["changed"] is False and r["candidates"] == []
        assert r["selected_id"] is None
        return

    assert 1 <= len(r["candidates"]) <= max_candidates
    assert r["candidates_total"] >= len(r["candidates"])
    assert r["candidates"][0]["id"] == "default"
    assert r["candidates"][0]["is_default"] is True

    for c in r["candidates"]:
        _assert_candidate_valid(c, segs)

    selected = [c for c in r["candidates"] if c["selected"]]
    assert len(selected) == 1
    assert r["selected_id"] == selected[0]["id"]
    assert r["new"]["id"] == r["selected_id"] and r["new"]["selected"] is True
    assert r["old"]["id"] == "default" and r["old"]["selected"] is False
    assert r["old_score"] == pytest.approx(r["old"]["score"], abs=0.011)
    assert r["new_score"] == pytest.approx(r["new"]["score"], abs=0.011)
    assert r["delta_score"] == pytest.approx(r["new_score"] - r["old_score"], abs=0.02)

    # 平局保默认 ⇒ 未改变时选中默认；改变时必为某个非默认候选
    if r["changed"]:
        assert r["selected_id"] != "default"
        assert r["new_score"] > r["old_score"] + 1e-9
    else:
        assert r["selected_id"] == "default"
        assert r["new_score"] == pytest.approx(r["old_score"], abs=0.011)


def _fingerprint(ctx):
    """ctx / engine 关键状态指纹，用于证明重组只读。"""
    return (
        [(s.idx, str(s.direction), round(s.low, 6), round(s.high, 6), s.begin_raw.idx, s.end_raw.idx) for s in ctx.segs],
        [(z.idx, round(z.zd, 6), round(z.zg, 6), round(z.dd, 6), round(z.gg, 6), z.line_count) for z in ctx.engine.segzs_list],
        [(z.idx, z.zd, z.zg, z.begin_line.idx, z.end_line.idx) for z in ctx.valid_zs],
        [
            (g.bar_idx, str(g.kind), round(g.low, 6), round(g.high, 6), bool(g.is_covered))
            for g in ctx.gaps
        ],
        len(ctx.engine.bs_points),
        len(ctx.engine.seg_bs_points),
        ctx.current_seg.idx if ctx.current_seg is not None else None,
        len(ctx.segsegs),
    )


# ---------------------------------------------------------------------------
# 人工构造：5 段边界平移（第36课）
# ---------------------------------------------------------------------------


def _five_seg_case(gaps=None):
    segs = [
        _mk_seg(0, "up", 10.0, 20.0, 0, 5),
        _mk_seg(1, "down", 8.0, 18.0, 5, 10),
        _mk_seg(2, "up", 11.0, 19.0, 10, 15),
        _mk_seg(3, "down", 9.0, 17.0, 15, 20),
        _mk_seg(4, "up", 12.0, 21.0, 20, 25),
    ]
    return segs, _fake_ctx(segs, gaps=gaps)


def test_manual_boundary_shift_triggers_and_validation():
    """5 段：默认无中枢/5段延伸 vs 起点后移1段成 3段标准中枢 → 边界平移胜出。"""
    segs, ctx = _five_seg_case()
    r = reorganize_by_associativity(ctx)
    _assert_assoc_result(r, segs)

    assert r["available"] is True
    assert r["changed"] is True
    assert r["selected_id"] == "shift_start_0_1"
    assert r["old_score"] == pytest.approx(44.0, abs=0.011)
    assert r["new_score"] == pytest.approx(84.0, abs=0.011)

    # 默认：整段走势作为单一单元（无本级别中枢）
    old = r["old"]
    assert [(u["kind"], u["begin_seg"], u["end_seg"]) for u in old["units"]] == [("leg", 0, 4)]
    assert old["pivots"] == []

    # 新：进入段 a=seg0，中枢 A=seg1..3（第36课起点后移），离开段 c=seg4
    new = r["new"]
    assert [(u["kind"], u["begin_seg"], u["end_seg"], u.get("role")) for u in new["units"]] == [
        ("leg", 0, 0, "a"),
        ("pivot", 1, 3, "A"),
        ("leg", 4, 4, "c"),
    ]
    p = new["pivots"][0]
    assert p["core_begin_seg"] == 1 and p["core_end_seg"] == 3
    assert (p["zd"], p["zg"], p["dd"], p["gg"]) == pytest.approx((11.0, 17.0, 8.0, 19.0), abs=0.011)
    assert p["trend_dir"] == "up" and p["is_extended"] is False
    assert new["change"]["type"] == "shift_start"
    assert new["change"]["from_core_begin"] == 0 and new["change"]["to_core_begin"] == 1
    assert "第36课" in "".join(new["reasons"])

    # 候选族包含平移/回扫，全部通过统一校验且覆盖 5 段
    ids = {c["id"] for c in r["candidates"]}
    assert {"default", "shift_start_0_1", "shift_start_0_2", "shift_end_0", "scan"} <= ids
    assert all(c["seg_count"] == 5 and c["coverage"]["covered_seg_count"] == 5 for c in r["candidates"])

    # 确定性
    r2 = reorganize_by_associativity(ctx)
    assert json.dumps(r, ensure_ascii=False) == json.dumps(r2, ensure_ascii=False)


def test_manual_gap_exposure_vs_inside_pivot_weight():
    """跳空评分：暴露在 leg/单元边界按 1.0，落入中枢单元按 0.25。"""
    # seg 边界 bar：0|5|10|15|20|25；bar5 属于 seg0（setdefault），bar11/12 属于 seg2=
    # 平移后的中枢 A（seg1..3），bar22 属于 seg4（离开段 leg）。
    gaps = [_mk_gap(5), _mk_gap(11), _mk_gap(12), _mk_gap(22)]
    segs, ctx = _five_seg_case(gaps)
    r = reorganize_by_associativity(ctx)
    _assert_assoc_result(r, segs)

    by_id = {c["id"]: c for c in r["candidates"]}
    default, shift = by_id["default"], by_id["shift_start_0_1"]

    # 默认把整段当 leg：所有未回补缺口都暴露
    assert default["gaps"]["uncovered"] == 4
    assert default["gaps"]["exposed"] == 4 and default["gaps"]["absorbed"] == 0
    assert default["score_detail"]["gaps"] == pytest.approx(0.0, abs=0.011)

    # 平移后：bar11 为中枢边界、bar12 为中枢内部 → 2 个吸收；bar5/bar22 暴露
    assert shift["gaps"]["exposed"] == 2 and shift["gaps"]["absorbed"] == 2
    assert shift["score_detail"]["gaps"] == pytest.approx(10.0 * (1.0 - (2 + 0.25 * 2) / 3.0), abs=0.011)
    pos = {it["bar_idx"]: it for it in shift["gaps"]["items"]}
    assert pos[11]["position"] == "pivot_boundary" and pos[11]["absorbed"] is True
    assert pos[12]["position"] == "inside_pivot" and pos[12]["absorbed"] is True
    assert pos[5]["absorbed"] is False and pos[22]["absorbed"] is False

    # 吸收降低暴露权重，平移仍为最优
    assert r["selected_id"] == "shift_start_0_1"
    assert r["old_score"] == pytest.approx(34.0, abs=0.011)
    assert r["new_score"] == pytest.approx(75.67, abs=0.011)
    assert r["basis"]["uncovered_gap_count"] == 4


# ---------------------------------------------------------------------------
# 人工构造：9 段延伸拆分升级（第33课）
# ---------------------------------------------------------------------------


def _nine_seg_upgrade_case():
    segs = [
        _mk_seg(0, "up", 10.0, 20.0, 0, 5),
        _mk_seg(1, "down", 8.0, 18.0, 5, 10),
        _mk_seg(2, "up", 11.0, 19.0, 10, 15),
        _mk_seg(3, "down", 9.0, 17.0, 15, 20),
        _mk_seg(4, "up", 12.0, 21.0, 20, 25),
        _mk_seg(5, "down", 9.0, 16.0, 25, 30),
        _mk_seg(6, "up", 12.0, 19.0, 30, 35),
        _mk_seg(7, "down", 9.0, 17.0, 35, 40),
        _mk_seg(8, "up", 12.0, 20.0, 40, 45),
    ]
    # 引擎已给出 9 段延伸中枢（is_level_upgraded=True），三条延伸线均与 [11,18] 重叠
    zs = SimpleNamespace(
        lines=segs,
        zd=11.0,
        zg=18.0,
        dd=8.0,
        gg=21.0,
        is_level_upgraded=True,
    )
    return segs, _fake_ctx(segs, zs_list=[zs])


def test_manual_nine_seg_upgrade_split():
    """9 段中枢：拆为 3+3+3 子中枢，公共重叠 [12,16] 升级更高级别中枢（第33课）。"""
    segs, ctx = _nine_seg_upgrade_case()
    r = reorganize_by_associativity(ctx)
    _assert_assoc_result(r, segs)

    assert r["available"] is True and r["changed"] is True
    assert r["selected_id"] == "split_0"
    assert r["old_score"] == pytest.approx(49.0, abs=0.011)
    assert r["new_score"] == pytest.approx(84.0, abs=0.011)

    old, new = r["old"], r["new"]
    assert [(u["kind"], u["begin_seg"], u["end_seg"]) for u in old["units"]] == [("pivot", 0, 8)]
    assert old["higher_level_pivot"] is None
    assert old["pivots"][0]["is_level_upgraded"] is True
    assert old["pivots"][0]["core_seg_count"] == 9 and old["pivots"][0]["extension_count"] == 6
    assert old["standard_count"] == 0

    # 新：三个 3 段子中枢 A/B/C 连续铺满，公共重叠 [12,16] 即更高级别中枢
    assert [(u["kind"], u["begin_seg"], u["end_seg"], u["role"]) for u in new["units"]] == [
        ("pivot", 0, 2, "A"),
        ("pivot", 3, 5, "B"),
        ("pivot", 6, 8, "C"),
    ]
    assert [(p["zd"], p["zg"]) for p in new["pivots"]] == pytest.approx(
        [(11.0, 18.0), (12.0, 16.0), (12.0, 17.0)], abs=0.011
    )
    higher = new["higher_level_pivot"]
    assert higher["is_level_upgraded"] is True and higher["source"] == "split"
    assert (higher["zd"], higher["zg"]) == pytest.approx((12.0, 16.0), abs=0.011)
    assert (higher["dd"], higher["gg"]) == pytest.approx((8.0, 21.0), abs=0.011)
    assert (higher["begin_seg"], higher["end_seg"]) == (0, 8)
    assert higher["line_count"] == 9 and higher["sub_pivot_count"] == 3
    assert higher["sub_pivot_labels"] == ["A", "B", "C"]
    assert new["change"]["type"] == "split" and new["change"]["pivot_label"] == "A"
    assert new["standard_count"] == 3 and new["unit_count"] == 3
    assert new["score_detail"]["standard_units"] == pytest.approx(WEIGHTS["standard_units"], abs=0.011)
    assert new["score_detail"]["extension"] == pytest.approx(WEIGHTS["extension"], abs=0.011)
    assert "第33课" in "".join(new["reasons"])


def test_manual_split_rejected_without_common_overlap():
    """三子中枢无公共重叠：拆分候选被统一校验拒绝，不产生非法中枢。"""
    segs = [
        _mk_seg(0, "up", 10.0, 20.0, 0, 5),
        _mk_seg(1, "down", 8.0, 18.0, 5, 10),
        _mk_seg(2, "up", 11.0, 19.0, 10, 15),
        _mk_seg(3, "down", 9.0, 17.0, 15, 20),
        _mk_seg(4, "up", 12.0, 21.0, 20, 25),
        _mk_seg(5, "down", 9.0, 16.0, 25, 30),
        _mk_seg(6, "up", 17.5, 20.0, 30, 35),
        _mk_seg(7, "down", 17.0, 19.0, 35, 40),
        _mk_seg(8, "up", 17.5, 20.0, 40, 45),
    ]
    zs = SimpleNamespace(lines=segs, zd=11.0, zg=18.0, dd=8.0, gg=21.0, is_level_upgraded=True)
    ctx = _fake_ctx(segs, zs_list=[zs])
    r = reorganize_by_associativity(ctx, include_rejected=True)
    _assert_assoc_result(r, segs)

    # split_0 被拒：子中枢 [11,18]、[12,16]、[17.5,19] 无公共重叠
    assert "split_0" not in {c["id"] for c in r["candidates"]}
    rej = {x["id"]: x for x in r["rejected"]}
    assert "split_0" in rej
    assert any("三子中枢无公共重叠" in reason for reason in rej["split_0"]["reasons"])
    assert rej["split_0"]["family"] == "split"
    assert r["rejected_total"] >= 1
    # 仍能给出合法最优（默认或平移），不会因拆分失败而整体不可用
    assert r["available"] is True and r["new"]["higher_level_pivot"] is None
    for c in r["candidates"]:
        assert c["higher_level_pivot"] is None


def test_manual_absorb_candidate_and_tie_keeps_default():
    """a/c 吸收候选：进入段 seg0 整段落在 [DD,GG] 内时并入中枢 A；同分平局保默认。"""
    segs = [
        _mk_seg(0, "up", 12.0, 17.0, 0, 5),  # 进入段 a，完全落在 A 的 [DD 9, GG 19] 内
        _mk_seg(1, "down", 10.0, 18.0, 5, 10),
        _mk_seg(2, "up", 11.0, 19.0, 10, 15),
        _mk_seg(3, "down", 9.0, 17.0, 15, 20),
        _mk_seg(4, "up", 13.0, 21.0, 20, 25),
        _mk_seg(5, "down", 12.0, 18.0, 25, 30),
        _mk_seg(6, "up", 14.0, 22.0, 30, 35),
    ]
    zs = SimpleNamespace(lines=segs[1:4], zd=11.0, zg=17.0, dd=9.0, gg=19.0, is_level_upgraded=False)
    ctx = _fake_ctx(segs, zs_list=[zs])
    r = reorganize_by_associativity(ctx)
    _assert_assoc_result(r, segs)

    by_id = {c["id"]: c for c in r["candidates"]}
    assert "absorb_before_0" in by_id
    ab = by_id["absorb_before_0"]
    assert [(u["kind"], u["begin_seg"], u["end_seg"]) for u in ab["units"]] == [
        ("pivot", 0, 3),
        ("leg", 4, 6),
    ]
    assert ab["units"][0]["absorbed_before"] == [0]
    assert ab["units"][0]["pivot"]["core_begin_seg"] == 1
    assert ab["units"][0]["pivot"]["core_end_seg"] == 3
    assert ab["change"]["type"] == "absorb"
    assert ab["change"]["absorbed"] == [{"pivot_index": 0, "pivot_label": "A", "before": [0], "after": []}]
    assert ab["change"]["absorbed_seg_count"] == 1

    # 默认与 shift_start_0_2 同分；平局保默认
    assert by_id["default"]["score"] == pytest.approx(by_id["shift_start_0_2"]["score"], abs=0.011)
    assert r["changed"] is False
    assert r["selected_id"] == "default"
    assert by_id["shift_start_0_2"]["selected"] is False


# ---------------------------------------------------------------------------
# 选项、异常输入、只读
# ---------------------------------------------------------------------------


def test_invalid_and_empty_inputs_never_raise():
    """无候选/异常输入：返回 available=False 且结构完整、JSON 可序列化、不抛异常。"""
    for ctx in (None, object(), _fake_ctx([]), _fake_ctx([_mk_seg(0, "up", 1, 2, 0, 1), _mk_seg(1, "down", 1, 2, 1, 2)])):
        r = reorganize_by_associativity(ctx)
        assert REQUIRED_TOP_KEYS.issubset(r.keys())
        assert r["available"] is False
        assert r["old"] is None and r["new"] is None and r["changed"] is False
        assert r["candidates"] == [] and r["selected_id"] is None
        assert r["summary"] and "不可用" in r["summary"]
        json.dumps(r, ensure_ascii=False)


def test_max_candidates_and_include_rejected_options():
    segs, ctx = _five_seg_case()
    r = reorganize_by_associativity(ctx, max_candidates=2, include_rejected=True)
    _assert_assoc_result(r, segs, max_candidates=2)
    assert len(r["candidates"]) == 2
    # 默认与最优候选保证在内
    assert {c["id"] for c in r["candidates"]} == {"default", "shift_start_0_1"}
    assert "rejected" in r and isinstance(r["rejected"], list)
    assert r["rejected_total"] == len(r["rejected"])
    # 非法上限回落到合法区间（至少 2）
    r1 = reorganize_by_associativity(ctx, max_candidates=1)
    assert 1 <= len(r1["candidates"]) <= 2
    r_big = reorganize_by_associativity(ctx, max_candidates=999)
    assert len(r_big["candidates"]) <= 50


def test_readonly_ctx_and_deterministic_real():
    """真实 1m 夹具：重组只读 ctx、两次调用完全一致、旧多义性字段与旧文字项仍在。"""
    if not FIXTURE_1M.exists():
        pytest.skip("缺少 1m 夹具 tests/data/sh600519_1m.csv")
    df = load_csv(FIXTURE_1M, freq="1m", symbol="sh600519")
    bars = dataframe_to_bars(df, freq=Freq.M1, symbol="sh600519")
    eng = ChanEngine(symbol="sh600519", freq=Freq.M1).run(bars)
    ctx = AnalysisContext(eng, symbol="sh600519", freq=Freq.M1)

    before = _fingerprint(ctx)
    r1 = reorganize_by_associativity(ctx)
    m1 = multi_interpretation(ctx)
    r2 = reorganize_by_associativity(ctx)
    m2 = multi_interpretation(ctx)
    after = _fingerprint(ctx)

    assert before == after, "重组不得修改 ctx / engine 状态"
    assert json.dumps(r1, ensure_ascii=False) == json.dumps(r2, ensure_ascii=False)
    assert json.dumps(m1, ensure_ascii=False) == json.dumps(m2, ensure_ascii=False)
    _assert_assoc_result(r1, ctx.segs)

    # 真实 1m 样例：默认分解已最优（69.00 分），候选族 7 个
    assert r1["available"] is True and r1["changed"] is False
    assert r1["selected_id"] == "default"
    assert r1["old_score"] == pytest.approx(69.0, abs=0.011)
    assert r1["new_score"] == pytest.approx(69.0, abs=0.011)
    assert len(r1["candidates"]) >= 5

    # multi_interpretation 旧契约：available / items / summary + 旧文字项仍在
    assert {"available", "items", "summary", "associativity"} <= set(m1.keys())
    kinds = [it["kind"] for it in m1["items"]]
    assert "中枢延伸多义性（第33课）" in kinds  # 旧文字项
    assert "级别释义（第36课）" in kinds  # 旧文字项
    assert "结合律动态重组（第33/36课）" in kinds  # 新增文字项
    assert m1["available"] is True
    assert m1["summary"] == "；".join(it["detail"] for it in m1["items"])
    assert m1["associativity"] == r1
    # 旧字段默认值兼容
    assert isinstance(m1["items"], list) and isinstance(m1["summary"], str)


# ---------------------------------------------------------------------------
# 端到端：报告字段与旧 multi_interpretation 兼容
# ---------------------------------------------------------------------------


def test_report_integration_fields_and_to_dict():
    """StockAnalyzer 报告：TypeReport.associativity 与 multi_interpretation 同步、to_dict JSON。"""
    if not FIXTURE_1M.exists():
        pytest.skip("缺少 1m 夹具 tests/data/sh600519_1m.csv")
    df = load_csv(FIXTURE_1M, freq="1m", symbol="sh600519")
    rep = StockAnalyzer().analyze_df(df, symbol="sh600519", freq="1m")
    st = rep.structure_type

    # TypeReport 新可选字段 + multi_interpretation 内新键同构
    assert isinstance(st.associativity, dict) and st.associativity
    assert st.multi_interpretation.get("associativity") == st.associativity
    assert {"available", "old", "new", "changed", "candidates", "summary"} <= set(st.associativity.keys())
    assert st.associativity["available"] is True

    # 旧字段保持
    multi = st.multi_interpretation
    assert {"available", "items", "summary"} <= set(multi.keys())
    assert "items" in multi
    kinds = [it["kind"] for it in multi["items"]]
    assert "结合律动态重组（第33/36课）" in kinds
    assert "中枢延伸多义性（第33课）" in kinds

    # to_dict 输出新字段且可 JSON 序列化
    d = rep.to_dict()
    assert "associativity" in d["structure_type"]
    assert d["structure_type"]["associativity"]["selected_id"] == st.associativity["selected_id"]
    assert "associativity" in d["structure_type"]["multi_interpretation"]
    assert "recursive" in d  # lead 的递归字段保持
    json.dumps(d, ensure_ascii=False)

    # 报告仍可渲染为文本/旧接口不被破坏
    txt = rep.to_text()
    assert isinstance(txt, str) and txt


# ---------------------------------------------------------------------------
# 真实日线样例：边界平移 + 9 段升级（依赖本地通达信日线）
# ---------------------------------------------------------------------------


@requires_tdx
def test_real_day_boundary_shift_600519():
    """sh600519 日线 600 根：默认中枢 A=seg2..4（向下），平移起点至 seg3 后转向上并胜出。"""
    df = load_tdx_day("sh600519", tdx_dir=TDX_DIR, last_n=600)
    bars = dataframe_to_bars(df, freq=Freq.D, symbol="sh600519")
    eng = ChanEngine(symbol="sh600519", freq=Freq.D).run(bars)
    ctx = AnalysisContext(eng, symbol="sh600519", freq=Freq.D)
    before = _fingerprint(ctx)
    r = reorganize_by_associativity(ctx)
    assert _fingerprint(ctx) == before
    _assert_assoc_result(r, ctx.segs)

    assert r["available"] is True and r["changed"] is True
    assert r["selected_id"] == "shift_start_0_1"
    assert r["old_score"] == pytest.approx(66.5, abs=0.011)
    assert r["new_score"] == pytest.approx(74.84, abs=0.011)
    assert r["old"]["pivots"][0]["core_begin_seg"] == 2
    assert r["old"]["pivots"][0]["trend_dir"] == "down"
    new_p = r["new"]["pivots"][0]
    assert new_p["core_begin_seg"] == 3 and new_p["core_end_seg"] == 5
    assert new_p["trend_dir"] == "up"
    assert (new_p["zd"], new_p["zg"]) == pytest.approx((1400.0, 1538.02), abs=0.011)
    assert new_p["dd"] == pytest.approx(1151.01, abs=0.011)
    assert [(u["kind"], u["begin_seg"], u["end_seg"]) for u in r["new"]["units"]] == [
        ("leg", 0, 2),
        ("pivot", 3, 5),
        ("leg", 6, 6),
    ]
    assert r["new"]["gaps"]["uncovered"] == 1
    assert r["new"]["gaps"]["exposed"] == 0 and r["new"]["gaps"]["absorbed"] == 1
    assert r["basis"]["engine_segzs"] == 1 and r["basis"]["gap_count"] == 33
    assert "边界平移" in r["summary"] and "第36课" in r["summary"]

    # multi_interpretation 中引用重组结论且旧文字项保留
    m = multi_interpretation(ctx)
    kinds = [it["kind"] for it in m["items"]]
    assert "结合律重排（第33/36课）" in kinds  # 旧文字项
    assert "级别释义（第36课）" in kinds  # 旧文字项
    assert "结合律动态重组（第33/36课）" in kinds
    dyn = next(it for it in m["items"] if it["kind"] == "结合律动态重组（第33/36课）")
    assert "边界平移" in dyn["detail"] and "第33课" in dyn["detail"]
    assert m["associativity"] == r


@requires_tdx
def test_real_day_nine_seg_upgrade_600519():
    """sh600519 日线 1500 根：默认 9 段中枢 A=seg2..10（已升级），拆分为 A/B/C 升级更高级别中枢。"""
    df = load_tdx_day("sh600519", tdx_dir=TDX_DIR, last_n=1500)
    bars = dataframe_to_bars(df, freq=Freq.D, symbol="sh600519")
    eng = ChanEngine(symbol="sh600519", freq=Freq.D).run(bars)
    ctx = AnalysisContext(eng, symbol="sh600519", freq=Freq.D)
    r = reorganize_by_associativity(ctx)
    _assert_assoc_result(r, ctx.segs)

    assert r["available"] is True and r["changed"] is True
    assert r["selected_id"] == "split_0"
    assert r["old_score"] == pytest.approx(45.67, abs=0.011)
    assert r["new_score"] == pytest.approx(72.0, abs=0.011)

    old = r["old"]
    assert [(u["kind"], u["begin_seg"], u["end_seg"]) for u in old["units"]] == [
        ("leg", 0, 1),
        ("pivot", 2, 10),
        ("leg", 11, 14),
    ]
    assert old["pivots"][0]["is_level_upgraded"] is True
    assert old["pivots"][0]["core_seg_count"] == 9

    new = r["new"]
    assert [(u["kind"], u["begin_seg"], u["end_seg"], u["role"]) for u in new["units"]] == [
        ("leg", 0, 1, "a"),
        ("pivot", 2, 4, "A"),
        ("pivot", 5, 7, "B"),
        ("pivot", 8, 10, "C"),
        ("leg", 11, 14, "c"),
    ]
    subs = new["pivots"]
    assert len(subs) == 3
    assert all(p["in_higher_level_pivot"] for p in subs)
    assert [(p["core_begin_seg"], p["core_end_seg"]) for p in subs] == [(2, 4), (5, 7), (8, 10)]
    higher = new["higher_level_pivot"]
    assert higher["is_level_upgraded"] is True
    assert (higher["zd"], higher["zg"]) == pytest.approx((1593.0, 1657.99), abs=0.011)
    assert (higher["dd"], higher["gg"]) == pytest.approx((1245.83, 2180.0), abs=0.011)
    assert (higher["begin_seg"], higher["end_seg"]) == (2, 10)
    assert higher["line_count"] == 9 and higher["sub_pivot_count"] == 3
    assert new["gaps"]["uncovered"] == 1 and new["gaps"]["exposed"] == 1
    assert "9段延伸拆分" in r["summary"] and "更高级别中枢" in r["summary"]
    # 旧 multi_interpretation 文字项 + 新重组项并存
    m = multi_interpretation(ctx)
    kinds = [it["kind"] for it in m["items"]]
    assert "结合律重排（第33/36课）" in kinds
    assert "级别释义（第36课）" in kinds
    assert "结合律动态重组（第33/36课）" in kinds
    assert m["associativity"] == r
