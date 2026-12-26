# -*- coding: utf-8 -*-
"""Rust 回测引擎的 Python 封装。

这个类的价值在于：**策略逻辑写在 Python，撮合/记账/费用/T+1 跑在 Rust**，
适合研究阶段快速迭代。

.. note::

   这里的"Rust 撮合"只覆盖**回测**。实盘执行层 ``quantframe.QEngine`` 仍然
   是 Python + 同花顺桥，不使用本引擎。两边的费用/T+1/涨跌停语义已尽量对齐，
   但不是同一份代码；不要把本回测的成交价当成实盘成交价的保证。

用法::

    from qfnative.backtest import Backtest

    bt = Backtest(initial_cash=1_000_000)
    bt.add_symbol("600000")
    for bar in bars:
        bt.on_bar("600000", bar.ts_open, bar.ts_close, 60,
                  bar.open, bar.high, bar.low, bar.close, bar.volume)
        if signal:
            bt.submit("600000", Backtest.SIDE_BUY, qty=1000)
    print(bt.summary())

兼容 Python 3.7 ~ 3.13。
"""

from __future__ import absolute_import, division, print_function

import ctypes
from datetime import datetime

from . import Money, NativeError, Price, Qty, core

#: ABI 金额 scale（1e-6 元）。
_MONEY_SCALE = 1000000
#: 价格 / 数量 scale（1e-6）。
_FIXED_SCALE = 1000000
#: 上海时区相对 UTC 的偏移（纳秒）。
_CST_OFFSET_NS = 8 * 3600 * 1000000000

_EPOCH = datetime(1970, 1, 1)


def _money(value):
    """元 -> ABI 整数。接受 float / str / Money。

    传 ``Money`` 时直接取其定点值，不做 float 往返 —— 否则百万级金额会
    在 1e-6 元这一位上引入舍入，进而在整手取整后变成一手股票。
    """
    if isinstance(value, Money):
        return value.raw
    if isinstance(value, str):
        value = float(value)
    return int(round(float(value) * _MONEY_SCALE))


def _from_money(raw):
    """ABI 整数 -> 元（float）。"""
    return raw / float(_MONEY_SCALE)


def _price_raw(value):
    """价格 -> 定点整数。接受 str / float / Price。"""
    if isinstance(value, Price):
        return value.raw
    if isinstance(value, str):
        return Price.parse(value).raw
    return int(round(float(value) * _FIXED_SCALE))


def _qty_raw(value):
    """数量（股） -> 定点整数。接受 int / float / Qty。

    ``Qty`` 的内部 raw 已经是 1e-6 股，**不能再乘一次 1e6**。
    之前直接走 ``float(value)`` 分支，``float(Qty.from_units(100))``
    会拿到 ``__int__`` 的 1e8，再乘 1e6 变成 1e14 —— 下单量放大一百万倍。
    """
    if isinstance(value, Qty):
        return value.raw
    return int(round(float(value) * _FIXED_SCALE))


def _parse_datetime(text):
    """解析常见时间字符串为 naive datetime（视为上海时间）。"""
    t = text.strip()
    formats = (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y/%m/%d %H:%M:%S",
        "%Y/%m/%d %H:%M",
        "%Y%m%d %H%M%S",
        "%Y%m%d%H%M%S",
        "%Y%m%d %H%M",
        "%Y%m%d%H%M",
    )
    for fmt in formats:
        try:
            return datetime.strptime(t, fmt)
        except ValueError:
            continue
    raise ValueError("cannot parse datetime: %r" % (text,))


#: 「秒」级时间戳的典型量级区间（2001-09 ~ 5138 年）。
_SECOND_TS_RANGE = (10 ** 9, 10 ** 11)
#: 「毫秒」级时间戳的典型量级区间。
_MILLIS_TS_RANGE = (10 ** 12, 10 ** 14)


