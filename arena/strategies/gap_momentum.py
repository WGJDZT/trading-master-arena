"""竞价高开追击：集合竞价高开、开盘不破均价、放量追入。

开盘半小时的动量打法；允许高开 8% 甚至一字板附近，不设高位过滤。
"""
from __future__ import annotations

from .base import Strategy, Decision, Context
from .stock_horizon import short_decision


class GapMomentum(Strategy):
    name = "竞价高开 v1.0"
    version = "1.1.0"

    def default_params(self) -> dict:
        return dict(min_gap_bp=200, max_gap_bp=1000, window=(570, 610),
                    min_amount=3_000_000, target_bp=350, stop_bp=200)

    def __init__(self, params: dict | None = None):
        super().__init__(params)
        self.params = {**self.default_params(), **self.params}

    def tune(self, performance: dict) -> tuple[dict, str]:
        p = dict(self.params)
        notes = []
        if performance.get("trades", 0) >= 5:
            if performance.get("win_rate", 0) < 40:
                p["min_gap_bp"] = min(600, p["min_gap_bp"] + 50)
                notes.append(f"胜率偏低，高开门槛提高到 {p['min_gap_bp']}bp")
            if performance.get("max_dd_bp", 0) > 450:
                p["stop_bp"] = max(100, p["stop_bp"] - 20)
                notes.append(f"回撤偏大，止损收紧至 {p['stop_bp']}bp")
        self.params = p
        return p, "；".join(notes) or "参数维持"

    def decide(self, ctx: Context) -> Decision:
        s, p = ctx.account, self.params
        pos = ctx.position()
        if pos:
            return short_decision("gap", ctx, pos, p)

        w = p["window"]
        if not (w[0] <= ctx.m < w[1]):
            return Decision("观望", "", "非竞价追击窗口", "等待",
                            "09:30-10:10 监测高开动量")
        picks = []
        for code, q in ctx.quotes.items():
            if not q.valid(ctx.now) or q.prev <= 0 or q.opening <= 0:
                continue
            gap = (q.opening / q.prev - 1) * 10000
            if not (p["min_gap_bp"] <= gap <= p["max_gap_bp"]):
                continue
            if q.amount < p["min_amount"] or q.last < q.vwap:
                continue
            if q.last < q.opening * 995 // 1000:   # 破开盘价不追
                continue
            hold = (q.last - q.vwap) * 10000 // max(1, q.vwap)
            picks.append((gap + hold, code, q, gap, hold))
        if not picks:
            return Decision("观望", "", "无强势高开标的", "竞价监测",
                            "未出现高开且不破均价、不破开盘价的票")
        picks.sort(reverse=True)
        _, code, q, gap, hold = picks[0]
        return Decision("买入", code, f"竞价高开 {gap/100:.2f}%，开盘强势", "竞价追击",
                        f"{code} 开盘 {q.opening/1000:.3f} → 现价 {q.last/1000:.3f}，"
                        f"高于均价 {hold}bp",
                        f"目标 {q.ask*(10000+p['target_bp'])//10000/1000:.3f} · "
                        f"失效 {q.ask*(10000-p['stop_bp'])//10000/1000:.3f}")
