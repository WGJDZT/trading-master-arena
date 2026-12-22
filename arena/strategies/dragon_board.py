"""龙头打板：涨停/连板接力，追最强封板。

模拟仓放开风格约束后，本个体不再是「对照实验组」，而是正式参赛者：
允许追涨停、追连板、追日线高位，验证极限追涨的长期收益与回撤。
"""
from __future__ import annotations

from .base import Strategy, Decision, Context
from .stock_horizon import short_decision


class DragonBoard(Strategy):
    name = "龙头打板 v2.0"
    version = "1.1.0"

    def default_params(self) -> dict:
        return dict(min_pct=700, max_pct=1005, stop_bp=-500, max_hold_days=1)

    def __init__(self, params: dict | None = None):
        super().__init__(params)
        self.params = {**self.default_params(), **self.params}

    def tune(self, performance: dict) -> tuple[dict, str]:
        p = dict(self.params)
        notes = []
        if performance.get("trades", 0) >= 5 and performance.get("win_rate", 0) < 35:
            p["min_pct"] = min(990, p["min_pct"] + 50)
            notes.append(f"胜率 {performance['win_rate']}% 过低，提高打板涨幅门槛至 {p['min_pct']/100:.1f}%")
        self.params = p
        return p, "；".join(notes) or "参数维持"

    def decide(self, ctx: Context) -> Decision:
        s, p = ctx.account, self.params
        pos = ctx.position()
        if pos:
            return short_decision("dragon", ctx, pos, p)

        if not (570 <= ctx.m < 880):
            return Decision("观望", "", "非打板窗口", "等待机会", "09:30-14:40 监测")
        board = []
        for code, q in ctx.quotes.items():
            if not q.valid(ctx.now) or q.prev <= 0:
                continue
            chg = (q.last / q.prev - 1) * 10000
            if p["min_pct"] <= chg <= p["max_pct"] and q.last >= q.ask:
                bars = ctx.bars.get(code, [])
                streak = 0
                for b in reversed(bars[:-1]):
                    if b["close"] > 0 and b["close"] >= b["high"] * 0.995:
                        streak += 1
                    else:
                        break
                # 同样符合入场条件时优先有卖一的标的。封死的票仍可备案，不能挤掉可成交的票。
                board.append((q.ask > 0, streak, chg, code, q))
        if not board:
            return Decision("观望", "", "无强势涨停标的", "打板监测", "未发现符合条件标的")
        board.sort(reverse=True)
        _, _, chg, code, q = board[0]
        return Decision("买入", code, f"涨停接力，涨幅 {chg/100:.1f}%", "打板买入",
                        f"{code} 现价 {q.last/1000:.3f}，封板强度 {chg/100:.2f}%",
                        f"次日失效线 {q.ask*(10000+p['stop_bp'])//10000/1000:.3f}")
