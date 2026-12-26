# -*- coding: utf-8 -*-
"""执行层 / 因子挖掘 / 预测市场的 ctypes 绑定扩展。

# 为什么单独一个文件

``_ffi.py`` 已经承载了定点数、指标、风控、因子四组绑定。再往里塞三组会让
那个文件失去"一眼看懂"的性质。这里用**混入**的方式扩展 ``NativeCore``：

- ``configure(lib)`` 声明新函数的签名（由 ``_ffi.py`` 调用）；
- ``MIXIN`` 里的函数在导入时被挂到 ``NativeCore`` 上。

于是调用方仍然只面对一个核心对象 ``core()``，不需要知道绑定被拆成了几个文件。

# 版本兼容

新函数全部用 ``hasattr`` 探测。旧版 ``quantframe_core.dll`` 没有这些符号时，
这里安静地跳过，Python 侧的高层模块（``qfnative.mine`` 等）会给出
"请重新编译 Rust 核心"的明确提示，而不是在 ctypes 里崩掉。

# 编码约束

本文件被 Python 3.7 与 3.13 同时加载：

- 禁止海象运算符 ``:=``（3.8+）
- 禁止 ``dict[str, int]`` 之类内置泛型注解（3.9+）
- 禁止 ``functools.cached_property``（3.8+）
"""

from __future__ import absolute_import, division, print_function

import array
import ctypes
import json

_NAN = float("nan")


def _c():
    """常用 ctypes 类型的别名（集中一处，避免每处重复写）。"""
    return {
        "i32": ctypes.c_int32,
        "i64": ctypes.c_int64,
        "u8": ctypes.c_uint8,
        "u32": ctypes.c_uint32,
        "u64": ctypes.c_uint64,
        "f64": ctypes.c_double,
        "size": ctypes.c_size_t,
        "void": ctypes.c_void_p,
        "cstr": ctypes.c_char_p,
        "pf64": ctypes.POINTER(ctypes.c_double),
        "pi32": ctypes.POINTER(ctypes.c_int32),
        "pi64": ctypes.POINTER(ctypes.c_int64),
    }


