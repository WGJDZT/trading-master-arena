"""高频做T：原潮汐模拟盘 v4.9「日内T + 突破」的标准库移植版。

市场制度与其余个体不同（用户明确要求的实验个体）：
  标的 = 25 只跨境/商品/债券 ETF；T+0 当日可买卖；无涨跌停参考价；免印花税；
  30 秒级决策、日内多次进出、14:50 后强制平仓，不留隔夜敞口。

保留原版的均价偏离、动量和盘口价差打分。止盈、止损和尾盘离场
优先于持仓时限。每个 ETF 独立根据已见行情调整时限，午休不计时。
"""
from __future__ import annotations

from ..clock import holding_seconds
from .base import Strategy, Context, Decision

OPEN_WIN = (573, 680)      # 09:33-11:20
AFT_WIN = (783, 885)       # 13:03-14:45
FLATTEN = 890              # 14:50 起清仓
COOLDOWN = 120             # 潮汐 v4.9 非网格仓，按同标的实际清仓时刻计秒


def horizon_seconds(base: int, target: int, gain: int, last: int, peak: int) -> int:
    """按已知持仓进度给出本帧时限。价格变动均为相对含买入费用成本的整数 bp。

    用最新成交价判断是否仍在峰值，同时要求买一可实现的价差也达到半程。
    例如峰值很高但买一偏低时，不因不可成交的末价延长持有。
    """
    if 2 * max(peak, last) < target:
        seconds = base * 3 // 4
    elif 2 * gain >= target and last >= peak:
        seconds = base * 3 // 2
    else:
        seconds = base
    return max(300, min(1800, seconds))


