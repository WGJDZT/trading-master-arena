"""运行状态只读检查、断网后日历恢复。仅使用内存数据与模拟时钟。"""
import sqlite3
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock, patch

from arena import clock, market, store
from arena.agent import Agent
from arena.master import Master


class TestReadiness(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2027, 2, 17, 10, tzinfo=clock.CN)
        for override in (patch.object(clock, "_CAL_CACHE", {}),
                         patch.object(clock, "_retry_at", {}),
                         patch.object(clock, "clock", return_value=self.now),
                         patch("time.monotonic", return_value=1000)):
            override.start()
            self.addCleanup(override.stop)
        self.a = SimpleNamespace(spec=SimpleNamespace(name="甲"), last_cycle_at=0,
                                 last_heartbeat_at=0, created_at=1000, last_error="")
        self.cache = market.QuoteCache()
        self.master = Master([self.a], self.cache)

    def initialized(self):
        self.master.created_at = self.a.created_at = 800
        self.master.diag["watchdog"].update(total=1, alive=1)
        self.master.last_watch_at = self.a.last_cycle_at = self.a.last_heartbeat_at = 999
        self.cache.wall = self.now.timestamp() - 2
        clock._CAL_CACHE[self.now.date().isoformat()] = (True, "模拟")

    def test_running_http_is_distinct_from_readiness(self):
        health = self.master.health()
        self.assertTrue(health["ok"])
        self.assertFalse(health["ready"])
        self.assertEqual(health["state"], "starting")
        self.assertEqual(health["pending"], ["甲"])
        self.initialized()
        self.assertTrue(self.master.health()["ready"])
        self.a.last_cycle_at = self.master.last_watch_at = 900
        self.assertEqual(set(self.master.health()["issues"]), {"cycles", "watchdog"})
        self.a.last_cycle_at = self.master.last_watch_at = 990
        self.a.last_heartbeat_at = 909
        self.a.last_error = "故障"
        self.assertEqual(set(self.master.health()["issues"]), {"heartbeat", "errors"})
        self.a.last_heartbeat_at = 990
        self.a.last_error = ""
        self.assertEqual(self.master.health()["state"], "ready")

    def test_quote_delay_only_during_trading(self):
        self.initialized()
        self.cache.wall -= 100
        self.assertIn("quotes", self.master.health()["issues"])
        self.assertTrue(self.master.readiness(self.now.replace(hour=12), True)["ready"])
        self.master.diag["watchdog"]["alive"] = 0
        self.assertIn("workers", self.master.health()["issues"])
        self.assertNotIn("quotes", self.master.readiness(self.now, False)["issues"])
        self.assertIn("calendar", self.master.readiness(self.now, None)["issues"])

    def test_unknown_calendar_retries_and_updates_persisted_none(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript(store.SCHEMA)
        day = self.now.date()
        agent = SimpleNamespace(db=db)
        with db:
            store.put(db, "calendar", dict(day=day.isoformat(), is_day=None))
        fetch = Mock(side_effect=[OSError("断网"),
            b'systemDate_global = "2027-02-17"; whetherTradeDate_global = true;'])
        original = clock.calendar_day
        with patch.object(clock, "calendar_day", side_effect=lambda d: original(d, fetch)):
            for _ in range(12):
                self.assertIsNone(Agent._calendar(agent)[0])
            self.assertEqual(fetch.call_count, 1)
            with patch("time.monotonic", return_value=1061):
                self.assertTrue(Agent._calendar(agent)[0])
                self.assertTrue(store.meta(db, "calendar")["is_day"])
                self.assertTrue(Agent._calendar(agent)[0])
                self.assertEqual(fetch.call_count, 2)
