"""盯盘横条第二行。只格式化已发布的信号，滚轮浏览其它提示。"""
from __future__ import annotations

from datetime import datetime

from .clock import CN


def _price(ticks):
    if not ticks:
        return "—"
    return f"{ticks / 1000:.3f}" if ticks % 10 else f"{ticks / 1000:.2f}"


def _stamp(ts, fmt="%H:%M:%S"):
    return datetime.fromtimestamp(ts, CN).strftime(fmt)


def _check(at, now):
    left = int(at - now)
    if left <= 0:
        return "待复核"
    if left < 60:
        return f"{left}秒后复核"
    return f"约{(left + 59) // 60}分钟后复核"


def _fresh(q, now):
    return q.get("fresh", True) and -5 <= now - q.get("ts", now) <= 60


def lines(data, watched, now) -> list[str]:
    """第一条用于常驻。非当前行情的每一条提示都带有自己的标的标识。"""
    if not data:
        return ["连接中断 · 正在重试"]
    mode = data.get("mode")
    if mode not in ("live", "preview", "history"):
        return [data.get("reason") or "等待行情更新"]
    if mode != "history" and abs(now - data.get("now", now)) > 10:
        return ["行情已过期 · 暂停提示"]

    focus = (watched or {}).get("code")
    main, details = [], []

    def prefix(q):
        if q.get("code") == focus:
            return ""
        name = q.get("name", "")
        # 换行显示其它票时，长 ETF 名改用完整代码，避免截断方向和价格。
        return (name if name and len(name) <= 5 else q.get("code", "")) + " "

    entry = data.get("entry")
    if mode == "history":
        if watched and watched.get("ts"):
            main.append(f"{data.get('phase') or '休市'} · {_stamp(watched['ts'], '%m/%d %H:%M')} 快照")
        else:
            main.append(f"{data.get('phase') or '休市'} · {data.get('reason') or '暂无报价'}")
        if entry and entry["quote"]["code"] != focus:
            main.append(prefix(entry["quote"]) + "快照首选")
    else:
        if watched and not _fresh(watched, now):
            main.append("盯盘行情已过期")
        for row in data.get("fills", ()):
            if 0 <= now - row["ts"] < 20:
                main.append(f"{prefix(row)}已{row['side']} {_price(row['price'])} · {_stamp(row['ts'])}")
        rejected = set()
        for row in data.get("events", ()):
            if not row["entry"] and row["outcome"] == "未成交":
                rejected.add(row["code"])
                main.append(f"{prefix(row)}{row['side']}未成交 · {row['note']}")

        pending = []
        for row in data.get("exits", ()):
            q = row["quote"]
            if not _fresh(q, now) or q["code"] in rejected:
                continue
            label = prefix(q)
            if row["side"] == "观察":
                pending.append(label + row["condition"])
                continue
            side = "预估回补" if row["side"] == "买入" else "预估卖点"
            at = row["at"]
            triggered = row["priority"] == 100
            when = "条件触发" if triggered else (_check(at, now) if at else "等条件")
            bucket = main if triggered or 0 < at - now <= 60 else pending
            bucket.append(f"{label}{side} {_price(row['price'])} · {when}")
            details.append(label + row["condition"])

        if entry:
            q, stage = entry["quote"], entry["stage"]
            label = prefix(q)
            if not _fresh(q, now):
                main.append(label + "首选报价已过期")
            elif stage == "成交":
                main.append(f"{label}已买入 {_price(entry['price'])} · {_stamp(entry['ts'])}")
            elif stage in ("买入预选", "买入待核"):
                if entry["price"]:
                    main.append(f"{label}预估买点 {_price(entry['price'])} · {_check(entry['at'], now)}")
                else:
                    main.append(label + "仅候选 · 暂无卖一")
            else:
                title = "买入未成交" if stage == "未成交" else stage
                main.append(f"{label}{title} · {entry['note']}")
        main.extend(pending)
        if not entry and data.get("reason"):
            main.append(data["reason"])

    if entry and entry.get("basis") and (mode == "history" or _fresh(entry["quote"], now)):
        details.insert(0, prefix(entry["quote"]) + entry["basis"])
    if watched and (mode == "history" or _fresh(watched, now)):
        if watched.get("high") and watched.get("low"):
            details.append(f"高 {_price(watched['high'])} · 低 {_price(watched['low'])}")
        if watched.get("ts") and focus:
            details.append(f"{focus} · {_stamp(watched['ts'], '%m/%d %H:%M:%S')}")
    if data.get("window"):
        details.append("开仓 " + data["window"])
    return list(dict.fromkeys(main + details)) or ["等待策略信号"]
