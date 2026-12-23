"""交易原始数据层采集（口径：每个交易日）。

职责：只调用接口并把原始数据**原样**落库，不换算单位、不计算任何指标。
计算逻辑统一放在数据处理模块的 processors/trade.py（从原始表派生 11 项指标）。

数据源（三级优先级：交易所 → akshare → 其他渠道）：
  - 交易所每日概况：上交所 stock_sse_deal_daily + 深交所 stock_szse_summary
    （一级源，成交额/成交量/流通市值；沪亿元/亿股，深元）
  - 两融账户：akshare stock_margin_account_info（二级源，13 列原样，T-1 更新）
  - 全A个股快照：akshare stock_zh_a_spot（二级源兜底，逐股量/额，仅当日快照不可回溯）
    成交集中度与涨跌家数无直采接口，由计算层从该快照派生。
  - 股债性价比：韭圈儿/投研工作台 api/equity-bond（三级源，沪深300 FED 风险溢价日频直采）
  - 中美国债收益率：中债曲线 + 东财中美国债 + 新浪美国 1 年，按交易日合并
  - 股指期货持仓与基差：中金所会员持仓排名（前20名会员合计，rank=999）+ 中金所期指
    日行情结算价 + 新浪基准指数收盘（akshare 封装）；IF/IH/IC/IM 四品种主力合约
    （东方财富主力连续切换规则，收盘后判定次日生效），落库多单量/增减、空单量/增减、
    净仓位、期指结算价、基准指数、指数涨跌、基差

范围：默认最近一个已结束交易日；可用 start_date/end_date 覆盖。
快照接口只返回当日数据，指定历史区间时只对当日快照落库（历史靠逐日采集积累）。
运维监控：每个接口一次调用，记录到 Monitor（状态/失败原因/重试次数/耗时）。
"""
from __future__ import annotations

import importlib
import logging
import sys
import time
from datetime import date as _date, datetime, timedelta
from pathlib import Path

import pandas as pd

import market_data.storage as storage
from . import ak_compat
from ._shared import fetch_with_retry, report
from .snapshot import SOURCE_SNAPSHOT, collect_snapshot, sina_snapshot_trade_date
from .trade_calendar import last_completed_trade_day
from market_data.monitoring import describe_failure
from market_data.premium_series import (
    COLLECTED_RISK_PREMIUM_SERIES,
    RISK_PREMIUM_BY_CODE,
)

_BACKFILL_DIR = Path(__file__).resolve().parents[2] / "scripts" / "backfill"


def _backfill_module(name: str):
    """导入 scripts/backfill 下的补数模块。

    涨跌家数、成交集中度的接口解析逻辑与补数脚本共用同一套实现，
    避免两处各写一份解析导致口径漂移。脚本目录不在包内，需显式入 path。
    """
    if str(_BACKFILL_DIR) not in sys.path:
        sys.path.insert(0, str(_BACKFILL_DIR))
    return importlib.import_module(name)

logger = logging.getLogger(__name__)

SOURCE_EXCHANGE = "上交所/深交所每日概况（akshare 封装）"
SOURCE_MARGIN = "中国证券金融两融账户（akshare stock_margin_account_info）"
SOURCE_BREADTH_SINA = "新浪财经全A快照（MCP失败降级派生）"
SOURCE_RISK_PREMIUM = "韭圈儿·股债性价比(FED/股息溢价)"
SOURCE_INDEX_VALUATION = "韭圈儿·指数估值(PE/风险溢价/股息率)"
SOURCE_BOND_YIELD = "中债国债收益率曲线 + 中美国债收益率（akshare）"
FUNDDB_EQUITY_BOND_API = "https://ai2.jiucaishuo.com/api/equity-bond"
FUNDDB_INDEX_VALUATION_API = "https://ai2.jiucaishuo.com/api/index-valuation/history"

RAW_KEYS = ("exchange", "margin", "snapshot")
SOURCES_KEYS = RAW_KEYS + ("breadth", "congestion", "risk_premium", "bond_yield", "index_futures")

# 国债收益率期限（年）→ 落库列前缀。中美各 4 个期限，共 8 列。
BOND_YIELD_TERMS = (1, 5, 10, 30)

# 中债曲线接口（ak.bond_china_yield）单次查询跨度超过约 1 年即静默返回 0 行（不抛异常），
# 长区间直接调用会把「上游拒绝」误判成「无数据」，进而覆盖掉历史中国国债列；
# 因此长区间按 ≤360 天分段请求后合并去重。
BOND_CHINA_MAX_SPAN_DAYS = 360

# 股指期货持仓与基差（中金所官方数据，经 akshare 封装）：
# (品种, 品种名称, 基准指数代码)。每交易日取「主力合约」的前20名会员持仓汇总行
# （rank=999）与同合约结算价，再关联对应基准指数收盘与涨跌。主力合约按东方财富
# 主力连续切换规则确定：每日收盘后判断、下一交易日生效——当日成交量与持仓量
# 同为最大的合约成为新主力；当前主力失去成交量/持仓量双最大时，中金所品种让位给
# 当日成交量最大合约；其余情况维持原主力不变。
SOURCE_INDEX_FUTURES = "中金所会员持仓排名/期指日行情 + 新浪指数（akshare）"
INDEX_FUTURES_SPECS: tuple[tuple[str, str, str], ...] = (
    ("IF", "沪深300股指期货", "000300"),
    ("IH", "上证50股指期货", "000016"),
    ("IC", "中证500股指期货", "000905"),
    ("IM", "中证1000股指期货", "000852"),
)
INDEX_FUTURES_INDEX_SYMBOLS: dict[str, str] = {
    "000300": "sh000300",
    "000016": "sh000016",
    "000905": "sh000905",
    "000852": "sh000852",
}


def catalog() -> list[dict]:
    """交易类别可采集的原始数据源清单，供 Web 精确采集下拉/预览。"""
    return [
        {"code": "exchange", "name": "交易所每日概况", "iface": "sse_deal_daily+szse_summary",
         "unit": "亿元/元", "granularity": "交易日", "source": SOURCE_EXCHANGE,
         "fields": "成交额/成交量/流通市值/总市值（沪深股票行）"},
        {"code": "margin", "name": "两融账户", "iface": "stock_margin_account_info",
         "unit": "亿元/人", "granularity": "交易日", "source": SOURCE_MARGIN,
         "fields": "13 列：融资/融券余额、维持担保比例、有负债投资者数等"},
        {"code": "snapshot", "name": "全A个股快照", "iface": "stock_zh_a_spot",
         "unit": "元", "granularity": "交易日", "source": SOURCE_SNAPSHOT,
         "fields": "逐股涨跌幅/成交量/成交额（派生集中度与涨跌家数）"},
        {"code": "breadth", "name": "市场宽度（涨跌家数）", "iface": "mx_comprehensive_finance_data",
         "unit": "家", "granularity": "交易日", "source": "东方财富MCP·全A涨跌家数",
         "fields": "上涨/下跌/平盘家数（支持精确采集与历史补数）"},
        {"code": "congestion", "name": "成交集中度（前5%）", "iface": "legulegu api/stockdata/ashares-congestion",
         "unit": "%", "granularity": "交易日", "source": "乐咕乐股·大盘拥挤度",
         "fields": "前5%成交额/全部A股成交额/集中度（支持精确采集与历史补数）"},
        {"code": "risk_premium", "name": "权益溢价与指数估值（15 指标）",
         "iface": "funddb api/equity-bond + api/index-valuation/history",
         "unit": "% / 倍", "granularity": "交易日",
         "source": SOURCE_RISK_PREMIUM + " / " + SOURCE_INDEX_VALUATION,
         "fields": "权益溢价 7 项（6 采集 + 1 派生）：沪深300/万得全A 风险溢价率与股息溢价率（equity-bond）；"
                   "中证红利风险溢价率(metric=premium_diff)/股息率(metric=xilv)（index-valuation）；"
                   "中证红利股息溢价率由数据处理阶段派生（股息率−10年期国债收益率）；"
                   "指数 PE 8 项（metric=pe，code=标的指数代码）：科创50/创业板指/科创综指/中证500/"
                   "中证1000/中证2000/纳斯达克100/标普500，risk_premium 存 PE 倍数、close 存指数收盘；"
                   "支持按任意指标单独采集（精确采集 series_codes）"},
        {"code": "bond_yield", "name": "国债收益率（中美各 1/5/10/30 年）", "iface": "bond_china_yield+bond_zh_us_yield_em+bond_gb_us_sina",
         "unit": "%", "granularity": "交易日", "source": SOURCE_BOND_YIELD,
         "fields": "中国1/5/10/30年期（中债国债收益率曲线）、美国5/10/30年期（bond_zh_us_yield_em）、美国1年期（新浪，2023-01 起）"},
        {"code": "index_futures", "name": "股指期货持仓与基差（IF/IH/IC/IM）",
         "iface": "futures_rank_table_cffex+futures_daily_cffex+index_zh_daily_sina",
         "unit": "手/点", "granularity": "交易日", "source": SOURCE_INDEX_FUTURES,
         "fields": "IF沪深300/IH上证50/IC中证500/IM中证1000 四品种主力合约（前20名会员合计，东财主力连续规则）：多单量/多单增减、空单量/空单增减、净仓位（多−空）、期指结算价、基准指数、指数涨跌、基差（基准指数−期指结算价）；同批全合约每日汇总写入 trade_index_futures_contract_raw（不单独计源）"},
    ]


