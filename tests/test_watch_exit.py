"""浮窗逐仓提示。只用内存构造的交易上下文。"""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
import unittest

from arena import clock
from arena.account import Account, Position
from arena.config import DEFAULT_AGENTS
from arena.market import Quote
from arena.strategies import make, Context
from arena.watch_exit import DailyReview, projection


DAY = "2026-12-22"
BASE = datetime.fromisoformat(DAY).replace(tzinfo=clock.CN)


def stamp(hm):
    return int(BASE.replace(hour=hm//100, minute=hm%100).timestamp())


def context(key, hm=1000, *, age=1, buy_ts=0, last=10000, bid=None, ask=None, vwap=10000, params=None):
    now = datetime.fromtimestamp(stamp(hm), clock.CN)
    etf = key == "etf_hft"
    prior = tuple((now.date() - timedelta(days=n)).isoformat() for n in range(age, 0, -1))
    code = "513600" if etf else "600000"
    q = Quote(code, int(now.timestamp()), "测试", last, 10000, 10000, max(10000, last),
              min(10000, last), last-1 if bid is None else bid, last+1 if ask is None else ask,
              10000, 10000, 1000000, vwap*1000, kind="etf" if etf else "stock")
    pos = Position(code, "测试", 1000, 10000, buy_ts, prior[0] if prior else DAY, max(last, 10000))
    account = Account(positions={code: pos})
    return Context(now, DAY, clock.minute(now), {code: q}, account, {}, make(key, params).params,
                   {}, view=code, prior_days=prior)


class ExitHints(unittest.TestCase):
    def test_12_agents_match_real_price_trigger_without_side_effects(self):
        for spec in DEFAULT_AGENTS:
            key = spec.strategy
            with self.subTest(agent=spec.id):
                ctx = context(key, hm=947, age=0 if key == "etf_hft" else 1, last=9300,
                              buy_ts=stamp(945), params=spec.params)
                before = deepcopy(ctx)
                row = projection(key, ctx)
                self.assertEqual(ctx, before)
                self.assertEqual(make(key, ctx.params).decide(ctx).action, row["side"])
                self.assertEqual((row["priority"], row["price"], row["at"]), (100, 9299, stamp(947)))

    def test_stale_missing_or_wrong_view(self):
        ctx = context("dragon_board")
        for invalid in [replace(ctx, quotes={}), replace(ctx, now=ctx.now+timedelta(seconds=61)),
                        replace(ctx, view="600001"), replace(ctx, account=Account())]:
            self.assertIsNone(projection("dragon_board", invalid))

    def test_locked_and_impossible_orders(self):
        for ctx in [context("gap_momentum", age=0, last=9500), context("gap_momentum", last=9000),
                    context("gap_momentum", last=9500, bid=0), context("gap_momentum", hm=1500)]:
            row = projection("gap_momentum", ctx)
            self.assertEqual((row["side"], row["price"], row["at"]), ("观察", 0, 0))
        lunch = projection("low_dig", context("low_dig", hm=1130, last=9300))
        self.assertEqual((lunch["side"], lunch["at"]), ("观察", stamp(1300)))

    def test_review_does_not_promise_exit(self):
        for key, hm, check in [("tail_overnight", 940, 945), ("tail_overnight", 1100, 1120),
                               ("dragon_board", 940, 950), ("gap_momentum", 1100, 1120),
                               ("momentum_break", 1100, 1120), ("limit_down_bounce", 1100, 1125)]:
            with self.subTest(key=key, hm=hm):
                row = projection(key, context(key, hm))
                self.assertIn("复核", row["condition"])
                self.assertEqual(row["at"], stamp(check))
                self.assertTrue(60 < row["priority"] < 100)
        tail = projection("tail_overnight", context("tail_overnight", hm=1400, last=10200))
        self.assertEqual(tail["at"], stamp(1455))
        self.assertIn("到期", tail["condition"])
        board = projection("dragon_board", context("dragon_board", hm=1000, last=11000))
        self.assertEqual(board["at"], 0)
        self.assertIn("9.500", board["condition"])

    def test_full_board_tracks_lock_review_and_complete_sale(self):
        key = "full_board"
        locked = projection(key, context(key, age=0, last=9300))
        self.assertEqual(locked["side"], "观察")
        self.assertIn("T+1", locked["condition"])
        review = projection(key, context(key, hm=940))
        self.assertEqual(review["at"], stamp(950))
        self.assertIn("封板复核", review["condition"])
        self.assertIn("止损≤9.500", review["condition"])
        blocked = projection(key, context(key, last=9300, bid=0))
        self.assertEqual((blocked["side"], blocked["price"]), ("观察", 0))
        sale = projection(key, context(key, last=9300))
        self.assertEqual((sale["side"], sale["priority"]), ("卖出", 100))
        self.assertIn("全部卖出 1000 股", sale["condition"])

    def test_trend_available_cover_and_risk_priority(self):
        key = "trend_t"
        ctx = context(key, last=10200)
        trend = make(key)
        trend._t_day = DAY
        trend.t_open[ctx.view] = (10300, 300)
        before = deepcopy(vars(trend))
        row = projection(key, ctx, trend=trend)
        self.assertEqual((row["priority"], row["side"], row["price"]), (100, "买入", 10201))
        self.assertIn("10.264", row["condition"])
        self.assertEqual(vars(trend), before)
        self.assertEqual(projection(key, context(key, last=10300), trend=trend)["at"], 0)
        self.assertEqual(projection(key, context(key, ask=0), trend=trend)["side"], "观察")
        self.assertEqual(projection(key, context(key, last=9600), trend=trend)["side"], "卖出")
        trend._t_day = "2026-12-21"
        self.assertIn("高抛", projection(key, ctx, trend=trend)["condition"])
        self.assertEqual(trend.t_open, {ctx.view: (10300, 300)})
        trend._bought[ctx.view] = (DAY, 1000)
        self.assertEqual(projection(key, context(key, last=9600), trend=trend)["side"], "观察")

    def test_low_rechecks_alternative_without_writing(self):
        key = "low_dig"
        ctx = context(key, hm=1430, age=5, last=9999)
        ctx.bars[ctx.view] = [dict(day=d, close=10000) for d in ctx.prior_days]
        other = "600001"
        ctx.bars[other] = [dict(close=10000) for _ in range(20)]
        ctx.quotes[other] = replace(ctx.quotes[ctx.view], code=other)
        self.assertEqual(projection(key, ctx)["at"], 0)
        self.assertEqual(projection(key, ctx, low_other=other)["priority"], 100)
        self.assertEqual(projection(key, context(key, hm=1420, age=20))["at"], stamp(1430))

    def test_quant_exit_by_vwap_and_missing_bars(self):
        for engine in ("volatility", "seasonality", "pair_trading", "factor_multi"):
            ctx = context("quant", age=6, params={"engine": engine})
            self.assertEqual(projection("quant", ctx)["at"], 0)
            ctx.quotes[ctx.view] = replace(ctx.quotes[ctx.view], amount=10400000)
            self.assertEqual(projection("quant", ctx)["priority"], 100)

    def test_quant_uses_one_display_review_across_holdings(self):
        ctx = context("quant", age=10)
        ctx.bars[ctx.view] = [
            dict(day=(BASE.date() - timedelta(days=n)).isoformat(), close=10000, volume=1000000)
            for n in range(21, 0, -1)]
        other = "600001"
        ctx.bars[other] = list(ctx.bars[ctx.view])
        ctx.quotes[other] = replace(ctx.quotes[ctx.view], code=other)
        ctx.account.positions[other] = replace(ctx.position(), code=other)
        daily = DailyReview("factor_multi", ctx.day, ctx.bars)
        for code in ctx.account.positions:
            held = replace(ctx, view=code)
            self.assertEqual(projection("quant", held), projection("quant", held, daily=daily))
        self.assertEqual(set(daily._signals), set(ctx.account.positions))

    def test_hft_dynamic_horizon_ignores_lunch_and_caps_at_flatten(self):
        key = "etf_hft"
        for bought, hm, last, expected in [(stamp(1115), 1120, 10010, stamp(1300)),
                                            (stamp(1118)+30, 1125, 10010, stamp(1303)+30),
                                            (stamp(1118)+30, 1301, 10010, stamp(1303)+30),
                                            (stamp(1000), 1005, 10024, stamp(1030)),
                                            (stamp(1440), 1441, 10010, stamp(1450))]:
            ctx = context(key, hm=hm, age=0, buy_ts=bought, last=last)
            row = projection(key, ctx)
            self.assertEqual(row["at"], expected)
            self.assertIn("10.045", row["condition"])
            self.assertIn("9.965", row["condition"])
        ctx = context(key, hm=1304, age=0, buy_ts=stamp(1118)+30)
        self.assertEqual(projection(key, ctx)["priority"], 100)
        self.assertEqual(projection(key, context(key, hm=1450, age=0, bid=0))["side"], "观察")


if __name__ == "__main__":
    unittest.main()