def configure(lib):
    """声明执行层 / 挖掘 / 预测市场导出函数的签名。"""
    t = _c()
    i32, i64, u8, u32, u64 = t["i32"], t["i64"], t["u8"], t["u32"], t["u64"]
    f64, size, void, cstr, pf64, pi32 = (
        t["f64"], t["size"], t["void"], t["cstr"], t["pf64"], t["pi32"],
    )

    # -- 费用 --------------------------------------------------------------
    # 注意：这一段必须放在 `qf_exec_classify` 守卫**之前**。那个守卫在旧版
    # 动态库上会提前 return，而费用是「回测即实盘」的强一致项，不能被别人
    # 的版本检查连坐。
    if hasattr(lib, "qf_fee_compute"):
        pi64 = t["pi64"]
        lib.qf_fee_compute.restype = i32
        lib.qf_fee_compute.argtypes = [
            i64, i32, i64, i64, i64, i64, pi64, pi64, pi64, pi64, pi64,
        ]
        lib.qf_fee_total.restype = i32
        lib.qf_fee_total.argtypes = [i64, i32, i64, i64, i64, i64, pi64]

    # -- 撮合 --------------------------------------------------------------
    # 与费用同理：撮合规则是「回测即实盘」的第二项强一致要求，不能跟别人
    # 的版本检查连坐，所以放在独立的 hasattr 守卫里。
    if hasattr(lib, "qf_fill_decide"):
        pi64 = t["pi64"]
        lib.qf_fill_decide.restype = i32
        lib.qf_fill_decide.argtypes = [
            i32, i32, i64, i64, i64, i64, i64, f64, i64, i64, i64, i64, i64,
            i32, i32, i64, i64, i64, pi64, pi64,
        ]

    # 每一组都用自己的 ``hasattr`` 守卫，**不再用提前 return**。
    # 提前 return 的代价是：一个"有挖掘/预测、没有执行层"的中间版本动态库，
    # 会让后面所有 argtypes 都没声明——ctypes 于是按默认 ``c_int`` 处理返回值，
    # 把 ``qf_pred_ev`` 之类的 double 静默截断成整数。宁可多写两个 if。
    if hasattr(lib, "qf_exec_classify"):
        lib.qf_exec_classify.restype = i32
        lib.qf_exec_classify.argtypes = [i32]

        lib.qf_exec_backoff_delay.restype = u64
        lib.qf_exec_backoff_delay.argtypes = [u64, u64, u32, u32, u64]

        lib.qf_exec_budget_allow.restype = i32
        lib.qf_exec_budget_allow.argtypes = [u32, u64, u32, u64]

        lib.qf_exec_client_id.restype = i32
        lib.qf_exec_client_id.argtypes = [
            cstr, i32, u64, cstr, u8, ctypes.c_void_p, size,
        ]

        lib.qf_exec_twap.restype = i32
        lib.qf_exec_twap.argtypes = [i64, u32, u64, u64, i64, ctypes.c_void_p,
                                     size]

        lib.qf_exec_vwap.restype = i32
        lib.qf_exec_vwap.argtypes = [
            i64, pf64, size, u64, u64, i64, ctypes.c_void_p, size,
        ]

        lib.qf_exec_pov.restype = i64
        lib.qf_exec_pov.argtypes = [i64, i64, u32, i64]

        lib.qf_exec_reconcile.restype = i32
        lib.qf_exec_reconcile.argtypes = [
            cstr, cstr, u64, i64, ctypes.c_void_p, size,
        ]

    if hasattr(lib, "qf_kill_new"):
        lib.qf_kill_new.restype = void
        lib.qf_kill_new.argtypes = []
        lib.qf_kill_free.restype = None
        lib.qf_kill_free.argtypes = [void]
        lib.qf_kill_trip.restype = i32
        lib.qf_kill_trip.argtypes = [void, i32, cstr, u64]
        lib.qf_kill_reset.restype = i32
        lib.qf_kill_reset.argtypes = [void, i32]
        lib.qf_kill_state.restype = i32
        lib.qf_kill_state.argtypes = [void]
        lib.qf_kill_allow_submit.restype = i32
        lib.qf_kill_allow_submit.argtypes = [void, i32]
        lib.qf_kill_allow_cancel.restype = i32
        lib.qf_kill_allow_cancel.argtypes = [void]
        lib.qf_kill_should_flatten.restype = i32
        lib.qf_kill_should_flatten.argtypes = [void]
        lib.qf_kill_info.restype = i32
        lib.qf_kill_info.argtypes = [void, ctypes.c_void_p, size]

    # -- 挖掘 --------------------------------------------------------------
    if hasattr(lib, "qf_mpanel_new"):
        lib.qf_mpanel_new.restype = void
        lib.qf_mpanel_new.argtypes = [size, size]
        lib.qf_mpanel_free.restype = None
        lib.qf_mpanel_free.argtypes = [void]
        lib.qf_mpanel_set.restype = i32
        lib.qf_mpanel_set.argtypes = [void, cstr, pf64, size]
        lib.qf_mpanel_info.restype = i32
        lib.qf_mpanel_info.argtypes = [void, ctypes.c_void_p, size]

        lib.qf_mine_parse.restype = void
        lib.qf_mine_parse.argtypes = [cstr]
        lib.qf_mine_validate.restype = i32
        lib.qf_mine_validate.argtypes = [cstr, size, size]
        lib.qf_mine_run.restype = i32
        lib.qf_mine_run.argtypes = [void, cstr, ctypes.c_void_p, size]
        lib.qf_mine_eval.restype = i32
        lib.qf_mine_eval.argtypes = [void, cstr, pf64, size]
        lib.qf_mine_score.restype = i32
        lib.qf_mine_score.argtypes = [
            void, cstr, f64, size, size, ctypes.c_void_p, size,
        ]
        lib.qf_field_name.restype = i32
        lib.qf_field_name.argtypes = [i64, ctypes.c_void_p, size]

    # -- 通达信公式 --------------------------------------------------------
    if hasattr(lib, "qf_tdx_new"):
        lib.qf_tdx_new.restype = void
        lib.qf_tdx_new.argtypes = [cstr, i64, i32, cstr, cstr]
        lib.qf_tdx_free.restype = None
        lib.qf_tdx_free.argtypes = [void]
        lib.qf_tdx_output_count.restype = i32
        lib.qf_tdx_output_count.argtypes = [void]
        lib.qf_tdx_output_name.restype = i32
        lib.qf_tdx_output_name.argtypes = [void, i32, ctypes.c_void_p, size]
        lib.qf_tdx_external_count.restype = i32
        lib.qf_tdx_external_count.argtypes = [void]
        lib.qf_tdx_external_name.restype = i32
        lib.qf_tdx_external_name.argtypes = [void, i32, ctypes.c_void_p, size]
        lib.qf_tdx_push.restype = i32
        lib.qf_tdx_push.argtypes = [
            void, f64, f64, f64, f64, f64, f64, pf64, size, pf64, size,
        ]
        if hasattr(lib, "qf_tdx_push_batch"):
            lib.qf_tdx_push_batch.restype = i32
            lib.qf_tdx_push_batch.argtypes = [
                void, pf64, pf64, pf64, pf64, pf64, pf64, size,
                pf64, size, pf64, size,
            ]
        lib.qf_tdx_reset.restype = i32
        lib.qf_tdx_reset.argtypes = [void]
        lib.qf_tdx_bars.restype = i64
        lib.qf_tdx_bars.argtypes = [void]
        lib.qf_tdx_info.restype = i32
        lib.qf_tdx_info.argtypes = [void, ctypes.c_void_p, size]
        # 静态审计：不加载行情，只吃公式文本
        if hasattr(lib, "qf_tdx_audit"):
            lib.qf_tdx_audit.restype = i32
            lib.qf_tdx_audit.argtypes = [
                cstr, i64, cstr, cstr, i64, i64, ctypes.c_void_p, size,
            ]

    if hasattr(lib, "qf_mine_score_array"):
        lib.qf_mine_score_array.restype = i32
        lib.qf_mine_score_array.argtypes = [
            void, pf64, size, f64, size, size, size, ctypes.c_void_p, size,
        ]
    # -- 预测市场 ----------------------------------------------------------
    if hasattr(lib, "qf_pred_ev"):
        lib.qf_pred_ev.restype = f64
        lib.qf_pred_ev.argtypes = [f64, f64, i32, f64]
        lib.qf_pred_edge_ratio.restype = f64
        lib.qf_pred_edge_ratio.argtypes = [f64, f64, i32, f64]
        lib.qf_pred_kelly.restype = f64
        lib.qf_pred_kelly.argtypes = [f64, f64, i32, f64, f64]
        lib.qf_pred_breakeven.restype = f64
        lib.qf_pred_breakeven.argtypes = [f64, i32, f64]
        lib.qf_pred_position_size.restype = f64
        lib.qf_pred_position_size.argtypes = [f64, f64, i32, f64, f64, f64, f64]
        lib.qf_pred_haircut.restype = f64
        lib.qf_pred_haircut.argtypes = [f64, f64, f64]
        lib.qf_pred_prob_from_odds.restype = f64
        lib.qf_pred_prob_from_odds.argtypes = [f64]
        lib.qf_pred_odds_from_prob.restype = f64
        lib.qf_pred_odds_from_prob.argtypes = [f64]

        lib.qf_pred_basket.restype = i32
        lib.qf_pred_basket.argtypes = [
            pf64, pi32, pf64, size, ctypes.c_void_p, size,
        ]
        lib.qf_pred_cross_venue.restype = i32
        lib.qf_pred_cross_venue.argtypes = [
            f64, i32, f64, f64, i32, f64, ctypes.c_void_p, size,
        ]
        lib.qf_pred_calibration.restype = i32
        lib.qf_pred_calibration.argtypes = [
            pf64, pf64, size, size, ctypes.c_void_p, size,
        ]


