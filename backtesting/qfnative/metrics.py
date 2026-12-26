# -*- coding: utf-8 -*-
"""绩效指标。

# 为什么这些指标值得单独一个模块

因为**算错了比不算更危险**。最常见的三个错误：

1. **最大回撤用「全局最高 - 全局最低」**。这是错的：如果最低点出现在最高点
   *之前*，那段下跌根本不是回撤。正确做法是滚动跟踪历史峰值，算当前值相对
   峰值的跌幅，再取最大。
2. **夏普比率按 bar 频次年化**。日线的 ``sqrt(252)``、分钟线的 ``sqrt(252*240)``，
   混用会把夏普放大 15 倍。
3. **用算术平均而非几何平均算年化收益**。波动越大，两者差得越远。

这个模块只做纯计算，不碰引擎，方便单元测试。

# 为什么用 Python 而不是 Rust

这是**一次性后处理**，跑在回测结束之后，不在逐 bar 的热路径上。10 年的
日线权益曲线只有几千个点，Python 完全够快；而把「回撤定义」这类容易搞错
的语义放在能快速迭代、能直接单测的层，收益大于那点性能。

热路径（撮合、指标、因子、仓位）才在 Rust 里 —— 那里才是每个 bar 都要算的。

# 编码约束

本文件被 Python 3.7 与 3.13 同时加载，禁止使用海象运算符、内置泛型注解、
f-string 的 ``=`` 说明符。
"""

from __future__ import absolute_import, division, print_function

import math

#: 一年多少个交易日。
TRADING_DAYS = 252
#: A 股一天多少根分钟线（4 小时）。
MINUTES_PER_DAY = 240


def _values(curve):
    """把权益曲线统一成 float 列表。

    接受 ``[float, ...]`` 或 ``[(ts, float), ...]``。
    """
    out = []
    for item in curve:
        if isinstance(item, (list, tuple)):
            if len(item) < 2:
                raise ValueError("权益曲线的元素必须是 (ts, equity) 或 float")
            out.append(float(item[1]))
        else:
            out.append(float(item))
    return out


def drawdown_series(curve):
    """逐点回撤序列（0~1，非负）。

    回撤定义为「当前值相对**此前历史最高值**的跌幅」。曲线开头若一路下跌，
    由于峰值就是首点，回撤从 0 开始增长。
    """
    values = _values(curve)
    if not values:
        return []
    peak = values[0]
    out = []
    for v in values:
        if v > peak:
            peak = v
        if peak <= 0:
            out.append(0.0)
        else:
            out.append((peak - v) / peak)
    return out


def max_drawdown(curve):
    """最大回撤（0~1）。

    这是「峰值之后」的最大跌幅，不是「全局最高 - 全局最低」。
    """
    series = drawdown_series(curve)
    return max(series) if series else 0.0


def total_return(curve):
    """区间总收益率（0 表示持平）。"""
    values = _values(curve)
    if len(values) < 2 or values[0] == 0:
        return 0.0
    return values[-1] / values[0] - 1.0


def simple_returns(curve):
    """逐点简单收益率序列。"""
    values = _values(curve)
    out = []
    for i in range(1, len(values)):
        prev = values[i - 1]
        out.append(0.0 if prev == 0 else values[i] / prev - 1.0)
    return out


def mean(values):
    if not values:
        return 0.0
    return sum(values) / float(len(values))


def stdev(values, sample=True):
    """标准差。``sample=True`` 用 N-1（样本），否则用 N（总体）。"""
    n = len(values)
    if n < 2:
        return 0.0
    m = mean(values)
    acc = sum((x - m) ** 2 for x in values)
    denom = (n - 1) if sample else n
    if denom <= 0:
        return 0.0
    return math.sqrt(acc / denom)


def annualized_volatility(returns, periods_per_year=TRADING_DAYS):
    """年化波动率。``returns`` 是逐期简单收益率。"""
    return stdev(returns, sample=True) * math.sqrt(float(periods_per_year))


def sharpe(returns, periods_per_year=TRADING_DAYS, risk_free=0.0):
    """夏普比率（年化）。

    :param risk_free: **年化**无风险利率，如 0.02

    用 ``(r - rf_per_period) / std(r) * sqrt(periods)``。样本不足时返回 0，
    而不是 inf/NaN —— 一个 inf 的夏普会把整个汇总表弄脏。
    """
    n = len(returns)
    if n < 2:
        return 0.0
    rf_period = risk_free / float(periods_per_year)
    excess = [r - rf_period for r in returns]
    sd = stdev(excess, sample=True)
    if sd <= 0.0:
        return 0.0
    return mean(excess) / sd * math.sqrt(float(periods_per_year))


def sortino(returns, periods_per_year=TRADING_DAYS, risk_free=0.0, target=0.0):
    """索提诺比率：只惩罚下行波动。"""
    n = len(returns)
    if n < 2:
        return 0.0
    rf_period = risk_free / float(periods_per_year)
    excess = [r - rf_period for r in returns]
    downside = [min(r - target, 0.0) for r in excess]
    dd = math.sqrt(sum(d * d for d in downside) / float(n))
    if dd <= 0.0:
        return 0.0
    return mean(excess) / dd * math.sqrt(float(periods_per_year))


def cagr(initial, final, years):
    """复合年化增长率。

    ``final <= 0`` 时返回 -1（亏光），``years <= 0`` 时返回 0。
    """
    if years <= 0 or initial <= 0:
        return 0.0
    if final <= 0:
        return -1.0
    return (final / initial) ** (1.0 / years) - 1.0


