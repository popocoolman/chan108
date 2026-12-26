"""递归构造：父级别笔/线段/中枢由次级别走势类型递归构造（108课原文）。

原文依据：
- 第17/18课：任何级别的走势类型，都由至少三段次级别走势类型构成；父级别走势中枢
  由至少三个连续次级别走势类型重叠而成。
- 第33/38课：走势的多义性与同级别分解——先有次级别走势类型，才谈父级别笔/线段/中枢。
- 第53课：用某级别显微镜时，次级别已完成走势先被当作线段（无内部结构）。
- 第61/89课：日线次级别取30分钟；区间套自大级别向次级别逐级收缩。

实现口径（与旧实现的关键区别）：
- 旧实现：父级别笔由父级别K线独立分型/成笔；父级—次级只是事后校验。
- 本模块：父级别 ``bi_list`` 由 **次级别递归后的 ``seg_list``** 映射而来：
  每条次级别线段（已完成走势类型）映射为父级别的一笔；映射到父级K线后取
  父级K线对应方向的高/低点作为笔端点；随后父级别线段/中枢/买卖点仍用
  ``engine.build_segments / build_pivots / build_bs_points`` 在递归笔上构造，
  从而形成 ``次级别线段 → 父级笔 → 父级线段 → 父级中枢/买卖点`` 的完整递归链。
- 递归阶梯：采用时间相邻的递归级别链
  ``1分钟←5分钟←15分钟←30分钟←60分钟←日线←周线←月线``（由 ``enums.CHILD_FREQ_MAP``
  统一给出）。第61/89课“日线次级别取30分钟”是原文示例口径，显式传入
  ``parent=1d, child=30m`` 时 ``build_recursive_level`` 仍可直接构造（阶梯外兼容）。
- 数据覆盖（父级全历史保留口径）：各周期在翻页可得的历史范围内取全量数据，
  次级别历史通常短于父级别（如 1m 仅约 90 天而日线约 25 年）。父级别
  **全历史 K 线一律保留**；子级数据未覆盖的父级前段/尾段由父级自身独立笔回退
  （``prefix/tail fallback``），子级数据已覆盖的区间由次级别线段映射为父级别笔
  （``recursive``），两者拼接后共同参与父级别线段/中枢/买卖点构造——即
  “父级覆盖子级拿不到的历史，子级已有数据影响/判断父级”。覆盖指标同时给出
  递归参与率与父级自身回退率：``recursive_ratio + parent_self_ratio = 1``，
  ``full_history_preserved=True``，不把回退段伪装成递归结果。

对外 API：
- ``build_recursive_level(parent_engine, child_engine, config=None) -> RecursiveLevel | None``
- ``build_recursive_chain(engines, config=None) -> RecursiveChain``
- ``RECURSIVE_PARENT`` / ``RECURSIVE_LADDER``（按 ``enums.CHILD_FREQ_MAP`` 派生）
"""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass, field, replace
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from ..config import ChanConfig
from ..core.engine import (
    ChanEngine,
    build_bs_points,
    build_pivots,
    build_segments,
    check_gap_info,
)
from ..core.enums import CHILD_FREQ_MAP, Direction, Freq
from ..core.models import Bi, RawBar, Seg
from ..core.time_utils import format_dt

MIN_CHILD_SEGS = 1

# 递归阶梯：父级别 → 次级别（沿用 enums.CHILD_FREQ_MAP；M1 为最低级别）
RECURSIVE_PARENT: Dict[Freq, Freq] = {
    parent: child for parent, child in CHILD_FREQ_MAP.items() if parent != child
}
RECURSIVE_LADDER: Tuple[Freq, ...] = tuple(
    sorted(RECURSIVE_PARENT, key=lambda f: f.seconds)
)

_FREQ_CODE: Dict[Freq, str] = {
    Freq.M1: "1m",
    Freq.M3: "3m",
    Freq.M5: "5m",
    Freq.M10: "10m",
    Freq.M15: "15m",
    Freq.M30: "30m",
    Freq.M60: "60m",
    Freq.M120: "120m",
    Freq.D: "D",
    Freq.W: "W",
    Freq.M: "M",
    Freq.Q: "Q",
    Freq.Y: "Y",
}


def _freq_code(f: Freq) -> str:
    return _FREQ_CODE.get(f, f.label)


