"""离线看板集成测试。只使用备份副本和模拟行情，不运行策略或访问正式服务。"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import closing
from urllib.error import HTTPError
from urllib.request import ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from arena import clock, config, market, store, universe
from arena.agent import Agent
from arena.master import Master
from arena.server import Server


def benchmark(backup, temp):
    config.AGENTS_DIR = temp
    specs = [config.AgentSpec(**s) for s in json.loads(
        (config.DATA / "agents.json").read_text(encoding="utf8")) if s.get("enabled", True)]
    cache = market.QuoteCache()
    pool = json.loads(universe.CACHE.read_text(encoding="utf8"))["pool"]
    config.STOCK_POOL.update(pool)
    universe.status()
    now = clock.clock()
    clock._CAL_CACHE[now.date().isoformat()] = (True, "本地测试")
    cache.wall, cache.rounds, cache.frame_version = time.time(), 1, 1
    for i, (code, name) in enumerate({**pool, **universe.ETF_POOL}.items()):
        px = 10000 + i
        cache.last[code] = market.Quote(code, int(cache.wall), name, px, px, px, px, px,
                                        px, px, 100, 100, 20000, 1000000+i,
                                        kind=market.kind_of(code))
    agents = [Agent(s, cache, threading.Event()) for s in specs]
    for a in agents:
        shutil.copyfile(backup / (a.spec.id + ".sqlite3"), a.db_path)
        with closing(store.connect(a.db_path)) as db:
            store.verify(db)
        a.status = "只读测试"
        a.last_cycle_at = a.last_heartbeat_at = time.monotonic()
    m = Master(agents, cache)
    m.last_watch_at = time.monotonic()
    m.diag["watchdog"].update(total=len(agents), alive=len(agents))
    with Server(m, port=0) as server:
        port = server.server_port
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            print("test port", port, "agents", len(agents), "quotes", len(cache.last), flush=True)
            opener = build_opener(ProxyHandler({}))
            for path in ["health", "api/status", "api/overview", "api/agent/low",
                         "api/agent/hft?tab=selection", "api/overview"]:
                start = time.perf_counter()
                pending = 0
                while True:
                    try:
                        with opener.open(f"http://127.0.0.1:{port}/{path}", timeout=40) as r:
                            body = r.read()
                            obj = json.loads(body)
                        break
                    except HTTPError as exc:
                        with exc:
                            if (exc.code != 503 or exc.headers.get("X-Arena-Sync") != "1"
                                    or time.perf_counter()-start >= 30):
                                raise
                            assert json.load(exc)["error"] == "snapshot_pending"
                            pending += 1
                            time.sleep(float(exc.headers["Retry-After"]))
                print(path, round(time.perf_counter()-start, 3), "s", len(body), "bytes",
                      "pending", pending, flush=True)
                if path == "api/overview":
                    assert obj["fills"] == m.recent_fills()
                    assert len(obj["agents"]) == len(agents)
                    assert all("_recent_fills" not in a for a in obj["agents"])
                if path == "api/agent/low":
                    assert obj["positions_total"]["value"] == obj["equity"] - obj["cash"]
            subprocess.run(["node", "tests/dom_smoke.js"], check=True, cwd=ROOT,
                           env=dict(os.environ, ARENA_TEST_PORT=str(port)), timeout=210)
            if os.environ.get("ARENA_BROWSER_SMOKE"):
                subprocess.run(["node", "tests/browser_smoke.js"], check=True, cwd=ROOT,
                               env=dict(os.environ, ARENA_TEST_PORT=str(port)), timeout=160)
        finally:
            server.shutdown()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        benchmark(Path(sys.argv[1]).resolve(), Path(tmp))
