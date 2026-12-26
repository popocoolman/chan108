from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
import webbrowser
from datetime import datetime
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, unquote, urlparse

# 允许从项目根目录之外直接运行: python web/server.py
WEB_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = WEB_DIR.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from chan_fusion import (  # noqa: E402
    ChanEngine,
    Freq,
    StockAnalyzer,
    dataframe_to_bars,
    load_csv,
    load_tdx_day,
    load_tdx_minute,
)
from chan_fusion.analyzers.context import AnalysisContext  # noqa: E402
from chan_fusion.analyzers.lesson_rules import classify_daily_from_30m  # noqa: E402
from chan_fusion.analyzers.level_influence import build_level_influence  # noqa: E402
from chan_fusion.analyzers.parent_child import build_parent_child_report  # noqa: E402
from chan_fusion.core.enums import FxType, Market, is_child_freq  # noqa: E402
from chan_fusion.core.resampler import resample_bars  # noqa: E402
from chan_fusion.core.time_utils import format_dt, to_dict_safe  # noqa: E402
from chan_fusion.loaders import _resolve_tdx_market, list_tdx_day_files  # noqa: E402
from chan_fusion.pytdx_loader import (  # noqa: E402
    child_freq_for,
    fetch_many_pytdx_bars,
    fetch_pytdx_bars,
)

FIXTURE_1M = PROJECT_ROOT / "tests" / "data" / "sh600519_1m.csv"
MAX_BARS = 1600


def _fmt_dt(dt: datetime, daily: bool) -> str:
    return format_dt(dt, daily)


def _load_symbol_list() -> List[str]:
    try:
        return [p.stem for p in list_tdx_day_files()]
    except Exception:
        return []


@lru_cache(maxsize=1)
def _all_symbols() -> List[str]:
    return _load_symbol_list()


def _normalize_symbol(symbol: str) -> str:
    text = str(symbol or "").strip().lower()
    try:
        market, digits = _resolve_tdx_market(text)
        return f"{market}{digits}"
    except Exception:
        return text


_SYMBOL_ROUTE_RE = re.compile(
    r"^(?:(?:sz|sh|bj)\d{6}|\d{6}(?:\.(?:sz|sh|bj))?)$", re.IGNORECASE
)


def _symbol_from_path(route: str) -> str:
    """解析个股直达路径，支持 /002565、/sz002565、/600519.SH、/stock/002565（含尾斜杠）。

    返回小写代码文本；非个股路径返回空串。市场前缀归一化仍由 _normalize_symbol 负责。
    """
    parts = [p for p in str(route or "").split("/") if p]
    if len(parts) == 2 and parts[0].lower() in ("stock", "s", "quote"):
        parts = parts[1:]
    if len(parts) != 1:
        return ""
    text = unquote(parts[0]).strip().lower()
    if not _SYMBOL_ROUTE_RE.match(text):
        return ""
    return text


def _load_bars(
    symbol: str,
    freq: Freq,
    last: int,
    full: bool = False,
    refresh: bool = False,
) -> tuple[List[Any], str, str]:
    """Return (bars, canonical_symbol, source_label). 优先 pytdx 真实联网行情，失败回退本地。

    full=True 时尽量取该周期全部可得历史（pytdx 全量翻页 / 本地 6000 日线、60000 分钟），
    不按 last 截断；last 仅在 full=False 时生效。
    refresh=True 时跳过 pytdx 15 秒缓存强制联网取最新 K 线（默认 False 保持旧行为）。
    """
    sym = _normalize_symbol(symbol)
    pytdx_err: Optional[Exception] = None
    # 1) pytdx 联网真实行情（用户指定数据源）
    try:
        df = fetch_pytdx_bars(sym, freq=freq, last_n=0 if full else last, full=full, use_cache=not refresh)
        canonical = str(df["symbol"].iloc[0]) if "symbol" in df.columns and not df.empty else sym
        bars = dataframe_to_bars(df, freq=freq, symbol=canonical)
        if bars:
            return bars, canonical, f"pytdx {freq.label}" + ("（全量）" if full else "")
    except Exception as exc:
        pytdx_err = exc

    # 2) 回退：本地通达信日线 / 分钟 / 真实 1 分钟快照
    if freq in (Freq.D, Freq.W, Freq.M):
        mult = 1 if freq == Freq.D else (8 if freq == Freq.W else 30)
        need = 6000 if full else min(6000, max(last * mult + 60, 300))
        df = load_tdx_day(sym, last_n=need)
        canonical = str(df["symbol"].iloc[0]) if "symbol" in df.columns and not df.empty else sym
        daily = dataframe_to_bars(df, freq=Freq.D, symbol=canonical)
        if freq == Freq.D:
            bars = daily if full else daily[-last:]
            source = "本地通达信日线(pytdx不可用回退)" + ("（全量）" if full else "")
        else:
            res = resample_bars(daily, freq, market=Market.ASHARE, drop_unfinished=False)
            bars = res if full else res[-last:]
            source = f"本地通达信日线→{freq.label}" + ("（全量）" if full else "")
        return bars, canonical, source

    minutes = freq.minutes or 1
    local_error: Optional[str] = None
    try:
        df = load_tdx_minute(sym, freq="1m", last_n=60000 if full else min(60000, last * minutes + 600))
        canonical = str(df["symbol"].iloc[0]) if "symbol" in df.columns and not df.empty else sym
        m1 = dataframe_to_bars(df, freq=Freq.M1, symbol=canonical)
        if freq == Freq.M1:
            bars = m1 if full else m1[-last:]
        else:
            res = resample_bars(m1, freq, market=Market.ASHARE, drop_unfinished=False)
            bars = res if full else res[-last:]
        source = f"本地通达信1分钟→{freq.label}" if freq != Freq.M1 else "本地通达信1分钟"
        return bars, canonical, source + ("（全量）" if full else "")
    except Exception as exc:
        local_error = str(exc)

    if sym == "sh600519" and FIXTURE_1M.exists():
        df = load_csv(FIXTURE_1M, freq="1m", symbol="sh600519")
        m1 = dataframe_to_bars(df, freq=Freq.M1, symbol="sh600519")
        if freq == Freq.M1:
            bars = m1 if full else m1[-last:]
            source = "真实1分钟快照(通达信 sh600519 10交易日)"
        else:
            res = resample_bars(m1, freq, market=Market.ASHARE, drop_unfinished=False)
            bars = res if full else res[-last:]
            source = f"真实1分钟快照→{freq.label}(sh600519)"
        return bars, "sh600519", source + ("（全量）" if full else "")
    raise ValueError(
        f"行情数据不可用：pytdx 获取失败（{pytdx_err}）；本地也无 {sym} 的{freq.label}数据"
        + (f"（本地: {local_error}）" if local_error else "")
    )


# ---------------------------------------------------------------------------
# 108课增强：严格二类（第101课）、结合律重组、递归构造链（全部防御式读取）
# ---------------------------------------------------------------------------

_ASSOC_KEYS = (
    "associativity",
    "associativity_reorg",
    "associativity_reorganization",
    "reorg_by_associativity",
    "dynamic_reorg",
    "assoc_reorg",
    "reorg",
)

# 相邻递归阶梯下所有非基部级别都是正式递归级别（1m 为基部），不再有“辅助/显微镜”角色；
# 保留该字典以兼容外部/旧测试引用（默认空）。
_RECURSIVE_HELPER_ROLES: Dict[Freq, str] = {}


def _parse_freq(value: Any) -> Freq:
    """周期解析：兼容 Freq.parse，并显式区分 1M（月线）与 1m（1分钟）。"""
    if isinstance(value, Freq):
        return value
    text = str(value or "").strip()
    if text in Freq.__members__:
        return Freq[text]
    if text.startswith("Freq.") and text[5:] in Freq.__members__:
        return Freq[text[5:]]
    if text == "1M":
        return Freq.M
    if text.lower() == "1m":
        return Freq.M1
    return Freq.parse(text)


def _as_dict(obj: Any) -> Dict[str, Any]:
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return obj
    try:
        data = to_dict_safe(obj)
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _load_build_recursive_chain():
    for modname in ("chan_fusion.analyzers.recursive", "chan_fusion.analyzers", "chan_fusion.analyzers.chan_rules"):
        try:
            mod = __import__(modname, fromlist=["build_recursive_chain"])
        except Exception:
            continue
        fn = getattr(mod, "build_recursive_chain", None)
        if callable(fn):
            return fn
    return None


def _load_build_recursive_level():
    """按需加载 build_recursive_level（显式子级别组合的即时递归构造，如 1d←30m 兼容口径）。"""
    try:
        mod = __import__("chan_fusion.analyzers.recursive", fromlist=["build_recursive_level"])
    except Exception:
        return None
    fn = getattr(mod, "build_recursive_level", None)
    return fn if callable(fn) else None


def _load_reorganize_associativity():
    names = ("reorganize_by_associativity", "reorganize_associativity", "build_associativity")
    for modname in ("chan_fusion.analyzers.associativity", "chan_fusion.analyzers.chan_rules", "chan_fusion.analyzers"):
        try:
            mod = __import__(modname, fromlist=list(names))
        except Exception:
            continue
        for name in names:
            fn = getattr(mod, name, None)
            if callable(fn):
                return fn
    return None


def _side_bsp_flags(conf: Any) -> Dict[str, bool]:
    return {
        "bsp2_follow_1": bool(getattr(conf, "bsp2_follow_1", False)),
        "bsp2s_follow_2": bool(getattr(conf, "bsp2s_follow_2", False)),
        "bsp3_follow_1": bool(getattr(conf, "bsp3_follow_1", False)),
        "strict_bsp3": bool(getattr(conf, "strict_bsp3", False)),
        "bsp3_peak": bool(getattr(conf, "bsp3_peak", False)),
    }


def _strict_bsp_config(engine: Any = None) -> Dict[str, Any]:
    """读取第101课严格二类开关；兼容 engine / config / None（None 读默认配置）。"""
    cfg = None
    if engine is not None:
        cfg = getattr(engine, "config", engine)
    if cfg is None:
        try:
            from chan_fusion.core.config import ChanConfig

            cfg = ChanConfig()
        except Exception:
            cfg = None
    bi_buy = _side_bsp_flags(getattr(cfg, "bi_buy_conf", None))
    bi_sell = _side_bsp_flags(getattr(cfg, "bi_sell_conf", None))
    seg_buy = _side_bsp_flags(getattr(cfg, "seg_buy_conf", None))
    seg_sell = _side_bsp_flags(getattr(cfg, "seg_sell_conf", None))
    # 直接挂在 config 上的顶层开关（兼容非标准配置对象）
    top = _side_bsp_flags(cfg)
    follow1 = (bi_buy["bsp2_follow_1"] and bi_sell["bsp2_follow_1"]) or (
        seg_buy["bsp2_follow_1"] and seg_sell["bsp2_follow_1"]
    )
    follow2 = (bi_buy["bsp2s_follow_2"] and bi_sell["bsp2s_follow_2"]) or (
        seg_buy["bsp2s_follow_2"] and seg_sell["bsp2s_follow_2"]
    )
    strict3 = (bi_buy["strict_bsp3"] and bi_sell["strict_bsp3"]) or (
        seg_buy["strict_bsp3"] and seg_sell["strict_bsp3"]
    )
    if top["bsp2_follow_1"]:
        follow1 = True
    if top["bsp2s_follow_2"]:
        follow2 = True
    if top["strict_bsp3"]:
        strict3 = True
    if follow1 and follow2:
        label = "严格第101课（二类+类二类）"
        note = "第二类/类二类买卖点均须跟随有效的一类买卖点；未关联 B1 的 B2/T2S 在信号层剔除"
    elif follow1:
        label = "严格第101课（二类跟随一类）"
        note = "第二类买卖点须跟随有效的一类买卖点；类二类仍按 bsp2s_follow_2 单独控制"
    elif follow2:
        label = "部分严格（仅类二类跟随二类）"
        note = "仅严格限制类二类买卖点跟随二类买卖点；二类买卖点仍为宽松口径"
    else:
        label = "宽松口径"
        note = "当前未强制第二类买卖点跟随一类买卖点；未关联 B1 的 B2/T2S 在信号层标注并折价 0.9"
    return {
        "bsp2_follow_1": bool(follow1),
        "bsp2s_follow_2": bool(follow2),
        "strict_bsp3": bool(strict3),
        "mode": "strict" if follow1 else ("partial" if follow2 else "loose"),
        "label": label,
        "note": note,
        "levels": {
            "bi_buy": bi_buy,
            "bi_sell": bi_sell,
            "seg_buy": seg_buy,
            "seg_sell": seg_sell,
        },
    }


def _bsp_relation(
    b: Any,
    is_seg: bool,
    bsp_map: Dict[int, Any],
    conf: Any,
    strict_on_side: bool,
    daily: bool = True,
) -> Dict[str, Any]:
    """第二/类二类买卖点与一类买卖点的关联，以及严格第101课标记。"""
    types = [x.value for x in (getattr(b, "types", None) or [])]
    rel_idx = getattr(b, "relate_bsp1_idx", None)
    rel_b1 = None
    if rel_idx is not None and rel_idx in bsp_map:
        r = bsp_map[rel_idx]
        rtypes = [x.value for x in (r.types or [])]
        rlabel = ("※" if is_seg else "") + ("B" if r.is_buy else "S") + (rtypes[0] if rtypes else "")
        rel_b1 = {
            "line_idx": r.line.idx,
            "label": rlabel,
            "types": rtypes,
            "price": round(float(r.price), 3),
            "dt": _fmt_dt(r.raw_bar.dt, daily),
            "i": r.raw_bar.idx,
        }
    is_b2 = any(t in ("2", "2s") for t in types)
    is_b1 = any(t in ("1", "1p") for t in types)
    is_b2s = "2s" in types
    follow1 = bool(getattr(conf, "bsp2_follow_1", False))
    follow2 = bool(getattr(conf, "bsp2s_follow_2", False))
    strict_tag = ""
    loose_tag = ""
    follow_required = False
    if is_b2:
        follow_required = bool(follow2 if is_b2s else follow1)
        if rel_b1 is not None:
            strict_tag = f"跟随{rel_b1['label']}"
        elif follow_required or strict_on_side:
            strict_tag = "严格口径·未关联B1"
        else:
            loose_tag = "宽松口径·未关联一类买卖点"
    elif is_b1:
        strict_tag = "第101课一类买卖点"
    elif rel_b1 is not None:
        # 第三类买卖点等：展示所关联的一类买卖点（用于区间/中枢判定溯源）
        strict_tag = f"关联{rel_b1['label']}"
    return {
        "relate_bsp1_idx": rel_idx,
        "rel_b1": rel_b1,
        "is_b1": is_b1,
        "is_b2": is_b2,
        "is_b2s": is_b2s,
        "follow_required": follow_required,
        "strict_tag": strict_tag,
        "loose_tag": loose_tag,
    }


