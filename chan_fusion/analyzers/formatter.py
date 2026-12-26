from __future__ import annotations

from typing import Any, List, Optional

from ..core.enums import SignalCategory
from ..core.models import AnalysisReport, SignalItem

_DIRECTION_ZH = {"bullish": "偏多", "bearish": "偏空", "neutral": "中性", "warning": "警示"}
_CATEGORY_ZH = {
    SignalCategory.CHAN_BSP: "缠论买卖点",
    SignalCategory.CHAN_SEG_BSP: "线段买卖点",
    SignalCategory.PATTERN: "形态",
    SignalCategory.DIVERGENCE: "背驰",
    SignalCategory.BI_END: "笔结束",
    SignalCategory.PIVOT: "中枢",
    SignalCategory.VOLUME_PRICE: "量价",
    SignalCategory.INDICATOR: "指标",
    SignalCategory.BREAKOUT: "突破",
    SignalCategory.STRUCTURE_RISK: "结构风险",
    SignalCategory.DATA_RISK: "数据风险",
    SignalCategory.MTF_RESONANCE: "多级别共振",
}


def _n(v: Optional[float], digits: int = 2, suffix: str = "") -> str:
    if v is None:
        return "-"
    return f"{v:.{digits}f}{suffix}"


def _pct(v: Optional[float], digits: int = 2) -> str:
    return _n(v, digits, "%")


def _sig_rows(items: List[SignalItem], limit: int = 12) -> List[str]:
    rows = []
    for s in items[:limit]:
        rows.append(
            f"| {s.name} | {_CATEGORY_ZH.get(s.category, s.category.value)} | {_DIRECTION_ZH.get(s.direction, s.direction)} "
            f"| {s.score:.0f} | {s.confidence} | {s.bars_ago if s.bars_ago is not None else '-'} | {s.source_repo} | {s.description} |"
        )
    return rows


def _recursive_md(rec: Dict[str, Any]) -> List[str]:
    """递归构造链（次级别线段→父级笔/线段/中枢）的 Markdown 片段。"""
    L: List[str] = []
    if not isinstance(rec, dict) or not (rec.get("available") or rec.get("levels")):
        return L
    L.append("### 递归构造链（第17/18课：次级别走势类型→父级笔/线段/中枢）")
    L.append("")
    if rec.get("summary"):
        L.append(f"- 基础级别递归：{rec['summary']}")
    L.append(
        "- 构造口径：父级别笔由次级别递归后的线段（已完成走势类型）映射而来，"
        "父级别线段/中枢/买卖点再在递归笔上构造；无次级别覆盖的父级早期/尾部K线保留父级独立笔作为回退段，"
        "回退段不计入递归覆盖，覆盖比例与回退笔数逐级列示。"
    )
    ladder = rec.get("ladder") or []
    if ladder:
        L.append("")
        L.append("| 父级别 | 次级别 | 递归覆盖 | 递归笔 | 前段回退 | 尾段回退 | 笔/段/中枢 | 覆盖区间 |")
        L.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
        for x in ladder:
            cov = x.get("coverage") or {}
            spl = x.get("splice") or {}
            ratio = float(cov.get("recursive_ratio", 0.0) or 0.0) * 100.0
            L.append(
                f"| {x.get('parent_freq', '-')} | {x.get('child_freq', '-')} "
                f"| {ratio:.1f}%（{cov.get('recursive_bars', 0)}/{cov.get('bars_total', 0)}根） "
                f"| {spl.get('recursive_bis', 0)} | {spl.get('prefix_bis', 0)} | {spl.get('tail_bis', 0)} "
                f"| {x.get('bi_count', 0)}/{x.get('seg_count', 0)}/{x.get('zs_count', 0)} "
                f"| {cov.get('start_dt', '-')}~{cov.get('end_dt', '-')} |"
            )
        L.append("")
    skipped = rec.get("skipped") or {}
    if skipped:
        L.append("- 未构造/跳过：" + "；".join(f"{k}（{v}）" for k, v in skipped.items()))
    if rec.get("note"):
        L.append(f"- 口径说明：{rec['note']}")
    if rec.get("base_error"):
        L.append(f"- 基础级别递归失败回退：{rec['base_error']}")
    L.append("")
    return L


def _assoc_brief(c: Dict[str, Any]) -> str:
    """结合律候选的一句话摘要（分解/中枢/标准单元/覆盖/跳空）。"""
    if not isinstance(c, dict):
        return "-"
    parts: List[str] = []
    if c.get("label"):
        parts.append(str(c["label"]))
    piv = c.get("pivot_count")
    if piv is not None:
        parts.append(f"中枢{piv}个")
    sc = c.get("standard_count")
    uc = c.get("unit_count")
    if sc is not None and uc:
        parts.append(f"标准单元{sc}/{uc}")
    cov = c.get("coverage") or {}
    if cov.get("seg_count") is not None:
        parts.append(f"覆盖{cov.get('seg_count', 0)}段")
    gaps = c.get("gaps") or {}
    if gaps.get("uncovered") is not None:
        parts.append(f"未回补跳空{gaps.get('uncovered', 0)}个")
    return "；".join(parts) if parts else "-"


def _assoc_md(assoc: Dict[str, Any]) -> List[str]:
    """第33/36课 结合律动态重组的 Markdown 片段。"""
    L: List[str] = []
    if not isinstance(assoc, dict) or not assoc.get("available"):
        return L
    L.append("### 结合律动态重组（第33/36课）")
    L.append("")
    if assoc.get("summary"):
        L.append(f"- 结论：{assoc['summary']}")
    old = assoc.get("old") or {}
    new = assoc.get("new") or {}
    changed = bool(assoc.get("changed"))
    if old:
        L.append(
            f"- 默认分解：{_assoc_brief(old)}；得分 {float(assoc.get('old_score') or 0.0):.2f}/100"
        )
    if new:
        delta = float(assoc.get("delta_score") or 0.0)
        tag = "已按结合律重组" if changed else "默认已为最优"
        L.append(
            f"- 重组分解：{_assoc_brief(new)}；得分 {float(assoc.get('new_score') or 0.0):.2f}/100"
            f"（{delta:+.2f}）→ **{tag}**"
        )
    cands = assoc.get("candidates") or []
    if cands:
        total = int(assoc.get("candidates_total") or len(cands))
        L.append("")
        L.append(f"| 候选分解 | 中枢 | 标准单元 | 覆盖 | 未回补跳空 | 得分 | 选中 |")
        L.append("| --- | --- | --- | --- | --- | --- | --- |")
        for c in cands[:10]:
            cov = c.get("coverage") or {}
            gaps = c.get("gaps") or {}
            std = f"{c.get('standard_count', 0)}/{c.get('unit_count', 0)}"
            L.append(
                f"| {c.get('label', c.get('id', '-'))} | {c.get('pivot_count', 0)} | {std} "
                f"| {cov.get('seg_count', 0)}段 | {gaps.get('uncovered', 0)} "
                f"| {float(c.get('score') or 0.0):.2f} | {'✔' if c.get('selected') else ''} |"
            )
        if total > 10:
            L.append(f"| … | | | | | | 共 {total} 个候选，仅展示得分前 10 |")
        L.append("")
    reasons = (new.get("reasons") if changed else (new or old).get("reasons")) or []
    if reasons:
        L.append("- 选优依据：")
        for rs in reasons[:6]:
            L.append(f"  - {rs}")
        L.append("")
    return L


