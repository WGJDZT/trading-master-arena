"""HTTP 只读快照。每个已知页面至多一个在途构建和一份已编码结果。"""
from __future__ import annotations

import logging
import queue
import threading
import time
from collections import Counter
from dataclasses import dataclass


OVERVIEW = ("", "overview")
TABS = frozenset({"overview", "records", "rules", "quality", "selection"})


@dataclass(frozen=True)
class Snapshot:
    key: tuple
    at: int
    since: float
    body: bytes
    gzip: bytes
    tag: str


class Dashboard:
    # 时间只用来兜底复核，成交、行情、心跳、异常、复盘等独立驱动失效。
    REFRESH = 18.0
    MAX_AGE = 30.0
    COLD_WAIT = 0.65
    CHANGE_WAIT = 0.06

    def __init__(self, master, encode):
        self.master = master
        self.encode = encode
        self.lock = threading.Lock()
        self.cache = {}
        self.pending = {}
        self.errors = {}
        self.counts = Counter()
        self.costs = {}
        self.queues = [queue.Queue(), queue.Queue()]
        self.stopped = False
        self.active_until = 0.0
        self.warm = False
        self.workers = [threading.Thread(target=self._worker, daemon=True,
                                        args=(i,), name="dashboard-" + name)
                        for i, name in enumerate(("overview", "detail"))]
        for worker in self.workers:
            worker.start()

    def stats(self):
        with self.lock:
            return dict(self.counts, pages=len(self.cache), pending=len(self.pending),
                        last_build_ms=dict(self.costs))

    def close(self):
        with self.lock:
            self.stopped = True
            for event in self.pending.values():
                event.set()
            for jobs in self.queues:
                jobs.put(None)
        for worker in self.workers:
            worker.join(timeout=1)

    def _enqueue(self, route):
        # 仅在锁内操作队列和引用。读账本、压缩、网络写入与等待都在锁外。
        if route in self.pending:
            self.counts["joined"] += 1
            return self.pending[route]
        event = self.pending[route] = threading.Event()
        self.queues[int(bool(route[0]))].put(route)
        return event

    @staticmethod
    def _matches(scope, rows):
        expected = scope[1]
        return len(rows) == len(expected) and all(
            row.get("id") == agent_id and (seq is None or row.get("fill_seq") == seq)
            for row, (agent_id, _, seq) in zip(rows, expected))

    def _build(self, route):
        started, at = time.monotonic(), int(time.time())
        key = self.master.dashboard_key(route)
        obj = self.master.agent_detail(*route) if route[0] else self.master.overview()
        rows = [obj] if route[0] else obj["agents"]
        if not self._matches(key[0], rows):
            # 序号已推进、事务尚未提交。禁止把旧持仓缓存成这笔成交的结果。
            with self.lock:
                self.counts["uncommitted"] += 1
            return
        body, zipped, tag = self.encode(obj)
        entry = Snapshot(key, at, started, body, zipped, tag)
        with self.lock:
            self.cache[route] = entry
            self.counts["built"] += 1
            self.errors.pop(route, None)
            self.costs[route[1] if route[0] else "board"] = round((time.monotonic()-started)*1000, 1)

    def _preheat(self):
        # 首次等个体初始化完成。只有近期正在看总览时才跟进变化，无人看时休眠。
        now = time.monotonic()
        if not self.warm and now >= self.active_until:
            return
        if not all(a.account is not None and a.last_cycle_at for a in self.master.agents):
            return
        key = self.master.dashboard_key(OVERVIEW)
        with self.lock:
            self.warm = False
            last = self.cache.get(OVERVIEW)
            if not self.stopped and (not last or key != last.key or now-last.since > self.REFRESH-2):
                self._enqueue(OVERVIEW)

    def _worker(self, lane):
        jobs = self.queues[lane]
        while True:
            try:
                route = jobs.get(timeout=None if lane else 1.0)
            except queue.Empty:
                try:
                    self._preheat()
                except Exception:
                    logging.exception("dashboard warmup failed")
                continue
            if route is None or self.stopped:
                return
            try:
                self._build(route)
            except Exception:
                logging.exception("dashboard snapshot failed %s", route)
                with self.lock:
                    self.errors[route] = time.monotonic()
                    self.counts["failures"] += 1
            finally:
                with self.lock:
                    self.pending.pop(route).set()

    def get(self, agent_id="", tab="overview"):
        route = (agent_id, tab if agent_id and tab in TABS else "overview")
        key = self.master.dashboard_key(route)  # 未知个体在进入队列前拒绝
        now = time.monotonic()
        with self.lock:
            if self.stopped:
                return None, True
            if not agent_id:
                self.active_until = now + 10
            last = self.cache.get(route)
            if last and last.key == key and now-last.since < self.REFRESH:
                self.counts["hits"] += 1
                return last, False
            usable = last and key[0] == last.key[0] and now-last.since < self.MAX_AGE
            event = self._enqueue(route)
        event.wait(self.CHANGE_WAIT if usable else self.COLD_WAIT)
        # 等待期间可能换日、换帧、成交或守护重建个体。按最新信号核实后才回应。
        key = self.master.dashboard_key(route)
        with self.lock:
            last = self.cache.get(route)
            age = time.monotonic()-last.since if last else self.MAX_AGE
            if last and age < self.MAX_AGE and key[0] == last.key[0]:
                sync = key != last.key or age >= self.REFRESH
                if sync:
                    self.counts["sync"] += 1
                return last, sync
            self.counts["unavailable"] += 1
            if route in self.errors:
                raise RuntimeError("snapshot unavailable")
            return None, True
