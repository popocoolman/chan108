from __future__ import annotations

import copy
import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from .enums import Direction
from .models import IndicatorSnapshot


class MACDCalculator:
    """Incremental MACD using standard Chinese market convention: macd = 2 * (DIF - DEA)."""

    def __init__(self, fast: int = 12, slow: int = 26, signal: int = 9) -> None:
        self.fast = fast
        self.slow = slow
        self.signal = signal
        self._fast_ema: Optional[float] = None
        self._slow_ema: Optional[float] = None
        self._dea: float = 0.0

    def add(self, close: float) -> Tuple[float, float, float]:
        if self._fast_ema is None or self._slow_ema is None:
            self._fast_ema = close
            self._slow_ema = close
            self._dea = 0.0
            return 0.0, 0.0, 0.0
        self._fast_ema = (2.0 * close + (self.fast - 1) * self._fast_ema) / (self.fast + 1)
        self._slow_ema = (2.0 * close + (self.slow - 1) * self._slow_ema) / (self.slow + 1)
        dif = self._fast_ema - self._slow_ema
        self._dea = (2.0 * dif + (self.signal - 1) * self._dea) / (self.signal + 1)
        macd = 2.0 * (dif - self._dea)
        return dif, self._dea, macd


class BOLLCalculator:
    """Incremental BOLL with Fibonacci deviation bands (1.382σ, 2.0σ, 2.764σ) from czsc."""

    def __init__(self, period: int = 20) -> None:
        self.period = max(2, period)
        self.buf: List[float] = []

    def add(self, close: float) -> Tuple[float, float, float, float, float, float, float, float]:
        self.buf.append(close)
        if len(self.buf) > self.period:
            self.buf.pop(0)
        n = len(self.buf)
        mid = sum(self.buf) / n
        var = sum((x - mid) ** 2 for x in self.buf) / n
        std = math.sqrt(var)
        std_safe = std if std > 1e-12 else 1e-7
        return (
            mid,
            mid + 2.0 * std_safe,
            max(1e-7, mid - 2.0 * std_safe),
            std_safe,
            mid + 1.382 * std_safe,
            max(1e-7, mid - 1.382 * std_safe),
            mid + 2.764 * std_safe,
            max(1e-7, mid - 2.764 * std_safe),
        )


class RSICalculator:
    """Wilder-smoothed RSI (from chan.py)."""

    def __init__(self, period: int = 14) -> None:
        self.period = max(2, period)
        self._prev_close: Optional[float] = None
        self._diffs: List[float] = []
        self._avg_up: float = 0.0
        self._avg_dn: float = 0.0

    def add(self, close: float) -> float:
        if self._prev_close is None:
            self._prev_close = close
            return 50.0
        d = close - self._prev_close
        self._prev_close = close
        if len(self._diffs) < self.period:
            self._diffs.append(d)
            n = len(self._diffs)
            self._avg_up = sum(x for x in self._diffs if x > 0) / n
            self._avg_dn = sum(-x for x in self._diffs if x < 0) / n
        else:
            up = d if d > 0 else 0.0
            dn = -d if d < 0 else 0.0
            self._avg_up = (self._avg_up * (self.period - 1) + up) / self.period
            self._avg_dn = (self._avg_dn * (self.period - 1) + dn) / self.period
        if self._avg_dn <= 1e-12:
            return 100.0 if self._avg_up > 0 else 50.0
        rs = self._avg_up / self._avg_dn
        return 100.0 - 100.0 / (1.0 + rs)


class KDJCalculator:
    """Incremental KDJ (9, 3, 3)."""

    def __init__(self, period: int = 9) -> None:
        self.period = max(2, period)
        self.highs: List[float] = []
        self.lows: List[float] = []
        self.k = 50.0
        self.d = 50.0

    def add(self, high: float, low: float, close: float) -> Tuple[float, float, float]:
        self.highs.append(high)
        self.lows.append(low)
        if len(self.highs) > self.period:
            self.highs.pop(0)
            self.lows.pop(0)
        hn = max(self.highs)
        ln = min(self.lows)
        rsv = 100.0 * (close - ln) / (hn - ln) if hn != ln else 50.0
        self.k = (2.0 / 3.0) * self.k + (1.0 / 3.0) * rsv
        self.d = (2.0 / 3.0) * self.d + (1.0 / 3.0) * self.k
        j = 3.0 * self.k - 2.0 * self.d
        return self.k, self.d, j


