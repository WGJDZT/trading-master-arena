"""横条展示测试，不依赖 GUI、行情接口或账本。"""
from copy import deepcopy
from datetime import datetime
import unittest

from arena.clock import CN
from arena.watch_line import lines


class WatchLineTests(unittest.TestCase):
    def setUp(self):
        self.now = int(datetime(2026, 12, 22, 9, 38, tzinfo=CN).timestamp())
        self.q = dict(code="600001", name="样本甲", ts=self.now, fresh=True, high=8400, low=7850)
        self.entry = dict(quote=self.q, stage="买入预选", at=self.now+120,
                          basis="日内突破评分 127", price=8030)
        self.data = dict(mode="live", now=self.now, entry=self.entry, window="09:40–11:30")
        self.other = dict(self.q, code="600002", name="样本乙")

    def test_countdown_and_details(self):
        original = deepcopy(self.data)
        results = lines(self.data, self.q, self.now)
        self.assertEqual(self.data, original)
        self.assertEqual(results[0], "预估买点 8.03 · 约2分钟后复核")
        self.assertIn("日内突破评分 127", results)
        self.assertIn("高 8.40 · 低 7.85", results)
        self.assertIn("开仓 09:40–11:30", results)
        self.entry.update(stage="买入待核", price=1032, at=self.now+9)
        self.assertIn("1.032 · 9秒后复核", lines(self.data, self.q, self.now)[0])
        self.assertIn("待复核", lines(self.data, self.q, self.now+10)[0])

    def test_unavailable_and_history(self):
        self.assertNotIn("买点", lines(None, None, self.now)[0])
        for mode in ("waiting", "stale"):
            self.assertFalse(any("买点" in s for s in lines(dict(self.data, mode=mode), self.q, self.now)))
        self.assertIn("过期", lines(self.data, self.q, self.now+11)[0])
        self.q.update(ts=self.now-61)
        self.assertFalse(any("买点" in s for s in lines(self.data, self.q, self.now)))
        self.data.update(mode="history", phase="开盘前")
        res = lines(self.data, self.q, self.now)
        self.assertEqual(res[0], "开盘前 · 12/22 09:36 快照")
        self.assertFalse(any("买点" in s for s in res))

    def test_locked_quote_uses_unambiguous_labels(self):
        res = lines(self.data, self.other, self.now)
        self.assertIn("样本甲 预估买点", res[0])
        self.assertIn("样本甲 日内突破评分 127", res)
        self.q.update(name="一个很长的ETF名字")
        self.assertIn("600001 预估买点", lines(self.data, self.other, self.now)[0])

    def test_gate_and_rejection(self):
        for stage in ("仅候选", "未成交", "仅观察"):
            self.entry.update(stage=stage, note="无新仓名额")
            text = lines(self.data, self.q, self.now)[0]
            self.assertIn(stage, text)
            self.assertIn("无新仓名额", text)
            self.assertNotIn("复核", text)

    def test_sell_cover_and_fill_order(self):
        row = dict(quote=self.other, side="卖出", condition="止盈", price=8260,
                   at=self.now, priority=100)
        self.data["exits"] = [row]
        self.assertEqual(lines(self.data, self.q, self.now)[0], "样本乙 预估卖点 8.26 · 条件触发")
        row.update(side="买入", priority=85, at=self.now+41)
        self.assertIn("样本乙 预估回补 8.26 · 41秒后复核", lines(self.data, self.q, self.now)[0])
        event = dict(self.other, entry=False, outcome="未成交", note="无卖一报价", side="买入")
        self.data.update(events=[event])
        res = lines(self.data, self.q, self.now)
        self.assertIn("样本乙 买入未成交", res[0])
        self.assertFalse(any("预估回补" in s for s in res))
        self.data.update(fills=[dict(self.q, side="买入", price=8030)], events=[])
        self.entry.update(stage="成交", ts=self.now)
        res = lines(self.data, self.q, self.now)
        self.assertEqual(res[0], "已买入 8.03 · 09:38:00")
        self.assertEqual(res.count(res[0]), 1)
