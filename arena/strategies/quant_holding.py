"""量化持仓的日线复核。只使用交易日之前已结束的日线，复核不设置强制到期日。"""
from __future__ import annotations

from datetime import date
from functools import cached_property
from statistics import mean, stdev

from .. import quant
from ..quant import factor_multi, volatility


WINDOWS = {
    "factor_multi": (3, 10),
    "pair_trading": (3, 15),
    "volatility": (5, 20),
    "seasonality": (3, 15),
}


class DailyReview:
    """一份日线快照共享一次截面计算。低波仅查当前持股，配对仅查两条腿。"""

    def __init__(self, engine, day, bars, universe=None):
        self.engine, self.day = engine, day
        self.bars = bars
        self.universe = tuple(universe or ())
        self._signals = {}

    def same_bars(self, bars):
        if bars is self.bars:
            return True
        # 保留引擎使用的代码顺序（配对腿和截面同分排序均有顺序语义）。
        return len(bars) == len(self.bars) and all(
            a == b and left is right
            for (a, left), (b, right) in zip(bars.items(), self.bars.items())
        )

    @cached_property
    def cutoff(self):
        # 按日线库最新完整交易日对齐。停牌标的不拿旧日线参与轮出。
        latest = ""
        for rows in self.bars.values():
            for row in reversed(rows):
                stamp = row.get("day")
                if isinstance(stamp, str) and stamp < self.day and not row.get("partial"):
                    latest = max(latest, stamp)
                    break
        return latest

    def _sample(self, code, length):
        rows = factor_multi._window(self.bars.get(code, ()), length, self.day)
        if (not self.cutoff or not rows or rows[-1].get("day") != self.cutoff
                or any(not isinstance(r.get("close"), int) or r["close"] <= 0 for r in rows)):
            return []
        return rows

    @cached_property
    def leaders(self):
        pool = {}
        for code in self.universe or self.bars:
            rows = self._sample(code, 21)
            if len(rows) == 21 and all(isinstance(r.get("volume"), int) and r["volume"] >= 0
                                        for r in rows[-20:]):
                pool[code] = rows
        if len(pool) < 2:
            return {}
        # 保留现有四因子及其等权合成。持有用前一成作缓冲，开仓仍只取第一。
        return factor_multi.signal(pool, top_n=(len(pool) + 9) // 10, day=self.day)

    def _pair(self, code):
        if len(self.universe) != 2 or code != self.universe[0]:
            return None
        a, b = ({r["day"]: r["close"] for r in self._sample(c, 260)}
                for c in self.universe)
        days = sorted(a.keys() & b.keys())[-61:]
        if len(days) != 61:
            return None
        series = [a[d] / b[d] for d in days]
        window = series[:-1]
        sigma = stdev(window)
        if not sigma:
            return None
        weak = a[days[-1]] * 5 < sum(a[d] for d in days[-5:])
        return (series[-1] - mean(window)) / sigma, weak

    def _signal(self, code):
        if self.engine == "pair_trading":
            return self._pair(code)
        if self.engine == "volatility":
            rows = self._sample(code, 141)
            if len(rows) >= 25:
                return volatility._percentile(tuple(r["close"] for r in rows), 20)
            return None
        rows = self._sample(code, 21)
        if len(rows) != 21:
            return None
        last = rows[-1]["close"]
        weak = last * 5 < sum(r["close"] for r in rows[-5:])
        if self.engine == "factor_multi":
            if code not in self.leaders:
                return None
            return bool(self.leaders[code]), weak
        bullish = quant.run("seasonality", {code: rows}, today=date.fromisoformat(self.day))[code]
        return bool(bullish), last > rows[0]["close"], weak

    def exit_reason(self, code, age):
        early, late = WINDOWS[self.engine]
        if age < early:
            return ""
        if code not in self._signals:
            self._signals[code] = self._signal(code)
        value = self._signals[code]
        if value is None:
            return ""
        if self.engine == "pair_trading":
            z, weak = value
            # 只做多 A 腿，价比回归时其自身仍走强可继续持有。
            if z >= -0.5 and (weak or age >= late):
                return f"配对价比回归 Z={z:+.2f}"
            if age >= late and z >= -2 and weak:
                return f"配对偏离收窄且多头转弱 Z={z:+.2f}"
        elif self.engine == "volatility":
            if value > 80 or (age >= late and value >= 20):
                return f"低波优势消退，波动率分位 {value:.1f}%"
        elif self.engine == "factor_multi":
            leader, weak = value
            if not leader and (weak or age >= late):
                return "多因子跌出前一成" + ("且跌破五日均线" if weak else "")
        else:
            bullish, positive, weak = value
            if not bullish:
                return "日历多头窗口结束"
            if not positive and (weak or age >= late):
                return "日历效应二十日动量失效"
        return ""
