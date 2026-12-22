"""成交点、跨页成本及可选日线。仅使用临时数据库。"""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from arena import clock, databank, reporting, store, trade_points
from arena.account import Fill


class TestTradePoints(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.path = root / "paper.sqlite3"
        self.master = SimpleNamespace(agents=[
            SimpleNamespace(spec=SimpleNamespace(id="first"), db_path=self.path)])
        bars = patch.object(databank, "DB", root / "bars.sqlite3")
        bars.start()
        self.addCleanup(bars.stop)
        self.db = store.connect(self.path)
        self.addCleanup(self.db.close)
        self.seq = 0
        self.date = datetime(2026, 12, 21, 9, 37, tzinfo=clock.CN)

    def fill(self, code="002268", side="买入", qty=100, amount=10000, name="测试", day=None):
        self.seq += 1
        store.write_fill(self.db, Fill(
            self.seq, int(self.date.timestamp()), day or self.date.date().isoformat(),
            code, name, side, amount * 10 // qty, qty, amount,
            5, 10 if side == "卖出" else 0, 1, 123 if side == "卖出" else None,
            1000000, "成交原因", "测试策略"))
        store.put(self.db, "account", {"seq": self.seq})

    def read(self, code="", before=0):
        self.db.commit()
        return trade_points.read(self.master, "first", code, before)

    def test_empty_unknown_and_bad_cursor(self):
        self.assertEqual(self.read(), dict(id="first", fill_seq=0, symbols=[], code="",
                                          name="", fills=[], has_more=False, bars=[], bars_asof=0))
        self.assertRaises(KeyError, trade_points.read, self.master, "other")
        self.assertRaises(ValueError, self.read, "002268")
        self.fill()
        self.assertRaises(ValueError, self.read, "002268' OR 1=1")
        self.assertRaises(ValueError, self.read, "", -1)
        self.assertRaises(ValueError, self.read, "", 2.5)

    def test_symbols_partial_sales_and_incremental_read(self):
        self.fill(qty=300, amount=30000)
        self.fill("600410")
        self.assertEqual(self.read()["code"], "600410")
        self.fill(side="卖出", amount=12000, name="改名")
        result = self.read()
        self.assertEqual(result["symbols"], [
            dict(code="002268", name="改名", count=2),
            dict(code="600410", name="测试", count=1)])
        self.assertEqual(result["fills"][-1]["pnl"], 12000 - 16 - 10002)
        self.assertEqual(result["fills"][-1]["pnl_raw"], 123)
        result["fills"][0]["qty"] = 0
        self.fill(amount=11000)
        self.fill(side="卖出", qty=300, amount=30000)
        self.assertEqual(self.read()["fills"],
                         [f for f in reporting.all_fills(self.db) if f["code"] == "002268"])
        self.assertEqual(self.read("600410")["fill_seq"], 5)
        self.assertEqual(self.db.execute("SELECT pnl FROM fills WHERE id=3").fetchone()[0], 123)
        with patch.object(reporting, "_Executions", side_effect=AssertionError("重复重放")):
            self.assertEqual(len(self.read()["fills"]), 4)

    def test_page_boundary_includes_buying_cost_and_excludes_later_bars(self):
        self.fill(day="2026-12-18")
        self.fill("600410")
        self.fill(side="卖出", amount=11000)
        for _ in range(199):
            self.fill()
        self.make_bars(self.date)
        page = self.read()
        self.assertEqual(len(page["fills"]), 200)
        self.assertTrue(page["has_more"])
        first = page["fills"][0]
        self.assertEqual((first["id"], first["pnl"]), (3, 978))
        older = self.read(before=first["id"])
        self.assertEqual([f["id"] for f in older["fills"]], [1])
        self.assertEqual(older["bars"][-1]["day"], "2026-12-18")
        self.assertFalse(older["has_more"])
        self.assertEqual(self.read(before=1)["fills"], [])
        self.assertFalse(self.read(before=202)["has_more"])

    def make_bars(self, stamp):
        with closing(databank.connect(read_only=False)) as db, db:
            db.executemany("INSERT INTO bars VALUES(?,?,?,?,?,?,?)", [
                ((self.date.date() - timedelta(days=i)).isoformat(), "002268",
                 1000, 1100, 1200, 900, 1234) for i in range(-1, 70)])
            store.put(db, "refresh", dict(day="2026-12-21", updated=int(stamp.timestamp())))

    def test_bars_asof_and_partial(self):
        self.fill()
        self.make_bars(self.date)
        page = self.read()
        days = [r["day"] for r in page["bars"]]
        self.assertEqual((len(days), days), (60, sorted(days)))
        self.assertEqual(page["bars_asof"], int(self.date.timestamp()))
        self.assertEqual(page["bars"][-1], dict(day="2026-12-21", open=1000, high=1200,
                                                low=900, close=1100, partial=True))
        self.assertFalse(page["bars"][-2]["partial"])
        for updated, partial in [(0, True), (int(self.date.replace(hour=15).timestamp()), False)]:
            with closing(databank.connect(read_only=False)) as db, db:
                store.put(db, "refresh", dict(day="2026-12-21", updated=updated))
            self.assertIs(self.read()["bars"][-1]["partial"], partial)

    def test_daily_db_missing_or_busy_still_serves_fills(self):
        self.fill()
        self.assertEqual(self.read()["bars"], [])
        self.assertFalse(databank.DB.exists())
        with patch.object(databank, "connect", side_effect=sqlite3.OperationalError("busy")):
            result = self.read()
        self.assertEqual((result["bars"], result["bars_asof"]), ([], 0))
        self.assertEqual(len(result["fills"]), 1)


if __name__ == "__main__":
    unittest.main()
