"""股市基咪斗 · 多主体策略竞技场 —— 主入口。

后台在北京时间周一至周五 09:00–15:00 自动运行，其余时间待机，可主动唤醒。
主体看板默认 http://127.0.0.1:8788/ 。

用法：
  python -X utf8 app.py              # 前台运行并打开看板
  python -X utf8 app.py --background # 只运行引擎，不开浏览器
  python -X utf8 app.py --check      # 只读核对所有个体账本
  python -X utf8 app.py --universe   # 手动刷新全市场标的池
  python -X utf8 app.py --bars full  # 启动时拉全市场日线（默认活跃池）
"""
from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import sys
import threading
import time
import webbrowser
from contextlib import closing, contextmanager
from urllib.request import getproxies

from arena import clock, databank, minute_archive, minute_history, opening, standby, store, universe
from arena.agent import Agent
from arena.config import CLOSE_SETTLE, DATA, URL, ensure_dirs, load_specs
from arena.market import QuoteCache
from arena.master import Master
from arena.server import Server

STOP_FILE = DATA / "stop.request"


@contextmanager
def instance_lock(path):
    """系统自动释放文件锁，包括进程被强制结束时。先拿锁，再打开可写账本。"""
    with path.open("a+b") as f:
        f.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, PermissionError):
            yield False
        else:
            yield True


def check_all() -> None:
    from arena.reporting import Reader
    day = clock.clock().date().isoformat()
    ok = True
    for spec in load_specs():
        p = spec.db_path()
        if not p.exists():
            print(f"{spec.id:10s} 未初始化")
            continue
        with closing(store.connect(p, True)) as db:
            try:
                db.execute("BEGIN")
                store.verify(db)
                acct = store.load(db)
                perf = Reader().read(db, acct, acct.marked_equity({}), day, [])["performance"]
                win = f"{perf['win_rate']}%" if perf["trades"] else "—"
                print(f"{spec.id:10s} OK  已平仓 {perf['trades']} 笔  "
                      f"胜率 {win}  账本最近估值累计盈亏 {perf['pnl']/100:+,.2f} 元")
            except ValueError as exc:
                ok = False
                print(f"{spec.id:10s} 失败：{exc}")
    path = DATA / "greedy.sqlite3"
    if path.is_file():
        from arena.greedy_book import restore
        with closing(store.connect(path, True)) as db:
            db.execute("BEGIN")
            try:
                restore(db, initialize=False)
                print("greedy     OK  独立模拟账本复算通过")
            except ValueError as exc:
                ok = False
                print(f"greedy     失败 {exc}")
    if not ok:
        raise SystemExit(1)


def setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        handlers=[logging.handlers.RotatingFileHandler(
            DATA / "service.log", maxBytes=2_000_000, backupCount=3, encoding="utf8")])


def supervise(master: Master, cache: QuoteCache, shutdown: threading.Event,
              workers: dict, specs_by_id: dict, interval: float = 5.0) -> None:
    """主体守护线程：个体线程意外退出后自动复活，收盘后自动只读账本自检。

    只重建崩掉的个体（新建 Agent 实例以遵守 SQLite 线程亲和），主体、
    其它个体、共享行情帧都不重启；冷却 30 秒避免反复崩溃造成重启风暴。
    守护信息写入 master.diag，供上位机只读展示，绝不改变个体账本。
    """
    diag = master.diag["watchdog"]
    diag.update(enabled=True, total=len(workers), alive=sum(t.is_alive() for _, t in workers.values()))
    previous_issues = {}
    cooldown: dict[str, float] = {}
    checked_day = ""
    known_closure = ""
    while standby.working(shutdown, "guard"):
        try:
            alive = 0
            for sid, (agent, thread) in list(workers.items()):
                if shutdown.is_set():
                    return
                if thread.is_alive():
                    alive += 1
                    continue
                if time.monotonic() < cooldown.get(sid, 0):
                    continue
                fresh = Agent(specs_by_id[sid], cache, shutdown)
                t = threading.Thread(target=fresh.run, name=f"agent-{sid}", daemon=True)
                # 整体赋值：遍历方持有旧列表引用，巡检与个体互不干扰
                master.agents = [fresh if a.spec.id == sid else a for a in master.agents]
                workers[sid] = (fresh, t)
                t.start()
                cooldown[sid] = time.monotonic() + 30
                diag["restarts"] += 1
                diag["last_error"] = agent.last_error or "线程意外退出"
                diag["last_restart"] = int(time.time())
                logging.error("agent %s restarted (%d): %s",
                              sid, diag["restarts"], diag["last_error"])
                alive += int(t.is_alive())
            diag.update(alive=alive, total=len(workers))
            master.last_watch_at = time.monotonic()
            now = clock.clock()
            day = now.date().isoformat()
            is_day, _ = clock.calendar_day(now.date())
            current = (previous_issues if getattr(shutdown, "mode", None) == "standby"
                       else master.readiness(now, is_day)["issues"])
            for key, message in current.items():
                if previous_issues.get(key) != message:
                    logging.warning("runtime %s: %s", key, message)
            for key in previous_issues.keys() - current.keys():
                logging.info("runtime recovered: %s", key)
            previous_issues = current
            if is_day is False and now.weekday() < 5 and known_closure != day:
                from arena import replays
                known_closure = day
                try:
                    replays.remember_closure(now.date())
                except OSError:
                    logging.warning("could not save archive calendar for %s", day, exc_info=True)
            if (is_day and clock.minute(now) >= CLOSE_SETTLE + 30
                    and checked_day != day):
                res = master.ledgers_check()
                master.diag["ledger_check"] = dict(
                    ok=res["ok"], checked=res["checked"], ts=res["ts"])
                checked_day = day
                logging.info("auto ledger check: %s/%s", res["ok"], res["checked"])
        except Exception:
            logging.exception("watchdog cycle failed")
        standby.rest(shutdown, interval)


