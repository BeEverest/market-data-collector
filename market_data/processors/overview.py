"""总览汇总：数据资产分布、当日采集完成度、每日采集情况与最近任务。

口径原则：
- 资产分布取业务观测表的存量行数，按「细分口径」拆开（宏观按采集接口、
  ETF 按配置标签、指数按标的、交易按配置中的原始数据源）。
- 当日采集数量取 collection_stat 的「去重标的数」（真正采集到多少个指标/标的），
  预期数取配置中的应收数量；两者都不是写入行数，避免重复采集放大完成度。
- 交易源数量/名称完全动态：清单来自 config.trade.sources（空则回退采集器 catalog()），
  名称来自采集器目录，表名按 trade_{code}_raw 推导，不在本模块硬编码数量或映射。
- 每日采集情况同样按 collection_stat 的 run_date + 标的去重统计。
"""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime

import pandas as pd

import market_data.storage as storage
from ..collectors.macro import IFACE_NAMES, catalog as macro_catalog
from ..collectors.index import catalog as index_catalog
from ..collectors.trade import catalog as trade_catalog

CAT_KEYS = {"宏观": "macro", "ETF": "etf", "指数": "index", "交易": "trade"}
CAT_NAMES = {"macro": "宏观指标", "etf": "ETF", "index": "指数", "trade": "交易指标"}

# 交易源元数据完全来自采集器目录（权威源），本模块不硬编码任何源清单/数量/名称。
# 采集器新增或下线交易源时，这里自动同步，无需改动总览代码。
_TRADE_NAMES = {str(it["code"]): str(it["name"]) for it in trade_catalog()}


_TRADE_TABLE_PREFIX = "trade_"
_TRADE_TABLE_SUFFIX = "_raw"
# 伴随源表写入的辅助表（不作为独立采集源，不计入交易资产分布/「其他」分组）：
# 股指期货全合约表由 index_futures 源双写，供看板当前主力单合约视图使用。
# 伴随源表写入的辅助表（不作为独立采集源，不计入交易资产分布/「其他」分组）：
# 股指期货全合约表由 index_futures 源双写，供看板当前主力单合约视图使用；
# A股总市值（沪深）表由交易计算从交易所概况生成，不再作为独立采集源。
_TRADE_AUX_TABLES = {"trade_index_futures_contract_raw", "trade_a_share_mc_raw"}


def _trade_tables(conn) -> list[tuple[str, str]]:
    """从数据库动态发现交易原始表，返回 (源 code, 表名)。

    表名遵循 trade_{code}_raw 约定；storage 新增交易源表后自动纳入资产分布统计，
    本模块不维护任何表名清单，也不依赖配置顺序。
    """
    found = []
    for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'"):
        name = str(row[0])
        if name in _TRADE_AUX_TABLES:
            continue
        if name in _TRADE_AUX_TABLES:
            continue
        if name.startswith(_TRADE_TABLE_PREFIX) and name.endswith(_TRADE_TABLE_SUFFIX):
            code = name[len(_TRADE_TABLE_PREFIX):-len(_TRADE_TABLE_SUFFIX)]
            if code:
                found.append((code, name))
    return found


ETF_SUB_PRIORITY = ("汇金", "黄金", "宽基")


def _zfill(code) -> str:
    return str(code).strip().zfill(6)


def _etf_group(code: str, tags: dict) -> str:
    for tag in ETF_SUB_PRIORITY:
        if tag in (tags.get(code) or []):
            return tag
    return "其他"


def _trade_sources(config: dict) -> list[str]:
    """交易应收源来自配置真相源 config.trade.sources（保序去重），数量随配置动态变化。

    有效源范围取自采集器目录 _TRADE_NAMES（权威、动态），配置为空时回退目录全集，
    避免预期口径为 0 导致完成度恒为 100%。采集器新增源后自动纳入，无需改这里。
    """
    raw = (config or {}).get("trade", {}).get("sources") or []
    valid = set(_TRADE_NAMES)
    seen, sources = set(), []
    for s in raw:
        s = str(s).strip()
        if s in valid and s not in seen:
            seen.add(s)
            sources.append(s)
    return sources or list(_TRADE_NAMES)


