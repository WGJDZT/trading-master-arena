"""只读看板按实际权益、成交收支和历史峰值统计，禁止回写交易账户。"""
from __future__ import annotations

import sqlite3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from arena import reporting, store
from arena.account import Account, Fill
from arena.config import INITIAL_CENTS


TODAY = "2026-12-21"
FRIDAY = "2026-12-18"


class TestReporting(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(store.SCHEMA)
        self.acct = Account(day=TODAY)
        self.reader = reporting.Reader()

    def day(self, day, equity, base=INITIAL_CENTS, dd=0):
        self.db.execute("INSERT INTO days VALUES(?,?,?,?,?,?,?,?,?)",
                        (day, base, equity, equity - base, 0, 0, 0, 0, dd))

    def fill(self, side, qty, amount, fee=0, stamp=0, impact=0, pnl=None, code="ETF"):
        self.acct.seq += 1
        self.acct.day_count += 1
        self.acct.day_cost += fee + stamp + impact
        i = self.acct.seq
        store.write_fill(self.db, Fill(i, i, TODAY, code, code, side, amount * 10 // qty,
                                       qty, amount, fee, stamp, impact, pnl, 0, "测试", "test"))

    def read(self, equity=INITIAL_CENTS, curve=()):
        return self.reader.read(self.db, self.acct, equity, TODAY, curve, records=True, overview=True)

    def test_month_rollover_restart_and_live_marks(self):
        initial = INITIAL_CENTS
        self.day("2026-11-30", initial + 10000)
        self.day(FRIDAY, initial + 7000, base=initial - 20000)  # 旧版错误日初基准
        self.acct.base = initial + 5000
        # 盘中首分钟尚未写日结，最新权益仍需纳入月度统计。
        first = self.read(initial + 8000)
        self.assertEqual(first["months"], {"2026-11": 10000, "2026-12": -2000})
        self.assertEqual(first["day_pnl"], 1000)
        self.day(TODAY, initial + 8000, base=initial + 7000)
        self.db.execute("PRAGMA query_only=ON")
        latest = self.read(initial + 6000)
        self.assertEqual(latest["base"], initial + 7000)
        self.assertEqual(latest["day_pnl"], -1000)
        self.assertEqual(latest["day_pnl_settled"], 1000)
        self.assertEqual(latest["months"], {"2026-11": 10000, "2026-12": -4000})
        self.assertEqual(latest["performance"]["pnl"], 6000)
        today, friday, _ = latest["days"]
        self.assertEqual((today["pnl"], today["pnl_raw"]), (-1000, 1000))
        self.assertEqual((friday["pnl"], friday["pnl_raw"]), (-3000, 27000))
        self.assertEqual(friday["base"], initial + 10000)
        self.assertEqual(friday["base_raw"], initial - 20000)

    def test_rounding_can_reverse_winner_without_changing_ledger(self):
        self.day(TODAY, INITIAL_CENTS)
        self.fill("买入", 15900, 2974890, fee=500, impact=298)
        self.fill("卖出", 15900, 2976480, fee=500, impact=298, pnl=792)
        self.db.execute("PRAGMA query_only=ON")
        result = self.read(INITIAL_CENTS - 6)
        self.assertEqual(result["round_trips"][0]["pnl"], -6)
        self.assertEqual(result["performance"]["win_rate"], 0.0)
        self.assertEqual(result["days"][0]["loss"], 1)
        self.assertEqual(result["days"][0]["cost"], 1596)
        self.assertEqual(result["days"][0]["trades"], 2)
        self.assertEqual(result["fills"], reporting.recent_fills(self.db))
        self.assertEqual(result["_recent_fills"], result["fills"])
        self.assertEqual(result["fills"][::-1], reporting.all_fills(self.db))
        self.assertEqual(result["fills"][0]["pnl_raw"], 792)
        self.assertEqual(result["fills"][0]["pnl"], -6)
        self.assertEqual(self.db.execute("SELECT pnl FROM fills WHERE id=2").fetchone()[0], 792)

    def test_multiple_entries_and_partial_sales(self):
        self.fill("买入", 300, 30000, fee=11)
        self.fill("卖出", 100, 12000, fee=10, stamp=12)
        self.fill("买入", 100, 11000, fee=10)
        self.fill("卖出", 200, 22000, fee=10, stamp=22)
        self.assertEqual(self.read()["performance"]["trades"], 0)
        self.fill("卖出", 100, 10000, fee=10, stamp=10)
        self.fill("买入", 100, 11000)
        self.fill("卖出", 100, 10000)
        result = self.read()
        newest, first = result["round_trips"]
        self.assertEqual(first["qty"], 400)
        self.assertEqual(first["entry"], 1)
        self.assertEqual(first["exit"], 5)
        self.assertEqual(first["pnl"], 44000 - 41000 - 95)
        self.assertEqual(newest["pnl"], -1000)
        self.assertEqual(sum(f["pnl"] or 0 for f in result["fills"]), 1905)
        self.assertEqual(result["performance"]["trades"], 2)
        self.assertEqual(result["performance"]["win_rate"], 50.0)

    def test_unmatched_or_missing_data_does_not_fabricate_trades(self):
        self.fill("卖出", 100, 10000, pnl=500)
        self.fill("买入", 100, 10000)
        self.fill("卖出", 100, 11000, pnl=1000)
        self.db.execute("UPDATE fills SET fee=NULL WHERE id=2")
        result = self.read()
        self.assertEqual(result["performance"]["trades"], 0)
        self.assertEqual(result["fills"][0]["pnl_raw"], 1000)
        self.assertIsNone(result["fills"][0]["pnl"])

    def test_drawdown_across_restart_ignores_non_trading_curve(self):
        initial = INITIAL_CENTS
        self.day(FRIDAY, initial * 19 // 10)
        self.db.executemany("INSERT INTO curve VALUES(?,?,?)", [
            (FRIDAY, 500, initial * 10), (FRIDAY, 570, initial * 2),
            (FRIDAY, 900, initial * 19 // 10), ("2026-12-19", 590, 0)])
        self.assertEqual(self.read(initial * 19 // 10, [(570, 0)])["performance"]["max_dd_bp"], 500)
        self.day(TODAY, initial * 19 // 10)
        result = self.read(initial * 19 // 10, [(570, initial * 18 // 10), (901, 0)])
        self.assertEqual(result["performance"]["max_dd_bp"], 1000)
        self.assertEqual([d["max_dd_bp"] for d in result["days"]], [1000, 500])
        self.assertEqual(self.read(initial * 17 // 10)["performance"]["max_dd_bp"], 1500)
        self.acct.max_drawdown_bp = 2000
        self.assertEqual(self.read(initial * 17 // 10)["performance"]["max_dd_bp"], 2000)

    def test_caches_invalidate_on_new_fill_or_closed_day(self):
        self.day(FRIDAY, INITIAL_CENTS)
        self.fill("买入", 100, 10000)
        sql = []
        self.db.set_trace_callback(sql.append)
        first = self.read()
        first["fills"][0]["qty"] = 0
        second = self.read(INITIAL_CENTS + 100)
        self.assertEqual(second["fills"][0]["qty"], 100)
        self.assertEqual(second["day_pnl"], 100)
        self.assertEqual(sum("FROM fills" in q for q in sql), 1)
        self.assertEqual(sum("FROM curve" in q for q in sql), 1)
        self.fill("卖出", 100, 10100)
        self.assertEqual(self.read()["performance"]["wins"], 1)
        self.assertEqual(sum("FROM fills" in q for q in sql), 2)
        self.assertEqual(sum("FROM curve" in q for q in sql), 1)
        self.day(TODAY, INITIAL_CENTS + 100)
        self.reader.read(self.db, self.acct, INITIAL_CENTS + 100, "2026-12-22", [])
        self.assertEqual(sum("FROM curve" in q for q in sql), 2)

    def test_one_active_agent_can_supply_entire_recent_feed(self):
        for _ in range(35):
            self.fill("买入", 100, 10000)
            self.fill("卖出", 100, 10100)
        result = self.read()
        self.assertEqual(len(result["round_trips"]), 20)
        self.assertEqual(len(result["fills"]), 60)
        self.assertEqual(len(result["_recent_fills"]), 40)
        self.assertEqual(result["_recent_fills"], reporting.recent_fills(self.db, 40))
        self.assertEqual(result["performance"]["wins"], 35)


if __name__ == "__main__":
    unittest.main()
