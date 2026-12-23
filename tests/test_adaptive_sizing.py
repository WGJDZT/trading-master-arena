"""真实策略与撮合的仓位回归。行情由测试构造，每个个体只使用独立的内存库。"""
import sqlite3
import threading
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from arena import clock, market, sizing, store
from arena.account import charges, money
from arena.agent import Agent
from arena.config import DEFAULT_AGENTS, INITIAL_CENTS, MAX_POSITIONS
from arena.strategies import Decision


class AdaptiveSizingTests(unittest.TestCase):
    now = datetime(2026, 12, 21, 10, tzinfo=clock.CN)
    base = "600001"

    def agent(self, agent_id="low"):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.executescript(store.SCHEMA)
        # 只取静态清单中的策略定义。正式版 db_path() 会创建目录，测试不调用它。
        profile = next(s for s in DEFAULT_AGENTS if s.id == agent_id)
        spec = SimpleNamespace(id=profile.id, strategy=profile.strategy,
                               params=dict(profile.params), market=profile.market,
                               db_path=lambda: ":memory:")
        a = Agent(spec, market.QuoteCache(), threading.Event())
        a.db, a.account = db, store.load(db)
        with patch.object(clock, "clock", return_value=self.now):
            a._bootstrap()
        return a

    def quote(self, code, price=5050, when=None):
        return market.Quote(code, int((when or self.now).timestamp()), code,
                            price, price, price, price, price, price, price,
                            100000, 100000, 1000000, price * 1000)

    def seed(self, a, qty, code=base, days=3):
        """通过正常成交准备旧仓，模拟新限额启用前的持仓。"""
        when = self.now - timedelta(days=days)
        amount = money(10000, qty)
        f = a.account.buy(when, self.quote(code, 10000, when), "原始建仓", a.strategy.name,
                          budget=amount + sum(charges("买入", amount)))
        self.assertEqual(f.qty, qty)
        with a.db:
            store.write_fill(a.db, f)
            store.save(a.db, a.account)

    def tick(self, a, frame):
        # 低位挖掘贴均线。趋势做 T 站上均线。两者的现价均等于日内均价。
        bars = {c: [{"close": q.last - (100 if a.spec.strategy == "trend_t" else 0),
                     "high": q.last}] * 21
                for c, q in frame.items()}
        a.quotes.frame_version += 1
        with patch.object(clock, "clock", return_value=self.now), \
             patch.object(a, "_calendar", return_value=(True, "test")), \
             patch.object(a, "_load_bars", return_value=bars), \
             patch.object(a.quotes, "get", return_value=frame):
            a._tick()

    def today(self, a):
        self.assertTrue(store.verify(a.db))
        # 非成交帧只更新内存中的盯市峰值和回撤。核对撮合产生的资金及持仓。
        saved = store.load(a.db)
        self.assertEqual((saved.seq, saved.cash), (a.account.seq, a.account.cash))
        self.assertEqual({c: p.qty for c, p in saved.positions.items()},
                         {c: p.qty for c, p in a.account.positions.items()})
        return list(a.db.execute("SELECT * FROM fills WHERE day=? ORDER BY id",
                                 (self.now.date().isoformat(),)))

    def test_cold_start_uses_signal_and_same_batch_rank_not_completed_trade_count(self):
        frame = {str(c): self.quote(str(c)) for c in range(600010, 600024)}
        for agent_id, limit in (("low", MAX_POSITIONS), ("trend", 6)):
            with self.subTest(agent_id=agent_id):
                a = self.agent(agent_id)
                self.tick(a, frame)
                first = self.today(a)
                self.assertEqual(len(first), limit)
                self.assertEqual(len({f["code"] for f in first}), limit)
                equity = INITIAL_CENTS
                for held, f in enumerate(first):
                    self.assertEqual(f["side"], "买入")
                    row = a.watchlist[f["code"]]
                    self.assertEqual(row["rank"], held+1)
                    self.assertIn(f"开仓强度 {row['strength']}/100", f["reason"])
                    budget = sizing.plan(dict(wins=0, trades=0, symbols={}), equity,
                                         equity, held, strategy=a.spec.strategy,
                                         strength=row["strength"], rank=held+1)["budget"]
                    self.assertEqual(f["qty"], a.account.max_position_qty(f["price"], budget))
                    equity -= f["fee"] + f["impact"]
                self.assertGreater(first[0]["amount"], first[-1]["amount"])
                for _ in range(3):
                    self.tick(a, frame)
                self.assertEqual(self.today(a), first)
                self.assertGreaterEqual(len(a.watchlist), limit)

    def test_rate_is_smoothed_and_budget_increases_monotonically(self):
        for trend, ceiling in ((False, MAX_POSITIONS), (True, 6)):
            previous = None
            for wins in range(51):
                history = dict(wins=wins, trades=50, symbols={self.base: dict(wins=wins, trades=50)})
                p = sizing.plan(history, INITIAL_CENTS, INITIAL_CENTS, 0, trend=trend, code=self.base)
                self.assertEqual(p["adjusted_bp"], p["rate_bp"])
                self.assertEqual(p["rate_bp"], (wins + 4) * 10000 // 58)
                self.assertEqual(p["limit"], ceiling)
                self.assertLessEqual(p["budget"], INITIAL_CENTS * p["cap_bp"] // 10000)
                if previous:
                    self.assertGreater(p["budget"], previous["budget"])
                    self.assertGreaterEqual(p["limit"], previous["limit"])
                previous = p
            self.assertEqual(previous["limit"], ceiling)

    def test_one_win_is_not_a_certain_win_or_a_large_allocation(self):
        h = dict(wins=1, trades=1, symbols={self.base: dict(wins=1, trades=1)})
        p = sizing.plan(h, INITIAL_CENTS, INITIAL_CENTS, 0, code=self.base)
        self.assertEqual(p["adjusted_bp"], 5555)
        neutral = sizing.plan(dict(wins=0, trades=0, symbols={}), INITIAL_CENTS, INITIAL_CENTS, 0)
        self.assertLess(p["budget"], neutral["budget"] * 1.1)

    def test_execution_rechecks_cap_for_excess_queued_orders_on_every_agent(self):
        # 绕过选股直接提交过量的新仓意图，验证撮合层也能独立守住限额。
        for profile in DEFAULT_AGENTS:
            with self.subTest(agent_id=profile.id):
                a = self.agent(profile.id)
                first = 513000 if a.t0 else 600001
                frame = {str(c): replace(self.quote(str(c)), kind=profile.market)
                         for c in range(first, first + MAX_POSITIONS)}
                orders = [Decision("买入", code, strength=0) for code in frame]
                a._execute_all(self.now, orders, frame)
                expected = {"trend": 6, "qpair": 1}.get(profile.id, MAX_POSITIONS)
                self.assertEqual(len(self.today(a)), expected)

    def test_live_equity_cash_floor_when_the_last_purchase_is_constrained(self):
        for agent_id, qty, reserve_pct in (("low", 26500, 8), ("trend", 17000, 40)):
            with self.subTest(agent_id=agent_id):
                a = self.agent(agent_id)
                self.seed(a, qty)
                frame = {self.base: self.quote(self.base, 10200),
                         "600002": self.quote("600002"), "600003": self.quote("600003")}
                self.tick(a, frame)
                self.tick(a, frame)
                self.assertEqual(len(self.today(a)), 1)
                self.assertGreaterEqual(a.account.cash * 100,
                                        a.account.marked_equity(frame) * reserve_pct)

    def test_duplicate_open_order_never_adds_to_a_position(self):
        a = self.agent()
        frame = {self.base: self.quote(self.base)}
        order = Decision("买入", self.base, "信号")
        a._execute_all(self.now, [order, order], frame)
        a._execute_all(self.now, [order], frame)
        fills = self.today(a)
        self.assertEqual(len(fills), 1)
        self.assertEqual(a.account.positions[self.base].qty, fills[0]["qty"])

    def test_dragon_real_signal_spread_limit_and_unavailable_ask(self):
        a = self.agent("dragon")
        frame = {}
        for i, px in enumerate((10990, 10970, 10930, 10800, 10720)):
            code = str(600001+i)
            frame[code] = replace(self.quote(code, px), opening=10200, prev=10000,
                                  amount=10200000, high=10990, low=10100, ask=px if i else 0)
        a.quotes.frame_version += 1
        with patch.object(clock, "clock", return_value=self.now), \
             patch.object(a, "_calendar", return_value=(True, "test")), \
             patch.object(a, "_load_bars", return_value={}), \
             patch.object(a.quotes, "get", return_value=frame):
            a._tick()
        buys = self.today(a)
        self.assertEqual(len(buys), 4)
        self.assertEqual(len(a.last_decisions), 4, "封死无卖一只备案，不进入撮合")
        self.assertEqual(a.last_decision.action, "买入")
        self.assertEqual(a.watchlist["600001"]["rank"], 0)
        self.assertEqual(a.watchlist["600002"]["rank"], 1)
        self.assertGreater(buys[0]["amount"], buys[-1]["amount"] * 1.5)
        self.assertGreater(sum(f["amount"] for f in buys), INITIAL_CENTS * .5)
        self.assertLessEqual(max(f["amount"] for f in buys), INITIAL_CENTS * .30)
        self.assertGreaterEqual(a.account.cash, 0)
        self.assertEqual(a._entry_plan(frame)["cash_floor"], 0)
        self.assertEqual(a.watch_event["items"][0]["code"], buys[0]["code"])

    def test_full_board_reuses_seat_but_not_pair_parameters(self):
        a = self.agent("qpair")
        self.assertEqual(a.spec.strategy, "full_board")
        old = dict(engine="pair_trading", universe=["600001", "600002"],
                   stop_bp=200, target_bp=400)
        with a.db:
            store.put(a.db, "params", old)
        with patch.object(clock, "clock", return_value=self.now):
            a._bootstrap()
        self.assertEqual(a.strategy.params, dict(min_pct=700, max_pct=980, stop_bp=-500,
                                                 max_hold_days=1))
        self.assertEqual(store.meta(a.db, "params"), old)
        self.assertFalse(self.today(a))
        for _ in range(15):
            tuned, _ = a.strategy.tune(dict(trades=8, win_rate=20))
        self.assertLess(tuned["min_pct"], tuned["max_pct"])
        self.assertGreater(tuned["min_pct"], 700)
        with a.db:
            store.put(a.db, "params", tuned)
        b = self.agent("qpair")
        b.db = a.db
        b.account = store.load(a.db)
        with patch.object(clock, "clock", return_value=self.now):
            b._bootstrap()
        self.assertEqual(b.strategy.params, tuned)

    def test_full_board_round_trip_only_one_position_and_all_affordable_lots(self):
        a = self.agent("qpair")
        frame = {code: replace(self.quote(code, px), prev=10000, ask=ask)
                 for code, px, ask in (("600001", 10980, 0), ("600002", 10950, 10950),
                                       ("600003", 10880, 10880))}
        key = "600002"
        self.tick(a, frame)
        buy, = self.today(a)
        self.assertEqual(buy["code"], key)
        self.assertIn("全仓打板", buy["reason"])
        self.assertIn("目标 100.00%", buy["reason"])
        self.assertEqual(set(a.account.positions), {key})
        self.assertEqual(buy["qty"] % 100, 0)
        self.assertGreaterEqual(a.account.cash, 0)
        next_lot = money(buy["price"], buy["qty"] + 100)
        self.assertGreater(next_lot + sum(charges("买入", next_lot)), INITIAL_CENTS)
        self.assertEqual(a._entry_plan(frame)["budget"], 0)
        # 持有时出现新的高分票，已有持仓同时跌破止损，T+1 当日仍不动。
        frame[key] = self.quote(key, 10000)
        frame["600004"] = replace(self.quote("600004", 10980), prev=10000)
        self.tick(a, frame)
        self.assertEqual(len(self.today(a)), 1)
        self.assertIn("上限", a._execute_one(self.now, Decision("买入", "600004"), frame))
        # 次日先检查封死无买一，再恢复可卖报价。清仓后下一帧才重新选股。
        self.now += timedelta(days=1)
        frame = {k: replace(v, ts=int(self.now.timestamp())) for k, v in frame.items()}
        frame[key] = replace(self.quote(key, 9000), prev=10000, bid=0)
        self.tick(a, frame)
        self.assertEqual(self.today(a), [])
        frame[key] = self.quote(key, 10000)
        self.tick(a, frame)
        sale, = self.today(a)
        self.assertEqual((sale["side"], sale["code"], sale["qty"]), ("卖出", key, buy["qty"]))
        self.assertFalse(a.account.positions)
        remaining = a.account.cash
        self.tick(a, frame)
        new = self.today(a)[1]
        self.assertEqual(new["code"], "600004")
        self.assertEqual(new["qty"], a.account.max_position_qty(new["price"], remaining))
        self.assertEqual(len(a.account.positions), 1)

    def test_full_board_transaction_failure_does_not_publish_buy_or_sale(self):
        a = self.agent("qpair")
        for offset, side in enumerate(("买入", "卖出")):
            now = self.now + timedelta(days=offset)
            frame = {self.base: self.quote(self.base, when=now)}
            order = Decision(side, self.base)
            before = a.account.snapshot()
            with patch.object(store, "save", side_effect=sqlite3.OperationalError("模拟中断")):
                with self.assertRaises(sqlite3.OperationalError):
                    a._execute_one(now, order, frame)
            self.assertEqual(a.account.snapshot(), before)
            self.assertEqual(store.load(a.db).snapshot(), before)
            self.assertTrue(store.verify(a.db))
            self.assertEqual(a._execute_one(now, order, frame).side, side)
        self.assertFalse(a.account.positions)
        self.assertTrue(store.verify(a.db))

    def test_full_board_enters_only_inside_range_and_with_valid_ask(self):
        for px, ask, accepted in ((10699, 10699, False), (10700, 10700, True),
                                  (10980, 10980, True), (10981, 10981, False),
                                  (10980, 0, False), (10980, 10990, False)):
            with self.subTest(px=px, ask=ask):
                a = self.agent("qpair")
                self.tick(a, {self.base: replace(self.quote(self.base, px), prev=10000, ask=ask)})
                self.assertEqual(bool(self.today(a)), accepted)

    def test_signal_can_outweigh_order_without_forcing_full_exposure(self):
        hist = dict(wins=4, trades=11, symbols={})
        for key in sizing.PROFILES:
            args = dict(strategy=key, code="600001")
            low = sizing.plan(hist, INITIAL_CENTS, INITIAL_CENTS, 0, strength=10, rank=1, **args)
            high = sizing.plan(hist, INITIAL_CENTS, INITIAL_CENTS, 1, strength=94, rank=2, **args)
            if key == "full_board":
                self.assertEqual((low["limit"], low["cash_floor"], low["budget"]), (1, 0, INITIAL_CENTS))
                self.assertEqual((high["room"], high["budget"]), (0, 0))
                continue
            self.assertGreater(high["budget"], low["budget"]*1.5, key)
            self.assertLessEqual(high["weight_bp"], high["cap_bp"])
            self.assertEqual(low["limit"], 6 if key == "trend_t" else 10)
        self.assertEqual(sizing.plan(hist, INITIAL_CENTS, INITIAL_CENTS, 0, strength=0,
                                     strategy="dragon_board")["weight_bp"], 600)

    def test_strong_signals_stay_distinct_even_after_a_winning_streak(self):
        for spec in DEFAULT_AGENTS:
            key = sizing.profile(spec.strategy, spec.params)
            for wins in (0, 25, 50):
                history = dict(wins=wins, trades=50, symbols={})
                plans = [sizing.plan(history, INITIAL_CENTS, INITIAL_CENTS, 0,
                                     strategy=key, strength=score) for score in (25, 50, 75, 90, 100)]
                weights = [p["weight_bp"] for p in plans]
                with self.subTest(key=key, wins=wins):
                    if key == "full_board":
                        self.assertEqual(weights, [10000]*5)
                        self.assertEqual([p["budget"] for p in plans], [INITIAL_CENTS]*5)
                        continue
                    self.assertEqual(weights, sorted(set(weights)))
                    self.assertLessEqual(weights[-1], plans[-1]["cap_bp"])
                    self.assertGreater(weights[-1], weights[0])

    def test_priority_affects_same_round_only_and_never_consumes_reserved_cash(self):
        for key in ("gap_momentum", "momentum_break", "tail_overnight"):
            with self.subTest(key=key):
                def allocation(rank, held):
                    return sizing.plan(sizing.summarize([]), INITIAL_CENTS, INITIAL_CENTS, held,
                                       strategy=key, rank=rank, strength=70)
                top = allocation(1, 0)
                self.assertEqual(top["budget"], allocation(1, 3)["budget"])
                self.assertGreater(top["budget"], allocation(2, 1)["budget"] * 1.18)
        for key in sizing.PROFILES:
            cash, cover = INITIAL_CENTS // 5, INITIAL_CENTS // 20
            p = sizing.plan(sizing.summarize([]), INITIAL_CENTS, cash, 0, strategy=key,
                            cover=cover, strength=100)
            self.assertLessEqual(p["budget"], max(0, cash - cover - p["cash_floor"]))

    def test_low_vol_budget_not_ranked_by_stock_code(self):
        h = dict(wins=0, trades=0, symbols={})
        def weight(score, rank):
            return sizing.plan(h, INITIAL_CENTS, INITIAL_CENTS, 0, strategy="volatility",
                               strength=score, rank=rank)["weight_bp"]
        self.assertEqual(weight(60, 1), weight(60, 10))
        self.assertGreater(weight(95, 10), weight(60, 1))

    def test_unquoted_pick_does_not_block_last_slot(self):
        a = self.agent()
        for i in range(MAX_POSITIONS-1):
            self.seed(a, 100, str(600100+i))
        self.tick(a, {"600001": replace(self.quote("600001"), ask=0),
                      "600002": self.quote("600002")})
        self.assertEqual(a.watchlist["600001"]["rank"], 0)
        self.assertEqual(a.watchlist["600002"]["rank"], 1)
        self.assertEqual([r["code"] for r in self.today(a)], ["600002"])

    def test_closed_results_belong_to_each_agent_and_symbol(self):
        sizes = []
        for won in (False, True):
            a = self.agent()
            # 目标股有 12 笔同方向结果，另有 4 笔反向结果使个体和标的胜率可区分。
            for days in range(34, 2, -2):
                code = self.base if days <= 26 else "600999"
                self.seed(a, 100, code, days=days)
                when = self.now - timedelta(days=days - 1)
                profit = won if code == self.base else not won
                q = self.quote(code, 10500 if profit else 9500, when)
                f = a.account.sell(when, q, "已平仓样本")
                with a.db:
                    store.write_fill(a.db, f)
                    store.save(a.db, a.account)
            # 先下有历史的股票，再下同价无历史的股票。历史全败时首单仍应小于第二单。
            frame = {str(c): self.quote(str(c)) for c in range(600001, 600013)}
            self.tick(a, frame)
            fills = self.today(a)
            self.assertEqual(fills[0]["code"], self.base)
            sizes.append((len(fills), fills[0]["qty"], fills[1]["qty"]))
        losses, wins = sizes
        self.assertEqual(losses[0], MAX_POSITIONS)
        self.assertEqual(wins[0], MAX_POSITIONS)
        self.assertLess(losses[1], losses[2])
        self.assertGreater(wins[1], wins[2])
        self.assertLess(losses[2], wins[2])

    def test_same_frame_high_sale_protects_repurchase_cash_and_fees(self):
        a = self.agent("trend")
        self.seed(a, 16000)
        # 以此报价新开 16 手会挤占回补费用，15 手则可保留全部回补款。
        frame = {self.base: self.quote(self.base, 10500), "600002": self.quote("600002", 10460)}
        self.tick(a, frame)
        sale, entry = self.today(a)
        self.assertEqual((sale["side"], sale["code"], sale["qty"]), ("卖出", self.base, 4800))
        self.assertEqual((entry["side"], entry["code"]), ("买入", "600002"))
        principal = money(sale["price"], sale["qty"])
        reserve = principal + sum(charges("买入", principal))
        self.assertGreaterEqual((a.account.cash - reserve) * 100, a.account.marked_equity(frame) * 40)

        frame[self.base] = self.quote(self.base, 10000)
        frame["600003"] = self.quote("600003")
        orders = a._decide_all(self.now, self.now.date().isoformat(), 600, frame,
                               {"600003": [{"close": 4900}] * 21}, {}, frame)
        # 即使新开仓排在指令列表前面，已有仓位仍应先接回。
        orders.sort(key=lambda d: d.code == self.base)
        a._execute_all(self.now, orders, frame)
        cover, new = self.today(a)[2:]
        self.assertEqual((cover["side"], cover["code"], cover["qty"]), ("买入", self.base, 4800))
        self.assertEqual((new["side"], new["code"]), ("买入", "600003"))
        self.assertGreaterEqual(a.account.cash * 100, a.account.marked_equity(frame) * 40)

    def test_existing_full_portfolio_can_still_sell_cover_and_stop(self):
        a = self.agent("trend")
        frame = {}
        for i in range(MAX_POSITIONS):
            code = str(600001 + i)
            self.seed(a, 1000, code)
            frame[code] = self.quote(code, 10000)
        newcomer = "600099"
        frame[newcomer] = self.quote(newcomer)
        self.tick(a, frame)
        self.assertEqual(self.today(a), [])
        for price in (10500, 10000, 9500):
            frame[self.base] = self.quote(self.base, price)
            self.tick(a, frame)
        self.assertEqual([(f["side"], f["code"], f["qty"]) for f in self.today(a)], [
            ("卖出", self.base, 300), ("买入", self.base, 300), ("卖出", self.base, 700)])
        self.assertEqual(a.account.positions[self.base].qty, 300)
        self.assertNotIn(newcomer, a.account.positions)
        self.assertEqual(len(a.account.positions), MAX_POSITIONS)


if __name__ == "__main__":
    unittest.main()
