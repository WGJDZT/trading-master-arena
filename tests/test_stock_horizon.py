"""动态持股集成验证，仅构造内存持仓和临时报价。"""
import unittest
from datetime import datetime, timedelta

from arena import clock, config, market
from arena.account import Account, Position
from arena.strategies import Context, describe, make
from arena.strategies.stock_horizon import prior_closes

NOW = datetime(2026, 12, 21, 10, 0, tzinfo=clock.CN)
DAYS = tuple(sorted((NOW-timedelta(days=i)).date().isoformat()
                    for i in range(1, 55) if (NOW-timedelta(days=i)).weekday() < 5))
CODE = "600001"
KEYS = ["dragon_board", "full_board", "tail_overnight", "momentum_break", "limit_down_bounce",
        "gap_momentum", "low_dig", "trend_t"]


def ctx(age=1, minute=680, last=10000, opening=10000, high=None, cost=10000,
        prev=10000, vwap=10000, closes=()):
    day = NOW.date().isoformat()
    t = NOW.replace(hour=minute//60, minute=minute%60)
    account = Account()
    buy = DAYS[-age] if age else day
    prices = [opening,last]
    q = market.Quote(CODE,int(t.timestamp()),"示例",last,prev,opening,high or max(prices),
                     min(prices),last,last,1000,1000,1000000,vwap*1000)
    account.positions[CODE] = Position(CODE,q.name,1000,cost,0,buy,max(last,cost))
    bars = [dict(day=d,close=c) for d,c in zip(DAYS[-len(closes):],closes)]
    return Context(t,day,minute,{CODE:q},account,{CODE:bars},{},{},view=CODE,prior_days=DAYS)


class StockHorizonTests(unittest.TestCase):
    def test_age_is_session_count(self):
        state = ctx()
        self.assertEqual(state.position().buy_day,"2026-12-18")
        self.assertEqual(state.age(),1)
        self.assertEqual(ctx(age=0).age(),0)
        self.assertEqual(ctx(age=25).age(),25)
        state.prior_days = ()
        self.assertEqual(state.age(),1)
        state.entry_only = True
        self.assertEqual(state.age(),0)

    def test_no_early_sale_or_stale_quotes(self):
        for key in KEYS:
            s = make(key)
            self.assertEqual(s.decide(ctx(0,895,last=9300)).action,"观望",key)
            c = ctx(5,895,last=9300)
            c.now += timedelta(seconds=62)
            self.assertNotEqual(s.decide(c).action,"卖出",key)

    def test_dragon_keeps_sealed_but_reacts_to_fading_and_stop(self):
        dragon = make("dragon_board")
        self.assertEqual(dragon.decide(ctx(minute=589)).action,"观望")
        self.assertEqual(dragon.decide(ctx(minute=590)).action,"卖出")
        self.assertEqual(dragon.decide(ctx(4,last=10600)).action,"观望")
        self.assertEqual(dragon.decide(ctx(4,last=10600,high=10900)).action,"卖出")
        self.assertEqual(dragon.decide(ctx(5,last=10600)).action,"卖出")
        self.assertEqual(dragon.decide(ctx(6,last=11000)).action,"观望")
        self.assertEqual(dragon.decide(ctx(6,last=11060,prev=10050)).action,"观望")
        self.assertEqual(dragon.decide(ctx(minute=571,last=9400)).reason,"打板止损")
        self.assertEqual(make("dragon_board",dict(max_hold_days=2)).decide(ctx()).action,"观望")

    def test_tail_and_gap_are_distinct(self):
        tail = make("tail_overnight")
        self.assertEqual(tail.decide(ctx(last=10200)).action,"观望")
        self.assertEqual(tail.decide(ctx(last=10200,high=10400)).action,"卖出")
        self.assertEqual(tail.decide(ctx(minute=895,last=10200)).action,"卖出")
        self.assertEqual(tail.decide(ctx(age=2,minute=571,last=10200)).action,"卖出")
        self.assertEqual(tail.decide(ctx(minute=571,last=9900)).action,"卖出")
        gap = make("gap_momentum")
        self.assertEqual(gap.decide(ctx(1,680,last=10400)).action,"观望")
        self.assertEqual(gap.decide(ctx(1,680,last=10400,opening=9800)).action,"卖出")
        self.assertEqual(gap.decide(ctx(3,680,last=10400)).action,"卖出")

    def test_reverse_before_lunch_and_breakout(self):
        bounce = make("limit_down_bounce")
        self.assertEqual(bounce.decide(ctx(minute=684)).action,"观望")
        self.assertEqual(bounce.decide(ctx(minute=685)).action,"卖出")
        self.assertEqual(bounce.decide(ctx(minute=685,last=10200)).action,"观望")
        self.assertEqual(bounce.decide(ctx(3,685,last=10200)).action,"卖出")
        self.assertEqual(bounce.decide(ctx(minute=600,last=10400)).reason,"反弹目标达成")
        self.assertEqual(bounce.decide(ctx(5,685,last=9000)).action,"观望")
        chase = make("momentum_break")
        self.assertEqual(chase.decide(ctx(1,679)).action,"观望")
        self.assertEqual(chase.decide(ctx(1,680)).action,"卖出")
        self.assertEqual(chase.decide(ctx(4,680,last=10200)).action,"观望")
        self.assertEqual(chase.decide(ctx(5,680,last=10200)).action,"卖出")
        self.assertEqual(chase.decide(ctx(1,600,last=10500)).action,"卖出")
        self.assertEqual(chase.decide(ctx(1,600,vwap=10200)).action,"卖出")

    def test_low_only_rotates_weak_position_when_alternative_still_valid(self):
        from dataclasses import replace
        low = make("low_dig")
        c=ctx(5,870,last=9900,closes=[10000]*20)
        self.assertEqual(low.decide(c).action,"观望")
        other="600002"
        c.quotes[other]=replace(c.quotes[CODE],code=other,last=10000,ask=10000,low=10000)
        c.bars[other]=c.bars[CODE]
        entry=replace(c,entry_only=True,quotes={other:c.quotes[other]})
        self.assertEqual(low.decide(entry).action,"买入")
        self.assertEqual(low.decide(c).action,"卖出")
        c.quotes[other]=replace(c.quotes[other],ask=0)
        self.assertEqual(low.decide(c).action,"观望")
        self.assertEqual(low.decide(ctx(10,870,last=9900,closes=[10000]*5)).action,"卖出")
        self.assertEqual(low.decide(ctx(10,870,last=10200,closes=[10000]*5)).action,"观望")
        self.assertEqual(low.decide(ctx(20,870)).action,"卖出")

    def test_trend_uses_prior_complete_sessions(self):
        trend=make("trend_t")
        bars=[10300]+[10200]*10
        c=ctx(5,870,closes=bars)
        c.bars[CODE].append(dict(day=c.day,close=1))
        self.assertEqual(prior_closes(c,CODE,11),bars)
        self.assertTrue(trend.decide(c).exit_base)
        del c.bars[CODE][-3]
        self.assertEqual(trend.decide(c).action,"观望")
        self.assertEqual(trend.decide(ctx(4,870,closes=bars)).action,"观望")
        self.assertEqual(trend.decide(ctx(30,870,closes=[9900]*11)).action,"观望")
        self.assertTrue(trend.decide(ctx(30,870,closes=[10100]*11)).exit_base)

    def test_all_profiles_have_horizons(self):
        for spec in config.DEFAULT_AGENTS:
            engine=spec.params.get("engine")
            rules=describe(spec.strategy,engine)
            self.assertIn(rules["holding"],rules["exit"])
            self.assertEqual(make(spec.strategy,spec.params).version,
                             "4.9-port.2" if spec.id=="hft" else "1.1.0")
