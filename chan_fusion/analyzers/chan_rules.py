from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from ..core.enums import BspType, Direction, FxType
from ..core.models import ZS
from ..core.time_utils import format_dt
from .associativity import reorganize_by_associativity
from .context import AnalysisContext

# =====================================================================
# 108课原文结构规则（纯K线、因果、无未来函数）
#   - 第91课 笔定理：四状态 (方向, 相位)
#   - 第20课 中枢中心定理二：两中枢关系（趋势延续 / 高级别中枢扩张）
#   - 第33课 中枢延伸超过5段（9段）构成更大级别中枢
#   - 第92课 中枢震荡监视器：中轴 Z 与次级震荡中轴 Zn
#   - 第77课 缺口完全分类：突破 / 中继 / 衰竭 / 普通
#   - 第38-40课 同级别分解：Ai 与 Ai+2 盘整背驰 + 机械规则 + 换档
#   - 第29课 背驰-转折定理：背驰后三种演化
#   - 第89/90/99课 中阴阶段：必然先形成次级别中枢、健康度、BOLL辅助
# =====================================================================

_ALLOWED_BI_TRANSITIONS: Dict[str, Tuple[str, ...]] = {
    "(1,1)": ("(1,0)",),
    "(1,0)": ("(1,1)", "(-1,1)"),
    "(-1,1)": ("(-1,0)",),
    "(-1,0)": ("(-1,1)", "(1,1)"),
}


def bi_state_transition_allowed(prev_state: str, cur_state: str) -> bool:
    """第91课：笔四状态之间允许的连接（(1,1)→(1,0)；(-1,1)→(-1,0)；分型确认后转笔）。"""
    return cur_state in _ALLOWED_BI_TRANSITIONS.get(prev_state, ())


def compute_bi_state(ctx: AnalysisContext) -> Dict[str, Any]:
    """第91课 缠中说禅笔定理：任何当下必落在确定方向的笔中，位置只有两种：
    分型构造中(0) 或 分型确认延伸为笔的过程中(1)。

    状态 = (方向, 相位)：1=向上笔, -1=向下笔；0=分型构造中, 1=延伸中。
    """
    ubi = ctx.ubi
    if ubi is not None and (ubi.raw_len > 0 or ubi.merged_len > 0):
        direction = ubi.direction
    elif ctx.sure_bis:
        direction = ctx.sure_bis[-1].direction.opposite()
    elif ctx.alt_fxs:
        direction = Direction.UP if ctx.alt_fxs[-1].mark == FxType.BOTTOM else Direction.DOWN
    else:
        return {
            "available": False,
            "direction": "",
            "direction_zh": "",
            "dir_num": 0,
            "phase": 1,
            "state": "",
            "state_zh": "结构不足，无法判定笔状态",
            "next_states": [],
            "last_fx": "",
            "last_fx_dt": "",
            "ubi_bars": 0,
        }

    dir_num = 1 if direction == Direction.UP else -1
    opp_mark = FxType.TOP if direction == Direction.UP else FxType.BOTTOM
    phase = 1
    last_fx = ctx.alt_fxs[-1] if ctx.alt_fxs else None
    last_mb_idx = ctx.merged_bars[-1].idx if ctx.merged_bars else -1
    if last_fx is not None and last_fx.mark == opp_mark:
        if last_mb_idx - last_fx.center_bar.idx <= 1:
            phase = 0
    if ctx.merged_bars and ctx.merged_bars[-1].fx == opp_mark:
        phase = 0
    state = f"({dir_num},{phase})"
    if dir_num == 1:
        state_zh = "向上笔顶分型构造中" if phase == 0 else "向上笔延伸中"
    else:
        state_zh = "向下笔底分型构造中" if phase == 0 else "向下笔延伸中"
    return {
        "available": True,
        "direction": direction.value,
        "direction_zh": direction.zh,
        "dir_num": dir_num,
        "phase": phase,
        "state": state,
        "state_zh": state_zh,
        "next_states": list(_ALLOWED_BI_TRANSITIONS[state]),
        "last_fx": "" if last_fx is None else f"{last_fx.power.value}{last_fx.mark.zh}",
        "last_fx_dt": "" if last_fx is None else format_dt(last_fx.dt, ctx.is_daily_or_higher),
        "ubi_bars": 0 if ubi is None else ubi.raw_len,
    }


