# -*- coding: utf-8 -*-
"""QuantFrame 原生核心（Rust）的 Python 绑定。

这一层是**研究/回测**的 Rust 内核：撮合、取整、仓位、费用都在回测进程内
由同一份 ``quantframe_core.dll`` 计算，避免 Python 与 Rust 各写一套。

.. important::

   实盘执行层在 ``quantframe/``（Python + 同花顺桥），它**不使用**本模块的
   回测撮合引擎。两边共享的内容分两类：

   - **同一份机器码**：费用模型（``qf_model::FeeModel``）。
     ``quantframe.costs.CostModel`` 在原生库可用时直接调用 ``qf_fee_compute``，
     与回测引擎逐位一致，不存在"两套算法慢慢漂移"的问题。
   - **仅语义对齐**：撮合、T+1、涨跌停、整手、日终过期仍由两边各自实现，
     靠 ``tests/`` 里的契约测试保证一致。

   所以"回测通过"不等于"实盘一定一致"：撮合路径仍是两套。要彻底统一，
   需要把 ``QEngine`` 的撮合/风控也切到本模块，属于架构级改造，尚未完成——
   不要据此认为回测盈利就能直接实盘。

用法::

    from qfnative import Price, Qty, Money

    p = Price.parse("10.05")
    q = Qty.from_units(2000)
    m = p.mul_qty(q)          # Money，精确到 1e-6 元
    print(m)                  # "20100"

兼容 Python 3.7 ~ 3.13。
"""

from __future__ import absolute_import, division, print_function

from ._ffi import (
    ABI_VERSION,
    ERR_NULL,
    ERR_OK,
    ERR_OVERFLOW,
    ERR_PANIC,
    ERR_PARSE,
    ERR_UTF8,
    NativeCore,
    NativeError,
    NativeLibraryNotFound,
    core,
    load,
    locate_library,
)

__all__ = [
    "ABI_VERSION",
    "ERR_NULL",
    "ERR_OK",
    "ERR_OVERFLOW",
    "ERR_PANIC",
    "ERR_PARSE",
    "ERR_UTF8",
    "NativeCore",
    "NativeError",
    "NativeLibraryNotFound",
    "core",
    "load",
    "locate_library",
    "PRICE_SCALE",
    "QTY_SCALE",
    "MONEY_SCALE",
    "Price",
    "Qty",
    "Money",
    "self_test",
]

#: 价格定点 scale（1e-6 元）。
PRICE_SCALE = 1000000
#: 数量定点 scale（1e-6 股）。
QTY_SCALE = 1000000
#: ABI 层金额 scale（1e-6 元）。
MONEY_SCALE = 1000000


class _Fixed(object):
    """定点整数基类。"""

    __slots__ = ("raw",)
    _scale = 1

    def __init__(self, raw):
        self.raw = int(raw)

    @classmethod
    def from_raw(cls, raw):
        return cls(int(raw))

    @classmethod
    def from_float(cls, value):
        """从浮点构造。

        只用于**接收既有接口已转成浮点的数据**（例如回测引擎返回的持仓股数）。
        做精确计算时请用 ``from_units`` / ``from_yuan`` / ``parse``。
        """
        return cls(int(round(float(value) * cls._scale)))

    @classmethod
    def zero(cls):
        """零值。"""
        return cls(0)

    def to_float(self):
        """转为浮点。**仅用于展示/绘图，不得用于计算。**"""
        return self.raw / float(self._scale)

    def __int__(self):
        return self.raw

    def __eq__(self, other):
        if not isinstance(other, _Fixed):
            return NotImplemented
        return type(self) is type(other) and self.raw == other.raw

    def __ne__(self, other):
        result = self.__eq__(other)
        if result is NotImplemented:
            return result
        return not result

    def __lt__(self, other):
        if not isinstance(other, type(self)):
            return NotImplemented
        return self.raw < other.raw

    def __le__(self, other):
        if not isinstance(other, type(self)):
            return NotImplemented
        return self.raw <= other.raw

    def __gt__(self, other):
        if not isinstance(other, type(self)):
            return NotImplemented
        return self.raw > other.raw

    def __ge__(self, other):
        if not isinstance(other, type(self)):
            return NotImplemented
        return self.raw >= other.raw

    def __hash__(self):
        return hash((type(self).__name__, self.raw))

    def __repr__(self):
        return "%s(%r)" % (type(self).__name__, str(self))


