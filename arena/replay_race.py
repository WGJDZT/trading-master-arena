"""资金竞速与复盘解说。后台归档才查个体账本，网页只读独立存档。"""
from __future__ import annotations

from contextlib import closing
from datetime import date, timedelta

from . import clock, config, replay_data, replays, reporting, store


def rank(data, minute):
    """与日榜同口径，同额并列，缺测不参与排名。"""
    rows = []
    for s in data["series"]:
        equity = s["points"].get(minute)
        if equity is not None:
            rows.append(dict(id=s["id"], name=s["name"], equity=equity, pnl=equity - s["base"]))
    rows.sort(key=lambda r: r["pnl"], reverse=True)
    for n, row in enumerate(rows, 1):
        row["rank"] = rows[n - 2]["rank"] if n > 1 and rows[n - 2]["pnl"] == row["pnl"] else n
    return rows


def collect(data):
    """只保存清仓日内的最佳、最差净收益和完整平仓数，不复制整本流水。"""
    day = date.fromisoformat(data["day"])
    start, _ = clock.day_bounds(day)
    end = start + (data["end"] + 1) * 60
    best = worst = None
    count = 0
    available = {s.id for s in replays._specs()}
    for s in data["series"]:
        if s["id"] not in available:
            return None
        path = config.AGENTS_DIR / s["id"] / "paper.sqlite3"
        if not path.is_file():
            return None
        with closing(store.connect(path, read_only=True)) as db:
            db.execute("BEGIN")
            db.execute("PRAGMA busy_timeout=250")
            if not db.execute("SELECT 1 FROM fills WHERE ts>=? AND ts<? AND side='卖出' LIMIT 1",
                              (start, end)).fetchone():
                continue
            # 每一笔完整交易可以跨日、分批卖出、做 T 回补，不能把单张卖单当成清仓。
            trips = reporting._Executions(db, 0, trip_limit=None).trips
            for t in trips:
                if not start <= t["exit"] < end:
                    continue
                count += 1
                trade = dict(t, agent=s["name"], agent_id=s["id"])
                if t["pnl"] > 0 and (best is None or t["pnl"] > best["pnl"]):
                    best = trade
                if t["pnl"] < 0 and (worst is None or t["pnl"] < worst["pnl"]):
                    worst = trade
    return dict(count=count, best=best, worst=worst)


def prepare(data):
    day = date.fromisoformat(data["day"])
    if replay_data.highlights(day, data["end"]) is None:
        stats = collect(data)
        if stats is not None:
            replay_data.highlights(day, data["end"], stats)


def _money(cents):
    return f"{abs(cents) / 100:,.2f} 元"


def _pnl(cents):
    if not cents:
        return "持平"
    return ("盈利 " if cents > 0 else "亏损 ") + _money(cents)


def describe(data, stats, previous=None):
    rows = rank(data, data["end"])
    complete = len(rows) == len(data["series"])
    end = data["end"]
    final = end == replays.CLOSE
    when = "收盘" if final else f"{end // 60:02d}:{end % 60:02d}"
    text = [f"{data['day']} 股市基咪斗模拟赛，截至{when}，共 {len(data['series'])} 个策略参赛。"]
    champions = []
    if complete and rows:
        champions = [r for r in rows if r["rank"] == 1]
        winner = "、".join(r["name"] for r in champions)
        title = ("并列" if len(champions) > 1 else "") + ("夺冠" if final else "领先")
        text.append(f"按当日盈亏排名，{winner}{title}，当日{_pnl(rows[0]['pnl'])}。")
        text.append(f"全部账户合计{_pnl(sum(r['pnl'] for r in rows))}。")
    else:
        text.append("截止时点采样不全，暂不评定冠军。")
    prior = {}
    if complete and previous and previous["end"] == replays.CLOSE:
        before = rank(previous, replays.CLOSE)
        if (len(before) == len(previous["series"])
                and {r["id"] for r in before} == {r["id"] for r in rows}):
            prior = {r["id"]: r["rank"] for r in before}
    for r in rows:
        r["change"] = prior[r["id"]] - r["rank"] if prior else None
    if prior and rows:
        up = max(rows, key=lambda r: r["change"])
        if up["change"] > 0:
            text.append(f"{up['name']}较上一交易日上升 {up['change']} 名，排在第 {up['rank']}。")
    if stats is None:
        text.append("完整交易统计暂不可用。")
    elif stats["count"]:
        text.append(f"当日完成 {stats['count']} 笔完整平仓，已计入买卖双方费用。")
        for key, tag in (("best", "单笔盈利最多"), ("worst", "单笔亏损最多")):
            t = stats.get(key)
            if t:
                text.append(f"{tag}的是{t['agent']}的{t['name']}（{t['code']}），"
                            f"{_pnl(t['pnl'])}。")
    else:
        text.append("当日没有完整平仓。")
    text.append("以上为模拟交易记录，仅供策略研究。")
    return dict(ranking=rows, champions=champions, stats=stats, script="".join(text))


def previous(day: date):
    return replay_data.load(replays.workdays(day - timedelta(days=1))[0])


def load(day: date):
    data = replay_data.load(day)
    if not data:
        return None
    return dict(data, **describe(data, replay_data.highlights(day, data["end"]), previous(day)))
