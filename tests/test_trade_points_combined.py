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
        self.assertEqual(current["trade_days"], [OLD, DAY])
        self.assertEqual(len(current["intraday"]["fills"]), 605)
        self.assertEqual(current["intraday"]["points"], [[570, 1050]])
        self.assertEqual(self.combined(before=2)["intraday"]["day"], OLD)
        self.assertIsNone(self.combined(before=1)["intraday"])
        self.assertNotIn("intraday", tp.read(self.master, "a"))

    def test_browse_untraded_dates_from_archive_without_fabricating_fills(self):
        self.fill(day=OLD)
        before, after = "2026-12-17", DAY
        now = datetime(2026, 12, 22, 11, 0, tzinfo=clock.CN)
        self.quotes(1000, before)
        # 模拟历史持仓日已退出全市场保留范围，另有其它标的独有的交易日。
        with minutes._writer() as db:
            db.execute("INSERT INTO full_days VALUES(20261222)")
            db.executemany("INSERT INTO samples VALUES(?,?,?,?,?,?)", [
                (20261221, 802, int(CODE), 20, 1100, 1000),
                (20261216, 570, 513001, 20, 1200, 1000)])
        with patch.object(clock, "clock", return_value=now):
            page = self.combined()
            self.assertEqual(page["trade_days"], [OLD])
            self.assertEqual(page["days"], [before, OLD, after, "2026-12-22"])
            for day, expected in [(before, [[570, 1000]]), (after, [[802, 1100]])]:
                series = tp.intraday(self.master, "a", CODE, day, context=True)
                self.assertEqual(series["points"], expected)
                self.assertEqual(series["fills"], [])
            self.quotes(1020, "2026-12-16")
            self.assertEqual(self.combined()["days"][0], "2026-12-16")

    def test_unflushed_live_minute_does_not_write_or_modify_cached_archive(self):
        self.fill(day=OLD)
        self.quotes(1000)
        now = datetime(2026, 12, 21, 9, 31, 15, tzinfo=clock.CN)
        stamp = int(now.timestamp())
        quote = SimpleNamespace(code=CODE, ts=stamp, last=1070, prev=900)
        cache = self.master.quote_cache = Mock()
        cache.published_frame.return_value = ({CODE: quote}, 1, stamp)
        with patch.object(clock, "clock", return_value=now), \
                patch.object(clock, "cached_calendar_day", return_value=(True, "测试")):
            chart = self.combined(today=True)["intraday"]
            self.assertEqual(chart["points"], [[570, 1000], [571, 1070]])
            self.assertEqual((chart["quote_ts"], chart["live"], chart["fills"]), (stamp, True, []))
            quote.last = 1080
            updated = tp.intraday(self.master, "a", CODE, DAY, context=True)
            self.assertEqual(updated["points"], [[570, 1000], [571, 1080]])
            self.assertEqual(minutes.load(CODE, DAY)["points"], [[570, 1000]])
            self.assertEqual(self.combined()["intraday"]["day"], OLD)
            self.assertEqual(cache.published_frame.call_count, 2)
            cache.get.assert_not_called()

    def test_live_windows_and_stale_or_wrong_quotes(self):
        now = datetime(2026, 12, 21, 13, 0, 0, tzinfo=clock.CN)
        stamp = int(now.timestamp())
        base = dict(code=CODE, day=DAY, prev=0, points=[], source="")
        quote = SimpleNamespace(code=CODE, ts=stamp, last=1100, prev=1000)
        cache = Mock()
        cache.published_frame.return_value = ({CODE: quote}, 1, stamp)
        with patch.object(clock, "cached_calendar_day", return_value=(True, "测试")):
            for hour, minute, expected in [(9, 24, False), (9, 25, True), (11, 31, True),
                                           (11, 32, False), (12, 59, True), (15, 1, True), (15, 2, False)]:
                chart = minutes.with_quote(base, None, now.replace(hour=hour, minute=minute))
                self.assertEqual(chart["live"], expected)
            for ts in (stamp-86400, stamp-5400, stamp-1, stamp+1):
                quote.ts = ts
                self.assertEqual(minutes.with_quote(base, cache, now)["quote_ts"], 0)
            quote.ts = stamp
            quote.code = "513001"
            self.assertEqual(minutes.with_quote(base, cache, now)["points"], [])
            quote.code = CODE
            self.assertEqual(minutes.with_quote(base, cache, now)["prev"], 1000)
            changed = minutes.with_quote(dict(base, points=[[780, 1000]]), cache, now)
            self.assertEqual(changed["points"], [[780, 1100]])
            self.assertFalse(minutes.with_quote(dict(base, day="2026-12-20"), cache,
                                                 now.replace(day=20))["live"])
        with patch.object(clock, "cached_calendar_day", return_value=(False, "休市")):
            chart = minutes.with_quote(base, cache, now)
            self.assertFalse(chart["live"])
            self.assertEqual(chart["points"], [])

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
