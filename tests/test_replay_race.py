"""独立临时库验证日榜、完整清仓归属、双向视频与归档隔离。"""
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from tempfile import TemporaryDirectory
from contextlib import closing

from arena import clock, config, replays, replay_race, replay_data, store
from arena.account import Fill


class TestRace(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for p in (patch.object(replays, "OUTPUT", self.root / "output"),
                  patch.object(config, "AGENTS_DIR", self.root / "accounts"),
                  patch.object(replays, "_specs", return_value=[SimpleNamespace(id="a")])):
            p.start()
            self.addCleanup(p.stop)
        self.today = date(2026, 12, 21)
        self.prev = date(2026, 12, 18)

    def data(self, day, *values):
        s = [dict(id=chr(97+i), name=chr(65+i), color="#eeeeee", base=30000000,
                  points={540:30000000, 900:30000000+v}) for i,v in enumerate(values)]
        return dict(day=day.isoformat(), end=900, series=s)

    def test_ties_movement_no_sample_and_unavailable_stats(self):
        previous = self.data(self.prev, 10,40,20)
        today = self.data(self.today, 30,30,0)
        result = replay_race.describe(today,None,previous)
        self.assertEqual([r["rank"] for r in result["ranking"]],[1,1,3])
        self.assertEqual([r["change"] for r in result["ranking"]],[2,0,-1])
        self.assertIn("并列夺冠",result["script"])
        self.assertIn("暂不可用",result["script"])
        del today["series"][1]["points"][900]
        self.assertFalse(replay_race.describe(today,None,previous)["champions"])

    def test_cross_day_net_extremes_and_archive_only_reads(self):
        path = config.AGENTS_DIR / "a" / "paper.sqlite3"
        path.parent.mkdir(parents=True)
        data = self.data(self.today, 10)
        with closing(store.connect(path)) as db, db:
            for i, (day,side,qty,amount) in enumerate([
                (self.prev,"买入",200,20000),(self.prev,"卖出",100,11000),
                (self.today,"卖出",100,12000),(self.today,"买入",100,10000),
                (self.today,"卖出",100,9900),(self.today,"买入",100,15000)],1):
                stamp=int(datetime(day.year,day.month,day.day,10,i,tzinfo=clock.CN).timestamp())
                store.write_fill(db, Fill(i,stamp,day.isoformat(),"600000","样例",side,
                    amount*10//qty,qty,amount,5,0,1,None,0,"测试","测试"))
        replay_data.save(data)
        replay_race.prepare(data)
        with patch.object(store,"connect",side_effect=AssertionError("只准读独立存档")):
            result = replay_race.load(self.today)
            self.assertEqual(result["stats"]["count"],2)
            self.assertEqual(result["stats"]["best"]["pnl"],2982)
            self.assertEqual(result["stats"]["worst"]["pnl"],-112)
            self.assertIn("29.82 元",result["script"])
            self.assertIn("1.12 元",result["script"])
            replay_race.prepare(data)
            replay_data.prune(date(2027,1,20))
            self.assertIsNone(replay_race.load(self.today))

    def test_independent_wide_and_portrait_identity_checks(self):
        replays.OUTPUT.mkdir()
        for wide in (False,True):
            replays.path_for(self.today,wide).write_bytes(b"test")
            replays.mark_generated(self.today,900,wide)
            self.assertEqual(replays.video_end(self.today,wide),900)
        replays.path_for(self.today,True).write_bytes(b"foreign")
        replays.prune(date(2027,1,20))
        self.assertFalse(replays.path_for(self.today).exists())
        self.assertEqual(replays.path_for(self.today,True).read_bytes(),b"foreign")