class CCICalculator:
    """Incremental Commodity Channel Index (from czsc utils/ta.rs)."""

    def __init__(self, period: int = 14) -> None:
        self.period = max(2, period)
        self.tps: List[float] = []

    def add(self, high: float, low: float, close: float) -> float:
        tp = (high + low + close) / 3.0
        self.tps.append(tp)
        if len(self.tps) > self.period:
            self.tps.pop(0)
        n = len(self.tps)
        if n < 2:
            return 0.0
        mean_tp = sum(self.tps) / n
        mad = sum(abs(x - mean_tp) for x in self.tps) / n
        if mad <= 1e-12:
            return 0.0
        return (tp - mean_tp) / (0.015 * mad)


class ATRCalculator:
    """Wilder-smoothed Average True Range."""

    def __init__(self, period: int = 14) -> None:
        self.period = max(2, period)
        self._prev_close: Optional[float] = None
        self._trs: List[float] = []
        self._atr: Optional[float] = None

    def add(self, high: float, low: float, close: float) -> float:
        if self._prev_close is None:
            tr = high - low
        else:
            tr = max(high - low, abs(high - self._prev_close), abs(low - self._prev_close))
        self._prev_close = close
        if self._atr is None:
            self._trs.append(tr)
            if len(self._trs) >= self.period:
                self._atr = sum(self._trs) / len(self._trs)
                return self._atr
            return sum(self._trs) / len(self._trs)
        self._atr = (self._atr * (self.period - 1) + tr) / self.period
        return self._atr


class TNRCalculator:
    """Trend-to-Noise Ratio / Kaufman Efficiency Ratio (from czsc bar_tnr)."""

    def __init__(self, period: int = 14) -> None:
        self.period = max(2, period)
        self.closes: List[float] = []

    def add(self, close: float) -> float:
        self.closes.append(close)
        if len(self.closes) > self.period + 1:
            self.closes.pop(0)
        if len(self.closes) < 2:
            return 0.0
        net = abs(self.closes[-1] - self.closes[0])
        denom = sum(abs(self.closes[i] - self.closes[i - 1]) for i in range(1, len(self.closes)))
        return net / denom if denom > 1e-12 else 0.0


@dataclass
class _DemarkKL:
    idx: int
    close: float
    high: float
    low: float

    def val(self, cmp2close: bool, direction: Direction) -> float:
        if cmp2close:
            return self.close
        return self.high if direction == Direction.UP else self.low


class _DemarkSeries:
    def __init__(
        self,
        direction: Direction,
        kl_list: List[_DemarkKL],
        pre_kl: _DemarkKL,
        engine: "DemarkEngine",
    ) -> None:
        self.dir = direction
        self.kl_list = copy.copy(kl_list)
        self.pre_kl = pre_kl
        self.engine = engine
        self.setup_idx = 0
        self.setup_finished = False
        self.countdown_started = False
        self.countdown_idx = 0
        self.countdown_finished = False
        self.countdown_bars: List[_DemarkKL] = []
        self.tdst_peak: Optional[float] = None

    def _compute_tdst_peak(self) -> float:
        eng = self.engine
        arr = self.kl_list[eng.setup_bias : eng.setup_bias + eng.demark_len]
        if self.dir == Direction.DOWN:
            res = max(k.high for k in arr)
            if eng.tiaokong_st and arr[0].high < self.pre_kl.close:
                res = max(res, self.pre_kl.close)
        else:
            res = min(k.low for k in arr)
            if eng.tiaokong_st and arr[0].low > self.pre_kl.close:
                res = min(res, self.pre_kl.close)
        self.tdst_peak = res
        return res

    def update(self, kl: _DemarkKL) -> List[Dict[str, Any]]:
        eng = self.engine
        events: List[Dict[str, Any]] = []
        if not self.setup_finished:
            self.kl_list.append(kl)
            ref = self.kl_list[-1 - eng.setup_bias].val(eng.setup_cmp2close, self.dir)
            cond = (kl.close < ref) if self.dir == Direction.DOWN else (kl.close > ref)
            if cond:
                self.setup_idx += 1
                events.append({"type": "setup", "dir": self.dir.value, "idx": self.setup_idx, "tdst": None})
            else:
                self.setup_finished = True

        if self.setup_idx == eng.demark_len and not self.setup_finished and not self.countdown_started:
            self.countdown_started = True
            self.countdown_bars = list(self.kl_list[:-1])
            self._compute_tdst_peak()
            events[-1]["tdst"] = self.tdst_peak

        if self.countdown_started and not self.countdown_finished:
            self.countdown_bars.append(kl)
            if len(self.countdown_bars) > eng.countdown_bias:
                if self.countdown_idx >= eng.max_countdown:
                    self.countdown_finished = True
                elif self.tdst_peak is not None and (
                    (self.dir == Direction.DOWN and kl.high > self.tdst_peak)
                    or (self.dir == Direction.UP and kl.low < self.tdst_peak)
                ):
                    self.countdown_finished = True
                else:
                    ref_cd = self.countdown_bars[-1 - eng.countdown_bias].val(eng.countdown_cmp2close, self.dir)
                    cond_cd = (kl.close < ref_cd) if self.dir == Direction.DOWN else (kl.close > ref_cd)
                    if cond_cd:
                        self.countdown_idx += 1
                        events.append(
                            {"type": "countdown", "dir": self.dir.value, "idx": self.countdown_idx, "tdst": self.tdst_peak}
                        )
        return events


