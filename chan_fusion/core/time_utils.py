from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


def parse_timestamp(value: datetime | str | int | float, auto_day_end: bool = True) -> datetime:
    """Parse common K-line timestamp formats into a naive local datetime.

    For pure dates (YYYY-MM-DD / YYYYMMDD) with ``auto_day_end=True``, the time
    is normalized to 23:59:59 so that intraday bars on the same day compare <=
    their parent daily bar (preserving chan.py's multi-level alignment invariant).
    """
    if isinstance(value, datetime):
        dt = value.replace(tzinfo=None) if value.tzinfo is not None else value
        if auto_day_end and dt.hour == 0 and dt.minute == 0 and dt.second == 0 and dt.microsecond == 0:
            return dt.replace(hour=23, minute=59, second=59)
        return dt

    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value)

    text = str(value).strip()
    # Handle trailing Z or ISO T separator cleanly
    if text.endswith("Z"):
        text = text[:-1]
    text = text.replace("T", " ").replace("/", "-")

    # Strip timezone offset suffix if present (e.g., +08:00)
    if len(text) > 19 and ("+" in text[19:] or "-" in text[19:]):
        text = text[:19]

    n = len(text)
    if n in (8, 14, 17) and text.isdigit():
        year, month, day = int(text[0:4]), int(text[4:6]), int(text[6:8])
        hour = int(text[8:10]) if n >= 14 else 0
        minute = int(text[10:12]) if n >= 14 else 0
        second = int(text[12:14]) if n >= 14 else 0
        is_date_only = n == 8
    elif n in (10, 16, 19) or (n > 19 and text[19] == "."):
        base = text[:19]
        parts = base.split(" ")
        d_parts = parts[0].split("-")
        year, month, day = int(d_parts[0]), int(d_parts[1]), int(d_parts[2])
        if len(parts) == 2:
            t_parts = parts[1].split(":")
            hour = int(t_parts[0])
            minute = int(t_parts[1])
            second = int(t_parts[2]) if len(t_parts) >= 3 else 0
            is_date_only = False
        else:
            hour = minute = second = 0
            is_date_only = True
    else:
        raise ValueError(f"Unsupported timestamp format: {value!r}")

    if auto_day_end and is_date_only:
        hour, minute, second = 23, 59, 59
    return datetime(year, month, day, hour, minute, second)


def format_dt(dt: datetime, is_daily_or_higher: bool = False) -> str:
    if is_daily_or_higher or (dt.hour in (0, 23) and dt.minute in (0, 59) and dt.second in (0, 59) and (dt.hour, dt.minute, dt.second) in ((0, 0, 0), (23, 59, 59))):
        return dt.strftime("%Y-%m-%d")
    if dt.second:
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    return dt.strftime("%Y-%m-%d %H:%M")


def to_dict_safe(obj: Any) -> Any:
    """Convert dataclasses, enums, datetimes, numpy scalars into JSON-safe Python values."""
    import math
    from dataclasses import fields, is_dataclass
    from enum import Enum

    if obj is None:
        return None
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, datetime):
        return format_dt(obj)
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            return None
        return round(obj, 6)
    if isinstance(obj, (int, str, bool)):
        return obj
    if hasattr(obj, "item") and callable(obj.item):
        return to_dict_safe(obj.item())
    if is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: to_dict_safe(getattr(obj, f.name)) for f in fields(obj)}
    if isinstance(obj, dict):
        return {str(k): to_dict_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_dict_safe(x) for x in obj]
    return str(obj)