def bi_state_relation(small: Dict[str, Any], big: Dict[str, Any]) -> Dict[str, Any]:
    """第91课 两重表里关系：大级别笔状态与小级别笔状态的联立过滤。

    例：大级别(1,1)时小级别任何波动都被过滤；小级别(1,0)只是未病警告；
    小级别(-1,1)才推动大级别(1,1)→(1,0)（欲病→已病）。
    """
    bs = big.get("state", "")
    ss = small.get("state", "")
    relation = "状态不足"
    severity = "none"
    direction = "neutral"
    note = "大小级别笔状态数据不足"
    table: Dict[Tuple[str, str], Tuple[str, str, str, str]] = {
        ("(1,1)", "(1,1)"): ("同向延伸", "none", "bullish", "大小级别同为(1,1)向上笔延伸，小级别波动被过滤"),
        ("(1,1)", "(1,0)"): ("未病警告", "watch", "neutral", "小级别出现(1,0)顶分型构造，为大级别(1,1)的未病警告（单根不足以破坏大级别结构）"),
        ("(1,1)", "(-1,1)"): ("欲病→已病", "warning", "bearish", "小级别已转(-1,1)向下笔，大级别(1,1)面临转(1,0)，向欲病/已病发展"),
        ("(1,1)", "(-1,0)"): ("小级别底分型构造", "watch", "neutral", "小级别(-1,0)底分型构造，大级别(1,1)向下风险暂缓"),
        ("(1,0)", "(1,1)"): ("中继候选", "watch", "bullish", "大级别(1,0)顶分型构造，小级别仍(1,1)向上延伸，可能中继后重回(1,1)"),
        ("(1,0)", "(1,0)"): ("同步构造", "watch", "neutral", "大小级别同步(1,0)构造顶分型"),
        ("(1,0)", "(-1,1)"): ("已病确认", "warning", "bearish", "大级别(1,0)顶分型构造 + 小级别(-1,1)向下笔确认 → 大级别转(-1,1)概率高"),
        ("(1,0)", "(-1,0)"): ("转折确认中", "watch", "bearish", "小级别(-1,0)底分型构造，大级别顶分型构造待确认"),
        ("(-1,1)", "(-1,1)"): ("同向延伸(最恶劣)", "warning", "bearish", "大小级别同为(-1,1)向下笔延伸（第91课：最恶劣状态）"),
        ("(-1,1)", "(-1,0)"): ("未病警告", "watch", "neutral", "小级别出现(-1,0)底分型构造，为大级别(-1,1)的未病警告"),
        ("(-1,1)", "(1,1)"): ("欲病→已病(转多)", "warning", "bullish", "小级别已转(1,1)向上笔，大级别(-1,1)面临转(-1,0)（下跌趋缓/可能转折）"),
        ("(-1,1)", "(1,0)"): ("小级别顶分型构造", "watch", "neutral", "小级别(1,0)顶分型构造，大级别(-1,1)向下延伸暂缓"),
        ("(-1,0)", "(-1,1)"): ("中继候选", "watch", "bearish", "大级别(-1,0)底分型构造，小级别仍(-1,1)向下延伸，可能下跌中继后重回(-1,1)"),
        ("(-1,0)", "(-1,0)"): ("同步构造", "watch", "neutral", "大小级别同步(-1,0)构造底分型"),
        ("(-1,0)", "(1,1)"): ("已病确认(转多)", "warning", "bullish", "大级别(-1,0)底分型构造 + 小级别(1,1)向上笔确认 → 大级别转(1,1)概率高"),
        ("(-1,0)", "(1,0)"): ("转折确认中", "watch", "bullish", "小级别(1,0)顶分型构造，大级别底分型构造待确认"),
    }
    hit = table.get((bs, ss))
    if hit is not None:
        relation, severity, direction, note = hit
    return {
        "relation": relation,
        "severity": severity,
        "direction": direction,
        "note": note,
        "big_state": bs,
        "small_state": ss,
        "big_state_zh": big.get("state_zh", ""),
        "small_state_zh": small.get("state_zh", ""),
    }


# ---- 第20课 中枢中心定理二 ----


def zs_relation(z1: ZS, z2: ZS) -> Dict[str, Any]:
    """第20课 中枢中心定理二：前后两个同级别中枢的关系。"""
    if z2.gg < z1.dd:
        kind, zh = "下跌延续", "后GG<前DD：下跌及其延续"
    elif z2.dd > z1.gg:
        kind, zh = "上涨延续", "后DD>前GG：上涨及其延续"
    elif z2.zg < z1.zd and z2.gg >= z1.dd:
        kind, zh = "高级别中枢", "后ZG<前ZD且后GG>=前DD：形成高级别中枢（扩张）"
    elif z2.zd > z1.zg and z2.dd <= z1.gg:
        kind, zh = "高级别中枢", "后ZD>前ZG且后DD<=前GG：形成高级别中枢（扩张）"
    else:
        kind, zh = "重叠", "两中枢区间/波动重叠：中枢延伸或扩张"
    return {
        "kind": kind,
        "zh": zh,
        "z1": {"idx": z1.idx, "zd": round(z1.zd, 4), "zg": round(z1.zg, 4), "dd": round(z1.dd, 4), "gg": round(z1.gg, 4)},
        "z2": {"idx": z2.idx, "zd": round(z2.zd, 4), "zg": round(z2.zg, 4), "dd": round(z2.dd, 4), "gg": round(z2.gg, 4)},
    }


# ---- 第92课 中枢震荡监视器 ----


