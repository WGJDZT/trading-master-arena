"""只读日线逐日前推，比较定价止盈止损和加上量化日线复核后的持有结果。"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from collections import Counter, defaultdict, deque
from contextlib import closing
from datetime import date
from pathlib import Path
from statistics import mean

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from arena import config, databank, quant, sizing, sizing_signal
from arena.account import Account, charges, money
from arena.strategies.quant_holding import DailyReview, WINDOWS


# 只回放当前量化选手。旧配对实验可以单独指定，不能用全仓打板的席位名出报告。
ACTIVE = {s.id: s.params["engine"] for s in config.DEFAULT_AGENTS if s.strategy == "quant"}
ENGINES = {**ACTIVE, "pair_trading": "pair_trading"}
PAIR = ("601398", "601988")


def read_bars(path, start, end):
    """不调用刷新/建库逻辑，日期固定后，摘要能暴露重拉或复权数据的变化。"""
    digest = hashlib.sha256()
    days = defaultdict(dict)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.row_factory = sqlite3.Row
        for r in db.execute("""SELECT day,code,open,close,volume FROM bars
                              WHERE day BETWEEN ? AND ? ORDER BY day,code""", (start, end)):
            digest.update(repr(tuple(r)).encode("ascii"))
            days[r["day"]][r["code"]] = dict(r)
    return days, digest.hexdigest()


def candidates(engine, day, history, focus):
    """历史的最后一个交易日已收盘。今日开盘后才知道的成交量不进入选股。"""
    scores = quant.run(engine, history, day=day, today=date.fromisoformat(day),
                       universe=PAIR if engine == "pair_trading" else None, quotes=focus)
    return sorted((c for c, score in scores.items() if score > 0 and c in focus), reverse=True)


class Book:
    """手工维护内存头寸，直接复用项目手续费、整手预算和按完整平仓更新的仓位算法。"""

    def __init__(self):
        self.cash = self.peak = config.INITIAL_CENTS
        self.drawdown = self.fees = 0
        self.positions = {}
        self.samples = deque(maxlen=sizing.WINDOW)
        self.wins = 0
        self.causes = Counter()
        self.ages = []

    def equity(self):
        return self.cash + sum(money(p["mark"], p["qty"]) for p in self.positions.values())

    def step(self, index, today, picks, review, engine, day, bars):
        # 只在开盘取样，先复核旧持仓再选新仓；同一开盘不往返，T+1。
        held = set(self.positions)
        for code in sorted(held):
            bar = today.get(code)
            if not bar or not bar["open"]:
                continue
            pos = self.positions[code]
            pos["mark"] = px = bar["open"]
            age = index - pos["entry"]
            if px >= pos["cost"] * 10400 // 10000:
                cause = "target"
            elif px <= pos["cost"] * 9800 // 10000:
                cause = "stop"
            elif review and review.exit_reason(code, age):
                cause = "review"
            else:
                continue
            gross = money(px, pos["qty"])
            fee = sum(charges("卖出", gross))
            self.fees += fee
            self.cash += gross - fee
            profit = gross - fee - pos["basis"]
            self.samples.append((code, profit > 0, pos["band"]))
            self.wins += int(profit > 0)
            self.causes[cause] += 1
            self.ages.append(age)
            del self.positions[code]
        rank = 0
        stats = sizing.summarize(self.samples)
        for code in picks:
            if code in held or code not in today or not today[code]["open"]:
                continue
            rank += 1
            strength = sizing_signal.daily_strength(engine, day, bars, code, PAIR)
            plan = sizing.plan(stats, self.equity(), self.cash, len(self.positions), code=code,
                               strategy=engine, strength=strength, rank=rank)
            if not plan["room"]:
                break
            px = today[code]["open"]
            qty = Account().max_position_qty(px, plan["budget"])
            if not qty:
                continue
            amount = money(px, qty)
            fee = sum(charges("买入", amount))
            self.fees += fee
            self.cash -= amount + fee
            self.positions[code] = dict(entry=index, basis=amount+fee, qty=qty, band=sizing.band(strength),
                                        cost=(amount+fee)*10//qty, mark=px)
        for code, pos in self.positions.items():
            if code in today and today[code]["close"]:
                pos["mark"] = today[code]["close"]
        equity = self.equity()
        self.peak = max(self.peak, equity)
        self.drawdown = max(self.drawdown, 1 - equity / self.peak)

    def result(self):
        return dict(net=round((self.equity() - config.INITIAL_CENTS) / 100, 2),
                    fees=round(self.fees / 100, 2), dd_pct=round(100 * self.drawdown, 3),
                    closed=len(self.ages), wins=self.wins, held=len(self.positions),
                    review=self.causes["review"], mean_age=round(mean(self.ages), 2) if self.ages else None)


class ImmediatePairReview(DailyReview):
    """首轮对照用的配对提前离场规则，独立于策略适配器。"""

    def exit_reason(self, code, age):
        early, late = WINDOWS[self.engine]
        pair = self._pair(code) if age >= early else None
        if pair and (pair[0] >= -0.5 or (age >= late and pair[0] >= -2)):
            return "价比单独触发"
        return ""


def simulate(days, start, split, engines=ACTIVE, pair_immediate=False):
    history = defaultdict(list)
    focus = set()
    books = {(key, phase, variant): Book() for key in engines
             for phase in ("early", "late") for variant in ("base", "dynamic")}
    signals = Counter()
    for index, (day, today) in enumerate(sorted(days.items())):
        if day >= start:
            phase = "early" if day < split else "late"
            # 日线库按代码升序返回；第一名不在可买池时，保持原策略的观望。
            bars = dict(sorted(history.items()))
            for key in engines:
                engine = ENGINES[key]
                paired = engine == "pair_trading"
                available = focus | set(PAIR) if paired else focus
                picks = candidates(engine, day, bars, available)
                signals[key, phase] += bool(picks)
                cls = ImmediatePairReview if pair_immediate and paired else DailyReview
                review = cls(engine, day, bars, PAIR if paired else None)
                books[key, phase, "base"].step(index, today, picks, None, engine, day, bars)
                books[key, phase, "dynamic"].step(index, today, picks, review, engine, day, bars)
        # 所有当日交易完成后才发布当日收盘、成交量和次日的活跃池。
        for code, bar in today.items():
            if bar["close"] > 0:
                history[code].append(bar)
        stocks = (c for c in today if config.is_main_board(c))
        focus = set(sorted(stocks, key=lambda c: today[c]["volume"] * today[c]["close"],
                           reverse=True)[:config.FOCUS_TOP])
    for key in engines:
        for phase in ("early", "late"):
            yield dict(agent=key, phase=phase, signal_days=signals[key, phase],
                       **{v: books[key, phase, v].result() for v in ("base", "dynamic")})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=databank.DB)
    parser.add_argument("--warmup", default="2026-06-25")
    parser.add_argument("--start", default="2026-07-31")
    parser.add_argument("--split", default="2026-11-23")
    parser.add_argument("--end", default="2026-12-18")
    parser.add_argument("--agent", nargs="+", choices=ENGINES,
                        help="默认仅回放参赛量化选手，旧配对实验请指定 pair_trading")
    parser.add_argument("--pair-immediate", action="store_true", help="复现只看价比的配对初稿")
    args = parser.parse_args()
    if not args.agent:
        args.agent = ["pair_trading"] if args.pair_immediate else list(ACTIVE)
    if not (args.warmup < args.start < args.split <= args.end):
        parser.error("需满足 warmup < start < split <= end")
    days, digest = read_bars(args.db, args.warmup, args.end)
    if not days or not any(args.start <= d < args.split for d in days) or max(days) < args.split:
        parser.error("样本不足")
    print("sha256", digest, "sessions", len(days), "rows", sum(map(len, days.values())),
          "review", WINDOWS, flush=True)
    for record in simulate(days, args.start, args.split, args.agent, args.pair_immediate):
        print(json.dumps(record, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
