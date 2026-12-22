"""高频 ETF 冷却的选股、撮合与恢复。仅使用内存账本和模拟报价。"""
import sqlite3
import threading
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from arena import clock, market, store
from arena.account import Fill
from arena.agent import Agent
from arena.config import DEFAULT_AGENTS
from arena.strategies import Decision


A, B = "513310", "513600"


def quote(when, code=A, price=2500, kind="etf"):
    return market.Quote(code, int(when.timestamp()), code, price, price, price - 10,
                        price + 50, price - 50, price - 1, price + 1,
                        100000, 100000, 1000000, price * 1000, kind=kind)


class EtfCooldownTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 21, 10, 0, tzinfo=clock.CN)
        self.agent = self.start(self.now)

    def start(self, now, db=None, agent_id="hft"):
        if db is None:
            db = sqlite3.connect(":memory:")
            self.addCleanup(db.close)
            db.row_factory = sqlite3.Row
            db.executescript(store.SCHEMA)
        profile = next(s for s in DEFAULT_AGENTS if s.id == agent_id)
        spec = SimpleNamespace(id=agent_id, strategy=profile.strategy, market=profile.market,
                               params=dict(profile.params), db_path=lambda: ":memory:")
        agent = Agent(spec, market.QuoteCache(), threading.Event())
        agent.db, agent.account = db, store.load(db)
        with patch.object(clock, "clock", return_value=now):
            agent._bootstrap()
        return agent

    def filled(self, agent, now, side, code=A):
        q = quote(now, code, kind=agent.spec.market)
        fill = agent._execute_one(now, Decision(side, code), {code: q})
        self.assertIsInstance(fill, Fill)
        self.assertEqual((fill.side, fill.code), (side, code))
        return fill

    def decide(self, agent, now, *quotes):
        frame = {q.code: q for q in quotes}
        ctx = agent._context(now, now.date().isoformat(), clock.minute(now), frame, {}, {})
        return agent.strategy.decide(ctx)

    def check(self, agent, count):
        self.assertEqual(agent.db.execute("SELECT count(*) FROM fills").fetchone()[0], count)
        self.assertEqual(store.load(agent.db).snapshot(), agent.account.snapshot())
        self.assertTrue(store.verify(agent.db))

    def test_sale_blocks_same_frame_and_repeated_orders_until_exactly_120_seconds(self):
        a, sold = self.agent, self.now + timedelta(seconds=10)
        self.filled(a, self.now, "买入")
        q = quote(sold, price=2550)
        sale = self.decide(a, sold, q)
        self.assertEqual(sale.action, "卖出")
        # 旧买单即使排在卖单前面，也不能在清仓后立即重新成交。
        buy = Decision("买入", A)
        a._execute_all(sold, [buy, sale, sale, buy], {A: q})
        self.assertFalse(a.account.positions)
        for elapsed in (0, 1, 60, 119):
            now = sold + timedelta(seconds=elapsed)
            frame = {A: quote(now)}
            self.assertEqual(self.decide(a, now, frame[A]).action, "观望")
            a._execute_all(now, [sale, buy], frame)
            self.assertEqual(a.strategy.cooldown_left(A, now), 120 - elapsed)
            self.check(a, 2)
        now = sold + timedelta(seconds=120)
        next_buy = self.decide(a, now, quote(now))
        self.assertEqual(next_buy.action, "买入")
        a._execute_all(now, [next_buy, next_buy], {A: quote(now)})
        self.assertIn(A, a.account.positions)
        self.check(a, 3)

    def test_another_symbol_and_another_agent_can_buy_during_cooldown(self):
        a, now = self.agent, self.now
        self.filled(a, now, "买入")
        self.filled(a, now, "卖出")
        stronger = replace(quote(now), opening=2460)
        frame = {A: stronger, B: quote(now, B)}
        other = self.start(now)
        self.assertEqual(self.decide(other, now, *frame.values()).code, A)
        self.filled(other, now, "买入")
        orders = a._decide_all(now, now.date().isoformat(), clock.minute(now), frame, {}, {}, frame)
        self.assertEqual([(d.action, d.code) for d in orders], [("买入", B)])
        a._execute_all(now, orders, frame)
        self.assertEqual(list(a.account.positions), [B])
        self.check(a, 3)

    def test_rejected_sale_and_rolled_back_transaction_do_not_start_timer(self):
        a, now = self.agent, self.now
        self.filled(a, now, "买入")
        sale = Decision("卖出", A)
        original = a.account.snapshot()
        for q in (replace(quote(now), bid=0), quote(now - timedelta(seconds=61))):
            self.assertIsInstance(a._execute_one(now, sale, {A: q}), str)
            self.assertEqual(a.strategy.cooldown_left(A, now), 0)
            self.assertEqual(a.account.snapshot(), original)
        # 流水已插入，但账户保存失败，SQLite 与内存都要回到卖出前。
        with patch.object(store, "save", side_effect=sqlite3.OperationalError("模拟保存失败")):
            with self.assertRaises(sqlite3.OperationalError):
                a._execute_one(now, sale, {A: quote(now)})
        self.assertEqual(a.account.snapshot(), original)
        self.assertEqual(a.strategy.cooldown_left(A, now), 0)
        self.check(a, 1)
        restarted = self.start(now, a.db)
        self.assertEqual(restarted.strategy.cooldown_left(A, now), 0)
        self.filled(restarted, now, "卖出")
        self.assertEqual(restarted.strategy.cooldown_left(A, now), 120)
        self.check(restarted, 2)

    def test_restart_recovers_only_the_remaining_seconds_per_symbol(self):
        a, now = self.agent, self.now
        for code, offset in ((A, 0), (B, 30)):
            when = now + timedelta(seconds=offset)
            self.filled(a, when, "买入", code)
            self.filled(a, when, "卖出", code)
        for offset, expected in ((119, (1, 31)), (120, (0, 30)), (150, (0, 0))):
            when = now + timedelta(seconds=offset)
            after = self.start(when, a.db)
            self.assertEqual(tuple(after.strategy.cooldown_left(c, when) for c in (A, B)), expected)
            self.assertEqual(self.decide(after, when, quote(when)).action,
                             "观望" if offset < 120 else "买入")
            self.check(after, 4)

    def test_failed_commit_does_not_publish_sale_or_cooldown(self):
        a, now = self.agent, self.now
        self.filled(a, now, "买入")
        before = a.account.snapshot()

        def reject_commit(action, operation, *unused):
            if action == sqlite3.SQLITE_TRANSACTION and operation == "COMMIT":
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        a.db.set_authorizer(reject_commit)
        with self.assertRaises(sqlite3.DatabaseError):
            a._execute_one(now, Decision("卖出", A), {A: quote(now)})
        self.assertFalse(a.db.in_transaction)
        self.assertEqual(a.account.snapshot(), before)
        self.assertEqual(a.strategy.cooldown_left(A, now), 0)
        self.check(a, 1)

    def test_stop_timeout_and_flatten_remain_available(self):
        for hour, minute, seconds, price, reason in (
                (10, 0, 5, 2450, "止损"), (10, 0, 1200, 2500, "持仓超时"),
                (14, 44, 360, 2500, "尾盘平仓")):
            with self.subTest(reason=reason):
                bought = self.now.replace(hour=hour, minute=minute)
                sold = bought + timedelta(seconds=seconds)
                a = self.start(bought)
                self.filled(a, bought, "买入")
                # 即便保留旧等待标记，也不能拦截已有仓位的强制卖出。
                a.strategy.record_exit(A, int(sold.timestamp()) - 5)
                q = quote(sold, price=price)
                sale = self.decide(a, sold, q)
                self.assertEqual(sale.action, "卖出")
                self.assertIn(reason, sale.reason)
                result = a._execute_one(sold, sale, {A: q})
                self.assertIsInstance(result, Fill)
                self.assertFalse(a.account.positions)
                self.assertEqual(a.strategy.cooldown_left(A, sold), 120)
                self.check(a, 2)

    def test_stock_agents_can_reenter_immediately_after_selling_overnight_shares(self):
        prior = self.now - timedelta(days=3)
        for profile in DEFAULT_AGENTS:
            if profile.market != "stock":
                continue
            with self.subTest(agent=profile.id):
                a = self.start(prior, agent_id=profile.id)
                self.filled(a, prior, "买入", "600001")
                a.account.roll_day(self.now.date().isoformat(), {})
                self.filled(a, self.now, "卖出", "600001")
                self.filled(a, self.now, "买入", "600001")
                self.check(a, 3)


if __name__ == "__main__":
    unittest.main()
