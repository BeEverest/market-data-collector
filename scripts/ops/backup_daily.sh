#!/usr/bin/env bash
# 日常备份（cron 入口）：委托 scripts/ops/backup_snapshot.sh 完成导出 → 校验 → 打包 → 轮转
#
# 保留老的环境变量名，现有 crontab 无需改动：
#   KEEP_DAYS=14  SERVICE=market-data  BACKUP_DIR=<输出目录>
#
# 与 backup_snapshot.sh 的区别只有"谁来触发"：
#   * backup_snapshot.sh  人工/一次性，可 --dist 生成分发版，可 --mode local 跑裸机
#   * backup_daily.sh     定时，固定标准备份 + 轮转，退出码语义不变
#
# cron（21:10，放在 18:00 快照采集之后、03:30 清理任务之前）：
#   10 21 * * * /path/to/market-data-collector/scripts/ops/backup_daily.sh \
#     >> /path/to/market-data-collector/data/backups/backup.log 2>&1
#
# 退出码：0 成功 / 1 导出、校验或打包失败 / 2 已有实例在跑 / 3 环境不具备 / 4 同名包已存在
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

exec "$ROOT/scripts/ops/backup_snapshot.sh" \
  --mode "${MODE:-auto}" \
  --out "${BACKUP_DIR:-$ROOT/data/backups}" \
  --keep-days "${KEEP_DAYS:-14}"
