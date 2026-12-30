"""只用合成报价与内存账户，不读取本机交易资料。"""
from datetime import datetime, timedelta
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arena import clock, market, market_weight as weight, opening, sizing, store
from arena.account import Account, charges, money
from arena.agent import Agent
from arena.config import INITIAL_CENTS
from arena.strategies import Decision
from arena.master import Master

DAY = datetime(2024, 6, 18, 9, 30, tzinfo=clock.CN)
CODE = "600001"


def quote(code=CODE, when=DAY, price=10300, kind="stock"):
    return market.Quote(code, int(when.timestamp()), "测试", price, 10000, 10300,
                        max(10300, price), min(10300, price), price, price,
                        200, 200, 500000, price*500, kind=kind)


def market_frame(price, now=DAY):
    return {f"600{i:03d}": quote(f"600{i:03d}", now, price) for i in range(240)}


def snapshot(frame, now=DAY, book=None, expected=240):
    return weight.Frame(frame, weight.measure(frame, now, expected, 25),
                        book, int(now.timestamp()))


def plan(view=None, profile="gap_momentum", **kw):
    args = dict(history=sizing.summarize([]), equity=INITIAL_CENTS, cash=INITIAL_CENTS,
                held=0, strategy=profile, strength=65, code=CODE, environment=view)
    args.update(kw)
    return sizing.plan(**args)


def opening_quote(when=DAY):
    return quote(when=when - timedelta(minutes=5))


def book(when=DAY, q=None):
    return opening.Book.collect(None, {CODE:q or opening_quote(when)}, int(when.timestamp())-30)


class OpeningTests(unittest.TestCase):
    def test_validate_exchange_time_receipt_price_and_turnover(self):
        q = opening_quote()
        self.assertEqual(book().rows[CODE].amount, 5150000)
        self.assertIsNotNone(book(q=replace(q, high=0, low=0)))
        self.assertIsNotNone(book(q=replace(q, amount=q.amount-50)))
        for bad in (replace(q, ts=q.ts-1), replace(q, ts=q.ts-86400),
                    replace(q, ts=q.ts+271), replace(q, ts=q.ts+300),
                    replace(q, opening=0), replace(q, volume=0), replace(q, amount=5000),
                    replace(q, kind="etf"), replace(q, last=10600), replace(q, high=10500)):
            with self.subTest(q=bad):
                self.assertIsNone(book(q=bad))
        self.assertIsNone(opening.Book.collect(None, {CODE:q}, int(DAY.timestamp())))

    def test_snapshot_parser_keeps_non_tradable_auction_separate(self):
        values = [""] * 40
        for i,v in {1:"测试股",2:CODE,3:"10.30",4:"10",5:"10.30",30:"20240618092502",
                    33:"0",34:"0",36:"5000",37:"515"}.items():
            values[i] = v
        body = ('v_sh'+CODE+'="'+'~'.join(values)+'";').encode('gb18030')
        cache = market.QuoteCache(lambda *args: body)
        when = DAY - timedelta(minutes=4)
        with patch.object(market, "all_codes", return_value={CODE}), \
             patch.object(market.time, "time", return_value=when.timestamp()), \
             self.assertLogs("market", level="WARNING"):
            self.assertEqual(cache.get(when, min_age=0), {})
        self.assertFalse(cache.last)
        self.assertEqual(cache.opening.rows[CODE].volume, 500000)
        self.assertEqual(cache.opening.rows[CODE].price, 10300)

    def test_archive_round_trip_expiry_and_damaged_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for n in range(8):
                opening.save(book(DAY-timedelta(days=7-n)), folder)
            self.assertEqual(len(list(folder.glob("*.json"))), 7)
            self.assertEqual(opening.load(DAY, folder), book())
            self.assertIsNone(opening.load(DAY+timedelta(days=1), folder))
            self.assertIsNone(opening.load(DAY-timedelta(minutes=10), folder))
            file = folder / (DAY.date().isoformat()+".json")
            obj = json.loads(file.read_bytes())
            obj["rows"][CODE]["ts"] -= 86400
            file.write_text(json.dumps(obj))
            self.assertIsNone(opening.load(DAY, folder))
            file.write_text("{")
            with self.assertLogs("opening", level="WARNING"):
                self.assertIsNone(opening.load(DAY, folder))

    def test_confirm_amount_date_and_opening_not_last_trade(self):
        frame = market_frame(10500)
        a = plan(snapshot(frame, book=book()).view(DAY, "gap_momentum"))
        self.assertEqual(a["environment"]["opening_bp"], 400)
        self.assertGreater(a["budget"], plan(snapshot(frame).view(DAY,"gap_momentum"))["budget"])
        for change in ({"opening":10400}, {"prev":10050}, {"volume":2000},
                       {"amount":1000}, {"ts":int(DAY.timestamp())-1}):
            f = {**frame, CODE:replace(frame[CODE], **change)}
            data = plan(snapshot(f, book=book()).view(DAY, "gap_momentum"))
            self.assertEqual(data["environment"]["opening_bp"], 0)
        old = book(DAY-timedelta(days=1))
        data = plan(snapshot(frame, book=old).view(DAY, "gap_momentum"))
        self.assertEqual(data["environment"]["opening_count"], 0)

    def test_verified_opening_does_not_depend_on_market_coverage(self):
        f = snapshot({CODE:quote(price=10500)}, book=book())
        e = plan(f.view(DAY, "gap_momentum"))["environment"]
        self.assertEqual((e["market_bp"],e["opening_bp"]),(0,400))
        unavailable = f.view(DAY, "gap_momentum", failed=True)
        self.assertEqual(plan(unavailable)["budget"],plan()["budget"])

    def test_no_auction_fabrication_and_expiry(self):
        for dt,bp in [(0,400), (20,200), (39,10), (40,0), (180,0)]:
            now = DAY + timedelta(minutes=dt)
            frame = market_frame(10500, now)
            view = snapshot(frame, now, book()).view(now,"gap_momentum")
            self.assertEqual(plan(view)["environment"]["opening_bp"], bp)
            self.assertEqual(plan(snapshot(frame, now).view(now,"gap_momentum"))["environment"]["opening_bp"], 0)
        smaller = replace(opening_quote(), volume=100000, amount=1030000)
        f = market_frame(10500)
        self.assertEqual(plan(snapshot(f, book=book(q=smaller)).view(DAY,"gap_momentum"))["environment"]["opening_bp"], 137)
        f[CODE] = replace(quote(price=10100), amount=5200000)
        self.assertEqual(plan(snapshot(f, book=book()).view(DAY,"gap_momentum"))["environment"]["opening_bp"], -400)


