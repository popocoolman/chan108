from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from .enums import (
    BiasStance,
    BspType,
    Direction,
    Freq,
    FxPower,
    FxType,
    KlineDir,
    RiskLevel,
    SignalCategory,
    TrendLineSide,
    TrendRegime,
)
from .time_utils import format_dt, to_dict_safe


@dataclass
class IndicatorSnapshot:
    """Point-in-time indicator values attached to each RawBar (strictly causal)."""

    dif: float = 0.0
    dea: float = 0.0
    macd: float = 0.0  # Standard Chinese convention: 2 * (DIF - DEA)
    boll_mid: float = 0.0
    boll_up: float = 0.0
    boll_low: float = 0.0
    boll_std: float = 0.0
    boll_up_1382: float = 0.0
    boll_low_1382: float = 0.0
    boll_up_2764: float = 0.0
    boll_low_2764: float = 0.0
    rsi: float = 50.0
    rsi_short: float = 50.0
    kdj_k: float = 50.0
    kdj_d: float = 50.0
    kdj_j: float = 50.0
    cci: float = 0.0
    atr: float = 0.0
    tnr: float = 0.0
    obv: float = 0.0
    clv: float = 0.0
    mas: Dict[int, float] = field(default_factory=dict)
    emas: Dict[int, float] = field(default_factory=dict)
    demark_events: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class RawBar:
    """Single unmerged OHLCV K-line bar."""

    idx: int
    dt: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    amount: float = 0.0
    turnover_rate: Optional[float] = None
    symbol: str = ""
    freq: Freq = Freq.D
    ind: IndicatorSnapshot = field(default_factory=IndicatorSnapshot)
    merged_idx: int = -1
    parent_bar: Optional[RawBar] = field(default=None, repr=False, compare=False)
    child_bars: List[RawBar] = field(default_factory=list, repr=False, compare=False)

    @property
    def upper_shadow(self) -> float:
        return max(0.0, self.high - max(self.open, self.close))

    @property
    def lower_shadow(self) -> float:
        return max(0.0, min(self.open, self.close) - self.low)

    @property
    def body(self) -> float:
        return abs(self.close - self.open)

    @property
    def is_bullish(self) -> bool:
        return self.close > self.open

    @property
    def is_bearish(self) -> bool:
        return self.close < self.open

    @property
    def is_flat(self) -> bool:
        return self.high == self.low


@dataclass
class MergedBar:
    """Inclusion-removed K-line bar (combines chan.py CKLine and czsc NewBar)."""

    idx: int
    dt_begin: datetime
    dt_end: datetime
    dt_peak: datetime
    high: float
    low: float
    dir: KlineDir
    raw_bars: List[RawBar] = field(default_factory=list, repr=False)
    fx: FxType = FxType.UNKNOWN
    volume: float = 0.0
    amount: float = 0.0
    syn_open: float = 0.0
    syn_close: float = 0.0

    @property
    def first_raw(self) -> RawBar:
        return self.raw_bars[0]

    @property
    def last_raw(self) -> RawBar:
        return self.raw_bars[-1]

    @property
    def raw_max_high(self) -> float:
        return max(b.high for b in self.raw_bars)

    @property
    def raw_min_low(self) -> float:
        return min(b.low for b in self.raw_bars)

    def peak_raw(self, is_high: bool) -> RawBar:
        target = self.high if is_high else self.low
        for bar in reversed(self.raw_bars):
            if (bar.high if is_high else bar.low) == target:
                return bar
        # Fallback if a flat-bar edge case occurred
        return max(self.raw_bars, key=lambda b: b.high) if is_high else min(self.raw_bars, key=lambda b: b.low)


@dataclass
class FX:
    """Fractal (顶/底分型) enriched with czsc strength and overlap flags."""

    idx: int
    mark: FxType
    dt: datetime
    price: float
    high: float
    low: float
    power: FxPower
    has_overlap: bool
    power_volume: float
    elements: Tuple[MergedBar, MergedBar, MergedBar] = field(repr=False)
    center_bar: MergedBar = field(repr=False)
    power_reason: str = ""  # 第82课：分型力度判定依据

    @property
    def end_raw(self) -> RawBar:
        return self.elements[2].last_raw

    @property
    def raw_bars(self) -> List[RawBar]:
        out: List[RawBar] = []
        for mb in self.elements:
            out.extend(mb.raw_bars)
        return out


@dataclass
class FakeBi:
    """Internal sub-stroke connecting alternating fractals inside a Bi (from czsc)."""

    direction: Direction
    sdt: datetime
    edt: datetime
    high: float
    low: float
    power_price: float