def build_overview_summary(db_path, config: dict, days: int = 14,
                           recent_tasks: list[dict] | None = None) -> dict:
    """构建总览一次性数据；db_path 为空时也返回带预期口径的空结构。"""
    days = max(1, min(int(days or 14), 90))
    today = datetime.now().strftime("%Y-%m-%d")
    cfg = config or {}
    etf_cfg = storage.get_etf_config(db_path, cfg.get("etf", {})) if db_path else {}
    index_cfg = storage.get_index_config(db_path, cfg.get("index", {})) if db_path else {}
    etf_tags = etf_cfg.get("tags", {}) or {}
    etf_codes = sorted({_zfill(c) for c in (etf_cfg.get("codes") or etf_tags.keys())})
    index_codes = sorted({_zfill(c) for c in (index_cfg.get("codes") or [])})
    trade_sources = _trade_sources(cfg)

    macro_items = macro_catalog()
    macro_group = {str(it["code"]): IFACE_NAMES.get(it["iface"], str(it["iface"]))
                   for it in macro_items}
    index_names = {_zfill(it["code"]): it["name"] for it in index_catalog()}
    # 目录外新增的指数（如 399330 深证100）名称只在配置里，覆盖目录查不到的空名
    index_names.update({_zfill(k): str(v).strip()
                        for k, v in (index_cfg.get("names") or {}).items()
                        if str(v).strip()})

    # 应收口径：目录/配置决定，不硬编码数量
    expected: dict[str, defaultdict[str, int]] = {
        "macro": defaultdict(int), "etf": defaultdict(int),
        "index": defaultdict(int), "trade": defaultdict(int)}
    for code, group in macro_group.items():
        expected["macro"][group] += 1
    for code in etf_codes:
        expected["etf"][_etf_group(code, etf_tags)] += 1
    for code in index_codes:
        expected["index"][code] = 1
    for source in trade_sources:
        expected["trade"][source] = 1

    group_of = {
        ("宏观", code): group for code, group in macro_group.items()
    }
    for code in etf_codes:
        group_of[("ETF", code)] = _etf_group(code, etf_tags)
    for code in index_codes:
        group_of[("指数", code)] = code
    for source in trade_sources:
        group_of[("交易", source)] = source

    sub_names = {
        "macro": {g: g for g in expected["macro"]},
        "etf": {g: g for g in expected["etf"]},
        "index": {c: index_names.get(c, c) for c in expected["index"]},
        "trade": {s: _TRADE_NAMES.get(s, s) for s in expected["trade"]},
    }

    asset_rows: dict[str, defaultdict[str, int]] = {
        "macro": defaultdict(int), "etf": defaultdict(int),
        "index": defaultdict(int), "trade": defaultdict(int)}
    day_sets: dict[str, dict[tuple[str, str], set]] = {}  # 全量放 code，分组放 (group, code)
    dates: list[str] = []
    if db_path:
        with storage.connect(db_path) as conn:
            for code, n in conn.execute(
                    "SELECT code, COUNT(*) AS n FROM macro_observation GROUP BY code"):
                asset_rows["macro"][macro_group.get(str(code), "其他")] += int(n or 0)
            for code, n in conn.execute(
                    "SELECT code, COUNT(*) AS n FROM etf_observation GROUP BY code"):
                asset_rows["etf"][_etf_group(_zfill(code), etf_tags)] += int(n or 0)
            for code, n in conn.execute(
                    "SELECT code, COUNT(*) AS n FROM index_observation GROUP BY code"):
                asset_rows["index"][_zfill(code)] += int(n or 0)
            for source, table in _trade_tables(conn):
                asset_rows["trade"][source] = int(conn.execute(
                    f'SELECT COUNT(*) AS n FROM "{table}"').fetchone()["n"] or 0)
            dates = [str(r[0]) for r in conn.execute(
                "SELECT DISTINCT run_date FROM collection_stat "
                "WHERE run_date IS NOT NULL ORDER BY run_date DESC LIMIT ?", (days,))]
            if dates:
                marks = ",".join("?" for _ in dates)
                for row in conn.execute(
                        f"SELECT run_date, category, code FROM collection_stat "
                        f"WHERE run_date IN ({marks})", dates):
                    cat = CAT_KEYS.get(str(row["category"]))
                    if not cat:
                        continue
                    d = str(row["run_date"])
                    day_sets.setdefault(d, defaultdict(set))[(cat, "all")].add(str(row["code"]))
                    sub_group = group_of.get((str(row["category"]), str(row["code"])))
                    if sub_group is not None:
                        day_sets[d][(cat, "sub")].add((sub_group, str(row["code"])))

    as_of = dates[0] if dates else today

    def _actual_sets(day: str, cat: str):
        all_codes = day_sets.get(day, {}).get((cat, "all"), set())
        sub_codes = day_sets.get(day, {}).get((cat, "sub"), set())
        return all_codes, {g for g, _ in sub_codes}

    categories: list[dict] = []
    for cat in ("macro", "etf", "index", "trade"):
        all_codes, sub_done = _actual_sets(as_of, cat)
        subs = []
        for key, exp in expected[cat].items():
            subs.append({
                "key": str(key),
                "name": sub_names[cat].get(key, str(key)),
                "rows": int(asset_rows[cat].get(key, 0)),
                "actual": 1 if (key in sub_done and exp) else 0,
                "expected": int(exp),
            })
        # 观测表里出现但不在配置/目录中的口径，归入「其他」，保证资产分布总量守恒
        extra = set(asset_rows[cat]) - set(expected[cat])
        if extra:
            subs.append({
                "key": "其他", "name": "其他",
                "rows": int(sum(asset_rows[cat].get(k, 0) for k in extra)),
                "actual": 0, "expected": 0,
            })
        subs.sort(key=lambda x: (-x["expected"], x["name"]))
        categories.append({
            "key": cat,
            "name": CAT_NAMES[cat],
            "rows": int(sum(asset_rows[cat].values())),
            "actual": int(len(all_codes)),
            "expected": int(sum(exp for exp in expected[cat].values())),
            # 「其他」仅为存量守恒分组、没有应收任务，不参与完成度分母
            "sub_done": int(len([s for s in subs if s["actual"] and s["expected"] > 0])),
            "sub_total": int(len([s for s in subs if s["expected"] > 0])),
            "subs": subs,
        })

    daily = []
    for d in dates:
        per = {}
        for cat in ("macro", "etf", "index", "trade"):
            all_codes, sub_done = _actual_sets(d, cat)
            per[cat] = {
                "actual": int(len(all_codes)),
                "expected": int(sum(exp for exp in expected[cat].values())),
                "subs": [
                    {"name": sub_names[cat].get(s["key"], s["key"]),
                     "actual": 1 if s["key"] in sub_done else 0,
                     "expected": int(s["expected"])}
                    for s in next(c["subs"] for c in categories if c["key"] == cat)
                ],
            }
        daily.append({"date": d, "categories": per})

    return {
        "as_of": as_of,
        "today": today,
        "days": days,
        "categories": categories,
        "daily": daily,
        "recent_tasks": recent_tasks or [],
    }


