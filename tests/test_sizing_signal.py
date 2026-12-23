"""仓位强度只读取已入选策略的本股行情，不改动原始选股。"""
import unittest
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta

from arena import clock
from arena.account import Account
from arena.config import DEFAULT_AGENTS
from arena.market import Quote
from arena.sizing_signal import _etf_strength, daily_strength, strength
from arena.strategies import Context, make


class StrengthTests(unittest.TestCase):
    now = datetime(2026, 12, 22, 10, tzinfo=clock.CN)
    a, b = "601398", "601988"

    def bars(self, prices, volume=600000):
        return [dict(day=(self.now - timedelta(days=len(prices)-i)).date().isoformat(),
                     close=price, high=price, volume=volume) for i, price in enumerate(prices)]

    def ctx(self, last, bars=None, avg=10000, opening=10000, **kwargs):
        q = Quote(self.a, int(self.now.timestamp()), self.a, last, 10000, opening, 11000,
                  9800, last - 1, last, 10000, 10000, 1000000, avg * 1000)
        return Context(self.now, self.now.date().isoformat(), 600,
                       {self.a: replace(q, **kwargs)}, Account(), bars or {}, {}, {},
                       entry_only=True)

    def cases(self):
        default = {self.a: self.bars([10000] * 25)}
        yield "tail", self.ctx(10200, default, 10100), self.ctx(10800, default, 10100)
        low = {self.a: self.bars(([10500] + [10000] * 9) * 2)}
        yield "low", self.ctx(10100, low), self.ctx(10000, low)
        yield "dragon", self.ctx(10900, default, 10850), self.ctx(10990, default, 10400)
        yield "trend", self.ctx(10050, default), self.ctx(10800, default)
        yield "break", self.ctx(10400, default, 10300), self.ctx(10800, default, 10400)
        yield ("reverse", self.ctx(9100, default, 9150, 9200, low=9000),
               self.ctx(9600, default, 9150, 9200, low=9000))
        yield "gap", self.ctx(10300, avg=10300, opening=10300), self.ctx(10900, avg=10600, opening=10700)
        yield ("hft", self.ctx(10240, avg=10260, opening=10230, high=10400, low=10100, kind="etf"),
               self.ctx(10350, avg=10290, opening=10210, high=10400, low=10100, kind="etf"))

        yield "qpair", self.ctx(10710, default, 10700), self.ctx(10980, default, 10400)

        def vol(flat):
            return self.ctx(10300, {self.a: self.bars([9700, 10300] * 10 + [10000] * flat)})
        yield "qvol", vol(25), vol(21)

        def momentum(step, volume):
            bars = {self.a: self.bars([10000 + step*i for i in range(21)]),
                    self.b: self.bars([10000 - 80*i for i in range(21)])}
            bars[self.a][-1]["volume"] = volume
            return self.ctx(10300, bars)
        yield "qseason", momentum(10, 600000), momentum(90, 600000)
        yield "qmulti", momentum(10, 650000), momentum(90, 1800000)

    def test_legacy_pair_engine_still_scores_custom_pair_signals(self):
        def pair(last):
            bars = {self.a: self.bars([9900, 10100] * 30 + [last]),
                    self.b: self.bars([10000] * 61)}
            return daily_strength("pair_trading", self.now.date().isoformat(), bars,
                                  self.a, [self.a, self.b])
        self.assertGreater(pair(9500), pair(9750) + 10)

    def test_twelve_agents_distinguish_accepted_signals_without_mutation(self):
        specs = {s.id: s for s in DEFAULT_AGENTS}
        covered = set()
        for name, weak, strong in self.cases():
            with self.subTest(name=name):
                spec = specs[name]
                values = []
                for ctx in (weak, strong):
                    if name == "tail":
                        ctx.m = 890
                    strategy = make(spec.strategy, spec.params)
                    ctx.params = strategy.params
                    decision = strategy.decide(ctx)
                    self.assertEqual((decision.action, decision.code), ("买入", self.a))
                    saved = deepcopy(ctx)
                    value = strength(spec.strategy, ctx, self.a)
                    self.assertIs(type(value), int)
                    self.assertTrue(0 <= value <= 100)
                    self.assertEqual(ctx, saved)
                    values.append(value)
                self.assertGreater(values[1], values[0] + 10, values)
                covered.add(name)
        self.assertEqual(covered, set(specs))

    def test_extreme_signals_do_not_flatten_into_the_same_strength(self):
        self.assertGreater(round(100 * _etf_strength(190)), round(100 * _etf_strength(160)))
        scores = []
        for step in (120, 250, 500):
            bars = {self.a: self.bars([10000 + step*i for i in range(21)])}
            scores.append(daily_strength("seasonality", self.now.date().isoformat(), bars, self.a))
        self.assertEqual(scores, sorted(set(scores)))
        bars = {self.a: self.bars([10000] * 25)}
        a = self.ctx(10900, bars, 10500, volume=1800000)
        b = self.ctx(10900, bars, 10500, volume=3600000)
        self.assertGreater(strength("momentum_break", b, self.a),
                           strength("momentum_break", a, self.a))

    def test_dragon_continuity_price_vwap_drawdown_and_current_params(self):
        def score(ctx):
            return strength("dragon_board", ctx, self.a)
        plain = self.ctx(10930, avg=10700)
        # 没有日线仍能区分接近涨停的报价。
        self.assertGreater(score(self.ctx(10990, avg=10700)), score(plain))
        self.assertGreater(score(self.ctx(10930, avg=10400)), score(plain))
        self.assertGreater(score(self.ctx(10930, avg=10700, high=10930)), score(plain))
        self.assertLess(score(replace(plain, params={"min_pct": 900})), score(plain))
        rows = self.bars([10000] * 4)
        broken = rows[:-1] + [dict(rows[-1], high=10500)]
        self.assertGreater(score(replace(plain, bars={self.a: rows})),
                           score(replace(plain, bars={self.a: broken})))

    def test_future_and_unfinished_days_do_not_change_budget_signal(self):
        specs = {s.id: s for s in DEFAULT_AGENTS}
        for name, _, ctx in self.cases():
            with self.subTest(name=name):
                spec = specs[name]
                ctx.params = dict(spec.params)
                before = strength(spec.strategy, ctx, self.a)
                for rows in ctx.bars.values():
                    rows += [dict(day=ctx.day, close=1, high=1, volume=1, partial=True),
                             dict(day="2026-12-23", close=99999, high=99999, volume=99999999)]
                self.assertEqual(strength(spec.strategy, ctx, self.a), before)

    def test_no_second_market_scan(self):
        class LookupOnly(dict):
            def reject(self):
                raise AssertionError("不应遍历全市场")
            __iter__ = items = keys = values = reject
        specs = {s.id: s for s in DEFAULT_AGENTS}
        for name, _, ctx in self.cases():
            with self.subTest(name=name):
                spec = specs[name]
                ctx.params = dict(spec.params)
                expected = strength(spec.strategy, ctx, self.a)
                ctx.bars = LookupOnly(ctx.bars)
                ctx.quotes = LookupOnly(ctx.quotes)
                self.assertEqual(strength(spec.strategy, ctx, self.a), expected)

    def test_missing_or_invalid_evidence_is_neutral(self):
        ctx = self.ctx(10800)
        for spec in DEFAULT_AGENTS:
            ctx.params = dict(spec.params)
            self.assertEqual(strength(spec.strategy, ctx, self.b), 50)
            if spec.strategy in ("quant", "low_dig", "trend_t", "momentum_break", "limit_down_bounce"):
                self.assertEqual(strength(spec.strategy, ctx, self.a), 50)
        stale = replace(ctx, now=self.now + timedelta(seconds=90))
        self.assertEqual(strength("dragon_board", stale, self.a), 50)
        self.assertEqual(strength("unrecognized", ctx, self.a), 50)
