from __future__ import annotations

import math
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from ..config import BSPointConfig, ChanConfig
from .enums import (
    BiFxCheck,
    BspType,
    Direction,
    Freq,
    FxPower,
    FxType,
    KlineDir,
    LeftSegMethod,
    SegAlgo,
    SegType,
    TrendLineSide,
    ZsAlgo,
    ZsCombineMode,
)
from .indicators import IndicatorSuite
from .models import (
    Bi,
    BSPoint,
    EigenElement,
    EigenFX,
    FakeBi,
    FX,
    GapInfo,
    MergedBar,
    RawBar,
    Seg,
    TrendLine,
    UnfinishedBi,
    ZS,
)


def _has_overlap(l1: float, h1: float, l2: float, h2: float, equal: bool = False) -> bool:
    return (h2 >= l1 and h1 >= l2) if equal else (h2 > l1 and h1 > l2)


def _test_combine(
    h1: float,
    l1: float,
    h2: float,
    l2: float,
    exclude_included: bool = False,
    allow_top_equal: Optional[int] = None,
) -> KlineDir:
    if h1 >= h2 and l1 <= l2:
        return KlineDir.COMBINE
    if h1 <= h2 and l1 >= l2:
        if allow_top_equal == 1 and h1 == h2 and l1 > l2:
            return KlineDir.DOWN
        if allow_top_equal == -1 and l1 == l2 and h1 < h2:
            return KlineDir.UP
        return KlineDir.INCLUDED if exclude_included else KlineDir.COMBINE
    if h1 > h2 and l1 > l2:
        return KlineDir.DOWN
    if h1 < h2 and l1 < l2:
        return KlineDir.UP
    return KlineDir.COMBINE


def _build_fx(idx: int, k1: MergedBar, k2: MergedBar, k3: MergedBar, mark: FxType) -> FX:
    """Construct FX enriched with czsc power_str & has_zs.

    Power grading follows 第82课《分型结构的心理因素》:
    - 顶分型最强：第三根K线跌破第一根K线底（自然收在第一根区间一半之下）；
    - 顶分型力度较大：第二根长上影/长阴，且第三根收盘不能站上第二根区间一半（或直接跌破第二根底）；
    - 其余为弱分型（易成中继）。底分型反之。
    """
    price = k2.high if mark == FxType.TOP else k2.low
    k3_close = k3.last_raw.close
    half2 = (k2.high + k2.low) * 0.5
    syn_body = abs(k2.syn_close - k2.syn_open)
    upper_shadow = k2.high - max(k2.syn_open, k2.syn_close)
    lower_shadow = min(k2.syn_open, k2.syn_close) - k2.low
    k2_long_upper = upper_shadow > max(syn_body, 1e-12) or k2.syn_close < k2.syn_open
    k2_long_lower = lower_shadow > max(syn_body, 1e-12) or k2.syn_close > k2.syn_open
    if mark == FxType.BOTTOM:
        if k3_close > k1.high:
            power = FxPower.STRONG
            reason = "第三根收盘升破第一根K线最高点，底分型最强"
        elif (k3_close > half2 and k2_long_lower) or k3_close > k2.high:
            power = FxPower.MEDIUM
            reason = "第三根收盘站上第二根K线区间一半且第二根长下影/长阳，底分型力度较大"
        else:
            power = FxPower.WEAK
            reason = "第三根未能站上第二根K线区间一半，底分型力度弱（易成中继）"
    else:
        if k3_close < k1.low:
            power = FxPower.STRONG
            reason = "第三根收盘跌破第一根K线最低点，顶分型最强"
        elif (k3_close < half2 and k2_long_upper) or k3_close < k2.low:
            power = FxPower.MEDIUM
            reason = "第三根收盘未站上第二根K线区间一半且第二根长上影/长阴，顶分型力度较大"
        else:
            power = FxPower.WEAK
            reason = "第三根未跌破第一根K线区间，顶分型力度弱（易成中继）"
    has_ov = min(k1.high, k2.high, k3.high) >= max(k1.low, k2.low, k3.low)
    if has_ov:
        reason += "；含包含关系(多空犹豫)"
    vol = k1.volume + k2.volume + k3.volume
    return FX(
        idx=idx,
        mark=mark,
        dt=k2.dt_peak,
        price=price,
        high=k2.high,
        low=k2.low,
        power=power,
        has_overlap=has_ov,
        power_volume=vol,
        elements=(k1, k2, k3),
        center_bar=k2,
        power_reason=reason,
    )


def create_fake_bis(fxs: Sequence[FX]) -> List[FakeBi]:
    """Construct internal sub-strokes from alternating fractals (from czsc create_fake_bis)."""
    if len(fxs) < 2:
        return []
    seq = list(fxs[:-1]) if len(fxs) % 2 == 1 else list(fxs)
    out: List[FakeBi] = []
    for f1, f2 in zip(seq, seq[1:]):
        if f1.mark == f2.mark:
            continue
        if f1.mark == FxType.BOTTOM and f2.mark == FxType.TOP:
            out.append(
                FakeBi(
                    direction=Direction.UP,
                    sdt=f1.dt,
                    edt=f2.dt,
                    high=f2.high,
                    low=f1.low,
                    power_price=max(0.0, f2.high - f1.low),
                )
            )
        elif f1.mark == FxType.TOP and f2.mark == FxType.BOTTOM:
            out.append(
                FakeBi(
                    direction=Direction.DOWN,
                    sdt=f1.dt,
                    edt=f2.dt,
                    high=f1.high,
                    low=f2.low,
                    power_price=max(0.0, f1.high - f2.low),
                )
            )
    return out


def normalize_alternating_fxs(fxs: Sequence[FX]) -> List[FX]:
    """Keep the more extreme fractal when consecutive marks match (fixes czsc check_fxs bug)."""
    out: List[FX] = []
    for fx in fxs:
        if fx.mark == FxType.UNKNOWN:
            continue
        if not out:
            out.append(fx)
            continue
        last = out[-1]
        if fx.mark == last.mark:
            if (fx.mark == FxType.TOP and fx.high >= last.high) or (
                fx.mark == FxType.BOTTOM and fx.low <= last.low
            ):
                out[-1] = fx
        else:
            out.append(fx)
    return out


def check_gap_info(bars: Sequence[RawBar]) -> List[GapInfo]:
    """Detect upward/downward price gaps and cover status (from czsc check_gap_info)."""
    if len(bars) < 2:
        return []
    gaps: List[GapInfo] = []
    n = len(bars)
    for i in range(1, n):
        b1, b2 = bars[i - 1], bars[i]
        if b1.high < b2.low:
            covered = False
            cover_dt = None
            for j in range(i + 1, n):
                if bars[j].low < b1.high:
                    covered = True
                    cover_dt = bars[j].dt
                    break
            delta = (b2.low / b1.high - 1.0) if b1.high > 0 else 0.0
            gaps.append(GapInfo("up", b2.dt, b2.idx, b1.high, b2.low, delta, covered, cover_dt))
        elif b1.low > b2.high:
            covered = False
            cover_dt = None
            for j in range(i + 1, n):
                if bars[j].high > b1.low:
                    covered = True
                    cover_dt = bars[j].dt
                    break
            delta = (b1.low / b2.high - 1.0) if b2.high > 0 else 0.0
            gaps.append(GapInfo("down", b2.dt, b2.idx, b2.high, b1.low, delta, covered, cover_dt))
    return gaps


# ---- TrendLine (ported from chan.py Math/TrendLine.py) ----


def _compute_trend_line(lines: Sequence[Any], side: TrendLineSide) -> Optional[TrendLine]:
    if len(lines) < 3:
        return None
    if side == TrendLineSide.INSIDE:
        pts = [(ln.begin_raw.idx, ln.begin_val) for ln in lines[-1::-2]]
    else:
        pts = [(ln.end_raw.idx, ln.end_val) for ln in lines[-1::-2]]
    if len(pts) < 2:
        return None

    direction = lines[-1].direction
    best_line: Optional[TrendLine] = None
    best_dis = float("inf")
    cur_pts = list(pts)

    while len(cur_pts) > 1:
        p0x, p0y = cur_pts[0]
        if side == TrendLineSide.INSIDE:
            peak_slope = 0.0
        elif direction == Direction.UP:
            peak_slope = float("inf")
        else:
            peak_slope = float("-inf")
        next_idx = 1
        found = False
        for i, (px, py) in enumerate(cur_pts[1:], start=1):
            if p0x == px:
                continue
            slp = (p0y - py) / (p0x - px)
            if (direction == Direction.UP and slp < 0) or (direction == Direction.DOWN and slp > 0):
                continue
            if side == TrendLineSide.INSIDE:
                if (direction == Direction.UP and slp > peak_slope) or (
                    direction == Direction.DOWN and slp < peak_slope
                ):
                    peak_slope = slp
                    next_idx = i
                    found = True
            else:
                if (direction == Direction.UP and slp < peak_slope) or (
                    direction == Direction.DOWN and slp > peak_slope
                ):
                    peak_slope = slp
                    next_idx = i
                    found = True
        if not found or not math.isfinite(peak_slope):
            break
        tl = TrendLine(side=side, anchor_x=p0x, anchor_y=p0y, slope=peak_slope)
        denom = math.sqrt(peak_slope * peak_slope + 1.0)
        dis = sum(abs(peak_slope * x - y + p0y - peak_slope * p0x) / denom for x, y in pts)
        if dis < best_dis:
            best_dis = dis
            best_line = tl
        cur_pts = cur_pts[next_idx:]

    return best_line


# ---- Characteristic-Sequence Segment Builder (ported from chan.py Seg/) ----


def _make_eigen_ele(item: Any, kdir: KlineDir) -> EigenElement:
    return EigenElement(dir=kdir, items=[item], high=item.high, low=item.low)