def zs_monitor(zs: Optional[ZS], ctx: Optional[AnalysisContext] = None) -> Dict[str, Any]:
    """第92课 中枢震荡的监视器：中轴 Z=(ZD+ZG)/2，次级震荡中轴 Zn 为各次级别走势区间中点。

    传入 ctx 时会判断该中枢是否已远离当前价格：若中枢结束超过20根K线且现价不在
    中枢波动区间 [DD, GG] 附近，则标记 stale=True，不作为当前震荡信号/环境修正依据。
    """
    if zs is None or not zs.lines:
        return {"available": False, "text": "暂无有效中枢", "stale": True}
    z = zs.zz
    zns = [((ln.high + ln.low) * 0.5) for ln in zs.lines]
    above = sum(1 for x in zns if x > z)
    below = sum(1 for x in zns if x < z)
    beyond: List[Dict[str, Any]] = []
    for i, x in enumerate(zns):
        if x > zs.zg:
            beyond.append({"index": i + 1, "zn": round(x, 4), "side": "上破ZG"})
        elif x < zs.zd:
            beyond.append({"index": i + 1, "zn": round(x, 4), "side": "下破ZD"})
    last_zn = zns[-1]
    bias = "偏强" if last_zn > z else ("偏弱" if last_zn < z else "中性")
    # 第92课：Zn 缓慢提高但无力突破B(ZG) → 上升楔型诱多风险；对称下降楔型诱空
    wedge = ""
    if len(zns) >= 3:
        r3 = zns[-3:]
        if r3[0] < r3[1] < r3[2] and all(x < zs.zg for x in r3):
            wedge = "上升楔型诱多：Zn连续抬高但未能突破B(ZG)，防范突然变盘"
        elif r3[0] > r3[1] > r3[2] and all(x > zs.zd for x in r3):
            wedge = "下降楔型诱空：Zn连续走低但未能跌破A(ZD)，防范突然反向变盘"
    stale = False
    bars_since_end: Optional[int] = None
    if ctx is not None:
        bars_since_end = ctx.bars_ago(zs.end_line.end_raw.idx)
        close = ctx.close
        near = zs.dd * 0.98 <= close <= zs.gg * 1.02
        stale = (not near) and bars_since_end > 20
    parts = [f"震荡中轴Z={z:.2f}（[ZD {zs.zd:.2f}, ZG {zs.zg:.2f}]）"]
    parts.append(f"Zn共{len(zns)}个，最新Zn={last_zn:.2f}（{bias}），Z上方{above}个/下方{below}个")
    if beyond:
        last_b = beyond[-1]
        parts.append(
            f"Zn超越中枢边界{len(beyond)}次（最近：{last_b['side']} {last_b['zn']:.2f}），"
            "关注变盘/第三类买卖点（超越未必立刻三买卖，可多次）"
        )
    if wedge:
        parts.append(wedge)
    if len(zns) > 9:
        parts.append("Zn超过9个，次级别将升级（第92课）")
    if zs.is_level_upgraded:
        parts.append(f"中枢已延伸{len(zns)}段（>5段延伸），按第33课构成更大级别中枢")
    if stale and ctx is not None and bars_since_end is not None:
        parts.append(
            f"最近有效中枢已远离（结束于{bars_since_end}根K线前，现价{ctx.close:.2f}不在中枢波动区间"
            f"[{zs.dd:.2f},{zs.gg:.2f}]内），不作为当前震荡信号"
        )
    return {
        "available": True,
        "z": round(z, 4),
        "zd": round(zs.zd, 4),
        "zg": round(zs.zg, 4),
        "zn_list": [round(x, 4) for x in zns],
        "zn_count": len(zns),
        "above_z": above,
        "below_z": below,
        "last_zn": round(last_zn, 4),
        "bias": bias,
        "wedge": wedge,
        "beyond": beyond,
        "beyond_count": len(beyond),
        "is_level_upgraded": zs.is_level_upgraded,
        "stale": stale,
        "bars_since_end": bars_since_end,
        "text": "；".join(parts),
    }


# ---- 第77课 缺口完全分类 ----


def classify_gaps(ctx: AnalysisContext, max_n: int = 20) -> List[Dict[str, Any]]:
    """第77课：缺口分类（突破性 / 中继性 / 衰竭性 / 普通）。"""
    out: List[Dict[str, Any]] = []
    bars = ctx.raw_bars
    if not bars:
        return out
    zs_list = ctx.valid_zs
    for g in ctx.gaps[-max_n:]:
        in_zs = any(z.begin_line.idx < g.bar_idx <= z.end_line.idx for z in zs_list)
        post_extreme: Optional[bool] = None
        if in_zs:
            gtype = "普通缺口"
            note = "盘整/中枢走势中的缺口，一般会回补，分析意义有限"
        elif not g.is_covered:
            gtype = "突破性缺口"
            note = "未回补：强势（突破性缺口极少回补）"
        else:
            cover_idx: Optional[int] = None
            if g.cover_dt is not None:
                for b in bars:
                    if b.dt == g.cover_dt:
                        cover_idx = b.idx
                        break
            if cover_idx is None:
                cover_idx = min(g.bar_idx + 1, len(bars) - 1)
            after = bars[cover_idx:]
            if g.kind == "up":
                pre_high = max((b.high for b in bars[:cover_idx]), default=g.high)
                post_extreme = any(b.high > pre_high for b in after)
            else:
                pre_low = min((b.low for b in bars[:cover_idx]), default=g.low)
                post_extreme = any(b.low < pre_low for b in after)
            if post_extreme:
                gtype = "中继性缺口"
                note = "回补后继续创新高/新低：平势（中继性缺口）"
            else:
                gtype = "衰竭性缺口"
                note = "回补后未能创新高/新低：弱势，原趋势转折，至少引发较大级别调整"
        out.append(
            {
                "kind": g.kind,
                "bar_idx": g.bar_idx,
                "dt": format_dt(g.dt, ctx.is_daily_or_higher),
                "low": round(g.low, 4),
                "high": round(g.high, 4),
                "delta_pct": round(g.delta_pct * 100.0, 2),
                "is_covered": g.is_covered,
                "cover_dt": None if g.cover_dt is None else format_dt(g.cover_dt, ctx.is_daily_or_higher),
                "gap_type": gtype,
                "post_cover_new_extreme": post_extreme,
                "note": note,
            }
        )
    return out


