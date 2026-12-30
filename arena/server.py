"""股市基咪斗上位机本地服务。只读交易数据，允许从本机页面唤起独立盯盘窗口。

本机入口可以唤醒或结束非交易时段的手动会话。不能单独启停个体，
交易仍由交易日历和原策略决定。盯盘窗口没有交易权限。
"""
from __future__ import annotations

import gzip
from collections import deque
from threading import Lock
import hashlib
import json
import logging
import shutil
import sqlite3
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

GZIP_MIN = 1024          # 小于此体积压缩不划算


def etag_for(data: bytes) -> str:
    """内容指纹：同一份数据每次刷新都给同一个 ETag，供 304 协商。"""
    return '"' + hashlib.blake2s(data, digest_size=8).hexdigest() + '"'


def compressed(data: bytes, accept: str) -> tuple[bytes, bool]:
    """客户端声明支持 gzip 且体积划算时压缩；mtime=0 保证输出确定。"""
    if len(data) >= GZIP_MIN and "gzip" in (accept or "").lower():
        return gzip.compress(data, compresslevel=2, mtime=0), True
    return data, False


# ETag 指纹必须排除「每秒都在变但与行情/账本无关」的元数据，否则 304 永不命中。
# 心跳/成交/复盘的 ts 是有意义的业务时间，不在排除之列。
VOLATILE_KEYS = frozenset({"now", "uptime", "quote_ts", "updated",
                           "quote_fails", "cost", "rounds", "last_restart"})


