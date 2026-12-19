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

from collections import defaultdict
from datetime import datetime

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
_TRADE_AUX_TABLES = {"trade_index_futures_contract_raw"}
# 伴随源表写入的辅助表（不作为独立采集源，不计入交易资产分布/「其他」分组）：
# 股指期货全合约表由 index_futures 源双写，供看板当前主力单合约视图使用。
_TRADE_AUX_TABLES = {"trade_index_futures_contract_raw"}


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
