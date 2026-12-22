"""ETF 时间退出与同买点估值。全部使用构造行情和内存对象。"""
import unittest
from dataclasses import replace
from datetime import datetime, timedelta

from arena import clock
from arena.account import Account, Position
from arena.market import Quote
from arena.strategies.base import Context
from arena.strategies.etf_hft import EtfHft, horizon_seconds
from tools.backtest_etf_horizon import Pair, actual, estimate


DAY = "2026-12-21"
START = datetime(2026, 12, 21, 10, 0, tzinfo=clock.CN)
CODE = "513600"


class HorizonTest(unittest.TestCase):
    def setUp(self):
        self.strategy = EtfHft()

    def decide(self, now, *, bought=START, bid=10000, last=None, peak=10000, vwap=10000,
               lag=0, code=CODE):
        last = bid if last is None else last
        pos = Position(code, "ETF", 1000, 10000, int(bought.timestamp()), DAY, peak)
        q = Quote(code, int(now.timestamp())-lag, "ETF", last, 10000, 10000, 10200, 9800,
                  bid, last+1, 100000, 100000, 1000000, vwap*1000, kind="etf")
        account = Account(positions={code: pos})
        account.mark({code: q})
        ctx = Context(now, DAY, clock.minute(now), {code: q}, account, {}, self.strategy.params, {})
        return self.strategy.decide(ctx)

    def test_timeouts_use_current_target_and_position_high_not_daily_high(self):
        # 当日最高价已越过目标，但持仓之前的最高价不能延长持有。
        for caps, quote in [(900, dict(bid=10022)), (1200, dict(bid=10012, peak=10023)),
                            (1800, dict(bid=10023, last=10024))]:
            with self.subTest(caps=caps):
                at = START + timedelta(seconds=caps)
                self.assertEqual(self.decide(at-timedelta(seconds=1), **quote).action, "观望")
                result = self.decide(at, **quote)
                self.assertEqual(result.action, "卖出")
                self.assertIn("持仓超时", result.reason)
                self.assertIn(f"{caps}/{caps}s", result.detail)
        self.strategy.params["profit_bp"] = 40
        self.assertEqual(self.decide(START+timedelta(minutes=20), bid=10020).action, "观望")

    def test_bid_and_last_are_distinct_and_high_can_fade(self):
        when = START + timedelta(minutes=20)
        self.assertEqual(self.decide(when, bid=10022, last=10035).action, "卖出")
        self.assertEqual(self.decide(when, bid=10023, last=10035).action, "观望")
        self.assertEqual(self.decide(when, bid=10023, last=10034, peak=10035).action, "卖出")
        # 另一只 ETF 不继承上个标的的峰值或上限。
        other = self.decide(START+timedelta(minutes=15), code="513310")
        self.assertIn("持仓超时", other.reason)

    def test_trade_seconds_ignore_lunch_at_second_precision(self):
        buy = START.replace(hour=11, minute=18, second=30)
        end = START.replace(hour=13, minute=3, second=30)
        self.assertEqual(self.decide(end-timedelta(seconds=1), bought=buy).action, "观望")
        self.assertIn("持仓超时 900s", self.decide(end, bought=buy).reason)

    def test_priority_risk_and_flatten_even_if_time_is_due(self):
        for seconds in (1, 1800):
            now = START+timedelta(seconds=seconds)
            self.assertIn("止盈", self.decide(now, bid=10045).reason)
            self.assertIn("止损", self.decide(now, bid=9965).reason)
            self.assertIn("跌破均价", self.decide(now, bid=10001, vwap=10050).reason)
        now = START.replace(hour=14, minute=50)
        self.assertIn("尾盘平仓", self.decide(now, bid=10045).reason)
        self.assertEqual(self.decide(now, lag=61).action, "观望")

    def test_parameter_limits_and_no_tuning(self):
        self.assertEqual(horizon_seconds(60, 45, 0, 0, 0), 300)
        self.assertEqual(horizon_seconds(3600, 45, 35, 35, 35), 1800)
        original = self.strategy.params.copy()
        self.decide(START+timedelta(minutes=15))
        self.assertEqual(original, self.strategy.params)
        self.assertEqual(self.strategy.version, "4.9-port.2")


class PairedMarksTest(unittest.TestCase):
    def setUp(self):
        b = dict(day=DAY, code=CODE, price=10000, amount=1000000, fee=500, stamp=0, impact=100,
                 qty=1000, ts=int(START.timestamp())+1)
        s = dict(b, ts=b["ts"]+1200, reason="持仓超时", price=10010, amount=1001000, impact=101,
                 pnl=123456789)  # 禁止把账本累计值或舍入后的单笔字段当作现金流。
        self.pair = Pair(b, s, {m:10006 for m in range(600,631)})

    def test_replay_starts_after_buy_and_does_not_use_future_or_real_exit(self):
        a = estimate(self.pair, "adaptive")
        self.assertEqual(a.ts, int(START.timestamp())+16*60)
        self.assertEqual(a.reason, "15分")
        self.assertEqual((a.net, a.cost), (-601, 1201))
        self.assertEqual(actual(self.pair).net, -201)
        self.assertEqual(estimate(self.pair, "adaptive", "delay").ts, a.ts+60)
        changed = replace(self.pair, sell={}, points={**self.pair.points, 600:9500, 617:11000})
        self.assertEqual(estimate(changed, "adaptive"), a)
        self.assertEqual(estimate(self.pair, "adaptive", "cut"), a)

    def test_missing_minutes_are_not_imputed_or_looked_through(self):
        del self.pair.points[603]
        self.assertIsNone(estimate(self.pair, "adaptive"))
        self.pair.points[601] = 10100
        self.assertEqual(estimate(self.pair, "adaptive").reason, "止盈")
        self.pair.points[601] = 9900
        self.assertEqual(estimate(self.pair, "adaptive").reason, "止损")

    def test_different_exit_models_and_lunch_break(self):
        protected = replace(self.pair, sell=dict(self.pair.sell, ts=self.pair.buy["ts"]+42,
                                                 reason="止损/跌破均价"))
        self.assertEqual(estimate(protected, 20, "risk"), actual(protected))
        self.assertEqual(estimate(self.pair, 30, "cut"), actual(self.pair))
        buy = START.replace(hour=11, minute=18)
        times = [*range(679,690), *range(780,784)]
        lunch = replace(self.pair, buy=dict(self.pair.buy, ts=int(buy.timestamp())),
                        points={m:10006 for m in times})
        self.assertEqual(estimate(lunch, "adaptive").ts, int(START.replace(hour=13, minute=3).timestamp()))


if __name__ == "__main__":
    unittest.main()
