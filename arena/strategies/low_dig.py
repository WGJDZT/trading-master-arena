"""低位挖掘：20 日区间分位低、贴 MA10/MA20 企稳低吸。

本个体专门验证「日线相对低位」这一假设是否长期有效，
它不是全局纪律：其他个体可以追高、打板、做突破，互不干扰。
"""
from __future__ import annotations

from statistics import mean

from .base import Strategy, Decision, Context
from .stock_horizon import prior_closes, swing_exit


class LowDig(Strategy):
    name = "低位挖掘 v1.0"
    version = "1.1.0"

    def default_params(self) -> dict:
        return dict(lookback=20, max_pct=35, ma_tol_bp=60,
                    stop_bp=250, target_bp=600, min_amount=5_000_000)

    def __init__(self, params: dict | None = None):
        super().__init__(params)
        self.params = {**self.default_params(), **self.params}
        self._other = ""

    def tune(self, performance: dict) -> tuple[dict, str]:
        p = dict(self.params)
        notes = []
        if performance.get("trades", 0) >= 5:
            wr = performance.get("win_rate", 0)
            if wr < 40:
                p["max_pct"] = max(15, p["max_pct"] - 5)
                notes.append(f"胜率 {wr}%，分位上限收紧至 {p['max_pct']}%")
            if performance.get("max_dd_bp", 0) > 500:
                p["stop_bp"] = max(150, p["stop_bp"] - 25)
                notes.append(f"回撤偏大，止损收紧至 {p['stop_bp']}bp")
        self.params = p
        return p, "；".join(notes) or "参数维持"

    def _setup(self, bars: list[dict], q) -> tuple[bool, str, dict]:
        p = self.params
        closes = [b["close"] for b in bars[-p["lookback"]:]]
        if len(closes) < p["lookback"]:
            return False, "历史不足", {}
        hi, lo = max(closes), min(closes)
        pct = (q.last - lo) / max(1, hi - lo) * 100
        ma10 = mean([b["close"] for b in bars[-10:]])
        ma20 = mean(closes)
        near_ma = min(abs(q.last / ma10 - 1), abs(q.last / ma20 - 1)) * 10000
        detail = dict(pct=round(pct, 1), ma10=ma10, ma20=ma20, hi=hi, lo=lo)
        if pct > p["max_pct"]:
            return False, f"分位 {pct:.0f}% 高于上限 {p['max_pct']}%", detail
        if near_ma > p["ma_tol_bp"]:
            return False, f"偏离均线 {near_ma:.0f}bp", detail
        if q.amount < p["min_amount"]:
            return False, "成交额不足", detail
        return True, f"分位 {pct:.0f}%，贴 MA10/MA20（{near_ma:.0f}bp）", detail

    def decide(self, ctx: Context) -> Decision:
        s, p = ctx.account, self.params
        pos = ctx.position()
        if pos:
            q = ctx.fresh(pos.code)
            if not q:
                return Decision("观望", pos.code, "无有效报价", "持仓跟踪", "等待行情")
            stop = pos.cost * (10000 - p["stop_bp"]) // 10000
            target = pos.cost * (10000 + p["target_bp"]) // 10000
            if not pos.sellable(ctx.day):
                return Decision("观望", pos.code, "T+1 锁仓", "低位持仓",
                                f"失效线 {stop/1000:.3f} · 目标 {target/1000:.3f}")
            age = ctx.age()
            if q.last >= target:
                return Decision("卖出", pos.code, "达到波段目标", "止盈",
                                f"目标 {target/1000:.3f} 已达成",
                                review_entry=age < 20 or (age == 20 and ctx.m < 870))
            if q.last <= stop:
                return Decision("卖出", pos.code, "跌破日线失效线", "止损",
                                f"现价 {q.last/1000:.3f} ≤ {stop/1000:.3f}")
            if age >= 5 and (ctx.m >= 870 or age > 20):
                # 复用上一帧入场轮已经选出的真实候选。仅重验一只，不在逐仓轮重复扫全市场。
                other = self._other
                alt = ctx.fresh(other) if other and other not in s.positions else None
                alternative = bool(alt and alt.ask > 0 and
                                   self._setup(ctx.bars.get(other, []), alt)[0])
                reason = swing_exit("low", age, ctx.m, q.last, pos.cost,
                                    prior_closes(ctx, pos.code, 5), alternative)
                if reason:
                    return Decision("卖出", pos.code, reason, "持仓效率",
                                    f"已跨 {age} 个交易日 · {reason}" +
                                    (f" · 另有候选 {other}" if alternative else ""),
                                    review_entry=age < 20)
            return Decision("观望", pos.code, "持有待涨", "低位持仓",
                            f"成本 {pos.cost/1000:.3f} · 目标 {target/1000:.3f}",
                            f"失效线 {stop/1000:.3f}")

        best = None
        for code, q in ctx.quotes.items():
            if not q.valid(ctx.now):
                continue
            ok, why, detail = self._setup(ctx.bars.get(code, []), q)
            if ok and (best is None or detail["pct"] < best[0]):
                best = (detail["pct"], code, q, detail)
        if best:
            self._other = best[1]
        if not best:
            return Decision("观望", "", "无日线相对低位标的", "低位筛选",
                            "当前无标的满足分位与均线双重条件")
        _, code, q, d = best
        stop = q.ask * (10000 - p["stop_bp"]) // 10000
        target = q.ask * (10000 + p["target_bp"]) // 10000
        return Decision("买入", code, "日线低位企稳，按可用预算低吸", "低位挖掘",
                        f"{code} 分位 {d['pct']}%，现价 {q.last/1000:.3f}",
                        f"目标 {target/1000:.3f} · 失效线 {stop/1000:.3f}")
