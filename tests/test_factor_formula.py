"""多因子公式及交易日对齐，只用合成日线和内存账户。"""
from copy import deepcopy
from datetime import date, datetime, timedelta
from statistics import stdev
import unittest

from arena import clock, market, quant
from arena.account import Account
from arena.quant import factor_multi
from arena.strategies import Context, make


TODAY = "2026-12-21"


def history(last=100, *, count=21, dated=True):
    result = []
    cursor = date(2026, 12, 18)
    while len(result) < count:
        if cursor.weekday() < 5:
            bar = {"close": 10000, "volume": 100 if result else last}
            if dated:
                bar["day"] = cursor.isoformat()
            result.append(bar)
        cursor -= timedelta(days=1)
    return result[::-1]


class TestFactorFormula(unittest.TestCase):
    def test_reference_formulas_with_different_windows(self):
        closes = tuple(10000 + i * (i + 1) for i in range(21))
        for momentum, vol in ((20, 20), (7, 20), (20, 7)):
            volumes = (100,) * (vol - 1) + (250,)
            factors = factor_multi._factors(closes, volumes, momentum)
            returns = [b / a - 1 for a, b in zip(closes, closes[1:])]
            self.assertAlmostEqual(factors[0], closes[20] / closes[20 - momentum] - 1)
            self.assertAlmostEqual(factors[1], 1 - closes[20] / closes[15])
            self.assertAlmostEqual(factors[2], -stdev(returns[-vol:]))
            self.assertAlmostEqual(factors[3], 250 * vol / (100 * (vol - 1) + 250))

    def test_turnover_ratio_not_standard_deviation_and_no_dates(self):
        steady = history(dated=False)
        for bar in steady:
            bar["volume"] = 100000
        bars = {"steady": steady, "rising": history(200, dated=False)}
        self.assertEqual(quant.run("factor_multi", bars, day=TODAY),
                         {"steady": 0, "rising": 1})
        self.assertEqual(factor_multi._factors((100,) * 21, (0,) * 20, 20),
                         (0.0, 0.0, 0.0, None))

    def test_only_same_completed_session_without_mutation(self):
        bars = {"first": history(180), "second": history(150),
                "stale": history(100, count=22)[:-1], "undated": history(5000, dated=False)}
        bars["stale"][-1]["volume"] = 5000
        bars["second"].extend([dict(day=day, close=10000, volume=5000)
                               for day in (TODAY, "2026-12-22")])
        original = deepcopy(bars)
        self.assertEqual(quant.run("factor_multi", bars, day=TODAY),
                         {"first": 1, "second": 0, "stale": 0, "undated": 0})
        self.assertEqual(bars, original)
        bars["second"].pop()
        bars["second"][-1]["partial"] = True
        self.assertEqual(factor_multi.signal(bars)["first"], 1)

    def test_missing_history_bad_dates_and_prices_are_not_candidates(self):
        bars = {"first": history(180), "second": history(), "short": history(900, count=20)}
        for name, broken in (("missing", {"day": ""}), ("bad", {"day": "not-a-date"}),
                             ("zero", {"close": 0}), ("gap", {"close": None}),
                             ("dup", {"day": "2026-12-18"}), ("invalid", {"volume": -1})):
            bars[name] = history(800)
            bars[name][-2].update(broken)
        self.assertEqual([k for k, v in factor_multi.signal(bars, day=TODAY).items() if v],
                         ["first"])
        self.assertEqual(factor_multi.signal({"alone": history()}), {"alone": 0})
        self.assertFalse(any(factor_multi.signal(bars, vol_window=21).values()))

    def test_adapter_passes_trading_day_keeps_top_one_and_other_engines(self):
        now = datetime(2026, 12, 21, 9, 40, tzinfo=clock.CN)
        bars = {"600001": history(200), "600002": history(100)}
        bars["600002"].append(dict(day=TODAY, close=10000, volume=5000))
        quotes = {c: market.Quote(c, int(now.timestamp()), "测试", 10000, 10000, 10000,
                                  10100, 9900, 9990, 10010, 5000, 5000, 10000, 100000)
                  for c in bars}
        strategy = make("quant", {"engine": "factor_multi"})
        self.assertEqual(strategy.version, "1.1.0")
        self.assertEqual(strategy.params, dict(engine="factor_multi", target_bp=400, stop_bp=200))
        ctx = Context(now, TODAY, 580, quotes, Account(), bars, strategy.params, {}, entry_only=True)
        d = strategy.decide(ctx)
        self.assertEqual((d.action, d.code), ("买入", "600001"))
        ctx.account.buy(now, quotes.pop(d.code), "测试", "quant")
        self.assertEqual(strategy.decide(ctx).reason, "排名第一已持仓")
        self.assertEqual(make("quant", {"engine": "volatility"}).version, "1.1.0")
        self.assertEqual(make("quant", {"engine": "seasonality"}).version, "1.1.0")


if __name__ == "__main__":
    unittest.main()
