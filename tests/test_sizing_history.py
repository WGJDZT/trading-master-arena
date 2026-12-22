"""只用内存数据库验证开仓样本、看板口径及增量读取。"""
import sqlite3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from arena import reporting, store
from arena.account import Account, Fill
from arena.config import INITIAL_CENTS


class SizingHistoryTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(store.SCHEMA)
        self.acct = Account(day="2026-12-21")
        self.cache = reporting.Reader()

    def fill(self, code, side, amount, qty=100, fee=0, stamp=0, impact=0, pnl=None):
        self.acct.seq += 1
        n = self.acct.seq
        store.write_fill(self.db, Fill(
            n, n, self.acct.day, code, code, side, amount * 10 // qty, qty, amount,
            fee, stamp, impact, pnl, 0, "测试", "test"))

    def history(self):
        return reporting.sizing_history(self.db, cache=self.cache, seq=self.acct.seq)

    def dashboard(self):
        return self.cache.read(self.db, self.acct, INITIAL_CENTS, self.acct.day, [],
                               records=True, overview=True)

    def test_net_cash_flows_partial_sale_and_repurchase(self):
        empty = {"wins": 0, "trades": 0, "symbols": {}}
        self.assertEqual(self.history(), empty)
        self.fill("A", "买入", 30000, qty=300, fee=10, impact=3)
        self.fill("A", "卖出", 11000, fee=10, stamp=10, pnl=990)
        self.assertEqual(self.history(), empty)
        self.fill("A", "买入", 10000, fee=10, impact=3)
        self.fill("B", "买入", 10000)
        self.fill("B", "卖出", 10001)
        first = self.history()
        self.assertEqual(first["symbols"], {"B": {"wins": 1, "trades": 1}})
        # A 毛利 50 分，全部费用合计 66 分。即使原始流水写成盈利，也应计负。
        self.fill("A", "卖出", 29050, qty=300, fee=10, stamp=10, pnl=200)
        self.fill("B", "买入", 10000)
        self.fill("B", "卖出", 10000)
        self.db.execute("PRAGMA query_only=ON")
        expected = {"wins": 1, "trades": 3,
                    "symbols": {"A": {"wins": 0, "trades": 1}, "B": {"wins": 1, "trades": 2}}}
        self.assertEqual(self.history(), expected)
        self.assertEqual(reporting.sizing_history(self.db), expected)
        report = self.dashboard()
        self.assertEqual(report["sizing_history"], expected)
        self.assertEqual(report["round_trips"][1]["pnl"], -16)
        self.assertEqual(report["performance"]["wins"], 1)
        self.assertEqual(report["performance"]["trades"], 3)
        self.assertEqual(first["trades"], 1)
        report["sizing_history"]["symbols"]["A"]["wins"] = 100
        self.assertEqual(self.history(), expected)

    def test_last_fifty_closures_grouped_by_symbol_not_fills_or_entry_order(self):
        self.fill("old", "买入", 10000)
        self.fill("discard", "买入", 10000)
        self.fill("discard", "卖出", 11000)
        for i in range(49):
            self.fill("middle", "买入", 10000)
            self.fill("middle", "卖出", 9900 if i % 2 else 10100)
        self.assertEqual(self.history()["wins"], 26)
        self.fill("old", "卖出", 9000)
        for i in range(80):
            self.fill("open", "买入", 10000)
        expected = {"wins": 25, "trades": 50,
                    "symbols": {"middle": {"wins": 25, "trades": 49}, "old": {"wins": 0, "trades": 1}}}
        self.assertEqual(self.history(), expected)
        self.assertEqual(reporting.sizing_history(self.db), expected)
        report = self.dashboard()
        self.assertEqual(report["sizing_history"], expected)
        self.assertEqual(report["performance"]["trades"], 51)
        self.assertEqual(report["performance"]["wins"], 26)
        self.assertEqual(len(report["round_trips"]), 20)
        self.assertEqual(len(report["fills"]), 60)
        self.assertEqual(len(report["_recent_fills"]), 40)

    def test_unmatched_or_incomplete_rows_do_not_count(self):
        self.fill("missing", "卖出", 20000, pnl=10000)
        self.fill("broken", "买入", 10000)
        self.fill("broken", "卖出", 20000, pnl=10000)
        self.db.execute("UPDATE fills SET fee=NULL WHERE id=2")
        self.fill("oversell", "买入", 10000)
        self.fill("oversell", "卖出", 30000, qty=200)
        self.assertEqual(self.history(), {"wins": 0, "trades": 0, "symbols": {}})

    def test_only_new_fills_are_read_and_rollback_resets_cache(self):
        self.fill("X", "买入", 10000)
        self.db.commit()
        sql = []
        self.db.set_trace_callback(sql.append)
        self.assertEqual(self.history()["trades"], 0)
        self.assertEqual(self.dashboard()["sizing_history"]["trades"], 0)
        self.fill("X", "卖出", 11000)
        self.assertEqual(self.history()["wins"], 1)
        self.assertEqual(self.history()["wins"], 1)
        reads = [q for q in sql if "FROM fills" in q]
        self.assertEqual(len(reads), 2)
        # 不同 SQLite 版本的 trace 可能保留占位符，也可能展开参数值。
        self.assertRegex(reads[1], r"WHERE id > (?:1|\?) ORDER BY id")
        self.db.rollback()
        self.acct.seq = 1
        self.assertEqual(self.history()["trades"], 0)
        self.fill("X", "卖出", 9000)
        self.assertEqual(self.history(), reporting.sizing_history(self.db))
        self.assertEqual(self.dashboard()["performance"]["losses"], 1)


if __name__ == "__main__":
    unittest.main()
