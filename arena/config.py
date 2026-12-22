"""全局配置：资金、时段、费用、股票池与目录。

金额一律用整数「分」。价格一律用整数「厘」(0.001 元)，与原模拟盘一致。

制度边界（唯一硬约束）：所有个体可操作的标的都是沪深主板 ±10% 涨跌幅个股。
ST/*ST（±5%）、创业板 300/301（±20%）、科创板 688（±20%）、北交所（±30%）
不在池内。这是市场规则，不是风格偏好。

风格边界：模拟仓「允许一切发生」——不禁止追涨停、追高、连板、撬跌停、
高开追击、日线高位等任何打法；每个个体只对自己验证的策略负责。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
AGENTS_DIR = DATA / "agents"
MASTER_DB = DATA / "master.sqlite3"
QUANT_DIR = DATA / "quant"
WEB = ROOT / "web"

HOST = "127.0.0.1"
PORT = 8788
URL = f"http://{HOST}:{PORT}/"

INITIAL_CENTS = 30_000_000          # 每个个体初始 30 万元
MAX_POSITIONS = 10                   # 单个个体最多同时持有的标的数（不强制跑满）
LOT = 100                            # 一手 100 股
LIMIT_BP = 1000                      # ±10% 涨跌幅制度
# 费率单位为「万分之几」(bp)：1bp = 0.01%
COMMISSION_BP = 1                    # 佣金万一
STAMP_BP = 10                        # 印花税万分之10 = 千分之一（仅卖出）
IMPACT_BP = 1                        # 模拟滑点万一
MIN_COMMISSION = 500                 # 最低佣金 5 元

# 交易时段（北京时间，分钟数）
PRE_OPEN = (555, 570)                # 09:15-09:30 集合竞价观察
MORNING = (570, 690)                 # 09:30-11:30
AFTERNOON = (780, 900)               # 13:00-15:00
TAIL_WINDOW = (890, 897)             # 14:50-14:57 尾盘买入窗口
REVIEW_MINUTE = 930                  # 15:30 复盘
CLOSE_SETTLE = 901                   # 15:01 收盘结算

TICK_SECONDS = 10                    # 个体线程唤醒间隔（决策改为「行情帧驱动」）
HEARTBEAT_SECONDS = 30               # 思考心跳 30 秒一桶；资金曲线仍按分钟写
REVIEW_ENABLED = True

# 全市场共享行情：主体单点维护一帧快照，所有个体只读拷贝
QUOTE_BATCH = 300                    # 腾讯单次批量查询只数
QUOTE_WORKERS = 6                    # 快照并发批数
# 三档节奏：连续竞价最密、竞价/收盘敏感窗口次之、深夜休市最疏。
# 实测 3077 只 / 11 批 / 0.37~1.0s，10 秒档约 1.1 批/s，接口压力可控。
QUOTE_INTERVAL = 10.0                # 交易时段（9:30-11:30 / 13:00-15:00）
QUOTE_INTERVAL_PRE = 15.0            # 集合竞价 9:15-9:30、尾盘 14:50-15:00、收盘结算
QUOTE_INTERVAL_IDLE = 60.0           # 其它休市时段（原 120s，开盘前不再迟钝）
FOCUS_TOP = 800                      # 单个体每轮决策的活跃候选上限（性能护栏；v1.8 由 400 扩大）
BARS_TOP = 1000                      # 公共日线默认覆盖的活跃票数量
BARS_COVERAGE = "active"            # active（活跃池） / full（全市场日线）

# 制度例外：ETF T+0 高频个体的市场类别
MARKET_STOCK = "stock"
MARKET_ETF = "etf"

# 沪深主板 ±10% 观察池：覆盖权重、白马、题材、周期、连板高波动票。
# 名称仅用于展示；真实名称以行情快照为准，加载时再按制度过滤。
STOCK_POOL = {
    # 沪市主板
    "600519": "贵州茅台", "600036": "招商银行", "601318": "中国平安",
    "601899": "紫金矿业", "600900": "长江电力", "601012": "隆基绿能",
    "600030": "中信证券", "601166": "兴业银行", "600887": "伊利股份",
    "601398": "工商银行", "600276": "恒瑞医药", "601288": "农业银行",
    "601988": "中国银行", "600028": "中国石化", "601668": "中国建筑",
    "600000": "浦发银行", "600690": "海尔智家", "601888": "中国中免",
    "601857": "中国石油", "600309": "万华化学", "601088": "中国神华",
    "600585": "海螺水泥", "601628": "中国人寿", "600104": "上汽集团",
    "601766": "中国中车", "600703": "三安光电", "600438": "通威股份",
    "600089": "特变电工", "600406": "国电南瑞", "601225": "陕西煤业",
    "600941": "中国移动", "601728": "中国电信", "600050": "中国联通",
    "601390": "中国中铁", "601186": "中国铁建", "600809": "山西汾酒",
    "600048": "保利发展", "600031": "三一重工", "600745": "闻泰科技",
    "603259": "药明康德", "603986": "兆易创新", "603501": "韦尔股份",
    "603288": "海天味业", "603799": "华友钴业", "603260": "合盛硅业",
    "601633": "长城汽车", "601127": "赛力斯", "601689": "拓普集团",
    "600733": "北汽蓝谷", "600839": "四川长虹", "600178": "东安动力",
    "603178": "圣龙股份", "600637": "东方明珠", "601098": "中南传媒",
    "601928": "凤凰传媒", "600150": "中国船舶", "601919": "中远海控",
    "600660": "福耀玻璃", "601601": "中国太保", "600999": "招商证券",
    # 深市主板（含原中小板 002）
    "000001": "平安银行", "000858": "五粮液", "000333": "美的集团",
    "002415": "海康威视", "000651": "格力电器", "002594": "比亚迪",
    "000063": "中兴通讯", "002475": "立讯精密", "000725": "京东方A",
    "002027": "分众传媒", "002230": "科大讯飞", "000568": "泸州老窖",
    "000002": "万科A", "000100": "TCL科技", "000538": "云南白药",
    "000776": "广发证券", "001979": "招商蛇口", "002142": "宁波银行",
    "002304": "洋河股份", "002032": "苏泊尔", "002271": "东方雨虹",
    "002460": "赣锋锂业", "002466": "天齐锂业", "002709": "天赐材料",
    "002129": "TCL中环", "002371": "北方华创", "002049": "紫光国微",
    "002714": "牧原股份", "000895": "双汇发展", "000596": "古井贡酒",
    "002507": "涪陵榨菜", "000938": "紫光股份", "002236": "大华股份",
    "002456": "欧菲光", "000066": "中国长城", "000977": "浪潮信息",
    "002281": "光迅科技", "002463": "沪电股份", "002916": "深南电路",
    "000625": "长安汽车", "002085": "万丰奥威", "002703": "浙江世宝",
    "002232": "启明信息", "000717": "中南股份", "002628": "成都路桥",
    "001696": "宗申动力", "000550": "江铃汽车", "002176": "江特电机",
}


def is_main_board(code: str) -> bool:
    """沪深主板 ±10%：沪市 600/601/603/605，深市 000/001/002/003。"""
    return code.startswith(("600", "601", "603", "605", "000", "001", "002", "003"))


def is_st(name: str) -> bool:
    """ST / *ST / 退市整理期为 ±5% 或其它制度，不属于 ±10% 池。"""
    n = (name or "").upper().replace(" ", "")
    return "ST" in n or "退" in n or "PT" in n


def tradable(code: str, name: str) -> bool:
    """制度过滤：只保留 ±10% 主板个股。不设任何风格纪律。"""
    return is_main_board(code) and not is_st(name)


@dataclass
class AgentSpec:
    """一个交易个体的静态定义。"""
    id: str
    name: str
    strategy: str
    avatar: str = "A"
    color: str = "#3b82f6"
    enabled: bool = True
    note: str = ""
    params: dict = field(default_factory=dict)
    market: str = "stock"            # stock（±10% 主板 T+1） / etf（T+0 高频个体）

    def db_path(self) -> Path:
        d = AGENTS_DIR / self.id
        d.mkdir(parents=True, exist_ok=True)
        return d / "paper.sqlite3"


# 个体清单：从保守低吸到极限打板，模拟仓允许一切发生
DEFAULT_AGENTS: list[AgentSpec] = [
    AgentSpec("tail", "尾盘隔夜", "tail_overnight", "尾", "#f43f5e",
              note="尾盘择强建仓 → 次日带溢价出清；逐仓管理，隔夜不过度暴露"),
    AgentSpec("low", "低位挖掘", "low_dig", "低", "#22c55e",
              note="专门验证「日线相对低位」假设：20 日分位低、贴 MA10/MA20"),
    AgentSpec("dragon", "龙头打板", "dragon_board", "龙", "#f59e0b",
              note="涨停/连板接力，追最强封板；验证极限追涨的长期收益"),
    AgentSpec("trend", "趋势做T", "trend_t", "趋", "#a78bfa",
              note="趋势持有 + 日内正 T 高抛低吸降成本"),
    AgentSpec("break", "突破追涨", "momentum_break", "破", "#38bdf8",
              note="创 20 日新高 + 放量 + 涨幅 3~9.5% 的强势动量追击"),
    AgentSpec("reverse", "跌停反核", "limit_down_bounce", "核", "#fb7185",
              note="连续下挫/触及跌停后开板反核，博超跌反弹"),
    AgentSpec("gap", "竞价高开", "gap_momentum", "竞", "#facc15",
              note="集合竞价高开 2~8%、开盘不破均价、放量追击"),
    AgentSpec("qmulti", "多因子", "quant", "因", "#2dd4bf",
              note="导入量化引擎：动量/反转/低波/量比 截面打分", params={"engine": "factor_multi"}),
    AgentSpec("qpair", "配对回归", "quant", "配", "#e879f9",
              note="导入量化引擎：两票价差 Z-score 均值回归（多头腿逐仓执行）",
              params={"engine": "pair_trading", "universe": ["601398", "601988"]}),
    AgentSpec("qvol", "低波轮动", "quant", "波", "#818cf8",
              note="导入量化引擎：历史波动率百分位，低波做多", params={"engine": "volatility"}),
    AgentSpec("qseason", "日历效应", "quant", "季", "#34d399",
              note="导入量化引擎：月份/周内效应（只做多）", params={"engine": "seasonality"}),
    AgentSpec("hft", "高频做T", "etf_hft", "T", "#60a5fa",
              note="原版 v4.9 日内T+突破：ETF T+0、免印花税、30 秒级决策、尾盘平仓",
              market="etf"),
]


def load_specs() -> list[AgentSpec]:
    """从 data/agents.json 读取个体定义；缺失时写默认配置，并自动补齐新增个体。"""
    import json
    from dataclasses import asdict
    p = DATA / "agents.json"
    if p.exists():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            known = {a["id"]: a for a in raw}
            changed = False
            for s in DEFAULT_AGENTS:
                if s.id not in known:
                    known[s.id] = asdict(s)
                    changed = True
            if changed:
                p.write_text(json.dumps(list(known.values()), ensure_ascii=False, indent=2),
                             encoding="utf-8")
            return [AgentSpec(**a) for a in known.values() if a.get("enabled", True)]
        except (ValueError, TypeError, KeyError):
            pass
    save_specs(DEFAULT_AGENTS)
    return list(DEFAULT_AGENTS)


def save_specs(specs: list[AgentSpec]) -> None:
    import json
    from dataclasses import asdict
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / "agents.json").write_text(
        json.dumps([asdict(s) for s in specs], ensure_ascii=False, indent=2), encoding="utf-8")


def ensure_dirs() -> None:
    for d in (DATA, AGENTS_DIR, QUANT_DIR, WEB):
        d.mkdir(parents=True, exist_ok=True)
    for s in DEFAULT_AGENTS:
        s.db_path()