def main() -> None:
    ap = argparse.ArgumentParser(description="股市基咪斗 · 多主体策略竞技场")
    ap.add_argument("--background", action="store_true", help="按工作日时段运行，不开浏览器")
    ap.add_argument("--manual", action="store_true", help="即使不在自动时段也手动唤醒")
    ap.add_argument("--check", action="store_true", help="只读核对所有个体账本")
    ap.add_argument("--stop", action="store_true", help="通知本机引擎保存账本并正常退出")
    ap.add_argument("--universe", action="store_true", help="手动刷新全市场标的池")
    ap.add_argument("--bars", choices=["active", "full"], default=None,
                    help="日线覆盖范围：active（默认活跃池）/ full（全市场）")
    args = ap.parse_args()

    if args.stop:
        if DATA.exists():
            STOP_FILE.touch()
        return
    if args.check:
        check_all()
        return
    if args.universe:
        setup_logging()
        s = universe.install()
        print(f"全市场标的池已刷新：{s['count']} 只 ±10% 主板 · "
              f"{s['etf']} 只 ETF · 来源 {s['source']}")
        return

    ensure_dirs()
    with instance_lock(DATA / "service.lock") as acquired:
        if not acquired:
            if args.manual or not args.background:
                from arena import launcher
                if launcher._health():
                    launcher.wake_if_needed(launcher._get(launcher.STATE))
                    if not args.background:
                        webbrowser.open(URL)
            print("股市基咪斗已运行，跳过重复启动。")
            return
        setup_logging()
        STOP_FILE.unlink(missing_ok=True)
        logging.info("engine pid=%d parent=%d python=%s https_proxy_configured=%s",
                     os.getpid(), os.getppid(), sys.executable, bool(getproxies().get("https")))
        try:
            run(args)
        except Exception:
            logging.exception("engine failed")
            raise