def _assoc_text(assoc: Dict[str, Any]) -> List[str]:
    """第33/36课 结合律动态重组的纯文本片段。"""
    L: List[str] = []
    if not isinstance(assoc, dict) or not assoc.get("available"):
        return L
    if assoc.get("summary"):
        L.append(f"  结合律重组(第33/36课): {assoc['summary']}")
    old = assoc.get("old") or {}
    new = assoc.get("new") or {}
    changed = bool(assoc.get("changed"))
    if old and new:
        L.append(
            f"  默认: {old.get('label', '-')} ({float(assoc.get('old_score') or 0.0):.2f}) → "
            f"重组: {new.get('label', '-')} ({float(assoc.get('new_score') or 0.0):.2f}, "
            f"{float(assoc.get('delta_score') or 0.0):+.2f}) [{'已变更' if changed else '默认最优'}]"
        )
    cands = assoc.get("candidates") or []
    if cands:
        top = "；".join(f"{c.get('id', '-')}:{float(c.get('score') or 0.0):.1f}" for c in cands[:6])
        L.append(f"  候选(共{int(assoc.get('candidates_total') or len(cands))}个): {top}")
    return L


def _parent_child_md(pc) -> List[str]:
    """父级—次级递归报告的 Markdown 片段。"""
    L: List[str] = []
    L.append(f"### 父级—次级递归（父级 {pc.parent_freq} / 次级 {pc.child_freq}）")
    L.append("")
    L.append(f"{pc.summary}")
    L.append("")
    L.append(f"- 联动结论：**{pc.linkage_status}**（方向：{pc.linkage_direction}）")
    if pc.linkage_detail:
        L.append(f"- 联动详情：{pc.linkage_detail}")
    bi = pc.parent_child_bi_state or {}
    rel = (bi.get("relation") or {})
    if rel:
        L.append(
            f"- 父/子笔状态（第91课）：父级 {bi.get('parent', {}).get('state', '-')} {bi.get('parent', {}).get('state_zh', '')} ｜ "
            f"次级 {bi.get('child', {}).get('state', '-')} {bi.get('child', {}).get('state_zh', '')} ｜ "
            f"表里关系：{rel.get('relation', '')}（{rel.get('note', '')}）"
        )
    L.append("")
    if pc.parent_bsps:
        L.append("| 父级别买卖点 | 时间 | 价格 | 距今 | 父级背驰类型 | 次级别背驰 | 次级别买卖点 | 确认状态 |")
        L.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
        for b in pc.parent_bsps[:8]:
            cd = b.get("child_divergence") or {}
            cd_txt = str(cd.get("kind", "-"))
            if cd.get("rate") is not None:
                cd_txt += f"(力度比{cd['rate']:.2f})"
            cb = b.get("child_bsp")
            cb_txt = f"{cb['label']}@{cb['price']:.2f}" if cb else "-"
            L.append(
                f"| {b['label']} | {b['dt']} | {b['price']:.2f} | {b.get('bars_ago', '-')} | {b.get('divergence_kind') or '-'} "
                f"| {cd_txt} | {cb_txt} | {b['status']} |"
            )
        L.append("")
    if pc.parent_legs:
        L.append("| 父级别笔/线段 | 方向 | 时间区间 | 次级别K线/笔/线段/中枢 | 次级别走势 | 次级别背驰 | 次级别买卖点 |")
        L.append("| --- | --- | --- | --- | --- | --- | --- |")
        for leg in pc.parent_legs[:8]:
            cd = leg.get("child_divergence") or {}
            cd_txt = str(cd.get("kind", "-"))
            if cd.get("rate") is not None:
                cd_txt += f"(力度比{cd['rate']:.2f})"
            cb = leg.get("child_bsp")
            cb_txt = f"{cb['label']}@{cb['price']:.2f}" if cb else "-"
            L.append(
                f"| {leg['level']}#{leg.get('idx', '-')} | {'向上' if leg['dir'] == 'up' else '向下'} | {leg['s_dt']} ~ {leg['e_dt']} "
                f"| {leg.get('child_bars', 0)}/{leg.get('child_bi', 0)}/{leg.get('child_seg', 0)}/{leg.get('child_zs', 0)} "
                f"| {leg.get('child_trend', '-')} | {cd_txt} | {cb_txt} |"
            )
        L.append("")
    pv = pc.parent_pivot
    if pv:
        L.append(f"- 父级别中枢的次级别构成（第17/18课）：{pv.get('note', '')}")
    if pc.recursive_chain:
        chain_txt = []
        for c in pc.recursive_chain:
            chain_txt.append(f"{c['parent_freq']}→{c['child_freq']}：{c.get('status', '')}")
        L.append("- 递归链：" + "；".join(chain_txt))
    L.append("")
    return L


def _level_influence_md(li) -> List[str]:
    """多级别父级—次级互相影响报告的 Markdown 片段。"""
    L: List[str] = []
    L.append(f"### 多级别父级—次级互相影响（{'→'.join(li.levels)}）")
    L.append("")
    if li.composite:
        L.append(f"{li.composite}")
        L.append("")
    if li.level_states:
        L.append("| 级别 | 走势类型 | 笔状态 | 当前笔 | 最新买卖点 | 最近中枢 | 笔力度背驰 |")
        L.append("| --- | --- | --- | --- | --- | --- | --- |")
        for st in li.level_states:
            bsp = st.get("latest_bsp")
            bsp_txt = f"{bsp['label']}@{bsp['price']:.2f}({bsp['bars_ago']}根前)" if bsp else "-"
            zs = st.get("active_zs")
            zs_txt = f"#{zs['idx']} [{zs['zd']:.2f},{zs['zg']:.2f}]" if zs else "-"
            div_txt = "是" + (f"({st['leg_divergence_rate']:.2f})" if st.get("leg_divergence_rate") is not None else "") if st.get("leg_divergence") else "否"
            L.append(
                f"| {st['freq']} | {st['trend']} | {st.get('bi_state', '-')} {st.get('bi_state_zh', '')} "
                f"| {st.get('leg_direction_zh') or '-'} | {bsp_txt} | {zs_txt} | {div_txt} |"
            )
        L.append("")
    if li.pair_relations:
        L.append("| 父级→次级 | 父级约束（大→小） | 相互影响（小→大/联动） | 父级买卖点 | 次级别背驰 | 次级别买卖点 | 笔状态表里 |")
        L.append("| --- | --- | --- | --- | --- | --- | --- |")
        for rel in li.pair_relations:
            pb = rel.get("parent_bsp")
            pb_txt = f"{pb['label']}@{pb['price']:.2f}" if pb else "-"
            cd = rel.get("child_divergence") or {}
            cd_txt = str(cd.get("kind", "-"))
            if cd.get("rate") is not None:
                cd_txt += f"(力度比{cd['rate']:.2f})"
            cb = rel.get("child_bsp")
            cb_txt = f"{cb['label']}@{cb['price']:.2f}" if cb else "-"
            bsr = (rel.get("bi_state_relation") or {}).get("relation", "-")
            L.append(
                f"| {rel['parent_freq']}→{rel['child_freq']} | {rel['parent_constraint']} | {rel['mutual_state']} "
                f"| {pb_txt} | {cd_txt} | {cb_txt} | {bsr} |"
            )
        L.append("")
    if li.chain_confirmations:
        L.append(f"**区间套链（聚焦级别最近买卖点）：{li.chain_status}**")
        L.append("")
        L.append("| 次级别 | 次级别背驰 | 次级别买卖点 | 状态 |")
        L.append("| --- | --- | --- | --- |")
        for c in li.chain_confirmations:
            cd = c.get("child_divergence") or {}
            cd_txt = str(cd.get("kind", "-"))
            if cd.get("rate") is not None:
                cd_txt += f"(力度比{cd['rate']:.2f})"
            cb = c.get("child_bsp")
            cb_txt = f"{cb['label']}@{cb['price']:.2f}" if cb else "-"
            L.append(f"| {c['freq']} | {cd_txt} | {cb_txt} | {c['status']} |")
        L.append("")
    s2l = li.small_to_large or {}
    if s2l:
        L.append(f"- 小转大（第44课）：{s2l.get('detail', '-')}")
    h2l = li.high_to_low or {}
    if h2l:
        L.append(f"- 大→小约束（第91/102课）：{h2l.get('summary', '-')}")
        for c in h2l.get("constraints", [])[:6]:
            L.append(f"  - {c['level']} ← {c['from']}：{c['text']}")
    if li.recursive_checks:
        ok_cnt = sum(1 for x in li.recursive_checks if x.get("status") == "ok")
        L.append(f"- 递归构成校验（第17/18课）：{ok_cnt}/{len(li.recursive_checks)} 对级别满足父中枢由次级别走势类型构成")
    L.append("")
    return L


