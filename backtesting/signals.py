from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from chan_fusion import ChanEngine, RawBar
from chan_fusion.config import ChanConfig
from chan_fusion.core.enums import BspType, Direction
from chan_fusion.core.time_utils import format_dt


def _early_divergence(eng: ChanEngine) -> Optional[Tuple[bool, str]]:
    """第24课：C 段尚未完成时，若 MACD 柱伸长力度变慢（最新柱绝对值小于前一根），
    把已出现面积×2 当作该段面积；若仍小于 A 段（前一同向笔）面积，则构成提前背驰。

    返回 ``(is_buy, divergence_kind)``，不满足返回 None。仅用当前可见结构，无未来函数。
    """
    ubi = getattr(eng, "ubi", None)
    if ubi is None:
        return None
    raws = list(getattr(ubi, "raw_bars", []) or [])
    if len(raws) < 3:
        return None
    bis = list(getattr(eng, "bi_list", []) or [])
    if not bis:
        return None
    direction = getattr(ubi, "direction", None)
    if direction not in (Direction.UP, Direction.DOWN):
        return None
    # 若未完成笔与最后一笔同向（笔延伸），则参考段取再前一个同向笔
    seq = bis[:-1] if getattr(bis[-1], "direction", None) == direction else bis
    ref = None
    for bi in reversed(seq):
        if getattr(bi, "direction", None) == direction:
            ref = bi
            break
    if ref is None:
        return None
    ref_area = float(ref.power_metric("full_area"))
    up = direction == Direction.UP
    area = 0.0
    for b in raws:
        m = float(b.ind.macd)
        if (up and m > 0) or (not up and m < 0):
            area += abs(m)
    if area <= 0:
        return None
    m_prev = float(raws[-2].ind.macd)
    m_last = float(raws[-1].ind.macd)
    # 柱子伸长力度变慢
    if up:
        if not (0.0 < m_last < m_prev):
            return None
    else:
        if not (m_prev < m_last < 0.0):
            return None
    if area * 2.0 >= ref_area:
        return None
    return (not up, "盘整背驰")


@dataclass
class SignalEvent:
    """一个因果可见的缠论买卖点信号。

    ``signal_bar`` 是该买卖点在逐 bar 因果回放中首次（连续确认后）可见的 K 线索引，
    ``exec_bar = signal_bar + 1``：信号在 signal_bar 收盘后确认，下一根 K 线开盘执行。
    ``raw_bar`` 是买卖点标注的原始转折 K 线索引（通常早于 signal_bar，体现确认延迟）。

    ``early=True`` 表示第24课「提前背驰确认」事件：买点在未完成笔上成立、MACD 柱伸长力度
    变慢且未创新低时即在该 bar 收盘确认（不等笔走完），``stop_price`` 为该买点笔的低点
    （结构失效价，跌破即买点失败，第29/41课）；普通确认事件 ``stop_price`` 亦给出
    所在笔的低点/高点，供结构止损使用。
    """

    signal_bar: int
    exec_bar: int
    is_buy: bool
    types: List[str]
    label: str
    price: float
    raw_bar: int
    raw_dt: str
    signal_dt: str
    delay_bars: int
    is_seg: bool
    is_sure: bool
    divergence_kind: str
    line_idx: int
    zs_cnt_before: Optional[int] = None
    confirm_bars: int = 1
    visible_streak: int = 1
    early: bool = False
    stop_price: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _early_reversal_trigger(eng: ChanEngine, bsp: Any, bars: Sequence[RawBar], i: int) -> bool:
    """第24课：未完成笔上的提前背驰确认（仅用当前可见结构，无未来函数）。

    条件：
    - 笔已具有效跨度（``bi_min_merged_len``，即次级别走势已成形，第20/53课「次级别回抽」）；
    - 一买/类一买：第24课「已出现面积×2 仍小于 A 段面积」（``divergence_rate <= 0.5``）；
    - MACD 柱子伸长力度变慢：买点（向下笔）绿柱缩短 ``|macd[i]| < |macd[i-1]|`` 且 ``macd<0``；
    - 转折确认：当根未创新低（``low[i] >= low[i-1]``）。
    """
    line = getattr(bsp, "line", None)
    if line is None or i < 1 or i >= len(bars):
        return False
    min_len = int(getattr(getattr(eng, "config", None), "bi_min_merged_len", 5) or 5)
    if int(getattr(line, "merged_len", 0) or 0) < min_len:
        return False
    t0 = bsp.types[0].value if getattr(bsp, "types", None) else ""
    if t0 in ("1", "1p"):
        rate = float((getattr(bsp, "features", None) or {}).get("divergence_rate", 9.0) or 9.0)
        if rate > 0.5:
            return False
    m_prev = float(bars[i - 1].ind.macd)
    m_cur = float(bars[i].ind.macd)
    if not (m_cur < 0.0 and abs(m_cur) < abs(m_prev)):
        return False
    return float(bars[i].low) >= float(bars[i - 1].low)


