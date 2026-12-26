from __future__ import annotations

from enum import Enum
from typing import Literal


class Freq(Enum):
    """K-line frequency ordered strictly from smallest to largest."""

    S1 = ("1s", 1, True)
    S5 = ("5s", 5, True)
    S15 = ("15s", 15, True)
    S30 = ("30s", 30, True)
    M1 = ("1m", 60, True)
    M3 = ("3m", 180, True)
    M5 = ("5m", 300, True)
    M10 = ("10m", 600, True)
    M15 = ("15m", 900, True)
    M30 = ("30m", 1800, True)
    M60 = ("60m", 3600, True)
    M120 = ("120m", 7200, True)
    D = ("1d", 86400, False)
    W = ("1w", 7 * 86400, False)
    M = ("1M", 30 * 86400, False)
    Q = ("1Q", 90 * 86400, False)
    Y = ("1Y", 365 * 86400, False)

    def __init__(self, label: str, seconds: int, is_intraday: bool) -> None:
        self.label = label
        self.seconds = seconds
        self.is_intraday = is_intraday

    @property
    def is_minute(self) -> bool:
        return 60 <= self.seconds < 86400

    @property
    def minutes(self) -> int | None:
        return self.seconds // 60 if self.is_minute else None

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, Freq):
            return NotImplemented
        return self.seconds < other.seconds

    def __le__(self, other: object) -> bool:
        if not isinstance(other, Freq):
            return NotImplemented
        return self.seconds <= other.seconds

    def __gt__(self, other: object) -> bool:
        if not isinstance(other, Freq):
            return NotImplemented
        return self.seconds > other.seconds

    def __ge__(self, other: object) -> bool:
        if not isinstance(other, Freq):
            return NotImplemented
        return self.seconds >= other.seconds

    @classmethod
    def parse(cls, value: Freq | str) -> Freq:
        if isinstance(value, cls):
            return value
        raw = str(value).strip()
        # 注意：月线标签是 "1M"（大写 M），必须先于 lower() 特判，
        # 否则会落入 "1m"（1 分钟）的别名分支；"m"/"mo"/"month" 仍为月线。
        if raw == "1M":
            return cls.M
        norm = raw.lower()
        aliases = {
            "1s": cls.S1, "1秒": cls.S1,
            "5s": cls.S5, "5秒": cls.S5,
            "15s": cls.S15, "15秒": cls.S15,
            "30s": cls.S30, "30秒": cls.S30,
            "1m": cls.M1, "1min": cls.M1, "f1": cls.M1, "1分钟": cls.M1,
            "3m": cls.M3, "3min": cls.M3, "f3": cls.M3, "3分钟": cls.M3,
            "5m": cls.M5, "5min": cls.M5, "f5": cls.M5, "5分钟": cls.M5,
            "10m": cls.M10, "10min": cls.M10, "f10": cls.M10, "10分钟": cls.M10,
            "15m": cls.M15, "15min": cls.M15, "f15": cls.M15, "15分钟": cls.M15,
            "30m": cls.M30, "30min": cls.M30, "f30": cls.M30, "30分钟": cls.M30,
            "60m": cls.M60, "60min": cls.M60, "1h": cls.M60, "f60": cls.M60, "60分钟": cls.M60,
            "120m": cls.M120, "120min": cls.M120, "2h": cls.M120, "f120": cls.M120, "120分钟": cls.M120,
            "d": cls.D, "1d": cls.D, "day": cls.D, "daily": cls.D, "日线": cls.D, "日": cls.D,
            "w": cls.W, "1w": cls.W, "week": cls.W, "weekly": cls.W, "周线": cls.W, "周": cls.W,
            "m": cls.M, "1mo": cls.M, "mon": cls.M, "month": cls.M, "monthly": cls.M, "月线": cls.M, "月": cls.M,
            "q": cls.Q, "1q": cls.Q, "s": cls.Q, "quarter": cls.Q, "季线": cls.Q, "季": cls.Q,
            "y": cls.Y, "1y": cls.Y, "year": cls.Y, "年线": cls.Y, "年": cls.Y,
        }
        if norm in aliases:
            return aliases[norm]
        raise ValueError(f"Unsupported frequency: {value!r}")


# 父级周期 → 次级别周期（缠论递归阶梯：
# 1分钟←5分钟←15分钟←30分钟←60分钟←日线←周线←月线，取时间上相邻的下一级别）。
# 说明：第61/89课“日线次级别取30分钟”是原文示例口径，保留在
# ``LESSON_CHILD_FREQ_MAP`` / ``lesson_child_freq_for`` 中供显式调用与兼容。
CHILD_FREQ_MAP = {
    Freq.M1: Freq.M1,
    Freq.M5: Freq.M1,
    Freq.M15: Freq.M5,
    Freq.M30: Freq.M15,
    Freq.M60: Freq.M30,
    Freq.D: Freq.M60,
    Freq.W: Freq.D,
    Freq.M: Freq.W,
}

# 第61/89课原文示例口径：日线次级别取30分钟（仅显式请求“日←30m”或兼容旧调用时使用）
LESSON_CHILD_FREQ_MAP = dict(CHILD_FREQ_MAP)
LESSON_CHILD_FREQ_MAP[Freq.D] = Freq.M30


def child_freq_for(parent: Freq | str) -> Freq | None:
    """返回某级别的次级别周期（相邻递归阶梯，用于父级—次级递归分析）。"""
    return CHILD_FREQ_MAP.get(Freq.parse(parent))


def lesson_child_freq_for(parent: Freq | str) -> Freq | None:
    """返回第61/89课示例口径下的次级别周期（日线取30分钟；其余同相邻阶梯）。"""
    return LESSON_CHILD_FREQ_MAP.get(Freq.parse(parent))


