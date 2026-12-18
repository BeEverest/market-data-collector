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
  - 股指期货基差：长江金工量化研究平台「日度基差跟踪」（TinySoft 页面接口，IF/IH/IC/IM
    四品种主力基差、年化基差率等；原值落库，不做换算与二次计算）

范围：默认最近一个已结束交易日；可用 start_date/end_date 覆盖。
快照接口只返回当日数据，指定历史区间时只对当日快照落库（历史靠逐日采集积累）。
运维监控：每个接口一次调用，记录到 Monitor（状态/失败原因/重试次数/耗时）。
"""
from __future__ import annotations

import importlib
import json
import logging
import re
import sys
import time
from datetime import date, datetime
from pathlib import Path

import pandas as pd

import market_data.storage as storage
from . import ak_compat
from ._shared import fetch_with_retry, report
from .snapshot import SOURCE_SNAPSHOT, collect_snapshot, sina_snapshot_trade_date
from .trade_calendar import last_completed_trade_day
from market_data.monitoring import describe_failure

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
SOURCE_RISK_PREMIUM = "韭圈儿·股债性价比(FED风险溢价差值)"
SOURCE_BOND_YIELD = "中债国债收益率曲线 + 中美国债收益率（akshare）"
FUNDDB_EQUITY_BOND_API = "https://ai2.jiucaishuo.com/api/equity-bond"

RAW_KEYS = ("exchange", "margin", "snapshot")
SOURCES_KEYS = RAW_KEYS + ("breadth", "congestion", "risk_premium", "bond_yield", "index_futures")

# 国债收益率期限（年）→ 落库列前缀。中美各 4 个期限，共 8 列。
BOND_YIELD_TERMS = (1, 5, 10, 30)

# 股指期货基差（长江金工量化研究平台「日度基差跟踪」，TinySoft 托管）：
# (品种, 品种名称, 对应现货指数代码)。源站只暴露 head 参数（IF/IH/IC/IM）与 N（最近 N 条）。
SOURCE_INDEX_FUTURES = "长江金工量化研究平台·日度基差跟踪（TinySoft）"
INDEX_FUTURES_URL = "https://web.tinysoft.com.cn/website/loadContentDataAjax.tsl?ref=js"
INDEX_FUTURES_SPECS: tuple[tuple[str, str, str], ...] = (
    ("IF", "沪深300股指期货", "000300"),
    ("IH", "上证50股指期货", "000016"),
    ("IC", "中证500股指期货", "000905"),
    ("IM", "中证1000股指期货", "000852"),
)
# 源站字段（中文键）→ 原始表列名。按列名取值，不依赖列序；缺列置 None。
INDEX_FUTURES_FIELDS: tuple[tuple[str, str], ...] = (
    ("主力合约", "main_contract"),
    ("期货价格", "futures_price"),
    ("现货价格", "spot_price"),
    ("基差", "basis"),
    ("到期日", "expiry_date"),
    ("剩余天数", "days_to_expiry"),
    ("期内分红", "period_dividend"),
    ("矫正基差", "adjusted_basis"),
    ("主力年化基差(%)", "main_annual_basis_pct"),
    ("年化基差(%)", "annual_basis_pct"),
    ("次主力", "next_main_contract"),
    ("次主力价格", "next_main_price"),
    ("次主力基差", "next_main_basis"),
    ("次主力到期日", "next_main_expiry_date"),
    ("次主力剩余天数", "next_main_days_to_expiry"),
    ("次主力期内分红", "next_main_period_dividend"),
    ("次主力矫正基差", "next_main_adjusted_basis"),
    ("次主力年化基差(%)", "next_main_annual_basis_pct"),
)
INDEX_FUTURES_DAILY_N = 8      # 日采集默认 N：覆盖 3~4 天假期余量
INDEX_FUTURES_MAX_N = 2000     # 上限：N=2000 实测约 22s，再大容易读超时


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
        {"code": "risk_premium", "name": "沪深300风险溢价率(FED差值)", "iface": "funddb api/equity-bond",
         "unit": "%", "granularity": "交易日", "source": SOURCE_RISK_PREMIUM,
         "fields": "value风险溢价率/ratio股债比/close指数点位/ma70/滚动均值与±1σ±2σ通道（数据源直采，日频全历史）"},
        {"code": "bond_yield", "name": "国债收益率（中美各 1/5/10/30 年）", "iface": "bond_china_yield+bond_zh_us_yield_em+bond_gb_us_sina",
         "unit": "%", "granularity": "交易日", "source": SOURCE_BOND_YIELD,
         "fields": "中国1/5/10/30年期（中债国债收益率曲线）、美国5/10/30年期（bond_zh_us_yield_em）、美国1年期（新浪，2023-01 起）"},
        {"code": "index_futures", "name": "股指期货基差（IF/IH/IC/IM）",
         "iface": "tinysoft loadContentDataAjax.tsl",
         "unit": "点/%", "granularity": "交易日", "source": SOURCE_INDEX_FUTURES,
         "fields": "IF沪深300/IH上证50/IC中证500/IM中证1000 四品种主力：主力合约、期货价格、现货价格、基差、到期日、剩余天数、期内分红、矫正基差、主力年化基差率(%)、年化基差率(%)，及次主力 8 列（可空）"},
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


def _collect_risk_premium(start_date: str, end_date: str, *, monitor,
                          collected_at: str, retries: int = 3,
                          retry_interval: float = 2.0) -> pd.DataFrame:
    """直接采集沪深300风险溢价率（韭圈儿/投研工作台 FED 差值口径）。

    接口一次返回全历史日频序列，本函数只按请求区间过滤并原样落库，
    不在采集层做任何计算；风险溢价率 value 是数据源已计算好的指标。
    """
    import requests

    started = time.time()
    params = {
        "tab": "fed", "code": "000300.SH", "mode": "diff",
        "years": "-1", "years2": "5",
    }
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
        "Referer": "https://www.funddb.cn/indicators?tab=gap",
    }

    def fetch() -> pd.DataFrame:
        resp = requests.get(FUNDDB_EQUITY_BOND_API, params=params,
                            headers=headers, timeout=60)
        resp.raise_for_status()
        payload = resp.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("series"), list):
            raise RuntimeError(f"股债性价比接口返回异常：{str(payload)[:200]}")
        if not payload["series"]:
            raise RuntimeError("股债性价比接口返回空序列")
        return pd.DataFrame(payload["series"])

    try:
        source_df = fetch_with_retry(fetch, retries=retries,
                                      retry_interval=retry_interval)
        if source_df.empty:
            raise RuntimeError("股债性价比接口未返回可用数据")
        rows = []
        for _, item in source_df.iterrows():
            day = str(item.get("date", ""))[:10]
            if not day or not (start_date <= day <= end_date):
                continue
            rows.append({
                "trade_date": day,
                "risk_premium": item.get("value"),
                "ratio": item.get("ratio"),
                "close": item.get("close"),
                "ma70": item.get("ma70"),
                "avg": item.get("avg"),
                "upper1std": item.get("upper1std"),
                "lower1std": item.get("lower1std"),
                "upper2std": item.get("upper2std"),
                "lower2std": item.get("lower2std"),
                "source": SOURCE_RISK_PREMIUM,
                "collected_at": collected_at,
            })
        df = pd.DataFrame(rows)
        report(monitor, category="交易", key="trade.risk_premium", name="沪深300风险溢价率(FED差值)",
               status="success", params={"start": start_date, "end": end_date,
                                         "tab": "fed", "code": "000300.SH", "mode": "diff"},
               started=started, attempts=1, rows=len(df))
        return df
    except Exception as exc:  # noqa: BLE001 - 外部数据不可用时只记失败
        reason = describe_failure(exc)
        report(monitor, category="交易", key="trade.risk_premium", name="沪深300风险溢价率(FED差值)",
               status="failed", params={"start": start_date, "end": end_date},
               started=started, attempts=retries, rows=0, error=reason)
        logger.warning("[交易·风险溢价] 采集失败：%s", reason)
        return pd.DataFrame()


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

    # ① 中国 1/5/10/30 年（国债收益率曲线，含 1 年期）
    try:
        cn = fetch_with_retry(
            lambda: ak.bond_china_yield(start_date=start_date.replace("-", ""),
                                        end_date=end_date.replace("-", "")),
                              retries=retries, retry_interval=retry_interval)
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
        return float(value)
    except (TypeError, ValueError):
        return None


def _futures_int(value):
    num = _futures_num(value)
    return int(num) if num is not None else None


def _futures_text(value):
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _futures_window_rows(start_date: str, today: date | None = None) -> int:
    """按「起始日 → 今天」的自然日跨度换算接口 N（最近 N 条交易日记录）。

    源站没有日期参数，只能取最近 N 条，且始终从最新交易日往回数，所以按 start 到
    今天（而不是 end）估算。A 股年均交易日约占自然日 66%，乘 0.72 留假期余量再 +12。
    """
    today = today or date.today()
    try:
        start = datetime.strptime(str(start_date)[:10], "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return INDEX_FUTURES_DAILY_N
    span = max(1, (today - start).days + 1)
    return max(INDEX_FUTURES_DAILY_N, min(INDEX_FUTURES_MAX_N, int(span * 0.72) + 12))


def _parse_futures_srcdata(html: str) -> list[dict]:
    """从 TinySoft loadContentDataAjax 返回的 HTML 片段提取 `var SrcData = [...]`。"""
    match = re.search(r"var\s+SrcData\s*=\s*(\[.*?\])\s*;", str(html or ""), re.S)
    if not match:
        raise ValueError("天软返回未包含 SrcData 数据块")
    rows = json.loads(match.group(1))
    if not isinstance(rows, list):
        raise ValueError("天软 SrcData 不是数组")
    return rows


def _fetch_index_futures_variety(head: str, n: int, *, timeout: float = 45.0) -> list[dict]:
    """请求天软「日度基差跟踪」数据接口，返回某品种最近 N 条原始记录（未归一）。"""
    import requests

    form = {
        "params": json.dumps({"head": head, "N": int(n)}, separators=(",", ":")),
        "PageID": "46803", "websiteID": "20906", "ContentID": "Content", "UserID": "",
        "menup": "0", "_cb": "", "_cbdata": "", "_cbExec": "1", "_cbDispType": "1",
        "__pageState": "0",
        "__globalUrlParam": '{"PageID":"46803","pageid":"46803"}',
        "g_randomid": f"randomid_{int(time.time() * 1000)}",
        "np": '["46803@Content@TwebCom_div_1_0@220907102451613"]',
        "modename": "amljaGFfZGFpbHlfY2hhcnRfN0Q5MTQ5NDE=",
        "creator": "cjzq",
    }
    headers = {
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/120.0.0.0 Safari/537.36",
        "Referer": "https://web.tinysoft.com.cn/website/index.tsl?PageID=46803",
        "X-Requested-With": "XMLHttpRequest",
        "Accept": "application/json, text/javascript, */*; q=0.01",
    }
    resp = requests.post(INDEX_FUTURES_URL, data=form, headers=headers,
                         cookies={"ts_dotweb_version": "20261202"}, timeout=timeout)
    resp.raise_for_status()
    payload = resp.json()
    for item in payload.get("content") or []:
        html = str(item.get("html") or "")
        if "SrcData" in html:
            return _parse_futures_srcdata(html)
    raise ValueError(f"天软 {head} 返回未找到 SrcData")


def _normalize_futures_rows(rows: list[dict], *, variety: str, variety_name: str,
                            spot_code: str, start_date: str, end_date: str,
                            collected_at: str) -> list[dict]:
    """按列名把源站中文键记录归一成原始表行，只保留 [start_date, end_date] 区间。"""
    out: list[dict] = []
    for item in rows or []:
        if not isinstance(item, dict):
            continue
        day = str(item.get("日期") or "").strip()[:10]
        if not day or not (start_date <= day <= end_date):
            continue
        rec = {
            "trade_date": day, "variety": variety, "variety_name": variety_name,
            "spot_code": spot_code, "source": SOURCE_INDEX_FUTURES,
            "collected_at": collected_at,
        }
        for src, col in INDEX_FUTURES_FIELDS:
            raw = item.get(src)
            if col in ("days_to_expiry", "next_main_days_to_expiry"):
                rec[col] = _futures_int(raw)
            elif col.endswith("_contract") or col in ("expiry_date", "next_main_expiry_date"):
                rec[col] = _futures_text(raw)
            else:
                rec[col] = _futures_num(raw)
        out.append(rec)
    return out


def _futures_basis_mismatch(df: pd.DataFrame) -> int:
    """统计基差公式不成立的行数（|基差 −(期货 − 现货)| > 0.01），用于源站口径变更防护。"""
    if df is None or df.empty:
        return 0
    cols = ("basis", "futures_price", "spot_price")
    if not set(cols).issubset(df.columns):
        return 0
    sub = df[list(cols)].apply(pd.to_numeric, errors="coerce")
    valid = sub.notna().all(axis=1)
    if not valid.any():
        return 0
    diff = (sub["basis"] - (sub["futures_price"] - sub["spot_price"])).abs()
    return int((diff[valid] > 0.01).sum())


def _collect_index_futures(start_date: str, end_date: str, *, monitor,
                           collected_at: str, retries: int = 3,
                           retry_interval: float = 2.0) -> pd.DataFrame:
    """采集 IF/IH/IC/IM 四品种股指期货日度基差（长江金工「日度基差跟踪」）。

    每个品种一次 POST，返回最近 N 条源记录；N 由 start_date 到今天换算（上限 2000，
    超出会截断并告警）。4 品种逐个请求（源站响应 1.4~9s/次，避免并发触发风控）；
    单品种失败只记 failed、其余品种照常返回。区间内无数据（如非交易日）返回空表。
    源值为最终口径（主力合约/基差/年化基差率等均已由源站计算），原样落库。
    """
    n = _futures_window_rows(start_date)
    try:
        days_span = (date.today() - datetime.strptime(str(start_date)[:10], "%Y-%m-%d").date()).days + 1
    except (TypeError, ValueError):
        days_span = 0
    if days_span and int(days_span * 0.72) + 12 > INDEX_FUTURES_MAX_N:
        logger.warning("[交易·股指基差] 起始日 %s 超出最大回补范围（N 上限 %d），仅返回最近约 %d 个交易日",
                       start_date, INDEX_FUTURES_MAX_N, INDEX_FUTURES_MAX_N)

    frames: list[pd.DataFrame] = []
    for head, variety_name, spot_code in INDEX_FUTURES_SPECS:
        started = time.time()
        key = f"trade.index_futures.{head}"
        name = f"股指期货基差·{variety_name}"
        params = {"variety": head, "N": n, "start": start_date, "end": end_date}
        rows: list[dict] | None = None
        last_exc: Exception | None = None
        attempts = max(1, int(retries or 1))
        for attempt in range(1, attempts + 1):
            try:
                rows = _fetch_index_futures_variety(head, n)
                last_exc = None
                break
            except Exception as exc:  # noqa: BLE001 - 单品种失败不影响其它品种
                last_exc = exc
                if attempt < attempts and retry_interval:
                    time.sleep(retry_interval)
        if rows is None:
            reason = describe_failure(last_exc) if last_exc is not None else "未知错误"
            report(monitor, category="交易", key=key, name=name, status="failed",
                   params=params, started=started, attempts=attempts, rows=0, error=reason)
            logger.warning("[交易·股指基差] %s 采集失败：%s", head, reason)
            continue
        norm = _normalize_futures_rows(
            rows, variety=head, variety_name=variety_name, spot_code=spot_code,
            start_date=start_date, end_date=end_date, collected_at=collected_at)
        df_var = pd.DataFrame(norm)
        mismatch = _futures_basis_mismatch(df_var)
        if len(df_var) and mismatch > len(df_var) * 0.5:
            reason = f"基差公式校验异常：{mismatch}/{len(df_var)} 行与 期货−现货 偏差>0.01"
            report(monitor, category="交易", key=key, name=name, status="failed",
                   params=params, started=started, attempts=attempts, rows=0, error=reason)
            logger.warning("[交易·股指基差] %s 跳过落库：%s", head, reason)
            continue
        if mismatch:
            logger.warning("[交易·股指基差] %s 有 %d/%d 行基差公式偏差>0.01，仍按源站原值落库",
                           head, mismatch, len(df_var))
        report(monitor, category="交易", key=key, name=name, status="success",
               params=params, started=started, attempts=attempts, rows=len(df_var))
        logger.info("[交易·股指基差] %s 采集 %d 行（%s~%s，N=%d）", head, len(df_var),
                    start_date, end_date, n)
        if not df_var.empty:
            frames.append(df_var)
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True, sort=False)


def _default_range() -> tuple[str, str]:
    day = last_completed_trade_day()
    return day, day


def collect_trade(codes: list[str] | None = None, start_date: str | None = None,
                  end_date: str | None = None, *, monitor=None, retries: int = 3,
                  retry_interval: float = 2.0, sources: list[str] | None = None,
                  db_path=None) -> dict[str, pd.DataFrame]:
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
        )
    if "bond_yield" in selected:
        result["bond_yield"] = _collect_bond_yield(
            start_date, end_date, monitor=monitor, collected_at=collected_at,
            retries=retries, retry_interval=retry_interval,
        )
    if "index_futures" in selected:
        result["index_futures"] = _collect_index_futures(
            start_date, end_date, monitor=monitor, collected_at=collected_at,
            retries=retries, retry_interval=retry_interval,
        )
    return result
