from __future__ import annotations

import queue
import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

import pandas as pd

from .core.enums import CHILD_FREQ_MAP, Freq, child_freq_for
from .loaders import _resolve_tdx_market, standardize_dataframe

# 通达信行情服务器：优先使用实测可用节点，失败时回退到 pytdx 内置列表
PYTDX_HOSTS: List[Tuple[str, int]] = [
    ("175.6.5.136", 7709),
    ("182.131.3.240", 7709),
    ("113.141.71.4", 7709),
    ("120.79.210.76", 7709),
    ("180.153.18.170", 7709),
    ("60.191.117.167", 7709),
    ("119.29.19.242", 7709),
    ("117.34.114.13", 7709),
]

# pytdx category: 0=5m, 1=15m, 2=30m, 3=60m, 5=1w, 6=1M, 8=1m, 9=日线(RI_K)
_CATEGORY_BY_FREQ: Dict[str, int] = {
    "1m": 8,
    "5m": 0,
    "15m": 1,
    "30m": 2,
    "60m": 3,
    "1d": 9,
    "1w": 5,
    "1M": 6,
}
_MARKET_ID = {"sh": 1, "sz": 0, "bj": 0}
_PAGE_SIZE = 800
_CONNECT_TIMEOUT = 2
# 单任务翻页防御上限（800 * 500 = 40 万根，远超单周期可得历史）
_MAX_PAGES_PER_TASK = 500

_HOST_LOCK = threading.Lock()
_LAST_GOOD_HOST: Optional[Tuple[str, int]] = None
_CACHE_LOCK = threading.Lock()
_CACHE: Dict[Tuple[str, str, int], Tuple[float, pd.DataFrame]] = {}
_CACHE_TTL = 15.0


# ---------------------------------------------------------------------------
# 服务器/连接基础设施
# ---------------------------------------------------------------------------
def _new_tdx_api() -> Any:
    """在当前线程内创建一个尚未连接的 TdxHq_API 实例（测试可 monkeypatch 本函数）。

    线程亲和约定：TdxHq_API 的 connect / get_security_bars / disconnect 必须在
    创建它的那个线程内调用；本模块的每个 _ServerWorker 只在自己的线程里调用它。
    """
    from pytdx.hq import TdxHq_API

    return TdxHq_API(heartbeat=False, auto_retry=False)


def _candidate_hosts() -> List[Tuple[str, int]]:
    hosts = list(PYTDX_HOSTS)
    if _LAST_GOOD_HOST is not None and _LAST_GOOD_HOST not in hosts:
        hosts.insert(0, _LAST_GOOD_HOST)
    try:
        from pytdx.config.hosts import hq_hosts

        for _name, ip, port in hq_hosts:
            pair = (str(ip), int(port))
            if pair not in hosts:
                hosts.append(pair)
            if len(hosts) >= 40:
                break
    except Exception:
        pass
    return hosts


def _remember_last_good(host: Tuple[str, int]) -> None:
    global _LAST_GOOD_HOST
    with _HOST_LOCK:
        _LAST_GOOD_HOST = host


def _connect() -> Tuple[Any, Tuple[str, int]]:
    """兼容旧接口：在当前线程顺序尝试候选服务器，返回 (已连接 api, host)。

    新代码请使用 fetch_pytdx_bars / fetch_many_pytdx_bars（每台服务器专属线程）。
    """
    with _HOST_LOCK:
        candidates = _candidate_hosts()
    last_err: Optional[Exception] = None
    for ip, port in candidates:
        api = _new_tdx_api()
        ok = False
        try:
            ok = bool(api.connect(ip, port, time_out=_CONNECT_TIMEOUT))
        except Exception as exc:
            last_err = exc
        if ok:
            _remember_last_good((ip, port))
            return api, (ip, port)
        try:
            api.disconnect()
        except Exception:
            pass
    raise ConnectionError(f"pytdx 无法连接任何通达信行情服务器: {last_err}")


