"""量化策略适配器。按原引擎排名选股，逐仓评估风险和持有依据。"""
from __future__ import annotations

from datetime import date

from .base import Strategy, Decision, Context
from .quant_holding import DailyReview, WINDOWS
from .. import quant


class QuantStrategy(Strategy):
    name = "量化引擎适配器"

    def default_params(self) -> dict:
        return dict(engine="factor_multi", target_bp=400, stop_bp=200)

    def __init__(self, params: dict | None = None):
        super().__init__(params)
        self.params = {**self.default_params(), **self.params}
        self._daily = None
        if self.params["engine"] in WINDOWS:
            self.version = "1.1.0"

    def _review(self, ctx):
        # 共享日线每帧只浅复制外层字典，刷新后各代码列表换新。保留上次快照引用，
        # 避免列表 id 被复用。多仓、重复开仓轮共用本次选股与复核结果。
        daily = self._daily
        engine = self.params["engine"]
        universe = tuple(self.params.get("universe") or ())
        if (daily is None or daily.day != ctx.day or daily.engine != engine
                or daily.universe != universe or not daily.same_bars(ctx.bars)):
            self._daily = DailyReview(engine, ctx.day, ctx.bars, universe)
            self._picks = None
            self._vol_checked = set()
        else:
            daily.bars = ctx.bars
        return self._daily

    def _ranked(self, ctx):
        p = self.params
        if p["engine"] not in WINDOWS:
            scores = quant.run(p["engine"], ctx.bars, quotes=ctx.quotes, universe=p.get("universe"))
            return sorted(((v, c) for c, v in scores.items() if v > 0), reverse=True)
        daily = self._review(ctx)
        if daily.engine == "volatility":
            # 每只股票分位独立。只计算新进入视野的票，逐轮剔除已选标的。
            unseen = ctx.quotes.keys() - self._vol_checked
            if unseen:
                data = {c: ctx.bars[c] for c in unseen if c in ctx.bars}
                scores = quant.run(daily.engine, data, quotes=ctx.quotes, universe=daily.universe)
                more = [(v, c) for c, v in scores.items() if v > 0]
                self._picks = sorted((self._picks or []) + more, reverse=True)
                self._vol_checked.update(unseen)
            return [item for item in self._picks or () if item[1] in ctx.quotes]
        if self._picks is None:
            scores = quant.run(daily.engine, ctx.bars, day=ctx.day,
                               today=date.fromisoformat(ctx.day), universe=daily.universe)
            self._picks = sorted(((v, c) for c, v in scores.items() if v > 0), reverse=True)
        return self._picks

    def tune(self, performance: dict) -> tuple[dict, str]:
        p = dict(self.params)
        notes = []
        if performance.get("trades", 0) >= 5:
            wr = performance.get("win_rate", 0)
            if wr < 40:
                p["target_bp"] = min(800, p["target_bp"] + 50)
                notes.append(f"胜率 {wr}%，目标提高到 {p['target_bp']}bp")
            if performance.get("max_dd_bp", 0) > 400:
                p["stop_bp"] = max(100, p["stop_bp"] - 20)
                notes.append(f"回撤偏大，止损收紧到 {p['stop_bp']}bp")
        self.params = p
        return p, "；".join(notes) or "参数维持"

    def decide(self, ctx: Context) -> Decision:
        s, p = ctx.account, self.params
        pos = ctx.position()
        if pos:
            q = ctx.fresh(pos.code)
            if not q:
                return Decision("观测", pos.code, "无报价", "量化持仓", "等待行情")
            chg = (q.last / pos.cost - 1) * 10000
            target = pos.cost * (10000 + p["target_bp"]) // 10000
            stop = pos.cost * (10000 - p["stop_bp"]) // 10000
            if not pos.sellable(ctx.day):
                return Decision("观望", pos.code, "T+1 锁仓", "量化持仓",
                                f"目标 {target/1000:.3f} · 失效 {stop/1000:.3f}")
            if q.last >= target:
                return Decision("卖出", pos.code, "量化目标达成", "量化止盈",
                                f"{chg:+.0f}bp", review_entry=q.last > max(stop, q.vwap * 97 // 100))
            if q.last <= stop or q.last <= q.vwap * 97 // 100:
                return Decision("卖出", pos.code, "量化止损/趋势破坏", "量化止损",
                                f"{chg:+.0f}bp")
            if p["engine"] in WINDOWS:
                age = ctx.age()
                if age >= WINDOWS[p["engine"]][0]:
                    reason = self._review(ctx).exit_reason(pos.code, age)
                    if reason:
                        # 跌出前一成的股票不可能仍是多因子首名，不再重复计算整个截面。
                        return Decision("卖出", pos.code, reason, "量化持仓复核",
                                        f"持有 {age} 个交易日 · {chg:+.0f}bp",
                                        review_entry=p["engine"] != "factor_multi")
            return Decision("观望", pos.code, "持有", "量化持仓", f"{chg:+.0f}bp")

        if not (580 <= ctx.m < 880):
            return Decision("观望", "", "非交易窗口", f"引擎 {p['engine']}", "等待信号")
        ranked = self._ranked(ctx)
        if not ranked:
            return Decision("观望", "", "引擎无多头信号", f"引擎 {p['engine']}",
                            "账户只做多，无多头信号时观望")
        _, code = ranked[0]
        if p["engine"] == "factor_multi" and code in s.positions:
            return Decision("观望", code, "排名第一已持仓", "引擎 factor_multi",
                            f"{code} 已持仓，不递补次名")
        q = ctx.fresh(code)
        if not q:
            return Decision("观望", code, "标的不可买", f"引擎 {p['engine']}", "行情缺失")
        return Decision("买入", code, f"{p['engine']} 信号最高", f"引擎 {p['engine']}",
                        f"{code} {q.last/1000:.3f}",
                        f"目标 {q.ask*(10000+p['target_bp'])//10000/1000:.3f} · "
                        f"失效 {q.ask*(10000-p['stop_bp'])//10000/1000:.3f}")
