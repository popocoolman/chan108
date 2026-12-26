from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .core.enums import (
    BiFxCheck,
    BspType,
    LeftSegMethod,
    Market,
    PowerAlgo,
    SegAlgo,
    ZsAlgo,
    ZsCombineMode,
)


@dataclass
class BSPointConfig:
    """Typed buy/sell point configuration for one side (buy or sell)."""

    divergence_rate: float = 0.9
    min_zs_cnt: int = 1
    bsp1_only_multibi_zs: bool = True
    max_bs2_rate: float = 0.9999
    # 第24/25课：标准背驰以「C段MACD柱子面积 < A段面积」比较，默认使用全段同向柱面积
    macd_algo: PowerAlgo = PowerAlgo.FULL_AREA
    bs1_peak: bool = True
    target_types: Tuple[BspType, ...] = (
        BspType.T1,
        BspType.T1P,
        BspType.T2,
        BspType.T2S,
        BspType.T3A,
        BspType.T3B,
    )
    # 第101课严格口径：二类买卖点必须跟随有效的一类买卖点（笔级与线段级默认严格）；
    # 显式设为 False 可回到 chan.py 旧的宽松口径（允许未关联一类买卖点的二/类二点）。
    bsp2_follow_1: bool = True
    bsp3_follow_1: bool = False
    bsp3_peak: bool = False
    # 第101课严格口径：类二买卖点必须跟随结构上有效的二类买卖点；False 回旧宽松口径。
    bsp2s_follow_2: bool = True
    max_bsp2s_lv: Optional[int] = None
    strict_bsp3: bool = False
    bsp3a_max_zs_cnt: int = 1

    def __post_init__(self) -> None:
        if self.max_bs2_rate > 1.0 or self.max_bs2_rate <= 0:
            raise ValueError(f"max_bs2_rate must be in (0, 1], got {self.max_bs2_rate}")
        if self.bsp3a_max_zs_cnt < 1:
            raise ValueError(f"bsp3a_max_zs_cnt must be >= 1, got {self.bsp3a_max_zs_cnt}")


