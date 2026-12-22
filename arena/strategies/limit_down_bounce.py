"""跌停反核：连续下挫 / 盘中触及跌停后开板，博超跌反弹。

「允许一切发生」下的另一侧极端：不回避跌停、高位回撤、破位票，
专门验证反向接飞刀在 ±10% 制度下的收益分布。
"""
from __future__ import annotations

from datetime import date
from math import isfinite

from .base import Strategy, Decision, Context
from .stock_horizon import short_decision


def _prior_days(ctx: Context, count: int) -> list[str]:
    """共享库中交易日前最近的交易日，按新到旧排列。只读每只股票的日线尾部。"""
    days = set()
    for bars in ctx.bars.values():
        seen = 0
        for bar in reversed(bars):
            day = bar.get("day")
            if not isinstance(day, str) or not day:
                break
            if day >= ctx.day:
                continue
            if day not in days:
                try:
                    if date.fromisoformat(day).isoformat() != day:
                        break
                except ValueError:
                    break
                days.add(day)
            seen += 1
            if seen == count:
                break
    return sorted(days, reverse=True)[:count]


def _base_close(bars: list[dict], today: str, days: list[str], count: int) -> float | None:
    """缺日、缺收盘或日线未完成时跳过该股，不能把更早的价格补进窗口。"""
    if count < 1 or len(bars) < count:
        return None
    # 兼容完全无日期的旧样本，末根按当日占位处理。
    legacy = "day" not in bars[-1] and all("day" not in b for b in bars)
    if not legacy and len(days) < count:
        return None
    seen = 0
    for bar in reversed(bars[:-1] if legacy else bars):
        if not legacy:
            day = bar.get("day")
            if not isinstance(day, str):
                return None
            if day >= today:
                continue
            if day != days[seen]:
                return None
        close = bar.get("close")
        if (bar.get("partial") or not isinstance(close, (int, float))
                or not isfinite(close) or close <= 0):
            return None
        seen += 1
        if seen == count:
            return close
    return None


class LimitDownBounce(Strategy):
    name = "跌停反核 v1.0"
    version = "1.1.0"

    def default_params(self) -> dict:
        return dict(drop_days=3, drop_bp=-700, rebound_bp=60,
                    min_amount=5_000_000, target_bp=350, stop_bp=220)

    def __init__(self, params: dict | None = None):
        super().__init__(params)
        self.params = {**self.default_params(), **self.params}

    def tune(self, performance: dict) -> tuple[dict, str]:
        p = dict(self.params)
        notes = []
        if performance.get("trades", 0) >= 5:
            if performance.get("win_rate", 0) < 35:
                p["rebound_bp"] = min(250, p["rebound_bp"] + 30)
                notes.append(f"胜率偏低，开板反弹确认提高到 {p['rebound_bp']}bp")
            if performance.get("max_dd_bp", 0) > 500:
                p["stop_bp"] = max(120, p["stop_bp"] - 25)
                notes.append(f"回撤偏大，止损收紧至 {p['stop_bp']}bp")
        self.params = p
        return p, "；".join(notes) or "参数维持"

    def decide(self, ctx: Context) -> Decision:
        s, p = ctx.account, self.params
        pos = ctx.position()
        if pos:
            return short_decision("reverse", ctx, pos, p)

        if not (585 <= ctx.m < 870):
            return Decision("观望", "", "非反核窗口", "等待", "09:45-14:30 监测开板")
        days = _prior_days(ctx, p["drop_days"])
        picks = []
        for code, q in ctx.quotes.items():
            if not q.valid(ctx.now) or q.prev <= 0 or q.amount < p["min_amount"]:
                continue
            base = _base_close(ctx.bars.get(code, []), ctx.day, days, p["drop_days"])
            if base is None:
                continue
            drop = (q.last / base - 1) * 10000
            touched = q.low <= q.limit_down * 1002 // 1000
            opened = q.last > q.limit_down * (10000 + p["rebound_bp"]) // 10000
            rebound = (q.last / max(1, q.low) - 1) * 10000
            if not ((drop <= p["drop_bp"] or touched) and opened and rebound >= p["rebound_bp"]):
                continue
            if q.last < q.vwap * 985 // 1000:
                continue
            score = rebound - drop // 4
            picks.append((score, code, q, drop, rebound, touched))
        if not picks:
            return Decision("观望", "", "无开板反核标的", "反核监测",
                            "未出现跌停开板或深跌后企稳的票")
        picks.sort(reverse=True)
        _, code, q, drop, rebound, touched = picks[0]
        return Decision("买入", code, "跌停开板/深跌企稳，全仓反核", "反核买入",
                        f"{code} {q.last/1000:.3f}，{p['drop_days']}日跌幅 {drop/100:.2f}%，"
                        f"自低点反弹 {rebound:.0f}bp{' · 曾触跌停' if touched else ''}",
                        f"目标 {q.ask*(10000+p['target_bp'])//10000/1000:.3f} · "
                        f"失效 {q.ask*(10000-p['stop_bp'])//10000/1000:.3f}")
