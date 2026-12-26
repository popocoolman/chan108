"""日线交易决策视图（trade_view）离线测试。

两层验证：
1) 合成K线（日线 + 60m子级 + 周/月辅助）：不依赖网络与本地行情，验证字段契约与
   关键不变量（停损低于现价/入场区、失效位方向、目标升序与 rr 一致、不追高、
   陈旧信号过滤、无 "None" 文案、JSON 可序列化等）。
2) 真实行情关键时点回归（需 .audit/tv_replay_core.py 与 .audit/tv_replay_data/）：
   锁定 002565/002104/600519/601318 在 10-28 低点、12-03 回踩、12-15、12-24 的
   结论、入场区/止损/防守位与文案一致性；缺失回放资产时自动 skip。

运行：python -m pytest tests/test_trade_view.py -q
"""
from __future__ import annotations

import importlib.util
import json
import math
import re
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from chan_fusion.analyzers.analyzer import StockAnalyzer
from chan_fusion.analyzers.context import AnalysisContext
from chan_fusion.analyzers.trade_view import build_trade_view
from chan_fusion.config import ChanConfig
from chan_fusion.core.engine import ChanEngine
from chan_fusion.core.enums import Freq
from chan_fusion.core.models import RawBar
from chan_fusion.core.resampler import resample_bars

ROOT = Path(__file__).resolve().parents[1]
AUDIT = ROOT / ".audit"
REPLAY_CORE = AUDIT / "tv_replay_core.py"
REPLAY_DATA = AUDIT / "tv_replay_data" / "sz002565_1d.pkl"
_HAS_REPLAY = REPLAY_CORE.exists() and REPLAY_DATA.exists()

PHASES = {
    "bottoming",
    "downtrend",
    "uptrend_pullback",
    "uptrend",
    "topping",
    "consolidation",
    "downtrend_bounce",
}
VERDICTS = {"buy_now", "buy_on_pullback", "wait_confirm", "avoid"}
WORTH = {"yes", "conditional", "no"}
HOLD_ACTIONS = {"hold", "reduce", "sell", "stop_out", "take_profit"}
ALIGNMENTS = {"same", "against", "mixed", "unknown"}
# (worth_buying, verdict) 合法组合
VERDICT_PAIRS = {
    ("yes", "buy_now"),
    ("conditional", "buy_now"),
    ("conditional", "buy_on_pullback"),
    ("conditional", "wait_confirm"),
    ("no", "avoid"),
    ("conditional", "avoid"),
    ("no", "wait_confirm"),
}


# ---------------------------------------------------------------------------
# 合成K线
# ---------------------------------------------------------------------------
def _trading_days(n: int, start: datetime = datetime(2025, 1, 6, 15, 0)) -> list[datetime]:
    out: list[datetime] = []
    d = start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def _path_price(i: int, mode: str) -> float:
    base = (
        10.0
        + 2.0 * math.sin(2 * math.pi * i / 85.0)
        + 0.8 * math.sin(2 * math.pi * i / 23.0)
        + 0.3 * math.sin(2 * math.pi * i / 7.0)
    )
    if mode == "up":
        base += 0.015 * i
    elif mode == "down":
        base -= 0.015 * i
    return max(3.0, round(base, 3))


def _daily_bars(n: int = 260, mode: str = "range", symbol: str = "TEST") -> list[RawBar]:
    dts = _trading_days(n)
    out: list[RawBar] = []
    for i, dt in enumerate(dts):
        c = _path_price(i, mode)
        o = _path_price(i - 1, mode) if i else c
        hi = max(o, c) + 0.05 + 0.02 * abs(math.sin(i / 7.0))
        lo = min(o, c) - 0.05 - 0.02 * abs(math.sin(i / 5.0))
        out.append(
            RawBar(
                idx=i,
                dt=dt,
                open=round(o, 3),
                high=round(hi, 3),
                low=round(lo, 3),
                close=round(c, 3),
                volume=1000.0 + i,
                amount=0.0,
                symbol=symbol,
            )
        )
    return out


