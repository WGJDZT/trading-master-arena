"""用临时 WAL 账本和实际后台读取线程验证总览、个体页的快照边界。"""
import gzip
import json
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from arena import clock, config, insights, market, store
from arena.account import Account
from arena.agent import Agent
from arena.dashboard import Dashboard
from arena.master import Master
from arena.strategies import Decision


def encode(obj):
    body = json.dumps(obj, ensure_ascii=False, allow_nan=False).encode()
    return body, gzip.compress(body), str(hash(body))


class DashboardCacheTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.now = datetime(2026, 12, 21, 14, tzinfo=clock.CN)
        for mock in (patch.object(config, "AGENTS_DIR", Path(folder.name)),
                     patch.object(insights, "ROOT", Path(folder.name)),
                     patch.object(clock, "clock", side_effect=lambda: self.now),
                     patch.object(clock, "cached_calendar_day", return_value=(True, "测试"))):
            mock.start()
            self.addCleanup(mock.stop)
        self.quotes = market.QuoteCache()
        self.q = market.Quote("600001", int(self.now.timestamp()), "甲", 10000, 10000,
                              10000, 10100, 9900, 9990, 10010, 10000, 10000, 100000, 1000000)
        self.quotes.last = {self.q.code: self.q}
        self.quotes.frame_version = 1
        self.agent = self.make_agent("low")
        self.master = Master([self.agent, self.make_agent("other")], self.quotes)
        self.master._db_status = self.master._uni_status = lambda: {}
        self.master.set_read_reuse(True)
        self.addCleanup(self.master.set_read_reuse, False)
        self.dash = Dashboard(self.master, encode)
        self.addCleanup(self.dash.close)
        # 阻塞与释放均由事件控制，避免依赖慢机器上线程调度的耗时。
        self.dash.COLD_WAIT = self.dash.CHANGE_WAIT = 5

    def make_agent(self, key):
        agent = Agent(config.AgentSpec(key, key, "low_dig"), self.quotes, threading.Event())
        agent.account = Account(day=self.now.date().isoformat())
        with closing(store.connect(agent.db_path)) as db, db:
            store.save(db, agent.account)
        return agent

    def buy(self, db):
        a = self.agent
        fill = a.account.buy(self.now, self.q, "测试", a.strategy.name, budget=1000000)
        store.write_fill(db, fill)
        store.save(db, a.account)
        return fill

    def page(self, *route):
        entry, sync = self.dash.get(*route)
        self.assertFalse(sync)
        self.assertEqual(gzip.decompress(entry.gzip), entry.body)

        def public(row):
            self.assertFalse([k for k in row if k.startswith("_")])
            return row

        return json.loads(entry.body, object_hook=public)

    def test_selection_uses_each_agents_entries_and_refreshes_without_new_codes(self):
        a, other = self.master.agents
        day = self.now.date().isoformat()
        for agent in (a, other):
            agent._watchlist_roll(day)
        # 行情相同。一个个体选了两只，另一个尚未命中。
        def select(agent, q, strength, minute=600):
            agent._watchlist_add(Decision("买入", q.code, "信号样本", strength=strength), q, minute)

        second = replace(self.q, code="600002", name="乙", last=9300, amount=1)
        self.quotes.last[second.code] = second
        select(a, self.q, 61)
        select(a, second, 80)
        with patch.object(a.strategy, "decide", side_effect=AssertionError("页面不可发起决策")):
            brief = self.page("low")["candidates"]
            board = self.page("low", "selection")["candidates"]
            empty = self.page("other", "selection")["candidates"]
        self.assertNotIn("market_top", brief)
        self.assertEqual(board["market_top"], empty["market_top"])
        self.assertEqual(board["market_top"][0]["code"], self.q.code)
        self.assertEqual(empty["top"], [])
        self.assertEqual(self.page("other")["candidates"]["top"], [])
        for view in (brief, board):
            self.assertEqual([r["code"] for r in view["top"]], [second.code, self.q.code])
            self.assertEqual(view["top"][0]["last"], 9300)
            self.assertEqual(view["count"], 2)
        select(other, second, 78)
        select(a, self.q, 91, 620)
        for tab in ("overview", "selection"):
            updated = self.page("low", tab)["candidates"]
            self.assertEqual(updated["count"], 2)
            row = updated["top"][0]
            self.assertEqual((row["code"], row["strength"], row["hits"], row["last_m"]),
                             (self.q.code, 91, 2, 620))
            self.assertEqual(self.page("other", tab)["candidates"]["top"][0]["strength"], 78)
        self.assertNotIn("held", a.watchlist[self.q.code])
        self.now += timedelta(days=1)
        for tab in ("overview", "selection"):
            self.assertEqual(self.page("low", tab)["candidates"]["top"], [])

    def test_previous_only_in_selection_without_current_budget_or_price(self):
        a = self.agent
        a._watchlist_roll("2026-12-18")
        a._watchlist_add(Decision("买入", self.q.code, "昨日信号", strength=65),
                         replace(self.q, last=8800), 600)
        original = a.watchlist_snapshot()
        a._watchlist_roll("2026-12-21")
        self.assertNotIn("previous", self.page("low")["candidates"])
        page = self.page("low", "selection")
        self.assertEqual(page["watchlist"]["top"], [])
        self.assertEqual(page["candidates"]["previous"], dict(original, available=True))
        a._watchlist_add(Decision("买入", self.q.code, "今日信号", strength=86), self.q, 635)
        board = self.page("low", "selection")["candidates"]
        self.assertEqual(board["top"][0]["last"], self.q.last)
        self.assertEqual(board["previous"], dict(original, available=True))

    def test_candidate_detail_keeps_entries_beyond_legacy_shortlist(self):
        self.agent._watchlist_roll(self.now.date().isoformat())
        for n in range(26):
            q = replace(self.q, code=str(600100 + n))
            self.agent._watchlist_add(Decision("买入", q.code, strength=50+n), q, 600)
        brief = self.page("low")["candidates"]
        detail = self.page("low", "selection")
        rows = detail["candidates"]["top"]
        self.assertEqual((len(brief["top"]), brief["count"], len(rows)), (12, 26, 26))
        self.assertEqual([x["code"] for x in brief["top"]], [x["code"] for x in rows[:12]])
        self.assertEqual(detail["watchlist"]["top"], rows[:20])

    def test_detail_does_not_wait_for_overview_reading_same_ledger(self):
        entered, release = threading.Event(), threading.Event()
        read = self.agent.read_snapshot

        def blocked(db, *args, **kwargs):
            if kwargs.get("overview"):
                db.execute("SELECT 1 FROM meta").fetchone()
                entered.set()
                self.assertTrue(release.wait(10))
            return read(db, *args, **kwargs)

        with patch.object(self.agent, "read_snapshot", side_effect=blocked), ThreadPoolExecutor(1) as pool:
            board = pool.submit(self.page)
            try:
                self.assertTrue(entered.wait(5))
                self.assertEqual(self.page("low")["id"], "low")
                self.assertFalse(board.done())
            finally:
                release.set()
            self.assertEqual(len(board.result()["agents"]), 2)

    def test_concurrent_same_detail_builds_once(self):
        joined = threading.Event()
        enqueue, detail = self.dash._enqueue, self.master.agent_detail

        def enqueue_view(route):
            event = enqueue(route)
            if self.dash.counts["joined"] == 3:
                joined.set()
            return event

        def blocked(*args):
            self.assertTrue(joined.wait(4))
            return detail(*args)

        with patch.object(self.dash, "_enqueue", side_effect=enqueue_view), \
                patch.object(self.master, "agent_detail", side_effect=blocked) as read, \
                ThreadPoolExecutor(4) as pool:
            results = list(pool.map(self.dash.get, ["low"] * 4))
            read.assert_called_once()
        self.assertTrue(all(entry is results[0][0] and not sync for entry, sync in results))
        self.assertEqual(self.dash.stats()["pending"], 0)

    def test_before_commit_neither_board_nor_detail_publishes_new_sequence(self):
        self.assertEqual(self.page()["agents"][0]["positions"], 0)
        self.assertEqual(self.page("low")["fill_seq"], 0)
        self.assertEqual(self.page("low", "records")["fills"], [])
        with closing(store.connect(self.agent.db_path)) as db, db:
            fill = self.buy(db)
            self.assertEqual(self.agent.account.seq, 1)
            for route in ((), ("low",), ("low", "records")):
                self.assertEqual(self.dash.get(*route), (None, True))
            self.assertEqual(self.page("other")["positions"], 0)
        board = self.page()
        detail = self.page("low")
        self.assertEqual(board["fills"][0]["id"], fill.id)
        self.assertEqual(self.page("low", "records")["fills"][0]["id"], fill.id)
        self.assertEqual(detail["positions"], 1)
        for row in (board["agents"][0], board["profiles"]["low"], detail):
            self.assertEqual(row["fill_seq"], fill.id)
        for ranking in board["rankings"].values():
            self.assertEqual(next(r["equity"] for r in ranking if r["id"] == "low"),
                             detail["equity"])

    def test_crossing_midnight_while_waiting_cannot_reuse_yesterdays_sellability(self):
        with closing(store.connect(self.agent.db_path)) as db, db:
            self.buy(db)
        self.assertFalse(self.page("low")["positions_detail"][0]["sellable"])
        self.agent.last_heartbeat_at += 1
        entered, release = threading.Event(), threading.Event()

        def delay(obj):
            entered.set()
            self.assertTrue(release.wait(10))
            return encode(obj)

        with patch.object(self.dash, "encode", side_effect=delay), ThreadPoolExecutor(1) as pool:
            waiting = pool.submit(self.dash.get, "low")
            try:
                self.assertTrue(entered.wait(5))
                self.now += timedelta(days=1)
            finally:
                release.set()
            self.assertEqual(waiting.result(), (None, True))
        self.assertTrue(self.page("low")["positions_detail"][0]["sellable"])
        self.assertTrue(self.page()["profiles"]["low"]["positions_detail"][0]["sellable"])

    def test_replacement_with_same_id_and_seq_invalidates_both_routes(self):
        self.page("low")
        self.page()
        replacement = Agent(self.agent.spec, self.quotes, threading.Event())
        replacement.account = self.agent.account
        replacement.status = "守护重启"
        self.agent.report_pool.enable(False)
        self.master.agents[0] = replacement
        with patch.object(replacement, "read_snapshot", side_effect=sqlite3.OperationalError("忙")), \
                self.assertLogs(level="ERROR"):
            for route in (("low",), ()):
                with self.assertRaises(RuntimeError):
                    self.dash.get(*route)
        self.assertEqual(self.page("low")["status"], "守护重启")
        self.assertEqual(self.page()["agents"][0]["status"], "守护重启")

    def test_failed_cold_read_is_retried_and_never_published_as_empty(self):
        with closing(store.connect(self.agent.db_path)) as db, db:
            self.buy(db)
        with patch.object(self.agent, "read_snapshot", side_effect=sqlite3.OperationalError("忙")), \
                self.assertLogs(level="ERROR"), self.assertRaises(RuntimeError):
            self.dash.get("low")
        self.assertEqual(self.dash.stats()["pending"], 0)
        self.assertEqual(self.page("low")["positions"], 1)
        self.assertEqual(self.dash.stats()["failures"], 1)

    def test_failed_refresh_marks_same_ledger_stale_only_until_age_limit(self):
        with patch("arena.dashboard.time") as timer:
            timer.monotonic.return_value = 1000.0
            timer.time.return_value = self.now.timestamp()
            original, sync = self.dash.get("low")
            self.assertFalse(sync)
            self.quotes.frame_version += 1
            with patch.object(self.agent, "read_snapshot", side_effect=sqlite3.OperationalError("忙")), \
                    self.assertLogs(level="ERROR"):
                timer.monotonic.return_value += self.dash.MAX_AGE - 1
                stale, sync = self.dash.get("low")
                self.assertIs(stale, original)
                self.assertTrue(sync)
                timer.monotonic.return_value += 1
                with self.assertRaises(RuntimeError):
                    self.dash.get("low")
            self.assertEqual(self.page("low")["frame_version"], self.quotes.frame_version)

    def test_tabs_are_isolated_and_private_fields_are_not_exposed(self):
        with closing(store.connect(self.agent.db_path)) as db, db:
            self.buy(db)
        fields = {"overview": "positions_detail", "selection": "watchlist",
                  "quality": "quality", "records": "fills", "rules": "params_explained"}
        for tab in (*fields, "overview"):
            with self.subTest(tab=tab):
                row = self.page("low", tab)
                self.assertEqual(row["tab"], tab)
                self.assertEqual(set(row).intersection(fields.values()), {fields[tab]})
                self.assertEqual(row["position_value"], row["equity"] - row["cash"])
        self.assertEqual(self.page("low", "unknown"), self.page("low"))
        with self.assertRaises(KeyError):
            self.dash.get("missing")
        self.assertEqual(self.dash.stats()["pages"], len(fields))

    def test_profile_matches_detail_and_updates_when_quote_changes(self):
        with closing(store.connect(self.agent.db_path)) as db, db:
            fill = self.buy(db)
            store.record_failure(db, "旧故障", 100, False)
            store.record_recovery(db, 120, True)
            store.record_failure(db, "临时故障", 130, False)
        for price in (10000, 10700):
            self.quotes.last = {self.q.code: replace(self.q, last=price, high=10700)}
            self.quotes.frame_version += 1
            board, detail = self.page(), self.page("low")
            profile = board["profiles"]["low"]
            for key in ("id", "strategy_version", "fill_seq", "positions_detail", "positions_total",
                        "incidents", "error", "last_error_meta", "rules", "market_rule", "read_only",
                        "score", "recent_heartbeat"):
                self.assertEqual(profile[key], detail[key], key)
            self.assertEqual(profile["candidates"]["holding"], detail["candidates"]["holding"])
            self.assertEqual(profile["error"], "临时故障")
            self.assertEqual(profile["incidents"]["history"][0]["recovered_at"], 120)
            value = price * fill.qty // 10
            totals = profile["positions_total"]
            self.assertEqual(totals["value"], value)
            self.assertEqual(totals["unrealized"], value - totals["cost"])
            for row in (board["agents"][0], detail):
                self.assertEqual(row["position_value"], value)
                self.assertEqual(row["equity"] - row["cash"], value)
        for row in self.master.snapshots():
            self.assertFalse([k for k in row if k.startswith("_")])
