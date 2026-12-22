"""图表联合请求及复用测试。只操作临时 WAL 库，直接调用路由，不创建监听端口。"""
import json
import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from arena import clock, databank, minute_archive as minutes, server, store, trade_points as tp
from arena.account import Fill


DAY, OLD, CODE = "2026-12-21", "2026-12-18", "513260"


class TestCombinedChart(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        directory = patch.object(databank, "QUANT_DIR", root)
        directory.start()
        self.addCleanup(directory.stop)
        for module, name in ((databank, "bars"), (minutes, "minutes")):
            change = patch.object(module, "DB", root / (name + ".sqlite3"))
            change.start()
            self.addCleanup(change.stop)
        self.master = SimpleNamespace(agents=[])
        for name in ("a", "b"):
            agent = SimpleNamespace(spec=SimpleNamespace(id=name), db_path=root / name,
                                    report_pool=store.ReportPool())
            self.master.agents.append(agent)
            with closing(store.connect(agent.db_path)):
                pass
            agent.report_pool.enable(True)
            self.addCleanup(agent.report_pool.enable, False)
        self.path = self.master.agents[0].db_path
        tp.set_read_reuse(True)
        self.addCleanup(tp.set_read_reuse, False)

    def fill(self, count=1, day=DAY, who=0, code=CODE):
        agent = self.master.agents[who]
        with closing(store.connect(agent.db_path)) as db, db:
            first = store.meta(db, "account", {}).get("seq", 0) + 1
            start = int(datetime.fromisoformat(day + "T09:30").replace(tzinfo=clock.CN).timestamp())
            for i in range(first, first + count):
                store.write_fill(db, Fill(i, start + i, day, code, "ETF", "买入", 1000, 100,
                                          10000, 5, 0, 1, None, 0, agent.spec.id, "测试"))
            store.put(db, "account", dict(seq=i))

    def quotes(self, px, day=DAY):
        with closing(databank.connect(False)) as db, db:
            db.execute("INSERT OR REPLACE INTO bars VALUES(?,?,?,?,?,?,?)",
                       (day, CODE, px, px, px, px, 123))
            store.put(db, "refresh", dict(day=day, updated=0))
        minutes.save_history(dict(code=CODE, day=day, prev=900, source="测试", points=[[570, px]]))

    def combined(self, **kw):
        return tp.read(self.master, "a", include="intraday", **kw)

    def test_earlier_ticket_and_all_intraday_trades_across_pages(self):
        self.assertIsNone(self.combined()["intraday"])
        self.fill(day=OLD)
        self.fill(605)
        self.quotes(1000, OLD)
        self.quotes(1050)
        page = self.combined(ticket=1)
        self.assertEqual(page["fills"][-1]["day"], DAY)
        self.assertEqual(page["intraday"], tp.intraday(self.master, "a", CODE, OLD))
        self.assertEqual(page["intraday"]["points"], [[570, 1000]])
        current = self.combined()
        self.assertEqual(len(current["fills"]), 200)
        self.assertEqual(len(current["intraday"]["fills"]), 605)
        self.assertEqual(current["intraday"]["points"], [[570, 1050]])
        self.assertEqual(self.combined(before=2)["intraday"]["day"], OLD)
        self.assertIsNone(self.combined(before=1)["intraday"])
        self.assertNotIn("intraday", tp.read(self.master, "a"))

    def test_one_transaction_cache_and_commit_invalidation(self):
        self.fill(2)
        self.quotes(1010)
        reads = []
        original = store.connect

        def trace(path, *args, **kwargs):
            db = original(path, *args, **kwargs)
            self.assertEqual(db.execute("PRAGMA query_only").fetchone()[0], 1)
            db.set_trace_callback(lambda sql: reads.append((path, sql)))
            return db

        with patch.object(store, "connect", side_effect=trace) as opens:
            first = self.combined(ticket=2)
            self.assertEqual(sum(p == self.path and sql == "BEGIN" for p, sql in reads), 1)
            self.assertEqual(sum("FROM fills" in sql for _, sql in reads), 1)
            first["fills"][0]["qty"] = first["bars"][0]["close"] = first["intraday"]["points"][0][1] = 0
            fresh = self.combined()
            self.assertEqual((fresh["fills"][0]["qty"], fresh["bars"][0]["close"],
                              fresh["intraday"]["points"][0][1]), (100, 1010, 1010))
            self.assertEqual(opens.call_count, 3)
            for table in ("bars", "samples", "fills"):
                self.assertEqual(sum("FROM " + table in sql for _, sql in reads), 1)
        self.fill()
        self.quotes(1111)
        fresh = self.combined()
        self.assertEqual(fresh["bars"][0]["close"], 1111)
        self.assertEqual(fresh["intraday"]["points"], [[570, 1111]])
        self.assertEqual((fresh["fill_seq"], fresh["intraday"]["fill_seq"]), (3, 3))
        self.assertEqual(len(fresh["intraday"]["fills"]), 3)

    def test_agent_isolation_and_missing_minutes(self):
        self.fill(2)
        self.fill(1, who=1)
        second = tp.read(self.master, "b", include="intraday")
        self.assertEqual([f["reason"] for f in second["intraday"]["fills"]], ["b"])
        self.assertEqual(second["intraday"]["points"], [])
        self.assertEqual([f["reason"] for f in self.combined()["intraday"]["fills"]], ["a", "a"])

    def test_get_conditional_request_and_ticket(self):
        self.fill(day=OLD)
        self.fill()
        handler = object.__new__(server.Handler)
        handler.server = SimpleNamespace(master=self.master)
        handler.path = "/api/trade-points?agent=a&ticket=1&include=intraday"
        handler.headers = {}
        handler.reply = Mock()
        handler.do_GET()
        args = handler.reply.call_args
        self.assertEqual(json.loads(args.args[0])["intraday"]["day"], OLD)
        handler.headers["If-None-Match"] = args.args[3]["ETag"]
        handler.do_GET()
        self.assertEqual(handler.reply.call_args.args[2], 304)
        self.quotes(1010, OLD)
        handler.do_GET()
        self.assertEqual(json.loads(handler.reply.call_args.args[0])["intraday"]["points"], [[570, 1010]])

    def test_write_between_page_and_day_is_visible_only_next_request(self):
        self.fill()
        original = tp._Index.page

        def read_then_commit(*args):
            page = original(*args)
            self.fill()
            return page

        with patch.object(tp._Index, "page", read_then_commit):
            page = self.combined()
        self.assertEqual(page["fill_seq"], page["intraday"]["fill_seq"])
        self.assertEqual(page["fills"], page["intraday"]["fills"])
        self.assertEqual(len(page["fills"]), 1)
        self.assertEqual(self.combined()["intraday"]["fill_seq"], 2)