def _eigen_try_add(ele: EigenElement, item: Any, exclude_included: bool = False, allow_top_equal: Optional[int] = None) -> KlineDir:
    d = _test_combine(ele.high, ele.low, item.high, item.low, exclude_included=exclude_included, allow_top_equal=allow_top_equal)
    if d == KlineDir.COMBINE:
        ele.items.append(item)
        if ele.dir == KlineDir.UP:
            if item.high != item.low or item.high != ele.high:
                ele.high = max(ele.high, item.high)
                ele.low = max(ele.low, item.low)
        else:
            if item.high != item.low or item.low != ele.low:
                ele.high = min(ele.high, item.high)
                ele.low = min(ele.low, item.low)
    return d


def _eigen_update_fx(e0: EigenElement, e1: EigenElement, e2: EigenElement, exclude_included: bool, allow_top_equal: Optional[int]) -> None:
    if exclude_included:
        if e0.high < e1.high and e2.high <= e1.high and e2.low < e1.low:
            if allow_top_equal == 1 or e2.high < e1.high:
                e1.fx = FxType.TOP
        elif e2.high > e1.high and e0.low > e1.low and e2.low >= e1.low:
            if allow_top_equal == -1 or e2.low > e1.low:
                e1.fx = FxType.BOTTOM
    elif e0.high < e1.high and e2.high < e1.high and e0.low < e1.low and e2.low < e1.low:
        e1.fx = FxType.TOP
    elif e0.high > e1.high and e2.high > e1.high and e0.low > e1.low and e2.low > e1.low:
        e1.fx = FxType.BOTTOM

    if (e1.fx == FxType.TOP and e0.high < e1.low) or (e1.fx == FxType.BOTTOM and e0.low > e1.high):
        e1.gap = True


def _eigen_peak_line_idx(e1: EigenElement) -> int:
    is_up_items = e1.items[0].is_up
    if is_up_items:
        target = e1.low
        for it in reversed(e1.items):
            if it.low == target:
                return it.idx - 1
    else:
        target = e1.high
        for it in reversed(e1.items):
            if it.high == target:
                return it.idx - 1
    return e1.items[0].idx - 1


class _EigenFXTracker:
    def __init__(self, seg_dir: Direction, exclude_included: bool = True) -> None:
        self.dir = seg_dir
        self.exclude_included = exclude_included
        self.kl_dir = KlineDir.UP if seg_dir == Direction.UP else KlineDir.DOWN
        self.ele: List[Optional[EigenElement]] = [None, None, None]
        self.lst: List[Any] = []
        self.last_evidence: Any = None
        self.last_evidence_sure: bool = False
        self.actual_break_flag: bool = True

    @property
    def is_up(self) -> bool:
        return self.dir == Direction.UP

    @property
    def is_down(self) -> bool:
        return self.dir == Direction.DOWN

    def clear(self) -> None:
        self.ele = [None, None, None]
        self.lst = []
        self.actual_break_flag = True

    def reset(self) -> bool:
        tmp = list(self.lst[1:])
        if self.exclude_included:
            self.clear()
            for item in tmp:
                if self.add(item):
                    return True
        else:
            assert self.ele[1] is not None
            e2_begin = self.ele[1].items[0].idx
            self.ele = [self.ele[1], self.ele[2], None]
            self.lst = [x for x in tmp if x.idx >= e2_begin]
        return False

    def add(self, item: Any) -> bool:
        self.lst.append(item)
        if self.ele[0] is None:
            self.ele[0] = _make_eigen_ele(item, self.kl_dir)
            return False
        if self.ele[1] is None:
            assert self.ele[0] is not None
            cd = _eigen_try_add(self.ele[0], item, exclude_included=self.exclude_included)
            if cd != KlineDir.COMBINE:
                self.ele[1] = _make_eigen_ele(item, self.kl_dir)
                if (self.is_up and self.ele[1].high < self.ele[0].high) or (
                    self.is_down and self.ele[1].low > self.ele[0].low
                ):
                    return self.reset()
            return False
        if self.ele[2] is None:
            assert self.ele[0] is not None and self.ele[1] is not None
            self.last_evidence = item
            self.last_evidence_sure = getattr(item, "used_to_be_sure", True) or item.is_sure
            allow_eq = (1 if item.is_down else -1) if self.exclude_included else None
            cd = _eigen_try_add(self.ele[1], item, allow_top_equal=allow_eq)
            if cd == KlineDir.COMBINE:
                return False
            self.ele[2] = _make_eigen_ele(item, cd)
            if not self._actual_break():
                return self.reset()
            _eigen_update_fx(self.ele[0], self.ele[1], self.ele[2], self.exclude_included, allow_eq)
            is_fx = (self.is_up and self.ele[1].fx == FxType.TOP) or (
                self.is_down and self.ele[1].fx == FxType.BOTTOM
            )
            return True if is_fx else self.reset()
        return False

    def _actual_break(self) -> bool:
        if not self.exclude_included:
            return True
        e1, e2 = self.ele[1], self.ele[2]
        assert e1 is not None and e2 is not None
        if (self.is_up and e2.low < e1.items[-1].low) or (self.is_down and e2.high > e1.items[-1].high):
            return True
        ele2_line = e2.items[0]
        idx = ele2_line.idx
        nxt2 = getattr(ele2_line, "_next2", None)
        nxt1 = getattr(ele2_line, "_next1", None)
        if nxt1 is not None and nxt2 is not None:
            if ele2_line.is_down:
                if nxt2.low < ele2_line.low:
                    self.last_evidence = nxt2
                    self.last_evidence_sure = getattr(nxt2, "used_to_be_sure", True) or nxt2.is_sure
                    return True
                if not (getattr(nxt2, "used_to_be_sure", True) or nxt2.is_sure) or getattr(nxt2, "_next1", None) is None:
                    self.actual_break_flag = False
                    return True
            else:
                if nxt2.high > ele2_line.high:
                    self.last_evidence = nxt2
                    self.last_evidence_sure = getattr(nxt2, "used_to_be_sure", True) or nxt2.is_sure
                    return True
                if not (getattr(nxt2, "used_to_be_sure", True) or nxt2.is_sure) or getattr(nxt2, "_next1", None) is None:
                    self.actual_break_flag = False
                    return True
        elif nxt1 is not None:
            if (self.is_up and nxt1.high > e1.high) or (self.is_down and nxt1.low < e1.low):
                return False
            self.actual_break_flag = False
            return True
        else:
            self.actual_break_flag = False
            return True
        return False

    def peak_idx(self) -> int:
        assert self.ele[1] is not None
        return _eigen_peak_line_idx(self.ele[1])

    def all_sure(self) -> bool:
        if self.last_evidence is None:
            return False
        return all(getattr(x, "used_to_be_sure", True) or x.is_sure for x in self.lst) and self.last_evidence_sure

    def can_be_end(self, lines: Sequence[Any]) -> Optional[bool]:
        assert self.ele[1] is not None
        if self.ele[1].gap:
            end_idx = self.peak_idx()
            begin_idx = end_idx + 2
            if begin_idx >= len(lines):
                return None
            return self._find_revert_fx(lines, begin_idx)
        if not self.actual_break_flag:
            return None
        return True

    def _find_revert_fx(self, lines: Sequence[Any], begin_idx: int) -> Optional[bool]:
        first_dir = lines[begin_idx].direction
        rev_fx = _EigenFXTracker(first_dir.opposite(), exclude_included=True)
        for ln in lines[begin_idx::2]:
            if rev_fx.add(ln):
                while True:
                    res = rev_fx.can_be_end(lines)
                    if not rev_fx.actual_break_flag:
                        res = None
                    if res in (True, None):
                        if rev_fx.ele[2] is not None:
                            self.last_evidence = rev_fx.ele[2].items[-1]
                            if res is True:
                                self.last_evidence_sure = (
                                    (getattr(self.last_evidence, "used_to_be_sure", True) or self.last_evidence.is_sure)
                                    and rev_fx.last_evidence_sure
                                )
                        return res
                    if not rev_fx.reset():
                        break
        return None

    def to_model(self) -> Optional[EigenFX]:
        if any(e is None for e in self.ele):
            return None
        e0, e1, e2 = self.ele[0], self.ele[1], self.ele[2]
        assert e0 is not None and e1 is not None and e2 is not None
        return EigenFX(seg_dir=self.dir, elements=(e0, e1, e2), gap=e1.gap, fx_type=e1.fx)


def _find_peak_line(lines: Sequence[Any], is_high: bool) -> Optional[Any]:
    peak_val = float("-inf") if is_high else float("inf")
    peak_ln = None
    for ln in lines:
        ok_dir = (is_high and ln.is_up) or (not is_high and ln.is_down)
        if not ok_dir:
            continue
        val = ln.end_val
        if (is_high and val >= peak_val) or (not is_high and val <= peak_val):
            pre2 = getattr(ln, "_pre2", None)
            if pre2 is not None:
                if (is_high and pre2.end_val > val) or (not is_high and pre2.end_val < val):
                    continue
            peak_val = val
            peak_ln = ln
    return peak_ln


def _link_lines(lines: Sequence[Any]) -> None:
    n = len(lines)
    for i, ln in enumerate(lines):
        ln._pre1 = lines[i - 1] if i >= 1 else None
        ln._pre2 = lines[i - 2] if i >= 2 else None
        ln._next1 = lines[i + 1] if i + 1 < n else None
        ln._next2 = lines[i + 2] if i + 2 < n else None


