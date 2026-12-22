"""只读、同买点的 ETF 退出时点估值，固定为 2026-12-21 盘后备份的两个交易日。

python -X utf8 -B tools/backtest_etf_horizon.py
各笔独立，不匹配新订单、不调用策略调参、不把估值累加成可交易的账户收益。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import zlib
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from arena.account import charges, money
from arena.clock import day_bounds, holding_seconds
from arena.strategies.etf_hft import COOLDOWN, FLATTEN, horizon_seconds

# 当日有效目标来自该日持仓心跳，不能倒用 12/21 复盘后的 35bp。
TARGET = {"2026-12-18": 45, "2026-12-21": 40}
STOP = 35
POLICIES = ("actual", 5, 10, 15, 20, 30,
            "responsive", "steady", "conservative", "protect", "cautious",
            "fade", "trailing", "lock", "guard", "cushion", "patient",
            "simple", "any", "half", "buffer", "stall", "weak", "progress", "adaptive")


@dataclass(frozen=True)
class Pair:
    buy: dict
    sell: dict
    points: dict[int, int]


@dataclass(frozen=True)
class Mark:
    ts: int
    net: int
    cost: int
    reason: str


def readonly(path: Path):
    """只接受静态快照，禁止 SQLite 为读取创建 WAL 或 SHM。"""
    wal = Path(str(path) + "-wal")
    if wal.exists() and wal.stat().st_size:
        raise ValueError(f"{path.name} 含未合并的 WAL，请使用完整静态副本")
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    db.execute("PRAGMA query_only=ON")
    db.execute("PRAGMA temp_store=MEMORY")
    db.row_factory = sqlite3.Row
    return db


def fees(row):
    return row["fee"] + row["stamp"] + row["impact"]


def load_pairs(ledger, minutes):
    with closing(readonly(ledger)) as db:
        rows = [dict(r) for r in db.execute("SELECT * FROM fills ORDER BY id")]
    paired, opened, quotes = [], {}, {}
    with closing(readonly(minutes)) as db:
        for r in rows:
            code, day = r["code"], r["day"]
            if day not in TARGET:
                raise ValueError(f"缺少 {day} 当日止盈参数")
            start, end = day_bounds(date.fromisoformat(day))
            if not start <= r["ts"] < end or r["amount"] != money(r["price"], r["qty"]):
                raise ValueError("成交日期或金额不符")
            commission, _, impact = charges(r["side"], r["amount"])
            if (commission, 0, impact) != (r["fee"], r["stamp"], r["impact"]):
                raise ValueError("费用与 ETF 免印花税口径不符")
            if r["side"] == "买入" and code not in opened:
                opened[code] = r
                continue
            if r["side"] != "卖出" or code not in opened:
                raise ValueError("无法逐笔配对，拒绝生成虚拟订单")
            b = opened.pop(code)
            if b["day"] != day or b["qty"] != r["qty"] or b["ts"] > r["ts"]:
                raise ValueError("仅接受同日单次建仓后整仓卖出的样本")
            key = int(day.replace("-", "")), int(code)
            if key not in quotes:
                rec = db.execute("SELECT series FROM history WHERE day=? AND code=?", key).fetchone()
                points = json.loads(zlib.decompress(rec[0])) if rec else ()
                quotes[key] = {m: p for m, p in points if type(p) is int and p > 0}
            paired.append(Pair(b, r, quotes[key]))
    if opened or not paired:
        raise ValueError("未清仓或无交易，不补造卖出")
    return sorted(paired, key=lambda pair: pair.buy["id"])


def limit_seconds(policy, gain, high, target):
    """只给截止本分钟已知的盈亏与峰值。其余方案仅用于公开失败对照。"""
    if policy == "adaptive":
        return horizon_seconds(1200, target, gain, gain, high)
    if isinstance(policy, int):
        return 60 * policy
    g, h, p, s = gain, high, target, STOP
    fall = h - g
    at_high = g * 2 >= p and fall == 0
    retreat = h * 4 >= 3*p and g * 4 >= p and fall * 4 >= p
    if policy == "responsive":
        n = 5 if -g*3 >= 2*s else 10 if -g*3 >= s else 30 if g*2 >= p else 20
    elif policy in ("steady", "conservative"):
        extend = g*2 >= p if policy == "steady" else g*4 >= 3*p
        n = 5 if -g*4 >= 3*s else 15 if -g*2 >= s else 30 if extend else 20
    elif policy in ("protect", "cautious"):
        short = h*4 >= 3*p and g*4 <= p
        if policy == "protect":
            n = 5 if short else 10 if h*2 >= p and g <= 0 else 30 if g*2 >= p and fall*4 <= s else 20
        else:
            n = 5 if short else 15 if h*2 >= p and g*4 <= -s else 30 if g*4 >= 3*p and fall*4 <= s else 20
    elif policy == "fade":
        n = (5 if g*4 >= p else 10) if h*2 >= p and fall*4 >= s else 30 if g*2 >= p and fall*4 <= s else 20
    elif policy == "trailing":
        n = 5 if h*2 >= p and fall >= s else 15 if h*2 >= p and g <= 0 else 30 if g*2 >= p and fall*4 <= s else 20
    elif policy in ("lock", "guard", "patient", "cushion") and retreat:
        n = 5
    else:
        shorten = {
            "lock": h*2 >= p and g*4 >= p and fall*4 >= p,
            "buffer": h*2 >= p and g*4 >= p and fall*4 >= p,
            "patient": h*2 >= p and g*4 >= p and fall*4 >= p,
            "guard": h*2 >= p and g*4 >= p and fall > 0,
            "cushion": g*2 >= p and fall > 0,
            "half": g*2 >= p and fall > 0,
            "simple": h*2 >= p and g > 0 and fall*4 >= p,
            "any": h*2 >= p and g > 0 and fall > 0,
            "stall": h*2 < p and g <= 0,
            "weak": g <= 0,
            "progress": g <= 0 or g*2 >= p,
        }[policy]
        extend = g*4 >= p and fall == 0 if policy == "patient" else at_high
        n = 30 if extend else 15 if shorten else 20
    return 60 * n


def actual(pair):
    b, s = pair.buy, pair.sell
    cost = fees(b) + fees(s)
    return Mark(s["ts"], s["amount"] - b["amount"] - cost, cost, "原卖出")


def estimate(pair, policy, mode="minute"):
    """独立测算退出时净值。除核对实际和两个截断对照外，不读取卖出指令。"""
    if policy == "actual":
        return actual(pair)
    b = pair.buy
    start = day_bounds(date.fromisoformat(b["day"]))[0]
    first = (b["ts"] - start) // 60 + 1
    cost = (b["amount"] + fees(b)) * 10 // b["qty"]
    peak = b["price"]
    target = TARGET[b["day"]]
    pending = ""
    for m in range(first, FLATTEN+1):
        if 690 <= m < 780:  # 不在 11:30 及休市期间模拟交易
            continue
        ts = start + m * 60
        if mode in ("risk", "cut") and ts >= pair.sell["ts"]:
            if mode == "cut" or not pair.sell["reason"].startswith("持仓超时"):
                return actual(pair)
        price = pair.points.get(m)
        if not price:
            return None  # 无法确定缺失分钟有无触发，不回填、不跳到下一价
        peak = max(peak, price)
        gain = (price-cost)*10000 // cost
        high = (peak-cost)*10000 // cost
        cap = limit_seconds(policy, gain, high, target)
        elapsed = holding_seconds(b["ts"], ts)
        reason = ("尾盘" if m == FLATTEN else "止盈" if gain >= target else
                  "止损" if gain <= -STOP else f"{cap//60}分" if elapsed >= cap else "")
        if not pending and (not reason or mode == "delay" and m < FLATTEN):
            pending = reason
            continue
        amount = money(price, b["qty"])
        commission, _, impact = charges("卖出", amount)
        total = fees(b) + commission + impact
        return Mark(ts, amount-b["amount"]-total, total, pending or reason)
    return None


def summary(pairs, marks):
    """按共同的真实买单顺序计算独立估值累计回落，不代表账户回撤。"""
    total = peak = dd = 0
    bps, daily = [], Counter()
    for pair, mark in zip(pairs, marks):
        total += mark.net
        peak = max(peak, total)
        dd = max(dd, peak-total)
        daily[pair.buy["day"]] += mark.net
        bps.append(mark.net*10000/(pair.buy["amount"] + fees(pair.buy)))
    return dict(net=total, fee=sum(m.cost for m in marks), wins=sum(m.net > 0 for m in marks),
                average=sum(bps)/len(bps), dd=dd, daily=daily)


def compare(pairs, mode="minute"):
    policies = POLICIES if mode == "minute" else ("actual", 15, 20, "adaptive")
    rows = []
    for pair in pairs:
        values = {p: estimate(pair, p, mode) for p in policies}
        if all(v is not None for v in values.values()):
            rows.append((pair, values))
    print(f"\n{mode} 共同样本 {len(rows)}/{len(pairs)}，缺失排除 {len(pairs)-len(rows)}")
    if not rows:
        return
    print("方案               12/18       12/21        合计       成本    正值    均值bp    顺序回落")
    selected = [pair for pair, _ in rows]
    for p in policies:
        s = summary(selected, [values[p] for _, values in rows])
        a, b = (s["daily"][day]/100 for day in TARGET)
        print(f"{str(p):<14} {a:10.2f} {b:11.2f} {s['net']/100:11.2f} {s['fee']/100:10.2f}"
              f" {s['wins']:6d} {s['average']:9.3f} {s['dd']/100:11.2f}")
    if mode != "minute":
        return
    print("半程方案退出估值分类", dict(Counter(values["adaptive"].reason for _, values in rows)))
    changes = [v["adaptive"].net-v[20].net for _, v in rows]
    print("相对固定20 高/低/相同", sum(x > 0 for x in changes),
          sum(x < 0 for x in changes), changes.count(0))
    print("原买入金额超过初始资金一半的样本净差 / 其他样本净差",
          *(sum(d for pair,d in zip(selected,changes)
                if (pair.buy["amount"] > 15_000_000) == flag)/100 for flag in (True, False)))
    until, overlap = {}, 0
    for pair, v in rows:
        b = pair.buy
        if b["ts"] < until.get(b["code"], 0):
            overlap += 1
        until[b["code"]] = max(until.get(b["code"], 0), v["adaptive"].ts)
    print("半程估值晚于固定20的样本", sum(v["adaptive"].ts > v[20].ts for _, v in rows),
          "最长交易秒数", max(holding_seconds(p.buy["ts"],v["adaptive"].ts) for p,v in rows),
          "与前一估值路径重叠的同票原买点", overlap)
    recent, allowed = {}, set()
    for pair in pairs:
        b, s = pair.buy, pair.sell
        if b["ts"] >= recent.get(b["code"], 0) + COOLDOWN:
            allowed.add(b["id"])
        recent[b["code"]] = s["ts"]
    eligible = [values for pair, values in rows if pair.buy["id"] in allowed]
    print(f"距同代码真实前次卖出至少 {COOLDOWN}s 的原买点 {len(eligible)}，"
          f"固定20/半程 {sum(v[20].net for v in eligible)/100:.2f} / "
          f"{sum(v['adaptive'].net for v in eligible)/100:.2f} 元")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backup", type=Path, default=ROOT/"账本备份"/"2026-12-21"/"hft.sqlite3")
    parser.add_argument("--minutes", type=Path, default=ROOT/"data"/"quant"/"minutes.sqlite3")
    args = parser.parse_args()
    pairs = load_pairs(args.backup, args.minutes)
    crossed = sum(holding_seconds(t.buy["ts"],t.sell["ts"]) < t.sell["ts"]-t.buy["ts"] for t in pairs)
    observed = [(p.sell["price"], p.points.get((p.sell["ts"]+28800) % 86400 // 60)) for p in pairs]
    print("实际佣金 / 印花税 / 冲击（元）",
          *(sum(r[key] for p in pairs for r in (p.buy,p.sell))/100 for key in ("fee","stamp","impact")))
    print("实际卖出原因",dict(Counter(p.sell["reason"].split()[0] for p in pairs)))
    print("实际买入涉及的代码日", len({(p.buy["code"], p.buy["day"]) for p in pairs}))
    print(f"原始完整买卖 {len(pairs)} 轮，跨午休 {crossed}，实卖价与同分钟价不同 "
          f"{sum(bool(y) and x!=y for x,y in observed)}/{sum(bool(y) for _,y in observed)}")
    print("actual 为原买卖现金流，其余为同买点独立估值（元），不代表可执行的资金曲线。")
    for mode in ("minute", "delay", "risk", "cut"):
        compare(pairs, mode)


if __name__ == "__main__":
    main()
