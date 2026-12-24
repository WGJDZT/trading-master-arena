"""策略规则说明书：巡检页展示「交易策略与规则」的权威来源。

集中维护，供上位机只读展示；不参与决策，不修改任何个体状态。
参数含义与 default_params() 一致；bp = 万分之一（100bp = 1%）。
"""
from __future__ import annotations

PARAM_TEXT = {
    "target_bp": "止盈目标（bp）", "stop_bp": "止损线（bp）",
    "max_hold_days": "持仓基准交易日", "min_turnover_bp": "最低换手率（bp）",
    "min_amount": "最低成交额（元）", "min_strength_bp": "最低相对均价强度（bp）",
    "lookback": "日线回看窗口（日）", "max_pct": "区间分位上限（%）",
    "ma_tol_bp": "贴均线容差（bp）", "min_pct": "最小涨幅（bp）",
    "max_pct_bp": "最大涨幅（bp）", "t_frac": "单次做T比例",
    "t_gap_bp": "做T价差阈值（bp）", "trend_bp": "趋势强度阈值（bp）",
    "ma_window": "均线窗口（日）", "min_chg_bp": "最小涨幅（bp）",
    "max_chg_bp": "最大涨幅（bp）", "vol_ratio": "放量倍数",
    "drop_days": "累计涨跌幅回看交易日数", "drop_bp": "累计跌幅阈值（bp）",
    "rebound_bp": "自低点反弹阈值（bp）", "min_gap_bp": "最小高开（bp）",
    "max_gap_bp": "最大高开（bp）", "window": "有效时间窗（分钟）",
    "engine": "量化引擎", "universe": "限定标的池",
    "profit_bp": "日内T止盈（bp）", "hold_seconds": "持仓基准交易秒数",
    "max_deviation_bp": "最大均价偏离（bp）", "max_spread_bp": "最大盘口价差（bp）",
    "min_position_pct": "日内位置下限（%）",
}

STOCK_RULE = "沪深主板 ±10% 个股 · T+1 · 最多 10 仓 · 逐仓出场 · 只做多 · 无杠杆"
ETF_RULE = "25 只跨境/商品 ETF · T+0 当日可买卖 · 无涨跌停 · 免印花税 · 最多 10 仓"

# 开仓日为第 0 日。以下是策略说明，交易判断由各个策略独立完成。
BOARD_HOLDING = "首个复核日 09:50 起跟踪封板和回落。强势可延至第 5 个交易日，仍封板时允许继续持有。"
HORIZONS = {
    "tail_overnight": "隔夜为主。次日 09:45 起评估获利退出，11:20 复核弱势仓，强势最多持有至到期日 14:55。",
    "dragon_board": BOARD_HOLDING,
    "full_board": BOARD_HOLDING,
    "gap_momentum": "次日 11:20 起检查高开承接。强势可以续持，最迟第 3 个交易日 11:20 起退出。",
    "momentum_break": "次日 11:20 起检查突破动量。强势可以续持，最迟第 5 个交易日 11:20 起退出。",
    "limit_down_bounce": "次日 11:25 起检查反弹力度。强势可以续持，最迟第 3 个交易日 11:25 起退出。",
    "low_dig": "第 5 个交易日起检查资金占用和可替代候选，第 10 日复核弱势持仓，第 20 日到期。",
    "trend_t": "底仓从第 5 个交易日起复核趋势，第 30 日后仍强可续持。做 T 回补仅限高抛当日。",
    "etf_hft": "按交易分钟计时，扣除午休。按价格向止盈目标推进的程度，每轮动态评估持仓时限。",
    "factor_multi": "第 3 个交易日起，跌出排名前 10% 且收盘跌破五日均线时退出。第 10 日起，跌出前 10% 即退出。",
    "pair_trading": "第 3 个交易日起，价比 Z 值回到 −0.5 以上且所持股票收盘跌破五日均线时退出。第 15 日起，Z ≥ −0.5，或 Z ≥ −2 且收盘跌破五日均线时退出。",
    "volatility": "第 5 个交易日起，波动率历史分位超过 80% 时退出。第 20 日起，不再处于最低 20% 区间时退出。",
    "seasonality": "第 3 个交易日起，离开多头月份时退出。20 日动量不再为正时，第 3 至 14 日需同时收盘跌破五日均线，第 15 日起直接退出。",
}