# ---- 第38-40课 同级别分解 ----


def _seg_macd_area(ctx: AnalysisContext, seg: Any) -> float:
    b_idx = seg.begin_raw.idx
    e_idx = seg.end_raw.idx
    total = 0.0
    for bar in ctx.raw_bars[b_idx : e_idx + 1]:
        m = bar.ind.macd
        if seg.is_up and m > 0:
            total += m
        elif seg.is_down and m < 0:
            total += -m
    return total


def _decompose_units(ctx: AnalysisContext, units: List[Any]) -> Dict[str, Any]:
    """对一组同级别走势单元做 Ai / Ai+2 盘整背驰比较与第39课机械规则。"""
    ai_list: List[Dict[str, Any]] = []
    areas: List[float] = []
    for i, s in enumerate(units):
        area = _seg_macd_area(ctx, s)
        areas.append(area)
        ai_list.append(
            {
                "i": i + 1,
                "direction": s.direction.value,
                "begin": round(s.begin_val, 4),
                "end": round(s.end_val, 4),
                "high": round(s.high, 4),
                "low": round(s.low, 4),
                "amp_pct": round(s.amp_pct * 100.0, 2),
                "power": round(abs(s.end_val - s.begin_val), 4),
                "macd_area": round(area, 4),
            }
        )
    comparisons: List[Dict[str, Any]] = []
    rate_th = 0.9
    for i in range(len(units) - 2):
        a, b = units[i], units[i + 2]
        if a.direction != b.direction:
            continue
        rate = areas[i + 2] / max(areas[i], 1e-9)
        new_extreme = (b.is_up and b.high >= a.high) or (b.is_down and b.low <= a.low)
        is_bc = bool(new_extreme and rate <= rate_th)
        comparisons.append(
            {
                "ai": i + 1,
                "ai2": i + 3,
                "direction": b.direction.value,
                "rate": round(rate, 3),
                "new_extreme": bool(new_extreme),
                "is_consolidation_divergence": is_bc,
                "signal": ""
                if not is_bc
                else ("盘整顶背驰→同级别分解卖出" if b.is_down else "盘整底背驰→同级别分解买入"),
            }
        )
    last_cmp = comparisons[-1] if comparisons else None
    last_seg = units[-1]
    if last_cmp is not None and last_cmp["is_consolidation_divergence"]:
        current_rule = last_cmp["signal"]
    elif len(units) >= 3 and units[-3].direction == last_seg.direction:
        prev_same = units[-3]
        if last_seg.is_up:
            held = last_seg.low > prev_same.high
            current_rule = (
                "向上段未跌破前向上段高点（第39课：继续持有条件成立）"
                if held
                else "向上段已跌破前向上段高点（第39课：转入卖出/离场观察）"
            )
        else:
            held = last_seg.high < prev_same.low
            current_rule = (
                "向下段未升破前向下段低点（第39课：继续观望/不回补条件成立）"
                if held
                else "向下段已升破前向下段低点（第39课：转入回补观察）"
            )
    else:
        current_rule = "最近同向段未出现盘整背驰，按第39课条件跟踪"
    return {
        "ai_count": len(units),
        "ai_list": ai_list,
        "comparisons": comparisons,
        "last_comparison": last_cmp or {},
        "current_rule": current_rule,
    }


