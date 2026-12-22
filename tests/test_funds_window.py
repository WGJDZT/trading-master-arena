"""资金曲线时段、日结、重启和月度 OHLC 回归。所有账本只在内存中创建。"""
import sqlite3
import threading
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from arena import clock, insights, market, store
from arena.agent import Agent


DAY = "2026-12-21"
START = datetime.fromisoformat(DAY).replace(tzinfo=clock.CN)
CODE = "600016"


class TestFundsWindow(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(store.SCHEMA)
        self.restart(540)

    def restart(self, m):
        spec = SimpleNamespace(id="low", name="测试", strategy="low_dig", market="stock",
                               params={}, note="", avatar="低", color="#555", db_path=lambda: ":memory:")
        self.a = Agent(spec, market.QuoteCache(), threading.Event())
        self.a.db = self.db
        self.a.account = store.load(self.db)
        with patch.object(clock, "clock", return_value=START + timedelta(minutes=m)):
            self.a._bootstrap()

    @staticmethod
    def quote(at, price):
        return market.Quote(CODE, int(at.timestamp()), "测试票", price, 10000, 10000, 10600, 9500,
                            price, price, 50000, 50000, 1000000, 10000000)

    def seed(self):
        at = START + timedelta(hours=10)
        # 用正常模拟成交建立仓位，保证重启时也实际执行逐笔账实校验。
        order = self.a.account.buy(at, self.quote(at, 10000), "测试", "low_dig", budget=200000)
        self.assertIsNotNone(order)
        with self.db:
            store.write_fill(self.db, order)
            store.save(self.db, self.a.account)

    def tick(self, m, price=10000, second=0, trading=True):
        now = START + timedelta(minutes=m, seconds=second)
        frame = {CODE: self.quote(now, price)}
        with patch.object(clock, "clock", return_value=now), \
             patch.object(self.a, "_calendar", return_value=(trading, "离线")), \
             patch.object(self.a, "_frame", return_value=frame), \
             patch.object(self.a, "_load_bars", return_value={}), \
             patch.object(self.a, "_decide_all", return_value=[]):
            self.a._tick()
        return self.a.account.marked_equity(frame)

    def curve(self):
        return [tuple(row) for row in self.db.execute("SELECT m,equity FROM curve ORDER BY m")]

    def test_0900_to_1500_inclusive_and_heartbeat_outside_window(self):
        for m in (0, 539, 540, 569, 570, 690, 715, 780, 899, 900, 901, 912):
            self.tick(m)
        self.assertEqual([m for m, _ in self.curve()], [540, 569, 570, 690, 715, 780, 899, 900])
        self.assertEqual(self.db.execute("SELECT count(*) FROM heartbeat").fetchone()[0], 12)
        self.assertEqual(self.db.execute("SELECT max(minute) FROM heartbeat").fetchone()[0], 912)

    def test_settlement_and_postclose_restart_do_not_revalue_last_minute(self):
        self.seed()
        close = self.tick(900, 10100)
        settled = self.tick(901, 10200)
        self.assertNotEqual(close, settled)
        self.assertEqual(store.meta(self.db, "settled"), DAY)
        before = dict(self.db.execute("SELECT * FROM days WHERE day=?", (DAY,)).fetchone())
        self.assertEqual((before["equity"], before["trades"]), (settled, 1))
        self.restart(910)
        self.assertNotEqual(self.tick(910, 10300), settled)
        self.assertEqual(self.curve(), [(900, close)])
        self.assertEqual(dict(self.db.execute("SELECT * FROM days").fetchone()), before)
        self.assertEqual(insights.equity_month(self.db, "2026-12")[0]["close"], close)
        self.assertTrue(store.verify(self.db))

    def test_restart_inside_1500_minute_preserves_first_sample(self):
        self.seed()
        original = self.tick(900, 10100, second=3)
        self.restart(900)
        later = self.tick(900, 10400, second=45)
        self.assertNotEqual(original, later)
        self.assertEqual(self.curve(), [(900, original)])
        self.assertEqual(self.db.execute("SELECT count(*) FROM heartbeat").fetchone()[0], 2)

    def test_missing_close_not_fabricated_by_settlement(self):
        self.seed()
        last = self.tick(899, 10100)
        self.tick(901, 10500)
        self.restart(920)
        self.tick(920, 10400)
        self.assertEqual(self.curve(), [(899, last)])
        self.assertEqual(store.meta(self.db, "settled"), DAY)
        self.assertEqual(insights.equity_month(self.db, "2026-12"), [
            dict(day=DAY, first=899, last=899, count=1, open=last, high=last, low=last, close=last)])

    def test_no_trade_day_or_unconfirmed_calendar(self):
        for m in (540, 720, 900, 901):
            self.tick(m, trading=False)
        self.tick(905, trading=None)
        self.assertEqual(self.curve(), [])
        self.assertEqual(self.db.execute("SELECT count(*) FROM heartbeat").fetchone()[0], 4)
        self.assertFalse(self.db.execute("SELECT 1 FROM days").fetchone())
        self.assertIsNone(store.meta(self.db, "settled"))
        self.assertEqual(insights.equity_month(self.db, "2026-12"), [])

    def test_historical_outliers_nulls_and_gaps_are_read_only(self):
        rows = [(539, 0), (540, 110), (541, None), (570, 111), (735, 97),
                (900, 105), (901, 99999), (1439, 1)]
        self.db.executemany("INSERT INTO curve VALUES(?,?,?)", [(DAY,m,v) for m,v in rows])
        self.db.execute("INSERT INTO days(day,equity) VALUES(?,?)", (DAY, 120))
        self.db.execute("PRAGMA query_only=ON")
        expected = [(540, 110), (570, 111), (735, 97), (900, 105)]
        for full in (True, False):
            result = store.report_curve(self.db, DAY, full=full)
            self.assertEqual(list(map(tuple, result)), expected)
        with patch.object(clock, "clock", return_value=START + timedelta(hours=16)):
            report = self.a.read_snapshot(self.db, {}, overview=True)
        self.assertEqual(list(map(tuple, report["curve"])), expected)
        self.assertEqual(self.curve(), rows)

    def test_month_open_high_low_close_from_observed_minutes(self):
        # 故意乱序写入。周末仅有旧曲线，无日结。无有效点的日期不能补造 K 线。
        for day, equity, points in [
            ("2026-11-30", 99, [(900, 99)]),
            ("2026-12-18", 999, [(900, 103), (570, 114), (540, 100), (711, 92),
                                 (700, None), (539, 0), (901, 1200)]),
            ("2026-12-19", None, [(580, 666)]),
            (DAY, 300, [(899, 298), (545, 290)]),
            ("2026-12-22", 222, [(901, 220), (540, None)]),
            ("2026-12-23", None, [(600, 201)]),
            ("2027-01-04", 125, [(540, 125)])]:
            if day != "2026-12-19":
                self.db.execute("INSERT INTO days(day,equity) VALUES(?,?)", (day, equity))
            self.db.executemany("INSERT INTO curve VALUES(?,?,?)", [(day,m,p) for m,p in points])
        self.db.execute("PRAGMA query_only=ON")
        self.assertEqual(insights.equity_month(self.db, "2026-12"), [
            dict(day="2026-12-18", first=540, last=900, open=100, high=114, low=92, close=103, count=4),
            dict(day=DAY, first=545, last=899, open=290, high=298, low=290, close=298, count=2)])
        self.assertFalse(insights.equity_month(self.db, "2026-10"))
        for invalid in ("2026-13", "2026-1", "2026-12-21"):
            with self.assertRaises(ValueError):
                insights.equity_month(self.db, invalid)
