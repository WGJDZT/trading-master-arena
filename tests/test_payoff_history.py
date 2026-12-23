"""用合成流水核对贪心模拟专属的已平仓净收益率窗口。"""
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from arena import clock, greedy, replays, reporting, store
from arena.account import Fill


class PayoffHistoryTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(store.SCHEMA)
        self.seq = 0
        self.reader = reporting.Reader(track_payoffs=True)

    def fill(self, code, side, amount, qty=100, *, fee=0, stamp=0, impact=0, reason="样本",
             day="2000-01-04"):
        self.seq += 1
        store.write_fill(self.db, Fill(
            self.seq, self.seq, day, code, code, side, amount * 10 // qty,
            qty, amount, fee, stamp, impact, 0, 0, reason, "test"))

    def history(self):
        return reporting.sizing_history(self.db, cache=self.reader, seq=self.seq)

    def test_net_cash_flows_and_first_open_band(self):
        self.fill("A", "买入", 20000, 200, fee=10, impact=2, reason="开仓 · 开仓强度 70/100")
        self.fill("A", "卖出", 11000, fee=10, stamp=11, impact=2)
        first = self.history()
        self.assertEqual(first["payoffs"], ())
        self.fill("A", "买入", 9000, fee=10, impact=1, reason="回补 · 开仓强度 21/100")
        self.fill("B", "买入", 10000)
        self.fill("B", "卖出", 9900)
        second = self.history()
        self.fill("A", "卖出", 21000, 200, fee=10, stamp=21, impact=3)
        self.fill("C", "买入", 5000, reason="开仓 · 开仓强度 40/100")
        self.fill("C", "卖出", 5000)
        self.db.execute("PRAGMA query_only=ON")
        current = self.history()
        self.assertEqual(first["payoffs"], ())
        self.assertEqual(second["payoffs"], (("B", "", -100.0, 1),))
        invested = 20000 + 12 + 9000 + 11
        net = 11000 - 23 + 21000 - 34 - invested
        self.assertEqual(current.pop("payoffs"), (
            ("B", "", -100.0, 1), ("A", "强", net * 10000 / invested, 1), ("C", "中", 0.0, 1)))
        self.assertEqual(current, reporting.sizing_history(self.db))
        self.assertEqual(current["wins"], 1)

    def test_first_buy_to_last_sell_excludes_weekends_and_known_closures(self):
        self.fill("A", "买入", 20000, 200, day="2026-09-24")
        self.fill("A", "卖出", 11000, day="2026-09-28")
        self.assertEqual(self.history()["payoffs"], ())
        self.fill("A", "买入", 9000, day="2026-09-29")
        self.fill("B", "买入", 10000, day="2026-10-09")
        self.fill("A", "卖出", 21000, 200, day="2026-10-12")
        self.fill("B", "卖出", 10000, day="2026-10-12")
        with patch.object(clock, "calendar_day", side_effect=AssertionError("禁止联网")), \
                patch.object(clock, "cached_calendar_day", return_value=(None, "")), \
                patch("pathlib.Path.is_file", return_value=False), \
                patch.object(replays, "is_workday", wraps=replays.is_workday) as lookup:
            normal = reporting.sizing_history(self.db)
            lookup.assert_not_called()
            result = self.history()
            # 9 月 28 至 30 日，10 月 8、9、12 日。第二只只跨周末。
            self.assertEqual([t[3] for t in result.pop("payoffs")], [6, 1])
            self.assertEqual(normal, result)
            self.assertEqual(len({call.args[0] for call in lookup.call_args_list}), lookup.call_count)

    def test_cached_closure_and_unknown_weekdays(self):
        self.fill("A", "买入", 10000, day="2027-01-04")
        self.fill("A", "卖出", 10100, day="2027-01-07")
        self.fill("B", "买入", 10000, day="2027-01-07")
        self.fill("B", "卖出", 10500, day="2027-01-06")
        with patch.dict(clock._CAL_CACHE, {"2027-01-05": (False, "测试休市")}, clear=True), \
                patch("pathlib.Path.is_file", return_value=False):
            self.assertEqual(self.history()["payoffs"], (("A", "", 100.0, 2),))

    def test_window_follows_last_fifty_closures(self):
        self.fill("first", "买入", 10000, reason="开仓 · 开仓强度 39/100")
        for i in range(50):
            self.fill(str(i), "买入", 10000)
            self.fill(str(i), "卖出", 10000 + i)
        previous = self.history()
        self.fill("first", "卖出", 9500)
        self.fill("open", "买入", 10000)
        samples = self.history()["payoffs"]
        self.assertEqual(len(samples), 50)
        self.assertEqual(previous["payoffs"][0], ("0", "", 0.0, 1))
        self.assertEqual(samples[:-1], previous["payoffs"][1:])
        self.assertEqual(samples[-1], ("first", "弱", -500.0, 1))

    def test_unusable_inputs_and_rollback(self):
        self.fill("no_entry", "卖出", 5000)
        self.fill("excess", "买入", 5000)
        self.fill("excess", "卖出", 11000, 200)
        self.fill("invalid", "买入", 0)
        self.fill("invalid", "卖出", 10000)
        self.fill("A", "买入", 10000)
        self.db.commit()
        self.assertEqual(self.history()["payoffs"], ())
        self.fill("A", "卖出", 11000)
        self.assertEqual(self.history()["payoffs"], (("A", "", 1000.0, 1),))
        self.db.rollback()
        self.seq -= 1
        self.assertEqual(self.history()["payoffs"], ())
        self.fill("A", "卖出", 9900)
        self.assertEqual(self.history()["payoffs"], (("A", "", -100.0, 1),))

    def test_greedy_uses_one_incremental_read_and_its_own_cache(self):
        sim = SimpleNamespace(histories={})
        agent = SimpleNamespace(spec=SimpleNamespace(id="sample"), db_path="sample",
                                account=SimpleNamespace(seq=0))
        queries = []

        def snapshot(path, *, read_only):
            self.assertTrue(read_only)
            self.db.commit()
            db = sqlite3.connect(":memory:")
            db.row_factory = sqlite3.Row
            self.db.backup(db)
            db.execute("PRAGMA query_only=ON")
            db.set_trace_callback(queries.append)
            return db

        with patch.object(store, "connect", side_effect=snapshot) as connect:
            self.fill("A", "买入", 10000)
            agent.account.seq = self.seq
            self.assertEqual(greedy.Simulation._history(sim, agent)["payoffs"], ())
            self.fill("A", "卖出", 10200)
            agent.account.seq = self.seq
            result = greedy.Simulation._history(sim, agent)
            self.assertEqual(result["payoffs"], (("A", "", 200.0, 1),))
            self.assertIs(result, greedy.Simulation._history(sim, agent))
            self.assertEqual(connect.call_count, 2)
        reads = [q for q in queries if "SELECT * FROM fills" in q]
        self.assertEqual(len(reads), 2)
        self.assertRegex(reads[1], r"WHERE id > (?:1|\?) ORDER BY id")
        self.assertNotIn("payoffs", reporting.sizing_history(self.db, cache=reporting.Reader()))


if __name__ == "__main__":
    unittest.main()