class DemarkEngine:
    """TD9/TD13 setup & countdown engine (fixed chan.py class-variable mutation bug)."""

    def __init__(
        self,
        demark_len: int = 9,
        setup_bias: int = 4,
        countdown_bias: int = 2,
        max_countdown: int = 13,
        tiaokong_st: bool = True,
        setup_cmp2close: bool = True,
        countdown_cmp2close: bool = True,
    ) -> None:
        self.demark_len = demark_len
        self.setup_bias = setup_bias
        self.countdown_bias = countdown_bias
        self.max_countdown = max_countdown
        self.tiaokong_st = tiaokong_st
        self.setup_cmp2close = setup_cmp2close
        self.countdown_cmp2close = countdown_cmp2close
        self.kl_lst: List[_DemarkKL] = []
        self.series: List[_DemarkSeries] = []

    def add(self, idx: int, close: float, high: float, low: float) -> List[Dict[str, Any]]:
        kl = _DemarkKL(idx=idx, close=close, high=high, low=low)
        self.kl_lst.append(kl)
        if len(self.kl_lst) <= self.setup_bias + 1:
            return []

        ref = self.kl_lst[-1 - self.setup_bias].close
        if kl.close < ref:
            if not any(s.dir == Direction.DOWN and not s.setup_finished for s in self.series):
                self.series.append(
                    _DemarkSeries(Direction.DOWN, self.kl_lst[-self.setup_bias - 1 : -1], self.kl_lst[-self.setup_bias - 2], self)
                )
            for s in self.series:
                if s.dir == Direction.UP and not s.countdown_started and not s.setup_finished:
                    s.setup_finished = True
        elif kl.close > ref:
            if not any(s.dir == Direction.UP and not s.setup_finished for s in self.series):
                self.series.append(
                    _DemarkSeries(Direction.UP, self.kl_lst[-self.setup_bias - 1 : -1], self.kl_lst[-self.setup_bias - 2], self)
                )
            for s in self.series:
                if s.dir == Direction.DOWN and not s.countdown_started and not s.setup_finished:
                    s.setup_finished = True

        self._prune()
        all_events: List[Dict[str, Any]] = []
        finished_setup_obj: Optional[_DemarkSeries] = None
        for s in self.series:
            evs = s.update(kl)
            all_events.extend(evs)
            for ev in evs:
                if ev["type"] == "setup" and ev["idx"] == self.demark_len:
                    finished_setup_obj = s
        if finished_setup_obj is not None:
            self.series = [s for s in self.series if s is finished_setup_obj]
        self._prune()
        return all_events

    def _prune(self) -> None:
        self.series = [
            s
            for s in self.series
            if not (s.setup_finished and not s.countdown_started) and not s.countdown_finished
        ]


