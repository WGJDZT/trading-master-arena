"""独立模拟交易回顾。仅使用临时账本、合成行情和合成留样。"""
from dataclasses import asdict
from datetime import datetime, timedelta
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arena import clock, config, greedy_book, greedy_history as history, market, store


class GreedyHistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        change = patch.object(config, "DATA", self.root)
        change.start()
        self.addCleanup(change.stop)
        self.start = datetime(2025, 4, 11, 10, tzinfo=clock.CN)
        self.path = self.root / "greedy.sqlite3"
        self.code = "600001"

    def book(self):
        self.db = store.connect(self.path)
        self.addCleanup(self.db.close)
        self.account, self.info, *_ = greedy_book.restore(self.db)

    def quote(self, time, price):
        return market.Quote(self.code, int(time.timestamp()), "样本甲", price, 10000, 10000,
                            11000, 9000, price, price, 1000, 1000, 10000, 100000)

    def fill(self, offset, price):
        time = self.start + timedelta(days=offset)
        a = self.account
        a.roll_day(time.date().isoformat(), {})
        quote = self.quote(time, price)
        if not a.positions:
            pick = dict(code=self.code, agent_id="gap", agent="测试策略", temperature=45, score=50)
            self.info["entry"] = dict(principal=a.cash, source=dict(id="gap"), pick=pick)
            fill = a.buy(time, quote, "测试策略 · 测试买点", "测试")
        else:
            fill = a.sell(time, quote, "测试卖点")
            net = a.cash - self.info["entry"]["principal"]
            a.realized += net - fill.pnl
            fill.pnl = net
            self.info["entry"] = None
        a.mark({self.code: quote})
        greedy_book.commit(self.db, a, self.info, fill)
        return asdict(fill)

    def sample(self, buy):
        directory = self.root / "greedy_samples"
        directory.mkdir(exist_ok=True)
        path = directory / (buy["day"] + ".jsonl.gz")
        frame = dict(day=buy["day"], ts=buy["ts"], temperature=45, status="已买入",
                     fill={k: buy[k] for k in ("id", "ts", "side", "price", "code")},
                     ranked=[dict(code=f"60000{i}", agent_id="gap", daily_bp=100-i)
                             for i in range(1, 5)])
        return path, frame

    @staticmethod
    def append(path, frame):
        with gzip.open(path, "ab") as out:
            out.write((json.dumps(frame) + "\n").encode())

    def test_missing_and_uninitialized_database_never_created_or_seeded(self):
        self.assertEqual(history.read(), dict(seq=0, fills=[], entries={}, peak=None, max_dd_bp=None))
        self.assertFalse(self.path.exists())
        db = store.connect(self.path)
        self.addCleanup(db.close)
        with self.assertRaises(ValueError):
            history.read()
        self.assertFalse(db.execute("SELECT * FROM meta").fetchall())

    def test_no_samples_still_preserves_fees_cash_and_days_of_each_round(self):
        self.book()
        buy = self.fill(0, 10000)
        before = history.read()
        entry = before["entries"]["1"]
        self.assertIsNone(entry["days"])
        self.assertEqual((entry["pick"]["score"], entry["temperature"]), (50, 45))
        self.assertIsNone(entry["pick"]["daily_bp"])
        self.assertIsNone(entry["eligible"])
        self.assertEqual(buy["amount"] + buy["fee"] + buy["impact"] + buy["cash"], greedy_book.INITIAL)
        sell = self.fill(3, 10400)
        again = self.fill(4, 10300)
        result = history.read()
        self.assertEqual(result["fills"], [buy, sell, again])
        self.assertEqual(result["seq"], 3)
        self.assertEqual(sell["cash"] - greedy_book.INITIAL, sell["pnl"])
        self.assertEqual(result["entries"]["1"]["days"], 1)  # 周五买、周一卖
        self.assertIsNone(result["entries"]["1"]["pick"])
        self.assertIsNotNone(result["entries"]["3"]["pick"])

    def test_late_sample_and_restart_duplicates_do_not_replace_the_decision(self):
        self.book()
        buy = self.fill(0, 10000)
        self.fill(3, 10100)
        path, frame = self.sample(buy)
        stale = dict(frame, ts=frame["ts"] + 60, temperature=95)
        for bad in (stale, dict(frame, status="持仓"), dict(frame, fill=dict(frame["fill"], price=9000)),
                    dict(frame, ranked=frame["ranked"][1:])):
            self.append(path, bad)
        self.assertIsNone(history.read()["entries"]["1"]["pick"])
        with patch.object(gzip, "open", side_effect=AssertionError("unchanged file")):
            self.assertIsNone(history.read()["entries"]["1"]["pick"])
        self.append(path, frame)
        self.append(path, stale)
        entry = history.read()["entries"]["1"]
        self.assertEqual(entry["pick"]["daily_bp"], 99)
        self.assertEqual(entry["pick"]["agent"], "测试策略")
        self.assertEqual((entry["temperature"], entry["eligible"]), (45, 4))
        self.assertEqual([r["daily_bp"] for r in entry["alternatives"]], [98, 97])
        entry["pick"]["daily_bp"] = -1
        self.append(path, stale)
        with patch.object(gzip, "open", side_effect=AssertionError("already confirmed")):
            self.assertEqual(history.read()["entries"]["1"]["pick"]["daily_bp"], 99)

    def test_bad_sample_does_not_poison_the_ledger_or_prevent_late_recovery(self):
        self.book()
        buy = self.fill(0, 10000)
        path, frame = self.sample(buy)
        line = gzip.compress((json.dumps(frame) + "\n").encode())
        for bad in (b"bad", line[:9], gzip.compress(b'{"fill":error}\n')):
            path.write_bytes(bad)
            result = history.read()
            self.assertEqual(result["fills"], [buy])
            self.assertIsNone(result["entries"]["1"]["eligible"])
        path.write_bytes(line)
        self.assertEqual(history.read()["entries"]["1"]["eligible"], 4)

    def test_invalid_values_in_a_sample_cannot_break_response_encoding(self):
        self.book()
        buy = self.fill(0, 10000)
        path, frame = self.sample(buy)
        frame["ranked"][0].update(rate_bp=float("nan"), score=10**400)
        frame["ranked"][2] = None
        self.append(path, frame)
        result = history.read()
        json.dumps(result, allow_nan=False)
        entry = result["entries"]["1"]
        self.assertIsNone(entry["pick"]["rate_bp"])
        self.assertIsNone(entry["pick"]["score"])
        self.assertEqual(len(entry["alternatives"]), 1)

    def test_unverified_cash_flow_is_not_reported(self):
        self.book()
        self.fill(0, 10000)
        with self.db:
            self.db.execute("UPDATE fills SET amount=amount+1")
        with self.assertRaises(ValueError):
            history.read()

    def test_mark_changes_refresh_peak_and_drawdown_without_a_new_fill(self):
        self.book()
        self.fill(0, 10000)
        with patch.object(greedy_book, "restore", wraps=greedy_book.restore) as restore:
            first = history.read()
            self.assertEqual(history.read(), first)
            self.assertEqual(restore.call_count, 1)
            self.assertFalse(restore.call_args.kwargs["initialize"])
        for price in (10800, 9600):
            self.account.mark({self.code: self.quote(self.start, price)})
        greedy_book.commit(self.db, self.account, self.info, None)
        second = history.read()
        self.assertEqual(second["seq"], first["seq"])
        self.assertGreater(second["peak"], first["peak"])
        self.assertGreater(second["max_dd_bp"], first["max_dd_bp"])
        self.assertEqual(second["max_dd_bp"], self.account.max_drawdown_bp)

    def test_history_is_not_limited_to_twenty_fills(self):
        self.book()
        fills = [self.fill(i, 10000) for i in range(23)]
        result = history.read()
        self.assertEqual(result["fills"], fills)
        self.assertEqual(len(result["entries"]), 12)
        self.assertEqual(result["seq"], 23)
        self.assertIsNone(result["entries"]["23"]["days"])
