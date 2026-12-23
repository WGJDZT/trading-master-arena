"""只读指标以已生成复盘的交易日为界，计算在独立的页面请求中完成。"""
from __future__ import annotations

import logging
import sqlite3
import zlib
from contextlib import ExitStack

from . import minute_archive as archive, store, strategy_goals


def read(agent, day):
    with agent.report_pool.transaction(agent.db_path) as db:
        days = [r[0] for r in db.execute(
            "SELECT day FROM days WHERE day<=? ORDER BY day", (day,))]
        if not days or days[-1] != day:
            return None
        fills = list(db.execute("""
            SELECT id,day,code,name,side,price,qty,amount,fee,stamp,impact,reason
              FROM fills WHERE day<=? ORDER BY id""", (day,)))
    # 在释放个体账本后才取收盘价。集中查分钟库主键，不读取早盘更新的日 K，
    # 也不以最后一个盘中价填补缺失的 15:00。整批查询始终取同一份已提交数据。
    with ExitStack() as stack:
        conn = None
        unavailable = False

        def prices(code, date):
            nonlocal conn, unavailable
            if unavailable or not archive._code(code):
                return None
            try:
                if conn is None:
                    if not archive.DB.is_file():
                        unavailable = True
                        return None
                    conn = store.connect(archive.DB, read_only=True)
                    stack.callback(conn.close)
                    conn.execute("PRAGMA busy_timeout=50")
                    conn.execute("BEGIN")
                key = (archive._day(date), int(code))
                _, prev, series = archive._history(conn, *key)
                close = series.get(900)
                if not archive._price(close) or not archive._price(prev):
                    local = conn.execute(
                        "SELECT price,prev FROM samples WHERE day=? AND m=900 AND code=?", key
                    ).fetchone()
                    if local:
                        close = close or local[0]
                        prev = prev or local[1]
                if archive._price(prev) and archive._price(close):
                    return prev, close
            except (sqlite3.Error, OSError):
                unavailable = True
                logging.exception("closing prices unavailable")
            except (ValueError, TypeError, zlib.error):
                logging.warning("invalid minute record for %s on %s", code, date)
            return None

        key = agent.spec.id
        if key == "qpair" and getattr(agent.spec, "params", {}).get("engine") == "pair_trading":
            key = "pair_trading"
        return strategy_goals.evaluate(key, fills, days, prices)