class _HostFailure(Exception):
    """服务器级取数失败（与数据错误 ValueError 区分）。"""

    def __init__(self, reason: str, reconnectable: bool = False) -> None:
        super().__init__(reason)
        self.reason = reason
        # True：传输层异常，可在同一线程内重连该服务器后重试一次
        # False：服务器已不可用（返回 None / 重连失败 / 重试仍失败），应换服务器
        self.reconnectable = reconnectable


class _HostAllocator:
    """一次批量取数的候选服务器分配器：每台服务器最多被一个 worker 线程独占。"""

    def __init__(self, hosts: Sequence[Tuple[str, int]]) -> None:
        self._lock = threading.Lock()
        seen = set()
        self._pending: List[Tuple[str, int]] = []
        for host in hosts:
            pair = (str(host[0]), int(host[1]))
            if pair not in seen:
                seen.add(pair)
                self._pending.append(pair)
        self._total = len(self._pending)
        self._last_error: Optional[str] = None

    @property
    def total(self) -> int:
        return self._total

    @property
    def last_error(self) -> Optional[str]:
        with self._lock:
            return self._last_error

    def claim(self) -> Optional[Tuple[str, int]]:
        with self._lock:
            if self._pending:
                return self._pending.pop(0)
            return None

    def mark_bad(self, host: Tuple[str, int], reason: str) -> None:
        with self._lock:
            self._last_error = f"{host[0]}:{host[1]} {reason}"

    def has_hosts(self) -> bool:
        with self._lock:
            return bool(self._pending)


def _cache_get(key: Tuple[str, str, int]) -> Optional[pd.DataFrame]:
    now = time.time()
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if hit is not None and now - hit[0] <= _CACHE_TTL:
            return hit[1].copy()
    return None


def _cache_put(key: Tuple[str, str, int], df: pd.DataFrame) -> None:
    with _CACHE_LOCK:
        _CACHE[key] = (time.time(), df.copy())


# ---------------------------------------------------------------------------
# 翻页取数（单线程内、顺序 800 根/页）
# ---------------------------------------------------------------------------
def _fetch_rows_on_api(
    api: Any,
    category: int,
    market_id: int,
    code6: str,
    target: Optional[int],
) -> List[Dict[str, Any]]:
    """在已连接的 api 上从最新一页开始顺序翻页，返回按时间升序的原始行。

    target=None 表示取尽该服务器可得的全部历史；target>0 表示只取最近 target 根。
    页大小固定 800：
      - 空 list / None：到达历史尽头或服务器无数据；
      - 短页（少于请求根数）：已到最早一页，停止；
      - 整页重复（无新时间键）：防坏服务器重复返回同一页导致死循环。
    """
    collected: List[Any] = []
    seen_keys: set = set()
    start = 0
    pages = 0
    while target is None or len(collected) < target:
        pages += 1
        if pages > _MAX_PAGES_PER_TASK:
            break
        want = _PAGE_SIZE if target is None else min(_PAGE_SIZE, target - len(collected))
        try:
            page = api.get_security_bars(category, market_id, code6, start, want)
        except Exception as exc:
            raise _HostFailure(f"取数异常: {exc!r}", reconnectable=True) from exc
        if page is None:
            # 实测部分服务器 connect 成功但对任何请求都返回 None：视为坏服务器
            raise _HostFailure("服务器返回 None（不可用）", reconnectable=False)
        if not page:
            break
        page_rows = [dict(x) for x in page]
        new_rows: List[Dict[str, Any]] = []
        for row in page_rows:
            row_key = (
                row.get("year"),
                row.get("month"),
                row.get("day"),
                row.get("hour"),
                row.get("minute"),
            )
            if row_key in seen_keys:
                continue
            seen_keys.add(row_key)
            new_rows.append(row)
        if not new_rows:
            break
        collected = new_rows + collected
        if len(page_rows) < want:
            break
        start += want
    return collected


def _fetch_rows(category: int, market_id: int, code6: str, total: int) -> List[Dict[str, Any]]:
    """兼容旧接口：单次调用内建立连接并翻页；total<=0 表示取尽全量。"""
    api, _ = _connect()
    try:
        target = None if total is None or int(total) <= 0 else int(total)
        try:
            return _fetch_rows_on_api(api, category, market_id, code6, target)
        except _HostFailure as exc:
            raise ConnectionError(f"pytdx 取数失败: {exc.reason}") from exc
    finally:
        try:
            api.disconnect()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 请求解析与数据解析