def _collect_exchange(start_date: str, end_date: str, *, retries: int,
                      retry_interval: float, monitor, collected_at: str) -> pd.DataFrame:
    """逐交易日采集沪深交易所概况原始字段。"""
    dates = pd.date_range(start=start_date, end=end_date, freq="D")
    day_list = [d.strftime("%Y-%m-%d") for d in dates]
    # 精确采集可给长区间（如 2000-2020），逐日请求过多；限制为最近 60 个自然日内的工作日，
    # 长历史由计算层用已落库数据，不在一次采集中拉全量。
    if len(day_list) > 90:
        logger.warning("[交易·交易所] 区间 %s~%s 跨度过大，仅采集最近 90 自然日", start_date, end_date)
        day_list = day_list[-90:]
    frames = []
    for day in day_list:
        ymd = day.replace("-", "")
        row = {"trade_date": day, "source": SOURCE_EXCHANGE, "collected_at": collected_at}
        # 上交所
        started = time.time()
        try:
            sse = fetch_with_retry(lambda: ak_compat.resolve("stock_sse_deal_daily")(date=ymd),
                                   retries=retries, retry_interval=retry_interval)
            # 接口为长表：首列「单日情况」=[挂牌数/市价总值/流通市值/成交金额/成交量...]，
            # 「股票」等为数据列。按行名取值。
            if "单日情况" not in sse.columns or "股票" not in sse.columns:
                raise ValueError("上交所返回结构异常（缺「单日情况」或「股票」列）")
            def sse_val(item: str):
                matched = sse[sse["单日情况"] == item]
                if matched.empty:
                    return None
                return pd.to_numeric(matched.iloc[0]["股票"], errors="coerce")
            row.update({
                "sse_amount": sse_val("成交金额"),
                "sse_volume": sse_val("成交量"),
                "sse_float_mv": sse_val("流通市值"),
                "sse_total_mv": sse_val("市价总值"),
            })
            report(monitor, category="交易", key="trade.sse_deal_daily", name="上交所每日概况",
                   status="success", params={"date": ymd}, started=started,
                   attempts=retries, rows=1)
        except Exception as exc:  # noqa: BLE001 - 上交所当日失败只落 failed 记录，深交所与后续交易日继续
            reason = describe_failure(exc, extra=f"接口=stock_sse_deal_daily | date={ymd}")
            report(monitor, category="交易", key="trade.sse_deal_daily", name="上交所每日概况",
                   status="failed", params={"date": ymd}, started=started,
                   attempts=retries, rows=0, error=reason)
            logger.warning("[交易·上交所] %s 失败：%s", day, reason)
        # 深交所
        started = time.time()
        try:
            szse = fetch_with_retry(lambda: ak_compat.resolve("stock_szse_summary")(date=ymd),
                                    retries=retries, retry_interval=retry_interval)
            szse_stock = szse[szse["证券类别"] == "股票"]
            if szse_stock.empty:
                raise ValueError("深交所返回无「股票」行")
            z = szse_stock.iloc[0]
            row.update({
                "szse_amount": pd.to_numeric(z.get("成交金额"), errors="coerce"),
                "szse_float_mv": pd.to_numeric(z.get("流通市值"), errors="coerce"),
                "szse_total_mv": pd.to_numeric(z.get("总市值"), errors="coerce"),
            })
            report(monitor, category="交易", key="trade.szse_summary", name="深交所证券类别统计",
                   status="success", params={"date": ymd}, started=started,
                   attempts=retries, rows=1)
        except Exception as exc:  # noqa: BLE001 - 深交所同上：单市场失败不阻断逐日采集
            reason = describe_failure(exc, extra=f"接口=stock_szse_summary | date={ymd}")
            report(monitor, category="交易", key="trade.szse_summary", name="深交所证券类别统计",
                   status="failed", params={"date": ymd}, started=started,
                   attempts=retries, rows=0, error=reason)
            logger.warning("[交易·深交所] %s 失败：%s", day, reason)
        # 只有至少一个市场的核心成交额有效才落库，避免落全空/半空脏行
        if pd.notna(row.get("sse_amount")) or pd.notna(row.get("szse_amount")):
            frames.append(row)
        else:
            logger.warning("[交易·交易所] %s 沪深成交额均无效，跳过落库", day)
    if not frames:
        return pd.DataFrame()
    return pd.DataFrame(frames)


def _collect_margin(start_date: str, end_date: str, *, retries: int,
                    retry_interval: float, monitor, collected_at: str) -> pd.DataFrame:
    """采集两融账户 13 列原始数据（T-1，长历史接口）。"""
    import akshare as ak

    started = time.time()
    raw = fetch_with_retry(ak.stock_margin_account_info,
                           retries=retries, retry_interval=retry_interval)
    if raw.empty:
        reason = "两融账户接口返回空数据"
        report(monitor, category="交易", key="trade.margin_account", name="两融账户信息",
               status="failed", params={"start": start_date, "end": end_date},
               started=started, attempts=retries, rows=0, error=reason)
        logger.warning("[交易·两融] %s", reason)
        return pd.DataFrame()
    raw = raw.copy()
    raw["日期"] = pd.to_datetime(raw["日期"], errors="coerce").dt.strftime("%Y-%m-%d")
    raw = raw.dropna(subset=["日期"])
    raw = raw[(raw["日期"] >= start_date) & (raw["日期"] <= end_date)]
    if raw.empty:
        report(monitor, category="交易", key="trade.margin_account", name="两融账户信息",
               status="success", params={"start": start_date, "end": end_date},
               started=started, attempts=retries, rows=0)
        return pd.DataFrame()
    rename = {
        "日期": "trade_date", "融资余额": "financing_balance", "融券余额": "securities_balance",
        "融资买入额": "financing_buy", "融券卖出额": "securities_sell",
        "平均维持担保比例": "margin_ratio", "有融资融券负债的投资者数量": "debt_investors",
        "担保物总价值": "collateral_value", "参与交易的投资者数量": "active_investors",
        "个人投资者数量": "individual_investors", "机构投资者数量": "institutional_investors",
        "证券公司数量": "broker_count", "营业部数量": "branch_count",
    }
    out = raw.rename(columns=rename)
    out = out[[c for c in rename.values() if c in out.columns]].copy()
    out["source"] = SOURCE_MARGIN
    out["collected_at"] = collected_at
    report(monitor, category="交易", key="trade.margin_account", name="两融账户信息",
           status="success", params={"start": start_date, "end": end_date,
                                     "interface": "stock_margin_account_info"},
           started=started, attempts=retries, rows=len(out))
    logger.info("[交易·两融] 采集 %d 行（%s ~ %s）", len(out), start_date, end_date)
    return out


