"""独立股票、ETF 分时库。后台只读已发布行情，成交账本只用于盘后筛选保留范围。"""
from __future__ import annotations

import json
import logging
import sqlite3
import zlib
from collections import OrderedDict
from contextlib import closing, contextmanager
from datetime import date
from threading import Lock

from . import clock, opening, standby, store
from .config import QUANT_DIR

DB = QUANT_DIR / "minutes.sqlite3"
KEEP_DAYS = 7
log = logging.getLogger("minute_archive")
_MINUTES = (*range(570, 691), *range(780, 901))
_VALID = frozenset(_MINUTES)
# 按分钟顺序批量追加，主键共用数据页，无需为每分钟重写全部股票的日序列。
# 查询指定股票时枚举 242 个键，避免遍历一整日的全市场数据。
_SELECT = ("SELECT m,price,prev FROM samples WHERE day=? AND code=? AND m IN ("
           + ",".join(map(str, _MINUTES)) + ") ORDER BY m")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS full_days(day INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS samples(
 day INTEGER NOT NULL, m INTEGER NOT NULL, code INTEGER NOT NULL,
 second INTEGER NOT NULL, price INTEGER NOT NULL, prev INTEGER NOT NULL,
 PRIMARY KEY(day,m,code)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS history(
 day INTEGER NOT NULL, code INTEGER NOT NULL, source TEXT NOT NULL,
 prev INTEGER NOT NULL, series BLOB NOT NULL, PRIMARY KEY(day,code)) WITHOUT ROWID;
"""
_UPSERT = """INSERT INTO samples VALUES(?,?,?,?,?,?)
 ON CONFLICT(day,m,code) DO UPDATE SET
 second=excluded.second, price=excluded.price, prev=excluded.prev
 WHERE excluded.second >= samples.second"""


def _code(code):
    return isinstance(code, str) and len(code) == 6 and code.isascii() and code.isdigit()


def _day(iso):
    if not isinstance(iso, str) or date.fromisoformat(iso).isoformat() != iso:
        raise ValueError("无效分时日期")
    return int(iso.replace("-", ""))


def _price(value):
    return type(value) is int and 0 < value <= 100_000_000


@contextmanager
def _writer():
    DB.parent.mkdir(parents=True, exist_ok=True)
    if DB.is_symlink() or (DB.exists() and DB.stat().st_nlink > 1):
        raise ValueError("分时库不能指向其他文件")
    with closing(sqlite3.connect(DB, timeout=2)) as db:
        tables = {n for n, in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT GLOB 'sqlite_*'")}
        if tables - {"samples", "history", "full_days"}:
            raise ValueError("不是独立分时库")
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=NORMAL")
        if not tables:
            db.executescript("BEGIN IMMEDIATE;\n" + _SCHEMA + "\nCOMMIT;")
        with db:
            db.execute("BEGIN IMMEDIATE")
            yield db


def _history(db, day, code):
    row = db.execute("SELECT source,prev,series FROM history WHERE day=? AND code=?",
                     (day, code)).fetchone()
    if not row:
        return "", 0, {}
    return row[0], row[1], dict(json.loads(zlib.decompress(row[2])))


def save_history(record: dict) -> None:
    """增量合并公开源的实测点。重复请求不删旧点，缺失前收不覆盖已有值。"""
    code, day = record["code"], _day(record["day"])
    if not _code(code):
        raise ValueError("无效分时代码")
    incoming = {m: px for m, px in record["points"]
                if type(m) is int and m in _VALID and _price(px)}
    if not incoming:
        return
    with _writer() as db:
        source, prev, points = _history(db, day, int(code))
        points.update(incoming)
        if _price(record.get("prev")):
            prev = record["prev"]
        payload = zlib.compress(json.dumps(sorted(points.items()), separators=(",", ":")).encode())
        db.execute("INSERT OR REPLACE INTO history VALUES(?,?,?,?,?)",
                   (day, int(code), record.get("source") or source or "公开历史分时", prev, payload))


class ChartReader:
    """仅复用独立行情库的只读句柄。每个库独立加锁，按同一连接的提交版本失效。"""

    def __init__(self):
        self.lock = Lock()
        self.pool = store.ReportPool()
        self.enabled = False
        self.file = None

    def enable(self, enabled):
        with self.lock:
            self.enabled = enabled
            self.pool.enable(enabled)
            self.file = None

    def read(self, path, key, fetch):
        with self.lock:
            identity = path.absolute(), path.stat().st_ino
            if identity != self.file:
                if self.file is not None:
                    self.pool.enable(self.enabled)
                self.file = identity
            with self.pool.transaction(path) as db:
                db.execute("PRAGMA busy_timeout=50")
                if not self.enabled:
                    return fetch(db, *key)
                # 不跨连接比较版本。换库、并发写入、异常重连均不会复用旧缓存。
                version = db.execute("PRAGMA data_version").fetchone()[0]
                if getattr(db, "chart_version", None) != version:
                    db.chart_version = version
                    db.chart_cache = OrderedDict()
                cache = db.chart_cache
                if key not in cache:
                    cache[key] = fetch(db, *key)
                    if len(cache) > 128:
                        cache.popitem(last=False)
                cache.move_to_end(key)
                return cache[key]


_reader = ChartReader()


def _date_query(table, minute_filter=""):
    # 两张表的主键都以 day 开头。用索引逐日跳转，再按完整主键探测该票，
    # 避免按 code 扫描全市场分钟和解压历史记录。表名仅来自下方常量。
    return f"""
        WITH RECURSIVE dates(d) AS (
            SELECT min(day) FROM {table}
            UNION ALL
            SELECT (SELECT min(day) FROM {table} WHERE day>d) FROM dates WHERE d IS NOT NULL
        )
        SELECT d FROM dates WHERE d IS NOT NULL AND EXISTS (
            SELECT 1 FROM {table} WHERE day=d AND code=? {minute_filter}
        )"""


_HISTORY_DAYS = _date_query("history")
_SAMPLE_DAYS = _date_query("samples", "AND m IN (" + ",".join(map(str, _MINUTES)) + ")")


def _read_days(db, code):
    days = {r[0] for r in db.execute(_HISTORY_DAYS, (code,))}
    # 纯历史补录库可能没有本地采样。已采样时也要找出近七日以外的持仓日。
    if db.execute("SELECT 1 FROM full_days LIMIT 1").fetchone():
        days.update(r[0] for r in db.execute(_SAMPLE_DAYS, (code,)))
    return tuple(sorted(days))


def available_days(code: str) -> list[str]:
    """只列本标的实际留有分时的日期，复用分时库的只读连接和版本缓存。"""
    if not _code(code):
        return []
    try:
        days = _reader.read(DB, (int(code),), _read_days)
    except (OSError, sqlite3.Error):
        return []
    return [f"{n // 10000:04d}-{n // 100 % 100:02d}-{n % 100:02d}" for n in days]


def _read_points(db, day, code):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='samples'").fetchone():
        return "", 0, ()
    local = db.execute(_SELECT, (day, code)).fetchall()
    source, prev, history = _history(db, day, code)
    points = {m: px for m, px, _ in local}
    points.update(history)  # 晚到的本地快照不得覆盖公开源分钟价
    if not points:
        return "", 0, ()
    return source or "本地行情快照", prev or (local[-1][2] if local else 0), sorted(points.items())


def load(code: str, day: str) -> dict:
    """不访问网络或个体账本。价格单位为厘，按北京时间分钟返回，缺失处不插值。"""
    result = dict(code=code, day=day, source="", points=[], prev=0)
    if not _code(code):
        return result
    try:
        source, prev, points = _reader.read(DB, (_day(day), int(code)), _read_points)
    except FileNotFoundError:
        return result
    result.update(source=source, prev=prev, points=list(map(list, points)))
    return result


def with_quote(series, cache, now):
    """用同一时段的已发布行情补上尚未落库的分钟。只修改本次响应副本。"""
    current = clock.minute(now)
    same_day = (series["day"] == now.date().isoformat() and now.weekday() < 5
                and clock.cached_calendar_day(now.date())[0] is not False)
    live = same_day and (565 <= current <= 691 or 779 <= current <= 901)
    result = dict(series, live=live, quote_ts=0)
    if not live or cache is None:
        return result
    frame, _, stamp = cache.published_frame()
    code = series["code"]
    q = frame.get(code)
    start, end = clock.day_bounds(now.date())
    if (not q or q.code != code or not _price(q.last) or not _price(q.prev)
            or type(q.ts) is not int or not start <= stamp < end
            or not 0 <= int(now.timestamp()) - q.ts <= 60 or q.ts > stamp + 5):
        return result
    minute = (q.ts - start) // 60
    if minute not in _VALID:
        return result
    points = series["points"]
    if points and minute < points[-1][0]:
        return result
    if points and minute == points[-1][0]:
        # 已归档的前一分钟以库中实测记录为准，不让晚到的旧价改写历史。
        if minute != current:
            return result
        points = points[:-1]
    result.update(points=points + [[minute, q.last]], quote_ts=q.ts,
                  prev=series.get("prev") or q.prev, source=series.get("source") or "共享行情快照")
    return result


class _Sampler:
    """只在采样线程使用。每分钟每个代码按报价时间取最后一条，整分钟批量落库。"""

    def __init__(self):
        self.pending = {}
        self.seen = {}
        self.version = None

    def capture(self, now, published):
        frame, version, stamp = published
        if not frame or version == self.version:
            return
        day = now.date()
        if day.weekday() >= 5 or clock.cached_calendar_day(day)[0] is False:
            return
        start, end = clock.day_bounds(day)
        if not start <= stamp < end:
            return
        key = _day(day.isoformat())
        latest = min(stamp, int(now.timestamp())) + 5
        for code, q in frame.items():
            # 腾讯报价时间是交易日内的真实时刻。午休及盘后重发的旧价仍只归原分钟。
            if (not _code(code) or q.code != code or not _price(q.last) or not _price(q.prev)
                    or type(q.ts) is not int or not start <= q.ts < end or q.ts > latest):
                continue
            m, second = divmod(q.ts - start, 60)
            if m not in _VALID:
                continue
            sample = (q.ts, q.last, q.prev)
            if self.seen.get(code) == sample:
                continue
            self.seen[code] = sample
            # 慢到一帧的上分钟末笔仍可修正该分钟，不与下一分钟的报价比较。
            bucket = self.pending.setdefault((key, m), {})
            number = int(code)
            if number not in bucket or second >= bucket[number][0]:
                bucket[number] = (second, q.last, q.prev)
        self.version = version

    def flush(self, now, *, final=False):
        current = _day(now.date().isoformat()), clock.minute(now)
        ready = sorted(k for k in self.pending if final or k < current)
        if not ready:
            return
        with _writer() as db:
            for day, m in ready:
                db.execute("INSERT OR IGNORE INTO full_days VALUES(?)", (day,))
                rows = self.pending[day, m]
                db.executemany(_UPSERT, ((day, m, c, *rows[c]) for c in sorted(rows)))
        for k in ready:
            self.pending.pop(k)


def _prune(agents):
    """全市场保留七个采样日。更早保留持仓日、成交及前后各一日分时和清仓后观察价。"""
    if not DB.is_file() or not agents:
        return
    with closing(store.connect(DB, read_only=True)) as db:
        expired = [r[0] for r in db.execute(
            "SELECT day FROM full_days ORDER BY day DESC LIMIT -1 OFFSET ?", (KEEP_DAYS,))]
    if not expired:
        return
    paths = {a.db_path for a in agents}
    paths.update((DB.parent.parent / "agents").glob("*/paper.sqlite3"))
    # 独立模拟也需要回看从买入到清仓之间的分钟价，只读取成交，不写入账本。
    greedy = DB.parent.parent / "greedy.sqlite3"
    if greedy.is_file():
        paths.add(greedy)
    for day in expired:
        held, observe = set(), set()
        stamp = str(day)
        target = date(int(stamp[:4]), int(stamp[4:6]), int(stamp[6:]))
        start, end = clock.day_bounds(target)
        for path in paths:
            with closing(store.connect(path, read_only=True)) as db:
                db.execute("BEGIN")
                held.update(int(code) for code, in db.execute(
                    "SELECT DISTINCT code FROM fills WHERE ts>=? AND ts<?", (start, end)))
                columns = {r[1] for r in db.execute("PRAGMA table_info(fills)")}
                if columns == {"code", "ts"}:  # 旧式仅有成交时刻和代码的清单
                    continue
                # 按过期日收盘重算，不能用当前持仓代替历史持仓。
                balances = dict(db.execute("""
                    SELECT code, SUM(CASE side WHEN '买入' THEN qty WHEN '卖出' THEN -qty END)
                    FROM fills WHERE ts<? GROUP BY code""", (end,)))
                held.update(int(code) for code, qty in balances.items() if qty > 0)
                if path == greedy:
                    continue  # 独立模拟没有个体日结表记录，只保留持有和成交日。
                dates = [r[0] for r in db.execute(
                    "SELECT day FROM days WHERE day<=? ORDER BY day DESC LIMIT 6", (target.isoformat(),))]
                # 按账本中的相邻结算日定位，不用自然日推算周末与节假日。
                prior = next((d for d in dates if d < target.isoformat()), None)
                following = db.execute("SELECT min(day) FROM days WHERE day>?",
                                       (target.isoformat(),)).fetchone()[0]
                for adjacent in (prior, following):
                    if adjacent:
                        bounds = clock.day_bounds(date.fromisoformat(adjacent))
                        held.update(int(c) for c, in db.execute(
                            "SELECT DISTINCT code FROM fills WHERE ts>=? AND ts<?", bounds))
                if len(dates) < 2 or dates[0] != target.isoformat():
                    continue
                # 倒推到五个交易日前。仅卖出后余额确为零才算清仓，同日重开也能识别。
                watch = set(dates[1::2])
                since, _ = clock.day_bounds(date.fromisoformat(dates[-1]))
                for code, traded, side, qty in db.execute(
                        "SELECT code,day,side,qty FROM fills WHERE ts>=? AND ts<? ORDER BY id DESC",
                        (since, end)):
                    if side == "卖出" and balances[code] == 0 and traded in watch:
                        observe.add(int(code))
                    balances[code] += qty if side == "卖出" else -qty
        # 只有所有账本均成功读取后才会进入分时库写事务。全日保留优先于仅收盘保留。
        with _writer() as db:
            db.execute("CREATE TEMP TABLE keep(code INTEGER PRIMARY KEY, whole INTEGER)")
            db.executemany("INSERT INTO keep VALUES(?,?)", ((c, int(c in held)) for c in held | observe))
            db.execute("""DELETE FROM samples WHERE day=?
                          AND code NOT IN (SELECT code FROM keep WHERE whole=1)
                          AND (m<>900 OR code NOT IN (SELECT code FROM keep))""", (day,))
            db.execute("DELETE FROM full_days WHERE day=?", (day,))


def keeper(shutdown, cache, agents) -> None:
    """后台轮询已发布的共享帧。无行情请求、无交易写入，失败只影响本地分时。"""
    sampler = _Sampler()
    saved = None
    cleaned = None
    while standby.working(shutdown, "archive"):
        now = clock.clock()
        try:
            sampler.capture(now, cache.published_frame())
            sampler.flush(now)
            if clock.minute(now) >= 910 and cleaned != now.date():
                _prune(agents)
                cleaned = now.date()
        except Exception:
            log.exception("分时采样或归档失败，稍后重试")
            if shutdown.wait(10):
                break
        book = getattr(cache, "opening", None)
        if book and book is not saved:
            try:
                opening.save(book)
                saved = book
            except OSError:
                log.warning("开盘撮合快照保存失败，保留内存快照", exc_info=True)
        if shutdown.wait(3):
            break
    try:
        sampler.flush(clock.clock(), final=True)
        book = getattr(cache, "opening", None)
        if book and book is not saved:
            opening.save(book)
    except Exception:
        log.exception("退出时保存分时失败")