# =====================================================================================
# NativeCore 的方法（导入时挂上去）
# =====================================================================================

_TXT = ctypes.POINTER(ctypes.c_char)


def _text_call(self, fn, args, what):
    """调用"写字符串到缓冲区"的函数并返回解码后的文本。

    先用长度 0 探测所需大小（返回 ``-(need)``），再分配重试。
    这样调用方永远不需要猜缓冲区多大。
    """
    probe = fn(*(list(args) + [None, 0]))
    if probe >= 0:
        return ""
    need = -probe
    buf = ctypes.create_string_buffer(need)
    rc = fn(*(list(args) + [buf, need]))
    if rc < 0:
        self.raise_for(rc, what)
    return buf.value.decode("utf-8", "replace")


def _json_call(self, fn, args, what):
    text = _text_call(self, fn, args, what)
    if not text:
        return {}
    return json.loads(text)


def _f64_buf(values):
    n = len(values)
    arr = (ctypes.c_double * max(n, 1))()
    for i in range(n):
        arr[i] = float(values[i])
    return arr, n


def _enc(text):
    if not isinstance(text, str):
        text = str(text)
    return text.encode("utf-8")


# -- 执行层 --------------------------------------------------------------------


def supports_exec(self):
    """库是否导出了执行层 API。"""
    return hasattr(self.lib, "qf_exec_classify")


def exec_classify(self, kind):
    """把错误类别码分类：0=已接受 1=可重发 2=必须先对账 3=终态失败。"""
    self._require(self.supports_exec, "exec API")
    code = self.lib.qf_exec_classify(ctypes.c_int32(int(kind)))
    if code < 0:
        self.raise_for(code, "exec_classify(%r)" % (kind,))
    return code


def exec_backoff_delay(self, base_ms, cap_ms, jitter_permille, attempt, entropy):
    """第 attempt 次重试的等待毫秒数（确定性抖动）。"""
    self._require(self.supports_exec, "exec API")
    return self.lib.qf_exec_backoff_delay(
        ctypes.c_uint64(int(base_ms)),
        ctypes.c_uint64(int(cap_ms)),
        ctypes.c_uint32(int(jitter_permille)),
        ctypes.c_uint32(int(attempt)),
        ctypes.c_uint64(int(entropy) & 0xFFFFFFFFFFFFFFFF),
    )


def exec_budget_allow(self, max_attempts, deadline_ms, attempt, elapsed_ms):
    """重试预算是否允许继续。"""
    self._require(self.supports_exec, "exec API")
    return bool(
        self.lib.qf_exec_budget_allow(
            ctypes.c_uint32(int(max_attempts)),
            ctypes.c_uint64(int(deadline_ms)),
            ctypes.c_uint32(int(attempt)),
            ctypes.c_uint64(int(elapsed_ms)),
        )
    )


def exec_client_id(self, strategy, trade_date, seq, symbol, side=0):
    """由意图派生 32 位十六进制客户端委托号（幂等键）。"""
    self._require(self.supports_exec, "exec API")
    return _text_call(
        self,
        self.lib.qf_exec_client_id,
        [_enc(strategy), int(trade_date), int(seq), _enc(symbol), int(side)],
        "exec_client_id",
    )


def exec_twap(self, total, slices, start_ms, end_ms, lot=100):
    """TWAP 拆单计划，返回 dict。"""
    self._require(self.supports_exec, "exec API")
    return _json_call(
        self,
        self.lib.qf_exec_twap,
        [int(total), int(slices), int(start_ms), int(end_ms), int(lot)],
        "exec_twap",
    )


def exec_vwap(self, total, weights, start_ms, end_ms, lot=100):
    """VWAP 拆单计划，返回 dict。"""
    self._require(self.supports_exec, "exec API")
    arr, n = _f64_buf(weights)
    return _json_call(
        self,
        self.lib.qf_exec_vwap,
        [int(total), arr, n, int(start_ms), int(end_ms), int(lot)],
        "exec_vwap",
    )