@dataclass
class Bi:
    """Fused stroke (笔) combining chan.py rigor with czsc quantitative power metrics."""

    idx: int
    direction: Direction
    begin_mb: MergedBar = field(repr=False)
    end_mb: MergedBar = field(repr=False)
    is_sure: bool = True
    used_to_be_sure: bool = True
    sure_ends: List[MergedBar] = field(default_factory=list, repr=False)
    seg_idx: Optional[int] = None
    internal_fxs: List[FX] = field(default_factory=list, repr=False)
    fake_bis: List[FakeBi] = field(default_factory=list, repr=False)
    bsp: Optional[BSPoint] = field(default=None, repr=False)
    _merged_slice: List[MergedBar] = field(default_factory=list, repr=False)

    @property
    def is_up(self) -> bool:
        return self.direction == Direction.UP

    @property
    def is_down(self) -> bool:
        return self.direction == Direction.DOWN

    @property
    def begin_raw(self) -> RawBar:
        return self.begin_mb.peak_raw(is_high=self.is_down)

    @property
    def end_raw(self) -> RawBar:
        return self.end_mb.peak_raw(is_high=self.is_up)

    @property
    def begin_val(self) -> float:
        return self.begin_mb.low if self.is_up else self.begin_mb.high

    @property
    def end_val(self) -> float:
        return self.end_mb.high if self.is_up else self.end_mb.low

    @property
    def high(self) -> float:
        return self.end_mb.high if self.is_up else self.begin_mb.high

    @property
    def low(self) -> float:
        return self.begin_mb.low if self.is_up else self.end_mb.low

    @property
    def mid(self) -> float:
        return (self.high + self.low) * 0.5

    @property
    def sdt(self) -> datetime:
        return self.begin_raw.dt

    @property
    def edt(self) -> datetime:
        return self.end_raw.dt

    @property
    def power_price(self) -> float:
        return abs(self.end_val - self.begin_val)

    @property
    def change_pct(self) -> float:
        if self.begin_val == 0:
            return 0.0
        return (self.end_val - self.begin_val) / self.begin_val

    @property
    def amp_pct(self) -> float:
        base = self.begin_val if self.begin_val != 0 else 1e-9
        return self.power_price / abs(base)

    @property
    def merged_len(self) -> int:
        return max(1, self.end_mb.idx - self.begin_mb.idx + 1)

    @property
    def raw_bars(self) -> List[RawBar]:
        bars: List[RawBar] = []
        for mb in self._merged_slice:
            bars.extend(mb.raw_bars)
        return bars

    @property
    def inner_raw_bars(self) -> List[RawBar]:
        """Raw bars between begin_raw and end_raw inclusive."""
        b_idx = self.begin_raw.idx
        e_idx = self.end_raw.idx
        return [b for b in self.raw_bars if b_idx <= b.idx <= e_idx]

    @property
    def raw_len(self) -> int:
        return max(1, self.end_raw.idx - self.begin_raw.idx + 1)

    @property
    def power_volume(self) -> float:
        return sum(b.volume for b in self.inner_raw_bars)

    @property
    def power_amount(self) -> float:
        return sum(b.amount for b in self.inner_raw_bars)

    @property
    def volume_avg(self) -> float:
        return self.power_volume / self.raw_len

    @property
    def amount_avg(self) -> float:
        return self.power_amount / self.raw_len

    @property
    def turnrate_avg(self) -> float:
        vals = [b.turnover_rate for b in self.inner_raw_bars if b.turnover_rate is not None]
        return sum(vals) / len(vals) if vals else 0.0

    @property
    def snr(self) -> float:
        """Efficiency ratio in [0, 1]. Fixed upstream czsc quirk on n==1."""
        bars = self.inner_raw_bars
        if len(bars) == 0:
            return 0.0
        if len(bars) == 1:
            return 1.0 if bars[0].body > 0 else 0.0
        denom = sum(b.body for b in bars)
        if denom <= 1e-12:
            return 0.0
        return min(1.0, abs(bars[-1].close - bars[0].open) / denom)

    @property
    def slope(self) -> float:
        """OLS slope of close prices across inner_raw_bars (price units per bar)."""
        bars = self.inner_raw_bars
        n = len(bars)
        if n < 2:
            return 0.0
        x_mean = (n - 1) * 0.5
        y_mean = sum(b.close for b in bars) / n
        num = sum((i - x_mean) * (b.close - y_mean) for i, b in enumerate(bars))
        den = sum((i - x_mean) ** 2 for i in range(n))
        return num / den if den > 1e-12 else 0.0

    @property
    def slope_pct(self) -> float:
        """Scale-invariant normalized slope (% move per bar)."""
        return self.amp_pct / self.raw_len * (1.0 if self.is_up else -1.0)

    @property
    def angle_deg(self) -> float:
        """Normalized angle in degrees (atan(slope_pct * 100)) avoiding mixed units."""
        import math

        return math.degrees(math.atan(self.slope_pct * 100.0))

    @property
    def rsq(self) -> float:
        """R^2 linearity of close prices along the stroke."""
        bars = self.inner_raw_bars
        n = len(bars)
        if n < 2:
            return 0.0
        y = [b.close for b in bars]
        x_mean = (n - 1) * 0.5
        y_mean = sum(y) / n
        ss_xx = sum((i - x_mean) ** 2 for i in range(n))
        ss_tot = sum((v - y_mean) ** 2 for v in y)
        if ss_xx <= 1e-12 or ss_tot <= 1e-12:
            return 0.0
        slp = sum((i - x_mean) * (v - y_mean) for i, v in enumerate(y)) / ss_xx
        intercept = y_mean - slp * x_mean
        ss_err = sum((v - (slp * i + intercept)) ** 2 for i, v in enumerate(y))
        return max(0.0, min(1.0, 1.0 - ss_err / ss_tot))

    @property
    def acceleration(self) -> float:
        """Quadratic curvature coeff a of close = a*x^2 + b*x + c (normalized by price)."""
        bars = self.inner_raw_bars
        n = len(bars)
        if n < 3:
            return 0.0
        import numpy as np

        y0 = bars[0].close if bars[0].close != 0 else 1.0
        x = np.arange(n, dtype=float)
        y = np.array([b.close / y0 for b in bars], dtype=float)
        try:
            coeffs = np.polyfit(x, y, 2)
            return float(coeffs[0])
        except Exception:
            return 0.0

    def macd_area(self) -> float:
        """Same-sign MACD histogram area across inner_raw_bars (positive magnitude)."""
        s = 0.0
        for b in self.inner_raw_bars:
            m = b.ind.macd
            if (self.is_down and m < 0) or (self.is_up and m > 0):
                s += abs(m)
        return max(s, 1e-7)

    def macd_peak(self) -> float:
        """Peak same-sign |MACD histogram| inside stroke."""
        peak = 1e-7
        for b in self.inner_raw_bars:
            m = b.ind.macd
            if (self.is_down and m < 0) or (self.is_up and m > 0):
                if abs(m) > peak:
                    peak = abs(m)
        return peak

    def macd_half_area(self, is_reverse: bool) -> float:
        """Continuous same-sign histogram segment from start (obverse) or end (reverse)."""
        bars = self.inner_raw_bars
        if not bars:
            return 1e-7
        seq = list(reversed(bars)) if is_reverse else bars
        anchor = seq[0].ind.macd
        if anchor == 0:
            return 1e-7
        s = 0.0
        for b in seq:
            m = b.ind.macd
            if m * anchor > 0:
                s += abs(m)
            else:
                break
        return max(s, 1e-7)

    def macd_diff_range(self) -> float:
        bars = self.inner_raw_bars
        if not bars:
            return 0.0
        vals = [b.ind.macd for b in bars]
        return max(vals) - min(vals)

    def dif_extreme(self) -> float:
        bars = self.inner_raw_bars
        if not bars:
            return 0.0
        vals = [b.ind.dif for b in bars]
        return max(vals) if self.is_up else min(vals)

    def rsi_metric(self) -> float:
        bars = self.inner_raw_bars
        if not bars:
            return 50.0
        vals = [b.ind.rsi for b in bars]
        return 10000.0 / (max(min(vals), 1e-4)) if self.is_down else max(vals)

    def power_metric(self, algo: str, is_reverse: bool = False) -> float:
        """Unified kinetic metric for divergence comparison (14 factors)."""
        if algo == "peak":
            return self.macd_peak()
        if algo == "area":
            return self.macd_half_area(is_reverse)
        if algo == "full_area":
            return self.macd_area()
        if algo == "diff":
            return max(self.macd_diff_range(), 1e-7)
        if algo == "slope":
            return max(abs(self.slope_pct), 1e-7)
        if algo == "amp":
            return max(self.amp_pct, 1e-7)
        if algo == "volume":
            return max(self.power_volume, 1e-7)
        if algo == "amount":
            return max(self.power_amount, 1e-7)
        if algo == "volume_avg":
            return max(self.volume_avg, 1e-7)
        if algo == "amount_avg":
            return max(self.amount_avg, 1e-7)
        if algo == "turnrate_avg":
            return max(self.turnrate_avg, 1e-7)
        if algo == "rsi":
            return max(self.rsi_metric(), 1e-7)
        if algo == "rsq":
            return max(self.rsq, 1e-7)
        if algo == "snr":
            return max(self.snr, 1e-7)
        raise ValueError(f"Unsupported power algo: {algo!r}")