def same_level_decomposition(ctx: AnalysisContext) -> Dict[str, Any]:
    """第38-40课：同级别分解（Ai 与 Ai+2 盘整背驰比较 + 机械规则 + 自动换档）。

    自动换档（第40课）：当最近3段以上本级别线段被上一级别递归线段覆盖
    （A0+…+At = B1+B2）时，分解自动切换到上一级别（递归线段），并保留本级别分解摘要。
    """
    segs = [s for s in ctx.segs if s.is_sure]
    if len(segs) < 3:
        return {
            "available": False,
            "mode": "当前级别",
            "active_level": "线段",
            "ai_count": len(segs),
            "ai_list": [],
            "comparisons": [],
            "last_comparison": {},
            "current_rule": "已确认线段不足3段，暂无法进行同级别分解",
            "upgrade_hint": "",
        }
    base = _decompose_units(ctx, segs)
    upgrade_hint = ""
    mode = "当前级别"
    active_level = "线段"
    active = base
    # 递归线段(segseg)自身常处于 collect_left/分裂构造而不带 sure 标记；
    # 第40课换档看的是「底层线段全部已确认」的覆盖关系（A0+…+At=B1+B2）。
    covered_segsegs = [
        s
        for s in ctx.segsegs
        if s.line_list and all(bool(getattr(c, "is_sure", False)) for c in s.line_list)
    ]
    if covered_segsegs:
        last_hi = covered_segsegs[-1]
        # 递归线段的 start_line/end_line 为线段(Seg)，其 idx 为线段序号；
        # 覆盖判定必须用线段序号（segs[i].idx），不能用 start_line.idx（那是笔序号）。
        if last_hi.start_line.idx <= segs[-3].idx and last_hi.end_line.idx >= segs[-1].idx:
            upgrade_hint = (
                f"最近{segs[-1].idx - segs[-3].idx + 1}段线段已被上一级别递归线段"
                f"#{last_hi.idx}覆盖，满足第40课换档条件（A0+…+At=B1+B2），自动切换到上一级别分解"
            )
            if len(covered_segsegs) >= 3:
                mode = "换档到上一级别"
                active_level = "递归线段"
                active = _decompose_units(ctx, covered_segsegs)
            else:
                upgrade_hint += "（上一级别已覆盖的递归线段不足3段，暂保留本级别分解）"
    return {
        "available": True,
        "mode": mode,
        "active_level": active_level,
        "ai_count": active["ai_count"],
        "ai_list": active["ai_list"],
        "comparisons": active["comparisons"],
        "last_comparison": active["last_comparison"],
        "current_rule": active["current_rule"],
        "upgrade_hint": upgrade_hint,
        "base": {
            "ai_count": base["ai_count"],
            "current_rule": base["current_rule"],
            "last_comparison": base["last_comparison"],
        },
    }


def multi_interpretation(ctx: AnalysisContext) -> Dict[str, Any]:
    """第33/36课：走势多义性与结合律的当下释义（不预测、只给等价分解与边界）。

    - 第33课：中枢延伸多义性（延伸超5段即构成更高级别中枢的临界）；
    - 第33/36课：结合律下 a、c 可吸收为相邻中枢的波动，走势可简化为两中枢+连接；
    - 第33/36课：结合律动态重组（``reorganize_by_associativity``）给出等价分解候选与评分最优释义；
    - 第36课：不同级别显微镜下的同一走势释义（本级别线段 vs 上一级别递归线段）。

    旧字段 ``available / items / summary`` 保持不变，新增 ``associativity`` 键
    （与 ``TypeReport.associativity`` 同构）；重组结论以新增文字项追加在
    ``items`` 中，旧文字项原样保留，不破坏旧调用。
    """
    items: List[Dict[str, Any]] = []
    assoc = reorganize_by_associativity(ctx)
    valid = ctx.valid_zs
    last_zs = valid[-1] if valid else None
    if last_zs is not None:
        if last_zs.is_level_upgraded:
            b = last_zs.upgrade_bounds()
            b_txt = f"[{b[0]:.2f},{b[1]:.2f}]" if b is not None else "[不可取重叠]"
            items.append(
                {
                    "kind": "中枢延伸多义性（第33课）",
                    "detail": (
                        f"中枢#{last_zs.idx}已延伸{last_zs.line_count}段(3+{last_zs.extension_count})，"
                        f"超过5段延伸上限，已构成更大级别中枢{b_txt}；"
                        "本级别释义与更大级别中枢释义等价，分析已按更大级别中枢区间定位"
                    ),
                }
            )
        elif last_zs.extension_count >= 3:
            remain = max(0, 9 - last_zs.line_count)
            items.append(
                {
                    "kind": "中枢延伸多义性（第33课）",
                    "detail": (
                        f"中枢#{last_zs.idx}当前{last_zs.line_count}段(延伸{last_zs.extension_count}段)，"
                        f"再延伸{remain}段(共9段)即构成更大级别中枢；"
                        "当前仍按本级别中枢延伸释义，边界为第9段出现/中枢区间["
                        f"{last_zs.zd:.2f},{last_zs.zg:.2f}]被有效突破"
                    ),
                }
            )
    if len(valid) >= 2:
        z1, z2 = valid[-2], valid[-1]
        a_abs = False
        if z1.line_in is not None:
            a_abs = z1.dd <= z1.line_in.low and z1.line_in.high <= z1.gg
        c_abs = False
        if z2.line_out is not None:
            c_abs = z2.dd <= z2.line_out.low and z2.line_out.high <= z2.gg
        # 第33课：A、B之间连接段(b)的缺口应为趋势方向且未回补，才可视为“b是跳空缺口”
        want_kind = "up" if z2.dd > z1.gg else ("down" if z2.gg < z1.dd else None)
        gap_b = any(
            z1.end_line.end_raw.idx < g.bar_idx <= z2.begin_line.begin_raw.idx
            and not g.is_covered
            and (want_kind is None or g.kind == want_kind)
            for g in ctx.gaps
        )
        alt_parts = []
        if a_abs:
            alt_parts.append("a段未离开中枢A波动区间[DD,GG]，可吸收为围绕A的中枢波动")
        if c_abs:
            alt_parts.append("c段未离开中枢B波动区间[DD,GG]，可吸收为围绕B的中枢波动")
        if gap_b:
            alt_parts.append("A、B之间连接段含缺口，可简化视为两个中枢直接连接")
        if a_abs and c_abs:
            alt_parts.append("简化释义：整段走势=两个中枢+连接段（a+A+b+B+c → A+B）")
        if alt_parts:
            items.append(
                {
                    "kind": "结合律重排（第33/36课）",
                    "detail": "；".join(alt_parts)
                    + f"；边界：离开B后回抽不破ZG {z2.zg:.2f}则按三买转趋势，回到B区间[ZD {z2.zd:.2f}, ZG {z2.zg:.2f}]内则按中枢震荡",
                }
            )
    if assoc.get("available"):
        detail = str(assoc.get("summary") or "")
        if assoc.get("changed"):
            detail += "（第33课：等价分解不改变走势本身；当前释义采用评分最优分解，默认分解保留为多义性参照）"
        items.append(
            {
                "kind": "结合律动态重组（第33/36课）",
                "detail": detail,
            }
        )
    seg = ctx.current_seg
    if seg is not None and ctx.segsegs:
        segseg = ctx.segsegs[-1]
        if seg.direction == segseg.direction:
            rel = "同向"
        else:
            rel = "反向（本级别走势在上一级别中尚未完成，按第36课大级别分解未完成处理）"
        items.append(
            {
                "kind": "级别释义（第36课）",
                "detail": (
                    f"本级别线段{seg.direction.zh}({'确认' if seg.is_sure else '未确认'}) vs "
                    f"上一级别递归线段#{segseg.idx}{segseg.direction.zh}({'确认' if segseg.is_sure else '未确认'})：{rel}"
                ),
            }
        )
    return {
        "available": bool(items),
        "items": items,
        "summary": "；".join(i["detail"] for i in items),
        "associativity": assoc,
    }


