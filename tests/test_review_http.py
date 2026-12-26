"""临时本机端口与独立测试库。只读复盘目录、单日报告、策略目标和候选日 K。"""
import json
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import urlencode

from arena import candidate_bars, clock, databank, minute_archive, review_detail, review_pages, store
from arena.account import Fill
from arena.config import INITIAL_CENTS
from arena.server import Server


FRI, MON = "2026-12-18", "2026-12-21"
INDEX, DETAIL, BARS, GOALS = "review-index", "review-detail", "candidate-bars", "strategy-goals"


class TestReviewHTTP(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "test.sqlite3"
        self.agent = self.make_agent()
        self.master = SimpleNamespace(agents=[self.agent])
        self.now = datetime(2026, 12, 21, 16, tzinfo=clock.CN)
        self.seconds = 0
        self.history = Mock()
        self.history.request.return_value = (None, False)
        self.db = store.connect(self.path)
        self.addCleanup(self.db.close)
        # 隔夜一笔，日结旧基准、原流水盈亏故意填错，以区分复算结果和原始记录。
        self.add_day(FRI, INITIAL_CENTS - 310, 1)
        self.add_day(MON, INITIAL_CENTS + 1876, 2)
        with self.db:
            for i, day, side, amount, stamp, impact, cash in (
                (1, FRI, "买入", 100000, 0, 10, INITIAL_CENTS - 100510),
                (2, MON, "卖出", 103000, 103, 11, INITIAL_CENTS + 1876),
            ):
                store.write_fill(self.db, Fill(i, self.timestamp(day), day, "600001", "测试股票",
                    side, amount // 10, 100, amount, 500, stamp, impact,
                    -5000 if i == 2 else None, cash, "测试", "策略"))

        reader = store.connect

        def readonly(path, read_only=False, **kwargs):
            self.assertTrue(read_only)
            self.assertEqual(path.parent, self.root)
            return reader(path, read_only=read_only, **kwargs)

        for mock in (
            patch.object(store, "connect", readonly),
            patch.object(review_pages, "time", SimpleNamespace(monotonic=lambda: self.seconds)),
            patch.object(clock, "clock", return_value=self.now),
            patch.object(databank, "DB", self.root / "bars.sqlite3"),
            patch.object(minute_archive, "DB", self.root / "minutes.sqlite3"),
            patch.object(candidate_bars, "_history", self.history),
            patch.object(candidate_bars, "urlopen", side_effect=AssertionError("禁止外网")),
        ):
            mock.start()
            self.addCleanup(mock.stop)
        self.server = Server(self.master, port=0)
        self.addCleanup(self.server.server_close)
        self.worker = threading.Thread(target=self.server.serve_forever, args=(.02,), daemon=True)
        self.worker.start()
        self.addCleanup(self.worker.join, 3)
        self.addCleanup(self.server.shutdown)

    def make_agent(self):
        return SimpleNamespace(spec=SimpleNamespace(id="gap", name="竞价高开"),
                               strategy=SimpleNamespace(params={}), db_path=self.path,
                               report_pool=store.ReportPool(), t0=False)

    @staticmethod
    def timestamp(day):
        return int(datetime.fromisoformat(day + "T10:00:00").replace(tzinfo=clock.CN).timestamp())

    def add_day(self, day, equity, seq):
        with self.db:
            self.db.execute("INSERT INTO days VALUES(?,?,?,?,?,?,?,?,?)",
                            (day, 10, equity, -9999, 0, 0, 0, 0, 0))
            self.db.execute("INSERT INTO curve VALUES(?,?,?)", (day, 900, equity))
            store.save_review(self.db, dict(day=day, agent_id="gap", ts=self.timestamp(day)+seq,
                wins=0, losses=1, win_rate=0.0, pnl=-9999, max_dd_bp=0,
                summary="旧摘要", tuning="参数维持", report="# 复盘"))

    def get(self, route, status=200, tag=None, **params):
        with closing(HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)) as http:
            http.request("GET", "/api/" + route + "?" + urlencode(params),
                         headers={"If-None-Match": tag} if tag else {})
            res = http.getresponse()
            body = res.read()
            self.assertEqual(res.status, status, (route, params, body[:150]))
            self.assertEqual(res.getheader("Cache-Control"), "no-store")
            self.tag = res.getheader("ETag")
            if status == 304:
                self.assertEqual(body, b"")
                return None
            self.assertEqual(len(body), int(res.getheader("Content-Length")))
            return json.loads(body)

    def detail(self, day=MON, **kwargs):
        return self.get(DETAIL, agent="gap", day=day, **kwargs)

    def test_weekly_same_week_cache_and_historical_display_name(self):
        with self.db:
            self.db.execute("UPDATE reviews SET report=? WHERE day=?",
                            (f"# 前任选手 · {FRI} 复盘\n- 示例", FRI))
        self.get("weekly", 400, week="invalid")
        with patch.object(review_pages.weekly, "read", wraps=review_pages.weekly.read) as load:
            data = self.get("weekly", week=FRI)
            self.assertEqual(data['agents'][0]['name'], "前任选手")
            self.get("weekly", week=data['current'], status=304, tag=self.tag)
            self.assertEqual(load.call_count, 1)
        self.assertEqual(self.get(INDEX)['agents'][0]['names'][FRI], "前任选手")
        self.assertEqual(self.detail(FRI)['name'], "前任选手")
        self.assertEqual(self.detail(MON)['name'], self.agent.spec.name)

    def test_directory_net_profit_cache_invalidation_and_recovery(self):
        with patch.object(review_pages, "_index", wraps=review_pages._index) as load:
            directory = self.get(INDEX)
            self.assertEqual(directory["agents"][0]["days"], [[MON, 2186], [FRI, -310]])
            self.get(INDEX, 304, tag=self.tag)
            self.assertEqual(load.call_count, 1)
            self.add_day("2026-12-22", INITIAL_CENTS + 1876, 3)
            self.agent.strategy.params = dict(self.agent.strategy.params)
            self.assertEqual(self.get(INDEX)["agents"][0]["days"][0], ["2026-12-22", 0])
            self.seconds += 16
            self.get(INDEX)
            self.assertEqual(load.call_count, 3)
        other = self.make_agent()
        other.spec.id = "other"
        other.db_path = self.root / "missing.sqlite3"
        self.master.agents.append(other)
        with self.assertLogs(level="ERROR"):
            unavailable = self.get(INDEX)["agents"]
        self.assertFalse(unavailable[0]["unavailable"])
        self.assertTrue(unavailable[1]["unavailable"])
        self.assertFalse(other.db_path.exists())
        other.db_path = self.path
        self.assertEqual(self.get(INDEX)["agents"][1]["days"], [])
        self.assertFalse(self.get(INDEX)["agents"][1]["unavailable"])

    def test_historical_detail_isolation_verified_cache_and_agent_rebuild(self):
        before = list(self.db.iterdump())
        with patch.object(review_detail, "read", wraps=review_detail.read) as read:
            fri = self.detail(FRI)
            self.assertEqual((fri["pnl"], fri["buy"], fri["sell"], fri["n"]), (-310, 1, 0, 0))
            mon = self.detail()
            self.assertTrue(mon["verified"])
            self.assertEqual((mon["pnl"], mon["acc"], mon["cost"]), (2186, 1876, 614))
            self.assertEqual((mon["wn"], mon["n"], mon["closed"]["net"]), (1, 1, 1876))
            self.assertEqual(mon["curve"], [[900, INITIAL_CENTS + 1876]])
            self.detail(status=304, tag=self.tag)
            self.assertEqual(read.call_count, 2)
            self.seconds += 301
            self.assertEqual(self.detail(), mon)
            self.master.agents[0] = self.make_agent()
            self.assertEqual(self.detail(), mon)
            self.assertEqual(read.call_count, 4)
        self.assertEqual(list(self.db.iterdump()), before)

    def test_unverified_and_failed_reads_are_never_cached(self):
        with self.db:
            self.db.execute("UPDATE fills SET cash=0 WHERE id=2")
        broken = self.detail()
        self.assertFalse(broken["verified"])
        self.assertIsNone(broken["goal"])
        self.assertIsNone(broken["closed"]["net"])
        self.assertTrue(broken["warnings"])
        with self.db:
            self.db.execute("UPDATE fills SET cash=? WHERE id=2", (INITIAL_CENTS + 1876,))
        with patch.object(review_detail, "read", side_effect=sqlite3.OperationalError("锁忙")), \
                self.assertLogs(level="ERROR"):
            self.assertEqual(self.detail(status=503)["error"], "data_unavailable")
        self.assertTrue(self.detail()["verified"])

    def test_missing_prior_equity_does_not_span_an_unsettled_review_day(self):
        self.add_day("2026-12-17", INITIAL_CENTS, 0)
        for stmt in ("UPDATE days SET equity=NULL WHERE day=?", "DELETE FROM days WHERE day=?"):
            with self.subTest(stmt=stmt):
                with self.db:
                    self.db.execute(stmt, (FRI,))
                self.seconds += 16
                index = dict(self.get(INDEX)["agents"][0]["days"])
                for day in (FRI, MON):
                    self.assertIsNone(index[day])
                    note = self.detail(day)
                    self.assertIsNone(note["pnl"])
                    self.assertFalse(note["verified"])
                self.assertEqual(index["2026-12-17"], 0)

    def dragon_book(self):
        self.agent.spec.id, self.agent.spec.name = "dragon", "龙头打板"
        tue = "2026-12-22"
        # 周五同日加仓，周一隔夜加仓。周二有流水和日结但尚未写复盘。
        with self.db:
            self.db.execute("UPDATE reviews SET agent_id='dragon'")
            self.db.execute("DELETE FROM fills")
            self.db.execute("INSERT INTO days(day,equity) VALUES(?,?)", (tue, INITIAL_CENTS - 3670))
            cash = INITIAL_CENTS
            for seq, (day, code, price) in enumerate((
                (FRI, "600001", 11000), (FRI, "600001", 11000), (MON, "600001", 11000),
                (MON, "600002", 11000), (MON, "600003", 11000), (MON, "600004", 11060),
                (tue, "600005", 11000),
            ), 1):
                amount = price * 10
                cash -= amount + 510
                store.write_fill(self.db, Fill(seq, self.timestamp(day), day, code, "测试股票",
                    "买入", price, 100, amount, 500, 0, 10, None, cash, "打板", "dragon"))
            for day, equity in ((FRI, INITIAL_CENTS - 1020), (MON, INITIAL_CENTS - 3160)):
                self.db.execute("UPDATE days SET equity=? WHERE day=?", (equity, day))
                self.db.execute("UPDATE curve SET equity=? WHERE day=?", (equity, day))

        minute_archive.save_history(dict(day=FRI, code="600001", prev=10000, points=[[900, 11000]]))
        for code in ("600002", "600003"):
            minute_archive.save_history(dict(day=MON, code=code, prev=10000, points=[[899, 11000]]))
        with minute_archive._writer() as db:
            db.executemany("INSERT INTO samples VALUES(?,?,?,0,?,?)", [
                (20261218, 900, 600001, 10990, 10000),  # 与历史冲突，以历史为准
                (20261221, 900, 600002, 10990, 10000),  # 历史少最后一分钟，回退到快照
                (20261221, 899, 600003, 11000, 10000),  # 不以盘中价或其他日期代收盘
                (20261218, 900, 600003, 11000, 10000),
                (20261221, 900, 600004, 11060, 10050),  # 10.05 × 1.1 = 11.055 → 11.06
                (20261222, 900, 600005, 11000, 10000),
            ])

    def test_goals_use_review_cutoff_and_detail_shows_only_that_days_new_positions(self):
        self.dragon_book()
        before = list(self.db.iterdump())
        response = self.get(GOALS)
        self.assertEqual(set(response["goals"]), {"dragon"})
        summary = response["goals"]["dragon"]
        self.assertNotIn("samples", summary)
        self.assertEqual((summary["day"], summary["title"], summary["unit"]), (MON, "当日封板率", "开仓"))
        self.assertIn("10%", summary["formula"])
        counts = dict(total=4, hits=2, eligible=3, pending=0, missing=1)
        self.assertEqual({key: summary[key] for key in counts}, counts)
        self.assertEqual(summary["today"], dict(total=3, hits=1, eligible=2, pending=0, missing=1))
        self.get(GOALS, 304, tag=self.tag)

        fri = self.get(DETAIL, agent="dragon", day=FRI)
        self.assertTrue(fri["verified"])
        goal = fri["goal"]
        self.assertEqual((goal["day"], goal["total"], goal["hits"], goal["eligible"]), (FRI, 1, 1, 1))
        self.assertEqual([(s["code"], s["day"], s["hit"]) for s in goal["samples"]],
                         [("600001", FRI, True)])
        mon = self.get(DETAIL, agent="dragon", day=MON)["goal"]
        samples = mon.pop("samples")
        self.assertEqual(mon, summary)
        self.assertEqual([(s["code"], s["day"], s["hit"]) for s in samples],
                         [("600002", MON, False), ("600003", MON, None), ("600004", MON, True)])
        self.assertIn("11.06", samples[2]["note"])
        self.assertEqual(list(self.db.iterdump()), before)

    def test_missing_close_rechecked_after_short_cache_and_shared_with_detail(self):
        self.dragon_book()
        with patch.object(review_pages.strategy_report, "read", wraps=review_pages.strategy_report.read) as read:
            self.assertEqual(self.get(GOALS)["goals"]["dragon"]["missing"], 1)
            tag = self.tag
            self.assertIsNone(self.get(DETAIL, agent="dragon", day=MON)["goal"]["samples"][1]["hit"])
            minute_archive.save_history(dict(day=MON, code="600003", prev=10000, points=[[900, 11000]]))
            self.assertEqual(read.call_count, 1)
            self.seconds += 61
            fixed = self.get(GOALS, tag=tag)["goals"]["dragon"]
            self.assertNotEqual(self.tag, tag)
            self.assertEqual((fixed["missing"], fixed["eligible"], fixed["hits"]), (0, 4, 3))
            self.assertTrue(self.get(DETAIL, agent="dragon", day=MON)["goal"]["samples"][1]["hit"])
            self.assertEqual(read.call_count, 2)

    def test_concurrent_duplicate_load_is_coalesced(self):
        waiting = threading.Event()
        original = review_detail.read

        class ObservedFuture(Future):
            def result(self, timeout=None):
                waiting.set()
                return super().result(timeout=timeout)

        def slow(*args):
            self.assertTrue(waiting.wait(3))
            return original(*args)

        with patch.object(review_pages, "Future", ObservedFuture), \
                patch.object(review_detail, "read", side_effect=slow) as read, \
                ThreadPoolExecutor(max_workers=2) as pool:
            a, b = [pool.submit(self.detail) for _ in range(2)]
            self.assertEqual(a.result(), b.result())
            read.assert_called_once()

    def test_candidate_chart_requires_no_trade_and_rechecks_pending_cache(self):
        endpoint = dict(agent="gap", code="600519")
        self.history.request.return_value = (None, True)
        pending = self.get(BARS, **endpoint)
        self.assertTrue(pending["pending"])
        self.assertEqual(pending["bars"], [])
        initial_tag = self.tag
        bar = dict(day=MON, open=10000, close=10100, low=9900, high=10200, volume=1000, partial=False)
        self.history.request.return_value = (([bar], self.timestamp(MON), "模拟源"), False)
        current = self.get(BARS, tag=initial_tag, **endpoint)
        self.assertEqual(current["bars"], [bar])
        self.assertFalse(current["pending"])
        self.assertNotEqual(initial_tag, self.tag)
        self.get(BARS, 304, tag=self.tag, **endpoint)
        self.assertFalse(databank.DB.exists())

    def test_invalid_paths_dates_agents_and_codes(self):
        for route in (DETAIL, BARS):
            self.assertEqual(self.get(route, 400)["error"], "missing_agent")
            self.assertEqual(self.get(route, 404, agent="unknown", code="600519", day=MON)["error"],
                             "not_found")
        self.detail("2026-12-22", status=404)
        for day in ("", "20261221", "2026-02-30", "../2026-12-21"):
            self.assertEqual(self.detail(day, status=400)["error"], "invalid_query")
        for code in ("", "518880", "600519?key=x"):
            self.assertEqual(self.get(BARS, 400, agent="gap", code=code)["error"], "invalid_query")
        self.history.request.assert_not_called()
        self.get("review-detail/extra", 404)

