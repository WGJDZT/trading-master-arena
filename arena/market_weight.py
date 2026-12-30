"""开仓预算的市场修正。共享整帧统计，不改变入选、顺位、胜率分档或退出。"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from . import clock
from .config import LOT
from .opening import Book

# 相对于当前个体原始单票目标的最大调整，基点。第二项只用于早盘已核实的竞价。
# 全仓打板保持单票全仓。ETF 池只观察，不把主板环境套到跨境和商品基金。
WEIGHTS = {
    "dragon_board": (450, 250), "momentum_break": (1200, 150),
    "gap_momentum": (500, 400), "tail_overnight": (700, 0),
    "low_dig": (200, 100), "limit_down_bounce": (600, 150),
    "trend_t": (400, 150), "factor_multi": (700, 100),
    "volatility": (600, 100), "seasonality": (300, 100),
    "etf_hft": (0, 0),
}


@dataclass(frozen=True)
class Pulse:
    ts: int
    count: int
    required: int
    up: int
    down: int
    mean_bp: int
    level: int


def measure(frame, now, stock_count, fund_count):
    """每次行情换帧只扫一次。分母包含平盘，避免把成交额榜当作大盘。"""
    start, _ = clock.day_bounds(now.date())
    minute = clock.minute(now)
    stamp = int(now.timestamp())
    if minute < 570:
        return {}
    # 休市时可展示同日收盘附近的行情，但不会用于下一时段开仓。
    end = min(stamp, start + (691 if minute < 780 else 901) * 60)
    lower = max(start + (570 if minute < 780 else 780) * 60, end - 60)
    totals = {"stock": [0] * 5, "etf": [0] * 5}
    for q in frame.values():
        if not (lower <= getattr(q, "ts", 0) <= end + 5 and q.kind in totals and q.valid()):
            continue
        row = totals[q.kind]
        row[0] += 1
        row[1] += q.last > q.prev
        row[2] += q.last < q.prev
        row[3] += round(10000 * (q.last - q.prev) / q.prev)
        row[4] = max(row[4], q.ts)
    out = {}
    for kind, size, minimum in (("stock", stock_count, 200), ("etf", fund_count, 10)):
        n, up, down, total, ts = totals[kind]
        required = max(minimum, (size * 3 + 4) // 5)
        avg = total / max(1, n)
        level = round(6000 * (up - down) / max(1, n) + 4000 * max(-1, min(1, avg / 200)))
        out[kind] = Pulse(ts, n, required, up, down, round(avg), level)
    return out


@dataclass(frozen=True)
class Frame:
    quotes: dict
    pulses: dict[str, Pulse]
    opening: Book | None
    received: int

    def view(self, now, profile, *, failed=False):
        kind = "etf" if profile == "etf_hft" else "stock"
        market_cap, opening_cap = WEIGHTS.get(profile, (0, 0))
        pulse = self.pulses.get(kind)
        minute = clock.minute(now)
        stamp = int(now.timestamp())
        start, _ = clock.day_bounds(now.date())
        opened = self.opening if (kind == "stock" and self.opening and
                                  self.opening.day == now.date().isoformat()) else None
        if not market_cap:
            state = "independent" if kind == "etf" else "fixed"
        elif not clock.session(minute):
            state = "rest"
        elif failed:
            state = "stale"
        elif not pulse or pulse.count < pulse.required:
            state = "thin"
        elif (not -5 <= stamp - self.received <= 60 or not -5 <= stamp - pulse.ts <= 60
              or pulse.ts < start + (570 if minute < 780 else 780) * 60):
            state = "stale"
        else:
            state = "live"
        market_bp = round(market_cap * pulse.level / 10000) if state == "live" else 0
        info = dict(state=state, kind=kind, market_cap_bp=market_cap, market_bp=market_bp,
                    opening_cap_bp=opening_cap, opening_count=len(opened.rows) if opened else 0,
                    opening_window=570 <= minute < 610, minute=minute)
        if pulse and start <= pulse.ts <= stamp + 5:
            info.update(ts=pulse.ts, count=pulse.count, required=pulse.required, up=pulse.up,
                        down=pulse.down, mean_bp=pulse.mean_bp, level=pulse.level)
        # 全市场覆盖不足时，单只股票仍可能有可信的竞价及连续交易报价。
        can_confirm = not failed and -5 <= stamp - self.received <= 60
        return View(info, self.quotes, opened, now, can_confirm)


@dataclass(frozen=True)
class View:
    info: dict
    quotes: dict
    opening: Book | None
    now: datetime
    can_confirm: bool

    def adjustment(self, code):
        info = self.info.copy()
        q = self.quotes.get(code)
        item = self.opening.rows.get(code) if self.opening else None
        info["opening_bp"] = 0
        if item and item.confirms(q) and item.seen <= self.now.timestamp():
            info.update(opening_price=item.price, opening_volume=item.volume,
                        opening_amount=item.amount, opening_ts=item.ts)
            cap = info["opening_cap_bp"]
            if (cap and self.can_confirm and info["opening_window"]
                    and q.valid(self.now) and q.ts >= clock.day_bounds(self.now.date())[0] + 570*60):
                # 只看成交后对撮合价的承接，避免再按高开幅度给同一信号加分。
                strength = max(-1, min(1, (q.last - item.price) * 100 / item.price))
                confidence = min(1, item.amount / 3_000_000)
                minutes = 610 - info["minute"] - self.now.second / 60
                info["opening_bp"] = round(cap * strength * confidence * minutes / 40)
                info["opening_used"] = True
        return info


def apply(plan, strategy, equity, code, view, minimum):
    """仅缩放初始目标，再遵守原有单票上限、现金预留和整手约束。"""
    if view is None:
        return plan
    info = view.adjustment(code)
    old = plan["weight_bp"]
    base = plan["budget"]
    change = max(-1200, min(1200, info["market_bp"] + info["opening_bp"]))
    if change and strategy in WEIGHTS:
        weight = max(minimum, min(plan["cap_bp"], old + round(old * change / 10000)))
        budget = min(plan["available"], equity * weight // 10000) if plan["room"] else 0
        q = view.quotes.get(code)
        if q and q.ask > 0 and budget < base:
            # 金额微调不能让原来买得起一手的标的消失。
            from .account import charges, money
            amount = money(q.ask, LOT)
            one = amount + sum(charges("买入", amount))
            if budget < one <= base:
                budget = one
        plan.update(weight_bp=weight, budget=budget)
    info.update(base_weight_bp=old, base_budget=base, change_bp=change)
    plan["environment"] = info
    return plan