# ---- 第29课 背驰-转折定理：背驰后三种演化 ----


def classify_divergence_evolution(ctx: AnalysisContext) -> Dict[str, Any]:
    """第29课 缠中说禅背驰-转折定理：
    某级别趋势背驰将导致 ①该趋势最后一个中枢的级别扩展、②该级别更大级别的盘整、
    ③该级别以上级别的反趋势。判别关键是反弹第1个次级别走势能否回到最后一个中枢。
    """
    bsps = list(ctx.engine.bs_points) + list(ctx.engine.seg_bs_points)
    cands = [b for b in bsps if any(t in (BspType.T1, BspType.T1P) for t in b.types)]
    if not cands:
        return {"available": False, "stage": "无背驰买卖点", "evolution": "", "detail": ""}
    cands.sort(key=lambda b: (b.raw_bar.idx, 1 if BspType.T1 in b.types else 0), reverse=True)
    bsp = cands[0]
    is_buy = bsp.is_buy
    anchor_idx = bsp.raw_bar.idx
    bars_since = ctx.bars_ago(anchor_idx)
    zs_seq = [z for z in ctx.valid_zs if z.begin_line.idx <= bsp.line.idx]
    zs = zs_seq[-1] if zs_seq else ctx.active_zs
    base = {
        "available": True,
        "bsp_type": bsp.type_str,
        "bsp_direction": "buy" if is_buy else "sell",
        "divergence_kind": bsp.divergence_kind,
        "anchor": round(bsp.price, 4),
        "bars_since_bsp": bars_since,
        # 第24/29/53课：背驰/买卖点具有当下性；距当前过久的背驰演化只作历史记录，不作为当前信号
        "stale": bars_since > 120,
    }
    if zs is None:
        base.update({"stage": "无对应中枢", "evolution": "", "detail": "背驰点前无有效中枢，无法按第29课分类演化"})
        return base
    base["zs"] = {
        "idx": zs.idx,
        "zd": round(zs.zd, 4),
        "zg": round(zs.zg, 4),
        "dd": round(zs.dd, 4),
        "gg": round(zs.gg, 4),
    }
    after = ctx.raw_bars[anchor_idx + 1 :]
    if not after:
        base.update(
            {
                "stage": "待观察",
                "evolution": "待观察",
                "detail": "背驰点即为最新K线，尚无后续走势验证演化",
            }
        )
        return base
    if is_buy:
        extreme = max(b.high for b in after)
        touched_dd = extreme >= zs.dd
        reentered = extreme >= zs.zd
        broke_zg = extreme > zs.zg
        new_zs = [z for z in ctx.valid_zs if z.begin_line.idx > bsp.line.idx]
        if not touched_dd:
            stage, evolution = "待观察", "待观察"
            detail = f"反弹最高{extreme:.2f}尚未触及最后中枢DD {zs.dd:.2f}，最弱演化仍可能"
        elif not reentered:
            stage, evolution = "最弱演化", "最后中枢级别扩展"
            detail = (
                f"反弹最高{extreme:.2f}仅触及最后中枢DD {zs.dd:.2f}、未回到中枢区间[ZD {zs.zd:.2f}, ZG {zs.zg:.2f}]"
                " → 第29课第一种：最后中枢级别扩展（最弱反弹）"
            )
        elif any(z.zd > zs.zg for z in new_zs):
            stage, evolution = "转折确认", "反趋势"
            detail = "已回到最后中枢并在其上方形成反向新中枢 → 第29课第三种：该级别以上级别的反趋势"
        elif broke_zg:
            stage, evolution = "转折演化", "更大级别盘整/三买转化"
            detail = (
                f"已突破最后中枢ZG {zs.zg:.2f}，回试不破ZG则盘整背驰转化为第三类买点（转反趋势），"
                "否则第29课第二种：更大级别盘整"
            )
        else:
            stage, evolution = "转折演化", "更大级别盘整"
            detail = "反弹已回到最后中枢区间但未形成上方新中枢 → 第29课第二种：该级别更大级别的盘整"
    else:
        extreme = min(b.low for b in after)
        touched_gg = extreme <= zs.gg
        reentered = extreme <= zs.zg
        broke_zd = extreme < zs.zd
        new_zs = [z for z in ctx.valid_zs if z.begin_line.idx > bsp.line.idx]
        if not touched_gg:
            stage, evolution = "待观察", "待观察"
            detail = f"回跌最低{extreme:.2f}尚未触及最后中枢GG {zs.gg:.2f}，最弱演化仍可能"
        elif not reentered:
            stage, evolution = "最弱演化", "最后中枢级别扩展"
            detail = (
                f"回跌最低{extreme:.2f}仅触及最后中枢GG {zs.gg:.2f}、未回到中枢区间[ZD {zs.zd:.2f}, ZG {zs.zg:.2f}]"
                " → 第29课第一种：最后中枢级别扩展（最弱回抽）"
            )
        elif any(z.zg < zs.zd for z in new_zs):
            stage, evolution = "转折确认", "反趋势"
            detail = "已回到最后中枢并在其下方形成反向新中枢 → 第29课第三种：该级别以上级别的反趋势"
        elif broke_zd:
            stage, evolution = "转折演化", "更大级别盘整/三卖转化"
            detail = (
                f"已跌破最后中枢ZD {zs.zd:.2f}，反抽不破ZD则盘整背驰转化为第三类卖点（转反趋势），"
                "否则第29课第二种：更大级别盘整"
            )
        else:
            stage, evolution = "转折演化", "更大级别盘整"
            detail = "回跌已回到最后中枢区间但未形成下方新中枢 → 第29课第二种：该级别更大级别的盘整"
    if base["stale"]:
        detail = f"距当前{bars_since}根K线，历史背驰演化：{detail}"
        stage = f"历史背驰（{bars_since}根前）"
    base.update({"stage": stage, "evolution": evolution, "detail": detail})
    return base


