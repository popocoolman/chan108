"""Core Chanlun structure engine (lazy re-exports to avoid config import cycles)."""

from __future__ import annotations

import importlib
from typing import Any

_EXPORTS = {
    "ChanEngine": ".engine",
    "align_parent_child_bars": ".engine",
    "BiasStance": ".enums",
    "BiFxCheck": ".enums",
    "BspType": ".enums",
    "Direction": ".enums",
    "Freq": ".enums",
    "FxPower": ".enums",
    "FxType": ".enums",
    "KlineDir": ".enums",
    "Market": ".enums",
    "PowerAlgo": ".enums",
    "RiskLevel": ".enums",
    "SegAlgo": ".enums",
    "SegType": ".enums",
    "SignalCategory": ".enums",
    "TrendRegime": ".enums",
    "ZsAlgo": ".enums",
    "AnalysisReport": ".models",
    "Bi": ".models",
    "BSPoint": ".models",
    "FX": ".models",
    "GapInfo": ".models",
    "MergedBar": ".models",
    "MultiLevelReport": ".models",
    "OpportunityReport": ".models",
    "PositionReport": ".models",
    "RawBar": ".models",
    "RiskReport": ".models",
    "Seg": ".models",
    "SignalItem": ".models",
    "TypeReport": ".models",
    "UnfinishedBi": ".models",
    "ZS": ".models",
}


def __getattr__(name: str) -> Any:
    mod_name = _EXPORTS.get(name)
    if mod_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod = importlib.import_module(mod_name, __name__)
    return getattr(mod, name)


__all__ = list(_EXPORTS)
