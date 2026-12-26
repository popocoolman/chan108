from __future__ import annotations

from dataclasses import replace
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import pandas as pd

from ..config import ChanConfig
from ..core.data_quality import check_kline_quality
from ..core.engine import ChanEngine
from ..core.enums import Freq, SignalCategory, child_freq_for
from ..core.models import AnalysisReport, IndicatorSnapshot, RawBar, SignalItem
from ..core.resampler import resample_bars
from ..loaders import dataframe_to_bars, standardize_dataframe
from .context import AnalysisContext
from .lesson_rules import build_lesson_rules, classify_daily_from_30m
from .level_influence import build_level_influence
from .multi_level import build_multi_level_report
from .opportunity import build_opportunity_report
from .parent_child import build_parent_child_report
from .position import build_position_report
from .recursive import build_recursive_chain, build_recursive_level, build_recursive_report
from .risk import build_risk_report
from .scoring import build_decision_boundaries, compute_bias, confidence_note
from .signals import collect_signals
from .structure import build_type_report

_MIN_BARS_PER_LEVEL = 40

# 1m/5m/15m/30m/60m/日线 六级联立阶梯
_INTRADAY_LADDER: Sequence[Freq] = (Freq.M1, Freq.M5, Freq.M15, Freq.M30, Freq.M60, Freq.D)


def _default_levels(f: Freq) -> List[Freq]:
    """Default multi-level ladder: intraday uses 1m/5m/15m/30m/60m/1d (from base up)."""
    if f < Freq.D:
        return [x for x in _INTRADAY_LADDER if x.seconds >= f.seconds]
    if f == Freq.D:
        return [Freq.D, Freq.W, Freq.M]
    if f == Freq.W:
        return [Freq.W, Freq.M]
    return [f]


def _normalize_extra_bars(extra: Optional[Mapping[Freq | str, Sequence[RawBar]]]) -> Dict[Freq, List[RawBar]]:
    """Clone externally supplied level bars (e.g. real daily bars) into fresh RawBars."""
    out: Dict[Freq, List[RawBar]] = {}
    if not extra:
        return out
    for key, bars in extra.items():
        tf = Freq.parse(key)
        out[tf] = [replace(b, idx=0, freq=tf, ind=IndicatorSnapshot(), merged_idx=-1, parent_bar=None, child_bars=[]) for b in bars]
    return out


def _bars_same(a: Sequence[RawBar], b: Sequence[RawBar]) -> bool:
    """判断两组K线是否同一段（根数、首尾时间一致即可，用于避免重复构建引擎）。"""
    if len(a) != len(b) or not a:
        return False
    return a[0].dt == b[0].dt and a[-1].dt == b[-1].dt


def _data_risk_signals(ctx: AnalysisContext, data_quality: Optional[Dict[str, Any]]) -> List[SignalItem]:
    out: List[SignalItem] = []
    if ctx.bar_count < 120:
        out.append(
            SignalItem(
                code="data_insufficient_bars",
                name="K线样本不足",
                category=SignalCategory.DATA_RISK,
                direction="warning",
                score=52.0,
                confidence="warning",
                description=f"当前仅{ctx.bar_count}根K线(<120)，笔/线段/中枢结构可能不完整",
                source_repo="fused",
                bars_ago=0,
            )
        )
    if not data_quality:
        return out
    issues = data_quality.get("issues", {}) or {}
    inactive = issues.get("inactive_warning")
    if inactive:
        out.append(
            SignalItem(
                code="data_inactive",
                name="流动性/活跃度偏低",
                category=SignalCategory.DATA_RISK,
                direction="warning",
                score=60.0,
                confidence="warning",
                description=str(inactive),
                source_repo="chan.py+czsc",
                bars_ago=0,
            )
        )
    ext = int(issues.get("extreme_moves", 0) or 0)
    if ext > 0:
        out.append(
            SignalItem(
                code="data_extreme_moves",
                name="异常波动K线",
                category=SignalCategory.DATA_RISK,
                direction="warning",
                score=55.0,
                confidence="warning",
                description=f"存在{ext}根单根涨跌幅超过阈值的K线，需确认是否复权/异常数据",
                source_repo="czsc",
                bars_ago=0,
            )
        )
    bad = int(issues.get("price_issues", 0) or 0) + int(issues.get("missing_values", 0) or 0)
    if bad > 0:
        out.append(
            SignalItem(
                code="data_price_issues",
                name="K线数据异常",
                category=SignalCategory.DATA_RISK,
                direction="warning",
                score=65.0,
                confidence="warning",
                description=f"存在{bad}根价格异常或缺失K线，分析结论可靠性下降",
                source_repo="czsc",
                bars_ago=0,
            )
        )
    return out