RULES: dict[str, dict] = {
    "tail_overnight": dict(
        title="尾盘隔夜", tag="隔夜溢价",
        summary="14:50-14:57 在共享全市场快照里按相对均价强度选最强标的建仓，"
                "次日带溢价出清；典型持仓 1 个交易日。",
        entry=["尾盘窗口 14:50-14:57", "成交额达标", "相对日内均价强势排序取第一"],
        exit=["按 stop_bp 优先止损", "到达溢价目标后强势续持，转弱兑现",
              "按 max_hold_days 决定到期日"],
        risk=["按本个体和标的的历史胜率分配新仓，保留现金", "隔夜跳空风险由止损线约束", "每笔决策给出目标价与失效线"],
        universe=STOCK_RULE),
    "low_dig": dict(
        title="低位挖掘", tag="日线低位",
        summary="验证「日线相对低位」假设：20 日区间分位低、贴 MA10/MA20 且企稳时低吸。",
        entry=["20 日区间分位 ≤ max_pct", "现价贴近 MA10/MA20（ma_tol_bp 内）",
               "成交额达标、日线数据完整"],
        exit=["T+1 可卖后，达到 target_bp 止盈", "达到 stop_bp 止损线时卖出"],
        risk=["单仓预算不足一手及费用时不成交", "低位不等于反转，可能继续下探", "依赖公共日线库覆盖"],
        universe=STOCK_RULE),
    "dragon_board": dict(
        title="龙头打板", tag="极限追涨",
        summary="涨停/连板接力，追当日最强封板，验证极限追涨的长期收益（放开纪律后的正式参赛者）。",
        entry=["涨幅接近涨停（min_pct~max_pct）", "封单/成交额与连板高度达标"],
        exit=["按 stop_bp 止损", "按 max_hold_days 确定首次复核日，检查涨停价和日内回落"],
        risk=["高位接力回撤剧烈", "涨停价可能无法成交（按盘口撮合）"],
        universe=STOCK_RULE),
    "full_board": dict(
        title="全仓打板", tag="单票全仓",
        summary="空仓时只买入打板首选，用全部可用现金按整手买入。持仓期间不加仓，退出时一次卖出全部可卖股数。",
        entry=["09:30 起至 14:40 前，涨幅在 min_pct 至 max_pct 之间，现价不低于卖一价",
               "有卖一的候选优先，再按连续收在高位的天数、涨幅、股票代码降序选第一只",
               "不留固定现金，计入买入费用后按整手向下取整"],
        exit=["T+1 可卖后，触及 stop_bp 止损线或持有期复核转弱时清仓"],
        risk=["单只股票的价格波动会影响几乎全部权益", "没有有效卖一时仅备案，缺少买一或封跌停时无法卖出"],
        universe="沪深主板 ±10% 个股 · T+1 · 最多 1 仓 · 全仓买卖 · 只做多 · 无杠杆"),
    "trend_t": dict(
        title="趋势做T", tag="趋势+日内T",
        summary="趋势持有为主，日内用部分仓位高抛低吸降成本（正 T）。",
        entry=["09:35 起至 14:30 前，现价高于 ma_window 日均线且不低于日内均价",
               "高抛成交后，最新价从实际成交价回落 t_gap_bp 时评估回补",
               "按卖一价、可买整手数和双边费用核算，净价差为正才接回，否则继续等待"],
        exit=["跌至 stop_bp 止损线优先卖出可卖部分，第 5 日起复核十日均线",
              "持仓至少 200 股且浮盈达到 trend_bp 时按 t_frac 减仓"],
        risk=["按整手交易，回补部分当日不可再卖", "回补不跨日，风险退出优先"],
        universe=STOCK_RULE),
    "momentum_break": dict(
        title="突破追涨", tag="新高动量",
        summary="创 lookback 日新高 + 放量 + 涨幅 3~9.5% 的强势动量追击。",
        entry=["突破 20 日新高", "量比 ≥ vol_ratio", "涨幅在 min_chg_bp~max_chg_bp"],
        exit=["target_bp 止盈", "stop_bp 止损", "跌至日内均价的 98.5% 以下时离场"],
        risk=["假突破回落", "追高滑点"],
        universe=STOCK_RULE),
    "limit_down_bounce": dict(
        title="跌停反核", tag="超跌反核",
        summary="累计深跌或盘中触及跌停，等待价格反弹。",
        entry=["取此前第 drop_days 个交易日收盘价，缺日跳过",
               "累计涨跌幅 ≤ drop_bp 或盘中触及跌停价的 100.2% 以内", "自低点反弹 ≥ rebound_bp",
               "开板且成交额达标"],
        exit=["target_bp 止盈", "stop_bp 止损", "11:25 起复核反弹，封跌停等待开板"],
        risk=["接飞刀风险最高", "流动性依赖盘口"],
        universe=STOCK_RULE),
    "gap_momentum": dict(
        title="竞价高开", tag="开盘动量",
        summary="按当前高开幅度区间、成交额、开盘价和日内均价筛选强势股。",
        entry=["高开幅度 min_gap_bp~max_gap_bp", "window 时间窗内",
               "不破日内均价、放量"],
        exit=["target_bp 止盈", "stop_bp 止损", "高开承接转弱后复核"],
        risk=["高开低走", "开盘波动大"],
        universe=STOCK_RULE),
    "quant": dict(
        title="导入量化引擎", tag="截面量化",
        summary="调用移植到标准库的 6 个量化引擎（多因子/配对回归/低波/日历效应/波动率/分钟VWAP），"
                "按截面打分取第一多头标的；做空信号降级为观望。",
        entry=["引擎给出多头分数 > 0", "取排名第一的标的", "快照有效且成交额达标"],
        exit=["target_bp 止盈", "stop_bp 止损", "依本引擎已完成的日线复核原信号"],
        risk=["日线库覆盖率决定信号广度", "截面打分只取第一名，集中度高"],
        universe=STOCK_RULE),
    "etf_hft": dict(
        title="高频做T · 日内T+突破", tag="T+0 高频",
        summary="原潮汐模拟盘 v4.9 日内T+突破思想的移植：均价偏离 + 短线动量 + 盘口价差"
                "对 25 只 ETF 截面打分，30 秒级决策，日内多次进出，尾盘清空不留隔夜。",
        entry=["09:33-11:20 / 13:03-14:45 建仓窗口", "价差 ≤ max_spread_bp",
               "均价偏离 ≤ max_deviation_bp、日内位置达标、成交额达标"],
        exit=["浮盈 ≥ profit_bp 正T止盈", "浮亏 ≤ -stop_bp 或跌破日内均价",
              "以 hold_seconds 为基准浮动，扣除午休", "14:50 起强制平仓"],
        risk=["同一只 ETF 清仓成交后须等待 120 秒才能重新开仓", "日内高频换手，费用对收益敏感", "跨境 ETF 溢价波动大", "无涨跌停保护"],
        universe=ETF_RULE),
}