def _breadth_from_snapshot(start_date: str, end_date: str, *, db_path,
                           collected_at: str) -> pd.DataFrame:
    """MCP 失败时从快照派生涨跌家数：优先已落库快照，其次实时新浪（仅当日）。"""
    have = set()
    if db_path:
        existing = storage.read_trade_raw(db_path, "breadth", start=start_date, end=end_date)
        if not existing.empty:
            have = {str(d)[:10] for d in existing["trade_date"]}
    requested = {d.strftime("%Y-%m-%d") for d in pd.date_range(start_date, end_date)
                 if d.weekday() < 5}
    missing_days = sorted(requested - have)
    if not missing_days:
        return pd.DataFrame()

    rows = []
    if db_path:
        snap = storage.read_trade_raw(db_path, "snapshot", start=start_date, end=end_date)
        if not snap.empty:
            for day, group in snap.groupby("trade_date"):
                day = str(day)[:10]
                if day in have:  # 已有原数据不覆盖
                    continue
                pct = pd.to_numeric(group.get("pct_change"), errors="coerce")
                rows.append({
                    "trade_date": day,
                    "up_count": int((pct > 0).sum()),
                    "down_count": int((pct < 0).sum()),
                    "flat_count": int((pct == 0).sum() + pct.isna().sum()),
                    "source": SOURCE_BREADTH_SINA,
                    "collected_at": collected_at,
                })
    if rows:
        return pd.DataFrame(rows)

    # 已落库快照无覆盖时才走实时新浪；快照只有当日，不能补历史
    snap = ak_compat.resolve("stock_zh_a_spot")()
    day = sina_snapshot_trade_date()
    if not (start_date <= day <= end_date):
        raise RuntimeError(
            f"新浪快照仅覆盖 {day}，不在请求区间 {start_date}~{end_date}；历史日期禁止跨日降级"
        )
    if day in have:
        return pd.DataFrame()
    pct = pd.to_numeric(snap.get("涨跌幅"), errors="coerce")
    return pd.DataFrame([{
        "trade_date": day,
        "up_count": int((pct > 0).sum()),
        "down_count": int((pct < 0).sum()),
        "flat_count": int((pct == 0).sum() + pct.isna().sum()),
        "source": SOURCE_BREADTH_SINA,
        "collected_at": collected_at,
    }])


def _breadth_all_present(db_path, start_date: str, end_date: str) -> bool:
    """请求区间内的工作日涨跌家数是否均已落库，避免已有时误报失败。"""
    if not db_path:
        return False
    requested = {d.strftime("%Y-%m-%d") for d in pd.date_range(start_date, end_date)
                 if d.weekday() < 5}
    if not requested:
        return False
    existing = storage.read_trade_raw(db_path, "breadth", start=start_date, end=end_date)
    have = {str(d)[:10] for d in existing["trade_date"]} if not existing.empty else set()
    return requested <= have


def _collect_breadth(start_date: str, end_date: str, *, monitor,
                     collected_at: str, db_path=None) -> pd.DataFrame:
    """按明确区间采集涨跌家数（东财 MCP），失败降级新浪快照并留痕。"""
    started = time.time()
    try:
        _breadth = _backfill_module("backfill_trade_breadth")
        SOURCE, parse_breadth = _breadth.SOURCE, _breadth.parse_breadth
        mcp_call = _backfill_module("backfill_trade_eastmoney").mcp_call

        query = (f"东方财富全A(沪深京)(800004.EI)指数在{start_date}至{end_date}每个交易日的"
                 "上涨家数、下跌家数、平盘家数，请完整列出所有交易日")
        got = parse_breadth(mcp_call(query, tool="mx_comprehensive_finance_data"))
        rows = [{
            "trade_date": day, "up_count": rec.get("up_count"),
            "down_count": rec.get("down_count"), "flat_count": rec.get("flat_count"),
            "source": SOURCE, "collected_at": collected_at,
        } for day, rec in sorted(got.items()) if start_date <= day <= end_date]
        df = pd.DataFrame(rows)
        report(monitor, category="交易", key="trade.market_breadth", name="涨跌家数",
               status="success", params={"start": start_date, "end": end_date},
               started=started, attempts=1, rows=len(df))
        return df
    except Exception as exc:  # noqa: BLE001 - 外部数据不可用时降级新浪
        fallback_error = ""
        try:
            df = _breadth_from_snapshot(start_date, end_date, db_path=db_path,
                                        collected_at=collected_at)
            if not df.empty:
                report(monitor, category="交易", key="trade.market_breadth", name="涨跌家数(新浪降级)",
                       status="success",
                       params={"start": start_date, "end": end_date,
                               "degraded_from": "mx_comprehensive_finance_data"},
                       started=started, attempts=1, rows=len(df),
                       error=describe_failure(exc))
                logger.warning("[交易·涨跌家数] MCP 失败，已降级新浪快照派生 %d 日：%s",
                               len(df), exc)
                return df
            if _breadth_all_present(db_path, start_date, end_date):
                report(monitor, category="交易", key="trade.market_breadth", name="涨跌家数(已存在跳过)",
                       status="success",
                       params={"start": start_date, "end": end_date,
                               "skipped_existing": True},
                       started=started, attempts=1, rows=0,
                       error=describe_failure(exc))
                logger.info("[交易·涨跌家数] MCP 失败，但请求区间原始数据已存在，跳过降级：%s", exc)
                return df
        except Exception as fb_exc:  # noqa: BLE001
            fallback_error = f"；新浪降级失败：{describe_failure(fb_exc)}"
        reason = describe_failure(exc) + fallback_error
        report(monitor, category="交易", key="trade.market_breadth", name="涨跌家数",
               status="failed", params={"start": start_date, "end": end_date},
               started=started, attempts=1, rows=0, error=reason)
        logger.warning("[交易·涨跌家数] 采集失败：%s", reason)
        return pd.DataFrame()


def _collect_congestion(start_date: str, end_date: str, *, monitor,
                        collected_at: str) -> pd.DataFrame:
    """按明确区间采集成交集中度（乐咕同源接口 + 最新表）。"""
    started = time.time()
    try:
        _congestion = _backfill_module("backfill_trade_congestion")
        fetch_api_items = _congestion.fetch_api_items
        parse_api_items = _congestion.parse_api_items
        parse_latest_table = _congestion.parse_latest_table

        items, html = fetch_api_items()
        values: dict[str, dict] = {}
        values.update(parse_api_items(items, start_date, end_date))
        values.update(parse_latest_table(html, start_date, end_date))
        rows = []
        for day in sorted(values):
            row = dict(values[day])
            row["collected_at"] = collected_at
            rows.append(row)
        df = pd.DataFrame(rows)
        report(monitor, category="交易", key="trade.congestion", name="成交集中度",
               status="success", params={"start": start_date, "end": end_date},
               started=started, attempts=1, rows=len(df))
        return df
    except Exception as exc:  # noqa: BLE001 - 外部数据不可用时只记失败
        report(monitor, category="交易", key="trade.congestion", name="成交集中度",
               status="failed", params={"start": start_date, "end": end_date},
               started=started, attempts=1, rows=0, error=describe_failure(exc))
        logger.warning("[交易·成交集中度] 采集失败：%s", exc)
        return pd.DataFrame()


def _premium_request_years(start_date: str) -> str:
    """近一年区间用 years=1 减少流量；跨年/历史回补用 years=-1 取全历史。"""
    try:
        start = datetime.strptime(str(start_date)[:10], "%Y-%m-%d").date()
    except ValueError:
        return "-1"
    return "1" if (_date.today() - start).days <= 330 else "-1"