def _resolve_associativity(report: Any, ctx: Any = None) -> Dict[str, Any]:
    """防御式读取结合律重组结果：TypeReport.associativity → multi_interpretation → 现场重算。"""
    candidate: Optional[Dict[str, Any]] = None

    def _norm(obj: Any, source: str) -> Optional[Dict[str, Any]]:
        data = _as_dict(obj)
        if not data:
            return None
        data = dict(data)
        if "available" not in data:
            data["available"] = bool(
                data.get("changed")
                or data.get("old")
                or data.get("new")
                or data.get("candidates")
                or data.get("summary")
                or data.get("items")
            )
        data.setdefault("source", source)
        data.setdefault("old", None)
        data.setdefault("new", None)
        data.setdefault("changed", False)
        data.setdefault("candidates", [])
        data.setdefault("summary", "")
        return data

    if report is not None:
        st = getattr(report, "structure_type", None)
        if st is not None:
            for attr in ("associativity", "assoc_reorg", "associativity_reorganization"):
                if hasattr(st, attr):
                    data = _norm(getattr(st, attr), f"report.structure_type.{attr}")
                    if data is not None:
                        if data.get("available"):
                            return data
                        if candidate is None:
                            candidate = data
            mi = getattr(st, "multi_interpretation", None)
            mi_dict = _as_dict(mi)
            for key in _ASSOC_KEYS:
                if key in mi_dict:
                    data = _norm(mi_dict[key], f"report.structure_type.multi_interpretation.{key}")
                    if data is not None:
                        if data.get("available"):
                            return data
                        if candidate is None:
                            candidate = data
            for key in _ASSOC_KEYS:
                if hasattr(mi, key):
                    data = _norm(getattr(mi, key), f"report.structure_type.multi_interpretation.{key}")
                    if data is not None:
                        if data.get("available"):
                            return data
                        if candidate is None:
                            candidate = data

    if ctx is not None:
        fn = _load_reorganize_associativity()
        if fn is not None:
            try:
                data = _norm(fn(ctx), "reorganize_by_associativity(ctx)")
                if data is not None:
                    if data.get("available") or candidate is None:
                        return data
            except Exception as exc:
                if candidate is None:
                    return {
                        "available": False,
                        "source": "reorganize_by_associativity(ctx)",
                        "old": None,
                        "new": None,
                        "changed": False,
                        "candidates": [],
                        "summary": "",
                        "note": f"结合律重组计算失败：{exc}",
                    }
    if candidate is not None:
        return candidate
    return {
        "available": False,
        "source": "none",
        "old": None,
        "new": None,
        "changed": False,
        "candidates": [],
        "summary": "",
        "note": "结合律重组不可用（分析层尚未提供 associativity 字段/函数）",
    }


def _engine_counts(engine: Any) -> Dict[str, Any]:
    if engine is None:
        return {}
    return {
        "bi": len(getattr(engine, "bi_list", None) or []),
        "seg": len(getattr(engine, "seg_list", None) or []),
        "segzs": len(getattr(engine, "segzs_list", None) or []),
        "zs": len(getattr(engine, "zs_list", None) or []),
        "bs_points": len(getattr(engine, "bs_points", None) or []),
        "seg_bs_points": len(getattr(engine, "seg_bs_points", None) or []),
    }


def _normalize_counts(obj: Any) -> Dict[str, Any]:
    raw = _as_dict(obj)
    out: Dict[str, Any] = {}
    alias = {
        "bi": "bi",
        "bis": "bi",
        "bi_count": "bi",
        "seg": "seg",
        "segs": "seg",
        "seg_count": "seg",
        "segzs": "segzs",
        "seg_zs": "segzs",
        "segzs_count": "segzs",
        "zs": "zs",
        "zs_count": "zs",
        "bs_points": "bs_points",
        "bs": "bs_points",
        "bsp": "bs_points",
        "seg_bs_points": "seg_bs_points",
        "seg_bs": "seg_bs_points",
        "seg_bsp": "seg_bs_points",
    }
    for k, v in raw.items():
        key = alias.get(str(k))
        if key is not None and isinstance(v, (int, float)):
            out[key] = int(v)
    return out


def _bar_range(bars: List[Any], daily: bool) -> Dict[str, Any]:
    if not bars:
        return {}
    try:
        return {
            "start": _fmt_dt(bars[0].dt, daily),
            "end": _fmt_dt(bars[-1].dt, daily),
            "bars": len(bars),
        }
    except Exception:
        return {"bars": len(bars)}


def _merge_coverage(info: Dict[str, Any], derived: Dict[str, Any]) -> Dict[str, Any]:
    cov = dict(derived)
    info_cov = info.get("coverage") if isinstance(info, dict) else None
    if isinstance(info_cov, dict):
        for k, v in info_cov.items():
            if v is not None:
                cov[k] = v
    elif isinstance(info_cov, (int, float)):
        cov["coverage_ratio"] = round(float(info_cov), 4)
    for src_key, dst_key in (
        ("covered_bars", "covered_bars"),
        ("covered_count", "covered_bars"),
        ("cover_bars", "covered_bars"),
        ("covered_start", "covered_start"),
        ("cover_start", "covered_start"),
        ("covered_end", "covered_end"),
        ("cover_end", "covered_end"),
        ("coverage_ratio", "coverage_ratio"),
        ("ratio", "coverage_ratio"),
    ):
        val = info.get(src_key) if isinstance(info, dict) else None
        if val is not None:
            cov[dst_key] = val
    # recursive.py 的 coverage 字段：recursive_ratio/recursive_bars/bars_total/start_dt/end_dt
    for src_key, dst_key in (
        ("recursive_ratio", "coverage_ratio"),
        ("recursive_bars", "covered_bars"),
        ("bars_total", "parent_bars"),
        ("start_dt", "covered_start"),
        ("end_dt", "covered_end"),
    ):
        val = cov.get(src_key)
        if val is not None and val != "":
            cov[dst_key] = val
    if "coverage_ratio" in cov:
        try:
            cov["coverage_ratio"] = round(float(cov["coverage_ratio"]), 4)
        except Exception:
            pass
    return cov


def _build_recursive_bundle(
    engines: Dict[Freq, Dict[str, Any]],
    symbol: str,
    last: int,
) -> Dict[str, Any]:
    """调用 recursive.build_recursive_chain 并序列化为 Web payload；失败时优雅降级。"""
    unavailable: Dict[str, Any] = {
        "available": False,
        "source": "recursive.py",
        "symbol": symbol,
        "levels": [],
        "base": None,
        "chain": [],
        "summary": "",
        "note": "递归构造模块尚未就绪",
    }
    fn = _load_build_recursive_chain()
    if fn is None:
        unavailable["note"] = "递归构造模块尚未就绪（未找到 build_recursive_chain，需 chan_fusion/analyzers/recursive.py）"
        return {"payload": unavailable, "levels_map": {}, "available": False, "chain_obj": None}

    engine_map = {tf: info["engine"] for tf, info in engines.items() if info.get("engine") is not None}
    rec = None
    err = ""
    try:
        rec = fn(engine_map)
    except TypeError:
        try:
            rec = fn(engine_map, None)
        except Exception as exc:  # noqa: BLE001
            err = str(exc)
    except Exception as exc:  # noqa: BLE001
        err = str(exc)
    if rec is None:
        unavailable["note"] = f"递归构造链构建失败：{err or '无返回'}"
        return {"payload": unavailable, "levels_map": {}, "available": False, "chain_obj": None}

    # 只取 RecursiveChain.to_dict() 的安全摘要，切勿对整条链（含 engine）做 dataclass 递归转换
    raw: Dict[str, Any] = {}
    if isinstance(rec, dict):
        raw = rec
    else:
        to_d = getattr(rec, "to_dict", None)
        if callable(to_d):
            try:
                raw = _as_dict(to_d())
            except Exception:
                raw = {}
    levels_obj = getattr(rec, "levels", None)
    if levels_obj is None:
        levels_obj = raw.get("levels") or raw.get("ladder")
    pairs: List[tuple] = []
    if isinstance(levels_obj, dict):
        for k, v in levels_obj.items():
            try:
                f = k if isinstance(k, Freq) else _parse_freq(k)
            except Exception:
                continue
            pairs.append((f, v))
    elif isinstance(levels_obj, (list, tuple)):
        for v in levels_obj:
            f = getattr(v, "parent_freq", None) or getattr(v, "freq", None)
            if f is None and isinstance(v, dict):
                f = v.get("parent_freq") or v.get("freq")
            if f is None:
                continue
            try:
                f = f if isinstance(f, Freq) else _parse_freq(f)
            except Exception:
                continue
            pairs.append((f, v))

    levels_map: Dict[Freq, Any] = {}
    level_rows: List[Dict[str, Any]] = []
    chain: List[Dict[str, Any]] = []

    for parent_freq, lv in pairs:
        if parent_freq == Freq.M1:
            continue
        is_obj = not isinstance(lv, dict)
        eng = getattr(lv, "engine", None) if is_obj else lv.get("engine")
        # 不在构建摘要时触发 RecursiveLevel.ctx/.report 属性（会按需构造报告，较重）；由调用方按需读取
        ctx = lv.get("ctx") if isinstance(lv, dict) else None
        rep = lv.get("report") if isinstance(lv, dict) else None
        raw_info = getattr(lv, "info", None) if is_obj else lv.get("info")
        info = dict(raw_info) if isinstance(raw_info, dict) else _as_dict(raw_info)
        if not info and isinstance(lv, dict):
            info = {k: v for k, v in lv.items() if k not in ("engine", "ctx", "report")}
        if eng is not None:
            levels_map[parent_freq] = lv
        child: Optional[Freq] = None
        raw_child = info.get("child_freq") if isinstance(info, dict) else None
        if raw_child is not None:
            try:
                child = raw_child if isinstance(raw_child, Freq) else _parse_freq(raw_child)
            except Exception:
                child = None
        if child is None:
            try:
                child = child_freq_for(parent_freq)
            except Exception:
                child = None

        derived: Dict[str, Any] = {}
        raw_bars = getattr(eng, "raw_bars", None) if eng is not None else None
        if raw_bars:
            daily = not parent_freq.is_intraday
            pr = _bar_range(list(raw_bars), daily)
            derived["parent_bars"] = pr.get("bars", len(raw_bars))
            derived["parent_start"] = pr.get("start")
            derived["parent_end"] = pr.get("end")
            c_eng = None
            if child is not None and child in engines:
                c_eng = engines[child].get("engine")
            c_bars = getattr(c_eng, "raw_bars", None) if c_eng is not None else None
            if c_bars:
                try:
                    c0 = c_bars[0].dt
                    covered = [b for b in raw_bars if b.dt >= c0]
                    derived["covered_bars"] = len(covered)
                    derived["coverage_ratio"] = round(len(covered) / max(1, len(raw_bars)), 4)
                    if covered:
                        cr = _bar_range(list(covered), daily)
                        derived["covered_start"] = cr.get("start")
                        derived["covered_end"] = cr.get("end")
                except Exception:
                    pass
            else:
                derived["covered_bars"] = len(raw_bars)
                derived["coverage_ratio"] = 1.0
                derived["covered_start"] = derived.get("parent_start")
                derived["covered_end"] = derived.get("parent_end")
        coverage = _merge_coverage(info, derived)

        counts = _engine_counts(eng) if eng is not None else {}
        counts_info = _normalize_counts(info.get("counts") if isinstance(info, dict) else None)
        if not counts and counts_info:
            counts = counts_info
        if not counts and rep is not None:
            counts = _normalize_counts(getattr(rep, "element_counts", None))

        role = _RECURSIVE_HELPER_ROLES.get(parent_freq, "递归构造")
        construction = ""
        for key in ("construction", "mode", "method", "source", "describe"):
            val = info.get(key) if isinstance(info, dict) else None
            if isinstance(val, str) and val.strip():
                construction = val.strip()
                break
        if not construction:
            construction = "子级别→父级别递归构造"
        summary = ""
        for key in ("summary", "note", "desc", "description"):
            val = info.get(key) if isinstance(info, dict) else None
            if isinstance(val, str) and val.strip():
                summary = val.strip()
                break
        if not summary and isinstance(info, dict):
            parts: List[str] = []
            if info.get("bi_count") is not None:
                parts.append(
                    f"{info.get('bi_count', 0)}笔/{info.get('seg_count', 0)}段/{info.get('valid_zs_count', 0)}中枢"
                )
            ratio = (info.get("coverage") or {}).get("recursive_ratio") if isinstance(info.get("coverage"), dict) else None
            if isinstance(ratio, (int, float)):
                cov_i = info.get("coverage") or {}
                parts.append(
                    f"递归覆盖{float(ratio) * 100:.1f}%（{cov_i.get('recursive_bars', 0)}/{cov_i.get('bars_total', 0)}根）"
                )
            splice_i = info.get("splice") if isinstance(info.get("splice"), dict) else None
            if splice_i:
                parts.append(
                    f"回退笔{splice_i.get('prefix_bis', 0)}+{splice_i.get('tail_bis', 0)}"
                )
            summary = "；".join(parts)
        note = ""
        child_label = child.label if child else "次级别"
        if parent_freq in (Freq.W, Freq.M):
            note = f"{parent_freq.label}←{child_label} 相邻阶梯：父级全历史保留（自身回退 + 子级已有数据递归影响），覆盖范围以子级别数据起点为限"
        else:
            note = f"{parent_freq.label}←{child_label} 相邻阶梯递归构造：父级全历史保留（自身回退 + 子级递归影响）"
        row = {
            "kind": "recursive",
            "parent_freq": parent_freq.label,
            "parent_freq_value": parent_freq.value,
            "child_freq": child.label if child else None,
            "child_freq_value": child.value if child else None,
            "role": role,
            "construction": construction,
            "counts": counts,
            "coverage": coverage,
            "summary": summary,
            "note": note,
            "info": info,
            "influence": info.get("influence") if isinstance(info, dict) else None,
            "recursive": True,
        }
        level_rows.append(row)
        chain.append(
            {
                "child": child.label if child else None,
                "parent": parent_freq.label,
                "role": role,
                "covered_bars": coverage.get("covered_bars"),
                "parent_bars": coverage.get("parent_bars"),
                "coverage_ratio": coverage.get("coverage_ratio"),
                "fallback_bars": coverage.get("fallback_bars"),
                "recursive_bars": coverage.get("recursive_bars"),
                "parent_self_ratio": coverage.get("parent_self_ratio"),
                "full_history_preserved": coverage.get("full_history_preserved", True),
                "influence": info.get("influence") if isinstance(info, dict) else None,
            }
        )

    # 按父级别周期升序（M5→M15→M30→M60→D→W→M），不依赖 Freq 比较运算
    rows_with_freq = []
    for parent_freq, lv in pairs:
        if parent_freq == Freq.M1:
            continue
        rows_with_freq.append((parent_freq, lv))
    rows_with_freq.sort(key=lambda x: x[0].seconds)
    order = {r[0].label: i for i, r in enumerate(rows_with_freq)}
    level_rows.sort(key=lambda r: order.get(r["parent_freq"], 999))
    chain.sort(key=lambda r: order.get(r["parent"], 999))

    base_row: Optional[Dict[str, Any]] = None
    m1 = engines.get(Freq.M1)
    if m1 is not None:
        m1_eng = m1.get("engine")
        m1_bars = getattr(m1_eng, "raw_bars", None) if m1_eng is not None else None
        m1_cov: Dict[str, Any] = {}
        if m1_bars:
            pr = _bar_range(list(m1_bars), True)
            m1_cov = {"parent_bars": pr.get("bars", len(m1_bars)), "parent_start": pr.get("start"), "parent_end": pr.get("end"), "covered_bars": len(m1_bars), "coverage_ratio": 1.0}
        base_row = {
            "kind": "base",
            "parent_freq": Freq.M1.label,
            "parent_freq_value": Freq.M1.value,
            "child_freq": None,
            "child_freq_value": None,
            "role": "基础级别（原始K线）",
            "construction": "独立构造（1m 原始K线，递归链基部）",
            "counts": _engine_counts(m1_eng),
            "coverage": m1_cov,
            "summary": "递归链基础级别；相邻阶梯：5m←1m，15m←5m，30m←15m，60m←30m，1d←60m，1w←1d，1M←1w；父级保留全历史（自身回退 + 子级递归影响）",
            "note": "递归构造自 1 分钟原始K线起按相邻级别逐级向上；各周期在翻页可得数量内取全量",
            "info": {},
            "recursive": False,
        }

    summary_txt = ""
    for key in ("summary", "note", "desc", "description"):
        val = raw.get(key) if isinstance(raw, dict) else None
        if isinstance(val, str) and val.strip():
            summary_txt = val.strip()
            break
    if not summary_txt:
        n_rec = len(level_rows)
        summary_txt = (
            f"相邻递归链已就绪：基部 1m，逐级递归 {n_rec} 个父级别；"
            "各周期在翻页可得数量内取全量，父级全历史保留（自身回退 + 子级递归影响），覆盖见各级 coverage"
        )
    cov_ratios = [r["coverage"].get("coverage_ratio") for r in level_rows if isinstance(r["coverage"].get("coverage_ratio"), (int, float))]
    self_ratios = [r["coverage"].get("parent_self_ratio") for r in level_rows if isinstance(r["coverage"].get("parent_self_ratio"), (int, float))]
    payload: Dict[str, Any] = {
        "available": bool(level_rows),
        "source": "recursive.py",
        "symbol": symbol,
        "base": base_row,
        "levels": level_rows,
        "chain": chain,
        "summary": summary_txt,
        "note": (
            "相邻递归阶梯：5m←1m、15m←5m、30m←15m、60m←30m、1d←60m、1w←1d、1M←1w；"
            "各周期在翻页可得数量内取全量；父级全历史保留（自身回退 + 子级已有数据递归影响，"
            "子级数据未覆盖的历史段由父级自身结构回退），coverage 同时标注子级递归覆盖比例与自身回退比例"
        ),
        "coverage": {
            "levels": len(level_rows),
            "min_ratio": round(min(cov_ratios), 4) if cov_ratios else None,
            "max_ratio": round(max(cov_ratios), 4) if cov_ratios else None,
            "min_self_ratio": round(min(self_ratios), 4) if self_ratios else None,
            "max_self_ratio": round(max(self_ratios), 4) if self_ratios else None,
            "full_history_preserved": True,
            "ladder": [
                {"child": c, "parent": p}
                for c, p in (
                    ("1m", "5m"),
                    ("5m", "15m"),
                    ("15m", "30m"),
                    ("30m", "60m"),
                    ("60m", "1d"),
                    ("1d", "1w"),
                    ("1w", "1M"),
                )
            ],
        },
        "helpers": [],
    }
    if not level_rows:
        payload["available"] = False
        if base_row is not None and set(engines) <= {Freq.M1}:
            payload["note"] = (
                "1m 为递归链基部（原始1分钟K线，全量）；5m 起由相邻次级别递归构造，需加载目标级别及子级别数据"
            )
        else:
            payload["note"] = "递归构造链未返回任何级别（可能子级别数据不足）"
    return {"payload": payload, "levels_map": levels_map, "available": bool(level_rows), "chain_obj": rec}