# ---------------- 总览「股指期货近一周净持仓走势 + 主要指数估值」----------------
# 近一周股指期货卡片固定展示的 4 个品种（顺序与前端 legend 一致）。
OVERVIEW_FUTURES_DEFS = (
    ("IF", "IF 沪深300"),
    ("IH", "IH 上证50"),
    ("IC", "IC 中证500"),
    ("IM", "IM 中证1000"),
)
OVERVIEW_FUTURES_DAYS = 5

# 主要指数估值：一行一个指数，同时给出 PE / PB / ROE 与（全A/沪深300/中证红利）风险溢价率。
# 元组字段：(key, 展示名, 指数代码, 风险溢价序列, PE 序列, PB 序列, ROE 内码, 是否重要指数)。
# ROE 内码对应 trade_index_roe_raw.index_code（万得全A 不采 ROE，为 None）。
OVERVIEW_VALUATION_DEFS = (
    ("sh", "上证指数", "000001.SH", None, "pe_sh", "pb_sh", "sh", False),
    ("hs300", "沪深300", "000300.SH", "hs300_fed", "pe_hs300", "pb_hs300", "hs300", False),
    ("kc50", "科创50", "000688.SH", None, "pe_kc50", "pb_kc50", "kc50", True),
    ("cyb", "创业板指", "399006.SZ", None, "pe_cyb", "pb_cyb", "cyb", True),
    ("kczz", "科创综指", "000680.SH", None, "pe_kczz", "pb_kczz", "kczz", False),
    ("csi500", "中证500", "000905.SH", None, "pe_csi500", "pb_csi500", "zz500", False),
    ("csi1000", "中证1000", "000852.SH", None, "pe_csi1000", "pb_csi1000", "zz1000", False),
    ("csi2000", "中证2000", "932000.CSI", None, "pe_csi2000", "pb_csi2000", "zz2000", False),
    ("csi_dividend", "中证红利", "000922.CSI", "csi_dividend_fed", "pe_zzhl", "pb_zzhl", "zzhl", False),
    ("ndx", "纳斯达克100", "NDX.GI", None, "pe_ndx", "pb_ndx", "ndx", True),
    ("spx", "标普500", "SPX.GI", None, "pe_spx", "pb_spx", "spx", True),
    ("all_a", "全A", "881001.WI", "wind_a_fed", "pe_wind_a", "pb_wind_a", None, False),
)
# 重要指数（前端整行淡蓝填充 + 亮蓝字体 + ★ 星标，区别其它行）
OVERVIEW_VALUATION_IMPORTANT_KEYS = frozenset({"kc50", "cyb", "ndx", "spx"})
_METRIC_LABELS = {"risk_premium": "风险溢价率", "pe": "PE", "pb": "PB", "roe": "ROE"}
_METRIC_UNITS = {"risk_premium": "%", "pe": "倍", "pb": "倍", "roe": "%"}