class IndicatorSuite:
    """Streaming bundle computing all per-bar causal indicators in a single pass."""

    def __init__(
        self,
        macd_fast: int = 12,
        macd_slow: int = 26,
        macd_signal: int = 9,
        boll_period: int = 20,
        ma_periods: Sequence[int] = (5, 10, 13, 20, 21, 34, 55, 60, 120, 233),
        rsi_period: int = 14,
        rsi_short_period: int = 6,
        kdj_period: int = 9,
        cci_period: int = 14,
        atr_period: int = 14,
        tnr_period: int = 14,
        cal_demark: bool = True,
        demark_len: int = 9,
        demark_setup_bias: int = 4,
        demark_countdown_bias: int = 2,
        demark_max_countdown: int = 13,
    ) -> None:
        self.macd = MACDCalculator(macd_fast, macd_slow, macd_signal)
        self.boll = BOLLCalculator(boll_period)
        self.ma_periods = tuple(sorted(set(ma_periods)))
        self._ma_buf: Dict[int, List[float]] = {p: [] for p in self.ma_periods}
        self._ema_val: Dict[int, Optional[float]] = {p: None for p in (5, 10, 20, 60)}
        self.rsi = RSICalculator(rsi_period)
        self.rsi_short = RSICalculator(rsi_short_period)
        self.kdj = KDJCalculator(kdj_period)
        self.cci = CCICalculator(cci_period)
        self.atr = ATRCalculator(atr_period)
        self.tnr = TNRCalculator(tnr_period)
        self.obv = 0.0
        self.demark = (
            DemarkEngine(
                demark_len=demark_len,
                setup_bias=demark_setup_bias,
                countdown_bias=demark_countdown_bias,
                max_countdown=demark_max_countdown,
            )
            if cal_demark
            else None
        )

    def add(self, idx: int, open_: float, high: float, low: float, close: float, volume: float) -> IndicatorSnapshot:
        dif, dea, macd = self.macd.add(close)
        b_mid, b_up, b_low, b_std, b_u138, b_l138, b_u276, b_l276 = self.boll.add(close)
        rsi = self.rsi.add(close)
        rsi_s = self.rsi_short.add(close)
        kdj_k, kdj_d, kdj_j = self.kdj.add(high, low, close)
        cci = self.cci.add(high, low, close)
        atr = self.atr.add(high, low, close)
        tnr = self.tnr.add(close)

        if close > open_:
            self.obv += volume
        elif close < open_:
            self.obv -= volume

        hl = high - low
        clv = (2.0 * close - low - high) / hl if hl > 1e-12 else 0.0

        mas: Dict[int, float] = {}
        for p in self.ma_periods:
            buf = self._ma_buf[p]
            buf.append(close)
            if len(buf) > p:
                buf.pop(0)
            mas[p] = sum(buf) / len(buf)

        emas: Dict[int, float] = {}
        for p in self._ema_val:
            prev = self._ema_val[p]
            val = close if prev is None else (2.0 * close + (p - 1) * prev) / (p + 1)
            self._ema_val[p] = val
            emas[p] = val

        dm_events = self.demark.add(idx, close, high, low) if self.demark is not None else []

        return IndicatorSnapshot(
            dif=dif,
            dea=dea,
            macd=macd,
            boll_mid=b_mid,
            boll_up=b_up,
            boll_low=b_low,
            boll_std=b_std,
            boll_up_1382=b_u138,
            boll_low_1382=b_l138,
            boll_up_2764=b_u276,
            boll_low_2764=b_l276,
            rsi=rsi,
            rsi_short=rsi_s,
            kdj_k=kdj_k,
            kdj_d=kdj_d,
            kdj_j=kdj_j,
            cci=cci,
            atr=atr,
            tnr=tnr,
            obv=self.obv,
            clv=clv,
            mas=mas,
            emas=emas,
            demark_events=dm_events,
        )


# ---- Stateless / Vectorized Helpers (from czsc-ta & czsc-utils) ----


def monotonicity(sequence: Sequence[float]) -> float:
    """Spearman rank correlation vs [0..n-1] (from czsc-utils/monotonicity.rs)."""
    n = len(sequence)
    if n < 2:
        return float("nan")
    arr = np.asarray(sequence, dtype=float)
    if np.isnan(arr).any():
        return float("nan")
    order = np.argsort(arr, kind="mergesort")
    ranks = np.empty(n, dtype=float)
    i = 0
    while i < n:
        j = i
        while j + 1 < n and arr[order[j + 1]] == arr[order[i]]:
            j += 1
        avg_rank = (i + j) * 0.5 + 1.0
        ranks[order[i : j + 1]] = avg_rank
        i = j + 1
    x = np.arange(1, n + 1, dtype=float)
    x_dev = x - x.mean()
    y_dev = ranks - ranks.mean()
    denom = float(np.sqrt(np.sum(x_dev ** 2) * np.sum(y_dev ** 2)))
    if denom <= 1e-12:
        return float("nan")
    return float(np.sum(x_dev * y_dev) / denom)


