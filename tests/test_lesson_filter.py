"""第106/107/93课因果买点过滤单元测试（backtesting/lesson_filter.py）。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from backtesting import lesson_filter as lf
from backtesting.lesson_filter import (
    build_lesson_filter,
    describe_lesson_filter,
    parse_lesson_filter,
)


def _eng():
    return SimpleNamespace(config=None, symbol="test", freq=None, raw_bars=[], merged_bars=[])


def _bsp(is_buy=True, idx=0, price=10.0):
    line = SimpleNamespace(idx=idx)
    raw_bar = SimpleNamespace(idx=idx)
    return SimpleNamespace(
        line=line,
        raw_bar=raw_bar,
        types=(SimpleNamespace(value="1"),),
        price=price,
        is_buy=is_buy,
    )


def _patch_rules(monkeypatch, *, trend="", ma_class=0, bi_state=""):
    fake = SimpleNamespace(
        classify_trend_formation=lambda ctx: {"active": trend},
        classify_ma_rotation=lambda ctx: {"class": ma_class},
        classify_bi_state_10=lambda ctx: {"state": bi_state},
    )
    monkeypatch.setattr(lf, "lesson_rules", fake)
    monkeypatch.setattr(lf, "AnalysisContext", lambda eng: SimpleNamespace(engine=eng))


def test_parse_lesson_filter():
    assert parse_lesson_filter("") == ()
    assert parse_lesson_filter("none") == ()
    assert parse_lesson_filter("off") == ()
    assert parse_lesson_filter("all") == ("107", "106", "93")
    assert parse_lesson_filter("107+106") == ("107", "106")
    assert parse_lesson_filter("107,106 107") == ("107", "106")
    with pytest.raises(ValueError):
        parse_lesson_filter("999")


def test_describe_and_empty_mode():
    assert describe_lesson_filter("") == ""
    text = describe_lesson_filter("107+106")
    assert "107" in text and "106" in text
    assert build_lesson_filter("") is None


def test_sell_signals_always_pass_and_buy_blocked_hard(monkeypatch):
    _patch_rules(monkeypatch, trend="up")
    fn = build_lesson_filter("107")
    assert fn._lesson_mode == "107"
    eng = _eng()
    buy = _bsp(is_buy=True, idx=1)
    sell = _bsp(is_buy=False, idx=2)
    assert fn(eng, sell, False, 10) is True
    assert fn(eng, buy, False, 10) is False
    # 同一买卖点在后续 bar 重复可见（即使状态已改变）也持续被拦：硬丢弃不补发
    _patch_rules(monkeypatch, trend="down")
    assert fn(eng, buy, False, 11) is False
    # 新的买点在状态不再命中时放行
    assert fn(eng, _bsp(is_buy=True, idx=3), False, 12) is True


def test_each_rule(monkeypatch):
    eng = _eng()
    bsp = _bsp(is_buy=True, idx=1)
    _patch_rules(monkeypatch, ma_class=7)
    assert build_lesson_filter("106")(eng, bsp, False, 0) is False
    _patch_rules(monkeypatch, bi_state="(1,0)")
    assert build_lesson_filter("93")(eng, bsp, False, 0) is False
    _patch_rules(monkeypatch, bi_state="(1,1)")
    assert build_lesson_filter("93")(eng, bsp, False, 0) is True
    # all = 任一规则命中即拦截
    _patch_rules(monkeypatch, trend="down", ma_class=7, bi_state="(1,1)")
    assert build_lesson_filter("all")(eng, bsp, False, 0) is False


def test_filter_state_cached_per_bar(monkeypatch):
    calls = {"trend": 0}

    def _trend(ctx):
        calls["trend"] += 1
        return {"active": "up"}

    fake = SimpleNamespace(
        classify_trend_formation=_trend,
        classify_ma_rotation=lambda ctx: {"class": 0},
        classify_bi_state_10=lambda ctx: {"state": ""},
    )
    monkeypatch.setattr(lf, "lesson_rules", fake)
    monkeypatch.setattr(lf, "AnalysisContext", lambda eng: SimpleNamespace(engine=eng))
    fn = build_lesson_filter("107")
    eng = _eng()
    assert fn(eng, _bsp(idx=1), False, 5) is False
    assert fn(eng, _bsp(idx=2), False, 5) is False
    assert calls["trend"] == 1
    assert fn(eng, _bsp(idx=3), False, 6) is False
    assert calls["trend"] == 2
