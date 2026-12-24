"""用合成行情验证卖出前复选。所有策略都只读取内存样本。"""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
import unittest

from arena import clock
from arena.account import Account, Position
from arena.market import Quote
from arena.strategies import Context, make
from arena.strategies.retention import reselected


A, B = "600001", "600002"
TODAY = datetime(2025, 12, 22, tzinfo=clock.CN)
DAYS = [(TODAY-timedelta(days=i)).date().isoformat() for i in range(60, 0, -1)
        if (TODAY-timedelta(days=i)).weekday() < 5]


def bars(prices):
    return [dict(close=p, high=p, volume=400000, day=d)
            for p, d in zip(prices, DAYS[-len(prices):])]


def sample(key, *, minute=600, last=10800, cost=10000, age=1, low=9900,
           held=30, engine=None, vwap=None):
    strategy = make(key, {"engine": engine} if engine else {})
    now = TODAY + timedelta(minutes=minute)
    epoch = int(now.timestamp())
    etf = key == "etf_hft"
    q = Quote(A, epoch, "样本甲", last, 10000, 10000, last+150, low,
              last-1, last, 10000, 10000, 1000000, (vwap or last)*1000,
              kind="etf" if etf else "stock")
    pos = Position(A, q.name, 1000, cost, epoch-held if etf else 0,
                   now.date().isoformat() if etf else DAYS[-age], last)
    ctx = Context(now, now.date().isoformat(), minute, {A: q},
                  Account(cash=0, positions={A: pos}), {A: bars([10000]*25)},
                  strategy.params, {}, view=A, prior_days=tuple(DAYS))
    return strategy, ctx


class RetentionTests(unittest.TestCase):
    def check(self, strategy, ctx, *, soft=True, retain=True, limit=1):
        order = strategy.decide(ctx)
        self.assertEqual(order.action, "卖出", order)
        self.assertEqual(order.review_entry, soft, order)
        before = deepcopy((ctx, order))
        result = reselected(strategy, ctx, [order], limit)
        self.assertEqual(set(result), {A} if retain else set(), order)
        self.assertEqual((ctx, order), before)
        return result

    def test_low_keeps_alternative_and_obeys_deadline(self):
        for m in (869, 870):
            strategy, ctx = sample("low_dig", minute=m, age=20)
            strategy._other = B
            ctx.bars[A] = bars([10800]*20)
            self.check(strategy, ctx, soft=m < 870, retain=m < 870)
            self.assertEqual(strategy._other, B)

    def test_short_term_windows_and_hard_limits(self):
        for key, start, end, days, hard in (
            ("tail_overnight", 890, 897, 1, 895),
            ("momentum_break", 575, 870, 5, 680),
            ("limit_down_bounce", 585, 870, 3, 685),
        ):
            with self.subTest(key=key):
                for minute, age, soft, keep in (
                    (start - 1, 1, True, False), (start, 1, True, True),
                    (end, 1, key != "tail_overnight", False),
                    (hard, days, False, False),
                ):
                    self.check(*sample(key, minute=minute, low=9000, age=age),
                               soft=soft, retain=keep)

    def test_board_priority_depth_and_hard_exit(self):
        for key in ("dragon_board", "full_board"):
            strategy, ctx = sample(key)
            self.check(strategy, ctx)
            ctx.quotes[B] = replace(ctx.quotes[A], code=B, last=10900, ask=10900)
            ctx.bars[B] = ctx.bars[A]
            self.check(strategy, ctx, retain=False)
            if key == "dragon_board":
                self.assertIn("第2顺位", self.check(strategy, ctx, limit=2)[A])
            ctx.quotes[B] = replace(ctx.quotes[B], ask=0)
            self.check(strategy, ctx)
            ctx.quotes[A] = replace(ctx.quotes[A], ask=0)
            self.check(strategy, ctx, retain=False)
            self.check(*sample(key, age=5), soft=False, retain=False)
            self.check(*sample(key, cost=11500), soft=False, retain=False)

    def test_quant_full_cross_section_no_runner_up_and_refresh(self):
        strong = bars([10000 + i*10 for i in range(21)])
        weak = bars([9900, 10100]*10 + [9700])
        for engine in ("factor_multi", "seasonality"):
            strategy, ctx = sample("quant", engine=engine)
            ctx.bars = {A: strong, B: weak}
            self.check(strategy, ctx)
            ctx.bars = {A: weak, B: strong}
            self.check(strategy, ctx, retain=False)
        strategy, ctx = sample("quant", engine="volatility")
        ctx.bars[A] = bars([9800, 10200, 9700, 10300] + [10000]*21)
        self.check(strategy, ctx)
        self.check(*sample("quant", engine="volatility", vwap=11300),
                   soft=False, retain=False)

    def test_etf_profit_does_not_override_risk_or_timeout(self):
        strategy, ctx = sample("etf_hft")
        self.check(strategy, ctx)
        self.assertEqual(strategy._sold_at, {})
        strategy.record_exit(A, int(ctx.now.timestamp())-10)
        self.check(strategy, ctx, retain=False)
        self.check(*sample("etf_hft", minute=885), retain=False)
        for args in (dict(held=1800), dict(minute=890), dict(vwap=11000), dict(last=9950)):
            self.check(*sample("etf_hft", **args), soft=False, retain=False)