def to_nanos(value):
    """把纳秒整数 / datetime / 字符串转成 UTC 纳秒整数。

    # 为什么 ``int`` 分支要做量级校验

    这个函数原先对 ``int`` 直接原样返回，语义是「已经是纳秒」。但调用方
    很容易误传秒级时间戳（``1600000000`` 而不是 ``1600000000000000000``），
    而它**不会报错**——结果整个回测的时间轴被压到 1970 年 1 月 1 日附近：

    - 所有 bar 落在同一天，``roll_day`` 永不触发，T+1 永不解禁，
      持仓 ``available`` 恒为 0，卖单全部被静默跳过
    - 涨跌停基准、日线聚合、绩效年化全部失真
    - 净值曲线看起来还在动，但数字毫无意义

    这是最坏的失败模式：**错误的输入产生看起来正常的结果**。所以这里
    对明显的秒/毫秒级时间戳直接抛错，而不是猜。

    真正的纳秒时间戳在 2020 年是 ``1.6e18`` 量级，与秒（``1.6e9``）
    差了 9 个数量级，不存在误判风险。
    """
    if isinstance(value, int):
        magnitude = abs(value)
        lo, hi = _SECOND_TS_RANGE
        if lo <= magnitude <= hi:
            raise TypeError(
                "to_nanos 收到 %d，这是**秒**级时间戳，不是纳秒（纳秒约 %.0e）。"
                "请传 `%d * 1000000000`，或直接传 datetime / ISO 字符串。"
                % (value, 1.6e18, value)
            )
        lo, hi = _MILLIS_TS_RANGE
        if lo <= magnitude <= hi:
            raise TypeError(
                "to_nanos 收到 %d，这是**毫秒**级时间戳，不是纳秒。"
                "请传 `%d * 1000000`，或直接传 datetime / ISO 字符串。"
                % (value, value)
            )
        return value
    if isinstance(value, str):
        value = _parse_datetime(value)
    if not isinstance(value, datetime):
        raise TypeError("expected int / datetime / str, got %r" % (type(value).__name__,))
    delta = value - _EPOCH
    secs = delta.days * 86400 + delta.seconds
    nanos = secs * 1000000000 + delta.microseconds * 1000
    return nanos - _CST_OFFSET_NS


def from_nanos(ns):
    """UTC 纳秒 -> 上海时间 naive datetime。"""
    total = ns + _CST_OFFSET_NS
    secs = total // 1000000000
    micros = (total % 1000000000) // 1000
    return datetime.utcfromtimestamp(secs) + _timedelta(microseconds=micros)


def _timedelta(**kwargs):
    from datetime import timedelta

    return timedelta(**kwargs)


def _bind(lib):
    """声明 qf_bt_* 的签名。

    必须在每次加载后执行：64 位平台上，未声明的指针返回值会被截断成 32 位。
    """
    c_i32 = ctypes.c_int32
    c_i64 = ctypes.c_int64
    c_f64 = ctypes.c_double
    c_vp = ctypes.c_void_p
    c_str = ctypes.c_char_p
    p_i64 = ctypes.POINTER(ctypes.c_int64)

    lib.qf_bt_new.restype = c_vp
    lib.qf_bt_new.argtypes = [c_i64]

    lib.qf_bt_free.restype = None
    lib.qf_bt_free.argtypes = [c_vp]

    lib.qf_bt_add_symbol.restype = c_i32
    lib.qf_bt_add_symbol.argtypes = [c_vp, c_str]

    lib.qf_bt_add_symbol_ex.restype = c_i32
    lib.qf_bt_add_symbol_ex.argtypes = [c_vp, c_str, c_i32, c_i64, c_i64]

    lib.qf_bt_set_fill_model.restype = c_i32
    lib.qf_bt_set_fill_model.argtypes = [c_vp, c_f64, c_i64]

    lib.qf_bt_on_bar.restype = c_i32
    lib.qf_bt_on_bar.argtypes = [
        c_vp,
        c_str,
        c_i64,
        c_i64,
        c_i32,
        c_i64,
        c_i64,
        c_i64,
        c_i64,
        c_i64,
        c_i64,
    ]

    lib.qf_bt_submit.restype = c_i32
    lib.qf_bt_submit.argtypes = [c_vp, c_str, c_i32, c_i32, c_i64, c_i64, p_i64]

    lib.qf_bt_cancel.restype = c_i32
    lib.qf_bt_cancel.argtypes = [c_vp, c_i64]

    lib.qf_bt_cash.restype = c_i64
    lib.qf_bt_cash.argtypes = [c_vp]

    lib.qf_bt_equity.restype = c_i64
    lib.qf_bt_equity.argtypes = [c_vp]

    lib.qf_bt_position_qty.restype = c_i64
    lib.qf_bt_position_qty.argtypes = [c_vp, c_str]

    lib.qf_bt_position_available.restype = c_i64
    lib.qf_bt_position_available.argtypes = [c_vp, c_str]

    lib.qf_bt_bars.restype = c_i64
    lib.qf_bt_bars.argtypes = [c_vp]

    lib.qf_bt_fill_count.restype = c_i64
    lib.qf_bt_fill_count.argtypes = [c_vp]

    lib.qf_bt_fill_at.restype = c_i32
    lib.qf_bt_fill_at.argtypes = [c_vp, c_i64, p_i64]

    lib.qf_bt_fill_symbol.restype = c_vp
    lib.qf_bt_fill_symbol.argtypes = [c_vp, c_i64]

    lib.qf_bt_summary.restype = c_i32
    lib.qf_bt_summary.argtypes = [c_vp, p_i64]

    lib.qf_bt_equity_at.restype = c_i32
    lib.qf_bt_equity_at.argtypes = [c_vp, c_i64, p_i64]

    lib.qf_bt_equity_count.restype = c_i64
    lib.qf_bt_equity_count.argtypes = [c_vp]