# ---------------------------------------------------------------------------
class _FetchJob:
    __slots__ = ("key", "canonical", "freq", "category", "market_id", "digits", "target")

    def __init__(
        self,
        key: Tuple[str, str, int],
        canonical: str,
        freq: Freq,
        category: int,
        market_id: int,
        digits: str,
        target: Optional[int],
    ) -> None:
        self.key = key
        self.canonical = canonical
        self.freq = freq
        self.category = category
        self.market_id = market_id
        self.digits = digits
        self.target = target


def _resolve_request(
    symbol: str,
    freq: Freq | str,
    last_n: Optional[int],
    full: bool = False,
) -> _FetchJob:
    f = Freq.parse(freq)
    category = _CATEGORY_BY_FREQ.get(f.label)
    if category is None:
        raise ValueError(f"pytdx 不支持周期: {f.label}")
    market, digits = _resolve_tdx_market(symbol)
    market_id = _MARKET_ID.get(market)
    if market_id is None:
        raise ValueError(f"pytdx 不支持市场: {market}")
    canonical = f"{market}{digits}"
    if full or last_n is None:
        target: Optional[int] = None
    else:
        n = int(last_n)
        target = None if n <= 0 else n
    # full / last_n<=0 共用键 0；正 last_n 的键与旧版一致；两者互不截断
    key = (canonical, f.label, 0 if target is None else target)
    return _FetchJob(key, canonical, f, category, market_id, digits, target)


def _rows_to_df(rows: List[Dict[str, Any]], f: Freq, canonical: str, target: Optional[int]) -> pd.DataFrame:
    if not rows:
        raise ValueError(f"pytdx 未返回K线数据: {canonical} {f.label}")
    records: List[Dict[str, Any]] = []
    seen = set()
    for r in rows:
        try:
            y = int(r.get("year") or 0)
            m = int(r.get("month") or 0)
            d = int(r.get("day") or 0)
            hh = int(r.get("hour") or 0)
            mm = int(r.get("minute") or 0)
            if y < 1990 or not (1 <= m <= 12) or not (1 <= d <= 31):
                continue
            if f in (Freq.D, Freq.W, Freq.M):
                dt = datetime(y, m, d, 15, 0)
            else:
                dt = datetime(y, m, d, hh, mm)
            if dt in seen:
                continue
            seen.add(dt)
            o = float(r.get("open") or 0.0)
            h = float(r.get("high") or 0.0)
            l = float(r.get("low") or 0.0)
            c = float(r.get("close") or 0.0)
            if min(o, h, l, c) <= 0:
                continue
            records.append(
                {
                    "dt": dt,
                    "open": round(o, 3),
                    "high": round(h, 3),
                    "low": round(l, 3),
                    "close": round(c, 3),
                    "volume": float(r.get("vol") or 0.0),
                    "amount": float(r.get("amount") or 0.0),
                    "symbol": canonical,
                }
            )
        except Exception:
            continue
    if not records:
        raise ValueError(f"pytdx 返回数据无法解析: {canonical} {f.label}")
    records.sort(key=lambda x: x["dt"])
    if target is not None and len(records) > target:
        records = records[-target:]
    df = pd.DataFrame(records)
    return standardize_dataframe(df, symbol=canonical)


# ---------------------------------------------------------------------------
# 多服务器并行：一台服务器一个专属线程
# ---------------------------------------------------------------------------
class _BatchState:
    def __init__(self, jobs: Sequence[_FetchJob]) -> None:
        self.cond = threading.Condition()
        self.jobs: "queue.Queue[Optional[_FetchJob]]" = queue.Queue()
        for job in jobs:
            self.jobs.put(job)
        self.pending = len(jobs)
        self.alive = 0
        self.workers: List[_ServerWorker] = []
        self.results: Dict[Tuple[str, str, int], Any] = {}

    def add_worker(self, worker: "_ServerWorker") -> None:
        with self.cond:
            self.workers.append(worker)
            self.alive += 1

    def finish_job(self, key: Tuple[str, str, int], value: Any) -> None:
        with self.cond:
            self.results[key] = value
            self.pending -= 1
            self.cond.notify_all()

    def requeue(self, job: _FetchJob) -> None:
        with self.cond:
            self.jobs.put(job)
            self.cond.notify_all()

    def worker_exited(self) -> None:
        with self.cond:
            self.alive -= 1
            self.cond.notify_all()


