"""数据仓库分层 ETL：把看板的「逐次全量计算」改成分层预计算。

## 分层约定

| 层 | 内容 | 本系统对应 |
|---|---|---|
| ODS 贴源层 | 采集原貌，不加工、不换算 | `etf_observation` / `index_observation` / `macro_observation` / `trade_*_raw` |
| DWD 明细层 | 去重、字段标准化后的明细 | 由采集层落库时按 `biz_key` 幂等写入，**不另存一份**，避免双写与口径漂移 |
| DWS 汇总层 | 跨行加工的宽表（环比、净流入、聚合） | `dws_etf_code_daily`（日）、`dws_etf_period`（周/月）、`derived_indicator`、`trade_observation` |
| ADS 应用层 | 面向看板的成品结果 | `ads_dashboard_snapshot`（整份图表 payload） |

## 为什么需要 DWS

改造前 `/api/dashboard` 每次都要把 ETF 全表（6 万+ 行）读进 pandas，再按代码 `shift(1)`
算环比与净流入——这部分是**参数无关**的固定成本，却随每次刷新、每次切换 Tab 重付。
下沉到 DWS 后：

- 环比/净流入只在数据变更后算一次（SQL 窗口函数，单次约 200-400ms）；
- 看板与列表按窗口取数（近一年约 8 千行），pandas 只做聚合不做差分。

## 口径一致性

DWS 计算口径与 `processors/etf_change.py` 严格对齐：

- 按 `code` 分组、按 `trade_date` 升序取上一行；
- 变化值四舍五入 4 位；变化率在基准为 0 或空时置空；
- 净流入 = (份额 - 上一份额) × 当日净值；单位净值单日变动超过
  `SPLIT_NAV_CHANGE_THRESHOLD`（20%）视为份额折算，净流入置空。

一致性由 `tests/unit/test_dw.py` 用逐行比对守护。
"""
from __future__ import annotations

import logging
import sqlite3
import time
from pathlib import Path

import market_data.storage as storage
from .etf_change import SPLIT_NAV_CHANGE_THRESHOLD

logger = logging.getLogger(__name__)

# DWS 构建水位：记录 dws_etf_code_daily 对应到的 ETF 数据版本（meta.etf_data_version）
DWS_ETF_VERSION_KEY = "dws_etf_version"

# 全量重建 ETF 日频宽表。用窗口函数一次算出「上一交易日份额/净值/规模」，
# 再在 SQL 里完成变化、变化率与净流入，避免 6 万行反复进出 Python。
_BUILD_ETF_DWS_SQL = f"""
INSERT INTO dws_etf_code_daily (
    code, trade_date, name, market, shares, nav, market_cap,
    prev_shares, prev_nav, prev_market_cap,
    shares_chg, shares_chg_pct, market_cap_chg, market_cap_chg_pct,
    net_inflow, source, collected_at
)
SELECT
    code, trade_date, name, market, shares, nav, market_cap,
    prev_shares, prev_nav, prev_market_cap,
    ROUND(shares - prev_shares, 4)                                   AS shares_chg,
    CASE WHEN prev_shares IS NOT NULL AND prev_shares <> 0
         THEN ROUND((shares - prev_shares) / prev_shares * 100, 4) END AS shares_chg_pct,
    ROUND(market_cap - prev_market_cap, 4)                           AS market_cap_chg,
    CASE WHEN prev_market_cap IS NOT NULL AND prev_market_cap <> 0
         THEN ROUND((market_cap - prev_market_cap) / prev_market_cap * 100, 4) END
                                                                     AS market_cap_chg_pct,
    CASE
        -- 份额折算日：净值单日变动超过阈值，份额变化不代表真实申赎，净流入置空
        WHEN prev_nav IS NOT NULL AND prev_nav <> 0
             AND ABS((nav - prev_nav) / prev_nav) > {SPLIT_NAV_CHANGE_THRESHOLD}
        THEN NULL
        -- 不在这里四舍五入：SQLite ROUND 是「四舍五入」，pandas 是银行家舍入，
        -- 遇到 .00005 这类边界会有 1e-4 的差。落库保留全精度，由读取侧统一 round(4)。
        ELSE (shares - prev_shares) * nav
    END                                                              AS net_inflow,
    source, collected_at
FROM (
    SELECT
        code, trade_date, name, market, shares, nav, market_cap, source, collected_at,
        LAG(shares)     OVER w AS prev_shares,
        LAG(nav)        OVER w AS prev_nav,
        LAG(market_cap) OVER w AS prev_market_cap
    FROM etf_observation
    WHERE code IS NOT NULL AND trade_date IS NOT NULL
    WINDOW w AS (PARTITION BY code ORDER BY trade_date)
)
"""