def run(args) -> None:

    if args.bars:
        import arena.config as cfg
        cfg.BARS_COVERAGE = args.bars
        databank.BARS_COVERAGE = args.bars

    specs = load_specs()
    shutdown = standby.Schedule(manual=args.manual or not args.background)
    cache = QuoteCache()
    agents = [Agent(s, cache, shutdown) for s in specs if s.enabled]
    master = Master(agents, cache, started=time.time())
    master.schedule = shutdown

    def extra_codes() -> list[str]:
        """日线必含：ETF 池 + 所有个体持仓 + 策略限定 universe。"""
        out = set(universe.ETF_POOL)
        holding = (master.greedy or {}).get("position")
        if holding:
            out.add(holding["code"])
        for a in master.agents:
            uni = a.strategy.params.get("universe")
            if isinstance(uni, (list, tuple, set)):
                out.update(str(c) for c in uni)
            if a.db_path.exists():
                try:
                    with closing(store.connect(a.db_path, True)) as db:
                        raw = store.meta(db, "account", {})
                        out.update((raw or {}).get("positions", {}))
                except Exception:
                    pass
        return sorted(out)

    def serve_http():
        """只读巡检服务线程：意外退出立即重进，避免长跑后主体面板停在旧排名。

        曾出现进程与维护线程都活着、端口仍 LISTENING，但 serve_forever 线程
        已退出导致所有连接被立刻中止的情况；此时主体看板只能显示最后一次
        成功的旧数据，看起来就是「当日盈亏和实际对不上」。
        """
        while not shutdown.is_set():
            try:
                server.serve_forever(poll_interval=0.5)
            except Exception:
                logging.exception("http server failed")
            if not shutdown.is_set():
                master.diag["watchdog"]["http_restarts"] = \
                    master.diag["watchdog"].get("http_restarts", 0) + 1
                logging.error("http server restarting")
                shutdown.wait(1.0)       # 防止异常时进入无间隔重启风暴

    with Server(master) as server:
        threading.Thread(target=serve_http, name="http", daemon=True).start()
        # 冷启动先提供轻量入口。只有到点、明确唤醒或当日有收尾工作才打开交易账本。
        u_ready = False
        try:
            while shutdown.mode == "standby" and not shutdown.jobs:
                if STOP_FILE.exists():
                    STOP_FILE.unlink(missing_ok=True)
                    return
                shutdown.wait(1)
                shutdown.refresh()
            u = universe.install(cached_first=True)
            cache.opening = opening.load(clock.clock())
            u_ready = True
            logging.info("universe ready: %d stocks + %d ETFs (%s)",
                         u["count"], u["etf"], u["source"])
        except KeyboardInterrupt:
            return
        finally:
            if not u_ready:
                shutdown.set()
                server.shutdown()
        # 维护线程：全市场标的池日更、公共日线日更（均为主体单点，个体只读）
        threading.Thread(target=universe.keeper, args=(shutdown,),
                         name="universe", daemon=True).start()
        threading.Thread(target=databank.keeper,
                         args=(shutdown, cache, extra_codes),
                         name="databank", daemon=True).start()
        workers = {}
        for a in agents:
            t = threading.Thread(target=a.run, name=f"agent-{a.spec.id}", daemon=True)
            t.start()
            workers[a.spec.id] = (a, t)
        watchdog = threading.Thread(target=supervise,
                                    args=(master, cache, shutdown, workers,
                                          {s.id: s for s in specs}),
                                    name="watchdog", daemon=True)
        watchdog.start()
        from arena import greedy
        simulation = threading.Thread(target=greedy.keeper, args=(shutdown, master),
                                      name="greedy", daemon=True)
        simulation.start()
        # 在服务自身的只读线程预热首屏，不阻挡个体启动和行情拉取。
        server.dashboard.warm = shutdown.mode != "standby"
        from arena import ledger_backup
        backups = threading.Thread(target=ledger_backup.keeper, args=(shutdown, master),
                                   name="ledger-backup", daemon=True)
        backups.start()
        archive = threading.Thread(target=minute_archive.keeper, args=(shutdown, cache, agents),
                                   name="minute-archive", daemon=True)
        archive.start()
        threading.Thread(target=minute_history.keeper, args=(shutdown, agents),
                         name="minute-history", daemon=True).start()
        logging.info("股市基咪斗 started at %s with %d agents (%d T+0)",
                     URL, len(agents), sum(1 for a in agents if a.t0))
        print(f"股市基咪斗已启动：{URL}（{len(agents)} 个个体独立运行 · "
              f"全市场 {u['count']} 只主板 + {u['etf']} 只 ETF）")
        if not args.background:
            webbrowser.open(URL)
        try:
            while not shutdown.wait(1):
                shutdown.refresh(diag=master.diag)
                if STOP_FILE.exists():
                    STOP_FILE.unlink(missing_ok=True)
                    break
        except KeyboardInterrupt:
            pass
        finally:
            shutdown.set()
            # 先停止新建个体，再等所有写账本的线程收尾。未完成时保留单实例锁。
            watchdog.join(timeout=10)
            simulation.join()
            archive.join(timeout=5)
            backups.join(timeout=5)
            waiting = {sid: t for sid, (_, t) in list(workers.items()) if t.is_alive()}
            while waiting:
                deadline = time.monotonic() + 15
                for t in waiting.values():
                    t.join(timeout=max(0.0, deadline - time.monotonic()))
                waiting = {sid: t for sid, t in waiting.items() if t.is_alive()}
                if waiting:
                    logging.warning("waiting for agent shutdown: %s", ", ".join(waiting))
            server.shutdown()
            logging.info("股市基咪斗 stopped")


if __name__ == "__main__":
    main()
