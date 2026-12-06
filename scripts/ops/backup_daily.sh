#!/usr/bin/env bash
# 日常备份：一致性导出 SQLite 主库 → 三项校验 → 打包 tar.gz → 按天轮转
#
# 设计要点：
#   * 导出走容器内的 scripts/ops/export_db.py（SQLite backup API），会自动合并 WAL，
#     不会漏掉 market_data.db-wal 里还没 checkpoint 的事务；单拷 .db 会丢这部分数据。
#   * 全过程以宿主 uid/gid 执行，产物属主就是当前用户，避免 root / nobody 造成
#     "能备份、不能读" 的后续麻烦。
#   * 校验不通过就中断：不打包、不轮转，暂存目录留在原地下供人工排查。
#   * flock 单实例：cron 重叠时后来者直接退出，不会两个 backup API 同时抓库。
#   * 只在容器在线时备份（数据卷挂在容器侧 /app/data）。
#
# 用法：
#   scripts/ops/backup_daily.sh
#   KEEP_DAYS=30 scripts/ops/backup_daily.sh          # 覆盖保留天数（默认 14）
#   SERVICE=other scripts/ops/backup_daily.sh         # 覆盖 compose 服务名（默认 market-data）
#   BACKUP_DIR=/mnt/backup scripts/ops/backup_daily.sh   # 备份到异地挂载点
#
# cron（21:10，放在 18:00 快照采集之后、03:30 清理任务之前）：
#   10 21 * * * /path/to/market-data-collector/scripts/ops/backup_daily.sh \
#     >> /path/to/market-data-collector/data/backups/backup.log 2>&1
#
# 退出码：0 成功 / 1 导出、校验或打包失败 / 2 已有实例在跑 / 3 容器未运行 / 4 同名包已存在
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

SERVICE="${SERVICE:-market-data}"
KEEP_DAYS="${KEEP_DAYS:-14}"
BACKUP_DIR="${BACKUP_DIR:-$ROOT/data/backups}"
# 容器内与 BACKUP_DIR 等价的路径（compose 把 ./data 挂到 /app/data；./database 单独挂 /app/database）
CONTAINER_BACKUP_DIR="${CONTAINER_BACKUP_DIR:-/app/data/backups}"

STAMP="$(date +%Y%m%d_%H%M%S)"
PKG_NAME="market_data_export_${STAMP}.tar.gz"
PKG="$BACKUP_DIR/$PKG_NAME"
PART="$PKG.part"          # 先写临时名，校验通过再原子改名，绝不覆盖已有备份
STAGE_HOST="$BACKUP_DIR/$STAMP"
STAGE_CT="$CONTAINER_BACKUP_DIR/$STAMP"

log() { printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"; }
die() { local code="${2:-1}"; log "ERROR: $1"; exit "$code"; }

mkdir -p "$BACKUP_DIR"

# 失败时只清理本轮自己写的半截文件；$PKG 是已校验的成品，任何情况都不许碰
on_exit() {
  local rc=$?
  if (( rc != 0 )) && [[ -f $PART ]]; then
    rm -f "$PART"
    log "已删除不完整的备份包 $PKG_NAME.part"
  fi
  exit "$rc"
}
trap on_exit EXIT

# 单实例：fd 9 持有到进程结束，锁文件本身留在 data/ 下（已 gitignore）
exec 9>"$BACKUP_DIR/.backup_daily.lock"
flock -n 9 || die "上一轮备份仍在运行，跳过本次" 2

docker compose ps --status running --services 2>/dev/null | grep -qx -- "$SERVICE" \
  || die "compose 服务 $SERVICE 未运行；备份要求容器在线，docker compose up -d 后重试" 3

[[ -e $PKG ]] && die "同名备份包已存在：$PKG（秒级时间戳撞名，人工确认后删除即可）" 4

log "开始备份：$PKG_NAME（保留 $KEEP_DAYS 天）"
log "导出快照 → $STAGE_CT"
docker compose exec -T -u "$(id -u):$(id -g)" "$SERVICE" \
  python3.11 scripts/ops/export_db.py --out "$STAGE_CT" --no-sql >/dev/null

log "校验快照（sha256 / integrity_check / 行数）"
docker compose exec -T "$SERVICE" python3.11 - "$STAGE_CT" <<'PY'
import hashlib, json, sqlite3, sys
from pathlib import Path

stage = Path(sys.argv[1])
manifest = json.loads((stage / "manifest.json").read_text(encoding="utf-8"))
db = stage / "market_data.db"

digest = hashlib.sha256()
with db.open("rb") as fh:
    for chunk in iter(lambda: fh.read(1 << 20), b""):
        digest.update(chunk)

conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
rows = 0
for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'"):
    rows += conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
conn.close()

checks = {
    "sha256": digest.hexdigest() == manifest["snapshot_sha256"],
    "integrity": integrity == "ok",
    "rows": rows == manifest["total_rows"],
}
for name, ok in checks.items():
    print(f"  {name:<10} {'OK' if ok else 'FAIL'}")
print(f"  size       {db.stat().st_size / 1048576:.1f} MiB")
print(f"  total_rows {manifest['total_rows']}")
raise SystemExit(0 if all(checks.values()) else 1)
PY

log "打包 → $PKG_NAME"
docker compose exec -T -u "$(id -u):$(id -g)" "$SERVICE" \
  tar -czf "$CONTAINER_BACKUP_DIR/$PKG_NAME.part" -C "$STAGE_CT" market_data.db manifest.json
[[ -s $PART ]] || die "打包失败：$PART 不存在或为空"
mv -f "$PART" "$PKG"

rm -rf "$STAGE_HOST"

# 轮转：超期日备删除；顺手清掉校验失败时留下的暂存目录（名如 20261206_211530）
find "$BACKUP_DIR" -maxdepth 1 -type f -name 'market_data_export_*.tar.gz' \
  -mtime +"$KEEP_DAYS" -print -delete | sed 's/^/  轮转删除 /'
find "$BACKUP_DIR" -maxdepth 1 -type d -regextype posix-extended \
  -regex '.*/[0-9]{8}_[0-9]{6}' -mtime +2 -exec rm -rf {} + 2>/dev/null || true

size="$(du -h "$PKG" | cut -f1)"
kept="$(find "$BACKUP_DIR" -maxdepth 1 -type f -name 'market_data_export_*.tar.gz' | wc -l)"
log "完成：$PKG_NAME（$size），当前保留 $kept 份"