def is_child_freq(parent: Freq | str, child: Freq | str) -> bool:
    """判断 ``child`` 是否为 ``parent`` 可接受的次级别。

    默认相邻阶梯（如 日←60分钟、5分钟←1分钟）；同时兼容第61/89课示例口径
    的 日线←30分钟，便于显式父子分析沿用旧参数。
    """
    try:
        p = Freq.parse(parent)
        c = Freq.parse(child)
    except ValueError:
        return False
    return c in {CHILD_FREQ_MAP.get(p), LESSON_CHILD_FREQ_MAP.get(p)}


class Market(str, Enum):
    ASHARE = "ashare"
    FUTURES = "futures"
    CRYPTO = "crypto"
    DEFAULT = "default"


class Direction(str, Enum):
    UP = "up"
    DOWN = "down"

    @property
    def zh(self) -> str:
        return "向上" if self == Direction.UP else "向下"

    def opposite(self) -> Direction:
        return Direction.DOWN if self == Direction.UP else Direction.UP


class KlineDir(str, Enum):
    UP = "up"
    DOWN = "down"
    COMBINE = "combine"
    INCLUDED = "included"


class FxType(str, Enum):
    TOP = "top"
    BOTTOM = "bottom"
    UNKNOWN = "unknown"

    @property
    def zh(self) -> str:
        if self == FxType.TOP:
            return "顶分型"
        if self == FxType.BOTTOM:
            return "底分型"
        return "无分型"


class FxPower(str, Enum):
    STRONG = "强"
    MEDIUM = "中"
    WEAK = "弱"


class BiFxCheck(str, Enum):
    STRICT = "strict"
    HALF = "half"
    LOSS = "loss"
    TOTALLY = "totally"


class SegAlgo(str, Enum):
    CHAN = "chan"
    BREAK = "break"
    DYH = "1+1"


class LeftSegMethod(str, Enum):
    PEAK = "peak"
    ALL = "all"


class ZsAlgo(str, Enum):
    NORMAL = "normal"
    OVER_SEG = "over_seg"
    AUTO = "auto"


class ZsCombineMode(str, Enum):
    ZS = "zs"
    PEAK = "peak"


class SegType(str, Enum):
    BI = "bi"
    SEG = "seg"


class TrendLineSide(str, Enum):
    INSIDE = "inside"
    OUTSIDE = "outside"


class BspType(str, Enum):
    T1 = "1"
    T1P = "1p"
    T2 = "2"
    T2S = "2s"
    T3A = "3a"
    T3B = "3b"

    @property
    def main_type(self) -> Literal["1", "2", "3"]:
        return self.value[0]  # type: ignore[return-value]


class PowerAlgo(str, Enum):
    PEAK = "peak"
    AREA = "area"
    FULL_AREA = "full_area"
    DIFF = "diff"
    SLOPE = "slope"
    AMP = "amp"
    VOLUME = "volume"
    AMOUNT = "amount"
    VOLUME_AVG = "volume_avg"
    AMOUNT_AVG = "amount_avg"
    TURNRATE_AVG = "turnrate_avg"
    RSI = "rsi"
    RSQ = "rsq"
    SNR = "snr"


class TrendRegime(str, Enum):
    TREND_UP = "trend_up"
    TREND_DOWN = "trend_down"
    PIVOT_CONSOLIDATION = "pivot_consolidation"
    SYMMETRY_CONSOLIDATION = "symmetry_consolidation"
    SINGLE_UP = "single_up"
    SINGLE_DOWN = "single_down"
    TRANSITION = "transition"
    INSUFFICIENT = "insufficient"

    @property
    def zh(self) -> str:
        mapping = {
            TrendRegime.TREND_UP: "上涨趋势",
            TrendRegime.TREND_DOWN: "下跌趋势",
            TrendRegime.PIVOT_CONSOLIDATION: "中枢盘整",
            TrendRegime.SYMMETRY_CONSOLIDATION: "对称中枢震荡",
            TrendRegime.SINGLE_UP: "单边上涨(未成趋势)",
            TrendRegime.SINGLE_DOWN: "单边下跌(未成趋势)",
            TrendRegime.TRANSITION: "走势转折/边界博弈",
            TrendRegime.INSUFFICIENT: "结构不足",
        }
        return mapping[self]


class SignalCategory(str, Enum):
    CHAN_BSP = "chan_bsp"
    CHAN_SEG_BSP = "chan_seg_bsp"
    PATTERN = "pattern"
    DIVERGENCE = "divergence"
    BI_END = "bi_end"
    PIVOT = "pivot"
    VOLUME_PRICE = "volume_price"
    INDICATOR = "indicator"
    BREAKOUT = "breakout"
    STRUCTURE_RISK = "structure_risk"
    DATA_RISK = "data_risk"
    MTF_RESONANCE = "mtf_resonance"


class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"

    @property
    def zh(self) -> str:
        return {
            RiskLevel.LOW: "低风险",
            RiskLevel.MEDIUM: "中风险",
            RiskLevel.HIGH: "高风险",
            RiskLevel.CRITICAL: "极高风险",
        }[self]


class BiasStance(str, Enum):
    BULLISH = "bullish"
    CAUTIOUS_BULLISH = "cautious_bullish"
    NEUTRAL = "neutral"
    CAUTIOUS_BEARISH = "cautious_bearish"
    BEARISH = "bearish"

    @property
    def zh(self) -> str:
        return {
            BiasStance.BULLISH: "偏多",
            BiasStance.CAUTIOUS_BULLISH: "谨慎偏多",
            BiasStance.NEUTRAL: "中性观望",
            BiasStance.CAUTIOUS_BEARISH: "谨慎偏空",
            BiasStance.BEARISH: "偏空",
        }[self]
