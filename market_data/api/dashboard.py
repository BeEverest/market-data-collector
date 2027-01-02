"""数据看板分组接口：按展示内容拆分的只读接口与单飞缓存。

路由通过 ``router`` 挂到主应用（装配见 ``market_data/asgi.py``）。
"""
from __future__ import annotations

import json
import re
import threading
from collections import OrderedDict
from datetime import date, datetime

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

# 业务层依赖（单向，不反向引用上层）
import market_data.storage as storage
import market_data.dash_cache as dash_cache
import market_data.dash_snapshot as dash_snapshot
from ..processors.dashboard import (
    BOND_TERMS, DEFAULT_BOND_TERMS, ETF_BROAD_INDEX_TYPES, ETF_BROAD_SUBDIMS,
    ETF_DAILY_DIM_TAGS, VALUATION_DIM_KEYS, _etf_window, build_bond_charts, build_breadth_charts, build_etf_charts,
    build_etf_daily_detail, build_fund_charts, build_index_futures_charts,
    build_macro_charts, build_overview_flow_windows, build_trade_charts,
    build_us_macro_charts, build_valuation_charts, build_valuation_overview,
    valuation_payload_for_dim,
)
from ..processors.financing import build_financing_charts
from ..processors.glance import build_trade_glance

router = APIRouter()

from . import dataio, runtime, state  # 模块级引用：调用时才取属性，测试打桩才能穿透
from .state import logger  # 导入期使用（装饰器等），必须直接绑定

def _dash_respond(request: Request, response: Response,
                  cached: dash_cache.CachedResponse | dash_cache.CachedBytes,
                  cache_status: str):
    """把预序列化+预压缩的响应直接下发：304 命中则连字节都不发。"""
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    response.headers["x-dash-cache"] = cache_status
    response.headers["ETag"] = cached.etag
    response.headers["x-dash-generated-at"] = now_str
    # 条件请求：内容未变直接 304，省掉一次 344KB 传输
    if dash_cache.etag_matches(request.headers.get("if-none-match"), cached.etag):
        return Response(status_code=304, headers={
            "ETag": cached.etag,
            "x-dash-cache": "not-modified",
            "x-dash-generated-at": now_str,
        })

    gzip_ok = dash_cache.accepts_gzip(request.headers.get("accept-encoding"))
    body = cached.body(gzip_ok)
    headers = {
        "x-dash-cache": cache_status,
        "x-dash-generated-at": now_str,
        "ETag": cached.etag,
        "Cache-Control": "private, max-age=30",
        "Vary": "Accept-Encoding",
    }
    if gzip_ok:
        headers["content-encoding"] = "gzip"
    return Response(content=body, media_type="application/json", headers=headers)

def _dashboard_index_options(index_df=None) -> list[dict]:
    """抽取叠加指数下拉项；已读 index_df 时直接复用，否则回退到全表代码清单。"""
    options: list[dict] = []
    if index_df is not None and not index_df.empty and "指数代码" in index_df.columns:
        for code, grp in index_df.groupby("指数代码", sort=False):
            code = str(code).strip().zfill(6)
            name = str(grp["指数名称"].iloc[0]) if "指数名称" in grp.columns else code
            options.append({"code": code, "name": name})
    if not options:
        db = runtime._db_path(runtime._cfg())
        if db is not None:
            options = storage.list_index_options(db)
    order = {"000001": 0, "000016": 1, "000300": 2, "000510": 3,
             "000852": 4, "000688": 5, "399006": 6}
    options.sort(key=lambda x: (order.get(x["code"], 99), x["code"]))
    return options



# ---- 按展示内容拆分的看板分组接口 -------------------------------------------
class DashDataLoader:
    """同一 data_version 下的读表记忆：一次构建 / 一批兜底请求只读一次大表。

    冷启动时快照册还在后台构建，落进来的请求走「单组现算」；如果每个请求各建一个
    loader，汇金组要重复读 63k 行 etf + 33k 行 index（实测 0.6s+0.5s），首屏就是秒级。
    因此 loader 按 (库, 版本) 进程内复用，并加锁：首读只有一个人真查，其余人直接拿结果。
    """

    def __init__(self, db, cfg, version: int):
        self.db, self.cfg, self.version = db, cfg, version
        self._cache: dict[tuple, object] = {}
        self._lock = threading.Lock()
        # 指数序列/名称缓存（跨维度、跨窗口复用，避免反复扫描全量指数表）
        self.index_cache: dict = {}

    def _get(self, key: tuple, fn):
        with self._lock:
            if key not in self._cache:
                self._cache[key] = fn()
            return self._cache[key]

    def derived(self):
        return self._get(("derived",), lambda: storage.read_derived(self.db))

    def macro(self):
        return self._get(("macro",), lambda: storage.read_macro(self.db, limit=None)[1])

    def index(self, months: int):
        return self._get(("index", months), lambda: storage.read_index(
            self.db, limit=None, window_months=months)[1])

    def etf_config(self):
        return self._get(("etf_cfg",), lambda: storage.get_etf_config(
            self.db, self.cfg.get("etf", {})))

    def financing_records(self):
        return self._get(("financing",), lambda: storage.read_financing_records(self.db))

    def name_map(self):
        return self._get(("name_map",), lambda: runtime._fund_name_map())

    def index_options(self):
        # 先取 index_df 再进缓存锁：_get 持有非重入锁，不能在 lambda 内再调 self.index
        index_df = self.index(0)
        return self._get(("index_opts",), lambda: _dashboard_index_options(index_df))

    def trade(self):
        return self._get(("trade",), lambda: storage.read_trade(self.db))

    def high_low(self):
        return self._get(("high_low",), lambda: storage.read_trade_raw(self.db, "high_low"))

    def ma_stats(self):
        return self._get(("ma_stats",), lambda: storage.read_trade_raw(self.db, "ma_stats"))

    def hs300_dd(self):
        return self._get(("hs300_dd",), lambda: storage.read_trade_raw(self.db, "hs300_dd"))

    def fear_greed(self):
        return self._get(("fear_greed",), lambda: storage.read_trade_raw(self.db, "fear_greed"))

    def a_share_mc(self):
        return self._get(("a_share_mc",), lambda: storage.read_trade_raw(
            self.db, "a_share_mc"))

    def index_futures(self):
        return self._get(("index_futures",), lambda: storage.read_trade_raw(
            self.db, "index_futures"))

    def index_futures_contracts(self):
        return self._get(("index_futures_contracts",),
                         lambda: storage.read_trade_index_futures_contracts(self.db))

    def risk_premium(self):
        return self._get(("risk",), lambda: storage.read_trade_raw(self.db, "risk_premium"))

    def premium_percentile(self):
        return self._get(("prem_pct",),
                         lambda: storage.read_trade_premium_percentile(self.db))

    def index_roe(self):
        return self._get(("index_roe",),
                         lambda: storage.read_trade_raw(self.db, "index_roe"))

    def etf_period(self, period: str, months: int):
        return self._get(("etf", period, months), lambda: storage.read_etf_period(
            self.db, period, limit=None, window_months=months)[1])

    def etf_changes(self, months: int | None):
        """ETF 份额变化表（含净流入）。同一构建内 etf_daily / etf_flow 复用同一次读取。

        改造前 etf_daily 每调一次就 `read_etf_with_changes` 全量读一遍（63k 行），
        6 个维度 × 2 口径 = 12 次重复读，是快照构建耗时的大头。
        """
        return self._get(("etf_chg", months), lambda: storage.read_etf_with_changes(
            self.db, limit=None, window_months=months)[1])