@dataclass
class UnfinishedBi:
    """Real-time tracking of the unfinished stroke (UBI) after the last confirmed Bi."""

    direction: Direction
    bars_merged: List[MergedBar] = field(default_factory=list, repr=False)
    raw_bars: List[RawBar] = field(default_factory=list, repr=False)
    fxs: List[FX] = field(default_factory=list, repr=False)
    last_bi_extend: bool = False

    @property
    def merged_len(self) -> int:
        return len(self.bars_merged)

    @property
    def raw_len(self) -> int:
        return len(self.raw_bars)

    @property
    def high(self) -> float:
        return max((b.high for b in self.raw_bars), default=0.0)

    @property
    def low(self) -> float:
        return min((b.low for b in self.raw_bars), default=0.0)

    @property
    def power_price(self) -> float:
        return max(0.0, self.high - self.low)

    @property
    def last_fx(self) -> Optional[FX]:
        return self.fxs[-1] if self.fxs else None


@dataclass
class TrendLine:
    """Support/resistance trendline computed inside a segment (from chan.py)."""

    side: TrendLineSide
    anchor_x: int
    anchor_y: float
    slope: float  # price change per bar idx

    def value_at(self, bar_idx: int) -> float:
        return self.anchor_y + self.slope * (bar_idx - self.anchor_x)