def exec_pov(self, remaining, observed_volume, participation_permille, lot=100):
    """按参与率计算子单量。"""
    self._require(self.supports_exec, "exec API")
    return self.lib.qf_exec_pov(
        ctypes.c_int64(int(remaining)),
        ctypes.c_int64(int(observed_volume)),
        ctypes.c_uint32(int(participation_permille)),
        ctypes.c_int64(int(lot)),
    )


def exec_reconcile(self, local_lines, venue_lines, query_after_ms=3000,
                   fill_tolerance=0):
    """对账。``local_lines`` / ``venue_lines`` 是已格式化好的 Tab 分隔行。"""
    self._require(self.supports_exec, "exec API")
    local = "\n".join(local_lines)
    venue = "\n".join(venue_lines)
    return _json_call(
        self,
        self.lib.qf_exec_reconcile,
        [_enc(local), _enc(venue), int(query_after_ms), int(fill_tolerance)],
        "exec_reconcile",
    )


def kill_new(self):
    """创建熔断器句柄。"""
    self._require(self.supports_exec, "exec API")
    handle = self.lib.qf_kill_new()
    if not handle:
        self.raise_for(-3, "kill_new")
    return handle


def kill_free(self, handle):
    if handle:
        self.lib.qf_kill_free(ctypes.c_void_p(handle))


def kill_trip(self, handle, level, reason, now_ms=0):
    """触发熔断，返回是否发生状态升级。"""
    return bool(
        self.lib.qf_kill_trip(
            ctypes.c_void_p(handle),
            ctypes.c_int32(int(level)),
            _enc(reason),
            ctypes.c_uint64(int(now_ms)),
        )
    )


def kill_reset(self, handle, authorized=False):
    """人工复位。"""
    return bool(
        self.lib.qf_kill_reset(ctypes.c_void_p(handle), ctypes.c_int32(1 if authorized else 0))
    )


def kill_state(self, handle):
    """0=正常 1=停开仓 2=只减仓 3=清仓中 4=全停。"""
    return self.lib.qf_kill_state(ctypes.c_void_p(handle))


def kill_allow_submit(self, handle, is_close=False):
    return bool(
        self.lib.qf_kill_allow_submit(
            ctypes.c_void_p(handle), ctypes.c_int32(1 if is_close else 0)
        )
    )


def kill_allow_cancel(self, handle):
    return bool(self.lib.qf_kill_allow_cancel(ctypes.c_void_p(handle)))


def kill_should_flatten(self, handle):
    return bool(self.lib.qf_kill_should_flatten(ctypes.c_void_p(handle)))


def kill_info(self, handle):
    return _json_call(self, self.lib.qf_kill_info, [ctypes.c_void_p(handle)], "kill_info")


# -- 因子挖掘 ------------------------------------------------------------------


def supports_mine(self):
    """库是否导出了挖掘 API。"""
    return hasattr(self.lib, "qf_mine_run")


def mpanel_new(self, t, n):
    """新建面板（t 期 × n 标的）。"""
    self._require(self.supports_mine, "mine API")
    h = self.lib.qf_mpanel_new(ctypes.c_size_t(int(t)), ctypes.c_size_t(int(n)))
    if not h:
        self.raise_for(-3, "mpanel_new")
    return h


def mpanel_free(self, handle):
    if handle:
        self.lib.qf_mpanel_free(ctypes.c_void_p(handle))


def mpanel_set(self, handle, field, values):
    """写入一个字段（长度必须是 ``t*n``）。"""
    arr, n = _f64_buf(values)
    code = self.lib.qf_mpanel_set(
        ctypes.c_void_p(handle), _enc(field), arr, ctypes.c_size_t(n)
    )
    self.expect(code, "mpanel_set(%s)" % (field,))
    return n


def mpanel_info(self, handle):
    return _json_call(self, self.lib.qf_mpanel_info, [ctypes.c_void_p(handle)], "mpanel_info")


def mine_parse(self, expression):
    """解析表达式并返回规范形式。"""
    self._require(self.supports_mine, "mine API")
    ptr = self.lib.qf_mine_parse(_enc(expression))
    if not ptr:
        self.raise_for(-3, "mine_parse(%r)" % (expression,))
    try:
        return ctypes.string_at(ptr).decode("utf-8")
    finally:
        self.lib.qf_str_free(ptr)


def mine_validate(self, expression, max_nodes=0, max_term=0):
    """校验表达式，合法返回 True。"""
    self._require(self.supports_mine, "mine API")
    code = self.lib.qf_mine_validate(
        _enc(expression), ctypes.c_size_t(int(max_nodes)), ctypes.c_size_t(int(max_term))
    )
    if code != 0:
        self.raise_for(code, "mine_validate(%r)" % (expression,))
    return True


def mine_run(self, handle, spec_text):
    """运行挖掘，返回解析后的 dict。"""
    self._require(self.supports_mine, "mine API")
    return _json_call(
        self,
        self.lib.qf_mine_run,
        [ctypes.c_void_p(handle), _enc(spec_text)],
        "mine_run",
    )


def mine_eval(self, handle, expression):
    """求值表达式，返回长度 ``t*n`` 的列表。"""
    self._require(self.supports_mine, "mine API")
    need = self.lib.qf_mine_eval(
        ctypes.c_void_p(handle), _enc(expression), None, ctypes.c_size_t(0)
    )
    if need >= 0:
        return []
    need = -need
    out = (ctypes.c_double * need)()
    rc = self.lib.qf_mine_eval(
        ctypes.c_void_p(handle), _enc(expression), out, ctypes.c_size_t(need)
    )
    if rc < 0:
        self.raise_for(rc, "mine_eval")
    return [out[i] for i in range(need)]


