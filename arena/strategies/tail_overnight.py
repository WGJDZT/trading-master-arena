"""尾盘建仓 → 次日带溢价出清。

模拟仓放开风格约束：不再要求「日线相对低位」，不再禁止追涨停/高位；
只保留尾盘相对均价强势这一策略自身信号，以及 ±10% 主板的市场制度。
"""
from __future__ import annotations

from .base import Strategy, Decision, Context
from .stock_horizon import short_decision
from ..config import TAIL_WINDOW


class TailOvernight(Strategy):
    name = "尾盘隔夜 v2.0"
    version = "1.1.0"

    def default_params(self) -> dict:
        return dict(target_bp=80, stop_bp=60, max_hold_days=1,
                    min_turnover_bp=30, min_amount=5_000_000, min_strength_bp=0)

    def __init__(self, params: dict | None = None):
        super().__init__(params)
        self.params = {**self.default_params(), **self.params}

    def tune(self, performance: dict) -> tuple[dict, str]:
        """复盘自优化：胜率低则提高次日溢价目标；回撤大则收紧止损。"""
        p = dict(self.params)
        notes = []
        wr, dd = performance.get("win_rate", 0), performance.get("max_dd_bp", 0)
        if performance.get("trades", 0) >= 5:
            if wr < 40:
                p["target_bp"] = min(150, p["target_bp"] + 10)
                notes.append(f"胜率 {wr}% 偏低，溢价目标 {p['target_bp']}bp")
            elif wr > 60:
                p["target_bp"] = max(40, p["target_bp"] - 10)
                notes.append(f"胜率 {wr}% 较高，溢价目标下调 {p['target_bp']}bp")
            if dd > 300:
                p["stop_bp"] = max(30, p["stop_bp"] - 10)
                notes.append(f"回撤 {dd}bp 偏大，止损收紧至 {p['stop_bp']}bp")
        self.params = p
        return p, "；".join(notes) or "参数维持"

    def decide(self, ctx: Context) -> Decision:
        s, p = ctx.account, self.params
        pos = ctx.position()

        # --- 持仓管理：次日带溢价出清 ---
        if pos:
            return short_decision("tail", ctx, pos, p)

        # --- 空仓：只在尾盘窗口择股，允许任何涨幅/分位 ---
        if not (TAIL_WINDOW[0] <= ctx.m < TAIL_WINDOW[1]):
            return Decision("观望", "", "非尾盘买入窗口", "等待尾盘",
                            f"当前 {ctx.m//60:02d}:{ctx.m%60:02d}，14:50 起选股")
        cands = []
        for code, q in ctx.quotes.items():
            if not q.valid(ctx.now) or q.amount < p["min_amount"]:
                continue
            bars = ctx.bars.get(code, [])
            if len(bars) < 6:
                continue
            # 唯一的入场信号：尾盘强于当日均价。涨停、高位、连板一律不排除。
            strength = (q.last - q.vwap) * 10000 // max(1, q.vwap)
            if strength < p["min_strength_bp"]:
                continue
            pir = (q.last - q.low) / max(1, q.high - q.low)
            cands.append((-strength, code, q, pir, strength))
        if not cands:
            return Decision("观望", "", "尾盘无强势标的", "尾盘筛选",
                            "未找到站上当日均价的标的")
        cands.sort()
        _, code, q, pir, strength = cands[0]
        return Decision("买入", code, "尾盘相对均价强势，全仓建仓", "尾盘买入",
                        f"{code} {q.last/1000:.3f}，均价 {q.vwap/1000:.3f}，"
                        f"强势 +{strength}bp，日内分位 {pir*100:.0f}%",
                        f"次日目标 {q.ask*(10000+p['target_bp'])//10000/1000:.3f} · "
                        f"失效 {q.ask*(10000-p['stop_bp'])//10000/1000:.3f}")