# 时间维度聚合：在日频宽表之上生成「周 / 月」两档粒度。
# 日档不再复制一份：dws_etf_code_daily 本身就是日粒度宽表。
# 周起点取所在周的周一（SQLite strftime('%w') 周日=0，故 (w+6)%7 得距周一天数），
# 月起点取月初。变化类字段求和（折算日空值由 SUM 自动跳过），存量类取期末。
# 用 LAST_VALUE/FIRST_VALUE 一次窗口扫出期初、期末，不做 N+1 查询。
_BUILD_ETF_PERIOD_SQL = """
INSERT INTO dws_etf_period (
    code, period_type, period_start, name, market,
    shares, nav, market_cap,
    shares_chg, shares_chg_pct, market_cap_chg, market_cap_chg_pct,
    net_inflow, trading_days
)
WITH base AS (
    SELECT code, trade_date, name, market, shares, nav, market_cap,
           shares_chg, market_cap_chg, net_inflow, prev_shares, prev_market_cap,
           'week' AS period_type,
           date(trade_date, '-' || ((CAST(strftime('%w', trade_date) AS INTEGER) + 6) % 7) || ' days')
               AS period_start
    FROM dws_etf_code_daily
    UNION ALL
    SELECT code, trade_date, name, market, shares, nav, market_cap,
           shares_chg, market_cap_chg, net_inflow, prev_shares, prev_market_cap,
           'month' AS period_type,
           substr(trade_date, 1, 7) || '-01' AS period_start
    FROM dws_etf_code_daily
),
marked AS (
    SELECT base.*,
           LAST_VALUE(shares) OVER w AS shares_last,
           LAST_VALUE(nav) OVER w AS nav_last,
           LAST_VALUE(market_cap) OVER w AS market_cap_last,
           LAST_VALUE(name) OVER w AS name_last,
           LAST_VALUE(market) OVER w AS market_last,
           FIRST_VALUE(prev_shares) OVER w AS shares_base,
           FIRST_VALUE(prev_market_cap) OVER w AS market_cap_base
    FROM base
    WINDOW w AS (
        PARTITION BY code, period_type, period_start
        ORDER BY trade_date
        ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING
    )
)
SELECT code, period_type, period_start, name_last, market_last,
       shares_last, nav_last, market_cap_last,
       ROUND(SUM(shares_chg), 4),
       CASE WHEN shares_base IS NOT NULL AND shares_base <> 0
            THEN ROUND((shares_last - shares_base) / shares_base * 100, 4) END,
       ROUND(SUM(market_cap_chg), 4),
       CASE WHEN market_cap_base IS NOT NULL AND market_cap_base <> 0
            THEN ROUND((market_cap_last - market_cap_base) / market_cap_base * 100, 4) END,
       SUM(net_inflow),
       COUNT(*)
FROM marked
GROUP BY code, period_type, period_start
"""