class _ServerWorker(threading.Thread):
    """一台 TDX 服务器一个专属线程。

    TdxHq_API 实例只在本线程内创建、连接、取数、断开；绝不跨线程共享连接。
    任务失败时：传输异常 → 同线程重连本服务器重试一次；仍失败 / 返回 None →
    标记坏服务器并把任务放回队列，由其他服务器线程（或协调器新建的线程）接手。
    """

    def __init__(
        self,
        state: _BatchState,
        host: Tuple[str, int],
        allocator: _HostAllocator,
        use_cache: bool,
        update_last_good: bool,
    ) -> None:
        super().__init__(name=f"tdx-{host[0]}:{host[1]}", daemon=True)
        self.state = state
        self.host = host
        self.allocator = allocator
        self.use_cache = use_cache
        self.update_last_good = update_last_good
        self._api: Optional[Any] = None

    def run(self) -> None:
        try:
            if not self._connect():
                return
            while True:
                job = self.state.jobs.get()
                if job is None:
                    return
                if not self._process_job(job):
                    return
        finally:
            self._close_api()
            self.state.worker_exited()

    def _connect(self) -> bool:
        ip, port = self.host
        api: Optional[Any] = None
        ok = False
        try:
            api = _new_tdx_api()
            ok = bool(api.connect(ip, port, time_out=_CONNECT_TIMEOUT))
        except Exception as exc:
            self._close_api_obj(api)
            self.allocator.mark_bad(self.host, f"连接失败: {exc!r}")
            return False
        if not ok:
            self._close_api_obj(api)
            self.allocator.mark_bad(self.host, "连接失败")
            return False
        self._api = api
        return True

    @staticmethod
    def _close_api_obj(api: Optional[Any]) -> None:
        if api is None:
            return
        try:
            api.disconnect()
        except Exception:
            pass

    def _close_api(self) -> None:
        api, self._api = self._api, None
        self._close_api_obj(api)

    def _fetch_with_retry(self, job: _FetchJob) -> List[Dict[str, Any]]:
        assert self._api is not None
        try:
            return _fetch_rows_on_api(self._api, job.category, job.market_id, job.digits, job.target)
        except _HostFailure as first:
            if not first.reconnectable:
                raise
            # 传输异常：关闭旧连接，在本线程内重连同一服务器后重试一次
            self._close_api()
            if not self._connect():
                raise _HostFailure(f"重连失败: {first.reason}", reconnectable=False) from first
            try:
                return _fetch_rows_on_api(self._api, job.category, job.market_id, job.digits, job.target)
            except _HostFailure as second:
                self._close_api()
                raise _HostFailure(f"重试失败: {second.reason}", reconnectable=False) from second

    def _process_job(self, job: _FetchJob) -> bool:
        try:
            rows = self._fetch_with_retry(job)
        except _HostFailure as exc:
            self.allocator.mark_bad(self.host, exc.reason)
            self._close_api()
            self.state.requeue(job)
            return False
        except Exception as exc:
            # 任务级错误（如数据无法解析）：记录并继续使用本服务器处理后续任务
            self.state.finish_job(job.key, exc)
            return True
        try:
            df = _rows_to_df(rows, job.freq, job.canonical, job.target)
        except Exception as exc:
            self.state.finish_job(job.key, exc)
            return True
        if self.use_cache:
            _cache_put(job.key, df)
        if self.update_last_good:
            _remember_last_good(self.host)
        self.state.finish_job(job.key, df)
        return True