def _to_float(value) -> float | None:
    """宽松转 float：None / 空串 / NaN / inf 统一返回 None。"""
    if value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _build_overview_futures(df) -> dict:
    """近一周 4 品种股指期货净持仓 + 基差走势。

    口径：最新交易日各品种持仓量（多+空）最大的合约为「当前主力」，
    固定该合约回溯近 5 个交易日，避免当月合约交割换月导致净持仓跳变。
    净持仓 / 多单 / 空单单位万手，基差单位点（正值为贴水）。
    """
    summary = {
        "from": "", "to": "", "days": 0,
        "total_net": 0.0, "week_change": 0.0,
        "max_short": {"code": "", "name": "", "value": None},
        "basis_avg": 0.0,
    }
    empty = {"dates": [], "varieties": [], "summary": summary}
    if df is None or getattr(df, "empty", True):
        return empty
    if not {"trade_date", "variety", "contract"}.issubset(df.columns):
        return empty
    work = df.copy()
    work["trade_date"] = work["trade_date"].astype(str).str[:10]
    work["variety"] = work["variety"].astype(str).str.upper().str.strip()
    work["contract"] = work["contract"].astype(str).str.upper().str.strip()
    for col in ("long_oi", "short_oi", "net_position", "basis"):
        if col in work.columns:
            work[col] = pd.to_numeric(work[col], errors="coerce")
    work = work[work["trade_date"].str.len() >= 10]
    if work.empty:
        return empty
    dates = sorted(work["trade_date"].unique())[-OVERVIEW_FUTURES_DAYS:]
    latest = dates[-1]
    varieties: list[dict] = []
    latest_nets: list[tuple[str, str, float]] = []
    latest_basis: list[float] = []
    for code, name in OVERVIEW_FUTURES_DEFS:
        sub = work[work["variety"] == code]
        if sub.empty:
            varieties.append({
                "code": code, "name": name, "contract": "",
                "net": [None] * len(dates), "long": [None] * len(dates),
                "short": [None] * len(dates), "basis": [None] * len(dates),
            })
            continue
        day_rows = sub[sub["trade_date"] == latest]
        if day_rows.empty:
            day_rows = sub[sub["trade_date"] == sub["trade_date"].max()]
        if "long_oi" in day_rows.columns and "short_oi" in day_rows.columns:
            day_rows = day_rows.assign(
                _oi=day_rows["long_oi"].fillna(0) + day_rows["short_oi"].fillna(0))
            day_rows = day_rows.sort_values(["_oi", "contract"])
        contract = str(day_rows.iloc[-1]["contract"])
        fixed = sub[sub["contract"] == contract].drop_duplicates("trade_date", keep="last")
        by_date = {str(r["trade_date"]): r for _, r in fixed.iterrows()}

        def series_of(col: str, scale: float = 1.0) -> list[float | None]:
            out: list[float | None] = []
            for day in dates:
                row = by_date.get(day)
                val = _to_float(row.get(col)) if row is not None else None
                out.append(round(val / scale, 2) if val is not None else None)
            return out

        long_vals = series_of("long_oi", 1e4)
        short_vals = series_of("short_oi", 1e4)
        net_vals: list[float | None] = []
        for day in dates:
            row = by_date.get(day)
            val = _to_float(row.get("net_position")) if row is not None else None
            net_vals.append(round(val / 1e4, 2) if val is not None else None)
        basis_vals = series_of("basis")
        varieties.append({
            "code": code, "name": name, "contract": contract,
            "net": net_vals, "long": long_vals, "short": short_vals, "basis": basis_vals,
        })
        if net_vals[-1] is not None:
            latest_nets.append((code, name, net_vals[-1]))
        if basis_vals[-1] is not None:
            latest_basis.append(basis_vals[-1])

    summary["from"], summary["to"] = dates[0], latest
    summary["days"] = len(dates)
    if latest_nets:
        summary["total_net"] = round(sum(v for _, _, v in latest_nets), 2)
        worst = min(latest_nets, key=lambda x: x[2])
        summary["max_short"] = {"code": worst[0], "name": worst[1], "value": worst[2]}
    pairs = [(v["net"][0], v["net"][-1]) for v in varieties
             if v["net"] and v["net"][0] is not None and v["net"][-1] is not None]
    if pairs:
        summary["week_change"] = round(sum(b for _, b in pairs) - sum(a for a, _ in pairs), 2)
    if latest_basis:
        summary["basis_avg"] = round(sum(latest_basis) / len(latest_basis), 2)
    return {"dates": dates, "varieties": varieties, "summary": summary}


