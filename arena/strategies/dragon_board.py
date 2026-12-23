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
    entry_label = "涨停接力"

    def default_params(self) -> dict:
        return dict(min_pct=700, max_pct=1005, stop_bp=-500, max_hold_days=1)

    def __init__(self, params: dict | None = None):
        super().__init__(params)
        self.params = {**self.default_params(), **self.params}

    def _next_threshold(self):
        return min(990, self.params["min_pct"] + 50)

    def tune(self, performance: dict) -> tuple[dict, str]:
        p = dict(self.params)
        notes = []
        if performance.get("trades", 0) >= 5 and performance.get("win_rate", 0) < 35:
            p["min_pct"] = self._next_threshold()
            if p["min_pct"] != self.params["min_pct"]:
                notes.append(f"胜率 {performance['win_rate']}% 过低，提高打板涨幅门槛至 {p['min_pct']/100:.1f}%")
        self.params = p
        return p, "；".join(notes) or "参数维持"

    def _change_bp(self, q):
        return (q.last / q.prev - 1) * 10000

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
            chg = self._change_bp(q)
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
        return Decision("买入", code, f"{self.entry_label}，涨幅 {chg/100:.1f}%", "打板买入",
                        f"{code} 现价 {q.last/1000:.3f}，封板强度 {chg/100:.2f}%",
                        f"次日失效线 {q.ask*(10000+p['stop_bp'])//10000/1000:.3f}")


class FullBoard(DragonBoard):
    """独立选手。沿用打板的择优、持有和退出逻辑，仓位由撮合层逐笔核定。"""
    name = "全仓打板"
    entry_label = "全仓打板"

    def default_params(self) -> dict:
        return {**super().default_params(), "max_pct": 980}

    def _change_bp(self, q):
        # 先计算整数价差，避免 9.80% 在浮点相减后略高于入场上界。
        return (q.last - q.prev) * 10000 / q.prev

    def _next_threshold(self):
        # 每次只提高一个完整步长，防止多轮复盘后门槛追平或越过上界。
        current = self.params["min_pct"]
        return current + 50 if current + 50 < self.params["max_pct"] else current