def _bsp_key(b: Any, is_seg: bool) -> Tuple[Any, ...]:
    return (
        bool(is_seg),
        int(b.line.idx),
        int(b.raw_bar.idx),
        tuple(t.value for t in b.types),
        round(float(b.price), 3),
        bool(b.is_buy),
    )


def _label(b: Any, is_seg: bool) -> str:
    t = b.types[0].value if b.types else ""
    return ("※" if is_seg else "") + ("B" if b.is_buy else "S") + t


def _post_zhongyin_invalid(eng: ChanEngine, bsp: Any, is_seg: bool) -> bool:
    """第101课：中阴结束（中阴中枢后出现同向第三类买卖点）后，不再存在第一、二类买卖点。"""
    if not (set(t.value for t in bsp.types) & {"1", "1p", "2", "2s"}):
        return False
    if eng is None:
        return False
    bsp_list = eng.seg_bs_points if is_seg else eng.bs_points
    zs_list = [z for z in (eng.segzs_list if is_seg else eng.zs_list) if not z.is_one_bi_zs]
    prior_t1 = [
        b
        for b in bsp_list
        if b is not bsp
        and b.raw_bar.idx < bsp.raw_bar.idx
        and BspType.T1 in b.types
        and b.is_buy == bsp.is_buy
    ]
    if not prior_t1:
        return False
    t1 = max(prior_t1, key=lambda b: b.raw_bar.idx)
    higher = [z for z in zs_list if z.begin_line.idx > t1.line.idx]
    if not higher:
        return False
    nz = min(higher, key=lambda z: z.begin_line.idx)
    if nz.end_line.end_raw.idx >= bsp.raw_bar.idx:
        return False
    for b in bsp_list:
        if (
            b.is_buy == bsp.is_buy
            and any(t in (BspType.T3A, BspType.T3B) for t in b.types)
            and nz.end_line.end_raw.idx < b.raw_bar.idx < bsp.raw_bar.idx
        ):
            return True
    return False


