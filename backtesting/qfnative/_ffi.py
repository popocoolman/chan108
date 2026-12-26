# -*- coding: utf-8 -*-
"""QuantFrame 原生核心的 ctypes 绑定（底层）。

# 为什么用 ctypes 而不是 PyO3 扩展

PyO3 生成的 .pyd 与具体 Python 版本 ABI 绑定。本项目要求同一份 Rust 引擎
既服务 Python 3.13 的研究/回测环境，又服务 Python 3.7 的通达信实盘环境，
所以走 C ABI + ctypes：同一个 quantframe_core.dll 两个版本都能加载。

# 编码约束

本文件被 Python 3.7 与 3.13 同时加载，因此**禁止**使用：
  - 海象运算符 ``:=``（3.8+）
  - ``dict[str, int]`` 之类内置泛型注解（3.9+）
  - f-string 的 ``=`` 说明符（3.8+）
  - ``functools.cached_property``（3.8+）
"""

from __future__ import absolute_import, division, print_function

import array
import ctypes
import os
import sys

from . import _ffi_ext

#: 与 Rust 侧 ``qf_core::ABI_VERSION`` 必须一致。不一致直接拒绝加载。
ABI_VERSION = 1

ERR_OK = 0
ERR_NULL = -1
ERR_UTF8 = -2
ERR_PARSE = -3
ERR_OVERFLOW = -4
ERR_PANIC = -99

#: NaN 常量（3.7 没有 math.nan 的便捷写法，这里统一一处）。
_NAN = float("nan")

_ERR_NAMES = {
    ERR_NULL: "null pointer",
    ERR_UTF8: "invalid utf-8",
    ERR_PARSE: "parse error",
    ERR_OVERFLOW: "overflow",
    ERR_PANIC: "panic in rust core",
}


# ---------------------------------------------------------------------------------------------
# f64 缓冲区助手：批量 ABI 用它们把整段数组一次交给 Rust，避免逐元素装箱。
# 有 numpy 就走零拷贝视图，没有就退回 array('d')，两条路径都能被 ctypes 取到地址。
# ---------------------------------------------------------------------------------------------


def _to_f64(values, n):
    """把序列转成连续 f64 缓冲（长度至少 ``n``）。二维面板会被拉平。"""
    try:
        import numpy as _np
    except Exception:
        _np = None
    if _np is not None:
        arr = _np.ascontiguousarray(values, dtype=_np.float64)
        if arr.ndim > 1:
            arr = arr.reshape(-1)
        if arr.size >= n:
            return arr
    if isinstance(values, array.array) and values.typecode == "d" and len(values) >= n:
        return values
    return array.array("d", [float(v) for v in values[:n]])


def _f64_addr(buf):
    """取 f64 缓冲的地址，转成 ctypes 的 `POINTER(c_double)`。"""
    if hasattr(buf, "ctypes"):  # numpy 数组
        return ctypes.cast(buf.ctypes.data, ctypes.POINTER(ctypes.c_double))
    return ctypes.cast(buf.buffer_info()[0], ctypes.POINTER(ctypes.c_double))


def _empty_f64(n):
    """分配长度为 ``n`` 的输出缓冲（有 numpy 就用 ndarray，省掉一次拷贝）。"""
    try:
        import numpy as _np
    except Exception:
        return array.array("d", bytes(8 * n))
    return _np.empty(n, dtype=_np.float64)


def _from_f64(buf):
    """把输出缓冲交回调用方：有 numpy 就是 ndarray（零拷贝），否则是 array('d')。"""
    return buf


class NativeError(RuntimeError):
    """Rust 核心返回错误，或绑定层自身失败。"""

    def __init__(self, message, code=None):
        self.code = code
        RuntimeError.__init__(self, message)


class NativeLibraryNotFound(NativeError):
    """找不到 quantframe_core 动态库。"""


def _lib_filenames():
    if sys.platform.startswith("win"):
        return ("quantframe_core.dll",)
    if sys.platform == "darwin":
        return ("libquantframe_core.dylib",)
    return ("libquantframe_core.so",)


def _search_dirs():
    """按优先级产出可能的库目录。"""
    pkg_dir = os.path.dirname(os.path.abspath(__file__))
    proj_dir = os.path.dirname(pkg_dir)
    # 环境变量优先，便于部署时指向别处
    env = os.environ.get("QF_CORE_DIR")
    if env:
        yield env
    # 打包后的位置
    yield pkg_dir
    yield proj_dir
    # 开发时的 cargo 输出
    yield os.path.join(proj_dir, "rust", "target", "release")
    yield os.path.join(proj_dir, "rust", "target", "debug")


