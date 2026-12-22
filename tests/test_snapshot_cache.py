"""用临时个体账本核对盘后缓存、换帧、并发及成交提交边界。"""
import tempfile
import threading
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from arena import clock, market, master, store
from arena.account import Account
from arena.agent import Agent


class SnapshotCacheTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.now = datetime(2026, 12, 21, 17, tzinfo=clock.CN)
        self.elapsed = 1000.0
        fake = SimpleNamespace(time=lambda: self.now.timestamp(), monotonic=lambda: self.elapsed)
        for override in (patch.object(master, "time", fake),
                         patch.object(clock, "clock", side_effect=lambda: self.now)):
            override.start()
            self.addCleanup(override.stop)
        self.quotes = market.QuoteCache()
        self.agents = []
        for key in ("one", "two"):
            path = Path(folder.name) / (key + ".sqlite3")
            spec = SimpleNamespace(id=key, name=key, color="#abc", avatar="A", note="",
                                   market="stock", strategy="low_dig", params={},
                                   db_path=lambda p=path: p)
            agent = Agent(spec, self.quotes, threading.Event())
            agent.account = Account(day=self.now.date().isoformat())
            with closing(store.connect(path)) as db, db:
                store.save(db, agent.account)
            calls = patch.object(agent, "snapshot", wraps=agent.snapshot)
            calls.start()
            self.addCleanup(calls.stop)
            self.agents.append(agent)
        self.m = master.Master(self.agents, self.quotes)

    def counts(self):
        return [a.snapshot.call_count for a in self.agents]

    def test_after_hours_reuses_unchanged_agents_until_full_expiry(self):
        a, b = self.agents
        self.m.snapshots()
        self.elapsed += 5
        self.m.snapshots()
        self.assertEqual(self.counts(), [1, 1])
        a.last_heartbeat_at += 1
        self.m.snapshots()
        self.assertEqual(self.counts(), [2, 1])
        b.status = "就绪"
        self.assertEqual(self.m.snapshots()[1]["status"], "就绪")
        b.last_error = "模拟异常"
        self.assertEqual(self.m.snapshots()[1]["error"], "模拟异常")
        self.assertEqual(self.counts(), [2, 3])
        self.elapsed += 10
        self.m.snapshots()
        self.assertEqual(self.counts(), [3, 4])
        self.m.snapshots(ttl=0)
        self.assertEqual(self.counts(), [4, 5])

    def test_market_hours_are_short_and_frame_or_day_changes_refresh_every_agent(self):
        self.now = self.now.replace(hour=10)
        self.m.snapshots()
        self.elapsed += 1.3
        self.m.snapshots()
        self.assertEqual(self.counts(), [2, 2])
        self.quotes.frame_version = 9
        self.assertEqual([r["frame_version"] for r in self.m.snapshots()], [9, 9])
        self.now += timedelta(days=1)
        self.m.snapshots()
        self.assertEqual(self.counts(), [4, 4])

    def test_fill_seq_advancing_before_commit_does_not_hide_new_fill_or_mix_rankings(self):
        a = self.agents[0]
        q = market.Quote("600001", int(self.now.timestamp()), "样本", 10000, 10000,
                         10000, 10100, 9900, 9990, 10010, 10000, 10000, 100000, 1000000)
        self.quotes.last = {q.code: q}
        self.m.snapshots()
        with closing(store.connect(a.db_path)) as db, db:
            fill = a.account.buy(self.now, q, "测试", a.strategy.name, budget=1000000)
            store.write_fill(db, fill)
            store.save(db, a.account)
            before = self.m.snapshots()
            self.assertEqual(before[0]["fill_seq"], 0)
        with patch.object(self.m, "system_state", return_value=dict(now=1, phase="已复盘")), \
                patch.object(self.m, "market_state", return_value={}):
            page = self.m.overview()
        self.assertEqual(self.counts(), [3, 1])
        self.assertEqual(before[0]["positions"], 0)
        self.assertEqual(page["agents"][0]["positions"], 1)
        self.assertEqual(page["fills"][0]["id"], fill.id)
        self.assertEqual(page["rankings"]["day"][0]["id"], "two")
        for ranking in page["rankings"].values():
            held = next(r for r in ranking if r["id"] == "one")
            self.assertEqual(held["equity"], page["agents"][0]["equity"])

    def test_concurrent_heartbeat_refresh_serves_previous_group_without_waiting(self):
        a, b = self.agents
        prior = self.m.snapshots()
        enter, release, returned = threading.Event(), threading.Event(), threading.Event()
        results = []

        def pause(**kwargs):
            enter.set()
            if not release.wait(10):
                raise TimeoutError("未释放模拟读事务")
            return Agent.snapshot(b, **kwargs)

        def view():
            results.append(self.m.snapshots())
            returned.set()

        b.snapshot.side_effect = pause
        a.last_heartbeat_at = b.last_heartbeat_at = 2
        for agent in self.agents:
            with closing(store.connect(agent.db_path)) as db, db:
                store.log_heartbeat(db, 1, agent.account.day, 900, 1, "新心跳", "新记录",
                                    "观望", agent.account, {}, "")
        refresh = threading.Thread(target=self.m.snapshots)
        viewer = threading.Thread(target=view)
        refresh.start()
        try:
            self.assertTrue(enter.wait(5))
            viewer.start()
            self.assertTrue(returned.wait(3))
            self.assertEqual(results, [prior])
        finally:
            release.set()
            refresh.join(10)
            if viewer.ident:
                viewer.join(10)
        self.assertEqual([r["heartbeat"][0]["theme"] for r in self.m.snapshots()],
                         ["新心跳", "新心跳"])
        self.assertEqual(self.counts(), [2, 2])