@dataclass
class ChanConfig:
    """Unified, safe, strongly-typed configuration replacing chan.py exec()-based config."""

    # Inclusion / FX / Bi
    bi_algo: str = "normal"  # "normal" | "fx"
    bi_strict: bool = True
    bi_min_merged_len: int = 5  # >=5 merged bars (inclusive endpoints) when bi_strict=True (chan.py span>=4)
    bi_fx_check: BiFxCheck = BiFxCheck.STRICT
    gap_as_kl: bool = True
    bi_end_is_peak: bool = True
    bi_allow_sub_peak: bool = True
    czsc_min_bi_len: int = 6  # Used only when comparing/running czsc-style check helper

    # Segment (chan.py CEigenFX)
    seg_algo: SegAlgo = SegAlgo.CHAN
    left_seg_method: LeftSegMethod = LeftSegMethod.PEAK
    cal_segseg: bool = True

    # Pivot (ZS)
    zs_algo: ZsAlgo = ZsAlgo.NORMAL
    zs_combine: bool = True
    zs_combine_mode: ZsCombineMode = ZsCombineMode.ZS
    one_bi_zs: bool = False
    symmetry_zs_th: float = 0.3

    # BSP (bi-level & seg-level)
    bi_buy_conf: BSPointConfig = field(default_factory=BSPointConfig)
    bi_sell_conf: BSPointConfig = field(default_factory=BSPointConfig)
    seg_buy_conf: BSPointConfig = field(
        default_factory=lambda: BSPointConfig(
            macd_algo=PowerAlgo.SLOPE,
            bsp1_only_multibi_zs=False,
            divergence_rate=float("inf"),
        )
    )
    seg_sell_conf: BSPointConfig = field(
        default_factory=lambda: BSPointConfig(
            macd_algo=PowerAlgo.SLOPE,
            bsp1_only_multibi_zs=False,
            divergence_rate=float("inf"),
        )
    )

    # Indicators
    macd_fast: int = 12
    macd_slow: int = 26
    macd_signal: int = 9
    boll_period: int = 20
    ma_periods: Tuple[int, ...] = (5, 10, 13, 20, 21, 34, 55, 60, 120, 233)
    rsi_period: int = 14
    rsi_short_period: int = 6
    kdj_period: int = 9
    cci_period: int = 14
    atr_period: int = 14
    tnr_period: int = 14
    cal_demark: bool = True
    demark_len: int = 9
    demark_setup_bias: int = 4
    demark_countdown_bias: int = 2
    demark_max_countdown: int = 13

    # Chip distribution
    cal_chip_dist: bool = True
    chip_decay: float = 0.96
    chip_bins: int = 100

    # Market & validation
    market: Market = Market.ASHARE
    autofix_ohlc: bool = True
    active_check_bars: int = 30
    inactive_flat_thred: int = 3
    inactive_distinct_price_thred: int = 10
    recent_bsp_bars: int = 10  # Bars window treated as "fresh/active" BSP opportunity/risk
    max_ubi_bars_for_pattern: int = 7
    print_warning: bool = False

    def get_bi_bsp_conf(self, is_buy: bool) -> BSPointConfig:
        return self.bi_buy_conf if is_buy else self.bi_sell_conf

    def get_seg_bsp_conf(self, is_buy: bool) -> BSPointConfig:
        return self.seg_buy_conf if is_buy else self.seg_sell_conf

    @classmethod
    def from_dict(cls, overrides: Optional[Dict[str, object]] = None) -> "ChanConfig":
        """Build ChanConfig safely from a flat dictionary (supports -buy/-sell/-seg/-segbuy/-segsell suffixes)."""
        cfg = cls()
        if not overrides:
            return cfg

        bsp_keys = {
            "divergence_rate", "min_zs_cnt", "bsp1_only_multibi_zs", "max_bs2_rate",
            "macd_algo", "bs1_peak", "target_types", "bs_type",
            "bsp2_follow_1", "bsp3_follow_1", "bsp3_peak",
            "bsp2s_follow_2", "max_bsp2s_lv", "strict_bsp3", "bsp3a_max_zs_cnt",
        }

        def _apply_bsp(target: BSPointConfig, key: str, value: object) -> None:
            if key == "bs_type":
                key = "target_types"
                if isinstance(value, str):
                    value = tuple(BspType(t.strip()) for t in value.split(",") if t.strip())
            elif key == "macd_algo" and isinstance(value, str):
                value = PowerAlgo(value)
            setattr(target, key, value)

        for raw_key, val in overrides.items():
            if raw_key.endswith("-buy"):
                k = raw_key[:-4]
                if k not in bsp_keys:
                    raise ValueError(f"Unknown BSP config key: {raw_key}")
                _apply_bsp(cfg.bi_buy_conf, k, val)
            elif raw_key.endswith("-sell"):
                k = raw_key[:-5]
                if k not in bsp_keys:
                    raise ValueError(f"Unknown BSP config key: {raw_key}")
                _apply_bsp(cfg.bi_sell_conf, k, val)
            elif raw_key.endswith("-segbuy"):
                k = raw_key[:-7]
                if k not in bsp_keys:
                    raise ValueError(f"Unknown BSP config key: {raw_key}")
                _apply_bsp(cfg.seg_buy_conf, k, val)
            elif raw_key.endswith("-segsell"):
                k = raw_key[:-8]
                if k not in bsp_keys:
                    raise ValueError(f"Unknown BSP config key: {raw_key}")
                _apply_bsp(cfg.seg_sell_conf, k, val)
            elif raw_key.endswith("-seg"):
                k = raw_key[:-4]
                if k not in bsp_keys:
                    raise ValueError(f"Unknown BSP config key: {raw_key}")
                _apply_bsp(cfg.seg_buy_conf, k, val)
                _apply_bsp(cfg.seg_sell_conf, k, val)
            elif raw_key in ("bsp2_follow_1", "bsp2s_follow_2"):
                # 严格二类开关同时作用于笔级与线段级：默认全严格，
                # 裸键设 False 可一次性回到 chan.py 旧宽松口径；如需按级别微调用 -buy/-sell/-seg/-segbuy/-segsell 后缀。
                for _conf in (cfg.bi_buy_conf, cfg.bi_sell_conf, cfg.seg_buy_conf, cfg.seg_sell_conf):
                    _apply_bsp(_conf, raw_key, val)
            elif raw_key in bsp_keys:
                _apply_bsp(cfg.bi_buy_conf, raw_key, val)
                _apply_bsp(cfg.bi_sell_conf, raw_key, val)
            elif hasattr(cfg, raw_key):
                if raw_key == "bi_fx_check" and isinstance(val, str):
                    val = BiFxCheck(val)
                elif raw_key == "seg_algo" and isinstance(val, str):
                    val = SegAlgo(val)
                elif raw_key == "left_seg_method" and isinstance(val, str):
                    val = LeftSegMethod(val)
                elif raw_key == "zs_algo" and isinstance(val, str):
                    val = ZsAlgo(val)
                elif raw_key == "zs_combine_mode" and isinstance(val, str):
                    val = ZsCombineMode(val)
                elif raw_key == "market" and isinstance(val, str):
                    val = Market(val)
                setattr(cfg, raw_key, val)
            else:
                raise ValueError(f"Unknown ChanConfig key: {raw_key}")

        # Re-run dataclass validation after attribute overrides
        for conf in (cfg.bi_buy_conf, cfg.bi_sell_conf, cfg.seg_buy_conf, cfg.seg_sell_conf):
            conf.__post_init__()
        return cfg

    def get_active_bsp_types(self) -> List[str]:
        return [t.value for t in self.bi_buy_conf.target_types]