def locate_library():
    """返回动态库的绝对路径，找不到则抛 NativeLibraryNotFound。"""
    env_file = os.environ.get("QF_CORE_LIB")
    if env_file:
        if os.path.isfile(env_file):
            return env_file
        for name in _lib_filenames():
            candidate = os.path.join(env_file, name)
            if os.path.isfile(candidate):
                return candidate

    for directory in _search_dirs():
        for name in _lib_filenames():
            candidate = os.path.join(directory, name)
            if os.path.isfile(candidate):
                return candidate

    raise NativeLibraryNotFound(
        "cannot find %s; set QF_CORE_LIB to the full path or build with "
        "`cargo build --release` under quant_system/rust" % (_lib_filenames()[0],)
    )


def _configure_ext(lib):
    """声明指标与风控导出函数的 argtypes/restype。

    这里用 ``hasattr`` 做能力检测，而不是递增 ``ABI_VERSION``：
    新增导出函数是纯增量改动，旧绑定 + 新库、新绑定 + 旧库都应该能工作。
    只有**修改**既有函数签名或语义时才需要递增 ``ABI_VERSION``。
    """
    c_i32 = ctypes.c_int32
    c_i64 = ctypes.c_int64
    c_u32 = ctypes.c_uint32
    c_f64 = ctypes.c_double
    p_f64 = ctypes.POINTER(ctypes.c_double)
    p_i64 = ctypes.POINTER(ctypes.c_int64)
    p_i32 = ctypes.POINTER(ctypes.c_int32)
    c_size = ctypes.c_size_t
    c_void_p = ctypes.c_void_p

    if hasattr(lib, "qf_ind_new"):
        lib.qf_ind_new.restype = c_void_p
        lib.qf_ind_new.argtypes = [c_u32, c_i64, c_i64, c_i64, c_f64]
        lib.qf_ind_free.restype = None
        lib.qf_ind_free.argtypes = [c_void_p]
        lib.qf_ind_push.restype = c_i32
        lib.qf_ind_push.argtypes = [
            c_void_p, c_f64, c_f64, c_f64, p_f64, p_f64, p_f64,
        ]
        lib.qf_ind_warmup.restype = c_i64
        lib.qf_ind_warmup.argtypes = [c_void_p]
        lib.qf_ind_reset.restype = c_i32
        lib.qf_ind_reset.argtypes = [c_void_p]

    if hasattr(lib, "qf_ind_series"):
        lib.qf_ind_series.restype = c_i64
        lib.qf_ind_series.argtypes = [
            c_void_p, p_f64, p_f64, p_f64, c_size, p_f64, p_f64, p_f64,
        ]

    if hasattr(lib, "qf_panel_ind_series"):
        lib.qf_panel_ind_series.restype = c_i64
        lib.qf_panel_ind_series.argtypes = [
            c_u32, c_i64, c_i64, c_i64, c_f64,
            p_f64, p_f64, p_f64, c_size, c_size, p_f64, p_f64, p_f64,
        ]

    if hasattr(lib, "qf_risk_fixed_risk"):
        lib.qf_risk_fixed_risk.restype = c_i32
        lib.qf_risk_fixed_risk.argtypes = [
            c_i64, c_i64, c_i64, c_f64, c_f64, c_i64, p_i64, p_i32,
        ]
        lib.qf_risk_fixed_fraction.restype = c_i32
        lib.qf_risk_fixed_fraction.argtypes = [
            c_i64, c_i64, c_f64, c_f64, c_i64, p_i64, p_i32,
        ]
        lib.qf_risk_cap_by_cash.restype = c_i32
        lib.qf_risk_cap_by_cash.argtypes = [
            c_i64, c_i64, c_i64, c_i64, p_i64, p_i32,
        ]
        lib.qf_risk_atr_stop.restype = c_i32
        lib.qf_risk_atr_stop.argtypes = [c_i64, c_i64, c_f64, c_i32, p_i64]
        lib.qf_risk_pct_stop.restype = c_i32
        lib.qf_risk_pct_stop.argtypes = [c_i64, c_f64, c_i32, p_i64]

        lib.qf_risk_chandelier_new.restype = c_void_p
        lib.qf_risk_chandelier_new.argtypes = [c_f64, c_i32]
        lib.qf_risk_chandelier_update.restype = c_i32
        lib.qf_risk_chandelier_update.argtypes = [
            c_void_p, c_i64, c_i64, c_i64, p_i64,
        ]
        lib.qf_risk_chandelier_free.restype = None
        lib.qf_risk_chandelier_free.argtypes = [c_void_p]

        lib.qf_risk_breaker_new.restype = c_void_p
        lib.qf_risk_breaker_new.argtypes = []
        lib.qf_risk_breaker_new_with_tiers.restype = c_void_p
        lib.qf_risk_breaker_new_with_tiers.argtypes = [p_f64, c_size]
        lib.qf_risk_breaker_observe.restype = c_f64
        lib.qf_risk_breaker_observe.argtypes = [c_void_p, c_i64]
        lib.qf_risk_breaker_drawdown.restype = c_f64
        lib.qf_risk_breaker_drawdown.argtypes = [c_void_p]
        lib.qf_risk_breaker_free.restype = None
        lib.qf_risk_breaker_free.argtypes = [c_void_p]

    if hasattr(lib, "qf_factor_new"):
        c_f64 = ctypes.c_double
        c_i32 = ctypes.c_int32
        c_i64 = ctypes.c_int64
        c_u32 = ctypes.c_uint32
        c_size = ctypes.c_size_t
        c_void_p = ctypes.c_void_p
        p_f64 = ctypes.POINTER(ctypes.c_double)
        c_cstr = ctypes.c_char_p

        lib.qf_factor_new.restype = c_void_p
        lib.qf_factor_new.argtypes = [c_cstr, c_i64, c_f64]
        lib.qf_factor_free.restype = None
        lib.qf_factor_free.argtypes = [c_void_p]
        # push: handle, o, h, l, c, volume, turnover, synthetic, out
        lib.qf_factor_push.restype = c_i32
        lib.qf_factor_push.argtypes = [
            c_void_p, c_f64, c_f64, c_f64, c_f64, c_f64, c_f64, c_i32, p_f64,
        ]
        lib.qf_factor_warmup.restype = c_i64
        lib.qf_factor_warmup.argtypes = [c_void_p]
        lib.qf_factor_reset.restype = c_i32
        lib.qf_factor_reset.argtypes = [c_void_p]
        lib.qf_factor_names.restype = c_void_p
        lib.qf_factor_names.argtypes = []
        lib.qf_factor_str_free.restype = None
        lib.qf_factor_str_free.argtypes = [c_void_p]

        lib.qf_cross_spearman.restype = c_f64
        lib.qf_cross_spearman.argtypes = [c_size, p_f64, p_f64]
        lib.qf_cross_pearson.restype = c_f64
        lib.qf_cross_pearson.argtypes = [c_size, p_f64, p_f64]
        lib.qf_cross_ranks.restype = c_i32
        lib.qf_cross_ranks.argtypes = [c_size, p_f64, p_f64]
        lib.qf_cross_zscore.restype = c_i32
        lib.qf_cross_zscore.argtypes = [c_size, p_f64, p_f64]
        lib.qf_cross_winsorize.restype = c_i32
        lib.qf_cross_winsorize.argtypes = [
            c_size, p_f64, c_f64, c_f64, p_f64,
        ]
        lib.qf_cross_quantile_groups.restype = c_i32
        lib.qf_cross_quantile_groups.argtypes = [c_size, p_f64, c_u32, p_f64]

        lib.qf_panel_new.restype = c_void_p
        lib.qf_panel_new.argtypes = [c_u32, c_u32]
        lib.qf_panel_free.restype = None
        lib.qf_panel_free.argtypes = [c_void_p]
        lib.qf_panel_add.restype = c_i32
        lib.qf_panel_add.argtypes = [c_void_p, c_size, p_f64, p_f64, c_i64]
        lib.qf_panel_periods.restype = c_i64
        lib.qf_panel_periods.argtypes = [c_void_p]
        lib.qf_panel_run.restype = c_i32
        lib.qf_panel_run.argtypes = [c_void_p, p_f64]
        lib.qf_panel_layer.restype = c_i32
        lib.qf_panel_layer.argtypes = [c_void_p, c_u32, p_f64, p_f64]