_LOADER_LOCK = threading.Lock()
_LOADER_SHARED: dict[tuple[str, int], DashDataLoader] = {}


def _shared_loader(db, cfg, version: int) -> DashDataLoader:
    """按 (库路径, data_version) 复用一个 loader；换库/换代时丢弃旧的。"""
    key = (str(db or ""), int(version or 0))
    with _LOADER_LOCK:
        loader = _LOADER_SHARED.get(key)
        if loader is None:
            loader = DashDataLoader(db, cfg, version)
            _LOADER_SHARED.clear()   # 只保留当前库当前版本，避免历史 DataFrame 常驻
            _LOADER_SHARED[key] = loader
        return loader


def _dash_group_macro(loader, p, db, cfg):
    return {"charts": build_macro_charts(loader.derived(), loader.macro(),
                                         loader.index(p["months"]), p["months"],
                                         p.get("start"), p.get("end"),
                                         daily_mc_df=loader.a_share_mc())}

def _dash_group_macro_us(loader, p, db, cfg):
    return {"charts": build_us_macro_charts(loader.macro(), p["months"],
                                            p.get("start"), p.get("end"))}

def _dash_group_fund(loader, p, db, cfg):
    return {"charts": build_fund_charts(loader.macro(), p["months"],
                                        p.get("start"), p.get("end"))}

def _etf_group_payload(loader, db, cfg, *, period: str, dim: str, months: int,
                       start: str | None = None, end: str | None = None,
                       overlay: str = "000001", presliced: tuple | None = None) -> dict:
    """构建 ETF 分组响应。

    ETF 数据统一从全量历史读取，再交给 build_etf_charts 按 months/start/end 截取：
    「各 ETF 净流入细分」「宽基 Top5」「累计份额/累计净流入」都是区间聚合图，
    若先用 months 把原始表截断，自定义区间早于该窗口时会取不到数据，
    也无法按所选区间重新聚合；loader 按 (period, 0) 缓存，同版本只读一次。
    presliced 供快照册按窗口复用已切好的 ETF 表。
    """
    index_df = loader.index(0)
    etf_df = presliced[0] if presliced is not None else loader.etf_period(period, 0)
    charts = build_etf_charts(
        etf_df, loader.etf_config().get("tags", {}),
        months, start, end, index_df, overlay,
        period=period, name_map=loader.name_map(),
        dim=None if dim == "all" else dim, presliced=presliced,
        index_cache=loader.index_cache,
    )
    return {"charts": charts, "index_options": loader.index_options()}


def _dash_group_etf(loader, p, db, cfg):
    return _etf_group_payload(
        loader, db, cfg, period=p["period"], dim=p["dim"], months=p["months"],
        start=p.get("start"), end=p.get("end"), overlay=p["overlay_index"],
    )

def _dash_group_etf_flow(loader, p, db, cfg):
    """ETF 资金流四窗口卡片：后端按维度聚合，前端不再下载全量逐日明细。

    只返回每个维度的窗口汇总（半年/月/周/日各一条），响应约 2KB；替代原先
    `etf-daily?months=0&view=total` 每次 435KB×维度的传输与解析。
    """
    dim = p.get("dim") or "all"
    dims = ETF_DAILY_DIM_TAGS if dim == "all" else {dim: ETF_DAILY_DIM_TAGS[dim]}
    # 窗口语义是「最近 N 个自然月（含本月）」，而半年卡片要从最新日回推 6 个自然月、
    # 会横跨 7 个自然月，所以读取窗口必须比 months 多一个，否则半年窗口起点被截断。
    months = max(7, int(p.get("months") or 0) + 1)
    etf_df = loader.etf_changes(months)
    tags = loader.etf_config().get("tags", {})
    return {
        "dims": build_overview_flow_windows(
            etf_df, tags, dims=dims,
            windows=("day", "week", "month", "half_year")),
    }

def _dash_group_etf_daily(loader, p, db, cfg):
    """维度按日汇总（view=change 份额变化口径 / view=total 存量与累计口径）。

    不带 date：返回每日汇总行 + 区间合计。走分组缓存与单飞后，同一参数的并发
    请求只真正构建一次——原先这个接口没有缓存，24 个并发各算一遍，单请求退化到分钟级。
    """
    months = p["months"]
    win = months if (not p.get("start") and not p.get("end")) else None
    etf_df = loader.etf_changes(win)
    return build_etf_daily_detail(
        etf_df, loader.etf_config().get("tags", {}), months, None,
        p.get("start"), p.get("end"), view=p.get("view", "change"),
        dim=p.get("dim", "huijin"), index_type=p.get("index_type"))