def _spawn_workers(
    state: _BatchState,
    allocator: _HostAllocator,
    count: int,
    use_cache: bool,
    update_last_good: bool,
) -> int:
    spawned = 0
    for _ in range(max(0, int(count))):
        host = allocator.claim()
        if host is None:
            break
        worker = _ServerWorker(state, host, allocator, use_cache, update_last_good)
        state.add_worker(worker)
        worker.start()
        spawned += 1
    return spawned


def _run_batch(
    jobs: Sequence[_FetchJob],
    allocator: _HostAllocator,
    use_cache: bool,
    max_workers: Optional[int],
    update_last_good: bool,
) -> Dict[Tuple[str, str, int], Any]:
    """调度一次批量取数：初始 worker 数 = min(任务数, 并发上限, 服务器数)；
    当存活 worker 归零但仍有未完成任务且还有未尝试服务器时，为这些服务器补建专属线程。"""
    state = _BatchState(jobs)
    if not jobs:
        return state.results
    total_hosts = allocator.total
    limit = max(1, int(max_workers)) if max_workers is not None else max(1, total_hosts)
    initial = min(len(jobs), limit, total_hosts)
    _spawn_workers(state, allocator, initial, use_cache, update_last_good)

    while True:
        with state.cond:
            while state.pending > 0 and state.alive > 0:
                state.cond.wait(timeout=0.05)
            pending = state.pending
            alive = state.alive
        if pending <= 0:
            break
        if alive > 0:
            continue
        if not allocator.has_hosts():
            break
        spawned = _spawn_workers(state, allocator, min(pending, limit), use_cache, update_last_good)
        if spawned == 0:
            break

    with state.cond:
        workers = list(state.workers)
    for _ in workers:
        state.jobs.put(None)
    for worker in workers:
        worker.join()
    return state.results