def _fmt_rule_bar(bar: Any) -> str:
    """安全格式化单个买卖点/分型 dict。"""
    if not isinstance(bar, dict) or not bar:
        return "-"
    t = bar.get("type") or bar.get("mark") or ""
    price = bar.get("price")
    date = bar.get("date", "")
    txt = f"{t}"
    if price is not None:
        try:
            txt += f" @{float(price):.2f}"
        except (TypeError, ValueError):
            pass
    if date:
        txt += f"（{date}）"
    return txt


def _rule_bar_kind(bar: Any, default: str = "买卖点") -> str:
    """按 is_buy 给出“第X类买点/卖点”中文标签。"""
    if not isinstance(bar, dict) or not bar:
        return default
    kind = bar.get("type", "")
    is_buy = bar.get("is_buy")
    if str(kind).startswith("B") or is_buy is True:
        return "买点"
    if str(kind).startswith("S") or is_buy is False:
        return "卖点"
    return default


def _lesson_rules_md(r: AnalysisReport) -> List[str]:
    """第46/93/106/107/108课原文规则状态章节。"""
    lr = r.lesson_rules or {}
    d30 = r.daily_from_30m or {}
    if not lr and not d30:
        return []
    L: List[str] = []
    L.append("## 七、原文规则状态（第46/93/106/107/108课）")
    L.append("")

    # ---- 第46课：每日30分钟分类 ----
    if d30:
        L.append("### 第46课 每日走势分类（30分钟K线）")
        L.append("")
        if d30.get("available"):
            complete = "完整" if d30.get("complete") else "不完整"
            L.append(
                f"- 交易日 {d30.get('date', '-')}：**{d30.get('label', '-')}**（{d30.get('type_zh', '-')}，"
                f"{d30.get('bar_count', 0)} 根30分钟K线，{complete}）"
            )
            o, h, l, c = d30.get("open"), d30.get("day_high"), d30.get("day_low"), d30.get("close")
            if None not in (o, h, l, c):
                chg = d30.get("change_pct")
                chg_txt = f"，涨跌 {chg:+.2f}%" if chg is not None else ""
                L.append(f"- 当日 OHLC：开 {o:.2f} / 高 {h:.2f} / 低 {l:.2f} / 收 {c:.2f}{chg_txt}")
            pivots = d30.get("pivots") or []
            if pivots:
                p_parts = []
                for i, p in enumerate(pivots, 1):
                    bars = p.get("bars") or []
                    rng = f"第{bars[0]}-{bars[-1]}根" if bars else ""
                    p_parts.append(f"中枢{i} [{p.get('lo')}, {p.get('hi')}]（{rng}）")
                L.append("- 中枢：" + "；".join(p_parts))
            ss = d30.get("single_side")
            if isinstance(ss, dict) and ss:
                idx = ss.get("bar_indices") or []
                L.append(
                    f"- 单边区间：[{ss.get('low')}, {ss.get('high')}]（第{'、'.join(str(x) for x in idx)}根）"
                    + ("；第8根穿越单边区间" if ss.get("bar8_crosses") else "")
                )
            if d30.get("strength_note"):
                L.append(f"- 强度提示：{d30['strength_note']}")
            if d30.get("note"):
                L.append(f"- 说明：{d30['note']}")
            recent = d30.get("recent") or []
            if recent:
                L.append("")
                L.append("| 交易日 | 分类 | 收盘 | 30m根数 | 完整 |")
                L.append("| --- | --- | --- | --- | --- |")
                for d in recent:
                    L.append(
                        f"| {d.get('date', '-')} | {d.get('label', '-')} | {d.get('close', '-')} | "
                        f"{d.get('bar_count', 0)} | {'是' if d.get('complete') else '否'} |"
                    )
        else:
            L.append(f"- 暂不可用：{d30.get('note', '无30分钟K线')}")
        L.append("")

    # ---- 第106课：均线轮动 ----
    ma = lr.get("ma_rotation") or {}
    if ma.get("available"):
        L.append("### 第106课 均线轮动（均线系统与轮动）")
        L.append("")
        L.append(f"- 均线分类：**{ma.get('class_zh', '-')}**（{ma.get('short_zh', '')}）；锚定低点 {ma.get('anchor_date', '-')}")
        vals = ma.get("ma_values") or {}
        per = ma.get("periods") or []
        if vals:
            L.append("- 均线值：" + " / ".join(f"{p}日 {float(vals[str(p)]):.2f}" for p in per if str(p) in vals))
            conq = [str(p) for p in per if (ma.get("conquered") or {}).get(str(p))]
            miss = [str(p) for p in per if not (ma.get("conquered") or {}).get(str(p))]
            L.append(f"- 已站上：{'、'.join(conq) or '无'}；尚未站上：{'、'.join(miss) or '无'}")
        if ma.get("note"):
            L.append(f"- 说明：{ma['note']}")
        L.append("")

    # ---- 第93课：笔状态与(1,0)情景 ----
    b10 = lr.get("bi_state_10") or {}
    if b10.get("available"):
        L.append("### 第93课 笔状态与 (1,0) 情景")
        L.append("")
        L.append(f"- 当前笔状态：**{b10.get('state', '-')} {b10.get('state_zh', '')}**（{b10.get('direction_zh', '')}）；信号：{b10.get('signal', '-')}（{b10.get('signal_zh', '')}）")
        if b10.get("text"):
            L.append(f"- {b10['text']}")
        for key, name in (("up_force", "向上笔力度"), ("down_force", "向下笔力度")):
            f = b10.get(key) or {}
            if f.get("available"):
                prev_p = f.get("prev") or {}
                last_p = f.get("last") or {}
                amp_prev = abs(float(prev_p.get("end", 0.0) or 0.0) - float(prev_p.get("begin", 0.0) or 0.0))
                amp_last = abs(float(last_p.get("end", 0.0) or 0.0) - float(last_p.get("begin", 0.0) or 0.0))
                ratio_txt = f"{f.get('ratio'):.3f}" if isinstance(f.get("ratio"), (int, float)) else "前段面积=0无法计算"
                pr_txt = f"{f.get('price_ratio'):.3f}" if isinstance(f.get("price_ratio"), (int, float)) else "-"
                L.append(
                    f"- {name}：后段/前段 面积比 {ratio_txt}（面积 {f.get('macd_area_last')} / {f.get('macd_area_prev')}），"
                    f"幅度比 {pr_txt}（幅度 {amp_last:.2f} / {amp_prev:.2f}），明确背驰={'是' if f.get('clear_divergence') else '否'}"
                    f"（前段 {prev_p.get('begin_date', '-')}~{prev_p.get('end_date', '-')}，"
                    f"后段 {last_p.get('begin_date', '-')}~{last_p.get('end_date', '-')}{'，未完成' if f.get('last_in_progress') else ''}）"
                )
        if b10.get("scenario_zh"):
            L.append(f"- 情景推演：{b10['scenario_zh']}")
        if b10.get("note"):
            L.append(f"- 说明：{b10['note']}")
        L.append("")

    # ---- 第107课：趋势形成/被反回来 ----
    tf = lr.get("trend_formation") or {}
    if tf.get("available"):
        L.append("### 第107课 趋势形成与“被反回来”")
        L.append("")
        L.append(f"- 当前有效趋势：{tf.get('active_zh', '-')}")
        for key, name in (("uptrend", "向上趋势"), ("downtrend", "下降趋势")):
            t = tf.get(key) or {}
            if not t.get("available"):
                L.append(f"- {name}：数据不足")
                continue
            line = f"- {name}：{t.get('status_zh', t.get('status', '-'))}"
            extra: List[str] = []
            if t.get("base"):
                extra.append(f"第一类{_rule_bar_kind(t['base'])} {_fmt_rule_bar(t['base'])}")
            if t.get("t3"):
                extra.append(f"第三类{_rule_bar_kind(t['t3'])} {_fmt_rule_bar(t['t3'])}")
            if t.get("post_divergence"):
                extra.append(f"其后背驰 {_fmt_rule_bar(t['post_divergence'])}")
            if t.get("opposite_t3"):
                extra.append(f"反向第三类{_rule_bar_kind(t['opposite_t3'])} {_fmt_rule_bar(t['opposite_t3'])}")
            if t.get("ended_by"):
                extra.append(f"结束原因：{t['ended_by']}")
            if t.get("superseded_by"):
                sb = {"up": "向上", "down": "下降"}.get(str(t["superseded_by"]), str(t["superseded_by"]))
                extra.append(f"已被{sb}方向趋势取代")
            if extra:
                line += "；" + "；".join(extra)
            L.append(line)
        if tf.get("note"):
            L.append(f"- 说明：{tf['note']}")
        L.append("")

    # ---- 第108课：底部/顶部构造 ----
    bt = lr.get("bottom_top") or {}
    if bt.get("available"):
        L.append("### 第108课 底部/顶部构造")
        L.append("")
        L.append(
            f"- 当前观察重点：**{bt.get('active_zh', '-')}**（{bt.get('active_status_zh', '-')}）｜"
            f"信号：{bt.get('active_signal', '-')}（{bt.get('active_signal_zh', '-')}）"
            + ("｜⚠️ 已属历史结构，仅作背景" if bt.get("active_stale") else "")
        )
        if bt.get("active_action"):
            L.append(f"- 应对：{bt['active_action']}")
        for key, name in (("bottom", "底部构造"), ("top", "顶部构造")):
            s = bt.get(key) or {}
            if not s.get("available"):
                L.append(f"- {name}：暂无可判定事件")
                continue
            parts = [
                f"{s.get('path', '-')}·{s.get('status', '-')}（{s.get('status_zh', '-')}）",
                f"信号 {s.get('signal', '-')}（{s.get('signal_zh', '-')}）",
                f"事件日 {s.get('event_date') or s.get('date', '-')}，距今 {s.get('bars_ago', '-')} 根",
            ]
            if s.get("stale"):
                parts.append("已属历史结构")
            fx = s.get("fractal")
            if isinstance(fx, dict) and fx:
                parts.append(
                    f"{'底' if fx.get('mark') == 'bottom' else '顶'}分型区间 [{fx.get('low')}, {fx.get('high')}]（{fx.get('date', '-')}）"
                )
            if s.get("b1"):
                parts.append(f"一类买点 {_fmt_rule_bar(s['b1'])}")
            if s.get("s1"):
                parts.append(f"一类卖点 {_fmt_rule_bar(s['s1'])}")
            if s.get("first_t3"):
                parts.append(f"第三类{_rule_bar_kind(s['first_t3'])} {_fmt_rule_bar(s['first_t3'])}")
            L.append(f"- {name}：{'；'.join(parts)}")
            if s.get("note"):
                L.append(f"  - 说明：{s['note']}")
        if bt.get("text"):
            L.append(f"- 综合：{bt['text']}")
        L.append("")

    return L


