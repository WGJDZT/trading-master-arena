"""突破追涨：创 N 日新高 + 放量 + 站上均价的强势动量追击。

放开风格约束后新增的激进个体：涨幅 3~9.5%、日线高位、涨停边缘一律不排除，
专门验证「追强」在 T+1 全仓单票制度下能否长期跑赢低吸。
"""
from __future__ import annotations

from statistics import mean

from .base import Strategy, Decision, Context
from .stock_horizon import short_decision


class MomentumBreak(Strategy):
    name = "突破追涨 v1.0"
    version = "1.1.0"

    def default_params(self) -> dict:
        return dict(lookback=20, min_chg_bp=300, max_chg_bp=1000,
                    vol_ratio=1.1, min_amount=8_000_000,
                    target_bp=500, stop_bp=250)

    def __init__(self, params: dict | None = None):
        super().__init__(params)
        self.params = {**self.default_params(), **self.params}

    def tune(self, performance: dict) -> tuple[dict, str]:
        p = dict(self.params)
        notes = []
        if performance.get("trades", 0) >= 5:
            if performance.get("win_rate", 0) < 40:
                p["min_chg_bp"] = min(700, p["min_chg_bp"] + 50)
                notes.append(f"胜率偏低，涨幅门槛提高至 {p['min_chg_bp']}bp")
            if performance.get("max_dd_bp", 0) > 500:
                p["stop_bp"] = max(120, p["stop_bp"] - 25)
                notes.append(f"回撤偏大，止损收紧至 {p['stop_bp']}bp")
        self.params = p
        return p, "；".join(notes) or "参数维持"

    def decide(self, ctx: Context) -> Decision:
        s, p = ctx.account, self.params
        pos = ctx.position()
        if pos:
            return short_decision("break", ctx, pos, p)

        if not (575 <= ctx.m < 870):
            return Decision("观望", "", "非追涨窗口", "等待", "09:35-14:30 监测突破")
        picks = []
        for code, q in ctx.quotes.items():
            if not q.valid(ctx.now) or q.prev <= 0:
                continue
            chg = (q.last / q.prev - 1) * 10000
            if not (p["min_chg_bp"] <= chg <= p["max_chg_bp"]):
                continue
            if q.amount < p["min_amount"] or q.last < q.vwap:
                continue
            bars = ctx.bars.get(code, [])
            if len(bars) < p["lookback"] + 1:
                continue
            hist = bars[-p["lookback"] - 1:-1]
            hi = max(b["high"] for b in hist)
            if q.last < hi * 998 // 1000:      # 接近/创 20 日新高
                continue
            avg_vol = mean([b["volume"] for b in hist[-5:]]) or 1
            vr = q.volume / avg_vol
            if vr < p["vol_ratio"]:
                continue
            score = chg + (q.last - q.vwap) * 10000 // max(1, q.vwap) + int(vr * 100)
            picks.append((score, code, q, chg, vr, hi))
        if not picks:
            return Decision("观望", "", "无放量突破标的", "突破监测",
                            "未出现创新高且站上均价的强势票")
        picks.sort(reverse=True)
        _, code, q, chg, vr, hi = picks[0]
        return Decision("买入", code, f"放量突破 20 日新高，涨幅 {chg/100:.2f}%", "突破买入",
                        f"{code} 现价 {q.last/1000:.3f} ≥ 前高 {hi/1000:.3f}，量比 {vr:.2f}",
                        f"目标 {q.ask*(10000+p['target_bp'])//10000/1000:.3f} · "
                        f"失效 {q.ask*(10000-p['stop_bp'])//10000/1000:.3f}")