def _configure(lib):
    """声明所有导出函数的 argtypes/restype。

    这一步不是可选的：在 64 位平台上，ctypes 默认把未声明的返回值当 C int
    (32 位) 处理，指针会被截断成垃圾值，表现为随机崩溃或内存损坏。
    """
    c_i32 = ctypes.c_int32
    c_i64 = ctypes.c_int64
    c_u32 = ctypes.c_uint32
    p_i64 = ctypes.POINTER(ctypes.c_int64)
    c_cstr = ctypes.c_char_p
    c_void_p = ctypes.c_void_p

    lib.qf_abi_version.restype = c_u32
    lib.qf_abi_version.argtypes = []

    lib.qf_last_error.restype = c_i32
    lib.qf_last_error.argtypes = [c_void_p, ctypes.c_size_t]

    lib.qf_str_free.restype = None
    lib.qf_str_free.argtypes = [c_void_p]

    lib.qf_price_from_str.restype = c_i32
    lib.qf_price_from_str.argtypes = [c_cstr, p_i64]

    lib.qf_price_to_str.restype = c_void_p
    lib.qf_price_to_str.argtypes = [c_i64]

    lib.qf_price_round_to_tick.restype = c_i32
    lib.qf_price_round_to_tick.argtypes = [c_i64, c_i64, p_i64]

    lib.qf_qty_from_str.restype = c_i32
    lib.qf_qty_from_str.argtypes = [c_cstr, p_i64]

    lib.qf_qty_floor_step.restype = c_i32
    lib.qf_qty_floor_step.argtypes = [c_i64, c_i64, p_i64]

    lib.qf_price_mul_qty.restype = c_i32
    lib.qf_price_mul_qty.argtypes = [c_i64, c_i64, p_i64]

    lib.qf_money_div_price.restype = c_i32
    lib.qf_money_div_price.argtypes = [c_i64, c_i64, p_i64]

    _configure_ext(lib)
    _ffi_ext.configure(lib)


