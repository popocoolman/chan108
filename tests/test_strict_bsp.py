"""第101课严格二类/类二类买卖点测试。

严格口径（默认）：
- 二类买卖点必须跟随「目标」一类买卖点（T1 / T1P），且该一类点必须是结构有效的一类点；
- 二类回抽若跌破一类买点低点（卖点对称：突破一类卖点高点），必须构成盘整背驰（最弱情况）；
- 类二买卖点必须跟随结构有效的二类买卖点。
显式关闭 bsp2_follow_1 / bsp2s_follow_2（可同时关闭）回到 chan.py 旧宽松口径。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from chan_fusion.analyzers.signals import _bsp_item
from chan_fusion.config import BSPointConfig, ChanConfig
from chan_fusion.core.engine import build_bs_points
from chan_fusion.core.enums import BspType, Direction
from chan_fusion.core.models import BSPoint


# ---------------------------------------------------------------------------
# 最小 fake 数据结构：只实现 build_bs_points 读取的接口，不依赖真实引擎
# ---------------------------------------------------------------------------


def _dt(i: int) -> datetime:
    return datetime(2026, 1, 1) + timedelta(days=i)


class FakeLine:
    def __init__(
        self,
        idx: int,
        direction: str,
        begin: float,
        end: float,
        seg_idx,
        in_power: float = 5.0,
        out_power=None,
    ) -> None:
        self.idx = idx
        self.direction = Direction.DOWN if direction == "down" else Direction.UP
        self.begin_val = float(begin)
        self.end_val = float(end)
        self.seg_idx = seg_idx
        self.is_sure = True
        self.bsp = None
        self._in_power = float(in_power)
        self._out_power = float(in_power if out_power is None else out_power)
        self.end_raw = SimpleNamespace(
            idx=idx,
            dt=_dt(idx),
            open=self.begin_val,
            close=self.end_val,
            high=max(self.begin_val, self.end_val),
            low=min(self.begin_val, self.end_val),
            volume=0.0,
            amount=0.0,
        )

    @property
    def is_down(self) -> bool:
        return self.direction == Direction.DOWN

    @property
    def is_up(self) -> bool:
        return self.direction == Direction.UP

    @property
    def low(self) -> float:
        return self.end_val if self.is_down else self.begin_val

    @property
    def high(self) -> float:
        return self.begin_val if self.is_down else self.end_val

    @property
    def amp_pct(self) -> float:
        return (self.high - self.low) / max(self.low, 1e-9) * 100.0

    def power_metric(self, algo, is_reverse: bool = False) -> float:
        return self._out_power if is_reverse else self._in_power


class FakeSeg:
    def __init__(self, idx: int, direction: str, end_line: FakeLine, is_sure: bool = True) -> None:
        self.idx = idx
        self.direction = Direction.DOWN if direction == "down" else Direction.UP
        self.end_line = end_line
        self.is_sure = is_sure
        self.zs_list = []
        self.multi_bi_zs_list = []
        self.line_list = []

    @property
    def is_down(self) -> bool:
        return self.direction == Direction.DOWN

    @property
    def is_up(self) -> bool:
        return self.direction == Direction.UP


def _spec(idx, direction, begin, end, seg_idx, in_power=5.0, out_power=None) -> tuple:
    return (idx, direction, begin, end, seg_idx, in_power, out_power)


def _build(rows, seg_specs, overrides=None):
    """rows: [(idx, dir, begin, end, seg_idx, in_power, out_power)]；seg_specs: [(idx, dir, end_line_idx)]"""
    lines = [FakeLine(*r) for r in rows]
    segs = [FakeSeg(i, d, lines[end]) for (i, d, end) in seg_specs]
    cfg = ChanConfig.from_dict({"min_zs_cnt": 0, **(overrides or {})})
    points = build_bs_points(
        lines,
        segs,
        lambda is_buy: cfg.get_bi_bsp_conf(is_buy),
        is_seg_bsp=False,
    )
    return points, lines, segs, cfg


def _by_idx(points):
    return {p.line.idx: p for p in points}


def _assert_strict_invariants(points) -> None:
    """严格口径下：每个 T2/T2S 都必须关联到有效的一类买卖点（目标 T1/T1P），且关联 idx 存在。"""
    by_idx = _by_idx(points)
    for p in points:
        if not any(t in (BspType.T2, BspType.T2S) for t in p.types):
            continue
        assert p.relate_bsp1_idx is not None, f"idx={p.line.idx} types={p.types} 缺少一类关联"
        rel = by_idx.get(p.relate_bsp1_idx)
        assert rel is not None, f"idx={p.line.idx} 关联 idx={p.relate_bsp1_idx} 不存在"
        assert any(t in (BspType.T1, BspType.T1P) for t in rel.types), (
            f"idx={p.line.idx} 关联到非一类点 {rel.types}"
        )


# 场景 A：标准结构 —— 有效一买(线2) → 回抽不破前低二买(线4) → 类二买(线6/8)
_A_LINES = [
    _spec(0, "down", 115, 105, 0, 10),   # A 段（一买前段）
    _spec(1, "up", 105, 112, 0),
    _spec(2, "down", 112, 100, 0, 5, 5),  # 一类买点：新低 + 盘整背驰(5<=0.9*10)
    _spec(3, "up", 100, 110, 1),          # 离开段
    _spec(4, "down", 110, 103, 1),        # 二买：回抽 7/10=0.7，不破 100
    _spec(5, "up", 103, 112, 1),
    _spec(6, "down", 112, 104, 1),        # 类二买 1（回调低点 104 > 100）
    _spec(7, "up", 104, 111, 1),
    _spec(8, "down", 111, 105, 1),        # 类二买 2（回调低点 105 > 100）
]
_A_SEGS = [(0, "down", 2), (1, "up", 8)]


def test_valid_b1_t2_and_t2s_strict():
    points, _, _, _ = _build(_A_LINES, _A_SEGS)
    by_idx = _by_idx(points)
    assert sorted(by_idx) == [2, 4, 6, 8]
    assert by_idx[2].types == [BspType.T1P]
    for idx in (4, 6, 8):
        p = by_idx[idx]
        assert p.is_buy is True
        assert p.relate_bsp1_idx == 2
    assert by_idx[4].types == [BspType.T2]
    assert by_idx[4].features["retrace_rate"] == pytest.approx(0.7, abs=1e-9)
    assert by_idx[4].divergence_kind == ""
    assert by_idx[6].types == [BspType.T2S]
    assert by_idx[8].types == [BspType.T2S]
    _assert_strict_invariants(points)


# 场景 B：第101课最弱情况（二买跌破一买低点，但构成盘整背驰）→ 严格口径接受
_B_LINES = [
    _spec(0, "down", 115, 105, 0, 10),
    _spec(1, "up", 105, 112, 0),
    _spec(2, "down", 112, 100, 0, 5, 5),   # 一类买点
    _spec(3, "up", 100, 120, 1),           # 离开段 amp=20
    _spec(4, "down", 120, 90, 1, 5, 3),    # 二买跌破 100（retrace=30/20=1.5），但力度 3<=0.9*5 盘整背驰
    _spec(5, "up", 90, 115, 1),
    _spec(6, "down", 115, 104, 1),         # 类二买 1：低点 104>100，回抽 16/20=0.8
    _spec(7, "up", 104, 116, 1),
    _spec(8, "down", 116, 106, 1),         # 类二买 2：低点 106>100，回抽 14/20=0.7
]
_B_SEGS = [(0, "down", 2), (1, "up", 8)]


def test_weak_break_with_divergence_allowed_strict():
    strict_points, _, _, _ = _build(_B_LINES, _B_SEGS)
    by_idx = _by_idx(strict_points)
    assert 4 in by_idx, "破前低但盘整背驰应成立二买"
    t2 = by_idx[4]
    assert t2.types == [BspType.T2]
    assert t2.relate_bsp1_idx == 2
    assert t2.divergence_kind == "盘整背驰"
    assert t2.features["retrace_rate"] == pytest.approx(1.5, abs=1e-9)
    # 类二买必须跟随有效二买
    assert by_idx[6].types == [BspType.T2S] and by_idx[6].relate_bsp1_idx == 2
    assert by_idx[8].types == [BspType.T2S] and by_idx[8].relate_bsp1_idx == 2
    _assert_strict_invariants(strict_points)

    # 旧宽松口径：破前低被 max_bs2_rate 拒绝，无二买；类二买旧行为仍可出现
    loose_points, _, _, _ = _build(
        _B_LINES, _B_SEGS, {"bsp2_follow_1": False, "bsp2s_follow_2": False}
    )
    loose_by = _by_idx(loose_points)
    assert 4 not in loose_by
    assert sorted(loose_by) == [2, 6, 8]
    assert loose_by[6].types == [BspType.T2S] and loose_by[8].types == [BspType.T2S]


def test_strict3_flag_not_affected_by_strict_b2_defaults():
    """第101课严格二类默认不改变既有 strict_bsp3 开关/语义；三类点生成不受二类严格口径影响。"""
    default_pts, _, _, cfg = _build(_A_LINES, _A_SEGS)
    assert cfg.get_bi_bsp_conf(True).strict_bsp3 is False
    assert cfg.get_bi_bsp_conf(False).strict_bsp3 is False

    on_pts, _, _, cfg3 = _build(_A_LINES, _A_SEGS, {"strict_bsp3": True})
    assert cfg3.get_bi_bsp_conf(True).strict_bsp3 is True
    assert cfg3.get_bi_bsp_conf(False).strict_bsp3 is True

    def sig(points):
        return [(p.line.idx, tuple(p.types), p.relate_bsp1_idx) for p in points]

    # 严格 bsp3 开关与严格二类开关正交：二类结果完全一致
    assert sig(default_pts) == sig(on_pts)
    # 场景 A 无任何三类点；严格二类默认不应凭空生成 T3A/T3B
    assert not any(any(t in (BspType.T3A, BspType.T3B) for t in p.types) for p in default_pts)

    # 显式关闭严格二类回旧宽松口径时，strict_bsp3 默认值仍保持 False（未被连带修改）
    loose_pts, _, _, cfg_loose = _build(
        _A_LINES, _A_SEGS, {"bsp2_follow_1": False, "bsp2s_follow_2": False}
    )
    assert cfg_loose.get_bi_bsp_conf(True).strict_bsp3 is False
    assert cfg_loose.get_bi_bsp_conf(False).strict_bsp3 is False
    assert not any(any(t in (BspType.T3A, BspType.T3B) for t in p.types) for p in loose_pts)


# 场景 C：破前低且无盘整背驰 → 严格口径拒绝；显式关闭类二跟随开关则保留旧 T2S 行为
_C_LINES = [
    _spec(0, "down", 115, 105, 0, 10),
    _spec(1, "up", 105, 112, 0),
    _spec(2, "down", 112, 100, 0, 5, 5),
    _spec(3, "up", 100, 120, 1),
    _spec(4, "down", 120, 90, 1, 5, 9),    # 跌破 100 且力度 9>0.9*5，无背驰
    _spec(5, "up", 90, 115, 1),
    _spec(6, "down", 115, 104, 1),
    _spec(7, "up", 104, 116, 1),
    _spec(8, "down", 116, 106, 1),
]
_C_SEGS = [(0, "down", 2), (1, "up", 8)]


def test_weak_break_without_divergence_rejected():
    strict_points, _, _, _ = _build(_C_LINES, _C_SEGS)
    strict_by = _by_idx(strict_points)
    assert sorted(strict_by) == [2]
    assert strict_by[2].types == [BspType.T1P]
    assert not any(t in (BspType.T2, BspType.T2S) for p in strict_points for t in p.types)

    # 仅关闭类二跟随：旧 follow1-only 口径下二买仍被拒（无背驰），但类二买不要求有效二买 → 出现
    follow1_only, _, _, _ = _build(_C_LINES, _C_SEGS, {"bsp2s_follow_2": False})
    f1_by = _by_idx(follow1_only)
    assert sorted(f1_by) == [2, 6, 8]
    assert f1_by[6].types == [BspType.T2S] and f1_by[6].relate_bsp1_idx == 2
    assert f1_by[8].types == [BspType.T2S] and f1_by[8].relate_bsp1_idx == 2


# 场景 D：一类买点不是 target（min_zs_cnt=1 且无中枢）→ 严格口径不具有效一类点
_D_SEGS = [(0, "down", 2), (1, "up", 8)]


def test_t2_requires_effective_target_b1():
    strict_points, _, _, _ = _build(_A_LINES, _D_SEGS, {"min_zs_cnt": 1})
    assert strict_points == [], "非目标一类点（未入 bsp_flat）不应触发二类/类二类买卖点"

    # 旧宽松口径只要求该笔记录过一类点（即使非 target）：T2/T2S 仍生成并关联 idx=2
    loose_points, _, _, _ = _build(
        _A_LINES,
        _D_SEGS,
        {"min_zs_cnt": 1, "bsp2_follow_1": False, "bsp2s_follow_2": False},
    )
    loose_by = _by_idx(loose_points)
    assert sorted(loose_by) == [4, 6, 8]
    for idx in (4, 6, 8):
        assert loose_by[idx].relate_bsp1_idx == 2
    assert loose_by[4].types == [BspType.T2]
    assert loose_by[6].types == [BspType.T2S] and loose_by[8].types == [BspType.T2S]


# 场景 E：bsp_flat 假阳性 —— 线段终点仅因是 T2S 目标入 flat（不是一类点）
_E_LINES = [
    _spec(0, "down", 115, 105, 0, 10),
    _spec(1, "up", 105, 112, 0),
    _spec(2, "down", 112, 100, 0, 5, 5),   # seg0 有效一买
    _spec(3, "up", 100, 110, 1),
    _spec(4, "down", 110, 103, 1),         # seg0 二买（rel=2）
    _spec(5, "up", 103, 112, 1, 10, 10),   # seg1 终点：一买力度 10>0.9*5 → 非 target T1P（只入 bsp1_map）
    _spec(6, "down", 112, 104, 1),         # seg0 类二买 1（rel=2）
    _spec(7, "up", 104, 111, 1),
    _spec(8, "down", 111, 105, 1),         # seg0 类二买 2（rel=2）；同时是 seg2 终点，但只是 T2S 目标
    _spec(9, "up", 105, 111, None, 10, 10),  # seg2 的二类回抽段（break_amp=6）
    _spec(10, "down", 111, 110.5, None),   # seg2 的 bsp2（retrace=0.5/6，不破线8低点 105）
]
_E_SEGS = [(0, "down", 2), (1, "up", 5), (2, "down", 8)]


def test_no_false_positive_from_non_b1_target_in_bsp_flat():
    strict_points, _, _, _ = _build(_E_LINES, _E_SEGS)
    strict_by = _by_idx(strict_points)
    assert sorted(strict_by) == [2, 4, 6, 8]
    # seg2 终点（线8）只是类二买目标，不是一类点 → 严格口径不得据此生成线10二买
    assert 10 not in strict_by
    # seg1 终点（线5）是非 target 一类点，严格口径也不得据此生成线7二买
    assert 7 not in strict_by
    _assert_strict_invariants(strict_points)

    # 旧宽松口径保留历史怪癖：线7 二卖关联非 target 线5；线10 二买关联 None
    loose_points, _, _, _ = _build(
        _E_LINES, _E_SEGS, {"bsp2_follow_1": False, "bsp2s_follow_2": False}
    )
    loose_by = _by_idx(loose_points)
    assert sorted(loose_by) == [2, 4, 6, 7, 8, 9, 10]
    assert loose_by[7].types == [BspType.T2] and loose_by[7].is_buy is False
    assert loose_by[7].relate_bsp1_idx == 5
    assert loose_by[9].types == [BspType.T2S] and loose_by[9].relate_bsp1_idx == 5
    assert loose_by[10].types == [BspType.T2] and loose_by[10].relate_bsp1_idx is None


# 场景 F：卖点对称 —— 二卖突破一类卖点高点但构成盘整背驰
_F_LINES = [
    _spec(0, "up", 105, 115, 0, 10),
    _spec(1, "down", 115, 108, 0),
    _spec(2, "up", 108, 120, 0, 5, 5),    # 一类卖点：新高 + 盘整背驰
    _spec(3, "down", 120, 110, 1),         # 离开段 amp=10
    _spec(4, "up", 110, 130, 1, 5, 3),     # 二卖突破 120（retrace=20/10=2.0），力度 3<=0.9*5 盘整背驰
    _spec(5, "down", 130, 115, 1),
    _spec(6, "up", 115, 119, 1),           # 类二卖 1：高点 119<=120（不破离开段高点），回抽 |119-110|/10=0.9
    _spec(7, "down", 119, 116, 1),
    _spec(8, "up", 116, 118, 1),           # 类二卖 2：高点 118<=120，回抽 |118-110|/10=0.8
]
_F_SEGS = [(0, "up", 2), (1, "down", 8)]


def test_weak_break_sell_side_symmetric():
    strict_points, _, _, _ = _build(_F_LINES, _F_SEGS)
    by_idx = _by_idx(strict_points)
    assert sorted(by_idx) == [2, 4, 6, 8]
    assert by_idx[2].types == [BspType.T1P]
    t2 = by_idx[4]
    assert t2.types == [BspType.T2] and t2.is_buy is False
    assert t2.relate_bsp1_idx == 2
    assert t2.divergence_kind == "盘整背驰"
    assert t2.features["retrace_rate"] == pytest.approx(2.0, abs=1e-9)
    for idx in (6, 8):
        assert by_idx[idx].types == [BspType.T2S] and by_idx[idx].is_buy is False
        assert by_idx[idx].relate_bsp1_idx == 2
    _assert_strict_invariants(strict_points)

    loose_points, _, _, _ = _build(
        _F_LINES, _F_SEGS, {"bsp2_follow_1": False, "bsp2s_follow_2": False}
    )
    loose_by = _by_idx(loose_points)
    assert sorted(loose_by) == [2, 6, 8]
    assert 4 not in loose_by


# 场景 G：非破前低但回抽比例超过 max_bs2_rate → 二买被拒；类二买是否跟随有效二买
_G_LINES = [
    _spec(0, "down", 115, 105, 0, 10),
    _spec(1, "up", 105, 112, 0),
    _spec(2, "down", 112, 100, 0, 5, 5),   # 一类买点
    _spec(3, "up", 100, 115, 1),           # 离开段 amp=15
    _spec(4, "down", 115, 105, 1),         # 二买回抽 10/15=0.667 > max_bs2_rate=0.5（不破 100）
    _spec(5, "up", 105, 114, 1),
    _spec(6, "down", 114, 109, 1),         # 类二买候选：低点 109>100，回抽 |109-115|/15=0.4<=0.5
    _spec(7, "up", 109, 116, 1),
    _spec(8, "down", 116, 108, 1),         # 回抽 |108-115|/15=0.467<=0.5
]
_G_SEGS = [(0, "down", 2), (1, "up", 8)]


def test_t2s_follows_effective_b2_when_retrace_exceeds_limit():
    overrides = {"min_zs_cnt": 0, "max_bs2_rate": 0.5}
    strict_points, _, _, _ = _build(_G_LINES, _G_SEGS, overrides)
    strict_by = _by_idx(strict_points)
    # 二买被 max_bs2_rate 拒绝 → 结构无有效二买 → 严格口径下类二买也不成立
    assert sorted(strict_by) == [2]
    assert strict_by[2].types == [BspType.T1P]

    # 仅关闭类二跟随：旧行为下 T2S 不要求有效二买 → 仍生成（rel=2）
    follow1_only, _, _, _ = _build(_G_LINES, _G_SEGS, {**overrides, "bsp2s_follow_2": False})
    f1_by = _by_idx(follow1_only)
    assert sorted(f1_by) == [2, 6, 8]
    for idx in (6, 8):
        assert f1_by[idx].types == [BspType.T2S] and f1_by[idx].relate_bsp1_idx == 2

    # 全宽松口径同样保留旧 T2S
    loose_points, _, _, _ = _build(
        _G_LINES, _G_SEGS, {**overrides, "bsp2_follow_1": False, "bsp2s_follow_2": False}
    )
    loose_by = _by_idx(loose_points)
    assert sorted(loose_by) == [2, 6, 8]


# ---------------------------------------------------------------------------
# 配置默认值与 from_dict
# ---------------------------------------------------------------------------


def test_strict_defaults_and_from_dict():
    # BSPointConfig 默认严格
    d = BSPointConfig()
    assert d.bsp2_follow_1 is True
    assert d.bsp2s_follow_2 is True

    cfg = ChanConfig()
    for c in (cfg.bi_buy_conf, cfg.bi_sell_conf, cfg.seg_buy_conf, cfg.seg_sell_conf):
        assert c.bsp2_follow_1 is True
        assert c.bsp2s_follow_2 is True

    # 裸键一次关闭四个配置 → 旧宽松口径
    loose = ChanConfig.from_dict({"bsp2_follow_1": False, "bsp2s_follow_2": False})
    for c in (loose.bi_buy_conf, loose.bi_sell_conf, loose.seg_buy_conf, loose.seg_sell_conf):
        assert c.bsp2_follow_1 is False
        assert c.bsp2s_follow_2 is False

    # 后缀可对单级别微调，且不被裸键覆盖（按 dict 顺序应用）
    mixed = ChanConfig.from_dict(
        {"bsp2_follow_1": False, "bsp2_follow_1-segbuy": True, "bsp2s_follow_2": False}
    )
    assert mixed.bi_buy_conf.bsp2_follow_1 is False
    assert mixed.bi_sell_conf.bsp2_follow_1 is False
    assert mixed.seg_buy_conf.bsp2_follow_1 is True
    assert mixed.seg_sell_conf.bsp2_follow_1 is False
    assert mixed.seg_buy_conf.bsp2s_follow_2 is False

    # 仅关闭二类跟随时，类二开关仍保持默认严格
    half = ChanConfig.from_dict({"bsp2_follow_1": False})
    for c in (half.bi_buy_conf, half.bi_sell_conf, half.seg_buy_conf, half.seg_sell_conf):
        assert c.bsp2_follow_1 is False
        assert c.bsp2s_follow_2 is True

    # max_bs2_rate 校验仍然生效
    ok = ChanConfig.from_dict({"max_bs2_rate": 0.5})
    assert ok.bi_buy_conf.max_bs2_rate == 0.5
    with pytest.raises(ValueError):
        ChanConfig.from_dict({"max_bs2_rate": 2.0})


# ---------------------------------------------------------------------------
# signals._bsp_item 文案：严格口径缺关联 vs 宽松口径
# ---------------------------------------------------------------------------


def _fake_bsp(bsp_type: BspType, is_buy: bool = True) -> BSPoint:
    return BSPoint(
        line=SimpleNamespace(idx=1, direction=Direction.DOWN, is_sure=True),
        raw_bar=SimpleNamespace(idx=2, dt=_dt(2), low=9.9, high=10.1),
        is_buy=is_buy,
        types=[bsp_type],
        is_seg_bsp=False,
        is_sure=True,
        relate_bsp1_idx=None,
        features={},
    )


def _item_desc(cfg: ChanConfig, bsp_type: BspType) -> str:
    ctx = SimpleNamespace(config=cfg, bars_ago=lambda raw_idx: 0, is_daily_or_higher=True)
    item = _bsp_item(ctx, _fake_bsp(bsp_type))
    assert item is not None
    return item.description


def test_bsp_item_unlinked_text_strict_and_loose():
    # 严格默认：缺关联属于异常
    strict = ChanConfig()
    desc_t2 = _item_desc(strict, BspType.T2)
    assert "未关联一类买卖点（严格第101课口径异常：" in desc_t2
    assert "跟随有效一类买点B1" in desc_t2 and "类二买点B2S应跟随有效二类买点B2" in desc_t2
    assert "宽松口径" not in desc_t2
    desc_t2s = _item_desc(strict, BspType.T2S)
    assert "未关联一类买卖点（严格第101课口径异常：" in desc_t2s

    # 宽松口径：提示可切回严格
    loose = ChanConfig.from_dict({"bsp2_follow_1": False, "bsp2s_follow_2": False})
    desc_loose = _item_desc(loose, BspType.T2)
    assert "未关联一类买卖点（宽松口径" in desc_loose
    assert "bsp2_follow_1" in desc_loose
    assert "二类买点B2跟随有效一类买点B1" in desc_loose

    # 只关类二跟随：T2 仍严格、T2S 视为宽松
    seg_loose = ChanConfig.from_dict({"bsp2s_follow_2": False})
    assert "严格第101课口径异常" in _item_desc(seg_loose, BspType.T2)
    desc_t2s_loose = _item_desc(seg_loose, BspType.T2S)
    assert "宽松口径" in desc_t2s_loose and "严格第101课口径异常" not in desc_t2s_loose


def test_bsp_item_linked_t2_has_no_unlinked_text():
    cfg = ChanConfig()
    ctx = SimpleNamespace(config=cfg, bars_ago=lambda raw_idx: 0, is_daily_or_higher=True)
    bsp = _fake_bsp(BspType.T2)
    bsp.relate_bsp1_idx = 0
    item = _bsp_item(ctx, bsp)
    assert item is not None
    assert "未关联一类买卖点" not in item.description


# ---------------------------------------------------------------------------
# 真实 5 分钟样本：严格口径下每个二/类二点必须关联到有效一类点；宽松口径保留旧怪癖
# ---------------------------------------------------------------------------


def _real_5m_bars():
    from pathlib import Path

    from chan_fusion import Freq, dataframe_to_bars, load_csv
    from chan_fusion.core.resampler import resample_bars

    fixture = Path(__file__).parent / "data" / "sh600519_1m.csv"
    df = load_csv(fixture, freq="1m", symbol="sh600519")
    m1 = dataframe_to_bars(df, freq=Freq.M1, symbol="sh600519")
    return resample_bars(m1, Freq.M5, drop_unfinished=False)


def test_real_5m_strict_t2_always_linked_to_target_b1():
    from chan_fusion import Freq
    from chan_fusion.core.engine import ChanEngine

    bars = _real_5m_bars()
    strict = ChanEngine(symbol="sh600519", freq=Freq.M5, config=ChanConfig()).run(bars)
    for pts in (strict.bs_points, strict.seg_bs_points):
        by_idx = {p.line.idx: p for p in pts}
        for p in pts:
            if not any(t in (BspType.T2, BspType.T2S) for t in p.types):
                continue
            assert p.relate_bsp1_idx is not None, f"严格口径 idx={p.line.idx} 未关联一类点"
            rel = by_idx.get(p.relate_bsp1_idx)
            assert rel is not None and any(t in (BspType.T1, BspType.T1P) for t in rel.types)

    # 旧宽松口径下线段级仍会出现未关联一类点的二/类二点（第101课严格口径要消除的怪癖）
    loose = ChanEngine(
        symbol="sh600519",
        freq=Freq.M5,
        config=ChanConfig.from_dict({"bsp2_follow_1": False, "bsp2s_follow_2": False}),
    ).run(bars)
    loose_t2 = [
        p
        for p in loose.seg_bs_points
        if any(t in (BspType.T2, BspType.T2S) for t in p.types)
    ]
    assert loose_t2, "宽松口径在真实 5m 样本上应保留类二/二类线段点（对照用）"
    assert any(p.relate_bsp1_idx is None for p in loose_t2), "宽松口径应保留未关联一类点的历史怪癖"