@dataclass
class RecursiveBi(Bi):
    """父级别递归笔：端点由次级别线段端点映射到父级真实K线。

    其余指标（snr/slope/rsq/macd_*/power_metric 等）全部复用 ``Bi`` 在父级别
    ``inner_raw_bars`` 上的计算，因此所有分析器无需感知“递归笔”即可工作。
    """

    rec_begin_raw: Optional[RawBar] = field(default=None, repr=False, compare=False)
    rec_end_raw: Optional[RawBar] = field(default=None, repr=False, compare=False)
    source_seg_idx: Optional[int] = field(default=None, repr=False, compare=False)
    recursive: bool = True

    @property
    def begin_raw(self) -> RawBar:  # type: ignore[override]
        return self.rec_begin_raw if self.rec_begin_raw is not None else super().begin_raw

    @property
    def end_raw(self) -> RawBar:  # type: ignore[override]
        return self.rec_end_raw if self.rec_end_raw is not None else super().end_raw

    @property
    def begin_val(self) -> float:  # type: ignore[override]
        r = self.rec_begin_raw
        if r is None:
            return super().begin_val
        return r.low if self.is_up else r.high

    @property
    def end_val(self) -> float:  # type: ignore[override]
        r = self.rec_end_raw
        if r is None:
            return super().end_val
        return r.high if self.is_up else r.low

    @property
    def high(self) -> float:  # type: ignore[override]
        if self.rec_begin_raw is None or self.rec_end_raw is None:
            return super().high
        return self.rec_end_raw.high if self.is_up else self.rec_begin_raw.high

    @property
    def low(self) -> float:  # type: ignore[override]
        if self.rec_begin_raw is None or self.rec_end_raw is None:
            return super().low
        return self.rec_begin_raw.low if self.is_up else self.rec_end_raw.low

    @property
    def sdt(self):  # type: ignore[override]
        return self.begin_raw.dt

    @property
    def edt(self):  # type: ignore[override]
        return self.end_raw.dt

    @property
    def raw_len(self) -> int:  # type: ignore[override]
        return max(1, self.end_raw.idx - self.begin_raw.idx + 1)

    @property
    def merged_len(self) -> int:  # type: ignore[override]
        if self.rec_begin_raw is None or self.rec_end_raw is None:
            return super().merged_len
        return max(1, self.end_mb.idx - self.begin_mb.idx + 1)


@dataclass
class RecursiveLevel:
    """某一父级别的递归构造结果（engine 已替换为递归笔/线段/中枢/买卖点）。"""

    parent_freq: Freq
    child_freq: Freq
    engine: ChanEngine
    info: Dict[str, Any] = field(default_factory=dict)
    config: Optional[ChanConfig] = None
    _ctx: Optional[Any] = field(default=None, repr=False, compare=False)
    _report: Optional[Any] = field(default=None, repr=False, compare=False)

    @property
    def ctx(self):
        if self._ctx is None:
            from .context import AnalysisContext

            self._ctx = AnalysisContext(
                self.engine,
                self.config or self.engine.config,
                self.engine.symbol,
                self.engine.freq,
            )
        return self._ctx

    @property
    def report(self):
        if self._report is None:
            from .analyzer import StockAnalyzer

            self._report = StockAnalyzer(config=self.config or self.engine.config).analyze_context(self.ctx)
        return self._report

    def to_dict(self, include_report: bool = False) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "parent_freq": self.parent_freq.label,
            "parent_code": _freq_code(self.parent_freq),
            "child_freq": self.child_freq.label,
            "child_code": _freq_code(self.child_freq),
            "info": dict(self.info),
        }
        if include_report and self._report is not None:
            out["report"] = self._report.to_dict()
        return out