def _dash_group_etf_daily_day(loader, p, db, cfg):
    """单日各 ETF 明细（date 必填，支持 page/page_size 服务端分页）。

    与按日汇总分开后，展开某一天只取那一天的数据，不再随汇总一起传全量。
    """
    months = p["months"]
    win = months if (not p.get("start") and not p.get("end")) else None
    etf_df = loader.etf_changes(win)
    return build_etf_daily_detail(
        etf_df, loader.etf_config().get("tags", {}), months, p.get("date"),
        p.get("start"), p.get("end"), view=p.get("view", "change"),
        dim=p.get("dim", "huijin"), index_type=p.get("index_type"),
        page=p.get("page", 1), page_size=p.get("page_size", 0),
        name_map=loader.name_map())

def _dash_group_trade(loader, p, db, cfg):
    try:
        pct_range = int(p.get("pct_range") or 120)
    except (TypeError, ValueError):
        pct_range = 120
    return {"charts": build_trade_charts(loader.trade(), days=p.get("days"),
                                         months=p["months"],
                                         start=p.get("start"), end=p.get("end"),
                                         pct_range=pct_range)}

def _dash_group_breadth(loader, p, db, cfg):
    return {"charts": build_breadth_charts(
        loader.high_low(), loader.ma_stats(), loader.hs300_dd(), loader.index(0),
        loader.fear_greed(),
        months=p["months"], start=p.get("start"), end=p.get("end"))}

def _dash_group_futures(loader, p, db, cfg):
    return {"charts": build_index_futures_charts(
        loader.index_futures(), loader.index_futures_contracts(),
        months=p["months"], start=p.get("start"), end=p.get("end"))}

def _dash_group_glance(loader, p, db, cfg):
    """日交易「市场速览」：固定最新快照，跨原 3 个 Tab 的 15 张图指标按 5 个观察角度归并。"""
    return {"charts": [], "glance": build_trade_glance(
        trade_df=loader.trade(),
        high_low_df=loader.high_low(),
        ma_stats_df=loader.ma_stats(),
        hs300_dd_df=loader.hs300_dd(),
        index_df=loader.index(0),
        fear_greed_df=loader.fear_greed(),
        futures_df=loader.index_futures(),
        futures_contracts_df=loader.index_futures_contracts(),
        risk_premium_df=loader.risk_premium(),
    )}

def _dash_group_bond(loader, p, db, cfg):
    return {
        "charts": build_bond_charts(loader.trade(), months=p["months"],
                                    start=p.get("start"), end=p.get("end")),
        "terms": [{"code": code, "name": name, "axis": axis}
                  for code, name, _col, axis in BOND_TERMS],
        "default_terms": list(DEFAULT_BOND_TERMS),
    }

def _dash_group_valuation(loader, p, db, cfg):
    rp_df = loader.risk_premium()
    pct_df = loader.premium_percentile()
    payload = build_valuation_charts(rp_df, pct_df,
                                     months=p["months"],
                                     start=p.get("start"), end=p.get("end"),
                                     roe_df=loader.index_roe())
    # 估值总览：各序列最新一行 + 近3/5/10年百分位（固定窗口，不随日期区间裁剪）
    payload["overview"] = build_valuation_overview(pct_df)
    # 全历史可用范围：从完整原始表统计（不随当前窗口/区间裁剪变化），
    # 供估值页校验自定义区间上界与快捷区间锚点；启动预热期的现算路径也能拿到全量范围。
    dates: set[str] = set()
    if rp_df is not None and not getattr(rp_df, "empty", True) and "trade_date" in rp_df.columns:
        valid = rp_df
        if "risk_premium" in rp_df.columns:
            valid = rp_df[rp_df["risk_premium"].notna()]
        for raw_day in valid["trade_date"]:
            day = str(raw_day)[:10]
            if len(day) == 10 and day[4] == "-" and day[7] == "-":
                dates.add(day)
    if dates:
        payload["available"] = {"start": min(dates), "end": max(dates), "days": len(dates)}
    else:
        payload["available"] = {"start": "", "end": "", "days": 0}
    # 现算兜底路径（快照预热期 / 非常用参数）也必须遵守当前 Tab 过滤
    return valuation_payload_for_dim(payload, str(p.get("dim") or ""))

def _dash_group_financing(loader, p, db, cfg):
    """融资回报 5 图：年度序列，不参与日期窗口切片。"""
    return {"charts": build_financing_charts(loader.financing_records())}

def _dash_group_meta(loader, p, db, cfg):
    return {
        "index_options": _dashboard_index_options(),
        "etf_periods": [{"value": k, "label": v} for k, v in
                        (("day", "日"), ("week", "周"), ("month", "月"))],
        "bond_terms": [{"code": code, "name": name, "axis": axis}
                       for code, name, _col, axis in BOND_TERMS],
        "bond_default_terms": list(DEFAULT_BOND_TERMS),
    }

DASH_GROUP_BUILDERS = {
    "meta": _dash_group_meta,
    "macro": _dash_group_macro,
    "macro_us": _dash_group_macro_us,
    "fund": _dash_group_fund,
    "etf": _dash_group_etf,
    "etf_flow": _dash_group_etf_flow,
    "etf_daily": _dash_group_etf_daily,
    "etf_daily_day": _dash_group_etf_daily_day,
    "trade": _dash_group_trade,
    "glance": _dash_group_glance,
    "breadth": _dash_group_breadth,
    "futures": _dash_group_futures,
    "bond": _dash_group_bond,
    "valuation": _dash_group_valuation,
    "financing": _dash_group_financing,
}