# ---------------------------------------------------------------------------
# 公共 API
# ---------------------------------------------------------------------------
def fetch_many_pytdx_bars(
    tasks: Sequence[Sequence[Any]],
    use_cache: bool = True,
    max_workers: Optional[int] = None,
    full: bool = False,
    hosts: Optional[Sequence[Tuple[str, int]]] = None,
) -> List[pd.DataFrame]:
    """并行获取多个 (symbol, freq[, last_n]) 任务的通达信K线，返回与 tasks 同序的列表。

    参数：
      tasks: [(symbol, freq, last_n), ...]；也接受 2 元组 (symbol, freq)（last_n 默认 600）。
      use_cache: 是否使用/写入 15 秒 TTL 缓存；批内相同 (symbol, freq, last_n) 只取一次。
      max_workers: 并发服务器线程上限，默认 min(任务数, 候选服务器数)。
      full: True 时所有任务取该周期全部可得历史（等价于各任务 last_n<=0）。
      hosts: 可选候选服务器列表（默认按 PYTDX_HOSTS + pytdx 内置列表）；显式传入时不更新
             模块级 _LAST_GOOD_HOST（便于测试/探测）。

    返回：List[pd.DataFrame]，与 tasks 等长、同序，每项为独立副本；列与
          fetch_pytdx_bars 一致（dt/open/high/low/close/volume/amount/symbol）。
    失败语义：
      - 单任务失败：原样抛出（ConnectionError / ValueError，消息与旧实现一致）；
      - 多任务中个别失败：成功项已写缓存，抛 RuntimeError（汇总失败任务）；
        若全部失败且均为连接错误，抛 ConnectionError；
      - 候选服务器全部不可达：ConnectionError。
    线程语义：每台服务器一个专属线程，TdxHq_API 只在该线程内创建/连接/取数/断开；
      任务分发到多台服务器并行；某服务器连接失败或返回 None 时自动换下一台；
      取数中途传输异常先同线程重连该服务器重试一次，仍失败再换服务器。
    """
    if isinstance(tasks, (str, bytes)):
        raise TypeError("tasks 必须是 (symbol, freq[, last_n]) 序列")
    requests: List[_FetchJob] = []
    for idx, task in enumerate(tasks):
        if isinstance(task, (str, bytes)):
            raise TypeError(f"tasks[{idx}] 必须是 (symbol, freq[, last_n]) 元组")
        items = list(task)
        if len(items) == 2:
            symbol, freq = items
            last_n: Any = 600
        elif len(items) == 3:
            symbol, freq, last_n = items
        else:
            raise ValueError(f"tasks[{idx}] 长度必须为 2 或 3: {task!r}")
        requests.append(_resolve_request(symbol, freq, last_n, full))
    if not requests:
        return []

    unique_jobs: Dict[Tuple[str, str, int], _FetchJob] = {}
    for job in requests:
        unique_jobs.setdefault(job.key, job)
    results: Dict[Tuple[str, str, int], Any] = {}
    pending_jobs: List[_FetchJob] = []
    for key, job in unique_jobs.items():
        hit = _cache_get(key) if use_cache else None
        if hit is not None:
            results[key] = hit
            continue
        pending_jobs.append(job)

    if pending_jobs:
        if hosts is None:
            with _HOST_LOCK:
                host_list = _candidate_hosts()
            update_last_good = True
        else:
            host_list = [(str(ip), int(port)) for ip, port in hosts]
            update_last_good = False
        allocator = _HostAllocator(host_list)
        batch_results = _run_batch(pending_jobs, allocator, use_cache, max_workers, update_last_good)
        for job in pending_jobs:
            if job.key in batch_results:
                results[job.key] = batch_results[job.key]
            else:
                reason = allocator.last_error or "无可用服务器"
                results[job.key] = ConnectionError(f"pytdx 无法连接任何通达信行情服务器: {reason}")

    outputs: List[pd.DataFrame] = [None] * len(requests)  # type: ignore[list-item]
    errors: List[Tuple[int, BaseException]] = []
    for idx, job in enumerate(requests):
        value = results.get(job.key)
        if isinstance(value, BaseException):
            errors.append((idx, value))
        elif value is None:
            errors.append((idx, ConnectionError(f"pytdx 未返回结果: {job.canonical} {job.freq.label}")))
        else:
            outputs[idx] = value.copy()
    if errors:
        if len(requests) == 1:
            raise errors[0][1]
        failures = [err for _, err in errors]
        if all(isinstance(err, ConnectionError) for err in failures):
            detail = "; ".join(f"tasks[{idx}]: {err}" for idx, err in errors)
            raise ConnectionError(f"pytdx 无法连接任何通达信行情服务器: {detail}")
        detail = "; ".join(f"tasks[{idx}]: {err}" for idx, err in errors)
        raise RuntimeError(f"pytdx 批量取数失败 {len(errors)}/{len(requests)} 项: {detail}") from failures[0]
    return outputs


def fetch_pytdx_bars(
    symbol: str,
    freq: Freq | str = Freq.D,
    last_n: int = 600,
    use_cache: bool = True,
    full: bool = False,
    hosts: Optional[Sequence[Tuple[str, int]]] = None,
) -> pd.DataFrame:
    """通过 pytdx 联网获取真实通达信K线（日/周/月/分钟），按时间升序返回。

    返回列：dt/open/high/low/close/volume/amount/symbol（与 loaders.load_tdx_day 对齐）。
    数据为通达信原始行情（不复权）；除权除息造成的跳变由数据质量检查提示。

    参数沿用旧签名：last_n>0 时只返回最近 last_n 条（默认 600，向后兼容）。
    取全量：``full=True`` 或 ``last_n<=0``（含 None）——1m 会按 800 根/页翻页取尽
    全部历史（实测约 21600 条）；5m/15m/30m/60m/1d/1w/1M 同样取尽该服务器可得全量。
    缓存键：全量共用 (symbol, freq, 0)，与正 last_n 的键不同，互不截断。
    线程语义与失败语义同 fetch_many_pytdx_bars；单任务失败原样抛出。
    """
    return fetch_many_pytdx_bars(
        [(symbol, freq, last_n)],
        use_cache=use_cache,
        max_workers=1,
        full=full,
        hosts=hosts,
    )[0]


# CHILD_FREQ_MAP / child_freq_for 统一定义在 core/enums.py，此处复用并保持兼容导出
