#!/usr/bin/env python3
"""数据仓库分层运维：查看 DWS/ADS 状态、重建汇总层、清空看板快照。

用法：
    python3.11 scripts/ops/rebuild_dw.py --status      # 只看状态，不动数据
    python3.11 scripts/ops/rebuild_dw.py               # 按水位增量判定，落后才重建
    python3.11 scripts/ops/rebuild_dw.py --force       # 强制重建 DWS 并清空 ADS
    python3.11 scripts/ops/rebuild_dw.py --clear-ads   # 只清看板快照（不动 DWS）

DWS 重建只读 ODS（etf_observation），不改动任何采集原数据。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import market_data.storage as storage
from market_data.processors import dw


def _default_db() -> str:
    cfg = {}
    cfg_path = ROOT / "config.json"
    if cfg_path.exists():
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    return str(storage.db_path(cfg, ROOT))


def main() -> int:
    ap = argparse.ArgumentParser(description="DWS/ADS 分层运维")
    ap.add_argument("--db", default=None, help="数据库路径，默认读 config.json")
    ap.add_argument("--status", action="store_true", help="只输出状态")
    ap.add_argument("--force", action="store_true", help="强制重建 DWS 并清空 ADS")
    ap.add_argument("--clear-ads", action="store_true", help="只清空看板快照")
    args = ap.parse_args()

    db = args.db or _default_db()
    if not Path(db).exists():
        print(f"数据库不存在：{db}")
        return 1
    print(f"目标库：{db}")

    if args.clear_ads:
        n = storage.clear_dashboard_snapshots(db)
        print(f"已清空看板快照：{n} 份")
        return 0

    if not args.status:
        if args.force:
            result = dw.rebuild_all(db)
            print(f"DWS 重建：{result['dws']['rows']} 行，{result['dws']['ms']} ms")
            print(f"ADS 清理：{result['ads_cleared']} 份")
        else:
            result = dw.refresh_dws(db)
            if result["rebuilt"]:
                print(f"DWS 重建：{result['rows']} 行，{result['ms']} ms")
            else:
                print(f"DWS 已是最新（data_version={result['data_version']}），跳过")

    status = dw.dws_status(db)
    print(json.dumps(status, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