def _collect_risk_premium(start_date: str, end_date: str, *, monitor,
                          collected_at: str, retries: int = 3,
                          retry_interval: float = 2.0,
                          series_codes: list[str] | None = None) -> pd.DataFrame:
    """直接采集权益溢价与指数 PE 采集序列（韭圈儿/投研工作台），可按 series_codes 单独采集。

    14 个采集序列分属两个接口（series_codes 省略/为空 = 全部采集）：
      - equity-bond（4 序列）：`tab/code` 区分
        hs300_fed(tab=fed, code=000300.SH) / wind_a_fed(tab=fed, code=881001.WI)
        hs300_dividend(tab=dividend, code=000300.SH) / wind_a_dividend(tab=dividend, code=881001.WI)
      - index-valuation/history（中证红利 2 序列 + 指数 PE 8 序列）：`code/metric` 区分
        csi_dividend_fed(metric=premium_diff) / csi_dividend_yield(metric=xilv)，code=000922.CSI；
        指数 PE 8 序列 metric=pe（科创50/创业板指/科创综指/中证500/中证1000/中证2000/
        纳斯达克100/标普500），years2=10。
    派生序列 csi_dividend（中证红利股息溢价率）不在采集层生成，由数据处理阶段按
    股息率 − 当日 cn_10y 计算并写入现有原始长表。
    每序列独立重试与监控（`trade.risk_premium.{series_code}`），单个序列失败不影响其余
    序列落库；只采集所选序列，完成度按本次所选采集序列判定（见 pipeline `all_required`）。
    """
    wanted = None
    if series_codes:
        wanted = {str(c).strip() for c in series_codes if str(c).strip()}
        unknown = wanted - set(RISK_PREMIUM_BY_CODE)
        if unknown:
            raise ValueError(f"未知权益溢价/指数PE序列：{', '.join(sorted(unknown))}")
    import requests

    base_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
        "Referer": "https://www.funddb.cn/indicators?tab=gap",
    }
    years = _premium_request_years(start_date)
    frames: list[pd.DataFrame] = []
    failures: list[str] = []

    for spec in COLLECTED_RISK_PREMIUM_SERIES:
        if wanted is not None and spec["code"] not in wanted:
            continue
        code, name = spec["code"], spec["name"]
        api = spec.get("api", "equity-bond")
        started = time.time()
        if api == "index-valuation":
            url = FUNDDB_INDEX_VALUATION_API
            params = {"code": spec["index"], "metric": spec["metric"], "years2": "10"}
            req_headers = {**base_headers,
                           "Referer": f"https://www.funddb.cn/index/{spec['index']}"}
            source_name = SOURCE_INDEX_VALUATION
            report_params = {"start": start_date, "end": end_date,
                             "code": spec["index"], "metric": spec["metric"],
                             "years2": "10", "series_code": code}
            api_label = "指数估值接口"
        else:
            url = FUNDDB_EQUITY_BOND_API
            params = {
                "tab": spec["tab"], "code": spec["index"], "mode": "diff",
                "years": years, "years2": "5",
            }
            req_headers = base_headers
            source_name = SOURCE_RISK_PREMIUM
            report_params = {"start": start_date, "end": end_date,
                             "tab": spec["tab"], "code": spec["index"],
                             "mode": "diff", "series_code": code}
            api_label = "股债性价比接口"

        def fetch() -> pd.DataFrame:
            resp = requests.get(url, params=params, headers=req_headers, timeout=60)
            resp.raise_for_status()
            payload = resp.json()
            if not isinstance(payload, dict) or not isinstance(payload.get("series"), list):
                raise RuntimeError(f"{api_label}返回异常：{str(payload)[:200]}")
            if not payload["series"]:
                raise RuntimeError(f"{api_label}返回空序列")
            return pd.DataFrame(payload["series"])

        try:
            source_df = fetch_with_retry(fetch, retries=retries,
                                          retry_interval=retry_interval)
            if source_df.empty:
                raise RuntimeError(f"{api_label}未返回可用数据")
            rows = []
            for _, item in source_df.iterrows():
                day = str(item.get("date", ""))[:10]
                if not day or not (start_date <= day <= end_date):
                    continue
                rows.append({
                    "trade_date": day,
                    "series_code": code,
                    "series_name": name,
                    "risk_premium": item.get("value"),
                    "ratio": item.get("ratio"),
                    "close": item.get("close"),
                    "ma70": item.get("ma70"),
                    "avg": item.get("avg", item.get("roll_avg")),
                    "upper1std": item.get("upper1std"),
                    "lower1std": item.get("lower1std"),
                    "upper2std": item.get("upper2std"),
                    "lower2std": item.get("lower2std"),
                    "source": source_name,
                    "collected_at": collected_at,
                })
            df = pd.DataFrame(rows)
            report(monitor, category="交易", key=f"trade.risk_premium.{code}", name=name,
                   status="success", params=report_params,
                   started=started, attempts=1, rows=len(df))
            if not df.empty:
                frames.append(df)
        except Exception as exc:  # noqa: BLE001 - 单序列失败隔离，不阻断其余序列
            reason = describe_failure(exc)
            failures.append(f"{code}: {reason}")
            report(monitor, category="交易", key=f"trade.risk_premium.{code}", name=name,
                   status="failed", params=report_params,
                   started=started, attempts=retries, rows=0, error=reason)
            logger.warning("[交易·权益溢价] %s 采集失败：%s", name, reason)

    if not frames:
        if failures:
            logger.warning("[交易·权益溢价] 本次所选序列全部失败：%s", "；".join(failures))
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True, sort=False)


def _fetch_bond_china_yield(ak, start_date: str, end_date: str, *, retries: int,
                            retry_interval: float) -> tuple[pd.DataFrame, list[str]]:
    """分段调用 ak.bond_china_yield 并合并去重，返回 (DataFrame, 警告列表)。

    上游单次查询跨度超过约 1 年即静默返回 0 行且不报错；这里按
    BOND_CHINA_MAX_SPAN_DAYS 天分段调用，并把异常 / 长区间空返记入 warnings，
    供监控作为部分错误显式上报（不再出现 success + partial_errors=None）。
    """
    start_d = _date.fromisoformat(start_date)
    end_d = _date.fromisoformat(end_date)
    if start_d > end_d:
        return pd.DataFrame(), []
    frames: list[pd.DataFrame] = []
    warnings: list[str] = []
    cursor = start_d
    while cursor <= end_d:
        chunk_end = min(cursor + timedelta(days=BOND_CHINA_MAX_SPAN_DAYS - 1), end_d)
        s, e = cursor.strftime("%Y-%m-%d"), chunk_end.strftime("%Y-%m-%d")
        try:
            chunk = fetch_with_retry(
                lambda s=s, e=e: ak.bond_china_yield(
                    start_date=s.replace("-", ""), end_date=e.replace("-", "")),
                retries=retries, retry_interval=retry_interval)
            if chunk is not None and not chunk.empty:
                frames.append(chunk)
            elif (chunk_end - cursor).days >= 7:
                # 单日 / 几天（节假日）空返属正常；跨周的整段空返大概率是上游限制或故障
                warnings.append(f"中国国债收益率(bond_china_yield) {s}~{e} 返回空")
        except Exception as exc:  # noqa: BLE001 - 单段失败不阻断其它分段
            warnings.append(f"中国国债收益率(bond_china_yield) {s}~{e}：{describe_failure(exc)}")
            logger.warning("[交易·国债] 中国国债收益率分段 %s~%s 失败：%s", s, e, exc)
        cursor = chunk_end + timedelta(days=1)
    if not frames:
        return pd.DataFrame(), warnings
    out = pd.concat(frames, ignore_index=True, sort=False)
    if "日期" in out.columns:
        out["日期"] = out["日期"].astype(str)
        # 同一天会返回多条不同曲线（国债 / 国开债 / 地方债…），必须按「曲线 + 日期」去重，
        # 只按日期去重会把国债曲线挤掉
        keys = [c for c in ("曲线名称", "日期") if c in out.columns]
        out = out.drop_duplicates(subset=keys, keep="last")
    if len(warnings) > 6:
        warnings = warnings[:5] + [f"…另有 {len(warnings) - 5} 段中国国债分段异常"]
    return out, warnings


