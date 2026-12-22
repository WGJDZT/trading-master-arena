"""巡检连接和报表查询回归。只在临时目录建立模拟账户。"""
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from arena import clock, config, market, store
from arena.account import Account
from arena.agent import Agent
from arena.master import Master


class ReportPoolTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        quotes = market.QuoteCache()
        with patch.object(config, "AGENTS_DIR", Path(tmp.name)):
            self.a = Agent(config.AgentSpec("low", "测试", "low_dig"), quotes, threading.Event())
        self.path = self.a.db_path
        self.writer = store.connect(self.path)
        self.addCleanup(self.writer.close)
        self.day = clock.clock().date().isoformat()
        with self.writer as db:
            store.save(db, Account(day=self.day))
            for minute in (0, 570, 900, 999):
                store.save_curve(db, self.day, minute, config.INITIAL_CENTS)
        self.master = Master([self.a], quotes)
        self.master.set_read_reuse(True)
        self.addCleanup(self.master.set_read_reuse, False)
        self.pool = self.a.report_pool

    def test_rollback_before_reuse_and_shutdown_during_request(self):
        with self.pool.transaction(self.path) as ro:
            self.assertEqual(ro.execute("PRAGMA query_only").fetchone()[0], 1)
        self.assertFalse(ro.in_transaction)
        with self.pool.transaction(self.path) as borrowed:
            self.assertIs(ro, borrowed)
            self.master.set_read_reuse(False)
            self.assertTrue(store.meta(ro, "account"))
        with self.assertRaises(sqlite3.ProgrammingError):
            ro.execute("SELECT 1")

    def test_concurrent_read_never_borrows_active_transaction(self):
        with self.pool.transaction(self.path) as ro:
            before = store.meta(ro, "account")
            with self.writer as db:
                store.save(db, Account(day=self.day, cash=100000))
            with ThreadPoolExecutor(max_workers=1) as executor:
                snap = executor.submit(self.a.snapshot).result(timeout=10)
            self.assertEqual(snap["cash"], 100000)
            self.assertEqual(store.meta(ro, "account"), before)
        self.assertEqual(self.a.snapshot()["cash"], 100000)

    def test_curve_cache_copies_points_and_updates_on_commit(self):
        sql = []
        with self.pool.transaction(self.path) as ro:
            ro.set_trace_callback(sql.append)
        first = self.a.snapshot()
        self.assertEqual([p[0] for p in first["curve"]], [570, 900])
        self.assertEqual(first["fill_seq"], 0)
        first["curve"][0][1] = -1
        second = self.a.snapshot()
        self.assertEqual(second["curve"][0][1], config.INITIAL_CENTS)
        self.assertEqual(sum("FROM curve" in q for q in sql), 1)
        with self.writer as db:
            store.save_curve(db, self.day, 570, 2345678)
        self.assertEqual(self.a.snapshot()["curve"][0][1], 2345678)

    def test_no_duplicate_queries_or_private_payload(self):
        sql = []
        with self.pool.transaction(self.path) as ro:
            ro.set_trace_callback(sql.append)
        for tab in ("overview", "rules", "records", "selection"):
            sql.clear()
            with patch.object(store, "meta", wraps=store.meta) as lookup:
                detail = self.master.agent_detail("low", tab)
                self.assertEqual(sum(c.args[1] == "account" for c in lookup.call_args_list), 1)
            self.assertEqual(detail["fill_seq"], 0)
            self.assertNotIn("_account", detail)
            self.assertEqual(sum("FROM heartbeat" in q for q in sql), 1)
            self.assertEqual(sum("FROM reviews" in q for q in sql), 1)
            self.assertEqual("curve" in detail, tab == "overview")
            self.assertEqual("recent_heartbeat" in detail, tab == "overview")
            self.assertEqual("reviews_full" in detail, tab in ("rules", "records"))
