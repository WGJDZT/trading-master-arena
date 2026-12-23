"""当日候选排序。全部行情和历史样本均为合成数据。"""
import unittest
from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from math import log
from unittest.mock import patch

from arena import clock, greedy_rank, sizing
from arena.account import charges, money
from arena.config import LOT
from arena.greedy_rank import rank_today, temperature
from arena.market import Quote


class GreedyRankTests(unittest.TestCase):
    now = datetime(2026, 1, 8, 10, 0, tzinfo=clock.CN)
    a, b, c = "600001", "600002", "600003"

    def quote(self, code, **changes):
        q = Quote(code, int(self.now.timestamp()), "样本" + code, 10100, 10000, 10000,
                  11000, 9000, 10090, 10110, 1000, 1000, 100000, 1000000)
        return replace(q, **changes)

    def row(self, code, strength=70, rank=1, **changes):
        return dict(dict(code=code, strength=strength, rank=rank, last_m=580, last=9950,
                         score=1, reason="入选理由"), **changes)

    def board(self, strategy, rows, samples=(), **changes):
        source = dict(id=strategy, strategy=strategy, name="测试个体", params={})
        return dict(source, **changes), rows, sizing.summarize(samples)

    def setUp(self):
        self.frame = {code: self.quote(code) for code in (self.a, self.b, self.c)}
        # 用恒等校准隔离原始评分和顺位测试。校准测试另行给定可手算的系数。
        self.model = dict(intercept=0., slope=1., offsets={}, typical=[400., 400., 3.],
                          profiles={}, amount_prior=1, days_prior=2)
        model = patch.object(greedy_rank, "CALIBRATION", self.model)
        model.start()
        self.addCleanup(model.stop)

    def rank(self, boards, temp=50., capital=1000000):
        return rank_today(self.now, self.frame, capital, temp, boards)

    def test_temperature_counts_flats_and_uses_rounded_basis_points(self):
        self.assertEqual(temperature({}), (None, 0, 0))
        self.frame[self.b] = self.quote(self.b, last=9900)
        self.frame[self.c] = self.quote(self.c, last=10000)
        self.frame["600004"] = self.quote("600004", last=500010, prev=500000)
        self.frame["600005"] = self.quote("600005", prev=0)
        self.frame["510001"] = self.quote("510001", kind="etf")
        self.assertEqual(temperature(self.frame), (25., 1, 1))
        self.assertEqual(temperature({"510001": self.frame["510001"]}), (None, 0, 0))
        del self.frame["600004"]
        self.assertEqual(temperature(self.frame), (33.3, 1, 1))

    def test_temperature_reverses_equal_strength_styles_and_preserves_live_fields(self):
        boards = [self.board("dragon_board", [self.row(self.a)], id="dragon"),
                  self.board("low_dig", [self.row(self.b, score=10)]),
                  self.board("quant", [self.row(self.c)], params={"engine": "volatility"})]
        before = deepcopy((boards, self.frame))
        hot, cold = self.rank(boards, 80.), self.rank(boards, 20.)
        self.assertEqual([x["code"] for x in hot], [self.a, self.c, self.b])
        self.assertEqual([x["code"] for x in cold], [self.b, self.c, self.a])
        self.assertEqual(hot[0], dict(code=self.a, name="样本" + self.a, agent="测试个体",
                                      agent_id="dragon", strength=70, score=78.,
                                      raw_rate_bp=5560, rate_bp=5560,
                                      wins=0, trades=0, rank=1, last=10100, reason="入选理由",
                                      last_m=580, adjusted_bp=5000, temperature=80.,
                                      upside_bp=400., downside_bp=400., expected_bp=44.8,
                                      expected_days=3., daily_bp=14.9333))
        self.assertEqual(hot[1]["score"], 66.)
        self.assertEqual((boards, self.frame), before)
        self.assertEqual(self.rank(boards, None), [])
        self.assertEqual(self.rank(boards, 0.)[0]["code"], self.b)

    def test_expected_return_beats_higher_win_rate_and_selects_same_symbol_source(self):
        sample = [(self.c, True, "强"), (self.c, False, "强")] * 25
        high = self.board("dragon_board", [self.row(self.a, 90)], sample)
        other = self.board("low_dig", [self.row(self.a, 70), self.row(self.b, 69)], sample)
        for board, up, down in ((high, 100, 750), (other, 700, 200)):
            board[2]["payoffs"] = tuple((c, level, up if won else -down, 3)
                                          for c, won, level in sample)
        before = deepcopy((high, other))
        best = self.rank([high, other])
        self.assertEqual(len(best), 2)
        self.assertEqual(best[0]["agent_id"], "low_dig")
        winner = next(r for r in best if r["code"] == self.a)
        loser = self.rank([high])[0]
        self.assertLess(winner["rate_bp"], loser["rate_bp"])
        self.assertGreater(winner["expected_bp"], 0)
        self.assertLess(loser["expected_bp"], 0)
        self.assertEqual(self.rank([other, high]), best)
        self.assertEqual((high, other), before)

    def test_payoff_signs_shrinkage_and_ties(self):
        samples = ((self.a, "强", 800., 2), (self.b, "", -800., 3), (self.c, "中", 0., 1))
        # 持平与亏损同属未赢样本。天数按所有平仓统计，先验权重独立。
        self.assertEqual(greedy_rank.estimates(samples, "low_dig", self.model), (600., 400., 2.4))

    def test_cold_start_uses_strategy_priors_and_falls_back_per_side(self):
        self.model["profiles"]["trend_t"] = [700., 350., 4.]
        estimate = greedy_rank.estimates
        self.assertEqual(estimate((), "trend_t", self.model), (700., 350., 4.))
        self.assertEqual(estimate((), "other", self.model), (400., 400., 3.))
        self.assertEqual(estimate(((self.a, "", 300., 1),), "trend_t", self.model),
                         (500., 350., 3.))
        self.assertEqual(estimate(((self.a, "", -150., 7),), "trend_t", self.model),
                         (700., 250., 5.))
        self.model["profiles"]["trend_t"] = [700., 350., .5]
        self.assertEqual(estimate((), "trend_t", self.model)[2], 1.)

    def test_calibration_uses_slope_and_strategy_offset_with_bounds(self):
        model = dict(self.model, intercept=log(3), slope=.5, offsets={"trend_t": -log(2)})
        rate = greedy_rank.calibrated_rate
        # 80% 的赔率为 4，平方根为 2。策略修正后的赔率为 2 × 3 ÷ 2。
        self.assertEqual(rate(8000, "trend_t", model), 7500)
        self.assertEqual(rate(8000, "other", model), 8571)
        self.assertLess(rate(5000, "trend_t", model), rate(8000, "trend_t", model))
        for raw, bound in ((0, 100), (10000, 9900)):
            self.assertEqual(rate(raw, "other", self.model), bound)
        for shift, bound in ((-10., 100), (10., 9900)):
            self.assertEqual(rate(5000, "other", dict(self.model, intercept=shift)), bound)

    def test_rank_uses_engine_calibration_and_full_net_forecast(self):
        self.model.update(intercept=log(3), offsets={"volatility": -log(2)},
                          profiles={"volatility": [500., 300., 3.]})
        board = self.board("quant", [self.row(self.a, 50)],
                           [(self.c, True, "中"), (self.c, False, "中")],
                           params={"engine": "volatility"})
        board[2]["payoffs"] = ((self.c, "中", 1000., 4), (self.c, "中", -200., 6))
        pick = self.rank([board])[0]
        # 净预期 = 60% × 750 − 40% × 250 = 350 bp，预计占用四个交易日。
        expected = dict(raw_rate_bp=5000, rate_bp=6000, upside_bp=750., downside_bp=250.,
                        expected_days=4., expected_bp=350., daily_bp=87.5)
        self.assertEqual({key: pick[key] for key in expected}, expected)

    def test_faster_cycle_beats_larger_total_both_across_and_within_symbols(self):
        sample = [(self.c, True, "强"), (self.c, False, "强")]
        slow = self.board("trend_t", [self.row(self.a, 90), self.row(self.b, 90)], sample, id="slow")
        fast = self.board("trend_t", [self.row(self.a), self.row(self.c)], sample, id="fast")
        slow[2]["payoffs"] = ((self.c, "强", 1200., 12), (self.c, "强", -200., 14))
        fast[2]["payoffs"] = ((self.c, "强", 1200., 1), (self.c, "强", -200., 1))
        choices = self.rank([slow, fast])
        self.assertEqual([(r["code"], r["agent_id"]) for r in choices],
                         [(self.a, "fast"), (self.c, "fast"), (self.b, "slow")])
        first, last = choices[0], choices[-1]
        self.assertEqual((first["expected_days"], last["expected_days"]), (2., 8.))
        self.assertLess(first["rate_bp"], last["rate_bp"])
        self.assertLess(first["expected_bp"], last["expected_bp"])
        self.assertGreater(first["daily_bp"], last["daily_bp"])
        self.assertEqual(choices, self.rank([fast, slow]))

    def test_equal_daily_estimates_prefer_calibrated_probability(self):
        # 交换两个原始胜率，在日均预期相同时区分校准胜率和原评分的优先级。
        shift = log((5160 / 4840) / (5080 / 4920))
        self.model["offsets"] = {"trend_t": -shift, "low_dig": shift}
        self.model["profiles"] = {"trend_t": [400., 400., 2.], "low_dig": [400., 400., 4.]}
        boards = [self.board("trend_t", [self.row(self.a, 90, rank=1)]),
                  self.board("low_dig", [self.row(self.b, 70, rank=2)])]
        first, last = self.rank(boards)
        self.assertEqual(first["daily_bp"], last["daily_bp"])
        self.assertLess(first["raw_rate_bp"], last["raw_rate_bp"])
        self.assertGreater(first["rate_bp"], last["rate_bp"])
        self.assertEqual(first["code"], self.b)

    def test_strength_and_temperature_independent_effects(self):
        for kind, slope in (("dragon_board", .8), ("low_dig", -.8), ("trend_t", .4)):
            for strength in (0, 50, 100):
                boards = [self.board(kind, [self.row(self.a, strength)])]
                neutral = self.rank(boards, 50)[0]
                self.assertEqual(neutral["score"], 50 + .2 * (strength - 50))
                for temp in (0, 100):
                    row = self.rank(boards, temp)[0]
                    self.assertEqual(row["score"] - neutral["score"], slope * (temp - 50))
                    self.assertEqual(row["adjusted_bp"], neutral["adjusted_bp"])
                    self.assertLessEqual(0, row["score"])
                    self.assertLessEqual(row["score"], 100)

    def test_history_overrides_score_and_deduplicates_by_best_source(self):
        samples = [(self.a, False, "强"), (self.b, True, "强"), (self.c, True, "中")]
        boards = [self.board("full_board", [self.row(self.a, 80), self.row(self.b)], samples),
                  self.board("limit_down_bounce", [self.row(self.a, 68)],
                             [(self.a, True, "中")] * 6)]
        ranked = self.rank(boards)
        self.assertEqual([x["code"] for x in ranked], [self.a, self.b])
        self.assertEqual(ranked[0]["agent_id"], "limit_down_bounce")
        self.assertEqual((ranked[0]["wins"], ranked[0]["trades"]), (6, 6))
        self.assertLess(ranked[0]["score"], ranked[1]["score"])
        self.assertGreater(ranked[0]["rate_bp"], ranked[1]["rate_bp"])
        history = boards[0][2]
        adjusted = sizing.plan(history, 1, 1, 0, code=self.b, strength=70)["adjusted_bp"]
        self.assertEqual(ranked[1]["adjusted_bp"], adjusted)
        self.assertEqual(ranked, self.rank(boards[::-1]))

    def test_stable_ties_keep_original_rank_and_unranked_last(self):
        rows = [self.row(self.a, rank=0), self.row(self.b, rank=2), self.row(self.c)]
        boards = [self.board("momentum_break", rows, id="z"),
                  self.board("gap_momentum", rows[::-1], id="a")]
        ranked = self.rank(boards)
        self.assertEqual([(x["agent_id"], x["rank"]) for x in ranked],
                         [("a", 1), ("a", 2), ("a", 0)])
        self.assertEqual(ranked, self.rank(boards[::-1]))

    def test_cash_uses_current_ask_and_includes_fees_even_for_one_lot(self):
        amount = money(self.frame[self.a].ask, LOT)
        needed = amount + sum(charges("买入", amount))
        boards = [self.board("trend_t", [self.row(self.a)])]
        self.assertEqual(self.rank(boards, capital=needed - 1), [])
        self.assertEqual(len(self.rank(boards, capital=needed)), 1)

    def test_skip_untradable_stale_missing_and_wrong_day(self):
        old = "2026-01-07"
        rows = [self.row(self.a)]
        boards = [self.board("dragon_board", rows)]
        for change in (dict(kind="etf"), dict(name="*ST样本"), dict(ask=0), dict(volume=0),
                       dict(ts=int(self.now.timestamp()) - 61), dict(ts=int(self.now.timestamp()) + 6)):
            with self.subTest(change=change):
                self.frame[self.a] = self.quote(self.a, **change)
                self.assertEqual(self.rank(boards), [])
        self.frame[self.a] = self.quote(self.a)
        self.frame["300001"] = self.quote("300001")
        self.assertEqual(self.rank([
            self.board("etf_hft", rows),
            self.board("low_dig", rows, day=old),
            self.board("tail_overnight", [self.row(self.a, day=old), self.row(self.b, last_m=601),
                                          self.row(self.c, last_m=565), self.row("300001"),
                                          self.row("600009")])]), [])

    def test_score_breaks_ties_at_rate_caps(self):
        for won, temp, scores, cap in ((True, 100., (100, 90), 9900), (False, 0., (10, 0), 100)):
            boards = [self.board("full_board", [self.row(code, strength, rank)],
                                 [(code, won, None)] * 50)
                      for code, strength, rank in zip((self.a, self.b), scores, (2, 1))]
            ranked = self.rank(boards, temp)
            self.assertEqual([(x["code"], x["raw_rate_bp"]) for x in ranked],
                             [(self.a, cap), (self.b, cap)])
