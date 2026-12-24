"""桌面盯盘集成测试。行情和时钟全部本地构造，真实个体仅打开临时账本。"""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arena import clock, databank, market, store, watch_picker
from arena.agent import Agent
from arena.config import DEFAULT_AGENTS, TICK_SECONDS
from arena.watch_board import WatchBoard


class WatchBoardTests(unittest.TestCase):
    a, b = "601398", "601988"

    def setUp(self):
        self.now = datetime(2026, 12, 21, 10, 0, tzinfo=clock.CN)
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.cache = market.QuoteCache()
        self.master = SimpleNamespace(agents=[], quote_cache=self.cache)
        self.board = WatchBoard(self.master)
        self.bars = {}
        self.trading = True
        for p in (patch.object(clock, "clock", side_effect=lambda: self.now),
                  patch.object(clock, "cached_calendar_day",
                               side_effect=lambda day: (self.trading, "test")),
                  patch.object(databank, "history_all", return_value=self.bars),
                  patch.object(self.cache, "get", side_effect=AssertionError("不得另行拉取行情"))):
            p.start()
            self.addCleanup(p.stop)

    def agent(self, key):
        profile = next(s for s in DEFAULT_AGENTS if s.id == key)
        spec = SimpleNamespace(id=key, name=profile.name, market=profile.market,
                               strategy=profile.strategy, params=deepcopy(profile.params),
                               db_path=lambda: self.folder / (key + ".sqlite3"))
        agent = Agent(spec, self.cache, threading.Event())
        agent.db = store.connect(agent.db_path)
        self.addCleanup(agent.db.close)
        agent.report_pool.enable(True)
        self.addCleanup(agent.report_pool.enable, False)
        agent.account = store.load(agent.db)
        agent.last_day = agent.account.day = self.now.date().isoformat()
        agent.last_cycle_at = time.monotonic()
        with agent.db:
            store.save(agent.db, agent.account)
        self.master.agents.append(agent)
        return agent

    def quote(self, code, last=10800, **fields):
        return replace(market.Quote(code, int(self.now.timestamp()), "样本" + code,
                                    last, 10000, 10300, 11000, 9800, last - 1, last,
                                    10000, 10000, 1000000, 10300000), **fields)

    def frame(self, *quotes):
        self.cache.last = {q.code: q for q in quotes}
        self.cache.frame_version += 1
        self.cache.wall = int(self.now.timestamp())
        for q in quotes:
            self.bars.setdefault(q.code, [dict(day=(self.now - timedelta(days=d)).date().isoformat(),
                                               close=10000, high=10000, volume=500000)
                                           for d in range(25, 0, -1)])

    def buy(self, agent, code, when, budget=1000000):
        q = self.quote(code, 10000, ts=int(when.timestamp()))
        f = agent.account.buy(when, q, "建仓", agent.strategy.name, budget=budget)
        self.assertIsNotNone(f)
        with agent.db:
            store.write_fill(agent.db, f)
            store.save(agent.db, agent.account)

    def tick(self, agent):
        with patch.object(agent, "_calendar", return_value=(True, "test")), \
             patch.object(agent, "_frame", return_value=self.cache.last), \
             patch.object(agent, "_load_bars", return_value=self.bars):
            agent._tick()
        self.assertTrue(store.verify(agent.db))

    def test_all_agents_isolated_read_only_and_market_scoped(self):
        agents = [self.agent(s.id) for s in DEFAULT_AGENTS]
        self.frame(self.quote(self.a), self.quote(self.b, 10000),
                   self.quote("513050", 10300, kind="etf", high=10500))
        for a in agents:
            with self.subTest(agent=a.spec.id):
                before = a.account.snapshot()
                version = a.db.execute("PRAGMA data_version").fetchone()[0]
                with patch.object(a.strategy, "decide", side_effect=AssertionError("不得调用在用实例")), \
                     patch.object(a, "_execute_all", side_effect=AssertionError("不得撮合")):
                    row = self.board.get(a.spec.id)
                self.assertEqual(len(row["agents"]), 12)
                self.assertEqual((row["agent"], row["mode"]), (a.spec.id, "live"))
                self.assertTrue(row["window"])
                if row["entry"]:
                    self.assertEqual(row["entry"]["quote"]["kind"], a.market_kind)
                    self.assertTrue(row["entry"]["basis"])
                else:
                    self.assertTrue(row["reason"])
                self.assertEqual(row["fills"], [])
                self.assertEqual(a.account.snapshot(), before)
                self.assertEqual(store.load(a.db).snapshot(), before)
                self.assertEqual(a.db.execute("PRAGMA data_version").fetchone()[0], version)
                self.assertEqual(a.decision_runs, 0)

    def test_off_session_and_holiday_only_review_snapshot(self):
        self.agent("tail")
        for hour, minute, trading in ((8, 50, True), (11, 30, True), (12, 59, True),
                                      (15, 0, True), (10, 0, False)):
            with self.subTest(hour=hour, minute=minute, trading=trading):
                self.now = self.now.replace(hour=hour, minute=minute)
                self.trading = trading
                self.frame(self.quote(self.a))
                row = self.board.get("tail", self.a)
                self.assertEqual(row["mode"], "history")
                self.assertFalse(row["entry"]["quote"]["fresh"])
                self.assertFalse(row["pin"]["fresh"])
                self.assertEqual(row["entry"]["stage"], "快照预选")
                self.assertEqual((row["entry"]["at"], row["entry"]["price"]), (0, 0))
                self.assertFalse(row["events"] or row["exits"] or row["fills"])
                if not trading:
                    self.assertFalse(row["next_at"])

    def test_auction_preview_tail_window_then_closed(self):
        self.agent("tail")
        due = int(self.now.replace(hour=14, minute=50).timestamp())
        for h, m, mode, stage, at in ((9, 25, "preview", "买入预选", due),
                                      (14, 48, "live", "买入预选", due),
                                      (14, 50, "live", "买入待核", None),
                                      (14, 57, "live", "仅观察", 0)):
            with self.subTest(time=(h, m)):
                self.now = self.now.replace(hour=h, minute=m)
                self.frame(self.quote(self.a, ask=10810))
                row = self.board.get("tail")
                entry = row["entry"]
                self.assertEqual((row["mode"], entry["stage"]), (mode, stage))
                if at is not None:
                    self.assertEqual(entry["at"], at)
                else:
                    self.assertTrue(row["now"] < entry["at"] <= row["now"] + TICK_SECONDS)
                if stage.startswith("买入"):
                    self.assertEqual(entry["price"], 10810)
                self.assertFalse(row["fills"] or row["events"])

    def test_waiting_and_expiration_suppress_new_signals_even_in_same_frame(self):
        a = self.agent("tail")
        self.assertEqual(self.board.get("tail")["mode"], "waiting")
        self.frame(self.quote(self.a, ts=int(self.now.timestamp()) - 60))
        self.trading = None
        self.assertEqual(self.board.get("tail")["mode"], "waiting")
        self.trading = True
        a.last_error = "test"
        self.assertEqual(self.board.get("tail")["mode"], "waiting")
        a.last_error = ""
        self.assertIsNotNone(self.board.get("tail")["entry"])
        self.now += timedelta(seconds=1)
        row = self.board.get("tail")
        self.assertEqual(row["mode"], "stale")
        self.assertIsNone(row["entry"])
        self.frame(self.quote(self.a))
        self.cache.wall -= 61
        row = self.board.get("tail", self.a)
        self.assertEqual(row["mode"], "stale")
        self.assertFalse(row["pin"]["fresh"])
        self.assertIsNone(row["entry"])

    def test_cache_and_pin_are_independent_and_scoped(self):
        self.agent("tail")
        self.frame(self.quote(self.a), self.quote(self.b, 10700),
                   self.quote("513050", kind="etf"))
        with patch.object(watch_picker, "pick", wraps=watch_picker.pick) as choose:
            first = self.board.get("tail", self.b)
            second = self.board.get("tail", self.a)
            self.assertEqual(first["entry"], second["entry"])
            self.assertEqual(first["entry"]["quote"]["code"], self.a)
            self.assertEqual((first["pin"]["code"], first["pin"]["pct"]), (self.b, 7.0))
            self.assertEqual(second["pin"]["code"], self.a)
            self.assertIsNone(self.board.get("tail", "513050")["pin"])
            self.assertEqual(choose.call_count, 1)
            self.frame(self.quote(self.a, 9900), self.quote(self.b))
            moved = self.board.get("tail", self.a)
            self.assertEqual(moved["entry"]["quote"]["code"], self.b)
            self.assertEqual(moved["pin"]["pct"], -1.0)
            self.assertEqual(choose.call_count, 2)
        for bad in ("123", "1234567", "A01234", "１２３４５６"):
            with self.assertRaises(ValueError):
                self.board.get("tail", bad)
        with self.assertRaises(KeyError):
            self.board.get("unknown")

    def test_holding_trigger_precedes_scheduled_review_and_t1(self):
        a = self.agent("tail")
        self.buy(a, self.a, self.now)
        self.buy(a, self.b, self.now - timedelta(days=3))
        self.buy(a, "600003", self.now - timedelta(days=3))
        self.frame(self.quote(self.a), self.quote(self.b, 10000), self.quote("600003", 9900),
                   self.quote("600004", 10600))
        row = self.board.get("tail")
        self.assertEqual(row["entry"]["quote"]["code"], "600004")
        triggered, scheduled, locked = row["exits"]
        self.assertEqual((triggered["code"], triggered["side"], triggered["at"]),
                         ("600003", "卖出", row["now"]))
        self.assertEqual(triggered["price"], 9899)
        self.assertGreater(scheduled["at"], row["now"])
        self.assertEqual((locked["side"], locked["price"], locked["at"]), ("观察", 0, 0))
        self.assertFalse(row["fills"] or row["events"])

    def test_gap_keeps_selected_holding_without_sell_event_or_new_cost(self):
        a = self.agent("gap")
        self.buy(a, self.a, self.now - timedelta(days=3))
        pos = a.account.positions[self.a]
        initial = (pos.qty, pos.cost, pos.buy_ts, a.account.cash, a.account.seq)
        self.frame(self.quote(self.a, 10500, opening=10530))
        with patch.object(a.strategy, "decide", side_effect=AssertionError("预览不得操作个体策略")):
            preview = self.board.get("gap")["exits"][0]
            self.assertEqual(preview["side"], "观察")
            self.assertIn("保留原仓", preview["condition"])
        self.tick(a)
        self.assertEqual((pos.qty, pos.cost, pos.buy_ts, a.account.cash, a.account.seq), initial)
        self.assertIs(a.account.positions[self.a], pos)
        self.assertNotIn(self.a, a.watchlist)
        self.assertNotIn(self.a, a.first_sells)
        self.assertIn("保留原仓", a.last_decision.thought)
        row = self.board.get("gap")
        self.assertFalse(row["events"] or row["fills"] or row["entry"])
        self.assertEqual(row["exits"][0]["side"], "观察")
        self.assertIn("保留原仓", row["exits"][0]["condition"])
        # 下一帧开仓条件消失，原止盈可以正常执行。
        self.now += timedelta(seconds=10)
        self.frame(self.quote(self.a, 10500, opening=10650))
        self.tick(a)
        self.assertNotIn(self.a, a.account.positions)
        self.assertEqual(a.first_sells[self.a][1], "高开目标达成")
        self.assertEqual(self.board.get("gap")["fills"][0]["side"], "卖出")
        # 更晚一帧独立重新入选，即使价高于上次卖价也按原策略买入。
        self.now += timedelta(seconds=20)
        self.frame(self.quote(self.a, 10700, opening=10650))
        self.tick(a)
        self.assertEqual(a.account.seq, initial[4] + 2)
        self.assertIn(self.a, a.account.positions)
        self.assertEqual(self.board.get("gap")["fills"][-1]["side"], "买入")

    def test_gap_retention_does_not_block_other_orders_or_keep_stale_signals(self):
        a = self.agent("gap")
        for c in (self.a, self.b):
            self.buy(a, c, self.now - timedelta(days=3))
        self.frame(self.quote(self.a, 10500, opening=10530),
                   self.quote(self.b, 9600, low=9500), self.quote("600003", 10600))
        self.tick(a)
        self.assertEqual(set(a.account.positions), {self.a, "600003"})
        self.assertIn("保留原仓", a.last_decision.detail)
        self.assertEqual(set(a.first_sells), {self.b})
        self.assertEqual(set(a.watchlist), {"600003"})
        self.now = self.now.replace(minute=10)
        self.frame(self.quote(self.a, 10500, opening=10530), self.quote("600003", 10600))
        self.tick(a)
        self.assertNotIn(self.a, a.account.positions)
        self.assertFalse(a.retained[1])

    def test_no_ask_no_budget_no_slot_no_promised_trade(self):
        agent = self.agent("dragon")
        self.frame(self.quote(self.a, ask=0))
        missing = self.board.get("dragon")["entry"]
        self.assertEqual((missing["stage"], missing["at"], missing["price"]), ("仅候选", 0, 0))
        self.assertIn("卖一", missing["note"])
        self.frame(self.quote(self.a))
        self.buy(agent, self.b, self.now, budget=30000000)
        no_cash = self.board.get("dragon")["entry"]
        self.assertEqual((no_cash["stage"], no_cash["at"]), ("仅候选", 0))
        self.assertIn("一手", no_cash["note"])
        self.assertTrue(store.verify(agent.db))

    def test_full_portfolio_has_no_new_slot(self):
        full = self.agent("dragon")
        self.frame(self.quote(self.a))
        for n in range(10):
            self.buy(full, str(600001 + n), self.now, budget=300000)
        no_room = self.board.get("dragon")["entry"]
        self.assertEqual((no_room["stage"], no_room["at"]), ("仅候选", 0))
        self.assertIn("名额", no_room["note"])
        self.assertTrue(store.verify(full.db))

    def test_full_board_keeps_single_holding_as_watch_target(self):
        a = self.agent("qpair")
        self.frame(self.quote(self.a), self.quote(self.b, 10750))
        first = self.board.get("qpair")
        self.assertEqual(first["name"], "全仓打板")
        self.assertEqual(first["entry"]["stage"], "买入待核")
        self.assertEqual(first["entry"]["quote"]["code"], self.a)
        self.tick(a)
        done = self.board.get("qpair")
        self.assertEqual(done["entry"]["stage"], "成交")
        self.assertEqual(list(a.account.positions), [self.a])
        self.frame(self.quote(self.a), self.quote(self.b, 10900))
        for decided in (False, True):
            if decided:
                self.tick(a)
            row = self.board.get("qpair")
            self.assertIsNone(row["entry"])
            self.assertEqual(row["next_at"], 0)
            self.assertEqual([r["code"] for r in row["exits"]], [self.a])
            self.assertIn("T+1", row["exits"][0]["condition"])
            self.assertEqual(a.account.seq, 1)
        self.now = self.now.replace(hour=12)
        row = self.board.get("qpair")
        self.assertIsNone(row["entry"])
        self.assertEqual(row["next_at"], 0)
        self.assertEqual(row["exits"][0]["side"], "观察")
        self.assertFalse(row["exits"][0]["quote"]["fresh"])

    def test_full_board_sell_hint_follows_holding_until_liquidation(self):
        a = self.agent("qpair")
        self.buy(a, self.a, self.now - timedelta(days=3))
        self.frame(self.quote(self.a, 9300, low=9200), self.quote(self.b))
        row = self.board.get("qpair")
        self.assertIsNone(row["entry"])
        self.assertEqual([r["code"] for r in row["exits"]], [self.a])
        self.assertEqual(row["exits"][0]["side"], "卖出")
        self.tick(a)
        self.assertFalse(a.account.positions)
        self.frame(self.quote(self.b))
        self.assertEqual(self.board.get("qpair")["entry"]["stage"], "买入待核")

    def test_same_frame_actual_first_overrides_reselection_then_expires(self):
        a = self.agent("dragon")
        self.frame(self.quote(self.a), self.quote(self.b, 10750))
        self.assertEqual(self.board.get("dragon")["entry"]["stage"], "买入待核")
        self.tick(a)
        self.assertEqual(a.account.seq, 2)
        with patch.object(watch_picker, "pick", side_effect=AssertionError("已决策不得重新预选")):
            done = self.board.get("dragon")
        self.assertEqual(done["entry"]["stage"], "成交")
        self.assertEqual(done["entry"]["quote"]["code"], self.a)
        self.assertEqual(done["entry"]["price"], 10800)
        self.assertEqual(done["entry"]["at"], 0)
        self.assertEqual([r["code"] for r in done["fills"]], [self.a])
        self.frame(self.quote(self.a), self.quote(self.b))
        after = self.board.get("dragon")
        self.assertIsNone(after["entry"])
        self.assertFalse(after["events"])
        self.assertTrue(after["fills"])
        self.now += timedelta(seconds=60)
        self.assertFalse(self.board.get("dragon")["fills"])
        self.assertEqual(a.account.seq, 2)

    def test_sealed_quote_only_recorded_as_candidate(self):
        a = self.agent("dragon")
        self.frame(self.quote(self.a, ask=0))
        self.tick(a)
        row = self.board.get("dragon")
        self.assertEqual(row["entry"]["stage"], "仅候选")
        self.assertEqual((row["entry"]["at"], row["entry"]["price"]), (0, 0))
        self.assertIn("卖一", row["entry"]["note"])
        self.assertFalse(row["fills"])
        self.assertEqual(a.account.seq, 0)

    def test_rejected_first_keeps_reason_not_a_fill(self):
        a = self.agent("dragon")
        self.buy(a, self.b, self.now, budget=30000000)
        self.frame(self.quote(self.a))
        self.tick(a)
        row = self.board.get("dragon")
        self.assertEqual(row["entry"]["stage"], "未成交")
        self.assertIn("一手", row["entry"]["note"])
        self.assertFalse(row["fills"])
        self.assertEqual(a.account.seq, 1)