@dataclass
class EigenElement:
    """Characteristic-sequence element wrapping one or more strokes/segments."""

    dir: KlineDir
    items: List[Any] = field(default_factory=list)
    high: float = 0.0
    low: float = 0.0
    fx: FxType = FxType.UNKNOWN
    gap: bool = False


@dataclass
class EigenFX:
    """Characteristic-sequence fractal used by chan.py segment confirmation."""

    seg_dir: Direction
    elements: Tuple[EigenElement, EigenElement, EigenElement] = field(repr=False)
    gap: bool = False
    fx_type: FxType = FxType.UNKNOWN


@dataclass
class Seg:
    """Segment (线段) supporting both bi-segments and recursive seg-segments (segseg)."""

    idx: int
    direction: Direction
    start_line: Any = field(repr=False)
    end_line: Any = field(repr=False)
    is_sure: bool = True
    used_to_be_sure: bool = True
    reason: str = "normal"
    line_list: List[Any] = field(default_factory=list, repr=False)
    zs_list: List[ZS] = field(default_factory=list, repr=False)
    eigen_fx: Optional[EigenFX] = field(default=None, repr=False)
    support_tl: Optional[TrendLine] = None
    resistance_tl: Optional[TrendLine] = None
    bsp: Optional[BSPoint] = field(default=None, repr=False)
    seg_idx: Optional[int] = None

    @property
    def is_up(self) -> bool:
        return self.direction == Direction.UP

    @property
    def is_down(self) -> bool:
        return self.direction == Direction.DOWN

    @property
    def begin_raw(self) -> RawBar:
        return self.start_line.begin_raw

    @property
    def end_raw(self) -> RawBar:
        return self.end_line.end_raw

    @property
    def begin_val(self) -> float:
        return self.start_line.begin_val

    @property
    def end_val(self) -> float:
        return self.end_line.end_val

    @property
    def high(self) -> float:
        return self.end_val if self.is_up else self.begin_val

    @property
    def low(self) -> float:
        return self.begin_val if self.is_up else self.end_val

    @property
    def raw_high(self) -> float:
        if not self.line_list:
            return self.high
        return max(max(x.begin_val, x.end_val, getattr(x, "high", x.end_val)) for x in self.line_list)

    @property
    def raw_low(self) -> float:
        if not self.line_list:
            return self.low
        return min(min(x.begin_val, x.end_val, getattr(x, "low", x.begin_val)) for x in self.line_list)

    @property
    def extremum_at_endpoint(self) -> bool:
        """第78课：线段实际高低点是否位于端点（非端点时按第78课标准化为端点区间）。"""
        return abs(self.raw_high - self.high) < 1e-9 and abs(self.raw_low - self.low) < 1e-9

    @property
    def amp_pct(self) -> float:
        return abs(self.end_val - self.begin_val) / max(abs(self.begin_val), 1e-9)

    @property
    def raw_len(self) -> int:
        return max(1, self.end_raw.idx - self.begin_raw.idx + 1)

    def power_metric(self, algo: str, is_reverse: bool = False) -> float:
        if algo == "amp":
            return max(self.amp_pct, 1e-7)
        return max(self.amp_pct / self.raw_len, 1e-7)

    @property
    def multi_bi_zs_list(self) -> List[ZS]:
        return [z for z in self.zs_list if not z.is_one_bi_zs]