def mine_score(self, handle, expression, holdout_frac=0.3, min_symbols=30, trials=1):
    """评估单个表达式，返回 dict。"""
    self._require(self.supports_mine, "mine API")
    return _json_call(
        self,
        self.lib.qf_mine_score,
        [
            ctypes.c_void_p(handle),
            _enc(expression),
            ctypes.c_double(float(holdout_frac)),
            ctypes.c_size_t(int(min_symbols)),
            ctypes.c_size_t(int(trials)),
        ],
        "mine_score",
    )


def field_name(self, code):
    """字段码 → 字段名。"""
    self._require(self.supports_mine, "mine API")
    return _text_call(self, self.lib.qf_field_name, [int(code)], "field_name")


# -- 预测市场 ------------------------------------------------------------------


def supports_pred(self):
    """库是否导出了预测市场 API。"""
    return hasattr(self.lib, "qf_pred_ev")


# -- 通达信公式 ------------------------------------------------------------------


def supports_tdx(self):
    """库是否导出了通达信公式引擎。"""
    return hasattr(self.lib, "qf_tdx_new")


def tdx_new(self, source, capacity=0, warmup="partial", externals=None, params=None):
    """编译 TDX 公式，返回句柄。编译失败抛 ``NativeError``（带中文原因）。"""
    self._require(self.supports_tdx, "tdx API")
    if isinstance(source, str):
        source = source.encode("utf-8")
    ext = ",".join(externals or []).encode("utf-8")
    if params:
        par = ",".join("%s=%r" % (k, float(v)) for k, v in params.items())
    else:
        par = ""
    h = self.lib.qf_tdx_new(
        source,
        ctypes.c_int64(int(capacity or 0)),
        ctypes.c_int32(1 if warmup == "strict" else 0),
        ext,
        par.encode("utf-8"),
    )
    if not h:
        self.raise_for(-3, "tdx_new")
    return h


def tdx_free(self, h):
    if h:
        self.lib.qf_tdx_free(ctypes.c_void_p(h))


def _name_at(self, fn, h, i):
    need = fn(ctypes.c_void_p(h), ctypes.c_int32(i), None, ctypes.c_size_t(0))
    if need >= 0:
        return ""
    need = -need
    buf = ctypes.create_string_buffer(need)
    if fn(ctypes.c_void_p(h), ctypes.c_int32(i), buf, ctypes.c_size_t(need)) < 0:
        return ""
    return buf.value.decode("utf-8", "replace")


def tdx_output_names(self, h):
    """输出行名字列表。"""
    self._require(self.supports_tdx, "tdx API")
    n = int(self.lib.qf_tdx_output_count(ctypes.c_void_p(h)))
    if n < 0:
        self.raise_for(n, "tdx_output_count")
    return [self._name_at(self.lib.qf_tdx_output_name, h, i) for i in range(n)]


def tdx_external_names(self, h):
    """外部输入列名字（顺序即 extras 的顺序）。"""
    self._require(self.supports_tdx, "tdx API")
    n = int(self.lib.qf_tdx_external_count(ctypes.c_void_p(h)))
    if n < 0:
        self.raise_for(n, "tdx_external_count")
    return [self._name_at(self.lib.qf_tdx_external_name, h, i) for i in range(n)]


def tdx_push(self, h, open, high, low, close, vol, amount, extras=None, out_count=1):
    """喂入一根 K 线，返回各输出行的值（列表，长度 ``out_count``）。"""
    self._require(self.supports_tdx, "tdx API")
    if extras:
        arr, m = _f64_buf(extras)
    else:
        arr, m = None, 0
    out = (ctypes.c_double * max(out_count, 1))()
    n = self.lib.qf_tdx_push(
        ctypes.c_void_p(h),
        ctypes.c_double(float(open)),
        ctypes.c_double(float(high)),
        ctypes.c_double(float(low)),
        ctypes.c_double(float(close)),
        ctypes.c_double(float(vol)),
        ctypes.c_double(float(amount)),
        arr,
        ctypes.c_size_t(m),
        out,
        ctypes.c_size_t(out_count),
    )
    if n < 0:
        self.raise_for(n, "tdx_push")
    return [out[i] for i in range(n)]


def tdx_push_batch(self, h, cols, n, extras=None, out_count=1):
    """批量喂入 ``n`` 根 K 线，返回长度 ``n * out_count`` 的 numpy 数组。

    ``cols`` 是 ``(open, high, low, close, vol, amount)`` 六个等长序列
    （numpy 数组走零拷贝，list 会被转换一次）。逐根 ``tdx_push`` 在
    1200 只 × 800 根上要 11.3s，其中 8~9µs/根是 ctypes 打包开销；批量后
    每只票只跨一次边界。
    """
    self._require(self.supports_tdx, "tdx API")
    fn = getattr(self.lib, "qf_tdx_push_batch", None)
    if fn is None:
        raise RuntimeError(
            "原生库没有 qf_tdx_push_batch，请重新编译 rust 核心"
            "（cargo build --release -p qf-ffi）")
    n = int(n)
    if n <= 0:
        return []
    from qfnative import _ffi as _low
    bufs = [_low._to_f64(seq, n) for seq in cols]
    ptrs = [_low._f64_addr(b) for b in bufs]
    if extras:
        ext_buf = _low._to_f64(extras, len(extras))
        ext_ptr, ext_len = _low._f64_addr(ext_buf), len(extras)
    else:
        ext_buf, ext_ptr, ext_len = None, None, 0
    need = max(int(out_count), 1)
    try:
        import numpy as _np
        out_buf = _np.empty(need * n, dtype=_np.float64)
    except Exception:                                        # pragma: no cover
        out_buf = array.array("d", [0.0] * (need * n))
    rc = fn(
        ctypes.c_void_p(h),
        ptrs[0], ptrs[1], ptrs[2], ptrs[3], ptrs[4], ptrs[5],
        ctypes.c_size_t(n),
        ext_ptr,
        ctypes.c_size_t(ext_len),
        _low._f64_addr(out_buf),
        ctypes.c_size_t(need * n),
    )
    if rc < 0:
        self.raise_for(rc, "tdx_push_batch")
    return out_buf