def build_segments(
    lines: Sequence[Any],
    seg_algo: SegAlgo = SegAlgo.CHAN,
    left_method: LeftSegMethod = LeftSegMethod.PEAK,
) -> List[Seg]:
    """Build segments (chan.py SegListChan / SegListDef / SegListDYH) and attach TrendLines."""
    if not lines:
        return []
    _link_lines(lines)
    segs: List[Seg] = []

    def _add_seg(
        end_idx: int,
        is_sure: bool = True,
        seg_dir: Optional[Direction] = None,
        split_first: bool = True,
        reason: str = "normal",
        eigen: Optional[EigenFX] = None,
    ) -> bool:
        if len(segs) == 0 and split_first and end_idx >= 3:
            pk = _find_peak_line(list(reversed(lines[: end_idx - 2])), lines[end_idx].is_down)
            if pk is not None and (
                (pk.is_down and (pk.low < lines[0].low or pk.idx == 0))
                or (pk.is_up and (pk.high > lines[0].high or pk.idx == 0))
            ):
                _add_seg(pk.idx, is_sure=False, seg_dir=pk.direction, split_first=False, reason="split_first_1st")
                _add_seg(end_idx, is_sure=False, seg_dir=seg_dir, split_first=False, reason="split_first_2nd", eigen=eigen)
                return True

        start_idx = 0 if not segs else segs[-1].end_line.idx + 1
        if start_idx >= len(lines) or end_idx >= len(lines) or end_idx < start_idx:
            return False
        s_line = lines[start_idx]
        e_line = lines[end_idx]
        direction = e_line.direction if seg_dir is None else seg_dir
        sure = is_sure and (end_idx - start_idx >= 2)
        if sure:
            if direction == Direction.DOWN and s_line.begin_val < e_line.end_val:
                if not segs:
                    return False
                sure = False
            elif direction == Direction.UP and s_line.begin_val > e_line.end_val:
                if not segs:
                    return False
                sure = False
        sub_lines = list(lines[start_idx : end_idx + 1])
        seg = Seg(
            idx=len(segs),
            direction=direction,
            start_line=s_line,
            end_line=e_line,
            is_sure=sure,
            used_to_be_sure=sure,
            reason=reason,
            line_list=sub_lines,
            eigen_fx=eigen,
            support_tl=_compute_trend_line(sub_lines, TrendLineSide.INSIDE),
            resistance_tl=_compute_trend_line(sub_lines, TrendLineSide.OUTSIDE),
        )
        segs.append(seg)
        return True

    def _collect_left_as_seg() -> None:
        last_ln = lines[-1]
        last_end = segs[-1].end_line
        if last_end.idx + 1 >= len(lines):
            return
        if last_end.direction == last_ln.direction:
            if last_ln.idx - 1 > last_end.idx:
                _add_seg(last_ln.idx - 1, is_sure=False, reason="collect_left_1")
        else:
            _add_seg(last_ln.idx, is_sure=False, reason="collect_left_0")

    def _collect_left_peak() -> None:
        last_end = segs[-1].end_line
        if last_end.is_down:
            pk = _find_peak_line(lines[last_end.idx + 3 :], is_high=True)
            if pk is not None and pk.idx - last_end.idx >= 3:
                _add_seg(pk.idx, is_sure=False, seg_dir=Direction.UP, reason="collectleft_find_high")
                _collect_left_peak()
                return
        else:
            pk = _find_peak_line(lines[last_end.idx + 3 :], is_high=False)
            if pk is not None and pk.idx - last_end.idx >= 3:
                _add_seg(pk.idx, is_sure=False, seg_dir=Direction.DOWN, reason="collectleft_find_low")
                _collect_left_peak()
                return
        _collect_left_as_seg()

    def _collect_left() -> None:
        if not segs:
            if len(lines) < 3:
                return
            if left_method == LeftSegMethod.PEAK:
                mx = max(x.high for x in lines)
                mn = min(x.low for x in lines)
                if abs(mx - lines[0].begin_val) >= abs(mn - lines[0].begin_val):
                    pk = _find_peak_line(lines, is_high=True)
                    if pk is not None:
                        _add_seg(pk.idx, is_sure=False, seg_dir=Direction.UP, split_first=False, reason="0seg_high")
                else:
                    pk = _find_peak_line(lines, is_high=False)
                    if pk is not None:
                        _add_seg(pk.idx, is_sure=False, seg_dir=Direction.DOWN, split_first=False, reason="0seg_low")
                if segs:
                    _collect_left()
            else:
                d = Direction.UP if lines[-1].end_val >= lines[0].begin_val else Direction.DOWN
                _add_seg(lines[-1].idx, is_sure=False, seg_dir=d, split_first=False, reason="0seg_all")
            return

        # Re-run safeguard matching chan.py collect_left_seg loop
        for _ in range(12):
            last_ln = lines[-1]
            last_end = segs[-1].end_line
            if last_ln.idx - last_end.idx < 3:
                return
            if last_end.is_down and last_ln.end_val <= last_end.end_val:
                pk = _find_peak_line(lines[last_end.idx + 3 :], is_high=True)
                if pk is not None and _add_seg(pk.idx, is_sure=False, seg_dir=Direction.UP, reason="collectleft_high_force"):
                    continue
            elif last_end.is_up and last_ln.end_val >= last_end.end_val:
                pk = _find_peak_line(lines[last_end.idx + 3 :], is_high=False)
                if pk is not None and _add_seg(pk.idx, is_sure=False, seg_dir=Direction.DOWN, reason="collectleft_low_force"):
                    continue
            elif left_method == LeftSegMethod.ALL:
                _collect_left_as_seg()
            else:
                _collect_left_peak()
            if segs and not segs[-1].is_sure and lines[-1].idx - segs[-1].line_list[-1].idx > 2:
                segs.pop()
                continue
            break

    # Main sure-segment detection
    if seg_algo == SegAlgo.CHAN:
        def _cal_chan_sure(begin_idx: int) -> None:
            if begin_idx >= len(lines):
                return
            up_efx = _EigenFXTracker(Direction.UP)
            dn_efx = _EigenFXTracker(Direction.DOWN)
            last_dir: Optional[Direction] = None if not segs else segs[-1].direction
            for ln in lines[begin_idx:]:
                fx_found: Optional[_EigenFXTracker] = None
                if ln.is_down and last_dir != Direction.UP:
                    if up_efx.add(ln):
                        fx_found = up_efx
                elif ln.is_up and last_dir != Direction.DOWN:
                    if dn_efx.add(ln):
                        fx_found = dn_efx
                if not segs:
                    if up_efx.ele[1] is not None and ln.is_down:
                        last_dir = Direction.DOWN
                        dn_efx.clear()
                    elif dn_efx.ele[1] is not None and ln.is_up:
                        up_efx.clear()
                        last_dir = Direction.UP
                    if up_efx.ele[1] is None and last_dir == Direction.DOWN and ln.is_down:
                        last_dir = None
                    elif dn_efx.ele[1] is None and last_dir == Direction.UP and ln.is_up:
                        last_dir = None
                if fx_found is not None:
                    res = fx_found.can_be_end(lines)
                    end_idx = fx_found.peak_idx()
                    if res in (True, None):
                        if end_idx < 0 or end_idx >= len(lines):
                            return
                        is_true = res is not None
                        if not _add_seg(
                            end_idx,
                            is_sure=is_true and fx_found.all_sure(),
                            eigen=fx_found.to_model(),
                        ):
                            _cal_chan_sure(end_idx + 1)
                            return
                        if is_true:
                            _cal_chan_sure(end_idx + 1)
                    else:
                        next_start = fx_found.lst[1].idx if len(fx_found.lst) > 1 else begin_idx + 1
                        _cal_chan_sure(next_start)
                    return

        _cal_chan_sure(0)
    elif seg_algo == SegAlgo.BREAK:
        peak_ln = None
        for idx, ln in enumerate(lines):
            if idx < 2:
                continue
            if peak_ln is not None and (
                (ln.is_up and peak_ln.is_up and ln.high >= peak_ln.high)
                or (ln.is_down and peak_ln.is_down and ln.low <= peak_ln.low)
            ):
                peak_ln = ln
                continue
            pre2 = lines[idx - 2]
            if (ln.is_up and ln.high > pre2.high) or (ln.is_down and ln.low < pre2.low):
                if peak_ln is None:
                    if not segs or ln.direction != segs[-1].direction:
                        peak_ln = ln
                elif peak_ln.direction != ln.direction and ln.idx - peak_ln.idx > 2:
                    _add_seg(peak_ln.idx, is_sure=True)
                    peak_ln = ln
        if peak_ln is not None:
            _add_seg(peak_ln.idx, is_sure=False)
    else:  # SegAlgo.DYH ("1+1")
        next_begin = lines[0]
        for idx, ln in enumerate(lines):
            if idx < 2 or idx + 2 >= len(lines):
                continue
            if segs and ln.direction != segs[-1].end_line.direction:
                continue
            if ln.is_down and lines[idx - 1].high < next_begin.low:
                continue
            if ln.is_up and lines[idx - 1].low > next_begin.high:
                continue
            pre2, nxt2 = lines[idx - 2], lines[idx + 2]
            s1 = (
                (ln.is_down and ln.low > pre2.low and nxt2.high < ln.high and nxt2.low < ln.low)
                or (ln.is_up and ln.high < pre2.high and nxt2.low > ln.low and nxt2.high > ln.high)
            )
            s2 = (
                (ln.is_down and ln.low < pre2.low and nxt2.high < ln.high and nxt2.low < pre2.low)
                or (ln.is_up and ln.high > pre2.high and nxt2.low > ln.low and nxt2.high > pre2.high)
            )
            if (not segs or ln.idx - segs[-1].end_line.idx >= 4) and (s1 or s2):
                _add_seg(idx - 1, is_sure=True)
                next_begin = ln

    _collect_left()

    # Assign seg_idx back onto lines & rebuild clean sequential links
    for seg in segs:
        for ln in seg.line_list:
            ln.seg_idx = seg.idx
    return segs


