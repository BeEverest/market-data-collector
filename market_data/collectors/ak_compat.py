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

宏观接口的新旧版本返回列名一致（月份/数值/同比/环比口径相同），业务侧仍沿用原
「逻辑接口名」（CATALOG、监控键、历史记录均不变），只在这里解析到实际可用的函数。
升级或回退 akshare 版本都不需要再改调用方。
"""
from __future__ import annotations

INDEX_DAILY_NAMES: tuple[str, ...] = ("index_zh_daily_sina", "stock_zh_index_daily")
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
    """当前生效的指数日线接口名，用于监控记录标注。"""
    import akshare as ak

    for name in INDEX_DAILY_NAMES:
        if callable(getattr(ak, name, None)):
            return name
    return INDEX_DAILY_NAMES[0]


def index_daily(symbol: str):
    """指数日线（新浪）：返回 date / open / high / low / close / volume。"""
    return _resolve(INDEX_DAILY_NAMES, "指数日线")(symbol=symbol)


def trade_calendar():
    """交易日历（新浪）：返回 trade_date 列。"""
    return _resolve(TRADE_CALENDAR_NAMES, "交易日历")()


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