@dataclass
class ZS:
    """Central Pivot (中枢) uniting chan.py and czsc notation (ZD/ZG/ZZ/DD/GG)."""

    idx: int
    zd: float  # low of core overlap
    zg: float  # high of core overlap
    dd: float  # lowest extreme across all member lines
    gg: float  # highest extreme across all member lines
    begin_line: Any = field(repr=False)
    end_line: Any = field(repr=False)
    is_sure: bool = True
    is_seg_zs: bool = False
    lines: List[Any] = field(default_factory=list, repr=False)
    line_in: Optional[Any] = field(default=None, repr=False)
    line_out: Optional[Any] = field(default=None, repr=False)
    sub_zs_list: List[ZS] = field(default_factory=list, repr=False)
    seg_idx: Optional[int] = None

    @property
    def zz(self) -> float:
        return (self.zd + self.zg) * 0.5

    @property
    def low(self) -> float:
        return self.zd

    @property
    def high(self) -> float:
        return self.zg

    @property
    def mid(self) -> float:
        return self.zz

    @property
    def peak_low(self) -> float:
        return self.dd

    @property
    def peak_high(self) -> float:
        return self.gg

    @property
    def sdt(self) -> datetime:
        return self.begin_line.begin_raw.dt

    @property
    def edt(self) -> datetime:
        return self.end_line.end_raw.dt

    @property
    def is_one_bi_zs(self) -> bool:
        return self.begin_line.idx == self.end_line.idx

    @property
    def line_count(self) -> int:
        return len(self.lines)

    @property
    def is_valid_multi(self) -> bool:
        return not self.is_one_bi_zs and self.zg > self.zd and len(self.lines) >= 2

    @property
    def extension_count(self) -> int:
        """第20/33课：中枢延伸段数（形成中枢本身的三段之外多出的次级别走势数）。"""
        return max(0, len(self.lines) - 3)

    @property
    def is_extension(self) -> bool:
        return len(self.lines) > 3

    @property
    def is_expanded(self) -> bool:
        """第20课：由两个及以上同级别中枢扩张合并而来。"""
        return bool(self.sub_zs_list)

    @property
    def is_level_upgraded(self) -> bool:
        """第33课：延伸超过5段（出现6段延伸，加上形成中枢的3段共9段）构成更大级别中枢。"""
        return len(self.lines) >= 9

    @property
    def effective_bounds(self) -> Tuple[float, float]:
        """当前生效的中枢区间：9段升级后取更大级别中枢区间（第33课），否则取本级别 ZD/ZG。"""
        if self.is_level_upgraded:
            b = self.upgrade_bounds()
            if b is not None:
                return b
        return (self.zd, self.zg)

    @property
    def effective_zd(self) -> float:
        return self.effective_bounds[0]

    @property
    def effective_zg(self) -> float:
        return self.effective_bounds[1]

    @property
    def effective_zz(self) -> float:
        z = self.effective_bounds
        return (z[0] + z[1]) * 0.5

    def upgrade_bounds(self) -> Optional[Tuple[float, float]]:
        """第33课：9段升级后的更大级别中枢区间（每3段构成一个次级别中枢，取三者重叠）。"""
        if len(self.lines) < 9:
            return None
        groups: List[Tuple[float, float]] = []
        for i in range(0, len(self.lines) - 2, 3):
            grp = self.lines[i : i + 3]
            lo = max(x.low for x in grp)
            hi = min(x.high for x in grp)
            if hi <= lo:
                return None
            groups.append((lo, hi))
        if not groups:
            return None
        lo = max(g[0] for g in groups)
        hi = min(g[1] for g in groups)
        return (lo, hi) if hi > lo else None

    @property
    def height_pct(self) -> float:
        return (self.zg - self.zd) / max(abs(self.zd), 1e-9)

    @property
    def amplitude_pct(self) -> float:
        return (self.gg - self.dd) / max(abs(self.dd), 1e-9)

    @property
    def is_symmetry(self) -> bool:
        """Symmetry pivot check (from czsc is_symmetry_zs with CV <= 0.3)."""
        if len(self.lines) < 3 or len(self.lines) % 2 == 0:
            return False
        if max(x.low for x in self.lines) > min(x.high for x in self.lines):
            return False
        powers = [getattr(x, "power_price", abs(x.end_val - x.begin_val)) for x in self.lines]
        mean_p = sum(powers) / len(powers)
        if mean_p <= 1e-9:
            return False
        var = sum((p - mean_p) ** 2 for p in powers) / len(powers)
        return (var ** 0.5) / mean_p <= 0.3

    @property
    def space_ratio(self) -> Optional[float]:
        """Exit extension space vs entry extension space ratio (from czsc zdy_zs_space)."""
        if self.line_in is None or self.line_out is None:
            return None
        if self.line_out.is_up:
            in_space = max(0.0, self.zd - self.line_in.low)
            out_space = max(0.0, self.line_out.high - self.zg)
        else:
            in_space = max(0.0, self.line_in.high - self.zg)
            out_space = max(0.0, self.zd - self.line_out.low)
        if in_space <= 1e-9:
            return None
        return out_space / in_space


