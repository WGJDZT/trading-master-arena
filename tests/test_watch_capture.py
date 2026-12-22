"""只用内存账本和合成行情，验证浮窗复用正式模拟撮合结果。"""
from dataclasses import replace
from datetime import datetime, timedelta
import sqlite3
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arena import clock, market, store
from arena.agent import Agent
from arena.strategies import Decision


class WatchCaptureTest(unittest.TestCase):
    now = datetime(2026, 12, 21, 10, 0, tzinfo=clock.CN)

    def agent(self, strategy="low_dig"):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.executescript(store.SCHEMA)
        spec = SimpleNamespace(id="test", strategy=strategy, params={},
                               market="stock", db_path=lambda: ":memory:")
        a = Agent(spec, market.QuoteCache(), threading.Event())
        a.db, a.account = db, store.load(db)
        self.assertIsNone(a.watch_event)
        self.assertIsNone(a.watch_filled)
        return a

    def quote(self, code, last=10000, now=None):
        return market.Quote(code, int((now or self.now).timestamp()), code, last,
                            last, last, last, last, last, last,
                            10000, 10000, 10000000, last * 10000)

    def tick(self, a, frame, *, new=True):
        bars = {c: [{"close": q.last}] * 21 for c, q in frame.items()}
        if new:
            a.quotes.frame_version += 1
        with patch.object(clock, "clock", return_value=self.now), \
             patch.object(a, "_calendar", return_value=(True, "test")), \
             patch.object(a, "_load_bars", return_value=bars), \
             patch.object(a.quotes, "get", return_value=frame):
            a._tick()
        self.assertIsNone(a._watch_batch)
        self.assertTrue(store.verify(a.db))

    def test_first_entry_only_then_blocked_and_idle(self):
        a = self.agent()
        frame = {str(c): self.quote(str(c)) for c in range(600001, 600011)}
        with patch.object(a.strategy, "decide", wraps=a.strategy.decide) as decide:
            self.tick(a, frame)
            self.assertEqual(decide.call_count, len(frame))  # 首选之外仍按原轮次选股
        trades = list(a.db.execute("SELECT * FROM fills ORDER BY id"))
        self.assertEqual(len(trades), 10)
        saved = a.watch_event
        self.assertIs(a.watch_filled, saved)
        self.assertEqual(saved["version"], a.quotes.frame_version)
        self.assertEqual(saved["ts"], int(self.now.timestamp()))
        first, = saved["items"]
        self.assertTrue(first["entry"])
        self.assertEqual(first["outcome"], "成交")
        for key in ("code", "price", "qty", "reason", "side"):
            self.assertEqual(first[key], trades[0][key])

        self.tick(a, frame, new=False)
        self.assertIs(a.watch_event, saved)
        frame["600011"] = self.quote("600011")
        self.tick(a, frame)
        blocked = a.watch_event
        only, = blocked["items"]
        self.assertEqual(only["code"], "600011")
        self.assertEqual((only["entry"], only["outcome"], only["price"], only["qty"]),
                         (True, "仅候选", 0, 0))
        self.assertIn("备案", only["note"])
        self.assertIs(a.watch_filled, saved)
        self.assertEqual(first["outcome"], "成交")
        self.tick(a, {})
        self.assertIs(a.watch_event, blocked)
        self.assertEqual(a.account.seq, 10)

    def test_no_ask_is_only_recorded_and_manual_calls_are_not_published(self):
        a = self.agent()
        bad = replace(self.quote("600002"), ask=0)
        self.tick(a, {bad.code: bad})
        event = a.watch_event
        item, = event["items"]
        self.assertEqual((item["outcome"], item["note"], item["price"], item["qty"]),
                         ("仅候选", "无卖一报价，仅备案", 0, 0))
        self.assertFalse(a.last_decisions)
        self.assertIsNone(a.watch_filled)
        frame = {"600003": self.quote("600003")}
        a._execute_all(self.now, [Decision("买入", "600003")], frame)
        self.assertEqual(a.account.seq, 1)
        self.assertIs(a.watch_event, event)
        self.assertIsNone(a.watch_filled)

    def test_trend_sales_and_cover_are_each_matched_to_their_own_result(self):
        a = self.agent("trend_t")
        before = self.now - timedelta(days=3)
        codes = ("600001", "600002")
        for c in codes:
            f = a.account.buy(before, self.quote(c, now=before), "建仓", a.strategy.name,
                              budget=2_000_000)
            store.write_fill(a.db, f)
        store.save(a.db, a.account)
        self.tick(a, {c: self.quote(c, 10500) for c in codes})
        sold = a.watch_event["items"]
        self.assertEqual([(x["code"], x["side"], x["entry"]) for x in sold],
                         [(c, "卖出", False) for c in codes])
        self.assertTrue(all(s["outcome"] == "成交" and s["price"] == 10500 for s in sold))
        self.tick(a, {codes[0]: self.quote(codes[0], 10300),
                      codes[1]: replace(self.quote(codes[1], 10300), ask=0)})
        cover, reject = a.watch_event["items"]
        self.assertFalse(cover["entry"] or reject["entry"])
        self.assertEqual((cover["side"], cover["outcome"], cover["price"], cover["qty"]),
                         ("买入", "成交", 10300, sold[0]["qty"]))
        self.assertEqual((reject["outcome"], reject["note"]), ("未成交", "无卖一报价"))
        self.assertIs(a.watch_event, a.watch_filled)

    def test_failed_transaction_never_publishes_an_uncommitted_fill(self):
        a = self.agent()
        with patch.object(store, "write_fill", side_effect=sqlite3.OperationalError("test")), \
             self.assertRaises(sqlite3.OperationalError):
            self.tick(a, {"600002": self.quote("600002")})
        self.assertIsNone(a._watch_batch)
        self.assertIsNone(a.watch_event)
        self.assertIsNone(a.watch_filled)
        self.assertEqual(store.load(a.db).seq, 0)
