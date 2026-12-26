"""pytdx 数据层离线测试：不联网，用假 TdxHq_API 验证线程亲和、翻页、全量、容错与缓存。

覆盖：
  - 每台 TDX 服务器一个专属线程；API 只在该线程内创建/连接/取数/断开（不跨线程共享）
  - 单任务 800 根/页顺序翻页；1m 全历史（21600 根）取尽；短页/空页/重复页处理
  - full=True / last_n<=0 全量语义；旧默认 last_n=600 与正 last_n 行为保持兼容
  - 缓存键：full 与正 last_n 不同键、互不截断；TTL 过期；批内去重；返回独立副本
  - 连接失败/返回 None 换服务器；传输异常同线程重连重试；重连失败再换服务器
  - 多任务并行（Barrier 证明两个 worker 同时在途）、结果顺序保持、部分失败语义
  - Freq.parse("1M") 月线修复；1M 走 category 6 而非 1m 的 category 8
"""
from __future__ import annotations

import inspect
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple

import pytest

import chan_fusion.pytdx_loader as loader
from chan_fusion.core.enums import CHILD_FREQ_MAP, Freq, child_freq_for


# ---------------------------------------------------------------------------
# 假行情服务器与假 TdxHq_API
# ---------------------------------------------------------------------------
def _make_bars(count: int, freq: str = "1m", start: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """生成按时间升序的假 K 线，close 依次为 1..count，便于断言分页切片。"""
    if start is None:
        start = datetime(2026, 8, 13, 9, 31)
    rows: List[Dict[str, Any]] = []
    for i in range(count):
        if freq in ("1d", "1w", "1M"):
            dt = start + timedelta(days=i)
            row: Dict[str, Any] = {
                "year": dt.year,
                "month": dt.month,
                "day": dt.day,
                "hour": 15,
                "minute": 0,
            }
        else:
            dt = start + timedelta(minutes=i)
            row = {
                "year": dt.year,
                "month": dt.month,
                "day": dt.day,
                "hour": dt.hour,
                "minute": dt.minute,
            }
        close = float(i + 1)
        row.update(
            {
                "open": close,
                "high": close,
                "low": close,
                "close": close,
                "vol": 100.0 * (i + 1),
                "amount": 1000.0 * (i + 1),
            }
        )
        rows.append(row)
    return rows


class FakeMarket:
    """共享的假行情数据 + 调用记录；所有 FakeTdxApi 实例挂到同一个 market 上。"""

    def __init__(self) -> None:
        self.main_thread = threading.get_ident()
        self.lock = threading.Lock()
        self.datasets: Dict[Tuple[int, str], List[Dict[str, Any]]] = {}
        self.instances: List["FakeTdxApi"] = []
        self.connects: List[Tuple[Tuple[str, int], int, str]] = []
        self.requests: List[Dict[str, Any]] = []
        self.violations: List[str] = []
        self.active = 0
        self.max_active = 0
        self.hooks: Dict[str, Callable[..., Any]] = {}
        self.delays: Dict[Tuple[str, int], float] = {}

    def register(self, category: int, code: str, bars: List[Dict[str, Any]]) -> None:
        self.datasets[(category, code)] = list(bars)

    def default_bars(self, category: int, code: str, start: int, count: int) -> List[Dict[str, Any]]:
        """模拟通达信：start 为从最新一根往前的偏移量；返回页内按时间升序。"""
        bars = self.datasets.get((category, code), [])
        end = len(bars) - start
        if end <= 0:
            return []
        begin = max(0, end - count)
        return [dict(x) for x in bars[begin:end]]


class FakeTdxApi:
    """假 TdxHq_API：记录创建线程与每次调用的线程，跨线程/断开后调用记入 violations。"""

    def __init__(self, market: FakeMarket) -> None:
        self.market = market
        self.creator_thread = threading.get_ident()
        self.creator_name = threading.current_thread().name
        self.host: Optional[Tuple[str, int]] = None
        self.connected = False
        self.disconnected = False
        with market.lock:
            market.instances.append(self)

    def _check_thread(self, method: str) -> None:
        tid = threading.get_ident()
        if tid != self.creator_thread:
            msg = f"{method} 跨线程调用: 创建于 {self.creator_thread}，调用于 {tid}"
            with self.market.lock:
                self.market.violations.append(msg)
            raise AssertionError(msg)
        if self.disconnected:
            msg = f"{method} 在 disconnect 之后调用"
            with self.market.lock:
                self.market.violations.append(msg)
            raise AssertionError(msg)

    def connect(self, ip: str, port: int, time_out: int = 2) -> bool:
        self._check_thread("connect")
        host = (ip, int(port))
        self.host = host
        with self.market.lock:
            self.market.connects.append((host, threading.get_ident(), threading.current_thread().name))
        hook = self.market.hooks.get("connect")
        ok = True if hook is None else bool(hook(self, ip, port, time_out))
        self.connected = ok
        return ok

    def get_security_bars(self, category: int, market_id: int, code: str, start: int, count: int) -> Any:
        self._check_thread("get_security_bars")
        market = self.market
        with market.lock:
            market.requests.append(
                {
                    "host": self.host,
                    "thread": threading.get_ident(),
                    "thread_name": threading.current_thread().name,
                    "api": self,
                    "category": category,
                    "market_id": market_id,
                    "code": code,
                    "start": start,
                    "count": count,
                }
            )
            market.active += 1
            market.max_active = max(market.max_active, market.active)
        try:
            hook = market.hooks.get("get_security_bars")
            if hook is not None:
                return hook(self, category, market_id, code, start, count)
            delay = market.delays.get(self.host, 0.0)
            if delay:
                time.sleep(delay)
            return market.default_bars(category, code, start, count)
        finally:
            with market.lock:
                market.active -= 1

    def disconnect(self) -> None:
        tid = threading.get_ident()
        if tid != self.creator_thread:
            with self.market.lock:
                self.market.violations.append(
                    f"disconnect 跨线程调用: 创建于 {self.creator_thread}，调用于 {tid}"
                )
        self.connected = False
        self.disconnected = True


@pytest.fixture
def market(monkeypatch):
    m = FakeMarket()
    monkeypatch.setattr(loader, "_new_tdx_api", lambda: FakeTdxApi(m))
    monkeypatch.setattr(loader, "_CACHE", {})
    monkeypatch.setattr(loader, "_LAST_GOOD_HOST", None)
    monkeypatch.setattr(loader, "_CACHE_TTL", 15.0)
    yield m
    # 无论测试成败都校验线程安全不变量：无跨线程调用、无连接泄漏、无断开后调用
    assert m.violations == [], f"线程亲和违规: {m.violations}"
    assert all(inst.disconnected for inst in m.instances), "存在未 disconnect 的 TdxHq_API 实例"


# ---------------------------------------------------------------------------
# 1. Freq.parse("1M") 修复与周期路由
# ---------------------------------------------------------------------------
def test_freq_parse_month_and_minute():
    assert Freq.parse("1M") is Freq.M
    assert Freq.parse("1M ") is Freq.M
    assert Freq.parse("m") is Freq.M
    assert Freq.parse("month") is Freq.M
    assert Freq.parse("1mo") is Freq.M
    assert Freq.parse("1m") is Freq.M1
    assert Freq.parse("1min") is Freq.M1
    assert Freq.parse("M") is Freq.M
    assert Freq.parse(Freq.M) is Freq.M
    # 次级别映射保持不变
    assert CHILD_FREQ_MAP[Freq.M] is Freq.W
    assert CHILD_FREQ_MAP[Freq.M1] is Freq.M1
    assert CHILD_FREQ_MAP[Freq.W] is Freq.D
    assert child_freq_for("1M") is Freq.W
    assert child_freq_for("1m") is Freq.M1
    # pytdx category 映射与 parse 结果对齐
    assert loader._CATEGORY_BY_FREQ["1M"] == 6
    assert loader._CATEGORY_BY_FREQ["1m"] == 8


def test_month_freq_uses_category_6(market):
    market.register(6, "600519", _make_bars(120, "1M", start=datetime(2017, 1, 1)))
    df = loader.fetch_pytdx_bars("sh600519", freq="1M", last_n=100, hosts=[("h1", 7709)])
    assert len(df) == 100
    assert df["close"].iloc[0] == 21.0 and df["close"].iloc[-1] == 120.0
    assert df["dt"].iloc[0] == datetime(2017, 1, 21, 15, 0)
    assert df["dt"].iloc[-1] == datetime(2017, 4, 30, 15, 0)
    assert len(market.requests) == 1
    req = market.requests[0]
    assert req["category"] == 6 and req["market_id"] == 1 and req["code"] == "600519"
    assert req["start"] == 0 and req["count"] == 100


def test_minute_freq_uses_category_8(market):
    market.register(8, "002104", _make_bars(600, "1m"))
    df = loader.fetch_pytdx_bars("sz002104", freq="1m", last_n=600, hosts=[("h1", 7709)])
    assert len(df) == 600
    assert df["symbol"].unique().tolist() == ["sz002104"]
    assert list(df.columns) == ["dt", "open", "high", "low", "close", "volume", "amount", "symbol"]
    req = market.requests[0]
    assert req["category"] == 8 and req["market_id"] == 0 and req["code"] == "002104"


# ---------------------------------------------------------------------------
# 2. 翻页：800 根/页、全历史取尽、短页/空页/重复页
# ---------------------------------------------------------------------------
def test_1m_full_history_paging_21600(market):
    market.register(8, "002104", _make_bars(21600, "1m"))
    df = loader.fetch_pytdx_bars("sz002104", freq="1m", last_n=0, hosts=[("h1", 7709)])
    # 1m 全历史：27 页 × 800 + 最后 1 次空页确认到尽头 = 28 次请求
    assert len(df) == 21600
    assert df["close"].iloc[0] == 1.0 and df["close"].iloc[-1] == 21600.0
    assert df["dt"].is_monotonic_increasing
    assert df["dt"].nunique() == 21600
    starts = [r["start"] for r in market.requests]
    assert starts == list(range(0, 21600 + 1, 800))
    assert all(r["count"] == 800 for r in market.requests)
    assert all(r["category"] == 8 and r["code"] == "002104" and r["thread"] == market.instances[0].creator_thread for r in market.requests)
    assert len(market.instances) == 1


def test_full_flag_shared_full_cache_key(market):
    market.register(8, "002104", _make_bars(21600, "1m"))
    hosts = [("h1", 7709)]
    df = loader.fetch_pytdx_bars("sz002104", "1m", 600, hosts=hosts, full=True)
    assert len(df) == 21600
    assert len(market.instances) == 1
    n_req = len(market.requests)
    # full 共用键 0：last_n=0 / -1 / None / full=True 都命中同一全量缓存，不新建线程
    for kwargs in ({"last_n": 0}, {"last_n": -1}, {"last_n": None}, {"last_n": 600, "full": True}):
        got = loader.fetch_pytdx_bars("sz002104", "1m", hosts=hosts, **kwargs)
        assert len(got) == 21600
        assert got["close"].iloc[-1] == 21600.0
    assert len(market.instances) == 1
    assert len(market.requests) == n_req


def test_negative_and_zero_last_n_fetch_full_without_cache(market):
    market.register(0, "002104", _make_bars(1960, "5m"))
    hosts = [("h1", 7709)]
    for last_n in (-1, -100, 0):
        df = loader.fetch_pytdx_bars("sz002104", "5m", last_n, use_cache=False, hosts=hosts)
        assert len(df) == 1960
        assert df["close"].iloc[0] == 1.0 and df["close"].iloc[-1] == 1960.0
    # 每次 use_cache=False 都重新翻页：3 次 × (800+800+360 短页)
    assert len(market.requests) == 3 * 3
    assert [r["start"] for r in market.requests[:3]] == [0, 800, 1600]
    assert len(market.instances) == 3


def test_pagination_stops_on_short_page(market):
    market.register(0, "002104", _make_bars(1960, "5m"))
    df = loader.fetch_pytdx_bars("sz002104", "5m", 0, hosts=[("h1", 7709)])
    assert len(df) == 1960
    assert [r["start"] for r in market.requests] == [0, 800, 1600]
    assert [r["count"] for r in market.requests] == [800, 800, 800]
    assert df["close"].iloc[0] == 1.0 and df["close"].iloc[-1] == 1960.0


def test_duplicate_page_guard_prevents_infinite_loop(market):
    market.register(0, "002104", _make_bars(2000, "5m"))

    def hook(api, category, market_id, code, start, count):
        # 坏服务器：无论 start 多少都重复返回最新一页
        return market.default_bars(category, code, 0, count)

    market.hooks["get_security_bars"] = hook
    df = loader.fetch_pytdx_bars("sz002104", "5m", 0, hosts=[("h1", 7709)])
    assert len(df) == 800
    assert len(market.requests) == 2  # 第 2 页整页重复 → 立即停止，不无限翻页


def test_empty_list_is_data_error_not_host_failure(market):
    market.register(9, "002104", _make_bars(600, "1d"))
    hosts = [("h1", 7709)]
    # 同一批先空数据（不存在代码）后有效数据：空 list 是数据错误，不应把服务器判坏/重连
    with pytest.raises(RuntimeError, match="批量取数失败 1/2"):
        loader.fetch_many_pytdx_bars([("sz999999", "1d", 600), ("sz002104", "1d", 600)], hosts=hosts)
    assert ("sz002104", "1d", 600) in loader._CACHE
    assert len(market.instances) == 1
    with pytest.raises(ValueError, match="pytdx 未返回K线数据: sz999999 1d"):
        loader.fetch_pytdx_bars("sz999999", "1d", 600, hosts=hosts)


# ---------------------------------------------------------------------------
# 3. 旧签名/默认行为兼容 + 缓存键与 TTL
# ---------------------------------------------------------------------------
def test_legacy_default_last_n_600(market):
    market.register(9, "002104", _make_bars(1000, "1d"))
    hosts = [("h1", 7709)]
    df = loader.fetch_pytdx_bars("sz002104", hosts=hosts)
    assert len(df) == 600
    assert df["close"].iloc[0] == 401.0 and df["close"].iloc[-1] == 1000.0
    assert len(market.requests) == 1
    req = market.requests[0]
    assert req["category"] == 9 and req["start"] == 0 and req["count"] == 600
    assert df["dt"].iloc[-1] == datetime(2026, 8, 13, 15, 0) + timedelta(days=999)
    assert (df["dt"].dt.hour == 15).all()


def test_legacy_positional_args_and_positive_last_n(market):
    market.register(9, "002104", _make_bars(1000, "1d"))
    hosts = [("h1", 7709)]
    # 旧位置参数调用 (symbol, freq, last_n, use_cache)
    df = loader.fetch_pytdx_bars("sz002104", "1d", 1600, False, hosts=hosts)
    assert len(df) == 1000  # 可得数据只有 1000 根
    assert [r["start"] for r in market.requests] == [0, 800]
    assert [r["count"] for r in market.requests] == [800, 800]
    df2 = loader.fetch_pytdx_bars("sz002104", "1d", 3000, False, hosts=hosts)
    assert len(df2) == 1000
    df3 = loader.fetch_pytdx_bars("sz002104", "1d", 800, False, hosts=hosts)
    assert len(df3) == 800
    assert df3["close"].iloc[0] == 201.0


def test_cache_full_vs_limited_keys_rules(market):
    market.register(8, "002104", _make_bars(2000, "1m"))
    hosts = [("h1", 7709)]
    # 只有 last_n=600 缓存时，取全量不能被它截断/污染
    df_lim = loader.fetch_pytdx_bars("sz002104", "1m", 600, hosts=hosts)
    assert len(df_lim) == 600
    assert df_lim["close"].iloc[0] == 1401.0 and df_lim["close"].iloc[-1] == 2000.0
    assert ("sz002104", "1m", 600) in loader._CACHE
    df_full = loader.fetch_pytdx_bars("sz002104", "1m", 0, hosts=hosts)
    assert len(df_full) == 2000
    assert df_full["close"].iloc[0] == 1.0
    assert ("sz002104", "1m", 0) in loader._CACHE
    assert len(market.instances) == 2
    # 再取 last_n=600 命中旧键，不新建线程
    df_lim2 = loader.fetch_pytdx_bars("sz002104", "1m", 600, hosts=hosts)
    assert len(df_lim2) == 600
    assert len(market.instances) == 2
    # 再取全量命中 full 键，仍为 2000 根
    assert len(loader.fetch_pytdx_bars("sz002104", "1m", 0, hosts=hosts)) == 2000
    assert len(market.instances) == 2
    # 返回独立副本：修改返回值不影响缓存
    df_lim2.loc[0, "close"] = -999.0
    df_lim3 = loader.fetch_pytdx_bars("sz002104", "1m", 600, hosts=hosts)
    assert df_lim3["close"].iloc[0] == 1401.0
    # TTL 过期（回填 1000 秒前的时间戳）：重新取数并新建线程
    key = ("sz002104", "1m", 600)
    _stamp, cached = loader._CACHE[key]
    loader._CACHE[key] = (time.time() - 1000.0, cached)
    df_after = loader.fetch_pytdx_bars("sz002104", "1m", 600, hosts=hosts)
    assert len(df_after) == 600
    assert len(market.instances) == 3


def test_backward_compatible_signature_and_exports():
    sig = inspect.signature(loader.fetch_pytdx_bars)
    assert list(sig.parameters)[:4] == ["symbol", "freq", "last_n", "use_cache"]
    assert sig.parameters["freq"].default is Freq.D
    assert sig.parameters["last_n"].default == 600
    assert sig.parameters["use_cache"].default is True
    assert sig.parameters["full"].default is False
    assert sig.parameters["hosts"].default is None
    many_sig = inspect.signature(loader.fetch_many_pytdx_bars)
    assert list(many_sig.parameters)[:2] == ["tasks", "use_cache"]
    assert many_sig.parameters["use_cache"].default is True
    assert many_sig.parameters["max_workers"].default is None
    assert many_sig.parameters["full"].default is False
    # 兼容导出
    assert loader.child_freq_for is child_freq_for
    assert loader.CHILD_FREQ_MAP is CHILD_FREQ_MAP
    # 旧内部接口仍可调用
    assert callable(loader._connect)
    assert callable(loader._fetch_rows)
    assert callable(loader._candidate_hosts)


# ---------------------------------------------------------------------------
# 4. 线程模型：一服务器一线程、线程亲和、并行、max_workers
# ---------------------------------------------------------------------------
def test_single_fetch_uses_dedicated_worker_thread(market):
    market.register(9, "002104", _make_bars(600, "1d"))
    main_tid = threading.get_ident()
    df = loader.fetch_pytdx_bars("sz002104", hosts=[("h1", 7709)])
    assert len(df) == 600
    assert len(market.instances) == 1
    inst = market.instances[0]
    assert inst.creator_thread != main_tid
    assert inst.creator_name == "tdx-h1:7709"
    assert inst.host == ("h1", 7709)
    assert inst.disconnected
    assert all(r["thread"] == inst.creator_thread for r in market.requests)
    assert all(t == inst.creator_thread for _, t, _ in market.connects)


def test_one_thread_per_server_and_thread_affinity(market):
    market.register(8, "002104", _make_bars(1200, "1m"))
    market.register(0, "002104", _make_bars(1200, "5m"))
    market.delays = {("h1", 7709): 0.01, ("h2", 7709): 0.01}
    tasks = [
        ("sz002104", "1m", 800),
        ("sz002104", "5m", 800),
        ("sz002104", "1m", 400),
        ("sz002104", "5m", 400),
    ]
    dfs = loader.fetch_many_pytdx_bars(tasks, use_cache=False, hosts=[("h1", 7709), ("h2", 7709)])
    assert [len(d) for d in dfs] == [800, 800, 400, 400]
    # 取最近 N 根：1m 1200 根取 800 → close 401..1200；取 400 → 801..1200
    assert [d["close"].iloc[0] for d in dfs] == [401.0, 401.0, 801.0, 801.0]
    assert [d["close"].iloc[-1] for d in dfs] == [1200.0, 1200.0, 1200.0, 1200.0]
    # 每台服务器恰有一个专属线程，且两服务器线程不同、都不是主线程
    assert len(market.instances) == 2
    creators = {inst.host: inst.creator_thread for inst in market.instances}
    assert set(creators) == {("h1", 7709), ("h2", 7709)}
    assert len(set(creators.values())) == 2
    assert all(t != threading.get_ident() for t in creators.values())
    for inst in market.instances:
        assert inst.creator_name == f"tdx-{inst.host[0]}:{inst.host[1]}"
        assert inst.disconnected
    # 每个请求的调用线程 == 该请求所属服务器 API 的创建线程（绝不跨线程共享连接）
    for req in market.requests:
        assert req["thread"] == creators[req["host"]]
        assert req["thread_name"] == f"tdx-{req['host'][0]}:{req['host'][1]}"


def test_fetch_many_parallel_and_preserves_order(market):
    market.register(8, "002104", _make_bars(800, "1m", start=datetime(2026, 8, 13, 9, 31)))
    market.register(8, "000001", _make_bars(800, "1m", start=datetime(2026, 8, 14, 9, 31)))
    barrier = threading.Barrier(2, timeout=3.0)

    def hook(api, category, market_id, code, start, count):
        if start == 0:
            # 若实现退化为串行 / 只有一个 worker，这里会 BrokenBarrierError → 测试失败
            barrier.wait()
        if code == "000001":
            time.sleep(0.05)  # 让第二个任务先完成，校验结果仍按 tasks 顺序
        return market.default_bars(category, code, start, count)

    market.hooks["get_security_bars"] = hook
    tasks = [("sz002104", "1m", 800), ("sz000001", "1m", 800)]
    dfs = loader.fetch_many_pytdx_bars(tasks, use_cache=False, hosts=[("h1", 7709), ("h2", 7709)])
    assert len(dfs) == 2
    assert dfs[0]["symbol"].iloc[0] == "sz002104" and dfs[1]["symbol"].iloc[0] == "sz000001"
    assert dfs[0]["dt"].iloc[0] == datetime(2026, 8, 13, 9, 31)
    assert dfs[1]["dt"].iloc[0] == datetime(2026, 8, 14, 9, 31)
    assert market.max_active >= 2  # 两个任务确实同时在途
    assert len(market.instances) == 2
    assert len({i.creator_thread for i in market.instances}) == 2


def test_max_workers_limits_threads(market):
    market.register(9, "002104", _make_bars(600, "1d"))
    market.register(9, "000001", _make_bars(600, "1d"))
    hosts = [("h1", 7709), ("h2", 7709)]
    tasks = [
        ("sz002104", "1d", 600),
        ("sz000001", "1d", 600),
        ("sz002104", "1d", 400),
        ("sz000001", "1d", 400),
    ]
    dfs = loader.fetch_many_pytdx_bars(tasks, use_cache=False, max_workers=1, hosts=hosts)
    assert [len(d) for d in dfs] == [600, 600, 400, 400]
    assert len(market.instances) == 1
    assert market.instances[0].host == ("h1", 7709)
    assert all(r["host"] == ("h1", 7709) for r in market.requests)


# ---------------------------------------------------------------------------
# 5. 容错：连接失败 / None 响应 / 传输异常重连 / 换服务器 / 全部不可达
# ---------------------------------------------------------------------------
def test_connect_failure_switches_server(market):
    market.register(9, "002104", _make_bars(600, "1d"))
    market.hooks["connect"] = lambda api, ip, port, timeout: ip != "bad"
    df = loader.fetch_pytdx_bars("sz002104", hosts=[("bad", 7709), ("good", 7709)])
    assert len(df) == 600
    assert [h for h, _, _ in market.connects] == [("bad", 7709), ("good", 7709)]
    assert len(market.instances) == 2
    threads = [inst.creator_thread for inst in market.instances]
    assert len(set(threads)) == 2 and all(t != threading.get_ident() for t in threads)
    assert all(inst.disconnected for inst in market.instances)
    assert len(market.requests) == 1
    assert market.requests[0]["host"] == ("good", 7709)


def test_none_response_switches_server_and_last_good(market, monkeypatch):
    market.register(9, "002104", _make_bars(600, "1d"))
    monkeypatch.setattr(loader, "_candidate_hosts", lambda: [("dead", 7709), ("good", 7709)])

    def hook(api, category, market_id, code, start, count):
        if api.host[0] == "dead":
            return None  # 连接成功但任何请求都返回 None 的坏服务器
        return market.default_bars(category, code, start, count)

    market.hooks["get_security_bars"] = hook
    df = loader.fetch_pytdx_bars("sz002104")  # 默认候选 → 更新 _LAST_GOOD_HOST
    assert len(df) == 600
    assert [h for h, _, _ in market.connects] == [("dead", 7709), ("good", 7709)]
    assert loader._LAST_GOOD_HOST == ("good", 7709)  # 不把返回 None 的坏机记为好服务器
    assert len(market.instances) == 2
    assert len({i.creator_thread for i in market.instances}) == 2
    assert all(i.disconnected for i in market.instances)


def test_transport_error_reconnects_same_server_in_same_thread(market):
    market.register(9, "002104", _make_bars(600, "1d"))
    calls = {"n": 0}

    def hook(api, category, market_id, code, start, count):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ConnectionError("socket reset")
        return market.default_bars(category, code, start, count)

    market.hooks["get_security_bars"] = hook
    df = loader.fetch_pytdx_bars("sz002104", hosts=[("h1", 7709)])
    assert len(df) == 600
    assert calls["n"] == 2
    assert len(market.requests) == 2
    assert len(market.instances) == 2
    # 重连仍在本服务器专属线程内新建 API，不换线程、不换服务器
    assert {i.host for i in market.instances} == {("h1", 7709)}
    assert len({i.creator_thread for i in market.instances}) == 1
    assert all(i.disconnected for i in market.instances)


def test_mid_job_failure_switches_server_after_failed_reconnect(market):
    market.register(9, "002104", _make_bars(600, "1d"))
    calls = {"h1": 0}

    def hook(api, category, market_id, code, start, count):
        if api.host[0] == "h1":
            calls["h1"] += 1
            raise ConnectionError("h1 down")
        return market.default_bars(category, code, start, count)

    market.hooks["get_security_bars"] = hook
    df = loader.fetch_pytdx_bars("sz002104", hosts=[("h1", 7709), ("h2", 7709)])
    assert len(df) == 600
    assert calls["h1"] == 2  # 首次 + 同机重连后的重试，均失败
    h1_insts = [i for i in market.instances if i.host == ("h1", 7709)]
    h2_insts = [i for i in market.instances if i.host == ("h2", 7709)]
    assert len(h1_insts) == 2 and len(h2_insts) == 1
    assert h1_insts[0].creator_thread == h1_insts[1].creator_thread  # 重连同线程
    assert h2_insts[0].creator_thread != h1_insts[0].creator_thread  # 换机新线程
    assert all(i.disconnected for i in market.instances)
    assert [h for h, _, _ in market.connects] == [("h1", 7709), ("h1", 7709), ("h2", 7709)]
    assert [r["host"] for r in market.requests] == [("h1", 7709), ("h1", 7709), ("h2", 7709)]


def test_all_servers_unreachable_raises_connection_error(market):
    market.hooks["connect"] = lambda api, ip, port, timeout: False
    hosts = [("bad1", 7709), ("bad2", 7709), ("bad3", 7709)]
    with pytest.raises(ConnectionError, match="pytdx 无法连接任何通达信行情服务器"):
        loader.fetch_pytdx_bars("sz002104", hosts=hosts)
    assert [h[0] for h, _, _ in market.connects] == ["bad1", "bad2", "bad3"]
    assert len(market.instances) == 3
    assert len({i.creator_thread for i in market.instances}) == 3  # 每台服务器各自专属线程依次尝试
    assert all(i.disconnected for i in market.instances)


def test_bad_servers_retired_do_not_block_good_batch(market):
    market.register(9, "002104", _make_bars(600, "1d"))

    def hook(api, category, market_id, code, start, count):
        if api.host[0] in ("none1", "none2"):
            return None
        return market.default_bars(category, code, start, count)

    market.hooks["get_security_bars"] = hook
    hosts = [("good1", 7709), ("none1", 7709), ("good2", 7709), ("none2", 7709)]
    tasks = [
        ("sz002104", "1d", 600),
        ("sz002104", "1d", 400),
        ("sz002104", "1d", 200),
        ("sz002104", "1d", 100),
    ]
    dfs = loader.fetch_many_pytdx_bars(tasks, use_cache=False, hosts=hosts)
    assert [len(d) for d in dfs] == [600, 400, 200, 100]
    assert [d["close"].iloc[-1] for d in dfs] == [600.0, 600.0, 600.0, 600.0]
    # 有效结果均来自好服务器；坏服务器被跳过且其任务被好线程接手
    good_hosts = {("good1", 7709), ("good2", 7709)}
    assert {req["host"] for req in market.requests} <= good_hosts | {("none1", 7709), ("none2", 7709)}
    assert {req["host"] for req in market.requests} & good_hosts
    assert len(market.instances) == 4
    assert all(i.disconnected for i in market.instances)


# ---------------------------------------------------------------------------
# 6. 批量：部分失败、全连接失败、空任务、去重与校验
# ---------------------------------------------------------------------------
def test_batch_partial_failure_caches_success_and_raises(market):
    market.register(8, "002104", _make_bars(600, "1m"))
    hosts = [("h1", 7709)]
    tasks = [("sz002104", "1m", 600), ("sz999999", "1m", 600)]
    with pytest.raises(RuntimeError, match="批量取数失败 1/2"):
        loader.fetch_many_pytdx_bars(tasks, hosts=hosts)
    assert ("sz002104", "1m", 600) in loader._CACHE
    n_inst = len(market.instances)
    # 成功项已缓存：单独再取不再新建线程
    df = loader.fetch_pytdx_bars("sz002104", "1m", 600, hosts=hosts)
    assert len(df) == 600
    assert len(market.instances) == n_inst


def test_batch_all_connection_failure_raises_connection_error(market):
    market.hooks["connect"] = lambda api, ip, port, timeout: False
    tasks = [("sz002104", "1m", 600), ("sz000001", "1m", 600)]
    with pytest.raises(ConnectionError, match="pytdx 无法连接任何通达信行情服务器"):
        loader.fetch_many_pytdx_bars(tasks, hosts=[("bad1", 7709), ("bad2", 7709)])
    assert len(market.instances) == 2


def test_fetch_many_empty_two_tuple_duplicate_and_copies(market):
    market.register(9, "002104", _make_bars(800, "1d"))
    hosts = [("h1", 7709)]
    assert loader.fetch_many_pytdx_bars([], hosts=hosts) == []
    dfs = loader.fetch_many_pytdx_bars([("sz002104", "1d")], hosts=hosts)
    assert len(dfs) == 1 and len(dfs[0]) == 600  # 2 元组默认 last_n=600
    n_req = len(market.requests)
    # 批内重复任务只取一次，但返回各自独立副本
    dup = loader.fetch_many_pytdx_bars(
        [("sz002104", "1d", 600), ("sz002104", "1d", 600)],
        use_cache=False,
        hosts=hosts,
    )
    assert len(dup) == 2 and all(len(d) == 600 for d in dup)
    assert len(market.requests) == n_req + 1
    dup[0].loc[0, "close"] = -1.0
    assert dup[1]["close"].iloc[0] != -1.0


def test_fetch_many_full_flag_caches_full_key(market):
    market.register(0, "002104", _make_bars(1960, "5m"))
    market.register(9, "002104", _make_bars(1000, "1d"))
    tasks = [("sz002104", "5m", 600), ("sz002104", "1d", 600)]
    dfs = loader.fetch_many_pytdx_bars(tasks, full=True, hosts=[("h1", 7709), ("h2", 7709)])
    assert [len(d) for d in dfs] == [1960, 1000]
    assert ("sz002104", "5m", 0) in loader._CACHE and ("sz002104", "1d", 0) in loader._CACHE
    n_inst = len(market.instances)
    # full 键=0：后续单任务 last_n=0 命中缓存，不新建线程
    assert len(loader.fetch_pytdx_bars("sz002104", "5m", 0, hosts=[("h1", 7709)])) == 1960
    assert len(loader.fetch_pytdx_bars("sz002104", "1d", 0, hosts=[("h1", 7709)])) == 1000
    assert len(market.instances) == n_inst


def test_validation_errors_do_not_create_threads(market):
    hosts = [("h1", 7709)]
    with pytest.raises(ValueError, match="Unsupported frequency"):
        loader.fetch_pytdx_bars("sz002104", freq="bogus", hosts=hosts)
    with pytest.raises(ValueError, match="pytdx 不支持周期"):
        loader.fetch_pytdx_bars("sz002104", freq="3m", hosts=hosts)
    with pytest.raises(ValueError, match="无法识别的证券代码"):
        loader.fetch_pytdx_bars("bad", hosts=hosts)
    with pytest.raises(TypeError):
        loader.fetch_many_pytdx_bars("sz002104", hosts=hosts)
    with pytest.raises(ValueError, match="长度必须为 2 或 3"):
        loader.fetch_many_pytdx_bars([("sz002104", "1d", 600, 1)], hosts=hosts)
    assert market.instances == []
    assert market.requests == []
