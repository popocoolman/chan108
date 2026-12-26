"""缠论买卖点历史回测与盈亏评估。

本包复用 quant_system 的 Rust 回测撮合内核（vendor 在 ``backtesting/qfnative``），
并用 chan_fusion 的因果结构回放生成缠论买卖点信号，评估 108 课实现的实际盈亏表现。
仅用于历史结构验证，不构成投资建议。
"""

from .engine import BacktestConfig, BacktestResult, run_backtest
from .evaluate import (
    TYPE_CATEGORY_ORDER,
    aggregate_results,
    compute_event_study,
    evaluate_type_trades,
    merge_type_stats,
)
from .report import render_markdown
from .signals import SignalEvent, replay_causal_signals

__all__ = [
    "BacktestConfig",
    "BacktestResult",
    "SignalEvent",
    "TYPE_CATEGORY_ORDER",
    "aggregate_results",
    "compute_event_study",
    "evaluate_type_trades",
    "merge_type_stats",
    "render_markdown",
    "replay_causal_signals",
    "run_backtest",
]
