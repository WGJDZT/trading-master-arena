"""使用临时 SQLite 账本和内存行情，验证个体只读快照到五个竞赛榜的完整路径。"""
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from arena import clock, config, market, store
from arena.account import Account
from arena.agent import Agent
from arena.master import Master


NOW = datetime(2026, 12, 21, 10, tzinfo=clock.CN)
ENTRY = datetime(2026, 11, 30, 10, tzinfo=clock.CN)
TODAY = NOW.date().isoformat()
FRIDAY = "2026-12-18"


def quote(code, price, at=NOW):
    return market.Quote(code, int(at.timestamp()), code, price, 10000,
                        price, price, price, price, price, 1000, 1000, 10000, 100000)


class TestRanking(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for override in (patch.object(config, "AGENTS_DIR", Path(tmp.name)),
                         patch.object(clock, "clock", return_value=NOW)):
            override.start()
            self.addCleanup(override.stop)
        self.quotes = market.QuoteCache()

    def agent(self, name, *exits, friday=10000, roll_today=True):
        """上月每只买一手，周五结算，今日按给定价格清仓。None 表示继续持有。"""
        agent = Agent(config.AgentSpec(name, name, "low_dig"), self.quotes, threading.Event())
        account = Account(day=ENTRY.date().isoformat())
        with closing(store.connect(agent.db_path)) as db, db:
            codes = [str(600000 + i) for i in range(len(exits))]
            for code in codes:
                buy = account.buy(ENTRY, quote(code, 10000, ENTRY), "建仓", "low_dig",
                                  budget=110000)
                self.assertEqual(buy.qty, 100)
                store.write_fill(db, buy)
            store.save_day(db, account.day, account, {})
            account.roll_day(FRIDAY, {})
            frame = {code: quote(code, friday) for code in codes}
            account.mark(frame)
            store.save_day(db, FRIDAY, account, frame)
            if not roll_today:
                store.save(db, account)
                return agent
            account.roll_day(TODAY, frame)
            # 模拟本日已写入上一分钟权益，之后的行情和成交应立即反映在排名中。
            store.save_day(db, TODAY, account, frame)
            for code, price in zip(codes, exits):
                if price is not None:
                    store.write_fill(db, account.sell(NOW, quote(code, price), "清仓"))
            store.save(db, account)
        return agent

    def test_equal_scores_share_rank_and_skip_next_place(self):
        agents = [self.agent("idle"), self.agent("first", 10500), self.agent("second", 10510)]
        rows = Master(agents, self.quotes).ranking("score")
        self.assertEqual([r["rank"] for r in rows], [1, 1, 3])
        self.assertNotEqual(rows[0]["equity"], rows[1]["equity"])
        self.assertEqual(rows[0]["period_value"], rows[1]["period_value"])
        self.assertEqual(rows[2]["period_value"], 0)
        self.assertEqual(rows[0]["score_detail"]["confidence"], 0.55)
        self.assertEqual(rows[0]["score_detail"]["parts"]["win_pt"], 15)
        for row in rows:
            self.assertEqual(row["period_value"], row["score"])
            self.assertEqual(row["score_detail"]["score"], row["score"])

    def test_no_closed_position_is_unranked_below_zero_percent(self):
        agents = [self.agent("open", None), self.agent("loss", 9500),
                  self.agent("two_losses", 9500, 9600), self.agent("idle"),
                  self.agent("win", 10500)]
        rows = Master(agents, self.quotes).ranking("win")
        self.assertEqual([(r["id"], r["period_value"], r["rank"]) for r in rows[:3]],
                         [("win", 100.0, 1), ("two_losses", 0.0, 2), ("loss", 0.0, 2)])
        self.assertEqual({r["id"] for r in rows[3:]}, {"open", "idle"})
        for row in rows[3:]:
            self.assertIsNone(row["period_value"])
            self.assertIsNone(row["rank"])

    def test_before_account_rollover_day_uses_friday_close(self):
        sleeping = self.agent("sleeping", None, friday=10600, roll_today=False)
        running = self.agent("running", None, friday=10600)
        self.quotes.last = {"600000": quote("600000", 10400)}
        master = Master([sleeping, running], self.quotes)
        self.assertEqual([(r["period_value"], r["rank"]) for r in master.ranking("day")],
                         [(-2000, 1), (-2000, 1)])
        self.assertEqual([r["period_value"] for r in master.ranking("month")], [4000, 4000])

    def test_overview_ranks_use_live_cents_from_one_snapshot(self):
        holding = self.agent("holding", None, friday=10600)
        master = Master([holding, self.agent("idle")], self.quotes)
        self.quotes.last = {"600000": quote("600000", 10400)}
        with patch.object(master, "snapshots", wraps=master.snapshots) as snapshots:
            overview = master.overview()
            snapshots.assert_called_once()
        active, idle = overview["agents"]
        self.assertEqual((active["id"], idle["id"]), ("holding", "idle"))
        self.assertEqual(active["day_pnl_settled"], 0)
        self.assertEqual(active["day_pnl"], -2000)
        self.assertEqual(active["months"]["2026-12"], 4000)
        self.assertLess(active["months"]["2026-11"], 0)  # 上月买入费用只影响累计
        total = active["equity"] - config.INITIAL_CENTS
        self.assertEqual(total, 4000 + active["months"]["2026-11"])
        for period, expected in (("day", [("idle", 0), ("holding", -2000)]),
                                 ("month", [("holding", 4000), ("idle", 0)]),
                                 ("total", [("holding", total), ("idle", 0)])):
            with self.subTest(period=period):
                rows = overview["rankings"][period]
                self.assertEqual([(r["id"], r["period_value"]) for r in rows], expected)
                self.assertEqual([r["rank"] for r in rows], [1, 2])
        # 下一帧重新估值，名次翻转，前一份概览保持不变。
        self.quotes.last = {"600000": quote("600000", 10700)}
        master.snapshots(ttl=0)
        self.assertEqual(master.ranking("day")[0]["period_value"], 1000)
        self.assertEqual(master.ranking("month")[0]["period_value"], 7000)
        self.assertEqual(overview["rankings"]["day"][0]["id"], "idle")


if __name__ == "__main__":
    unittest.main()