def _normalize_dash_group_params(group: str, params: dict) -> dict:
    p = dict(params or {})
    for key in ("months", "trade_months", "val_months"):
        if key in p:
            p[key] = max(0, min(int(p[key] or 0), 240))
    if p.get("days") is not None:
        p["days"] = max(0, int(p["days"]))
    if p.get("pct_range") is not None:
        try:
            p["pct_range"] = max(20, min(500, int(p["pct_range"] or 120)))
        except (TypeError, ValueError):
            p["pct_range"] = 120
    if "period" in p:
        p["period"] = str(p["period"] or "day").strip().lower()
        if p["period"] not in ("day", "week", "month"):
            p["period"] = "day"
    if "dim" in p:
        if group == "valuation":
            # 估值 dim = 顶部指数 Tab；空串表示全部 15 图（兼容旧调用）
            p["dim"] = str(p["dim"] or "").strip().lower()
            if p["dim"] and p["dim"] not in VALUATION_DIM_KEYS:
                raise HTTPException(status_code=400,
                                    detail="dim 仅支持 " + " / ".join(VALUATION_DIM_KEYS))
        else:
            p["dim"] = str(p["dim"] or "all").strip().lower()
            if p["dim"] not in state.CRT_DIM_OPTIONS:
                raise HTTPException(status_code=400,
                                    detail="dim 仅支持 " + " / ".join(state.CRT_DIM_OPTIONS))
    if "overlay_index" in p:
        p["overlay_index"] = str(p["overlay_index"] or "000001").strip().zfill(6)
    if "index_type" in p:
        # 宽基「指数类型」条件筛选：仅 dim=broad 生效；all/全部/空 统一归一为「全部」
        raw_type = str(p["index_type"] or "").strip()
        if raw_type in ("", "all", "全部"):
            p["index_type"] = ""
        elif raw_type not in ETF_BROAD_INDEX_TYPES:
            raise HTTPException(status_code=400,
                                detail="index_type 仅支持 " + " / ".join(ETF_BROAD_INDEX_TYPES))
        else:
            p["index_type"] = raw_type
        if p.get("dim") != "broad":
            p["index_type"] = ""
    if "view" in p:
        p["view"] = str(p["view"] or "change").strip().lower()
        if p["view"] not in ("change", "total"):
            raise HTTPException(status_code=400, detail="view 仅支持 change / total")
    if "date" in p:
        raw = str(p["date"] or "").strip()[:10]
        p["date"] = raw or None
    if "page" in p:
        p["page"] = max(1, int(p["page"] or 1))
    if "page_size" in p:
        p["page_size"] = max(0, min(int(p["page_size"] or 0), 1000))
    return p

# ---- 版本化快照册：请求路径零计算、零锁、零 SQL ---------------------------
# 改造前的三条病根（实测见 docs/性能审视-100x-方案-2026-12-08.md）：
#   1) ETL 挂在请求上：缓存未命中时调 refresh_dws()，数据版本一变，第一个访客
#      替所有人付 0.8–2.7s，还要和请求抢 2 核 CPU；
#   2) 缓存键含 months/start/end/overlay，参数面爆炸，命中率仅 543/8000；
#   3) 构建持锁 + 抢 CPU，命中请求 p90 也被拖到 640ms。
# 现在：数据版本变化时后台一次性算完全部基元（各窗口已切好、已序列化、已 gzip），
# 请求只做一次字典查找，直接下发字节。
_BOOK = dash_snapshot.SnapshotBook()

# 预生成的 ETF 维度：汇金 / 黄金 / 宽基 + 六大宽基子维度（与前端标签一致）
ETF_BOOK_DIMS = ("huijin", "gold", "broad") + tuple(
    f"broad-{slug}" for slug in ETF_BROAD_SUBDIMS)

# 可按窗口切片的组：图内没有「区间合计」这类与窗口强耦合的字段。
# ETF 不在此列：细分排名与累计曲线必须按窗口/区间重新聚合，不能只裁剪全量快照。
_SLICEABLE_GROUPS = {"macro", "macro_us", "fund", "trade", "breadth", "futures", "bond", "valuation"}

# 估值自定义区间切片缓存：按 (版本, dim, start, end) 存已压缩响应，避免来回切区间重复切片序列化
_VAL_SLICE_CACHE: "OrderedDict[tuple, dash_cache.CachedResponse]" = OrderedDict()
_VAL_SLICE_CACHE_MAX = 32


def invalidate_book() -> None:
    """丢弃快照（写操作 / 测试用）；下一次请求会重建。"""
    _BOOK.invalidate()
    _VAL_SLICE_CACHE.clear()

def book_stats() -> dict:
    """运维可读的快照状态：版本、条目数、构建耗时、失败次数。"""
    return _BOOK.stats()

def _params_for(group: str, dim: str, period: str, overlay: str, window: int) -> dict:
    """快照内回显的 params：与前端请求语义一致（前端会带 months/dim/period/overlay）。"""
    if group == "valuation":
        return {"months": window, "start": None, "end": None, "dim": dim}
    if group in ("macro", "macro_us", "fund", "trade", "breadth", "futures", "bond"):
        return {"months": window, "start": None, "end": None}
    if group == "etf":
        return {"months": window, "start": None, "end": None, "period": period or "day",
                "overlay_index": overlay or "000001", "dim": dim}
    if group == "etf_daily":
        return {"months": window, "start": None, "end": None, "view": period, "dim": dim}
    if group == "etf_flow":
        return {"dim": dim, "months": window}
    return {}

def _valuation_meta(payload: dict, params: dict) -> dict:
    """估值响应元信息：当前 Tab、实际数据覆盖、全历史可用范围（不随切片变化）。"""
    dates: set[str] = set()
    for chart in payload.get("charts") or []:
        if not isinstance(chart, dict):
            continue
        for series in chart.get("series") or []:
            for point in series.get("data") or []:
                if isinstance(point, (list, tuple)) and point:
                    day = str(point[0])[:10]
                    if len(day) == 10 and day[4] == "-" and day[7] == "-":
                        dates.add(day)
    actual = ({"start": min(dates), "end": max(dates), "days": len(dates)}
              if dates else {"start": "", "end": "", "days": 0})
    return {
        "dim": str(params.get("dim") or ""),
        "requested": {
            "months": params.get("months"),
            "start": params.get("start"),
            "end": params.get("end"),
        },
        "actual": actual,
        "available": payload.get("available") or {"start": "", "end": "", "days": 0},
    }


