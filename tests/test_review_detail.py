"""按日复盘只用临时账本。成交、日结、原笔记与心跳分开造数，避免用实现验证自身。"""
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace

from arena import clock, review_detail, store
from arena.config import INITIAL_CENTS


FIRST, NEXT, LAST = "2026-12-18", "2026-12-21", "2026-12-22"


def stamp(day, minute):
    return clock.day_bounds(date.fromisoformat(day))[0] + minute * 60


class ReviewDetailTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "test.sqlite3"
        self.db = store.connect(path)
        self.addCleanup(self.db.close)
        pool = store.ReportPool()
        pool.enable(True)
        self.addCleanup(pool.enable, False)
        agent = SimpleNamespace(spec=SimpleNamespace(id="test", name="样本"),
                                report_pool=pool, db_path=path)
        self.master = SimpleNamespace(agents=[agent])
        self.cash = INITIAL_CENTS
        self.db.execute("INSERT INTO meta VALUES ('account','不是历史账户，不能读取')")

    def fill(self, day, side, qty, amount, fee=0, stamp_tax=0, impact=0,
             code="600001", reason="信号"):
        self.cash += (-amount if side == "买入" else amount) - fee - stamp_tax - impact
        self.db.execute("""INSERT INTO fills
            (ts,day,code,name,side,price,qty,amount,fee,stamp,impact,pnl,cash,reason)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (stamp(day, 600), day, code, "标的" + code, side, amount * 10 // qty,
             qty, amount, fee, stamp_tax, impact, 792, self.cash, reason))

    def settle(self, day, equity):
        # 旧版会在盘中重置基数和笔数。以相邻收盘、逐笔流水为准。
        self.db.execute("INSERT INTO days VALUES(?,?,?,0,0,0,0,0,0)", (day, equity, equity))
        store.save_review(self.db, dict(ts=stamp(day, 910), agent_id="test", day=day,
            wins=1, losses=0, win_rate=100., pnl=123456, max_dd_bp=0, summary="旧笔记",
            tuning="胜率 100.0% → 调整过参数", report=f"# 样本 {day}\n- 策略　历史版本\n旧统计"))
        self.db.commit()

    def read(self, day):
        self.db.commit()
        result = review_detail.read(self.master, "test", day)
        json.dumps(result, allow_nan=False)
        self.assertTrue(result["verified"], result["warnings"])
        self.assertEqual(result["end"], result["cash"] + result["mark"])
        self.assertEqual(result["pnl"], result["realized"] + result["change"])
        self.assertEqual(result["pnl"], result["end"] - result["prev"])
        self.assertEqual(result["closed"]["net"], sum(s["net"] for s in result["symbols"]))
        self.assertEqual(result["closed"]["net"], sum(s["net"] for s in result["reason_groups"]))
        return result

    def test_overnight_loss_and_profitable_rotation_have_different_bases(self):
        self.fill(FIRST, "买入", 78100, 29990400, 3000, 0, 3000)
        self.settle(FIRST, 29056800)
        self.fill(NEXT, "卖出", 78100, 29287500, 2929, 29288, 2929, reason="趋势止损")
        self.fill(NEXT, "买入", 10000, 29217000, 5000, 0, 2926, code="600002")
        self.settle(NEXT, 29753228)
        before = list(self.db.iterdump())
        current = self.read(NEXT)
        self.assertEqual(current["prev_day"], FIRST)
        self.assertEqual(current["attribution"], "rotation")
        self.assertEqual((current["prior"], current["realized"], current["unreal"]),
                         (-943200, -744046, 497274))
        self.assertEqual(current["pnl"], 696428)
        self.assertEqual(current["acc"], -246772)
        self.assertEqual(current["cost"], 43072)
        self.assertEqual(current["closed"], dict(count=1, wins=0, gross=-702900, net=-744046,
                                                 fee=5929, stamp=29288, impact=5929))
        self.assertEqual(current["reason"], "趋势止损")
        self.assertEqual(current["held"], ["标的600002"])
        self.assertEqual(current["single_day"], 0)
        first = self.read(FIRST)
        self.assertEqual(first["pnl"], -943200)
        self.assertEqual(first["held"], ["标的600001"])
        self.assertEqual(first["n"], 0)
        self.assertNotIn("趋势止损", first["report"])
        self.assertEqual(before, list(self.db.iterdump()))

    def test_partial_sales_additions_and_cross_day_round(self):
        self.fill(FIRST, "买入", 300, 300000, 3)
        self.fill(FIRST, "卖出", 100, 110000, 3)
        self.settle(FIRST, self.cash + 200000)
        self.fill(NEXT, "买入", 100, 105000, 2)
        self.fill(NEXT, "卖出", 100, 115000, 5)
        self.settle(NEXT, self.cash + 200000)
        self.fill(LAST, "卖出", 200, 201000, 4)
        self.settle(LAST, self.cash)
        middle = self.read(NEXT)
        self.assertEqual(middle["attribution"], "mixed")
        self.assertEqual((middle["realized"], middle["prior"], middle["unreal"]),
                         (13327, -2, -3336))
        self.assertEqual(middle["closed"]["count"], 0)
        self.assertEqual(middle["n"], 0)
        last = self.read(LAST)
        self.assertEqual(last["realized"], -2340)
        self.assertEqual(last["closed"]["net"], 20983)
        self.assertEqual((last["cost"], last["closed"]["fee"]), (4, 17))
        self.assertEqual((last["n"], last["wn"], last["single_day"]), (1, 1, 0))
        self.assertEqual([n["report"] for n in store.latest_review(self.db)],
                         [last["report"], middle["report"], self.read(FIRST)["report"]])

    def test_repeat_open_is_a_subset_not_an_extra_cost(self):
        self.fill(FIRST, "买入", 15900, 2974890, 500, 0, 298)
        self.fill(FIRST, "卖出", 15900, 2976480, 500, 0, 298, reason="持仓超时 1234s")
        self.fill(FIRST, "买入", 100, 100000, 5)
        self.fill(FIRST, "买入", 100, 110000, 5)
        self.fill(FIRST, "卖出", 200, 210020, 3, reason="持仓超时 1200s")
        self.fill(FIRST, "买入", 100, 200000, code="600002")
        self.fill(FIRST, "卖出", 100, 200000, code="600002", reason="尾盘平仓 · 0bp")
        self.settle(FIRST, self.cash)
        day = self.read(FIRST)
        self.assertEqual(day["attribution"], "flat")
        self.assertEqual((day["buy"], day["sell"], day["single_day"]), (4, 3, 3))
        self.assertEqual((day["wn"], day["n"], day["realized"]), (1, 3, 1))
        self.assertEqual(day["closed"]["net"], 1)
        self.assertEqual(day["rep"], dict(count=1, wins=1, gross=20, net=7, fee=13,
                                          stamp=0, impact=0))
        self.assertEqual(len(day["symbols"]), 2)
        self.assertEqual(day["reason"], "")
        groups = {r["reason"]: r["count"] for r in day["reason_groups"]}
        self.assertEqual(groups, {"持仓超时": 2, "尾盘平仓": 1})
        self.assertIn("调整过参数", day["rule"])
        self.assertNotIn("100.0%", day["report"])
        self.assertIn("-0.06", day["report"])
        self.assertIn("历史版本", day["report"])

    def test_quiet_day_uses_ledger_not_heartbeats_as_executions(self):
        self.fill(FIRST, "买入", 100, 100000, 500)
        self.settle(FIRST, self.cash + 98000)
        self.settle(NEXT, self.cash + 103000)
        for day, minute, action, thought in (
            (FIRST, 570, "观望", "无多头信号"), (NEXT, 569, "观望", "无多头信号"),
            (NEXT, 570, "观望", "账户只做多，无多头信号时观望"),
            (NEXT, 689, "买入", "早期未匹配的信号"), (NEXT, 690, "观望", "无多头信号"),
            (NEXT, 779, "观望", "无多头信号"), (NEXT, 780, "未成交", "不足一手"),
            (NEXT, 899, "未成交", "单仓预算 17.56 元，含费用不足一手"),
            (NEXT, 900, "观望", "无多头信号")):
            self.db.execute("INSERT INTO heartbeat(ts,day,minute,action,thought) VALUES (?,?,?,?,?)",
                            (stamp(day, minute), day, minute, action, thought))
        day = self.read(NEXT)
        self.assertEqual((day["buy"], day["sell"], day["positions"]), (0, 0, 1))
        self.assertEqual(day["attribution"], "quiet")
        self.assertEqual((day["change"], day["cost"]), (5000, 0))
        hb = day["heartbeats"]
        self.assertEqual((hb["count"], hb["waiting"], hb["budget"], hb["observing"]), (4, 1, 2, 1))
        self.assertIn("17.56", hb["messages"][0])

    def test_empty_account_and_sparse_curve_drawdown_starting_at_previous_close(self):
        self.settle(FIRST, INITIAL_CENTS)
        self.settle(NEXT, INITIAL_CENTS)
        for minute, value in [(539, 1), (540, 27000000), (601, 31000000),
                              (899, 24800000), (900, INITIAL_CENTS), (901, 1)]:
            store.save_curve(self.db, NEXT, minute, value)
        day = self.read(NEXT)
        self.assertEqual(day["attribution"], "quiet")
        self.assertEqual((day["positions"], day["n"], day["pnl"]), (0, 0, 0))
        self.assertEqual([r[0] for r in day["curve"]], [540, 601, 899, 900])
        self.assertEqual(day["dd"], 20.0)
        self.assertIsNone(self.read(FIRST)["dd"])

    def test_missing_evidence_never_reported_as_a_zero_cost_or_a_win(self):
        self.fill(FIRST, "买入", 100, 100000, 500)
        self.settle(FIRST, self.cash + 105000)
        for change in ("UPDATE fills SET fee=NULL", "UPDATE fills SET cash=0",
                       "UPDATE fills SET id=2", "DELETE FROM fills",
                       "UPDATE days SET equity=NULL", "DELETE FROM days"):
            with self.subTest(change=change):
                self.db.execute(change)
                self.db.commit()
                result = review_detail.read(self.master, "test", FIRST)
                self.assertFalse(result["verified"])
                self.assertTrue(result["warnings"])
                self.assertIsNone(result["closed"]["wins"])
                self.assertIsNone(result["cost"])
                self.assertIsNone(result["positions"])
                self.assertEqual(result["attribution"], "unknown")
                self.db.execute("DELETE FROM fills")
                self.cash = INITIAL_CENTS
                self.fill(FIRST, "买入", 100, 100000, 500)
                self.db.execute("INSERT OR REPLACE INTO days(day,equity) VALUES (?,?)",
                                (FIRST, self.cash + 105000))
                self.db.commit()

    def test_invalid_dates_unsupported_agents_and_unreviewed_days(self):
        self.settle(FIRST, INITIAL_CENTS)
        for day in ("20261218", "2026-12-42", "2026-12-18 15:00", None):
            with self.assertRaises(ValueError):
                review_detail.read(self.master, "test", day)
        with self.assertRaises(ValueError):
            review_detail.read(self.master, "", FIRST)
        with self.assertRaises(KeyError):
            review_detail.read(self.master, "missing", FIRST)
        with self.assertRaises(KeyError):
            review_detail.read(self.master, "test", NEXT)

    def test_missing_previous_close_is_not_silently_skipped(self):
        for day in (FIRST, NEXT, LAST):
            self.settle(day, INITIAL_CENTS)
        self.db.execute("DELETE FROM days WHERE day=?", (NEXT,))
        self.db.commit()
        result = review_detail.read(self.master, "test", LAST)
        self.assertFalse(result["verified"])
        self.assertEqual(result["prev_day"], NEXT)
        self.assertIsNone(result["prev"])
        self.assertIsNone(result["pnl"])
        self.assertEqual(result["end"], INITIAL_CENTS)
        self.assertTrue(self.read(FIRST)["verified"])