class SizingTests(unittest.TestCase):
    def test_directions_keep_original_rank_strength_history_and_limits(self):
        for strategy,(cap,_) in weight.WEIGHTS.items():
            if not cap:
                continue
            with self.subTest(strategy=strategy):
                original = plan(None,strategy)
                for price,sign in [(10400,1),(9800,-1)]:
                    f = snapshot(market_frame(price))
                    adjusted = plan(f.view(DAY,strategy),strategy)
                    self.assertEqual(adjusted["environment"]["market_bp"], sign*cap)
                    self.assertGreater(sign*(adjusted["budget"]-original["budget"]),0)
                    for field in original.keys()-{"budget","weight_bp"}:
                        self.assertEqual(adjusted[field],original[field])
                    self.assertLessEqual(adjusted["weight_bp"],original["cap_bp"])
                    self.assertLessEqual(adjusted["budget"],original["available"])
                    self.assertEqual(adjusted["environment"]["base_budget"],original["budget"])

    def test_same_frame_neutral_thin_old_quotes_and_sessions(self):
        frame = market_frame(10400)
        base = plan()
        half = {k:quote(k,price=9600) if i % 2 else v for i,(k,v) in enumerate(frame.items())}
        mixed = {**half,**{"F"+str(i):quote(kind="etf",price=10500) for i in range(25)}}
        self.assertEqual(snapshot(mixed).pulses["stock"].level,0)
        self.assertEqual(snapshot(mixed).pulses["etf"].level,10000)
        self.assertEqual(snapshot({CODE:SimpleNamespace(kind="stock")}).pulses["stock"].count,0)
        for env,at in [(snapshot(half),DAY), (snapshot(frame,expected=1000),DAY),
                       (snapshot(frame),DAY+timedelta(seconds=61)), (snapshot(frame),DAY+timedelta(days=1)),
                       (snapshot(frame),DAY.replace(hour=12)), (snapshot(frame),DAY.replace(hour=13,minute=0)),
                       (snapshot(frame),DAY-timedelta(minutes=5))]:
            p = plan(env.view(at,"gap_momentum"))
            self.assertEqual(p["budget"],base["budget"])
            self.assertEqual(p["weight_bp"],base["weight_bp"])
        self.assertEqual(snapshot(frame).view(DAY,"gap_momentum",failed=True).info["state"],"stale")

    def test_combined_cap_lot_minimum_cash_cover_and_single(self):
        frame = market_frame(10500)
        f = snapshot(frame,book=book())
        b = plan(f.view(DAY,"momentum_break"),"momentum_break")
        self.assertEqual(b["environment"]["change_bp"],1200)
        for strategy in ("full_board","etf_hft"):
            self.assertEqual(plan(f.view(DAY,strategy),strategy)["budget"],plan(None,strategy)["budget"])
        v = f.view(DAY,"trend_t")
        for cover in (50000,10_000_000,INITIAL_CENTS):
            p = plan(v,"trend_t",cover=cover,cash=13_000_000)
            self.assertLessEqual(p["budget"],max(0,13_000_000-p["cash_floor"]-cover))
        self.assertEqual(plan(v,"trend_t",held=6)["budget"],0)
        q = market_frame(9800)
        one = money(9800,100)+sum(charges("买入",money(9800,100)))
        capital = (one+500)*10000//plan()["weight_bp"]
        env = snapshot(q).view(DAY,"gap_momentum")
        self.assertEqual(plan(env,equity=capital)["budget"],one)
        self.assertLess(plan(env,equity=capital//2)["budget"],one)

    def test_cache_one_measurement_per_generation(self):
        cache = market.QuoteCache()
        frame = market_frame(10500)
        with patch.object(market,"snapshot",side_effect=[frame,{}]), \
             patch.object(market.time,"time",return_value=DAY.timestamp()), \
             patch.object(weight,"measure",wraps=weight.measure) as measure, \
             patch.object(market,"STOCK_POOL",set(frame)), self.assertLogs("market",level="WARNING"):
            first = cache.get(DAY,min_age=0)
            for _ in range(12):
                self.assertEqual(cache.environment(first,DAY,"gap_momentum").info["state"],"live")
            wrong = cache.environment(market_frame(9600),DAY,"gap_momentum")
            self.assertEqual(wrong.info["market_bp"],0)
            cache.get(DAY,min_age=0)
            self.assertEqual(cache.environment(first,DAY,"gap_momentum").info["market_bp"],0)
            self.assertEqual(measure.call_count,1)

    def test_agent_order_and_candidate_preview_agree_without_affecting_signal(self):
        cache = market.QuoteCache()
        frame = market_frame(10500)
        cache.last = frame
        cache._environment = snapshot(frame,book=book())
        spec = SimpleNamespace(id="gap", name="测试", strategy="gap_momentum",
                               params={}, market="stock",db_path=lambda:":memory:")
        a = Agent(spec,cache,threading.Event())
        a.db = sqlite3.connect(":memory:")
        self.addCleanup(a.db.close)
        a.db.row_factory = sqlite3.Row
        a.db.executescript(store.SCHEMA)
        a.account = store.load(a.db)
        with patch.object(cache,"get",return_value=frame.copy()):
            f = a._frame(DAY)
        d = Decision("买入",CODE,"原始信号","测试","",strength=65,rank=1)
        policy = a._entry_plan(f,CODE,d.strength,d.rank)
        expected = a.account.max_position_qty(f[CODE].ask,policy["budget"])
        a.watchlist_day = DAY.date().isoformat()
        a._watchlist_add(d,f[CODE],570)
        data = dict(equity=INITIAL_CENTS,cash=INITIAL_CENTS,positions=0,candidates={},
                    _entry_view=a._entry_view,sizing=policy,_sizing_history=sizing.summarize([]))
        with patch.object(clock,"clock",return_value=DAY):
            Master._selected(a,data,set(),True)
        row = data["candidates"]["top"][0]
        self.assertEqual(row["budget"],policy["budget"])
        self.assertEqual(row["opening_bp"],400)
        json.dumps(data)
        filled = a._execute_one(DAY,d,f)
        self.assertEqual(filled.qty,expected)
        self.assertIn("原始信号",filled.reason)
        self.assertIn("大盘 +5.00%",filled.reason)
        self.assertIn("竞价 +4.00%",filled.reason)
        self.assertEqual((d.strength,d.rank),(65,1))
        self.assertTrue(store.verify(a.db))