# ---- Pivot (ZS) Builder (ported from chan.py ZS/ZSList.py) ----


def _make_zs(idx: int, lst: List[Any], is_sure: bool, is_seg_zs: bool) -> ZS:
    zd = max(x.low for x in lst)
    zg = min(x.high for x in lst)
    dd = min(x.low for x in lst)
    gg = max(x.high for x in lst)
    return ZS(
        idx=idx,
        zd=zd,
        zg=zg,
        dd=dd,
        gg=gg,
        begin_line=lst[0],
        end_line=lst[-1],
        is_sure=is_sure,
        is_seg_zs=is_seg_zs,
        lines=list(lst),
    )


def _copy_zs(z: ZS) -> ZS:
    return ZS(
        idx=z.idx,
        zd=z.zd,
        zg=z.zg,
        dd=z.dd,
        gg=z.gg,
        begin_line=z.begin_line,
        end_line=z.end_line,
        is_sure=z.is_sure,
        is_seg_zs=z.is_seg_zs,
        lines=list(z.lines),
        line_in=z.line_in,
        line_out=z.line_out,
        seg_idx=z.seg_idx,
    )


def _combine_zs(z1: ZS, z2: ZS, mode: ZsCombineMode) -> bool:
    if z2.is_one_bi_zs:
        return False
    if z1.begin_line.seg_idx != z2.begin_line.seg_idx:
        return False
    if mode == ZsCombineMode.ZS:
        if not _has_overlap(z1.zd, z1.zg, z2.zd, z2.zg, equal=True):
            return False
    elif mode == ZsCombineMode.PEAK:
        if not _has_overlap(z1.dd, z1.gg, z2.dd, z2.gg, equal=False):
            return False
    else:
        raise ValueError(f"Unsupported zs_combine_mode: {mode}")

    if not z1.sub_zs_list:
        z1.sub_zs_list.append(_copy_zs(z1))
    z1.sub_zs_list.append(z2)
    z1.zd = min(z1.zd, z2.zd)
    z1.zg = max(z1.zg, z2.zg)
    z1.dd = min(z1.dd, z2.dd)
    z1.gg = max(z1.gg, z2.gg)
    z1.end_line = z2.end_line
    z1.lines.extend(x for x in z2.lines if x.idx > z1.lines[-1].idx)
    return True


def build_pivots(
    lines: Sequence[Any],
    segs: Sequence[Seg],
    zs_algo: ZsAlgo = ZsAlgo.NORMAL,
    need_combine: bool = True,
    combine_mode: ZsCombineMode = ZsCombineMode.ZS,
    one_bi_zs: bool = False,
    is_seg_zs: bool = False,
) -> List[ZS]:
    """Build pivots (normal/over_seg/auto) and bind line_in, line_out, and seg.zs_list."""
    zs_list: List[ZS] = []
    free_lst: List[Any] = []

    def _try_combine() -> None:
        if not need_combine:
            return
        while len(zs_list) >= 2 and _combine_zs(zs_list[-2], zs_list[-1], combine_mode):
            zs_list.pop()

    def _try_construct(lst: List[Any], is_sure: bool, algo_str: str) -> Optional[ZS]:
        if algo_str == "normal":
            if not one_bi_zs:
                if len(lst) < 2:
                    return None
                lst = lst[-2:]
        else:  # over_seg
            if len(lst) < 3:
                return None
            lst = lst[-3:]
            p_seg_idx = lst[0].seg_idx
            if p_seg_idx is not None and p_seg_idx < len(segs) and lst[0].direction == segs[p_seg_idx].direction:
                return None
        zg = min(x.high for x in lst)
        zd = max(x.low for x in lst)
        if zg > zd:
            return _make_zs(len(zs_list), lst, is_sure=is_sure, is_seg_zs=is_seg_zs)
        return None

    def _add_free(item: Any, is_sure: bool, algo_str: str) -> None:
        if free_lst and item.idx == free_lst[-1].idx:
            free_lst.pop()
        free_lst.append(item)
        z = _try_construct(free_lst, is_sure, algo_str)
        if z is not None and z.begin_line.idx > 0:
            z.seg_idx = z.begin_line.seg_idx
            zs_list.append(z)
            free_lst.clear()
            _try_combine()

    def _try_add_to_last(item: Any) -> bool:
        if not zs_list:
            return False
        z = zs_list[-1]
        if not _has_overlap(z.zd, z.zg, item.low, item.high, equal=False):
            return False
        if z.is_one_bi_zs:
            z.zd = max(z.begin_line.low, item.low)
            z.zg = min(z.begin_line.high, item.high)
        z.end_line = item
        z.dd = min(z.dd, item.low)
        z.gg = max(z.gg, item.high)
        if item.idx > z.lines[-1].idx:
            z.lines.append(item)
        return True

    def _add_range(seg_lines: Sequence[Any], seg_dir: Direction, is_sure: bool) -> None:
        deal_cnt = 0
        for ln in seg_lines:
            if ln.direction == seg_dir:
                continue
            if deal_cnt < 1:
                _add_free(ln, is_sure, "normal")
                deal_cnt += 1
            else:
                if not free_lst and _try_add_to_last(ln):
                    _try_combine()
                else:
                    _add_free(ln, is_sure, "normal")

    def _update_overseg(ln: Any) -> None:
        if zs_list and not free_lst:
            nxt = lines[ln.idx + 1] if ln.idx + 1 < len(lines) else None
            if nxt is None:
                return
            if ln.idx - zs_list[-1].end_line.idx <= 1 and _has_overlap(zs_list[-1].zd, zs_list[-1].zg, nxt.low, nxt.high, equal=False):
                if _try_add_to_last(ln):
                    return
            if _has_overlap(zs_list[-1].zd, zs_list[-1].zg, ln.low, ln.high, equal=False) and ln.idx - zs_list[-1].end_line.idx <= 1:
                return
        _add_free(ln, ln.is_sure, "over_seg")

    if zs_algo == ZsAlgo.NORMAL:
        for seg in segs:
            free_lst.clear()
            _add_range(seg.line_list, seg.direction, seg.is_sure)
        if segs:
            tail = lines[segs[-1].end_line.idx + 1 :]
            if tail:
                free_lst.clear()
                _add_range(tail, segs[-1].direction.opposite(), False)
    elif zs_algo == ZsAlgo.OVER_SEG:
        for ln in lines:
            _update_overseg(ln)
    else:  # AUTO
        sure_seen = False
        has_any_sure = any(s.is_sure for s in segs)
        for seg in segs:
            if seg.is_sure:
                sure_seen = True
            if seg.is_sure or (not sure_seen and has_any_sure):
                free_lst.clear()
                _add_range(seg.line_list, seg.direction, seg.is_sure)
            else:
                free_lst.clear()
                for ln in lines[seg.start_line.idx :]:
                    _update_overseg(ln)
                break

    # Re-number & attach line_in, line_out, lines, and seg.zs_list
    for seg in segs:
        seg.zs_list = []

    for i, z in enumerate(zs_list):
        z.idx = i
        b_idx = z.begin_line.idx
        e_idx = z.end_line.idx
        z.line_in = lines[b_idx - 1] if b_idx > 0 else None
        z.line_out = lines[e_idx + 1] if e_idx + 1 < len(lines) else None
        z.lines = list(lines[b_idx : e_idx + 1])
        for seg in segs:
            if seg.start_line.idx <= b_idx <= seg.end_line.idx:
                seg.zs_list.append(z)
                z.seg_idx = seg.idx
                break

    return zs_list


# ---- Buy/Sell Points (ported from chan.py BuySellPoint/BSPointList.py) ----


def _collect_line_raw_bars(line: Any) -> List[RawBar]:
    """收集一笔/线段覆盖的原始K线（线段递归到其子笔）。"""
    bars = getattr(line, "inner_raw_bars", None)
    if bars:
        return list(bars)
    out: List[RawBar] = []
    for child in getattr(line, "line_list", None) or []:
        out.extend(_collect_line_raw_bars(child))
    return out


def _macd_zero_pullback(zs: ZS, out_line: Any) -> Tuple[float, bool]:
    """第24/25课：标准背驰要求B段中枢把MACD黄白线(DIF/DEA)回拉到0轴附近。

    返回 (回拉比, 是否回拉0轴)：
    回拉比 = B段中枢内 max(|DIF|, |DEA|) 距0轴最近距离 / C段(离开段) |DIF| 极值。
    回拉比越小表示黄白线越贴近0轴；<= 0.25 记为「黄白线回拉0轴」。
    """
    b_bars: List[RawBar] = []
    for ln in zs.lines:
        b_bars.extend(_collect_line_raw_bars(ln))
    c_bars = _collect_line_raw_bars(out_line)
    if not b_bars or not c_bars:
        return -1.0, False
    c_ext = max(abs(b.ind.dif) for b in c_bars)
    if c_ext <= 1e-9:
        return -1.0, False
    b_min = min(min(abs(b.ind.dif), abs(b.ind.dea)) for b in b_bars)
    ratio = b_min / c_ext
    return ratio, ratio <= 0.25


def _zs_is_divergence(zs: ZS, conf: BSPointConfig, out_line: Any) -> Tuple[bool, Optional[float]]:
    """第24/25课标准背驰：离开段(C)相对进入段(A)的MACD力度衰减（默认全面积比较）。"""
    if not ((out_line.is_down and out_line.low < zs.zd) or (out_line.is_up and out_line.high > zs.zg)):
        return False, None
    if zs.line_in is None:
        return False, None
    algo = conf.macd_algo.value
    in_m = zs.line_in.power_metric(algo, is_reverse=False)
    out_m = out_line.power_metric(algo, is_reverse=True)
    rate = out_m / max(in_m, 1e-7)
    if math.isinf(conf.divergence_rate) or conf.divergence_rate > 100:
        return True, rate
    return out_m <= conf.divergence_rate * in_m, rate