def _collect_bond_yield(start_date: str, end_date: str, *, monitor,
                        collected_at: str, retries: int = 3,
                        retry_interval: float = 2.0) -> pd.DataFrame:
    """采集中美国债收益率（中国/美国各 1、5、10、30 年期）。

    三个数据源职责分明，均只取源值、不做任何派生计算：
      - 中国 1/5/10/30 年：bond_china_yield「中债国债收益率曲线」
      - 美国 5/10/30 年：bond_zh_us_yield_em（一次返回中美两国，历史可回溯到 1990 年代）
      - 美国 1 年：bond_gb_us_sina(美国1年期国债) 的 close（新浪仅 2023-01 起，更早留空）

    三个源按交易日合并为一行：任一源当日有值即落库，缺的期限列留 NaN，
    不做跨日插值、不回填，避免把非当日数据伪装成当日观测。
    """
    import akshare as ak

    started = time.time()
    frames: list[pd.DataFrame] = []
    errors: list[str] = []

    # ① 中国 1/5/10/30 年（国债收益率曲线，含 1 年期）：上游单次跨度有限，长区间分段采集
    try:
        cn, cn_warnings = _fetch_bond_china_yield(
            ak, start_date, end_date, retries=retries, retry_interval=retry_interval)
        errors.extend(cn_warnings)
        if not cn.empty and "曲线名称" in cn.columns:
            cn = cn[cn["曲线名称"].astype(str).str.contains("国债", na=False)].copy()
        if not cn.empty:
            cn["trade_date"] = pd.to_datetime(cn["日期"], errors="coerce").dt.strftime("%Y-%m-%d")
            cn = cn.dropna(subset=["trade_date"])
            out = pd.DataFrame({"trade_date": cn["trade_date"]})
            for term in BOND_YIELD_TERMS:
                col = f"{term}年"
                out[f"cn_{term}y"] = (pd.to_numeric(cn[col], errors="coerce")
                                      if col in cn.columns else pd.NA)
            frames.append(out)
        elif not cn_warnings:
            # 中国源空返必须显式记为部分错误，避免「success + partial_errors=None」掩盖缺数
            errors.append(f"中国国债收益率(bond_china_yield)：区间 {start_date}~{end_date} 返回空")
            logger.warning("[交易·国债] 中国国债收益率返回空（%s ~ %s）", start_date, end_date)
    except Exception as exc:  # noqa: BLE001 - 单源失败不影响其它期限
        errors.append(f"中国国债收益率(bond_china_yield)：{describe_failure(exc)}")
        logger.warning("[交易·国债] 中国国债收益率失败：%s", exc)

    # ② 美国 5/10/30 年（bond_zh_us_yield_em，历史长）
    try:
        us = fetch_with_retry(lambda: ak.bond_zh_us_yield_em(start_date="19900101"),
                              retries=retries, retry_interval=retry_interval)
        if not us.empty:
            us["trade_date"] = pd.to_datetime(us["日期"], errors="coerce").dt.strftime("%Y-%m-%d")
            us = us.dropna(subset=["trade_date"])
            us = us[(us["trade_date"] >= start_date) & (us["trade_date"] <= end_date)]
            out = pd.DataFrame({"trade_date": us["trade_date"]})
            for term in BOND_YIELD_TERMS:
                if term == 1:  # 该接口未提供 1 年期，由 ③ 补齐
                    continue
                col = f"美国国债收益率{term}年"
                out[f"us_{term}y"] = (pd.to_numeric(us[col], errors="coerce")
                                      if col in us.columns else pd.NA)
            if "us_5y" in out.columns or "us_10y" in out.columns:
                frames.append(out)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"美国国债收益率(bond_zh_us_yield_em)：{describe_failure(exc)}")
        logger.warning("[交易·国债] 美国国债收益率失败：%s", exc)

    # ③ 美国 1 年期（新浪，仅 2023-01 起）
    try:
        u1 = fetch_with_retry(lambda: ak.bond_gb_us_sina(symbol="美国1年期国债"),
                              retries=retries, retry_interval=retry_interval)
        if not u1.empty and "close" in u1.columns:
            u1 = u1.copy()
            u1["trade_date"] = pd.to_datetime(u1["date"], errors="coerce").dt.strftime("%Y-%m-%d")
            u1 = u1.dropna(subset=["trade_date"])
            u1 = u1[(u1["trade_date"] >= start_date) & (u1["trade_date"] <= end_date)]
            if not u1.empty:
                frames.append(pd.DataFrame({
                    "trade_date": u1["trade_date"],
                    "us_1y": pd.to_numeric(u1["close"], errors="coerce"),
                }))
    except Exception as exc:  # noqa: BLE001
        errors.append(f"美国1年期国债(bond_gb_us_sina)：{describe_failure(exc)}")
        logger.warning("[交易·国债] 美国1年期失败：%s", exc)

    if not frames:
        reason = "；".join(errors) or f"区间 {start_date}~{end_date} 无国债收益率数据"
        report(monitor, category="交易", key="trade.bond_yield", name="国债收益率(中/美 1·5·10·30年)",
               status="failed", params={"start": start_date, "end": end_date},
               started=started, attempts=retries, rows=0, error=reason)
        logger.warning("[交易·国债] 采集失败：%s", reason)
        return pd.DataFrame()

    merged = frames[0]
    for f in frames[1:]:
        merged = merged.merge(f, on="trade_date", how="outer")
    merged = merged[(merged["trade_date"] >= start_date)
                    & (merged["trade_date"] <= end_date)]
    # 某个源整段缺数时仍补齐对应列为 NaN，保持 8 列结构一致（缺值落库为 NULL）
    for term in BOND_YIELD_TERMS:
        for prefix in ("cn", "us"):
            col = f"{prefix}_{term}y"
            if col not in merged.columns:
                merged[col] = float("nan")
    merged = merged.sort_values("trade_date").reset_index(drop=True)
    merged["source"] = SOURCE_BOND_YIELD
    merged["collected_at"] = collected_at

    report(monitor, category="交易", key="trade.bond_yield", name="国债收益率(中/美 1·5·10·30年)",
           status="success", params={"start": start_date, "end": end_date,
                                     "partial_errors": errors or None},
           started=started, attempts=retries, rows=len(merged),
           error="；".join(errors))
    logger.info("[交易·国债] 采集 %d 行（%s ~ %s）%s", len(merged), start_date, end_date,
                f"，部分源失败：{errors}" if errors else "")
    return merged



def _futures_num(value):
    """源值转浮点：缺值/非数字返回 None（原值落库，不做单位换算）。"""
    if value is None or value == "":
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num != num:  # NaN
        return None
    return num


def _futures_int(value):
    num = _futures_num(value)
    return int(num) if num is not None else None


def _futures_contract_key(symbol, variety) -> tuple[int, int] | None:
    """解析合约代码 `{品种}{YY}{MM}` → (YY, MM)；不匹配返回 None。"""
    text = str(symbol or "").strip().upper()
    head = str(variety or "").strip().upper()
    if not head or not text.startswith(head) or len(text) != len(head) + 4:
        return None
    tail = text[len(head):]
    if not tail.isdigit():
        return None
    month = int(tail[2:])
    if not 1 <= month <= 12:
        return None
    return int(tail[:2]), month


def _fetch_futures_rank(trade_date: str) -> pd.DataFrame:
    """中金所会员持仓排名（成交量/多单/空单三张榜，rank=999 为前20合计）。"""
    fn = ak_compat.resolve("futures_rank_table_cffex")
    df = fn(date=str(trade_date).replace("-", ""), symbols="IF,IH,IC,IM")
    return df if isinstance(df, pd.DataFrame) else pd.DataFrame()


def _fetch_futures_daily(trade_date: str) -> pd.DataFrame:
    """中金所全部合约日行情（含官方结算价 settle）。"""
    fn = ak_compat.resolve("futures_daily_cffex")
    df = fn(date=str(trade_date).replace("-", ""))
    return df if isinstance(df, pd.DataFrame) else pd.DataFrame()