@dataclass
class BSPoint:
    """Theoretical structural buy/sell point (bi-level or seg-level)."""

    line: Any = field(repr=False)
    raw_bar: RawBar = field(repr=False)
    is_buy: bool = True
    types: List[BspType] = field(default_factory=list)
    is_seg_bsp: bool = False
    is_sure: bool = True
    relate_bsp1_idx: Optional[int] = None
    features: Dict[str, float] = field(default_factory=dict)
    divergence_kind: str = ""  # 第27/37课：趋势背驰 | 盘整背驰
    zs_cnt_before: int = 0  # 背驰前同向中枢数量

    @property
    def type_str(self) -> str:
        prefix = "※" if self.is_seg_bsp else ""
        side = "B" if self.is_buy else "S"
        return f"{prefix}{side}" + ",".join(t.value for t in self.types)

    @property
    def price(self) -> float:
        return self.raw_bar.low if self.is_buy else self.raw_bar.high


@dataclass
class GapInfo:
    """Price gap tracker (from czsc check_gap_info)."""

    kind: str  # "up" | "down"
    dt: datetime
    bar_idx: int
    low: float
    high: float
    delta_pct: float
    is_covered: bool
    cover_dt: Optional[datetime] = None
    # 第77课缺口分类：突破性/中继性/衰竭性/普通
    gap_type: str = ""
    post_cover_new_extreme: Optional[bool] = None
    note: str = ""


@dataclass
class SRZone:
    """Support / Resistance price zone synthesized from multiple algorithms."""

    kind: str  # "support" | "resistance"
    price: float
    low: float
    high: float
    distance_pct: float  # (price - close) / close
    strength: float  # 0..100
    sources: List[str] = field(default_factory=list)
    description: str = ""


@dataclass
class SignalItem:
    """Structured analysis finding (used for opportunities, risks, patterns, divergences)."""

    code: str
    name: str
    category: SignalCategory
    direction: str  # "bullish" | "bearish" | "neutral" | "warning"
    score: float  # 0..100 strength/urgency
    confidence: str  # "confirmed" | "tentative" | "warning"
    description: str
    source_repo: str  # "chan.py" | "czsc" | "fused"
    price_anchor: Optional[float] = None
    stop_loss: Optional[float] = None
    target_price: Optional[float] = None
    rr_ratio: Optional[float] = None
    bars_ago: Optional[int] = None
    meta: Dict[str, Any] = field(default_factory=dict)