def tdx_reset(self, h):
    self._require(self.supports_tdx, "tdx API")
    return self.expect(self.lib.qf_tdx_reset(ctypes.c_void_p(h)), "tdx_reset")

def tdx_bars(self, h):
    return int(self.lib.qf_tdx_bars(ctypes.c_void_p(h)))


def tdx_info(self, h):
    return _json_call(self, self.lib.qf_tdx_info, [ctypes.c_void_p(h)], "tdx_info")


def tdx_audit(self, source, capacity=0, externals=None, params=None,
              bars=0, horizon=0):
    """静态审计一条公式：不建引擎、不读行情，只回传结构事实。

    这是 QBX 那条思路在通达信公式上的落地——准入判定发生在行情加载之前。
    """
    fn = getattr(self.lib, "qf_tdx_audit", None)
    if fn is None:
        # ``NativeError`` 只在 ``_ffi`` 里定义，本模块没有导入过它——这里曾经
        # 直接 ``raise NativeError(...)``，原生库缺符号时抛出的其实是
        # ``NameError: name 'NativeError' is not defined``，把"请重新编译 rust
        # 核心"这条真正的原因盖掉了。顺带把参数顺序改回 ``(message, code)``：
        # 原先写成 ``(-3, "tdx_audit", "...")`` 三个位置参数，即便导入成功也会
        # 是 ``TypeError``。``_low`` 也和 :func:`tdx_push_batch` 一样就地导入。
        from qfnative import _ffi as _low
        raise _low.NativeError(
            "tdx_audit: 原生库没有 qf_tdx_audit，请重新编译 rust 核心", -3
        )
    if isinstance(source, str):
        source = source.encode("utf-8")
    ext = ",".join(externals or []).encode("utf-8")
    if params:
        par = ",".join("%s=%r" % (k, float(v)) for k, v in params.items())
    else:
        par = ""
    return _json_call(
        self,
        fn,
        [
            source,
            ctypes.c_int64(int(capacity or 0)),
            ext,
            par.encode("utf-8"),
            ctypes.c_int64(int(bars or 0)),
            ctypes.c_int64(int(horizon or 0)),
        ],
        "tdx_audit",
    )


def mine_score_array(self, h, values, holdout_frac=0.3, min_symbols=30,
                     trials=1, complexity=1):
    """给**已经算好的因子值**打分（与挖掘表达式同一套统计口径）。"""
    self._require(self.supports_mine, "mine API")
    arr, n = _f64_buf(values)
    return _json_call(
        self,
        self.lib.qf_mine_score_array,
        [
            ctypes.c_void_p(h), arr, ctypes.c_size_t(n),
            ctypes.c_double(float(holdout_frac)),
            ctypes.c_size_t(int(min_symbols)),
            ctypes.c_size_t(int(trials)),
            ctypes.c_size_t(int(complexity)),
        ],
        "mine_score_array",
    )

def pred_ev(self, p_true, price, fee_kind=0, fee_param=0.0):
    """每张合约的期望盈亏。"""
    self._require(self.supports_pred, "pred API")
    return self.lib.qf_pred_ev(
        ctypes.c_double(float(p_true)),
        ctypes.c_double(float(price)),
        ctypes.c_int32(int(fee_kind)),
        ctypes.c_double(float(fee_param)),
    )


def pred_edge_ratio(self, p_true, price, fee_kind=0, fee_param=0.0):
    self._require(self.supports_pred, "pred API")
    return self.lib.qf_pred_edge_ratio(
        ctypes.c_double(float(p_true)),
        ctypes.c_double(float(price)),
        ctypes.c_int32(int(fee_kind)),
        ctypes.c_double(float(fee_param)),
    )


def pred_kelly(self, p_true, price, fee_kind=0, fee_param=0.0, frac=0.25):
    self._require(self.supports_pred, "pred API")
    return self.lib.qf_pred_kelly(
        ctypes.c_double(float(p_true)),
        ctypes.c_double(float(price)),
        ctypes.c_int32(int(fee_kind)),
        ctypes.c_double(float(fee_param)),
        ctypes.c_double(float(frac)),
    )


def pred_breakeven(self, price, fee_kind=0, fee_param=0.0):
    self._require(self.supports_pred, "pred API")
    return self.lib.qf_pred_breakeven(
        ctypes.c_double(float(price)),
        ctypes.c_int32(int(fee_kind)),
        ctypes.c_double(float(fee_param)),
    )


