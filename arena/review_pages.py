"""按需读取已完成的收盘复盘；日常巡检及交易端不使用此模块。"""
from __future__ import annotations

import logging
import sqlite3
import time
from collections import OrderedDict
from concurrent.futures import Future
from threading import Lock

from . import review_detail, strategy_report, weekly
from .config import INITIAL_CENTS


def _index(agents):
    # 一次只读一份账本。只取日期、权益和标题，不展开整篇笔记。
    result = []
    for a in agents:
        item = dict(id=a.spec.id, name=a.spec.name, days=[], unavailable=False)
        try:
            with a.report_pool.transaction(a.db_path) as db:
                rows = db.execute("""
                    WITH dates AS (
                      SELECT day FROM days UNION SELECT day FROM reviews WHERE agent_id=?
                    ), changes AS (
                      SELECT dates.day, d.equity - LAG(d.equity, 1, ?) OVER (ORDER BY dates.day) pnl
                      FROM dates LEFT JOIN days d ON d.day=dates.day
                    )
                    SELECT r.day, c.pnl, substr(r.report,1,120) FROM reviews r JOIN changes c ON c.day=r.day
                    WHERE r.agent_id=? ORDER BY r.day DESC
                """, (a.spec.id, INITIAL_CENTS, a.spec.id))
                for day, pnl, header in rows:
                    item["days"].append((day, pnl))
                    name = weekly.historical_name(header, day, a.spec.name)
                    if name != a.spec.name:
                        item.setdefault("names", {})[day] = name
        except (OSError, sqlite3.Error):
            logging.exception("review dates unavailable for %s", a.spec.id)
            item["unavailable"] = True
        result.append(item)
    return dict(agents=result)


class ReviewPages:
    """每个服务实例独立，合并同一篇的并发请求。只缓存成功核实的复盘。"""
    def __init__(self, master):
        self.master = master
        self._lock = Lock()
        self._cache = OrderedDict()
        self._pending = {}

    def index(self):
        agents = tuple(self.master.agents)
        # 调参在复盘提交后发布，个体重建和新报告都应使旧目录失效。
        key = tuple((a.spec.id, id(a), id(getattr(getattr(a, 'strategy', None), 'params', None)))
                    for a in agents)
        return self._get(('dates', key), 15, lambda: _index(agents))

    def weekly(self, week=""):
        week = weekly.monday(week)
        return self._get(('weekly', week), 30, lambda: weekly.read(self.master, week))

    def detail(self, agent_id, day):
        agent = next((a for a in self.master.agents if a.spec.id == agent_id), None)
        if not agent:
            raise KeyError(agent_id)
        page = self._get(('day', id(agent), agent_id, day), 300,
                         lambda: review_detail.read(self.master, agent_id, day))
        name = weekly.historical_name(page.get("report"), day, agent.spec.name)
        return dict(page, name=name, goal=self._goal(agent, day) if page.get('verified') else None)

    def _goal(self, agent, day):
        try:
            result = self._get(('goal', id(agent), agent.spec.id, day), 900,
                               lambda: dict(goal=strategy_report.read(agent, day)))
            return result['goal']
        except (OSError, sqlite3.Error, ValueError, ArithmeticError, TypeError, KeyError):
            logging.exception("strategy goal unavailable for %s on %s", agent.spec.id, day)
            return None

    def goals(self):
        # 只按已复盘日展示。当天尚未收盘时，卡片明确标注上次的统计截止日。
        agents = {a.spec.id: a for a in self.master.agents}
        result = {}
        for row in self.index()['agents']:
            agent = agents.get(row['id'])
            if not agent or not row['days'] or row['days'][0][1] is None:
                continue
            goal = self._goal(agent, row['days'][0][0])
            if goal:
                result[row['id']] = {k: v for k, v in goal.items() if k != 'samples'}
        return dict(goals=result)

    def _get(self, key, ttl, load):
        with self._lock:
            hit = self._cache.get(key)
            if hit and time.monotonic() < hit[0]:
                self._cache.move_to_end(key)
                return hit[1]
            future = self._pending.get(key)
            first = future is None
            if first:
                future = self._pending[key] = Future()
        if not first:
            return future.result(timeout=12)
        try:
            result = load()
            if 'goal' in result and (not result['goal'] or result['goal'].get('missing')):
                ttl = 60  # 分时库稍后可能补齐 15:00 的实测价
            if result.get('verified', True) and not any(a['unavailable'] for a in result.get('agents', ())):
                with self._lock:
                    self._cache[key] = (time.monotonic()+ttl, result)
                    self._cache.move_to_end(key)
                    while len(self._cache) > 48:
                        self._cache.popitem(last=False)
            future.set_result(result)
            return result
        except Exception as exc:
            future.set_exception(exc)
            raise
        finally:
            with self._lock:
                self._pending.pop(key, None)