def _fetch_futures_index(spot_code: str) -> pd.DataFrame:
    """新浪基准指数日线（与指数采集同一接口），返回 date/close 原始列。"""
    symbol = INDEX_FUTURES_INDEX_SYMBOLS.get(spot_code)
    if not symbol:
        return pd.DataFrame()
    return ak_compat.index_daily(symbol=symbol)


def _normalize_index_series(raw: pd.DataFrame) -> pd.DataFrame:
    """指数日线 → trade_date / close / spot_change（收盘 − 前一交易日收盘）。"""
    if raw is None or raw.empty or "date" not in raw.columns or "close" not in raw.columns:
        return pd.DataFrame(columns=["trade_date", "close", "spot_change"])
    df = raw[["date", "close"]].copy()
    df["trade_date"] = pd.to_datetime(df["date"], errors="coerce").dt.strftime("%Y-%m-%d")
    df["close"] = pd.to_numeric(df["close"], errors="coerce")
    df = df.dropna(subset=["trade_date", "close"]).sort_values("trade_date").reset_index(drop=True)
    df["spot_change"] = df["close"].diff()
    return df[["trade_date", "close", "spot_change"]]


def _load_index_series(*, retries: int = 3,
                       retry_interval: float = 2.0) -> tuple[dict[str, pd.DataFrame], dict[str, str]]:
    """一次拉取四品种基准指数全历史（并按日算好涨跌），失败记录原因供品种级报错。"""
    series: dict[str, pd.DataFrame] = {}
    errors: dict[str, str] = {}
    for _, _, spot_code in INDEX_FUTURES_SPECS:
        if spot_code in series or spot_code in errors:
            continue
        last_exc: Exception | None = None
        for attempt in range(1, max(1, int(retries or 1)) + 1):
            try:
                series[spot_code] = _normalize_index_series(_fetch_futures_index(spot_code))
                last_exc = None
                break
            except Exception as exc:  # noqa: BLE001 - 单指数失败只影响对应品种
                last_exc = exc
                if attempt < max(1, int(retries or 1)) and retry_interval:
                    time.sleep(retry_interval)
        if last_exc is not None:
            errors[spot_code] = describe_failure(last_exc)
    return series, errors


def _futures_contract_stats(daily_df: pd.DataFrame, variety: str) -> pd.DataFrame:
    """从日行情中提取某品种各合约的成交量/持仓量（按合约代码解析校验）。"""
    cols = ["symbol", "volume", "open_interest"]
    if daily_df is None or daily_df.empty or "symbol" not in daily_df.columns:
        return pd.DataFrame(columns=cols)
    symbols = daily_df["symbol"].astype(str).str.strip()
    valid = symbols.map(lambda sym: _futures_contract_key(sym, variety)).notna()
    if not valid.any():
        return pd.DataFrame(columns=cols)
    sub = daily_df.loc[valid, ["symbol"]].copy()
    sub["symbol"] = symbols[valid].to_numpy()
    sub["volume"] = (
        pd.to_numeric(daily_df.loc[valid, "volume"], errors="coerce").fillna(0)
        if "volume" in daily_df.columns
        else pd.Series(0.0, index=sub.index)
    )
    sub["open_interest"] = (
        pd.to_numeric(daily_df.loc[valid, "open_interest"], errors="coerce").fillna(0)
        if "open_interest" in daily_df.columns
        else pd.Series(0.0, index=sub.index)
    )
    return sub.reset_index(drop=True)


def _max_contract_symbol(stats: pd.DataFrame, primary: str, secondary: str) -> str:
    ordered = stats.sort_values([primary, secondary, "symbol"],
                                ascending=[False, False, True])
    return str(ordered.iloc[0]["symbol"])


def _advance_main_contract(current: str | None, daily_df: pd.DataFrame,
                           variety: str) -> str | None:
    """按东财主力连续规则（中金所）返回下一交易日生效的主力合约。

    - 收盘后判定、下一交易日切换；
    - 当日成交量与持仓量同为最大的合约 → 成为新主力；
    - 当前主力既非成交量最大也非持仓量最大 → 必须让位，中金所新主力取成交量最大合约；
    - 其余情况维持当前主力不变；无当前主力（区间首日）取成交量最大合约。
    """
    stats = _futures_contract_stats(daily_df, variety)
    if stats.empty:
        return current
    vol_best = _max_contract_symbol(stats, "volume", "open_interest")
    oi_best = _max_contract_symbol(stats, "open_interest", "volume")
    if current is None:
        return vol_best
    if vol_best == oi_best:
        return vol_best
    if current != vol_best and current != oi_best:
        return vol_best
    return current


def _rank_summary_for(rank_df: pd.DataFrame, contract: str) -> pd.Series | None:
    """从排名数据中取指定合约的 rank=999 前20会员汇总行。"""
    if rank_df is None or rank_df.empty:
        return None
    if "rank" not in rank_df.columns or "symbol" not in rank_df.columns:
        return None
    symbols = rank_df["symbol"].astype(str).str.strip()
    ranks = pd.to_numeric(rank_df["rank"], errors="coerce")
    hit = rank_df[(ranks == 999) & (symbols == str(contract or "").strip())]
    if hit.empty:
        return None
    return hit.iloc[0]


def _futures_metric_row(trade_date: str, variety: str, variety_name: str, spot_code: str,
                        contract: str, summary, settle: float, spot_close: float,
                        spot_change: float | None, collected_at: str) -> dict:
    """拼一行标准 18 列口径的持仓+基差记录（主力表与全合约表共用）。"""
    long_oi = _futures_int(summary.get("long_open_interest"))
    long_chg = _futures_int(summary.get("long_open_interest_chg"))
    short_oi = _futures_int(summary.get("short_open_interest"))
    short_chg = _futures_int(summary.get("short_open_interest_chg"))
    return {
        "trade_date": trade_date,
        "variety": variety,
        "variety_name": variety_name,
        "spot_code": spot_code,
        "contract": contract,
        "long_oi": long_oi,
        "long_oi_chg": long_chg,
        "short_oi": short_oi,
        "short_oi_chg": short_chg,
        "net_position": long_oi - short_oi,
        "futures_settle": settle,
        "spot_close": spot_close,
        "spot_change": round(spot_change, 4) if spot_change is not None else None,
        "basis": round(spot_close - settle, 4),
        "source": SOURCE_INDEX_FUTURES,
        "collected_at": collected_at,
    }


