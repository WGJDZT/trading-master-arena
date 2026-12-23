"""各策略达标条件独立于完整平仓净胜率，所有行情和成交均为内存样本。"""
import json
import sqlite3
import unittest
from copy import deepcopy

from arena.strategy_goals import evaluate


FRI, MON, TUE = "2026-12-18", "2026-12-21", "2026-12-22"
A, B = "601398", "601988"


class StrategyGoalTests(unittest.TestCase):
    def setUp(self):
        self.fills = []
        self.quotes = {}

    def add(self, day, code=A, side="买入", reason="", **values):
        fill = dict(id=len(self.fills)+1, day=day, code=code, name="标的" + code,
                    side=side, reason=reason, price=10000, qty=100,
                    amount=100000, fee=500, stamp=0, impact=10)
        fill.update(values)
        self.fills.append(fill)

    def check(self, agent, days, hits, eligible, pending=0, missing=0):
        def quote(code, day):
            self.assertIn(day, days)
            if agent in ("trend", "tail", "hft", "low", "qmulti"):
                self.fail("仅需成交的目标不应查询行情")
            return self.quotes.get((code, day))

        before = deepcopy(self.fills)
        result = evaluate(agent, self.fills, days, quote)
        self.assertEqual(before, self.fills)
        json.dumps(result, allow_nan=False)
        self.assertEqual(result["day"], days[-1])
        self.assertEqual(result["unit"], "高抛" if agent == "trend" else "开仓")
        self.assertEqual((result["hits"], result["eligible"], result["pending"], result["missing"]),
                         (hits, eligible, pending, missing))
        for counts in (result, result["today"]):
            self.assertEqual(counts["total"], counts["eligible"] + counts["pending"] + counts["missing"])
            self.assertLessEqual(counts["hits"], counts["eligible"])
        samples = result["samples"]
        self.assertEqual(len(samples), result["today"]["total"])
        self.assertTrue(all(s["day"] == days[-1] and s["note"] for s in samples))
        self.assertEqual(sum(s["hit"] is True for s in samples), result["today"]["hits"])
        self.assertEqual(sum(s["hit"] is not None for s in samples), result["today"]["eligible"])
        return result

    def test_dragon_rounds_half_cent_and_requires_exact_limit(self):
        for code in (A, B, "000001", "000002", "000003"):
            self.add(MON, code)
        self.quotes = {(A, MON): (10050, 11060), (B, MON): (10050, 11050),
                       ("000001", MON): (10050, 11070), ("000002", MON): (0, 11060)}
        result = self.check("dragon", [MON], 1, 3, missing=2)
        self.assertEqual(result["title"], "当日封板率")
        self.assertEqual([s["hit"] for s in result["samples"]], [True, False, False, None, None])
        self.assertIn("11.06", result["samples"][0]["note"])

    def test_actual_entries_exclude_additions_and_later_days(self):
        self.add(FRI)
        self.add(MON)
        self.add(MON, side="卖出", qty=200)
        self.add(MON, B)
        self.add(MON)
        self.add(MON, A, "卖出")
        self.add(TUE)
        self.quotes = {(A, FRI): (10000, 11000), (A, MON): (11000, 11000),
                       (B, MON): (10000, 11000)}
        result = self.check("dragon", [FRI, MON], 2, 3)
        self.assertEqual([s["code"] for s in result["samples"]], [B, A])
        self.assertEqual(result["today"]["hits"], 1)

    def test_gap_uses_recorded_percentage_and_rounds_once(self):
        self.add(MON, A, reason="竞价高开 2.15%，开盘强势")
        self.add(MON, B, reason="竞价高开 2.16%，开盘强势")
        self.add(MON, "000001", reason="开盘强势")
        self.quotes = {(f["code"], MON): (200000, 204290) for f in self.fills}
        result = self.check("gap", [MON], 1, 2, missing=1)
        self.assertEqual(result["title"], "高开守住率")
        self.assertEqual([s["hit"] for s in result["samples"]], [True, False, None])
        self.assertIn("2.16%", result["samples"][1]["note"])
        self.assertIn("2.15%", result["samples"][1]["note"])

    def test_break_compares_entry_and_reverse_compares_previous_close(self):
        self.add(MON)
        self.add(MON, B)
        self.quotes = {(A, MON): (10500, 10500), (B, MON): (9600, 10000)}
        for agent, expected in (("break", [True, False]), ("reverse", [False, True])):
            result = self.check(agent, [MON], 1, 2)
            self.assertEqual([s["hit"] for s in result["samples"]], expected)

    def test_tail_requires_next_session_full_exit_and_net_positive(self):
        for code in (A, B, "600001"):
            self.add(FRI, code)
        self.add(FRI, "000002")
        self.add(MON, A, "卖出", amount=101021)
        self.add(MON, B, "卖出", amount=101020)
        self.add(MON, "000002", "卖出", amount=150000, fee=None)
        self.add(MON, "000003")
        self.add(TUE, "600001", "卖出", amount=150000)
        self.check("tail", [FRI], 0, 0, pending=4)
        self.check("tail", [FRI, MON], 1, 3, pending=1, missing=1)
        self.check("tail", [FRI, MON, TUE], 1, 4, missing=1)

    def test_trend_pairs_only_high_sales_and_same_day_covers(self):
        high, cover = "冲高做T卖出 30%", "正T回落接回"
        self.add(FRI, A, "卖出", high)
        self.add(MON, A, reason=cover, amount=90000)  # 跨日回补不改变前日结果
        self.add(MON, A, "卖出", "跌破趋势止损")
        self.add(MON, A, reason="站上均线，趋势建仓")
        self.add(MON, A, "卖出", high, qty=200, amount=200000, stamp=200)
        self.add(MON, A, reason=cover, amount=99000)
        self.add(MON, B, "卖出", high, amount=101020)
        self.add(MON, A, reason=cover, amount=99000)
        self.add(MON, B, reason=cover)  # 毛价差正，扣费持平
        self.add(MON, A, "卖出", high, qty=300, amount=300000)
        self.add(MON, A, reason=cover, amount=90000)
        result = self.check("trend", [FRI, MON], 1, 4)
        self.assertEqual([s["hit"] for s in result["samples"]], [True, False, False])
        self.assertIn("+2.70", result["samples"][0]["note"])
        self.assertIn("200 股", result["samples"][-1]["note"])

    def test_hft_counts_same_code_reentries_and_not_profitable_timeouts(self):
        for reason in ("日内T止盈 +50bp", "持仓超时 1200s · 10bp", "尾盘平仓 · 10bp", ""):
            self.add(MON)
            self.add(MON, A, "卖出", reason, amount=110000)
        self.add(MON)
        result = self.check("hft", [MON], 1, 4, missing=1)
        self.assertEqual([s["hit"] for s in result["samples"]], [True, False, False, None, False])

    def test_low_and_factor_wait_for_final_exit_and_respect_as_of(self):
        for agent, target in (("low", "达到波段目标"), ("qmulti", "量化目标达成")):
            with self.subTest(agent=agent):
                self.fills = []
                self.add(FRI, qty=200)
                self.add(FRI, B)
                self.add(MON, A, "卖出", target)
                self.add(MON, B, "卖出", target)
                self.add(TUE, A, "卖出", "失效线")
                self.check(agent, [FRI, MON], 1, 1, pending=1)
                self.check(agent, [FRI, MON, TUE], 1, 2)

    def test_quant_next_session_prices_use_separate_reference_closes(self):
        self.add(FRI)
        self.add(FRI, B)
        self.add(FRI, "000001")
        self.add(FRI, "000002")
        self.quotes = {(A, FRI): (10000, 11000), (A, MON): (11000, 9900),
                       (B, FRI): (10000, 9000), (B, MON): (9000, 9800),
                       ("000001", FRI): (12000, 10000),
                       ("000002", FRI): (10000, 10100), ("000002", MON): (10100, 11000)}
        for agent in ("qseason", "qvol"):
            self.check(agent, [FRI], 0, 0, pending=4)
        self.check("qseason", [FRI, MON], 2, 3, missing=1)
        self.check("qvol", [FRI, MON], 1, 3, missing=1)

    def test_full_board_uses_open_day_limit_independently_of_pair_data(self):
        self.add(FRI, "600001")
        self.add(MON, "600001", "卖出")
        self.add(MON, "600002")
        self.quotes = {("600001", FRI): (10050, 11060), ("600002", MON): (10000, 10990)}
        result = self.check("qpair", [FRI, MON], 1, 2)
        self.assertEqual(result, self.check("dragon", [FRI, MON], 1, 2))
        self.assertEqual(result["title"], "当日封板率")
        self.assertIn("涨停价", result["samples"][0]["note"])

    def test_pair_requires_both_legs_and_excludes_close_after_flattening(self):
        self.add(FRI)
        self.quotes = {(A, FRI): (200, 200), (B, FRI): (100, 100),
                       (A, MON): (200, 210), (B, MON): (100, 110),
                       (A, TUE): (210, 240), (B, TUE): (110, 110)}
        self.check("pair_trading", [FRI, MON], 0, 0, pending=1)
        self.check("pair_trading", [FRI, MON, TUE], 1, 1)
        self.add(TUE, A, "卖出")
        self.check("pair_trading", [FRI, MON, TUE], 0, 1)
        del self.quotes[B, MON]
        self.check("pair_trading", [FRI, MON, TUE], 0, 0, missing=1)

    def test_sqlite_rows_no_sample_and_unsupported_agent(self):
        self.assertIsNone(evaluate("unknown", [], [MON], None))
        self.assertIsNone(evaluate("dragon", [], [], None))
        self.check("trend", [MON], 0, 0)
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        rows = db.execute("SELECT 1 id, ? day, ? code, '样本' name, '买入' side, 100 qty", (MON, A))
        result = evaluate("dragon", rows, [MON], lambda code, day: (10000, 11000))
        self.assertEqual(result["hits"], 1)
