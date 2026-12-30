"""北京时间开机窗口。待机只应答本机入口，后台工作按需唤醒。"""
from __future__ import annotations

from datetime import timedelta
import logging
from pathlib import Path
import threading
import time

from . import clock
from .config import CLOSE_SETTLE, DATA, HOST, REVIEW_MINUTE

START, END = 9 * 60, 15 * 60
IDLE_SECONDS = 30 * 60
PENDING = DATA / "pending-close.txt"


def automatic(now):
    return now.weekday() < 5 and START <= clock.minute(now) < END


def next_start(now):
    start = now.replace(hour=9, minute=0, second=0, microsecond=0)
    while start <= now or start.weekday() >= 5:
        start += timedelta(days=1)
    return start


def trusted(headers, port):
    host = headers.get("Host", "")
    return (host in {f"{HOST}:{port}", f"localhost:{port}"}
            and headers.get("Origin") == "http://" + host
            and headers.get("X-Arena-Power") == "manual"
            and headers.get("Content-Type", "").split(";")[0].strip() == "application/json")


def working(stop, task="regular"):
    """停机仍唤醒所有等待者。离线回放使用普通 Event，按原逻辑执行。"""
    if isinstance(stop, Schedule):
        return stop.turn(task)
    return not stop.is_set()


def rest(stop, seconds):
    """人工唤醒时打断上一轮的定时等待，不必再等满一个交易周期。"""
    if not isinstance(stop, Schedule):
        return stop.wait(seconds)
    with stop.lock:
        # 本轮执行期间已跨时段时，直接返回主循环重查是否有工作。
        started = getattr(stop.worker, "started", None)
        stop.lock.wait_for(lambda: stop.is_set() or started != (stop.mode, stop.slot), seconds)
        return stop.is_set()


def close_jobs(minute):
    # 收盘行情、最后一个曲线点和日结。随后仅在归档、复盘、自检时放行相应线程。
    if END <= minute <= CLOSE_SETTLE:
        return ("agent", "greedy", "archive", "guard")
    if 910 <= minute < 912:
        return ("archive", "history")
    if minute >= REVIEW_MINUTE:
        return ("agent", "guard", "backup", "archive", "history")
    return ()


class Schedule(threading.Event):
    """主循环维护一个共享时钟。休眠的工作线程等待条件通知，不各自轮询时间。"""

    def __init__(self, *, marker: Path = PENDING, manual=False):
        super().__init__()
        self.lock = threading.Condition()
        self.marker = marker
        self.pending = ""
        try:
            self.pending = marker.read_text(encoding="ascii").strip()
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            logging.warning("无法读取收盘进度", exc_info=True)
        self.mode = ""
        self.deadline = 0
        self.resumed = 0.0
        self.jobs = ()
        self.slot = None
        self.worker = threading.local()
        self.refresh("wake" if manual else "")

    def _remember(self, day):
        self.pending = day
        try:
            if day:
                temp = self.marker.with_suffix(".tmp")
                temp.write_text(day, encoding="ascii")
                temp.replace(self.marker)
            else:
                self.marker.unlink(missing_ok=True)
        except OSError:
            logging.warning("无法保存收盘进度，继续使用内存状态", exc_info=True)

    def refresh(self, action="", diag=None):
        with self.lock:
            now = clock.clock()
            day, minute = now.date().isoformat(), clock.minute(now)
            stamp = int(now.timestamp())
            self.last_tick = stamp
            if automatic(now):
                mode = "auto"
                self.deadline = 0
                if self.pending != day:
                    self._remember(day)
            else:
                # 只有明确唤醒才可从待机启动。过期页面迟到的操作通知不能续开。
                if action == "wake" or (action == "activity" and self.deadline > stamp):
                    self.deadline = min(stamp + IDLE_SECONDS, int(next_start(now).timestamp()))
                if action == "sleep" or not 0 < self.deadline - stamp <= IDLE_SECONDS:
                    self.deadline = 0
                mode = "manual" if self.deadline else "standby"

            if self.pending == day and minute >= END:
                backup = (diag or {}).get("ledger_backup") or {}
                audit = (diag or {}).get("ledger_check") or {}
                if (clock.cached_calendar_day(now.date())[0] is False or
                        (backup.get("state") == "ready" and backup.get("day") == day
                         and audit.get("ts", 0) >= clock.day_bounds(now.date())[0] + REVIEW_MINUTE * 60)):
                    self._remember("")
            jobs = close_jobs(minute) if self.pending == day else ()
            # 复盘有失败可按分钟重试。成功的个体不重复处理。
            slot = (day, minute) if jobs else None
            if (mode, jobs, slot) != (self.mode, self.jobs, self.slot):
                if mode != self.mode:
                    logging.info("runtime mode=%s", mode)
                    if mode != "standby" and self.mode in ("", "standby"):
                        self.resumed = time.monotonic()
                self.mode, self.jobs, self.slot = mode, jobs, slot
                self.lock.notify_all()
            return mode

    def turn(self, task):
        with self.lock:
            while not self.is_set():
                # 从系统睡眠中恢复时，工作线程可能先于主循环唤醒。
                if abs(int(clock.clock().timestamp()) - self.last_tick) > 1:
                    self.refresh()
                self.worker.started = (self.mode, self.slot)
                if self.mode != "standby":
                    return True
                if task in self.jobs:
                    if self.slot[1] == END or (self.slot[1] == CLOSE_SETTLE and task == "archive"):
                        return True
                    if getattr(self.worker, "slot", None) != self.slot:
                        self.worker.slot = self.slot
                        return True
                self.lock.wait()
            return False

    def set(self):
        with self.lock:
            super().set()
            self.lock.notify_all()

    def wait_for_wake(self):
        # 待机页持有一次长轮询，双击启动器后立即返回，空闲时不重复读取看板。
        with self.lock:
            self.lock.wait_for(lambda: self.mode != "standby" or self.is_set(), timeout=25)

    def status(self):
        with self.lock:
            now = clock.clock()
            return dict(mode=self.mode, until=self.deadline, now=int(now.timestamp()),
                        next_start=int(next_start(now).timestamp()), closing=bool(self.jobs),
                        idle_seconds=IDLE_SECONDS)
