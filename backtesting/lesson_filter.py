"""第 106/107/93 课规则的因果信号过滤（回测校正用，可选）。

回测校正流程（``.audit/bt_rule_study.py`` 信号级研究 → 组合级回测）发现：

- **第107课**：买点信号出现在「当前有效趋势为上升趋势（up）」时，两样本（dev 60 股 /
  holdout 120 股）20 日超额均为负（-1.15% / -3.79%），属于趋势形成后的追高买点；
  过滤掉这批信号属于第107课「趋势未扭转前持有、不预测」的纪律，而不是预测顶部。
- **第106课**：买点信号出现在均线轮动「第7类」（站上 89 日线但 144 日线仍压制，
  即 89日上/144日下）时，两样本 20 日超额均为负（-4.15% / -3.01%）；
  第106课强调 89/144 日长期均线是轮动与强弱的关键分界，长期均线未站上前的买点
  胜率与盈亏比都明显更差。
- **第93课**：买点信号落在当前笔状态 ``(1,0)``（顶分型构造中）时样本很少但两样本
  20 日超额均大幅为负（dev n=3 -10.18%，holdout n=11 -16.55%）；第93课指出
  ``(1,0)`` 是上涨笔可能结束的构造区，此时买入与结构方向冲突。

卖出侧规则（107 up 卖出、106 长期均线卖出等）在两样本间方向不一致，且本回测为
A 股多头单标的，卖出只用于平仓，不改变“是否开仓”，因此本模块**只过滤买点信号**，
卖点信号一律放行，避免引入样本外不稳定规则。

过滤严格因果：``signal_filter(eng, bsp, is_seg, bar_idx)`` 只在信号首次可见的
``signal_bar`` 收盘时、用当时已 finalize 的引擎状态构造 ``AnalysisContext`` 计算规则，
不使用任何未来数据。默认 ``mode=""`` 返回 ``None``，不改变既有回测结果。

用法::

    from backtesting.lesson_filter import build_lesson_filter, parse_lesson_filter

    fn = build_lesson_filter("107+106")   # 或 "all" / "93"
    events, stats, eng = replay_causal_signals(bars, signal_filter=fn)
"""
from __future__ import annotations

from typing import Any, Callable, Dict, Optional, Tuple

from chan_fusion.analyzers import lesson_rules as lesson_rules
from chan_fusion.analyzers.context import AnalysisContext

#: 支持的过滤规则编号（与 108 课原文课号一致）
LESSON_FILTERS: Tuple[str, ...] = ("107", "106", "93")

#: 各规则的人类可读说明（用于报告/CLI）
FILTER_DESCRIPTIONS: Dict[str, str] = {
    "107": "第107课：当前有效趋势为上升趋势(up)时，不再追买买点信号",
    "106": "第106课：均线轮动第7类（站上89日线但144日线仍压制）时，不买买点信号",
    "93": "第93课：当前笔状态为 (1,0)（顶分型构造中）时，不买买点信号",
}

#: 组合别名
_ALIASES: Dict[str, Tuple[str, ...]] = {
    "all": ("107", "106", "93"),
    "none": (),
    "off": (),
    "": (),
}

_SEPARATORS = ("+", ",", "，", "/", "|", " ")


def parse_lesson_filter(mode: str) -> Tuple[str, ...]:
    """把 ``--lesson-filter`` 文本解析为规则编号元组（保持去重后的稳定顺序）。

    - ``""`` / ``"none"`` / ``"off"`` → 空元组（不过滤）
    - ``"all"`` → ``("107", "106", "93")``
    - ``"107+106"``、``"107,106"``、``"107 106"`` 等 → 对应规则
    - 未知编号抛出 ``ValueError``，避免静默失效。
    """
    text = str(mode or "").strip().lower()
    if text in _ALIASES:
        return _ALIASES[text]
    tokens = [t for t in map(str.strip, _split_mode(text)) if t]
    if not tokens:
        return ()
    out = []
    for token in tokens:
        if token in _ALIASES:
            for item in _ALIASES[token]:
                if item not in out:
                    out.append(item)
            continue
        if token not in LESSON_FILTERS:
            raise ValueError(
                f"未知的第108课过滤规则: {token!r}；可选: {', '.join(LESSON_FILTERS)}、all、none"
            )
        if token not in out:
            out.append(token)
    return tuple(out)


