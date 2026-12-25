"""贪心算法的只读交易回顾。金额沿用账本的分，价格为厘，预期收益为基点。"""
from __future__ import annotations

from contextlib import closing
from datetime import date
from functools import lru_cache
import gzip
import json
import math
import zlib

from . import config, greedy_book, reporting, store
from .greedy_samples import FIELDS


_last_book = None


def _stamp(path):
    try:
        s = path.stat()
        return s.st_ino, s.st_size, s.st_mtime_ns
    except OSError:
        return None


def _book(path):
    """核验、读取共用一份 WAL 快照。读取观察文件前就释放账本，缓存不保存连接。"""
    global _last_book
    with closing(store.connect(path, read_only=True)) as db:
        db.execute("PRAGMA busy_timeout=100")
        db.execute("BEGIN")
        revision = (_stamp(path), _stamp(path.with_name(path.name + "-wal")))
        # 盯市或盘中重启后，同一成交序号也可能有新的峰值、回撤或持仓快照。
        state = tuple(db.execute("SELECT v FROM meta WHERE k IN ('account','greedy') ORDER BY k"))
        key = path, revision, state, db.execute("SELECT MAX(id) FROM fills").fetchone()[0]
        saved = _last_book
        if saved and saved[0] == key:
            return saved[1]
        account, info, recent, _, _ = greedy_book.restore(db, initialize=False)
        fills = (recent[::-1] if account.seq == len(recent) else
                 [dict(r) for r in db.execute("SELECT * FROM fills ORDER BY id")])
        result = account, (info["entry"] or {}).get("pick"), fills
        _last_book = key, result
        return result


def _number(value):
    if type(value) is int:
        return value if abs(value) < 2 ** 53 else None
    return value if type(value) is float and math.isfinite(value) else None


def _candidate(row):
    if not isinstance(row, dict) or not all(isinstance(row.get(k), str) and row[k]
                                            for k in ("code", "agent_id")):
        return None
    return dict(code=row["code"], agent_id=row["agent_id"],
                **{k: _number(row.get(k)) for k in FIELDS if k not in ("code", "agent_id")})


@lru_cache(maxsize=2048)
def _scan(path, identity, stamp):
    """留样按分钟、首选变化和成交异步追加。只解析带成交的行，坏样本不影响账本。"""
    day, seq, ts, code, price = identity
    if not stamp or path.is_symlink():
        return None
    try:
        with gzip.open(path, "rb") as lines:
            for line in lines:
                if b'"fill"' not in line:
                    continue
                try:
                    frame = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if (not isinstance(frame, dict) or frame.get("day") != day or frame.get("ts") != ts
                        or frame.get("status", "已买入") != "已买入"):
                    continue
                # 重启后第一帧可能重复携带早前的成交，不能把后来的行情当作当时的决策。
                fill = frame.get("fill")
                ranked = frame.get("ranked")
                if (not isinstance(fill, dict) or fill.get("id") != seq or fill.get("ts") != ts
                        or fill.get("code") != code or fill.get("price") != price
                        or fill.get("side") != "买入" or not isinstance(ranked, list) or not ranked):
                    continue
                best = _candidate(ranked[0])
                if best and best["code"] == code:
                    others = [_candidate(row) for row in ranked[1:3]]
                    return best, _number(frame.get("temperature")), len(ranked), [r for r in others if r]
    except (OSError, EOFError, zlib.error):
        pass
    return None


@lru_cache(maxsize=2048)
def _decision(directory, identity):
    day = date.fromisoformat(identity[0]).isoformat()
    path = directory / (day + ".jsonl.gz")
    result = _scan(path, identity, _stamp(path))
    if result is None:
        # lru_cache 不缓存异常。未收齐的留样只有文件变化后才会重新解压。
        raise LookupError
    return result


def _named(row):
    if row is None:
        return None
    agent = next((a.name for a in config.DEFAULT_AGENTS if a.id == row["agent_id"]), None)
    return dict(row, name=row.get("name") or config.STOCK_POOL.get(row["code"]),
                agent=row.get("agent") or agent)


@lru_cache(maxsize=2048)
def _days(root, first, last):
    # 与拟合预计持有天数的口径一致。只缓存已平仓轮次，按各账本所在日历目录隔离。
    return reporting._payoff_days(first, last, {}) or None


def read():
    """按成交顺序返回完整流水。没有精确的开仓留样时仅使用该笔仍在账上的入场信息。"""
    root = config.DATA
    path = root / "greedy.sqlite3"
    if not path.is_file():
        return dict(seq=0, fills=[], entries={}, peak=None, max_dd_bp=None)
    account, current, fills = _book(path)
    entries = {}
    for i in range(0, len(fills), 2):
        buy = fills[i]
        sell = fills[i + 1] if i + 1 < len(fills) else None
        days = _days(root, buy["day"], sell["day"]) if sell else None
        identity = tuple(buy[k] for k in ("day", "id", "ts", "code", "price"))
        try:
            pick, temperature, eligible, alternatives = _decision(root / "greedy_samples", identity)
        except (LookupError, ValueError):
            pick = _candidate(current) if not sell else None
            if pick:
                pick.update({key: current.get(key) for key in ("agent", "reason", "wins", "adjusted_bp")})
            temperature = _number(current.get("temperature")) if pick else None
            eligible, alternatives = None, []
        if pick:
            agent = buy["reason"].partition(" · ")[0] if " · " in (buy["reason"] or "") else None
            pick = dict(pick, name=buy["name"], agent=pick.get("agent") or agent)
        entries[str(buy["id"])] = dict(pick=_named(pick), temperature=temperature, eligible=eligible,
                                       alternatives=[_named(r) for r in alternatives], days=days)
    return dict(seq=account.seq, fills=[dict(f) for f in fills], entries=entries,
                peak=account.peak, max_dd_bp=account.max_drawdown_bp)
