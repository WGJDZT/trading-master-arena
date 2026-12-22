"""低波轮动回归测试，仅使用构造的日线、行情与内存账户。"""
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from arena import market, quant
from arena.account import Account
from arena.quant import base, volatility
from arena.strategies import Context, make


def bars(prices):
    return [{"close": p} for p in prices]


def cooling():
    return bars([9700, 10300, 9800, 10200] + [10000] * 21)


class LowVolWindowTests(unittest.TestCase):
    def test_each_window_matches_existing_sample_volatility(self):
        prices = [10000 + (i * i * 23) % 420 for i in range(180)]
        for window in (3, 20):
            series = base.realized_vol_by_day(bars(prices), window)
            self.assertEqual(len(series), len(prices))
            self.assertEqual(series[:window], [None] * window)
            self.assertGreater(series[window], 0)
            for i in range(window, len(series)):
                self.assertAlmostEqual(series[i], base.hv(prices[i-window:i+1], window), places=14)

    def test_cooling_buys_rising_tied_and_short_windows_do_not(self):
        low = cooling()
        data = {"low": low, "short": low[1:], "rising": low[::-1],
                "flat": bars([10000] * 170)}
        self.assertEqual(quant.run("volatility", data),
                         {"low": 1.0, "short": 0.0, "rising": 0.0, "flat": 0.0})
        self.assertEqual(base.realized_vol_by_day(low)[-1], 0.0)

    def test_excludes_current_keeps_true_zeroes_and_strict_cutoff(self):
        # 之前五个完整窗口中恰有一个波动率为零，当前也为零，分位是 20%。
        data = {"s": cooling() + bars([10000])}
        self.assertEqual(volatility.signal(data)["s"], 0.0)
        self.assertEqual(volatility.signal(data, low_pct=20.1)["s"], 1.0)
        self.assertEqual(volatility.signal(data, low_pct=20.1, lookback=4)["s"], 0.0)

    def test_bad_closes_cannot_create_a_new_low_or_reuse_a_stale_signal(self):
        data = {"s": cooling()}
        self.assertEqual(volatility.signal(data)["s"], 1.0)
        for bad in (0, -1, None):
            data["s"][-1]["close"] = bad
            self.assertEqual(volatility.signal(data)["s"], 0.0)
        data["s"][-1]["close"] = 10500
        self.assertEqual(volatility.signal(data)["s"], 0.0)
        self.assertEqual(volatility.signal({"s": cooling() + [{}]})["s"], 0.0)
        # 当前完整，但前四期都包含缺失值，没有可比较的历史样本。
        self.assertEqual(volatility.signal({"s": [{} for _ in range(4)] + bars([10000]*21)})["s"], 0.0)

    def test_only_free_symbols_compete_and_quote_freshness_still_applies(self):
        now = datetime(2026, 12, 21, 9, 40, tzinfo=timezone(timedelta(hours=8)))
        def quote(code):
            return market.Quote(code, int(now.timestamp()), "测试", 10000, 10000,
                                10000, 10100, 9900, 9990, 10010, 5000, 5000, 10000, 100000)
        strategy = make("quant", {"engine": "volatility"})
        data = {code: cooling() for code in ("600001", "600002", "600003")}
        free = {c: quote(c) for c in ("600001", "600002")}
        ctx = Context(now, "2026-12-21", 579, free, Account(), data, strategy.params,
                      {}, entry_only=True)
        self.assertEqual(strategy.decide(ctx).action, "观望")
        ctx.m = 580
        first = strategy.decide(ctx)
        self.assertEqual((first.action, first.code), ("买入", "600002"))
        free.pop(first.code)
        second = strategy.decide(ctx)
        self.assertEqual((second.action, second.code), ("买入", "600001"))
        ctx.now += timedelta(seconds=61)
        self.assertEqual(strategy.decide(ctx).action, "观望")
        free.clear()
        self.assertEqual(sum(quant.run("volatility", data, quotes=free).values()), 0.0)


if __name__ == "__main__":
    unittest.main()