class NativeCore(object):
    """已加载的原生核心。"""

    def __init__(self, lib, path):
        self.lib = lib
        self.path = path

    # -- 错误 ------------------------------------------------------------------

    def last_error(self):
        needed = self.lib.qf_last_error(None, 0)
        if needed <= 0:
            return ""
        buf = ctypes.create_string_buffer(needed + 1)
        self.lib.qf_last_error(buf, needed + 1)
        return buf.value.decode("utf-8", "replace")

    def raise_for(self, code, what):
        name = _ERR_NAMES.get(code, "error")
        detail = self.last_error()
        message = "%s failed: %s (code %d)" % (what, name, code)
        if detail:
            message += ": " + detail
        raise NativeError(message, code)

    def expect(self, code, what):
        if code != ERR_OK:
            self.raise_for(code, what)
        return code

    # -- 价格 ------------------------------------------------------------------

    def price_from_str(self, text):
        if not isinstance(text, str):
            text = str(text)
        out = ctypes.c_int64(0)
        code = self.lib.qf_price_from_str(text.encode("utf-8"), ctypes.byref(out))
        self.expect(code, "price_from_str(%r)" % (text,))
        return out.value

    def price_to_str(self, raw):
        ptr = self.lib.qf_price_to_str(ctypes.c_int64(raw))
        if not ptr:
            raise NativeError("price_to_str returned null")
        try:
            # 必须用 string_at 手动读取再显式释放：
            # 若把 restype 写成 c_char_p，ctypes 会自动复制并丢弃原指针，导致泄漏。
            return ctypes.string_at(ptr).decode("ascii")
        finally:
            self.lib.qf_str_free(ptr)

    def price_round_to_tick(self, raw, tick_raw):
        out = ctypes.c_int64(0)
        code = self.lib.qf_price_round_to_tick(
            ctypes.c_int64(raw), ctypes.c_int64(tick_raw), ctypes.byref(out)
        )
        self.expect(code, "price_round_to_tick")
        return out.value

    # -- 数量 ------------------------------------------------------------------

    def qty_from_str(self, text):
        if not isinstance(text, str):
            text = str(text)
        out = ctypes.c_int64(0)
        code = self.lib.qf_qty_from_str(text.encode("utf-8"), ctypes.byref(out))
        self.expect(code, "qty_from_str(%r)" % (text,))
        return out.value

    def qty_floor_step(self, raw, step_raw):
        out = ctypes.c_int64(0)
        code = self.lib.qf_qty_floor_step(
            ctypes.c_int64(raw), ctypes.c_int64(step_raw), ctypes.byref(out)
        )
        self.expect(code, "qty_floor_step")
        return out.value

    # -- 金额 ------------------------------------------------------------------

    def price_mul_qty(self, price_raw, qty_raw):
        out = ctypes.c_int64(0)
        code = self.lib.qf_price_mul_qty(
            ctypes.c_int64(price_raw), ctypes.c_int64(qty_raw), ctypes.byref(out)
        )
        self.expect(code, "price_mul_qty")
        return out.value

    def money_div_price(self, money_raw, price_raw):
        out = ctypes.c_int64(0)
        code = self.lib.qf_money_div_price(
            ctypes.c_int64(money_raw), ctypes.c_int64(price_raw), ctypes.byref(out)
        )
        self.expect(code, "money_div_price")
        return out.value

    # -- 能力检测 --------------------------------------------------------------

    @property
    def supports_indicators(self):
        """这个库是否导出了指标 API。"""
        return hasattr(self.lib, "qf_ind_new")

    @property
    def supports_risk(self):
        """这个库是否导出了风控 API。"""
        return hasattr(self.lib, "qf_risk_fixed_risk")

    @property
    def supports_ind_series(self):
        """这个库是否导出了指标批量 API（`qf_ind_series`）。"""
        return hasattr(self.lib, "qf_ind_series")

    @property
    def supports_panel_ind(self):
        """这个库是否导出了面板级指标 API（`qf_panel_ind_series`）。"""
        return hasattr(self.lib, "qf_panel_ind_series")

    def _require(self, ok, what):
        if not ok:
            raise NativeError(
                "%s is missing from %s; rebuild the Rust core with "
                "`cargo build --release` under quant_system/rust" % (what, self.path)
            )

    # -- 指标 ------------------------------------------------------------------

    def ind_new(self, kind, p1=0, p2=0, p3=0, pf=0.0):
        """创建指标实例，返回不透明句柄。"""
        self._require(self.supports_indicators, "indicator API")
        handle = self.lib.qf_ind_new(
            ctypes.c_uint32(kind),
            ctypes.c_int64(p1),
            ctypes.c_int64(p2),
            ctypes.c_int64(p3),
            ctypes.c_double(pf),
        )
        if not handle:
            self.raise_for(ERR_PARSE, "ind_new(kind=%d)" % (kind,))
        return handle

    def ind_free(self, handle):
        if handle:
            self.lib.qf_ind_free(ctypes.c_void_p(handle))

    def ind_warmup(self, handle):
        return self.lib.qf_ind_warmup(ctypes.c_void_p(handle))

    def ind_reset(self, handle):
        return self.expect(
            self.lib.qf_ind_reset(ctypes.c_void_p(handle)), "ind_reset"
        )

    def ind_push(self, handle, a, b, c):
        """推进一步。

        返回 ``(ready, o1, o2, o3)``。``ready`` 为 False 时三个输出都是 NaN，
        表示该指标还在预热。
        """
        o1 = ctypes.c_double(_NAN)
        o2 = ctypes.c_double(_NAN)
        o3 = ctypes.c_double(_NAN)
        code = self.lib.qf_ind_push(
            ctypes.c_void_p(handle),
            ctypes.c_double(a),
            ctypes.c_double(b),
            ctypes.c_double(c),
            ctypes.byref(o1),
            ctypes.byref(o2),
            ctypes.byref(o3),
        )
        if code == ERR_OK:
            return True, o1.value, o2.value, o3.value
        if code == 1:
            return False, o1.value, o2.value, o3.value
        self.raise_for(code, "ind_push")

    def ind_series(self, handle, a, b=None, c=None, arity=1):
        """整条序列一次算完（批量 ABI，`qf_ind_series`）。

        为什么需要它：`ind_push` 每个样本跨一次 FFI 边界，实测单次约 3.9 µs
        （几乎全是 ctypes 与装箱成本，Rust 里算 EMA 是纳秒级）。24 万点逐样本调用
        要 2.3 s，纯 Python 递推只要 58 ms —— **逐样本调原生反而慢 40 倍**。
        本方法一次调用算完整条序列，同规模约 2 ms。

        参数
        ----
        a, b, c : 数值序列（list / array / numpy 数组），`b`/`c` 可为 None（按 0.0）。
        arity   : 输出槽位数，1（SMA/EMA/RSI/…）或 3（BOLL/DONCHIAN/MACD）。

        返回
        ----
        长度 ``arity`` 的列表，每项与 ``a`` 等长；未就绪的位置是 ``NaN``。
        """
        self._require(self.supports_ind_series, "ind_series API")
        n = len(a)
        if n == 0:
            return [_empty_f64(n) for _ in range(arity)]

        keep = []

        def _in(values):
            if values is None:
                return None
            if len(values) < n:
                raise NativeError(
                    "ind_series: 输入长度不足（需要 %d，收到 %d）" % (n, len(values))
                )
            buf = _to_f64(values, n)
            keep.append(buf)
            return _f64_addr(buf)

        pa = _in(a)
        pb = _in(b)
        pc = _in(c)

        outs = [_empty_f64(n) for _ in range(arity)]
        ptrs = [_f64_addr(o) for o in outs]
        while len(ptrs) < 3:
            ptrs.append(None)

        code = self.lib.qf_ind_series(
            ctypes.c_void_p(handle), pa, pb, pc, ctypes.c_size_t(n),
            ptrs[0], ptrs[1], ptrs[2],
        )
        if code < 0:
            self.raise_for(int(code), "ind_series")
        return [_from_f64(o) for o in outs]

    def panel_ind_series(self, kind, p1, p2, p3, pf, a, b=None, c=None,
                         n_syms=0, n_bars=0, arity=1):
        """面板级指标：**一次调用算完 N 只 × T 根**。

        `qf_ind_series` 是一只一次调用，2000 只就是 2000 次跨边界；单次固定开销约
        32 µs（ctypes 参数包装），而 Rust 算 240 根只要约 0.5 µs —— 固定开销是计算
        的 60 倍。整块面板一次进出，2000 只 48 万点从 64.5 ms 压到 10 ms 量级。

        参数
        ----
        a, b, c : 长度 ``n_syms * n_bars`` 的连续缓冲（或形状 ``(n_syms, n_bars)``
                  的二维数组），第 s 只在 ``[s*n_bars, (s+1)*n_bars)``。
        n_syms, n_bars : 面板维度。
        arity   : 输出槽位数（1 或 3）。

        返回形状 ``(n_syms, n_bars)`` 的数组列表（未就绪为 ``NaN``）。
        """
        self._require(self.supports_panel_ind, "panel_ind_series API")
        n_syms = int(n_syms)
        n_bars = int(n_bars)
        total = n_syms * n_bars
        if total <= 0:
            return [_empty_f64(0) for _ in range(arity)]

        keep = []

        def _in(values):
            if values is None:
                return None
            buf = _to_f64(values, total)
            if len(buf) < total:
                raise NativeError(
                    "panel_ind_series: 输入长度不足（需要 %d，收到 %d）"
                    % (total, len(buf))
                )
            keep.append(buf)
            return _f64_addr(buf)

        pa = _in(a)
        pb = _in(b)
        pc = _in(c)

        outs = [_empty_f64(total) for _ in range(arity)]
        ptrs = [_f64_addr(o) for o in outs]
        while len(ptrs) < 3:
            ptrs.append(None)

        code = self.lib.qf_panel_ind_series(
            ctypes.c_uint32(kind),
            ctypes.c_int64(p1), ctypes.c_int64(p2), ctypes.c_int64(p3),
            ctypes.c_double(pf),
            pa, pb, pc,
            ctypes.c_size_t(n_syms), ctypes.c_size_t(n_bars),
            ptrs[0], ptrs[1], ptrs[2],
        )
        if code < 0:
            self.raise_for(int(code), "panel_ind_series")
        shaped = []
        for o in outs:
            try:
                shaped.append(o.reshape(n_syms, n_bars))
            except AttributeError:  # 无 numpy：保持一维
                shaped.append(o)
        return shaped

    # -- 风控 ------------------------------------------------------------------

    def risk_fixed_risk(self, equity_raw, entry_raw, stop_raw,
                        risk_pct, max_position_pct, lot_size):
        """返回 ``(qty_raw, binding_code)``。"""
        self._require(self.supports_risk, "risk API")
        qty = ctypes.c_int64(0)
        binding = ctypes.c_int32(-1)
        code = self.lib.qf_risk_fixed_risk(
            ctypes.c_int64(equity_raw),
            ctypes.c_int64(entry_raw),
            ctypes.c_int64(stop_raw),
            ctypes.c_double(risk_pct),
            ctypes.c_double(max_position_pct),
            ctypes.c_int64(lot_size),
            ctypes.byref(qty),
            ctypes.byref(binding),
        )
        self.expect(code, "risk_fixed_risk")
        return qty.value, binding.value

    def risk_fixed_fraction(self, equity_raw, entry_raw, alloc_pct,
                            max_position_pct, lot_size):
        """返回 ``(qty_raw, binding_code)``。"""
        self._require(self.supports_risk, "risk API")
        qty = ctypes.c_int64(0)
        binding = ctypes.c_int32(-1)
        code = self.lib.qf_risk_fixed_fraction(
            ctypes.c_int64(equity_raw),
            ctypes.c_int64(entry_raw),
            ctypes.c_double(alloc_pct),
            ctypes.c_double(max_position_pct),
            ctypes.c_int64(lot_size),
            ctypes.byref(qty),
            ctypes.byref(binding),
        )
        self.expect(code, "risk_fixed_fraction")
        return qty.value, binding.value

    def risk_cap_by_cash(self, qty_raw, cash_raw, entry_raw, lot_size):
        """返回 ``(qty_raw, binding_code)``。"""
        self._require(self.supports_risk, "risk API")
        qty = ctypes.c_int64(0)
        binding = ctypes.c_int32(-1)
        code = self.lib.qf_risk_cap_by_cash(
            ctypes.c_int64(qty_raw),
            ctypes.c_int64(cash_raw),
            ctypes.c_int64(entry_raw),
            ctypes.c_int64(lot_size),
            ctypes.byref(qty),
            ctypes.byref(binding),
        )
        self.expect(code, "risk_cap_by_cash")
        return qty.value, binding.value

    def risk_atr_stop(self, entry_raw, atr_raw, multiplier, is_long):
        """返回止损价 raw，无解时返回 None。"""
        self._require(self.supports_risk, "risk API")
        out = ctypes.c_int64(0)
        code = self.lib.qf_risk_atr_stop(
            ctypes.c_int64(entry_raw),
            ctypes.c_int64(atr_raw),
            ctypes.c_double(multiplier),
            ctypes.c_int32(1 if is_long else 0),
            ctypes.byref(out),
        )
        if code == ERR_OK:
            return out.value
        if code == 1:
            return None
        self.raise_for(code, "risk_atr_stop")

    def risk_pct_stop(self, entry_raw, pct, is_long):
        """返回止损价 raw，无解时返回 None。"""
        self._require(self.supports_risk, "risk API")
        out = ctypes.c_int64(0)
        code = self.lib.qf_risk_pct_stop(
            ctypes.c_int64(entry_raw),
            ctypes.c_double(pct),
            ctypes.c_int32(1 if is_long else 0),
            ctypes.byref(out),
        )
        if code == ERR_OK:
            return out.value
        if code == 1:
            return None
        self.raise_for(code, "risk_pct_stop")

    def risk_chandelier_new(self, multiplier, is_long):
        self._require(self.supports_risk, "risk API")
        handle = self.lib.qf_risk_chandelier_new(
            ctypes.c_double(multiplier), ctypes.c_int32(1 if is_long else 0)
        )
        if not handle:
            self.raise_for(ERR_PARSE, "risk_chandelier_new")
        return handle

    def risk_chandelier_update(self, handle, high_raw, low_raw, atr_raw):
        """返回当前止损价 raw，尚不可用时返回 None。"""
        out = ctypes.c_int64(0)
        code = self.lib.qf_risk_chandelier_update(
            ctypes.c_void_p(handle),
            ctypes.c_int64(high_raw),
            ctypes.c_int64(low_raw),
            ctypes.c_int64(atr_raw),
            ctypes.byref(out),
        )
        if code == ERR_OK:
            return out.value
        if code == 1:
            return None
        self.raise_for(code, "risk_chandelier_update")

    def risk_chandelier_free(self, handle):
        if handle:
            self.lib.qf_risk_chandelier_free(ctypes.c_void_p(handle))

    def risk_breaker_new(self, tiers=None):
        """创建回撤熔断器。``tiers`` 是 ``[(阈值, 系数), ...]``。"""
        self._require(self.supports_risk, "risk API")
        if not tiers:
            handle = self.lib.qf_risk_breaker_new()
        else:
            flat = []
            for pair in tiers:
                flat.append(float(pair[0]))
                flat.append(float(pair[1]))
            arr = (ctypes.c_double * len(flat))(*flat)
            handle = self.lib.qf_risk_breaker_new_with_tiers(arr, len(flat) // 2)
        if not handle:
            self.raise_for(ERR_PARSE, "risk_breaker_new")
        return handle

    def risk_breaker_observe(self, handle, equity_raw):
        return self.lib.qf_risk_breaker_observe(
            ctypes.c_void_p(handle), ctypes.c_int64(equity_raw)
        )

    def risk_breaker_drawdown(self, handle):
        return self.lib.qf_risk_breaker_drawdown(ctypes.c_void_p(handle))

    def risk_breaker_free(self, handle):
        if handle:
            self.lib.qf_risk_breaker_free(ctypes.c_void_p(handle))

    # -- 因子 ------------------------------------------------------------------

    @property
    def supports_factor(self):
        """这个库是否导出了因子 API。"""
        return hasattr(self.lib, "qf_factor_new")

    def factor_names(self):
        """全部内置因子的规范名列表。"""
        self._require(self.supports_factor, "factor API")
        ptr = self.lib.qf_factor_names()
        if not ptr:
            return []
        try:
            text = ctypes.string_at(ptr).decode("ascii")
        finally:
            self.lib.qf_factor_str_free(ptr)
        return [s for s in text.split(",") if s]

    def factor_new(self, name, window, float_shares=0.0):
        """创建因子句柄。名称未知或参数非法时抛 NativeError。"""
        self._require(self.supports_factor, "factor API")
        handle = self.lib.qf_factor_new(
            name.encode("utf-8"),
            ctypes.c_int64(window),
            ctypes.c_double(float_shares),
        )
        if not handle:
            self.raise_for(ERR_PARSE, "factor_new(%r)" % (name,))
        return handle

    def factor_free(self, handle):
        if handle:
            self.lib.qf_factor_free(ctypes.c_void_p(handle))

    def factor_warmup(self, handle):
        return self.lib.qf_factor_warmup(ctypes.c_void_p(handle))

    def factor_reset(self, handle):
        return self.expect(
            self.lib.qf_factor_reset(ctypes.c_void_p(handle)), "factor_reset"
        )

    def factor_push(self, handle, o, h, l, c, volume, turnover, synthetic=False):
        """喂入一根 K 线，返回因子值（预热期返回 NaN）。"""
        out = ctypes.c_double(_NAN)
        code = self.lib.qf_factor_push(
            ctypes.c_void_p(handle),
            ctypes.c_double(o),
            ctypes.c_double(h),
            ctypes.c_double(l),
            ctypes.c_double(c),
            ctypes.c_double(volume),
            ctypes.c_double(turnover),
            ctypes.c_int32(1 if synthetic else 0),
            ctypes.byref(out),
        )
        if code == 1:
            return _NAN
        self.expect(code, "factor_push")
        return out.value

    # -- 横截面算子 ------------------------------------------------------------

    def _f64_array(self, values):
        """把序列转成 ``(指针, 长度, 保活对象)``。

        有 numpy 或 ``array('d')`` 时是**零拷贝**（只取地址）；只有纯 list 才走一次
        转换。旧实现逐元素 ``buf[i] = float(values[i])``，2000 元素要 1.3 ms ——
        而 Rust 侧算一次秩只要 0.3 ms，转换比计算还贵。
        """
        n = len(values)
        if n == 0:
            return None, 0, None
        buf = _to_f64(values, n)
        return _f64_addr(buf), n, buf

    def cross_spearman(self, x, y):
        """秩相关系数。无定义时返回 NaN。"""
        self._require(self.supports_factor, "factor API")
        bx, n, _kx = self._f64_array(x)
        by, m, _ky = self._f64_array(y)
        if n != m or n == 0:
            return _NAN
        return self.lib.qf_cross_spearman(
            ctypes.c_size_t(n), bx, by
        )

    def cross_pearson(self, x, y):
        """线性相关系数。无定义时返回 NaN。"""
        self._require(self.supports_factor, "factor API")
        bx, n, _kx = self._f64_array(x)
        by, m, _ky = self._f64_array(y)
        if n != m or n == 0:
            return _NAN
        return self.lib.qf_cross_pearson(ctypes.c_size_t(n), bx, by)

    def cross_ranks(self, values):
        """平均秩（并列取均值），1 起。"""
        self._require(self.supports_factor, "factor API")
        bx, n, _k = self._f64_array(values)
        if n == 0:
            return []
        out = _empty_f64(n)
        self.expect(
            self.lib.qf_cross_ranks(ctypes.c_size_t(n), bx, _f64_addr(out)),
            "cross_ranks",
        )
        return out.tolist()

    def cross_zscore(self, values):
        """截面标准化。方差为 0 时返回 None。"""
        self._require(self.supports_factor, "factor API")
        bx, n, _k = self._f64_array(values)
        if n == 0:
            return []
        out = _empty_f64(n)
        code = self.lib.qf_cross_zscore(ctypes.c_size_t(n), bx, _f64_addr(out))
        if code != ERR_OK:
            return None
        return out.tolist()

    def cross_winsorize(self, values, q_low=0.01, q_high=0.99):
        """去极值。参数非法时返回 None。"""
        self._require(self.supports_factor, "factor API")
        bx, n, _k = self._f64_array(values)
        if n == 0:
            return []
        out = _empty_f64(n)
        code = self.lib.qf_cross_winsorize(
            ctypes.c_size_t(n),
            bx,
            ctypes.c_double(q_low),
            ctypes.c_double(q_high),
            _f64_addr(out),
        )
        if code != ERR_OK:
            return None
        return out.tolist()

    def cross_quantile_groups(self, values, groups):
        """按秩等分分组，返回组号列表（0 起）。"""
        self._require(self.supports_factor, "factor API")
        bx, n, _k = self._f64_array(values)
        if n == 0:
            return []
        out = _empty_f64(n)
        code = self.lib.qf_cross_quantile_groups(
            ctypes.c_size_t(n), bx, ctypes.c_uint32(groups), _f64_addr(out)
        )
        if code != ERR_OK:
            return None
        return [int(v) for v in out.tolist()]

    # -- 面板评估 --------------------------------------------------------------

    def panel_new(self, layers=5, min_samples=10):
        """创建面板评估器，返回不透明句柄。"""
        self._require(self.supports_factor, "factor API")
        handle = self.lib.qf_panel_new(
            ctypes.c_uint32(layers), ctypes.c_uint32(min_samples)
        )
        if not handle:
            self.raise_for(ERR_PARSE, "panel_new")
        return handle

    def panel_free(self, handle):
        if handle:
            self.lib.qf_panel_free(ctypes.c_void_p(handle))

    def panel_add(self, handle, factor, ret, ts_secs=0):
        """追加一期截面，返回实际写入的样本数（非有限值被跳过）。"""
        bx, n, _kx = self._f64_array(factor)
        by, m, _ky = self._f64_array(ret)
        if n != m:
            raise NativeError("panel_add: factor/ret 长度不一致")
        if n == 0:
            return 0
        kept = self.lib.qf_panel_add(
            ctypes.c_void_p(handle),
            ctypes.c_size_t(n),
            bx,
            by,
            ctypes.c_int64(int(ts_secs)),
        )
        if kept < 0:
            self.raise_for(kept, "panel_add")
        return kept

    def panel_periods(self, handle):
        return self.lib.qf_panel_periods(ctypes.c_void_p(handle))

    def panel_run(self, handle):
        """返回 9 元组：期数、IC 均值、IC 标准差、IC_IR、IC 胜率、t 值、
        平均样本数、多空收益、单调性。"""
        out = (ctypes.c_double * 9)()
        self.expect(
            self.lib.qf_panel_run(ctypes.c_void_p(handle), out), "panel_run"
        )
        return tuple(out[i] for i in range(9))

    def panel_layer(self, handle, layer):
        """返回单层 (均收益, 累计收益, 胜率, 夏普, 平均样本数)；越界返回 None。"""
        out = (ctypes.c_double * 5)()
        code = self.lib.qf_panel_layer(
            ctypes.c_void_p(handle), ctypes.c_uint32(layer), None, out
        )
        if code != ERR_OK:
            return None
        return tuple(out[i] for i in range(5))


_CORE = None


def load(path=None, force=False):
    """加载（并缓存）原生核心。"""
    global _CORE
    if _CORE is not None and not force and path is None:
        return _CORE

    target = path or locate_library()
    try:
        lib = ctypes.CDLL(target)
    except OSError as exc:
        raise NativeLibraryNotFound(
            "failed to load %s: %s" % (target, exc)
        )
    _configure(lib)

    version = lib.qf_abi_version()
    if version != ABI_VERSION:
        raise NativeError(
            "ABI mismatch: library reports %d, binding expects %d. "
            "Rebuild the Rust core (`cargo build --release`) and regenerate the "
            "bindings." % (version, ABI_VERSION)
        )

    _CORE = _ffi_ext.install(NativeCore)(lib, target)
    return _CORE


def core():
    """返回已加载的核心，未加载则自动加载。"""
    if _CORE is None:
        return load()
    return _CORE