def _build_futures_day_rows(trade_date: str, rank_df: pd.DataFrame, daily_df: pd.DataFrame,
                            index_series: dict[str, pd.DataFrame], *,
                            collected_at: str,
                            index_errors: dict[str, str] | None = None,
                            main_contracts: dict[str, str | None] | None = None,
                            contract_rows_out: list[dict] | None = None,
                            contract_warnings_out: list[str] | None = None
                            ) -> tuple[list[dict], dict[str, str]]:
    """单交易日四品种：主力合约汇总持仓+结算价+基准指数→一行/品种，并产出全合约行。

    main_contracts 为当日生效的主力合约（由前一交易日收盘量仓按东财主力连续规则判定）；
    缺省时按当日成交量最大合约（区间首日/单日采集）初始化。
    返回 (主力 rows, errors)，errors 为品种 → 缺失原因；主力缺任一项不落该品种，避免半行数据。
    传入 ``contract_rows_out`` 时追加当日全部挂牌合约行（每合约一行，同一口径）；
    非主力合约缺汇总行/结算价则跳过并记入 ``contract_warnings_out``，不影响主力行成败。
    """
    rows: list[dict] = []
    errors: dict[str, str] = {}
    daily_by_symbol: dict[str, pd.Series] = {}
    if daily_df is not None and not daily_df.empty and "symbol" in daily_df.columns:
        for _, rec in daily_df.iterrows():
            daily_by_symbol[str(rec.get("symbol") or "").strip()] = rec
    summaries: dict[str, pd.Series] = {}
    if (rank_df is not None and not rank_df.empty
            and "rank" in rank_df.columns and "symbol" in rank_df.columns):
        ranks = pd.to_numeric(rank_df["rank"], errors="coerce")
        for _, rec in rank_df[ranks == 999].iterrows():
            sym = str(rec.get("symbol") or "").strip()
            if sym and sym not in summaries:
                summaries[sym] = rec

    def _warn(msg: str) -> None:
        logger.warning("[交易·股指期货] %s %s", trade_date, msg)
        if contract_warnings_out is not None:
            contract_warnings_out.append(f"{trade_date}: {msg}")

    for variety, variety_name, spot_code in INDEX_FUTURES_SPECS:
        idx_df = index_series.get(spot_code)
        spot_close: float | None = None
        spot_change: float | None = None
        index_reason: str | None = None
        if idx_df is None or idx_df.empty:
            detail = (index_errors or {}).get(spot_code)
            index_reason = f"未取到基准指数 {spot_code} 收盘" + (f"（{detail}）" if detail else "")
        else:
            hit = idx_df[idx_df["trade_date"] == trade_date]
            if hit.empty:
                index_reason = f"基准指数 {spot_code} 缺少 {trade_date} 收盘"
            else:
                spot_close = _futures_num(hit.iloc[-1].get("close"))
                if spot_close is None:
                    index_reason = f"基准指数 {spot_code} {trade_date} 收盘为空"
                else:
                    spot_change = _futures_num(hit.iloc[-1].get("spot_change"))
        if index_reason is not None:
            errors[variety] = index_reason

        # 全合约行：汇总行（rank=999）中属于该品种的每个合约，同合约日行情结算价
        if contract_rows_out is not None and spot_close is not None:
            matched = [sym for sym in summaries
                       if _futures_contract_key(sym, variety) is not None]
            for sym in sorted(matched):
                summary = summaries[sym]
                daily_row = daily_by_symbol.get(sym)
                if daily_row is None:
                    _warn(f"{sym} 期指日行情未找到该合约，跳过全合约行")
                    continue
                settle = _futures_num(daily_row.get("settle"))
                if settle is None:
                    _warn(f"{sym} 期指结算价缺失，跳过全合约行")
                    continue
                if any(_futures_int(summary.get(col)) is None for col in (
                        "long_open_interest", "long_open_interest_chg",
                        "short_open_interest", "short_open_interest_chg")):
                    _warn(f"{sym} 持仓汇总字段缺失，跳过全合约行")
                    continue
                contract_rows_out.append(_futures_metric_row(
                    trade_date, variety, variety_name, spot_code, sym, summary,
                    settle, spot_close, spot_change, collected_at))

        # 主力行：优先按主力状态取合约；无状态时取当日成交量最大合约
        contract = (main_contracts or {}).get(variety)
        if not contract:
            contract = _advance_main_contract(None, daily_df, variety)
        if not contract:
            errors[variety] = "未找到可用合约（日行情为空）"
            continue
        summary = summaries.get(str(contract).strip())
        if summary is None:
            errors[variety] = f"未找到主力合约 {contract} 的前20会员持仓汇总行（rank=999）"
            continue
        contract = str(summary.get("symbol") or contract).strip()
        if any(_futures_int(summary.get(col)) is None for col in (
                "long_open_interest", "long_open_interest_chg",
                "short_open_interest", "short_open_interest_chg")):
            errors[variety] = f"{contract} 持仓汇总字段缺失"
            continue
        daily_row = daily_by_symbol.get(contract)
        if daily_row is None:
            errors[variety] = f"期指日行情未找到合约 {contract}"
            continue
        settle = _futures_num(daily_row.get("settle"))
        if settle is None:
            errors[variety] = f"{contract} 期指结算价缺失"
            continue
        if spot_close is None:
            errors.setdefault(variety, f"基准指数 {spot_code} 缺少 {trade_date} 收盘")
            continue
        rows.append(_futures_metric_row(
            trade_date, variety, variety_name, spot_code, contract, summary,
            settle, spot_close, spot_change, collected_at))
    return rows, errors


def _retry_fetch(fn, *args, retries: int = 3, retry_interval: float = 2.0):
    """调用一次接口并重试；返回 (结果, 实际尝试次数, 最后一次异常)。"""
    attempts = max(1, int(retries or 1))
    last_exc: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            return fn(*args), attempt, None
        except Exception as exc:  # noqa: BLE001 - 由调用方汇总为监控失败
            last_exc = exc
            if attempt < attempts and retry_interval:
                time.sleep(retry_interval)
    return None, attempts, last_exc


def _load_prior_main_state(db_path, first_date: str, retries: int,
                           retry_interval: float) -> tuple[dict[str, str | None], int]:
    """读取上一交易日已落库的主力合约，并按上一交易日收盘量仓推进到 first_date。

    仅当库内该品种最近一行恰为 first_date 的前一交易日时使用；否则返回 None
    （区间首日按当日成交量最大初始化）。返回 (state, 额外接口尝试次数)。
    """
    state: dict[str, str | None] = {v: None for v, _, _ in INDEX_FUTURES_SPECS}
    if not db_path:
        return state, 0
    try:
        raw = storage.read_trade_raw(db_path, "index_futures")
    except Exception as read_exc:  # noqa: BLE001 - 无历史库/空库时按区间首日初始化
        logger.debug("读取股指期货历史主力状态失败：%s", read_exc)
        return state, 0
    if (raw is None or raw.empty or "contract" not in raw.columns
            or "trade_date" not in raw.columns or "variety" not in raw.columns):
        return state, 0
    raw = raw.copy()
    raw["trade_date"] = raw["trade_date"].astype(str).str[:10]
    # 旧口径行（增量补列后 contract 为 NULL）不参与主力状态推断，避免遮住更早的新口径行
    has_contract = raw["contract"].astype(str).str.strip().replace({"None": "", "nan": ""}) != ""
    prev = raw[(raw["trade_date"] < first_date) & has_contract]
    if prev.empty:
        return state, 0
    from . import trade_calendar
    extra_attempts = 0
    daily_cache: dict[str, pd.DataFrame | None] = {}
    for variety, _, _ in INDEX_FUTURES_SPECS:
        rows = prev[prev["variety"].astype(str).str.upper() == variety]
        if rows.empty:
            continue
        last = rows.sort_values("trade_date").iloc[-1]
        prev_date = str(last["trade_date"])
        prev_contract = str(last.get("contract") or "").strip()
        if not prev_contract:
            continue
        between = trade_calendar.trade_dates_between(prev_date, first_date)
        if len(between) != 2 or between[0] != prev_date or between[1] != first_date:
            continue  # 中间有缺口：不猜状态，首日按量最大初始化
        if prev_date not in daily_cache:
            daily, attempts, fetch_exc = _retry_fetch(
                _fetch_futures_daily, prev_date,
                retries=retries, retry_interval=retry_interval)
            extra_attempts = max(extra_attempts, attempts)
            daily_cache[prev_date] = None if fetch_exc is not None else daily
        prev_daily = daily_cache[prev_date]
        if prev_daily is None or prev_daily.empty:
            continue
        state[variety] = _advance_main_contract(prev_contract, prev_daily, variety)
    return state, extra_attempts