def replay_causal_signals(
    bars: Sequence[RawBar],
    config: Optional[ChanConfig] = None,
    include_seg: bool = True,
    sure_only: bool = True,
    confirm_bars: int = 1,
    buy_types: Optional[Set[str]] = None,
    sell_types: Optional[Set[str]] = None,
    min_lines_after: int = 1,
    filter_post_zhongyin: bool = False,
    signal_filter: Optional[Callable[[ChanEngine, Any, bool, int], bool]] = None,
    early_divergence: bool = False,
    early_trigger: bool = False,
    early_buy_types: Optional[Set[str]] = None,
) -> Tuple[List[SignalEvent], Dict[str, Any], ChanEngine]:
    """逐 bar 因果回放结构引擎，收集买卖点首次可见事件与重绘统计。

    不使用未来数据：每个 bar 只 feed 到当前 bar，再 finalize 得到当下可见结构；
    信号在 ``signal_bar`` 收盘确认，最早在下一根 K 线开盘执行。

    ``signal_filter(eng, bsp, is_seg, bar_idx)`` 是可选的因果过滤钩子（默认 None，
    完全不改变既有行为）：仅当它返回 True 时该买卖点才算首次可见并发出事件；
    返回 False 时不记为已发事件，后续 bar 若条件转为满足仍可发出。

    ``early_divergence=False``（默认）不改变既有行为；设为 True 时按第24课补充
    提前背驰信号：未完成笔的 MACD 柱伸长力度变慢且已出现面积×2 < 前一同向笔面积，
    在该 bar 收盘即发出 ``B1e``/``S1e`` 事件（每个未完成笔最多一次）。

    ``early_trigger=True``（默认关闭，108课交易程序用）按第24课对**未完成笔**上的
    一买做提前确认：买点条件在最后一笔（虚拟笔）成立、笔已具有效跨度、MACD 绿柱
    缩短且当根未创新低时，在该 bar 收盘发出 ``early=True`` 的买点事件
    （``early_buy_types`` 默认 ``{"1"}`` 一买；第27课盘整背驰类买点只适用周线以上，
    第53课有第一类买点时第一类最佳），并携带结构失效价 ``stop_price``（买点笔低点）。
    普通确认事件也携带 ``stop_price``（所在笔低点/高点）。
    """
    if not bars:
        return [], {"events": 0, "repaint_all_rate": 0.0, "repaint_sure_rate": 0.0}, ChanEngine(config=config)
    first_bar = bars[0]
    eng = ChanEngine(config=config, symbol=first_bar.symbol, freq=first_bar.freq)
    n = len(bars)
    confirm_bars = max(1, int(confirm_bars))

    seen_all: Set[Tuple[Any, ...]] = set()
    seen_sure: Set[Tuple[Any, ...]] = set()
    emitted: Set[Tuple[Any, ...]] = set()
    early_fired: Set[Tuple[Any, ...]] = set()
    streak: Dict[Tuple[Any, ...], int] = {}
    events: List[SignalEvent] = []

    for i, bar in enumerate(bars):
        eng.feed(bar)
        eng.finalize()
        current: List[Tuple[Any, bool]] = [
            (b, False)
            for b in eng.bs_points
            if int(b.line.idx) <= len(eng.bi_list) - 1 - max(0, int(min_lines_after))
        ]
        if include_seg:
            current += [
                (b, True)
                for b in eng.seg_bs_points
                if int(b.line.idx) <= len(eng.seg_list) - 1 - max(0, int(min_lines_after))
            ]
        cur_keys: Set[Tuple[Any, ...]] = set()
        for b, is_seg in current:
            k = _bsp_key(b, is_seg)
            seen_all.add(k)
            if b.is_sure:
                seen_sure.add(k)
            if sure_only and not b.is_sure:
                continue
            if filter_post_zhongyin and _post_zhongyin_invalid(eng, b, is_seg):
                continue
            cur_keys.add(k)
            streak[k] = streak.get(k, 0) + 1
            if k in emitted or streak[k] < confirm_bars:
                continue
            types = [t.value for t in b.types]
            if b.is_buy and buy_types and not (set(types) & buy_types):
                continue
            if (not b.is_buy) and sell_types and not (set(types) & sell_types):
                continue
            if signal_filter is not None and not signal_filter(eng, b, is_seg, i):
                continue
            emitted.add(k)
            daily = not bar.freq.is_intraday if bar.freq else True
            events.append(
                SignalEvent(
                    signal_bar=i,
                    exec_bar=i + 1,
                    is_buy=bool(b.is_buy),
                    types=types,
                    label=_label(b, is_seg),
                    price=round(float(b.price), 3),
                    raw_bar=int(b.raw_bar.idx),
                    raw_dt=format_dt(b.raw_bar.dt, daily),
                    signal_dt=format_dt(bar.dt, daily),
                    delay_bars=i - int(b.raw_bar.idx),
                    is_seg=bool(is_seg),
                    is_sure=bool(b.is_sure),
                    divergence_kind=b.divergence_kind or "",
                    line_idx=int(b.line.idx),
                    zs_cnt_before=getattr(b, "zs_cnt_before", None),
                    confirm_bars=confirm_bars,
                    visible_streak=streak[k],
                    stop_price=round(float(b.line.low if b.is_buy else b.line.high), 3),
                )
            )
        for k in list(streak):
            if k not in cur_keys:
                streak[k] = 0
        if early_trigger and eng.bi_list:
            # 第24课：未完成笔（最后一笔）上的一买提前确认（见 _early_reversal_trigger）
            last_idx = len(eng.bi_list) - 1
            etypes = early_buy_types if early_buy_types is not None else (buy_types if buy_types else {"1"})
            for b in eng.bs_points:
                if not b.is_buy or int(b.line.idx) != last_idx:
                    continue
                t0 = b.types[0].value if b.types else ""
                if etypes and t0 not in etypes:
                    continue
                ekey = ("early_chan", int(b.line.idx), int(b.line.begin_mb.idx))
                if ekey in early_fired:
                    continue
                if filter_post_zhongyin and _post_zhongyin_invalid(eng, b, False):
                    continue
                if signal_filter is not None and not signal_filter(eng, b, False, i):
                    continue
                if not _early_reversal_trigger(eng, b, bars, i):
                    continue
                early_fired.add(ekey)
                daily = not bar.freq.is_intraday if bar.freq else True
                events.append(
                    SignalEvent(
                        signal_bar=i,
                        exec_bar=i + 1,
                        is_buy=True,
                        types=[t.value for t in b.types],
                        label=_label(b, False) + "e",
                        price=round(float(b.price), 3),
                        raw_bar=int(b.raw_bar.idx),
                        raw_dt=format_dt(b.raw_bar.dt, daily),
                        signal_dt=format_dt(bar.dt, daily),
                        delay_bars=i - int(b.raw_bar.idx),
                        is_seg=False,
                        is_sure=False,
                        divergence_kind=b.divergence_kind or "",
                        line_idx=int(b.line.idx),
                        zs_cnt_before=getattr(b, "zs_cnt_before", None),
                        confirm_bars=0,
                        visible_streak=1,
                        early=True,
                        stop_price=round(float(b.line.low), 3),
                    )
                )
        if early_divergence:
            ed = _early_divergence(eng)
            if ed is not None:
                is_buy, div_kind = ed
                if (is_buy and buy_types and "1" not in buy_types) or (
                    (not is_buy) and sell_types and "1" not in sell_types
                ):
                    pass
                else:
                    ubi = getattr(eng, "ubi", None)
                    raw0 = int(ubi.raw_bars[0].idx) if ubi is not None and ubi.raw_bars else i
                    ekey = ("early", bool(is_buy), raw0)
                    if ekey not in emitted:
                        emitted.add(ekey)
                        daily = not bar.freq.is_intraday if bar.freq else True
                        events.append(
                            SignalEvent(
                                signal_bar=i,
                                exec_bar=i + 1,
                                is_buy=bool(is_buy),
                                types=["1"],
                                label=("B" if is_buy else "S") + "1e",
                                price=round(float(bar.close), 3),
                                raw_bar=i,
                                raw_dt=format_dt(bar.dt, daily),
                                signal_dt=format_dt(bar.dt, daily),
                                delay_bars=0,
                                is_seg=False,
                                is_sure=True,
                                divergence_kind=div_kind,
                                line_idx=len(eng.bi_list),
                                confirm_bars=1,
                                visible_streak=1,
                            )
                        )

    final_all: Set[Tuple[Any, ...]] = set()
    final_sure: Set[Tuple[Any, ...]] = set()
    for b in eng.bs_points:
        k = _bsp_key(b, False)
        final_all.add(k)
        if b.is_sure:
            final_sure.add(k)
    if include_seg:
        for b in eng.seg_bs_points:
            k = _bsp_key(b, True)
            final_all.add(k)
            if b.is_sure:
                final_sure.add(k)

    def _rate(seen: Set[Tuple[Any, ...]], final: Set[Tuple[Any, ...]]) -> Tuple[int, float]:
        if not seen:
            return 0, 0.0
        gone = len(seen - final)
        return gone, gone / float(len(seen))

    gone_all, rate_all = _rate(seen_all, final_all)
    gone_sure, rate_sure = _rate(seen_sure, final_sure)
    by_label: Dict[str, int] = defaultdict(int)
    for e in events:
        by_label[e.label] += 1
    delays = [e.delay_bars for e in events]
    stats = {
        "bars": n,
        "events": len(events),
        "buy_events": sum(1 for e in events if e.is_buy),
        "sell_events": sum(1 for e in events if not e.is_buy),
        "events_by_label": dict(sorted(by_label.items())),
        "early_events": sum(1 for e in events if e.early),
        "sure_only": bool(sure_only),
        "confirm_bars": confirm_bars,
        "min_lines_after": int(min_lines_after),
        "seen_all": len(seen_all),
        "final_all": len(final_all),
        "repaint_all": gone_all,
        "repaint_all_rate": round(rate_all, 4),
        "seen_sure": len(seen_sure),
        "final_sure": len(final_sure),
        "repaint_sure": gone_sure,
        "repaint_sure_rate": round(rate_sure, 4),
        "avg_delay_bars": round(sum(delays) / len(delays), 2) if delays else 0.0,
        "max_delay_bars": max(delays) if delays else 0,
    }
    return events, stats, eng
