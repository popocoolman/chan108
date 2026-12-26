from __future__ import annotations

import struct
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional

import pandas as pd

from .core.enums import Freq
from .core.models import RawBar
from .core.time_utils import parse_timestamp

_COL_ALIASES: Dict[str, List[str]] = {
    "dt": ["dt", "date", "datetime", "time", "time_key", "timestamp", "日期", "时间"],
    "open": ["open", "o", "开盘", "开盘价"],
    "high": ["high", "h", "最高", "最高价"],
    "low": ["low", "l", "最低", "最低价"],
    "close": ["close", "c", "收盘", "收盘价"],
    "volume": ["volume", "vol", "v", "成交量"],
    "amount": ["amount", "turnover", "amt", "成交额"],
    "turnover_rate": ["turnover_rate", "turn", "换手率"],
    "symbol": ["symbol", "code", "ts_code", "代码", "股票代码"],
}


def standardize_dataframe(df: pd.DataFrame, symbol: str = "") -> pd.DataFrame:
    """Normalize heterogeneous OHLCV DataFrames (BaoStock/AkShare/Tushare/CSV/CZSC) into canonical columns."""
    col_map: Dict[str, str] = {}
    lower_lookup = {str(c).strip().lower(): c for c in df.columns}
    for canonical, aliases in _COL_ALIASES.items():
        for alias in aliases:
            if alias.lower() in lower_lookup:
                col_map[canonical] = lower_lookup[alias.lower()]
                break
    missing = [c for c in ("dt", "open", "high", "low", "close") if c not in col_map]
    if missing:
        raise ValueError(f"Missing required K-line columns {missing}; available={list(df.columns)}")

    out = pd.DataFrame()
    out["dt"] = pd.to_datetime(df[col_map["dt"]])
    for c in ("open", "high", "low", "close"):
        out[c] = pd.to_numeric(df[col_map[c]], errors="coerce")
    out["volume"] = pd.to_numeric(df[col_map["volume"]], errors="coerce").fillna(0.0) if "volume" in col_map else 0.0
    out["amount"] = pd.to_numeric(df[col_map["amount"]], errors="coerce").fillna(0.0) if "amount" in col_map else 0.0
    if "turnover_rate" in col_map:
        out["turnover_rate"] = pd.to_numeric(df[col_map["turnover_rate"]], errors="coerce")
    if "symbol" in col_map:
        out["symbol"] = df[col_map["symbol"]].astype(str)
    else:
        out["symbol"] = symbol or "UNKNOWN"

    out = out.dropna(subset=["dt", "open", "high", "low", "close"])
    out = out.sort_values("dt").drop_duplicates(subset=["dt"], keep="last").reset_index(drop=True)
    return out


def dataframe_to_bars(
    df: pd.DataFrame,
    freq: Freq | str = Freq.D,
    symbol: str = "",
    auto_day_end: Optional[bool] = None,
) -> List[RawBar]:
    """Convert standardized or raw OHLCV DataFrame into sorted List[RawBar]."""
    f = Freq.parse(freq)
    std = standardize_dataframe(df, symbol=symbol)
    if auto_day_end is None:
        auto_day_end = not f.is_intraday
    has_tr = "turnover_rate" in std.columns
    sym_default = symbol or (str(std["symbol"].iloc[0]) if not std.empty else "UNKNOWN")

    bars: List[RawBar] = []
    for i, row in std.iterrows():
        dt_val = row["dt"].to_pydatetime() if hasattr(row["dt"], "to_pydatetime") else row["dt"]
        dt = parse_timestamp(dt_val, auto_day_end=auto_day_end)
        tr_val = float(row["turnover_rate"]) if has_tr and pd.notna(row["turnover_rate"]) else None
        bars.append(
            RawBar(
                idx=int(i),
                dt=dt,
                open=float(row["open"]),
                high=float(row["high"]),
                low=float(row["low"]),
                close=float(row["close"]),
                volume=float(row["volume"]),
                amount=float(row["amount"]),
                turnover_rate=tr_val,
                symbol=str(row["symbol"]) if row["symbol"] else sym_default,
                freq=f,
            )
        )
    return bars