class StockAnalyzer:
    """个股纯K线缠论分析器：位置 / 类型 / 机会 / 风险 四维融合分析。

    Structure engine is fused from chan.py (inclusion, FX, Bi, Seg, ZS, BSP)
    and quantitative signals from czsc (power metrics, patterns, decisions,
    volume-price, indicators, multi-level resonance).
    """

    def __init__(
        self,
        config: Optional[ChanConfig] = None,
        config_overrides: Optional[Dict[str, object]] = None,
    ) -> None:
        if config is not None:
            self.config = config
        else:
            self.config = ChanConfig.from_dict(config_overrides)

    # ---- single level ----

    def _analyze_single(self, ctx: AnalysisContext, data_quality: Optional[Dict[str, Any]] = None) -> AnalysisReport:
        signals = collect_signals(ctx)
        signals.extend(_data_risk_signals(ctx, data_quality))

        structure = build_type_report(ctx)
        position = build_position_report(ctx)
        risk = build_risk_report(ctx, signals, structure.regime)
        opportunity = build_opportunity_report(ctx, signals, structure.regime)
        bias, net_score = compute_bias(opportunity, risk)
        conf = confidence_note(ctx, structure)
        boundaries = build_decision_boundaries(ctx, position, structure, opportunity, risk)

        dq_warnings: List[str] = []
        if data_quality:
            dq_warnings.extend(str(w) for w in data_quality.get("warnings", []) or [])
        if ctx.bar_count < 120:
            dq_warnings.append(f"K线样本仅{ctx.bar_count}根(<120)，结构结论置信度受限")

        counts = ctx.element_counts()
        try:
            lesson_rules = build_lesson_rules(ctx)
        except Exception:  # 原文规则为增强项，单条规则异常不得拖垮主分析
            lesson_rules = {}
        raw_summary = (
            f"{ctx.symbol} {ctx.freq.label} @{ctx.as_of} 收{ctx.close:.2f}："
            f"{bias.zh}(net {net_score:+.1f})；位置:{position.pivot_zone_zh}；"
            f"类型:{structure.regime_zh}；机会:{opportunity.score:.0f}({opportunity.level_zh})；"
            f"风险:{risk.score:.0f}({risk.level_zh})"
        )
        return AnalysisReport(
            symbol=ctx.symbol or "UNKNOWN",
            freq=ctx.freq.label,
            as_of=ctx.as_of,
            bar_count=ctx.bar_count,
            current_price=ctx.close,
            bias=bias,
            bias_zh=bias.zh,
            net_score=net_score,
            confidence_note=conf,
            position=position,
            structure_type=structure,
            opportunities=opportunity,
            risks=risk,
            decision_boundaries=boundaries,
            data_quality_warnings=dq_warnings,
            element_counts=counts,
            raw_summary=raw_summary,
            lesson_rules=lesson_rules,
        )

    # ---- public API ----

    def analyze_context(
        self,
        ctx: AnalysisContext,
        data_quality: Optional[Dict[str, Any]] = None,
    ) -> AnalysisReport:
        """分析已构建好的 AnalysisContext（避免重复运行结构引擎）。"""
        return self._analyze_single(ctx, data_quality)

    def analyze(
        self,
        bars: Iterable[RawBar],
        symbol: str = "",
        freq: Freq | str = Freq.D,
        multi_level: bool = False,
        levels: Optional[Sequence[Freq | str]] = None,
        data_quality: Optional[Dict[str, Any]] = None,
        extra_level_bars: Optional[Mapping[Freq | str, Sequence[RawBar]]] = None,
        parent_child_bars: Optional[Mapping[Freq | str, Sequence[RawBar]]] = None,
        full_level_bars: Optional[Mapping[Freq | str, Sequence[RawBar]]] = None,
    ) -> AnalysisReport:
        """Analyze one stock at ``freq``; optionally run joint multi-level analysis.

        ``extra_level_bars`` supplies real higher-level bars (e.g. long-history
        daily bars from local TDX) for levels that should not be resampled from
        a short base series (e.g. 1m data only covers a few weeks).
        ``parent_child_bars`` supplies real lower-level bars (e.g. 30m child bars
        for a daily parent) used to build the 父级—次级递归 report.
        ``full_level_bars`` supplies real bars of every ladder level (full
        history where available, e.g. 1m 90d / 5m 2y / 30m 2y / daily 19y /
        weekly 19y / monthly 19y).  They are used to construct parent-level
        bi/seg/zs recursively from the child level's segments (次级别线段→父级笔),
        and the base level's recursive structure is limited to the child's
        coverage window (older parent bars fall back to independent parent bis,
        explicitly marked in ``report.recursive``).
        """
        f = Freq.parse(freq)
        bar_list = list(bars)
        if not bar_list:
            raise ValueError("K线数据为空，无法进行缠论分析")
        engine = ChanEngine(config=self.config, symbol=symbol, freq=f).run(bar_list)
        sym = symbol or getattr(engine, "symbol", "") or ""

        grandparent_ctx: Optional[AnalysisContext] = None
        grandparent_report: Optional[AnalysisReport] = None
        base_error: Optional[str] = None

        # ---- 一级数据准备：次级别/高级别真实K线（全历史用于递归构造） ----
        child_extra = _normalize_extra_bars(parent_child_bars)
        full_norm = _normalize_extra_bars(full_level_bars)

        # 次级别：优先 full_level_bars（全历史），其次旧接口 parent_child_bars
        lower_bars: Dict[Freq, List[RawBar]] = {}
        for tf, lbars in full_norm.items():
            if tf.seconds < f.seconds and len(lbars) >= _MIN_BARS_PER_LEVEL:
                lower_bars[tf] = lbars
        for tf, lbars in child_extra.items():
            if tf.seconds < f.seconds and len(lbars) >= _MIN_BARS_PER_LEVEL and tf not in lower_bars:
                lower_bars[tf] = lbars
        lower_engines: Dict[Freq, ChanEngine] = {}
        for tf in sorted(lower_bars, key=lambda x: x.seconds):
            lower_engines[tf] = ChanEngine(config=self.config, symbol=sym, freq=tf).run(lower_bars[tf])

        # 高级别：真实K线（extra_level_bars / full_level_bars）优先，否则逐级重采样
        extra = _normalize_extra_bars(extra_level_bars)
        target_levels: List[Freq] = []
        higher_specs: Dict[Freq, Dict[str, Any]] = {}
        prev_bars = engine.raw_bars
        prev_label = f.label
        if multi_level:
            target_levels = sorted(
                [Freq.parse(x) for x in levels] if levels else _default_levels(f),
                key=lambda x: x.seconds,
            )
            for tf in target_levels:
                if tf.seconds <= f.seconds:
                    continue
                if tf in extra and len(extra[tf]) >= _MIN_BARS_PER_LEVEL:
                    rbars = extra[tf]
                    complete = True
                    source = "external"
                elif tf in full_norm and len(full_norm[tf]) >= _MIN_BARS_PER_LEVEL:
                    rbars = full_norm[tf]
                    complete = True
                    source = "tdx-full"
                else:
                    # 逐级合成：1m→5m→15m→30m→60m→1d；保留进行中的大级别K线以体现小级别影响
                    try:
                        rbars = resample_bars(prev_bars, tf, market=self.config.market, drop_unfinished=False)
                    except ValueError:
                        continue
                    if not rbars:
                        continue
                    try:
                        done = resample_bars(prev_bars, tf, market=self.config.market, drop_unfinished=True)
                    except ValueError:
                        done = []
                    complete = bool(done) and done[-1].dt == rbars[-1].dt
                    source = f"{prev_label}→{tf.label}"
                if len(rbars) < _MIN_BARS_PER_LEVEL:
                    continue
                higher_specs[tf] = {"bars": rbars, "complete": complete, "source": source}
                prev_bars = rbars
                prev_label = tf.label

        # ---- 全历史引擎：从最低级别向上递归构造（次级别线段→父级笔→父级线段→中枢/买卖点） ----
        full_engines: Dict[Freq, ChanEngine] = {}
        full_engines.update(lower_engines)
        for tf, spec in higher_specs.items():
            full_engines[tf] = ChanEngine(config=self.config, symbol=sym, freq=tf).run(spec["bars"])
        full_engines[f] = engine
        # 显式传入的 extra_level_bars（如 --daily-tdx 本地日线）优先于 pytdx 全量
        full_src: Dict[Freq, List[RawBar]] = dict(full_norm)
        full_src.update({tf: b for tf, b in extra.items() if len(b) >= _MIN_BARS_PER_LEVEL})
        for tf, fb in full_src.items():
            if len(fb) < _MIN_BARS_PER_LEVEL:
                continue
            if tf in full_engines and _bars_same(full_engines[tf].raw_bars, fb):
                continue
            if tf == f and len(fb) <= len(engine.raw_bars):
                continue
            full_engines[tf] = ChanEngine(config=self.config, symbol=sym, freq=tf).run(fb)

        chain = build_recursive_chain(full_engines, config=self.config)

        # 基础级别递归：若提供更长历史，用全历史上级链构造（600根窗口只取递归覆盖段）；
        # 否则直接使用链中该级别（如无更长历史时同一批K线构造的结果）。
        child_freq = child_freq_for(f)
        base_level = None
        if child_freq is not None and child_freq in full_engines:
            child_engine = chain.levels[child_freq].engine if child_freq in chain.levels else full_engines[child_freq]
            if full_engines.get(f) is not engine:
                try:
                    base_level = build_recursive_level(engine, child_engine, config=self.config)
                except Exception as exc:  # 递归构造为增强项：失败回退独立构造，不拖垮主分析
                    base_error = f"{type(exc).__name__}: {exc}"
                    base_level = None
            else:
                base_level = chain.levels.get(f)
        if base_level is None and f in chain.levels:
            base_level = chain.levels[f]
        ctx = base_level.ctx if base_level is not None else AnalysisContext(engine, self.config, symbol, f)
        report = self._analyze_single(ctx, data_quality)

        # ---- 各级别条目：递归级别优先，缺失时回退独立构造 ----
        level_meta: Dict[str, Dict[str, Any]] = {
            ctx.freq.label: {
                "last_bar_complete": True,
                "source": (base_level.info.get("source", f"recursive-{f.label}") if base_level is not None else "base"),
                "recursive": bool(base_level is not None and base_level.info.get("recursive")),
                "coverage": (base_level.info.get("coverage") if base_level is not None else None),
            }
        }
        lower_entries: Dict[Freq, Tuple[AnalysisReport, AnalysisContext]] = {}
        for tf in sorted(lower_engines, key=lambda x: x.seconds):
            lv = chain.levels.get(tf)
            if lv is not None:
                c_ctx = lv.ctx
                c_report = self._analyze_single(c_ctx)
                meta = {
                    "last_bar_complete": True,
                    "source": lv.info.get("source", f"recursive-{tf.label}"),
                    "recursive": True,
                    "coverage": lv.info.get("coverage"),
                    "splice": {
                        "recursive_bis": lv.info.get("splice", {}).get("recursive_bis", 0),
                        "prefix_bis": lv.info.get("splice", {}).get("prefix_bis", 0),
                        "tail_bis": lv.info.get("splice", {}).get("tail_bis", 0),
                    },
                }
            else:
                c_ctx = AnalysisContext(lower_engines[tf], self.config, ctx.symbol, tf)
                c_report = self._analyze_single(c_ctx)
                meta = {"last_bar_complete": True, "source": f"external-{tf.label}", "recursive": False}
            lower_entries[tf] = (c_report, c_ctx)
            level_meta[tf.label] = meta

        higher_entries: List[Tuple[AnalysisReport, AnalysisContext]] = []
        for tf in sorted(higher_specs, key=lambda x: x.seconds):
            spec = higher_specs[tf]
            lv = chain.levels.get(tf)
            if lv is not None:
                t_ctx = lv.ctx
                t_report = self._analyze_single(t_ctx)
                meta = {
                    "last_bar_complete": bool(spec.get("complete", True)),
                    "source": lv.info.get("source", f"recursive-{tf.label}"),
                    "recursive": True,
                    "coverage": lv.info.get("coverage"),
                    "splice": {
                        "recursive_bis": lv.info.get("splice", {}).get("recursive_bis", 0),
                        "prefix_bis": lv.info.get("splice", {}).get("prefix_bis", 0),
                        "tail_bis": lv.info.get("splice", {}).get("tail_bis", 0),
                    },
                }
            else:
                t_engine = full_engines.get(tf)
                if t_engine is None:
                    continue
                t_ctx = AnalysisContext(t_engine, self.config, ctx.symbol, tf)
                t_report = self._analyze_single(t_ctx)
                meta = {
                    "last_bar_complete": bool(spec.get("complete", True)),
                    "source": spec.get("source", f"resample-{tf.label}"),
                    "recursive": False,
                }
            higher_entries.append((t_report, t_ctx))
            level_meta[tf.label] = meta
            # 记录多级别链中的上一级（如日线→周线；分钟基础周期→其高一档），用于父级—次级递归链
            if grandparent_ctx is None and tf.seconds > f.seconds:
                grandparent_ctx, grandparent_report = t_ctx, t_report

        entries: List[Tuple[AnalysisReport, AnalysisContext]] = (
            [lower_entries[tf] for tf in sorted(lower_entries, key=lambda x: x.seconds)]
            + [(report, ctx)]
            + higher_entries
        )
        # 第46课：每日走势分类（优先真实 30m；分钟基础周期可由更小级别重采样；日线无30m则不可用）
        try:
            m30_bars = None
            for _r, c in entries:
                if c.freq == Freq.M30:
                    m30_bars = c.raw_bars
                    break
            if m30_bars is None and f.seconds < Freq.M30.seconds:
                m30_bars = resample_bars(engine.raw_bars, Freq.M30, market=self.config.market, drop_unfinished=False)
            if m30_bars:
                report.daily_from_30m = classify_daily_from_30m(m30_bars)
            else:
                report.daily_from_30m = {
                    "available": False,
                    "label": "数据不足",
                    "note": "第46课：当前分析未提供30分钟K线（日线请加 --multi-level 或通过web加载30m）",
                }
        except Exception:
            report.daily_from_30m = {"available": False, "label": "数据不足", "note": "第46课分类计算失败"}
        if multi_level and len(entries) > 1:
            report.multi_level = build_multi_level_report(entries, level_meta)

        # 多级别父级—次级互相影响（1m→5m→15m→30m→60m→日线）
        if len(entries) > 1:
            focus = f
            if f < Freq.D and any(c.freq == Freq.D for _r, c in entries):
                focus = Freq.D
            li_entries = entries
            if f <= Freq.D:
                # 日线及以下：只保留六级别（1m/5m/15m/30m/60m/日线），避免把由日线重采样的周/月线混入父子递归
                six = [e for e in entries if e[1].freq <= Freq.D]
                if len(six) >= 2:
                    li_entries = six
            li = build_level_influence(li_entries, focus_freq=focus)
            report.level_influence = li
            if li.items:
                self._apply_extra_signals(report, ctx, data_quality, li.items)

        # 标准父级—次级递归报告：优先 日线→30分钟（第61/89课示例），否则取最近的次级别
        if lower_entries:
            preferred = child_freq_for(f)
            cf = preferred if preferred in lower_entries else max(lower_entries, key=lambda x: x.seconds)
            c_report, c_ctx = lower_entries[cf]
            report.parent_child = build_parent_child_report(
                ctx,
                c_ctx,
                report,
                c_report,
                grandparent_ctx=grandparent_ctx,
                grandparent_report=grandparent_report,
            )

        # 递归构造链报告（次级别线段→父级笔/线段/中枢/买卖点；含覆盖口径与回退说明）
        recursive_report = build_recursive_report(
            chain,
            base_level=base_level,
            base_freq=None if base_error else f,
            base_engine=base_level.engine if base_level is not None else engine,
        )
        if base_error:
            recursive_report["base"] = None
            recursive_report["base_error"] = base_error
            note = str(recursive_report.get("note", "") or "")
            recursive_report["note"] = (note + f"；基础级别递归构造失败，已回退独立构造：{base_error}").strip("；")
        report.recursive = recursive_report
        return report

    def _apply_extra_signals(
        self,
        report: AnalysisReport,
        ctx: AnalysisContext,
        data_quality: Optional[Dict[str, Any]],
        extra_items: Sequence[SignalItem],
    ) -> None:
        """将父级—次级互相影响产生的信号并入机会/风险/倾向评分（保持同源对称评分）。"""
        signals = collect_signals(ctx)
        signals.extend(_data_risk_signals(ctx, data_quality))
        signals.extend(extra_items)
        risk = build_risk_report(ctx, signals, report.structure_type.regime)
        opportunity = build_opportunity_report(ctx, signals, report.structure_type.regime)
        bias, net = compute_bias(opportunity, risk)
        report.risks = risk
        report.opportunities = opportunity
        report.bias = bias
        report.bias_zh = bias.zh
        report.net_score = net
        report.decision_boundaries = build_decision_boundaries(
            ctx, report.position, report.structure_type, opportunity, risk
        )
        report.raw_summary = (
            f"{ctx.symbol} {ctx.freq.label} @{ctx.as_of} 收{ctx.close:.2f}："
            f"{bias.zh}(net {net:+.1f})；位置:{report.position.pivot_zone_zh}；"
            f"类型:{report.structure_type.regime_zh}；机会:{opportunity.score:.0f}({opportunity.level_zh})；"
            f"风险:{risk.score:.0f}({risk.level_zh})"
        )

    def analyze_df(
        self,
        df: pd.DataFrame,
        symbol: str = "",
        freq: Freq | str = Freq.D,
        multi_level: bool = False,
        levels: Optional[Sequence[Freq | str]] = None,
        check_quality: bool = True,
        extra_level_bars: Optional[Mapping[Freq | str, Sequence[RawBar]]] = None,
        parent_child_bars: Optional[Mapping[Freq | str, Sequence[RawBar]]] = None,
        full_level_bars: Optional[Mapping[Freq | str, Sequence[RawBar]]] = None,
    ) -> AnalysisReport:
        f = Freq.parse(freq)
        std = standardize_dataframe(df, symbol=symbol)
        bars = dataframe_to_bars(std, freq=f, symbol=symbol)
        dq = check_kline_quality(std) if check_quality else None
        return self.analyze(
            bars,
            symbol=symbol or (str(std["symbol"].iloc[0]) if not std.empty else ""),
            freq=f,
            multi_level=multi_level,
            levels=levels,
            data_quality=dq,
            extra_level_bars=extra_level_bars,
            parent_child_bars=parent_child_bars,
            full_level_bars=full_level_bars,
        )
