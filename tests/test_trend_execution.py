"""趋势做 T 全链路回归。所有成交和重启都只在内存 SQLite 中模拟。"""
import sqlite3
import threading
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from arena import clock, market, store
from arena.account import Fill, money, charges
from arena.agent import Agent
from arena.config import MAX_POSITIONS
from arena.master import Master
from arena.strategies import Decision
from arena.watch_exit import projection


class TrendExecutionTests(unittest.TestCase):
    code = "600001"

    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(store.SCHEMA)
        self.addCleanup(self.db.close)
        self.now = datetime(2026, 12, 21, 10, tzinfo=clock.CN)
        self.start_agent()

    def start_agent(self, strategy="trend_t", params=None):
        spec = SimpleNamespace(id="test", name="样本", color="#888", note="", avatar="样",
                               strategy=strategy, params=params or {},
                               market="stock", db_path=lambda: ":memory:")
        self.a = Agent(spec, market.QuoteCache(), threading.Event())
        self.a.db = self.db
        self.a.account = store.load(self.db)
        with patch.object(clock, "clock", return_value=self.now):
            self.a._bootstrap()

    def quote(self, price, code=None, now=None, **changes):
        q = market.Quote(code or self.code, int((now or self.now).timestamp()), "样本",
                         price, price, price, price, price, price, price,
                         10000, 10000, 100000, 100 * price)
        return replace(q, **changes)

    def seed(self, qty=1000, code=None, days=3):
        when = self.now - timedelta(days=days)
        q = self.quote(10000, code, now=when)
        amount = money(q.ask, qty)
        f = self.a.account.buy(when, q, "原始建仓", self.a.strategy.name,
                               budget=amount + sum(charges("买入", amount)))
        self.assertEqual(f.qty, qty)
        with self.db:
            store.write_fill(self.db, f)
            store.save(self.db, self.a.account)

    def decide(self, q):
        ctx = self.a._context(self.now, self.now.date().isoformat(), clock.minute(self.now),
                              {q.code: q}, {}, {}, view=q.code)
        return self.a.strategy.decide(ctx)

    def execute(self, q, d=None):
        return self.a._execute_one(self.now, d or self.decide(q), {q.code: q})

    def check_ledger(self):
        self.assertTrue(store.verify(self.db))
        self.assertEqual(self.a.account.snapshot(), store.load(self.db).snapshot())

    def detail(self, tab="overview"):
        ro = sqlite3.connect(":memory:")
        ro.row_factory = sqlite3.Row
        self.db.backup(ro)
        ro.execute("PRAGMA query_only=ON")
        master = Master([self.a], self.a.quotes)
        with patch.object(clock, "clock", return_value=self.now), \
             patch.object(store, "connect", return_value=ro), \
             patch.object(master, "_db_status", return_value={}):
            return master.agent_detail("test", tab)

    def test_partial_sale_and_cover_at_full_slots(self):
        self.seed()
        for i in range(2, MAX_POSITIONS + 1):
            self.seed(100, str(600000 + i))
        self.assertEqual(self.a.account.slot_budget(), 0)
        q = self.quote(10500, bid=10480)
        d = self.decide(q)
        self.assertEqual(d.fraction, .30)
        self.assertNotIn(self.code, self.a.strategy.t_open)
        f = self.execute(q, d)
        self.assertEqual((f.qty, f.price), (300, 10480))
        self.assertEqual(self.a.account.positions[self.code].qty, 700)
        self.assertEqual(self.a.strategy.t_open[self.code], (10480, 300))
        self.assertNotIsInstance(self.execute(q, d), Fill)
        cutoff = 10480 - 10480 * 35 // 10000
        self.assertEqual(self.decide(self.quote(cutoff + 1)).action, "观望")
        self.assertEqual(self.decide(self.quote(cutoff)).action, "观望")
        good = self.quote(10430, ask=10434)
        buy = self.decide(good)
        # 决策后卖一上移，即便末价仍在条件内，撮合也必须按实际卖一重算。
        self.assertIn("双边费用", self.execute(self.quote(10430, ask=10435), buy))
        self.assertEqual(self.a.strategy.t_open[self.code], (10480, 300))
        net = f.amount - f.fee - f.stamp - f.impact
        f = self.execute(good, buy)
        self.assertEqual((f.qty, f.price), (300, 10434))
        self.assertEqual(net - f.amount - f.fee - f.impact, 1)
        self.assertEqual(self.a.account.positions[self.code].qty, 1000)
        self.assertFalse(self.a.strategy.t_open)
        self.assertNotIsInstance(self.execute(self.quote(cutoff), buy), Fill)
        self.check_ledger()

    def test_cover_observes_ask_and_net_spread_including_minimum_commission(self):
        self.seed()
        self.execute(self.quote(10501))
        day = self.now.date().isoformat()
        for ask, reason in ((0, "无卖一报价"), (10502, "双边费用"), (10455, "双边费用")):
            with self.subTest(ask=ask):
                # 在 10.455 接回 300 股恰好收支相抵，不能算作正价差。
                q = self.quote(10450, ask=ask)
                d = self.decide(q)
                if not ask:
                    self.assertEqual(d.action, "买入")
                    self.assertEqual(self.execute(q, d), reason)
                else:
                    self.assertEqual(d.action, "观望")
                    self.assertIn(reason, d.reason)
                ctx = self.a._context(self.now, day, 600, {q.code: q}, {}, {}, view=q.code)
                hint = projection("trend_t", ctx, trend=self.a.strategy)
                self.assertEqual((hint["side"], hint["price"]), ("观察", 0))
                self.assertIn(reason, hint["condition"])
        self.assertEqual(self.execute(self.quote(10450, ask=10454)).qty, 300)
        self.check_ledger()

    def test_cover_preserves_last_trigger_without_extra_ask_threshold(self):
        self.seed(10000)
        self.execute(self.quote(10480))
        cutoff = 10480 - 10480 * 35 // 10000
        self.assertEqual(self.decide(self.quote(cutoff + 1)).action, "观望")
        # 末价达标且卖一价扣费后仍有正价差，允许接回。
        self.assertEqual(self.execute(self.quote(cutoff, ask=cutoff + 10)).qty, 3000)
        self.check_ledger()

    def test_partial_cover_prorates_original_sale_after_restart(self):
        self.seed()
        self.execute(self.quote(10500))
        q = self.quote(10440)
        order = replace(self.decide(q), qty_limit=200)
        self.assertEqual(self.execute(q, order).qty, 200)
        self.start_agent()
        self.assertEqual(self.a.strategy.t_open[self.code], (10500, 100))
        # 卖出费用按原 300 股摊分，余下 100 股接回另付最低买入佣金。
        self.assertEqual(self.decide(self.quote(10421)).action, "观望")
        self.assertEqual(self.execute(self.quote(10420)).qty, 100)
        self.check_ledger()

    def test_missing_bid_ask_or_stale_quote_never_advances_state(self):
        self.seed()
        self.assertNotIsInstance(self.execute(self.quote(10500, bid=0)), Fill)
        self.assertFalse(self.a.strategy.t_open)
        self.assertEqual(self.decide(self.quote(10500, ts=int(self.now.timestamp())-61)).action, "观望")
        self.execute(self.quote(10500))
        self.assertNotIsInstance(self.execute(self.quote(10000, ask=0)), Fill)
        self.assertEqual(self.a.strategy.t_open[self.code], (10500, 300))
        self.assertEqual(self.execute(self.quote(10000)).qty, 300)
        self.check_ledger()

    def test_replay_pending_and_same_day_cover_lock(self):
        self.seed()
        self.execute(self.quote(10500))
        self.start_agent()
        self.assertEqual(self.a.strategy.t_open[self.code], (10500, 300))
        self.assertEqual(self.detail()["sizing"]["cover"], self.a.strategy.cover_reserve())
        self.assertEqual(self.detail()["sizing"]["trades"], 0)
        self.assertEqual(self.execute(self.quote(10000)).qty, 300)
        self.start_agent()
        self.assertFalse(self.a.strategy.t_open)
        self.assertEqual(self.detail()["positions_detail"][0]["sellable_qty"], 700)
        self.assertEqual(self.detail()["sizing"]["cover"], 0)
        self.assertEqual(self.execute(self.quote(9500)).qty, 700)
        self.assertEqual(self.a.account.positions[self.code].qty, 300)
        self.assertFalse(self.detail()["positions_detail"][0]["sellable"])
        self.assertEqual(self.decide(self.quote(9500)).action, "观望")
        self.assertEqual(self.decide(self.quote(10500)).action, "观望")
        self.now += timedelta(days=1)
        self.assertEqual(self.execute(self.quote(9500)).qty, 300)
        self.assertNotIn(self.code, self.a.account.positions)
        self.check_ledger()

    def test_stop_preempts_pending_cover_and_failure_does_not_release_it(self):
        self.seed()
        self.assertEqual(self.execute(self.quote(10500)).qty, 300)
        pending = self.a.strategy.t_open.copy()
        d = self.decide(self.quote(9700))
        self.assertTrue(d.exit_base)
        self.assertEqual(d.action, "卖出")
        self.assertNotIsInstance(self.execute(self.quote(9700, bid=0)), Fill)
        self.assertEqual(self.a.strategy.t_open, pending)
        with patch.object(store, "save", side_effect=sqlite3.OperationalError("test")):
            with self.assertRaises(sqlite3.OperationalError):
                self.execute(self.quote(9700))
        self.assertEqual(self.a.strategy.t_open, pending)
        self.assertEqual(self.execute(self.quote(9700)).qty, 700)
        self.assertNotIn(self.code, self.a.account.positions)
        self.assertFalse(self.a.strategy.t_open)
        self.check_ledger()

    def test_regular_cover_cannot_be_carried_past_close_or_resurrected(self):
        self.seed()
        self.execute(self.quote(10500))
        order = self.decide(self.quote(10000))
        self.assertEqual(order.action, "买入")
        self.assertGreater(self.detail()["sizing"]["cover"], 0)
        self.now = self.now.replace(hour=15)
        self.assertEqual(self.detail()["sizing"]["cover"], 0)
        self.start_agent()
        self.assertFalse(self.a.strategy.t_open)
        self.now += timedelta(days=1)
        self.now = self.now.replace(hour=10)
        self.start_agent()
        self.assertEqual(self.decide(self.quote(10000)).action, "观望")
        self.assertEqual(self.detail()["sizing"]["cover"], 0)
        self.assertNotIsInstance(self.execute(self.quote(10000), order), Fill)
        self.assertEqual(self.a.account.positions[self.code].qty,700)
        self.check_ledger()

    def test_repeated_highs_cannot_resell_new_shares(self):
        self.seed()
        for available in (300, 300, 300, 100):
            self.assertEqual(self.execute(self.quote(10800)).qty, available)
            self.assertEqual(self.execute(self.quote(10000)).qty, available)
        self.assertEqual(self.decide(self.quote(10800)).action, "观望")
        self.assertEqual(self.a.account.positions[self.code].qty, 1000)
        self.check_ledger()

    def test_corrected_versions_and_rules(self):
        trend = self.detail("rules")
        self.assertEqual(trend["strategy_version"], "1.1.0")
        self.assertIn("t_frac", str(trend["rules"]["exit"]))
        self.start_agent("quant", {"engine": "volatility"})
        low_vol = self.detail("rules")
        self.assertEqual(low_vol["strategy_version"], "1.1.0")
        self.assertEqual(low_vol["rules"]["title"], "低波轮动")
        self.start_agent("quant", {"engine": "factor_multi"})
        self.assertEqual(self.detail("rules")["strategy_version"], "1.1.0")
        self.start_agent("quant", {"engine": "seasonality"})
        self.assertEqual(self.detail("rules")["strategy_version"], "1.1.0")

    def test_watchlist_budget_uses_same_snapshot_without_mutating_signals(self):
        self.seed()
        self.execute(self.quote(9700))
        self.seed(100, "600002")
        for code in ("600001", "600002", "600003"):
            self.a._watchlist_add(Decision("买入", code), self.quote(10000, code), 600)
        detail = self.detail("selection")
        self.assertNotIn("_sizing_history", detail)
        rows = {r["code"]: r for r in detail["watchlist"]["top"]}
        self.assertEqual(rows["600002"]["budget"], 0)
        self.assertEqual(rows["600001"]["symbol_trades"], 1)
        self.assertEqual(rows["600001"]["symbol_wins"], 0)
        self.assertNotIn("budget", self.a.watchlist["600001"])
        self.assertEqual(rows["600003"]["budget"], detail["sizing"]["budget"])
        self.assertEqual(rows["600001"]["budget"], self.a._entry_plan({}, "600001")["budget"])
        self.check_ledger()

    def test_previously_closed_old_sale_is_not_replayed_as_pending(self):
        self.seed()
        q = self.quote(10500)
        self.execute(q, Decision("卖出", self.code, "冲高做T卖出 30%"))
        self.now += timedelta(days=1)
        self.seed(days=0)
        self.start_agent()
        self.assertFalse(self.a.strategy.t_open)
        self.assertEqual(self.decide(self.quote(10500)).action, "观望")
        self.check_ledger()

    def test_saved_fraction_lot_rounding_and_independent_symbols(self):
        self.seed(10000)
        self.seed(200, "600002")
        self.seed(100, "600003")
        with self.db:
            store.put(self.db, "params", {"t_frac": .29})
        self.start_agent()
        f = self.execute(self.quote(10500))
        self.assertEqual(f.qty, 2900)
        self.assertIn("29%", f.reason)
        self.assertEqual(self.execute(self.quote(10500, "600002")).qty, 100)
        self.assertEqual(self.decide(self.quote(10500, "600003")).action, "观望")
        self.assertEqual(self.execute(self.quote(10000, "600002")).qty, 100)
        self.assertEqual(set(self.a.strategy.t_open), {self.code})
        self.check_ledger()

    def test_cash_limited_cover_preserves_unfilled_remainder(self):
        self.seed()
        self.execute(self.quote(10500))
        # 模拟别的标的合法建仓占用现金，余款仅够两手。
        self.seed(29100, "600002", days=0)
        # 卖一升高时实际仅够一手。一手的费用与按三手估计不同。
        self.assertEqual(self.a.account.max_position_qty(10440), 100)
        self.assertIn("双边费用", self.decide(self.quote(10440)).reason)
        f = self.execute(self.quote(10000))
        self.assertEqual(f.qty, 200)
        self.assertEqual(self.a.strategy.t_open[self.code], (10500, 100))
        self.start_agent()
        self.assertEqual(self.a.strategy.t_open[self.code], (10500, 100))
        self.assertNotIsInstance(self.execute(self.quote(10000)), Fill)
        self.assertEqual(self.a.account.positions[self.code].qty, 900)
        self.check_ledger()

    def test_failed_transaction_preserves_position_and_intent(self):
        self.seed()
        for price in (10500, 10000):
            before = self.a.account.snapshot()
            pending = self.a.strategy.t_open.copy()
            with patch.object(store, "save", side_effect=sqlite3.OperationalError("test")):
                with self.assertRaises(sqlite3.OperationalError):
                    self.execute(self.quote(price))
            self.assertEqual(self.a.account.snapshot(), before)
            self.assertEqual(self.a.strategy.t_open, pending)
            self.check_ledger()
            self.assertEqual(self.execute(self.quote(price)).qty, 300)
        self.check_ledger()

    def test_stop_and_other_agents_default_to_full_sale(self):
        self.seed()
        self.assertEqual(self.execute(self.quote(9700)).qty, 1000)
        self.assertFalse(self.a.strategy.t_open)
        self.start_agent("low_dig")
        self.seed(1000)
        f = self.execute(self.quote(9500))
        self.assertEqual(f.qty, 1000)
        self.assertNotIn(self.code, self.a.account.positions)
        self.check_ledger()

    def test_invalid_ratio_does_not_accidentally_liquidate(self):
        self.seed()
        for ratio in (0, -0.1, 1.5, None, float("nan")):
            self.a.strategy.params["t_frac"] = ratio
            self.assertEqual(self.decide(self.quote(10500)).action, "观望")
        self.check_ledger()

    def test_volatility_buy_fills_only_eligible_free_symbols(self):
        self.start_agent("quant", {"engine": "volatility"})
        self.seed(100, "600002")
        codes = ["600001", "600002", "600003", "600004"]
        quotes = {code: self.quote(10000, code) for code in codes[:3]}
        bars = {code: [{"close": price} for price in ([9700, 10300, 9800, 10200] + [10000]*21)]
                for code in codes}
        orders = self.a._decide_all(self.now, "2026-12-21", 600, quotes, bars, {}, quotes)
        self.assertEqual([d.code for d in orders], ["600003", "600001"])
        result = self.a._execute_all(self.now, orders, quotes)
        self.assertEqual(result.action, "买入")
        self.assertEqual(self.a.account.positions["600002"].qty, 100)
        self.assertEqual(set(self.a.account.positions), set(codes[:3]))
        self.check_ledger()


if __name__ == "__main__":
    unittest.main()
