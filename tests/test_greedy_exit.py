"""贪心持仓的独立卖点复核，全部使用合成行情和日线。"""
import unittest
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
from unittest.mock import patch

from arena import clock
from arena.account import Account, Position
from arena.greedy_exit import exit_signal
from arena.market import Quote
from arena.quant import factor_multi
from arena.strategies import Decision, REGISTRY
from arena.strategies.quant_holding import WINDOWS


NOW = datetime(2026, 12, 21, 10, tzinfo=clock.CN)
DATES = tuple((NOW - timedelta(days=i)).date().isoformat() for i in range(45, 0, -1)
              if (NOW - timedelta(days=i)).weekday() < 5)
A, B = "600001", "600002"


def quote(now, price, code=A):
    return Quote(code, int(now.timestamp()), "样本", price, 10000, 10000,
                 max(price, 10000), min(price, 10000), price, price, 500, 500,
                 1_000_000, 10_000_000)


def bars(prices):
    return [dict(day=d, close=p, volume=10000+i)
            for i, (d, p) in enumerate(zip(DATES[-len(prices):], prices))]


class GreedyExitTests(unittest.TestCase):
    def setUp(self):
        history = patch("arena.greedy_exit.databank.history_all", return_value={})
        self.history = history.start()
        self.addCleanup(history.stop)
        self.pos = Position(A, "样本", 2000, 10000, 1, DATES[-1], 10000)
        self.account = Account(positions={A: self.pos})

    def signal(self, strategy, price=10000, now=NOW, **params):
        source = dict(id="test", strategy=strategy, params=params)
        return exit_signal(source, self.account, now, {A: quote(now, price)}, DATES)

    def test_all_stock_strategies_obey_t_plus_one_then_allow_stop(self):
        cases = [(s, {}) for s in REGISTRY if s not in ("etf_hft", "quant")]
        cases += [("quant", {"engine": engine}) for engine in WINDOWS]
        for strategy, params in cases:
            with self.subTest(strategy=strategy, params=params):
                self.pos.buy_day = NOW.date().isoformat()
                self.assertFalse(self.signal(strategy, 9200, **params))
                self.pos.buy_day = DATES[-1]
                self.assertTrue(self.signal(strategy, 9200, **params))
        self.history.assert_not_called()

    def test_no_entry_round_no_etf_no_invalid_frame(self):
        self.assertFalse(self.signal("etf_hft", 9200))
        self.assertFalse(self.signal("unsupported", 9200))
        self.assertFalse(self.signal("low_dig", 9200, NOW.replace(hour=12)))
        q = quote(NOW, 9200)
        for frame in ({}, {A: replace(q, ts=q.ts-61)}, {A: replace(q, kind="etf")},
                      {A: replace(q, code=B)}):
            self.assertFalse(exit_signal({"strategy": "low_dig"}, self.account, NOW, frame, DATES))
        self.account.positions.clear()
        self.assertFalse(self.signal("low_dig", 9200))

    def test_own_age_cost_peak_and_saved_parameters(self):
        self.assertFalse(self.signal("full_board", max_hold_days=2))
        self.pos.buy_day = DATES[-2]
        self.assertIn("强度不足", self.signal("full_board", max_hold_days=2))
        self.assertFalse(self.signal("low_dig", 9700, stop_bp=350))
        self.pos.cost = 10200
        self.assertIn("失效线", self.signal("low_dig", 9700, stop_bp=350))
        self.pos.cost = 10000
        self.pos.peak = 10800
        source = dict(strategy="gap_momentum", params={"target_bp": 400})
        frame = {A: replace(quote(NOW, 10100), high=10800)}
        self.assertIn("冲高回落", exit_signal(source, self.account, NOW, frame, DATES))

    def test_gap_retention_when_checking_an_independent_holding(self):
        source = dict(strategy="gap_momentum")
        q = replace(quote(NOW, 10500), opening=10530, high=10700)
        before = deepcopy(self.account)
        self.assertEqual(exit_signal(source, self.account, NOW, {A: q}, DATES), "")
        self.assertEqual(self.account, before)
        self.assertIn("目标达成", exit_signal(source, self.account, NOW,
                                             {A: replace(q, opening=10700)}, DATES))
        self.history.assert_not_called()

    def test_trend_first_partial_sell_counts_and_does_not_execute(self):
        before = deepcopy(self.account)
        self.assertEqual(self.signal("trend_t", 10400, t_frac=0.25), "冲高做T卖出 25%")
        self.assertEqual(self.account, before)
        self.assertFalse(self.signal("trend_t", 10400, trend_bp=500))

    def test_strategy_cannot_mutate_accounts_or_saved_params(self):
        def intent(ctx):
            ctx.params["universe"].clear()
            ctx.account.positions.clear()
            return Decision("卖出", B, "其他股票")

        source = dict(strategy="trend_t", params={"universe": [A]})
        before = deepcopy((self.account, source))
        with patch("arena.strategies.trend_t.TrendT.decide", side_effect=intent):
            self.assertFalse(exit_signal(source, self.account, NOW, {A: quote(NOW, 9500)}, DATES))
        self.assertEqual((self.account, source), before)

    def test_low_revalidates_only_supplied_alternative_and_trend_uses_closes(self):
        now = NOW.replace(hour=14, minute=31)
        self.pos.buy_day = DATES[-5]
        self.history.return_value = {A: bars([10400] + [10200]*10), B: bars([10000]*20)}
        source = dict(strategy="low_dig", low_other=B)
        frame = {A: quote(now, 9900), B: quote(now, 10000, B)}
        self.assertIn("五日均线", exit_signal(source, self.account, now, frame, DATES))
        frame[B] = replace(frame[B], ask=0)
        self.assertFalse(exit_signal(source, self.account, now, frame, DATES))
        self.assertFalse(self.signal("low_dig", 9900, now))
        self.assertIn("十日均线", self.signal("trend_t", 9900, now))

    def test_quant_uses_full_cross_section_and_refreshes_daily_data(self):
        weak = bars([9900, 10100]*10 + [9700])
        strong = bars([10000 + i*10 for i in range(21)])
        self.pos.buy_day = DATES[-3]
        self.history.return_value = {A: strong, B: weak}
        with patch.object(factor_multi, "signal", wraps=factor_multi.signal) as rank:
            self.assertFalse(self.signal("quant", engine="factor_multi"))
            self.history.return_value = dict(self.history.return_value)
            self.assertFalse(self.signal("quant", engine="factor_multi"))
            self.assertEqual(rank.call_count, 1)
            self.history.return_value = {A: weak, B: strong}
            self.assertIn("多因子", self.signal("quant", engine="factor_multi"))
            self.assertEqual(rank.call_count, 2)
        self.pos.buy_day = DATES[-5]
        self.history.return_value = {A: bars([10000]*21 + [10200, 9800, 10300, 9700])}
        self.assertIn("100.0%", self.signal("quant", engine="volatility"))
        self.history.assert_called_with(260)