class Price(_Fixed):
    """价格。定点 i64，scale 1e-6 元。"""

    __slots__ = ()
    _scale = PRICE_SCALE

    @classmethod
    def parse(cls, text):
        """从十进制字符串解析。不经过浮点，无精度损失。"""
        return cls(core().price_from_str(text))

    @classmethod
    def from_float(cls, value):
        """从浮点构造（按分取整）。仅用于接收外部 JSON/CSV 数据。"""
        return cls(int(round(float(value) * PRICE_SCALE)))

    def __str__(self):
        return core().price_to_str(self.raw)

    def is_positive(self):
        return self.raw > 0

    def round_to_tick(self, tick):
        """按 tick 四舍五入（A 股涨跌停口径）。"""
        return Price(core().price_round_to_tick(self.raw, tick.raw))

    def mul_qty(self, qty):
        """价格 × 数量 → 金额。"""
        if not isinstance(qty, Qty):
            raise TypeError("expected Qty, got %r" % (type(qty).__name__,))
        return Money(core().price_mul_qty(self.raw, qty.raw))


class Qty(_Fixed):
    """数量。定点 i64，scale 1e-6 股。"""

    __slots__ = ()
    _scale = QTY_SCALE

    @classmethod
    def from_units(cls, units):
        """从整数股数构造（A 股最常用）。"""
        return cls(int(units) * QTY_SCALE)

    @classmethod
    def parse(cls, text):
        return cls(core().qty_from_str(text))

    def __str__(self):
        if self.raw % QTY_SCALE == 0:
            return str(self.raw // QTY_SCALE)
        return ("%.6f" % self.to_float()).rstrip("0").rstrip(".")

    def is_zero(self):
        return self.raw == 0

    def floor_to_step(self, step):
        """向下取整到 step 的整数倍（如「一手 100 股」）。"""
        if not isinstance(step, Qty):
            raise TypeError("expected Qty, got %r" % (type(step).__name__,))
        return Qty(core().qty_floor_step(self.raw, step.raw))


class Money(_Fixed):
    """金额。ABI 层 scale 1e-6 元。"""

    __slots__ = ()
    _scale = MONEY_SCALE

    @classmethod
    def from_yuan(cls, yuan):
        """从「元」构造。

        推荐传字符串（如 ``"1234.56"``），这条路径完全精确。传浮点会经过
        一次 ``round``，在 9e9 元以内是安全的（f64 尾数 53 位，能精确表示到
        约 9e15 的整数，对应 9e9 元的定点值）。
        """
        if isinstance(yuan, str):
            text = yuan.strip()
            neg = text.startswith("-")
            if neg:
                text = text[1:]
            if "." in text:
                whole, frac = text.split(".", 1)
            else:
                whole, frac = text, ""
            if not whole:
                whole = "0"
            frac = (frac + "000000")[:6]
            raw = int(whole) * MONEY_SCALE + int(frac)
            return cls(-raw if neg else raw)
        return cls(int(round(float(yuan) * MONEY_SCALE)))

    @classmethod
    def from_float(cls, value):
        """从浮点「元」构造。精度上限见 :meth:`from_yuan`。"""
        return cls(int(round(float(value) * MONEY_SCALE)))

    def __str__(self):
        sign = "-" if self.raw < 0 else ""
        value = abs(self.raw)
        whole = value // MONEY_SCALE
        frac = value % MONEY_SCALE
        if frac == 0:
            return sign + str(whole)
        return sign + ("%d.%06d" % (whole, frac)).rstrip("0")

    def div_price(self, price):
        """金额 ÷ 价格 → 数量。"""
        if not isinstance(price, Price):
            raise TypeError("expected Price, got %r" % (type(price).__name__,))
        return Qty(core().money_div_price(self.raw, price.raw))


def self_test():
    """端到端自检。返回被验证过的关键断言数量。

    用于部署后确认动态库版本、精度、取整三条链路都正常。
    """
    checks = []

    price = Price.parse("10.05")
    checks.append(("parse", price.raw == 10050000))
    checks.append(("str", str(price) == "10.05"))

    qty = Qty.from_units(2000)
    money = price.mul_qty(qty)
    checks.append(("mul", str(money) == "20100"))
    checks.append(("div", money.div_price(price) == qty))

    cent = Price.parse("0.01")
    checks.append(
        ("round_half_up", Price.parse("10.005").round_to_tick(cent) == Price.parse("10.01"))
    )
    checks.append(
        ("round_down", Price.parse("10.004").round_to_tick(cent) == Price.parse("10.00"))
    )

    lot = Qty.from_units(100)
    checks.append(("lot_floor", Qty.from_units(2345).floor_to_step(lot) == Qty.from_units(2300)))

    # 浮点误差的经典回归：0.1 + 0.2 != 0.3，定点域必须精确
    three_tenths = Price.parse("0.1").mul_qty(Qty.parse("3"))
    checks.append(("exact_decimal", str(three_tenths) == "0.3"))

    failed = [name for name, ok in checks if not ok]
    if failed:
        raise NativeError("self_test failed: " + ", ".join(failed))
    return len(checks)


# ---------------------------------------------------------------------------------------------