def _zs_out_is_peak(zs: ZS, end_idx: int) -> bool:
    if zs.line_out is None:
        return False
    for ln in zs.lines:
        if ln.idx > end_idx:
            break
        if (zs.line_out.is_down and ln.low < zs.line_out.low) or (
            zs.line_out.is_up and ln.high > zs.line_out.high
        ):
            return False
    return True


def _classify_t1_divergence(seg: Any, last_zs: ZS) -> Tuple[str, int, bool]:
    """第27/37课：区分趋势背驰与盘整背驰，并检查背驰段是否创新高/新低。

    趋势背驰：背驰段之前至少两个依次同向且波动区间不重叠的同级别中枢（第18/20课），
    且离开段 c 创出相对前一中枢极值的新高/新低（第37课）；否则为盘整背驰
    （第一个中枢后的背驰不是真正意义上的背驰，第27课）。
    """
    if seg is None:
        return "盘整背驰", 1, False
    zs_seq = list(seg.multi_bi_zs_list)
    if not any(z is last_zs for z in zs_seq):
        zs_seq.append(last_zs)
    cnt = len(zs_seq)
    out_line = seg.end_line
    if cnt >= 2:
        prev_zs = zs_seq[-2]
        non_overlap = (
            (out_line.is_down and last_zs.gg < prev_zs.dd)
            or (out_line.is_up and last_zs.dd > prev_zs.gg)
        )
        new_extreme = (
            (out_line.is_down and out_line.low < prev_zs.dd)
            or (out_line.is_up and out_line.high > prev_zs.gg)
        )
        if non_overlap and new_extreme:
            return "趋势背驰", cnt, True
        return "盘整背驰", cnt, bool(new_extreme)
    new_extreme = (
        (out_line.is_down and out_line.low < last_zs.dd)
        or (out_line.is_up and out_line.high > last_zs.gg)
    )
    return "盘整背驰", cnt, bool(new_extreme)


