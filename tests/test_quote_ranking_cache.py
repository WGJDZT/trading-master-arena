"""全内存行情。共享活跃排名后候选顺序、个体补入及换帧边界保持不变。"""
import threading
import unittest
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock, patch

from arena import agent, clock, config, market
from arena.account import Account


class QuoteRankingCacheTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 21, 10, tzinfo=clock.CN)
        self.cache = market.QuoteCache()
        self.frame = {}
        # 逆序、并列评分和超过振幅上限的报价，避免迭代顺序恰好与排名相同。
        for i in range(100):
            kind = "etf" if i % 19 == 0 else "stock"
            code = str((510000 if kind == "etf" else 600000) + (i * 37) % 100)
            self.frame[code] = market.Quote(
                code, int(self.now.timestamp()), code, 10000, 10000, 10000,
                10100 + (i % 5) * 300, 9900, 9990, 10010, 5000, 5000,
                100000, 2000000 + (i % 7) * 200000, kind=kind)

    def participant(self, spec, cache):
        fake = SimpleNamespace(id=spec.id, market=spec.market, strategy=spec.strategy,
                               params=dict(spec.params), db_path=lambda: ":memory:")
        a = agent.Agent(fake, cache, threading.Event())
        a.account = Account()
        return a

    def test_all_twelve_keep_exact_symbol_order_and_individual_extras(self):
        stock = {c: q for c, q in self.frame.items() if q.kind == "stock"}
        ordered = market.active_ranking(stock, len(stock))
        etf = {c: q for c, q in self.frame.items() if q.kind == "etf"}
        tested = []
        with patch.object(agent, "FOCUS_TOP", 13), \
                patch.object(market, "quote_interval", return_value=3600.0), \
                patch.object(market, "snapshot", return_value=self.frame) as fetch, \
                patch.object(market, "active_ranking", wraps=market.active_ranking) as rank:
            self.cache.get(self.now, min_age=0)
            for i, spec in enumerate(config.DEFAULT_AGENTS):
                a = self.participant(spec, self.cache)
                held, extra = ordered[-1 - i], ordered[-20 - i]
                a.account.positions[held] = object()
                a.strategy.params["universe"] = [int(extra), "600999"]
                frame = a._frame(self.now)
                self.assertEqual(list(frame.items()), list((etf if a.t0 else stock).items()))
                wanted = set(ordered[:13]) | {held, extra}
                expected = etf if a.t0 else {c: q for c, q in stock.items() if c in wanted}
                self.assertEqual(list(a._focus(frame).items()), list(expected.items()), spec.id)
                tested.append(spec.id)
            self.assertEqual(len(tested), 12)
            fetch.assert_called_once()
            rank.assert_called_once()

    def test_old_frame_cannot_inherit_new_ranks_or_have_its_result_mutated(self):
        stock = {c: q for c, q in self.frame.items() if q.kind == "stock"}
        original = market.active_ranking(stock, 10)
        new = dict(stock)
        winner = market.active_ranking(stock, len(stock))[-1]
        new[winner] = replace(stock[winner], amount=900000000)
        ranks = self.cache.ranked_stocks(stock, 3)
        ranks.clear()
        self.assertEqual(self.cache.ranked_stocks(stock, 10), original)
        self.assertEqual(self.cache.ranked_stocks(new, 1), [winner])
        self.assertEqual(self.cache.ranked_stocks(stock, 10), original)

    def test_counts_published_once_survive_failures_and_direct_offline_frames(self):
        with patch.object(market, "snapshot", side_effect=[self.frame, {}, {}]), \
                patch.object(self.cache, "_market_counts", wraps=self.cache._market_counts) as count:
            self.cache.get(self.now, min_age=0)
            with self.assertLogs("market", "WARNING"):
                for failures in range(3):
                    if failures:
                        self.cache.get(self.now, min_age=0)
                    state = self.cache.status()
                    self.assertEqual((state["count"], state["stock"], state["etf"]), (100, 94, 6))
                    self.assertEqual((state["frame_version"], state["fails"]), (1, failures))
            count.assert_called_once()
        self.cache.last = {c: q for c, q in self.frame.items() if q.kind == "etf"}
        self.assertEqual(self.cache.status()["stock"], 0)
        self.assertEqual(self.cache.status()["etf"], 6)

    def test_get_only_fake_cache_and_reordered_market(self):
        cache = SimpleNamespace(get=lambda now: dict(reversed(list(self.frame.items()))))
        a = self.participant(config.DEFAULT_AGENTS[0], cache)
        ordered = market.active_ranking(self.frame, 10)
        with patch.object(agent, "FOCUS_TOP", 10):
            frame = a._frame(self.now)
            expected = [c for c in reversed(self.frame) if c in ordered]
            self.assertEqual(list(a._focus(frame)), expected)
            mock = Mock(spec=market.QuoteCache)
            mock.get.return_value = frame
            a.quotes = mock
            self.assertEqual(list(a._focus(a._frame(self.now))), expected)
            mock.ranked_stocks.assert_not_called()
            a.quotes = self.cache
            self.cache.ranked_stocks(dict(reversed(list(frame.items()))), 10)
            self.assertEqual(list(a._focus(frame)), expected)