def _pick_recursive_level(rec_bundle: Optional[Dict[str, Any]], parent_freq: Freq, child_freq: Freq) -> Optional[Dict[str, Any]]:
    """若父级别在递归链中且请求的次级别正是其子级别，返回该递归级（engine/ctx/report）。"""
    if not rec_bundle or not rec_bundle.get("available"):
        return None
    try:
        expected = child_freq_for(parent_freq)
    except Exception:
        expected = None
    if expected != child_freq:
        return None
    lv = (rec_bundle.get("levels_map") or {}).get(parent_freq)
    if lv is None:
        return None
    if isinstance(lv, dict):
        eng = lv.get("engine")
        ctx = lv.get("ctx")
        rep = lv.get("report")
        info = _as_dict(lv.get("info"))
    else:
        eng = getattr(lv, "engine", None)
        ctx = getattr(lv, "ctx", None)
        rep = getattr(lv, "report", None)
        info = _as_dict(getattr(lv, "info", None))
    if eng is None:
        return None
    return {"engine": eng, "ctx": ctx, "report": rep, "info": info, "mode": "recursive"}


def _serialize_chart(
    engine: ChanEngine,
    bars: List[Any],
    report: Any,
    symbol: str,
    freq: Freq,
    source: str,
    ctx: Any = None,
    associativity: Optional[Dict[str, Any]] = None,
    recursive: Optional[Dict[str, Any]] = None,
    strict_bsp: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    daily = not freq.is_intraday
    strict_cfg = strict_bsp if strict_bsp is not None else _strict_bsp_config(engine)
    assoc = associativity if associativity is not None else _resolve_associativity(report, ctx)
    recursive_payload = recursive
    if recursive_payload is None:
        recursive_payload = {
            "available": False,
            "source": "recursive.py",
            "symbol": symbol,
            "base": None,
            "levels": [],
            "chain": [],
            "summary": "",
            "note": "递归链不可用（数据不足或构建失败）；相邻阶梯：5m←1m、15m←5m、30m←15m、60m←30m、1d←60m、1w←1d、1M←1w",
        }
    bars_payload = [
        {
            "i": i,
            "dt": _fmt_dt(b.dt, daily),
            "o": round(b.open, 3),
            "h": round(b.high, 3),
            "l": round(b.low, 3),
            "c": round(b.close, 3),
            "v": round(b.volume, 2),
            "dif": round(b.ind.dif, 4),
            "dea": round(b.ind.dea, 4),
            "macd": round(b.ind.macd, 4),
        }
        for i, b in enumerate(bars)
    ]

    def _pt(raw: Any, val: float) -> Dict[str, Any]:
        return {"i": raw.idx, "dt": _fmt_dt(raw.dt, daily), "p": round(float(val), 3)}

    fx_payload = []
    for fx in engine.fx_list:
        is_high = fx.mark == FxType.TOP
        peak_raw = fx.center_bar.peak_raw(is_high=is_high)
        fx_payload.append(
            {
                "i": peak_raw.idx,
                "dt": _fmt_dt(fx.dt, daily),
                "p": round(float(fx.price), 3),
                "mark": "top" if is_high else "bottom",
                "power": fx.power.value,
                "reason": fx.power_reason,
                "overlap": bool(fx.has_overlap),
            }
        )

    bi_payload = [
        {
            "idx": b.idx,
            "dir": b.direction.value,
            "s": _pt(b.begin_raw, b.begin_val),
            "e": _pt(b.end_raw, b.end_val),
            "sure": bool(b.is_sure),
        }
        for b in engine.bi_list
    ]

    def _tl(tl: Any) -> Optional[Dict[str, Any]]:
        if tl is None:
            return None
        return {"x": tl.anchor_x, "y": round(float(tl.anchor_y), 3), "k": round(float(tl.slope), 6)}

    seg_payload = [
        {
            "idx": s.idx,
            "dir": s.direction.value,
            "s": _pt(s.begin_raw, s.begin_val),
            "e": _pt(s.end_raw, s.end_val),
            "sure": bool(s.is_sure),
            "line_start": s.start_line.idx,
            "line_end": s.end_line.idx,
            "tl_support": _tl(s.support_tl),
            "tl_resistance": _tl(s.resistance_tl),
        }
        for s in engine.seg_list
    ]

    def _zs(z: Any, level: str) -> Dict[str, Any]:
        b_raw = z.begin_line.begin_raw
        e_raw = z.end_line.end_raw
        ub = z.upgrade_bounds()
        return {
            "idx": z.idx,
            "level": level,
            "zd": round(float(z.zd), 3),
            "zg": round(float(z.zg), 3),
            "effective_zd": round(float(z.effective_zd), 3),
            "effective_zg": round(float(z.effective_zg), 3),
            "dd": round(float(z.dd), 3),
            "gg": round(float(z.gg), 3),
            "s_i": b_raw.idx,
            "e_i": e_raw.idx,
            "s_dt": _fmt_dt(b_raw.dt, daily),
            "e_dt": _fmt_dt(e_raw.dt, daily),
            "sure": bool(z.is_sure),
            "lines": z.line_count,
            "ext": z.extension_count,
            "upgraded": bool(z.is_level_upgraded),
            "upgrade_bounds": None if ub is None else [round(float(ub[0]), 3), round(float(ub[1]), 3)],
            "seg_idx": z.seg_idx,
        }

    zs_payload = [_zs(z, "bi") for z in engine.zs_list if not z.is_one_bi_zs]
    zs_payload += [_zs(z, "seg") for z in engine.segzs_list if not z.is_one_bi_zs]

    def _build_bsp_line_map(items: List[Any]) -> Dict[int, Any]:
        """同一笔可能有多个买卖点；映射到该笔上的 B1/B1P 优先（用于 B2→B1 关联展示）。"""
        out: Dict[int, Any] = {}
        for b in items:
            ts = [x.value for x in (b.types or [])]
            cur = out.get(b.line.idx)
            if cur is None:
                out[b.line.idx] = b
                continue
            cur_ts = [x.value for x in (cur.types or [])]
            if any(t in ("1", "1p") for t in ts) and not any(t in ("1", "1p") for t in cur_ts):
                out[b.line.idx] = b
        return out

    bi_bsp_map = _build_bsp_line_map(engine.bs_points)
    seg_bsp_map = _build_bsp_line_map(engine.seg_bs_points)

    def _side_conf(b: Any, is_seg: bool) -> Any:
        cfg = getattr(engine, "config", None)
        side = None
        if cfg is not None:
            if is_seg:
                side = getattr(cfg, "seg_buy_conf" if b.is_buy else "seg_sell_conf", None)
            else:
                side = getattr(cfg, "bi_buy_conf" if b.is_buy else "bi_sell_conf", None)
        return side if side is not None else cfg

    def _bsp(b: Any, is_seg: bool) -> Dict[str, Any]:
        t = b.types[0].value if b.types else ""
        label = ("※" if is_seg else "") + ("B" if b.is_buy else "S") + t
        rel = _bsp_relation(
            b,
            is_seg,
            seg_bsp_map if is_seg else bi_bsp_map,
            _side_conf(b, is_seg),
            False,
            daily,
        )
        item = {
            "i": b.raw_bar.idx,
            "dt": _fmt_dt(b.raw_bar.dt, daily),
            "price": round(float(b.price), 3),
            "is_buy": bool(b.is_buy),
            "types": [x.value for x in b.types],
            "label": label,
            "seg": is_seg,
            "sure": bool(b.is_sure and b.line.is_sure),
            "kind": b.divergence_kind,
            "type_str": b.type_str,
            "line_idx": b.line.idx,
            "features": {k: (round(float(v), 4) if isinstance(v, (int, float)) else v) for k, v in (b.features or {}).items()},
        }
        item.update(rel)
        return item

    bsp_payload = [_bsp(b, False) for b in engine.bs_points] + [_bsp(b, True) for b in engine.seg_bs_points]
    bsp_payload.sort(key=lambda x: (x["i"], x["seg"]))

    # 信号与买卖点的关联查找：按 (是否线段级, line_idx, 主类型) 定位同一 BSPoint
    bsp_rel_lookup: Dict[tuple, Dict[str, Any]] = {}
    for item in bsp_payload:
        primary = item["types"][0] if item["types"] else ""
        bsp_rel_lookup[(bool(item["seg"]), item["line_idx"], primary)] = {
            "relate_bsp1_idx": item.get("relate_bsp1_idx"),
            "rel_b1": item.get("rel_b1"),
            "strict_tag": item.get("strict_tag", ""),
            "loose_tag": item.get("loose_tag", ""),
            "follow_required": item.get("follow_required", False),
        }

    report_payload: Optional[Dict[str, Any]] = None
    if report is not None:
        signals = []
        for s in list(report.opportunities.items[:8]) + list(report.risks.items[:8]):
            s_meta = _as_dict(getattr(s, "meta", None))
            s_types = s_meta.get("types") or []
            s_key = (bool(s_meta.get("is_seg_bsp")), s_meta.get("line_idx"), s_types[0] if s_types else "")
            s_rel = bsp_rel_lookup.get(s_key) or {}
            signals.append(
                {
                    "name": s.name,
                    "direction": s.direction,
                    "score": round(float(s.score), 1),
                    "bars_ago": s.bars_ago,
                    "desc": s.description,
                    "category": s.category.value,
                    "code": getattr(s, "code", ""),
                    "confidence": getattr(s, "confidence", ""),
                    "meta": s_meta,
                    "relate_bsp1_idx": s_rel.get("relate_bsp1_idx"),
                    "rel_b1": s_rel.get("rel_b1"),
                    "strict_tag": s_rel.get("strict_tag", ""),
                    "loose_tag": s_rel.get("loose_tag", ""),
                    "follow_required": s_rel.get("follow_required", False),
                }
            )
        report_payload = {
            "symbol": report.symbol,
            "freq": report.freq,
            "as_of": report.as_of,
            "price": round(float(report.current_price), 3),
            "bias": report.bias.value,
            "bias_zh": report.bias_zh,
            "net_score": round(float(report.net_score), 2),
            "opp_score": round(float(report.opportunities.score), 1),
            "opp_level_zh": report.opportunities.level_zh,
            "risk_score": round(float(report.risks.score), 1),
            "risk_level_zh": report.risks.level_zh,
            "regime_zh": report.structure_type.regime_zh,
            "pivot_zone_zh": report.position.pivot_zone_zh,
            "summary": report.raw_summary,
            "boundaries": list(report.decision_boundaries),
            "signals": signals,
            "counts": dict(report.element_counts),
            "pivot_level_upgraded": bool(report.position.pivot_level_upgraded),
            "pivot_monitor": to_dict_safe(report.position.pivot_monitor),
            "gap_classification": to_dict_safe(report.position.gap_classification),
            "structure": to_dict_safe(
                {
                    "bi_state": report.structure_type.bi_state,
                    "zs_relation": report.structure_type.zs_relation,
                    "zs_level_upgrade": report.structure_type.zs_level_upgrade,
                    "same_level_decomposition": report.structure_type.same_level_decomposition,
                    "multi_interpretation": report.structure_type.multi_interpretation,
                    "divergence_evolution": report.structure_type.divergence_evolution,
                    "zhongyin_state": report.structure_type.zhongyin_state,
                    "last_fx_summary": report.structure_type.last_fx_summary,
                    "associativity": assoc,
                }
            ),
            "strict_bsp": strict_cfg,
            "associativity": assoc,
            "lesson_rules": to_dict_safe(getattr(report, "lesson_rules", {}) or {}),
            "daily_from_30m": to_dict_safe(getattr(report, "daily_from_30m", {}) or {}),
        }

    return {
        "symbol": symbol,
        "freq": freq.label,
        "source": source,
        "as_of": _fmt_dt(bars[-1].dt, daily),
        "bar_count": len(bars),
        "bars": bars_payload,
        "fx": fx_payload,
        "bi": bi_payload,
        "seg": seg_payload,
        "zs": zs_payload,
        "bsp": bsp_payload,
        "strict_bsp": strict_cfg,
        "associativity": assoc,
        "recursive": recursive_payload,
        "report": report_payload,
    }


_M30_CACHE: Dict[tuple, tuple] = {}
_M30_CACHE_TTL = 120.0


def _attach_daily_from_30m(
    report: Any,
    symbol: str,
    freq: Freq,
    ctx: AnalysisContext,
    bars30: Optional[List[Any]] = None,
    refresh: bool = False,
) -> None:
    """第46课：为日线/30分钟图补每日走势分类（30分钟K线带短缓存，失败不影响主报告）。

    bars30 可选：调用方已持有30分钟K线时直接传入，避免重复联网抓取。
    refresh=True 时跳过 30 分钟短缓存强制取最新（交易时段自动刷新用）。
    """
    try:
        if not bars30 and freq == Freq.M30 and ctx.raw_bars:
            bars30 = ctx.raw_bars
        elif not bars30 and freq == Freq.D:
            key = (symbol,)
            now = time.time()
            cached = _M30_CACHE.get(key)
            if not refresh and cached is not None and now - cached[0] <= _M30_CACHE_TTL:
                bars30 = cached[1]
            else:
                try:
                    b30, _c, _src = _load_bars(symbol, Freq.M30, 2400, refresh=refresh)
                    if b30:
                        bars30 = b30
                        _M30_CACHE[key] = (now, bars30)
                except Exception:
                    bars30 = None
        if bars30:
            report.daily_from_30m = classify_daily_from_30m(bars30)
        elif not getattr(report, "daily_from_30m", None):
            report.daily_from_30m = {
                "available": False,
                "label": "数据不足",
                "note": "第46课：30分钟K线不可用（pytdx/本地均未取到）",
            }
    except Exception:
        pass


def _build_chart_payload(symbol: str, freq_str: str, last: int, refresh: bool = False) -> Dict[str, Any]:
    freq = _parse_freq(freq_str)
    # 单级别模式也自动构建相邻递归链：各周期在翻页可得数量内取全量，
    # 父级全历史保留（自身回退 + 子级已有数据递归影响）；1m 为递归链基部。
    try:
        levels, rec_bundle = _get_chain_and_levels(symbol, freq, refresh=refresh)
    except Exception:
        levels, rec_bundle = {}, {"payload": None, "levels_map": {}, "available": False}
    info = levels.get(freq) or {}
    picked = None
    if info and freq != Freq.M1:
        try:
            picked = _pick_recursive_level(rec_bundle, freq, child_freq_for(freq))
        except Exception:
            picked = None
    if picked is not None and picked.get("engine") is not None:
        engine = picked["engine"]
        ctx = picked.get("ctx")
        report = picked.get("report")
        bars = list(getattr(engine, "raw_bars", None) or info.get("bars") or [])
        canonical = info.get("canonical") or _normalize_symbol(symbol)
        source = (info.get("source") or f"pytdx {freq.label}（全量）") + "（递归构造）"
        mode = "recursive"
        rec_level = picked.get("info") or {}
    elif info and info.get("engine") is not None:
        engine = info["engine"]
        ctx = info.get("ctx")
        report = info.get("report")
        bars = list(info.get("bars") or [])
        canonical = info.get("canonical") or _normalize_symbol(symbol)
        source = info.get("source") or f"pytdx {freq.label}（全量）"
        mode = "base" if freq == Freq.M1 else "independent"
        rec_level = {}
    else:
        # 回退：链不可用/目标级别未取到时，独立全量加载目标级别
        last = max(60, min(MAX_BARS, int(last)))
        bars, canonical, source = _load_bars(symbol, freq, last, full=True, refresh=refresh)
        if not bars:
            raise ValueError("K线数据为空")
        engine = ChanEngine(symbol=canonical, freq=freq).run(bars)
        ctx = AnalysisContext(engine, symbol=canonical, freq=freq)
        report = StockAnalyzer().analyze_context(ctx)
        _attach_daily_from_30m(report, canonical, freq, ctx, refresh=refresh)
        mode = "independent"
        rec_level = {}
    if not bars:
        raise ValueError("K线数据为空")
    assoc = _resolve_associativity(report, ctx)
    rec_payload = rec_bundle.get("payload") if isinstance(rec_bundle, dict) else None
    if isinstance(rec_payload, dict):
        rec_payload = dict(rec_payload)
        rec_payload["used"] = {
            "freq": freq.label,
            "mode": mode,
            "recursive": mode == "recursive",
            "base": mode == "base",
            "note": (
                "该级别由次级别递归构造（子级已有数据影响父级笔段结构）；父级全历史保留（自身回退 + 子级递归）"
                if mode == "recursive"
                else (
                    "1m 为递归链基部（原始1分钟K线，全量）"
                    if mode == "base"
                    else "该级别独立构造（递归链未覆盖时回退）"
                )
            ),
            "level_info": rec_level.get("coverage") if isinstance(rec_level, dict) else None,
        }
    return _serialize_chart(
        engine,
        bars,
        report,
        canonical,
        freq,
        source,
        ctx=ctx,
        associativity=assoc,
        recursive=rec_payload,
    )


def _default_child_last(parent: Freq, last: int) -> int:
    if parent == Freq.D:
        return min(6000, max(1200, last * 6))
    if parent == Freq.W:
        return min(5000, max(600, last * 5))
    if parent == Freq.M:
        return min(5000, max(300, last * 22))
    return min(5000, max(600, last * 4))


_SIX_CACHE: Dict[tuple, tuple] = {}
_SIX_CACHE_TTL = 300.0
_SIX_LEVELS = (Freq.M1, Freq.M5, Freq.M15, Freq.M30, Freq.M60, Freq.D)
_ALL_FREQS = (Freq.M1, Freq.M5, Freq.M15, Freq.M30, Freq.M60, Freq.D, Freq.W, Freq.M)
_CHAIN_CACHE: Dict[tuple, tuple] = {}
_CHAIN_CACHE_TTL = 300.0


def _load_levels_full(sym: str, freqs: Sequence[Freq], refresh: bool = False) -> Dict[Freq, Dict[str, Any]]:
    """批量 pytdx 全量取数（多服务器并发翻页，取尽各周期可得历史），逐级本地回退。

    返回 {freq: {bars, canonical, source}}；某级别不可用时该键缺失（不中断其他级别）。
    refresh=True 时跳过 pytdx 15 秒缓存强制联网取最新 K 线。
    """
    sym = _normalize_symbol(sym)
    wanted = set(freqs)
    pending = [tf for tf in _ALL_FREQS if tf in wanted]
    raw: Dict[Freq, Dict[str, Any]] = {}
    if not pending:
        return raw
    dfs = None
    try:
        # 全量：last_n=0 等价 full=True，一次并发多个周期，避免逐级串行等待
        dfs = fetch_many_pytdx_bars([(sym, tf, 0) for tf in pending], full=True, use_cache=not refresh)
    except Exception:
        dfs = None
    if dfs is not None:
        for tf, df in zip(pending, dfs):
            try:
                if df is None or getattr(df, "empty", True):
                    continue
                canonical = str(df["symbol"].iloc[0]) if "symbol" in df.columns else sym
                bars = dataframe_to_bars(df, freq=tf, symbol=canonical)
            except Exception:
                continue
            if bars:
                raw[tf] = {
                    "bars": bars,
                    "canonical": canonical,
                    "source": f"pytdx {tf.label}（全量）",
                }
    # 批量失败/个别缺失：逐级全量回退（pytdx 重试 + 本地）
    for tf in pending:
        if tf in raw:
            continue
        try:
            bars, canonical, source = _load_bars(sym, tf, 0, full=True, refresh=refresh)
        except Exception:
            continue
        if bars:
            raw[tf] = {"bars": bars, "canonical": canonical, "source": source}
    return raw


def _build_levels(sym: str, freqs: Sequence[Freq], refresh: bool = False) -> Dict[Freq, Dict[str, Any]]:
    """全量抓取并构造指定级别引擎、报告与K线（升序：1m→5m→15m→30m→60m→D→W→M）。"""
    wanted = set(freqs)
    ordered = [tf for tf in _ALL_FREQS if tf in wanted]
    raw = _load_levels_full(sym, ordered, refresh=refresh)
    out: Dict[Freq, Dict[str, Any]] = {}
    canonical = _normalize_symbol(sym)
    for tf in ordered:
        item = raw.get(tf)
        if not item or not item.get("bars"):
            continue
        bars = item["bars"]
        canonical = item.get("canonical") or canonical
        try:
            engine = ChanEngine(symbol=canonical, freq=tf).run(bars)
            ctx = AnalysisContext(engine, symbol=canonical, freq=tf)
            report = StockAnalyzer().analyze_context(ctx)
            # 第46课：日线/周月用已抓到的30分钟K线直接补每日走势；30分钟级别用自身K线
            m30_bars = out[Freq.M30]["bars"] if Freq.M30 in out else None
            _attach_daily_from_30m(report, canonical, tf, ctx, m30_bars)
        except Exception:
            continue
        out[tf] = {
            "bars": bars,
            "engine": engine,
            "ctx": ctx,
            "report": report,
            "source": item.get("source") or f"pytdx {tf.label}（全量）",
            "canonical": canonical,
        }
    return out


def _build_six_levels(sym: str, last: int, refresh: bool = False) -> Dict[Freq, Dict[str, Any]]:
    """抓取并构造六级别（1m/5m/15m/30m/60m/日线）引擎、报告与K线（全量，不写缓存）。

    last 为向后兼容保留：全量口径下不使用窗口截断。
    """
    return _build_levels(sym, _SIX_LEVELS, refresh=refresh)


def _get_six_and_recursive(symbol: str, last: int, refresh: bool = False) -> tuple:
    """返回 (六级别全量字典, 递归链 bundle)；同一缓存条目共享六级别与递归链。

    refresh=True 时跳过 300 秒缓存重建（交易时段每分钟自动刷新用）。
    """
    sym = _normalize_symbol(symbol)
    key = (sym, "full")
    now = time.time()
    cached = _SIX_CACHE.get(key)
    if not refresh and cached is not None and len(cached) >= 3 and now - cached[0] <= _SIX_CACHE_TTL:
        return cached[1], cached[2]
    out = _build_six_levels(sym, int(last), refresh=refresh)
    rec = _build_recursive_bundle(out, sym, int(last))
    _SIX_CACHE[key] = (now, out, rec)
    return out, rec


def _get_six_levels(symbol: str, last: int) -> Dict[Freq, Dict[str, Any]]:
    """通过 pytdx 获取并缓存六级别（全量）引擎、报告与K线。"""
    return _get_six_and_recursive(symbol, last)[0]


def _chain_freqs_for(target_freq: Freq) -> List[Freq]:
    """按目标级别给出递归链所需级别（相邻阶梯：1m→5m→15m→30m→60m→D→W→M）。"""
    if target_freq.seconds <= Freq.D.seconds:
        return [tf for tf in _SIX_LEVELS if tf.seconds <= target_freq.seconds]
    if target_freq == Freq.W:
        return list(_SIX_LEVELS) + [Freq.W]
    return list(_SIX_LEVELS) + [Freq.W, Freq.M]


def _get_chain_and_levels(symbol: str, target_freq: Freq, refresh: bool = False) -> tuple:
    """单级别模式：按目标级别取所需级别全量数据并构造相邻递归链，带缓存。

    返回 (levels_dict, rec_bundle)。目标级别所需子级别全量加载；父级全历史保留。
    refresh=True 时跳过 300 秒缓存重建（交易时段每分钟自动刷新用）。
    """
    sym = _normalize_symbol(symbol)
    freqs = _chain_freqs_for(target_freq)
    key = (sym, "chain", target_freq.label)
    now = time.time()
    cached = _CHAIN_CACHE.get(key)
    if not refresh and cached is not None and len(cached) >= 3 and now - cached[0] <= _CHAIN_CACHE_TTL:
        return cached[1], cached[2]
    levels = _build_levels(sym, freqs, refresh=refresh)
    rec = _build_recursive_bundle(levels, sym, 0)
    _CHAIN_CACHE[key] = (now, levels, rec)
    return levels, rec


_WM_CACHE: Dict[tuple, tuple] = {}
_WM_CACHE_TTL = 300.0


def _get_wm_levels(
    symbol: str, last: int, m30_bars: Optional[List[Any]] = None, refresh: bool = False
) -> Dict[Freq, Dict[str, Any]]:
    """全量加载周线/月线引擎（递归链 W←D、M←W 需要），带缓存；last 为兼容保留。"""
    sym = _normalize_symbol(symbol)
    key = (sym, "full")
    now = time.time()
    cached = _WM_CACHE.get(key)
    if not refresh and cached is not None and now - cached[0] <= _WM_CACHE_TTL:
        return cached[1]
    out = _build_levels(sym, (Freq.W, Freq.M), refresh=refresh)
    _WM_CACHE[key] = (now, out)
    return out


def _build_parent_child_payload(
    symbol: str,
    parent_freq_str: str,
    child_freq_str: str,
    last: int,
    child_last: Optional[int],
    refresh: bool = False,
) -> Dict[str, Any]:
    parent_freq = _parse_freq(parent_freq_str)
    child_freq = _parse_freq(child_freq_str)
    if child_freq.seconds >= parent_freq.seconds:
        raise ValueError(f"次级别周期必须小于父级别周期: {parent_freq.label} → {child_freq.label}")
    last = max(60, min(MAX_BARS, int(last)))
    six, rec_bundle = _get_six_and_recursive(symbol, last, refresh=refresh)
    canonical = _normalize_symbol(symbol)

    # 周线/月线：按需加载并重建递归链，使 W←D、M←W 也可用（含 level_influence 的 W/M 级别）
    wm_loaded: Dict[Freq, Dict[str, Any]] = {}
    if parent_freq in (Freq.W, Freq.M) or child_freq in (Freq.W, Freq.M):
        base_sym = (six.get(Freq.D) or six.get(Freq.M30) or {}).get("canonical") or canonical
        m30_bars = six[Freq.M30]["bars"] if Freq.M30 in six else None
        wm_loaded = _get_wm_levels(base_sym, last, m30_bars, refresh=refresh)
        if wm_loaded:
            six = dict(six)
            six.update(wm_loaded)
            rec_bundle = _build_recursive_bundle(six, base_sym, last)

    rec_pick = _pick_recursive_level(rec_bundle, parent_freq, child_freq)
    rec_used = False
    rec_pick_info: Dict[str, Any] = {}
    if rec_pick is not None:
        p_engine = rec_pick["engine"]
        p_ctx = rec_pick["ctx"]
        p_report = rec_pick["report"]
        p_bars = list(getattr(p_engine, "raw_bars", None) or [])
        canonical = str(getattr(p_engine, "symbol", "") or canonical)
        rec_pick_info = rec_pick.get("info") or {}
        if p_ctx is None:
            p_ctx = AnalysisContext(p_engine, symbol=canonical, freq=parent_freq)
        if p_report is None:
            p_report = StockAnalyzer().analyze_context(p_ctx)
        p = {
            "bars": p_bars,
            "engine": p_engine,
            "ctx": p_ctx,
            "report": p_report,
            "source": f"pytdx {parent_freq.label}（递归构造：{child_freq.label}→{parent_freq.label}，全量）",
            "canonical": canonical,
            "recursive": True,
        }
        rec_used = True
    elif parent_freq in six:
        p = six[parent_freq]
        canonical = p["canonical"]
    else:
        p_bars, canonical, p_source = _load_bars(symbol, parent_freq, 0, full=True)
        p_engine = ChanEngine(symbol=canonical, freq=parent_freq).run(p_bars)
        p_ctx = AnalysisContext(p_engine, symbol=canonical, freq=parent_freq)
        p_report = StockAnalyzer().analyze_context(p_ctx)
        _attach_daily_from_30m(p_report, canonical, parent_freq, p_ctx)
        p = {
            "bars": p_bars,
            "engine": p_engine,
            "ctx": p_ctx,
            "report": p_report,
            "source": p_source,
            "canonical": canonical,
        }
    if child_freq in six:
        c = six[child_freq]
    else:
        c_bars, _, c_source = _load_bars(canonical, child_freq, 0, full=True)
        c_engine = ChanEngine(symbol=canonical, freq=child_freq).run(c_bars)
        c_ctx = AnalysisContext(c_engine, symbol=canonical, freq=child_freq)
        c_report = StockAnalyzer().analyze_context(c_ctx)
        _attach_daily_from_30m(c_report, canonical, child_freq, c_ctx)
        c = {
            "bars": c_bars,
            "engine": c_engine,
            "ctx": c_ctx,
            "report": c_report,
            "source": c_source,
            "canonical": canonical,
        }
    if not p["bars"] or not c["bars"]:
        raise ValueError("父级或次级别K线为空")

    # 显式次级别组合（相邻链未命中但属于合并/兼容口径，如 1d←30m）：即时构造递归级，
    # 使“子级已有数据影响父级”对任意显式选择同样成立；父级全历史保留。
    explicit_recursive = False
    if not rec_used and is_child_freq(parent_freq, child_freq):
        fn_lv = _load_build_recursive_level()
        if fn_lv is not None:
            try:
                rec_lv = fn_lv(p["engine"], c["engine"])
                r_engine = getattr(rec_lv, "engine", None)
                if r_engine is not None:
                    r_ctx = getattr(rec_lv, "ctx", None)
                    r_report = getattr(rec_lv, "report", None)
                    r_info = _as_dict(getattr(rec_lv, "info", None))
                    if r_ctx is None:
                        r_ctx = AnalysisContext(r_engine, symbol=canonical, freq=parent_freq)
                    if r_report is None:
                        r_report = StockAnalyzer().analyze_context(r_ctx)
                    # 父级原K线不裁剪，全量保留；递归结构以子级数据区间为准叠加
                    p_bars_full = list(getattr(p["engine"], "raw_bars", None) or p["bars"])
                    p = {
                        "bars": p_bars_full,
                        "engine": r_engine,
                        "ctx": r_ctx,
                        "report": r_report,
                        "source": f"pytdx {parent_freq.label}（显式次级别 {child_freq.label} 即时递归构造，全量）",
                        "canonical": canonical,
                        "recursive": True,
                    }
                    rec_pick_info = r_info
                    rec_used = True
                    explicit_recursive = True
                else:
                    # 递归级未产出时保持独立父级构造
                    pass
            except Exception:
                explicit_recursive = False

    pc = build_parent_child_report(p["ctx"], c["ctx"], p["report"], c["report"])

    # 级别影响：优先使用递归链的各级报告（M1 基部 + 递归父级别），保持与递归构造一致
    six_entries: List[tuple] = []
    available_freqs: set = set()
    if rec_bundle and rec_bundle.get("available"):
        lv_map = rec_bundle.get("levels_map") or {}
        m1 = six.get(Freq.M1)
        if m1 and m1.get("ctx") is not None and m1.get("report") is not None:
            six_entries.append((m1["report"], m1["ctx"]))
            available_freqs.add(Freq.M1)
        for tf in sorted(lv_map, key=lambda x: x.seconds):
            if (
                tf == parent_freq
                and explicit_recursive
                and p.get("report") is not None
                and p.get("ctx") is not None
            ):
                # 显式次级别即时递归构造：级别影响分析中的父级使用该递归结果
                six_entries.append((p["report"], p["ctx"]))
                available_freqs.add(tf)
                continue
            lv = lv_map[tf]
            if isinstance(lv, dict):
                lv_ctx, lv_rep = lv.get("ctx"), lv.get("report")
            else:
                lv_ctx, lv_rep = getattr(lv, "ctx", None), getattr(lv, "report", None)
            if lv_ctx is not None and lv_rep is not None:
                six_entries.append((lv_rep, lv_ctx))
                available_freqs.add(tf)
    fallback_entries = [
        (six[tf]["report"], six[tf]["ctx"])
        for tf in sorted(six, key=lambda x: x.seconds)
        if six[tf].get("report") is not None and six[tf].get("ctx") is not None
    ]
    li = None
    if len(six_entries) < 2:
        six_entries = fallback_entries
        available_freqs = set(six.keys())
    if len(six_entries) >= 2:
        focus = parent_freq if parent_freq in available_freqs else (Freq.D if Freq.D in available_freqs else None)
        try:
            li = build_level_influence(six_entries, focus_freq=focus)
        except Exception:
            try:
                fb_freqs = set(six.keys())
                fb_focus = parent_freq if parent_freq in fb_freqs else (Freq.D if Freq.D in fb_freqs else None)
                li = build_level_influence(fallback_entries, focus_freq=fb_focus) if len(fallback_entries) >= 2 else None
            except Exception:
                li = None

    rec_payload = rec_bundle.get("payload") if rec_bundle else None
    if rec_payload is not None:
        rec_payload = dict(rec_payload)
        try:
            default_child = child_freq_for(parent_freq)
        except Exception:
            default_child = None
        if rec_used and not explicit_recursive:
            used_note = (
                f"父级 {parent_freq.label} 使用相邻递归链级别（{child_freq.label}→{parent_freq.label}），"
                "父级全历史保留（自身回退 + 子级递归影响）"
            )
        elif explicit_recursive:
            used_note = (
                f"父级 {parent_freq.label} 按显式次级别 {child_freq.label} 即时递归构造（非相邻默认阶梯），"
                "子级已有数据影响父级笔段结构；父级全历史保留"
            )
        else:
            used_note = (
                f"父级 {parent_freq.label} 未命中递归链子级别（默认 {default_child.label if default_child else '?'}，"
                f"本次显式 {child_freq.label}），回退独立构造"
            )
        rec_payload["used"] = {
            "parent_freq": parent_freq.label,
            "child_freq": child_freq.label,
            "recursive_level_used": bool(rec_used),
            "explicit_recursive": bool(explicit_recursive),
            "parent_source": p["source"],
            "child_source": c["source"],
            "parent_influence": rec_pick_info.get("influence") if isinstance(rec_pick_info, dict) else None,
            "parent_coverage": rec_pick_info.get("coverage") if isinstance(rec_pick_info, dict) else None,
            "note": used_note,
        }
    p_strict = _strict_bsp_config(p["engine"])
    c_strict = _strict_bsp_config(c["engine"])
    p_assoc = _resolve_associativity(p["report"], p["ctx"])
    c_assoc = _resolve_associativity(c["report"], c["ctx"])
    p_payload = _serialize_chart(
        p["engine"],
        p["bars"],
        p["report"],
        canonical,
        parent_freq,
        p["source"],
        ctx=p["ctx"],
        associativity=p_assoc,
        recursive=rec_payload,
        strict_bsp=p_strict,
    )
    c_payload = _serialize_chart(
        c["engine"],
        c["bars"],
        c["report"],
        canonical,
        child_freq,
        c["source"],
        ctx=c["ctx"],
        associativity=c_assoc,
        recursive=rec_payload,
        strict_bsp=c_strict,
    )
    return {
        "symbol": canonical,
        "parent_freq": parent_freq.label,
        "child_freq": child_freq.label,
        "parent": p_payload,
        "child": c_payload,
        "parent_child": to_dict_safe(pc),
        "level_influence": to_dict_safe(li) if li is not None else None,
        "strict_bsp": p_strict,
        "associativity": p_assoc,
        "child_associativity": c_assoc,
        "recursive": rec_payload,
        "parent_recursive": {
            "used": bool(rec_used),
            "explicit": bool(explicit_recursive),
            "parent_freq": parent_freq.label,
            "child_freq": child_freq.label,
            "source": p["source"],
            "note": rec_payload.get("used", {}).get("note", "") if isinstance(rec_payload, dict) else "",
            "parent_coverage": rec_payload.get("used", {}).get("parent_coverage") if isinstance(rec_payload, dict) else None,
            "parent_influence": rec_payload.get("used", {}).get("parent_influence") if isinstance(rec_payload, dict) else None,
            "wm_loaded": [tf.label for tf in wm_loaded],
        },
    }


# ---------------------------------------------------------------------------
# 交易员视角：日线交易决策视图（轻量路径）
# 设计契约：.audit/trade_view_design.md（trade-view/v1）
# 日线全量 + 60m/30m 按需窗口 + 周/月重采样；不调用六级别/递归链全量加载。
# ---------------------------------------------------------------------------

# 子级窗口上下限：以 60m(120,480) 为基准，按每日根数等比放大（30m→240/960）
_TRADE_VIEW_CHILD_BOUNDS: Dict[str, tuple] = {
    "60m": (120, 480),
    "30m": (240, 960),
    "15m": (480, 1920),
    "5m": (1440, 5760),
}
_TRADE_VIEW_BUFFER_BARS = 20
_TRADE_VIEW_RECURSIVE_NOTE = (
    "交易决策轻量路径未构建六级别递归链（仅取 60m/30m 所需窗口）；"
    "需完整递归链请切换子级别（如 15m）或取消父子级别后重新加载。"
)


def _trade_view_recursive_stub(symbol: str, freq_label: str) -> Dict[str, Any]:
    """为轻量交易视图的图表负载生成显式「未构建递归链」占位（字段与 recursive.py 兼容）。"""
    return {
        "available": False,
        "source": "trade_view 轻量路径",
        "symbol": symbol,
        "freq": freq_label,
        "base": None,
        "levels": [],
        "chain": [],
        "summary": "",
        "note": _TRADE_VIEW_RECURSIVE_NOTE,
    }


def _load_build_trade_view():
    """按需加载 trade_view.build_trade_view（模块可能稍后落盘；缺失返回 None）。"""
    for modname in ("chan_fusion.analyzers.trade_view", "chan_fusion.analyzers"):
        try:
            mod = __import__(modname, fromlist=["build_trade_view"])
        except Exception:
            continue
        fn = getattr(mod, "build_trade_view", None)
        if callable(fn):
            return fn
    return None


def _line_begin_raw_idx(line: Any) -> Optional[int]:
    """防御式取笔/线段的起点原始K线下标（begin_raw.idx）。"""
    raw = getattr(line, "begin_raw", None)
    idx = getattr(raw, "idx", None)
    if idx is None:
        begin = getattr(line, "begin", None)
        idx = getattr(begin, "idx", None)
    try:
        return int(idx) if idx is not None else None
    except Exception:
        return None


def compute_child_window(ctx: Any, child_freq: Any) -> Dict[str, Any]:
    """按需确定子级取数窗口（设计 2.3）。

    基准：当前最新线段起点 / 当前最新笔起点（取较早者），再前推 20 根日线 buffer；
    映射：`bars_per_day = 240 / child_freq.minutes`，交易日 ≈ 自然日 × 0.7；
    `last = clamp(ceil(anchor_days * bars_per_day * 1.3) + 40, lo, hi)`，
    并保证窗口覆盖 buffer 起点（`need = ceil(cover_days * bars_per_day) + 10`）。
    返回 {"last", "start_dt", "end_dt", "reason", ...}（额外字段供 /api/trade_view 透传）。
    """
    try:
        cf = _parse_freq(child_freq)
    except Exception:
        cf = Freq.M60
    bars = list(getattr(ctx, "raw_bars", None) or getattr(getattr(ctx, "engine", None), "raw_bars", None) or [])
    if not bars:
        raise ValueError("日线K线为空，无法计算子级窗口")
    n = len(bars)

    try:
        segs = list(getattr(ctx, "segs", None) or [])
    except Exception:
        segs = []
    try:
        bis = list(getattr(ctx, "bis", None) or [])
    except Exception:
        bis = []
    seg_idx = _line_begin_raw_idx(segs[-1]) if segs else None
    bi_idx = _line_begin_raw_idx(bis[-1]) if bis else None

    anchor_idx: Optional[int] = None
    anchor_kind = ""
    for kind, idx in (("seg", seg_idx), ("bi", bi_idx)):
        if idx is None or idx < 0 or idx >= n:
            continue
        if anchor_idx is None or idx < anchor_idx:
            anchor_idx = idx
            anchor_kind = kind
    if anchor_idx is None:
        anchor_idx = max(0, n - _TRADE_VIEW_BUFFER_BARS)
        anchor_kind = "fallback"
    anchor_idx = min(anchor_idx, n - 1)
    start_idx = max(0, anchor_idx - _TRADE_VIEW_BUFFER_BARS)

    anchor_dt = bars[anchor_idx].dt
    start_dt = bars[start_idx].dt
    end_dt = bars[-1].dt
    minutes = float(getattr(cf, "minutes", None) or 60)
    bars_per_day = max(1.0, 240.0 / minutes)
    anchor_days = max(1.0, (end_dt - anchor_dt).days * 0.7)
    cover_days = max(1.0, (end_dt - start_dt).days * 0.7)
    base_bars = int(math.ceil(anchor_days * bars_per_day * 1.3)) + 40
    cover_need = int(math.ceil(cover_days * bars_per_day)) + 10
    lo, hi = _TRADE_VIEW_CHILD_BOUNDS.get(cf.label, (120, 960))
    last = max(lo, min(hi, max(base_bars, cover_need)))

    anchor_date = _fmt_dt(anchor_dt, True)
    start_date = _fmt_dt(start_dt, True)
    end_date = _fmt_dt(end_dt, True)

    def _date_of(idx: Optional[int]) -> str:
        if idx is None or idx < 0 or idx >= n:
            return "-"
        return _fmt_dt(bars[idx].dt, True)

    anchor_src = {"seg": "最新线段起点", "bi": "最新笔起点", "fallback": "末尾兜底"}.get(anchor_kind, "起点")
    reason = (
        f"{anchor_src} {anchor_date}（段起点 {_date_of(seg_idx)} / 笔起点 {_date_of(bi_idx)}，取较早者），"
        f"前推 {_TRADE_VIEW_BUFFER_BARS} 根日线 buffer 至 {start_date}；交易日≈自然日×0.7，"
        f"{cf.label} 每日约 {bars_per_day:g} 根：基准 {base_bars} 根、覆盖至 buffer 起点至少 {cover_need} 根，"
        f"取 {last} 根（允许范围 {lo}-{hi}）"
    )
    return {
        "last": int(last),
        "start_dt": start_date,
        "end_dt": end_date,
        "reason": reason,
        "child_freq": cf.label,
        "anchor_kind": anchor_kind,
        "anchor_idx": int(anchor_idx),
        "anchor_dt": anchor_date,
        "buffer_bars": _TRADE_VIEW_BUFFER_BARS,
        "start_idx": int(start_idx),
        "bars_per_day": round(bars_per_day, 2),
        "base_bars": int(base_bars),
        "cover_need": int(cover_need),
        "bounds": [int(lo), int(hi)],
        "parent_bars": int(n),
    }


def _build_trade_view_payload(
    symbol: str,
    freq_str: str = "1d",
    child_freq_str: str = "60m",
    child_aux_freq_str: str = "30m",
    child_last: Optional[int] = None,
    aux_last: Optional[int] = None,
    refresh: bool = False,
) -> Dict[str, Any]:
    """轻量交易决策视图：日线全量 + 60m/30m 按需窗口 + 周/月重采样；不走六级别/递归链。

    refresh=True 时跳过 pytdx 15 秒缓存强制拉取最新 K 线（交易时段每分钟自动刷新用）。
    """
    t_all = time.time()
    timings: Dict[str, float] = {}
    parent_freq = _parse_freq(freq_str or "1d")
    if parent_freq != Freq.D:
        raise ValueError(
            f"交易决策视图当前仅支持日线（freq=1d）作为父级，收到 freq={freq_str!r}；"
            "其他周期请使用 /api/chart 或 /api/parent_child"
        )
    try:
        child_freq = _parse_freq(child_freq_str or "60m")
    except Exception:
        child_freq = Freq.M60
    if child_freq.seconds >= parent_freq.seconds:
        child_freq = Freq.M60
    aux_freq: Optional[Freq] = None
    aux_text = str(child_aux_freq_str or "").strip().lower()
    if aux_text not in ("", "none", "off", "0", "false", "no"):
        try:
            aux_freq = _parse_freq(child_aux_freq_str)
        except Exception:
            aux_freq = None
        if aux_freq is not None and (aux_freq.seconds >= parent_freq.seconds or aux_freq == child_freq):
            aux_freq = None
    sym = _normalize_symbol(symbol or "sz002565")

    # 1) 日线全量（父级 + 周/月重采样基础）
    t = time.time()
    daily_bars, canonical, daily_source = _load_bars(sym, Freq.D, 0, full=True, refresh=refresh)
    timings["load_parent"] = round(time.time() - t, 3)
    if not daily_bars:
        raise ValueError(f"日线K线为空：{sym}")
    t = time.time()
    d_engine = ChanEngine(symbol=canonical, freq=Freq.D).run(daily_bars)
    d_ctx = AnalysisContext(d_engine, symbol=canonical, freq=Freq.D)
    d_report = StockAnalyzer().analyze_context(d_ctx)
    timings["analyze_parent"] = round(time.time() - t, 3)

    # 2) 子级按需窗口（60m/30m）
    win_child = compute_child_window(d_ctx, child_freq)
    req_child = int(win_child["last"])
    if child_last is not None:
        req_child = max(60, min(2000, int(child_last)))
    t = time.time()
    c_bars, _, c_source = _load_bars(canonical, child_freq, req_child, full=False, refresh=refresh)
    timings["load_child"] = round(time.time() - t, 3)
    c_engine = c_ctx = c_report = None
    if c_bars:
        t = time.time()
        c_engine = ChanEngine(symbol=canonical, freq=child_freq).run(c_bars)
        c_ctx = AnalysisContext(c_engine, symbol=canonical, freq=child_freq)
        c_report = StockAnalyzer().analyze_context(c_ctx)
        timings["analyze_child"] = round(time.time() - t, 3)

    aux_win: Optional[Dict[str, Any]] = None
    aux_bars: List[Any] = []
    aux_engine = aux_ctx = aux_report = None
    aux_source = ""
    req_aux = 0
    if aux_freq is not None:
        aux_win = compute_child_window(d_ctx, aux_freq)
        req_aux = int(aux_win["last"])
        if aux_last is not None:
            req_aux = max(60, min(4000, int(aux_last)))
        t = time.time()
        aux_bars, _, aux_source = _load_bars(canonical, aux_freq, req_aux, full=False, refresh=refresh)
        timings["load_child_aux"] = round(time.time() - t, 3)
        if aux_bars:
            t = time.time()
            aux_engine = ChanEngine(symbol=canonical, freq=aux_freq).run(aux_bars)
            aux_ctx = AnalysisContext(aux_engine, symbol=canonical, freq=aux_freq)
            aux_report = StockAnalyzer().analyze_context(aux_ctx)
            timings["analyze_child_aux"] = round(time.time() - t, 3)

    # 3) 周/月：由日线重采样（辅助；不额外联网）
    parent_ctxs: List[Any] = []
    parent_reports: List[Any] = []
    aux_wm: List[Dict[str, Any]] = []
    t = time.time()
    for wf, label_zh in ((Freq.W, "周线"), (Freq.M, "月线")):
        try:
            wm_bars = resample_bars(daily_bars, wf, market=Market.ASHARE, drop_unfinished=False)
            if not wm_bars:
                aux_wm.append({"freq": label_zh, "bars": 0})
                continue
            wm_engine = ChanEngine(symbol=canonical, freq=wf).run(wm_bars)
            wm_ctx = AnalysisContext(wm_engine, symbol=canonical, freq=wf)
            wm_report = StockAnalyzer().analyze_context(wm_ctx)
            parent_ctxs.append(wm_ctx)
            parent_reports.append(wm_report)
            aux_wm.append(
                {
                    "freq": label_zh,
                    "bars": len(wm_bars),
                    "start": _fmt_dt(wm_bars[0].dt, True),
                    "end": _fmt_dt(wm_bars[-1].dt, True),
                }
            )
        except Exception as exc:  # noqa: BLE001
            aux_wm.append({"freq": label_zh, "bars": 0, "error": str(exc)})
    timings["analyze_parent_aux_wm"] = round(time.time() - t, 3)

    # 4) 窗口说明（供 build_trade_view 写入 trade_view.window / 前端展示）
    recent_start = _fmt_dt(daily_bars[int(win_child["anchor_idx"])].dt, True)
    recent_bars = len(daily_bars) - int(win_child["anchor_idx"])
    child_win_info: Dict[str, Any] = {
        "freq": child_freq.label,
        "bars": len(c_bars),
        "start": _fmt_dt(c_bars[0].dt, True) if c_bars else "",
        "end": _fmt_dt(c_bars[-1].dt, True) if c_bars else "",
        "required_bars": req_child,
        "reason": win_child["reason"],
        "source": c_source if c_bars else "",
        "window": win_child,
    }
    window_desc: Dict[str, Any] = {
        "parent_bars": len(daily_bars),
        "parent_start": _fmt_dt(daily_bars[0].dt, True),
        "parent_end": _fmt_dt(daily_bars[-1].dt, True),
        "recent_start": recent_start,
        "recent_bars": recent_bars,
        "child": child_win_info,
        "aux": [
            {"freq": item.get("freq", ""), "bars": item.get("bars", 0), "start": item.get("start", ""), "end": item.get("end", "")}
            for item in aux_wm
        ],
    }
    if aux_win is not None:
        window_desc["child_aux"] = {
            "freq": aux_freq.label,
            "bars": len(aux_bars),
            "start": _fmt_dt(aux_bars[0].dt, True) if aux_bars else "",
            "end": _fmt_dt(aux_bars[-1].dt, True) if aux_bars else "",
            "required_bars": req_aux,
            "reason": aux_win["reason"],
            "source": aux_source if aux_bars else "",
            "window": aux_win,
        }

    data_sources = {
        "parent": daily_source,
        "child": c_source if c_bars else "",
        "child_aux": aux_source if aux_bars else "",
        "parent_aux": [f"{it.get('freq')}:{it.get('bars', 0)}bars" for it in aux_wm],
    }
    base_meta: Dict[str, Any] = {
        "timings": timings,
        "window": window_desc,
        "data_sources": data_sources,
        "lightweight": True,
        "note": "轻量路径：日线全量 + 60m/30m 按需窗口 + 周/月重采样；未调用六级别/递归链",
    }
    as_of = _fmt_dt(daily_bars[-1].dt, True)

    fn = _load_build_trade_view()
    if fn is None:
        timings["total"] = round(time.time() - t_all, 3)
        return {
            "ok": False,
            "unavailable": True,
            "error": "交易决策模块尚未就绪：未找到 chan_fusion.analyzers.trade_view.build_trade_view",
            "symbol": canonical,
            "freq": parent_freq.label,
            "as_of": as_of,
            "trade_view": None,
            "chart": None,
            "meta": dict(base_meta, module_ready=False),
        }

    # 5) 核心交易视图
    child_ctxs = [x for x in (c_ctx, aux_ctx) if x is not None]
    child_reports = [x for x in (c_report, aux_report) if x is not None]
    t = time.time()
    try:
        tv_raw = fn(
            d_ctx,
            report=d_report,
            child_ctxs=child_ctxs or None,
            child_reports=child_reports or None,
            parent_ctxs=parent_ctxs or None,
            parent_reports=parent_reports or None,
            window=window_desc,
        )
    except Exception as exc:  # noqa: BLE001
        timings["build_trade_view"] = round(time.time() - t, 3)
        timings["total"] = round(time.time() - t_all, 3)
        raise ValueError(f"build_trade_view 执行失败：{exc}") from exc
    timings["build_trade_view"] = round(time.time() - t, 3)
    trade_view = _as_dict(tv_raw)
    if not trade_view:
        raise ValueError("build_trade_view 返回空结果")
    trade_view.setdefault("available", True)
    trade_view.setdefault("symbol", canonical)
    trade_view.setdefault("freq", "日线")
    trade_view.setdefault("as_of", as_of)
    trade_view.setdefault("window", window_desc)

    # 6) 图表序列化（复用 _serialize_chart；父=日线全量，子=按需窗口）
    t = time.time()
    p_assoc = _resolve_associativity(d_report, d_ctx)
    p_payload = _serialize_chart(
        d_engine,
        daily_bars,
        d_report,
        canonical,
        Freq.D,
        daily_source,
        ctx=d_ctx,
        associativity=p_assoc,
        recursive=_trade_view_recursive_stub(canonical, parent_freq.label),
        strict_bsp=_strict_bsp_config(d_engine),
    )
    c_payload = None
    if c_engine is not None and c_ctx is not None and c_report is not None:
        c_assoc = _resolve_associativity(c_report, c_ctx)
        c_payload = _serialize_chart(
            c_engine,
            c_bars,
            c_report,
            canonical,
            child_freq,
            c_source,
            ctx=c_ctx,
            associativity=c_assoc,
            recursive=_trade_view_recursive_stub(canonical, child_freq.label),
            strict_bsp=_strict_bsp_config(c_engine),
        )
    timings["serialize_charts"] = round(time.time() - t, 3)
    timings["total"] = round(time.time() - t_all, 3)

    return {
        "ok": True,
        "symbol": canonical,
        "freq": parent_freq.label,
        "freq_zh": "日线",
        "as_of": as_of,
        "trade_view": trade_view,
        "chart": {
            "parent": p_payload,
            "child": c_payload,
            "parent_freq": parent_freq.label,
            "child_freq": child_freq.label,
            "child_aux_freq": aux_freq.label if aux_freq is not None else None,
        },
        "meta": dict(base_meta, module_ready=True, child_aux_available=bool(aux_bars)),
    }


def _build_decision_payload(
    symbol: str,
    freq_str: str = "1d",
    child_freq_str: str = "60m",
    child_aux_freq_str: str = "30m",
    child_last: Optional[int] = None,
    aux_last: Optional[int] = None,
    refresh: bool = False,
    include_chart: bool = False,
) -> Dict[str, Any]:
    """纯决策 API：输入代码 → 加载最新 K 线 → 返回 ①结构定位 ②空仓视角 ③持仓视角 ④父子联合。

    与 _build_trade_view_payload 的区别：默认不携带 chart 序列化负载（include_chart=False 时
    不做 K 线/分型/买卖点序列化），响应体大幅减小，适合程序化调用。
    refresh=True 时跳过 pytdx 15 秒缓存强制拉取最新 K 线。
    返回结构见 .audit/decision_api.md（decision-api/v1）。
    """
    t_all = time.time()
    timings: Dict[str, float] = {}
    parent_freq = _parse_freq(freq_str or "1d")
    if parent_freq != Freq.D:
        raise ValueError(
            f"决策 API 当前仅支持日线（freq=1d）作为父级，收到 freq={freq_str!r}；"
            "其他周期请使用 /api/chart 或 /api/parent_child"
        )
    try:
        child_freq = _parse_freq(child_freq_str or "60m")
    except Exception:
        child_freq = Freq.M60
    if child_freq.seconds >= parent_freq.seconds:
        child_freq = Freq.M60
    aux_freq: Optional[Freq] = None
    aux_text = str(child_aux_freq_str or "").strip().lower()
    if aux_text not in ("", "none", "off", "0", "false", "no"):
        try:
            aux_freq = _parse_freq(child_aux_freq_str)
        except Exception:
            aux_freq = None
        if aux_freq is not None and (aux_freq.seconds >= parent_freq.seconds or aux_freq == child_freq):
            aux_freq = None
    sym = _normalize_symbol(symbol or "sz002565")

    # 1) 日线全量（父级 + 周/月重采样基础；refresh=True 跳过 15s 缓存取最新 K 线）
    t = time.time()
    daily_bars, canonical, daily_source = _load_bars(sym, Freq.D, 0, full=True, refresh=refresh)
    timings["load_parent"] = round(time.time() - t, 3)
    if not daily_bars:
        raise ValueError(f"日线K线为空：{sym}")
    t = time.time()
    d_engine = ChanEngine(symbol=canonical, freq=Freq.D).run(daily_bars)
    d_ctx = AnalysisContext(d_engine, symbol=canonical, freq=Freq.D)
    d_report = StockAnalyzer().analyze_context(d_ctx)
    timings["analyze_parent"] = round(time.time() - t, 3)

    # 2) 子级按需窗口（60m/30m）
    win_child = compute_child_window(d_ctx, child_freq)
    req_child = int(win_child["last"])
    if child_last is not None:
        req_child = max(60, min(2000, int(child_last)))
    t = time.time()
    c_bars, _, c_source = _load_bars(canonical, child_freq, req_child, full=False, refresh=refresh)
    timings["load_child"] = round(time.time() - t, 3)
    c_engine = c_ctx = c_report = None
    if c_bars:
        t = time.time()
        c_engine = ChanEngine(symbol=canonical, freq=child_freq).run(c_bars)
        c_ctx = AnalysisContext(c_engine, symbol=canonical, freq=child_freq)
        c_report = StockAnalyzer().analyze_context(c_ctx)
        timings["analyze_child"] = round(time.time() - t, 3)

    aux_bars: List[Any] = []
    aux_ctx = aux_report = None
    aux_source = ""
    req_aux = 0
    if aux_freq is not None:
        aux_win = compute_child_window(d_ctx, aux_freq)
        req_aux = int(aux_win["last"])
        if aux_last is not None:
            req_aux = max(60, min(4000, int(aux_last)))
        t = time.time()
        aux_bars, _, aux_source = _load_bars(canonical, aux_freq, req_aux, full=False, refresh=refresh)
        timings["load_child_aux"] = round(time.time() - t, 3)
        if aux_bars:
            t = time.time()
            aux_engine = ChanEngine(symbol=canonical, freq=aux_freq).run(aux_bars)
            aux_ctx = AnalysisContext(aux_engine, symbol=canonical, freq=aux_freq)
            aux_report = StockAnalyzer().analyze_context(aux_ctx)
            timings["analyze_child_aux"] = round(time.time() - t, 3)

    # 3) 周/月：由日线重采样（辅助；不额外联网）
    parent_ctxs: List[Any] = []
    parent_reports: List[Any] = []
    aux_wm: List[Dict[str, Any]] = []
    t = time.time()
    for wf, label_zh in ((Freq.W, "周线"), (Freq.M, "月线")):
        try:
            wm_bars = resample_bars(daily_bars, wf, market=Market.ASHARE, drop_unfinished=False)
            if not wm_bars:
                aux_wm.append({"freq": label_zh, "bars": 0})
                continue
            wm_engine = ChanEngine(symbol=canonical, freq=wf).run(wm_bars)
            wm_ctx = AnalysisContext(wm_engine, symbol=canonical, freq=wf)
            wm_report = StockAnalyzer().analyze_context(wm_ctx)
            parent_ctxs.append(wm_ctx)
            parent_reports.append(wm_report)
            aux_wm.append(
                {
                    "freq": label_zh,
                    "bars": len(wm_bars),
                    "start": _fmt_dt(wm_bars[0].dt, True),
                    "end": _fmt_dt(wm_bars[-1].dt, True),
                }
            )
        except Exception as exc:  # noqa: BLE001
            aux_wm.append({"freq": label_zh, "bars": 0, "error": str(exc)})
    timings["analyze_parent_aux_wm"] = round(time.time() - t, 3)

    # 4) 窗口说明（透传给 build_trade_view 写入 trade_view.window）
    recent_start = _fmt_dt(daily_bars[int(win_child["anchor_idx"])].dt, True)
    recent_bars = len(daily_bars) - int(win_child["anchor_idx"])
    child_win_info: Dict[str, Any] = {
        "freq": child_freq.label,
        "bars": len(c_bars),
        "start": _fmt_dt(c_bars[0].dt, True) if c_bars else "",
        "end": _fmt_dt(c_bars[-1].dt, True) if c_bars else "",
        "required_bars": req_child,
        "reason": win_child["reason"],
        "source": c_source if c_bars else "",
        "window": win_child,
    }
    window_desc: Dict[str, Any] = {
        "parent_bars": len(daily_bars),
        "parent_start": _fmt_dt(daily_bars[0].dt, True),
        "parent_end": _fmt_dt(daily_bars[-1].dt, True),
        "recent_start": recent_start,
        "recent_bars": recent_bars,
        "child": child_win_info,
        "aux": [
            {"freq": item.get("freq", ""), "bars": item.get("bars", 0), "start": item.get("start", ""), "end": item.get("end", "")}
            for item in aux_wm
        ],
    }
    if aux_freq is not None:
        window_desc["child_aux"] = {
            "freq": aux_freq.label,
            "bars": len(aux_bars),
            "start": _fmt_dt(aux_bars[0].dt, True) if aux_bars else "",
            "end": _fmt_dt(aux_bars[-1].dt, True) if aux_bars else "",
            "required_bars": req_aux,
            "source": aux_source if aux_bars else "",
        }

    data_sources = {
        "parent": daily_source,
        "child": c_source if c_bars else "",
        "child_aux": aux_source if aux_bars else "",
        "parent_aux": [f"{it.get('freq')}:{it.get('bars', 0)}bars" for it in aux_wm],
    }
    as_of = _fmt_dt(daily_bars[-1].dt, True)

    # 5) 核心交易视图（决策四模块都在这里）
    fn = _load_build_trade_view()
    if fn is None:
        timings["total"] = round(time.time() - t_all, 3)
        return {
            "ok": False,
            "unavailable": True,
            "error": "交易决策模块尚未就绪：未找到 chan_fusion.analyzers.trade_view.build_trade_view",
            "symbol": canonical,
            "freq": parent_freq.label,
            "as_of": as_of,
            "decision": None,
            "meta": dict(data_sources, timings=timings, module_ready=False, version="decision-api/v1"),
        }

    child_ctxs = [x for x in (c_ctx, aux_ctx) if x is not None]
    child_reports = [x for x in (c_report, aux_report) if x is not None]
    t = time.time()
    try:
        tv_raw = fn(
            d_ctx,
            report=d_report,
            child_ctxs=child_ctxs or None,
            child_reports=child_reports or None,
            parent_ctxs=parent_ctxs or None,
            parent_reports=parent_reports or None,
            window=window_desc,
        )
    except Exception as exc:  # noqa: BLE001
        timings["build_trade_view"] = round(time.time() - t, 3)
        timings["total"] = round(time.time() - t_all, 3)
        raise ValueError(f"build_trade_view 执行失败：{exc}") from exc
    timings["build_trade_view"] = round(time.time() - t, 3)
    trade_view = _as_dict(tv_raw)
    if not trade_view:
        raise ValueError("build_trade_view 返回空结果")
    trade_view.setdefault("available", True)
    trade_view.setdefault("symbol", canonical)
    trade_view.setdefault("freq", "日线")
    trade_view.setdefault("as_of", as_of)
    trade_view.setdefault("window", window_desc)

    timings["total"] = round(time.time() - t_all, 3)

    decision = {
        "symbol": canonical,
        "freq": parent_freq.label,
        "freq_zh": "日线",
        "as_of": as_of,
        "current_price": trade_view.get("current_price"),
        "headline": trade_view.get("headline", ""),
        # ① 结构定位
        "structure": trade_view.get("structure_now"),
        # ② 空仓视角
        "empty_position": trade_view.get("empty_position"),
        # ③ 持仓视角
        "holding": trade_view.get("holding"),
        # ④ 父子联合
        "joint": trade_view.get("joint"),
        "risk_notes": trade_view.get("risk_notes"),
        "window": trade_view.get("window"),
    }

    payload: Dict[str, Any] = {
        "ok": True,
        "version": "decision-api/v1",
        "symbol": canonical,
        "freq": parent_freq.label,
        "freq_zh": "日线",
        "as_of": as_of,
        "refreshed": bool(refresh),
        "decision": decision,
        "trade_view": trade_view,
        "meta": {
            "timings": timings,
            "data_sources": data_sources,
            "lightweight": True,
            "note": "决策 API：日线全量 + 60m/30m 按需窗口 + 周/月重采样；未调用六级别/递归链",
            "module_ready": True,
            "child_aux_available": bool(aux_bars),
            "chart_included": bool(include_chart),
        },
    }
    if include_chart:
        # 可选：附带日线+子级序列化图表（与 /api/trade_view 的 chart 同构，体积较大）
        t = time.time()
        p_assoc = _resolve_associativity(d_report, d_ctx)
        p_payload = _serialize_chart(
            d_engine,
            daily_bars,
            d_report,
            canonical,
            Freq.D,
            daily_source,
            ctx=d_ctx,
            associativity=p_assoc,
            recursive=_trade_view_recursive_stub(canonical, parent_freq.label),
            strict_bsp=_strict_bsp_config(d_engine),
        )
        c_payload = None
        if c_engine is not None and c_ctx is not None and c_report is not None:
            c_assoc = _resolve_associativity(c_report, c_ctx)
            c_payload = _serialize_chart(
                c_engine,
                c_bars,
                c_report,
                canonical,
                child_freq,
                c_source,
                ctx=c_ctx,
                associativity=c_assoc,
                recursive=_trade_view_recursive_stub(canonical, child_freq.label),
                strict_bsp=_strict_bsp_config(c_engine),
            )
        timings["serialize_charts"] = round(time.time() - t, 3)
        payload["chart"] = {
            "parent": p_payload,
            "child": c_payload,
            "parent_freq": parent_freq.label,
            "child_freq": child_freq.label,
            "child_aux_freq": aux_freq.label if aux_freq is not None else None,
        }
    return payload


def _trading_session_info(now: Optional[datetime] = None) -> Dict[str, Any]:
    """A 股交易时段状态（北京时间；周一至周五 09:25-11:30 / 13:00-15:00 视为交易时段）。

    09:25 起算覆盖集合竞价与 09:30 首根 1 分钟 K 线；15:00 收盘即退出。
    节假日不单独判断（若行情源无新数据，前端连续 3 次 as_of 未变自动退避到 5 分钟）。
    """
    cur = now or datetime.now()
    wd = cur.weekday()
    minutes = cur.hour * 60 + cur.minute
    refresh_sec = 60
    if wd >= 5:
        session, label, trading = "weekend", "周末休市", False
    elif minutes < 9 * 60 + 15:
        session, label, trading = "pre_open", "未开盘", False
    elif minutes < 9 * 60 + 25:
        session, label, trading = "auction", "集合竞价", True
    elif minutes < 9 * 60 + 30:
        session, label, trading = "pre_open", "开盘前", True
    elif minutes <= 11 * 60 + 30:
        session, label, trading = "trading", "交易中", True
    elif minutes < 13 * 60:
        session, label, trading = "lunch_break", "午间休市", False
    elif minutes <= 15 * 60:
        session, label, trading = "trading", "交易中", True
    else:
        session, label, trading = "closed", "已收盘", False
    return {
        "now": cur.strftime("%Y-%m-%d %H:%M:%S"),
        "weekday": wd,
        "session": session,
        "label": label,
        "is_trading": bool(trading),
        "refresh_sec": refresh_sec,
        "windows": ["09:25-11:30", "13:00-15:00"],
        "tz": "Asia/Shanghai",
        "note": "交易时段每 60 秒自动刷新 K 线并重算缠论结构；非交易时段暂停（节假日由数据未更新自动退避）",
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "ChanFusionWeb/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        sys.stderr.write("[web] " + (fmt % args) + "\n")

    def _send_json(self, payload: Any, status: int = 200) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            # 浏览器刷新/取消请求会提前断开连接；属正常现象，静默忽略避免刷屏 traceback
            return

    def _send_file(self, path: Path) -> None:
        if not path.exists() or not path.is_file():
            self.send_error(404, "Not Found")
            return
        ctype = {
            ".html": "text/html; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".json": "application/json; charset=utf-8",
            ".svg": "image/svg+xml",
            ".png": "image/png",
            ".ico": "image/x-icon",
        }.get(path.suffix.lower(), "application/octet-stream")
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        route = parsed.path
        qs = parse_qs(parsed.query)

        def q(key: str, default: str = "") -> str:
            vals = qs.get(key)
            return vals[0] if vals else default

        try:
            if route == "/api/meta":
                self._send_json(
                    {
                        "default_symbol": "sz002565",
                        "default_freq": "1d",
                        "default_last": 600,
                        "freqs": [
                            {"value": "1d", "label": "日线"},
                            {"value": "1w", "label": "周线"},
                            {"value": "1M", "label": "月线"},
                            {"value": "1m", "label": "1分钟(真实快照)"},
                            {"value": "5m", "label": "5分钟"},
                            {"value": "15m", "label": "15分钟"},
                            {"value": "30m", "label": "30分钟"},
                            {"value": "60m", "label": "60分钟"},
                        ],
                        "quick_symbols": ["sz002565", "sh600519", "sz002104", "sz000001", "sh601318", "sz000858"],
                        "tdx_symbol_count": len(_all_symbols()),
                        "fixture_1m": FIXTURE_1M.exists(),
                        "parent_child": {
                            "enabled": True,
                            "default_parent": "1d",
                            "default_child": "60m",
                            "child_map": {
                                "1d": "60m", "1w": "1d", "1M": "1w",
                                "60m": "30m", "30m": "15m", "15m": "5m", "5m": "1m",
                            },
                            "lesson_child_map": {"1d": "30m"},
                            "explicit_child_supported": True,
                            "full_history": True,
                            "note": "默认相邻递归阶梯：日←60m←30m←15m←5m←1m；显式选择旧口径子级别（如 1d←30m）时即时递归构造",
                        },
                        "strict_bsp": _strict_bsp_config(None),
                        "associativity": {
                            "available": True,
                            "sources": [
                                "report.structure_type.associativity",
                                "report.structure_type.multi_interpretation.associativity",
                                "reorganize_by_associativity(ctx)",
                            ],
                            "fallback_available": _load_reorganize_associativity() is not None,
                            "note": "131-135课结合律：优先读报告字段，缺失时服务端回退现场重算",
                        },
                        "recursive": {
                            "available": _load_build_recursive_chain() is not None,
                            "base": "1m",
                            "levels": [
                                {"parent": "5m", "child": "1m"},
                                {"parent": "15m", "child": "5m"},
                                {"parent": "30m", "child": "15m"},
                                {"parent": "60m", "child": "30m"},
                                {"parent": "1d", "child": "60m"},
                                {"parent": "1w", "child": "1d"},
                                {"parent": "1M", "child": "1w"},
                            ],
                            "helpers": [],
                            "ladder": ["1m", "5m", "15m", "30m", "60m", "1d", "1w", "1M"],
                            "full_history": True,
                            "wm_on_demand": True,
                            "note": (
                                "相邻递归阶梯：5m←1m、15m←5m、30m←15m、60m←30m、1d←60m、1w←1d、1M←1w；"
                                "各周期在翻页可得数量内取全量；父级全历史保留（自身回退 + 子级已有数据递归影响）；"
                                "单级别与父子级别模式均自动构造递归链；W/M 在父级或次级别涉及周/月线时按需加载"
                            ),
                        },
                        "features": {
                            "strict_bsp": True,
                            "associativity": True,
                            "recursive": _load_build_recursive_chain() is not None,
                            "recursive_wm": True,
                            "signal_meta": True,
                        },
                    }
                )
                return
            if route == "/api/symbols":
                query = q("q").strip().lower()
                syms = _all_symbols()
                out: List[str] = []
                if query:
                    digits = "".join(ch for ch in query if ch.isdigit())
                    if len(digits) == 6:
                        try:
                            cand = _normalize_symbol(digits)
                            if cand in syms:
                                out.append(cand)
                        except Exception:
                            pass
                    for s in syms:
                        if query in s and s not in out:
                            out.append(s)
                            if len(out) >= 40:
                                break
                else:
                    out = syms[:30]
                self._send_json({"symbols": out, "total": len(syms)})
                return
            if route == "/api/trade_view":
                # 轻量交易决策视图：日线全量 + 60m/30m 按需窗口 + 周/月重采样（不走六级别/递归链）
                symbol = q("symbol", "sz002565")
                freq = q("freq", "1d")
                child = q("child", "60m")
                child_aux = q("child_aux", "")
                if not child_aux:
                    child_aux = "none" if _parse_freq(child) == Freq.M30 else "30m"
                try:
                    child_last = int(q("child_last", "")) if q("child_last", "") else None
                except ValueError:
                    child_last = None
                try:
                    aux_last = int(q("aux_last", "")) if q("aux_last", "") else None
                except ValueError:
                    aux_last = None
                # refresh=1：跳过 pytdx 15s 缓存，强制拉取最新 K 线（交易时段每分钟自动刷新）
                refresh = q("refresh", "").strip().lower() in ("1", "true", "yes", "on")
                payload = _build_trade_view_payload(
                    symbol, freq, child, child_aux, child_last, aux_last, refresh=refresh
                )
                self._send_json(payload)
                return
            if route == "/api/decision":
                # 纯决策 API：输入代码 → 加载最新K线 → 返回 ①结构定位 ②空仓视角 ③持仓视角 ④父子联合
                # 与 /api/trade_view 同一计算路径，但默认不带 chart 序列化负载（体积小，适合程序化调用）。
                symbol = q("symbol", "sz002565")
                freq = q("freq", "1d")
                child = q("child", "60m")
                child_aux = q("child_aux", "")
                if not child_aux:
                    child_aux = "none" if _parse_freq(child) == Freq.M30 else "30m"
                try:
                    child_last = int(q("child_last", "")) if q("child_last", "") else None
                except ValueError:
                    child_last = None
                try:
                    aux_last = int(q("aux_last", "")) if q("aux_last", "") else None
                except ValueError:
                    aux_last = None
                # refresh=1：跳过 pytdx 15s 缓存，强制拉取最新K线；chart=1：附带日线/子级图表序列化
                refresh = q("refresh", "").strip().lower() in ("1", "true", "yes", "on")
                include_chart = q("chart", "").strip().lower() in ("1", "true", "yes", "on")
                payload = _build_decision_payload(
                    symbol, freq, child, child_aux, child_last, aux_last,
                    refresh=refresh, include_chart=include_chart,
                )
                self._send_json(payload)
                return
            if route == "/api/chart":
                symbol = q("symbol", "sh600519")
                freq = q("freq", "1d")
                try:
                    last = int(q("last", "600"))
                except ValueError:
                    last = 600
                refresh = q("refresh", "").strip().lower() in ("1", "true", "yes", "on")
                payload = _build_chart_payload(symbol, freq, last, refresh=refresh)
                self._send_json(payload)
                return
            if route == "/api/parent_child":
                symbol = q("symbol", "sh600519")
                parent = q("parent", "1d")
                child = q("child", "")
                if not child:
                    cf = child_freq_for(_parse_freq(parent))
                    child = cf.label if cf is not None else "30m"
                try:
                    last = int(q("last", "600"))
                except ValueError:
                    last = 600
                child_last_raw = q("child_last", "")
                try:
                    child_last = int(child_last_raw) if child_last_raw else None
                except ValueError:
                    child_last = None
                refresh = q("refresh", "").strip().lower() in ("1", "true", "yes", "on")
                payload = _build_parent_child_payload(symbol, parent, child, last, child_last, refresh=refresh)
                self._send_json(payload)
                return
            if route == "/api/session":
                # 交易时段状态（A 股：周一至周五 09:25-11:30 / 13:00-15:00，北京时间）：
                # 前端据此在交易时段每 60 秒自动刷新一次 K 线与缠论结构，非交易时段暂停。
                self._send_json(_trading_session_info())
                return
            if route in ("/", "/index.html"):
                self._send_file(WEB_DIR / "index.html")
                return
            # 个股代码直达：/002565、/sz002565、/stock/002565（含尾斜杠）均返回同一页面，
            # 由前端读取路径中的代码并自动加载对应个股；静态资源仍走下方分支。
            if _symbol_from_path(route):
                self._send_file(WEB_DIR / "index.html")
                return
            # 静态文件（限制在 web 目录内）
            rel = route.lstrip("/")
            target = (WEB_DIR / rel).resolve()
            if WEB_DIR.resolve() in target.parents or target == WEB_DIR.resolve():
                self._send_file(target)
                return
            self.send_error(404, "Not Found")
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            # 客户端已断开（刷新/停止加载），无需再尝试返回错误
            return
        except FileNotFoundError as exc:
            self._send_json({"error": str(exc)}, status=404)
        except Exception as exc:
            self._send_json({"error": str(exc)}, status=400)


def main() -> None:
    parser = argparse.ArgumentParser(description="chan_fusion 缠论K线可视化 Web 服务")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open", action="store_true", help="启动后自动打开浏览器")
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    url = f"http://{args.host}:{args.port}/"
    print(f"chan_fusion web 已启动: {url}")
    print("按 Ctrl+C 停止服务")
    if args.open:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
