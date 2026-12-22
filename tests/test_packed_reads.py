"""纯内存测试，比较报表聚合读取与旧版逐行读取。"""
import sqlite3
import unittest

from arena import store


class LegacySQLite:
    """模拟未编译 JSON1 的旧运行库。"""
    def __init__(self, db):
        self.db = db

    def execute(self, sql, params=()):
        if "json_group_array" in sql:
            raise sqlite3.OperationalError("no such function: json_group_array")
        return self.db.execute(sql, params)


class PackedReadTests(unittest.TestCase):
    day = "2026-12-21"

    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(store.SCHEMA)
        self.legacy = LegacySQLite(self.db)

    def test_empty_and_missing_days(self):
        for db in (self.db, self.legacy):
            self.assertEqual(store.report_curve(db, self.day), [])
            self.assertEqual(store.report_curve(db, self.day, full=False), [])
            self.assertEqual(store.recent_heartbeat(db), [])

    def test_preserves_integer_precision_sort_gaps_and_return_types(self):
        expected = [(540, -(2**63)), (600, 0), (809, 2**53 + 1), (900, 2**63 - 1)]
        self.db.executemany("INSERT INTO curve VALUES(?,?,?)",
                            [(self.day, m, v) for m, v in reversed(expected)] +
                            [(self.day, 901, 1), (self.day, 710, None),
                             (self.day, 539, 2), ("2026-12-18", 600, 3)])
        self.db.execute("PRAGMA query_only=ON")
        for db in (self.db, self.legacy):
            self.assertEqual(store.report_curve(db, self.day), [list(row) for row in expected])
            pairs = store.report_curve(db, self.day, full=False)
            self.assertEqual(pairs, expected)
            self.assertTrue(all(type(v) is int for _, v in pairs))

    def test_heartbeat_limits_ties_strings_and_legacy_marker(self):
        for i in range(65):
            self.db.execute("INSERT INTO heartbeat VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                            (i + 1, 1797818400 + i // 2, self.day, 600, i, "行情",
                             '中文 "注释"\n🍃\\', "买入", 2**53 + i, 2, None))
        store.put(self.db, "execution_heartbeat_from", 2)
        self.db.execute("PRAGMA query_only=ON")
        for limit in (0, 5, 60, 100):
            packed = store.recent_heartbeat(self.db, limit)
            self.assertEqual(packed, store.recent_heartbeat(self.legacy, limit))
            self.assertEqual(len(packed), min(limit, 65))
            if packed:
                self.assertEqual(packed[0]["equity"], 2**53 + 64)
                self.assertEqual(packed[0]["thought"], '中文 "注释"\n🍃\\')
                self.assertIsNone(packed[0]["detail"])
        self.assertEqual(packed[-1]["action"], "未成交")
        self.assertEqual(packed[-2]["action"], "买入")

    def test_busy_database_errors_do_not_trigger_repeated_reads(self):
        class Busy:
            calls = 0

            def execute(self, sql, params):
                self.calls += 1
                raise sqlite3.OperationalError("database is locked")

        db = Busy()
        with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
            store.report_curve(db, self.day)
        with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
            store.recent_heartbeat(db)
        self.assertEqual(db.calls, 2)