@dataclass
class RecursiveChain:
    """从最低级别向上递归构造的链。``levels`` 键为父级别 Freq。"""

    levels: Dict[Freq, RecursiveLevel] = field(default_factory=dict)
    order: List[Freq] = field(default_factory=list)
    skipped: Dict[str, str] = field(default_factory=dict)
    engines: Dict[Freq, ChanEngine] = field(default_factory=dict, repr=False)
    config: Optional[ChanConfig] = None

    def get(self, freq: Freq | str) -> Optional[RecursiveLevel]:
        return self.levels.get(Freq.parse(freq))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "available": bool(self.levels),
            "mode": "recursive",
            "ladder": [
                {
                    "parent_freq": self.levels[p].parent_freq.label,
                    "parent_code": _freq_code(self.levels[p].parent_freq),
                    "child_freq": self.levels[p].child_freq.label,
                    "child_code": _freq_code(self.levels[p].child_freq),
                    "recursive": True,
                    "info": dict(self.levels[p].info),
                }
                if p in self.levels
                else {"parent_freq": p.label, "parent_code": _freq_code(p), "recursive": False, "reason": self.skipped.get(_freq_code(p), "")}
                for p in RECURSIVE_LADDER
                if p in self.engines
            ],
            "order": [p.label for p in self.order],
            "skipped": dict(self.skipped),
            "summary": summarize_chain(self),
        }


# ---------------------------------------------------------------------------
# 映射与构造
# ---------------------------------------------------------------------------


def _map_dt(parent_dts: Sequence[Any], dt: Any) -> int:
    """把次级别K线时间映射到父级别K线索引（父K线收盘时间 ≥ 子K线时间的第一根）。"""
    n = len(parent_dts)
    if n == 0:
        return 0
    pos = bisect_left(parent_dts, dt)
    if pos >= n:
        return n - 1
    return pos


def _merged_bar_index(raw: RawBar, engine: ChanEngine) -> int:
    mi = getattr(raw, "merged_idx", -1)
    mbs = engine.merged_bars
    if 0 <= mi < len(mbs):
        return mi
    # 回退：扫描（正常路径不会走到）
    idx = raw.idx
    for mb in mbs:
        if mb.raw_bars and mb.raw_bars[0].idx <= idx <= mb.raw_bars[-1].idx:
            return mb.idx
    return 0 if not mbs else mbs[-1].idx


def _make_recursive_bi(
    idx: int,
    seg: Seg,
    b_idx: int,
    e_idx: int,
    parent_engine: ChanEngine,
) -> RecursiveBi:
    p_raws = parent_engine.raw_bars
    b_raw = p_raws[b_idx]
    e_raw = p_raws[e_idx]
    mbs = parent_engine.merged_bars
    b_mb = mbs[_merged_bar_index(b_raw, parent_engine)]
    e_mb = mbs[_merged_bar_index(e_raw, parent_engine)]
    if b_mb.idx > e_mb.idx:
        b_mb, e_mb = e_mb, b_mb
    return RecursiveBi(
        idx=idx,
        direction=seg.direction,
        begin_mb=b_mb,
        end_mb=e_mb,
        is_sure=bool(seg.is_sure),
        used_to_be_sure=bool(getattr(seg, "used_to_be_sure", seg.is_sure)),
        sure_ends=[],
        seg_idx=None,
        internal_fxs=[],
        fake_bis=[],
        bsp=None,
        _merged_slice=list(mbs[b_mb.idx : e_mb.idx + 1]),
        rec_begin_raw=b_raw,
        rec_end_raw=e_raw,
        source_seg_idx=getattr(seg, "idx", None),
        recursive=True,
    )


