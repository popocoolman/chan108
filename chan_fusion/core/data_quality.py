from __future__ import annotations

from typing import Any, Dict, List

import pandas as pd


def check_kline_quality(
    df: pd.DataFrame,
    extreme_threshold: float = 0.2,
    inactive_days: int = 30,
    inactive_flat_thred: int = 3,
    inactive_distinct_thred: int = 10,
) -> Dict[str, Any]:
    """Check K-line data quality & tradability (fused from czsc kline_quality.py + chan.py activity check).

    Fixes upstream bugs:
    - Does not mutate caller's DataFrame.
    - Uses ``pd.api.types.is_string_dtype`` instead of rejecting Arrow/string dtypes.
    - Default ``extreme_threshold=0.2`` (20%) matches docstring.
    """
    warnings: List[str] = []
    issues: Dict[str, Any] = {
        "missing_values": 0,
        "dtype_issues": [],
        "order_issues": 0,
        "duplicate_dt": 0,
        "price_issues": 0,
        "volume_issues": 0,
        "symbol_issues": 0,
        "duplicate_rows": 0,
        "extreme_moves": 0,
        "inactive_warning": None,
    }

    if df.empty:
        warnings.append("K线数据为空")
        return {"ok": False, "warnings": warnings, "issues": issues}

    work = df.copy()
    if "dt" in work.columns and not pd.api.types.is_datetime64_any_dtype(work["dt"]):
        try:
            work["dt"] = pd.to_datetime(work["dt"])
        except Exception as exc:
            issues["dtype_issues"].append(f"dt无法解析为日期时间: {exc}")

    # 1. Missing values
    req_cols = [c for c in ("dt", "open", "high", "low", "close") if c in work.columns]
    if req_cols:
        miss = int(work[req_cols].isna().any(axis=1).sum())
        issues["missing_values"] = miss
        if miss > 0:
            warnings.append(f"存在 {miss} 行 OHLC/时间 缺失值")

    # 2. Data types
    for col in ("open", "high", "low", "close", "amount"):
        if col in work.columns and not pd.api.types.is_numeric_dtype(work[col]):
            issues["dtype_issues"].append(f"{col} 非数值类型 ({work[col].dtype})")
    if "vol" in work.columns and not pd.api.types.is_numeric_dtype(work["vol"]):
        issues["dtype_issues"].append(f"vol 非数值类型 ({work['vol'].dtype})")
    if "volume" in work.columns and not pd.api.types.is_numeric_dtype(work["volume"]):
        issues["dtype_issues"].append(f"volume 非数值类型 ({work['volume'].dtype})")
    if "symbol" in work.columns and not (
        pd.api.types.is_string_dtype(work["symbol"]) or pd.api.types.is_object_dtype(work["symbol"])
    ):
        issues["dtype_issues"].append(f"symbol 非字符串类型 ({work['symbol'].dtype})")
    if issues["dtype_issues"]:
        warnings.extend(issues["dtype_issues"])

    # 3. Datetime ordering & duplicates
    if "dt" in work.columns and pd.api.types.is_datetime64_any_dtype(work["dt"]):
        if not work["dt"].is_monotonic_increasing:
            bad_ord = int((work["dt"].diff().dt.total_seconds().fillna(1) < 0).sum())
            issues["order_issues"] = bad_ord
            warnings.append(f"时间序列存在 {bad_ord} 处乱序")
        dups = int(work["dt"].duplicated().sum())
        issues["duplicate_dt"] = dups
        if dups > 0:
            warnings.append(f"存在 {dups} 条重复时间戳")

    # 4. Price reasonableness
    if all(c in work.columns for c in ("open", "high", "low", "close")):
        bad_high = work["high"] < work[["open", "close"]].max(axis=1) - 1e-8
        bad_low = work["low"] > work[["open", "close"]].min(axis=1) + 1e-8
        non_pos = (work[["open", "high", "low", "close"]] <= 0).any(axis=1)
        bad_price = int((bad_high | bad_low | non_pos).sum())
        issues["price_issues"] = bad_price
        if bad_price > 0:
            warnings.append(f"存在 {bad_price} 根异常价格K线(高低价倒挂或非正价)")

    # 5. Volume & amount consistency
    vol_col = "volume" if "volume" in work.columns else ("vol" if "vol" in work.columns else None)
    if vol_col is not None:
        neg_vol = work[vol_col].fillna(0) < 0
        bad_vol_amt = neg_vol
        if "amount" in work.columns:
            neg_amt = work["amount"].fillna(0) < 0
            mismatch = (work[vol_col].fillna(0) == 0) & (work["amount"].fillna(0) != 0)
            bad_vol_amt = bad_vol_amt | neg_amt | mismatch
        v_issues = int(bad_vol_amt.sum())
        issues["volume_issues"] = v_issues
        if v_issues > 0:
            warnings.append(f"存在 {v_issues} 行成交量/成交额异常")

    # 6. Symbol consistency
    if "symbol" in work.columns:
        blank = work["symbol"].isna() | (work["symbol"].astype(str).str.strip() == "")
        s_bad = int(blank.sum())
        issues["symbol_issues"] = s_bad
        if s_bad > 0:
            warnings.append(f"存在 {s_bad} 行 symbol 缺失或为空")

    # 7. Duplicate records
    dup_rows = int(work.duplicated().sum())
    issues["duplicate_rows"] = dup_rows
    if dup_rows > 0:
        warnings.append(f"存在 {dup_rows} 条完全重复记录")

    # 8. Extreme price jumps (uses configurable extreme_threshold, default 20%)
    if "close" in work.columns and len(work) >= 2:
        pct = work["close"].pct_change().abs()
        ext_cnt = int((pct > extreme_threshold).sum())
        issues["extreme_moves"] = ext_cnt
        if ext_cnt > 0:
            warnings.append(f"存在 {ext_cnt} 根单根涨跌幅超过 {extreme_threshold * 100:.0f}% 的异常波动K线(需确认是否除权/未复权)")

    # 9. Activity / liquidity check (from chan.py README stock_no_active_* logic)
    if all(c in work.columns for c in ("high", "low", "close")) and len(work) >= min(10, inactive_days):
        tail = work.tail(inactive_days)
        flat_cnt = int((tail["high"] == tail["low"]).sum())
        distinct_cnt = int(tail["close"].nunique())
        reasons = []
        if flat_cnt >= inactive_flat_thred:
            reasons.append(f"近{len(tail)}根有{flat_cnt}根一字线")
        if distinct_cnt <= inactive_distinct_thred and len(tail) >= inactive_days:
            reasons.append(f"近{len(tail)}根收盘价仅{distinct_cnt}种取值")
        if reasons:
            msg = "流动性/活跃度偏低: " + "，".join(reasons)
            issues["inactive_warning"] = msg
            warnings.append(msg)

    ok = (
        issues["missing_values"] == 0
        and not issues["dtype_issues"]
        and issues["order_issues"] == 0
        and issues["price_issues"] == 0
    )
    return {"ok": ok, "warnings": warnings, "issues": issues}
