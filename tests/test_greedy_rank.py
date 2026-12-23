"""当日候选排序。全部行情和历史样本均为合成数据。"""
import unittest
from copy import deepcopy
from dataclasses import replace
from datetime import datetime

from arena import clock, sizing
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
                                      agent_id="dragon", strength=70, score=78., rate_bp=5560,
                                      wins=0, trades=0, rank=1, last=10100, reason="入选理由",
                                      last_m=580, adjusted_bp=5000, temperature=80.))
        self.assertEqual(hot[1]["score"], 66.)
        self.assertEqual((boards, self.frame), before)
        self.assertEqual(self.rank(boards, None), [])
        self.assertEqual(self.rank(boards, 0.)[0]["code"], self.b)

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
            self.assertEqual([(x["code"], x["rate_bp"]) for x in ranked],
                             [(self.a, cap), (self.b, cap)])