def _map_child_segs(
    parent_engine: ChanEngine,
    child_engine: ChanEngine,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """把次级别线段映射为父级别笔区间，并处理零跨度/同向合并。"""
    p_raws = parent_engine.raw_bars
    p_dts = [b.dt for b in p_raws]
    n = len(p_raws)
    stats: Dict[str, Any] = {
        "child_seg_total": 0,
        "collapsed": 0,
        "merged_same_dir": 0,
        "mapped": 0,
    }
    items: List[Dict[str, Any]] = []
    if n == 0:
        return items, stats
    child_segs = list(child_engine.seg_list or [])
    stats["child_seg_total"] = len(child_segs)
    mapped: List[Tuple[int, int, Seg]] = []
    for seg in child_segs:
        b_dt = seg.begin_raw.dt
        e_dt = seg.end_raw.dt
        b = _map_dt(p_dts, b_dt)
        e = _map_dt(p_dts, e_dt)
        if e <= b:
            stats["collapsed"] += 1
            continue
        mapped.append((b, e, seg))
    # 同向合并（零跨度次级别段被跳过后，相邻同向段合成父级一笔，保持笔的交替性）
    for b, e, seg in mapped:
        if items and items[-1]["direction"] == seg.direction:
            if e > items[-1]["e_idx"]:
                items[-1]["e_idx"] = e
            items[-1]["segs"].append(seg)
            items[-1]["is_sure"] = bool(items[-1]["is_sure"] and seg.is_sure)
            stats["merged_same_dir"] += 1
            continue
        if items and b < items[-1]["e_idx"]:
            b = items[-1]["e_idx"]
        if e <= b:
            stats["collapsed"] += 1
            continue
        items.append(
            {
                "b_idx": b,
                "e_idx": e,
                "direction": seg.direction,
                "is_sure": bool(seg.is_sure),
                "segs": [seg],
            }
        )
    stats["mapped"] = len(items)
    return items, stats


def _clone_bi(bi: Bi) -> Bi:
    nb = replace(bi)
    nb.bsp = None
    nb.seg_idx = None
    nb.sure_ends = list(bi.sure_ends)
    nb.internal_fxs = list(bi.internal_fxs)
    nb.fake_bis = list(bi.fake_bis)
    nb._merged_slice = list(bi._merged_slice)
    return nb


def _splice_with_parent_bis(
    parent_engine: ChanEngine,
    rec_bis: Sequence[RecursiveBi],
) -> Tuple[List[Bi], Dict[str, Any]]:
    """递归段之外若有父级别K线，保留父级独立笔作为前段/尾段回退（明确标注）。"""
    parent_bis = list(parent_engine.bi_list or [])
    if not rec_bis:
        return [], {"prefix_bis": 0, "tail_bis": 0, "recursive_bis": 0, "prefix_bars": 0, "tail_bars": 0}
    n = len(parent_engine.raw_bars)
    first_idx = rec_bis[0].begin_raw.idx
    last_idx = rec_bis[-1].end_raw.idx

    prefix_all = [b for b in parent_bis if b.end_raw.idx < first_idx]
    prefix_dropped = 0
    prefix = prefix_all
    if prefix and prefix[-1].direction == rec_bis[0].direction:
        prefix_dropped = 1
        prefix = prefix[:-1]  # 保持笔方向交替
    tail_all = [b for b in parent_bis if b.begin_raw.idx > last_idx]
    tail_dropped = 0
    tail = tail_all
    if tail and tail[0].direction == rec_bis[-1].direction:
        tail_dropped = 1
        tail = tail[1:]
    # 跨越递归段边界的父级独立笔会被子级递归段替代，单独统计而非静默丢弃
    cross = [
        b
        for b in parent_bis
        if (b.begin_raw.idx < first_idx <= b.end_raw.idx)
        or (b.begin_raw.idx <= last_idx < b.end_raw.idx)
    ]

    hybrid: List[Bi] = [_clone_bi(b) for b in prefix] + list(rec_bis) + [_clone_bi(b) for b in tail]
    for i, b in enumerate(hybrid):
        b.idx = i
        b.bsp = None
        b.seg_idx = None
    if not any(b.end_raw.idx < first_idx for b in prefix) and first_idx > 0:
        # 前段有K线但不足独立成笔：无回退笔，K线仍完整保留
        pass
    splice = {
        "prefix_bis": len(prefix),
        "tail_bis": len(tail),
        "recursive_bis": len(rec_bis),
        "prefix_bars": int(first_idx),
        "tail_bars": int(max(0, n - 1 - last_idx)),
        "recursive_first_bar": int(first_idx),
        "recursive_last_bar": int(last_idx),
        "recursive_bars": int(last_idx - first_idx + 1),
        "bars_total": int(n),
        "prefix_bi_indices": [b.idx for b in prefix],
        "tail_bi_starts": [b.begin_raw.idx for b in tail],
        "recursive_bi_indices": [len(prefix) + i for i in range(len(rec_bis))],
        "fallback_bis": len(prefix) + len(tail),
        "prefix_dropped_bis": prefix_dropped,
        "tail_dropped_bis": tail_dropped,
        "cross_boundary_bis": len(cross),
        "hybrid_bis": len(hybrid),
        "first_idx": int(first_idx),
        "last_idx": int(last_idx),
        "total_bars": int(n),
    }
    return hybrid, splice


def _build_structure_on_bis(
    parent_engine: ChanEngine,
    bis: Sequence[Bi],
    cfg: ChanConfig,
) -> ChanEngine:
    """克隆父级别引擎（共享只读K线/指标/合并K线），用递归笔重建全部结构。"""
    eng = ChanEngine(config=cfg, symbol=parent_engine.symbol, freq=parent_engine.freq)
    # 复用父级别原始数据与指标（只读），不改变父级别独立引擎
    eng.raw_bars = parent_engine.raw_bars
    eng.merged_bars = parent_engine.merged_bars
    eng.fx_list = parent_engine.fx_list
    eng.free_fx_bars = parent_engine.free_fx_bars
    eng.last_end_mb = parent_engine.last_end_mb
    eng.last_non_eq_dir = parent_engine.last_non_eq_dir
    eng.indicators = parent_engine.indicators
    eng.ubi = parent_engine.ubi

    eng.bi_list = list(bis)
    eng.seg_list = build_segments(
        eng.bi_list,
        seg_algo=cfg.seg_algo,
        left_method=cfg.left_seg_method,
    )
    eng.zs_list = build_pivots(
        eng.bi_list,
        eng.seg_list,
        zs_algo=cfg.zs_algo,
        need_combine=cfg.zs_combine,
        combine_mode=cfg.zs_combine_mode,
        one_bi_zs=cfg.one_bi_zs,
        is_seg_zs=False,
    )
    if cfg.cal_segseg and len(eng.seg_list) >= 3:
        eng.segseg_list = build_segments(
            eng.seg_list,
            seg_algo=cfg.seg_algo,
            left_method=cfg.left_seg_method,
        )
        eng.segzs_list = build_pivots(
            eng.seg_list,
            eng.segseg_list,
            zs_algo=cfg.zs_algo,
            need_combine=cfg.zs_combine,
            combine_mode=cfg.zs_combine_mode,
            one_bi_zs=cfg.one_bi_zs,
            is_seg_zs=True,
        )
        eng.seg_bs_points = build_bs_points(
            eng.seg_list,
            eng.segseg_list,
            cfg.get_seg_bsp_conf,
            is_seg_bsp=True,
        )
    else:
        eng.segseg_list = []
        eng.segzs_list = []
        eng.seg_bs_points = []
    eng.bs_points = build_bs_points(
        eng.bi_list,
        eng.seg_list,
        cfg.get_bi_bsp_conf,
        is_seg_bsp=False,
    )
    # 父级别缺口沿用父级别真实K线（与笔的递归构造无关）
    eng.gaps = check_gap_info(eng.raw_bars)
    return eng


def build_recursive_level(
    parent_engine: ChanEngine,
    child_engine: ChanEngine,
    config: Optional[ChanConfig] = None,
) -> Optional[RecursiveLevel]:
    """由次级别线段递归构造父级别笔/线段/中枢/买卖点。

    返回 ``None`` 表示无法递归（父级无K线、次级别无线段或映射后无有效笔）。
    """
    if parent_engine is None or child_engine is None:
        return None
    if not parent_engine.raw_bars:
        return None
    if not child_engine.seg_list:
        return None
    cfg = config or parent_engine.config or ChanConfig()
    items, stats = _map_child_segs(parent_engine, child_engine)
    if not items:
        return None
    rec_bis: List[RecursiveBi] = [
        _make_recursive_bi(i, seg, it["b_idx"], it["e_idx"], parent_engine)
        for i, it in enumerate(items)
        for seg in [it["segs"][-1]]
    ]
    # 合并段的方向/确认状态由区间整体决定（合并后的端点取最后一段端点）
    for i, it in enumerate(items):
        rec_bis[i].is_sure = bool(it["is_sure"])
    hybrid_bis, splice = _splice_with_parent_bis(parent_engine, rec_bis)
    if not hybrid_bis:
        return None
    eng = _build_structure_on_bis(parent_engine, hybrid_bis, cfg)

    p_raws = parent_engine.raw_bars
    first_bar = splice.get("recursive_first_bar", 0)
    last_bar = splice.get("recursive_last_bar", len(p_raws) - 1)
    total = len(p_raws)
    rec_bars = max(1, int(last_bar - first_bar + 1))
    fallback_bars = max(0, int(splice.get("prefix_bars", 0)) + int(splice.get("tail_bars", 0)))
    rec_ratio = round(rec_bars / total, 4) if total else 0.0
    self_ratio = round(fallback_bars / total, 4) if total else 0.0
    fallback_bis = int(splice.get("fallback_bis", 0))
    rec_bi_count = int(splice.get("recursive_bis", 0))
    total_bis = max(1, len(eng.bi_list))
    child_segs = list(child_engine.seg_list or [])
    child_first = child_segs[0].begin_raw.dt if child_segs else None
    child_last = child_segs[-1].end_raw.dt if child_segs else None
    info: Dict[str, Any] = {
        "parent_freq": parent_engine.freq.label,
        "parent_code": _freq_code(parent_engine.freq),
        "child_freq": child_engine.freq.label,
        "child_code": _freq_code(child_engine.freq),
        "recursive": True,
        "construction": "递归构造：次级别线段→父级笔→父级线段→父级中枢/买卖点",
        "source": f"recursive:{_freq_code(child_engine.freq)}→{_freq_code(parent_engine.freq)}",
        "child_seg_total": stats["child_seg_total"],
        "collapsed_child_segs": stats["collapsed"],
        "merged_same_dir": stats["merged_same_dir"],
        "mapped_child_segs": stats["mapped"],
        "bi_count": len(eng.bi_list),
        "sure_bi_count": len(eng.finished_bis),
        "seg_count": len(eng.seg_list),
        "segseg_count": len(eng.segseg_list),
        "zs_count": len(eng.zs_list),
        "valid_zs_count": len(eng.valid_zs_list),
        "segzs_count": len(eng.segzs_list),
        "bsp_count": len(eng.bs_points),
        "seg_bsp_count": len(eng.seg_bs_points),
        "splice": splice,
        "influence": {
            "child_used": True,
            "child_freq": child_engine.freq.label,
            "child_bar_count": len(child_engine.raw_bars),
            "child_seg_total": stats["child_seg_total"],
            "mapped_child_segs": stats["mapped"],
            "recursive_bars": rec_bars,
            "recursive_bar_ratio": rec_ratio,
            "recursive_bis": rec_bi_count,
            "recursive_bi_ratio": round(rec_bi_count / total_bis, 4) if total_bis else 0.0,
            "fallback_bis": fallback_bis,
            "fallback_bi_ratio": round(fallback_bis / total_bis, 4) if total_bis else 0.0,
            "boundary_bis_replaced": int(splice.get("cross_boundary_bis", 0)),
        },
        "coverage": {
            "bars_total": total,
            "recursive_first_bar": int(first_bar),
            "recursive_last_bar": int(last_bar),
            "recursive_bars": rec_bars,
            "recursive_ratio": rec_ratio,
            "prefix_bars": int(splice.get("prefix_bars", 0)),
            "tail_bars": int(splice.get("tail_bars", 0)),
            "fallback_bars": fallback_bars,
            "parent_self_ratio": self_ratio,
            "parent_covered_ratio": 1.0,
            "full_history_preserved": True,
            "coverage_scope": "full-parent-history: parent-independent fallback outside child coverage + child-recursive inside",
            "start_dt": format_dt(p_raws[first_bar].dt, not parent_engine.freq.is_intraday) if p_raws else "",
            "end_dt": format_dt(p_raws[last_bar].dt, not parent_engine.freq.is_intraday) if p_raws else "",
            "child_start_dt": format_dt(child_first, not child_engine.freq.is_intraday) if child_first is not None else "",
            "child_end_dt": format_dt(child_last, not child_engine.freq.is_intraday) if child_last is not None else "",
            "child_bar_count": len(child_engine.raw_bars),
            "parent_bar_count": total,
            "recursive_bi_count": rec_bi_count,
            "fallback_bi_count": fallback_bis,
            "recursive_bi_ratio": round(rec_bi_count / total_bis, 4) if total_bis else 0.0,
            "fallback_bi_ratio": round(fallback_bis / total_bis, 4) if total_bis else 0.0,
            "cross_boundary_bis": int(splice.get("cross_boundary_bis", 0)),
        },
    }
    return RecursiveLevel(
        parent_freq=parent_engine.freq,
        child_freq=child_engine.freq,
        engine=eng,
        info=info,
        config=cfg,
    )


def build_recursive_chain(
    engines: Mapping[Freq | str, ChanEngine],
    config: Optional[ChanConfig] = None,
) -> RecursiveChain:
    """按相邻递归阶梯 ``CHILD_FREQ_MAP`` 自低向高递归构造父级别结构。

    阶梯：1m→5m→15m→30m→60m→日线→周线→月线。
    ``engines`` 可传任意级别子集（例如 web 的六级别 {M1,M5,M15,M30,M60,D}）。
    只有父/子引擎均存在且次级别已有线段时才会构造对应父级别；否则记入 ``skipped``。
    显式构造第61/89课示例口径（如日线←30分钟）请直接调用 ``build_recursive_level``。
    """
    eng_map: Dict[Freq, ChanEngine] = {}
    for k, v in (engines or {}).items():
        if v is None:
            continue
        try:
            f = Freq.parse(k)
        except Exception:
            continue
        eng_map[f] = v
    chain = RecursiveChain(engines=dict(eng_map), config=config)
    if not eng_map:
        return chain
    for parent in RECURSIVE_LADDER:
        if parent not in eng_map:
            continue
        child = RECURSIVE_PARENT.get(parent)
        if child is None or child == parent or child not in eng_map:
            # 兼容旧调用/子集数据：相邻次级别缺失时，回退到已提供级别中低于父级的
            # 最高级别（如仅传 {5m,30m,1d} 时按 30m←5m、1d←30m 构造），相邻阶梯齐全时优先相邻。
            lower_avail = [f for f in eng_map if f.seconds < parent.seconds]
            if lower_avail:
                child = max(lower_avail, key=lambda f: f.seconds)
            else:
                if child is not None and child != parent:
                    chain.skipped[_freq_code(parent)] = f"缺少次级别 {_freq_code(child)} 的K线/引擎"
                continue
        if child is None or child == parent:
            continue
        if child not in eng_map:
            chain.skipped[_freq_code(parent)] = f"缺少次级别 {_freq_code(child)} 的K线/引擎"
            continue
        # 次级别优先使用链中已递归构造的引擎（保证 1m→5m→15m→30m→60m→日→周→月 的逐级递归传递）
        child_engine = chain.levels[child].engine if child in chain.levels else eng_map[child]
        parent_engine = eng_map[parent]
        if not child_engine.seg_list:
            chain.skipped[_freq_code(parent)] = f"次级别 {_freq_code(child)} 无有效线段"
            continue
        try:
            level = build_recursive_level(parent_engine, child_engine, config=config)
        except Exception as exc:  # 递归构造为增强项：单级失败不应拖垮主分析
            chain.skipped[_freq_code(parent)] = f"递归构造失败: {exc}"
            continue
        if level is None:
            chain.skipped[_freq_code(parent)] = "映射后无有效父级笔"
            continue
        chain.levels[parent] = level
        chain.order.append(parent)
    return chain


# ---------------------------------------------------------------------------
# 报告/摘要（analyzer、formatter、web 共用）
# ---------------------------------------------------------------------------


def summarize_chain(chain: Optional[RecursiveChain]) -> str:
    if chain is None or not chain.levels:
        return "递归构造链不可用（缺少次级别数据或次级别无有效线段），父级别暂按独立构造。"
    parts: List[str] = []
    for p in chain.order:
        lvl = chain.levels[p]
        cov = lvl.info.get("coverage", {})
        ratio = float(cov.get("recursive_ratio", 0.0) or 0.0) * 100.0
        self_ratio = float(cov.get("parent_self_ratio", 0.0) or 0.0) * 100.0
        splice = lvl.info.get("splice", {})
        parts.append(
            f"{lvl.info['child_freq']}→{lvl.info['parent_freq']}：父级全历史{int(cov.get('bars_total', 0))}根保留"
            f"（自身回退{self_ratio:.1f}% + 子级递归覆盖{ratio:.1f}%，递归{cov.get('recursive_bars', 0)}根/回退{cov.get('fallback_bars', 0)}根；"
            f"递归笔{splice.get('recursive_bis', 0)}、回退笔{splice.get('prefix_bis', 0)}+{splice.get('tail_bis', 0)}）"
            f"→{lvl.info.get('bi_count', 0)}笔/{lvl.info.get('seg_count', 0)}段/{lvl.info.get('valid_zs_count', 0)}中枢"
        )
    text = "；".join(parts)
    if chain.skipped:
        text += "；未构造：" + "，".join(f"{k}({v})" for k, v in chain.skipped.items())
    return text + "。"


def build_recursive_report(
    chain: Optional[RecursiveChain],
    base_level: Optional[RecursiveLevel] = None,
    base_freq: Optional[Freq] = None,
    base_engine: Optional[ChanEngine] = None,
    base_raw_bars: Optional[Sequence[RawBar]] = None,
) -> Dict[str, Any]:
    """构造写入 ``AnalysisReport.recursive`` 的纯 JSON 摘要。"""
    out: Dict[str, Any] = {
        "available": False,
        "mode": "independent",
        "summary": "",
        "ladder": [],
        "base": None,
        "levels": [],
        "skipped": {},
        "note": "",
    }
    levels: List[Dict[str, Any]] = []
    if chain is not None:
        for p in chain.order:
            levels.append(dict(chain.levels[p].info))
    out["levels"] = levels
    out["skipped"] = dict(chain.skipped) if chain is not None else {}
    base_info: Optional[Dict[str, Any]] = None
    if base_level is not None:
        base_info = dict(base_level.info)
    elif chain is not None and base_freq is not None and base_freq in chain.levels:
        base_info = dict(chain.levels[base_freq].info)
    out["base"] = base_info
    out["available"] = bool(base_info or levels)
    if base_info is not None:
        out["mode"] = "recursive" if base_info.get("recursive") else "independent"
    elif levels:
        out["mode"] = "higher-only"
    # 基础级别覆盖口径（父级全历史保留：子级递归段 + 父级自身回退段）
    if base_info is not None:
        cov = base_info.get("coverage", {})
        ratio = float(cov.get("recursive_ratio", 0.0) or 0.0) * 100.0
        self_ratio = float(cov.get("parent_self_ratio", 0.0) or 0.0) * 100.0
        splice = base_info.get("splice", {})
        out["summary"] = (
            f"基础级别{base_info.get('parent_freq', '')}由{base_info.get('child_freq', '')}线段递归构造："
            f"父级全历史{cov.get('bars_total', 0)}根保留（自身回退{self_ratio:.1f}% + 子级递归覆盖{ratio:.1f}%，"
            f"递归{cov.get('recursive_bars', 0)}根/{cov.get('start_dt', '')}~{cov.get('end_dt', '')}，回退{cov.get('fallback_bars', 0)}根），"
            f"递归笔{splice.get('recursive_bis', 0)}、前段回退笔{splice.get('prefix_bis', 0)}、尾段回退笔{splice.get('tail_bis', 0)}；"
            f"父级结构：{base_info.get('bi_count', 0)}笔/{base_info.get('seg_count', 0)}段/{base_info.get('valid_zs_count', 0)}中枢"
        )
        out["note"] = (
            "父级全历史K线一律保留；子级数据覆盖区间内，父级笔/线段/中枢/买卖点由次级别线段递归构造"
            "（子级已有数据影响并参与父级判断）；子级未覆盖的父级前段/尾段由父级自身独立笔回退，"
            "并与递归段共同参与父级线段/中枢/买卖点构造。各周期按翻页可得历史取全量，"
            "递归阶梯为 1m←5m←15m←30m←60m←1d←1w←1M（相邻级别）。"
        )
    if levels:
        out["ladder"] = [
            {
                "parent_freq": x.get("parent_freq", ""),
                "parent_code": x.get("parent_code", ""),
                "child_freq": x.get("child_freq", ""),
                "child_code": x.get("child_code", ""),
                "recursive": bool(x.get("recursive", False)),
                "bi_count": x.get("bi_count", 0),
                "seg_count": x.get("seg_count", 0),
                "zs_count": x.get("valid_zs_count", 0),
                "coverage": x.get("coverage", {}),
                "influence": x.get("influence", {}),
                "splice": {
                    "recursive_bis": x.get("splice", {}).get("recursive_bis", 0),
                    "prefix_bis": x.get("splice", {}).get("prefix_bis", 0),
                    "tail_bis": x.get("splice", {}).get("tail_bis", 0),
                    "fallback_bis": x.get("splice", {}).get("fallback_bis", 0),
                    "cross_boundary_bis": x.get("splice", {}).get("cross_boundary_bis", 0),
                },
            }
            for x in levels
        ]
    out["summary"] = out["summary"] or summarize_chain(chain)
    return out


__all__ = [
    "MIN_CHILD_SEGS",
    "RECURSIVE_LADDER",
    "RECURSIVE_PARENT",
    "RecursiveBi",
    "RecursiveChain",
    "RecursiveLevel",
    "build_recursive_chain",
    "build_recursive_level",
    "build_recursive_report",
    "summarize_chain",
]
