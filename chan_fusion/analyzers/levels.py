from __future__ import annotations

from typing import TYPE_CHECKING, List, Tuple

from ..core.models import SRZone

if TYPE_CHECKING:  # pragma: no cover
    from .context import AnalysisContext


class _RawLevel:
    __slots__ = ("price", "half_width", "strength", "source", "desc")

    def __init__(self, price: float, strength: float, source: str, desc: str, half_width: float = 0.0) -> None:
        self.price = price
        self.half_width = max(0.0, half_width)
        self.strength = max(1.0, min(95.0, strength))
        self.source = source
        self.desc = desc


def _collect_raw_levels(ctx: "AnalysisContext") -> List[_RawLevel]:
    """Collect candidate price levels from both upstream systems' S/R logic.

    Sources:
    - chan.py pivots (ZD/ZG/DD/GG) and segment trendlines
    - czsc pressure_support (fractal density), chip POC/band, AMV cost, gaps
    - recent swing extremes and confirmed stroke endpoints
    """
    close = ctx.close
    levels: List[_RawLevel] = []

    # 1. Pivot boundaries (chan.py ZS / czsc ZG-ZD-DD-GG)
    active = ctx.active_zs
    for z in ctx.valid_zs[-3:]:
        is_active = active is not None and z.idx == active.idx
        base = 84.0 if is_active else 66.0
        levels.append(_RawLevel(z.zd, base, "中枢ZD", f"中枢#{z.idx}下沿ZD", half_width=(z.zg - z.zd) * 0.05))
        levels.append(_RawLevel(z.zg, base, "中枢ZG", f"中枢#{z.idx}上沿ZG", half_width=(z.zg - z.zd) * 0.05))
        levels.append(_RawLevel(z.dd, base - 12.0, "中枢DD", f"中枢#{z.idx}最低DD"))
        levels.append(_RawLevel(z.gg, base - 12.0, "中枢GG", f"中枢#{z.idx}最高GG"))

    # 2. Segment trendlines (chan.py Math/TrendLine)
    seg = ctx.current_seg
    if seg is not None:
        if seg.support_tl is not None:
            v = seg.support_tl.value_at(ctx.last_idx)
            if v > 0:
                levels.append(_RawLevel(v, 68.0, "线段支撑线", "当前线段支撑趋势线"))
        if seg.resistance_tl is not None:
            v = seg.resistance_tl.value_at(ctx.last_idx)
            if v > 0:
                levels.append(_RawLevel(v, 68.0, "线段压力线", "当前线段压力趋势线"))

    # 3. Chip distribution (czsc-ta chip_dist.rs)
    chip = ctx.chip
    if chip.get("available"):
        poc = chip.get("poc_price")
        if poc:
            levels.append(_RawLevel(poc, 64.0, "筹码峰POC", f"筹码密集峰{poc:.2f}"))
        band = chip.get("band_70")
        if band:
            levels.append(_RawLevel(band[0], 56.0, "筹码70%下沿", "70%筹码区间下沿"))
            levels.append(_RawLevel(band[1], 56.0, "筹码70%上沿", "70%筹码区间上沿"))

    # 4. AMV amount-weighted cost (czsc ang.rs)
    amv30, amv120 = ctx.amv
    if amv30:
        levels.append(_RawLevel(amv30, 52.0, "AMV30", "30日成交额加权成本"))
    if amv120:
        levels.append(_RawLevel(amv120, 50.0, "AMV120", "120日成交额加权成本"))

    # 5. Fractal density (czsc pressure_support_V240402 / V240406)
    fx_prices: List[Tuple[float, float]] = []
    for fx in ctx.alt_fxs[-60:]:
        px = fx.high if fx.mark.value == "top" else fx.low
        fx_prices.append((px, (fx.high - fx.low) * 0.5))
    tol = close * 0.012
    used = [False] * len(fx_prices)
    for i, (px, hw) in enumerate(fx_prices):
        if used[i]:
            continue
        cluster = [px]
        used[i] = True
        for j in range(i + 1, len(fx_prices)):
            if used[j]:
                continue
            if abs(fx_prices[j][0] - px) <= tol:
                cluster.append(fx_prices[j][0])
                used[j] = True
        if len(cluster) >= 2:
            avg = sum(cluster) / len(cluster)
            strength = min(78.0, 42.0 + 6.0 * len(cluster))
            levels.append(_RawLevel(avg, strength, "分型密集", f"近60个分型中{len(cluster)}个落在该价位附近", half_width=hw))

    # 6. Uncovered gaps (czsc check_gap_info)
    for g in ctx.gaps[-80:]:
        if g.is_covered:
            continue
        mid = (g.low + g.high) * 0.5
        if mid > 0:
            levels.append(
                _RawLevel(mid, 46.0, "缺口", f"{'向上' if g.kind == 'up' else '向下'}缺口[{g.low:.2f},{g.high:.2f}]", half_width=(g.high - g.low) * 0.5)
            )

    # 7. Recent swing extremes
    for w, strength in ((20, 54.0), (60, 50.0)):
        if len(ctx.raw_bars) >= w:
            hi = max(ctx.highs[-w:])
            lo = min(ctx.lows[-w:])
            levels.append(_RawLevel(hi, strength, f"{w}日高点", f"近{w}根最高价"))
            levels.append(_RawLevel(lo, strength, f"{w}日低点", f"近{w}根最低价"))

    # 8. Confirmed stroke endpoints (chan.py Bi)
    for bi in ctx.sure_bis[-12:]:
        levels.append(_RawLevel(bi.high, 45.0, "笔端点", f"笔#{bi.idx}高点"))
        levels.append(_RawLevel(bi.low, 45.0, "笔端点", f"笔#{bi.idx}低点"))

    return [lv for lv in levels if lv.price > 0]