def ultimate_smoother(prices: Sequence[float], period: int = 20) -> np.ndarray:
    """Ehlers 2-pole Ultimate Smoother (from czsc-ta pure.rs)."""
    p = np.asarray(prices, dtype=float)
    n = len(p)
    out = p.copy()
    if n < 5 or period < 2:
        return out
    a1 = math.exp(-1.414 * math.pi / period)
    b1 = 2.0 * a1 * math.cos(math.radians(1.414 * 180.0 / period))
    c2 = b1
    c3 = -a1 * a1
    c1 = (1.0 + c2 - c3) / 4.0
    for i in range(4, n):
        if np.isnan(p[i]) or np.isnan(p[i - 1]) or np.isnan(p[i - 2]):
            out[i] = float("nan")
            continue
        out[i] = (
            (1.0 - c1) * p[i]
            + (2.0 * c1 - c2) * p[i - 1]
            - (c1 + c3) * p[i - 2]
            + c2 * out[i - 1]
            + c3 * out[i - 2]
        )
    return out


def chip_distribution_triangle(
    highs: Sequence[float],
    lows: Sequence[float],
    volumes: Sequence[float],
    current_close: float,
    num_bins: int = 100,
    decay_factor: float = 0.96,
) -> Dict[str, Any]:
    """Triangular chip distribution estimator (ported from czsc-ta mixed/chip_dist.rs).

    Returns POC price, profit ratio, 70%/90% chip concentration bands, and distribution arrays.
    """
    h = np.asarray(highs, dtype=float)
    l = np.asarray(lows, dtype=float)
    v = np.asarray(volumes, dtype=float)
    if len(h) == 0 or np.all(v <= 0):
        return {
            "available": False,
            "poc_price": None,
            "profit_ratio": None,
            "concentration_70": None,
            "concentration_90": None,
            "band_70": None,
            "band_90": None,
            "price_centers": [],
            "weights": [],
        }

    min_p = float(np.nanmin(l))
    max_p = float(np.nanmax(h))
    if not (max_p > min_p > 0):
        return {"available": False, "poc_price": None, "profit_ratio": None, "concentration_70": None, "concentration_90": None, "band_70": None, "band_90": None, "price_centers": [], "weights": []}

    step = (max_p - min_p) / max(10, num_bins)
    lo_edge = math.floor(min_p / step) * step
    hi_edge = math.ceil(max_p / step) * step
    nbins = max(1, int(round((hi_edge - lo_edge) / step)))
    centers = lo_edge + step * (np.arange(nbins, dtype=float) + 0.5)
    chip = np.zeros(nbins, dtype=float)

    for hi_i, lo_i, vol_i in zip(h, l, v):
        if hi_i <= lo_i or vol_i <= 0 or math.isnan(hi_i) or math.isnan(lo_i) or math.isnan(vol_i):
            continue
        chip *= decay_factor
        mid = (hi_i + lo_i) * 0.5
        half = (hi_i - lo_i) * 0.5
        s_bin = max(0, int((lo_i - lo_edge) / step))
        e_bin = min(nbins - 1, int((hi_i - lo_edge) / step))
        c_slice = centers[s_bin : e_bin + 1]
        w = np.maximum(0.0, 1.0 - np.abs(c_slice - mid) / max(half, 1e-12))
        ws = float(w.sum())
        if ws > 0:
            chip[s_bin : e_bin + 1] += vol_i * (w / ws)

    total = float(chip.sum())
    if total <= 0:
        return {"available": False, "poc_price": None, "profit_ratio": None, "concentration_70": None, "concentration_90": None, "band_70": None, "band_90": None, "price_centers": [], "weights": []}

    weights = chip / total
    poc_idx = int(np.argmax(weights))
    poc_price = float(centers[poc_idx])
    profit_ratio = float(weights[centers <= current_close].sum())
    cdf = np.cumsum(weights)

    def _band(tail: float) -> Tuple[float, float, float]:
        p_lo = float(centers[int(np.searchsorted(cdf, tail))])
        p_hi = float(centers[min(nbins - 1, int(np.searchsorted(cdf, 1.0 - tail)))])
        conc = (p_hi - p_lo) / max(p_hi + p_lo, 1e-9)
        return p_lo, p_hi, conc

    lo70, hi70, c70 = _band(0.15)
    lo90, hi90, c90 = _band(0.05)

    return {
        "available": True,
        "poc_price": poc_price,
        "profit_ratio": profit_ratio,
        "concentration_70": c70,
        "concentration_90": c90,
        "band_70": (lo70, hi70),
        "band_90": (lo90, hi90),
        "price_centers": centers.tolist(),
        "weights": weights.tolist(),
    }


