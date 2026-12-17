"""akshare 接口名兼容层。

akshare 自 1.20.44 / 1.20.45 起对部分接口做了重命名，并在新版中**直接移除**了旧名，
沿用旧名会抛 AttributeError（例如 `stock_zh_index_daily 已在 1.20.44 更名为
index_zh_daily_sina`），导致采集与精确补数整体失败。

本模块按「新名优先、旧名兜底」的顺序解析接口，参数与返回列在改名前后完全一致：

- stock_zh_index_daily      -> index_zh_daily_sina            (1.20.44)
- tool_trade_date_hist_sina -> calendar_trade_date_hist_sina  (1.20.45)
- macro_china_money_supply  -> macro_china_money_supply_em    (1.20.45)
- macro_rmb_deposit         -> macro_china_rmb_deposit_ths    (1.20.45)
- macro_rmb_loan            -> macro_china_rmb_loan_ths       (1.20.45)
- macro_china_hgjck         -> macro_china_customs_trade      (1.20.45)
- macro_china_foreign_exchange_gold -> macro_china_fx_gold_sina (1.20.45)
- stock_zh_a_daily          -> stock_zh_a_hist_sina             (1.20.46)

宏观接口的新旧版本返回列名一致（月份/数值/同比/环比口径相同），业务侧仍沿用原
「逻辑接口名」（CATALOG、监控键、历史记录均不变），只在这里解析到实际可用的函数。
升级或回退 akshare 版本都不需要再改调用方。
"""
from __future__ import annotations

import threading
from datetime import date

INDEX_DAILY_NAMES: tuple[str, ...] = ("index_zh_daily_sina", "stock_zh_index_daily")
# 外盘期货日线（COMEX 黄金等），akshare 1.20.x 名称稳定，仍走同一兼容层便于统一打桩
FUTURES_FOREIGN_DAILY_NAMES: tuple[str, ...] = ("futures_foreign_hist_sina",)
# 全球指数日线（东财，美元指数等），同样走兼容层便于统一打桩
INDEX_GLOBAL_NAMES: tuple[str, ...] = ("index_global_hist_em",)
TRADE_CALENDAR_NAMES: tuple[str, ...] = (
    "calendar_trade_date_hist_sina",
    "tool_trade_date_hist_sina",
)

# 逻辑接口名 -> 候选 akshare 接口名（新版在前，旧名兜底）
ALIASES: dict[str, tuple[str, ...]] = {
    "stock_zh_index_daily": INDEX_DAILY_NAMES,
    "tool_trade_date_hist_sina": TRADE_CALENDAR_NAMES,
    "macro_china_money_supply": ("macro_china_money_supply_em", "macro_china_money_supply"),
    "macro_china_supply_of_money": ("macro_china_money_supply_sina", "macro_china_supply_of_money"),
    "macro_rmb_deposit": ("macro_china_rmb_deposit_ths", "macro_rmb_deposit"),
    "macro_rmb_loan": ("macro_china_rmb_loan_ths", "macro_rmb_loan"),
    "macro_china_hgjck": ("macro_china_customs_trade", "macro_china_hgjck"),
    "macro_china_foreign_exchange_gold": (
        "macro_china_fx_gold_sina",
        "macro_china_foreign_exchange_gold",
    ),
    # 交易/交易所（1.20.45 改名，返回结构与旧版一致）
    "stock_sse_deal_daily": ("stock_deal_daily_sse", "stock_sse_deal_daily"),
    "stock_szse_summary": ("stock_summary_szse", "stock_szse_summary"),
    "stock_zh_a_spot": ("stock_zh_a_spot_sina", "stock_zh_a_spot"),
    # 全A个股快照历史补数（1.20.46 改名；参数与 date/open/.../amount 列不变）
    "stock_zh_a_daily": ("stock_zh_a_hist_sina", "stock_zh_a_daily"),
    # ETF 名称映射（仅用于补全简称，非主采集链路）
    "fund_etf_fund_daily_em": ("fund_etf_spot_em", "fund_etf_fund_daily_em"),
}


def _resolve(names: tuple[str, ...], label: str):
    """返回第一个存在的 akshare 接口函数。"""
    import akshare as ak

    for name in names:
        fn = getattr(ak, name, None)
        if callable(fn):
            return fn
    raise AttributeError(
        f"当前 akshare 版本缺少{label}接口（已尝试：{', '.join(names)}）"
    )


def index_daily_name() -> str:
    """当前生效的指数日线接口名，用于监控记录标注。

    监控标注只用于展示，缺依赖时回退默认名，不能因此打断采集/单测。
    """
    try:
        import akshare as ak
    except ImportError:
        return INDEX_DAILY_NAMES[0]

    for name in INDEX_DAILY_NAMES:
        if callable(getattr(ak, name, None)):
            return name
    return INDEX_DAILY_NAMES[0]


def index_daily(symbol: str):
    """指数日线（新浪）：返回 date / open / high / low / close / volume。"""
    return _resolve(INDEX_DAILY_NAMES, "指数日线")(symbol=symbol)