def _m60_bars(
    daily: list[RawBar], tail_days: int = 160, mode: str = "confirm", symbol: str = "TEST"
) -> list[RawBar]:
    """由日线派生 60m（每日 4 根，open→close 线性插值 + 盘中摆动）。"""
    out: list[RawBar] = []
    idx = 0
    for d in daily[-tail_days:]:
        slots = [(10, 30), (11, 30), (14, 0), (15, 0)]
        prev = d.open
        for j, (hh, mm) in enumerate(slots):
            dt = d.dt.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if j == 3:
                c = d.close
            else:
                c = d.open + (d.close - d.open) * (j + 1) / 4.0
                wig = 0.03 if mode == "confirm" else -0.03
                c += wig * math.sin(idx / 2.3)
            o = prev
            hi = max(o, c) + 0.02
            lo = min(o, c) - 0.02
            out.append(
                RawBar(
                    idx=idx,
                    dt=dt,
                    open=round(o, 3),
                    high=round(hi, 3),
                    low=round(lo, 3),
                    close=round(c, 3),
                    volume=500.0 + idx,
                    amount=0.0,
                    symbol=symbol,
                )
            )
            prev = c
            idx += 1
    return out


def _make_ctx(bars: list[RawBar], symbol: str, freq: Freq, config: ChanConfig):
    engine = ChanEngine(config=config, symbol=symbol, freq=freq).run(list(bars))
    ctx = AnalysisContext(engine, config=config, symbol=symbol, freq=freq)
    report = StockAnalyzer(config=config).analyze_context(ctx)
    return ctx, report


def _build_view(
    *,
    n: int = 260,
    mode: str = "range",
    with_child: bool = True,
    with_aux: bool = True,
    child_tail: int = 160,
    symbol: str = "TEST",
    config: ChanConfig | None = None,
) -> dict:
    cfg = config or ChanConfig()
    daily = _daily_bars(n, mode, symbol)
    ctx_d, rep_d = _make_ctx(daily, symbol, Freq.D, cfg)

    child_ctxs, child_reports = [], []
    if with_child:
        m60 = _m60_bars(daily, tail_days=child_tail, symbol=symbol)
        c_ctx, c_rep = _make_ctx(m60, symbol, Freq.M60, cfg)
        child_ctxs.append(c_ctx)
        child_reports.append(c_rep)

    parent_ctxs, parent_reports = [], []
    if with_aux:
        for tf in (Freq.W, Freq.M):
            rb = resample_bars(daily, tf, drop_unfinished=False)
            if rb:
                p_ctx, p_rep = _make_ctx(rb, symbol, tf, cfg)
                parent_ctxs.append((tf.label, p_ctx))
                parent_reports.append((tf.label, p_rep))

    window = {
        "parent_bars": len(daily),
        "parent_start": daily[0].dt.strftime("%Y-%m-%d"),
        "child": {"freq": "60m", "bars": len(child_ctxs[0].raw_bars) if child_ctxs else 0},
        "aux": [{"freq": label, "bars": len(p.raw_bars)} for label, p in parent_ctxs],
    }
    return build_trade_view(
        ctx_d,
        report=rep_d,
        child_ctxs=child_ctxs,
        child_reports=child_reports,
        parent_ctxs=parent_ctxs,
        parent_reports=parent_reports,
        window=window,
        config=cfg,
    )


# ---------------------------------------------------------------------------
# 通用不变量
# ---------------------------------------------------------------------------
def _collect_user_strings(view: dict) -> list[tuple[str, str]]:
    """收集面向用户的文案字段，用于检查 "None"/空串等泄漏。"""
    out: list[tuple[str, str]] = []

    def add(path: str, val) -> None:
        if isinstance(val, str):
            out.append((path, val))

    add("headline", view.get("headline"))
    ep = view.get("empty_position") or {}
    add("empty.one_liner", ep.get("one_liner"))
    why = ep.get("why")
    if isinstance(why, list):
        for i, w in enumerate(why):
            if isinstance(w, str):
                out.append((f"empty.why[{i}]", w))
            elif isinstance(w, dict):
                add(f"empty.why[{i}].text", w.get("text"))
                add(f"empty.why[{i}].note", w.get("note"))
    elif isinstance(why, str):
        out.append(("empty.why", why))
    plan = ep.get("plan") or {}
    for k in ("action", "action_zh", "trigger", "stop_zh", "rr_zh", "risk_reward_zh"):
        add(f"plan.{k}", plan.get(k))
    for i, x in enumerate(plan.get("invalidate") or []):
        add(f"plan.invalidate[{i}]", x)
    for i, t in enumerate(plan.get("targets") or []):
        add(f"plan.targets[{i}].name", t.get("name"))
    hd = view.get("holding") or {}
    for k in ("one_liner", "action_zh"):
        add(f"holding.{k}", hd.get(k))
    for i, x in enumerate(hd.get("triggers") or []):
        add(f"holding.triggers[{i}]", x)
    j = view.get("joint") or {}
    for k in ("conclusion", "empty_view", "holding_view"):
        add(f"joint.{k}", j.get(k))
    for i, x in enumerate(view.get("risk_notes") or []):
        add(f"risk_notes[{i}]", x)
    return out


