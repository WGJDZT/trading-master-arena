"""全市场标的池：新浪分页枚举 → ±10% 主板制度过滤 → 本地日更缓存。

主体单点维护，每日刷新一次；个体只读取共享池，不各自联网枚举。
制度边界不变：ST（±5%）、创业板/科创板（±20%）、北交所（±30%）一律排除。

另含原潮汐模拟盘 v4.9 的 ETF 池，仅供 T+0 高频个体使用（用户明确要求加入的
制度例外：ETF 为 T+0、无涨跌停参考价、免印花税）。
"""
from __future__ import annotations

import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor

from . import clock, standby
from .config import DATA, STOCK_POOL, tradable

CACHE = DATA / "universe.json"
ETF_CACHE_KEY = "etf_pool"
PAGE_SIZE = 100
MAX_PAGES = 70
MIN_ACCEPT = 500                 # 低于此数量视为数据源异常，保留旧缓存

log = logging.getLogger("universe")

# 原 v4.9 UNIVERSE（25 只跨境/商品/债券 ETF），顺序沿用历史回放顺序
ETF_POOL = {
    "518880": "黄金ETF华安", "513600": "恒生指数ETF南方", "513120": "港股创新药ETF广发",
    "513050": "中概互联网ETF易方达", "513880": "日经225ETF华安", "513030": "德国ETF华安",
    "513100": "纳指ETF国泰", "513500": "标普500ETF博时", "513090": "香港证券ETF易方达",
    "513070": "港股通消费ETF易方达", "513630": "港股低波红利ETF摩根",
    "510900": "恒生中国企业ETF易方达", "513800": "日本东证指数ETF南方",
    "513080": "法国ETF华安", "511380": "可转债ETF博时", "511260": "十年国债ETF国泰",
    "513260": "恒生科技ETF汇添富", "513190": "港股通金融ETF华夏",
    "513530": "港股通红利ETF华泰柏瑞", "159570": "港股通创新药ETF汇添富",
    "159892": "恒生医药ETF华夏", "159980": "有色期货ETF大成",
    "159981": "能源化工ETF建信", "159985": "豆粕ETF华夏",
    "513310": "中韩半导体ETF华泰柏瑞",
}

_lock = threading.RLock()
_refresh_lock = threading.Lock()
_state: dict | None = None


def _fetch_page(page: int, fetch=clock.download) -> list[dict]:
    url = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
           f"Market_Center.getHQNodeData?page={page}&num={PAGE_SIZE}"
           "&sort=symbol&asc=1&node=hs_a")
    try:
        body = fetch(url, "https://finance.sina.com.cn/")
        rows = json.loads(body)
        return rows if isinstance(rows, list) else []
    except Exception as exc:
        log.debug("universe page %d unavailable: %s", page, exc)
        return []


def _read_cache() -> dict | None:
    if not CACHE.exists():
        return None
    try:
        obj = json.loads(CACHE.read_text(encoding="utf-8"))
        if isinstance(obj.get("pool"), dict) and obj["pool"]:
            return obj
    except (ValueError, OSError):
        pass
    return None


def _write_cache(obj: dict) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = CACHE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")),
                   encoding="utf-8")
    tmp.replace(CACHE)


def refresh(day: str | None = None, force: bool = False, fetch=clock.download,
            workers: int = 10) -> dict:
    """枚举全市场并写入缓存。返回 {day, count, source, pool}。"""
    global _state
    day = day or clock.clock().date().isoformat()
    # 枚举可能持续数十秒。只串行化刷新，查询始终可以读取上一份完整标的池。
    with _refresh_lock:
        old = _state or _read_cache()
        if not force and old and old.get("day") == day and len(old["pool"]) >= MIN_ACCEPT:
            _state = old
            return old
        with ThreadPoolExecutor(max_workers=workers) as ex:
            pages = list(ex.map(lambda p: _fetch_page(p, fetch), range(1, MAX_PAGES + 1)))
        found: dict[str, str] = {}
        for rows in pages:
            for r in rows:
                code = str(r.get("code") or "")
                name = str(r.get("name") or "")
                if tradable(code, name):
                    found[code] = name
        if len(found) < MIN_ACCEPT:
            log.warning("universe enumeration incomplete: %d, keep cache", len(found))
            if old:
                _state = old
                return old
            # 种子池不能写成今日已完成，否则恢复联网后要等到次日才会重试。
            return dict(day="", count=len(STOCK_POOL), source="内置种子池",
                        pages=0, pool=dict(STOCK_POOL))
        # 种子池并集，保证内置关注票即使行情源暂时漏列也不会消失
        pool = {**{c: n for c, n in STOCK_POOL.items() if tradable(c, n)}, **found}
        obj = dict(day=day, count=len(pool), source="新浪全市场枚举 + ±10% 主板过滤",
                   pages=sum(1 for p in pages if p), pool=pool)
        _write_cache(obj)
        with _lock:
            _state = obj
        log.info("universe refresh day=%s codes=%d pages=%d", day, len(pool), obj["pages"])
        return obj


def pool() -> dict[str, str]:
    """当前全市场 ±10% 主板池（只读引用，调用方不要修改）。"""
    global _state
    with _lock:
        if _state is None:
            _state = _read_cache()
        if _state:
            return _state["pool"]
    return dict(STOCK_POOL)


def etf_pool() -> dict[str, str]:
    return dict(ETF_POOL)


_published: dict = {}


def published_status() -> dict:
    return dict(_published) if _published else dict(
        day="", count=len(STOCK_POOL), source="初始化中", pages=0,
        etf=len(ETF_POOL), ready=False, updated=0)


def status() -> dict:
    global _state, _published
    with _lock:
        s = _state or _read_cache()
        _state = s
    result = dict(day=s.get("day", "") if s else "", count=s.get("count", 0) if s else len(STOCK_POOL),
                source=s.get("source", "内置种子池") if s else "内置种子池",
                pages=s.get("pages", 0) if s else 0,
                etf=len(ETF_POOL), ready=bool(s),
                updated=int(CACHE.stat().st_mtime) if CACHE.exists() else 0)
    _published = result.copy()
    return result


def install(*, cached_first: bool = False) -> dict:
    """把全市场池原地注入 config.STOCK_POOL，让所有既有引用自动生效。"""
    p = (_read_cache() if cached_first else None) or refresh()
    # 不先 clear，避免刷新时其他线程短暂读到空池。
    STOCK_POOL.update(p["pool"])
    for code in STOCK_POOL.keys() - p["pool"].keys():
        STOCK_POOL.pop(code, None)
    return status()


def keeper(shutdown, interval: float = 300.0) -> None:
    """主体维护线程：每天自动刷新一次全市场标的池。"""
    while standby.working(shutdown, "regular"):
        try:
            today = clock.clock().date().isoformat()
            if status().get("day") != today:
                install()
        except Exception:
            log.exception("universe refresh failed")
        shutdown.wait(interval)