def calmar(annual_return, max_dd):
    """卡玛比率 = 年化收益 / 最大回撤。回撤为 0 时返回 0（避免 inf）。"""
    if max_dd <= 0:
        return 0.0
    return annual_return / max_dd


def win_rate(pnls):
    """胜率。空列表返回 0。"""
    if not pnls:
        return 0.0
    wins = sum(1 for p in pnls if p > 0)
    return wins / float(len(pnls))


def profit_factor(pnls):
    """盈亏比 = 总盈利 / 总亏损（均为正数）。无亏损时返回 0。"""
    gross_win = sum(p for p in pnls if p > 0)
    gross_loss = -sum(p for p in pnls if p < 0)
    if gross_loss <= 0:
        return 0.0
    return gross_win / gross_loss


def avg_win_loss(pnls):
    """返回 ``(平均盈利, 平均亏损, 盈亏比)``。缺失的项为 0。"""
    wins = [p for p in pnls if p > 0]
    losses = [-p for p in pnls if p < 0]
    aw = mean(wins) if wins else 0.0
    al = mean(losses) if losses else 0.0
    ratio = 0.0 if al <= 0 else aw / al
    return aw, al, ratio


def round_trip_pnls(fills):
    """把成交明细按「平均成本法」重建成每一笔完整交易的盈亏。

    ``fills`` 是 ``Backtest.fills()`` 返回的列表（含 side/qty/price/fee）。

    规则：买入累加到持仓与成本；卖出时按持仓均价结转盈亏，并扣掉**该笔卖出**
    的费用。买入费用在前面已经摊进成本，所以不会被重复扣。

    只在完全平仓（持仓归零）时输出一笔，**未平仓的浮动盈亏不计入** ——
    统计「已实现盈亏」时这是正确的口径，也避免把未平仓的账面收益算成能力。
    """
    position = 0.0
    cost = 0.0  # 持仓总成本（含买入费用）
    out = []
    for f in fills:
        qty = float(f["qty"])
        price = float(f["price"])
        fee = float(f["fee"])
        if qty <= 0:
            continue
        if f["side"] == "buy":
            cost += qty * price + fee
            position += qty
        else:
            if position <= 0:
                # 没有可平仓位（数据异常），跳过这笔
                continue
            sell_qty = min(qty, position)
            avg_cost = cost / position
            proceeds = sell_qty * price - fee * (sell_qty / qty if qty > 0 else 1.0)
            out.append(proceeds - avg_cost * sell_qty)
            cost -= avg_cost * sell_qty
            position -= sell_qty
            if position <= 1e-9:
                position = 0.0
                cost = 0.0
    return out


def summarize(curve, periods_per_year=TRADING_DAYS, risk_free=0.0,
              fills=None, years=None):
    """汇总一份绩效报告。

    :param curve: 权益曲线
    :param periods_per_year: 一年多少个 bar（日线 252，分钟线 252*240）
    :param risk_free: 年化无风险利率
    :param fills: 可选，``Backtest.fills()`` 的结果，用于交易层面统计
    :param years: 可选，回测年数；省略时用 ``len(curve)/periods_per_year`` 估计
    :returns: dict
    """
    values = _values(curve)
    rets = simple_returns(values)
    mdd = max_drawdown(values)
    tr = total_return(values)

    if years is None:
        years = (len(values) - 1) / float(periods_per_year) if values else 0.0
    ann = cagr(values[0], values[-1], years) if values else 0.0

    report = {
        "points": len(values),
        "initial": values[0] if values else 0.0,
        "final": values[-1] if values else 0.0,
        "total_return": tr,
        "annual_return": ann,
        "max_drawdown": mdd,
        "calmar": calmar(ann, mdd),
        "volatility": annualized_volatility(rets, periods_per_year)
        if rets
        else 0.0,
        "sharpe": sharpe(rets, periods_per_year, risk_free) if rets else 0.0,
        "sortino": sortino(rets, periods_per_year, risk_free) if rets else 0.0,
    }

    if fills is not None:
        pnls = round_trip_pnls(fills)
        aw, al, ratio = avg_win_loss(pnls)
        report.update({
            "fills": len(fills),
            "trades": len(pnls),
            "win_rate": win_rate(pnls),
            "profit_factor": profit_factor(pnls),
            "avg_win": aw,
            "avg_loss": al,
            "payoff_ratio": ratio,
            "realized_pnl": sum(pnls),
        })
    return report


def format_report(report):
    """把 :func:`summarize` 的结果格式化成可读文本。"""
    lines = []
    pct = ("total_return", "annual_return", "max_drawdown", "volatility", "win_rate")
    for key in sorted(report.keys()):
        value = report[key]
        if key in pct:
            lines.append("  %-16s %8.3f%%" % (key, value * 100.0))
        elif isinstance(value, float):
            lines.append("  %-16s %12.4f" % (key, value))
        else:
            lines.append("  %-16s %12s" % (key, value))
    return "\n".join(lines)


__all__ = [
    "MINUTES_PER_DAY",
    "TRADING_DAYS",
    "annualized_volatility",
    "avg_win_loss",
    "cagr",
    "calmar",
    "drawdown_series",
    "format_report",
    "max_drawdown",
    "mean",
    "profit_factor",
    "round_trip_pnls",
    "sharpe",
    "simple_returns",
    "sortino",
    "stdev",
    "summarize",
    "total_return",
    "win_rate",
]