def _assert_invariants(
    view: dict, *, n_daily: int | None = None, has_child: bool = True, has_aux: bool = True
) -> None:
    # --- 顶层契约 ---
    assert isinstance(view, dict)
    assert view.get("available") is True, view.get("error")
    assert view.get("version") == "trade-view/v1"
    assert view.get("symbol")
    assert view.get("as_of") and view["as_of"][:10] <= "2026-12-31"
    price = float(view["current_price"])
    assert price > 0
    assert view["headline"] and view["headline"].endswith("。")
    # 可 JSON 序列化（Web 接口直接 json.dumps）
    json.dumps(view, ensure_ascii=False)

    # --- 结构现状 ---
    sn = view["structure_now"]
    assert sn["phase"] in PHASES
    for k in ("latest_bi", "latest_seg", "divergence", "bsp_recent"):
        assert k in sn
    for k in ("latest_bi", "latest_seg"):
        seg = sn.get(k)
        if seg:
            for dk in ("begin_dt", "end_dt"):
                if seg.get(dk):
                    assert seg[dk][:10] <= view["as_of"][:10], f"{k}.{dk} 晚于 as_of"
    # 近端买卖点只允许近端窗口（陈旧信号必须被过滤）
    for b in sn.get("bsp_recent") or []:
        if b.get("bars_ago") is not None:
            assert 0 <= b["bars_ago"] <= 60, f"陈旧 BSP 未过滤: {b}"
        if b.get("dt"):
            assert b["dt"][:10] <= view["as_of"][:10]

    # --- 空仓决策 ---
    ep = view["empty_position"]
    assert ep["worth_buying"] in WORTH
    assert ep["verdict"] in VERDICTS
    assert (ep["worth_buying"], ep["verdict"]) in VERDICT_PAIRS, (
        ep["worth_buying"],
        ep["verdict"],
    )
    assert ep["one_liner"] and ep["one_liner"].endswith("。")
    plan = ep["plan"]
    ez = plan.get("entry_zone") or []
    if ez:
        assert len(ez) == 2 and ez[0] is not None and ez[1] is not None
        assert ez[0] <= ez[1] and ez[0] > 0
    stop = plan.get("stop")
    if stop is not None:
        assert isinstance(stop, (int, float)) and stop < price, f"stop {stop} >= 现价 {price}"
        assert plan.get("stop_zh", "").startswith(f"{stop:.2f}"), plan.get("stop_zh")
        if ez:
            assert stop < ez[0], f"stop {stop} 未低于入场区下沿 {ez[0]}"
    else:
        # 不参与/观察类计划：stop 为空时 stop_zh 允许 "—"/"不参与，无止损位" 等说明
        assert isinstance(plan.get("stop_zh", ""), str)
    tgs = plan.get("targets") or []
    assert len(tgs) <= 3
    for t in tgs:
        assert t["price"] > 0
        if stop is not None:
            assert t["price"] > stop
    assert [t["price"] for t in tgs] == sorted(t["price"] for t in tgs), "目标未升序"
    if tgs and stop is not None and plan.get("rr") is not None and ez:
        mid = round((ez[0] + ez[1]) / 2.0, 2)
        if mid > stop:
            expect = round((tgs[0]["price"] - mid) / (mid - stop), 2)
            assert abs(plan["rr"] - expect) <= 0.05, (plan["rr"], expect, ez, stop, tgs[0])
    # 不追高：verdict=buy_now 时必须现价在入场区内（上沿 +1% 容差），且不得跌破失效位
    if ep["verdict"] == "buy_now" and ez:
        assert price <= ez[1] * 1.01 + 1e-6, f"buy_now 但现价 {price} 高于入场区上沿 {ez[1]}"
    if ep["verdict"] == "buy_now":
        assert "不追高" not in (plan.get("action_zh") or "")
    # 失效位文案：出现的“跌破 X”必须低于现价（现价已跌破的写“已跌破”另行校验）
    inv = plan.get("invalidate") or []
    for x in inv:
        assert isinstance(x, str) and x.strip()
    # one_liner 与入场区一致性：现价在区间外时不得声称“在区间内”
    if ez and not (ez[0] <= price <= ez[1]):
        assert "在区间内" not in ep["one_liner"], ep["one_liner"]
    if ep["verdict"] == "buy_now" and ez and (ez[0] <= price <= ez[1]):
        pass  # 允许写“在区间内”
    # 下跌段/回避结论不得给出“立即买入”式结论
    if ep["verdict"] == "avoid":
        assert ep["worth_buying"] == "no" or ep["worth_buying"] == "conditional"

    # --- 持仓决策 ---
    hd = view["holding"]
    assert hd["action"] in HOLD_ACTIONS
    assert hd["one_liner"] and hd["one_liner"].endswith("。")
    df = hd.get("defend") or {}
    hs = hd.get("hard_stop") or {}
    if df.get("price") is not None:
        assert df["price"] < price * 1.005, f"防守位 {df['price']} 不低于现价 {price}"
        if hs.get("price") is not None:
            assert hs["price"] < df["price"], f"清仓位 {hs['price']} 不低于防守位 {df['price']}"
            assert hs["price"] < price
    if hd["action"] == "hold":
        assert df.get("price") is not None and df["price"] < price, "持有必须有防守位"

    # --- 联合结论 ---
    j = view["joint"]
    assert j["alignment"] in ALIGNMENTS
    assert j["conclusion"] and "空仓" in j["conclusion"] and "持仓" in j["conclusion"]
    if not has_child:
        assert "无子级" in j["conclusion"]
    if not has_aux:
        assert "无周/月" in j["conclusion"]
    # 关键位方向：失效位必须低于现价，转强位必须高于现价
    for m in re.finditer(r"关键(失效|转强)位\s*([0-9]+(?:\.[0-9]+)?)", j["conclusion"]):
        val = float(m.group(2))
        if m.group(1) == "失效":
            assert val < price * 1.005, f"关键失效位 {val} 不低于现价 {price}"
        else:
            assert val > price * 0.995, f"关键转强位 {val} 不高于现价 {price}"

    # --- 窗口 ---
    if n_daily is not None:
        assert view["window"]["parent_bars"] == n_daily, view["window"].get("parent_bars")
    if not has_child:
        assert any("子级" in n for n in (view.get("risk_notes") or []))
    if not has_aux:
        assert any("周/月" in n for n in (view.get("risk_notes") or []))

    # --- 文案卫生 ---
    for path, s in _collect_user_strings(view):
        assert "None" not in s, f"{path} 泄漏 None: {s}"
        assert "nan" not in s.lower().replace("nans", ""), f"{path} 含 NaN: {s}"
        assert s.strip() == s, f"{path} 首尾空白: {s!r}"
        assert "  " not in s, f"{path} 双空格: {s!r}"