class EtfHft(Strategy):
    name = "高频做T · 日内T+突破"
    version = "4.9-port.2"
    market = "etf"

    def default_params(self) -> dict:
        return dict(profit_bp=45, stop_bp=35, hold_seconds=1200,
                    max_deviation_bp=90, min_amount=2_000_000,
                    max_spread_bp=12, min_position_pct=20)

    def __init__(self, params: dict | None = None):
        super().__init__({**self.default_params(), **(params or {})})
        self._sold_at: dict[str, int] = {}

    def record_exit(self, code: str, ts: int) -> None:
        self._sold_at[code] = max(ts, self._sold_at.get(code, 0))

    def cooldown_left(self, code: str, now) -> int:
        sold = self._sold_at.get(code)
        return max(0, sold + COOLDOWN - int(now.timestamp())) if sold is not None else 0

    def tune(self, performance: dict) -> tuple[dict, str]:
        p = dict(self.params)
        if performance.get("trades", 0) < 4:
            return p, "样本不足，参数维持"
        wr = performance.get("win_rate", 0)
        if wr < 40:
            p["profit_bp"] = max(25, p["profit_bp"] - 5)
            p["max_deviation_bp"] = max(40, p["max_deviation_bp"] - 10)
            return p, f"胜率 {wr}% 偏低 → 止盈 {p['profit_bp']}bp、收窄追价"
        if wr > 65:
            p["profit_bp"] = min(80, p["profit_bp"] + 5)
            return p, f"胜率 {wr}% 良好 → 止盈放宽至 {p['profit_bp']}bp"
        return p, "参数维持"

    def _window(self, m: int) -> bool:
        return OPEN_WIN[0] <= m < OPEN_WIN[1] or AFT_WIN[0] <= m < AFT_WIN[1]

    def _score(self, q, p: dict) -> tuple[int, str] | None:
        if q.kind != "etf" or not q.valid() or q.amount < p["min_amount"]:
            return None
        spread = (q.ask - q.bid) * 10000 // max(1, q.last)
        if q.ask <= 0 or q.bid <= 0 or spread > p["max_spread_bp"]:
            return None
        dev = (q.last - q.vwap) * 10000 // max(1, q.vwap)     # 相对日内均价偏离
        if dev > p["max_deviation_bp"] or dev < -p["stop_bp"]:
            return None
        # 日内位置：接近高点说明动量强，但不能是极端冲高
        rng = max(1, q.high - q.low)
        pos = (q.last - q.low) * 100 // rng
        if pos < p["min_position_pct"] or pos > 97:
            return None
        momentum = (q.last - q.opening) * 10000 // max(1, q.opening)
        score = momentum + pos // 2 - spread * 2 - abs(dev) // 3
        detail = (f"动量 {momentum/100:.2f}% · 均价偏离 {dev/100:.2f}% · "
                  f"日内位置 {pos}% · 价差 {spread}bp · 额 {q.amount/1e8:.2f}亿")
        return score, detail

    def decide(self, ctx: Context) -> Decision:
        p = self.params
        m = ctx.m
        etf = {c: q for c, q in ctx.quotes.items() if q.kind == "etf"}
        if not etf:
            return Decision("观望", "", "ETF 行情缺失", "高频做T", "等待共享快照")

        # ---- 持仓管理：止盈 / 止损 / 超时 / 尾盘清仓（T+0 当日即可卖）----
        # 逐仓视角：出场轮由 agent 传 view=code 逐仓调用；单仓直调退化为取第一仓。
        pos = ctx.position()
        if pos:
            code = pos.code
            q = ctx.fresh(code)
            if not q:
                return Decision("观望", code, "持仓行情不可卖", "持仓管理", "等待有效盘口")
            cost = max(1, pos.cost)
            gain = (q.bid - cost) * 10000 // cost
            held = holding_seconds(pos.buy_ts, int(ctx.now.timestamp()))
            if m >= FLATTEN:
                return Decision("卖出", code, f"尾盘平仓 · 浮盈 {gain}bp",
                                "尾盘强制平仓", "日内不留隔夜敞口",
                                f"持仓 {held}s · 现价 {q.bid/1000:.3f} · 成本 {pos.cost/1000:.3f}")
            last = (q.last - cost) * 10000 // cost
            peak = (max(pos.peak, q.last) - cost) * 10000 // cost
            limit = horizon_seconds(p["hold_seconds"], p["profit_bp"], gain, last, peak)
            if gain >= p["profit_bp"]:
                return Decision("卖出", code, f"日内T止盈 +{gain}bp", "正T止盈",
                                f"达到目标 {p['profit_bp']}bp，清仓后同一 ETF 等待 {COOLDOWN} 秒",
                                f"持仓 {held}s · 均价 {q.vwap/1000:.3f}",
                                review_entry=held < limit and q.last >= q.vwap * (10000-p["stop_bp"]) // 10000)
            if gain <= -p["stop_bp"] or q.last < q.vwap * (10000 - p["stop_bp"]) // 10000:
                return Decision("卖出", code, f"止损/跌破均价 {gain}bp", "风控离场",
                                f"触发 -{p['stop_bp']}bp 止损或跌破日内均价",
                                f"持仓 {held}s · 现价 {q.last/1000:.3f}")
            detail = f"交易时长 {held}/{limit}s · 买一 {gain}bp · 最新 {last}bp · 峰值 {peak}bp"
            if held >= limit:
                return Decision("卖出", code, f"持仓超时 {held}s · {gain}bp", "时间止损",
                                "达到本轮持有时限，午休不计时", detail)
            return Decision("观望", code, f"暂持 {gain}bp · {held}s", "持仓观察",
                            f"未触及 ±{p['profit_bp']}/{p['stop_bp']}bp 阈值",
                            f"{detail} · 成本 {pos.cost/1000:.3f} · 均价 {q.vwap/1000:.3f}")

        if not self._window(m):
            return Decision("观望", "", "非建仓窗口", "高频做T",
                            "09:33-11:20 / 13:03-14:45 之外只管理持仓")

        ranked = []
        cooling = []
        for code, q in etf.items():
            if not q.valid(ctx.now):
                continue
            s = self._score(q, p)
            if s:
                wait = self.cooldown_left(code, ctx.now)
                if wait:
                    cooling.append((wait, code))
                    continue
                ranked.append((s[0], code, s[1]))
        ranked.sort(reverse=True)
        if not ranked:
            if cooling:
                wait, code = min(cooling)
                return Decision("观望", code, "清仓后等待", "高频做T",
                                f"{len(cooling)} 只 ETF 暂缓买回，{code} 还需等待 {wait} 秒")
            return Decision("观望", "", "无合格日内T标的", "高频做T",
                            f"扫描 {len(etf)} 只 ETF · 价差/偏离/位置过滤后为空")
        score, code, detail = ranked[0]
        return Decision("买入", code, f"日内T+突破 · 评分 {score}", "短线突破",
                        f"25 只 ETF 截面打分第 1（{len(ranked)} 只合格）：{detail}",
                        f"目标 +{p['profit_bp']}bp · 失效 -{p['stop_bp']}bp · "
                        f"基准 {p['hold_seconds']}s，按止盈半程动态调整 · 14:50 强制平仓")