def _latest_by_series(df, codes: list[str]) -> dict[str, dict]:
    """长表按 series_code 取最新交易日一行（日期升序取末尾，兼容同日重复）。"""
    out: dict[str, dict] = {}
    if df is None or getattr(df, "empty", True):
        return out
    if not {"series_code", "trade_date"}.issubset(df.columns):
        return out
    work = df.copy()
    work["series_code"] = work["series_code"].astype(str)
    work["trade_date"] = work["trade_date"].astype(str).str[:10]
    sub = work[work["series_code"].isin(codes)].sort_values("trade_date")
    for code, grp in sub.groupby("series_code"):
        out[str(code)] = grp.iloc[-1].to_dict()
    return out


def _recent_by_series(df, codes: list[str], count: int = 2) -> dict[str, list[dict]]:
    """长表按 series_code 取最近 count 条记录（日期升序，兼容同日重复）。"""
    out: dict[str, list[dict]] = {}
    if df is None or getattr(df, "empty", True):
        return out
    if not {"series_code", "trade_date"}.issubset(df.columns):
        return out
    work = df.copy()
    work["series_code"] = work["series_code"].astype(str)
    work["trade_date"] = work["trade_date"].astype(str).str[:10]
    sub = work[work["series_code"].isin(codes)].sort_values("trade_date")
    for code, grp in sub.groupby("series_code"):
        tail = grp.tail(max(1, int(count)))
        out[str(code)] = [row.to_dict() for _, row in tail.iterrows()]
    return out