def describe(key: str, engine: str | None = None) -> dict:
    rules = _describe(key, engine)
    if key in RULES and key != "trend_t":
        note = ("普通止盈或允许延持的出场信号触发时，用同一帧行情按原策略和可用名额重新选股，仍入选则保留原仓。"
                "止损、强制到期和尾盘强平优先。")
        if key != "etf_hft":
            note += "实际卖出后再次入选，仍按原开仓规则处理。"
        rules["exit"] = [*rules["exit"], note]
    horizon = HORIZONS.get(engine if key == "quant" else key)
    if horizon:
        rules["holding"] = horizon
        rules["exit"] = [*rules["exit"], horizon]
    return rules


def _describe(key: str, engine: str | None = None) -> dict:
    if key == "quant" and engine == "factor_multi":
        return dict(key=key, title="多因子", tag="四项综合排名", universe=STOCK_RULE,
                    summary="用截至上一完整交易日的日线，对动量、反转、低波和量比分别标准化后等权排名。",
                    entry=["21 个收盘价计算 20 日动量、5 日反转和 20 个日收益率的样本标准差",
                           "量比为最后一天成交量除以含当日在内的 20 日成交量均值",
                           "选综合得分第一名，若已持仓则跳过"],
                    exit=["按 target_bp 止盈，按 stop_bp 或现价不高于日内均价的 97% 止损"],
                    risk=["至少两个标的可供比较，买入当日不可卖出"])
    if key == "quant" and engine == "volatility":
        return dict(key=key, title="低波轮动", tag="历史波动分位", universe=STOCK_RULE,
                    summary="用 21 个收盘价计算 20 个日收益率，在历史低波动区间寻找买点。",
                    entry=["至少 25 条日线，使用此前最多 120 期有效波动率",
                           "历史波动率不高于当前值的比例严格低于 20%，同分时优先代码较大的标的"],
                    exit=["按 target_bp 止盈，按 stop_bp 或现价不高于日内均价的 97% 止损"],
                    risk=["历史不足或当前窗口无效时不发出买入信号", "买入当日不可卖出"])
    r = dict(RULES.get(key, dict(title=key, tag="自定义", summary="", entry=[],
                                 exit=[], risk=[], universe=STOCK_RULE)))
    if key == "quant" and engine in ("pair_trading", "seasonality"):
        r["title"] = "配对回归" if engine == "pair_trading" else "日历效应"
    r["key"] = key
    return r


def param_label(key: str) -> str:
    return PARAM_TEXT.get(key, key)
