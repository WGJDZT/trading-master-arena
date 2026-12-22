"""复盘统计应按复盘日的结算权益和完整清仓重算，保留原始笔记与流水。"""
import sqlite3
import unittest
from copy import deepcopy
from datetime import datetime

from arena import clock, reporting, store
from arena.account import Account, Fill
from arena.config import INITIAL_CENTS


FIRST, NEXT, LAST = "2026-11-30", "2026-12-01", "2026-12-02"


def stamp(day, hour=10):
    return int(datetime.fromisoformat(day).replace(hour=hour, tzinfo=clock.CN).timestamp())


class ReviewStatisticsTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(store.SCHEMA)
        self.seq = 0

    def settle(self, day, cumulative, dd=0):
        # 模拟旧库盘中重启造成的错误日初、当日盈亏及成交统计。
        equity = None if cumulative is None else INITIAL_CENTS + cumulative
        self.db.execute("INSERT INTO days VALUES(?,?,?,?,?,?,?,?,?)",
                        (day, INITIAL_CENTS + 7000, equity, 999, 99, 99, 99, 99, dd))

    def fill(self, day, code, side, amount, *, qty=100, fee=5, impact=1,
             tax=0, raw=None, reason="模拟成交"):
        self.seq += 1
        store.write_fill(self.db, Fill(
            self.seq, stamp(day) + self.seq, day, code, code, side, amount * 10 // qty,
            qty, amount, fee, tax, impact, raw, INITIAL_CENTS, reason, "测试策略"))

    def micro_loss(self, day):
        self.fill(day, "513310", "买入", 2974890, qty=15900, fee=500, impact=298)
        self.fill(day, "513310", "卖出", 2976480, qty=15900, fee=500, impact=298, raw=792)

    def legacy_note(self, day):
        store.save_review(self.db, dict(
            ts=stamp(day, 15), day=day, agent_id="hft", wins=1, losses=0, win_rate=100.0,
            pnl=792, max_dd_bp=8, summary="旧结论 100.0%",
            tuning="胜率 100.0% 良好 → 止盈放宽至 50bp",
            report=f"# 高频做T · {day} 复盘\n- 策略　历史版本\n- 制度　ETF T+0\n"
                   "- 本轮行情视野　候选 25\n- 胜率 100.0%\n- 旧成交明细"))

    def readonly(self):
        self.db.commit()
        self.db.execute("PRAGMA query_only=ON")

    def test_reclassifies_truncated_cost_without_rewriting_notes_or_ledger(self):
        self.micro_loss(FIRST)
        self.settle(FIRST, -6)
        self.legacy_note(FIRST)
        self.readonly()
        raw = store.review_rows(self.db)
        frozen = deepcopy(raw)
        note, = store.latest_review(self.db)
        self.assertEqual((note["trades"], note["wins"], note["losses"], note["win_rate"]),
                         (1, 0, 1, 0.0))
        self.assertEqual((note["pnl"], note["day_pnl"]), (-6, -6))
        self.assertEqual(note["tuning_raw"], raw[0]["tuning"])
        self.assertIn("止盈放宽至 50bp", note["tuning"])
        for field in ("summary", "report", "tuning"):
            self.assertNotIn("100.0%", note[field])
        for text in ("历史版本", "ETF T+0", "候选 25", "513310", "-0.06", "止盈放宽至 50bp"):
            self.assertIn(text, note["report"])
        self.assertNotIn("旧成交明细", note["report"])
        # 盯市权益可以变化，已结算的历史复盘不可被覆盖。
        result = reporting.Reader().read(self.db, Account(day=FIRST, seq=self.seq),
                                         INITIAL_CENTS + 1234, FIRST, [], records=True, reviews=raw)
        self.assertEqual(result["reviews"], [note])
        self.assertEqual(result["day_pnl"], 1234)
        self.assertEqual((result["fills"][0]["pnl_raw"], result["fills"][0]["pnl"]), (792, -6))
        self.assertEqual(raw, frozen)
        self.assertEqual(store.review_rows(self.db), frozen)
        self.assertEqual(self.db.execute("SELECT pnl FROM fills WHERE id=2").fetchone()[0], 792)
        self.assertEqual(self.db.execute("SELECT pnl FROM days").fetchone()[0], 999)

    def test_notes_use_as_of_curve_and_keep_legacy_parameter_action(self):
        self.micro_loss(FIRST)
        self.settle(FIRST, 0, 10)
        self.legacy_note(FIRST)
        self.db.execute("UPDATE reviews SET tuning='胜率 100.0%，目标提高到 450bp'")
        self.settle(NEXT, 0, 20)
        self.legacy_note(NEXT)
        store.save_curve(self.db, FIRST, 570, INITIAL_CENTS * 99 // 100)
        store.save_curve(self.db, NEXT, 600, INITIAL_CENTS * 95 // 100)
        self.readonly()
        newer, older = store.latest_review(self.db)
        self.assertEqual((newer["max_dd_bp"], older["max_dd_bp"]), (500, 100))
        self.assertIn("目标提高到 450bp", older["tuning"])
        self.assertNotIn("100.0%", older["report"])
        r = reporting.Reader().read(self.db, Account(day=NEXT, seq=self.seq),
                                    INITIAL_CENTS // 2, NEXT, store.report_curve(self.db, NEXT),
                                    reviews=store.review_rows(self.db))
        self.assertEqual(r["reviews"], [newer, older])
        self.assertEqual(r["performance"]["max_dd_bp"], 5000)

    def test_cross_day_partial_exit_and_reentry_count_only_at_final_close(self):
        reader = reporting.Reader()
        self.fill(FIRST, "600001", "买入", 30000, qty=300)
        self.settle(FIRST, -6, 7)
        self.fill(NEXT, "600001", "卖出", 12000, tax=10, raw=2000)
        self.fill(NEXT, "600001", "买入", 9000)
        self.micro_loss(NEXT)
        self.settle(NEXT, -34, 12)
        earlier = store.performance(self.db, through=NEXT, cache=reader, seq=self.seq)
        self.assertEqual((earlier["wins"], earlier["losses"], earlier["day_pnl"]), (0, 1, -28))
        self.fill(LAST, "600001", "卖出", 28200, qty=300, tax=10, raw=-810)
        self.settle(LAST, 1150, 19)
        self.readonly()
        trips = store.round_trips(self.db)
        self.assertEqual([(t["code"], t["qty"], t["pnl"]) for t in trips],
                         [("513310", 15900, -6), ("600001", 400, 1156)])
        overall = store.performance(self.db, cache=reader, seq=self.seq)
        self.assertEqual(overall, dict(trades=2, wins=1, losses=1, win_rate=50.0,
                                       pnl=1150, day_pnl=1184, max_dd_bp=19, days=3))
        self.assertEqual(store.performance(self.db, cache=reader, seq=self.seq, through=NEXT),
                         earlier)
        self.assertEqual(store.performance(self.db, days=2)["pnl"], 1156)
        single = store.performance(self.db, days=1, through=NEXT)
        self.assertEqual((single["trades"], single["losses"], single["pnl"]), (1, 1, -28))
        self.assertEqual(single["max_dd_bp"], 12)
        day = store.daily_pnl(self.db, NEXT)
        self.assertEqual((day["base"], day["pnl"]), (INITIAL_CENTS - 6, -28))
        self.assertEqual((day["trades"], day["cost"], day["win"], day["loss"]), (4, 1618, 0, 1))
        self.assertEqual(store.monthly_pnl(self.db), {"2026-11": -6, "2026-12": 1156})

    def test_historical_notes_show_five_latest_complete_trips_before_cutoff(self):
        # 将旧交易全部挤出看板的 20 笔缓存，旧复盘仍应拿到当时最新的五笔。
        for day, first, end in ((FIRST, 1, 8), (NEXT, 8, 10), (LAST, 10, 36)):
            for i in range(first, end):
                self.fill(day, "513310", "买入", 10000)
                self.fill(day, "513310", "卖出", 10112 if day != NEXT else 9912,
                          reason=f"清仓编号{i:02d}")
            self.settle(day, {FIRST: 700, NEXT: 500, LAST: 3100}[day])
            self.legacy_note(day)
        self.readonly()
        latest, middle, first = store.latest_review(self.db)
        for note, expected, wins in ((latest, 35, 33), (middle, 9, 7), (first, 7, 7)):
            lines = [s for s in note["report"].splitlines() if "清仓编号" in s]
            self.assertEqual([int(s[-2:]) for s in lines], list(range(expected, expected - 5, -1)))
            self.assertEqual((note["trades"], note["wins"]), (expected, wins))
        self.assertEqual((middle["day_pnl"], middle["pnl"], middle["win_rate"]), (-200, 500, 77.8))
        self.assertEqual(latest["trades"], len(store.round_trips(self.db)))
        self.assertEqual(store.latest_review(self.db, limit=1), [latest])

    def test_missing_settlement_or_unmatched_execution_does_not_invent_results(self):
        self.assertEqual(store.latest_review(self.db), [])
        self.assertEqual(store.daily_pnl(self.db), {})
        self.assertEqual(store.performance(self.db)["trades"], 0)
        self.legacy_note(FIRST)
        self.fill(NEXT, "513310", "卖出", 11000, raw=999)
        self.fill(NEXT, "513600", "买入", 10000, fee=None)
        self.fill(NEXT, "513600", "卖出", 11000, raw=999)
        self.settle(NEXT, 10)
        self.legacy_note(NEXT)
        self.readonly()
        known, missing = store.latest_review(self.db)
        self.assertEqual(missing, store.review_rows(self.db)[1])
        self.assertEqual(known["trades"], 0)
        self.assertIn("暂无完整平仓", known["summary"])
        self.assertEqual(store.round_trips(self.db), [])
        self.assertEqual(store.performance(self.db, through=FIRST)["pnl"], 0)

    def test_null_equity_is_not_a_valid_prior_settlement(self):
        self.settle(FIRST, 880)
        self.settle(NEXT, None)
        self.settle(LAST, 430)
        self.readonly()
        self.assertEqual(store.daily_pnl(self.db, NEXT), {})
        self.assertEqual(store.daily_pnl(self.db, LAST)["pnl"], -450)
        self.assertEqual(store.performance(self.db, days=1)["pnl"], -450)
        self.assertEqual(store.monthly_pnl(self.db), {"2026-11": 880, "2026-12": -450})

    def test_settlement_uses_complete_cash_flows_after_intraday_restart(self):
        # 账户内日计数已重置，卖出行的原始损益也受旧舍入影响。
        self.micro_loss(FIRST)
        account = Account(day=FIRST, seq=self.seq, cash=INITIAL_CENTS - 6)
        store.save_day(self.db, FIRST, account, {}, cache=reporting.Reader())
        self.readonly()
        stored = self.db.execute("SELECT trades,cost,win,loss,pnl FROM days").fetchone()
        self.assertEqual(tuple(stored), (2, 1596, 0, 1, -6))
        self.assertEqual((account.day_count, account.day_cost), (0, 0))