def format_report_markdown(r: AnalysisReport) -> str:
    pos = r.position
    st = r.structure_type
    opp = r.opportunities
    risk = r.risks
    L: List[str] = []
    L.append(f"# {r.symbol} 缠论个股分析报告")
    L.append("")
    L.append(f"- 周期：{r.freq} ｜ 截止：{r.as_of} ｜ 现价：{r.current_price:.2f} ｜ K线数：{r.bar_count}")
    L.append(f"- 综合倾向：**{r.bias_zh}**（net_score {r.net_score:+.1f}）")
    L.append(f"- 置信说明：{r.confidence_note}")
    if r.raw_summary:
        L.append(f"- 摘要：{r.raw_summary}")
    L.append("")

    # ---- 位置 ----
    L.append("## 一、位置")
    L.append("")
    L.append(f"{pos.summary}")
    L.append("")
    L.append("| 项目 | 数值 |")
    L.append("| --- | --- |")
    L.append(f"| 中枢区域 | {pos.pivot_zone_zh} |")
    if pos.active_zs:
        z = pos.active_zs
        L.append(f"| 当前中枢 | #{z['idx']} ZD {z['zd']:.2f} / ZZ {z['zz']:.2f} / ZG {z['zg']:.2f} / DD {z['dd']:.2f} / GG {z['gg']:.2f} |")
        if pos.pivot_level_upgraded:
            L.append(
                f"| 中枢级别升级（第33课） | 已延伸{z.get('line_count', '-')}段→更大级别中枢 "
                f"ZD {z.get('effective_zd', z['zd']):.2f} / ZZ {z.get('effective_zz', z['zz']):.2f} / "
                f"ZG {z.get('effective_zg', z['zg']):.2f}（位置按升级后区间判定） |"
            )
    if pos.pivot_monitor.get("available"):
        L.append(f"| 中枢震荡监视器（第92课） | {pos.pivot_monitor.get('text', '-')} |")
    L.append(f"| 距ZD / ZZ / ZG | {_pct(pos.distance_to_zd_pct)} / {_pct(pos.distance_to_zz_pct)} / {_pct(pos.distance_to_zg_pct)} |")
    L.append(f"| 线段位置 | {pos.seg_position} |")
    L.append(f"| 趋势线 | 支撑 {_n(pos.support_tl_price)} / 压力 {_n(pos.resistance_tl_price)} |")
    L.append(f"| 笔状态 | {pos.bi_status}（上一确认笔{pos.bi_direction or '-'}） |")
    L.append(f"| 价格分位 | 60根 {_pct(pos.price_percentile_60, 1)} / 120根 {_pct(pos.price_percentile_120, 1)} / 全样本 {_pct(pos.price_percentile_all, 1)} |")
    L.append(f"| EMA20乖离 | {_pct(pos.ema20_bias_pct)}（历史分位 {_pct(pos.ema20_bias_percentile, 1)}） |")
    L.append(f"| DIF层 | {pos.dif_layer}（DIF {pos.dif_value:.4f}） |")
    L.append(f"| BOLL位置 | {_pct(pos.boll_position_pct, 1)}，强弱：{pos.boll_power or '-'} |")
    L.append(f"| 筹码 | 获利盘 {_pct(pos.chip_profit_ratio, 1)}，POC {_n(pos.chip_poc_price)}，70%集中度 {_n(pos.chip_concentration_70, 3)} |")
    L.append(f"| 资金成本 | {pos.amv_position} |")
    L.append(f"| 盈亏空间比(压力/支撑) | {_n(pos.rr_to_sr)} |")
    L.append("")
    if pos.support_zones or pos.resistance_zones:
        L.append("| 类型 | 价位 | 区间 | 距离% | 强度 | 依据 |")
        L.append("| --- | --- | --- | --- | --- | --- |")
        for z in pos.resistance_zones:
            L.append(f"| 压力 | {z.price:.2f} | [{z.low:.2f},{z.high:.2f}] | {z.distance_pct:+.2f}% | {z.strength:.0f} | {z.description} |")
        for z in pos.support_zones:
            L.append(f"| 支撑 | {z.price:.2f} | [{z.low:.2f},{z.high:.2f}] | {z.distance_pct:+.2f}% | {z.strength:.0f} | {z.description} |")
        L.append("")
    if pos.nearest_up_gap_above or pos.nearest_down_gap_below:
        gap_parts = []
        if pos.nearest_up_gap_above:
            g = pos.nearest_up_gap_above
            gap_parts.append(f"上方未回补缺口[{g['low']:.2f},{g['high']:.2f}]")
        if pos.nearest_down_gap_below:
            g = pos.nearest_down_gap_below
            gap_parts.append(f"下方未回补缺口[{g['low']:.2f},{g['high']:.2f}]")
        L.append("- 缺口：" + "；".join(gap_parts))
        L.append("")
    if pos.gap_classification:
        gap_cls = "；".join(
            f"{g['dt']} {'向上' if g['kind'] == 'up' else '向下'}缺口[{g['low']:.2f},{g['high']:.2f}]"
            f"{'已回补' if g['is_covered'] else '未回补'}→{g['gap_type']}"
            for g in pos.gap_classification[-3:]
        )
        L.append(f"- 缺口分类（第77课）：{gap_cls}")
        L.append("")

    # ---- 类型 ----
    L.append("## 二、类型")
    L.append("")
    L.append(f"{st.summary}")
    L.append("")
    L.append("| 项目 | 数值 |")
    L.append("| --- | --- |")
    L.append(f"| 走势类型 | {st.regime_zh} |")
    if st.bi_state.get("available"):
        L.append(
            f"| 笔状态（第91课） | {st.bi_state.get('state')} {st.bi_state.get('state_zh')}"
            f"（下一步 {'/'.join(st.bi_state.get('next_states', []))}） |"
        )
    if st.zs_relation:
        L.append(f"| 中枢关系（第20课） | {st.zs_relation} |")
    if st.zs_level_upgrade:
        L.append(f"| 中枢延伸/升级（第33课） | {st.zs_level_upgrade} |")
    L.append(f"| 线段内中枢 / 全级别有效中枢 | {st.pivot_count_in_seg} / {st.total_valid_zs_count} |")
    L.append(f"| 当前线段 | {st.current_seg_dir or '-'}（{'确认' if st.current_seg_is_sure else '未确认'}），递归线段 {st.current_segseg_dir or '-'} |")
    L.append(f"| 当前笔 | {st.current_bi_dir or '-'}（{'确认' if st.current_bi_is_sure else '未确认'}） |")
    L.append(f"| 最近分型 | {st.last_fx_summary} |")
    L.append(f"| 笔通道 | {st.bi_trend_channel} |")
    L.append(f"| 顶底重合 | {st.overlap_balance_type} |")
    L.append(f"| 三笔 / 五笔形态 | {st.three_bi_pattern} / {st.five_bi_pattern} |")
    if st.multi_bi_patterns:
        L.append(f"| 多笔结构 | {'；'.join(st.multi_bi_patterns)} |")
    L.append(f"| 均线系统 | {st.ma_alignment}，粘合度：{st.ma_cohesion} |")
    L.append(f"| BOLL状态 | {st.boll_state} |")
    L.append(f"| 曲率状态 | {st.curvature_state} |")
    L.append(f"| TNR | {st.tnr_value:.3f}（{st.tnr_regime}） |")
    L.append(f"| 波动率 | {st.volatility_state}（分位 {_pct(st.volatility_percentile, 1)}） |")
    L.append(f"| 低波动趋势 | {st.low_trend_state or '无'} |")
    sld = st.same_level_decomposition or {}
    if sld:
        L.append(
            f"| 同级别分解（第38-40课） | {sld.get('mode', '当前级别')}·{sld.get('active_level', '线段')}：{sld.get('current_rule', '-')}；"
            f"共{sld.get('ai_count', 0)}段已确认走势"
            + (f"；{sld['upgrade_hint']}" if sld.get("upgrade_hint") else "")
            + " |"
        )
    mi = st.multi_interpretation or {}
    if mi.get("available"):
        for item in mi.get("items", []):
            L.append(f"| {item.get('kind', '走势多义性')} | {item.get('detail', '')} |")
    evo = st.divergence_evolution or {}
    if evo.get("available"):
        L.append(
            f"| 背驰后演化（第29课） | {evo.get('bsp_type', '')} {evo.get('stage', '')}"
            + (f"（{evo.get('evolution')}）" if evo.get("evolution") else "")
            + f"：{evo.get('detail', '')} |"
        )
    zy = st.zhongyin_state or {}
    if zy.get("active") or zy.get("boll_hint"):
        L.append(
            f"| 中阴阶段（第89/90/99课） | {zy.get('stage', '-')}"
            + (f"/{zy.get('health')}" if zy.get("health") else "")
            + f"：{zy.get('detail', '')}"
            + (f"；{zy['boll_hint']}" if zy.get("boll_hint") else "")
            + " |"
        )
    L.append("")
    if st.last_bi_quality:
        q = st.last_bi_quality
        L.append(
            f"- 最后一笔质量：方向 {q.get('direction')}，区间 [{q.get('low')}, {q.get('high')}]，"
            f"力度 {q.get('power_price')}（{q.get('amp_pct')}%），原始K {q.get('raw_len')}/合并K {q.get('merged_len')}，"
            f"SNR {q.get('snr')}，R² {q.get('rsq')}，斜率 {q.get('slope_pct')}%/根，角度 {q.get('angle_deg')}°，"
            f"加速度 {q.get('acceleration')}，MACD峰值 {q.get('macd_peak')}，面积 {q.get('macd_area')}，"
            f"内部笔 {q.get('fake_bi_count')}，末端分型 {q.get('end_fx_power') or '-'}"
        )
        L.append("")

    # ---- 结合律动态重组（第33/36课）----
    assoc = getattr(st, "associativity", None) or {}
    if not assoc:
        assoc = (st.multi_interpretation or {}).get("associativity") or {}
    L.extend(_assoc_md(assoc))

    # ---- 机会 ----
    L.append("## 三、机会")
    L.append("")
    L.append(f"- 机会评分：**{opp.score:.1f}**（{opp.level_zh}）")
    L.append(f"- 核心驱动：{opp.primary_setup}")
    if opp.suggested_entry_zone is not None:
        L.append(
            f"- 结构参考区：[{opp.suggested_entry_zone[0]:.2f}, {opp.suggested_entry_zone[1]:.2f}] ｜ "
            f"防守位：{_n(opp.suggested_stop_loss)} ｜ 目标位：{_n(opp.suggested_target)} ｜ 盈亏比：{_n(opp.risk_reward_ratio)}"
        )
    L.append("")
    if opp.items:
        L.append("| 信号 | 类别 | 方向 | 评分 | 置信 | 距今 | 来源 | 说明 |")
        L.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
        L.extend(_sig_rows(opp.items))
        if len(opp.items) > 12:
            L.append(f"| … | | | | | | | 共 {len(opp.items)} 条多头信号，仅展示前 12 条 |")
        L.append("")

    # ---- 风险 ----
    L.append("## 四、风险")
    L.append("")
    L.append(f"- 风险评分：**{risk.score:.1f}**（{risk.level_zh}）")
    L.append(f"- 首要风险：{risk.primary_risk}")
    L.append(
        f"- 结构失效位：{_n(risk.invalidation_price)} ｜ 结构止损参考：{_n(risk.structural_stop_price)} ｜ "
        f"重绘风险：{'是' if risk.has_repaint_risk else '否'}"
    )
    L.append("")
    if risk.items:
        L.append("| 信号 | 类别 | 方向 | 评分 | 置信 | 距今 | 来源 | 说明 |")
        L.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
        L.extend(_sig_rows(risk.items))
        if len(risk.items) > 12:
            L.append(f"| … | | | | | | | 共 {len(risk.items)} 条空头/风险信号，仅展示前 12 条 |")
        L.append("")

    # ---- 多级别 ----
    if r.multi_level is not None:
        ml = r.multi_level
        L.append("## 五、多级别联立（逐级传导与大级别约束）")
        L.append("")
        L.append(f"{ml.summary}")
        if ml.composite_view:
            L.append("")
            L.append(f"- 综合判断：{ml.composite_view}")
        L.append("")
        L.append("| 级别 | 截止 | 收盘 | 倾向 | 净分 | 走势类型 | 中枢位置 | 当前笔 | 笔状态 | K线 | 机会 | 风险 | 最新信号 |")
        L.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
        for snap in ml.per_level_snapshot:
            fresh_txt = snap.get("fresh_signal", "-")
            if fresh_txt == "-" and snap.get("latest_bsp"):
                bsp = snap["latest_bsp"]
                fresh_txt = f"{bsp['name']}({bsp['bars_ago']}根前)"
            kstate = "完整" if snap.get("last_bar_complete", True) else "进行中"
            L.append(
                f"| {snap['freq']} | {snap['as_of']} | {snap['close']:.2f} | {snap['bias_zh']} | {snap['net_score']:+.1f} "
                f"| {snap['regime_zh']} | {snap['pivot_zone_zh']} | {snap.get('current_leg', '-')} "
                f"| {snap.get('bi_state', '-')} | {kstate} "
                f"| {snap['opportunity_score']:.0f} | {snap['risk_score']:.0f} | {fresh_txt} |"
            )
        L.append("")
        if ml.propagation_chain:
            L.append("### 逐级传导（小→大）")
            L.append("")
            L.append("| 小级别 | 大级别 | 小级别最新信号 | 大级别当前笔 | 大级别最新信号 | 是否传导 | 说明 |")
            L.append("| --- | --- | --- | --- | --- | --- | --- |")
            for c in ml.propagation_chain:
                trans = "是" if c.get("transmitted") is True else ("否" if c.get("transmitted") is False else "-")
                L.append(
                    f"| {c['from']} | {c['to']} | {c.get('small_signal') or '-'} | {c.get('big_leg_direction') or '-'} "
                    f"| {c.get('big_fresh_signal') or '-'} | {trans} | {c['note']} |"
                )
            L.append("")
            L.append(f"- 逐级传导深度：{ml.transmission_depth} 级（自最小级别起连续同向确认的级数）")
            L.append(f"- 小转大预警：{ml.small_to_large_warning}")
            L.append("")
        if ml.top_down_constraints:
            L.append("### 大级别约束（大→小）")
            L.append("")
            for cons in ml.top_down_constraints:
                L.append(f"- {cons['level']} ← {cons['constraint_from']}：{cons['text']}")
            L.append("")
        if ml.qjt_confirmations:
            L.append("### 区间套定位")
            L.append("")
            for q in ml.qjt_confirmations:
                L.append(f"- {q}")
            L.append("")
        if ml.bi_state_relations:
            L.append("### 笔状态表里关系（第91课）")
            L.append("")
            L.append("| 小级别 | 大级别 | 小级别状态 | 大级别状态 | 表里关系 | 说明 |")
            L.append("| --- | --- | --- | --- | --- | --- |")
            for rel in ml.bi_state_relations:
                L.append(
                    f"| {rel['small']} | {rel['big']} | {rel['small_state']} {rel.get('small_state_zh', '')} "
                    f"| {rel['big_state']} {rel.get('big_state_zh', '')} | {rel['relation']} | {rel['note']} |"
                )
            L.append("")
        if ml.zhongyin_hint:
            L.append(f"- 中阴提示（第90课）：{ml.zhongyin_hint}")
            L.append("")
        if ml.interval_nesting:
            for line in ml.interval_nesting:
                L.append(f"- 区间嵌套：{line}")
            L.append("")
        if r.parent_child is not None:
            L.extend(_parent_child_md(r.parent_child))
        if r.level_influence is not None:
            L.extend(_level_influence_md(r.level_influence))

    if r.level_influence is not None and r.multi_level is None:
        L.extend(_level_influence_md(r.level_influence))

    # ---- 递归构造链（第17/18课）----
    rec = getattr(r, "recursive", None) or {}
    if isinstance(rec, dict) and (rec.get("available") or rec.get("levels")):
        L.extend(_recursive_md(rec))

    # ---- 完全分类 ----
    if r.decision_boundaries:
        L.append("## 六、完全分类边界")
        L.append("")
        for b in r.decision_boundaries:
            L.append(f"- {b}")
        L.append("")

    # ---- 原文规则状态（第46/93/106/107/108课）----
    L.extend(_lesson_rules_md(r))

    # ---- 数据质量 ----
    if r.data_quality_warnings:
        L.append("## 数据质量提示")
        L.append("")
        for w in r.data_quality_warnings:
            L.append(f"- {w}")
        L.append("")
    if r.element_counts:
        L.append("## 结构元素计数")
        L.append("")
        L.append(" ｜ ".join(f"{k}={v}" for k, v in r.element_counts.items()))
        L.append("")
    L.append("## 原文核对与回测校正")
    L.append("")
    L.append("- 已实现（108课）：分型/笔/线段（特征序列+缺口）/中枢（ZG/ZD/GG/DD、延伸扩张9段升级生效）/三类买卖点（1/1p/2/2s/3a/3b）/趋势与盘整背驰（MACD全面积+黄白线回拉0轴）/区间套/同级别分解（含自动换档）/走势多义性与结合律动态重组/中阴（结束判定）/笔状态表里关系/小转大/楔型监视/六级别父级—次级互相影响/递归构造（次级别线段→父级笔→父级线段/中枢）；第46课每日30分钟分类（无中枢/一中枢/两中枢及强弱）、第93课(1,0)情景与力度比较、第106课均线轮动（5~233均线系统攻克与分类）、第107课趋势形成非背驰确认与“被反回来”、第108课底部/顶部构造（一类点→中枢→第三类买卖点、分型三路径）；数据层按第53课“不同周期显微镜”用 pytdx 一服务器一线程、1m 翻页取尽全历史，并并行取 1m/5m/15m/30m/60m/日/周/月。")
    L.append("- 本次回测校正：① 背驰口径按第24/25课改为“C段MACD柱子面积<A段面积”（full_area），B段黄白线回拉0轴写入特征与评分；② 第101课中阴结束后只认第三类买卖点，其后一二类买卖点降级并过滤；③ 确认买卖点要求所在笔/线段之后至少存在后续一笔（最后一笔标待确认×0.85）；④ **默认采用第101课严格二类口径**：二类买卖点必须跟随有效一类买卖点（B1），类二类买卖点必须跟随结构有效的二类买卖点（B2），二类破一类前低/前高仅在构成盘整背驰时成立（`bsp2_follow_1=True` / `bsp2s_follow_2=True`，显式设为 False 可回退旧宽松口径）；⑤ 严格口径下未关联一类买卖点的二/类二点记异常并×0.9折价（宽松口径保留旧提示并×0.9）。")
    L.append("- 回测验证（真实行情，日线600根，confirm_bars=3）：旧宽松口径 30只本地样本 +2.47%（59笔，盈亏比 2.19）、8只pytdx +5.09%（19笔，盈亏比 1.16）；**新默认严格口径** 30只本地 -1.50%（22笔，组合最大回撤 28.98%→20.76%）、8只pytdx +1.55%（6笔，最大回撤 9.29%→6.77%）、样本外 pooled180 -6.60%（55笔）；严格口径删掉 61.7% 事件、73.6% 成交，改善回撤与二/类二买卖点单信号60根前瞻（local30 全部笔级：B2s +0.68%→+1.41%，S2s +1.02%→+5.22%，类二合并 +0.84%→+3.06%），均值变差主要来自被删掉的少数 B2/B2s 右尾大牛股（holdout `sz000657` 宽松单笔 +371.59%）；截尾/中位数/回撤上严格更稳。确认BSP重绘率约 36.4%/30.2%。")
    L.append("- 第106/107/93课回测校正（组合级，日线600根，`confirm_bars=3`）：把三条原文规则做成买点过滤 `--lesson-filter`（`106` / `107` / `93` / `107+106` / `all`，纯因果，仅拦买点，被拦买点不在后续K线补发）：")
    L.append("  - 严格默认口径（30只本地，基准 -0.37%）：基线 -1.50% → `106` **-0.83%**、`107+106` **+0.12%**（18笔，盈亏比 0.41）；")
    L.append("  - 旧宽松口径（30只本地，基准 -0.37%）：基线 +2.47% → `106` **+3.92%**、`107` +3.86%、`107+106` **+5.24%**、`all` +5.24%；30只另一批（基准 -11.30%）：基线 -6.56% → `106` -4.98%、`107` -4.98%、`107+106` **-3.59%**；120只留出（基准 +26.57%）：基线 -3.04% → `106` **-1.39%**、`107` -3.44%、`107+106` -2.21%、`all` -2.21%（后两组为宽松口径测算，严格默认下未重跑）。")
    L.append("  - 结论：`106`（均线轮动第7类暂不买）在严格默认下同样改善基线（-1.50%→-0.83%）；`107+106` 在 30 只本地严格口径下转为正收益（+0.12%），且旧宽松三组样本的均值/中位/回撤均改善；`93` 拦下的 (1,0) 买点在现有样本中均已过期未成交，组合级无影响（保留为结构纪律）。默认仍关闭（`lesson_filter=\"\"`）以保持基线可复现，可用 `--lesson-filter 106` 或 `107+106` 启用。")
    L.append("- 仍未完全实现/与原文有差距：结合律重组为基于候选族（默认/吸收/边界平移/9段拆分/全序列重扫）的启发式选优，非穷举所有可能分解；线段极端图形与实时盘口涨跌停成交未覆盖；第27课“盘整背驰买点至少周线以上”未约束；第46课依赖30分钟K线（日线未带 `--multi-level`/web 无30m数据时不输出）；第106课仅实现均线轮动与均线系统分类，“板块强弱指标”需板块成分/指数数据未实现；第93课(1,1)力度比较已按笔级（同向连续笔合并为一段）计算，线段级保留为 `up_force_seg/down_force_seg` 对照，但 (1,0) 区间与前后两段同向笔的对应仍按最近两段近似；第29课演化/中阴120根/区间套嵌套/小转大最后中枢/防狼术多周期过滤为近似实现。")
    L.append("")
    L.append("---")
    L.append("> 本报告基于纯K线缠论结构计算（chan.py 结构引擎 + czsc 量化信号融合），仅为结构分析参考，不构成任何交易建议。")
    return "\n".join(L)