def pred_position_size(self, p_true, price, fee_kind=0, fee_param=0.0,
                       bankroll=0.0, kelly_frac=0.25, max_fraction=0.1):
    self._require(self.supports_pred, "pred API")
    return self.lib.qf_pred_position_size(
        ctypes.c_double(float(p_true)),
        ctypes.c_double(float(price)),
        ctypes.c_int32(int(fee_kind)),
        ctypes.c_double(float(fee_param)),
        ctypes.c_double(float(bankroll)),
        ctypes.c_double(float(kelly_frac)),
        ctypes.c_double(float(max_fraction)),
    )


def pred_haircut(self, p, anchor, haircut):
    """把概率朝锚点（通常传成交价）收缩：不确定性越大，认定优势越小。"""
    self._require(self.supports_pred, "pred API")
    return self.lib.qf_pred_haircut(
        ctypes.c_double(float(p)),
        ctypes.c_double(float(anchor)),
        ctypes.c_double(float(haircut)),
    )


def pred_prob_from_odds(self, odds):
    self._require(self.supports_pred, "pred API")
    return self.lib.qf_pred_prob_from_odds(ctypes.c_double(float(odds)))


def pred_odds_from_prob(self, p):
    self._require(self.supports_pred, "pred API")
    return self.lib.qf_pred_odds_from_prob(ctypes.c_double(float(p)))


def pred_basket(self, prices, fee_kinds, fee_params):
    """互补组合套利判定，返回 dict。"""
    self._require(self.supports_pred, "pred API")
    n = len(prices)
    if n == 0 or len(fee_kinds) != n or len(fee_params) != n:
        raise ValueError("prices / fee_kinds / fee_params 长度必须一致且非空")
    arr, _ = _f64_buf(prices)
    kinds = (ctypes.c_int32 * n)()
    params = (ctypes.c_double * n)()
    for i in range(n):
        kinds[i] = int(fee_kinds[i])
        params[i] = float(fee_params[i])
    return _json_call(
        self,
        self.lib.qf_pred_basket,
        [arr, kinds, params, n],
        "pred_basket",
    )


def pred_cross_venue(self, yes_price, no_price, yes_kind=0, no_kind=0,
                     yes_param=0.0, no_param=0.0):
    """跨所互补套利判定，返回 dict。"""
    self._require(self.supports_pred, "pred API")
    return _json_call(
        self,
        self.lib.qf_pred_cross_venue,
        [
            float(yes_price), int(yes_kind), float(yes_param),
            float(no_price), int(no_kind), float(no_param),
        ],
        "pred_cross_venue",
    )


def pred_calibration(self, pred, outcome, buckets=10):
    """校准度评估，返回 dict（含 reliability 分箱）。"""
    self._require(self.supports_pred, "pred API")
    n = min(len(pred), len(outcome))
    if n == 0:
        return {}
    bp, _ = _f64_buf(pred[:n])
    bo, _ = _f64_buf(outcome[:n])
    return _json_call(
        self,
        self.lib.qf_pred_calibration,
        [bp, bo, n, int(buckets)],
        "pred_calibration",
    )


def supports_fee(self):
    """库是否导出了费用模型 API。"""
    return hasattr(self.lib, "qf_fee_compute")


def fee_compute(self, notional_abi, side, commission_ppm, min_commission_abi,
                stamp_tax_ppm, transfer_fee_ppm):
    """计算一笔成交的费用。

    :param notional_abi: 成交金额，ABI 定点整数（1e-6 元）
    :param side: ``0`` 买入、``1`` 卖出
    :param commission_ppm: 佣金费率，ppm
    :param min_commission_abi: 最低佣金，ABI 定点整数
    :param stamp_tax_ppm: 印花税费率，ppm（仅卖出收取）
    :param transfer_fee_ppm: 过户费费率，ppm
    :returns: ``(commission, stamp_tax, transfer_fee, total, net_amount)``，
        全部是 ABI 定点整数（1e-6 元）

    以整数往返是为了和 Rust 回测的 ``FeeModel`` 拿到**逐位相同**的结果：
    同一笔成交在回测与实盘里必须分毫不差，否则权益曲线会在几个月后分叉。
    """
    self._require(self.supports_fee, "fee API")
    out = [ctypes.c_int64(0) for _ in range(5)]
    code = self.lib.qf_fee_compute(
        ctypes.c_int64(int(notional_abi)),
        ctypes.c_int32(int(side)),
        ctypes.c_int64(int(commission_ppm)),
        ctypes.c_int64(int(min_commission_abi)),
        ctypes.c_int64(int(stamp_tax_ppm)),
        ctypes.c_int64(int(transfer_fee_ppm)),
        ctypes.byref(out[0]),
        ctypes.byref(out[1]),
        ctypes.byref(out[2]),
        ctypes.byref(out[3]),
        ctypes.byref(out[4]),
    )
    if code < 0:
        self.raise_for(code, "fee_compute")
    return tuple(int(v.value) for v in out)


def supports_fill(self):
    """库是否导出了撮合规则 API。"""
    return hasattr(self.lib, "qf_fill_decide")