def _with_meta(payload: dict, group: str, params: dict, version: int) -> dict:
    """补齐分组响应契约字段（group / data_version / cached / params）。"""
    out = dict(payload)
    out.update({"group": group, "data_version": version, "cached": False, "params": params})
    if group == "valuation":
        out["meta"] = _valuation_meta(out, params)
    return out

def _ensure_book(db, cfg) -> None:
    _BOOK.check_version(lambda: storage.data_version(db),
                        lambda: _build_book(db, cfg))

def _build_book(db, cfg):
    """构建全部基元（全量）→ 按窗口切好 → 带契约字段返回，供快照册序列化。

    这是唯一还会读表 + pandas 的地方，只在数据版本变化 / 冷启动时执行。
    """
    version = int(storage.data_version(db))
    # 与「构建期兜底现算」共用同一份读表缓存：先后台建 5–7s，期间进来的请求
    # 直接复用已读好的 DataFrame，不再各自重复全量查库。
    loader = _shared_loader(db, cfg, version)
    raw: dict[tuple, dict] = {}

    def put(group: str, payload: dict, dim: str = "", period: str = "", overlay: str = ""):
        raw[(group, dim, period, overlay)] = payload

    put("meta", _dash_group_meta(loader, {}, db, cfg))
    put("macro", _dash_group_macro(loader, {"months": 0}, db, cfg))
    put("macro_us", _dash_group_macro_us(loader, {"months": 0}, db, cfg))
    put("fund", _dash_group_fund(loader, {"months": 0}, db, cfg))
    put("trade", _dash_group_trade(loader, {"months": 0, "days": None}, db, cfg))
    put("glance", _dash_group_glance(loader, {"months": 0}, db, cfg))
    put("breadth", _dash_group_breadth(loader, {"months": 0}, db, cfg))
    put("futures", _dash_group_futures(loader, {"months": 0}, db, cfg))
    put("bond", _dash_group_bond(loader, {"months": 0}, db, cfg))
    # 估值：全量 42 图按顶部指数 Tab 拆成多份（dim="" 保留全量兼容旧调用），
    # 前端带 dim 请求时只下发当前 Tab 的若干图
    val_full = _dash_group_valuation(loader, {"months": 0}, db, cfg)
    for val_dim in ("", *VALUATION_DIM_KEYS):
        put("valuation", valuation_payload_for_dim(val_full, val_dim), dim=val_dim)
    put("financing", _dash_group_financing(loader, {"months": 0}, db, cfg))

    for period in ("day", "week", "month"):
        full_df = loader.etf_period(period, 0)
        win_df, scope, low, high = _etf_window(full_df, 0, None, None)
        pre_full = (win_df, scope, low, high)
        for dim in ETF_BOOK_DIMS:
            put("etf", _etf_group_payload(
                loader, db, cfg, period=period, dim=dim, months=0,
                overlay="000001", presliced=pre_full,
            ), dim=dim, period=period, overlay="000001")

    for dim in ETF_DAILY_DIM_TAGS:
        for view in ("change", "total"):
            # 区间合计与窗口强耦合，不能事后切片：按默认窗口预生成，其它窗口走回退构建
            put("etf_daily", _dash_group_etf_daily(loader, {
                "months": dash_snapshot.DEFAULT_WINDOW, "view": view, "dim": dim,
            }, db, cfg), dim=dim, period=view)
        put("etf_flow", _dash_group_etf_flow(loader, {"dim": dim, "months": 6}, db, cfg),
            dim=dim)

    # 最新交易日（pick_window 归一化用）：叠加指数切换已由 ETF 分组现算处理，不再单独维护指数池
    index_df = loader.index(0)
    last_date = ""
    if not index_df.empty:
        last_date = str(index_df["交易日期"].max())[:10]

    # 全量表（months=0 语义）：叠加指数切换 / 自定义区间从这里切片，不再读库
    raw_full: dict[str, dict] = {}
    for (group, dim, period, overlay), payload in raw.items():
        raw_full[dash_snapshot.raw_key(group, dim, period, overlay)] = _with_meta(
            payload, group, _params_for(group, dim, period, overlay, 0), version)

    # 窗口副本：日常请求（近半年/1年/3年/5年/全部）直接命中字节
    payloads: dict[str, dict] = {}
    etf_win_cache: dict[tuple[str, int], tuple] = {}
    for (group, dim, period, overlay), payload in raw.items():
        if group == "etf":
            # ETF 每个窗口都用窗口参数重新构建：全量快照直接裁剪会保留全区间排名、
            # 累计曲线也不从窗口起点清零（与「区间内累计」口径不一致）。
            # 同一 (时间维度, 窗口) 的切片表只算一次，8 个维度复用。
            period_k = period or "day"
            for win in dash_snapshot.WINDOWS:
                if not win:
                    body = payload
                else:
                    pre = etf_win_cache.get((period_k, win))
                    if pre is None:
                        full_df = loader.etf_period(period_k, 0)
                        win_df, scope, low, high = _etf_window(full_df, win, None, None)
                        pre = etf_win_cache[(period_k, win)] = (win_df, scope, low, high)
                    body = _etf_group_payload(
                        loader, db, cfg, period=period_k, dim=dim, months=win,
                        overlay=overlay or "000001", presliced=pre)
                key = dash_snapshot.snapshot_key(group, dim, period, overlay, win)
                payloads[key] = _with_meta(body, group,
                                           _params_for(group, dim, period, overlay, win), version)
            continue
        windows = dash_snapshot.WINDOWS if group in _SLICEABLE_GROUPS else (
            (dash_snapshot.DEFAULT_WINDOW,) if group == "etf_daily" else
            (6,) if group == "etf_flow" else (0,))
        for win in windows:
            body = dash_snapshot.slice_window(payload, win) if win else payload
            key = dash_snapshot.snapshot_key(group, dim, period, overlay, win)
            payloads[key] = _with_meta(body, group,
                                       _params_for(group, dim, period, overlay, win), version)

    return version, payloads, {"last_date": last_date, "raw": raw_full}

