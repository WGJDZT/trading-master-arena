"""看板读路径回归。使用虚拟耗时、内存行情和假个体，不访问在线服务或真实账本。"""
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from arena import databank, master, market
from arena.config import INITIAL_CENTS


class SlowAgent:
    def __init__(self, number, timer):
        self.spec = SimpleNamespace(id=f"a{number}", name=f"个体{number}",
                                    avatar="A", color="#abc")
        self.timer = timer
        self.t0 = False
        self.strategy = SimpleNamespace(name="模拟策略")
        self.market_kind = "stock"
        self.status = "ready"
        self.last_error = ""
        self.calls = 0
        self.number = number

    def snapshot(self, *, published=None):
        self.published = published
        self.calls += 1
        self.timer.now += 0.21
        # 每次读取的数值不同，跨轮次拼装同一页会直接暴露。
        pnl = self.calls * 100 + self.number
        return dict(id=self.spec.id, name=self.spec.name, avatar="A", color="#abc",
                    day_pnl=pnl, equity=INITIAL_CENTS + pnl, months={},
                    performance=dict(win_rate=0, trades=0),
                    heartbeat=[dict(ts=pnl)], reviews=[dict(ts=pnl)],
                    _recent_fills=[dict(id=1, ts=pnl)])


class TestDashboardPerformance(unittest.TestCase):
    def setUp(self):
        self.timer = SimpleNamespace(now=1000.0)
        self.timer.monotonic = lambda: self.timer.now
        self.timer.time = lambda: self.timer.now
        self.agents = [SlowAgent(i, self.timer) for i in range(12)]
        self.m = master.Master(self.agents, market.QuoteCache())

    def test_one_slow_pass_for_all_views_in_overview(self):
        with patch.object(master, "time", self.timer), \
             patch.object(self.m, "system_state", return_value=dict(now=1000, phase="交易中")), \
             patch.object(self.m, "market_state", return_value={}), \
             patch.object(self.m, "_each_db", side_effect=AssertionError("重复开账本")):
            page = self.m.overview()
        self.assertEqual([a.calls for a in self.agents], [1] * 12)
        self.assertAlmostEqual(self.timer.now - 1000, 2.52)
        pnl = {row["id"]: row["day_pnl"] for row in page["agents"]}
        self.assertEqual(len(pnl), 12)
        self.assertEqual(set(page["rankings"]), {"day", "month", "total", "win", "score"})
        for ranking in page["rankings"].values():
            self.assertEqual({row["id"]: row["day_pnl"] for row in ranking}, pnl)
            for i, row in enumerate(ranking):
                value = row["period_value"]
                expected = None if value is None else 1 + sum(
                    r["period_value"] is not None and r["period_value"] > value for r in ranking)
                self.assertEqual(row["rank"], expected)
        for key in ("heartbeat", "reviews", "fills"):
            self.assertEqual({row["agent_id"]: row["ts"] for row in page[key]}, pnl)
        for row in page["agents"]:
            self.assertNotIn("rank", row)
            self.assertNotIn("_recent_fills", row)

    def test_cached_daily_read_skips_table_count_and_preserves_refresh(self):
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(databank, "QUANT_DIR", Path(tmp)), \
             patch.object(databank, "DB", Path(tmp) / "bars.sqlite3"), \
             patch.object(databank, "_bars_cache", None), \
             patch.object(databank, "_bars_key", ""), \
             patch.object(databank, "_published", {}):
            day = "2026-12-18"
            bar = market.Bar(day, 1234, 1234, 1234, 1234, 2000)
            with patch.object(market, "daily_history", return_value=[bar]):
                databank.refresh(day, codes=["600000"])
            sql = []
            original = databank.connect

            def connect():
                db = original()
                db.set_trace_callback(sql.append)
                return db

            with patch.object(databank, "connect", side_effect=connect):
                for _ in range(12):
                    self.assertEqual(databank.history_all()["600000"][0]["close"], 1234)
                self.assertEqual(databank.published_status()["bars"], 1)
            self.assertFalse(any("count(" in s.lower() for s in sql))
            self.assertEqual(sum("SELECT * FROM bars" in s for s in sql), 1)
            updated = market.Bar(day, 1234, 1270, 1270, 1234, 3000)
            with patch.object(market, "daily_history", return_value=[updated]):
                databank.refresh(day, codes=["600000"], force=True)
            self.assertEqual(databank.history_all()["600000"][0]["close"], 1270)

    def test_candidates_share_ranking_but_not_each_others_holdings(self):
        a = self.agents[0]
        a.strategy.params = {}
        quotes = {code: market.Quote(code, 1, code, 1000, 1000, 1000, 1000, 1000,
                                    1000, 1000, 100, 100, 10000, amount)
                  for code, amount in [("600000", 8000), ("600001", 3000), ("600002", 2000)]}
        with patch.object(master, "FOCUS_TOP", 1), \
             patch.object(market, "active_ranking", wraps=market.active_ranking) as rank:
            first = self.m._candidates(a, quotes, {"600001"})
            second = self.m._candidates(a, quotes, {"600002"})
            for view in (first, second):
                self.assertEqual(view["focus"], 2)
                self.assertEqual(view["top"], [])
                self.assertEqual([row["code"] for row in view["market_top"]],
                                 ["600000", "600001", "600002"])
            self.assertTrue(first["market_top"][1]["holding"])
            self.assertFalse(second["market_top"][1]["holding"])
            self.assertTrue(second["market_top"][2]["holding"])
            self.assertEqual(rank.call_count, 1)
            self.assertEqual(self.m._candidates(a, dict(quotes), set(), 0)["market_top"], [])
            self.assertEqual(rank.call_count, 2)

    def test_cache_expires_from_completion_not_start(self):
        with patch.object(master, "time", self.timer):
            first = self.m.snapshots(ttl=1.2)
            self.timer.now += 1.1
            second = self.m.snapshots(ttl=1.2)
            self.assertEqual(first, second)
            self.assertEqual([a.calls for a in self.agents], [1] * 12)
            self.timer.now += 0.2
            third = self.m.snapshots(ttl=1.2)
            self.assertNotEqual(first[0]["day_pnl"], third[0]["day_pnl"])
            self.assertEqual([a.calls for a in self.agents], [2] * 12)

    def test_same_request_does_not_reenter_cache_even_after_expiry(self):
        # 模拟取到首份快照后，线程被抢占了 2 秒；后续排名仍须使用原始快照。
        snapshots = self.m.snapshots

        def delayed_return(*args, **kwargs):
            rows = snapshots(*args, **kwargs)
            self.timer.now += 2
            return rows

        with patch.object(master, "time", self.timer), \
             patch.object(self.m, "system_state", return_value=dict(now=1000, phase="交易中")), \
             patch.object(self.m, "market_state", return_value={}), \
             patch.object(self.m, "snapshots", side_effect=delayed_return) as reads:
            page = self.m.overview()
        self.assertEqual(reads.call_count, 1)
        self.assertEqual(page["agents"][-1]["day_pnl"], page["rankings"]["day"][0]["day_pnl"])

    def test_ranking_does_not_modify_original_rows(self):
        with patch.object(master, "time", self.timer):
            before = self.m.snapshots()
            self.assertEqual(self.m.ranking("day", rows=before)[0]["id"], "a11")
            after = self.m.snapshots()
        self.assertEqual([a["id"] for a in after], [a.spec.id for a in self.agents])
        self.assertEqual(after, before)
        self.assertFalse(any("rank" in row for row in after))
        self.assertFalse(any("_recent_fills" in row for row in after))

    def test_market_response_while_ledger_read_is_blocked(self):
        entered, release = threading.Event(), threading.Event()
        snapshot = self.agents[0].snapshot

        def blocked(**kwargs):
            entered.set()
            if not release.wait(10):
                raise TimeoutError("账本模拟未释放")
            return snapshot(**kwargs)

        with patch.object(self.agents[0], "snapshot", side_effect=blocked), \
             patch.object(self.m, "_db_status", return_value={}), \
             ThreadPoolExecutor(max_workers=2) as pool:
            reading = pool.submit(self.m.snapshots)
            try:
                self.assertTrue(entered.wait(3))
                cache = self.m.quote_cache
                old = cache.last
                with cache.lock:
                    cache.last, cache.frame_version, cache.wall = {}, 1, 100
                market_view = pool.submit(self.m.market_state).result(timeout=3)
                self.assertEqual(market_view["count"], 0)
                self.assertFalse(reading.done())
            finally:
                release.set()
            self.assertEqual(len(reading.result()), 12)
            for a in self.agents:
                self.assertIs(a.published[0], old)
                self.assertEqual(a.published[1:], (0, 0))
            self.m.snapshots(ttl=0)
            self.assertTrue(all(a.published[1:] == (1, 100) for a in self.agents))

    def test_health_and_brief_status_skip_ledgers_and_daily_bars(self):
        with patch.object(master.store, "connect") as ledger, \
             patch.object(master.databank, "status", return_value={}) as bars, \
             patch.object(master.databank, "connect") as bars_db, \
             patch.object(master.universe, "status", return_value={}) as universe, \
             patch.object(master.clock, "calendar_day", return_value=(True, "模拟")) as calendar:
            health = self.m.health()
            status = self.m.brief_status()
        self.assertTrue(health["ok"])
        self.assertEqual(health["service"], "trading-master")
        self.assertEqual(health["agents"], 12)
        self.assertEqual([a["id"] for a in status["agents"]], [a.spec.id for a in self.agents])
        self.assertNotIn("rankings", status)
        self.assertIn("watchdog", status["system"])
        self.assertFalse(any(a.calls for a in self.agents))
        ledger.assert_not_called()
        bars.assert_not_called()
        bars_db.assert_not_called()
        universe.assert_not_called()
        calendar.assert_not_called()