def compute_amv(opens: Sequence[float], closes: Sequence[float], amounts: Sequence[float], n: int = 30, m: int = 120) -> Tuple[Optional[float], Optional[float]]:
    """Amount-weighted average cost price AMV (from czsc ang.rs)."""
    if len(closes) < min(n, 5):
        return None, None
    amt = np.asarray(amounts, dtype=float)
    if np.all(amt <= 0):
        return None, None
    typ = (np.asarray(opens, dtype=float) + np.asarray(closes, dtype=float)) * 0.5

    def _wavg(w: int) -> Optional[float]:
        if len(amt) < w:
            return None
        a = amt[-w:]
        t = typ[-w:]
        s = float(a.sum())
        return float((a * t).sum() / s) if s > 0 else None

    return _wavg(n), _wavg(m)


def polyfit_curvature(closes: Sequence[float], window: int = 20) -> Tuple[str, float, float]:
    """1st- & 2nd-order polynomial fit state (from czsc bar_polyfit_v240428)."""
    if len(closes) < max(5, window):
        return "数据不足", 0.0, 0.0
    y0 = closes[-window] if closes[-window] != 0 else 1.0
    y = np.asarray(closes[-window:], dtype=float) / y0
    x = np.arange(len(y), dtype=float)
    p1 = float(np.polyfit(x, y, 1)[0])
    p2 = float(np.polyfit(x, y, 2)[0])
    if p1 > 0 and p2 > 0:
        state = "加速上涨"
    elif p1 > 0 and p2 <= 0:
        state = "减速上涨"
    elif p1 < 0 and p2 < 0:
        state = "加速下跌"
    elif p1 < 0 and p2 >= 0:
        state = "减速下跌"
    else:
        state = "横盘"
    return state, p1, p2


def causal_volatility_state(closes: Sequence[float], vol_window: int = 20, hist_window: int = 250) -> Tuple[str, Optional[float]]:
    """Strictly causal rolling volatility percentile (replaces lookahead mark_volatility)."""
    if len(closes) < vol_window + 10:
        return "数据不足", None
    arr = np.asarray(closes, dtype=float)
    rets = np.diff(arr) / np.where(arr[:-1] == 0, 1e-9, arr[:-1])
    if len(rets) < vol_window + 5:
        return "数据不足", None
    # Rolling std up to current bar only (no .shift(-window)!)
    vols = [float(np.std(rets[i - vol_window : i], ddof=1)) for i in range(vol_window, len(rets) + 1)]
    cur = vols[-1]
    hist = vols[-hist_window:]
    pct = sum(1 for v in hist if v <= cur) / len(hist)
    if pct >= 0.7:
        return "高波动", pct
    if pct <= 0.3:
        return "低波动", pct
    return "中波动", pct


def percentile_rank(values: Sequence[float], target: float) -> Optional[float]:
    """Empirical causal percentile in [0, 1]."""
    if not values:
        return None
    return sum(1 for v in values if v <= target) / len(values)


def ma_cohesion_state(raw_bars: Sequence[Any], periods: Sequence[int] = (5, 13, 21, 34, 55)) -> str:
    """MA squeeze/cohesion vs expansion (from czsc tas_ma_cohere_v230512)."""
    usable = [p for p in periods if raw_bars and p in raw_bars[-1].ind.mas]
    if len(usable) < 3 or len(raw_bars) < 100:
        return "中性"
    rets: List[float] = []
    for b in raw_bars[-100:]:
        vals = [b.ind.mas[p] for p in usable]
        mn = min(vals)
        mx = max(vals)
        rets.append((mx / mn - 1.0) if mn > 0 else 0.0)
    std_ref = float(np.std(rets[:80], ddof=0))
    if std_ref <= 1e-9:
        return "中性"
    tail = rets[-20:]
    if sum(1 for r in tail if r > 1.0 * std_ref) >= 16:
        return "扩散"
    if sum(1 for r in tail if r < 0.5 * std_ref) >= 16:
        return "粘合"
    return "中性"