def _resolve_group(group: str, params: dict):
    """请求参数 → (window|None, start, end, dim, period, overlay)。

    关键动作是把「months + 日期框」归一成窗口签名（`pick_window`）：
    前端每次都会带上具体 start/end，不归一化就永远命中不了预生成条目。
    """
    months = int(params.get("months") or 0)
    start = str(params.get("start") or "")[:10]
    end = str(params.get("end") or "")[:10]
    dim = str(params.get("dim") or "")
    overlay = str(params.get("overlay_index") or "")
    last = _BOOK.extra("last_date") or ""
    if group == "meta":
        return 0, "", "", "", "", ""
    if group == "etf_flow":
        return 6, "", "", dim, "", ""
    if group in ("financing", "glance"):
        return 0, "", "", "", "", ""
    if group == "etf_daily":
        win, s2, e2 = dash_snapshot.pick_window(months, start, end, last)
        # 区间合计与窗口强耦合：只有「恰好等于预生成窗口」时才可能命中
        return win, s2, e2, dim, str(params.get("view") or "change"), ""
    period = str(params.get("period") or "day") if group == "etf" else ""
    win, s2, e2 = dash_snapshot.pick_window(months, start, end, last)
    return win, s2, e2, dim, period, overlay

def _fallback_payload(group: str, params: dict, db, cfg, win, start, end,
                      dim, period, overlay) -> tuple[dict, str]:
    """未预生成时构造 payload：优先切片全量快照，否则现算一组（一次性）。

    命中率极高，这里只在「自定义日期区间 / 非默认叠加指数 / 非默认窗口」时走到；
    即便现算也是旧路径的 1 次构建，不再有并发放大（快照册不持锁）。
    """
    # ETF：包含按区间聚合的细分排名、Top5 排名与累计曲线，不能直接裁剪全量快照
    # （裁剪后排名仍停在全区间合计、累计曲线也不从所选区间起点重算），
    # 统一按归一后的月份窗口或自定义 start/end 重新构建。
    if group == "etf":
        loader = _shared_loader(db, cfg, _BOOK.version)
        payload = _etf_group_payload(
            loader, db, cfg, period=period or "day", dim=dim or "all",
            months=int(win or 0), start=start or None, end=end or None,
            overlay=overlay or "000001",
        )
        return _with_meta(payload, "etf", params, _BOOK.version), "compute"

    raw_full = _BOOK.extra("raw") or {}
    # 估值等按 dim 存放全量快照的组优先取同 dim 原始数据，避免丢 Tab 过滤或退回全量
    raw = (raw_full.get(dash_snapshot.raw_key(group, dim, period, overlay))
           or raw_full.get(dash_snapshot.raw_key(group, dim, period, "000001"))
           or raw_full.get(dash_snapshot.raw_key(group, dim, "", ""))
           or raw_full.get(dash_snapshot.raw_key(group, "", "", "000001"))
           or raw_full.get(dash_snapshot.raw_key(group)))

    # 1) 自定义日期区间：从全量快照切片（图内无区间合计，切片与原算等价）
    if raw is not None and group in _SLICEABLE_GROUPS:
        body = dash_snapshot.slice_payload(raw, start, end)
        return _with_meta(body, group, params, _BOOK.version), "slice"

    # 3) 兜底现算（例如 etf_daily 的非常用窗口）
    loader = _shared_loader(db, cfg, _BOOK.version)
    merged = dict({"start": start or None, "end": end or None}, **params)
    payload = DASH_GROUP_BUILDERS[group](loader, merged, db, cfg)
    return _with_meta(payload, group, params, _BOOK.version), "compute"

def _serve_group(group: str, params: dict, request: Request, response: Response):
    cfg = runtime._cfg()
    db = dataio._require_db(cfg)
    params = _normalize_dash_group_params(group, params)
    _ensure_book(db, cfg)
    win, start, end, dim, period, overlay = _resolve_group(group, params)
    # 宽基「指数类型」条件筛选：快照册只预生成「全部宽基」口径，带 index_type 的请求
    # 必须按筛选后的 ETF 集合现算，且不写回快照册，避免污染默认口径缓存。
    if params.get("index_type"):
        payload, status = _fallback_payload(group, params, db, cfg, win, start, end,
                                            dim, period, overlay)
        return _dash_respond(request, response, dash_cache.CachedResponse(payload), status)
    # 日交易图1–图6 共用所选日期区间：按 days 精确截取或自定义 start/end 时不能复用固定月窗口快照，直接现算
    if group == "trade" and (params.get("days") is not None or params.get("pct_range") is not None):
        loader = _shared_loader(db, cfg, _BOOK.version)
        merged = dict({"start": start or None, "end": end or None}, **params)
        payload = DASH_GROUP_BUILDERS["trade"](loader, merged, db, cfg)
        return _dash_respond(
            request, response,
            dash_cache.CachedResponse(_with_meta(payload, group, params, _BOOK.version)),
            "compute")
    key = dash_snapshot.snapshot_key(group, dim, period, overlay,
                                     win if win is not None else 0)
    cached = _BOOK.get(key)
    if cached is not None and not start and not end:
        return _dash_respond(request, response, cached, "snapshot")
    val_key = None
    if group == "valuation" and (start or end):
        val_key = (_BOOK.version, dim, start or "", end or "")
        hit = _VAL_SLICE_CACHE.get(val_key)
        if hit is not None:
            _VAL_SLICE_CACHE.move_to_end(val_key)
            return _dash_respond(request, response, hit, "slice")
    payload, status = _fallback_payload(group, params, db, cfg, win, start, end,
                                        dim, period, overlay)
    if val_key is not None and status == "slice":
        resp = dash_cache.CachedResponse(payload)
        _VAL_SLICE_CACHE[val_key] = resp
        _VAL_SLICE_CACHE.move_to_end(val_key)
        while len(_VAL_SLICE_CACHE) > _VAL_SLICE_CACHE_MAX:
            _VAL_SLICE_CACHE.popitem(last=False)
        return _dash_respond(request, response, resp, status)
    # 窗口命中但条目缺失（如非常用窗口）时把结果写回快照册：同一参数下次零计算
    cached = (_BOOK.put(key, payload) if win is not None and not start and not end
              else dash_cache.CachedResponse(payload))
    return _dash_respond(request, response, cached, status)

