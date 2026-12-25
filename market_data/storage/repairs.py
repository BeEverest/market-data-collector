"""一次性数据修复补丁（幂等，按 meta 标记只执行一次）。

修复 2026-12-26 凌晨线上页面精确采集「交易所概况」时，因深交所临时网络不可达
（www.szse.cn 连接失败）导致 2020-12-25、2020-12-28~31 共 5 个交易日的深交所
三列（成交额/流通市值/总市值）被半行结果覆盖为 NULL 的问题。

- 数值取自同一批历史回填（本地库 trade_exchange_raw 原值，与线上未受影响日期一致）；
- 只补 NULL 列（COALESCE），已有值绝不覆盖；已修复过则按 meta 标记直接跳过。
"""
from __future__ import annotations

from pathlib import Path

from .core import bump_data_version, connect, get_meta, init_schema, logger

REPAIR_KEY = "repair_20261226_exchange_szse"
# (trade_date, szse_amount 元, szse_float_mv 元, szse_total_mv 元)
EXCHANGE_SZSE_PATCH_20261226: tuple[tuple[str, float, float, float], ...] = (
    ("2020-12-25", 436900497880.17, 25687044506889.13, 33326860305281.57),
    ("2020-12-28", 485726787756.08, 25707400005832.62, 33313774333362.37),
    ("2020-12-29", 479971225069.45, 25584824619636.08, 33103447955489.54),
    ("2020-12-30", 474386790824.97, 25906963515015.52, 33559567125776.34),
    ("2020-12-31", 513814298332.89, 26359230106521.98, 34191657849844.78),
)


def apply_exchange_szse_repair(path: str | Path) -> int:
    """补齐上述 5 个交易日缺失的深交所原值列，返回实际补齐行数（幂等）。"""
    init_schema(path)
    if get_meta(path, REPAIR_KEY):
        return 0
    days = [row[0] for row in EXCHANGE_SZSE_PATCH_20261226]
    placeholders = ",".join("?" for _ in days)
    with connect(path) as conn:
        exists = conn.execute(
            f"SELECT COUNT(*) AS c FROM trade_exchange_raw WHERE trade_date IN ({placeholders})",
            days,
        ).fetchone()
        if not exists or int(exists["c"]) == 0:
            return 0  # 空库/无这些日期：不落标记，后续有数据时仍可修复
        filled = 0
        for day, amt, flt, tot in EXCHANGE_SZSE_PATCH_20261226:
            cur = conn.execute(
                """UPDATE trade_exchange_raw
                   SET szse_amount=COALESCE(szse_amount, ?),
                       szse_float_mv=COALESCE(szse_float_mv, ?),
                       szse_total_mv=COALESCE(szse_total_mv, ?)
                   WHERE trade_date=?
                     AND (szse_amount IS NULL OR szse_float_mv IS NULL OR szse_total_mv IS NULL)""",
                (amt, flt, tot, day),
            )
            filled += int(cur.rowcount or 0)
        if filled:
            bump_data_version(conn)
        conn.execute(
            "INSERT INTO meta(key, value) VALUES(?, '1') "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (REPAIR_KEY,),
        )
    if filled:
        logger.warning("数据修复：补齐交易所概况深交所原值 %d 个交易日（%s）",
                       filled, "、".join(days))
    return filled
