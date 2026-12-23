"""桌面预选只读回放。用本地构造的行情逐个核对原个体第一轮。"""
import unittest
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta

from arena import clock
from arena.account import Account, Position
from arena.config import DEFAULT_AGENTS
from arena.market import Quote
from arena.strategies import Context, make
from arena.watch_picker import basis, pick, windows


class PickerTests(unittest.TestCase):
    now = datetime(2026, 12, 21, 10, tzinfo=clock.CN)
    a, b = "601398", "601988"

    def q(self, code, last=10800, **kwargs):
        row = Quote(code, int(self.now.timestamp()), code, last, 10000, 10300, 11000,
                    9800, last - 1, last, 10000, 10000, 1000000, 10300000)
        return replace(row, **kwargs)

    def ctx(self, *quotes, bars=None, params=None):
        return Context(self.now, self.now.date().isoformat(), clock.minute(self.now),
                       {q.code: q for q in quotes}, Account(), bars or {}, params or {}, {})

    def bars(self, series):
        return [dict(day=(self.now - timedelta(days=len(series)-i)).date().isoformat(),
                     close=px, high=px, volume=500000) for i, px in enumerate(series)]

    def etf(self, code, last=10300):
        return self.q(code, last, kind="etf", opening=10200, high=10400, low=10000)

    def test_windows_use_session_boundaries_and_current_params(self):
        self.assertEqual(windows("gap_momentum", dict(window=[575, 588])), ((575, 588),))
        self.assertEqual(windows("etf_hft"), ((573, 680), (783, 885)))
        self.assertEqual(windows("low_dig"), ((570, 690), (780, 900)))
        self.assertEqual(windows("tail_overnight"), ((890, 897),))
        self.assertEqual(windows("quant"), ((580, 690), (780, 880)))
        self.assertEqual(windows("full_board"), ((570, 690), (780, 880)))
        self.assertEqual(windows("gap_momentum", dict(window=[710, 740])), ())

    def test_first_round_matches_all_twelve_strategy_instances(self):
        a, b = self.a, self.b
        for spec in DEFAULT_AGENTS:
            with self.subTest(spec=spec.id):
                qa, qb = self.q(a), self.q(b, 10700)
                stocks = {a: self.bars([10000] * 25), b: self.bars([10000] * 25)}
                if spec.id == "reverse":
                    qa = self.q(a, 9150, low=9000, opening=9100, high=9250, amount=9120000)
                elif spec.id == "low":
                    qa = self.q(a, 10000)
                elif spec.id == "hft":
                    qa, qb = self.etf(a), self.etf(b, 10290)
                elif spec.id == "qvol":
                    stocks[a] = self.bars([9700, 10300, 9800, 10200] + [10000] * 21)
                elif spec.id in ("qmulti", "qseason"):
                    stocks[a] = self.bars([9950 + i * 2 for i in range(25)])
                key = spec.strategy
                ctx = self.ctx(qa, qb, params=dict(spec.params), bars=stocks)
                saved = deepcopy(ctx)
                out = pick(key, ctx)
                actual = make(key, ctx.params).decide(replace(ctx, m=890 if spec.id == "tail" else 600,
                                                             entry_only=True))
                self.assertEqual(actual.action, "买入")
                self.assertEqual(out["code"], actual.code)
                self.assertTrue(out["basis"])
                self.assertEqual(out["basis"], basis(key, ctx, actual.code))
                if spec.id == "qpair":
                    self.assertEqual(key, "full_board")
                    self.assertIn("全仓打板", out["reason"])
                    self.assertIn("连续近高收盘", out["basis"])
                else:
                    self.assertNotIn("全仓", out["reason"])
                self.assertEqual(ctx, saved)

    def test_pair_engine_can_still_be_selected_separately(self):
        bars = {self.a: self.bars([9900, 10100] * 30 + [9400]), self.b: self.bars([10000] * 61)}
        ctx = self.ctx(self.q(self.a), self.q(self.b), bars=bars,
                       params=dict(engine="pair_trading", universe=[self.a, self.b]))
        out = pick("quant", ctx)
        self.assertEqual(out["code"], self.a)
        self.assertIn("配对价比", out["basis"])

    def test_full_board_includes_exact_upper_bound_and_skips_unquoted_leader(self):
        edge = self.q(self.a, 10980)
        out = pick("full_board", self.ctx(edge))
        self.assertEqual(out["code"], self.a)
        self.assertIn("+9.80%", out["basis"])
        self.assertFalse(pick("full_board", self.ctx(self.q(self.a, 10990)))["code"])
        out = pick("full_board", self.ctx(replace(edge, ask=0, ask_size=0), self.q(self.b)))
        self.assertEqual(out["code"], self.b)

    def test_ranks_by_strategy_not_turnover_for_previews_and_close(self):
        most_active = self.q(self.b, 10900, amount=21500000, volume=2000000)
        qa = self.q(self.a)
        bars = {self.a: self.bars([10000] * 21), self.b: self.bars([10000] * 21)}
        ctx = self.ctx(most_active, qa, bars=bars)
        for minute in (560, 690, 780, 889, 890, 899, 900):
            out = pick("tail_overnight", replace(ctx, m=minute))
            self.assertEqual(out["code"], self.a)
            self.assertIn("+485 bp", out["basis"])
        # 同一组股票，打板先看连日近高收盘，再比较涨幅。
        self.assertEqual(pick("dragon_board", ctx)["code"], self.b)
        bars[self.b][-2]["high"] = 10500
        self.assertEqual(pick("dragon_board", ctx)["code"], self.a)

    def test_stale_quote_and_intraday_cooldown_never_promoted(self):
        qa, qb = self.etf(self.a), self.etf(self.b, 10290)
        ctx = self.ctx(qa, qb)
        self.assertEqual(pick("etf_hft", ctx)["code"], self.a)
        sold = {self.a: qa.ts - 119}
        self.assertEqual(pick("etf_hft", ctx, cooldown=sold)["code"], self.b)
        self.assertEqual(sold, {self.a: qa.ts - 119})
        pending = pick("etf_hft", self.ctx(qa), cooldown=sold)
        self.assertEqual(pending["code"], "")
        self.assertIn("等待 1 秒", pending["reason"])
        self.assertEqual(pick("etf_hft", ctx, cooldown={self.a: qa.ts-120})["code"], self.a)
        expired = replace(ctx, now=ctx.now + timedelta(seconds=61), m=730)
        self.assertEqual(pick("etf_hft", expired)["code"], "")

    def test_existing_holding_not_replayed_as_exit_and_no_quant_substitution(self):
        stocks = {self.a: self.bars([9800 + 10*i for i in range(25)]),
                  self.b: self.bars([10000] * 25)}
        ctx = self.ctx(self.q(self.b), bars=stocks)
        ctx.account.positions[self.a] = Position(self.a, "持仓", 500, 10000, 0, "2026-12-18", 10000)
        ctx.view = self.a
        self.assertEqual(pick("dragon_board", ctx)["code"], self.b)
        ctx.params = {"engine": "seasonality"}
        self.assertEqual(pick("quant", ctx)["code"], "")
        self.assertEqual(ctx.view, self.a)
        self.assertFalse(ctx.entry_only)

    def test_no_buy_when_conditions_fail_but_selected_no_ask_is_preserved(self):
        self.assertEqual(pick("dragon_board", self.ctx(self.q(self.a, 10100)))["code"], "")
        sealed = self.q(self.a, 11000, ask=0, ask_size=0)
        # 没有卖一不改原策略排序。上层单独展示无法成交。
        self.assertEqual(pick("dragon_board", self.ctx(sealed))["code"], self.a)