@router.get("/api/dashboard/meta")
def api_dash_meta(request: Request, response: Response):
    return _serve_group("meta", {}, request, response)

@router.get("/api/dashboard/macro")
def api_dash_macro(request: Request, response: Response,
                   months: int = 36, start: str | None = None, end: str | None = None):
    return _serve_group("macro", {"months": months, "start": start, "end": end},
                                request, response)

@router.get("/api/dashboard/macro-us")
def api_dash_macro_us(request: Request, response: Response,
                      months: int = 36, start: str | None = None, end: str | None = None):
    return _serve_group("macro_us", {"months": months, "start": start, "end": end},
                                request, response)

@router.get("/api/dashboard/fund")
def api_dash_fund(request: Request, response: Response,
                  months: int = 36, start: str | None = None, end: str | None = None):
    return _serve_group("fund", {"months": months, "start": start, "end": end},
                                request, response)

@router.get("/api/dashboard/etf")
def api_dash_etf(request: Request, response: Response,
                 months: int = 12, start: str | None = None, end: str | None = None,
                 period: str = "day", overlay_index: str = "000001", dim: str = "all"):
    return _serve_group("etf", {
        "months": months, "start": start, "end": end,
        "period": period, "overlay_index": overlay_index, "dim": dim,
    }, request, response)

@router.get("/api/dashboard/etf-flow")
def api_dash_etf_flow(request: Request, response: Response,
                      dim: str = "all", months: int = 6):
    """ETF 四窗口资金流卡片：只回窗口汇总，不再让前端拉全量逐日明细。"""
    return _serve_group("etf_flow", {"dim": dim, "months": months},
                                request, response)

@router.get("/api/dashboard/trade")
def api_dash_trade(request: Request, response: Response,
                   months: int = 12, days: int | None = None,
                   start: str | None = None, end: str | None = None,
                   pct_range: int = 120):
    return _serve_group("trade", {
        "months": months, "days": days, "start": start, "end": end,
        "pct_range": pct_range,
    }, request, response)

@router.get("/api/dashboard/glance")
def api_dash_glance(request: Request, response: Response):
    """日交易看板「市场速览」：固定最新快照（不随日期区间变化），跨原 3 个 Tab 指标归并。"""
    return _serve_group("glance", {}, request, response)

@router.get("/api/dashboard/breadth")
def api_dash_breadth(request: Request, response: Response,
                     months: int = 36, start: str | None = None, end: str | None = None):
    """市场宽度与出清度：20/60/120日新高/新低、均线上方比例/家数、沪深300回撤超50%占比。"""
    return _serve_group("breadth", {"months": months, "start": start, "end": end},
                        request, response)

@router.get("/api/dashboard/futures")
def api_dash_futures(request: Request, response: Response,
                     months: int = 12, start: str | None = None, end: str | None = None):
    """股指期货看板：IF/IH/IC/IM 四品种 × 双口径（current 当前主力单合约 / rolling 滚动主力），共 8 图。

    每张图上下双图（多空单量/净仓位 + 结算价/基准指数/基差），两口径同批返回，前端默认 current。
    """
    return _serve_group("futures", {"months": months, "start": start, "end": end},
                        request, response)

@router.get("/api/dashboard/bond")
def api_dash_bond(request: Request, response: Response,
                  months: int = 12, start: str | None = None, end: str | None = None):
    return _serve_group("bond", {"months": months, "start": start, "end": end},
                                request, response)

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _valuation_range_param(value: str | None, label: str) -> str | None:
    """校验估值区间端点：仅接受 YYYY-MM-DD 的真实日期，非法直接 400。"""
    raw = str(value or "").strip()
    if not raw:
        return None
    if not _DATE_RE.match(raw):
        raise HTTPException(status_code=400, detail=f"{label}格式应为 YYYY-MM-DD")
    try:
        date.fromisoformat(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"{label}不是有效日期") from exc
    return raw


@router.get("/api/dashboard/valuation")
def api_dash_valuation(request: Request, response: Response,
                       months: int = 36, start: str | None = None, end: str | None = None,
                       dim: str = ""):
    dim_val = str(dim or "").strip()
    if dim_val and dim_val not in VALUATION_DIM_KEYS:
        raise HTTPException(status_code=400,
                            detail="dim 仅支持 " + " / ".join(VALUATION_DIM_KEYS))
    start_val = _valuation_range_param(start, "开始日期")
    end_val = _valuation_range_param(end, "结束日期")
    if bool(start_val) != bool(end_val):
        raise HTTPException(status_code=400, detail="开始日期与结束日期必须同时提供或同时留空")
    if start_val and end_val and start_val > end_val:
        raise HTTPException(status_code=400, detail="开始日期不能晚于结束日期")
    return _serve_group("valuation", {"months": months, "start": start_val,
                                       "end": end_val, "dim": dim_val},
                        request, response)

@router.get("/api/dashboard/financing")
def api_dash_financing(request: Request, response: Response):
    """融资回报看板：5 图按年度展示（数据源 financing_return_observation），不按日期窗口切片。"""
    return _serve_group("financing", {}, request, response)