def futures_foreign_daily_name() -> str:
    """当前生效的外盘期货日线接口名，用于监控记录标注。"""
    try:
        import akshare as ak
    except ImportError:
        return FUTURES_FOREIGN_DAILY_NAMES[0]

    for name in FUTURES_FOREIGN_DAILY_NAMES:
        if callable(getattr(ak, name, None)):
            return name
    return FUTURES_FOREIGN_DAILY_NAMES[0]


def futures_foreign_daily(symbol: str):
    """外盘期货日线（新浪）：返回 date / open / high / low / close / volume / ...。"""
    return _resolve(FUTURES_FOREIGN_DAILY_NAMES, "外盘期货日线")(symbol=symbol)


def index_global_daily_name() -> str:
    """当前生效的全球指数日线接口名，用于监控记录标注。"""
    try:
        import akshare as ak
    except ImportError:
        return INDEX_GLOBAL_NAMES[0]

    for name in INDEX_GLOBAL_NAMES:
        if callable(getattr(ak, name, None)):
            return name
    return INDEX_GLOBAL_NAMES[0]


def index_global_daily(symbol: str):
    """全球指数日线（东财）：返回 日期/今开/最新价/最高/最低 等中文列。

    symbol 为中文指数名（如「美元指数」，见 akshare index_global_hist_em）；
    调用方负责把中文列归一成统一的 date/open/high/low/close。
    """
    return _resolve(INDEX_GLOBAL_NAMES, "全球指数日线")(symbol=symbol)


# akshare 的 calendar_trade_date_hist_sina 内部用 py_mini_racer 建 V8 上下文，
# 多个请求线程同时初始化会直接把进程打崩（CI 上实测 SIGSEGV：webui 跑并发页面时
# /api/schedule-windows 与采集侧同时调它）。日历当天不会变，因此加锁 + 按日缓存：
# 只有第一个线程真正解析，其余直接拿同一个 DataFrame。
_CAL_LOCK = threading.Lock()
_CAL_CACHE: dict[str, object] = {"day": "", "frame": None}


def trade_calendar():
    """交易日历（新浪）：返回 trade_date 列；按自然日缓存且线程安全。"""
    today = date.today().isoformat()
    with _CAL_LOCK:
        if _CAL_CACHE["day"] == today and _CAL_CACHE["frame"] is not None:
            return _CAL_CACHE["frame"]
        frame = _resolve(TRADE_CALENDAR_NAMES, "交易日历")()
        _CAL_CACHE.update(day=today, frame=frame)
        return frame


def resolve(name: str, module=None):
    """按别名表返回接口函数；无别名时等价 `getattr(module, name)`。

    module 默认是真实的 akshare 模块。显式传入时按同一别名表在**该对象**上解析，
    这样采集器的 `_fetch(ak, ...)` 在测试里注入 Mock 时也能正确取到桩函数，
    不会被真实 akshare 覆盖。

    未命中任何候选时退回 `getattr(module, name)`，让原生 AttributeError
    （含官方改名提示）向上抛出，便于监控记录真实原因。
    """
    if module is None:
        import akshare as ak

        module = ak

    for cand in ALIASES.get(name, (name,)):
        fn = getattr(module, cand, None)
        if callable(fn):
            return fn
    return getattr(module, name)


def resolve_name(name: str) -> str:
    """返回 name 实际解析到的 akshare 接口名，用于监控标注。"""
    import akshare as ak

    for cand in ALIASES.get(name, (name,)):
        if callable(getattr(ak, cand, None)):
            return cand
    return name


# ---------------------------------------------------------------------------
# 全局兜底超时
# ---------------------------------------------------------------------------
# akshare 内部几乎全部走 requests，但绝大多数接口**不传 timeout**，遇到对方
# 服务器半开连接时会一直阻塞（read 无上限）。采集线程与调度都跑在同一个进程里，
# 一次挂死会把整轮编排拖住，表现为「任务一直运行中、日志停在某一步」。
#
# 逐个改 62 处调用点既啰嗦又会漏（akshare 内部还有二次封装），因此在最底层的
# HTTPAdapter.send 上补一个默认值：调用方显式给了 timeout 就尊重调用方，
# 没给才填兜底值。只影响 requests，不会碰 socket 默认超时（那会波及 uvicorn）。

_TIMEOUT_STATE = {"seconds": 0.0}


def install_http_timeout(seconds: float = 30.0) -> float:
    """给 requests 装上兜底超时，返回当前生效的秒数（<=0 表示关闭）。

    幂等：重复调用只更新秒数，不会层层包装 send。进程内调用一次即可
    （``market_data.api.startup.install_http_timeout()`` 会在启动时执行）。
    """
    from requests.adapters import HTTPAdapter

    seconds = float(seconds or 0)
    _TIMEOUT_STATE["seconds"] = seconds
    if getattr(HTTPAdapter.send, "_mdc_timeout_patch", False):
        return seconds

    original = HTTPAdapter.send

    def send(self, request, **kwargs):  # noqa: ANN001, ANN003 - 与 requests 签名一致
        limit = _TIMEOUT_STATE["seconds"]
        if limit > 0 and kwargs.get("timeout") is None:
            kwargs["timeout"] = limit
        return original(self, request, **kwargs)

    send._mdc_timeout_patch = True  # type: ignore[attr-defined]
    send._mdc_original = original  # type: ignore[attr-defined]
    HTTPAdapter.send = send  # type: ignore[method-assign, assignment]
    return seconds
