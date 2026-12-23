"""持仓单价用厘，持仓金额、现金和权益用分。测试仅使用临时账本。"""
import tempfile
import threading
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from arena import clock, config, market, store
from arena.account import Account, Position
from arena.agent import Agent
from arena.master import Master


class TestPositionTotals(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        directory = patch.object(config, "AGENTS_DIR", Path(tmp.name))
        directory.start()
        self.addCleanup(directory.stop)
        self.quotes = market.QuoteCache()
        self.agent = Agent(config.AgentSpec("low", "低位挖掘", "low_dig"),
                           self.quotes, threading.Event())
        self.master = Master([self.agent], self.quotes)
        status = patch.object(self.master, "_db_status", return_value={})
        status.start()
        self.addCleanup(status.stop)

    def save(self, *positions):
        account = Account(cash=15804, positions={p.code: p for p in positions})
        with closing(store.connect(self.agent.db_path)) as db, db:
            store.save(db, account)

    def quote(self, code, last, volume=10000):
        return market.Quote(code, int(clock.clock().timestamp()), code,
                            last, last, last, last, last, last, last,
                            1000, 1000, volume, 100000)

    def check_totals(self, value, cost):
        detail = self.master.agent_detail("low")
        self.assertEqual(detail["positions_total"],
                         dict(value=value, cost=cost, unrealized=value - cost))
        rows = detail["positions_detail"]
        self.assertEqual(sum(p["value"] for p in rows), value)
        self.assertEqual(sum(p["cost_value"] for p in rows), cost)
        self.assertEqual(sum(p["unrealized"] for p in rows), value - cost)
        for snapshot in (detail, self.agent.snapshot(), self.master.snapshots()[0]):
            self.assertEqual(snapshot["position_value"], value)
            self.assertEqual(snapshot["equity"] - snapshot["cash"], value)
            self.assertEqual(snapshot["positions"], len(rows))
        return {p["code"]: p for p in rows}

    def test_mixed_profit_and_loss_across_tabs(self):
        self.save(Position("600000", "甲", 200, 10005, 1, "2026-12-18", 10500, last=9900),
                  Position("600016", "乙", 300, 5010, 1, "2026-12-18", 5200))
        self.quotes.last = {"600000": self.quote("600000", 10300),
                            "600016": self.quote("600016", 4720)}
        rows = self.check_totals(347600, 350400)
        self.assertEqual(rows["600000"]["price_source"], "quote")
        self.assertEqual(rows["600000"]["cost_value"], 200100)
        self.assertEqual(rows["600000"]["unrealized"], 5900)
        self.assertEqual(rows["600016"]["unrealized"], -8700)
        for tab in ("rules", "selection", "records"):
            with self.subTest(tab=tab):
                detail = self.master.agent_detail("low", tab)
                self.assertEqual(detail["position_value"], 347600)
                self.assertEqual(detail["equity"] - detail["cash"], 347600)

    def test_holding_days_on_both_profiles_without_market_requests(self):
        self.save(Position("600000", "甲", 100, 10000, 1, "2026-12-18", 10000),
                  Position("600016", "乙", 100, 10000, 1, "2026-12-21", 10000))
        with patch.object(clock, "calendar_day", side_effect=AssertionError("禁止联网")):
            for day, expected in ((18, [1, None]), (19, [1, None]), (20, [1, None]),
                                  (21, [2, 1]), (22, [3, 2])):
                now = datetime(2026, 12, day, 10, tzinfo=clock.CN)
                with self.subTest(day=day), patch.object(clock, "clock", return_value=now):
                    detail = self.master.agent_detail("low")
                    quick = self.master.overview()["profiles"]["low"]
                    for profile in (detail, quick):
                        self.assertEqual([p["holding_days"] for p in profile["positions_detail"]],
                                         expected)

    def test_holding_days_skip_market_holidays_and_unknown_dates(self):
        from arena.insights import _holding_days
        now = datetime(2026, 10, 8, tzinfo=clock.CN).date()
        self.assertEqual(_holding_days("2026-09-30", now, True), 2)
        self.assertEqual(_holding_days("2026-09-30", now, False), 1)
        for stamp in (None, "", "unknown", "2026-10-09"):
            self.assertIsNone(_holding_days(stamp, now, True))

    def test_empty_portfolio(self):
        self.save()
        self.assertEqual(self.check_totals(0, 0), {})

    def test_missing_quotes_use_last_mark_then_cost(self):
        self.save(Position("600000", "甲", 200, 10005, 1, "2026-12-18", 10500, last=9900),
                  Position("600016", "乙", 300, 5010, 1, "2026-12-18", 5200))
        rows = self.check_totals(348300, 350400)
        self.assertEqual(rows["600000"]["price_source"], "last")
        self.assertEqual(rows["600000"]["last"], 9900)
        self.assertEqual(rows["600016"]["price_source"], "cost")
        self.assertEqual(rows["600016"]["last"], 5010)

    def test_invalid_quote_does_not_distort_total(self):
        self.save(Position("600016", "乙", 300, 5010, 1, "2026-12-18", 5200, last=4800))
        self.quotes.last = {"600016": self.quote("600016", 5000, volume=0)}
        rows = self.check_totals(144000, 150300)
        self.assertEqual(rows["600016"]["price_source"], "last")