@dataclass
class PositionReport:
    """【维度1：位置】Comprehensive structural & quantitative position assessment."""

    current_price: float
    as_of: str
    freq: str
    # Relative to active / latest pivot
    pivot_zone: str  # "above_gg" | "above_zg" | "upper_half" | "lower_half" | "below_zd" | "below_dd" | "no_pivot"
    pivot_zone_zh: str
    pivot_level_upgraded: bool = False
    active_zs: Optional[Dict[str, Any]] = None
    distance_to_zd_pct: Optional[float] = None
    distance_to_zz_pct: Optional[float] = None
    distance_to_zg_pct: Optional[float] = None
    # Relative to segment & trendline
    seg_position: str = ""
    seg_retracement_pct: Optional[float] = None
    support_tl_price: Optional[float] = None
    resistance_tl_price: Optional[float] = None
    # Relative to bi & UBI
    bi_status: str = ""
    bi_direction: str = ""
    ubi_direction: str = ""
    ubi_merged_len: int = 0
    ubi_raw_len: int = 0
    # Range & indicator percentiles
    price_percentile_60: Optional[float] = None
    price_percentile_120: Optional[float] = None
    price_percentile_all: Optional[float] = None
    ema20_bias_pct: Optional[float] = None
    ema20_bias_percentile: Optional[float] = None
    dif_layer: str = ""
    dif_value: float = 0.0
    boll_position_pct: Optional[float] = None
    boll_power: str = ""
    # Cost / chip position
    chip_profit_ratio: Optional[float] = None
    chip_poc_price: Optional[float] = None
    chip_concentration_70: Optional[float] = None
    amv_position: str = ""
    # Support & resistance
    nearest_support: Optional[Dict[str, Any]] = None
    nearest_resistance: Optional[Dict[str, Any]] = None
    support_zones: List[SRZone] = field(default_factory=list)
    resistance_zones: List[SRZone] = field(default_factory=list)
    rr_to_sr: Optional[float] = None
    # Uncovered gaps
    nearest_up_gap_above: Optional[Dict[str, Any]] = None
    nearest_down_gap_below: Optional[Dict[str, Any]] = None
    # 第92课：中枢震荡监视器（Z 与 Zn 序列）
    pivot_monitor: Dict[str, Any] = field(default_factory=dict)
    # 第77课：缺口完全分类（突破/中继/衰竭/普通）
    gap_classification: List[Dict[str, Any]] = field(default_factory=list)
    summary: str = ""


@dataclass
class TypeReport:
    """【维度2：类型】Trend / Consolidation / Pattern / Regime classification."""

    regime: TrendRegime
    regime_zh: str
    pivot_count_in_seg: int
    total_valid_zs_count: int
    is_symmetry_zs: bool
    current_seg_dir: str
    current_seg_is_sure: bool
    current_segseg_dir: str
    current_bi_dir: str
    current_bi_is_sure: bool
    last_fx_summary: str
    bi_trend_channel: str
    overlap_balance_type: str  # 3-bar overlap balance classification
    three_bi_pattern: str
    five_bi_pattern: str
    multi_bi_patterns: List[str] = field(default_factory=list)
    ma_alignment: str = ""
    ma_cohesion: str = ""  # 粘合 | 扩散 | 中性
    boll_state: str = ""
    curvature_state: str = ""  # 加速上涨 / 减速上涨 / 加速下跌 / 减速下跌
    tnr_value: float = 0.0
    tnr_regime: str = ""
    last_bi_quality: Dict[str, Any] = field(default_factory=dict)
    volatility_state: str = ""  # 低波动 | 中波动 | 高波动 (strictly causal rolling quantile)
    volatility_percentile: Optional[float] = None
    low_trend_state: str = ""  # 阴跌趋势 / 小阳趋势 / 无
    # ---- 108课原文结构规则 ----
    bi_state: Dict[str, Any] = field(default_factory=dict)  # 第91课 笔定理四状态
    zs_relation: str = ""  # 第20课定理二：最新两中枢关系
    zs_level_upgrade: str = ""  # 第33课：延伸超5段/9段升级
    same_level_decomposition: Dict[str, Any] = field(default_factory=dict)  # 第38-40课 同级别分解
    divergence_evolution: Dict[str, Any] = field(default_factory=dict)  # 第29课 背驰后三种演化
    zhongyin_state: Dict[str, Any] = field(default_factory=dict)  # 第89/90/99课 中阴阶段
    multi_interpretation: Dict[str, Any] = field(default_factory=dict)  # 第33/36课 走势多义性与结合律
    associativity: Dict[str, Any] = field(default_factory=dict)  # 第33/36课 结合律动态重组（与 multi_interpretation["associativity"] 同构）
    summary: str = ""


@dataclass
class OpportunityReport:
    """【维度3：机会】Aggregated bullish setups, BSPs, confirmations & reward/risk."""

    score: float  # 0..100
    level: str  # "strong" | "moderate" | "weak" | "none"
    level_zh: str
    primary_setup: str
    suggested_entry_zone: Optional[Tuple[float, float]] = None
    suggested_stop_loss: Optional[float] = None
    suggested_target: Optional[float] = None
    risk_reward_ratio: Optional[float] = None
    items: List[SignalItem] = field(default_factory=list)
    summary: str = ""


@dataclass
class RiskReport:
    """【维度4：风险】Aggregated bearish threats, divergences, repaint & liquidity risks."""

    score: float  # 0..100
    level: RiskLevel
    level_zh: str
    primary_risk: str
    invalidation_price: Optional[float] = None
    structural_stop_price: Optional[float] = None
    has_repaint_risk: bool = False
    items: List[SignalItem] = field(default_factory=list)
    summary: str = ""


