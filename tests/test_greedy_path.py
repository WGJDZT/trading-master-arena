"""仅在临时目录中创建合成账本和分钟归档。"""
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import call, patch

from arena import clock, config, greedy_book, greedy_path, market, minute_archive, store


class GreedyPathTests(unittest.TestCase):
    code = "600001"
    start = datetime(2025, 4, 7, 10, 0, 17, tzinfo=clock.CN)

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for item in (patch.object(config, "DATA", root),
                     patch.object(minute_archive, "DB", root / "minutes.sqlite3"),
                     patch("socket.socket.connect", side_effect=AssertionError("不得联网"))):
            item.start()
            self.addCleanup(item.stop)
        self.path = root / "greedy.sqlite3"

    def book(self):
        self.db = store.connect(self.path)
        self.addCleanup(self.db.close)
        self.account, self.info, *_ = greedy_book.restore(self.db)

    def fill(self, now):
        a = self.account
        a.roll_day(now.date().isoformat(), {})
        q = market.Quote(self.code, int(now.timestamp()), "测试", 10000, 10000, 10000,
                         11000, 9000, 10000, 10000, 1000, 1000, 10000, 100000)
        if not a.positions:
            self.info["entry"] = dict(principal=a.cash, source=dict(id="test"),
                                      pick=dict(agent_id="test", code=self.code))
            f = a.buy(now, q, "样本买入", "测试")
        else:
            f = a.sell(now, q, "样本卖出")
            net = a.cash - self.info["entry"]["principal"]
            a.realized += net - f.pnl
            f.pnl = net
            self.info["entry"] = None
        greedy_book.commit(self.db, a, self.info, f)
        return f

    def archive(self, days, points):
        day = (self.start + timedelta(days=days)).date().isoformat()
        minute_archive.save_history(dict(day=day, code=self.code, points=points))

    def test_exact_round_and_only_archived_minutes_with_buy_fees(self):
        self.book()
        buy = self.fill(self.start)
        sell = self.fill(self.start + timedelta(days=2))
        self.fill(self.start + timedelta(days=2, seconds=15))
        self.archive(-1, [[600, 10200]])
        self.archive(0, [[599, 9700], [600, 9800], [601, 10000], [604, 10100]])
        self.archive(2, [[599, 9900], [600, 10200], [601, 10300]])
        self.archive(3, [[570, 10400]])
        first = int(self.start.replace(second=0).timestamp())
        with patch.object(minute_archive, "load", wraps=minute_archive.load) as load:
            result = greedy_path.read(buy.id)
            self.assertEqual(load.call_args_list, [call(self.code, buy.day), call(self.code, sell.day)])
        # 900 股同价仍亏买入费用 590 分，按截断后的每股成本反算会少计 50 分。
        self.assertEqual(result, dict(id=buy.id, code=self.code, buy_ts=buy.ts, sell_ts=sell.ts,
                                     points=[[first + 60, -590], [first + 240, 8410],
                                             [first + 2 * 86400 - 60, -9590]]))

    def test_open_position_omits_current_minute_and_future_quotes(self):
        self.book()
        buy = self.fill(self.start.replace(second=0))
        self.assertEqual(greedy_path.read(buy.id)["points"], [])
        self.assertFalse(minute_archive.DB.exists())
        self.archive(0, [[600, 9800], [601, 10000], [602, 10100], [603, 10300]])
        self.archive(1, [[600, 10400]])
        now = self.start + timedelta(minutes=2)
        with patch.object(clock, "clock", return_value=now):
            result = greedy_path.read(buy.id)
        self.assertIsNone(result["sell_ts"])
        self.assertEqual(result["points"], [[buy.ts + 60, -590]])
        self.fill(self.start + timedelta(days=1))
        result = greedy_path.read(buy.id)
        self.assertIsNotNone(result["sell_ts"])
        self.assertEqual(len(result["points"]), 3)

    def test_missing_book_unknown_id_or_sell_never_reads_quotes(self):
        with patch.object(minute_archive, "available_days") as days:
            with self.assertRaises(KeyError):
                greedy_path.read(1)
            self.assertFalse(self.path.exists())
            self.book()
            self.fill(self.start)
            self.fill(self.start + timedelta(days=1))
            for key in (-1, 0, 2, 3, True, "1"):
                with self.subTest(key=key), self.assertRaises(KeyError):
                    greedy_path.read(key)
            days.assert_not_called()

    def test_rejects_invalid_cash_before_reading_minutes(self):
        self.book()
        self.fill(self.start)
        with self.db:
            self.db.execute("UPDATE fills SET cash=cash+1")
        with patch.object(minute_archive, "available_days") as days, self.assertRaises(ValueError):
            greedy_path.read(1)
        days.assert_not_called()
