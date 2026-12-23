"""主体模拟的滚动选股、整笔入账和恢复。只用临时库和合成行情。"""
import gzip
import json
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from arena import clock, config, greedy, market, store
from arena.account import Account
from arena.agent import Agent
from arena.greedy_book import INITIAL
from arena.master import Master
from arena.strategies import Decision
from arena.strategies.trend_t import TrendOrder


def quote(now, price=10000, code="600010", bid=None):
    return market.Quote(code, int(now.timestamp()), "样本", price, 10000, 10000,
                        max(10000, price), min(10000, price), price if bid is None else bid,
                        price, 2000, 2000, 10000, 100000)


class SimulationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        settings = patch.multiple(config, DATA=root, AGENTS_DIR=root / "agents")
        settings.start()
        self.addCleanup(settings.stop)
        self.db = store.connect(root / "simulation.sqlite3")
        self.addCleanup(self.db.close)
        self.sim = greedy.Simulation(self.db)
        self.cache = market.QuoteCache()
        self.start = datetime(2026, 11, 16, 10, tzinfo=clock.CN)
        self.today = self.start.date().isoformat()
        self.a = self.source("a", "low_dig")
        self.a.strategy.params.update(target_bp=300)
        self.q = quote(self.start)
        self.pick(self.a, self.q)

    def source(self, name, strategy):
        a = Agent(config.AgentSpec(name, name, strategy), self.cache, threading.Event())
        a.account = Account(day=self.today)
        with closing(store.connect(a.db_path)) as db, db:
            store.save(db, a.account)
        a._watchlist_roll(self.today)
        return a

    @staticmethod
    def pick(a, q, strength=70, minute=595):
        a._watchlist_add(Decision("买入", q.code, "样本理由", strength=strength, rank=1),
                         q, minute)

    def run_frame(self, now, *quotes, version=1, agents=None, is_day=True, age=8):
        return self.sim.tick(now, is_day, ({q.code:q for q in quotes}, version,
                                          int(now.timestamp())-age), agents or [self.a])

    def test_one_lot_budget_and_own_exit_survive_restart(self):
        with patch.object(self.a.strategy, "decide", side_effect=AssertionError("不得重跑来源个体")):
            first = self.run_frame(self.start, self.q)
            self.assertEqual(first["initial"], 1000000)
            self.assertEqual(first["position"]["qty"], 900)
            self.assertEqual(first["equity"], first["cash"] + first["value"])
            self.assertEqual(first["day_pnl"], first["pnl"])
            self.assertEqual(first["position"]["agent"], self.a.spec.name)
            self.assertIs(self.run_frame(self.start, self.q), first)
            self.assertFalse(self.a.account.positions)
            self.assertEqual(self.a.account.cash, config.INITIAL_CENTS)
            later = self.start + timedelta(minutes=5)
            same = self.run_frame(later, quote(later, 10600), version=2)
            self.assertEqual(len(same["fills"]), 1)
            self.assertIn("T+1", same["reason"])
            self.a.strategy.params.update(target_bp=900)
            self.sim = greedy.Simulation(self.db)
            tomorrow = self.start + timedelta(days=1)
            sold = self.run_frame(tomorrow, quote(tomorrow, 10400))
            self.assertIsNone(sold["position"])
            self.assertEqual(sold["eligible"], 0)
            self.assertEqual(sold["day_pnl"], sold["equity"]-same["equity"])
            self.assertEqual(sold["pnl"], sold["fills"][0]["pnl"])
            self.assertEqual(sold["cash"], sold["equity"])
            self.assertEqual((sold["closed"], sold["wins"]), (1, 1))
            self.assertIn("达到波段目标", sold["fills"][0]["reason"])
            self.assertEqual(sold["fills"][0]["qty"], first["position"]["qty"])
            self.assertEqual(greedy.Simulation(self.db).account.cash, sold["cash"])
            with closing(store.connect(self.a.db_path, read_only=True)) as db:
                self.assertEqual(store.load(db), self.a.account)
                self.assertFalse(db.execute("SELECT 1 FROM fills").fetchone())

    @patch("arena.greedy_rank.CALIBRATION",
           dict(intercept=0., slope=1., offsets={}, typical=[400., 400., 3.],
                profiles={}, amount_prior=16, days_prior=12))
    def test_temperature_and_late_arrival_change_winner(self):
        # 让两策略的先验收益、持有时间和校准系数相同，单独验证市场温度。
        other = self.source("b", "dragon_board")
        q = quote(self.start, 10100, "600020")
        self.a.selection_frame = 1
        self.assertIsNone(self.run_frame(self.start, self.q, q, agents=[self.a,other], age=1))
        self.pick(other, q)
        other.selection_frame = 1
        up = quote(self.start, 10200, "600030")
        view = self.run_frame(self.start, self.q, q, up, agents=[self.a,other], age=2)
        self.assertEqual(view["temperature"], 66.7)
        self.assertEqual(view["position"]["agent"], other.spec.name)
        self.assertEqual(view["eligible"], 2)
        self.assertEqual(view["position"]["code"], view["ranked"][0]["code"])

    def test_frozen_forecast_selects_best_daily_return(self):
        other = self.source("b", "dragon_board")
        q = quote(self.start, 10100, "600020")
        self.pick(other, q)
        view = self.run_frame(self.start, self.q, q, quote(self.start, 10200, "600030"),
                              agents=[self.a, other])
        self.assertEqual(len(view["ranked"]), 2)
        first, second = view["ranked"]
        for row in (first, second):
            p = row["rate_bp"] / 10000
            self.assertAlmostEqual(row["daily_bp"],
                                   (row["upside_bp"] * p - row["downside_bp"] * (1-p))
                                   / row["expected_days"], delta=.00011)
        self.assertGreaterEqual(first["daily_bp"], second["daily_bp"])
        self.assertEqual(view["position"]["code"], first["code"])
        self.assertEqual(view["position"]["agent"], first["agent"])

    def test_samples_are_independent_and_include_forecast_without_account_data(self):
        folder = config.DATA / "observations"
        samples = greedy.Samples(folder)
        view = self.run_frame(self.start, self.q)
        ranked = self.sim.candidates
        self.assertEqual(view["position"]["daily_bp"], ranked[0]["daily_bp"])
        before = self.db.total_changes
        for _ in range(2):
            samples.offer(view, ranked)
        samples.offer(view, [])
        samples.offer(dict(view, ts=view["ts"]+60), [])
        samples.close()
        self.assertFalse(samples.thread.is_alive())
        with gzip.open(folder / (self.today + ".jsonl.gz"), "rt", encoding="utf8") as f:
            rows = [json.loads(s) for s in f]
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["fill"]["side"], "买入")
        self.assertNotIn("fill", rows[1])
        self.assertNotIn("cash", rows[0])
        self.assertNotIn("reason", rows[0]["ranked"][0])
        for field in ("raw_rate_bp", "rate_bp", "expected_days", "daily_bp"):
            self.assertEqual(rows[0]["ranked"][0][field], ranked[0][field])
        self.assertEqual(before, self.db.total_changes)
        later = self.start.replace(hour=12)
        self.run_frame(later, quote(later), version=2)
        self.assertIsNone(self.sim.candidates)

    def test_sample_write_failure_does_not_interrupt_simulation(self):
        path = config.DATA / "occupied"
        path.write_text("sample", encoding="utf8")
        samples = greedy.Samples(path)
        view = self.run_frame(self.start, self.q)
        with self.assertLogs("greedy.samples", level="ERROR"):
            samples.offer(view, self.sim.candidates)
            samples.close()
        later = self.start + timedelta(minutes=1)
        next_view = self.run_frame(later, quote(later, 10200), version=2)
        self.assertGreater(next_view["equity"], view["equity"])
        self.assertEqual(next_view["fills"], view["fills"])

    def test_wait_for_real_stock_session_and_recompute_selection(self):
        for i, now in enumerate((self.start.replace(hour=9, minute=20),
                                 self.start.replace(hour=12), self.start.replace(hour=15))):
            self.assertFalse(self.run_frame(now, quote(now), version=i)["fills"])
        self.assertFalse(self.run_frame(self.start, self.q, is_day=False)["fills"])
        self.assertFalse(self.run_frame(self.start, self.q, is_day=None)["fills"])
        stale = quote(self.start-timedelta(minutes=2))
        self.assertFalse(self.run_frame(self.start, stale)["fills"])
        self.a._watchlist_roll("2026-11-17")
        later = self.start + timedelta(days=1)
        self.assertEqual(self.run_frame(later, quote(later), version=2)["eligible"], 0)
        self.pick(self.a, quote(later), strength=91)
        self.assertEqual(self.run_frame(later, quote(later), version=3)["position"]["strength"], 91)

    def test_pending_exit_retries_and_old_entry_cannot_rebuy(self):
        self.run_frame(self.start, self.q)
        now = self.start + timedelta(days=1)
        self.a._watchlist_roll(now.date().isoformat())
        self.pick(self.a, quote(now))
        waiting = self.run_frame(now, quote(now, 10500, bid=0))
        self.assertEqual(waiting["status"], "待清仓")
        self.sim = greedy.Simulation(self.db)
        with patch.object(greedy, "exit_signal", side_effect=AssertionError("卖点已锁定")):
            sold = self.run_frame(now, quote(now, 9990), version=2)
        self.assertIsNone(sold["position"])
        self.assertEqual(sold["wins"], 0)
        self.assertLess(sold["pnl"], 0)
        self.sim = greedy.Simulation(self.db)
        self.assertFalse(self.run_frame(now, quote(now), version=3)["position"])
        later = now + timedelta(minutes=1)
        self.pick(self.a, quote(later), minute=601)
        renewed = self.run_frame(later, quote(later), version=4)
        self.assertEqual(renewed["position"]["holding_days"], 1)
        self.assertEqual(len(renewed["fills"]), 3)

    def test_origin_late_sell_same_frame_even_when_simulation_has_only_one_lot(self):
        trend = self.source("t", "trend_t")
        q = quote(self.start)
        from dataclasses import replace
        q = replace(q, opening=60000, last=60000, prev=60000, low=60000, high=60000,
                    ask=60000, bid=60000)
        self.pick(trend, q)
        trend.account.buy(self.start, q, "样本", "样本", qty_limit=200)
        first = self.run_frame(self.start, q, agents=[trend])
        self.assertEqual(first["position"]["qty"], 100)
        later = self.start + timedelta(days=1)
        next_q = replace(q, ts=int(later.timestamp()))
        held = self.run_frame(later, next_q, agents=[trend], version=2)
        self.assertIn("跟随", held["reason"])
        decision = TrendOrder("卖出", q.code, "首次减仓", fraction=.25)
        trend._publish_watch(later, 2, [(decision, "未成交")])
        trend._publish_watch(later, 2, [(Decision("卖出", q.code, "后续减仓"), "未成交")])
        sold = self.run_frame(later, next_q, agents=[trend], version=2)
        self.assertIsNone(sold["position"])
        self.assertEqual(sold["fills"][0]["qty"], 100)
        self.assertIn("首次减仓", sold["fills"][0]["reason"])
        self.assertEqual(trend.account.positions[q.code].qty, 200)
        self.assertIs(self.run_frame(later, next_q, agents=[trend], version=2), sold)

    def test_after_close_mark_only_and_recover_committed_exit(self):
        self.run_frame(self.start, self.q)
        close = self.start.replace(hour=15)
        view = self.run_frame(close, quote(close, 10400), version=2)
        self.assertEqual(view["position"]["last"], 10400)
        self.assertEqual(len(view["fills"]), 1)
        later = self.start + timedelta(days=1)
        account = self.a.account
        with closing(store.connect(self.a.db_path)) as db, db:
            store.write_fill(db, account.buy(self.start, self.q, "样本", "样本"))
            store.write_fill(db, account.sell(later, quote(later), "已提交减仓"))
            store.save(db, account)
        self.sim = greedy.Simulation(self.db)
        sold = self.run_frame(later, quote(later), version=3)
        self.assertEqual(sold["day_pnl"], sold["equity"]-view["equity"])
        self.assertIn("已提交减仓", sold["fills"][0]["reason"])

    def test_history_outage_only_skips_that_source(self):
        other = self.source("b", "dragon_board")
        self.pick(other, self.q)
        other.db_path = other.db_path.with_name("missing.sqlite3")
        with self.assertLogs("greedy", level="ERROR"):
            view = self.run_frame(self.start, self.q, agents=[other, self.a])
        self.assertIn("跳过 1 个", view["reason"])
        self.assertEqual(view["position"]["agent"], self.a.spec.name)
        self.assertFalse(other.db_path.exists())

    def test_first_partial_exit_liquidates_even_if_ranking_fails(self):
        trend = self.source("t", "trend_t")
        trend.strategy.params.update(t_frac=.25)
        self.pick(trend, self.q)
        start = self.run_frame(self.start, self.q, agents=[trend])
        tomorrow = self.start + timedelta(days=1)
        with (patch.object(self.sim, "_boards", side_effect=sqlite3.OperationalError()),
              self.assertLogs("greedy", level="ERROR")):
            sold = self.run_frame(tomorrow, quote(tomorrow, 10400), agents=[trend])
        self.assertIn("冲高做T卖出 25%", sold["fills"][0]["reason"])
        self.assertEqual(sold["fills"][0]["qty"], start["position"]["qty"])
        self.assertIsNone(sold["position"])
        self.assertFalse(trend.strategy.t_open)

    def test_history_uses_confirmed_exits_and_updates_incrementally(self):
        now = self.start - timedelta(days=4)
        account = self.a.account
        with closing(store.connect(self.a.db_path)) as db:
            with db:
                f = account.buy(now, quote(now), "样本 · 开仓强度 70/100", "样本")
                store.write_fill(db, f)
                store.save(db, account)
            self.assertEqual(self.sim._history(self.a)["trades"], 0)
            later = now + timedelta(days=1)
            with db:
                f = account.sell(later, quote(later, 10100), "样本")
                store.write_fill(db, f)
                store.save(db, account)
            history = self.sim._history(self.a)
            self.assertEqual((history["wins"], history["trades"]), (1, 1))
            with patch.object(store, "connect", side_effect=AssertionError("序号未变，无须重新读取")):
                pick = self.run_frame(self.start, self.q)["ranked"][0]
            self.assertEqual((pick["trades"], pick["wins"]), (1, 1))
            self.assertGreater(pick["adjusted_bp"], 5000)

    def test_atomic_rollback_and_bad_balance_does_not_reset_account(self):
        with patch.object(store, "save", side_effect=sqlite3.OperationalError()):
            with self.assertRaises(sqlite3.OperationalError):
                self.run_frame(self.start, self.q)
        self.assertIsNone(self.sim.view)
        self.assertEqual(self.sim.account.cash, INITIAL)
        self.assertEqual(greedy.Simulation(self.db).fills, [])
        self.run_frame(self.start, self.q)
        with self.db:
            self.db.execute("UPDATE fills SET cash=0")
        with self.assertRaises(ValueError):
            greedy.Simulation(self.db)
        self.assertEqual(store.load(self.db).seq, 1)

    def test_only_overview_carries_published_simulation(self):
        master = Master([self.a], self.cache)
        with (patch.object(master, "_db_status", return_value={}),
              patch.object(master, "_uni_status", return_value={})):
            before = master.dashboard_key(("", "overview"))
            master.greedy = self.run_frame(self.start, self.q)
            self.assertNotEqual(master.dashboard_key(("", "overview")), before)
            page = master.overview()
            self.assertEqual(page["greedy"]["equity"], master.greedy["equity"])
            self.assertNotIn("params", json.dumps(page["greedy"]))
            self.assertEqual(len(page["agents"]), 1)
            self.assertTrue(all(len(rows) == 1 for rows in page["rankings"].values()))
            self.assertNotIn("greedy", master.agent_detail("a"))
            self.assertFalse(page["fills"])