_BOUND = False


class Backtest(object):
    """Rust 回测引擎的句柄包装。"""

    SIDE_BUY = 0
    SIDE_SELL = 1
    ORDER_MARKET = 0
    ORDER_LIMIT = 1

    def __init__(self, initial_cash=1000000.0, share=0.25, slippage_ticks=1,
                 check_adjustment=True):
        global _BOUND
        self._core = core()
        self._lib = self._core.lib
        if not _BOUND:
            _bind(self._lib)
            _BOUND = True

        handle = self._lib.qf_bt_new(_money(initial_cash))
        if not handle:
            raise NativeError("qf_bt_new returned null")
        self._h = handle
        self._closed = False
        #: 是否逐 bar 检测疑似未复权的跳空（详见 ``marketdata.adjust``）
        self.check_adjustment = bool(check_adjustment)
        self._prev_close = {}
        self._adjust_warnings = []
        self.set_fill_model(share, slippage_ticks)

    # -- 生命周期 ---------------------------------------------------------

    def close(self):
        if not self._closed and self._h:
            self._lib.qf_bt_free(self._h)
            self._closed = True
            self._h = None

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False

    def _ensure(self):
        if self._closed or not self._h:
            raise NativeError("backtest engine is closed")
        return self._h

    def _check(self, code, what):
        if code != 0:
            self._core.raise_for(code, what)
        return code

    # -- 配置 -------------------------------------------------------------

    def add_symbol(self, symbol):
        """注册 A 股标的（自动推断板块涨跌幅、tick=0.01、一手 100 股）。"""
        if not isinstance(symbol, str):
            symbol = str(symbol)
        self._check(
            self._lib.qf_bt_add_symbol(self._ensure(), symbol.encode("utf-8")),
            "add_symbol(%s)" % (symbol,),
        )

    def add_symbol_ex(self, symbol, is_st=False, tick=0.01, lot=100):
        """注册并显式指定属性。"""
        if not isinstance(symbol, str):
            symbol = str(symbol)
        self._check(
            self._lib.qf_bt_add_symbol_ex(
                self._ensure(),
                symbol.encode("utf-8"),
                1 if is_st else 0,
                _price_raw(tick),
                int(lot),
            ),
            "add_symbol_ex(%s)" % (symbol,),
        )

    def set_fill_model(self, share=0.25, slippage_ticks=1):
        """设置成交量占比上限与市价单滑点。"""
        self._check(
            self._lib.qf_bt_set_fill_model(self._ensure(), float(share), int(slippage_ticks)),
            "set_fill_model",
        )

    # -- 行情 -------------------------------------------------------------

    def on_bar(
        self,
        symbol,
        ts_open,
        ts_close=None,
        period_secs=60,
        open=None,
        high=None,
        low=None,
        close=None,
        volume=0,
        turnover=0.0,
    ):
        """喂入一根 K 线。

        `ts_close` 可省略（默认 open + period）。价格与成交量接受 float 或 str。
        """
        if not isinstance(symbol, str):
            symbol = str(symbol)
        ns_open = to_nanos(ts_open)
        if ts_close is None:
            ns_close = ns_open + int(period_secs) * 1000000000
        else:
            ns_close = to_nanos(ts_close)

        code = self._lib.qf_bt_on_bar(
            self._ensure(),
            symbol.encode("utf-8"),
            ns_open,
            ns_close,
            int(period_secs),
            _price_raw(open),
            _price_raw(high),
            _price_raw(low),
            _price_raw(close),
            _qty_raw(volume),
            _money(turnover) if turnover else 0,
        )
        self._check(code, "on_bar(%s)" % (symbol,))
        if self.check_adjustment:
            self._check_adjustment(symbol, open, close)

    def _check_adjustment(self, symbol, open_price, close):
        """记录疑似未复权的跳空，**不修改**行情。

        判据：开盘价相对前收盘超出该板块涨跌幅上限（含 0.5% 容差）。
        正常交易日不可能出现；出现即说明数据大概率没复权，回测权益会在
        断层日凭空缩水，均线信号也会失真。

        只记录不改数据——擅自乘一个比例会把"疑似"变成"确定错误"。
        调用方用 :meth:`adjust_warnings` 查看，再用
        ``marketdata.adjust.apply_ratio`` 显式处理。
        """
        try:
            price = float(open_price) if open_price not in (None, 0) else float(close)
        except (TypeError, ValueError):
            return
        if price <= 0:
            return
        prev = self._prev_close.get(symbol)
        if prev and prev > 0:
            try:
                from marketdata.limits import limit_ratio
                limit = float(limit_ratio(symbol))
            except Exception:
                limit = 0.10
            if not limit or limit <= 0:
                limit = 0.10
            ratio = price / prev
            if ratio > 1.0 + limit + 0.005 or ratio < 1.0 - limit - 0.005:
                self._adjust_warnings.append({
                    "symbol": symbol,
                    "ratio": ratio,
                    "price": price,
                    "prev_close": prev,
                    "limit_pct": limit,
                })
        try:
            close_value = float(close) if close is not None else price
        except (TypeError, ValueError):
            close_value = price
        if close_value and close_value > 0:
            self._prev_close[symbol] = close_value

    def adjust_warnings(self):
        """返回疑似未复权的跳空列表。

        每个元素是 ``{symbol, ratio, price, prev_close, limit_pct}``。
        非空就意味着这份行情**不应该直接用于回测**。
        """
        return list(self._adjust_warnings)

    # -- 交易 -------------------------------------------------------------

    def submit(self, symbol, side, qty, price=None, order_type=None):
        """下单。市价单 `price` 可为 None。返回订单号。"""
        if not isinstance(symbol, str):
            symbol = str(symbol)
        if order_type is None:
            order_type = self.ORDER_MARKET if price is None else self.ORDER_LIMIT
        price_raw = 0 if price is None else _price_raw(price)
        out = ctypes.c_int64(0)
        code = self._lib.qf_bt_submit(
            self._ensure(),
            symbol.encode("utf-8"),
            int(side),
            int(order_type),
            _qty_raw(qty),
            price_raw,
            ctypes.byref(out),
        )
        self._check(code, "submit(%s)" % (symbol,))
        return out.value

    def buy(self, symbol, qty, price=None):
        return self.submit(symbol, self.SIDE_BUY, qty, price)

    def sell(self, symbol, qty, price=None):
        return self.submit(symbol, self.SIDE_SELL, qty, price)

    def cancel(self, order_id):
        self._check(self._lib.qf_bt_cancel(self._ensure(), int(order_id)), "cancel")

    # -- 查询 -------------------------------------------------------------

    def cash(self):
        return _from_money(self._lib.qf_bt_cash(self._ensure()))

    def equity(self):
        return _from_money(self._lib.qf_bt_equity(self._ensure()))

    def position_qty(self, symbol):
        if not isinstance(symbol, str):
            symbol = str(symbol)
        return self._lib.qf_bt_position_qty(self._ensure(), symbol.encode("utf-8")) / float(
            _FIXED_SCALE
        )

    def position_available(self, symbol):
        if not isinstance(symbol, str):
            symbol = str(symbol)
        return self._lib.qf_bt_position_available(
            self._ensure(), symbol.encode("utf-8")
        ) / float(_FIXED_SCALE)

    def bars(self):
        return self._lib.qf_bt_bars(self._ensure())

    def fills(self):
        """返回成交明细列表。"""
        n = self._lib.qf_bt_fill_count(self._ensure())
        out = (ctypes.c_int64 * 6)()
        result = []
        for i in range(n):
            self._check(self._lib.qf_bt_fill_at(self._ensure(), i, out), "fill_at")
            sym_ptr = self._lib.qf_bt_fill_symbol(self._ensure(), i)
            if sym_ptr:
                try:
                    symbol = ctypes.string_at(sym_ptr).decode("utf-8")
                finally:
                    self._core.lib.qf_str_free(sym_ptr)
            else:
                symbol = ""
            result.append(
                {
                    "order_id": out[0],
                    "side": "buy" if out[1] == 0 else "sell",
                    "symbol": symbol,
                    "qty": out[2] / float(_FIXED_SCALE),
                    "price": out[3] / float(_FIXED_SCALE),
                    "fee": _from_money(out[4]),
                    "ts": out[5],
                }
            )
        return result

    def summary(self):
        """返回回测汇总字典。"""
        out = (ctypes.c_int64 * 10)()
        self._check(self._lib.qf_bt_summary(self._ensure(), out), "summary")
        return {
            "bars": out[0],
            "fills": out[1],
            "rejects": out[2],
            "total_fee": _from_money(out[3]),
            "gross_buy": _from_money(out[4]),
            "gross_sell": _from_money(out[5]),
            "initial_cash": _from_money(out[6]),
            "final_equity": _from_money(out[7]),
            "pnl": _from_money(out[8]),
            "realized_pnl": _from_money(out[9]),
            # 疑似未复权的跳空数。非 0 表示这份行情的回测结论不可信。
            "adjust_suspects": len(self._adjust_warnings),
        }

    def equity_curve(self):
        """返回 [(ts_nanos, equity), ...]。"""
        n = self._lib.qf_bt_equity_count(self._ensure())
        out = (ctypes.c_int64 * 2)()
        result = []
        for i in range(n):
            self._check(self._lib.qf_bt_equity_at(self._ensure(), i, out), "equity_at")
            result.append((out[0], _from_money(out[1])))
        return result
