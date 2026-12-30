"""早盘只用连续交易前已收到且能核对的开盘撮合结果。独立存放，不写交易账本。"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, asdict
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import clock
from .config import QUANT_DIR, is_main_board

log = logging.getLogger("opening")
DIRECTORY = QUANT_DIR / "opening"


@dataclass(frozen=True)
class Print:
    ts: int
    seen: int
    prev: int
    price: int
    volume: int
    amount: int

    def valid(self, start):
        if not all(type(v) is int and v > 0 for v in
                   (self.ts, self.seen, self.prev, self.price, self.volume, self.amount)):
            return False
        # 只认当日 09:25 之后、09:30 以前已收到的撮合价量。未成交的虚拟报价不参与。
        if not (start + 565*60 <= self.ts <= self.seen < start + 570*60):
            return False
        if not self.prev * 895 <= self.price * 1000 <= self.prev * 1105:
            return False
        # 快照成交额按万元显示，有取整误差。集合成交只有一个价格。
        expected = self.price * self.volume
        return abs(self.amount * 1000 - expected) <= max(100_000, expected // 1000)

    def confirms(self, q):
        return (q is not None and q.kind == "stock" and q.prev == self.prev
                and q.opening == self.price and q.volume >= self.volume
                and q.amount + 100 >= self.amount)


@dataclass(frozen=True)
class Book:
    day: str
    rows: dict[str, Print]

    @classmethod
    def collect(cls, previous, quotes, seen):
        now = datetime.fromtimestamp(seen, clock.CN)
        day = now.date().isoformat()
        start, _ = clock.day_bounds(now.date())
        if not 565 <= clock.minute(now) < 570:
            return previous
        old = previous.rows if previous and previous.day == day else {}
        rows = old.copy()
        for code, q in quotes.items():
            if (q.kind != "stock" or not is_main_board(code) or q.code != code or
                    q.last != q.opening or q.low not in (0, q.last) or q.high not in (0, q.last)):
                continue
            item = Print(q.ts, seen, q.prev, q.last, q.volume, q.amount)
            if not item.valid(start):
                continue
            prior = old.get(code)
            if prior is None or (item.ts > prior.ts and item.volume >= prior.volume
                                 and item.price == prior.price and item.prev == prior.prev):
                rows[code] = item
        if not rows or rows == old:
            return previous
        return cls(day, rows)


def load(now, directory=DIRECTORY):
    day = now.date().isoformat()
    if clock.minute(now) < 565:
        return None
    try:
        raw = json.loads((directory / (day + ".json")).read_bytes())
        if raw["day"] != day or raw["version"] != 1:
            return None
        start, _ = clock.day_bounds(now.date())
        rows = {}
        for code, obj in raw["rows"].items():
            item = Print(**obj)
            if (len(code) == 6 and code.isascii() and code.isdigit() and is_main_board(code)
                    and item.valid(start) and item.seen <= now.timestamp()):
                rows[code] = item
        return Book(day, rows) if rows else None
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        log.warning("开盘撮合缓存无效，本日不补推竞价")
        return None


def save(book, directory: Path = DIRECTORY):
    """由现有采样线程异步落盘。跨日不复用，保留最近七个有快照的交易日。"""
    directory.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=directory, suffix=".tmp", delete=False) as f:
        temp = Path(f.name)
        f.write(json.dumps(dict(version=1, day=book.day, rows={
            c: asdict(row) for c, row in book.rows.items()}), separators=(",", ":")).encode())
    try:
        temp.replace(directory / (book.day + ".json"))
    finally:
        temp.unlink(missing_ok=True)
    files = sorted(directory.glob("????-??-??.json"), reverse=True)
    for path in files[7:]:
        if path.stem.replace("-", "").isdigit() and path.is_file() and not path.is_symlink():
            path.unlink()