def build_bs_points(
    lines: Sequence[Any],
    segs: Sequence[Seg],
    get_conf: Callable[[bool], BSPointConfig],
    is_seg_bsp: bool = False,
) -> List[BSPoint]:
    """Build 1 / 1p / 2 / 2s / 3a / 3b structural buy/sell points (bi-level or seg-level)."""
    bsp_flat: Dict[int, BSPoint] = {}
    bsp1_map: Dict[int, BSPoint] = {}

    def _add_bs(
        bs_type: BspType,
        line: Any,
        relate_bsp1_idx: Optional[int],
        is_target: bool = True,
        feats: Optional[Dict[str, float]] = None,
        divergence_kind: str = "",
        zs_cnt_before: int = 0,
    ) -> None:
        is_buy = line.is_down
        conf = get_conf(is_buy)
        if line.idx in bsp_flat:
            ex = bsp_flat[line.idx]
            if bs_type not in ex.types:
                ex.types.append(bs_type)
            if ex.relate_bsp1_idx is None:
                ex.relate_bsp1_idx = relate_bsp1_idx
            if feats:
                ex.features.update(feats)
            if divergence_kind and not ex.divergence_kind:
                ex.divergence_kind = divergence_kind
                ex.zs_cnt_before = max(ex.zs_cnt_before, zs_cnt_before)
            return
        if bs_type not in conf.target_types:
            is_target = False
        if not (is_target or bs_type in (BspType.T1, BspType.T1P)):
            return
        bsp = BSPoint(
            line=line,
            raw_bar=line.end_raw,
            is_buy=is_buy,
            types=[bs_type],
            is_seg_bsp=is_seg_bsp,
            # 第62/65/101课：买卖点所在笔/线段若仍是最后一笔（可被延伸/峰值更新推翻），
            # 只能算“待确认”；至少出现后续一笔后才视为确认买卖点（降低因果回放重绘）。
            is_sure=bool(line.is_sure and line.idx < len(lines) - 1),
            relate_bsp1_idx=relate_bsp1_idx,
            features=dict(feats or {}),
            divergence_kind=divergence_kind,
            zs_cnt_before=zs_cnt_before,
        )
        bsp.features["bsp_line_amp_pct"] = line.amp_pct
        if is_target:
            bsp_flat[line.idx] = bsp
            line.bsp = bsp
        if bs_type in (BspType.T1, BspType.T1P):
            bsp1_map[line.idx] = bsp

    # 1. BSP1 / BSP1P
    for seg in segs:
        conf = get_conf(seg.is_down)
        zs_cnt = len(seg.multi_bi_zs_list) if conf.bsp1_only_multibi_zs else len(seg.zs_list)
        is_target = conf.min_zs_cnt <= 0 or zs_cnt >= conf.min_zs_cnt
        last_zs = seg.zs_list[-1] if seg.zs_list else None
        if (
            last_zs is not None
            and not last_zs.is_one_bi_zs
            and last_zs.line_in is not None
            and (
                (last_zs.line_out is not None and last_zs.line_out.idx >= seg.end_line.idx)
                or last_zs.lines[-1].idx >= seg.end_line.idx
            )
            and seg.end_line.idx - last_zs.line_in.idx > 2
        ):
            peak_ok = _zs_out_is_peak(last_zs, seg.end_line.idx)
            if conf.bs1_peak and not peak_ok:
                is_target = False
            is_div, div_rate = _zs_is_divergence(last_zs, conf, seg.end_line)
            if not is_div:
                is_target = False
            div_kind, zs_cnt_before, new_extreme = _classify_t1_divergence(seg, last_zs)
            pull_ratio, zero_pullback = _macd_zero_pullback(last_zs, seg.end_line)
            _add_bs(
                BspType.T1,
                seg.end_line,
                None,
                is_target=is_target,
                feats={
                    "divergence_rate": div_rate if div_rate is not None else -1.0,
                    "zs_cnt": float(len(seg.zs_list)),
                    "new_extreme": 1.0 if new_extreme else 0.0,
                    "macd_zero_pullback": 1.0 if zero_pullback else 0.0,
                    "dif_pullback_ratio": pull_ratio,
                },
                divergence_kind=div_kind,
                zs_cnt_before=zs_cnt_before,
            )
        else:
            last_ln = seg.end_line
            if last_ln.idx < 2:
                continue
            pre_ln = lines[last_ln.idx - 2]
            if last_ln.seg_idx != pre_ln.seg_idx or last_ln.direction != seg.direction:
                continue
            if last_ln.is_down and last_ln.low > pre_ln.low:
                continue
            if last_ln.is_up and last_ln.high < pre_ln.high:
                continue
            in_m = pre_ln.power_metric(conf.macd_algo.value, is_reverse=False)
            out_m = last_ln.power_metric(conf.macd_algo.value, is_reverse=True)
            div_rate = out_m / max(in_m, 1e-7)
            is_div = out_m <= conf.divergence_rate * in_m
            if not is_div:
                is_target = False
            _add_bs(
                BspType.T1P,
                last_ln,
                None,
                is_target=is_target,
                feats={"divergence_rate": div_rate, "bsp1_line_amp_pct": last_ln.amp_pct},
                divergence_kind="盘整背驰",
                zs_cnt_before=1,
            )

    # 2. BSP2 / BSP2S
    for seg in segs:
        conf = get_conf(seg.is_down)
        if BspType.T2 not in conf.target_types and BspType.T2S not in conf.target_types:
            continue
        if len(segs) > 1:
            bsp1_ln = seg.end_line
            rel_idx = bsp1_ln.idx if bsp1_ln.idx in bsp1_map else None
            if bsp1_ln.idx + 2 >= len(lines):
                continue
            break_ln = lines[bsp1_ln.idx + 1]
            bsp2_ln = lines[bsp1_ln.idx + 2]
        else:
            conf = get_conf(seg.is_up)
            bsp1_ln, rel_idx = None, None
            if len(lines) < 2:
                continue
            break_ln = lines[0]
            bsp2_ln = lines[1]

        # 第101课严格口径：二类买点必须是「有效一类买点」后的次级别回抽结束点。
        # 不能只看 bsp1_ln.idx in bsp_flat：该笔可能仅因 T2/T2S/T3 目标点进入 bsp_flat（并非一类买卖点），
        # 旧检查会误把它当作一类买卖点并写入错误的 relate_bsp1_idx。有效一类 = 目标 T1/T1P（已在 bsp_flat）。
        bsp1_bsp = bsp_flat.get(bsp1_ln.idx) if bsp1_ln is not None else None
        bsp1_is_target = bsp1_bsp is not None and any(
            t in (BspType.T1, BspType.T1P) for t in bsp1_bsp.types
        )
        if conf.bsp2_follow_1:
            if not bsp1_is_target:
                continue
            rel_idx = bsp1_ln.idx
        elif bsp1_ln is not None and bsp1_ln.idx in bsp1_map:
            # 宽松口径保留 chan.py 旧关联：只要该笔记录过一类点（即使不是目标类型）即关联
            rel_idx = bsp1_ln.idx
        else:
            rel_idx = None

        break_amp = abs(break_ln.end_val - break_ln.begin_val)
        bsp2_amp = abs(bsp2_ln.end_val - bsp2_ln.begin_val)
        retrace = bsp2_amp / max(break_amp, 1e-9)
        # 第101课：二类买点最弱情况可跌破一类买点（卖点对称），但必须构成盘整背驰；
        # 若跌破/突破前低/前高却无背驰，说明原走势仍在延伸，不成立二类买卖点。
        breaks_b1 = False
        t2_div = ""
        t2_div_ok = True
        if bsp1_ln is not None:
            if bsp2_ln.is_down and bsp2_ln.low < bsp1_ln.low:
                breaks_b1 = True
                in_m = bsp1_ln.power_metric(conf.macd_algo.value, is_reverse=False)
                out_m = bsp2_ln.power_metric(conf.macd_algo.value, is_reverse=True)
                t2_div_ok = out_m <= conf.divergence_rate * max(in_m, 1e-7)
            elif bsp2_ln.is_up and bsp2_ln.high > bsp1_ln.high:
                breaks_b1 = True
                in_m = bsp1_ln.power_metric(conf.macd_algo.value, is_reverse=False)
                out_m = bsp2_ln.power_metric(conf.macd_algo.value, is_reverse=True)
                t2_div_ok = out_m <= conf.divergence_rate * max(in_m, 1e-7)
            if breaks_b1 and t2_div_ok:
                t2_div = "盘整背驰"
        # 普通回抽：比例不超过前段；严格口径下「跌破一类点但盘整背驰」的最弱情况不受
        # max_bs2_rate 限制——跌破前低/前高时回抽比例必然>1，而默认 max_bs2_rate=0.9999，
        # 若仍受该上限约束，第101课最弱情况分支永远不可达（旧宽松口径保持原上限不变）。
        weak_break_ok = bool(conf.bsp2_follow_1 and breaks_b1 and t2_div_ok)
        t2_valid = (retrace <= conf.max_bs2_rate and (not breaks_b1 or t2_div_ok)) or weak_break_ok
        b2_valid = False
        if t2_valid:
            # 结构上有效的二类买卖点（不依赖 T2 是否在 target_types 中），供类二类跟随。
            b2_valid = True
            _add_bs(
                BspType.T2,
                bsp2_ln,
                rel_idx,
                feats={"retrace_rate": retrace, "break_amp": break_amp},
                divergence_kind=t2_div,
            )
        if conf.bsp2s_follow_2 and not b2_valid:
            # 第101课严格口径：类二买卖点必须跟随结构有效的二类买卖点
            # （回抽不破前段、且破前低/前高时已构成盘整背驰）；旧宽松口径不要求。
            continue

        if BspType.T2S not in get_conf(seg.is_down).target_types:
            continue
        bias = 2
        ov_low = ov_high = 0.0
        while bsp2_ln.idx + bias < len(lines):
            b2s = lines[bsp2_ln.idx + bias]
            if conf.max_bsp2s_lv is not None and bias / 2 > conf.max_bsp2s_lv:
                break
            if (
                b2s.seg_idx != bsp2_ln.seg_idx
                and bsp2_ln.seg_idx is not None
                and b2s.seg_idx is not None
                and (
                    b2s.seg_idx < len(segs) - 1
                    or b2s.seg_idx - bsp2_ln.seg_idx >= 2
                    or segs[bsp2_ln.seg_idx].is_sure
                )
            ):
                break
            if bias == 2:
                if not _has_overlap(bsp2_ln.low, bsp2_ln.high, b2s.low, b2s.high):
                    break
                ov_low = max(bsp2_ln.low, b2s.low)
                ov_high = min(bsp2_ln.high, b2s.high)
            elif not _has_overlap(ov_low, ov_high, b2s.low, b2s.high):
                break
            if (b2s.is_down and b2s.low < break_ln.low) or (b2s.is_up and b2s.high > break_ln.high):
                break
            rt = abs(b2s.end_val - break_ln.end_val) / max(break_amp, 1e-9)
            if rt > conf.max_bs2_rate:
                break
            _add_bs(BspType.T2S, b2s, rel_idx, feats={"retrace_rate": rt, "bsp2s_lv": bias / 2})
            bias += 2

    # 3. BSP3A / BSP3B
    for seg_i, seg in enumerate(segs):
        conf = get_conf(seg.is_down)
        if BspType.T3A not in conf.target_types and BspType.T3B not in conf.target_types:
            continue
        if len(segs) > 1:
            bsp1_ln = seg.end_line
            bsp1_idx = bsp1_ln.idx
            rel_idx = bsp1_idx if bsp1_idx in bsp1_map else None
            next_seg_idx = seg.idx + 1
            next_seg = segs[seg_i + 1] if seg_i + 1 < len(segs) else None
        else:
            next_seg = seg
            next_seg_idx = seg.idx
            bsp1_ln, rel_idx, bsp1_idx = None, None, -1
            conf = get_conf(seg.is_up)

        if conf.bsp3_follow_1 and (bsp1_ln is None or bsp1_ln.idx not in bsp_flat):
            continue

        # 3a: pivot inside next_seg
        if next_seg is not None and next_seg.multi_bi_zs_list:
            first_zs = next_seg.multi_bi_zs_list[0]
            if not (conf.strict_bsp3 and (first_zs.line_in is None or first_zs.line_in.idx != bsp1_idx + 1)):
                cfg_n = get_conf(next_seg.is_down)
                for zs_i, z in enumerate(next_seg.multi_bi_zs_list):
                    if zs_i >= cfg_n.bsp3a_max_zs_cnt:
                        break
                    if z.line_out is None or z.line_out.idx + 1 >= len(lines):
                        break
                    b3 = lines[z.line_out.idx + 1]
                    p_seg = segs[b3.seg_idx] if b3.seg_idx is not None and b3.seg_idx < len(segs) else None
                    if p_seg is None:
                        if next_seg.idx != len(segs) - 1:
                            break
                    elif p_seg.idx != next_seg.idx and len(p_seg.line_list) >= 3:
                        break
                    if b3.direction == next_seg.direction:
                        break
                    if b3.seg_idx != next_seg_idx and next_seg_idx < len(segs) - 2:
                        break
                    back2zs = (b3.is_down and b3.low < z.zg) or (b3.is_up and b3.high > z.zd)
                    if back2zs:
                        continue
                    peak_ok = (b3.is_down and b3.high >= z.gg) or (b3.is_up and b3.low <= z.dd)
                    if conf.bsp3_peak and not peak_ok:
                        continue
                    _add_bs(
                        BspType.T3A,
                        b3,
                        rel_idx,
                        feats={
                            "zs_height_pct": z.height_pct,
                            "bsp3_line_amp_pct": b3.amp_pct,
                            "zs_lines": float(z.line_count),
                        },
                    )

        # 3b: pivot inside current seg (before bsp1)
        if bsp1_ln is not None and seg.multi_bi_zs_list:
            cmp_zs = seg.multi_bi_zs_list[-1]
            if not (conf.strict_bsp3 and (cmp_zs.line_out is None or cmp_zs.line_out.idx != bsp1_ln.idx)):
                if next_seg is None or (len(next_seg.multi_bi_zs_list) == 0 and seg_i + 1 >= len(segs) - 1):
                    end_idx = float("inf")
                else:
                    end_idx = next_seg.end_line.idx - 1
                    for z in next_seg.multi_bi_zs_list:
                        if z.line_out is not None:
                            end_idx = z.line_out.idx
                            break
                for b3 in lines[bsp1_ln.idx + 2 :: 2]:
                    if b3.idx > end_idx:
                        break
                    if b3.seg_idx != next_seg_idx and (b3.seg_idx is None or b3.seg_idx < len(segs) - 1):
                        break
                    back2zs = (b3.is_down and b3.low < cmp_zs.zg) or (b3.is_up and b3.high > cmp_zs.zd)
                    if back2zs:
                        continue
                    _add_bs(
                        BspType.T3B,
                        b3,
                        rel_idx,
                        feats={
                            "zs_height_pct": cmp_zs.height_pct,
                            "bsp3_line_amp_pct": b3.amp_pct,
                            "zs_lines": float(cmp_zs.line_count),
                        },
                    )
                    break

    return sorted(bsp_flat.values(), key=lambda x: x.line.idx)


# ---- Main Fused Chanlun Engine ----