def _collect_index_futures(start_date: str, end_date: str, *, monitor,
                           collected_at: str, retries: int = 3,
                           retry_interval: float = 2.0,
                           trade_dates: list[str] | None = None,
                           db_path=None) -> pd.DataFrame:
    """采集 IF/IH/IC/IM 四品种股指期货持仓与基差（中金所官方数据，akshare）。

    每个交易日：中金所会员持仓排名（一次返回四品种，rank=999 为前20合计）+ 中金所
    期指日行情（取主力合约结算价）；基准指数收盘/涨跌由新浪指数接口按品种一次拉全历史。
    主力合约按东财主力连续规则确定（收盘后判定次日生效；有 db_path 时先读库内上一行
    主力合同并用上一交易日量仓推进）。单日/单品种失败只记 `trade.index_futures.{品种}`
    failed、不影响其它品种；区间内非交易日自动跳过（交易日历）；返回成功品种-日的行集合。
    """
    dates: list[str]
    if trade_dates is not None:
        dates = sorted({str(d)[:10] for d in trade_dates})
    else:
        from . import trade_calendar
        dates = trade_calendar.trade_dates_between(start_date, end_date)
    lo, hi = str(start_date)[:10], str(end_date)[:10]
    dates = [d for d in dates if lo <= d <= hi]

    rows_by_variety = {v: 0 for v, _, _ in INDEX_FUTURES_SPECS}
    errors_by_variety: dict[str, list[str]] = {v: [] for v, _, _ in INDEX_FUTURES_SPECS}
    started = time.time()

    if not dates:
        for variety, variety_name, _ in INDEX_FUTURES_SPECS:
            report(monitor, category="交易", key=f"trade.index_futures.{variety}",
                   name=f"股指期货持仓与基差·{variety_name}", status="success",
                   params={"start": start_date, "end": end_date, "dates": 0},
                   started=started, attempts=1, rows=0)
        return pd.DataFrame()

    main_state, state_attempts = _load_prior_main_state(
        db_path, dates[0], retries, retry_interval)
    index_series, index_errors = _load_index_series(
        retries=retries, retry_interval=retry_interval)

    frames: list[pd.DataFrame] = []
    contract_rows: list[dict] = []
    contract_warnings: list[str] = []
    total_attempts = max(1, state_attempts)
    for day in dates:
        rank_df, rank_attempts, rank_exc = _retry_fetch(
            _fetch_futures_rank, day, retries=retries, retry_interval=retry_interval)
        total_attempts = max(total_attempts, rank_attempts)
        daily_df = None
        daily_exc = None
        if rank_exc is None:
            daily_df, daily_attempts, daily_exc = _retry_fetch(
                _fetch_futures_daily, day, retries=retries, retry_interval=retry_interval)
            total_attempts = max(total_attempts, daily_attempts)
        if rank_exc is not None or daily_exc is not None:
            reason = f"{day} 接口失败：{describe_failure(rank_exc or daily_exc)}"
            for variety, _, _ in INDEX_FUTURES_SPECS:
                errors_by_variety[variety].append(reason)
            continue
        daily_frame = daily_df if daily_df is not None else pd.DataFrame()
        if rank_df is None or rank_df.empty:
            reason = f"{day} 会员持仓排名返回空数据"
            for variety, _, _ in INDEX_FUTURES_SPECS:
                errors_by_variety[variety].append(reason)
            # 排名缺失但日行情已取到时，主力状态仍按当日量仓推进，避免次日指向漂移
            if not daily_frame.empty:
                for variety, _, _ in INDEX_FUTURES_SPECS:
                    current = main_state.get(variety) or _advance_main_contract(
                        None, daily_frame, variety)
                    main_state[variety] = _advance_main_contract(
                        current, daily_frame, variety)
            continue

        day_rows, day_errors = _build_futures_day_rows(
            day, rank_df, daily_frame, index_series,
            collected_at=collected_at, index_errors=index_errors,
            main_contracts=main_state,
            contract_rows_out=contract_rows,
            contract_warnings_out=contract_warnings)
        for variety, reason in day_errors.items():
            errors_by_variety[variety].append(f"{day}: {reason}")
        if day_rows:
            frames.append(pd.DataFrame(day_rows))
            for rec in day_rows:
                rows_by_variety[rec["variety"]] += 1
        # 收盘后判定主力，次日生效；当日日行情缺失时不推进
        if not daily_frame.empty:
            for variety, _, _ in INDEX_FUTURES_SPECS:
                current = main_state.get(variety) or _advance_main_contract(
                    None, daily_frame, variety)
                main_state[variety] = _advance_main_contract(
                    current, daily_frame, variety)

    for variety, variety_name, _ in INDEX_FUTURES_SPECS:
        errs = errors_by_variety[variety]
        key = f"trade.index_futures.{variety}"
        name = f"股指期货持仓与基差·{variety_name}"
        params = {"start": start_date, "end": end_date, "days": len(dates)}
        if errs:
            summary = "；".join(errs[:3])
            if len(errs) > 3:
                summary += f"；等共 {len(errs)} 个交易日失败"
            report(monitor, category="交易", key=key, name=name, status="failed",
                   params=params, started=started, attempts=total_attempts,
                   rows=rows_by_variety[variety], error=summary)
            logger.warning("[交易·股指期货] %s 部分失败（%d 行）：%s",
                           variety, rows_by_variety[variety], summary[:300])
        else:
            report(monitor, category="交易", key=key, name=name, status="success",
                   params=params, started=started, attempts=total_attempts,
                   rows=rows_by_variety[variety])
            logger.info("[交易·股指期货] %s 采集 %d 行（%d 个交易日）",
                        variety, rows_by_variety[variety], len(dates))
    out = pd.concat(frames, ignore_index=True, sort=False) if frames else pd.DataFrame()
    # 全合约行作为旁路数据附带，不新增采集源/监控键；调用方落库到全合约表
    out.attrs["contract_rows"] = pd.DataFrame(contract_rows)
    out.attrs["contract_warnings"] = contract_warnings
    return out


def _default_range() -> tuple[str, str]:
    day = last_completed_trade_day()
    return day, day


def collect_trade(codes: list[str] | None = None, start_date: str | None = None,
                  end_date: str | None = None, *, monitor=None, retries: int = 3,
                  retry_interval: float = 2.0, sources: list[str] | None = None,
                  db_path=None,
                  risk_premium_codes: list[str] | None = None) -> dict[str, pd.DataFrame]:
    """采集交易原始数据，返回 {exchange/margin/snapshot/breadth/congestion/risk_premium/bond_yield/index_futures: DataFrame}。

    codes    : 兼容接口，实际以 sources 选择原始数据源
    start/end: YYYY-MM-DD；留空时默认最近一个已结束交易日（单日）
    sources  : 要采集的原始源列表，留空采集全部八类
    """
    selected = list(sources or codes or SOURCES_KEYS)
    selected = [s for s in selected if s in SOURCES_KEYS]
    if not selected:
        selected = list(SOURCES_KEYS)

    if not start_date and not end_date:
        start_date, end_date = _default_range()
        logger.info("交易采集默认区间：%s（最近已结束交易日）", start_date)
    elif not start_date or not end_date:
        d_start, d_end = _default_range()
        start_date = start_date or d_start
        end_date = end_date or d_end
    collected_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    result: dict[str, pd.DataFrame] = {}
    if "exchange" in selected:
        result["exchange"] = _collect_exchange(start_date, end_date, retries=retries,
                                               retry_interval=retry_interval, monitor=monitor,
                                               collected_at=collected_at)
    if "margin" in selected:
        result["margin"] = _collect_margin(start_date, end_date, retries=retries,
                                           retry_interval=retry_interval, monitor=monitor,
                                           collected_at=collected_at)
    if "snapshot" in selected:
        result["snapshot"] = collect_snapshot(
            start_date, end_date, db_path=db_path, monitor=monitor,
            retries=retries, retry_interval=retry_interval, collected_at=collected_at)
    if "breadth" in selected:
        result["breadth"] = _collect_breadth(start_date, end_date, monitor=monitor,
                                             collected_at=collected_at, db_path=db_path)
    if "congestion" in selected:
        result["congestion"] = _collect_congestion(start_date, end_date, monitor=monitor,
                                                   collected_at=collected_at)
    if "risk_premium" in selected:
        result["risk_premium"] = _collect_risk_premium(
            start_date, end_date, monitor=monitor, collected_at=collected_at,
            retries=retries, retry_interval=retry_interval,
            series_codes=risk_premium_codes,
        )
    if "bond_yield" in selected:
        result["bond_yield"] = _collect_bond_yield(
            start_date, end_date, monitor=monitor, collected_at=collected_at,
            retries=retries, retry_interval=retry_interval,
        )
    if "index_futures" in selected:
        result["index_futures"] = _collect_index_futures(
            start_date, end_date, monitor=monitor, collected_at=collected_at,
            retries=retries, retry_interval=retry_interval, db_path=db_path,
        )
    return result