def stable_json(obj) -> bytes:
    def strip(x):
        if isinstance(x, dict):
            return {k: (v if k == 'curve' else strip(v)) for k, v in x.items() if k not in VOLATILE_KEYS}
        if isinstance(x, list):
            return [strip(v) for v in x]
        return x
    return json.dumps(strip(obj), ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")

from . import standby, trade_points, watch_launch
from .watch_board import WatchBoard
from .dashboard import Dashboard
from .launch_state import LaunchState
from .review_pages import ReviewPages
from .config import HOST, PORT, WEB
from .master import Master, VERSION

FILES = {"/": ("index.html", "text/html; charset=utf-8"),
         "/watch.js": ("watch.js", "application/javascript; charset=utf-8"),
         "/watch.css": ("watch.css", "text/css; charset=utf-8"),
         "/app.css": ("app.css", "text/css; charset=utf-8"),
         "/app.js": ("app.js", "application/javascript; charset=utf-8"),
         "/trade-points.js": ("trade-points.js", "application/javascript; charset=utf-8"),
         "/trade-points.css": ("trade-points.css", "text/css; charset=utf-8"),
         "/insights.js": ("insights.js", "application/javascript; charset=utf-8"),
         "/insights.css": ("insights.css", "text/css; charset=utf-8"),
         "/reviews.js": ("reviews.js", "application/javascript; charset=utf-8"),
         "/reviews.css": ("reviews.css", "text/css; charset=utf-8"),
         "/weekly.js": ("weekly.js", "application/javascript; charset=utf-8"),
         "/weekly.css": ("weekly.css", "text/css; charset=utf-8"),
         "/candidate.js": ("candidate.js", "application/javascript; charset=utf-8"),
         "/candidate.css": ("candidate.css", "text/css; charset=utf-8"),
         "/replays.css": ("replays.css", "text/css; charset=utf-8"),
         "/replays.js": ("replays.js", "application/javascript; charset=utf-8")}


def encode_dashboard(obj):
    """只在内容发布时序列化一次。个体的成本和服务启动时间也参与指纹。"""
    body = json.dumps(obj, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")
    data, zipped = compressed(body, "gzip")
    return body, data if zipped else b"", etag_for(body)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 32       # 开盘前集中巡检时别把连接挡在 backlog 外

    def __init__(self, master: Master, port: int = PORT):
        self.master = master
        self.schedule = getattr(master, "schedule", None)
        self.launch = LaunchState()
        self.watch = WatchBoard(master)
        self.review_pages = ReviewPages(master)
        self.timings = deque(maxlen=256)
        self.timings_lock = Lock()
        super().__init__((HOST, port), Handler)
        trade_points.set_read_reuse(True)
        if hasattr(master, "set_read_reuse"):
            master.set_read_reuse(True)
        self.dashboard = Dashboard(master, encode_dashboard) if isinstance(master, Master) else None

    def server_close(self):
        try:
            super().server_close()
        finally:
            if self.dashboard is not None:
                self.dashboard.close()
            trade_points.set_read_reuse(False)
            if hasattr(self.master, "set_read_reuse"):
                self.master.set_read_reuse(False)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    def log_message(self, *args):
        pass

    def handle(self):
        try:
            super().handle()
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            # HTTP/1.1 等待下一次请求时客户端可能已关页。
            self.close_connection = True

    def setup(self):
        super().setup()
        # 半开/慢客户端不设超时会永久占住一条 daemon 线程，
        # 长跑数日后堆积可让巡检连接被立刻中止（端口仍在 LISTENING）。
        try:
            self.connection.settimeout(15)
        except OSError:
            pass

    def reply(self, data: bytes, mime: str = "application/json; charset=utf-8",
              status: int = 200, extra: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        if status != 304:
            self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if status != 304 and data:
            self.wfile.write(data)

    def payload(self, data: bytes, mime: str, conditional: bool = True,
                status: int = 200, tag: str | None = None):
        """gzip 协商 + ETag 条件请求：数据没变时只回 304 空体。

        4 秒一次巡检里多数请求内容完全相同（曲线/心跳每分钟才更新一次），
        304 让网络、JSON 解析与 DOM 补丁全部跳过，是「不闪」的第二重保障。
        """
        tag = tag or etag_for(data)
        if conditional and self.headers.get("If-None-Match") == tag:
            return self.reply(b"", mime, 304, {"ETag": tag})
        body, zipped = compressed(data, self.headers.get("Accept-Encoding", ""))
        extra = {"ETag": tag}
        if zipped:
            extra.update({"Content-Encoding": "gzip", "Vary": "Accept-Encoding"})
        return self.reply(body, mime, status, extra)

    def _json(self, obj, status: int = 200):
        tag = etag_for(stable_json(obj))
        if status == 200 and self.headers.get("If-None-Match") == tag:
            return self.reply(b"", status=304, extra={"ETag": tag})
        return self.payload(json.dumps(obj, ensure_ascii=False, allow_nan=False,
                                       separators=(",", ":")).encode("utf-8"),
                            "application/json; charset=utf-8", status=status, tag=tag)

    def _dashboard(self, agent_id="", tab="overview"):
        cache = self.server.dashboard
        if cache is None:
            master = self.server.master
            return self._json(master.agent_detail(agent_id, tab) if agent_id else master.overview())
        try:
            view, sync = cache.get(agent_id, tab)
        except KeyError:
            return self._json(dict(error="not_found"), 404)
        if view is None:
            return self.reply(b'{"error":"snapshot_pending"}', status=503,
                              extra={"X-Arena-Sync": "1", "Retry-After": "1"})
        headers = {"ETag": view.tag, "X-Arena-At": str(view.at), "Vary": "Accept-Encoding"}
        if sync:
            headers["X-Arena-Sync"] = "1"
        if self.headers.get("If-None-Match") == view.tag:
            return self.reply(b"", status=304, extra=headers)
        if view.gzip and "gzip" in self.headers.get("Accept-Encoding", "").lower():
            headers["Content-Encoding"] = "gzip"
            return self.reply(view.gzip, extra=headers)
        return self.reply(view.body, extra=headers)

    def _archive(self, path):
        """仅展开存档时查独立的分钟表。下载时不持有交易账本连接或市场锁。"""
        from . import clock, replays, replay_data
        keep = {day.isoformat(): day for day in replays.workdays(clock.clock().date())}
        if path == "/api/replays":
            videos = {iso: replays.video_end(d) for iso, d in keep.items()}
            wide = {iso: replays.video_end(d, True) for iso, d in keep.items()}
            try:
                tables = replay_data.coverage()
            except (OSError, ValueError, sqlite3.Error):
                logging.exception("minute archive unavailable")
                if not any(videos.values()) and not any(wide.values()):
                    return self._json(dict(error="archive_unavailable"), 503)
                tables = {}
            rows = []
            for iso in keep:
                if videos[iso] or wide[iso] or iso in tables:
                    details = dict(tables.get(iso, {}))
                    if wide[iso]:
                        details["wide_end"] = wide[iso]
                    rows.append(dict(day=iso, video=bool(videos[iso]), table=iso in tables,
                                     end=videos[iso], table_end=details.pop("end", 0), **details))
            return self._json(rows)
        iso, _, ext = path.removeprefix("/api/replays/").rpartition(".")
        if ext == "race" and iso in keep:
            from . import replay_race
            race = replay_race.load(keep[iso])
            if race:
                return self._json(race)
        if ext == "csv" and iso in keep:
            try:
                data = replay_data.export_csv(keep[iso])
            except (OSError, ValueError, sqlite3.Error):
                logging.exception("minute archive unavailable")
                return self._json(dict(error="archive_unavailable"), 503)
            if data:
                return self.reply(data, "text/csv; charset=utf-8",
                                  extra={"Content-Disposition": f'attachment; filename="equity-{iso}.csv"'})
        wide_video = iso.endswith(".wide")
        if wide_video:
            iso = iso[:-5]
        if ext == "mp4" and iso in keep and replays.is_generated(keep[iso], wide_video):
            with replays.path_for(keep[iso], wide_video).open("rb") as stream:
                self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Disposition", f'attachment; filename="equity-{iso}{"-wide" if wide_video else ""}.mp4"')
                self.send_header("Content-Length", str(stream.seek(0, 2)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Cross-Origin-Resource-Policy", "same-origin")
                self.end_headers()
                stream.seek(0)
                shutil.copyfileobj(stream, self.wfile, 128 * 1024)
            return
        return self._json(dict(error="not_found"), 404)

    def _power(self):
        schedule = getattr(self.server, "schedule", None)
        if schedule is None:
            return None
        state = schedule.status()
        master = self.server.master
        # 初次初始化和跨日恢复期间，不把老持仓或空排名当成刚获取的快照。
        if (state["mode"] != "standby" and time.monotonic() - schedule.resumed < 30 and
                (master.last_watch_at < schedule.resumed or
                 any(a.last_cycle_at < schedule.resumed for a in master.agents))):
            state["mode"] = "starting"
        return state

    def _standby(self, path, q, power):
        if path == "/":
            return self.reply((WEB / "standby.html").read_bytes(), "text/html; charset=utf-8",
                              extra={"X-Frame-Options": "DENY"})
        if path == "/health":
            return self._json(dict(service="trading-master", version=VERSION, ok=True,
                                   state=power["mode"], power=power, agents=0, ready=False,
                                   phase="待机" if power["mode"] == "standby" else "启动中",
                                   issues={}, pending=[]))
        if path == "/api/watch":
            agents = [dict(id=a.spec.id, name=a.spec.name) for a in self.server.master.agents]
            key = (q.get("agent") or [""])[0]
            if not any(a["id"] == key for a in agents):
                return self._json(dict(error="invalid_watch"), 400)
            return self._json(dict(mode=power["mode"], agent=key, agents=agents,
                                   phase="待机" if power["mode"] == "standby" else "启动中",
                                   reason="工作日 09:00 自动启动" if power["mode"] == "standby" else "正在连接",
                                   now=power["now"], next_start=power["next_start"], pin=None,
                                   entry=None, exits=[], fills=[], events=[]))
        if path.startswith("/api/"):
            return self._json(dict(error=power["mode"]), 503)
        return self.reply(b"", "text/plain", 404)

    def do_GET(self):
        started = time.monotonic()
        path = ""
        try:
            u = urlsplit(self.path)
            path, q = u.path, parse_qs(u.query)
            if self.headers.get("Transfer-Encoding") or self.headers.get("Content-Length", "0") != "0":
                self.close_connection = True
            power = self._power()
            if path == "/api/launch-state":
                if (power and power["mode"] == "standby" and q.get("wait") == ["1"]
                        and self.headers.get("X-Arena-Idle") == "wait"):
                    self.server.schedule.wait_for_wake()
                    power = self._power()
                state = self.server.launch.status(
                    page=q.get("page") == ["1"], check=self.headers.get("X-Arena-Launcher") == "check")
                if power:
                    state["power"] = power
                return self._json(state)
            if power and power["mode"] in ("standby", "starting"):
                return self._standby(path, q, power)
            if path in FILES:
                name, mime = FILES[path]
                f = WEB / name
                if not f.exists():
                    return self.reply(b"", mime, 404)
                content = f.read_bytes()
                if path == "/":
                    content = self.server.launch.html(content)
                return self.payload(content, mime, conditional=False)
            m = self.server.master
            if path == "/health":
                health = m.health()
                if power:
                    health["power"] = power
                return self._json(health)
            if path == "/api/status":
                return self._json(m.brief_status())
            if path == "/api/watch/settings":
                current = watch_launch.read_json(watch_launch.SETTINGS).get("agent", "")
                return self._json(dict(agent=current,
                                       agents=[dict(id=a.spec.id, name=a.spec.name) for a in m.agents]))
            if path == "/api/watch":
                try:
                    board = self.server.watch.get((q.get("agent") or [""])[0],
                                                  (q.get("pin") or [""])[0])
                except (ValueError, KeyError):
                    return self._json(dict(error="invalid_watch"), 400)
                return self._json(board)
            if path == "/api/replays" or path.startswith("/api/replays/"):
                return self._archive(path)
            if path == "/api/overview":
                return self._dashboard()
            if path in ("/api/greedy-history", "/api/greedy-path"):
                # 仅在展开时读取，交易线程和总览轮询不扫描历史记录。
                try:
                    if path == "/api/greedy-path":
                        from . import greedy_path
                        buy = (q.get("buy") or [""])[0]
                        if not (buy.isascii() and buy.isdigit() and len(buy) <= 19
                                and 0 < int(buy) < 2**63):
                            return self._json(dict(error="invalid_buy_id"), 400)
                        history = greedy_path.read(int(buy))
                    else:
                        from . import greedy_history
                        history = greedy_history.read()
                except KeyError:
                    return self._json(dict(error="not_found"), 404)
                except (OSError, sqlite3.Error, ValueError):
                    return self._json(dict(error="history_unavailable"), 503)
                return self.payload(json.dumps(history, ensure_ascii=False, allow_nan=False,
                                               separators=(",", ":")).encode("utf-8"),
                                    "application/json; charset=utf-8")
            if path in ("/api/review-index", "/api/review-detail", "/api/candidate-bars",
                        "/api/strategy-goals", "/api/weekly"):
                # 大表、历史日线只在用户打开报告或图表时读取，独立于总览及策略线程。
                agent_id = (q.get("agent") or [""])[0]
                try:
                    if path == "/api/review-index":
                        obj = self.server.review_pages.index()
                    elif path == "/api/weekly":
                        obj = self.server.review_pages.weekly((q.get("week") or [""])[0])
                    elif path == "/api/strategy-goals":
                        obj = self.server.review_pages.goals()
                    elif not agent_id:
                        return self._json(dict(error="missing_agent"), 400)
                    elif path == "/api/review-detail":
                        obj = self.server.review_pages.detail(agent_id, (q.get("day") or [""])[0])
                    else:
                        from . import candidate_bars
                        obj = candidate_bars.read(m, agent_id, (q.get("code") or [""])[0])
                except KeyError:
                    return self._json(dict(error="not_found"), 404)
                except ValueError:
                    return self._json(dict(error="invalid_query"), 400)
                except (sqlite3.Error, OSError):
                    logging.exception("read-only report unavailable %s", path)
                    return self._json(dict(error="data_unavailable"), 503)
                return self.payload(json.dumps(obj, ensure_ascii=False, allow_nan=False,
                                               separators=(",", ":")).encode("utf-8"),
                                    "application/json; charset=utf-8")
            if path == "/api/equity-month":
                from .insights import equity_month
                key = (q.get("agent") or [""])[0]
                month = (q.get("month") or [""])[0]
                a = next((a for a in m.agents if a.spec.id == key), None)
                if a is None:
                    return self._json(dict(error="not_found"), 404)
                try:
                    with a.report_pool.transaction(a.db_path) as ro:
                        bars = equity_month(ro, month)
                except ValueError:
                    return self._json(dict(error="invalid_month"), 400)
                return self._json(dict(id=key, month=month, bars=bars))
            if path == "/api/timings":
                with self.server.timings_lock:
                    samples = list(self.server.timings)
                calls = {}
                for route, elapsed in samples:
                    calls.setdefault(route, []).append(elapsed)
                routes = []
                for route, values in calls.items():
                    values.sort()
                    routes.append(dict(path=route, count=len(values), worst=values[-1],
                                       p95=values[(len(values)*95-1)//100],
                                       slow=sum(x >= 2000 for x in values)))
                return self._json(dict(routes=routes, quote_ms=round(m.quote_cache.last_cost*1000, 1),
                    dashboard=self.server.dashboard.stats() if self.server.dashboard else {},
                    agents=[dict(name=a.spec.name, **a.timing) for a in m.agents]))
            if path == "/api/system":
                return self._json(m.system_state())
            if path == "/api/market":
                return self._json(m.market_state())
            if path == "/api/universe":
                return self._json(m.universe_state(int((q.get("top") or [30])[0])))
            if path == "/api/ranking":
                return self._json(m.ranking((q.get("period") or ["day"])[0]))
            if path == "/api/heartbeat":
                return self._json(m.heartbeat_stream(int((q.get("limit") or [60])[0])))
            if path == "/api/reviews":
                return self._json(m.review_notes(int((q.get("limit") or [30])[0])))
            if path in ("/api/trade-points", "/api/ledger-page", "/api/intraday"):
                try:
                    agent_id = (q.get("agent") or [""])[0]
                    code = (q.get("code") or [""])[0]
                    before = int((q.get("before") or ["0"])[0])
                    ticket = int((q.get("ticket") or ["0"])[0])
                    if not 0 <= before < 2**63 or not 0 <= ticket < 2**63 or (ticket and before):
                        raise ValueError("invalid cursor")
                    if path == "/api/intraday":
                        points = trade_points.intraday(m, agent_id, code, (q.get("day") or [""])[0],
                                                      context=q.get("context") == ["1"])
                    elif path == "/api/ledger-page":
                        points = trade_points.ledger_page(m, agent_id, before)
                    else:
                        include = (q.get("include") or [""])[0]
                        points = trade_points.read(m, agent_id, code, before, ticket,
                                                   include=include, today=q.get("today") == ["1"])
                except KeyError:
                    return self._json(dict(error="not_found"), 404)
                except ValueError:
                    return self._json(dict(error="invalid_trade_query"), 400)
                # 图表没有运行时钟等易变字段，直接以响应内容生成 ETag，避免重复遍历与序列化。
                return self.payload(json.dumps(points, ensure_ascii=False, allow_nan=False,
                                               separators=(",", ":")).encode("utf-8"),
                                    "application/json; charset=utf-8")
            if path == "/api/fills":
                return self._json(m.recent_fills(int((q.get("limit") or [40])[0]),
                                                 (q.get("agent") or [None])[0]))
            if path == "/api/export.csv":
                return self.payload(m.export_csv((q.get("agent") or [None])[0]).encode("utf-8"),
                                    "text/csv; charset=utf-8", conditional=False)
            if path.startswith("/api/agent/"):
                key = path[len("/api/agent/"):]
                if not key:
                    return self._json(dict(error="not_found"), 404)
                return self._dashboard(key, (q.get("tab") or ["overview"])[0])
            return self._json(dict(error="not_found"), 404)
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            pass
        except Exception:
            logging.exception("read failed")
            self._json(dict(error="read_failed"), 500)
        finally:
            seconds = time.monotonic() - started
            if (path.startswith("/api/") and path not in {"/api/timings", "/api/launch-state"}
                    and hasattr(self.server, "timings_lock")):
                route = "/api/agent" if path.startswith("/api/agent/") else path[:70]
                with self.server.timings_lock:
                    self.server.timings.append((route, round(seconds*1000, 1)))
            if seconds >= 2 and path != "/api/launch-state":
                logging.warning("slow HTTP GET %.100s %.2fs", path, seconds)

    def do_POST(self):
        self.close_connection = True
        try:
            u = urlsplit(self.path)
            length = int(self.headers.get("Content-Length", "0") or 0)
            if not 0 <= length <= 4096 or self.headers.get("Transfer-Encoding"):
                return self._json(dict(error="bad_request"), 400)
            body = self.rfile.read(length) if length else b"{}"
            payload = json.loads(body or b"{}")
            if u.path == "/api/power" and getattr(self.server, "schedule", None) is not None:
                if not standby.trusted(self.headers, self.server.server_port):
                    return self._json(dict(error="local_only"), 403)
                if (not isinstance(payload, dict) or set(payload) != {"action"}
                        or payload["action"] not in ("wake", "activity", "sleep")):
                    return self._json(dict(error="bad_request"), 400)
                mode = self.server.schedule.refresh(payload["action"])
                if mode == "auto" and payload["action"] == "sleep":
                    return self._json(dict(error="automatic_hours"), 409)
                return self._json(self._power())
            power = self._power()
            if power and power["mode"] in ("standby", "starting"):
                return self._json(dict(error=power["mode"]), 503)
            if u.path == "/api/watch/open":
                if not watch_launch.trusted_request(self.headers, self.server.server_port):
                    return self._json(dict(error="local_only"), 403)
                if not isinstance(payload, dict) or set(payload) != {"agent"}:
                    return self._json(dict(error="bad_request"), 400)
                ok = watch_launch.launch(payload["agent"], self.server.master)
                return self._json(dict(opened=ok), 200 if ok else 503)
            if u.path == "/api/maintenance" and payload.get("action") == "verify":
                return self._json(self.server.master.ledgers_check(payload.get("agent_id")))
            return self._json(dict(error="unsupported_action"), 400)
        except (ValueError, ConnectionResetError, BrokenPipeError):
            return self._json(dict(error="bad_request"), 400)
        except Exception:
            logging.exception("maintenance failed")
            return self._json(dict(error="action_failed"), 500)
