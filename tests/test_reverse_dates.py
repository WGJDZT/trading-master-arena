"""跌停反核的历史基准与入场条件。报价和日线均在内存中构造。"""
import unittest
from copy import deepcopy
from datetime import datetime

from arena import clock, market
from arena.account import Account
from arena.strategies import Context, make


def history(*closes, dates=(15, 16, 17, 18)):
    return [{"day": f"2026-12-{d:02d}", "close": c} for d, c in zip(dates, closes)]


def signal(bars, last, prev, low, *, code="000521", day="2026-12-21", minute=585,
           params=None, others=None):
    now = datetime.fromisoformat(day).replace(hour=minute // 60, minute=minute % 60,
                                              tzinfo=clock.CN)
    # 还原信号现价与低点，盘口、成交量、成交额使用满足其他入场条件的样本。
    quote = market.Quote(code, int(now.timestamp()), "样本", last, prev, last,
                         last, low, last - 10, last + 10, 5000, 5000, 2_000_000, last * 2000)
    strategy = make("limit_down_bounce", params)
    ctx = Context(now, day, minute, {code: quote}, Account(), {**(others or {}), code: bars},
                  strategy.params, {}, entry_only=True)
    return strategy.decide(ctx)


class ReverseDateTests(unittest.TestCase):
    def test_four_false_positives_on_dec_21(self):
        # 12 月 21 日 09:45 的心跳。缺当日日线时，旧版把 15 日误当成三日前。
        for code, prices, last, low in [
            ("000521", (5790, 5210, 5010, 5120), 5220, 4960),
            ("002015", (11230, 10110, 9540, 9370), 9730, 9330),
            ("000530", (12370, 11130, 10200, 10360), 10500, 10150),
            ("000759", (5950, 5360, 5280, 5270), 5350, 5120),
        ]:
            with self.subTest(code=code):
                self.assertLess(last / prices[0], .93)
                self.assertGreater(last / prices[1], .93)
                bars = history(*prices)
                for extra in ([], history(50000, dates=(21,)), history(50000, 1, dates=(21, 22))):
                    result = signal(bars + extra, last, prices[-1], low, code=code)
                    self.assertEqual(result.action, "观望")

    def test_real_deep_drop_still_qualifies(self):
        # 12 月 18 日好当家，按 15 日 3.73 算为 -9.65%，仍满足原门槛。
        bars = history(3880, 3730, 3360, 3150, dates=(14, 15, 16, 17))
        result = signal(bars, 3370, 3150, 3150, code="600467", day="2026-12-18")
        self.assertEqual((result.action, result.code), ("买入", "600467"))
        self.assertIn("3日跌幅 -9.65%", result.thought)

    def test_exactly_three_prior_days_and_intraday_or_future_rows(self):
        prior = history(6000, 5800, 5200, dates=(16, 17, 18))
        for extra in ([], history(1000, dates=(21,)), history(2000, 50000, dates=(22, 23))):
            rows = prior + extra
            saved = deepcopy(rows)
            result = signal(rows, 5100, 5200, 5000)
            self.assertEqual(result.action, "买入")
            self.assertIn("3日跌幅 -15.00%", result.thought)
            self.assertEqual(rows, saved)

    def test_missing_history_cannot_shift_the_window_or_borrow_other_symbols(self):
        complete = history(7000, 6000, 5800, 5200)
        for bars in ([], complete[2:] + history(6000, 6000, dates=(21, 22)),
                     complete[:-1], complete[:2] + complete[3:],
                     history(7000, 0, 5800, 5200), history(7000, 6000, None, 5200)):
            with self.subTest(bars=bars):
                result = signal(bars, 5100, 5200, 5000, others={"600467": complete})
                self.assertEqual(result.action, "观望")

    def test_incomplete_or_malformed_bars_do_not_count_as_closes(self):
        complete = history(7000, 6000, 5800, 5200)
        for change in ({"partial": True}, {"day": None}, {"day": 20261218},
                       {"day": "2026-12-17"}, {"close": float("nan")}, {"close": "5200"}):
            with self.subTest(change=change):
                bars = complete[:-1] + [{**complete[-1], **change}]
                result = signal(bars, 5100, 5200, 5000, others={"600467": complete})
                self.assertEqual(result.action, "观望")

    def test_legacy_undated_fixture_still_has_a_current_stub(self):
        rows = [{"close": n} for n in (6000, 5600, 5200, 5100)]
        self.assertEqual(signal(rows, 5100, 5200, 5000).action, "买入")
        self.assertEqual(signal(rows[1:], 5100, 5200, 5000).action, "观望")

    def test_custom_lookback_and_unchanged_opening_rules(self):
        bars = history(5000, 5000, 5700, 5200)
        self.assertEqual(signal(bars, 5100, 5200, 5000).action, "观望")
        result = signal(bars, 5100, 5200, 5000, params={"drop_days": 2})
        self.assertEqual(result.action, "买入")
        self.assertIn("2日跌幅 -10.53%", result.thought)
        for minute, expected in ((584, "观望"), (585, "买入"), (869, "买入"), (870, "观望")):
            # 三日跌幅不够时，触及跌停并反弹仍可独立触发。
            self.assertEqual(signal(bars, 5100, 5200, 4680, minute=minute).action, expected)
        self.assertEqual(signal(bars, 4690, 5200, 4680).action, "观望")
        self.assertEqual(make("limit_down_bounce").version, "1.1.0")


if __name__ == "__main__":
    unittest.main()