# ---- 第89/90/99课 中阴阶段 ----


def boll_bandwidth_percentile(ctx: AnalysisContext, window: int = 120) -> Optional[float]:
    """当前BOLL带宽在最近 window 根K线中的分位（0..1），用于第90课中阴结束时间辅助判断。"""
    vals: List[float] = []
    for b in ctx.raw_bars[-window:]:
        ind = b.ind
        if ind.boll_mid > 1e-12:
            vals.append((ind.boll_up - ind.boll_low) / ind.boll_mid)
    if len(vals) < 20:
        return None
    cur = vals[-1]
    below = sum(1 for v in vals if v <= cur)
    return below / len(vals)


def classify_zhongyin(ctx: AnalysisContext) -> Dict[str, Any]:
    """第89/90/99课 中阴阶段：背驰后进入中阴，必先形成次级别中枢；
    中枢落在前走势最后中枢范围内为健康，回到更早中枢为不健康；BOLL收口辅助判断结束时间。
    """
    window = 120
    boll_pct = boll_bandwidth_percentile(ctx, window)
    ind = ctx.last_bar.ind
    boll_hint = ""
    squeeze_note = ""
    if ind.boll_mid > 1e-12:
        width_pct = (ind.boll_up - ind.boll_low) / ind.boll_mid * 100.0
        prev_bar = ctx.raw_bars[-2] if len(ctx.raw_bars) >= 2 else None
        if prev_bar is not None and prev_bar.ind.boll_up > 0:
            # 第90课：从上轨上跌回其下/从下轨下涨回其上 = 超强区域转向一般性区域
            if prev_bar.close > prev_bar.ind.boll_up and ctx.close < ind.boll_up:
                boll_hint = "价格从上轨上方跌回轨道内：超强区域转向一般，进入中阴/第一类卖点观察（第90课）"
            elif prev_bar.close < prev_bar.ind.boll_low and ctx.close > ind.boll_low:
                boll_hint = "价格从下轨下方涨回轨道内：超强区域转向一般，进入中阴/第一类买点观察（第90课）"
        if not boll_hint and boll_pct is not None and boll_pct <= 0.2:
            squeeze_note = (
                f"BOLL收口（带宽{width_pct:.2f}%，处于{window}根低{boll_pct * 100:.0f}%分位）："
                "关注变盘与第三类买卖点"
            )
        elif not boll_hint and boll_pct is not None and boll_pct >= 0.8:
            squeeze_note = f"BOLL张口（带宽{width_pct:.2f}%，历史高{boll_pct * 100:.0f}%分位）：处于超强/变盘区域"
    boll_pct_out = None if boll_pct is None else round(boll_pct * 100.0, 1)

    def _boll_out(active: bool) -> str:
        if boll_hint:
            return boll_hint
        if not squeeze_note:
            return ""
        if active:
            return f"{squeeze_note}；中阴结束时间临近（第90课：5分钟中阴看30分钟BOLL收口）"
        return squeeze_note

    bsps = list(ctx.engine.bs_points) + list(ctx.engine.seg_bs_points)
    cands = [b for b in bsps if BspType.T1 in b.types] or [b for b in bsps if BspType.T1P in b.types]
    if not cands:
        return {
            "active": False,
            "stage": "非中阴",
            "health": "",
            "boll_hint": _boll_out(False),
            "boll_bandwidth_pct": boll_pct_out,
            "detail": "无第一类买卖点(背驰)作为中阴起点",
            "ended": False,
            "end_bar_idx": None,
        }
    cands.sort(key=lambda b: (b.raw_bar.idx, 1 if BspType.T1 in b.types else 0), reverse=True)
    bsp = cands[0]
    bars_ago = ctx.bars_ago(bsp.raw_bar.idx)
    if bars_ago > 120:
        return {
            "active": False,
            "stage": "中阴已过期",
            "health": "",
            "boll_hint": _boll_out(False),
            "boll_bandwidth_pct": boll_pct_out,
            "bsp_type": bsp.type_str,
            "bars_since_bsp": bars_ago,
            "detail": f"最近第一类买卖点距当前{bars_ago}根K线，中阴阶段已结束或进入新走势",
            "ended": True,
            "end_bar_idx": None,
        }
    if bsp.is_seg_bsp:
        higher = [z for z in ctx.engine.segzs_list if z.begin_line.idx > bsp.line.idx]
        level_name = "递归线段级中枢"
        same_level_bsp = ctx.engine.seg_bs_points
    else:
        higher = [z for z in ctx.valid_zs if z.begin_line.idx > bsp.line.idx]
        level_name = "高一级中枢"
        same_level_bsp = ctx.engine.bs_points
    zs_seq = [z for z in ctx.valid_zs if z.begin_line.idx <= bsp.line.idx]
    prev_zs = zs_seq[-1] if zs_seq else None
    prev2_zs = zs_seq[-2] if len(zs_seq) >= 2 else None
    ended = False
    end_bar_idx: Optional[int] = None
    if not higher:
        stage = "中阴进行中(等待次级别中枢形成)"
        health = "待定"
        detail = (
            f"第89课：{bsp.type_str}后进入中阴阶段，走势分解必先出现一个{level_name}"
            "（100%必然），当前尚未形成，按中枢震荡处理"
        )
    else:
        nz = higher[0]
        if prev_zs is not None and not (nz.zg < prev_zs.dd or nz.zd > prev_zs.gg):
            health = "健康"
            health_txt = "中阴中枢落在前走势最后中枢范围内（第99课：健康的中阴）"
        elif prev2_zs is not None and not (nz.zg < prev2_zs.dd or nz.zd > prev2_zs.gg):
            health = "不健康"
            health_txt = "中阴中枢已回到前走势更早的中枢范围（第99课：不健康/危险，最后一个中枢是关键位置）"
        else:
            health = "待确认"
            health_txt = "中阴中枢与前走势最后中枢无重叠，需观察是否形成新趋势"
        # 第101课：中阴结束 = 中阴中枢形成后出现同向第三类买卖点（新走势确认），
        # 此后不存在第一、二类买卖点，只存在第三类买卖点与中枢震荡买卖点。
        new_dir_buy = bool(bsp.is_buy)
        t3s = [
            b
            for b in same_level_bsp
            if b.raw_bar.idx > nz.end_line.end_raw.idx
            and b.is_buy == new_dir_buy
            and any(t in (BspType.T3A, BspType.T3B) for t in b.types)
        ]
        if t3s:
            t3s.sort(key=lambda b: b.raw_bar.idx)
            ended = True
            end_bar_idx = t3s[0].raw_bar.idx
            health_txt += f"；已出现同向第三类买卖点（第101课），中阴结束、新走势确认"
        stage = "中阴中枢已形成"
        detail = (
            f"第89课：{bsp.type_str}后已形成{level_name}[{nz.zd:.2f},{nz.zg:.2f}]；{health_txt}；"
            "其后按该中枢延伸或第三类买卖点处理"
        )
    return {
        "active": True,
        "stage": stage,
        "health": health,
        "boll_hint": _boll_out(True),
        "boll_bandwidth_pct": boll_pct_out,
        "bsp_type": bsp.type_str,
        "bsp_direction": "buy" if bsp.is_buy else "sell",
        "bars_since_bsp": bars_ago,
        "detail": detail,
        "ended": ended,
        "end_bar_idx": end_bar_idx,
    }