@router.get("/api/dashboard/etf-daily")
def api_dashboard_etf_daily(request: Request, response: Response,
                            months: int = 12, date: str | None = None,
                            start: str | None = None, end: str | None = None,
                            view: str = "change", dim: str = "huijin",
                            index_type: str | None = None,
                            page: int = 1, page_size: int = 0):
    """维度按日汇总：不带 date 返回每日汇总+区间合计；带 date 转发到单日明细分组。

    dim=huijin（默认）/gold/broad；view=change 为份额变化/净流入口径，total 为存量与累计。
    start/end 为 YYYY-MM-DD 精确区间，优先于 months。
    index_type 为宽基「指数类型」条件筛选（仅 dim=broad 生效），按 ETF 标签过滤后重新汇总。
    汇总与明细共用分组缓存与单飞：同参数并发只算一次，解决原先「无缓存 + 高并发」导致
    单请求退化到分钟级的问题。
    """
    base = {"months": months, "start": start, "end": end, "view": view, "dim": dim}
    if index_type:
        base["index_type"] = index_type
    day = str(date or "").strip()[:10]
    if day:
        base.update({"date": day, "page": page, "page_size": page_size})
        return _serve_group("etf_daily_day", base, request, response)
    return _serve_group("etf_daily", base, request, response)

@router.get("/api/dashboard/etf-daily/day")
def api_dashboard_etf_daily_day(request: Request, date: str, response: Response,
                                months: int = 12,
                                start: str | None = None, end: str | None = None,
                                view: str = "change", dim: str = "huijin",
                                index_type: str | None = None,
                                page: int = 1, page_size: int = 0):
    """单日各 ETF 明细（按净流入/份额降序，支持服务端分页）。

    独立入口便于前端展开某一天时只取那一天，不必与汇总一起传输。
    """
    base = {
        "months": months, "start": start, "end": end, "view": view, "dim": dim,
        "date": date, "page": page, "page_size": page_size,
    }
    if index_type:
        base["index_type"] = index_type
    return _serve_group("etf_daily_day", base, request, response)

@router.get("/api/dashboard/bundle")
def api_dash_bundle(request: Request, response: Response, parts: str = "",
                    months: int = dash_snapshot.DEFAULT_WINDOW,
                    start: str | None = None, end: str | None = None):
    """一次取回多组看板数据（逗号分隔的 ``group:dim:period:overlay``）。

    动机（实测）：宽基维度切换要连发 7 个请求（主图 + 资金流 + 6 个子维度），
    服务端每次只要 24–100ms，却有 1.18s 耗在「一个接一个问」的往返上。

    实现要点：**不做解析再重组**。各分组已经是预序列化字节，这里只做
    `字节拼接 + 一次 gzip`（实测 3–5ms）；先 `json.loads` 再整体 `json.dumps`
    在 8 并发下会把 p95 顶到 1.6s，等于把省下的往返又还给 CPU。
    """
    db = dataio._require_db(runtime._cfg())
    cfg = runtime._cfg()
    _ensure_book(db, cfg)
    version = _BOOK.version
    chunks: list[bytes] = []
    for raw in [p.strip() for p in (parts or "").split(",") if p.strip()]:
        bits = (raw.split(":") + ["", "", ""])[:4]
        group, dim, period, overlay = bits[0], bits[1], bits[2], bits[3]
        if group not in DASH_GROUP_BUILDERS:
            chunk = json.dumps({"error": f"未知分组：{group}"}, ensure_ascii=False).encode()
        else:
            # months 必须下传：否则各组按「全部历史」取值，7 组拼出来 1.5MB，
            # gzip 与传输都会把省下的往返又还回去（实测 8 并发 p95 327ms）。
            params: dict = {"months": max(1, int(months or dash_snapshot.DEFAULT_WINDOW)),
                            "start": start, "end": end}
            if group == "etf":
                params.update({"dim": dim or "huijin", "period": period or "day",
                               "overlay_index": overlay or "000001"})
            elif group in ("etf_flow", "etf_daily"):
                params["dim"] = dim or "huijin"
                if group == "etf_daily" and period:
                    params["view"] = period
            try:
                chunk = _snapshot_for(group, params).body(False)
            except Exception as exc:  # noqa: BLE001 - 单组失败不拖垮整包
                logger.warning("bundle 构建失败 %s：%s", raw, exc)
                chunk = json.dumps({"error": str(exc)}, ensure_ascii=False).encode()
        key = json.dumps(raw, ensure_ascii=False).encode()
        chunks.append(key + b":" + chunk)
    head = ('{"parts":{').encode()
    # 注意这里是 `}` 开头：它闭合 parts 对象，再由尾部 `}` 闭合根对象
    tail = ('},"generated_at":"%s","data_version":%d}'
            % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), version)).encode()
    return _dash_respond(request, response,
                         dash_cache.CachedBytes(head + b",".join(chunks) + tail), "bundle")


def _snapshot_for(group: str, params: dict):
    """内部取快照（bundle 用）：返回预序列化响应，不经过 HTTP 层。"""
    db = dataio._require_db(runtime._cfg())
    cfg = runtime._cfg()
    params = _normalize_dash_group_params(group, params)
    win, start, end, dim, period, overlay = _resolve_group(group, params)
    if params.get("index_type"):
        payload, _status = _fallback_payload(group, params, db, cfg, win, start, end,
                                             dim, period, overlay)
        return dash_cache.CachedResponse(payload)
    key = dash_snapshot.snapshot_key(group, dim, period, overlay,
                                     win if win is not None else 0)
    cached = _BOOK.get(key)
    if cached is not None and not start and not end:
        return cached
    payload, _status = _fallback_payload(group, params, db, cfg, win, start, end,
                                         dim, period, overlay)
    return (_BOOK.put(key, payload) if win is not None and not start and not end
            else dash_cache.CachedResponse(payload))
