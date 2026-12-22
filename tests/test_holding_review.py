"""仅在临时目录中验证持仓周期、时间退出和分时区间。"""
import json
import sqlite3
import tempfile
import unittest
import zlib
from contextlib import closing, contextmanager
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from arena import clock, holding_review, minute_archive, review_detail, store
from arena.config import INITIAL_CENTS


DAYS = ["2026-12-18", "2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24",
        "2026-12-25", "2026-12-28"]
A, B = "000001", "600002"


def stamp(day, minute):
    return clock.day_bounds(date.fromisoformat(DAYS[day]))[0] + minute * 60 + 12


class HoldingReviewTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name) / "paper.sqlite3"
        self.market = self.path.with_name("minutes.sqlite3")
        self.prices = sqlite3.connect(self.market)
        self.addCleanup(self.prices.close)
        self.prices.executescript(minute_archive._SCHEMA)

    def ticks(self, index, pairs, code=A, history=False):
        key = minute_archive._day(DAYS[index])
        with self.prices:
            if history:
                blob = zlib.compress(json.dumps(pairs).encode())
                self.prices.execute("INSERT INTO history VALUES(?,?,?,?,?)",
                                    (key, int(code), "样本", 10000, blob))
            else:
                self.prices.executemany("INSERT INTO samples VALUES(?,?,?,?,?,?)",
                    [(key, minute, int(code), 0, price, 10000) for minute, price in pairs])

    def add(self, study, index, minute, qty, basis=0, code=A, reason="", net=0, price=10000):
        lot = SimpleNamespace(name=code, qty=qty, basis=basis, net=net, bought=100000)
        study.record(dict(day=DAYS[index], code=code, ts=stamp(index, minute),
                          price=price, reason=reason), lot)

    def test_ledger_is_released_before_price_read_and_future_is_excluded(self):
        with closing(store.connect(self.path)) as db, db:
            for i, end in enumerate((INITIAL_CENTS-500, INITIAL_CENTS+9000, INITIAL_CENTS+8500)):
                db.execute("INSERT INTO days(day,equity) VALUES(?,?)", (DAYS[i], end))
                store.save_review(db, dict(ts=stamp(i, 910), day=DAYS[i], agent_id="tail",
                    wins=0, losses=0, win_rate=0., pnl=0, max_dd_bp=0, summary="", tuning="", report=""))
            for i, side, px, cash in ((0, "买入", 10000, INITIAL_CENTS-100500),
                                      (1, "卖出", 11000, INITIAL_CENTS+9000),
                                      (2, "买入", 10000, INITIAL_CENTS-91500)):
                db.execute("""INSERT INTO fills(ts,day,code,name,side,price,qty,amount,fee,stamp,
                              impact,cash,reason) VALUES(?,?,?,?,?,?,100,?,500,0,0,?,?)""",
                           (stamp(i, 890 if not i else 575), DAYS[i], A, A, side, px,
                            px*10, cash, "持仓到期，纪律出清"))
        self.ticks(0, [(891, 10200), (900, 10000)])
        self.ticks(1, [(574, 9800), (575, 1), (899, 90000)])
        self.ticks(2, [(900, 12100)])
        events = []
        original = store.connect

        @contextmanager
        def transaction(path):
            with store.ReportPool().transaction(path) as db:
                yield db
            events.append("released")

        def connect(path, read_only=False, **options):
            self.assertTrue(read_only)
            self.assertIn(path, [self.path, self.market])
            events.append(path.name)
            return original(path, read_only=read_only, **options)

        agent = SimpleNamespace(spec=SimpleNamespace(id="tail", name="模拟"), db_path=self.path,
                                report_pool=SimpleNamespace(transaction=transaction))
        master = SimpleNamespace(agents=[agent])
        with patch.object(store, "connect", side_effect=connect):
            result = review_detail.read(master, "tail", DAYS[1])
        self.assertEqual(events, ["paper.sqlite3", "released", "minutes.sqlite3"])
        self.assertTrue(result["verified"])
        h = result["holding"]
        self.assertEqual((h["count"], h["avg_days"], h["avg_minutes"]), (1, 1, 15))
        self.assertEqual((h["groups"][0]["net"], h["timed"][0]["wins"]), (9000, 1))
        self.assertEqual(h["open"], [])
        sold, = h["closed"]
        self.assertEqual((sold["high"], sold["low"], sold["points"]), (1500, -2500, 3))
        self.assertEqual(h["after"][0]["pending"], 1)
        self.assertIsNone(h["after"][0]["mean_pct"])
        self.assertEqual(review_detail.read(master, "tail", DAYS[2])["holding"]["after"][0]["mean_pct"], 10)

    def test_intraday_lunch_and_time_exit_classification(self):
        study = holding_review.HoldingReview(DAYS[:1], intraday=True)
        for start, end, pnl, reason in ((680, 790, -3600, "持仓超时 6600s"),
                                        (791, 795, 1000, "日内T止盈 +80bp"),
                                        (850, 890, 0, "尾盘平仓 · 10bp")):
            self.add(study, 0, start, 100, 100000)
            self.add(study, 0, end, 0, reason=reason, net=pnl)
        h = study.finish(self.path, {})
        self.assertEqual((h["count"], h["avg_days"], h["avg_minutes"]), (3, 0, 21.33))
        self.assertEqual([r["minutes"] for r in h["closed"]], [40, 4, 20])
        self.assertEqual(h["best"]["label"], "不足 5 分钟")
        self.assertEqual(sum(b["count"] for b in h["timed"]), 2)
        self.assertEqual(sum(b["net"] for b in h["timed"]), -3600)
        self.assertEqual(h["after_timed"][0]["pending"], 2)

    def test_hold_age_and_excursions_use_actual_remaining_basis(self):
        study = holding_review.HoldingReview(DAYS[:2])
        self.add(study, 0, 898, 200, 200000)
        self.add(study, 1, 571, 100, 100000)
        self.add(study, 1, 573, 200, 207000)
        self.ticks(0, [(897, 1), (898, 1), (899, 10300)])
        self.ticks(1, [(570, 11000), (571, 1), (572, 8000), (573, 1), (574, 12000)])
        self.ticks(1, [(570, 10000), (574, 11500)], history=True)
        h = study.finish(self.path, {A: SimpleNamespace(name="持仓")})
        self.assertIsNone(h["avg_days"])
        position, = h["open"]
        self.assertEqual((position["days"], position["entry"]), (1, DAYS[0]))
        self.assertEqual((position["high"], position["low"], position["points"]),
                         (23000, -20000, 4))
        self.assertGreater(position["expected"], position["points"])

    def test_later_closes_are_exactly_one_three_five_sessions_and_do_not_fill_gaps(self):
        study = holding_review.HoldingReview(DAYS[:6])
        for code, reason in ((A, "持有期复核，减弱"), (B, "打板纪律：次日择机出清")):
            self.add(study, 0, 580, 100, 100000, code)
            self.add(study, 0, 590, 0, code=code, reason=reason)
        self.ticks(1, [(900, 11000)])
        self.ticks(1, [(900, 12000)], B)
        self.ticks(2, [(900, 1)])
        self.ticks(3, [(900, 9000)], history=True)
        self.ticks(5, [(899, 1)])
        self.ticks(6, [(900, 15000)])
        h = study.finish(self.path, {})
        self.assertEqual(h["ambiguous"], 1)
        self.assertEqual([r["mean_pct"] for r in h["after"]], [15, -10, None])
        self.assertEqual([r["mean_pct"] for r in h["after_timed"]], [10, -10, None])
        self.assertEqual([r["missing"] for r in h["after"]], [0, 1, 2])
        self.assertEqual(h["after"][0]["up"], 2)

    def test_missing_or_busy_archive_does_not_change_verified_results(self):
        study = holding_review.HoldingReview(DAYS[:2])
        self.add(study, 0, 580, 100, 100000)
        self.add(study, 1, 590, 0, reason="到期出清", net=15000)
        with patch.object(store, "connect", side_effect=sqlite3.OperationalError("busy")):
            h = study.finish(self.path, {})
        self.assertEqual(h["groups"][0]["net"], 15000)
        self.assertIsNone(h["closed"][0]["high"])
        self.assertIsNone(h["closed"][0]["low"])
        self.assertIsNone(h["best"])

    def test_price_query_bounds_and_repeated_symbols(self):
        study = holding_review.HoldingReview(DAYS)
        for i in range(7):
            for n in range(8):
                self.add(study, i, 580, 100, 100000, str(n).zfill(6))
                self.add(study, i, 590, 0, code=str(n).zfill(6))
        with patch.object(holding_review, "_MAX_SERIES", 4), \
                patch.object(holding_review, "_MAX_CLOSE", 6), \
                patch.object(holding_review, "_prices", return_value={}) as query:
            h = study.finish(self.path, {})
        _, series, closes = query.call_args.args
        self.assertEqual((len(series), len(closes)), (4, 6))
        self.assertEqual(h["count"], 56)
        self.assertTrue(h["limited"])
        self.assertEqual(h["after"][0]["pending"], 8)