class ChanEngine:
    """Pure K-line Chanlun Engine fusing chan.py structure + czsc quantitative metrics.

    Supports both batch (``run(bars)``) and strictly causal incremental replay
    (``feed(bar)`` + ``finalize()``).
    """

    def __init__(self, config: Optional[ChanConfig] = None, symbol: str = "", freq: Freq = Freq.D) -> None:
        self.config = config or ChanConfig()
        self.symbol = symbol
        self.freq = freq

        self.indicators = IndicatorSuite(
            macd_fast=self.config.macd_fast,
            macd_slow=self.config.macd_slow,
            macd_signal=self.config.macd_signal,
            boll_period=self.config.boll_period,
            ma_periods=self.config.ma_periods,
            rsi_period=self.config.rsi_period,
            rsi_short_period=self.config.rsi_short_period,
            kdj_period=self.config.kdj_period,
            cci_period=self.config.cci_period,
            atr_period=self.config.atr_period,
            tnr_period=self.config.tnr_period,
            cal_demark=self.config.cal_demark,
            demark_len=self.config.demark_len,
            demark_setup_bias=self.config.demark_setup_bias,
            demark_countdown_bias=self.config.demark_countdown_bias,
            demark_max_countdown=self.config.demark_max_countdown,
        )

        self.raw_bars: List[RawBar] = []
        self.merged_bars: List[MergedBar] = []
        self.fx_list: List[FX] = []
        self.bi_list: List[Bi] = []
        self.free_fx_bars: List[MergedBar] = []
        self.last_end_mb: Optional[MergedBar] = None
        self.last_non_eq_dir: KlineDir = KlineDir.UP

        # Computed on finalize()
        self.seg_list: List[Seg] = []
        self.segseg_list: List[Seg] = []
        self.zs_list: List[ZS] = []
        self.segzs_list: List[ZS] = []
        self.bs_points: List[BSPoint] = []
        self.seg_bs_points: List[BSPoint] = []
        self.gaps: List[GapInfo] = []
        self.ubi: Optional[UnfinishedBi] = None

    def run(self, bars: Iterable[RawBar]) -> "ChanEngine":
        for bar in bars:
            self.feed(bar)
        self.finalize()
        return self

    def feed(self, bar: RawBar) -> None:
        """Ingest one RawBar strictly causally (zero lookahead)."""
        if self.config.autofix_ohlc:
            low_fix = min(bar.open, bar.high, bar.low, bar.close)
            high_fix = max(bar.open, bar.high, bar.low, bar.close)
            bar.low = low_fix
            bar.high = high_fix
        bar.idx = len(self.raw_bars)
        if not self.symbol and bar.symbol:
            self.symbol = bar.symbol
        if bar.freq:
            self.freq = bar.freq

        bar.ind = self.indicators.add(bar.idx, bar.open, bar.high, bar.low, bar.close, bar.volume)
        self.raw_bars.append(bar)

        if not self.merged_bars:
            mb = MergedBar(
                idx=0,
                dt_begin=bar.dt,
                dt_end=bar.dt,
                dt_peak=bar.dt,
                high=bar.high,
                low=bar.low,
                dir=KlineDir.UP,
                raw_bars=[bar],
                volume=bar.volume,
                amount=bar.amount,
                syn_open=bar.open,
                syn_close=bar.close,
            )
            bar.merged_idx = 0
            self.merged_bars.append(mb)
            return

        last_mb = self.merged_bars[-1]
        cdir = _test_combine(last_mb.high, last_mb.low, bar.high, bar.low)
        if cdir == KlineDir.COMBINE:
            # Merge strictly using carried-forward direction (fixes czsc equal-high skip bug)
            merge_dir = last_mb.dir if last_mb.dir in (KlineDir.UP, KlineDir.DOWN) else self.last_non_eq_dir
            last_mb.raw_bars.append(bar)
            bar.merged_idx = last_mb.idx
            is_flat_edge = bar.high == bar.low and (
                (merge_dir == KlineDir.UP and bar.high == last_mb.high)
                or (merge_dir == KlineDir.DOWN and bar.low == last_mb.low)
            )
            if not is_flat_edge:
                if merge_dir == KlineDir.UP:
                    if bar.high >= last_mb.high:
                        last_mb.dt_peak = bar.dt
                    last_mb.high = max(last_mb.high, bar.high)
                    last_mb.low = max(last_mb.low, bar.low)
                else:
                    if bar.low <= last_mb.low:
                        last_mb.dt_peak = bar.dt
                    last_mb.high = min(last_mb.high, bar.high)
                    last_mb.low = min(last_mb.low, bar.low)
            last_mb.dt_end = bar.dt
            last_mb.volume += bar.volume
            last_mb.amount += bar.amount
            last_mb.syn_open, last_mb.syn_close = (
                (last_mb.high, last_mb.low) if bar.open > bar.close else (last_mb.low, last_mb.high)
            )
        else:
            self.last_non_eq_dir = cdir
            new_idx = len(self.merged_bars)
            mb = MergedBar(
                idx=new_idx,
                dt_begin=bar.dt,
                dt_end=bar.dt,
                dt_peak=bar.dt,
                high=bar.high,
                low=bar.low,
                dir=cdir,
                raw_bars=[bar],
                volume=bar.volume,
                amount=bar.amount,
                syn_open=bar.open,
                syn_close=bar.close,
            )
            bar.merged_idx = new_idx
            self.merged_bars.append(mb)
            if len(self.merged_bars) >= 3:
                self._update_fx_at_minus2()
            self._update_bi_sure(self.merged_bars[-2])

    def _update_fx_at_minus2(self) -> None:
        k1, k2, k3 = self.merged_bars[-3], self.merged_bars[-2], self.merged_bars[-1]
        if k1.high < k2.high and k3.high < k2.high and k1.low < k2.low and k3.low < k2.low:
            k2.fx = FxType.TOP
            self.fx_list.append(_build_fx(len(self.fx_list), k1, k2, k3, FxType.TOP))
        elif k1.high > k2.high and k3.high > k2.high and k1.low > k2.low and k3.low > k2.low:
            k2.fx = FxType.BOTTOM
            self.fx_list.append(_build_fx(len(self.fx_list), k1, k2, k3, FxType.BOTTOM))

    # ---- Bi helpers (ported faithfully from chan.py Bi/BiList.py) ----

    def _mb_has_gap(self, mb_idx: int) -> bool:
        if mb_idx + 1 >= len(self.merged_bars):
            return False
        m1 = self.merged_bars[mb_idx]
        m2 = self.merged_bars[mb_idx + 1]
        return not _has_overlap(m1.raw_min_low, m1.raw_max_high, m2.raw_min_low, m2.raw_max_high, equal=True)

    def _get_mb_span(self, mb2: MergedBar, mb1: MergedBar) -> int:
        span = mb2.idx - mb1.idx
        if not self.config.gap_as_kl or span >= 4:
            return span
        for idx in range(mb1.idx, mb2.idx):
            if self._mb_has_gap(idx):
                span += 1
        return span

    def _satisfy_bi_span(self, mb2: MergedBar, mb1: MergedBar) -> bool:
        span = self._get_mb_span(mb2, mb1)
        if self.config.bi_strict:
            return span >= max(4, self.config.bi_min_merged_len - 1)
        unit_cnt = 0
        for idx in range(mb1.idx + 1, mb2.idx):
            unit_cnt += len(self.merged_bars[idx].raw_bars)
        return span >= 3 and unit_cnt >= 3

    def _check_fx_valid(self, mb1: MergedBar, mb2: MergedBar, for_virtual: bool = False) -> bool:
        if mb1.idx == 0 or mb1.idx + 1 >= len(self.merged_bars) or mb2.idx == 0:
            return False
        m1_pre = self.merged_bars[mb1.idx - 1]
        m1_nxt = self.merged_bars[mb1.idx + 1]
        m2_pre = self.merged_bars[mb2.idx - 1]
        m2_nxt = self.merged_bars[mb2.idx + 1] if mb2.idx + 1 < len(self.merged_bars) else None
        method = self.config.bi_fx_check

        if mb1.fx == FxType.TOP:
            if for_virtual and mb2.dir != KlineDir.DOWN:
                return False
            if not for_virtual and mb2.fx != FxType.BOTTOM:
                return False
            if method == BiFxCheck.HALF:
                item2_h = max(m2_pre.high, mb2.high)
                self_l = min(mb1.low, m1_nxt.low)
            elif method == BiFxCheck.LOSS:
                item2_h = mb2.high
                self_l = mb1.low
            else:  # STRICT or TOTALLY
                if for_virtual or m2_nxt is None:
                    item2_h = max(m2_pre.high, mb2.high)
                else:
                    item2_h = max(m2_pre.high, mb2.high, m2_nxt.high)
                self_l = min(m1_pre.low, mb1.low, m1_nxt.low)
            if method == BiFxCheck.TOTALLY:
                return mb1.low > item2_h
            return mb1.high > item2_h and mb2.low < self_l

        if mb1.fx == FxType.BOTTOM:
            if for_virtual and mb2.dir != KlineDir.UP:
                return False
            if not for_virtual and mb2.fx != FxType.TOP:
                return False
            if method == BiFxCheck.HALF:
                item2_l = min(m2_pre.low, mb2.low)
                self_h = max(mb1.high, m1_nxt.high)
            elif method == BiFxCheck.LOSS:
                item2_l = mb2.low
                self_h = mb1.high
            else:
                if for_virtual or m2_nxt is None:
                    item2_l = min(m2_pre.low, mb2.low)
                else:
                    item2_l = min(m2_pre.low, mb2.low, m2_nxt.low)
                self_h = max(m1_pre.high, mb1.high, m1_nxt.high)
            if method == BiFxCheck.TOTALLY:
                return mb1.high < item2_l
            return mb1.low < item2_l and mb2.high > self_h

        return False

    def _end_is_peak(self, mb1: MergedBar, mb2: MergedBar) -> bool:
        if mb1.fx == FxType.BOTTOM:
            cmp_val = mb2.high
            for idx in range(mb1.idx + 1, mb2.idx):
                if self.merged_bars[idx].high > cmp_val:
                    return False
            return True
        if mb1.fx == FxType.TOP:
            cmp_val = mb2.low
            for idx in range(mb1.idx + 1, mb2.idx):
                if self.merged_bars[idx].low < cmp_val:
                    return False
            return True
        return True

    def _can_make_bi(self, mb_end: MergedBar, mb_begin: MergedBar, for_virtual: bool = False) -> bool:
        if mb_end.idx <= mb_begin.idx:
            return False
        if self.config.bi_algo != "fx" and not self._satisfy_bi_span(mb_end, mb_begin):
            return False
        if not self._check_fx_valid(mb_begin, mb_end, for_virtual=for_virtual):
            return False
        if self.config.bi_end_is_peak and not self._end_is_peak(mb_begin, mb_end):
            return False
        return True

    def _new_bi(self, begin_mb: MergedBar, end_mb: MergedBar, is_sure: bool) -> Optional[Bi]:
        direction = Direction.UP if begin_mb.fx == FxType.BOTTOM else Direction.DOWN
        if (direction == Direction.UP and begin_mb.low >= end_mb.high) or (
            direction == Direction.DOWN and begin_mb.high <= end_mb.low
        ):
            return None
        return Bi(
            idx=len(self.bi_list),
            direction=direction,
            begin_mb=begin_mb,
            end_mb=end_mb,
            is_sure=is_sure,
            used_to_be_sure=is_sure,
        )

    def _delete_virtual_bi(self) -> None:
        if self.bi_list and not self.bi_list[-1].is_sure:
            last = self.bi_list[-1]
            if last.sure_ends:
                last.is_sure = True
                last.used_to_be_sure = True
                last.end_mb = last.sure_ends[0]
                self.last_end_mb = last.end_mb
                for se in last.sure_ends[1:]:
                    nb = self._new_bi(self.last_end_mb, se, is_sure=True)
                    if nb is not None:
                        self.bi_list.append(nb)
                        self.last_end_mb = se
                last.sure_ends = []
            else:
                self.bi_list.pop()
        self.last_end_mb = self.bi_list[-1].end_mb if self.bi_list else None

    def _try_update_end(self, mb: MergedBar, for_virtual: bool = False) -> bool:
        if not self.bi_list:
            return False
        last = self.bi_list[-1]
        ok_top = (mb.dir == KlineDir.UP) if for_virtual else (mb.fx == FxType.TOP)
        ok_bot = (mb.dir == KlineDir.DOWN) if for_virtual else (mb.fx == FxType.BOTTOM)
        if (last.is_up and ok_top and mb.high >= last.end_val) or (
            last.is_down and ok_bot and mb.low <= last.end_val
        ):
            if for_virtual:
                last.sure_ends.append(last.end_mb)
                last.used_to_be_sure = last.is_sure
                last.is_sure = False
            last.end_mb = mb
            self.last_end_mb = mb
            return True
        return False

    def _can_update_peak(self, mb: MergedBar) -> bool:
        if self.config.bi_allow_sub_peak or len(self.bi_list) < 2:
            return False
        b1, b2 = self.bi_list[-1], self.bi_list[-2]
        if b1.is_down and mb.high < b1.begin_val:
            return False
        if b1.is_up and mb.low > b1.begin_val:
            return False
        if not self._end_is_peak(b2.begin_mb, mb):
            return False
        if b1.is_down and b1.end_val < b2.begin_val:
            return False
        if b1.is_up and b1.end_val > b2.begin_val:
            return False
        return True

    def _update_peak(self, mb: MergedBar, for_virtual: bool = False) -> bool:
        if not self._can_update_peak(mb):
            return False
        tmp = self.bi_list.pop()
        if not self._try_update_end(mb, for_virtual=for_virtual):
            self.bi_list.append(tmp)
            return False
        if for_virtual:
            self.bi_list[-1].sure_ends.append(tmp.end_mb)
        return True

    def _update_bi_sure(self, mb: MergedBar) -> None:
        self._delete_virtual_bi()
        if mb.fx == FxType.UNKNOWN:
            return
        if self.last_end_mb is None or not self.bi_list:
            for free_mb in self.free_fx_bars:
                if free_mb.fx == mb.fx:
                    continue
                if self._can_make_bi(mb, free_mb):
                    nb = self._new_bi(free_mb, mb, is_sure=True)
                    if nb is not None:
                        self.bi_list.append(nb)
                        self.last_end_mb = mb
                        return
            self.free_fx_bars.append(mb)
            self.last_end_mb = mb
            return
        if mb.fx == self.last_end_mb.fx:
            self._try_update_end(mb)
        elif self._can_make_bi(mb, self.last_end_mb):
            nb = self._new_bi(self.last_end_mb, mb, is_sure=True)
            if nb is not None:
                self.bi_list.append(nb)
                self.last_end_mb = mb
        else:
            self._update_peak(mb)

    def _try_add_virtual_bi(self) -> None:
        if not self.bi_list or not self.merged_bars:
            return
        last_mb = self.merged_bars[-1]
        last_bi = self.bi_list[-1]
        if last_mb.idx == last_bi.end_mb.idx:
            return
        if (last_bi.is_up and last_mb.high >= last_bi.end_mb.high) or (
            last_bi.is_down and last_mb.low <= last_bi.end_mb.low
        ):
            last_bi.sure_ends.append(last_bi.end_mb)
            last_bi.used_to_be_sure = last_bi.is_sure
            last_bi.is_sure = False
            last_bi.end_mb = last_mb
            return
        cur_idx = last_mb.idx
        while cur_idx > last_bi.end_mb.idx:
            cand = self.merged_bars[cur_idx]
            if self._can_make_bi(cand, last_bi.end_mb, for_virtual=True):
                nb = self._new_bi(last_bi.end_mb, cand, is_sure=False)
                if nb is not None:
                    self.bi_list.append(nb)
                    return
            elif self._update_peak(cand, for_virtual=True):
                return
            cur_idx -= 1

    def _enrich_bis_and_ubi(self) -> None:
        """Attach merged slice, internal fractals, fake_bis, and build UBI snapshot."""
        # Deduplicated alternating FX list across full history
        alt_fxs = normalize_alternating_fxs(self.fx_list)

        for i, bi in enumerate(self.bi_list):
            bi.idx = i
            bi.seg_idx = None
            bi.bsp = None
            bi._merged_slice = self.merged_bars[bi.begin_mb.idx : bi.end_mb.idx + 1]
            b_dt = bi.begin_mb.dt_begin
            e_dt = bi.end_mb.dt_end
            internal = [f for f in alt_fxs if b_dt <= f.dt <= e_dt]
            bi.internal_fxs = internal
            bi.fake_bis = create_fake_bis(internal)

        # Build UnfinishedBi (UBI) after the last confirmed (sure) stroke
        last_sure = next((b for b in reversed(self.bi_list) if b.is_sure), None)
        if last_sure is not None:
            start_mb_idx = max(0, last_sure.end_mb.idx - 1)
            ubi_mbs = self.merged_bars[start_mb_idx:]
            ubi_raws: List[RawBar] = []
            for mb in ubi_mbs:
                ubi_raws.extend(mb.raw_bars)
            ubi_fxs = [f for f in alt_fxs if f.dt >= last_sure.end_mb.dt_begin]
            # Check extension across ALL UBI bars (fixes czsc last-bar-only quirk)
            extend = False
            after_mbs = self.merged_bars[last_sure.end_mb.idx + 1 :]
            if after_mbs:
                if last_sure.is_up and max(m.high for m in after_mbs) > last_sure.end_val:
                    extend = True
                elif last_sure.is_down and min(m.low for m in after_mbs) < last_sure.end_val:
                    extend = True
            self.ubi = UnfinishedBi(
                direction=last_sure.direction.opposite(),
                bars_merged=ubi_mbs,
                raw_bars=ubi_raws,
                fxs=ubi_fxs,
                last_bi_extend=extend,
            )
        elif self.merged_bars:
            self.ubi = UnfinishedBi(
                direction=Direction.UP if self.merged_bars[-1].dir == KlineDir.UP else Direction.DOWN,
                bars_merged=list(self.merged_bars),
                raw_bars=list(self.raw_bars),
                fxs=alt_fxs,
                last_bi_extend=False,
            )
        else:
            self.ubi = None

    def finalize(self) -> "ChanEngine":
        """Compute virtual tail Bi, UBI, segments, segseg, pivots, BSPs, and gaps."""
        if not self.merged_bars:
            return self
        # Clean previous virtual tail before recomputing idempotently
        self._delete_virtual_bi()
        self._try_add_virtual_bi()
        self._enrich_bis_and_ubi()

        self.seg_list = build_segments(
            self.bi_list,
            seg_algo=self.config.seg_algo,
            left_method=self.config.left_seg_method,
        )
        self.zs_list = build_pivots(
            self.bi_list,
            self.seg_list,
            zs_algo=self.config.zs_algo,
            need_combine=self.config.zs_combine,
            combine_mode=self.config.zs_combine_mode,
            one_bi_zs=self.config.one_bi_zs,
            is_seg_zs=False,
        )

        if self.config.cal_segseg and len(self.seg_list) >= 3:
            self.segseg_list = build_segments(
                self.seg_list,
                seg_algo=self.config.seg_algo,
                left_method=self.config.left_seg_method,
            )
            self.segzs_list = build_pivots(
                self.seg_list,
                self.segseg_list,
                zs_algo=self.config.zs_algo,
                need_combine=self.config.zs_combine,
                combine_mode=self.config.zs_combine_mode,
                one_bi_zs=self.config.one_bi_zs,
                is_seg_zs=True,
            )
            self.seg_bs_points = build_bs_points(
                self.seg_list,
                self.segseg_list,
                self.config.get_seg_bsp_conf,
                is_seg_bsp=True,
            )
        else:
            self.segseg_list = []
            self.segzs_list = []
            self.seg_bs_points = []

        self.bs_points = build_bs_points(
            self.bi_list,
            self.seg_list,
            self.config.get_bi_bsp_conf,
            is_seg_bsp=False,
        )
        self.gaps = check_gap_info(self.raw_bars)
        return self

    @property
    def finished_bis(self) -> List[Bi]:
        return [b for b in self.bi_list if b.is_sure]

    @property
    def valid_zs_list(self) -> List[ZS]:
        return [z for z in self.zs_list if not z.is_one_bi_zs]

    @property
    def current_seg(self) -> Optional[Seg]:
        return self.seg_list[-1] if self.seg_list else None

    @property
    def last_sure_seg(self) -> Optional[Seg]:
        return next((s for s in reversed(self.seg_list) if s.is_sure), None)

    @property
    def alt_fx_list(self) -> List[FX]:
        return normalize_alternating_fxs(self.fx_list)


def align_parent_child_bars(parent_bars: Sequence[RawBar], child_bars: Sequence[RawBar]) -> None:
    """Link multi-level parent/child RawBars cleanly (from chan.py CChan.load_iterator)."""
    for pb in parent_bars:
        pb.child_bars = []
    for cb in child_bars:
        cb.parent_bar = None
    ci = 0
    cn = len(child_bars)
    for pb in parent_bars:
        while ci < cn and child_bars[ci].dt <= pb.dt:
            cb = child_bars[ci]
            cb.parent_bar = pb
            pb.child_bars.append(cb)
            ci += 1
