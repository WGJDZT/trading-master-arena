"""贪心模拟的本机观察记录。复用已完成的排序，独立于交易和账本。"""
import gzip
import json
import logging
from queue import Full, Queue
from threading import Thread

log = logging.getLogger("greedy.samples")
FIELDS = ("code", "agent_id", "last_m", "last", "strength", "rank", "score", "trades",
          "raw_rate_bp", "rate_bp", "upside_bp", "downside_bp", "expected_bp",
          "expected_days", "daily_bp")


class Samples:
    def __init__(self, directory):
        self.directory = directory
        self.last = None
        self.queue = Queue(maxsize=8)
        self.thread = None

    def offer(self, view, ranked):
        """每分钟第一帧、首选变化或新成交时留样。队列繁忙时跳过，采样不等待磁盘。"""
        try:
            top = (ranked[0]["code"], ranked[0]["agent_id"]) if ranked else None
            latest = view["fills"][0] if view["fills"] else None
            seq = latest["id"] if latest else None
            key = (view["ts"] // 60, top, seq)
            if self.last == key:
                return
            if self.thread is None:
                writer = Thread(target=self._write, name="greedy-samples", daemon=True)
                writer.start()
                self.thread = writer
            fill = latest if latest and (self.last is None or self.last[2] != seq) else None
            # 模拟线程整份替换这两个快照，不就地修改旧对象。
            self.queue.put_nowait((view, ranked, fill))
            self.last = key
        except Full:
            if self.last != key:
                self.last = key
                log.warning("greedy sample queue full")
        except Exception:
            log.exception("greedy sample skipped")

    def _write(self):
        while True:
            task = self.queue.get()
            if task is None:
                return
            try:
                view, ranked, fill = task
                record = {k: view[k] for k in ("day", "ts", "quote_ts", "status", "temperature")}
                record["version"] = "1.29"
                record["ranked"] = [{k: row.get(k) for k in FIELDS} for row in ranked]
                if fill and fill["day"] == view["day"]:
                    record["fill"] = {k: fill[k] for k in ("id", "ts", "code", "side", "price")}
                line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
                data = gzip.compress(line.encode("utf-8"), compresslevel=1)
                self.directory.mkdir(parents=True, exist_ok=True)
                with (self.directory / (view["day"] + ".jsonl.gz")).open("ab") as f:
                    f.write(data)
            except Exception:
                log.exception("greedy sample write failed")

    def close(self):
        if self.thread is not None:
            try:
                self.queue.put(None, timeout=1)
                self.thread.join(timeout=2)
            except Full:
                log.warning("greedy sample writer busy on shutdown")