def build_sr_zones(ctx: "AnalysisContext") -> Tuple[List[SRZone], List[SRZone]]:
    """Cluster raw levels into support/resistance zones (fusion of chan.py + czsc)."""
    close = ctx.close
    if close <= 0 or not ctx.raw_bars:
        return [], []
    raw = _collect_raw_levels(ctx)
    if not raw:
        return [], []

    tol = max(close * 0.01, 1e-9)
    raw.sort(key=lambda x: x.price)

    clusters: List[List[_RawLevel]] = []
    for lv in raw:
        if not clusters:
            clusters.append([lv])
            continue
        cur = clusters[-1]
        cur_wsum = sum(x.price * x.strength for x in cur)
        cur_w = sum(x.strength for x in cur)
        anchor = cur_wsum / cur_w if cur_w > 0 else cur[0].price
        if abs(lv.price - anchor) <= tol:
            cur.append(lv)
        else:
            clusters.append([lv])

    zones: List[SRZone] = []
    for cl in clusters:
        wsum = sum(x.price * x.strength for x in cl)
        w = sum(x.strength for x in cl)
        price = wsum / w if w > 0 else cl[0].price
        low = min(x.price - x.half_width for x in cl)
        high = max(x.price + x.half_width for x in cl)
        if high <= low:
            high = low + max(price * 0.002, 1e-9)
        max_strength = max(x.strength for x in cl)
        sources = list(dict.fromkeys(x.source for x in cl))
        strength = min(95.0, max_strength + 3.0 * (len(cl) - 1) + (8.0 if len(sources) >= 2 else 0.0))
        kind = "support" if price <= close else "resistance"
        dist_pct = (price - close) / close * 100.0
        desc_parts = list(dict.fromkeys(x.desc for x in cl))
        desc = "；".join(desc_parts[:3]) + (f" 等{len(cl)}项依据" if len(cl) > 3 else "")
        zones.append(
            SRZone(
                kind=kind,
                price=price,
                low=low,
                high=high,
                distance_pct=dist_pct,
                strength=strength,
                sources=sources,
                description=desc,
            )
        )

    supports = sorted([z for z in zones if z.kind == "support"], key=lambda z: z.price, reverse=True)
    resistances = sorted([z for z in zones if z.kind == "resistance"], key=lambda z: z.price)
    return supports, resistances
