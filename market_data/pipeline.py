#!/usr/bin/env python3
"""投研大盘数据采集模块 - 命令行入口（含接口运维监控与失败重跑）。

用法（``python -m market_data.entrypoints.cli``）：
    --macro-only          # 仅采集宏观数据
    --etf-only            # 仅采集 ETF 数据
    --config my.json      # 指定配置文件
    --output-format csv   # 覆盖导出格式（csv / excel / both）
    --monitor-report      # 仅生成运维监控报告（不采集）
    --retry-failed        # 重跑最近批次的失败接口，并合并结果
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import TypedDict

import pandas as pd

import market_data.storage as storage

BASE_DIR = Path(__file__).resolve().parents[1]


class DiffSummary(TypedDict):
    """导入差异统计：计数三项 + 各列变更原因分布。"""

    新增: int
    更新: int
    未变: int
    原因: dict[str, int]

from market_data.collectors import collect_etf, collect_index, collect_macro
from market_data.collectors.trade import collect_trade
from market_data.premium_series import COLLECTED_RISK_PREMIUM_SERIES
from market_data.collectors.etf import fetch_nav, get_trade_dates
from market_data.collectors.index import INDEX_CATALOG
from market_data.collectors.macro import CODE_TO_IFACE, resolve_target_codes
from market_data.collectors.rate_limit import (
    configure as configure_rate_limit,
    configure_nav as configure_nav_rate_limit,
    configure_szse as configure_szse_rate_limit,
)
from market_data.collectors.trade_calendar import resolve_default_end
from market_data.transfer.exporter import export_results, prune_snapshots
from market_data.monitoring import Monitor, format_failure_detail

# 采集范围的兜底默认值集中取自 storage 的唯一定义；运行时实际值来自 SQLite 配置的权威源。
_ETF_DEFAULT_DAYS = storage.DEFAULT_ETF_CONFIG["default_trade_days"]
_INDEX_DEFAULT_DAYS = storage.DEFAULT_INDEX_CONFIG["lookback_days"]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("market_data")


def load_config(path: str) -> dict:
    config_path = Path(path)
    if not config_path.is_absolute():
        config_path = BASE_DIR / config_path
    with open(config_path, "r", encoding="utf-8") as handle:
        config = json.load(handle)
    if config.get("storage", {}).get("backend", "sqlite") == "sqlite":
        db_path = storage.db_path(config, BASE_DIR)
        storage.init_schema(db_path)
        # SQLite 为 ETF/指数配置权威源；config.json 保留为镜像与回滚基线
        etf_cfg = storage.get_etf_config(db_path, config.get("etf", {}))
        index_cfg = storage.get_index_config(db_path, config.get("index", {}))
        # 迁移旧版硬编码默认值：历史上 _save_listing_dates 会把 default_trade_days=20 /
        # lookback_days=365 写回 SQLite 权威源，导致「默认最近一个交易日」失效。
        # 只用单字段原子迁移，不再「读整份 → 改 → 整体回写」：后者是并发下
        # tags/codes 等真实写入被旧快照覆盖的根因（详见 storage.migrate_*_legacy_days）。
        if storage.migrate_etf_legacy_days(db_path):
            etf_cfg = storage.get_etf_config(db_path, config.get("etf", {}))
        if storage.migrate_index_legacy_days(db_path):
            index_cfg = storage.get_index_config(db_path, config.get("index", {}))
        config["etf"] = etf_cfg
        config["index"] = index_cfg
    return config


def _db_path(config: dict) -> Path | None:
    if config.get("storage", {}).get("backend", "sqlite") != "sqlite":
        return None
    return storage.db_path(config, BASE_DIR)


def _latest_csv(kind: str, config: dict) -> Path | None:
    """定位上一次导出的宏观 / ETF CSV，作为重跑合并的基准。"""
    output_cfg = config.get("output", {})
    out_dir = BASE_DIR / output_cfg.get("dir", "data")
    prefix = output_cfg.get("filename_prefix", "market_data")
    label = "宏观数据" if kind == "macro" else "ETF规模"
    candidates = sorted(out_dir.glob(f"{prefix}_{label}_*.csv"))
    return candidates[-1] if candidates else None


def _read_base(kind: str, config: dict) -> pd.DataFrame:
    """读取当前主数据：SQLite 优先，旧模式回退到最新 CSV。"""
    db_path = _db_path(config)
    if db_path:
        if kind == "macro":
            return storage.read_macro(db_path)[1]
        if kind == "etf":
            return storage.read_etf(db_path)[1]
        if kind == "index":
            return storage.read_index(db_path)[1]
    path = _latest_csv(kind, config)
    if not path:
        return pd.DataFrame()
    try:
        return pd.read_csv(path, dtype={"基金代码": str})
    except OSError as exc:
        logger.warning("读取基准 CSV 失败 %s: %s", path, exc)
        return pd.DataFrame()


def _etf_szse_fallback(config: dict, codes: list[str]) -> pd.DataFrame:
    """读取已落库深市 ETF 份额，供深交所接口失败时展示兜底。

    返回的仍然是采集原数据字段；真正写库时由 storage.upsert_etf 根据来源标记
    执行 DO NOTHING，确保这里不会反向覆盖 SQLite 中的原始记录。
    """
    targets = {str(c).strip().zfill(6) for c in (codes or []) if str(c).strip()}
    if not targets:
        return pd.DataFrame()
    base = _read_base("etf", config)
    required = {"基金代码", "基金简称", "交易市场", "交易日期", "份额(亿份)"}
    if base.empty or not required.issubset(base.columns):
        return pd.DataFrame()
    normalized = base["基金代码"].astype(str).str.strip().str.zfill(6)
    market = base["交易市场"].astype(str).str.upper()
    out = base[normalized.isin(targets) & market.eq("SZ")].copy()
    if out.empty:
        return pd.DataFrame()
    return out[["基金代码", "基金简称", "交易市场", "交易日期", "份额(亿份)"]]


def _save_listing_dates(config: dict, config_path: str = "config.json") -> None:
    """仅把 ETF 上市日期回写配置文件，保留文件当前其它字段。"""
    cfg_path = Path(config_path)
    if not cfg_path.is_absolute():
        cfg_path = BASE_DIR / cfg_path
    try:
        with open(cfg_path, "r", encoding="utf-8") as handle:
            disk = json.load(handle)
    except (OSError, json.JSONDecodeError):
        disk = config
    disk.setdefault("etf", {})["listing_dates"] = config.get("etf", {}).get("listing_dates", {})
    db_path = _db_path(config)
    if db_path:
        etf_cfg = config.get("etf", {}) or {}
        storage.save_etf_config(db_path, {
            "codes": etf_cfg.get("codes", []),
            "listing_dates": etf_cfg.get("listing_dates", {}),
            "start_date": etf_cfg.get("start_date", ""),
            "end_date": etf_cfg.get("end_date", ""),
            "default_trade_days": etf_cfg.get("default_trade_days", _ETF_DEFAULT_DAYS),
        })
    try:
        cfg_path.write_text(json.dumps(disk, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:
        logger.warning("上市日期回写配置失败：%s", exc)


def _merge_patch(main_df: pd.DataFrame, patch_df: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    """用重跑补丁的非空字段覆盖主数据同键记录；主数据中没有的键追加。"""
    if patch_df is None or patch_df.empty:
        return main_df
    if main_df is None or main_df.empty:
        return patch_df
    out = main_df.copy()
    for _, prow in patch_df.iterrows():
        mask = True
        for key in keys:
            # CSV 读回的数值键可能与补丁的字符串键类型不同，统一按字符串比较
            mask &= out[key].astype(str) == str(prow[key])
        matched = out[mask].index.tolist()
        if not matched:
            out = pd.concat([out, pd.DataFrame([prow])], ignore_index=True)
            continue
        for col in out.columns:
            if col in keys:
                continue
            val = prow.get(col)
            if val is None:
                continue
            if isinstance(val, float) and pd.isna(val):
                continue
            if isinstance(val, str) and val == "":
                continue
            out.loc[matched[0], col] = val
    return out.reset_index(drop=True)


def _values_equal(a, b) -> bool:
    """业务字段比较：空值归一、数值/字符串容差；采集时间与 run_id 不参与。"""
    def _blank(v) -> bool:
        if v is None:
            return True
        try:
            if pd.isna(v):
                return True
        except (TypeError, ValueError):
            pass
        return isinstance(v, str) and not v.strip()

    if _blank(a) and _blank(b):
        return True
    if _blank(a) or _blank(b):
        return False
    try:
        if float(a) == float(b):
            return True
    except (TypeError, ValueError):
        pass
    return str(a).strip() == str(b).strip()


def _write_change_summary(db_path, macro_df: pd.DataFrame, etf_df: pd.DataFrame,
                          index_df: pd.DataFrame | None = None) -> dict[str, DiffSummary]:
    """对比待写入数据与库中现状，统计本次新增/更新/未变及业务字段更新原因。

    只比较业务字段，不比较 collected_at / run_id：重复采集相同值不应被误报为更新。
    ETF 兜底行（沿用已落库）不参与统计，因为不会写回原数据。
    """
    if index_df is None:
        index_df = pd.DataFrame()
    storage.init_schema(db_path)
    specs = [
        ("宏观", macro_df, "macro_observation", ("指标代码", "日期"),
         {"指标名称": "name", "数值": "value", "单位": "unit",
          "同比(%)": "yoy_pct", "环比(%)": "mom_pct", "数据源": "source"},
         storage.macro_biz_key, False),
        ("ETF", etf_df, "etf_observation", ("基金代码", "交易日期"),
         {"基金简称": "name", "交易市场": "market", "份额(亿份)": "shares",
          "单位净值(元)": "nav", "规模(亿元)": "market_cap", "数据源": "source"},
         storage.etf_biz_key, True),
        ("指数", index_df, "index_observation", ("指数代码", "交易日期"),
         {"指数名称": "name", "开盘价": "open", "最高价": "high", "最低价": "low",
          "收盘价": "close", "成交量": "volume", "涨跌幅(%)": "pct_change", "数据源": "source"},
         storage.index_biz_key, True),
    ]
    out: dict[str, DiffSummary] = {}
    with storage.connect(db_path) as conn:
        for label, df, table, (ck, dk), val_map, key_fn, zfill_code in specs:
            work = df
            if zfill_code and work is not None and not work.empty and "数据源" in work.columns:
                work = work[~work["数据源"].astype(str).str.contains(storage.ETF_FALLBACK_MARK, na=False)]
            summary: DiffSummary = {"新增": 0, "更新": 0, "未变": 0, "原因": {}}
            if work is not None and not work.empty:
                cols = ["biz_key"] + list(val_map.values())
                existing = {r["biz_key"]: r for r in conn.execute(
                    f"SELECT {', '.join(cols)} FROM {table}"
                )}
                reasons: dict[str, int] = {}
                for _, row in work.iterrows():
                    code = str(row.get(ck, "")).strip()
                    if zfill_code:
                        code = code.zfill(6)
                    key = key_fn(code, str(row.get(dk, "")))
                    old = existing.get(key)
                    if old is None:
                        summary["新增"] += 1
                        continue
                    changed = [cn for cn, dbcol in val_map.items()
                               if not _values_equal(row.get(cn), old[dbcol])]
                    if changed:
                        summary["更新"] += 1
                        for cn in changed:
                            reasons[cn] = reasons.get(cn, 0) + 1
                    else:
                        summary["未变"] += 1
                summary["原因"] = dict(sorted(reasons.items(), key=lambda kv: -kv[1]))
            out[label] = summary
    return out


def _apply_rate_limit(fetch_cfg: dict) -> None:
    """按配置启用请求节流（最小间隔 + 抖动），默认关闭以兼容测试。

    深交所有独立节流器：未单独配置时沿用全局值；生产配置给出更长间隔，
    专门降低 fund.szse.cn 的断连概率。
    """
    configure_rate_limit(
        min_interval=fetch_cfg.get("min_interval_sec", 0.0),
        jitter=fetch_cfg.get("jitter_sec", 0.0),
    )
    configure_szse_rate_limit(
        min_interval=fetch_cfg.get("szse_min_interval_sec", fetch_cfg.get("min_interval_sec", 0.0)),
        jitter=fetch_cfg.get("szse_jitter_sec", fetch_cfg.get("jitter_sec", 0.0)),
    )
    # 天天基金净值：独立节流器 + 并发上限。改造前 34 只走通用 1.2s 串行 ≈ 50s；
    # 现在 4 并发 / 0.35s 间隔 ≈ 2.9 次/秒，约 12s，且连续失败会自动冷却降速。
    configure_nav_rate_limit(
        min_interval=fetch_cfg.get("nav_min_interval_sec", 0.35),
        jitter=fetch_cfg.get("nav_jitter_sec", 0.2),
        concurrency=int(fetch_cfg.get("nav_concurrency", 4) or 4),
    )


def _collect(config: dict, monitor: Monitor, *, macro_only=False, etf_only=False,
             index_only=False, start_date=None, end_date=None,
             macro_current_month: bool = False) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """执行一次完整采集，返回 (宏观_df, ETF_df, 指数_df)。

    start_date / end_date 为全量采集的日期范围覆盖值；宏观/指数留空时回退到
    各类别配置默认值，ETF 留空时始终按最近已结束交易日，不读取配置里的 start/end。

    macro_current_month=True 时宏观按「滚动窗口」采集：end=当月 YYYY-MM，
    start=往前 lookback 个月（取自 scheduler.macro_lookback_months，默认 2），
    忽略 config 区间与 start_date/end_date。宏观月度数据多在次月发布，
    故窗口覆盖最近 2~3 期，避免定时调度漏采刚发布的上月数据；按业务键幂等
    upsert，重复采集不产生冗余。ETF/指数不受此参数影响。
    """
    macro_df = pd.DataFrame()
    etf_df = pd.DataFrame()
    index_df = pd.DataFrame()
    fetch_cfg = config.get("fetch", {})
    _apply_rate_limit(fetch_cfg)
    retries = fetch_cfg.get("retry", 3)
    retry_interval = fetch_cfg.get("retry_interval_sec", 2)
    timeout = fetch_cfg.get("timeout_sec", 15)

    if not etf_only and not index_only:
        macro_cfg = config.get("macro", {})
        if macro_current_month:
            # 定时调度：宏观按滚动窗口采集最近 N+1 期（默认当前月 + 前 2 月），
            # 忽略 config 区间与外部 start/end。月度数据多在次月发布，只采当月
            # 会漏掉刚发布的上月数据；窗口回溯可覆盖新发布月份，幂等 upsert 不重复。
            macro_month = datetime.now().strftime("%Y-%m")
            lookback = int(config.get("scheduler", {}).get("macro_lookback_months", 2) or 0)
            lookback = max(0, min(lookback, 12))
            y, mo = (int(x) for x in macro_month.split("-"))
            total = y * 12 + (mo - 1) - lookback
            macro_start = f"{total // 12:04d}-{total % 12 + 1:02d}"
            macro_end = macro_month
        else:
            # 宏观为月度数据，"最近一期"=当前月份；无显式日期且配置留空时动态取当月，
            # 避免 config.json 里写死的月份随时间过期。
            macro_start = start_date or macro_cfg.get("start_date") or datetime.now().strftime("%Y-%m")
            macro_end = end_date or macro_cfg.get("end_date")
        # 指标数从目录动态取，避免 CATALOG 增减后日志与实际采集范围不符。
        logger.info("[宏观] 开始采集：区间 %s ~ %s（%d 项指标 / %d 个接口）%s",
                    macro_start, macro_end or "当前",
                    len(CODE_TO_IFACE), len(set(CODE_TO_IFACE.values())),
                    "（定时调度·滚动窗口）" if macro_current_month else "")
        macro_df = collect_macro(
            start_date=macro_start,
            end_date=macro_end,
            monitor=monitor,
            retries=retries,
            retry_interval=retry_interval,
        )
        logger.info("[宏观] 采集完成：%d 行", len(macro_df))

    if not macro_only and not index_only:
        etf_cfg = config.get("etf", {})
        codes = etf_cfg.get("codes", [])
        if not codes:
            logger.warning("[ETF] 配置中未填写 ETF 代码（etf.codes），将不采集 ETF 数据")
        else:
            # ETF 默认始终锚定最近已结束交易日；持久化 start_date/end_date 不参与默认采集。
            # 仅全量采集入参显式传入的日期范围生效（精确采集另有入口）。
            etf_start = start_date or None
            etf_end = end_date or None
            # 配置来自 JSON，静态类型为 object，int() 是运行期转换
            etf_days = int(etf_cfg.get("default_trade_days", _ETF_DEFAULT_DAYS) or _ETF_DEFAULT_DAYS)  # type: ignore[arg-type]
            logger.info("[ETF] 开始采集：%d 只标的 | 日期 %s ~ %s | 默认交易日数=%d | 重试=%d 次",
                        len(codes), etf_start or f"默认（最近{etf_days}个交易日）", etf_end or "默认（最近已结束交易日）",
                        etf_days, retries)
            listing_dates = etf_cfg.get("listing_dates", {}) or {}
            etf_df = collect_etf(
                codes=codes,
                start_date=etf_start,
                end_date=etf_end,
                default_trade_days=etf_days,
                retries=retries,
                retry_interval=retry_interval,
                szse_retries=fetch_cfg.get("szse_retry"),
                szse_retry_interval=fetch_cfg.get("szse_retry_interval_sec"),
                timeout=timeout,
                monitor=monitor,
                listing_dates=listing_dates,
                szse_fallback=_etf_szse_fallback(config, codes),
            )
            # 回写新解析的上市日期到配置，避免每次重新请求档案页
            etf_cfg["listing_dates"] = listing_dates
            _save_listing_dates(config)
            logger.info("[ETF] 采集完成：%d 行（覆盖 %d 只标的）",
                        len(etf_df), etf_df["基金代码"].nunique() if not etf_df.empty else 0)

    if not macro_only and not etf_only:
        index_cfg = config.get("index", {})
        index_codes = index_cfg.get("codes", [])
        if not index_codes:
            logger.warning("[指数] 配置中未填写指数代码（index.codes），将不采集指数数据")
        else:
            # 指数默认锚定最近一个已结束交易日；持久化 start_date/end_date 不参与默认采集。
            # 仅显式传入的日期范围生效（精确采集另有入口）。
            idx_start = start_date or None
            idx_end = end_date or None
            logger.info("[指数] 开始采集：%d 个标的 | 日期 %s ~ %s | 回看天数=%d",
                        len(index_codes), idx_start or "默认（最近1个交易日）",
                        idx_end or "默认（最近已结束交易日）",
                        index_cfg.get("lookback_days", _INDEX_DEFAULT_DAYS))
            index_df = collect_index(
                codes=index_codes,
                start_date=idx_start,
                end_date=idx_end,
                lookback_days=index_cfg.get("lookback_days", _INDEX_DEFAULT_DAYS),
                retries=retries,
                retry_interval=retry_interval,
                monitor=monitor,
                names=index_cfg.get("names") or {},
            )
            logger.info("[指数] 采集完成：%d 行（覆盖 %d 个标的）",
                        len(index_df), index_df["指数代码"].nunique() if not index_df.empty else 0)
    return macro_df, etf_df, index_df


def _collect_stat_records(monitor: Monitor, macro_df: pd.DataFrame,
                          etf_df: pd.DataFrame, index_df: pd.DataFrame) -> list[dict]:
    """按类别 + 细分口径汇总本次采集的入库行数，供监控看板统计。"""
    specs = [
        ("宏观", macro_df, "指标代码", "指标名称"),
        ("ETF", etf_df, "基金代码", "基金简称"),
        ("指数", index_df, "指数代码", "指数名称"),
    ]
    records: list[dict] = []
    for category, df, code_col, name_col in specs:
        if df is None or df.empty or code_col not in df.columns:
            continue
        # 深交所失败兜底行只用于展示，不是本次采集结果，不能进入采集量统计。
        if category == "ETF" and "数据源" in df.columns:
            df = df[~df["数据源"].astype(str).str.contains("沿用已落库", na=False)]
            if df.empty:
                continue
        grouped = df.groupby(code_col, dropna=False)
        for code, group in grouped:
            code = str(code)
            names = group[name_col].dropna().unique().tolist() if name_col in group.columns else []
            records.append({
                "run_id": monitor.run_id,
                "run_type": monitor.run_type,
                "run_date": monitor.run_date,
                "category": category,
                "code": code,
                "name": names[0] if names else "",
                "rows": int(len(group)),
                "collected_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            })
    return records


def collect_trade_raw(config: dict, monitor: Monitor, *, start_date=None, end_date=None,
                      sources: list[str] | None = None,
                      risk_premium_codes: list[str] | None = None) -> dict[str, pd.DataFrame]:
    """采集交易原始数据（只落库、不计算）。返回八类原始源 DataFrame。

    默认不读取持久化的 trade.start_date/end_date，始终按最近已结束交易日采集；
    精确采集表单临时传入的日期仍然最高优先。
    risk_premium_codes：权益溢价与指数估值 来源可选子集（20 项指标代码），
    省略/为空=该来源全部 15 个采集序列；仅对 risk_premium 来源生效。
    """
    fetch_cfg = config.get("fetch", {})
    trade_cfg = config.get("trade", {})
    raw = collect_trade(
        sources=sources or trade_cfg.get("sources") or None,
        start_date=start_date or None,
        end_date=end_date or None,
        monitor=monitor,
        retries=fetch_cfg.get("retry", 3),
        retry_interval=fetch_cfg.get("retry_interval_sec", 2),
        db_path=_db_path(config),
        risk_premium_codes=risk_premium_codes,
    )
    return raw


def _finish_trade(monitor: Monitor, raw: dict[str, pd.DataFrame], config: dict,
                  risk_premium_codes: list[str] | None = None) -> dict[str, int]:
    """把交易原始数据写入各交易原始表（幂等 upsert），并记录采集统计。返回各表写入行数。"""
    db_path = _db_path(config)
    if not db_path:
        logger.warning("[交易] 交易原始表需 SQLite 存储，文件模式跳过")
        return {}
    monitor.db_path = db_path
    monitor.save()
    written = {
        "exchange": storage.upsert_trade_exchange(db_path, raw.get("exchange"), monitor.run_id),
        "margin": storage.upsert_trade_margin(db_path, raw.get("margin"), monitor.run_id),
        "snapshot": storage.upsert_trade_snapshot(db_path, raw.get("snapshot"), monitor.run_id),
        "breadth": storage.upsert_trade_breadth(db_path, raw.get("breadth"), monitor.run_id),
        "congestion": storage.upsert_trade_congestion(db_path, raw.get("congestion"), monitor.run_id),
        "risk_premium": storage.upsert_trade_risk_premium(db_path, raw.get("risk_premium"), monitor.run_id),
        "bond_yield": storage.upsert_trade_bond_yield(db_path, raw.get("bond_yield"), monitor.run_id),
        "index_futures": storage.upsert_trade_index_futures(
            db_path, raw.get("index_futures"), monitor.run_id),
        "index_futures_contracts": storage.upsert_trade_index_futures_contracts(
            db_path, getattr(raw.get("index_futures"), "attrs", {}).get("contract_rows"),
            monitor.run_id),
        "index_roe": storage.upsert_trade_index_roe(
            db_path, raw.get("index_roe"), monitor.run_id),
        "high_low": storage.upsert_trade_high_low(
            db_path, raw.get("high_low"), monitor.run_id),
        "ma_stats": storage.upsert_trade_ma_statistics(
            db_path, raw.get("ma_stats"), monitor.run_id),
        "hs300_dd": storage.upsert_trade_hs300_drawdown(
            db_path, raw.get("hs300_dd"), monitor.run_id),
        "fear_greed": storage.upsert_trade_fear_greed(
            db_path, raw.get("fear_greed"), monitor.run_id),
    }
    hl_note = str(getattr(raw.get("high_low"), "attrs", {}).get("notes") or "")
    if hl_note:
        logger.warning("[交易] 20/60/120日新高新低采集说明：%s", hl_note)
    ma_note = str(getattr(raw.get("ma_stats"), "attrs", {}).get("notes") or "")
    if ma_note:
        logger.warning("[交易] 5/20/60日均线统计采集说明：%s", ma_note)
    dd_note = str(getattr(raw.get("hs300_dd"), "attrs", {}).get("notes") or "")
    if dd_note:
        logger.warning("[交易] 沪深300回撤超50%%占比采集说明：%s", dd_note)
    # 采集统计：交易按原始源类别细分。
    # 完成度口径 = 当日接口是否成功执行，而非是否有新行：两融/快照等源在回溯日
    # 数据已存在时返回 0 行（幂等未新增），但接口执行成功，仍应计入"已采集"，
    # 否则周末总览会因为"成功但 0 行"误报未完成。
    # 权益溢价与指数估值：全量/定时要求全部 15 个采集序列成功；精确采集按本次所选
    # 采集序列（risk_premium_codes 去掉派生项 csi_dividend）判定完成度。
    selected_rp = (tuple(spec["code"] for spec in COLLECTED_RISK_PREMIUM_SERIES)
                   if risk_premium_codes is None else
                   tuple(c for c in risk_premium_codes
                         if c in {spec["code"] for spec in COLLECTED_RISK_PREMIUM_SERIES}))
    source_iface = {
        "exchange": ("trade.sse_deal_daily", "trade.szse_summary"),
        "margin": ("trade.margin_account",),
        "snapshot": ("trade.stock_snapshot",),
        "breadth": ("trade.market_breadth",),
        "congestion": ("trade.congestion",),
        "risk_premium": tuple(f"trade.risk_premium.{code}" for code in selected_rp),
        "bond_yield": ("trade.bond_yield",),
        # 四品种各记一条成功；完成度要求 4 个全部成功（见下方 all_required）
        "index_futures": tuple(f"trade.index_futures.{h}" for h in ("IF", "IH", "IC", "IM")),
        "index_roe": tuple(f"trade.index_roe.{c}" for c in
                           ("sh", "hs300", "kc50", "cyb", "zzhl", "zz500")),
        "high_low": ("trade.high_low",),
        "ma_stats": ("trade.ma_stats",),
        "hs300_dd": ("trade.hs300_dd",),
        "fear_greed": ("trade.fear_greed",),
    }
    succeeded = {(r.get("interface_key") or "") for r in getattr(monitor, "records", [])
                 if r.get("status") == "success"}
    # 股指期货 4 品种、权益溢价/中证红利 6 采集序列均为独立请求：任一失败则该源不算「已采集」，避免总览误报完成
    all_required = {"index_futures", "risk_premium"}
    stat_records = []
    for source in raw:  # raw 的键即本次实际采集的源（由 sources 配置决定）
        df = raw.get(source)
        if df is None:
            continue
        # 该源任一接口成功即视为已采集；若监控无记录（极端兼容）则按有数据兜底；
        # all_required 里的源要求全部接口成功。权益溢价只选派生项时无可采集序列，
        # 不写采集统计（派生行由任务单独重算）。
        iface_keys = source_iface.get(source, ())
        if source == "risk_premium" and not iface_keys:
            continue
        if iface_keys:
            ok = (all(k in succeeded for k in iface_keys) if source in all_required
                  else any(k in succeeded for k in iface_keys))
        else:
            ok = not df.empty
        if not ok:
            continue
        stat_records.append({
            "run_id": monitor.run_id, "run_type": monitor.run_type,
            "run_date": monitor.run_date, "category": "交易",
            "code": source, "name": source, "rows": int(len(df)),
            "collected_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        })
    storage.append_collection_stats(db_path, stat_records)
    logger.info("[交易] 原始落库完成：交易所 %d / 两融 %d / 快照 %d / 涨跌家数 %d / 成交集中度 %d / 风险溢价 %d / 国债 %d / 股指期货主力 %d 行 / 股指期货全合约 %d 行 / 指数ROE %d / 新高新低 %d / 均线统计 %d / 沪深300回撤占比 %d / 恐贪指数 %d（业务键幂等）",
                written["exchange"], written["margin"], written["snapshot"],
                written["breadth"], written["congestion"], written["risk_premium"],
                written["bond_yield"], written["index_futures"],
                written["index_futures_contracts"], written["index_roe"], written["high_low"],
                written["ma_stats"], written["hs300_dd"], written["fear_greed"])
    return written


def _finish(monitor: Monitor, macro_df: pd.DataFrame, etf_df: pd.DataFrame,
            config: dict, run_ts: str, index_df: pd.DataFrame | None = None) -> list[str]:
    """写入 SQLite 主存储；按配置决定是否自动生成文件快照。"""
    if index_df is None:
        index_df = pd.DataFrame()
    db_path = _db_path(config)
    if db_path:
        monitor.db_path = db_path
        logger.info("  [入库] 步骤 a 保存接口监控记录：%d 条", len(monitor.records))
        monitor.save()
        etf_fallback_rows = (
            int(etf_df["数据源"].astype(str).str.contains("沿用已落库", na=False).sum())
            if not etf_df.empty and "数据源" in etf_df.columns else 0
        )
        changes = _write_change_summary(db_path, macro_df, etf_df, index_df)

        def _reason(s: DiffSummary) -> str:
            return "，".join(f"{k} {v} 行" for k, v in (s["原因"] or {}).items()) or "无业务字段变化"

        logger.info("  [入库] 步骤 b 写入业务表：宏观 新增%d/更新%d/未变%d；ETF 新增%d/更新%d/未变%d；指数 新增%d/更新%d/未变%d（业务键幂等；ETF 兜底 %d 行不写回）",
                    changes["宏观"]["新增"], changes["宏观"]["更新"], changes["宏观"]["未变"],
                    changes["ETF"]["新增"], changes["ETF"]["更新"], changes["ETF"]["未变"],
                    changes["指数"]["新增"], changes["指数"]["更新"], changes["指数"]["未变"],
                    etf_fallback_rows)
        storage.upsert_macro(db_path, macro_df, run_ts)
        storage.upsert_etf(db_path, etf_df, run_ts)
        storage.upsert_index(db_path, index_df, run_ts)
        stat_records = _collect_stat_records(monitor, macro_df, etf_df, index_df)
        written = storage.append_collection_stats(db_path, stat_records)
        logger.info("  [入库] 步骤 c 采集量统计：%d 条（类别/标的细分口径）", written)
        failed = sum(1 for r in monitor.records if r["status"] == "failed")
        parts = []
        for label in ("宏观", "ETF", "指数"):
            s = changes[label]
            part = f"{label} 新增{s['新增']}/更新{s['更新']}/未变{s['未变']}"
            if s["更新"]:
                part += f"（更新原因：{_reason(s)}）"
            parts.append(part)
        logger.info("SQLite 本次变更：%s；接口调用 %d 次，失败 %d 次",
                    "；".join(parts), len(monitor.records), failed)
        files: list[str] = []
        if config.get("storage", {}).get("auto_export_on_collect", False):
            files = export_results(macro_df, etf_df, BASE_DIR, config, run_ts,
                                   monitor_records=monitor.records)
            out_root = BASE_DIR / config.get("output", {}).get("dir", "data")
            files.append(str(monitor.export_report(BASE_DIR, run_ts, output_dir=out_root)))
            prune_snapshots(BASE_DIR, config)
        for file_path in files:
            logger.info("  - %s", file_path)
        return files

    # 旧文件模式（仅回滚用）
    monitor.save()
    files = export_results(macro_df, etf_df, BASE_DIR, config, run_ts,
                           monitor_records=monitor.records)
    out_root = BASE_DIR / config.get("output", {}).get("dir", "data")
    report = monitor.export_report(BASE_DIR, run_ts, output_dir=out_root)
    files.append(str(report))
    prune_snapshots(BASE_DIR, config)
    failed = sum(1 for r in monitor.records if r["status"] == "failed")
    logger.info("接口监控：%d 次调用，%d 次失败，报告=%s", len(monitor.records), failed, report)
    return files


def _index_retry_codes(tasks: list[dict]) -> set[str]:
    """从失败任务解析需要重跑的指数代码（不沿用失败记录里的旧区间）。

    失败记录可能来自精确采集/历史区间（如 start=2025-01-01~2026-12-16）；重跑统一
    锚定最近一个已结束交易日，由调用方显式传入。指数任务 interface_key 除普通
    ``index.<symbol>`` 外，还覆盖目录声明的 ``iface_key``（美元指数 ``index.UDI``、
    COMEX 黄金 ``futures.GC``）；优先用失败参数里的 ``code``，旧记录缺失时再按
    interface_key 反查目录/解析 symbol。
    """
    iface_to_code: dict[str, str] = {}
    symbol_to_code: dict[str, str] = {}
    for catalog_code, meta in INDEX_CATALOG.items():
        iface_to_code[str(meta.get("iface_key") or f"index.{meta['symbol']}")] = catalog_code
        symbol_to_code[str(meta["symbol"])] = catalog_code

    codes: set[str] = set()
    for task in tasks:
        key = str(task.get("interface_key") or "")
        if task.get("category") != "指数" and not key.startswith(("index.", "futures.")):
            continue
        params = task.get("params")
        params = params if isinstance(params, dict) else {}
        code: str | None = None
        raw_code = str(params.get("code") or "").strip()
        if raw_code:
            code = raw_code.zfill(6) if raw_code.isdigit() and len(raw_code) <= 6 else raw_code
        if code is None:
            code = iface_to_code.get(key)
        if code is None and key.startswith("index."):
            token = key.split(".", 1)[1]
            if token in symbol_to_code:
                code = symbol_to_code[token]
            elif token.isdigit():
                code = token.zfill(6)
            elif token[:2].lower() in ("sh", "sz") and token[2:].isdigit():
                # 目录外新增的指数（如 sz399330 深证100）：接口 key 带交易所前缀
                code = token[2:].zfill(6)
        if code is not None:
            codes.add(code)
    return codes


def _retry_failed(config: dict, monitor_cfg: dict,
                  tasks: list[dict] | None = None) -> int:
    """重跑失败接口，合并到最新数据并导出。

    tasks 为 None 时重跑最近批次的全部失败接口；传入任务列表时只重跑这些任务，
    供监控看板「失败明细」按条重跑使用。
    """
    history_path = BASE_DIR / monitor_cfg.get("history_file", "data/monitor/interface_runs.jsonl")
    db_path = _db_path(config)
    if tasks is None:
        history = Monitor.load(history_path, db_path)
        probe = Monitor(BASE_DIR, run_type="retry", history_path=history_path, db_path=db_path)
        tasks = probe.failed_tasks(history)
    if not tasks:
        logger.info("最近批次无失败接口，无需重跑。")
        logger.info("可运行 python main.py --monitor-report 查看历史监控报告。")
        return 0

    logger.info("检测到 %d 个失败接口，开始重跑：", len(tasks))
    for task in tasks:
        logger.info("  - %s（%s，%s）", task["interface_name"],
                    task["failed_date"], format_failure_detail(task))

    retry_monitor = Monitor(BASE_DIR, run_type="retry", history_path=history_path, db_path=db_path)
    fetch_cfg = config.get("fetch", {})
    _apply_rate_limit(fetch_cfg)
    retries = fetch_cfg.get("retry", 3)
    retry_interval = fetch_cfg.get("retry_interval_sec", 2)
    timeout = fetch_cfg.get("timeout_sec", 15)

    # ---- 宏观失败接口 ----
    macro_keys = {
        t["interface_key"].split(".", 1)[1]
        for t in tasks if t["interface_key"].startswith("macro.")
    }
    macro_patch = pd.DataFrame()
    if macro_keys:
        logger.info("重跑宏观接口：%s", ", ".join(sorted(macro_keys)))
        macro_patch = collect_macro(
            start_date=config.get("macro", {}).get("start_date"),
            monitor=retry_monitor, only=macro_keys,
            retries=retries, retry_interval=retry_interval,
        )

    # ---- ETF 失败接口 ----
    sse_dates: set[str] = set()
    szse_range: tuple[str, str] | None = None
    nav_codes: set[str] = set()
    full_etf_retry = False
    for task in tasks:
        key, params = task["interface_key"], task["params"]
        if key == "etf.trade_calendar":
            full_etf_retry = True
        elif key == "etf.sse_shares":
            trade_date = params.get("trade_date") or params.get("date")
            if trade_date:
                sse_dates.add(str(trade_date))
        elif key == "etf.szse_shares":
            if params.get("start") and params.get("end"):
                szse_range = (str(params["start"]), str(params["end"]))
        elif key.startswith("etf.nav."):
            code = params.get("code") or key.split(".", 1)[1]
            nav_codes.add(str(code))

    etf_cfg = config.get("etf", {})
    codes = etf_cfg.get("codes", [])
    # 复用数据库/配置中已有的上市日期，避免重跑时重复联网解析天天基金档案页。
    listing_dates = etf_cfg.get("listing_dates", {}) or {}
    # 失败重跑同样按交易日锚点取默认窗口，不读取持久化 start_date/end_date。
    end = resolve_default_end(None)
    history = get_trade_dates("2000-01-01", end)
    n = int(etf_cfg.get("default_trade_days", _ETF_DEFAULT_DAYS) or _ETF_DEFAULT_DAYS)  # type: ignore[arg-type]
    start = history[-n] if len(history) >= n else (history[0] if history else end)

    etf_patch = pd.DataFrame()
    if full_etf_retry or sse_dates or szse_range:
        # 份额类失败：重采指定份额 + 全量净值，保证规模可重算
        logger.info("重跑 ETF 份额接口：sse_dates=%d, szse_range=%s", len(sse_dates), szse_range)
        etf_patch = collect_etf(
            codes=codes, start_date=start, end_date=end,
            default_trade_days=n,
            retries=retries, retry_interval=retry_interval, timeout=timeout,
            szse_retries=fetch_cfg.get("szse_retry"),
            szse_retry_interval=fetch_cfg.get("szse_retry_interval_sec"),
            monitor=retry_monitor,
            listing_dates=listing_dates,
            sse_dates=None if full_etf_retry else (sse_dates or None),
            szse_range=None if full_etf_retry else szse_range,
            nav_codes=None,
            szse_fallback=_etf_szse_fallback(config, codes),
        )
        etf_cfg["listing_dates"] = listing_dates
        _save_listing_dates(config)
    elif nav_codes:
        # 仅净值失败：只补采净值，份额沿用主数据，避免无谓重采份额引入新故障
        logger.info("重跑 ETF 净值接口：nav_codes=%s", sorted(nav_codes))
        nav_frames = []
        for code in sorted(nav_codes):
            frame = fetch_nav(code, start, end, retries, retry_interval, timeout,
                              monitor=retry_monitor)
            if not frame.empty:
                nav_frames.append(frame)
        nav_patch = pd.concat(nav_frames, ignore_index=True) if nav_frames else pd.DataFrame(
            columns=["基金代码", "交易日期", "单位净值(元)"]
        )
        # 只补采主数据中已存在的「基金×交易日」，避免引入无份额的空行
        base_keys = _read_base("etf", config)
        if not nav_patch.empty and not base_keys.empty:
            base_keys = base_keys[["基金代码", "交易日期"]].copy()
            nav_patch["基金代码"] = nav_patch["基金代码"].astype(str)
            base_keys["基金代码"] = base_keys["基金代码"].astype(str).str.zfill(6)
            nav_patch = nav_patch.merge(base_keys.drop_duplicates(),
                                         on=["基金代码", "交易日期"], how="inner")
        etf_patch = nav_patch[["基金代码", "交易日期", "单位净值(元)"]]

    # ---- 指数失败接口 ----
    index_codes = _index_retry_codes(tasks)
    index_patch = pd.DataFrame()
    if index_codes:
        index_cfg = config.get("index", {})
        # 失败记录里的旧区间（可能是历史精确采集）不沿用：start/end 统一取最近一个已结束交易日
        recent_day = resolve_default_end(None)
        logger.info("重跑指数接口：%s（区间 %s~%s，最近已结束交易日）",
                    sorted(index_codes), recent_day, recent_day)
        index_patch = collect_index(
            codes=sorted(index_codes),
            start_date=recent_day,
            end_date=recent_day,
            lookback_days=index_cfg.get("lookback_days", _INDEX_DEFAULT_DAYS),
            retries=retries, retry_interval=retry_interval, monitor=retry_monitor,
            names=index_cfg.get("names") or {},
        )

    # ---- 合并到最新数据 ----
    macro_base = _read_base("macro", config)
    etf_base = _read_base("etf", config)
    index_base = _read_base("index", config)
    macro_final = _merge_patch(macro_base, macro_patch, ["指标代码", "日期"])
    etf_final = _merge_patch(etf_base, etf_patch, ["基金代码", "交易日期"])
    if not etf_final.empty and {"份额(亿份)", "单位净值(元)"}.issubset(etf_final.columns):
        # 净值/份额补丁合并后，统一重算规模，保证三列一致
        etf_final["规模(亿元)"] = etf_final["份额(亿份)"] * etf_final["单位净值(元)"]
    if not index_patch.empty:
        index_patch["指数代码"] = index_patch["指数代码"].astype(str).str.zfill(6)
    if not index_base.empty:
        index_base["指数代码"] = index_base["指数代码"].astype(str).str.zfill(6)
    index_final = _merge_patch(index_base, index_patch, ["指数代码", "交易日期"])
    logger.info("重跑合并完成：本次采集宏观 %d 行 / ETF %d 行 / 指数 %d 行（入库变更见后续日志）",
                len(macro_patch), len(etf_patch), len(index_patch))

    _finish(retry_monitor, macro_final, etf_final, config, retry_monitor.run_id, index_final)
    succeeded = sum(1 for r in retry_monitor.records if r["status"] == "success")
    failed = sum(1 for r in retry_monitor.records if r["status"] == "failed")
    logger.info("重跑结果：%d 次成功，%d 次仍失败", succeeded, failed)
    return 0 if failed == 0 else 1


def collect_interface(
    config: dict,
    category: str,
    codes: list[str],
    start: str | None = None,
    end: str | None = None,
    risk_premium_codes: list[str] | None = None,
) -> str:
    """精确采集：按类别 + 指标/基金代码 + 时间范围采集，合并进最新数据。

    category : 'macro'（宏观指标代码）/ 'etf'（基金代码）/ 'index'（指数代码）
    codes    : 指标代码 / 基金代码 / 指数代码列表；为空时该类别全部目标
    start/end: 宏观为 YYYY-MM，ETF/指数为 YYYY-MM-DD；ETF 留空按最近已结束交易日，不读配置日期
    返回执行摘要文本，供 Web 任务展示。
    """
    monitor_cfg = config.get("monitor", {})
    history_path = BASE_DIR / monitor_cfg.get("history_file", "data/monitor/interface_runs.jsonl")
    db_path = _db_path(config)
    monitor = Monitor(BASE_DIR, run_type="interface", history_path=history_path, db_path=db_path)
    fetch_cfg = config.get("fetch", {})
    _apply_rate_limit(fetch_cfg)
    retries = fetch_cfg.get("retry", 3)
    retry_interval = fetch_cfg.get("retry_interval_sec", 2)
    timeout = fetch_cfg.get("timeout_sec", 15)

    scope = f"类别={category}, 代码={','.join(codes) if codes else '全部'}, 区间={start or '默认'}~{end or '默认'}"
    logger.info("精确采集开始：%s", scope)

    # 读取最新主数据作为合并基底，避免单项采集覆盖其它数据
    macro_base = _read_base("macro", config)
    etf_base = _read_base("etf", config)
    index_base = _read_base("index", config)

    if category == "trade":
        # 交易为原始数据层：直接采原始表，不走 DataFrame 合并基底
        monitor.db_path = db_path
        raw = collect_trade_raw(config, monitor, start_date=start, end_date=end,
                                sources=codes or None,
                                risk_premium_codes=risk_premium_codes)
        written = _finish_trade(monitor, raw, config, risk_premium_codes=risk_premium_codes)
        failed = sum(1 for r in monitor.records if r["status"] == "failed")
        summary = (f"交易原始采集完成（{scope}）：交易所 {written.get('exchange', 0)} 行 / "
                   f"两融 {written.get('margin', 0)} 行 / 快照 {written.get('snapshot', 0)} 行 / "
                   f"股指期货主力 {written.get('index_futures', 0)} 行 / "
                   f"全合约 {written.get('index_futures_contracts', 0)} 行 / "
                   f"恐贪指数 {written.get('fear_greed', 0)} 行，"
                   f"接口失败 {failed} 次。计算请到「数据处理·交易」Tab 执行。")
        logger.info(summary)
        return summary

    added_macro = added_etf = added_index = 0
    if category == "macro":
        # 由指标代码推导需要调用的底层接口，避免无谓调用；
        # 聚合代码（公募基金行业）展开为真实指标，未知代码直接报错，绝不回退全量。
        code_set, only = resolve_target_codes(codes)
        s_date = start or config.get("macro", {}).get("start_date") or None
        patch = collect_macro(
            start_date=s_date, end_date=end or None, monitor=monitor,
            codes=code_set, only=only, retries=retries, retry_interval=retry_interval,
        )
        macro_final = _merge_patch(macro_base, patch, ["指标代码", "日期"])
        added_macro = len(patch)
        etf_final = etf_base
        index_final = index_base
        logger.info("精确采集宏观：本次补丁 %d 行（入库变更见后续日志）", added_macro)
    elif category == "etf":
        etf_cfg = config.get("etf", {})
        target_codes = [str(c).strip().zfill(6) for c in codes] if codes else list(etf_cfg.get("codes", []))
        # 精确采集仅信任表单临时传入的 start/end；持久化 ETF 日期不参与默认窗口。
        s_date = start or None
        e_date = end or None
        listing_dates = etf_cfg.get("listing_dates", {}) or {}
        patch = collect_etf(
            codes=target_codes, start_date=s_date, end_date=e_date,
            default_trade_days=int(etf_cfg.get("default_trade_days", _ETF_DEFAULT_DAYS) or _ETF_DEFAULT_DAYS),  # type: ignore[arg-type]
            retries=retries, retry_interval=retry_interval, timeout=timeout,
            szse_retries=fetch_cfg.get("szse_retry"),
            szse_retry_interval=fetch_cfg.get("szse_retry_interval_sec"),
            monitor=monitor, listing_dates=listing_dates,
            szse_fallback=_etf_szse_fallback(config, target_codes),
        )
        etf_cfg["listing_dates"] = listing_dates
        _save_listing_dates(config)
        # 统一基金代码类型，确保合并键一致
        if not patch.empty:
            patch["基金代码"] = patch["基金代码"].astype(str).str.zfill(6)
        if not etf_base.empty:
            etf_base["基金代码"] = etf_base["基金代码"].astype(str).str.zfill(6)
        etf_final = _merge_patch(etf_base, patch, ["基金代码", "交易日期"])
        if not etf_final.empty and {"份额(亿份)", "单位净值(元)"}.issubset(etf_final.columns):
            etf_final["规模(亿元)"] = etf_final["份额(亿份)"] * etf_final["单位净值(元)"]
        if not patch.empty and "数据源" in patch.columns:
            added_etf = int((~patch["数据源"].astype(str).str.contains("沿用已落库", na=False)).sum())
        else:
            added_etf = len(patch)
        macro_final = macro_base
        index_final = index_base
        logger.info("精确采集 ETF：本次补丁 %d 行（入库变更见后续日志）", added_etf)
    elif category == "index":
        index_cfg = config.get("index", {})
        target_codes = [str(c).strip().zfill(6) for c in codes] if codes else list(index_cfg.get("codes", []))
        # 与 ETF / 交易一致：只用表单显式日期，持久化 start_date/end_date 不再兜底
        s_date = start or None
        e_date = end or None
        patch = collect_index(
            codes=target_codes, start_date=s_date, end_date=e_date,
            lookback_days=index_cfg.get("lookback_days", _INDEX_DEFAULT_DAYS),
            retries=retries, retry_interval=retry_interval, monitor=monitor,
            names=index_cfg.get("names") or {},
        )
        if not patch.empty:
            patch["指数代码"] = patch["指数代码"].astype(str).str.zfill(6)
        if not index_base.empty:
            index_base["指数代码"] = index_base["指数代码"].astype(str).str.zfill(6)
        index_final = _merge_patch(index_base, patch, ["指数代码", "交易日期"])
        added_index = len(patch)
        macro_final = macro_base
        etf_final = etf_base
        logger.info("精确采集指数：本次补丁 %d 行（入库变更见后续日志）", added_index)
    else:
        raise ValueError(f"未知采集类别：{category}")

    _finish(monitor, macro_final, etf_final, config, monitor.run_id, index_final)
    failed = sum(1 for r in monitor.records if r["status"] == "failed")
    summary = (f"精确采集完成（{scope}）：新增/更新宏观 {added_macro} 行、ETF {added_etf} 行、"
               f"指数 {added_index} 行，接口失败 {failed} 次")
    logger.info(summary)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="market-data",
        description="采集大盘宏观与 ETF 数据，导出 CSV/Excel，附接口运维监控",
    )
    parser.add_argument("--config", default="config.json", help="配置文件路径")
    parser.add_argument("--macro-only", action="store_true", help="仅采集宏观数据")
    parser.add_argument("--etf-only", action="store_true", help="仅采集 ETF 数据")
    parser.add_argument("--index-only", action="store_true", help="仅采集指数数据（近一年）")
    parser.add_argument("--trade-only", action="store_true", help="仅采集交易原始数据（交易所/两融/快照）")
    parser.add_argument(
        "--output-format",
        choices=["csv", "excel", "both"],
        default=None,
        help="覆盖配置中的导出格式",
    )
    parser.add_argument("--monitor-report", action="store_true", help="仅生成运维监控报告，不采集数据")
    parser.add_argument("--retry-failed", action="store_true", help="重跑最近批次的失败接口并合并结果")
    parser.add_argument("--collect-interface", action="store_true", help="按接口/指标+时间范围精确采集")
    parser.add_argument("--category", choices=["macro", "etf", "index", "trade"], help="精确采集类别")
    parser.add_argument("--codes", help="指标代码/基金代码，逗号分隔；留空为该类别全部")
    parser.add_argument("--start", help="起始时间（全量/精确采集通用）：宏观 YYYY-MM / ETF、指数 YYYY-MM-DD")
    parser.add_argument("--end", help="结束时间（全量/精确采集通用）：宏观 YYYY-MM / ETF、指数 YYYY-MM-DD")
    parser.add_argument(
        "--import-files", nargs="+", metavar="PATH",
        help="导入 Choice「份额与规模_<代码>.xlsx」文件/目录到 SQLite（作为 ETF 采集数据）",
    )
    args = parser.parse_args(argv)

    config = load_config(args.config)
    if args.output_format == "csv":
        config["output"]["formats"] = ["csv"]
    elif args.output_format == "excel":
        config["output"]["formats"] = ["excel"]
    elif args.output_format == "both":
        config["output"]["formats"] = ["csv", "excel"]

    monitor_cfg = config.get("monitor", {})
    history_path = BASE_DIR / monitor_cfg.get("history_file", "data/monitor/interface_runs.jsonl")
    db_path = _db_path(config)

    if args.monitor_report:
        out_root = BASE_DIR / config.get("output", {}).get("dir", "data")
        report_path = Monitor(
            BASE_DIR, run_type="report", history_path=history_path, db_path=db_path
        ).export_report(BASE_DIR, output_dir=out_root)
        logger.info("监控报告：%s", report_path)
        return 0

    if args.retry_failed:
        return _retry_failed(config, monitor_cfg)

    if args.import_files:
        from market_data.transfer.importer import import_choice_paths
        if not db_path:
            logger.error("导入需要 SQLite 存储，请在 config 中启用 storage.backend=sqlite")
            return 2
        run_ts = datetime.now().strftime("%Y%m%d_%H%M%S_import")
        # 导入计入接口监控（成功/失败文件、行数、耗时、运行时刻均记录）
        import_monitor = Monitor(BASE_DIR, run_type="import",
                                 history_path=history_path, db_path=db_path)
        import_monitor.run_id = run_ts
        try:
            results = import_choice_paths(args.import_files, db_path, run_id=run_ts,
                                          monitor=import_monitor)
        except ValueError as exc:
            import_monitor.save()
            logger.error("导入失败：%s", exc)
            return 2
        import_monitor.save()
        logger.info("导入完成：%d 个文件，共 %d 行", len(results), sum(r["rows"] for r in results))
        for item in results:
            logger.info("  - %s [%s] %d 行（%s ~ %s）",
                        item["file"], item["code"], item["rows"], item["start"], item["end"])
        return 0

    if args.collect_interface:
        if not args.category:
            logger.error("精确采集需指定 --category macro|etf|index|trade")
            return 2
        codes = [c.strip() for c in (args.codes or "").split(",") if c.strip()]
        collect_interface(config, args.category, codes, args.start, args.end)
        return 0

    monitor = Monitor(BASE_DIR, run_type="full", history_path=history_path, db_path=db_path)
    if args.trade_only:
        raw = collect_trade_raw(config, monitor, start_date=args.start, end_date=args.end)
        _finish_trade(monitor, raw, config)
        return 0
    macro_df, etf_df, index_df = _collect(
        config, monitor, macro_only=args.macro_only,
        etf_only=args.etf_only, index_only=args.index_only,
        start_date=args.start, end_date=args.end,
    )
    _finish(monitor, macro_df, etf_df, config, monitor.run_id, index_df)
    # 全量采集（非 only）时附带采集交易原始数据
    if not (args.macro_only or args.etf_only or args.index_only):
        trade_monitor = Monitor(BASE_DIR, run_type="full", history_path=history_path, db_path=db_path)
        trade_raw = collect_trade_raw(config, trade_monitor, start_date=args.start, end_date=args.end)
        _finish_trade(trade_monitor, trade_raw, config)
    return 0


if __name__ == "__main__":
    sys.exit(main())