@dataclass
class MultiLevelReport:
    """Cross-timeframe bidirectional influence: 小→大逐级传导 + 大→小约束 (区间套/中枢共振)."""

    levels: List[str] = field(default_factory=list)
    alignment_state: str = ""  # 多头共振 | 空头共振 | 大小背离 | 震荡分化
    zs_resonance: str = "无"
    vibrate_signal: str = "无"
    macd_resonance: str = "无"
    interval_nesting: List[str] = field(default_factory=list)
    per_level_snapshot: List[Dict[str, Any]] = field(default_factory=list)
    # 小→大逐级传导
    propagation_chain: List[Dict[str, Any]] = field(default_factory=list)
    transmission_depth: int = 0
    small_to_large_warning: str = "无"
    # 大→小约束与区间套
    top_down_constraints: List[Dict[str, Any]] = field(default_factory=list)
    qjt_confirmations: List[str] = field(default_factory=list)
    # 第91课：相邻级别笔状态表里关系（四状态转移）
    bi_state_relations: List[Dict[str, Any]] = field(default_factory=list)
    # 第90课：中阴阶段与高级别BOLL收口提示
    zhongyin_hint: str = ""
    composite_view: str = ""
    items: List[SignalItem] = field(default_factory=list)
    summary: str = ""


@dataclass
class ParentChildReport:
    """父级—次级递归分析（第17/18/20/24/29/53/61/89/91课）。

    父级别走势由次级别走势类型递归构成：父级别笔/线段内部是次级别走势，
    次级别背驰/买卖点用于确认父级别买卖点（区间套）。
    """

    parent_freq: str
    child_freq: str
    parent_trend: str = ""
    child_trend: str = ""
    parent_pivot: Optional[Dict[str, Any]] = None
    parent_legs: List[Dict[str, Any]] = field(default_factory=list)
    parent_bsps: List[Dict[str, Any]] = field(default_factory=list)
    linkage_status: str = ""
    linkage_direction: str = ""
    linkage_detail: str = ""
    recursive_chain: List[Dict[str, Any]] = field(default_factory=list)
    parent_child_bi_state: Dict[str, Any] = field(default_factory=dict)
    summary: str = ""


@dataclass
class LevelInfluenceReport:
    """多级别父级—次级互相影响报告（1m/5m/15m/30m/60m/日线，第17/18/20/24/29/44/61/89/91/102课）。"""

    levels: List[str] = field(default_factory=list)
    level_states: List[Dict[str, Any]] = field(default_factory=list)
    pair_relations: List[Dict[str, Any]] = field(default_factory=list)
    chain_confirmations: List[Dict[str, Any]] = field(default_factory=list)
    chain_status: str = ""
    chain_depth: int = 0
    small_to_large: Dict[str, Any] = field(default_factory=dict)
    high_to_low: Dict[str, Any] = field(default_factory=dict)
    recursive_checks: List[Dict[str, Any]] = field(default_factory=list)
    composite: str = ""
    items: List[SignalItem] = field(default_factory=list)


@dataclass
class AnalysisReport:
    """Complete pure K-line Chanlun stock analysis output."""

    symbol: str
    freq: str
    as_of: str
    bar_count: int
    current_price: float
    bias: BiasStance
    bias_zh: str
    net_score: float  # -100 (extreme bearish) .. +100 (extreme bullish)
    confidence_note: str
    position: PositionReport
    structure_type: TypeReport
    opportunities: OpportunityReport
    risks: RiskReport
    multi_level: Optional[MultiLevelReport] = None
    parent_child: Optional[ParentChildReport] = None
    level_influence: Optional[LevelInfluenceReport] = None
    decision_boundaries: List[str] = field(default_factory=list)  # 完全分类分段边界
    data_quality_warnings: List[str] = field(default_factory=list)
    element_counts: Dict[str, int] = field(default_factory=dict)
    raw_summary: str = ""
    # 原文规则补遗（第46/93/106/107/108课）：均线轮动、笔状态情景、趋势形成/被反回来、底部/顶部构造
    lesson_rules: Dict[str, Any] = field(default_factory=dict)
    # 第46课：用 30 分钟 K 线对交易日做每日走势分类（无30m数据时 available=False）
    daily_from_30m: Dict[str, Any] = field(default_factory=dict)
    # 递归分解链（第17/18/20/24/29/53/61/89/91课）：父级别→次级别递归构造链、覆盖与各层计数
    recursive: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return to_dict_safe(self)

    def to_markdown(self) -> str:
        from ..analyzers.formatter import format_report_markdown

        return format_report_markdown(self)

    def to_text(self) -> str:
        from ..analyzers.formatter import format_report_text

        return format_report_text(self)
