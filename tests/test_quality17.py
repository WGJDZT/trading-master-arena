"""交易质量、同票复买与持仓参考价。仅使用内存账本及临时版本快照。"""
import json
import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from arena import clock, insights, store
from arena.account import Fill
from arena.config import INITIAL_CENTS


DAYS = [f"2026-12-{i:02}" for i in (7,8,9,10,11,14,15,16,17,18,21)]
TODAY = DAYS[-1]
CODE = "513260"


class TestQuality17(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = patch.object(insights, "ROOT", Path(tmp.name))
        folder.start()
        self.addCleanup(folder.stop)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(store.SCHEMA)
        self.seq = 0

    def settle(self, day, delta):
        self.db.execute("INSERT INTO days(day,equity,pnl) VALUES(?,?,?)",
                        (day, INITIAL_CENTS + delta, 999999))  # 旧库 pnl 不可信

    def fill(self, side, second, amount=10000, *, qty=100, code=CODE, day=TODAY, reason="测试"):
        self.seq += 1
        ts = int(datetime.fromisoformat(day+"T10:00").replace(tzinfo=clock.CN).timestamp()) + second
        store.write_fill(self.db, Fill(self.seq, ts, day, code, code, side, amount*10//qty, qty,
                         amount, 2, int(side == "卖出"), 1, 9999, 0, reason, "测试"))
        return ts

    def quality(self, cache=None):
        return insights.quality(self.db, "test", [], cache=cache, seq=self.seq)

    def test_broken_legacy_trade_does_not_swallow_next_valid_pair(self):
        self.settle(TODAY, 93)
        self.fill("买入", 0)
        self.db.execute("UPDATE fills SET fee=NULL")
        self.fill("买入", 1)
        self.fill("卖出", 2, 10100)
        q, _ = self.quality()
        self.assertEqual(q["windows"][0]["net"], 93)
        self.assertEqual(q["recent"][0]["buy_id"], 2)

    def test_partial_exits_rebuy_costs_and_120_second_boundary(self):
        self.settle(DAYS[-2], -20)
        self.settle(TODAY, -30)
        self.fill("买入", 0, 20000, qty=200)
        self.fill("卖出", 10, 11000)
        self.fill("买入", 20, 11000)
        self.fill("卖出", 30, 20500, qty=200)
        self.fill("买入", 149)
        self.fill("卖出", 159, 10003)
        self.fill("买入", 279)
        self.fill("卖出", 289, 9900)
        self.fill("买入", 300, code="513500")  # 未平仓不进样本
        self.db.execute("PRAGMA query_only=ON")
        q, _ = self.quality()
        stats = q["windows"][0]
        self.assertEqual((stats["count"], stats["wins"], stats["win"]), (3, 1, 33.3))
        self.assertEqual([stats[k] for k in ("gross","fee","stamp","impact","net")],
                         [403, 16, 4, 8, 375])
        self.assertEqual([r["pnl"] for r in q["recent"]], [-107, -4, 486])
        self.assertEqual([r["gap"] for r in q["recent"]], [120, 119, None])
        self.assertEqual((q["rapid"]["count"], q["repeated"]["count"]), (1,2))
        self.assertEqual((q["symbols"][0]["repeat_net"], q["loss_net"]), (-111, -111))
        self.assertEqual((q["friction"], q["adverse"], q["losses"]), (1,1,2))
        self.assertEqual((q["streak"], q["day_streak"], q["calendar"][-1]["pnl"]), (2,2,-10))

    def test_windows_and_cache_follow_settlements_and_new_fills(self):
        empty, _ = self.quality()
        self.assertIsNone(empty["windows"][0]["win"])
        for i,day in enumerate(DAYS):
            self.settle(day, i * 100)
            self.fill("买入", 1, day=day)
            self.fill("卖出", 2, 10100, day=day)
        q, cache = self.quality()
        self.assertEqual([w["count"] for w in q["windows"]], [3,5,10])
        self.assertEqual(q["repeated"]["count"], 0)
        self.assertIsNone(q["windows"][0]["ratio"])
        with patch.object(insights, "_closed", side_effect=AssertionError("重复扫描")):
            self.assertEqual(self.quality(cache)[0], q)
        self.fill("买入", 102, code="513500")
        self.fill("卖出", 108, 9990, code="513500")
        fresh, _ = self.quality(cache)
        self.assertEqual([w["count"] for w in fresh["windows"]], [4,6,11])
        self.assertEqual([s["code"] for s in fresh["symbols"]], ["513500", CODE])

    def test_change_window_excludes_adjustment_day_from_after(self):
        for i,day in enumerate(DAYS):
            self.settle(day, i*i)
        for i in (4, 5, 6):
            path = insights.ROOT / "账本备份" / DAYS[i] / "versions.json"
            path.parent.mkdir(parents=True)
            snapshot = {"version":"v1", "params":{"stop_bp":i}}
            if i == 6:
                del snapshot["version"]  # 残缺快照不能误报一次新的调参
            path.write_text(json.dumps({"agents":{"test":snapshot}}), encoding="utf8")
        row, = self.quality()[0]["changes"]
        self.assertEqual(row["day"], DAYS[5])
        self.assertIn("stop_bp", row["action"])
        self.assertEqual((row["before"]["pnl"], row["after"]["pnl"]), (25-4, 64-25))

    def test_plans_match_first_buy_and_strategy_rounding(self):
        ts = self.fill("买入", 0, reason="初次建仓")
        self.fill("买入", 0, reason="同秒补仓")
        self.fill("买入", 0, code="513500", reason="另一只")
        self.db.execute("PRAGMA query_only=ON")
        positions = [dict(code=c, buy_ts=ts, cost=10001) for c in (CODE,"513500","513600")]
        insights.plans(self.db, positions, "trend_t", dict(trend_bp=300, stop_bp=180))
        self.assertEqual([p["plan"]["reason"] for p in positions], ["初次建仓","另一只",""])
        plan = positions[0]["plan"]
        self.assertEqual((plan["label"], plan["target"], plan["stop"]), ("减仓参考", 10302, 9820))
        insights.plans(self.db, positions, "low_dig", dict(target_bp=600, stop_bp=250))
        self.assertEqual(positions[0]["plan"]["target"], 10601)
        insights.plans(self.db, positions, "dragon_board", dict(stop_bp=-500))
        self.assertIsNone(positions[0]["plan"]["target"])
        self.assertEqual(positions[0]["plan"]["stop"], 9500)

    def test_etf_bid_stop_agrees_with_integer_basis_points(self):
        pos = dict(code=CODE, buy_ts=1, cost=1730)
        insights.plans(self.db, [pos], "etf_hft", dict(profit_bp=45, stop_bp=35))
        plan = pos["plan"]
        self.assertEqual((plan["label"], plan["target"]), ("买一止盈", 1738))
        def gain(bid):
            return (bid - pos["cost"]) * 10000 // pos["cost"]
        self.assertLessEqual(gain(plan["stop"]), -35)
        self.assertGreater(gain(plan["stop"] + 1), -35)
