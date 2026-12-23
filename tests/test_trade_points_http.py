"""本地只读 HTTP 测试。临时账本、临时日线库及模拟分时行情。"""
import json
import socket
import tempfile
import threading
import unittest
from contextlib import closing
from datetime import datetime
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlencode

from arena import clock, databank, minute_archive, store
from arena.account import Fill
from arena.server import Server


TODAY, PREVIOUS = "2026-12-21", "2026-12-18"
CODE, OTHER = "513310", "513600"


def ids(page):
    return [f["id"] for f in page["fills"]]


class TestTradePointsHTTP(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        paths = {key: root / (key + ".sqlite3") for key in ("first", "second", "empty")}
        agents = [SimpleNamespace(spec=SimpleNamespace(id=key), db_path=path)
                  for key, path in paths.items()]
        for key, count in (("first", 203), ("second", 1), ("empty", 0)):
            with closing(store.connect(paths[key])) as db, db:
                for i in range(1, count + 1):
                    # 1、2 号是上日两个不同标的，3 号卖出 1 号买入的仓位。
                    # 今日同标的 201 笔，分时页应同时包含成交图两页的数据。
                    day = PREVIOUS if key == "first" and i < 3 else TODAY
                    ts = datetime.fromisoformat(day + "T09:30").replace(tzinfo=clock.CN)
                    sell = i >= 3 and i % 2 == 1
                    price = 1100 if sell else 1000
                    store.write_fill(db, Fill(
                        i, int(ts.timestamp()) + i, day, OTHER if i == 2 else CODE,
                        "测试 ETF", "卖出" if sell else "买入", price, 100, price * 10,
                        5, 0, 1, 123 if sell else None, 1000000, key, "测试策略"))
                store.put(db, "account", {"seq": count})

        self.server = Server(SimpleNamespace(agents=agents), port=0)
        self.addCleanup(self.server.server_close)
        real_connect = store.connect
        real_connection = socket.create_connection

        def readonly(path, read_only=False, **kwargs):
            self.assertIn(path, paths.values())
            self.assertTrue(read_only)
            return real_connect(path, read_only=True, **kwargs)

        def local_only(address, *args, **kwargs):
            self.assertEqual(address, ("127.0.0.1", self.server.server_port))
            return real_connection(address, *args, **kwargs)

        for override in (patch.object(databank, "DB", root / "bars.sqlite3"),
                         patch.object(minute_archive, "DB", root / "minutes.sqlite3"),
                         patch.object(store, "connect", readonly),
                         patch.object(socket, "create_connection", local_only)):
            override.start()
            self.addCleanup(override.stop)
        thread = threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(self.server.shutdown)

    def get(self, endpoint, *, expected=(200,), **query):
        with closing(HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)) as http:
            http.request("GET", "/api/" + endpoint + "?" + urlencode(query))
            response = http.getresponse()
            data = response.read()
            self.assertIn(response.status, expected, (endpoint, query, data[:100]))
            self.assertEqual(int(response.getheader("Content-Length")), len(data))
            return json.loads(data)

    def test_trade_points_pages_and_cross_page_net_profit(self):
        page = self.get("trade-points", agent="first")
        self.assertEqual((page["id"], page["code"], page["fill_seq"]), ("first", CODE, 203))
        self.assertEqual([(s["code"], s["count"]) for s in page["symbols"]],
                         [(CODE, 202), (OTHER, 1)])
        self.assertEqual(page["bars"], [])
        self.assertEqual(ids(page), list(range(4, 204)))
        self.assertTrue(page["has_more"])
        older = self.get("trade-points", agent="first", code=CODE, before=4, ticket=0)
        self.assertEqual(ids(older), [1, 3])
        self.assertFalse(older["has_more"])
        self.assertEqual(older["fills"][1]["pnl"], 1000 - 6 - 6)
        self.assertEqual(ids(self.get("trade-points", agent="empty")), [])

    def test_ticket_selects_the_right_page_and_symbol(self):
        for ticket in (1, 3, 4, 203):
            page = self.get("trade-points", agent="first", code=CODE, ticket=ticket, before=0)
            self.assertIn(ticket, ids(page))
            self.assertEqual(ids(page), sorted(ids(page)))
            self.assertLessEqual(len(ids(page)), 200)
            self.assertNotIn(2, ids(page))
        other = self.get("trade-points", agent="first", ticket=2)
        self.assertEqual((other["code"], ids(other)), (OTHER, [2]))

    def test_ledger_pages_are_descending_without_duplicate_boundary(self):
        seen = []
        before = 0
        for size in (60, 60, 60, 23):
            page = self.get("ledger-page", agent="first", before=before)
            self.assertEqual((page["id"], len(page["fills"])), ("first", size))
            seen.extend(ids(page))
            before = seen[-1]
            self.assertEqual(page["has_more"], before > 1)
        self.assertEqual(seen, list(range(203, 0, -1)))
        exact = self.get("ledger-page", agent="first", before=61)
        self.assertEqual(ids(exact), list(range(60, 0, -1)))
        self.assertFalse(exact["has_more"])
        self.assertEqual(exact["fills"][-3]["pnl"], 988)
        self.assertEqual(ids(self.get("ledger-page", agent="second")), [1])
        self.assertEqual(ids(self.get("ledger-page", agent="first", before=1)), [])

    def test_intraday_all_fills_isolated_by_day_symbol_and_agent(self):
        series = dict(code=CODE, day=TODAY, points=[[570, 1000], [571, 1100]],
                      prev=990, source="模拟行情")
        with patch("arena.minute_archive.load", return_value=series) as load:
            page = self.get("intraday", agent="first", code=CODE, day=TODAY)
            load.assert_called_once_with(CODE, TODAY)
            self.assertEqual(page["id"], "first")
            self.assertEqual({k: page[k] for k in series}, series)
            self.assertEqual(ids(page), list(range(3, 204)))
            self.assertEqual(page["fills"][0]["pnl"], 988)
            second = self.get("intraday", agent="second", code=CODE, day=TODAY)
            self.assertEqual(ids(second), [1])
            load.return_value = dict(series, day=PREVIOUS)
            older = self.get("intraday", agent="first", code=CODE, day=PREVIOUS)
            self.assertEqual(ids(older), [1])
            self.get("intraday", agent="first", code=CODE, day=TODAY, expected=(400, 404))

    def test_holding_opens_today_and_ticket_stays_on_its_trade_day(self):
        now = datetime.fromisoformat(TODAY + "T10:00").replace(tzinfo=clock.CN)
        with patch.object(clock, "clock", return_value=now), \
                patch.object(clock, "cached_calendar_day", return_value=(True, "测试")):
            args = dict(agent="first", code=OTHER, include="intraday", today=1)
            held = self.get("trade-points", **args)
            self.assertEqual(held["trade_days"], [PREVIOUS])
            self.assertEqual(held["days"], [PREVIOUS, TODAY])
            self.assertEqual(held["today"], TODAY)
            today = self.get("intraday", agent="first", code=OTHER, day=TODAY, context=1)
            self.assertEqual(held["intraday"], today)
            self.assertEqual((today["day"], today["fills"], today["points"]), (TODAY, [], []))
            self.assertTrue(today["live"])
            ticket = self.get("trade-points", ticket=2, **args)
            self.assertEqual(ticket["intraday"]["day"], PREVIOUS)
            self.assertEqual(ids(ticket["intraday"]), [2])
            self.assertFalse(ticket["intraday"]["live"])
            self.assertEqual(ticket["intraday"]["quote_ts"], 0)

    def test_context_requires_own_symbol_and_disallows_future_and_bad_dates(self):
        now = datetime.fromisoformat(TODAY + "T14:00").replace(tzinfo=clock.CN)
        with patch.object(clock, "clock", return_value=now), patch.object(minute_archive, "load") as load:
            for agent, code, day in (("first", OTHER, "2026-12-22"), ("first", OTHER, "20261218"),
                                     ("second", OTHER, PREVIOUS), ("empty", CODE, TODAY),
                                     ("absent", CODE, TODAY), ("first", "999999", TODAY)):
                self.get("intraday", agent=agent, code=code, day=day, context=1, expected=(400, 404))
            self.get("intraday", agent="first", code=OTHER, day=TODAY, context=0, expected=(404,))
            load.assert_not_called()

    def test_invalid_queries_do_not_load_minute_data(self):
        with patch("arena.minute_archive.load") as load:
            for endpoint in ("intraday", "trade-points", "ledger-page"):
                self.get(endpoint, agent="absent", code=CODE, day=TODAY, expected=(404,))
                self.get(endpoint, expected=(400, 404))
            for endpoint in ("trade-points", "ledger-page"):
                for cursor in ("bad", -1, 2**63, "2.5"):
                    self.get(endpoint, agent="first", before=cursor, expected=(400, 404))
            for params in (dict(ticket=-1), dict(ticket=204), dict(ticket=2, code=CODE),
                           dict(ticket=1, before=4), dict(code="999999")):
                self.get("trade-points", agent="first", expected=(400, 404), **params)
            for agent, code, day in (("first", CODE, "2026-02-30"), ("first", "", TODAY),
                                     ("first", OTHER, TODAY), ("second", CODE, PREVIOUS),
                                     ("first", CODE, "20261221"), ("empty", CODE, TODAY)):
                self.get("intraday", agent=agent, code=code, day=day, expected=(400, 404))
            load.assert_not_called()
