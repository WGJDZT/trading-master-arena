"""独立合成日线验证量化复核和历史前推。不接触生产库。"""
import unittest
from copy import deepcopy
from datetime import date, datetime, timedelta
from unittest.mock import patch

from arena import clock, market, quant
from arena.account import Account, Position, charges, money
from arena.config import INITIAL_CENTS
from arena.strategies import Context, make
from arena.strategies.quant_holding import DailyReview, WINDOWS
from tools import backtest_quant_horizon as backtest


TODAY = "2026-12-21"
A, B = backtest.PAIR
COOL = [9700, 10300, 9800, 10200] + [10000] * 21
STRONG = [10000 + i * 10 for i in range(21)]
WEAK = [10000 + (-1)**i * 100 for i in range(20)] + [9700]


def bars(prices, day=TODAY):
    last = date.fromisoformat(day)
    return [dict(day=(last-timedelta(days=len(prices)-i)).isoformat(),
                 close=p, open=p, volume=10000+i) for i, p in enumerate(prices)]


def quote(code, now, price=10000, avg=10000):
    return market.Quote(code, int(now.timestamp()), "测试", price, 10000, 10000,
                        10600, 9400, price, price, 500, 500, 10000, avg*10)


class QuantHorizonTests(unittest.TestCase):
    def test_factor_drop_needs_weakness_first_and_never_forces_a_leader_out(self):
        data = {A: bars(STRONG), B: bars(WEAK)}
        review = DailyReview("factor_multi", TODAY, data)
        self.assertFalse(review.exit_reason(B, 2))
        self.assertIn("多因子", review.exit_reason(B, 3))
        self.assertFalse(review.exit_reason(A, 35))
        stable = {A: bars(STRONG), B: bars(WEAK[:16] + [9700] * 5)}
        review = DailyReview("factor_multi", TODAY, stable)
        self.assertFalse(review.exit_reason(B, 9))
        self.assertIn("多因子", review.exit_reason(B, 10))
        self.assertFalse(DailyReview("factor_multi", TODAY, {B: data[B]}).exit_reason(B, 99))

    def test_pair_aligned_only_regression_and_strength(self):
        def review(prices, leg=None):
            return DailyReview("pair_trading", TODAY,
                               {B: leg or bars([10000]*61), A: bars(prices)}, (A, B))
        weak = [9900, 10100]*28 + [10200]*4 + [10000]
        strong = [9900, 10100]*28 + [9800]*4 + [10000]
        self.assertFalse(review(weak).exit_reason(A, 2))
        self.assertIn("价比回归", review(weak).exit_reason(A, 3))
        self.assertFalse(review(strong).exit_reason(A, 14))
        self.assertIn("价比回归", review(strong).exit_reason(A, 15))
        self.assertFalse(review(weak[:-1]+[9400]).exit_reason(A, 30))
        self.assertFalse(review(weak, bars([10000]*61)[:-1]).exit_reason(A, 30))
        self.assertFalse(review([10000]*61).exit_reason(A, 30))
        self.assertFalse(review(weak).exit_reason(B, 30))

    def test_volatility_rotation_rechecks_twenty_and_rejects_partial_data(self):
        def reason(prices, age):
            return DailyReview("volatility", TODAY, {A: bars(prices)}).exit_reason(A, age)
        self.assertFalse(reason(COOL, 30))
        self.assertFalse(reason(COOL[::-1], 4))
        self.assertIn("100.0%", reason(COOL[::-1], 5))
        self.assertFalse(reason(COOL+[10000], 19))
        self.assertIn("20.0%", reason(COOL+[10000], 20))
        data = {A: bars(COOL[::-1])}
        data[A][-1]["partial"] = True
        self.assertFalse(DailyReview("volatility", TODAY, data).exit_reason(A, 20))

    def test_calendar_month_momentum_and_no_future_data(self):
        def reason(prices, age, day=TODAY):
            return DailyReview("seasonality", day, {A: bars(prices, day)}).exit_reason(A, age)
        self.assertFalse(reason(STRONG, 25))
        self.assertIn("窗口", reason(STRONG, 3, "2026-04-01"))
        self.assertIn("动量", reason(WEAK, 3))
        self.assertFalse(reason([10000]*21, 14))
        self.assertIn("动量", reason([10000]*21, 15))
        current = bars(STRONG) + [dict(day=TODAY, close=7000), dict(day="2026-12-22", close=5000)]
        self.assertFalse(DailyReview("seasonality", TODAY, {A: current}).exit_reason(A, 30))
        stale = {A: bars(WEAK, "2026-12-17"), B: bars(STRONG)}
        self.assertFalse(DailyReview("seasonality", TODAY, stale).exit_reason(A, 30))

    def context(self, prices, age):
        now = datetime(2026, 12, 21, 10, 0, tzinfo=clock.CN)
        dates = ("2026-12-11", "2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18")
        pos = Position(A, "测试", 100, 10000, 0, dates[-age], 10000)
        account = Account(positions={A: pos})
        ctx = Context(now, TODAY, 600, {A: quote(A, now)}, account, {A: bars(prices)}, {}, {},
                      prior_days=dates)
        self.assertEqual(ctx.age(), age)
        return ctx

    def test_original_priorities_and_intent_only(self):
        for engine in WINDOWS:
            self.assertEqual(make("quant", {"engine": engine}).version, "1.1.0")
        strategy = make("quant", {"engine": "volatility"})
        ctx = self.context(COOL[::-1], 6)
        before = deepcopy(ctx.account)
        self.assertEqual(strategy.decide(ctx).theme, "量化持仓复核")
        self.assertEqual(ctx.account, before)
        for price, avg, expected in [(10400, 10000, "量化目标达成"), (9800, 10000, "量化止损/趋势破坏"),
                                     (10000, 10500, "量化止损/趋势破坏")]:
            ctx.quotes[A] = quote(A, ctx.now, price, avg)
            self.assertEqual(strategy.decide(ctx).reason, expected)
        ctx.position().buy_day = TODAY
        self.assertEqual(strategy.decide(ctx).reason, "T+1 锁仓")
        ctx.quotes.clear()
        self.assertEqual(strategy.decide(ctx).reason, "无报价")

    def test_snapshot_reuse_invalidates_on_refresh_and_keeps_free_symbols_dynamic(self):
        ctx = self.context(COOL, 6)
        ctx.bars[B] = bars(COOL)
        ctx.quotes[B] = quote(B, ctx.now)
        strategy = make("quant", {"engine": "volatility"})
        with patch.object(quant, "run", wraps=quant.run) as run:
            ctx.entry_only = True
            self.assertEqual(strategy.decide(ctx).code, B)
            ctx.bars = dict(ctx.bars)
            ctx.quotes.pop(B)
            self.assertEqual(strategy.decide(ctx).code, A)
            self.assertEqual(run.call_count, 1)
            ctx.bars = {**ctx.bars, A: bars(COOL[::-1])}
            self.assertEqual(strategy.decide(ctx).action, "观望")
            self.assertEqual(run.call_count, 2)
            ctx.entry_only = False
            self.assertEqual(strategy.decide(ctx).action, "卖出")

    def test_walk_forward_only_uses_prior_bars_and_both_sides_charged(self):
        days = {d: {A: dict(code=A, day=d, close=px, open=px, volume=300)}
                for d, px in (("2026-12-16", 10000), ("2026-12-17", 10000),
                              ("2026-12-18", 10500), (TODAY, 10500))}

        def prior_only(engine, day, history, focus):
            self.assertLess(history[A][-1]["day"], day)
            return [A] if day == "2026-12-17" else []

        with patch.object(backtest, "candidates", side_effect=prior_only):
            early, late = backtest.simulate(days, "2026-12-17", TODAY, ["qmulti"])
        # 多因子样本不足，按中性强度 50 分、首选顺位、初始 50% 胜率分配 17.5%。
        qty = Account().max_position_qty(10000, INITIAL_CENTS * 175 // 1000)
        buy, sell = money(10000, qty), money(10500, qty)
        fees = sum(charges("买入", buy)) + sum(charges("卖出", sell))
        self.assertEqual(early["base"]["fees"], fees / 100)
        self.assertEqual(early["base"]["net"], (sell-buy-fees) / 100)
        self.assertEqual(early["base"], early["dynamic"])
        self.assertEqual(late["base"]["net"], 0)
        self.assertEqual(late["base"]["held"], 0)


    def test_default_quant_replay_excludes_the_reassigned_board_seat(self):
        agents = {row["agent"] for row in backtest.simulate({}, TODAY, TODAY)}
        self.assertEqual(agents, {"qmulti", "qseason", "qvol"})
        archive = list(backtest.simulate({}, TODAY, TODAY, ["pair_trading"]))
        self.assertEqual({row["agent"] for row in archive}, {"pair_trading"})


if __name__ == "__main__":
    unittest.main()