def refresh_dws(path: str | Path, force: bool = False,
                conn: sqlite3.Connection | None = None) -> dict:
    """重建 DWS 层（目前为 ETF 日频宽表）。

    默认按水位判断：当前 `etf_data_version` 与上次构建时一致则跳过。
    只用 ETF 版本而非全局版本，避免「仅交易/派生数据变化」触发无谓重建。
    `force=True` 强制重建。返回统计信息，便于接口/CLI 展示。
    """
    storage.init_schema(path)
    src_version = storage.etf_data_version(path)
    marks = {}
    with storage.connect(path) as probe:
        row = probe.execute(
            "SELECT value FROM meta WHERE key=?", (DWS_ETF_VERSION_KEY,)
        ).fetchone()
        marks["dws_version"] = int(row["value"]) if row and str(row["value"]).isdigit() else -1
        marks["rows"] = int(
            probe.execute("SELECT COUNT(*) FROM dws_etf_code_daily").fetchone()[0]
        )
        marks["period_rows"] = int(
            probe.execute("SELECT COUNT(*) FROM dws_etf_period").fetchone()[0]
        )

    if (not force and marks["rows"] > 0 and marks["period_rows"] > 0
            and marks["dws_version"] == src_version):
        return {"rebuilt": False, "rows": marks["rows"], "period_rows": marks["period_rows"],
                "ms": 0, "data_version": src_version, "reason": "up-to-date"}

    started = time.perf_counter()
    own = conn is None
    conn = conn or storage.connect(path)
    try:
        # 依赖 sqlite3 的隐式事务：DELETE 与 INSERT 在同一个事务里提交，
        # 中途失败则整体回滚，DWS 不会停在「删了一半」的状态。
        # 日频宽表与时间维度聚合表共用同一水位，避免日/周/月口径错位。
        conn.execute("DELETE FROM dws_etf_code_daily")
        conn.execute(_BUILD_ETF_DWS_SQL)
        rows = int(conn.execute("SELECT COUNT(*) FROM dws_etf_code_daily").fetchone()[0])
        conn.execute("DELETE FROM dws_etf_period")
        conn.execute(_BUILD_ETF_PERIOD_SQL)
        period_rows = int(conn.execute("SELECT COUNT(*) FROM dws_etf_period").fetchone()[0])
        conn.execute(
            "INSERT INTO meta(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (DWS_ETF_VERSION_KEY, str(src_version)),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        if own:
            conn.close()

    elapsed = int((time.perf_counter() - started) * 1000)
    logger.info("DWS ETF 重建完成：日频 %d 行 + 周/月聚合 %d 行，%d ms（etf_data_version=%s）",
                rows, period_rows, elapsed, src_version)
    return {"rebuilt": True, "rows": rows, "period_rows": period_rows, "ms": elapsed,
            "data_version": src_version, "reason": "rebuild"}


def dws_status(path: str | Path) -> dict:
    """DWS 层状态：行数、覆盖区间、水位是否落后于源数据。"""
    storage.init_schema(path)
    src_version = storage.etf_data_version(path)
    with storage.connect(path) as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS rows, COUNT(DISTINCT code) AS codes, "
            "MIN(trade_date) AS first_date, MAX(trade_date) AS last_date "
            "FROM dws_etf_code_daily"
        ).fetchone()
        mark = conn.execute(
            "SELECT value FROM meta WHERE key=?", (DWS_ETF_VERSION_KEY,)
        ).fetchone()
        period_row = conn.execute(
            "SELECT COUNT(*) AS rows, COUNT(DISTINCT code) AS codes, "
            "MIN(period_start) AS first_date, MAX(period_start) AS last_date "
            "FROM dws_etf_period"
        ).fetchone()
        snapshot_rows = int(conn.execute(
            "SELECT COUNT(*) FROM ads_dashboard_snapshot"
        ).fetchone()[0])
    dws_version = int(mark["value"]) if mark and str(mark["value"]).isdigit() else -1
    return {
        "etf_code_daily": {
            "rows": int(row["rows"]), "codes": int(row["codes"]),
            "first_date": row["first_date"], "last_date": row["last_date"],
            "dws_version": dws_version,
        },
        "etf_period": {
            "rows": int(period_row["rows"]), "codes": int(period_row["codes"]),
            "first_date": period_row["first_date"], "last_date": period_row["last_date"],
            "types": ["week", "month"],
        },
        "etf_data_version": src_version,
        "data_version": storage.data_version(path),
        "up_to_date": (dws_version == src_version and int(row["rows"]) > 0
                       and int(period_row["rows"]) > 0),
        "ads_snapshots": snapshot_rows,
    }


def rebuild_all(path: str | Path) -> dict:
    """DWS + ADS 全量重建：先刷 DWS，再清掉已失效的看板快照。"""
    started = time.perf_counter()
    dws = refresh_dws(path, force=True)
    cleared = storage.clear_dashboard_snapshots(path)
    total = int((time.perf_counter() - started) * 1000)
    return {"dws": dws, "ads_cleared": cleared, "total_ms": total,
            "status": dws_status(path)}
