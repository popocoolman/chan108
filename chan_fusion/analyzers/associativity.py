"""第33/36课 结合律动态重组（走势分解的等价重排与统一评分选优）。

来源与要点（原文见 ``.audit/lessons/lesson_033.txt`` / ``lesson_036.txt``）：

- 第33课：走势分解的多义性与结合律。同一段走势可以有多种等价分解：
  a+A+b+B+c 中，若进入段 a 未离开中枢 A 的波动区间 [DD, GG]，则 a 可视为
  围绕 A 的中枢波动（并入 A）；离开段 c 同理可并入 B；9 段延伸（3+6）构成
  更高级别中枢（三组三段子中枢取公共重叠）。
- 第36课：走势分解的边界可以随结合律移动——把进入后的回抽并入前一段走势，
  新中枢起点后移；把离开后的回抽并入后续走势，中枢终点前移；分解要“避繁就简”。

本模块在 **本级别线段中枢**（``ctx.engine.segzs_list``，由本级别线段构成）上，
枚举若干合法的等价分解候选，统一校验、统一评分、选出最优，并可独立调用：

    from chan_fusion.analyzers.associativity import reorganize_by_associativity
    assoc = reorganize_by_associativity(ctx)

候选族（均在只读 ctx 上操作，不改动 ctx / engine 任何状态）：

1. ``default``：当前引擎分解（``segzs_list`` 中枢 + 余段作进入/连接/离开段）；
   若引擎 ``segzs_list`` 为空，默认 ``legacy`` 把整段走势作为一个无中枢单元。
2. ``scan``：仅当引擎 ``segzs_list`` 为空时启用——按“连续 3 段重叠、延伸线须
   与核心区间重叠”的线段重叠定义自左向右重扫本级别中枢。
3. ``absorb``：a/c 吸收（第33/36课）。紧邻核心、且整段落在中枢 [DD, GG] 内的
   连续线段并入该中枢；支持单个中枢吸收进入段/离开段、两者都吸收、全部吸收
   （相邻中枢对同一缺口段冲突时：后中枢的进入段 a 优先，已并入前中枢的离开段
   c 不再重复吸收）。
4. ``shift_start`` / ``shift_end``：边界平移（第36课）。起点后移 1/2 段后从新
   起点按全序列最大延伸重算中枢（受下一基础中枢边界约束）；长度 >= 5 的中枢
   终点前移 2 段（保留前 3 段核心及其余延伸）。
5. ``split``：9 段延伸拆分（第33课）。核心长度 >= 9 时拆为 3 个子中枢
   （前 3 段 / 次 3 段 / 剩余段），三者核心区间有公共重叠时升级为更高级别中枢；
   无公共重叠则拒绝（不构成更高级别中枢）。

合法校验（任一不满足即过滤进 ``rejected``，不会进入候选）：

- V1 单元连续铺满全部线段（起点 0、终点 n-1、相邻无缝隙/重叠）。
- V2 中枢核心几何：前 3 段重合出 [ZD, ZG]（ZG > ZD），核心首尾同向、方向交替，
  延伸线（同向线，自第 5 段起每 2 段一条）须与 [ZD, ZG] 有严格重叠；
  DD/GG 为全部核心线段极值。与引擎 ZS 的 z.zg/zd/dd/gg 一致性另行校验。
- V3 吸收段紧邻核心且每段范围 [low, high] 落在 [DD, GG] 内。
- V4 中枢前后紧邻段方向 = 中枢趋势方向（核心首段反向；即进入段/离开段方向）。
- V5 相邻中枢：同向时后中枢不得整体越过前中枢反向侧（up：B.GG < A.DD 非法；
  down：B.DD > A.GG 非法）；反向（转折）一律合法。
- V6 同向干净延续（up：B.DD > A.GG；down：B.GG < A.DD）时，若两中枢间有连接段，
  连接段净方向须与趋势方向一致。
- V7 拆分候选的三个子中枢须各合法、且三子中枢核心区间有公共重叠。

评分（满分 100，各维度独立可解释，``score_detail`` 为各维度得分）：

- ``standard_units`` 25：标准单元占比。连接段恰 1 段记标准；中枢核心恰 3 段记
  标准（a/c 吸收不改变核心段数，仍按核心标准计——第33课 a/c 只是并入中枢波动，
  不改变中枢本身由 3 段次级别走势构成）。得分 = 25 * 标准单元数 / 单元数。
- ``boundary_extremes`` 20：相邻中枢边界高低点关系（基于“有效中枢序列”，
  拆分候选把子中枢组视为一个更高级别中枢参与相邻比较，合法性仍逐个检查子中枢）。
  同向：干净延续（完全分离）1.0、同向重叠 0.5；反向：干净反转 1.0、
  区间重叠 0.6、后中枢整体越过前中枢 0.3；不足 2 个有效中枢按中性 0.5。
  得分 = 20 * 均值。
- ``direction_consistency`` 20：方向一致。同向干净延续 1.0、同向重叠 0.8、
  反向转折 0.6；不足 2 个有效中枢按中性 0.7。得分 = 20 * 均值。
- ``extension`` 15：延伸惩罚。有中枢时 15 * (1 - 延伸段数 / 核心总段数)，
  延伸段数 = Σ(核心段数 - 3)；无中枢 0。
- ``coverage`` 10：完整铺满全部本级别线段（合法校验通过即 10）。
- ``gaps`` 10：未回补跳空。暴露在连接段/单元边界/首尾的未回补缺口按 1.0 权重；
  落入中枢单元（含吸收段与核心内部/边界）的按 0.25 权重（中枢震荡内更易回补）。
  得分 = 10 * max(0, 1 - min(1, (暴露数 + 0.25 * 中枢内数) / 单元数))。

选优：默认候选优先（平局保默认）；否则取严格最高分；再按分数降序展示其余候选。
``changed`` 以结构签名（单元边界 + 各中枢核心/吸收段 + 更高级别中枢）是否不同于
默认判定。

对外返回（``reorganize_by_associativity``）：

    {
      "available": bool, "old": dict | None, "new": dict | None,
      "changed": bool, "candidates": [dict, ...], "summary": str,
      "selected_id": str | None, "old_score": float | None,
      "new_score": float | None, "delta_score": float,
      "candidates_total": int, "weights": {...}, "basis": {...},
      # include_rejected=True 时追加：
      "rejected": [{"id", "label", "family", "reasons": [...]}, ...],
    }

无候选（本级别线段不足 3 段或计算异常）时返回 ``available=False``，
``old=new=None, changed=False, candidates=[], selected_id=None``，并给出 ``note``。
本函数只读 ctx、不抛异常；旧字段/旧调用完全不受影响（本模块为纯新增）。
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Dict, List, Optional, Sequence, Tuple

__all__ = ["reorganize_by_associativity", "WEIGHTS", "DEFAULT_MAX_CANDIDATES"]

WEIGHTS: Dict[str, float] = {
    "standard_units": 25.0,
    "boundary_extremes": 20.0,
    "direction_consistency": 20.0,
    "extension": 15.0,
    "coverage": 10.0,
    "gaps": 10.0,
}

DEFAULT_MAX_CANDIDATES = 12
MAX_REJECTED = 16
_EPS = 1e-9

_LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"

_TREND_ZH = {
    "up_trend": "向上趋势（同向延续）",
    "down_trend": "向下趋势（同向延续）",
    "consolidation": "盘整（中枢重叠/单中枢）",
    "reversal": "转折（多中枢方向切换）",
    "no_pivot": "未形成本级别中枢",
}

_TUNABLE = ("zd", "zg", "dd", "gg")


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------


def _num(x: Any) -> float:
    try:
        v = float(x)
        if v != v:  # NaN
            return 0.0
        return v
    except Exception:
        return 0.0


def _price(x: Any) -> float:
    """价格四舍五入（展示/输出用，2 位小数足够 A 股定价；比较仍用原始精度）。"""
    try:
        return round(float(x), 2)
    except Exception:
        return 0.0


def _r(x: Any, nd: int = 4) -> float:
    try:
        return round(float(x), nd)
    except Exception:
        return 0.0


def _letter(i: int) -> str:
    if 0 <= i < len(_LETTERS):
        return _LETTERS[i]
    return f"P{i + 1}"


def _seg_dir(seg: Any) -> str:
    d = getattr(seg, "direction", None)
    v = getattr(d, "value", d)
    if v in ("up", "down"):
        return str(v)
    # 兜底：按起止价推断
    try:
        return "up" if float(seg.end_val) >= float(seg.begin_val) else "down"
    except Exception:
        return "up"


def _opposite(d: str) -> str:
    return "down" if d == "up" else "up"


def _dir_zh(d: str) -> str:
    return "向上" if d == "up" else "向下"


def _seg_low(seg: Any) -> float:
    try:
        return float(seg.low)
    except Exception:
        return min(_num(getattr(seg, "begin_val", 0.0)), _num(getattr(seg, "end_val", 0.0)))


def _seg_high(seg: Any) -> float:
    try:
        return float(seg.high)
    except Exception:
        return max(_num(getattr(seg, "begin_val", 0.0)), _num(getattr(seg, "end_val", 0.0)))


def _overlap(low: float, high: float, zd: float, zg: float) -> bool:
    """严格重叠（与引擎 _has_overlap(equal=False) 一致）。"""
    return high > zd and low < zg


def _within(seg: Any, dd: float, gg: float, eps: float = 1e-8) -> bool:
    return _seg_low(seg) >= dd - eps and _seg_high(seg) <= gg + eps


def _seg_sig(seg: Any) -> Tuple[int, Optional[int], Optional[int]]:
    try:
        b = int(seg.begin_raw.idx)
        e = int(seg.end_raw.idx)
        if b > e:
            b, e = e, b
        return (0, b, e)
    except Exception:
        return (0, None, None)


# ---------------------------------------------------------------------------
# 核心几何：线段中枢的规范构造与延伸
# ---------------------------------------------------------------------------


def _core_geometry(segs: Sequence[Any], begin: int, end: int) -> Tuple[Optional[Dict[str, float]], str]:
    """按第33课/引擎语义计算线段核心 [begin, end] 的几何。

    规则（与 ``ChanEngine.build_pivots`` 的 seg-level 构造等价的规范表述）：
    - 核心至少 3 段，首尾同向（段数奇数），方向交替；
    - 前 3 段重合：ZD = max(low), ZG = min(high)，要求 ZG > ZD；
    - 自第 5 段起，同向延伸线（偏移 4,6,...）须与 [ZD, ZG] 严格重叠；
    - DD = 全部核心段 low 的最小值，GG = 全部核心段 high 的最大值。
    """
    n = len(segs)
    if begin < 0 or end >= n or begin > end:
        return None, f"核心区间越界[{begin},{end}]（共{n}段）"
    if end - begin + 1 < 3:
        return None, f"核心仅{end - begin + 1}段，不足3段"
    lines = list(segs[begin : end + 1])
    if len(lines) % 2 == 0:
        return None, f"核心线段数为偶数({len(lines)}段)，首尾不同向"
    dirs = [_seg_dir(x) for x in lines]
    for k in range(1, len(dirs)):
        if dirs[k] == dirs[k - 1]:
            return None, f"核心第{k + 1}段方向未交替"
    if dirs[0] != dirs[-1]:
        return None, "核心首尾线段方向不一致"
    first3 = lines[:3]
    zd = max(_seg_low(x) for x in first3)
    zg = min(_seg_high(x) for x in first3)
    if not (zg > zd + 1e-12):
        return None, f"核心前三段无重叠（ZD {zd:.2f} ≥ ZG {zg:.2f}）"
    for off in range(4, len(lines), 2):
        ln = lines[off]
        if dirs[off] != dirs[0]:
            return None, f"延伸线偏移{off}方向异常"
        if not _overlap(_seg_low(ln), _seg_high(ln), zd, zg):
            return None, f"第{off + 1}段延伸线[{_seg_low(ln):.2f},{_seg_high(ln):.2f}]未与核心区间[{zd:.2f},{zg:.2f}]重叠"
    dd = min(_seg_low(x) for x in lines)
    gg = max(_seg_high(x) for x in lines)
    return {"zd": zd, "zg": zg, "dd": dd, "gg": gg, "line_count": len(lines)}, ""


def _extend_core(segs: Sequence[Any], begin: int, cap: int) -> Optional[Dict[str, Any]]:
    """从 begin 起构造“核心前 3 段 + 向右最大延伸”的中枢，终点不超过 cap。"""
    n = len(segs)
    if begin < 0 or begin + 2 > min(cap, n - 1):
        return None
    geo, _ = _core_geometry(segs, begin, begin + 2)
    if geo is None:
        return None
    zd, zg = geo["zd"], geo["zg"]
    e = begin + 2
    while e + 2 <= min(cap, n - 1):
        ln = segs[e + 2]
        if _overlap(_seg_low(ln), _seg_high(ln), zd, zg):
            e += 2
        else:
            break
    g2, _ = _core_geometry(segs, begin, e)
    if g2 is None:
        return None
    return {"begin": begin, "end": e, **g2}


def _scan_pivots(segs: Sequence[Any]) -> List[Dict[str, Any]]:
    """仅当引擎本级别中枢为空时的回退：按线段重叠定义自左向右重扫中枢。

    贪心：从当前线段 i 起尝试 3 段重叠（允许 i=0 无进入段）；成功后在 cap 内
    向右最大延伸；下一中枢自 e+1 起（允许与前一中枢共用边界段作进入段）。
    所有构造仍由 ``_core_geometry`` 规范校验并由统一合法性校验二次检查。
    """
    n = len(segs)
    out: List[Dict[str, Any]] = []
    if n < 3:
        return out
    i = 0
    while i + 2 <= n - 1:
        geo, _ = _core_geometry(segs, i, i + 2)
        if geo is None:
            i += 1
            continue
        e = i + 2
        while e + 2 <= n - 1:
            ln = segs[e + 2]
            if _overlap(_seg_low(ln), _seg_high(ln), geo["zd"], geo["zg"]):
                e += 2
            else:
                break
        g2, _ = _core_geometry(segs, i, e)
        if g2 is None:
            i += 1
            continue
        out.append({"begin": i, "end": e, **g2, "source": "scan"})
        i = e + 1
    return out


# ---------------------------------------------------------------------------
# 上下文读取（只读、容错）
# ---------------------------------------------------------------------------


def _segs_of(ctx: Any) -> List[Any]:
    segs: List[Any] = []
    try:
        segs = list(getattr(ctx, "segs", None) or [])
    except Exception:
        segs = []
    if not segs:
        try:
            eng = getattr(ctx, "engine", None)
            segs = list(getattr(eng, "seg_list", None) or [])
        except Exception:
            segs = []
    return segs


def _gaps_of(ctx: Any) -> List[Any]:
    try:
        return list(getattr(ctx, "gaps", None) or [])
    except Exception:
        try:
            return list(getattr(getattr(ctx, "engine", None), "gaps", None) or [])
        except Exception:
            return []


def _segsegs_count(ctx: Any) -> int:
    try:
        return len(list(getattr(ctx, "segsegs", None) or []))
    except Exception:
        try:
            return len(list(getattr(getattr(ctx, "engine", None), "segseg_list", None) or []))
        except Exception:
            return 0


def _engine_cores(ctx: Any, segs: Sequence[Any]) -> List[Dict[str, Any]]:
    """读取引擎本级别中枢 segzs_list 并转为核心描述；任一不合法则整体回退扫描。"""
    try:
        zs_list = list(getattr(getattr(ctx, "engine", None), "segzs_list", None) or [])
    except Exception:
        zs_list = []
    if not zs_list:
        return []
    cores: List[Dict[str, Any]] = []
    n = len(segs)
    for z in zs_list:
        try:
            lines = list(getattr(z, "lines", None) or [])
            if lines:
                b = int(lines[0].idx)
                e = int(lines[-1].idx)
            else:
                b = int(z.begin_line.idx)
                e = int(z.end_line.idx)
            if not (0 <= b <= e < n):
                return []
            if [int(x.idx) for x in lines] != list(range(b, e + 1)):
                return []
            geo, _ = _core_geometry(segs, b, e)
            if geo is None:
                return []
            for k in _TUNABLE:
                zv = getattr(z, k, None)
                if zv is not None and abs(_num(zv) - geo[k]) > 1e-6:
                    return []
            cores.append(
                {
                    "begin": b,
                    "end": e,
                    "zd": geo["zd"],
                    "zg": geo["zg"],
                    "dd": geo["dd"],
                    "gg": geo["gg"],
                    "source": "engine",
                    "is_level_upgraded": bool(getattr(z, "is_level_upgraded", False)),
                }
            )
        except Exception:
            return []
    # 引擎中枢按出现顺序；必须互不重叠
    cores.sort(key=lambda c: c["begin"])
    for i in range(1, len(cores)):
        if cores[i]["begin"] <= cores[i - 1]["end"]:
            return []
    return cores


# ---------------------------------------------------------------------------
# 候选构造：单元、中枢摘要、校验
# ---------------------------------------------------------------------------


def _norm_cores(segs: Sequence[Any], cores: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for c in cores:
        cc = dict(c)
        cc["trend_dir"] = cc.get("trend_dir") or _opposite(_seg_dir(segs[cc["begin"]]))
        out.append(cc)
    return out


def _make_leg_unit(idx: int, segs: Sequence[Any], begin: int, end: int, role: str) -> Dict[str, Any]:
    bv = _num(segs[begin].begin_val)
    ev = _num(segs[end].end_val)
    abs_b = abs(bv)
    eps = max(1e-9, abs_b * 1e-9)
    if ev > bv + eps:
        net = "up"
    elif ev < bv - eps:
        net = "down"
    else:
        net = "flat"
    chg = ((ev - bv) / abs_b * 100.0) if abs_b > 0 else 0.0
    cnt = end - begin + 1
    if role == "a":
        label = "进入段a"
        note = "第33课 a 段：进入首个中枢前的次级别走势（本级别连接段）"
    elif role == "b":
        label = "连接段b"
        note = "第33课 b 段：两中枢之间的连接段，方向应与趋势一致（同向延续时由 V6 校验）"
    elif role == "c":
        label = "离开段c"
        note = "第33课 c 段：离开最后一个中枢的次级别走势"
    else:
        label = "整段走势（无本级别中枢）"
        note = "本级别中枢缺失：整段走势作为一个单元处理，无中枢可分解"
    note += "；单段=标准" if cnt == 1 else f"；{cnt}段=非标准（盘整/多段连接）"
    return {
        "idx": idx,
        "kind": "leg",
        "role": role,
        "label": label,
        "note": note,
        "begin_seg": begin,
        "end_seg": end,
        "seg_count": cnt,
        "begin_val": _price(bv),
        "end_val": _price(ev),
        "net_change_pct": _r(chg, 2),
        "direction": net,
        "direction_zh": {"up": "向上", "down": "向下", "flat": "走平"}.get(net, "走平"),
    }


def _make_pivot_unit(
    idx: int,
    pidx: int,
    segs: Sequence[Any],
    core: Dict[str, Any],
    unit_begin: int,
    unit_end: int,
    absorbed_before: Sequence[int],
    absorbed_after: Sequence[int],
) -> Dict[str, Any]:
    cb, ce = int(core["begin"]), int(core["end"])
    line_count = ce - cb + 1
    ext = max(0, line_count - 3)
    zd, zg, dd, gg = _num(core["zd"]), _num(core["zg"]), _num(core["dd"]), _num(core["gg"])
    td = core.get("trend_dir") or _opposite(_seg_dir(segs[cb]))
    source = str(core.get("source", "engine"))
    in_higher = core.get("higher_group") is not None
    parent_pivot = core.get("parent_pivot")
    if "is_level_upgraded" in core and core["is_level_upgraded"] is not None:
        level_up = bool(core["is_level_upgraded"]) and not in_higher
    else:
        level_up = (line_count >= 9) and not in_higher
    label = _letter(pidx)
    ub, ue = unit_begin, unit_end
    ab = [int(x) for x in absorbed_before]
    aa = [int(x) for x in absorbed_after]
    begin_bar = int(segs[ub].begin_raw.idx)
    end_bar = int(segs[ue].end_raw.idx)
    pivot = {
        "idx": pidx,
        "label": label,
        "source": source,
        "zg": _price(zg),
        "zd": _price(zd),
        "zz": _price((zd + zg) * 0.5),
        "gg": _price(gg),
        "dd": _price(dd),
        "trend_dir": td,
        "trend_zh": _dir_zh(td),
        "begin_seg": ub,
        "end_seg": ue,
        "unit_begin_seg": ub,
        "unit_end_seg": ue,
        "core_begin_seg": cb,
        "core_end_seg": ce,
        "begin_bar": begin_bar,
        "end_bar": end_bar,
        "unit_begin_bar": begin_bar,
        "unit_end_bar": end_bar,
        "core_begin_bar": int(segs[cb].begin_raw.idx),
        "core_end_bar": int(segs[ce].end_raw.idx),
        "line_count": line_count,
        "core_seg_count": line_count,
        "seg_count": ue - ub + 1,
        "extension_count": ext,
        "is_extended": line_count > 3,
        "is_level_upgraded": level_up,
        "absorbed_before": ab,
        "absorbed_after": aa,
        "begin_val": _price(segs[ub].begin_val),
        "end_val": _price(segs[ue].end_val),
        "core_begin_val": _price(segs[cb].begin_val),
        "core_end_val": _price(segs[ce].end_val),
        "parent_pivot": parent_pivot,
        "in_higher_level_pivot": bool(in_higher),
        "higher_group": core.get("higher_group"),
        "note": (
            f"第33课 中枢{label}：{line_count}段核心"
            f"（{'标准3段' if line_count == 3 else f'延伸{ext}段'}），"
            f"区间[ZD {zd:.2f}, ZG {zg:.2f}]，波动[DD {dd:.2f}, GG {gg:.2f}]"
            + (
                f"；吸收进入段a seg{ab}"
                if ab
                else ""
            )
            + (f"；吸收离开段c seg{aa}" if aa else "")
            + ("；由9段延伸拆分子中枢" if in_higher else "")
        ),
    }
    return {
        "idx": idx,
        "kind": "pivot",
        "role": label,
        "label": f"中枢{label}（{_dir_zh(td)}）",
        "note": (
            f"第33课 中枢{label}：核心{line_count}段（{'标准' if line_count == 3 else f'延伸{ext}段'}）+ "
            f"吸收前{len(ab)}段/后{len(aa)}段；区间[ZD {zd:.2f}, ZG {zg:.2f}]，波动[DD {dd:.2f}, GG {gg:.2f}]"
        ),
        "begin_seg": ub,
        "end_seg": ue,
        "seg_count": ue - ub + 1,
        "core_begin_seg": cb,
        "core_end_seg": ce,
        "core_seg_count": line_count,
        "absorbed_before": ab,
        "absorbed_after": aa,
        "begin_val": _price(segs[ub].begin_val),
        "end_val": _price(segs[ue].end_val),
        "direction": "range",
        "direction_zh": "震荡",
        "trend_dir": td,
        "trend_zh": _dir_zh(td),
        "label_trend": _dir_zh(td),
        "pivot": pivot,
        "source": source,
    }


def _build_units(
    segs: Sequence[Any],
    cores: Sequence[Dict[str, Any]],
    absorb_before: Optional[Dict[int, Sequence[int]]] = None,
    absorb_after: Optional[Dict[int, Sequence[int]]] = None,
) -> Tuple[List[Dict[str, Any]], str]:
    """把核心序列 + 吸收请求展开为连续单元（leg / pivot），返回 (units, error)。

    吸收请求约定：``absorb_before``/``absorb_after`` 为 ``{中枢序号: [线段下标,...]}``。
    - 进入段 a（before）：必须是核心前紧邻的一段连续后缀 ``[cb-k, ..., cb-1]``；
    - 离开段 c（after）：必须是核心后紧邻的一段连续前缀 ``[ce+1, ..., ce+k]``；
    - 相邻中枢争用同一缺口段（前中枢的 after 与后中枢的 before 重叠）时，
      后中枢的进入段 a 优先，前中枢的离开段 c 放弃重叠段（见 ``absorb_conflicts``）。
    """
    n = len(segs)
    p = len(cores)
    if p == 0:
        if n <= 0:
            return [], "无本级别线段"
        return [_make_leg_unit(0, segs, 0, n - 1, "only")], ""
    raw_b = absorb_before or {}
    raw_a = absorb_after or {}
    before: List[List[int]] = [[] for _ in range(p)]
    after: List[List[int]] = [[] for _ in range(p)]
    legs_before: List[Optional[Tuple[int, int]]] = [None] * p
    prev_end = -1
    for i, core in enumerate(cores):
        b, e = int(core["begin"]), int(core["end"])
        lo = prev_end + 1
        hi = b - 1
        ab = sorted(int(x) for x in raw_b.get(i, []) or [])
        aa_prev = sorted(int(x) for x in raw_a.get(i - 1, []) or []) if i > 0 else []
        if ab:
            if ab != list(range(b - len(ab), b)) or ab[0] < lo or ab[-1] > hi:
                return [], (
                    f"中枢{_letter(i)}吸收进入段{ab}不紧邻核心seg{b}"
                    f"（进入段须为连续后缀且不跨入前一中枢，可用区间seg{lo}-seg{hi}）"
                )
        if aa_prev:
            if aa_prev != list(range(prev_end + 1, prev_end + 1 + len(aa_prev))) or aa_prev[-1] > hi:
                return [], (
                    f"中枢{_letter(i - 1)}吸收离开段{aa_prev}不紧邻核心终点seg{prev_end}"
                    f"（离开段须为连续前缀且不跨入后一中枢，可用区间seg{lo}-seg{hi}）"
                )
        ab_set = set(ab)
        if aa_prev:
            after[i - 1] = [s for s in aa_prev if s not in ab_set]
        if ab:
            before[i] = ab
        used = set(after[i - 1] if i > 0 else []) | ab_set
        gap = list(range(lo, hi + 1)) if hi >= lo else []
        mid = [s for s in gap if s not in used]
        if mid:
            legs_before[i] = (mid[0], mid[-1])
        prev_end = e
    tail: Optional[Tuple[int, int]] = None
    lo = prev_end + 1
    hi = n - 1
    if hi >= lo:
        gap = list(range(lo, hi + 1))
        aa = sorted(int(x) for x in raw_a.get(p - 1, []) or [])
        if aa:
            if aa != list(range(lo, lo + len(aa))) or aa[-1] > hi:
                return [], (
                    f"中枢{_letter(p - 1)}吸收离开段{aa}不紧邻核心终点seg{prev_end}"
                    f"（离开段须为连续前缀，可用区间seg{lo}-seg{hi}）"
                )
            after[p - 1] = aa
        rem = [s for s in gap if s not in set(aa)]
        if rem:
            tail = (rem[0], rem[-1])
    units: List[Dict[str, Any]] = []
    pidx = 0
    for i, core in enumerate(cores):
        leg = legs_before[i]
        if leg is not None:
            role = "a" if i == 0 else "b"
            units.append(_make_leg_unit(len(units), segs, leg[0], leg[1], role))
        cb, ce = int(core["begin"]), int(core["end"])
        ub = before[i][0] if before[i] else cb
        ue = after[i][-1] if after[i] else ce
        units.append(
            _make_pivot_unit(
                len(units),
                pidx,
                segs,
                core,
                ub,
                ue,
                before[i],
                after[i],
            )
        )
        pidx += 1
    if tail is not None:
        units.append(_make_leg_unit(len(units), segs, tail[0], tail[1], "c"))
    return units, ""


def _validate_units(segs: Sequence[Any], units: Sequence[Dict[str, Any]]) -> List[str]:
    """V1–V6 合法性校验；返回错误列表（空=合法）。"""
    errs: List[str] = []
    n = len(segs)
    if not units:
        return ["无任何单元"]
    # V1 连续铺满
    expected = 0
    for u in units:
        if int(u["begin_seg"]) != expected:
            errs.append(
                f"单元#{u['idx']}未与前一单元连续覆盖（期望起点 seg{expected}，实际 seg{u['begin_seg']}）"
            )
        if int(u["end_seg"]) < int(u["begin_seg"]):
            errs.append(f"单元#{u['idx']}起止倒置")
        expected = max(expected, int(u["end_seg"]) + 1)
    if expected != n:
        errs.append(f"单元未覆盖到末段（期望覆盖到 seg{n - 1}，实际到 seg{expected - 1}）")
    # V2/V3/V4 中枢单元
    pivot_units = [u for u in units if u["kind"] == "pivot"]
    for u in pivot_units:
        role = u["role"]
        cb, ce = int(u["core_begin_seg"]), int(u["core_end_seg"])
        geo, reason = _core_geometry(segs, cb, ce)
        if geo is None:
            errs.append(f"中枢{role}：{reason}")
            continue
        for k in _TUNABLE:
            if abs(_num(u["pivot"].get(k)) - geo[k]) > 0.011:
                errs.append(
                    f"中枢{role}几何与线段重算不一致（{k}: 输出{_num(u['pivot'].get(k)):.2f} vs 重算{geo[k]:.2f}）"
                )
        ab = [int(x) for x in u.get("absorbed_before", [])]
        aa = [int(x) for x in u.get("absorbed_after", [])]
        if ab:
            if ab != list(range(cb - len(ab), cb)):
                errs.append(f"中枢{role}吸收进入段不紧邻核心（{ab} vs 核心起点 seg{cb}）")
            for k in ab:
                if not (0 <= k < n):
                    errs.append(f"中枢{role}吸收进入段 seg{k} 越界")
                elif not _within(segs[k], geo["dd"], geo["gg"]):
                    errs.append(
                        f"中枢{role}吸收进入段 seg{k}[{_seg_low(segs[k]):.2f},{_seg_high(segs[k]):.2f}]"
                        f"超出波动区间[DD {geo['dd']:.2f}, GG {geo['gg']:.2f}]（第33课仅吸收未离开[DD,GG]的a/c）"
                    )
        if aa:
            if aa != list(range(ce + 1, ce + 1 + len(aa))):
                errs.append(f"中枢{role}吸收离开段不紧邻核心（{aa} vs 核心终点 seg{ce}）")
            for k in aa:
                if not (0 <= k < n):
                    errs.append(f"中枢{role}吸收离开段 seg{k} 越界")
                elif not _within(segs[k], geo["dd"], geo["gg"]):
                    errs.append(
                        f"中枢{role}吸收离开段 seg{k}[{_seg_low(segs[k]):.2f},{_seg_high(segs[k]):.2f}]"
                        f"超出波动区间[DD {geo['dd']:.2f}, GG {geo['gg']:.2f}]（第33课仅吸收未离开[DD,GG]的a/c）"
                    )
        td = str(u.get("trend_dir", ""))
        if cb > 0 and _seg_dir(segs[cb - 1]) != td:
            errs.append(
                f"中枢{role}进入段方向与趋势不一致（进入段seg{cb - 1}为{_seg_dir(segs[cb - 1])}，趋势为{td}；核心首段反向）"
            )
        if ce + 1 < n and _seg_dir(segs[ce + 1]) != td:
            errs.append(
                f"中枢{role}离开段方向与趋势不一致（离开段seg{ce + 1}为{_seg_dir(segs[ce + 1])}，趋势为{td}）"
            )
    # V5/V6 相邻中枢
    for j in range(len(pivot_units) - 1):
        A = pivot_units[j]["pivot"]
        B = pivot_units[j + 1]["pivot"]
        la, lb = A["label"], B["label"]
        ta, tb = A["trend_dir"], B["trend_dir"]
        a_dd, a_gg = _num(A["dd"]), _num(A["gg"])
        b_dd, b_gg = _num(B["dd"]), _num(B["gg"])
        if ta == tb:
            clean = False
            if ta == "up":
                if b_gg < a_dd - _EPS:
                    errs.append(
                        f"V5同向延续非法：中枢{lb}（向上）整体低于中枢{la}（GG {b_gg:.2f} < DD {a_dd:.2f}），"
                        "后中枢完全越过前中枢反向侧，不构成同向延续"
                    )
                clean = b_dd > a_gg + _EPS
            else:
                if b_dd > a_gg + _EPS:
                    errs.append(
                        f"V5同向延续非法：中枢{lb}（向下）整体高于中枢{la}（DD {b_dd:.2f} > GG {a_gg:.2f}），"
                        "后中枢完全越过前中枢反向侧，不构成同向延续"
                    )
                clean = b_gg < a_dd - _EPS
            if clean:
                leg = None
                for u in units:
                    if u["kind"] == "leg" and int(u["idx"]) > int(pivot_units[j]["idx"]) and int(u["idx"]) < int(pivot_units[j + 1]["idx"]):
                        leg = u
                        break
                if leg is not None and str(leg.get("direction")) != ta:
                    errs.append(
                        f"V6同向趋势连接段净方向不一致：中枢{la}→{lb}同向干净延续（{ta}），"
                        f"但连接段b（seg{leg['begin_seg']}-{leg['end_seg']}）净方向为{leg.get('direction')}"
                    )
    return errs


def _effective_pivots(pivots: Sequence[Dict[str, Any]], higher: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """评分/趋势/方向关系使用的有效中枢序列：拆分候选把子中枢组折叠为更高级别中枢。"""
    if not higher:
        return [dict(p) for p in pivots]
    sub_idx = set(int(x) for x in higher.get("sub_pivot_indices", []))
    eff: List[Dict[str, Any]] = []
    added = False
    for i, p in enumerate(pivots):
        if i in sub_idx:
            if not added:
                eff.append(
                    {
                        "idx": p["idx"],
                        "label": "~".join(str(pivots[j]["label"]) for j in higher["sub_pivot_indices"]),
                        "trend_dir": higher["trend_dir"],
                        "trend_zh": higher["trend_zh"],
                        "zd": higher["zd"],
                        "zg": higher["zg"],
                        "dd": higher["dd"],
                        "gg": higher["gg"],
                        "is_higher_level": True,
                        "source": "split",
                    }
                )
                added = True
        else:
            eff.append(dict(p))
    return eff


def _pair_metrics(A: Dict[str, Any], B: Dict[str, Any]) -> Dict[str, Any]:
    """相邻有效中枢对的边界/方向评分与文字理由（归一化 0~1）。"""
    ta, tb = A.get("trend_dir"), B.get("trend_dir")
    a_dd, a_gg = _num(A.get("dd")), _num(A.get("gg"))
    b_dd, b_gg = _num(B.get("dd")), _num(B.get("gg"))
    la, lb = str(A.get("label", "A")), str(B.get("label", "B"))
    if ta == tb:
        if ta == "up":
            if b_dd > a_gg + _EPS:
                return {
                    "key": "same_clean",
                    "relation": "同向延续",
                    "gap": "完全分离",
                    "bval": 1.0,
                    "dval": 1.0,
                    "note": f"{la}→{lb}：同向延续且完全分离（{lb}.DD {b_dd:.2f} > {la}.GG {a_gg:.2f}）",
                }
            return {
                "key": "same_overlap",
                "relation": "同向重叠",
                "gap": "区间重叠",
                "bval": 0.5,
                "dval": 0.8,
                "note": f"{la}→{lb}：同向但区间重叠（{lb}.DD {b_dd:.2f} ≤ {la}.GG {a_gg:.2f}），按中枢扩张/盘整处理",
            }
        if b_gg < a_dd - _EPS:
            return {
                "key": "same_clean",
                "relation": "同向延续",
                "gap": "完全分离",
                "bval": 1.0,
                "dval": 1.0,
                "note": f"{la}→{lb}：同向延续且完全分离（{lb}.GG {b_gg:.2f} < {la}.DD {a_dd:.2f}）",
            }
        return {
            "key": "same_overlap",
            "relation": "同向重叠",
            "gap": "区间重叠",
            "bval": 0.5,
            "dval": 0.8,
            "note": f"{la}→{lb}：同向但区间重叠（{lb}.GG {b_gg:.2f} ≥ {la}.DD {a_dd:.2f}），按中枢扩张/盘整处理",
        }
    # 反向（转折）
    if ta == "down" and tb == "up":
        if b_gg < a_dd - _EPS:
            return {
                "key": "opposite_clean",
                "relation": "反向转折",
                "gap": "完全分离",
                "bval": 1.0,
                "dval": 0.6,
                "note": f"{la}→{lb}：底部反转且完全分离（{lb}.GG {b_gg:.2f} < {la}.DD {a_dd:.2f}）",
            }
        if b_dd <= a_gg + _EPS:
            return {
                "key": "opposite_overlap",
                "relation": "反向转折",
                "gap": "区间重叠",
                "bval": 0.6,
                "dval": 0.6,
                "note": f"{la}→{lb}：底部反转但区间重叠（{lb}.DD {b_dd:.2f} ≤ {la}.GG {a_gg:.2f}），反转力度待确认",
            }
        return {
            "key": "opposite_overshoot",
            "relation": "反向转折",
            "gap": "后中枢整体越过前中枢",
            "bval": 0.3,
            "dval": 0.6,
            "note": f"{la}→{lb}：反向转折但{lb}整体高于{la}（{lb}.DD {b_dd:.2f} > {la}.GG {a_gg:.2f}），已越过前中枢区间",
        }
    # up -> down
    if b_dd > a_gg + _EPS:
        return {
            "key": "opposite_clean",
            "relation": "反向转折",
            "gap": "完全分离",
            "bval": 1.0,
            "dval": 0.6,
            "note": f"{la}→{lb}：顶部反转且完全分离（{lb}.DD {b_dd:.2f} > {la}.GG {a_gg:.2f}）",
        }
    if b_gg >= a_dd - _EPS:
        return {
            "key": "opposite_overlap",
            "relation": "反向转折",
            "gap": "区间重叠",
            "bval": 0.6,
            "dval": 0.6,
            "note": f"{la}→{lb}：顶部反转但区间重叠（{lb}.GG {b_gg:.2f} ≥ {la}.DD {a_dd:.2f}），反转力度待确认",
        }
    return {
        "key": "opposite_overshoot",
        "relation": "反向转折",
        "gap": "后中枢整体越过前中枢",
        "bval": 0.3,
        "dval": 0.6,
        "note": f"{la}→{lb}：反向转折但{lb}整体低于{la}（{lb}.GG {b_gg:.2f} < {la}.DD {a_dd:.2f}），已跌破前中枢区间",
    }


def _classify_trend(eff: Sequence[Dict[str, Any]], has_higher: bool) -> Tuple[str, str]:
    """基于有效中枢序列判断走势类型。"""
    p = len(eff)
    if p == 0:
        return "no_pivot", _TREND_ZH["no_pivot"]
    if p == 1:
        if has_higher:
            return "consolidation", "盘整（更高级别中枢）"
        return "consolidation", _TREND_ZH["consolidation"]
    d0 = eff[0]["trend_dir"]
    same = all(x["trend_dir"] == d0 for x in eff)
    if same:
        clean = True
        for A, B in zip(eff, eff[1:]):
            if d0 == "up":
                clean = clean and (_num(B["dd"]) > _num(A["gg"]) + _EPS)
            else:
                clean = clean and (_num(B["gg"]) < _num(A["dd"]) - _EPS)
        if clean:
            key = "up_trend" if d0 == "up" else "down_trend"
            return key, _TREND_ZH[key]
        return "consolidation", _TREND_ZH["consolidation"]
    return "reversal", _TREND_ZH["reversal"]


def _effective_trend(eff: Sequence[Dict[str, Any]], has_higher: bool = False) -> str:
    key, _ = _classify_trend(eff, has_higher)
    return key


def _direction_of(eff: Sequence[Dict[str, Any]], has_higher: bool, net_dir: str) -> Tuple[str, str]:
    key, _ = _classify_trend(eff, has_higher)
    if key == "up_trend":
        return "up", "向上"
    if key == "down_trend":
        return "down", "向下"
    if key == "no_pivot":
        return net_dir, {"up": "向上", "down": "向下", "flat": "走平"}.get(net_dir, "走平")
    return "range", "震荡"


def _classify_gaps(
    segs: Sequence[Any],
    gaps: Sequence[Any],
    units: Sequence[Dict[str, Any]],
    bar_to_seg: Dict[int, int],
) -> Dict[str, Any]:
    """分类所有未回补跳空：暴露在 leg/边界 vs 落入中枢单元。"""
    seg_to_unit: Dict[int, int] = {}
    unit_by_idx: Dict[int, Dict[str, Any]] = {int(u["idx"]): u for u in units}
    for u in units:
        for si in range(int(u["begin_seg"]), int(u["end_seg"]) + 1):
            seg_to_unit[si] = int(u["idx"])
    first_bar = int(segs[0].begin_raw.idx) if segs else 0
    last_bar = int(segs[-1].end_raw.idx) if segs else 0
    items: List[Dict[str, Any]] = []
    exposed = 0
    absorbed = 0
    total = 0
    covered = 0
    for g in gaps or []:
        total += 1
        try:
            is_covered = bool(getattr(g, "is_covered", False))
        except Exception:
            is_covered = False
        if is_covered:
            covered += 1
            continue
        bi = int(getattr(g, "bar_idx", 0) or 0)
        s_before = bar_to_seg.get(bi - 1)
        s_after = bar_to_seg.get(bi)
        unit_idx: Optional[int] = None
        seg_idx: Optional[int] = None
        is_abs = False
        if s_after is None and s_before is None:
            pos = "before_first" if bi <= first_bar else "after_last"
        elif s_after is None:
            pos = "after_last"
            seg_idx = s_before
            unit_idx = seg_to_unit.get(s_before)
        elif s_before is None:
            pos = "before_first"
            seg_idx = s_after
            unit_idx = seg_to_unit.get(s_after)
        elif s_before == s_after:
            seg_idx = s_after
            unit_idx = seg_to_unit.get(s_after)
            u = unit_by_idx.get(unit_idx) if unit_idx is not None else None
            if u is not None and u["kind"] == "pivot":
                pos, is_abs = "inside_pivot", True
            else:
                pos = "inside_segment"
        else:
            u1 = seg_to_unit.get(s_before)
            u2 = seg_to_unit.get(s_after)
            seg_idx = s_after
            if u1 is not None and u1 == u2 and unit_by_idx.get(u1, {}).get("kind") == "pivot":
                pos, is_abs, unit_idx = "pivot_boundary", True, u1
            else:
                pos = "between_units"
                if u1 is None:
                    unit_idx = u2
                elif u2 is None:
                    unit_idx = u1
                else:
                    unit_idx = u2 if unit_by_idx.get(u2, {}).get("kind") == "pivot" else u1
        if is_abs:
            absorbed += 1
        else:
            exposed += 1
        items.append(
            {
                "kind": str(getattr(g, "kind", "")),
                "bar_idx": bi,
                "low": _price(getattr(g, "low", 0.0)),
                "high": _price(getattr(g, "high", 0.0)),
                "delta_pct": _r(getattr(g, "delta_pct", 0.0), 4),
                "position": pos,
                "unit_idx": unit_idx,
                "seg_idx": seg_idx,
                "absorbed": bool(is_abs),
            }
        )
    return {
        "total": total,
        "covered": covered,
        "uncovered": len(items),
        "exposed": exposed,
        "absorbed": absorbed,
        "items": items,
    }


# ---------------------------------------------------------------------------
# 单个候选的组装
# ---------------------------------------------------------------------------


def _build_candidate(
    segs: Sequence[Any],
    gaps: Sequence[Any],
    bar_to_seg: Dict[int, int],
    cores: Sequence[Dict[str, Any]],
    *,
    cid: str,
    label: str,
    family: str,
    is_default: bool = False,
    base_source: str = "engine_segzs",
    absorb_before: Optional[Dict[int, Sequence[int]]] = None,
    absorb_after: Optional[Dict[int, Sequence[int]]] = None,
    higher_spec: Optional[Dict[str, Any]] = None,
    shift_meta: Optional[Dict[str, Any]] = None,
    split_meta: Optional[Dict[str, Any]] = None,
    requested_absorb: Optional[Dict[str, Any]] = None,
    order: int = 0,
) -> Tuple[Optional[Dict[str, Any]], List[str]]:
    """构造、校验并评分一个候选；失败返回 (None, reasons)。"""
    n = len(segs)
    errs: List[str] = []
    # 核心基础校验（排序/不重叠/几何一致）
    try:
        sorted_cores = sorted([dict(c) for c in cores], key=lambda c: int(c["begin"]))
    except Exception as exc:
        return None, [f"核心数据结构异常：{type(exc).__name__}: {exc}"]
    for idx, c in enumerate(sorted_cores):
        try:
            b, e = int(c["begin"]), int(c["end"])
        except Exception:
            return None, [f"第{idx}个核心缺少有效起止"]
        geo, reason = _core_geometry(segs, b, e)
        if geo is None:
            return None, [f"核心#{idx}（seg{b}-{e}）无效：{reason}"]
        for k in _TUNABLE:
            if k in c and abs(_num(c[k]) - geo[k]) > 1e-6:
                return None, [f"核心#{idx}几何与重算不一致（{k}: {_num(c[k]):.2f} vs {geo[k]:.2f}）"]
        if idx > 0 and b <= int(sorted_cores[idx - 1]["end"]):
            return None, [f"核心#{idx}（seg{b}-{e}）与前一核心重叠"]
    norm = _norm_cores(segs, sorted_cores)
    units, err = _build_units(segs, norm, absorb_before, absorb_after)
    if err:
        return None, [err]
    errs.extend(_validate_units(segs, units))
    pivots = [u["pivot"] for u in units if u["kind"] == "pivot"]
    # 更高级别中枢（9 段拆分）
    higher: Optional[Dict[str, Any]] = None
    if higher_spec is not None:
        try:
            pidx_parent = int(higher_spec["parent_core_index"])
            sub_units = [
                u
                for u in units
                if u["kind"] == "pivot"
                and u["pivot"].get("in_higher_level_pivot")
                and int(u["pivot"].get("parent_pivot", -1)) == pidx_parent
            ]
            if len(sub_units) != 3:
                errs.append(f"V7拆分非法：更高级别中枢应由3个子中枢构成，实际{len(sub_units)}个")
            else:
                hg_zd = max(_num(u["pivot"]["zd"]) for u in sub_units)
                hg_zg = min(_num(u["pivot"]["zg"]) for u in sub_units)
                hg_dd = min(_num(u["pivot"]["dd"]) for u in sub_units)
                hg_gg = max(_num(u["pivot"]["gg"]) for u in sub_units)
                if not (hg_zg > hg_zd + 1e-12):
                    errs.append(
                        f"V7拆分非法：三子中枢核心无公共重叠（max ZD {hg_zd:.2f} ≥ min ZG {hg_zg:.2f}），不构成更高级别中枢"
                    )
                else:
                    for k, v in (("zd", hg_zd), ("zg", hg_zg), ("dd", hg_dd), ("gg", hg_gg)):
                        if k in higher_spec and abs(_num(higher_spec[k]) - v) > 1e-6:
                            errs.append(f"V7拆分非法：更高级别中枢{k}与子中枢重算不一致")
                    td = str(higher_spec.get("trend_dir") or sub_units[0]["trend_dir"])
                    b = int(higher_spec["begin_seg"])
                    e = int(higher_spec["end_seg"])
                    higher = {
                        "zg": _price(hg_zg),
                        "zd": _price(hg_zd),
                        "zz": _price((hg_zd + hg_zg) * 0.5),
                        "gg": _price(hg_gg),
                        "dd": _price(hg_dd),
                        "trend_dir": td,
                        "trend_zh": _dir_zh(td),
                        "begin_seg": b,
                        "end_seg": e,
                        "core_begin_seg": b,
                        "core_end_seg": e,
                        "begin_bar": int(segs[b].begin_raw.idx),
                        "end_bar": int(segs[e].end_raw.idx),
                        "line_count": e - b + 1,
                        "sub_pivot_count": 3,
                        "sub_pivot_indices": [int(u["pivot"]["idx"]) for u in sub_units],
                        "sub_pivot_labels": [str(u["pivot"]["label"]) for u in sub_units],
                        "sub_pivot_unit_indices": [int(u["idx"]) for u in sub_units],
                        "is_level_upgraded": True,
                        "source": "split",
                        "parent_core_index": pidx_parent,
                        "note": str(higher_spec.get("note", "")),
                    }
        except Exception as exc:
            errs.append(f"V7拆分校验异常：{type(exc).__name__}: {exc}")
    if errs:
        return None, errs
    # 有效中枢序列与评分
    eff = _effective_pivots(pivots, higher)
    pairs: List[Dict[str, Any]] = []
    for A, B in zip(eff, eff[1:]):
        m = _pair_metrics(A, B)
        pairs.append(
            {
                "from": A["label"],
                "to": B["label"],
                "from_trend": A["trend_dir"],
                "to_trend": B["trend_dir"],
                "relation": m["relation"],
                "relation_key": m["key"],
                "gap": m["gap"],
                "boundary_score": _r(m["bval"], 2),
                "direction_score": _r(m["dval"], 2),
                "note": m["note"],
            }
        )
    p_eff = len(eff)
    if pairs:
        boundary_raw = sum(_pair_metrics(A, B)["bval"] for A, B in zip(eff, eff[1:])) / len(pairs) * WEIGHTS["boundary_extremes"]
        direction_raw = sum(_pair_metrics(A, B)["dval"] for A, B in zip(eff, eff[1:])) / len(pairs) * WEIGHTS["direction_consistency"]
    else:
        boundary_raw = 0.5 * WEIGHTS["boundary_extremes"]
        direction_raw = 0.7 * WEIGHTS["direction_consistency"]
    # 单元/标准/延伸
    unit_count = len(units)
    standard_count = sum(
        1
        for u in units
        if (u["kind"] == "leg" and int(u["seg_count"]) == 1)
        or (u["kind"] == "pivot" and int(u["core_seg_count"]) == 3)
    )
    standard_raw = WEIGHTS["standard_units"] * standard_count / max(1, unit_count)
    if pivots:
        total_core = sum(int(p["line_count"]) for p in pivots)
        total_ext = sum(max(0, int(p["line_count"]) - 3) for p in pivots)
        ext_ratio = total_ext / max(1, total_core)
        extension_raw = WEIGHTS["extension"] * (1.0 - ext_ratio)
    else:
        total_core = 0
        total_ext = 0
        extension_raw = 0.0
    coverage_raw = WEIGHTS["coverage"]  # V1 已保证完整铺满
    # 跳空
    gaps_info = _classify_gaps(segs, gaps, units, bar_to_seg)
    exposed = int(gaps_info["exposed"])
    absorbed = int(gaps_info["absorbed"])
    gap_penalty = exposed + 0.25 * absorbed
    gaps_raw = WEIGHTS["gaps"] * max(0.0, 1.0 - min(1.0, gap_penalty / max(1, unit_count)))
    detail = {
        "standard_units": _r(standard_raw, 2),
        "boundary_extremes": _r(boundary_raw, 2),
        "direction_consistency": _r(direction_raw, 2),
        "extension": _r(extension_raw, 2),
        "coverage": _r(coverage_raw, 2),
        "gaps": _r(gaps_raw, 2),
    }
    score = _r(sum(detail.values()), 2)
    # 趋势 / 方向 / 净方向
    trend, trend_zh = _classify_trend(eff, higher is not None)
    bv = _num(segs[0].begin_val)
    ev = _num(segs[-1].end_val)
    abs_b = abs(bv)
    eps = max(1e-9, abs_b * 1e-9)
    if ev > bv + eps:
        net_dir = "up"
    elif ev < bv - eps:
        net_dir = "down"
    else:
        net_dir = "flat"
    net_pct = ((ev - bv) / abs_b * 100.0) if abs_b > 0 else 0.0
    direction, direction_zh = _direction_of(eff, higher is not None, net_dir)
    # 覆盖
    coverage = {
        "begin_seg": 0,
        "end_seg": n - 1,
        "seg_count": n,
        "covered_seg_count": n,
        "begin_bar": int(segs[0].begin_raw.idx),
        "end_bar": int(segs[-1].end_raw.idx),
        "begin_val": _price(bv),
        "end_val": _price(ev),
        "net_change_pct": _r(net_pct, 2),
        "complete": True,
    }
    # change 描述
    change: Dict[str, Any]
    if family == "absorb":
        absorbed_list = [
            {
                "pivot_index": int(p["idx"]),
                "pivot_label": p["label"],
                "before": list(p["absorbed_before"]),
                "after": list(p["absorbed_after"]),
            }
            for p in pivots
            if p["absorbed_before"] or p["absorbed_after"]
        ]
        change = {
            "type": "absorb",
            "absorbed": absorbed_list,
            "absorbed_seg_count": sum(len(x["before"]) + len(x["after"]) for x in absorbed_list),
            "rule": "第33/36课：a/c 未离开中枢波动区间[DD,GG]时并入相邻中枢，走势简化为中枢+连接段",
        }
        if requested_absorb:
            req_b = requested_absorb.get("before", {}) or {}
            req_a = requested_absorb.get("after", {}) or {}
            dropped_b: List[int] = []
            dropped_a: List[int] = []
            for pi, lst in req_b.items():
                actual = next((list(p["absorbed_before"]) for p in pivots if int(p["idx"]) == int(pi)), [])
                for s in lst:
                    if int(s) not in actual:
                        dropped_b.append(int(s))
            for pi, lst in req_a.items():
                actual = next((list(p["absorbed_after"]) for p in pivots if int(p["idx"]) == int(pi)), [])
                for s in lst:
                    if int(s) not in actual:
                        dropped_a.append(int(s))
            if dropped_b or dropped_a:
                change["conflict"] = {
                    "dropped_before": dropped_b,
                    "dropped_after": dropped_a,
                    "rule": "相邻中枢间同一缺口段：后中枢的进入段a吸收优先，已并入前中枢的离开段c不再重复吸收",
                }
    elif family == "split" and higher is not None:
        subs = [p for p in pivots if p.get("in_higher_level_pivot")]
        change = {
            "type": "split",
            "pivot_index": int(higher["parent_core_index"]),
            "pivot_label": _letter(int(higher["parent_core_index"])),
            "original_line_count": int(higher["line_count"]),
            "original_bounds": dict((split_meta or {}).get("original_bounds", {})),
            "sub_pivot_count": 3,
            "sub_pivot_indices": [int(p["idx"]) for p in subs],
            "sub_pivot_labels": [p["label"] for p in subs],
            "higher_level_bounds": [higher["zd"], higher["zg"]],
            "rule": "第33课：中枢延伸超过5段（共9段）构成更高级别中枢；拆为3个子中枢并取公共重叠",
        }
    elif family == "scan":
        change = {
            "type": "scan",
            "engine_segzs": 0,
            "pivot_count": len(pivots),
            "rule": "引擎本级别中枢 segzs_list 为空：按连续3段重叠、延伸线须与核心区间重叠自左向右重扫",
        }
    elif family == "legacy":
        change = {"type": "none", "note": "无本级别中枢（整段走势作为单一单元）"}
    elif family == "default":
        change = {"type": "none", "note": "引擎 segzs_list 默认分解"}
    elif family == "shift_start" and shift_meta:
        pi = int(shift_meta.get("pivot_index", 0))
        p = pivots[pi] if 0 <= pi < len(pivots) else {}
        change = {
            "type": "shift_start",
            "pivot_index": pi,
            "pivot_label": _letter(pi),
            "delta": int(shift_meta.get("delta", 0)),
            "from_core_begin": int(shift_meta.get("old_begin", 0)),
            "to_core_begin": int(p.get("core_begin_seg", 0)),
            "from_core_end": int(shift_meta.get("old_end", 0)),
            "to_core_end": int(p.get("core_end_seg", 0)),
            "rule": "第36课：把进入后的回抽并入前一段走势，新中枢起点后移，边界随结合律移动",
        }
    elif family == "shift_end" and shift_meta:
        pi = int(shift_meta.get("pivot_index", 0))
        p = pivots[pi] if 0 <= pi < len(pivots) else {}
        change = {
            "type": "shift_end",
            "pivot_index": pi,
            "pivot_label": _letter(pi),
            "delta": int(shift_meta.get("delta", 2)),
            "from_core_begin": int(shift_meta.get("old_begin", 0)),
            "to_core_begin": int(p.get("core_begin_seg", 0)),
            "from_core_end": int(shift_meta.get("old_end", 0)),
            "to_core_end": int(p.get("core_end_seg", 0)),
            "rule": "第36课：把离开后的回抽并入后续走势，中枢终点前移（保留前3段核心及其余延伸）",
        }
    else:
        change = {"type": "none"}
    # 理由（中文、可解释）
    reasons: List[str] = []
    if family == "default" and base_source == "engine_segzs":
        reasons.append(
            "默认分解：采用引擎本级别线段中枢 segzs_list（第33课：由3段次级别走势重叠构成，延伸段按原引擎语义），"
            "核心之外的前后/相邻线段分别作为进入段a、连接段b、离开段c。"
        )
    elif family == "legacy":
        reasons.append(
            "默认分解：引擎 segzs_list 为空（未形成本级别中枢或可用线段不足），按无中枢展示——整段走势作为一个单元（第33课：无中枢时不存在 a+A+b+B+c 的分解）。"
        )
    elif family == "scan":
        reasons.append(
            "全序列重扫：引擎 segzs_list 为空，按第33课线段重叠定义（连续3段重叠、延伸线须与核心区间重叠）自左向右重构本级别中枢；"
            "允许首段起算与相邻中枢共用边界段作为进入段。"
        )
    elif family == "absorb":
        reasons.append(
            "a/c吸收（第33/36课结合律）：a段或c段若未离开相邻中枢波动区间[DD,GG]，可并入该中枢，走势简化为“中枢+连接段”（避繁就简）。"
        )
        for x in [p for p in pivots if p["absorbed_before"] or p["absorbed_after"]]:
            bits = []
            if x["absorbed_before"]:
                bits.append(f"进入段a seg{x['absorbed_before']} 并入中枢{x['label']}")
            if x["absorbed_after"]:
                bits.append(f"离开段c seg{x['absorbed_after']} 并入中枢{x['label']}")
            reasons.append(
                f"中枢{x['label']}（{x['trend_zh']}，波动[DD {x['dd']:.2f}, GG {x['gg']:.2f}]）：" + "；".join(bits)
            )
        if "conflict" in change:
            cfl = change["conflict"]
            reasons.append(
                "吸收冲突消解：同一缺口段被前后两中枢争用时，后中枢的进入段a优先；本次放弃的进入段="
                f"{cfl['dropped_before']}、离开段={cfl['dropped_after']}。"
            )
    elif family == "shift_start":
        reasons.append(
            "边界平移（第36课）：把进入后的回抽并入前一段走势，本中枢起点后移，边界随结合律移动；"
            "新起点后按全序列最大延伸重算核心（受下一基础中枢边界约束）。"
        )
        if shift_meta:
            pi = int(shift_meta.get("pivot_index", 0))
            reasons.append(
                f"中枢{_letter(pi)}：起点由 seg{shift_meta.get('old_begin')} 后移至 seg{shift_meta.get('new_begin')}"
                f"（+{shift_meta.get('delta')}段），核心变为 seg{shift_meta.get('new_begin')}-{shift_meta.get('new_end')}。"
            )
    elif family == "shift_end":
        reasons.append(
            "边界平移（第36课）：把离开后的回抽并入后续走势，本中枢终点前移2段；保留前3段核心及其余延伸线，"
            "前移出的2段并入后续连接/离开段。"
        )
        if shift_meta:
            pi = int(shift_meta.get("pivot_index", 0))
            reasons.append(
                f"中枢{_letter(pi)}：终点由 seg{shift_meta.get('old_end')} 前移至 seg{shift_meta.get('new_end')}"
                f"（-2段），核心变为 seg{shift_meta.get('old_begin')}-{shift_meta.get('new_end')}。"
            )
    elif family == "split" and higher is not None:
        reasons.append(
            "9段延伸拆分（第33课）：中枢延伸超过5段（3+6，共9段）构成更高级别中枢；"
            "拆为3个子中枢（前3段/次3段/剩余段），取三子中枢核心区间的公共重叠作为更高级别中枢区间。"
        )
        reasons.append(
            f"更高级别中枢区间[ZD {higher['zd']:.2f}, ZG {higher['zg']:.2f}]（子中枢{higher['sub_pivot_labels']}升级，"
            f"原中枢{_letter(int(higher['parent_core_index']))}为{higher['line_count']}段）；相邻比较按有效中枢序列"
            f"（子中枢组合并为{higher['sub_pivot_labels'][0]}~{higher['sub_pivot_labels'][-1]}），合法性仍逐个校验子中枢。"
        )
    # 结构
    piv_desc = "、".join(f"{p['label']}{p['trend_zh']}中枢[{p['zd']:.2f},{p['zg']:.2f}]" for p in pivots)
    if not pivots:
        struct = f"结构：无本级别中枢；{unit_count}个单元（整段走势），标准单元{standard_count}/{unit_count}，覆盖{n}段"
    elif higher is not None:
        others = [p for p in pivots if not p.get("in_higher_level_pivot")]
        oth_desc = ("、" + "、".join(f"{p['label']}{p['trend_zh']}中枢[{p['zd']:.2f},{p['zg']:.2f}]" for p in others)) if others else ""
        struct = (
            f"结构：子中枢{piv_desc}；更高级别中枢[{higher['zd']:.2f},{higher['zg']:.2f}]"
            f"（由{higher['sub_pivot_labels']}升级）{oth_desc}；走势={trend_zh}；"
            f"{unit_count}个单元，标准单元{standard_count}/{unit_count}，覆盖{n}段"
        )
    else:
        struct = (
            f"结构：{len(pivots)}个本级别中枢（{piv_desc}）；走势={trend_zh}；"
            f"{unit_count}个单元，标准单元{standard_count}/{unit_count}，覆盖{n}段"
        )
    reasons.append(struct)
    # 边界
    if pairs:
        b_txt = "；".join(p["note"] + f"（边界{_r(p['boundary_score'] * WEIGHTS['boundary_extremes'], 2):.2f}分）" for p in pairs)
        eff_desc = (
            f"有效中枢{len(eff)}个（拆分候选已把子中枢组折叠为更高级别中枢参与比较）"
            if higher is not None
            else f"相邻中枢{len(pairs)}对"
        )
        reasons.append(
            f"边界高低点（20分制，均分{_r(boundary_raw, 2):.2f}）：{eff_desc}；{b_txt}"
        )
    else:
        reasons.append(
            f"边界高低点（20分制，均分{_r(boundary_raw, 2):.2f}）：有效中枢不足2个（当前{len(eff)}个），无相邻中枢对可比，按中性0.5计。"
        )
    # 方向
    if pairs:
        d_txt = "；".join(
            f"{p['from']}→{p['to']}：{p['relation']}（方向{_r(p['direction_score'] * WEIGHTS['direction_consistency'], 2):.2f}分）"
            for p in pairs
        )
        reasons.append(f"方向一致（20分制，均分{_r(direction_raw, 2):.2f}）：{d_txt}")
    else:
        reasons.append(
            f"方向一致（20分制，均分{_r(direction_raw, 2):.2f}）：有效中枢不足2个，无相邻方向可比，按中性0.7计。"
        )
    # 延伸
    if pivots:
        ext_parts = "、".join(
            f"{p['label']} {p['line_count']}段(延伸{p['extension_count']}段)" for p in pivots
        )
        reasons.append(
            f"延伸（15分制，得分{_r(extension_raw, 2):.2f}）：核心共{total_core}段，延伸{total_ext}段，"
            f"延伸占比{total_ext / max(1, total_core) * 100:.1f}%；{ext_parts}"
        )
    else:
        reasons.append("延伸（15分制，得分0.00）：无本级别中枢，不给延伸分。")
    # 标准
    leg_std = sum(1 for u in units if u["kind"] == "leg" and int(u["seg_count"]) == 1)
    piv_std = sum(1 for u in units if u["kind"] == "pivot" and int(u["core_seg_count"]) == 3)
    reasons.append(
        f"标准单元（25分制，得分{_r(standard_raw, 2):.2f}）：{standard_count}/{unit_count}（三核中枢{piv_std}个、"
        f"单段连接段{leg_std}个）；中枢标准按核心恰好3段计（a/c吸收不改变核心段数），连接段标准按恰好1段计。"
    )
    # 覆盖
    reasons.append(
        f"覆盖（10分制，得分{_r(coverage_raw, 2):.2f}）：{n}/{n}段连续铺满（seg0-seg{n - 1}，"
        f"bar {int(segs[0].begin_raw.idx)}-{int(segs[-1].end_raw.idx)}），无遗漏/重叠。"
    )
    # 跳空
    exp_items = [it for it in gaps_info["items"] if not it["absorbed"]]
    abs_items = [it for it in gaps_info["items"] if it["absorbed"]]
    gap_txt = (
        f"未回补跳空{gaps_info['uncovered']}个（已回补{gaps_info['covered']}个/共{gaps_info['total']}个）："
        f"暴露{exposed}个、落入中枢单元{absorbed}个（权重0.25）；暴露权重{exposed:.2f}+中枢内权重{absorbed * 0.25:.2f}"
        f"={gap_penalty:.2f}，/单元数{unit_count}；"
    )
    if exp_items:
        gap_txt += "暴露明细=" + "、".join(
            f"{it['kind']}缺口@{it['bar_idx']}（{it['position']}）" for it in exp_items
        ) + "；"
    if abs_items:
        gap_txt += "中枢内明细=" + "、".join(
            f"{it['kind']}缺口@{it['bar_idx']}（{it['position']}，中枢单元#{it['unit_idx']}）" for it in abs_items
        ) + "；"
    reasons.append(f"跳空（10分制，得分{_r(gaps_raw, 2):.2f}）：{gap_txt.rstrip('；')}。")
    reasons.append(
        f"综合得分：{score:.2f}/100 = 标准{detail['standard_units']:.2f} + 边界{detail['boundary_extremes']:.2f} + "
        f"方向{detail['direction_consistency']:.2f} + 延伸{detail['extension']:.2f} + 覆盖{detail['coverage']:.2f} + "
        f"跳空{detail['gaps']:.2f}。"
    )
    direction_relation = {
        "same_pairs": sum(1 for p in pairs if p["relation_key"] in ("same_clean", "same_overlap")),
        "opposite_pairs": sum(1 for p in pairs if p["relation_key"].startswith("opposite")),
        "clean_pairs": sum(1 for p in pairs if p["relation_key"] in ("same_clean", "opposite_clean")),
        "pairs": pairs,
        "detail": (
            "；".join(p["note"] for p in pairs)
            if pairs
            else "有效中枢不足2个，无相邻中枢对"
        ),
    }
    cand: Dict[str, Any] = {
        "id": cid,
        "label": label,
        "family": family,
        "is_default": bool(is_default),
        "selected": False,
        "valid": True,
        "base_source": base_source,
        "order": order,
        "score": score,
        "score_detail": detail,
        "standard": bool(standard_count == unit_count),
        "standard_count": standard_count,
        "unit_count": unit_count,
        "seg_count": n,
        "trend": trend,
        "trend_zh": trend_zh,
        "direction": direction,
        "direction_zh": direction_zh,
        "net_direction": net_dir,
        "net_change_pct": _r(net_pct, 2),
        "change": change,
        "coverage": coverage,
        "units": units,
        "pivots": pivots,
        "pivot_count": len(pivots),
        "higher_level_pivot": higher,
        "direction_relation": direction_relation,
        "gaps": gaps_info,
        "reasons": reasons,
    }
    return cand, []


def _signature(cand: Dict[str, Any]) -> Tuple[Any, ...]:
    parts: List[Tuple[Any, ...]] = []
    for u in cand.get("units", []):
        if u.get("kind") == "pivot":
            p = u["pivot"]
            parts.append(
                (
                    "P",
                    int(p["core_begin_seg"]),
                    int(p["core_end_seg"]),
                    tuple(int(x) for x in p["absorbed_before"]),
                    tuple(int(x) for x in p["absorbed_after"]),
                    str(p.get("source", "")),
                )
            )
        else:
            parts.append(("L", int(u["begin_seg"]), int(u["end_seg"])))
    hl = cand.get("higher_level_pivot")
    hsig = None
    if hl:
        hsig = (
            int(hl["begin_seg"]),
            int(hl["end_seg"]),
            _r(hl["zd"], 2),
            _r(hl["zg"], 2),
        )
    return (tuple(parts), hsig, cand.get("base_source"))


# ---------------------------------------------------------------------------
# 候选生成辅助
# ---------------------------------------------------------------------------


def _greedy_absorb(
    segs: Sequence[Any], cores: Sequence[Dict[str, Any]]
) -> Tuple[Dict[int, List[int]], Dict[int, List[int]]]:
    """对每个核心，求紧邻且整段落在 [DD,GG] 内的连续进入段/离开段（贪心）。"""
    n = len(segs)
    p = len(cores)
    before: Dict[int, List[int]] = {}
    after: Dict[int, List[int]] = {}
    for i, c in enumerate(cores):
        b, e = int(c["begin"]), int(c["end"])
        dd, gg = _num(c["dd"]), _num(c["gg"])
        lo = int(cores[i - 1]["end"]) + 1 if i > 0 else 0
        hi = b - 1
        k = hi
        lst: List[int] = []
        while k >= lo and _within(segs[k], dd, gg):
            lst.append(k)
            k -= 1
        if lst:
            lst.reverse()
            before[i] = lst
        lo2 = e + 1
        hi2 = int(cores[i + 1]["begin"]) - 1 if i + 1 < p else n - 1
        k = lo2
        lst2: List[int] = []
        while k <= hi2 and _within(segs[k], dd, gg):
            lst2.append(k)
            k += 1
        if lst2:
            after[i] = lst2
    return before, after


def _build_higher_spec(segs: Sequence[Any], c: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], str]:
    """为长度 >= 9 的核心构造拆分参数；返回 (higher_spec, error)。"""
    b, e = int(c["begin"]), int(c["end"])
    length = e - b + 1
    if length < 9:
        return None, "核心不足9段，不触发第33课更高级别中枢拆分"
    groups = [(b, b + 2), (b + 3, b + 5), (b + 6, e)]
    geos: List[Dict[str, Any]] = []
    for k, (gb, ge) in enumerate(groups):
        g, reason = _core_geometry(segs, gb, ge)
        if g is None:
            return None, f"拆分子中枢#{k + 1}（seg{gb}-{ge}）非法：{reason}"
        geos.append(g)
    hg_zd = max(_num(g["zd"]) for g in geos)
    hg_zg = min(_num(g["zg"]) for g in geos)
    if not (hg_zg > hg_zd + 1e-12):
        return None, (
            f"三子中枢无公共重叠（子区间"
            + "、".join(f"[{g['zd']:.2f},{g['zg']:.2f}]" for g in geos)
            + f"；max ZD {hg_zd:.2f} ≥ min ZG {hg_zg:.2f}），不构成更高级别中枢（第33课）"
        )
    hg_dd = min(_num(g["dd"]) for g in geos)
    hg_gg = max(_num(g["gg"]) for g in geos)
    td = _opposite(_seg_dir(segs[b]))
    return (
        {
            "parent_core_index": -1,  # 由调用方填入
            "zd": hg_zd,
            "zg": hg_zg,
            "dd": hg_dd,
            "gg": hg_gg,
            "begin_seg": b,
            "end_seg": e,
            "line_count": length,
            "trend_dir": td,
            "note": (
                f"第33课：{length}段延伸（3+{length - 3}）构成更大级别中枢；"
                f"三子中枢公共重叠[ZD {hg_zd:.2f}, ZG {hg_zg:.2f}]，子中枢"
                + "、".join(f"[{g['zd']:.2f},{g['zg']:.2f}]" for g in geos)
            ),
        },
        "",
    )


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------


def _unavailable(
    note: str,
    *,
    seg_count: int = 0,
    segseg_count: int = 0,
    gap_count: int = 0,
    engine_segzs: int = 0,
    base_source: str = "none",
) -> Dict[str, Any]:
    return {
        "available": False,
        "old": None,
        "new": None,
        "changed": False,
        "candidates": [],
        "summary": note,
        "note": note,
        "selected_id": None,
        "old_score": None,
        "new_score": None,
        "delta_score": 0.0,
        "candidates_total": 0,
        "weights": dict(WEIGHTS),
        "basis": {
            "seg_count": seg_count,
            "segseg_count": segseg_count,
            "engine_segzs": engine_segzs,
            "scan_pivots": 0,
            "gap_count": gap_count,
            "uncovered_gap_count": 0,
            "base_source": base_source,
        },
    }


def _brief(c: Dict[str, Any]) -> str:
    piv = c.get("pivots", [])
    higher = c.get("higher_level_pivot")
    if not piv:
        st = "无本级别中枢"
    elif higher is not None:
        subs = [p for p in piv if p.get("in_higher_level_pivot")]
        others = [p for p in piv if not p.get("in_higher_level_pivot")]
        sub_labels = "/".join(str(p["label"]) for p in subs)
        parts = [f"更高级别中枢[ZD {higher['zd']:.2f}, ZG {higher['zg']:.2f}]（由子中枢{sub_labels}升级）"]
        for p in others:
            parts.append(f"中枢{p['label']}{p['trend_zh']}")
        st = "、".join(parts) + f"·{c['trend_zh']}"
    else:
        dirs = "、".join(f"{p['label']}{p['trend_zh']}" for p in piv)
        st = f"{len(piv)}个本级别中枢（{dirs}）·{c['trend_zh']}"
    return f"{st}，标准单元{c['standard_count']}/{c['unit_count']}，得分{c['score']:.2f}"


def _effect_text(c: Dict[str, Any]) -> str:
    fam = c.get("family", "")
    parts: List[str] = []
    if c.get("base_source") == "scan":
        parts.append("引擎本级别中枢 segzs_list 为空，按线段重叠自左向右重构本级别中枢")
    if fam == "split" and c.get("higher_level_pivot"):
        h = c["higher_level_pivot"]
        parts.append(
            f"9段延伸拆为3子中枢（{h['sub_pivot_labels']}），公共重叠[{h['zd']:.2f},{h['zg']:.2f}]升级为更高级别中枢（第33课）"
        )
    elif fam == "absorb":
        ch = c.get("change", {})
        nseg = int(ch.get("absorbed_seg_count", 0))
        parts.append(f"a/c吸收并入相邻中枢（共{nseg}段，第33/36课结合律）：走势简化、减少暴露缺口")
        if "conflict" in ch:
            parts.append("同缺口段冲突按后中枢进入段优先消解")
    elif fam in ("shift_start", "shift_end"):
        ch = c.get("change", {})
        if fam == "shift_start":
            parts.append(
                f"中枢{ch.get('pivot_label', '')}起点后移{ch.get('delta', 0)}段（seg{ch.get('from_core_begin')}→seg{ch.get('to_core_begin')}，第36课分解边界移动）"
            )
        else:
            parts.append(
                f"中枢{ch.get('pivot_label', '')}终点前移{ch.get('delta', 2)}段（seg{ch.get('from_core_end')}→seg{ch.get('to_core_end')}，第36课分解边界移动）"
            )
    if not parts:
        parts.append("结合律重排")
    return "；".join(parts)


def _reorganize(
    ctx: Any,
    max_candidates: int = DEFAULT_MAX_CANDIDATES,
    include_rejected: bool = False,
) -> Dict[str, Any]:
    segs = _segs_of(ctx)
    n = len(segs)
    gaps = _gaps_of(ctx)
    segseg_count = _segsegs_count(ctx)
    basis: Dict[str, Any] = {
        "seg_count": n,
        "segseg_count": segseg_count,
        "engine_segzs": 0,
        "scan_pivots": 0,
        "gap_count": len(gaps),
        "uncovered_gap_count": 0,
        "base_source": "none",
    }
    if n < 3:
        return _unavailable(
            f"结合律重组不可用：本级别线段不足3段（当前{n}段），无法构造本级别中枢。",
            seg_count=n,
            segseg_count=segseg_count,
            gap_count=len(gaps),
        )
    try:
        cap = int(max_candidates)
    except Exception:
        cap = DEFAULT_MAX_CANDIDATES
    cap = max(2, min(50, cap))
    try:
        bar_to_seg: Dict[int, int] = {}
        for si, s in enumerate(segs):
            try:
                b0 = int(s.begin_raw.idx)
                b1 = int(s.end_raw.idx)
            except Exception:
                continue
            if b0 > b1:
                b0, b1 = b1, b0
            for bi in range(b0, b1 + 1):
                bar_to_seg.setdefault(bi, si)
    except Exception:
        bar_to_seg = {}
    engine_cores = _engine_cores(ctx, segs)
    basis["engine_segzs"] = len(engine_cores)
    scan_cores: List[Dict[str, Any]] = []
    if not engine_cores:
        scan_cores = _scan_pivots(segs)
        basis["scan_pivots"] = len(scan_cores)
    candidates: List[Dict[str, Any]] = []
    rejected: List[Dict[str, Any]] = []
    seen: set = set()
    order_counter = {"v": 0}

    def add(
        cores: Sequence[Dict[str, Any]],
        cid: str,
        label: str,
        family: str,
        **kw: Any,
    ) -> Optional[Dict[str, Any]]:
        order_counter["v"] += 1
        ordv = order_counter["v"]
        try:
            cand, errs = _build_candidate(
                segs,
                gaps,
                bar_to_seg,
                cores,
                cid=cid,
                label=label,
                family=family,
                order=ordv,
                **kw,
            )
        except Exception as exc:  # 单候选异常不拖垮整体
            cand, errs = None, [f"构建异常：{type(exc).__name__}: {exc}"]
        if errs or cand is None:
            rejected.append({"id": cid, "label": label, "family": family, "reasons": errs or ["未知错误"]})
            return None
        sig = _signature(cand)
        if sig in seen:
            return None
        seen.add(sig)
        candidates.append(cand)
        return cand

    # 1) 默认候选
    if engine_cores:
        base_cores: List[Dict[str, Any]] = [dict(c) for c in engine_cores]
        base_source = "engine_segzs"
        default = add(
            base_cores,
            "default",
            "默认分解（引擎本级别中枢 segzs_list + 连接/进出段）",
            "default",
            is_default=True,
            base_source="engine_segzs",
        )
        if default is None:
            # 理论上不会发生；若引擎核心与统一校验冲突，退回无中枢默认并尝试扫描
            base_cores = []
            base_source = "none"
            default = add(
                [],
                "default",
                "默认分解（无本级别中枢：整段走势作为单一单元）",
                "legacy",
                is_default=True,
                base_source="none",
            )
            if not scan_cores:
                scan_cores = _scan_pivots(segs)
                basis["scan_pivots"] = len(scan_cores)
    else:
        base_cores = []
        base_source = "none"
        default = add(
            [],
            "default",
            "默认分解（无本级别中枢：整段走势作为单一单元）",
            "legacy",
            is_default=True,
            base_source="none",
        )
        if scan_cores:
            base_cores = [dict(c) for c in scan_cores]
            base_source = "scan"
            add(
                base_cores,
                "scan",
                f"全序列重扫（按连续线段重叠构造本级别中枢，{len(base_cores)}个）",
                "scan",
                base_source="scan",
            )
    basis["base_source"] = base_source
    # 2) 基于 base_cores 的等价分解族（吸收/平移/拆分）
    if base_cores and default is not None:
        p = len(base_cores)
        # 2.1 a/c 吸收
        before_all, after_all = _greedy_absorb(segs, base_cores)
        for i, c in enumerate(base_cores):
            lb = _letter(i)
            b_list = before_all.get(i, [])
            a_list = after_all.get(i, [])
            if b_list:
                add(
                    base_cores,
                    f"absorb_before_{i}",
                    f"a/c吸收：中枢{lb}吸收进入段a（seg {','.join(str(x) for x in b_list)}），走势简化（第33/36课）",
                    "absorb",
                    base_source=base_source,
                    absorb_before={i: list(b_list)},
                    requested_absorb={"before": {i: list(b_list)}, "after": {}},
                )
            if a_list:
                add(
                    base_cores,
                    f"absorb_after_{i}",
                    f"a/c吸收：中枢{lb}吸收离开段c（seg {','.join(str(x) for x in a_list)}），走势简化（第33/36课）",
                    "absorb",
                    base_source=base_source,
                    absorb_after={i: list(a_list)},
                    requested_absorb={"before": {}, "after": {i: list(a_list)}},
                )
            if b_list and a_list:
                add(
                    base_cores,
                    f"absorb_both_{i}",
                    f"a/c吸收：中枢{lb}同时吸收进入段a与离开段c（第33/36课）",
                    "absorb",
                    base_source=base_source,
                    absorb_before={i: list(b_list)},
                    absorb_after={i: list(a_list)},
                    requested_absorb={"before": {i: list(b_list)}, "after": {i: list(a_list)}},
                )
        if before_all or after_all:
            add(
                base_cores,
                "absorb_all",
                "a/c吸收：全部可吸收的进入段/离开段并入相邻中枢（第33/36课避繁就简）",
                "absorb",
                base_source=base_source,
                absorb_before={i: list(v) for i, v in before_all.items()},
                absorb_after={i: list(v) for i, v in after_all.items()},
                requested_absorb={
                    "before": {i: list(v) for i, v in before_all.items()},
                    "after": {i: list(v) for i, v in after_all.items()},
                },
            )
        # 2.2 边界平移
        for i, c in enumerate(base_cores):
            lb = _letter(i)
            old_b, old_e = int(c["begin"]), int(c["end"])
            prev_end = int(base_cores[i - 1]["end"]) if i > 0 else -1
            cap_bound = int(base_cores[i + 1]["begin"]) - 1 if i + 1 < p else n - 1
            for k in (1, 2):
                b2 = old_b + k
                cid = f"shift_start_{i}_{k}"
                label = (
                    f"边界平移：中枢{lb}起点后移{k}段（seg {old_b}→seg {b2}，第36课分解边界移动）"
                )
                if b2 <= prev_end:
                    rejected.append(
                        {
                            "id": cid,
                            "label": label,
                            "family": "shift_start",
                            "reasons": [f"平移后新起点 seg{b2} 落入前一中枢（prev_end=seg{prev_end}）"],
                        }
                    )
                    continue
                if b2 + 2 > cap_bound:
                    rejected.append(
                        {
                            "id": cid,
                            "label": label,
                            "family": "shift_start",
                            "reasons": [
                                f"平移后自 seg{b2} 起不足3段（受下一中枢边界 cap=seg{cap_bound} 限制），无法构成核心"
                            ],
                        }
                    )
                    continue
                res = _extend_core(segs, b2, cap_bound)
                if res is None:
                    rejected.append(
                        {
                            "id": cid,
                            "label": label,
                            "family": "shift_start",
                            "reasons": [f"平移后新起点 seg{b2} 起前3段无重叠，无法构成中枢核心"],
                        }
                    )
                    continue
                new_core = {
                    "begin": res["begin"],
                    "end": res["end"],
                    "zd": res["zd"],
                    "zg": res["zg"],
                    "dd": res["dd"],
                    "gg": res["gg"],
                    "source": "shift",
                    "is_level_upgraded": None,
                }
                new_cores = [dict(x) for x in base_cores[:i]] + [new_core] + [dict(x) for x in base_cores[i + 1 :]]
                add(
                    new_cores,
                    cid,
                    label,
                    "shift_start",
                    base_source=base_source,
                    shift_meta={
                        "pivot_index": i,
                        "delta": k,
                        "old_begin": old_b,
                        "old_end": old_e,
                        "new_begin": res["begin"],
                        "new_end": res["end"],
                    },
                )
            if old_e - old_b + 1 >= 5:
                e2 = old_e - 2
                geo, _reason = _core_geometry(segs, old_b, e2)
                cid = f"shift_end_{i}"
                label = f"边界平移：中枢{lb}终点前移2段（seg {old_e}→seg {e2}，第36课分解边界移动）"
                if geo is None:
                    rejected.append(
                        {
                            "id": cid,
                            "label": label,
                            "family": "shift_end",
                            "reasons": [f"终点前移后核心 seg{old_b}-{e2} 非法：{_reason}"],
                        }
                    )
                else:
                    new_core = {
                        "begin": old_b,
                        "end": e2,
                        "zd": geo["zd"],
                        "zg": geo["zg"],
                        "dd": geo["dd"],
                        "gg": geo["gg"],
                        "source": "shift",
                        "is_level_upgraded": None,
                    }
                    new_cores = (
                        [dict(x) for x in base_cores[:i]] + [new_core] + [dict(x) for x in base_cores[i + 1 :]]
                    )
                    add(
                        new_cores,
                        cid,
                        label,
                        "shift_end",
                        base_source=base_source,
                        shift_meta={
                            "pivot_index": i,
                            "delta": 2,
                            "old_begin": old_b,
                            "old_end": old_e,
                            "new_begin": old_b,
                            "new_end": e2,
                        },
                    )
        # 2.3 9段延伸拆分
        for i, c in enumerate(base_cores):
            length = int(c["end"]) - int(c["begin"]) + 1
            if length < 9:
                continue
            lb = _letter(i)
            cid = f"split_{i}"
            label = f"9段延伸拆分：中枢{lb}（{length}段）拆为3子中枢并升级更高级别中枢（第33课）"
            spec, reason = _build_higher_spec(segs, c)
            if spec is None:
                rejected.append(
                    {"id": cid, "label": label, "family": "split", "reasons": [reason]}
                )
                continue
            spec = dict(spec)
            spec["parent_core_index"] = i
            b, e = int(c["begin"]), int(c["end"])
            groups = [(b, b + 2), (b + 3, b + 5), (b + 6, e)]
            sub_cores: List[Dict[str, Any]] = []
            ok = True
            for k, (gb, ge) in enumerate(groups):
                g, r = _core_geometry(segs, gb, ge)
                if g is None:
                    ok = False
                    rejected.append(
                        {
                            "id": cid,
                            "label": label,
                            "family": "split",
                            "reasons": [f"拆分子中枢#{k + 1}（seg{gb}-{ge}）非法：{r}"],
                        }
                    )
                    break
                sub_cores.append(
                    {
                        "begin": gb,
                        "end": ge,
                        "zd": g["zd"],
                        "zg": g["zg"],
                        "dd": g["dd"],
                        "gg": g["gg"],
                        "source": "split",
                        "parent_pivot": i,
                        "higher_group": i,
                        "is_level_upgraded": False,
                    }
                )
            if not ok:
                continue
            label = (
                f"9段延伸拆分：中枢{lb} {length}段→3+3+{length - 6}，"
                f"三子中枢重合[{spec['zd']:.2f},{spec['zg']:.2f}]升级为更高级别中枢（第33课）"
            )
            new_cores = [dict(x) for x in base_cores[:i]] + sub_cores + [dict(x) for x in base_cores[i + 1 :]]
            add(
                new_cores,
                cid,
                label,
                "split",
                base_source=base_source,
                higher_spec=spec,
                split_meta={
                    "pivot_index": i,
                    "original_bounds": {
                        "zd": _price(c["zd"]),
                        "zg": _price(c["zg"]),
                        "dd": _price(c["dd"]),
                        "gg": _price(c["gg"]),
                    },
                },
            )
    # 兜底：理论上应已有默认候选
    if not candidates:
        return _unavailable(
            "结合律重组不可用：无法构造任何合法分解候选（默认分解亦未通过统一校验）。",
            seg_count=n,
            segseg_count=segseg_count,
            gap_count=len(gaps),
            engine_segzs=len(engine_cores),
            base_source=base_source,
        )
    # 选优：默认优先，平局保默认；其余按分数降序、生成序升序
    default_c = next((c for c in candidates if c.get("is_default")), candidates[0])
    best = default_c
    for c in candidates:
        if c is default_c:
            continue
        if c["score"] > best["score"] + 1e-9:
            best = c
    for c in candidates:
        c["selected"] = c is best
    changed = _signature(best) != _signature(default_c)
    ordered = [default_c] + sorted(
        [c for c in candidates if c is not default_c],
        key=lambda c: (-c["score"], c.get("order", 0)),
    )
    shown = ordered[:cap]
    old_c = deepcopy(default_c)
    old_c["selected"] = False
    new_c = deepcopy(best)
    new_c["selected"] = True
    gaps_info = new_c["gaps"]
    uncovered = int(gaps_info["uncovered"])
    exposed = int(gaps_info["exposed"])
    absorbed = int(gaps_info["absorbed"])
    basis["uncovered_gap_count"] = uncovered
    if changed:
        summary = (
            f"第33/36课结合律重组：默认分解〔{_brief(old_c)}〕→ 采用「{new_c['label']}」"
            f"〔{_brief(new_c)}，+{best['score'] - default_c['score']:.2f}分〕；{_effect_text(new_c)}；"
            f"覆盖{n}段，未回补跳空{uncovered}个（暴露{exposed}/中枢内{absorbed}）。"
        )
    else:
        alts = [c for c in ordered if c is not default_c]
        if alts:
            top = alts[0]
            alt_txt = f"；次优「{top['label']}」{top['score']:.2f}分，未超过默认"
        else:
            alt_txt = ""
        summary = (
            f"第33/36课结合律重组：默认分解〔{_brief(old_c)}〕已为最优；"
            f"有效候选{len(candidates)}个{alt_txt}；覆盖{n}段，未回补跳空{uncovered}个（暴露{exposed}/中枢内{absorbed}）。"
        )
    out: Dict[str, Any] = {
        "available": True,
        "old": old_c,
        "new": new_c,
        "changed": bool(changed),
        "candidates": shown,
        "summary": summary,
        "selected_id": best["id"],
        "old_score": default_c["score"],
        "new_score": best["score"],
        "delta_score": _r(best["score"] - default_c["score"], 2),
        "candidates_total": len(candidates),
        "weights": dict(WEIGHTS),
        "basis": basis,
    }
    if include_rejected:
        out["rejected"] = rejected[:MAX_REJECTED]
        out["rejected_total"] = len(rejected)
    return out


def reorganize_by_associativity(
    ctx: Any,
    max_candidates: int = DEFAULT_MAX_CANDIDATES,
    include_rejected: bool = False,
) -> Dict[str, Any]:
    """第33/36课 结合律动态重组：只读 ctx、不抛异常、独立可调用。

    参数
    ----
    ctx : AnalysisContext（或任何提供 ``segs``/``engine.segzs_list``/``gaps`` 属性
          的只读对象；缺失属性时按空处理，不抛异常）。
    max_candidates : int = 12，返回的 candidates 截断上限（默认候选与最优候选保证在内）。
    include_rejected : bool = False，为 True 时追加被统一校验过滤的候选及原因
          （``rejected``，最多 16 条；``rejected_total`` 为总数）。

    返回结构见模块 docstring；键始终包含 ``available, old, new, changed,
    candidates, summary``，并附带 ``selected_id, old_score, new_score,
    delta_score, candidates_total, weights, basis``。
    """
    try:
        return _reorganize(ctx, max_candidates=max_candidates, include_rejected=include_rejected)
    except Exception as exc:  # 永不向调用方抛异常
        try:
            segs = _segs_of(ctx)
            gaps = _gaps_of(ctx)
            return _unavailable(
                f"结合律重组不可用：计算异常已降级（{type(exc).__name__}: {exc}）。",
                seg_count=len(segs),
                segseg_count=_segsegs_count(ctx),
                gap_count=len(gaps),
            )
        except Exception:
            return _unavailable("结合律重组不可用：计算异常已降级。")