def _build_overview_valuation(risk_df, pct_df, roe_df=None) -> dict:
    """主要指数估值（每指数一行）：PE / PB / ROE（及 3 个指数风险溢价率）+ 点位/涨幅。

    每个指标带近 5/10/3/1 年百分位（ROE 无百分位），缺少序列时该指标 value 为 None，
    前端显示「—」。保留顶层 ``value / metric / pct_*`` 字段（取首个指标）兼容旧调用。
    """
    rp_codes = [d[3] for d in OVERVIEW_VALUATION_DEFS if d[3]]
    pe_codes = [d[4] for d in OVERVIEW_VALUATION_DEFS if d[4]]
    pb_codes = [d[5] for d in OVERVIEW_VALUATION_DEFS if d[5]]
    codes = rp_codes + pe_codes + pb_codes
    recent = _recent_by_series(risk_df, codes, 2)
    latest_pct = _latest_by_series(pct_df, codes)
    roe_recent: dict[str, list[dict]] = {}
    if (roe_df is not None and not getattr(roe_df, "empty", True)
            and {"index_code", "trade_date"}.issubset(roe_df.columns)):
        work = roe_df.copy()
        work["index_code"] = work["index_code"].astype(str)
        work["trade_date"] = work["trade_date"].astype(str).str[:10]
        for code, grp in work.sort_values("trade_date").groupby("index_code"):
            roe_recent[str(code)] = [row.to_dict() for _, row in grp.tail(2).iterrows()]

    def pct_fields(series_code: str) -> dict:
        pct = latest_pct.get(series_code) or {}
        out = {}
        for window in ("5y", "10y", "3y", "1y"):
            val = _to_float(pct.get(f"pct_{window}"))
            out[f"pct_{window}"] = round(val, 2) if val is not None else None
        return out

    def metric_item(metric: str, value, series_code: str, *, with_pct: bool = True) -> dict:
        item = {
            "metric": metric, "label": _METRIC_LABELS.get(metric, metric),
            "unit": _METRIC_UNITS.get(metric, ""),
            "value": round(value, 2) if value is not None else None,
            "series_code": series_code,
        }
        if with_pct:
            item.update(pct_fields(series_code))
        return item

    items: list[dict] = []
    dates: list[str] = []
    for key, name, code, rp_code, pe_code, pb_code, roe_code, important in OVERVIEW_VALUATION_DEFS:
        day = ""
        base_rows = []
        for sc in (rp_code, pe_code, pb_code):
            if sc and recent.get(sc):
                base_rows = recent[sc]
                break
        raw = base_rows[-1] if base_rows else {}
        prev = base_rows[-2] if len(base_rows) >= 2 else {}
        day = str(raw.get("trade_date") or "")[:10]
        if day:
            dates.append(day)
        point = _to_float(raw.get("close"))
        prev_point = _to_float(prev.get("close"))
        change_pct = None
        if point is not None and prev_point not in (None, 0):
            change_pct = round((point / prev_point - 1) * 100, 2)
        metrics: list[dict] = []
        if rp_code:
            rows = recent.get(rp_code) or []
            val = _to_float(rows[-1].get("risk_premium")) if rows else None
            metrics.append(metric_item("risk_premium", val, rp_code))
        if pe_code:
            rows = recent.get(pe_code) or []
            val = _to_float(rows[-1].get("risk_premium")) if rows else None
            metrics.append(metric_item("pe", val, pe_code))
        if pb_code:
            rows = recent.get(pb_code) or []
            val = _to_float(rows[-1].get("risk_premium")) if rows else None
            metrics.append(metric_item("pb", val, pb_code))
        if roe_code:
            rows = roe_recent.get(roe_code) or []
            val = _to_float(rows[-1].get("roe_ttm")) if rows else None
            metrics.append(metric_item("roe", val, f"roe_{roe_code}", with_pct=False))
        primary = metrics[0] if metrics else {}
        rec = {
            "key": key, "name": name, "code": code,
            "important": key in OVERVIEW_VALUATION_IMPORTANT_KEYS,
            "date": day,
            "point": round(point, 2) if point is not None else None,
            "change_pct": change_pct,
            "metrics": metrics,
            # 兼容顶层字段（取首个指标：风险溢价率优先，否则 PE）
            "series_code": primary.get("series_code", ""),
            "metric": primary.get("metric", ""),
            "metric_label": primary.get("label", ""),
            "unit": primary.get("unit", ""),
            "value": primary.get("value"),
            "pct_5y": primary.get("pct_5y"), "pct_10y": primary.get("pct_10y"),
            "pct_3y": primary.get("pct_3y"), "pct_1y": primary.get("pct_1y"),
        }
        items.append(rec)
    return {"as_of": max(dates) if dates else "", "items": items}