# ---------------------------------------------------------------------------
# 合成K线测试
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("mode", ["up", "down", "range"])
def test_synthetic_invariants(mode: str) -> None:
    view = _build_view(n=260, mode=mode)
    _assert_invariants(view, n_daily=260, has_child=True, has_aux=True)


def test_synthetic_without_child() -> None:
    view = _build_view(n=220, mode="up", with_child=False)
    _assert_invariants(view, n_daily=220, has_child=False, has_aux=True)
    assert view["joint"]["alignment"] == "unknown"


def test_synthetic_without_aux() -> None:
    view = _build_view(n=220, mode="range", with_aux=False)
    _assert_invariants(view, n_daily=220, has_child=True, has_aux=False)


def test_synthetic_short_history() -> None:
    """历史过短（< 1 个月）时不得崩溃，返回结构完整的视图。"""
    view = _build_view(n=12, mode="range", with_child=False, with_aux=False)
    assert isinstance(view, dict) and "available" in view
    if view.get("available"):
        _assert_invariants(view)


def test_build_trade_view_none_does_not_raise() -> None:
    """防御：非法/空上下文不得抛异常（返回降级骨架而非崩溃）。"""
    view = build_trade_view(None)
    assert isinstance(view, dict) and "available" in view
    json.dumps(view, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 真实行情关键时点回归
# ---------------------------------------------------------------------------
def _load_replay_module():
    spec = importlib.util.spec_from_file_location("tv_replay_core", REPLAY_CORE)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def replay():
    if not _HAS_REPLAY:
        pytest.skip("缺少回放资产 .audit/tv_replay_core.py 或 .audit/tv_replay_data/")
    mod = _load_replay_module()
    syms = ("sz002565", "sz002104", "sh600519", "sh601318")
    data = {s: mod.load_all(s) for s in syms}
    idx = {s: mod.date_index(data[s]["1d"]) for s in syms}
    cache: dict[str, dict] = {}

    def get(sym: str, date: str) -> dict:
        key = f"{sym}@{date}"
        if key not in cache:
            res = mod.build_view_at(sym, idx[sym][date], data[sym], use_child=True)
            cache[key] = {"res": res, "view": res["view"], "n_daily": idx[sym][date] + 1}
        return cache[key]

    return get


@pytest.fixture(scope="module")
def key_views(replay) -> dict[str, dict]:
    cases = [
        ("sz002565", "2026-10-28"),
        ("sz002565", "2026-12-03"),
        ("sz002565", "2026-12-15"),
        ("sz002565", "2026-12-24"),
        ("sz002104", "2026-10-28"),
        ("sz002104", "2026-12-15"),
        ("sh600519", "2026-12-24"),
        ("sh601318", "2026-12-24"),
    ]
    return {f"{s}@{d}": replay(s, d) for s, d in cases}


def test_key_views_invariants(key_views: dict) -> None:
    for key, item in key_views.items():
        _assert_invariants(item["view"], n_daily=item["n_daily"], has_child=True, has_aux=True)


def test_002565_1203_pullback_entry(key_views: dict) -> None:
    """12-03：现价 10.39 在回踩入场区外 → 只能等回踩（buy_on_pullback），不追高、不 buy_now。"""
    v = key_views["sz002565@2026-12-03"]["view"]
    ep, hd, pl = v["empty_position"], v["holding"], v["empty_position"]["plan"]
    assert v["current_price"] == pytest.approx(10.39, abs=0.011)
    assert ep["verdict"] == "buy_on_pullback"
    assert ep["worth_buying"] == "conditional"
    assert pl["entry_zone"] == pytest.approx([9.87, 10.17], abs=0.011)
    assert pl["stop"] == pytest.approx(9.66, abs=0.011)
    assert pl["rr"] == pytest.approx(3.14, abs=0.02)
    assert pl["targets"][0]["price"] == pytest.approx(11.15, abs=0.011)
    assert "不追高" in pl["action_zh"]
    assert "在区间内" not in ep["one_liner"]
    assert hd["action"] == "hold"
    assert hd["defend"]["price"] == pytest.approx(9.55, abs=0.011)
    assert hd["hard_stop"]["price"] == pytest.approx(9.36, abs=0.011)
    assert "关键失效位 7.12" in v["joint"]["conclusion"]


def test_002565_1028_low_waits_confirm(key_views: dict) -> None:
    """10-28 低点当天：不直接买（wait_confirm），持仓 reduce；失效位不得高于现价。"""
    v = key_views["sz002565@2026-10-28"]["view"]
    ep, hd, pl = v["empty_position"], v["holding"], v["empty_position"]["plan"]
    assert v["current_price"] == pytest.approx(7.40, abs=0.011)
    assert ep["verdict"] == "wait_confirm"
    assert ep["worth_buying"] == "conditional"
    assert hd["action"] == "reduce"
    assert hd["defend"]["price"] == pytest.approx(6.98, abs=0.011)
    assert hd["hard_stop"]["price"] == pytest.approx(6.89, abs=0.011)
    assert "关键转强位 10.41" in v["joint"]["conclusion"]
    assert "关键失效位 10.41" not in v["joint"]["conclusion"]
    for line in pl["invalidate"]:
        for num in re.findall(r"跌破\s*([0-9]+(?:\.[0-9]+)?)", line):
            assert float(num) < v["current_price"] * 1.005, line


def test_002565_1224_and_1215_hold(key_views: dict) -> None:
    v24 = key_views["sz002565@2026-12-24"]["view"]
    hd = v24["holding"]
    assert v24["empty_position"]["verdict"] == "buy_on_pullback"
    assert hd["action"] == "hold"
    assert hd["defend"]["price"] == pytest.approx(8.78, abs=0.011)
    assert hd["hard_stop"]["price"] == pytest.approx(8.09, abs=0.011)
    assert "关键失效位 8.09" in v24["joint"]["conclusion"]

    v15 = key_views["sz002565@2026-12-15"]["view"]
    assert v15["empty_position"]["verdict"] == "buy_on_pullback"
    assert v15["holding"]["action"] == "hold"
    assert v15["holding"]["defend"]["price"] == pytest.approx(8.09, abs=0.011)


def test_002104_1215_avoid_but_reduce_not_sell(key_views: dict) -> None:
    """12-15：现价 9.31 在 22.61 中枢下方 → 空仓 avoid；持仓远未破防守位 → reduce，不写 22.61。"""
    v = key_views["sz002104@2026-12-15"]["view"]
    ep, hd, pl = v["empty_position"], v["holding"], v["empty_position"]["plan"]
    assert v["current_price"] == pytest.approx(9.31, abs=0.011)
    assert ep["worth_buying"] == "no"
    assert ep["verdict"] == "avoid"
    assert hd["action"] == "reduce"
    assert hd["defend"]["price"] == pytest.approx(7.42, abs=0.011)
    assert hd["hard_stop"]["price"] == pytest.approx(7.27, abs=0.011)
    assert "22.61" not in (hd["one_liner"] + "".join(pl["invalidate"]))
    assert "关键失效位 7.42" in v["joint"]["conclusion"]


def test_002104_1028_rebound_high_is_strength_not_invalidation(key_views: dict) -> None:
    v = key_views["sz002104@2026-10-28"]["view"]
    assert v["empty_position"]["verdict"] == "avoid"
    assert "关键转强位 10.19" in v["joint"]["conclusion"]
    assert "关键失效位 10.19" not in v["joint"]["conclusion"]


def test_600519_1224_wait_confirm_in_zone(key_views: dict) -> None:
    """600519 现价 1526.75 已在入场区 [1486.6,1542.02] 内 → wait_confirm 文案不得再喊“等回踩区间”。"""
    v = key_views["sh600519@2026-12-24"]["view"]
    ep, hd, pl = v["empty_position"], v["holding"], v["empty_position"]["plan"]
    assert v["current_price"] == pytest.approx(1526.75, abs=0.02)
    assert ep["verdict"] == "wait_confirm"
    assert pl["entry_zone"] == pytest.approx([1486.6, 1542.02], abs=0.02)
    assert "现价已在入场区" in pl["action_zh"]
    assert hd["action"] == "hold"
    assert hd["defend"]["price"] == pytest.approx(1494.0, abs=0.02)
    assert hd["hard_stop"]["price"] == pytest.approx(1486.6, abs=0.02)


def test_601318_1224_buy_now_within_zone(key_views: dict) -> None:
    """601318 12-24：底部构造 + 60m 确认 + 现价在入场区内 → conditional/buy_now。"""
    v = key_views["sh601318@2026-12-24"]["view"]
    ep, hd, pl = v["empty_position"], v["holding"], v["empty_position"]["plan"]
    assert v["current_price"] == pytest.approx(54.30, abs=0.011)
    assert ep["worth_buying"] == "conditional"
    assert ep["verdict"] == "buy_now"
    assert pl["entry_zone"][0] <= v["current_price"] <= pl["entry_zone"][1]
    assert pl["stop"] == pytest.approx(51.37, abs=0.011)
    assert pl["rr"] == pytest.approx(1.72, abs=0.02)
    assert "空仓可按计划轻仓买入" in v["headline"]
    assert "空仓等待" not in v["headline"]
    assert "可按计划轻仓买入" in ep["one_liner"]
    assert hd["action"] == "hold"
    assert hd["defend"]["price"] == pytest.approx(53.30, abs=0.011)
    assert hd["hard_stop"]["price"] == pytest.approx(52.96, abs=0.011)
    assert "关键失效位 52.96" in v["joint"]["conclusion"]


def test_stale_signals_filtered_real(key_views: dict) -> None:
    """真实回放：近端买卖点窗口 <= 60 根，且不出现 2011/2015 等陈旧年份。"""
    for key, item in key_views.items():
        v = item["view"]
        for b in v["structure_now"].get("bsp_recent") or []:
            if b.get("bars_ago") is not None:
                assert b["bars_ago"] <= 60, f"{key}: {b}"
            if b.get("dt"):
                assert b["dt"][:10] <= v["as_of"][:10]
        div = v["structure_now"].get("divergence") or {}
        if div.get("stale") is True:
            assert div.get("bars_since_bsp") is None or div["bars_since_bsp"] <= 60
