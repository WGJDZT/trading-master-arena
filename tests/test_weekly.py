"""合成周报账本，覆盖跨周持仓、历史名称和采样缺口。"""
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from arena import clock, store, weekly
from arena.account import Fill
from arena.config import INITIAL_CENTS


FRI, MON, TUE, WED = "2024-10-25", "2024-10-28", "2024-10-29", "2024-10-30"


class TestWeekly(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.master = SimpleNamespace(agents=[])
        self.db = self.add_agent("a")
        self.seq = 0
        now = datetime.fromisoformat(WED + "T10:15:00").replace(tzinfo=clock.CN)
        mocked = patch.object(clock, "clock", return_value=now)
        mocked.start()
        self.addCleanup(mocked.stop)

    def add_agent(self, key):
        agent = SimpleNamespace(spec=SimpleNamespace(id=key, name="选手" + key),
                                db_path=self.root / (key + ".sqlite3"),
                                report_pool=store.ReportPool())
        self.master.agents.append(agent)
        db = store.connect(agent.db_path)
        self.addCleanup(db.close)
        return db

    def day(self, day, total, name=None, db=None):
        db = db or self.db
        with db:
            # 旧版日初、盈亏可能因盘中重启被截断。
            db.execute("INSERT INTO days VALUES(?,?,?,?,?,?,?,?,?)",
                       (day, 1, INITIAL_CENTS + total, 1, 0, 0, 0, 0, 0))
            if name:
                db.execute("INSERT INTO reviews(day,agent_id,report) VALUES(?,?,?)",
                           (day, "a", f"# {name} · {day} 复盘\n- 旧笔记"))

    def fill(self, day, code, side, amount, qty=100):
        self.seq += 1
        ts = int(datetime.fromisoformat(day + "T10:00:00").replace(tzinfo=clock.CN).timestamp())
        with self.db:
            store.write_fill(self.db, Fill(
                self.seq, ts + self.seq, day, code, "样例" + code, side, amount * 10 // qty, qty,
                amount, 2, 1 if side == "卖出" else 0, 1, None, 0, "测试信号", "示例策略"))
        return ts + self.seq

    def test_cross_week_partial_sale_and_stale_intraday_values(self):
        entry = self.fill(FRI, "A", "买入", 20000, 200)
        self.fill(FRI, "A", "卖出", 10100)
        self.day(FRI, 80, "样例一")
        exit_time = self.fill(MON, "A", "卖出", 10300)
        self.day(MON, 389, "样例一")
        for code, sale in (("B", 9900), ("C", 10007)):
            self.fill(TUE, code, "买入", 10000)
            self.fill(TUE, code, "卖出", sale)
        self.day(TUE, 282, "样例二")
        self.fill(WED, "D", "买入", 10000)
        self.fill(WED, "D", "卖出", 10800)
        self.day(WED, 1075)
        with self.db:
            store.put(self.db, "settled", TUE)
        reader = store.connect

        def readonly(path, read_only=False, **kwargs):
            self.assertTrue(read_only)
            return reader(path, read_only=True, **kwargs)

        with patch.object(store, "connect", readonly):
            result = weekly.read(self.master)
        self.assertEqual(result["weeks"], [MON, "2024-10-21"])
        self.assertEqual((result["current"], result["days"]), (MON, [MON, TUE]))
        item, = result["agents"]
        self.assertEqual(item["name"], "样例二")
        self.assertEqual(item["days"][0], dict(day=MON, name="样例一", note=True,
                         base=INITIAL_CENTS + 80, equity=INITIAL_CENTS + 389,
                         pnl=309, trades=1, fees=4))
        self.assertEqual((item["days"][1]["trades"], item["days"][1]["fees"]), (4, 14))
        self.assertEqual((item["closed"], item["wins"], item["flat"], item["realized"]),
                         (3, 1, 1, 282))
        self.assertEqual(item["best"], dict(code="A", name="样例A", entry=entry,
                         exit=exit_time, pnl=389, reason="测试信号"))
        self.assertEqual(item["worst"]["pnl"], -107)
        prior, = weekly.read(self.master, FRI)["agents"]
        self.assertEqual((prior["name"], prior["closed"], prior["best"]), ("样例一", 0, None))
        self.assertEqual(prior["days"][0]["base"], INITIAL_CENTS)
        self.assertEqual(self.db.execute("SELECT base FROM days WHERE day=?", (MON,)).fetchone()[0], 1)

    def test_empty_dates_invalid_inputs_and_missing_week(self):
        self.assertEqual(weekly.read(self.master)["current"], "")
        for invalid in ("20241028", "2024-W44-1", "2024-02-31", None):
            with self.assertRaises(ValueError):
                weekly.read(self.master, invalid)
        self.day(MON, 0)
        result = weekly.read(self.master, FRI)
        self.assertEqual((result["weeks"], result["current"], result["days"]),
                         ([MON], "2024-10-21", []))
        self.assertEqual(result["agents"][0]["days"], [])

    def test_async_settlement_and_unavailable_account(self):
        self.day(FRI, 100, "旧选手")
        other = self.add_agent("b")
        self.day(MON, 250, db=other)
        self.day(WED, 300, db=other)
        self.add_agent("c")
        self.master.agents[2].db_path = self.root / "missing.sqlite3"
        with self.assertLogs(level="ERROR"):
            result = weekly.read(self.master)
        self.assertEqual(result["unavailable"], ["c"])
        a, b, c = result["agents"]
        self.assertTrue(c["unavailable"])
        self.assertEqual(a["days"], [])
        self.assertEqual(result["days"], [MON])
        self.assertEqual((b["days"][0]["note"], b["days"][0]["pnl"], b["closed"]),
                         (False, 250, 0))
        self.assertFalse(self.master.agents[2].db_path.exists())

    def test_report_heading_fallback_and_settlement_before_note(self):
        self.day(MON, 10, "选手甲")
        self.day(WED, 20)
        with self.db:
            self.db.execute("UPDATE reviews SET report=?", (f"# 错误日期 · {FRI} 复盘",))
            store.put(self.db, "settled", WED)
        item, = weekly.read(self.master, TUE)["agents"]
        self.assertEqual([d["name"] for d in item["days"]], ["选手a", "选手a"])
        self.assertEqual([d["note"] for d in item["days"]], [True, False])
        self.assertEqual(item["days"][1]["pnl"], 10)

    def test_more_than_recent_twenty_rounds(self):
        self.day(MON, 23)
        for _ in range(23):
            self.fill(MON, "A", "买入", 10000)
            self.fill(MON, "A", "卖出", 10008)
        item, = weekly.read(self.master)["agents"]
        self.assertEqual((item["closed"], item["wins"], item["realized"]), (23, 23, 23))
        self.assertIsNone(item["worst"])
