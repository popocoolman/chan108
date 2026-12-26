from __future__ import annotations

from functools import cached_property
from typing import Any, Dict, List, Optional, Tuple

from ..config import ChanConfig
from ..core.enums import Freq, FxType
from ..core.engine import ChanEngine
from ..core.indicators import chip_distribution_triangle, compute_amv
from ..core.models import FX, Bi, GapInfo, RawBar, SRZone, Seg, ZS
from ..core.time_utils import format_dt


class AnalysisContext:
    """Read-only view over a finalized ChanEngine shared by all analyzers.

    All derived quantities are computed strictly from bars up to the last bar
    (causal). Expensive aggregates (chip distribution, support/resistance zones)
    are cached per context instance.
    """

    def __init__(
        self,
        engine: ChanEngine,
        config: Optional[ChanConfig] = None,
        symbol: str = "",
        freq: Optional[Freq] = None,
    ) -> None:
        self.engine = engine
        self.config = config or engine.config
        self.symbol = symbol or engine.symbol
        self.freq = freq or engine.freq
        self.raw_bars: List[RawBar] = engine.raw_bars
        self.merged_bars = engine.merged_bars
        self.opens = [b.open for b in self.raw_bars]
        self.highs = [b.high for b in self.raw_bars]
        self.lows = [b.low for b in self.raw_bars]
        self.closes = [b.close for b in self.raw_bars]
        self.volumes = [b.volume for b in self.raw_bars]
        self.amounts = [b.amount for b in self.raw_bars]

    # ---- basic accessors ----

    @property
    def bar_count(self) -> int:
        return len(self.raw_bars)

    @property
    def last_idx(self) -> int:
        return len(self.raw_bars) - 1

    @property
    def last_bar(self) -> RawBar:
        return self.raw_bars[-1]

    @property
    def close(self) -> float:
        return self.raw_bars[-1].close

    @property
    def is_daily_or_higher(self) -> bool:
        return not self.freq.is_intraday

    @property
    def as_of(self) -> str:
        return format_dt(self.last_bar.dt, self.is_daily_or_higher)

    def bars_ago(self, raw_idx: int) -> int:
        return max(0, self.last_idx - raw_idx)

    # ---- engine collections ----

    @property
    def bis(self) -> List[Bi]:
        return self.engine.bi_list

    @property
    def sure_bis(self) -> List[Bi]:
        return self.engine.finished_bis

    @property
    def segs(self) -> List[Seg]:
        return self.engine.seg_list

    @property
    def segsegs(self) -> List[Seg]:
        return self.engine.segseg_list

    @property
    def valid_zs(self) -> List[ZS]:
        return self.engine.valid_zs_list

    @property
    def current_seg(self) -> Optional[Seg]:
        return self.engine.current_seg

    @property
    def last_sure_seg(self) -> Optional[Seg]:
        return self.engine.last_sure_seg

    @property
    def ubi(self):
        return self.engine.ubi

    @property
    def gaps(self) -> List[GapInfo]:
        return self.engine.gaps

    @property
    def alt_fxs(self) -> List[FX]:
        return self.engine.alt_fx_list

    @property
    def active_zs(self) -> Optional[ZS]:
        """Latest valid multi-line pivot (falls back to latest raw pivot)."""
        if self.valid_zs:
            return self.valid_zs[-1]
        if self.engine.zs_list:
            return self.engine.zs_list[-1]
        return None

    def zs_in_seg(self, seg_idx: Optional[int]) -> List[ZS]:
        if seg_idx is None:
            return []
        return [z for z in self.valid_zs if z.seg_idx == seg_idx]

    # ---- fractal helpers (czsc fx_raw_bars analog) ----

    def bi_end_fx(self, bi: Bi) -> Optional[FX]:
        """Locate the fractal that confirms the end of a Bi."""
        for fx in reversed(bi.internal_fxs):
            if fx.center_bar is bi.end_mb:
                return fx
        for fx in reversed(self.alt_fxs):
            if fx.center_bar is bi.end_mb:
                return fx
        return None

    def bi_begin_fx(self, bi: Bi) -> Optional[FX]:
        for fx in bi.internal_fxs:
            if fx.center_bar is bi.begin_mb:
                return fx
        for fx in self.alt_fxs:
            if fx.center_bar is bi.begin_mb:
                return fx
        return None

    def last_fx(self, mark: Optional[FxType] = None) -> Optional[FX]:
        for fx in reversed(self.alt_fxs):
            if mark is None or fx.mark == mark:
                return fx
        return None

    # ---- derived aggregates ----

    @cached_property
    def chip(self) -> Dict[str, Any]:
        """Triangular chip distribution over the most recent ~250 bars."""
        if not self.config.cal_chip_dist or not self.raw_bars:
            return {"available": False, "poc_price": None, "profit_ratio": None, "concentration_70": None, "band_70": None}
        window = min(len(self.raw_bars), 250)
        return chip_distribution_triangle(
            self.highs[-window:],
            self.lows[-window:],
            self.volumes[-window:],
            self.close,
            num_bins=self.config.chip_bins,
            decay_factor=self.config.chip_decay,
        )

    @cached_property
    def amv(self) -> Tuple[Optional[float], Optional[float]]:
        return compute_amv(self.opens, self.closes, self.amounts, n=30, m=120)

    @cached_property
    def sr_zones(self) -> Tuple[List[SRZone], List[SRZone]]:
        """Synthesized support (desc by price) and resistance (asc by price) zones."""
        from .levels import build_sr_zones

        return build_sr_zones(self)

    @property
    def supports(self) -> List[SRZone]:
        return self.sr_zones[0]

    @property
    def resistances(self) -> List[SRZone]:
        return self.sr_zones[1]

    @property
    def nearest_support(self) -> Optional[SRZone]:
        return self.supports[0] if self.supports else None

    @property
    def nearest_resistance(self) -> Optional[SRZone]:
        return self.resistances[0] if self.resistances else None

    def element_counts(self) -> Dict[str, int]:
        return {
            "raw_bars": len(self.raw_bars),
            "merged_bars": len(self.merged_bars),
            "fx": len(self.engine.fx_list),
            "bi": len(self.engine.bi_list),
            "sure_bi": len(self.engine.finished_bis),
            "seg": len(self.engine.seg_list),
            "segseg": len(self.engine.segseg_list),
            "zs": len(self.engine.zs_list),
            "valid_zs": len(self.valid_zs),
            "seg_zs": len(self.engine.segzs_list),
            "bsp": len(self.engine.bs_points),
            "seg_bsp": len(self.engine.seg_bs_points),
            "gaps": len(self.engine.gaps),
        }