def fill_decide(self, side, is_limit, limit_raw, remaining_raw, quote_raw,
                sweep_raw, pool_raw, share, slippage_ticks, tick_raw,
                lot_raw, limit_up_raw, limit_down_raw, synthetic,
                has_bar_range, high_raw, low_raw, close_raw):
    """判定一笔委托能否成交（撮合规则的唯一实现）。

    :param side: ``0`` 买入、``1`` 卖出
    :param is_limit: ``0`` 市价、``1`` 限价
    :param limit_raw: 限价，定点整数（1e-6 元）；市价单传 ``0``
    :param remaining_raw: 未成交数量，定点整数（1e-6 股）
    :param quote_raw: 基准价（K 线开盘价 / 对手价）
    :param sweep_raw: 穿透价（买传最低价、卖传最高价；盘口驱动传对手价）
    :param pool_raw: 可成交总量（1e-6 股）；**负数**表示没有流动性信息
    :param share: 单笔最多吃掉可成交量的比例（0~1）
    :param slippage_ticks: 市价单滑点（tick 数）
    :param tick_raw: 最小变动价位
    :param lot_raw: 最小交易单位（1e-6 股）
    :param limit_up_raw: 涨停价，``0`` 表示无限制
    :param limit_down_raw: 跌停价，``0`` 表示无限制
    :param synthetic: 是否合成 K 线
    :param has_bar_range: 是否提供 ``(high, low, close)``
    :returns: 成交时返回 ``(qty_raw, price_raw)``；不成交返回 ``None``

    与 Rust 回测引擎调用的是同一个 ``decide_fill``：同一笔委托在回测与
    仿真里必须得到同一个判定，否则「回测即实盘」只是口号。
    """
    self._require(self.supports_fill, "fill API")
    out_qty = ctypes.c_int64(0)
    out_price = ctypes.c_int64(0)
    code = self.lib.qf_fill_decide(
        ctypes.c_int32(int(side)),
        ctypes.c_int32(int(is_limit)),
        ctypes.c_int64(int(limit_raw)),
        ctypes.c_int64(int(remaining_raw)),
        ctypes.c_int64(int(quote_raw)),
        ctypes.c_int64(int(sweep_raw)),
        ctypes.c_int64(int(pool_raw)),
        ctypes.c_double(float(share)),
        ctypes.c_int64(int(slippage_ticks)),
        ctypes.c_int64(int(tick_raw)),
        ctypes.c_int64(int(lot_raw)),
        ctypes.c_int64(int(limit_up_raw)),
        ctypes.c_int64(int(limit_down_raw)),
        ctypes.c_int32(int(synthetic)),
        ctypes.c_int32(int(has_bar_range)),
        ctypes.c_int64(int(high_raw)),
        ctypes.c_int64(int(low_raw)),
        ctypes.c_int64(int(close_raw)),
        ctypes.byref(out_qty),
        ctypes.byref(out_price),
    )
    if code < 0:
        self.raise_for(code, "fill_decide")
    if code == 1:
        return None
    return int(out_qty.value), int(out_price.value)


MIXIN = {
    # 费用
    "supports_fee": property(supports_fee),
    "fee_compute": fee_compute,
    # 撮合
    "supports_fill": property(supports_fill),
    "fill_decide": fill_decide,
    # 执行层
    "supports_exec": property(supports_exec),
    "exec_classify": exec_classify,
    "exec_backoff_delay": exec_backoff_delay,
    "exec_budget_allow": exec_budget_allow,
    "exec_client_id": exec_client_id,
    "exec_twap": exec_twap,
    "exec_vwap": exec_vwap,
    "exec_pov": exec_pov,
    "exec_reconcile": exec_reconcile,
    "kill_new": kill_new,
    "kill_free": kill_free,
    "kill_trip": kill_trip,
    "kill_reset": kill_reset,
    "kill_state": kill_state,
    "kill_allow_submit": kill_allow_submit,
    "kill_allow_cancel": kill_allow_cancel,
    "kill_should_flatten": kill_should_flatten,
    "kill_info": kill_info,
    # 挖掘
    "supports_mine": property(supports_mine),
    "mpanel_new": mpanel_new,
    "mpanel_free": mpanel_free,
    "mpanel_set": mpanel_set,
    "mpanel_info": mpanel_info,
    "mine_parse": mine_parse,
    "mine_validate": mine_validate,
    "mine_run": mine_run,
    "mine_eval": mine_eval,
    "mine_score": mine_score,
    "field_name": field_name,
    # 通达信公式静态审计
    "tdx_audit": tdx_audit,
    # 预测市场
    "supports_pred": property(supports_pred),
    # 通达信
    "supports_tdx": property(supports_tdx),
    "tdx_new": tdx_new,
    "tdx_free": tdx_free,
    "tdx_output_names": tdx_output_names,
    "_name_at": _name_at,
    "tdx_external_names": tdx_external_names,
    "tdx_push": tdx_push,
    "tdx_push_batch": tdx_push_batch,
    "tdx_reset": tdx_reset,
    "tdx_bars": tdx_bars,
    "tdx_info": tdx_info,
    "mine_score_array": mine_score_array,
    "pred_ev": pred_ev,
    "pred_edge_ratio": pred_edge_ratio,
    "pred_kelly": pred_kelly,
    "pred_breakeven": pred_breakeven,
    "pred_position_size": pred_position_size,
    "pred_haircut": pred_haircut,
    "pred_prob_from_odds": pred_prob_from_odds,
    "pred_odds_from_prob": pred_odds_from_prob,
    "pred_basket": pred_basket,
    "pred_cross_venue": pred_cross_venue,
    "pred_calibration": pred_calibration,
}


def install(cls):
    """把 MIXIN 里的函数挂到 ``NativeCore`` 上。"""
    for name, fn in MIXIN.items():
        if not hasattr(cls, name):
            setattr(cls, name, fn)
    return cls
