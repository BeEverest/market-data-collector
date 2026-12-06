"""国债收益率历史回填：按年分段采集三源 → 合并 → 落 trade_bond_yield_raw。

- 只做采集与落库（ON CONFLICT 覆盖同业务键），不清理任何已有原始数据。
- 单年失败不影响其它年份，失败的年份会在结尾汇总，可重跑补齐。
- 中债曲线最早 2006-03-01；美国 5/10/30 年可回溯 1990 年代；美国 1 年自 2023-01-24。

用法：
    python3.11 scripts/backfill/backfill_bond_yield.py                 # 2006 至今年
    python3.11 scripts/backfill/backfill_bond_yield.py --start-year 2020
    python3.11 scripts/backfill/backfill_bond_yield.py --no-recompute  # 只补原始表
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import market_data.storage as storage
from market_data.collectors import trade as trade_collector
from market_data.processors.trade import recompute_trade


class _NullMonitor:
    """回填不需要写入接口监控记录，用空实现吞掉上报。

    注意 `collectors.trade._report()` 调用的是 `monitor.record(...)`，
    这里必须实现同名方法，否则每次上报都会抛 AttributeError 并中断采集。
    """

    run_id = "backfill_bond_yield"

    @staticmethod
    def record(**_kw):
        return None


def _default_db(root: Path) -> str:
    cfg_path = root / "config.json"
    if cfg_path.exists():
        with open(cfg_path, encoding="utf-8") as f:
            return json.load(f)["storage"]["db_path"]
    return str(root / "database" / "market_data.db")


def main() -> int:
    ap = argparse.ArgumentParser(description="回填中美国债收益率原始数据")
    ap.add_argument("--db", default=None, help="SQLite 路径，默认取 config.json")
    ap.add_argument("--config", default=str(ROOT / "config.json"), help="配置文件路径")
    ap.add_argument("--start-year", type=int, default=2006)
    ap.add_argument("--end-year", type=int, default=datetime.now().year)
    ap.add_argument("--no-recompute", action="store_true", help="只落原始表，不重算宽表")
    args = ap.parse_args()

    db_path = args.db or _default_db(ROOT)
    storage.init_schema(db_path)

    total = 0
    failed: list[str] = []
    for year in range(args.start_year, args.end_year + 1):
        s, e = f"{year}-01-01", f"{year}-12-31"
        t0 = time.time()
        try:
            df = trade_collector._collect_bond_yield(  # noqa: SLF001 - 回填复用采集实现
                s, e, monitor=_NullMonitor(),
                collected_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                retries=3, retry_interval=2.0,
            )
        except Exception as exc:  # noqa: BLE001 - 单年失败继续
            failed.append(f"{year}({type(exc).__name__}: {exc})")
            print(f"[{year}] 采集异常：{exc}", flush=True)
            continue
        if df is None or df.empty:
            failed.append(f"{year}(无数据)")
            print(f"[{year}] 无数据", flush=True)
            continue
        written = storage.upsert_trade_bond_yield(
            db_path, df, f"backfill_bond_yield_{year}")
        total += written
        print(f"[{year}] 采集 {len(df)} 行 → 落库 {written} 行（{time.time() - t0:.1f}s）",
              flush=True)

    print(f"\n合计落库 {total} 行；未成功年份：{failed or '无'}", flush=True)

    if not args.no_recompute:
        with open(args.config, encoding="utf-8") as f:
            config = json.load(f)
        days = recompute_trade(db_path, config=config, full=False)
        print(f"重算宽表完成：{days} 个交易日", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
