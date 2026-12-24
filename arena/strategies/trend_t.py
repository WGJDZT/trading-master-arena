"""趋势与做 T：趋势持有 + 日内正 T 高抛低吸降成本。

全仓单票约束下：正 T 用部分仓位卖出、回落接回；不新增杠杆、总仓位不超初始资金。
"""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from statistics import mean

from .base import Strategy, Decision, Context
from .stock_horizon import prior_closes, swing_exit
from ..account import Fill, charges, money
from ..config import LOT


@dataclass
class TrendOrder(Decision):
    """仅供趋势做 T 逐仓撮合使用。止损仍按全部可卖股数执行。"""
    fraction: float = 1.0
    qty_limit: int = 0
    exit_base: bool = False  # 止损或底仓失效优先于当日回补


_HIGH = "冲高做T卖出 "
_COVER = "正T回落接回"


class TrendT(Strategy):
    name = "趋势做T v1.0"
    version = "1.1.0"

    def default_params(self) -> dict:
        return dict(t_frac=0.3, t_gap_bp=35, stop_bp=180,
                    trend_bp=300, ma_window=10)

    def __init__(self, params: dict | None = None):
        super().__init__(params)
        self.params = {**self.default_params(), **self.params}
        self.t_open: dict[str, tuple[int, int]] = {}  # 成交价（厘）、尚待回补股数
        self._sale_net: dict[str, tuple[int, int]] = {}  # 整笔卖出实收（分）、原减仓股数
        self._t_day = ""
        self._bought: dict[str, tuple[str, int]] = {}  # 合并持仓中当日买入的部分

    def expire(self, day: str, minute: int = 0) -> None:
        """当日未接回视作减仓，不能从昨日或重启前复活回补意向。"""
        if self._t_day != day or minute >= 900:
            self.t_open.clear()
            self._sale_net.clear()
            self._t_day = day

    def on_fill(self, f: Fill) -> None:
        """只接收已提交成交。重启时用同一逻辑重建，不向账本写额外状态。"""
        self.expire(f.day)
        code = f.code
        if f.side == "卖出":
            if (f.reason or "").startswith(_HIGH):
                self.t_open[code] = (f.price, f.qty)
                self._sale_net[code] = (f.amount - f.fee - f.stamp - f.impact, f.qty)
            else:
                self.t_open.pop(code, None)
                self._sale_net.pop(code, None)
            return
        if f.side != "买入":
            return
        day, qty = self._bought.get(code, ("", 0))
        self._bought[code] = (f.day, f.qty + (qty if day == f.day else 0))
        if f.reason == _COVER and code in self.t_open:
            price, left = self.t_open[code]
            if left > f.qty:
                self.t_open[code] = (price, left - f.qty)
                return
        self.t_open.pop(code, None)
        self._sale_net.pop(code, None)

    def cover_block(self, account, q, now, qty_limit: int, *, intent=False) -> str:
        """回落按最新价判断，净价差按本次能买到的整手数和卖一价核算。"""
        pending = self.t_open.get(q.code)
        pos = account.positions.get(q.code)
        day = now.date().isoformat()
        if not pending or not pos or self._t_day != day or not pos.sellable(day):
            return "无待回补持仓"
        if not q.valid(now):
            return "报价已过期或无效"
        sold, remaining = pending
        if q.last <= pos.cost * (10000 - self.params["stop_bp"]) // 10000:
            return "触发底仓止损"
        if q.last > sold - self.params["t_gap_bp"] * sold // 10000:
            return "等回落接回"
        if q.ask <= 0:
            # 末价达标但没有卖一时保留本轮意图，撮合记录实际未成交原因。
            return "" if intent else "无卖一报价"
        qty = min(remaining, qty_limit, account.max_position_qty(q.ask)) // LOT * LOT
        if qty < LOT:
            return "回补可用资金或数量不足一手"
        sale = self._sale_net.get(q.code)
        if sale is None:
            # 兼容只有成交价和股数的旧回补快照。
            amount = money(sold, remaining)
            sale = (amount - sum(charges("卖出", amount)), remaining)
        net, sold_qty = sale
        amount = money(q.ask, qty)
        cost = amount + sum(charges("买入", amount))
        # 交叉相乘保留分以下精度。分批接回时卖出费用按原成交均摊，买入费用逐笔计。
        if net * qty <= cost * sold_qty:
            return "卖一价扣除双边费用后无正价差"
        return ""

    def available(self, code: str, day: str, qty: int) -> int:
        bought_day, bought = self._bought.get(code, ("", 0))
        return max(0, qty - bought) if bought_day == day else qty

    def cover_reserve(self) -> int:
        """按成交价为尚待接回的股数预留本金和买入费用，单位分。"""
        total = 0
        for sold, qty in self.t_open.values():
            amount = money(sold, qty)
            total += amount + sum(charges("买入", amount))
        return total

    def tune(self, performance: dict) -> tuple[dict, str]:
        p = dict(self.params)
        notes = []
        if performance.get("trades", 0) >= 5:
            if performance.get("win_rate", 0) < 45:
                p["t_gap_bp"] = max(20, p["t_gap_bp"] - 5)
                notes.append(f"胜率偏低，做T价差门槛降至 {p['t_gap_bp']}bp")
            if performance.get("max_dd_bp", 0) > 400:
                p["stop_bp"] = max(100, p["stop_bp"] - 20)
                notes.append(f"回撤偏大，止损收紧至 {p['stop_bp']}bp")
        self.params = p
        return p, "；".join(notes) or "参数维持"

    def decide(self, ctx: Context) -> Decision:
        s, p = ctx.account, self.params
        pos = ctx.position()
        if pos:
            q = ctx.fresh(pos.code)
            if not q:
                return Decision("观望", pos.code, "无报价", "趋势跟踪", "等待行情")
            chg = (q.last / pos.cost - 1) * 10000
            stop = pos.cost * (10000 - p["stop_bp"]) // 10000
            self.expire(ctx.day, ctx.m)
            available = self.available(pos.code, ctx.day, pos.qty) if pos.sellable(ctx.day) else 0
            age = ctx.age()
            reason = "跌破趋势止损" if q.last <= stop else ""
            if not reason and age >= 5 and (ctx.m >= 870 or age > 30):
                reason = swing_exit("trend", age, ctx.m, q.last, pos.cost,
                                    prior_closes(ctx, pos.code, 11))
            if reason:
                if available < LOT:
                    return Decision("观望", pos.code, "T+1 锁仓", "底仓退出", "剩余部分当日不可卖")
                return TrendOrder("卖出", pos.code, reason, "底仓退出",
                                  f"已跨 {age} 个交易日 · {reason} · 可卖 {available} 股",
                                  qty_limit=available, exit_base=True)
            # 当天未触发底仓退出才可以接回。未成交不会丢失意向。
            if pos.code in self.t_open:
                sold, remaining = self.t_open[pos.code]
                blocked = self.cover_block(s, q, ctx.now, remaining, intent=True)
                if blocked:
                    return Decision("观望", pos.code, blocked, "正T等待",
                                    f"成交价 {sold/1000:.3f}，回落门槛 {p['t_gap_bp']}bp，待补 {remaining} 股")
                offer = f"买 {q.ask/1000:.3f}" if q.ask > 0 else "等待卖一报价"
                return TrendOrder("买入", pos.code, _COVER, "正T回补",
                                  f"卖 {sold/1000:.3f} → {offer}，待补 {remaining} 股",
                                  qty_limit=remaining)
            # 冲高做T：卖出部分仓位
            if chg >= p["trend_bp"] and pos.qty >= 200 and available >= LOT:
                frac = p["t_frac"]
                if not isinstance(frac, (int, float)) or not isfinite(frac) or not 0 < frac < 1:
                    return Decision("观望", pos.code, "做T比例无效", "正T高抛", "未提交减仓")
                return TrendOrder("卖出", pos.code, f"{_HIGH}{frac * 100:g}%", "正T高抛",
                                  f"浮盈 {chg:+.0f}bp，卖价 {q.bid/1000:.3f}",
                                  fraction=frac, qty_limit=available)
            return Decision("观望", pos.code, "趋势持有", "趋势跟踪",
                            f"成本 {pos.cost/1000:.3f}，现价 {q.last/1000:.3f} ({chg:+.0f}bp)",
                            f"止损 {stop/1000:.3f}")

        if not (575 <= ctx.m < 870):
            return Decision("观望", "", "非交易窗口", "等待", "09:35-14:30 选股")
        picks = []
        for code, q in ctx.quotes.items():
            if not q.valid(ctx.now):
                continue
            bars = ctx.bars.get(code, [])
            if len(bars) < p["ma_window"] + 1:
                continue
            ma = mean([b["close"] for b in bars[-p["ma_window"]:]])
            if q.last > ma and q.last >= q.vwap:
                picks.append((q.last / ma, code, q))
        if not picks:
            return Decision("观望", "", "无趋势标的", "趋势筛选", "未找到站上均线且高于均价的标的")
        picks.sort(reverse=True)
        _, code, q = picks[0]
        return Decision("买入", code, "站上均线，趋势建仓", "趋势买入",
                        f"{code} {q.last/1000:.3f} 站上 MA{p['ma_window']}",
                        f"止损 {q.ask*(10000-p['stop_bp'])//10000/1000:.3f}")
