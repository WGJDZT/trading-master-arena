"""单票刷新与策略快照隔离。测试中不发网络请求、不接正式版服务。"""
import unittest
from concurrent.futures import Future
from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock, patch

from arena import clock, market, watch_quote, watch_ui
from arena.watch_board import quote_dict


WALL = datetime(2026, 12, 22, 10, 0, tzinfo=clock.CN)
TS = int(WALL.timestamp())
Q = market.Quote("002660", TS, "茂硕电源", 8300, 8000, 8000, 8350, 7900,
                 8290, 8310, 200, 300, 100000, 810000)
BASE = quote_dict(replace(Q, ts=TS-8, last=8020, ask=8030), WALL)


def board(base=BASE, mode="live"):
    return dict(mode=mode, now=TS, agents=[dict(id="tail", name="尾盘隔夜")],
                entry=dict(quote=base, stage="买入预选", at=TS+90, price=8030),
                exits=[], fills=[])


class WatchQuoteTests(unittest.TestCase):
    def setUp(self):
        self.feed = watch_quote.FocusFeed()
        self.addCleanup(self.feed.close)
        self.submit = Mock(side_effect=lambda fn, code: Future())
        self.feed.pool.submit = self.submit

    def test_only_selected_symbol_is_requested_and_parsed(self):
        def row(code, symbol):
            f = [""] * 45
            f[1:6] = ["股票", code, "8.30", "8", "8"]
            f[9], f[10], f[19], f[20] = "8.29", "2", "8.31", "3"
            f[30] = "20261222100000"
            f[33], f[34], f[36], f[37] = "8.35", "7.90", "1000", "81"
            return ('v_' + symbol + '="' + "~".join(f) + '";').encode("gb18030")

        for code, symbol in (("002660", "sz002660"), ("513120", "sh513120")):
            body = row("600519", "sh600519") + row(code, symbol)
            with patch.object(watch_quote, "urlopen", return_value=BytesIO(body)) as get:
                result = watch_quote.load_quote(code)
                self.assertEqual(result.code, code)
                self.assertEqual(result.ts, TS)
                self.assertEqual(get.call_args.args[0].full_url, "https://qt.gtimg.cn/q="+symbol)
                self.assertLess(get.call_args.kwargs["timeout"], 2)
        with patch.object(watch_quote, "urlopen") as get:
            for code in ("002660,sh600519", "00266a", "００２６６０", "999999", ""):
                with self.assertRaises(ValueError):
                    watch_quote.load_quote(code)
            get.assert_not_called()

    def test_start_to_start_cadence_and_one_request_at_a_time(self):
        f = self.feed
        f.follow(1, board(), BASE, "")
        starts = []
        for tick in range(18):
            count = self.submit.call_count
            f.poll(.45*tick, WALL)
            if self.submit.call_count > count:
                starts.append(.45*tick)
                f.future.set_result(Q)
        self.assertGreaterEqual(len(starts), 5)
        self.assertTrue(all(1 <= b-a <= 2 for a, b in zip(starts, starts[1:])))
        f.poll(10, WALL)
        pending = f.future
        f.poll(15, WALL)
        self.assertIs(f.future, pending)
        self.assertEqual(self.submit.call_count, len(starts)+1)

    def test_market_hours_and_offline(self):
        f = self.feed
        for mode in ("history", "stale", "waiting"):
            f.follow(0, board(mode=mode), BASE, "")
            self.assertFalse(f.poll(0, WALL))
        f.follow(0, board(), None, "")
        f.poll(0, WALL)
        f.follow(0, board(), BASE, "")
        for h, m in ((9,14), (11,30), (12,59), (15,0)):
            f.poll(0, WALL.replace(hour=h, minute=m))
        self.submit.assert_not_called()
        f.follow(0, board(mode="preview"), BASE, "")
        f.poll(1, WALL.replace(hour=9, minute=16))
        self.submit.assert_called_once()
        f.follow(0, None, None, "")
        f.future.set_result(Q)
        self.assertFalse(f.poll(2, WALL))
        self.assertIsNone(f.display(None, TS))

    def test_discard_late_data_on_auto_switch_rebind_and_pin(self):
        f = self.feed
        other = dict(BASE, code="600519")
        f.follow(1, board(), BASE, "")
        f.poll(0, WALL)
        f.follow(1, board(other), other, "")
        f.follow(1, board(), BASE, "")
        f.future.set_result(Q)
        self.assertFalse(f.poll(2, WALL))
        self.assertIs(f.display(BASE, TS), BASE)
        f.follow(2, board(), BASE, "")
        f.future.set_result(Q)
        self.assertFalse(f.poll(4, WALL))
        f.follow(3, board(), other, other["code"])
        f.future.set_result(Q)
        self.assertFalse(f.poll(6, WALL))
        self.assertEqual(self.submit.call_args.args[1], other["code"])
        self.assertIs(f.display(other, TS), other)

    def test_newer_quote_wins_and_failed_requests_back_off(self):
        f = self.feed
        f.follow(0, board(), BASE, "")
        f.poll(0, WALL)
        f.future.set_result(Q)
        self.assertTrue(f.poll(.45, WALL))
        f.follow(0, board(), BASE, "")
        self.assertEqual(f.display(BASE, TS)["last"], 8300)
        f.poll(1.35, WALL)
        f.future.set_exception(TimeoutError())
        self.assertFalse(f.poll(1.8, WALL))
        f.poll(3, WALL)
        self.assertEqual(self.submit.call_count, 2)
        shared = dict(BASE, ts=TS+1, last=8320)
        f.follow(0, board(shared), shared, "")
        f.poll(4, WALL)
        f.future.set_result(Q)
        self.assertFalse(f.poll(4.45, WALL))
        self.assertIs(f.display(shared, TS+1), shared)
        self.assertFalse(f.display(shared, TS+62)["fresh"])
        self.assertTrue(shared["fresh"])
        f.poll(6, WALL)
        f.future.set_result(replace(Q, ts=TS+2))
        self.assertTrue(f.poll(6.45, WALL))
        self.assertEqual(f.failures, 0)

    def test_reject_wrong_code_stale_and_future_timestamp(self):
        for invalid in (replace(Q, code="600519"), replace(Q, ts=TS-61),
                        replace(Q, ts=TS+6), None):
            f = self.feed
            f.follow(1, board(), None, Q.code)
            f.poll(0, WALL)
            f.future.set_result(invalid)
            self.assertFalse(f.poll(.45, WALL))
            self.assertIsNone(f.display(None, TS))
            f.follow(1, None, None, "")

    @patch.object(watch_ui.time, "time", return_value=TS)
    def test_alerts_follow_fast_quote_without_changing_signals_or_schedule(self, _):
        w = watch_ui.Window.__new__(watch_ui.Window)
        w.feed, w.gen, w.issued, w.threshold = self.feed, 0, 0, 3
        w.beep, w.last_beep, w.notice, w.pin = True, 0, "", ""
        w.sent, w.current = {}, set()
        w.root = SimpleNamespace(bell=Mock())
        data = board()
        before = deepcopy(data)
        w.receive(data, 100)
        due = w.next_fetch
        w.feed.poll(100, WALL)
        w.feed.future.set_result(Q)
        self.assertTrue(w.feed.poll(100.45, WALL))
        w.check_alerts(100.45)
        self.assertIn("涨幅达到 3%", w.notice)
        self.assertEqual(w.display_quote(TS)["pct"], 3.75)
        self.assertEqual(w.next_fetch, due)
        w.receive(data, 103)
        self.assertEqual(w.display_quote(TS)["last"], 8300)
        self.assertEqual(w.watched(), BASE)
        self.assertEqual(data, before)
        self.assertIn("8.03", watch_ui.lines(data, w.display_quote(TS), TS)[0])
        w.root.bell.assert_called_once()
        w.receive(None, 104)
        self.assertIsNone(w.display_quote(TS))