def _split_mode(text: str):
    parts = [text]
    for sep in _SEPARATORS:
        nxt = []
        for p in parts:
            nxt.extend(p.split(sep))
        parts = nxt
    return parts


def _filter_key(bsp: Any, is_seg: bool) -> Tuple[Any, ...]:
    """买卖点身份键：同一买卖点在后续 bar 重复可见时视为同一信号（与 signals._bsp_key 同构）。"""
    line = getattr(bsp, "line", None)
    raw_bar = getattr(bsp, "raw_bar", None)
    return (
        bool(is_seg),
        int(getattr(line, "idx", -1)),
        int(getattr(raw_bar, "idx", -1)),
        tuple(getattr(t, "value", str(t)) for t in getattr(bsp, "types", ())),
        round(float(getattr(bsp, "price", 0.0) or 0.0), 3),
        bool(getattr(bsp, "is_buy", False)),
    )


def describe_lesson_filter(mode: str) -> str:
    """返回过滤配置的中文说明；未启用时返回空字符串。"""
    tokens = parse_lesson_filter(mode)
    if not tokens:
        return ""
    return "；".join(FILTER_DESCRIPTIONS[t] for t in tokens)


def build_lesson_filter(
    mode: str = "",
) -> Optional[Callable[[Any, Any, bool, int], bool]]:
    """构建因果信号过滤函数；``mode`` 为空时返回 ``None``（保持既有行为不变）。

    返回的 ``signal_filter(eng, bsp, is_seg, bar_idx) -> bool``：
    - 卖点信号（``not bsp.is_buy``）一律返回 ``True``；
    - 买点信号按启用的规则逐条检查，任一规则命中即返回 ``False``，并把该买卖点记入
      ``blocked``：同一买卖点后续 bar 重复可见时持续返回 ``False``（**硬丢弃**，而不是
      延迟到下一根 K 线再发）。这一点对第93课尤其重要——``(1,0)`` 状态通常一两根 K 线
      内就切换，若只做“当根不满足则延后”，信号只会被推迟 1 根而不是被过滤；
    - 过滤函数带 ``_lesson_mode`` 属性（规范化后的 ``"107+106"``），便于回测缓存区分。

    同一 ``bar_idx`` 内多个买卖点共享一次 ``AnalysisContext`` 与规则计算（规则只依赖
    当下已 finalize 的引擎状态）；``bar_idx`` 变化时重建，保证严格因果。
    """
    tokens = parse_lesson_filter(mode)
    if not tokens:
        return None
    state: Dict[str, Any] = {"bar": -1, "ctx": None, "ma": None, "tf": None, "b10": None}
    blocked: set = set()

    def _filter(eng: Any, bsp: Any, is_seg: bool, bar_idx: int) -> bool:
        if not bool(getattr(bsp, "is_buy", False)):
            return True
        key = _filter_key(bsp, is_seg)
        if key in blocked:
            return False
        if state["bar"] != int(bar_idx) or state["ctx"] is None:
            state["bar"] = int(bar_idx)
            state["ctx"] = AnalysisContext(eng)
            state["ma"] = None
            state["tf"] = None
            state["b10"] = None
        ctx = state["ctx"]
        for token in tokens:
            if token == "107":
                if state["tf"] is None:
                    state["tf"] = lesson_rules.classify_trend_formation(ctx)
                if str(state["tf"].get("active", "")) == "up":
                    blocked.add(key)
                    return False
            elif token == "106":
                if state["ma"] is None:
                    state["ma"] = lesson_rules.classify_ma_rotation(ctx)
                if int(state["ma"].get("class", 0) or 0) == 7:
                    blocked.add(key)
                    return False
            elif token == "93":
                if state["b10"] is None:
                    state["b10"] = lesson_rules.classify_bi_state_10(ctx)
                if str(state["b10"].get("state", "")) == "(1,0)":
                    blocked.add(key)
                    return False
        return True

    _filter._lesson_mode = "+".join(tokens)  # type: ignore[attr-defined]
    _filter._lesson_tokens = tokens  # type: ignore[attr-defined]
    return _filter


__all__ = [
    "FILTER_DESCRIPTIONS",
    "LESSON_FILTERS",
    "build_lesson_filter",
    "describe_lesson_filter",
    "parse_lesson_filter",
]
