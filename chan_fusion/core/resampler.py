from __future__ import annotations

import calendar
from collections import deque
from datetime import datetime, time, timedelta
from typing import Dict, Iterable, List, Optional, Sequence

from .enums import Freq, Market
from .models import RawBar


def _ashare_minute_end_time(dt: datetime, freq_min: int) -> datetime:
    """Compute A-share trading session bar end time (09:30-11:30, 13:00-15:00).

    Handles common intraday intervals (1, 3, 5, 10, 15, 30, 60, 120 minutes)
    without needing external feather tables.
    """
    t = dt.time()
    d = dt.date()
    morning_start = time(9, 30)
    morning_end = time(11, 30)
    afternoon_start = time(13, 0)
    afternoon_end = time(15, 0)

    def _bucket_end(start: time, end: time) -> Optional[datetime]:
        s_min = start.hour * 60 + start.minute
        e_min = end.hour * 60 + end.minute
        cur_min = t.hour * 60 + t.minute
        if t.second > 0 or t.microsecond > 0:
            cur_min += 1
        if cur_min < s_min or cur_min > e_min:
            return None
        if cur_min == s_min:
            end_m = min(e_min, s_min + freq_min)
        else:
            offset = cur_min - s_min
            slot = (offset + freq_min - 1) // freq_min
            end_m = min(e_min, s_min + slot * freq_min)
        return datetime(d.year, d.month, d.day, end_m // 60, end_m % 60)

    if t <= morning_end:
        if t < morning_start:
            return datetime(d.year, d.month, d.day, 9, 30) + timedelta(minutes=freq_min)
        res = _bucket_end(morning_start, morning_end)
        if res is not None:
            return res
    if t <= afternoon_start:
        return datetime(d.year, d.month, d.day, 13, 0) + timedelta(minutes=freq_min)
    res = _bucket_end(afternoon_start, afternoon_end)
    if res is not None:
        return res
    # After close -> roll to next day morning first bucket
    nd = d + timedelta(days=1)
    return datetime(nd.year, nd.month, nd.day, 9, 30) + timedelta(minutes=freq_min)


def _generic_minute_end_time(dt: datetime, freq_min: int) -> datetime:
    """Bucket minutes linearly from midnight (for crypto / continuous markets)."""
    cur_min = dt.hour * 60 + dt.minute
    if dt.second > 0 or dt.microsecond > 0:
        cur_min += 1
    if cur_min == 0:
        return datetime(dt.year, dt.month, dt.day, 0, 0)
    slot = (cur_min + freq_min - 1) // freq_min
    end_m = slot * freq_min
    day_add, rem = divmod(end_m, 1440)
    base = datetime(dt.year, dt.month, dt.day, rem // 60, rem % 60)
    return base + timedelta(days=day_add)


def freq_end_time(dt: datetime, freq: Freq, market: Market = Market.ASHARE) -> datetime:
    """Compute canonical bar closing timestamp for a given frequency & market."""
    if freq.is_minute:
        minutes = freq.minutes or 1
        if market == Market.ASHARE and minutes <= 120:
            return _ashare_minute_end_time(dt, minutes)
        return _generic_minute_end_time(dt, minutes)

    if freq == Freq.D:
        return datetime(dt.year, dt.month, dt.day, 23, 59, 59)
    if freq == Freq.W:
        # ISO Friday end of trading week (Sat/Sun roll to next Friday)
        wd = dt.isoweekday()
        delta = 5 - wd if wd <= 5 else 12 - wd
        target = dt.date() + timedelta(days=delta)
        return datetime(target.year, target.month, target.day, 23, 59, 59)
    if freq == Freq.M:
        last_day = calendar.monthrange(dt.year, dt.month)[1]
        return datetime(dt.year, dt.month, last_day, 23, 59, 59)
    if freq == Freq.Q:
        q_month = ((dt.month - 1) // 3 + 1) * 3
        last_day = calendar.monthrange(dt.year, q_month)[1]
        return datetime(dt.year, q_month, last_day, 23, 59, 59)
    if freq == Freq.Y:
        return datetime(dt.year, 12, 31, 23, 59, 59)
    # Second-level fallback
    step = freq.seconds
    sec_of_day = dt.hour * 3600 + dt.minute * 60 + dt.second
    slot = (sec_of_day + step - 1) // step if sec_of_day > 0 else 1
    end_s = slot * step
    day_add, rem = divmod(end_s, 86400)
    h, rem = divmod(rem, 3600)
    m, s = divmod(rem, 60)
    return datetime(dt.year, dt.month, dt.day, h, m, s) + timedelta(days=day_add)


class BarGenerator:
    """Streaming multi-period K-line synthesizer (adapted from czsc BarGenerator)."""

    def __init__(
        self,
        base_freq: Freq,
        freqs: Sequence[Freq],
        market: Market = Market.ASHARE,
        max_count: int = 5000,
    ) -> None:
        self.base_freq = base_freq
        self.market = market
        self.max_count = max_count
        all_freqs = sorted(set([base_freq, *freqs]))
        for f in all_freqs:
            if f < base_freq:
                raise ValueError(f"Target freq {f} cannot be smaller than base_freq {base_freq}")
        self.bars: Dict[Freq, deque[RawBar]] = {f: deque(maxlen=max_count) for f in all_freqs}

    def update(self, bar: RawBar) -> None:
        import math

        for val in (bar.open, bar.high, bar.low, bar.close, bar.volume, bar.amount):
            if math.isnan(val):
                raise ValueError(f"NaN value encountered in bar at {bar.dt}")

        base_buf = self.bars[self.base_freq]
        if base_buf and bar.dt == base_buf[-1].dt:
            return  # Ignore duplicate bar idempotently
        if base_buf and bar.dt < base_buf[-1].dt:
            raise ValueError(f"Bar timestamps must be non-decreasing: {bar.dt} < {base_buf[-1].dt}")

        for freq, buf in self.bars.items():
            if freq == self.base_freq:
                cloned = RawBar(
                    idx=len(buf) if len(buf) < self.max_count else buf[-1].idx + 1,
                    dt=bar.dt,
                    open=bar.open,
                    high=bar.high,
                    low=bar.low,
                    close=bar.close,
                    volume=bar.volume,
                    amount=bar.amount,
                    turnover_rate=bar.turnover_rate,
                    symbol=bar.symbol,
                    freq=freq,
                )
                buf.append(cloned)
                continue

            edt = freq_end_time(bar.dt, freq, self.market)
            if not buf or buf[-1].dt != edt:
                new_idx = 0 if not buf else buf[-1].idx + 1
                buf.append(
                    RawBar(
                        idx=new_idx,
                        dt=edt,
                        open=bar.open,
                        high=bar.high,
                        low=bar.low,
                        close=bar.close,
                        volume=bar.volume,
                        amount=bar.amount,
                        turnover_rate=bar.turnover_rate,
                        symbol=bar.symbol,
                        freq=freq,
                    )
                )
            else:
                last = buf[-1]
                last.high = max(last.high, bar.high)
                last.low = min(last.low, bar.low)
                last.close = bar.close
                last.volume += bar.volume
                last.amount += bar.amount
                if bar.turnover_rate is not None:
                    last.turnover_rate = (last.turnover_rate or 0.0) + bar.turnover_rate

    def get_bars(self, freq: Freq) -> List[RawBar]:
        return list(self.bars[freq])


def resample_bars(
    bars: Iterable[RawBar],
    target_freq: Freq,
    market: Market = Market.ASHARE,
    drop_unfinished: bool = False,
) -> List[RawBar]:
    """Batch resample bars to a higher timeframe.

    Fixes upstream czsc ``drop_unfinished`` no-op for non-minute targets by
    checking calendar date completeness properly.
    """
    bar_list = list(bars)
    if not bar_list:
        return []
    base_freq = bar_list[0].freq
    gen = BarGenerator(base_freq=base_freq, freqs=[target_freq], market=market, max_count=len(bar_list) + 10)
    prev_dt: Optional[datetime] = None
    for b in bar_list:
        if prev_dt is not None and b.dt <= prev_dt:
            raise ValueError(f"Bars must be strictly increasing: {b.dt} <= {prev_dt}")
        prev_dt = b.dt
        gen.update(b)

    out = gen.get_bars(target_freq)
    if drop_unfinished and out:
        last_base = bar_list[-1].dt
        last_target = out[-1].dt
        if target_freq.is_minute:
            if last_base < last_target:
                out.pop()
        elif target_freq == Freq.D:
            # Intraday -> Daily is unfinished if last bar is before 15:00 (A-share)
            if base_freq.is_intraday and (last_base.hour, last_base.minute) < (15, 0):
                out.pop()
        else:
            # W/M/Q/Y: compare calendar dates
            if last_base.date() < last_target.date():
                out.pop()
    # Re-index sequentially from 0
    for i, b in enumerate(out):
        b.idx = i
    return out