def format_report_text(r: AnalysisReport) -> str:
    pos = r.position
    st = r.structure_type
    opp = r.opportunities
    risk = r.risks
    L: List[str] = []
    L.append(f"{r.symbol} 缠论个股分析 | {r.freq} | 截止 {r.as_of} | 现价 {r.current_price:.2f}")
    L.append(f"综合倾向: {r.bias_zh} (net {r.net_score:+.1f}) | {r.confidence_note}")
    L.append("")
    L.append("【一、位置】")
    L.append(pos.summary)
    L.append(f"  中枢: {pos.pivot_zone_zh}; 距ZD {_pct(pos.distance_to_zd_pct)} / ZG {_pct(pos.distance_to_zg_pct)}")
    L.append(f"  线段: {pos.seg_position}")
    L.append(f"  笔: {pos.bi_status}")
    if pos.pivot_monitor.get("available"):
        L.append(f"  中枢震荡监视器: {pos.pivot_monitor.get('text', '-')}")
    if pos.gap_classification:
        L.append(
            "  缺口分类: "
            + "；".join(f"{g['dt']} {g['gap_type']}[{g['low']:.2f},{g['high']:.2f}]" for g in pos.gap_classification[-3:])
        )
    L.append(f"  分位: 60根 {_pct(pos.price_percentile_60, 1)} / 120根 {_pct(pos.price_percentile_120, 1)}; EMA20乖离 {_pct(pos.ema20_bias_pct)}")
    L.append(f"  DIF层: {pos.dif_layer}; BOLL: {pos.boll_power or '-'} ({_pct(pos.boll_position_pct, 1)}); 筹码获利盘 {_pct(pos.chip_profit_ratio, 1)}")
    if pos.nearest_support and pos.nearest_resistance:
        L.append(f"  最近支撑 {pos.nearest_support['price']:.2f} / 最近压力 {pos.nearest_resistance['price']:.2f} / 空间比 {_n(pos.rr_to_sr)}")
    L.append("")
    L.append("【二、类型】")
    L.append(st.summary)
    L.append(f"  走势类型: {st.regime_zh}; 笔通道 {st.bi_trend_channel}; 顶底重合 {st.overlap_balance_type}")
    L.append(f"  三笔 {st.three_bi_pattern} / 五笔 {st.five_bi_pattern}")
    if st.multi_bi_patterns:
        L.append(f"  多笔结构: {'；'.join(st.multi_bi_patterns)}")
    L.append(f"  均线: {st.ma_alignment}/{st.ma_cohesion}; BOLL: {st.boll_state}; 曲率: {st.curvature_state}; TNR: {st.tnr_value:.3f}")
    if st.bi_state.get("available"):
        L.append(f"  笔状态(第91课): {st.bi_state.get('state')} {st.bi_state.get('state_zh')}")
    if st.zs_relation:
        L.append(f"  中枢关系(第20课): {st.zs_relation}")
    if st.zs_level_upgrade:
        L.append(f"  中枢延伸/升级(第33课): {st.zs_level_upgrade}")
    if st.same_level_decomposition.get("available"):
        sld = st.same_level_decomposition
        L.append(f"  同级别分解(第38-40课): {sld.get('current_rule', '-')}" + (f"；{sld['upgrade_hint']}" if sld.get("upgrade_hint") else ""))
    if st.divergence_evolution.get("available"):
        evo = st.divergence_evolution
        L.append(f"  背驰后演化(第29课): {evo.get('stage', '')}/{evo.get('evolution', '')} - {evo.get('detail', '')}")
    if st.zhongyin_state.get("active") or st.zhongyin_state.get("boll_hint"):
        zy = st.zhongyin_state
        L.append(
            f"  中阴阶段(第89/90/99课): {zy.get('stage', '-')}"
            + (f"/{zy.get('health')}" if zy.get("health") else "")
            + (f" - {zy['boll_hint']}" if zy.get("boll_hint") else "")
        )
    assoc = getattr(st, "associativity", None) or {}
    if not assoc:
        assoc = (st.multi_interpretation or {}).get("associativity") or {}
    L.extend(_assoc_text(assoc))
    L.append("")
    L.append("【三、机会】")
    L.append(f"  评分 {opp.score:.1f} ({opp.level_zh}) | {opp.primary_setup}")
    if opp.suggested_entry_zone is not None:
        L.append(
            f"  参考区 [{opp.suggested_entry_zone[0]:.2f}, {opp.suggested_entry_zone[1]:.2f}] 防守 {_n(opp.suggested_stop_loss)} "
            f"目标 {_n(opp.suggested_target)} 盈亏比 {_n(opp.risk_reward_ratio)}"
        )
    for s in opp.items[:8]:
        L.append(f"  - [{s.score:.0f}] {s.name} ({_DIRECTION_ZH.get(s.direction, s.direction)}, 距今{s.bars_ago}) {s.description}")
    L.append("")
    L.append("【四、风险】")
    L.append(f"  评分 {risk.score:.1f} ({risk.level_zh}) | {risk.primary_risk}")
    L.append(f"  失效位 {_n(risk.invalidation_price)} | 止损参考 {_n(risk.structural_stop_price)} | 重绘风险 {'是' if risk.has_repaint_risk else '否'}")
    for s in risk.items[:8]:
        L.append(f"  - [{s.score:.0f}] {s.name} ({_DIRECTION_ZH.get(s.direction, s.direction)}, 距今{s.bars_ago}) {s.description}")
    L.append("")
    if r.multi_level is not None:
        ml = r.multi_level
        L.append("【五、多级别联立】")
        L.append(ml.summary)
        if ml.composite_view:
            L.append(f"  综合: {ml.composite_view}")
        for snap in ml.per_level_snapshot:
            kstate = "完整" if snap.get("last_bar_complete", True) else "进行中"
            L.append(
                f"  - {snap['freq']}: {snap['bias_zh']} (net {snap['net_score']:+.1f}) {snap['regime_zh']} | {snap['pivot_zone_zh']} "
                f"| 当前笔{snap.get('current_leg', '-')} | 笔状态{snap.get('bi_state', '-')} | K线{kstate} | 机会{snap['opportunity_score']:.0f}/风险{snap['risk_score']:.0f} | 最新信号 {snap.get('fresh_signal', '-')}"
            )
        for c in ml.propagation_chain:
            trans = "是" if c.get("transmitted") is True else ("否" if c.get("transmitted") is False else "-")
            L.append(f"  传导 {c['from']}→{c['to']}: {trans} | {c['note']}")
        L.append(f"  逐级传导深度 {ml.transmission_depth} 级 | 小转大预警: {ml.small_to_large_warning}")
        for cons in ml.top_down_constraints:
            L.append(f"  约束 {cons['level']} ← {cons['constraint_from']}: {cons['text']}")
        for q in ml.qjt_confirmations:
            L.append(f"  区间套: {q}")
        for rel in ml.bi_state_relations:
            L.append(f"  笔状态表里 {rel['small']}→{rel['big']}: {rel['small_state']}/{rel['big_state']} {rel['relation']} - {rel['note']}")
        if ml.zhongyin_hint:
            L.append(f"  中阴提示: {ml.zhongyin_hint}")
        if r.parent_child is not None:
            pc = r.parent_child
            L.append(f"  【父级—次级递归】父级 {pc.parent_freq} / 次级 {pc.child_freq}")
            L.append(f"  {pc.summary}")
            L.append(f"  联动: {pc.linkage_status} | {pc.linkage_detail}")
            for b in pc.parent_bsps[:5]:
                cd = b.get("child_divergence") or {}
                cb = b.get("child_bsp")
                L.append(
                    f"    - 父级{b['label']}@{b['price']:.2f} ({b['dt']}) 次级别{cd.get('kind', '-')}"
                    + (f"(力度比{cd['rate']:.2f})" if cd.get("rate") is not None else "")
                    + (f" + 次级别{cb['label']}@{cb['price']:.2f}" if cb else "")
                    + f" → {b['status']}"
                )
            if pc.parent_pivot:
                L.append(f"  中枢递归: {pc.parent_pivot.get('note', '')}")
        if r.level_influence is not None:
            li = r.level_influence
            L.append(f"  【多级别父级—次级互相影响】{'→'.join(li.levels)}")
            L.append(f"  {li.composite}")
            for rel in li.pair_relations:
                L.append(f"    - {rel['parent_freq']}→{rel['child_freq']}: {rel['parent_constraint']} | {rel['mutual_state']}")
            if li.chain_status:
                L.append(f"    区间套链: {li.chain_status}")
            if li.small_to_large:
                L.append(f"    小转大: {li.small_to_large.get('detail', '-')}")
        L.append("")
    rec = getattr(r, "recursive", None) or {}
    if isinstance(rec, dict) and (rec.get("available") or rec.get("levels")):
        L.append("【递归构造链（第17/18课）】")
        if rec.get("summary"):
            L.append(f"  {rec['summary']}")
        for x in rec.get("ladder") or []:
            cov = x.get("coverage") or {}
            spl = x.get("splice") or {}
            L.append(
                f"  - {x.get('child_freq', '-')}→{x.get('parent_freq', '-')}: 覆盖{float(cov.get('recursive_ratio', 0.0) or 0.0) * 100:.1f}%"
                f"（{cov.get('recursive_bars', 0)}/{cov.get('bars_total', 0)}根），递归笔{spl.get('recursive_bis', 0)}"
                f"/前段回退{spl.get('prefix_bis', 0)}/尾段回退{spl.get('tail_bis', 0)}"
                f" → {x.get('bi_count', 0)}笔/{x.get('seg_count', 0)}段/{x.get('zs_count', 0)}中枢"
            )
        if rec.get("note"):
            L.append(f"  口径: {rec['note']}")
        L.append("")
    if r.decision_boundaries:
        L.append("【六、完全分类边界】")
        for b in r.decision_boundaries:
            L.append(f"  - {b}")
        L.append("")
    lr = r.lesson_rules or {}
    d30 = r.daily_from_30m or {}
    if lr or d30:
        L.append("【七、原文规则状态（第46/93/106/107/108课）】")
        ma = lr.get("ma_rotation") or {}
        if ma.get("available"):
            L.append(f"  第106课均线轮动: {ma.get('class_zh', '-')}（{ma.get('short_zh', '')}），锚定低点 {ma.get('anchor_date', '-')}")
        b10 = lr.get("bi_state_10") or {}
        if b10.get("available"):
            L.append(f"  第93课笔状态: {b10.get('state')} {b10.get('state_zh')} | {b10.get('signal', '')}({b10.get('signal_zh', '')})")
            if b10.get("text"):
                L.append(f"    {b10['text']}")
        tf = lr.get("trend_formation") or {}
        if tf.get("available"):
            L.append(f"  第107课趋势形成: 当前有效趋势 {tf.get('active_zh', '-')}")
            for key, name in (("uptrend", "向上"), ("downtrend", "下降")):
                t = tf.get(key) or {}
                if t.get("available"):
                    L.append(f"    - {name}：{t.get('status_zh', '-')}" + (f"（{t['ended_by']}）" if t.get("ended_by") else ""))
        bt = lr.get("bottom_top") or {}
        if bt.get("available"):
            L.append(f"  第108课底部/顶部构造: 观察重点 {bt.get('active_zh', '-')}（{bt.get('active_status_zh', '-')}）| {bt.get('active_signal_zh', '-')}")
            if bt.get("active_action"):
                L.append(f"    应对: {bt['active_action']}")
        if d30:
            if d30.get("available"):
                L.append(
                    f"  第46课每日30分钟分类: {d30.get('date', '-')} {d30.get('label', '-')}"
                    f"（{d30.get('bar_count', 0)}根30m，{'完整' if d30.get('complete') else '不完整'}）"
                )
            else:
                L.append(f"  第46课每日30分钟分类: 暂不可用（{d30.get('note', '无30分钟K线')}）")
        L.append("")
    if r.data_quality_warnings:
        L.append("【数据质量提示】")
        for w in r.data_quality_warnings:
            L.append(f"  - {w}")
    L.append("注：仅为纯K线缠论结构分析参考，不构成交易建议。")
    return "\n".join(L)