# 总览「近一周 10 年期中美国债收益率」：只展示中债 / 美债两条收益率曲线，
# 各自独立纵轴，不计算中美利差（用户确认口径）。
OVERVIEW_BOND_SERIES = (
    ("cn", "中国 10 年期国债收益率", "cn_10y"),
    ("us", "美国 10 年期国债收益率", "us_10y"),
)
OVERVIEW_BONDS_DAYS = 5


def _build_overview_bonds(df) -> dict:
    """近一周中 / 美 10 年期国债收益率（最后 5 个有数据的交易日）。

    返回逐日序列与窗口首末值 / 周变动（bp）/ 高低点；周变动 = (末值 − 首值) × 100，
    1bp = 0.01 个百分点。按用户确认不计算中美利差，前端也不展示利差。
    """
    columns = ("trade_date", "cn_10y", "us_10y")
    empty_series: list[dict] = [
        {"key": key, "name": name, "series_code": code,
         "values": [], "latest": None, "first": None,
         "change_bp": None, "high": None, "low": None}
        for key, name, code in OVERVIEW_BOND_SERIES
    ]
    empty = {"from": "", "to": "", "days": 0, "dates": [], "series": empty_series}
    if df is None or getattr(df, "empty", True):
        return empty
    if "trade_date" not in df.columns or not any(c in df.columns for c in columns[1:]):
        return empty
    work = df.copy()
    work["trade_date"] = work["trade_date"].astype(str).str[:10]
    for code in columns[1:]:
        work[code] = (pd.to_numeric(work[code], errors="coerce")
                      if code in work.columns else math.nan)
    work = work[work["trade_date"].str.len() >= 10]
    if work.empty:
        return empty
    work = work.sort_values("trade_date").drop_duplicates("trade_date", keep="last")
    work = work[work[list(columns[1:])].notna().any(axis=1)]
    if work.empty:
        return empty
    work = work.tail(OVERVIEW_BONDS_DAYS)
    dates = [str(d) for d in work["trade_date"]]
    series: list[dict] = []
    for key, name, code in OVERVIEW_BOND_SERIES:
        vals = [_to_float(v) for v in work[code]]
        nums = [v for v in vals if v is not None]
        series.append({
            "key": key, "name": name, "series_code": code,
            "values": [round(v, 4) if v is not None else None for v in vals],
            "latest": round(nums[-1], 4) if nums else None,
            "first": round(nums[0], 4) if nums else None,
            "change_bp": round((nums[-1] - nums[0]) * 100, 1) if len(nums) >= 2 else None,
            "high": round(max(nums), 4) if nums else None,
            "low": round(min(nums), 4) if nums else None,
        })
    return {"from": dates[0], "to": dates[-1], "days": len(dates),
            "dates": dates, "series": series}


def build_overview_market_watch(futures_df, risk_df, pct_df, bonds_df=None,
                                roe_df=None) -> dict:
    """总览「近一周股指期货净持仓 + 主要指数估值 + 10 年期中美国债收益率」聚合。"""
    return {
        "futures": _build_overview_futures(futures_df),
        "valuation": _build_overview_valuation(risk_df, pct_df, roe_df),
        "bonds": _build_overview_bonds(bonds_df),
    }