def load_csv(
    path: str | Path,
    freq: Freq | str = Freq.D,
    symbol: Optional[str] = None,
    begin_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> pd.DataFrame:
    """Load K-line CSV file into a standardized DataFrame."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"CSV file not found: {p}")
    raw = pd.read_csv(p)
    std = standardize_dataframe(raw, symbol=symbol or p.stem)
    if begin_date:
        std = std[std["dt"] >= pd.to_datetime(begin_date)]
    if end_date:
        std = std[std["dt"] <= pd.to_datetime(end_date)]
    return std.reset_index(drop=True)


def fetch_akshare(
    symbol: str,
    freq: Freq | str = Freq.D,
    begin_date: Optional[str] = None,
    end_date: Optional[str] = None,
    adjust: str = "qfq",
) -> pd.DataFrame:
    """Optional AkShare A-share fetcher (isolated from core analysis)."""
    try:
        import akshare as ak  # type: ignore[import-untyped]
    except ImportError as exc:
        raise ImportError("akshare is optional; install with `pip install akshare`") from exc

    f = Freq.parse(freq)
    start = begin_date.replace("-", "") if begin_date else (datetime.now() - timedelta(days=730)).strftime("%Y%m%d")
    end = end_date.replace("-", "") if end_date else datetime.now().strftime("%Y%m%d")

    code = symbol.strip().lower()
    is_index = (code.startswith("sh000") or code.startswith("sz399")) and len(code) == 8
    if is_index:
        df = ak.stock_zh_index_daily(symbol=code)
    elif f in (Freq.D, Freq.W, Freq.M):
        period_map = {Freq.D: "daily", Freq.W: "weekly", Freq.M: "monthly"}
        clean_code = code.replace("sh", "").replace("sz", "").replace(".", "")
        df = ak.stock_zh_a_hist(
            symbol=clean_code,
            period=period_map[f],
            start_date=start,
            end_date=end,
            adjust=adjust,
            timeout=15,
        )
    elif f in (Freq.M1, Freq.M5, Freq.M15, Freq.M30, Freq.M60):
        clean_code = code.replace("sh", "").replace("sz", "").replace(".", "")
        df = ak.stock_zh_a_hist_min_em(
            symbol=clean_code,
            period=str(f.minutes),
            adjust=adjust,
        )
    else:
        raise ValueError(f"AkShare fetcher does not support frequency {f}")

    return standardize_dataframe(df, symbol=symbol)


DEFAULT_TDX_DIR = Path(r"D:\Program Files\guoxinzq")


def _resolve_tdx_market(code: str) -> tuple[str, str]:
    """Resolve (market, 6-digit code) from e.g. 'sh600519', '600519', '000001.SZ'."""
    text = str(code).strip().lower().replace(".", "")
    if text.startswith(("sh", "sz", "bj")) and len(text) == 8:
        return text[:2], text[2:]
    digits = "".join(ch for ch in text if ch.isdigit())
    if len(digits) != 6:
        raise ValueError(f"无法识别的证券代码: {code!r}")
    if digits.startswith(("6", "5", "9")):
        return "sh", digits
    if digits.startswith(("0", "1", "2", "3")):
        return "sz", digits
    return "bj", digits


def load_tdx_day(
    code: str,
    tdx_dir: str | Path = DEFAULT_TDX_DIR,
    last_n: Optional[int] = None,
) -> pd.DataFrame:
    """Load real daily K-line bars from local 通达信 .day binary files.

    Record layout (32 bytes, little-endian): date(YYYYMMDD int), open, high, low,
    close (int, price * 100), amount(float), volume(int), reserved(int).
    """
    market, digits = _resolve_tdx_market(code)
    path = Path(tdx_dir) / "Vipdoc" / market / "lday" / f"{market}{digits}.day"
    if not path.exists():
        raise FileNotFoundError(f"通达信日线文件不存在: {path}")
    raw = path.read_bytes()
    n = len(raw) // 32
    start = max(0, n - last_n) if last_n else 0
    rows: List[Dict[str, object]] = []
    for i in range(start, n):
        d, o, h, l, c, amt, vol, _ = struct.unpack("<IIIIIfII", raw[i * 32 : (i + 1) * 32])
        if d < 19900101:
            continue
        rows.append(
            {
                "dt": str(d),
                "open": o / 100.0,
                "high": h / 100.0,
                "low": l / 100.0,
                "close": c / 100.0,
                "volume": float(vol),
                "amount": float(amt),
                "symbol": f"{market}{digits}",
            }
        )
    df = pd.DataFrame(rows)
    if df.empty:
        raise ValueError(f"通达信日线文件为空: {path}")
    return standardize_dataframe(df, symbol=f"{market}{digits}")


_TDX_MIN_FMT = struct.Struct("<HHfffffII")


def load_tdx_minute(
    code: str,
    freq: Freq | str = Freq.M1,
    tdx_dir: str | Path = DEFAULT_TDX_DIR,
    last_n: Optional[int] = None,
) -> pd.DataFrame:
    """Load real 1m/5m bars from local 通达信 .lc1/.lc5 binary files.

    Local TDX only stores 1-minute (``minline/*.lc1``) and 5-minute
    (``fzline/*.lc5``); 15m/30m/60m are synthesized from them by
    ``resample_bars`` (A-share session aware).

    Record layout (32 bytes): date(uint16 compressed: (year-2004)*2048+month*100+day),
    time(uint16 minutes since 00:00, bar end time), open/high/low/close(float32),
    amount(float32), volume(uint32), reserved(uint32).
    """
    f = Freq.parse(freq)
    if f == Freq.M1:
        sub, ext = "minline", ".lc1"
    elif f == Freq.M5:
        sub, ext = "fzline", ".lc5"
    else:
        raise ValueError(
            f"本地通达信分钟文件仅支持 1m(.lc1) 与 5m(.lc5)，当前为 {f.label}；15m/30m/60m 请由 1m/5m 重采样"
        )
    market, digits = _resolve_tdx_market(code)
    path = Path(tdx_dir) / "Vipdoc" / market / sub / f"{market}{digits}{ext}"
    if not path.exists():
        raise FileNotFoundError(f"通达信分钟线文件不存在: {path}")
    raw = path.read_bytes()
    n = len(raw) // _TDX_MIN_FMT.size
    start = max(0, n - last_n) if last_n else 0
    rows: List[Dict[str, object]] = []
    for i in range(start, n):
        date_num, time_num, o, h, l, c, amt, vol, _ = _TDX_MIN_FMT.unpack(raw[i * 32 : (i + 1) * 32])
        year = date_num // 2048 + 2004
        month = (date_num % 2048) // 100
        day = (date_num % 2048) % 100
        if year < 2004 or not (1 <= month <= 12) or not (1 <= day <= 31):
            continue
        hour, minute = divmod(int(time_num), 60)
        if hour > 23 or minute > 59:
            continue
        rows.append(
            {
                "dt": datetime(year, month, day, hour, minute),
                "open": round(float(o), 3),
                "high": round(float(h), 3),
                "low": round(float(l), 3),
                "close": round(float(c), 3),
                "volume": float(vol),
                "amount": round(float(amt), 2),
                "symbol": f"{market}{digits}",
            }
        )
    df = pd.DataFrame(rows)
    if df.empty:
        raise ValueError(f"通达信分钟线文件为空: {path}")
    return standardize_dataframe(df, symbol=f"{market}{digits}")


def _is_stock_code(market: str, code: str) -> bool:
    if market == "sh":
        return code.startswith(("60", "68"))
    if market == "sz":
        return code.startswith(("00", "30"))
    if market == "bj":
        return code.startswith(("43", "83", "87", "88", "92"))
    return False


def list_tdx_day_files(
    tdx_dir: str | Path = DEFAULT_TDX_DIR,
    markets: tuple[str, ...] = ("sh", "sz"),
    include_index: bool = False,
) -> List[Path]:
    """List local 通达信 daily files (stocks only unless include_index=True)."""
    root = Path(tdx_dir) / "Vipdoc"
    files: List[Path] = []
    for market in markets:
        d = root / market / "lday"
        if not d.exists():
            continue
        for p in sorted(d.glob(f"{market}*.day")):
            code = p.stem[len(market) :]
            if not include_index and not _is_stock_code(market, code):
                continue
            files.append(p)
    return files
