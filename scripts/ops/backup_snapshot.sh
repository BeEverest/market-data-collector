#!/usr/bin/env bash
# 标准备份 / 分发迁移包：一致性导出 → 三项校验 → 打包 tar.gz（可选剔除敏感表）
#
# 与 文档「backup/导入操作说明.md」第七节一一对应：
#   7.3 标准备份      → 本脚本默认动作
#   7.4 三项校验      → finalize_snapshot.py（sha256 / integrity_check / 逐表行数）
#   7.5 收缩与打包    → --dist（VACUUM + 重算清单）
#   7.7 分发版        → --dist --out backup/，包内自带 导入说明.md，可直接按第三节导入
#
# 环境自适应（--mode auto 默认）：
#   * 容器在跑 → 走 docker compose exec，用容器内的 python3.11 与 sqlite3
#   * 没有容器（裸机 / 未装 Docker）→ 用宿主 python3 直接读 database/market_data.db
#   两条路径产出完全相同的包结构：market_data_export_<时间戳>.tar.gz 内含
#   market_data.db + manifest.json（分发版另含 导入说明.md）。
#
# 用法：
#   scripts/ops/backup_snapshot.sh                  # 标准备份 → data/backups/
#   scripts/ops/backup_snapshot.sh --dist           # 分发迁移包 → backup/（剔除凭据，含导入说明）
#   scripts/ops/backup_snapshot.sh --out /mnt/bak   # 输出到异地挂载点
#   scripts/ops/backup_snapshot.sh --stamp 20261206_2110 --keep-days 30
#   scripts/ops/backup_snapshot.sh --mode local     # 强制裸机模式（不查 Docker）
#
# 环境变量（等价于同名参数，cron 里沿用老习惯）：
#   KEEP_DAYS=14  SERVICE=market-data  BACKUP_DIR=<out>  PYTHON=python3.11
#
# 退出码：0 成功 / 1 导出、校验或打包失败 / 2 已有实例在跑 / 3 环境不具备 / 4 同名包已存在
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

SERVICE="${SERVICE:-market-data}"
KEEP_DAYS="${KEEP_DAYS:-14}"
MODE="${MODE:-auto}"
DIST=0
OUT=""
STAMP=""
SOURCE=""
ROTATE=1

usage() { sed -n '2,30p' "$0" | sed 's/^# \{0,1\}//'; }

while (( $# )); do
  case "$1" in
    --dist)      DIST=1; shift ;;
    --out)       OUT="${2:?--out 需要目录}"; shift 2 ;;
    --stamp)     STAMP="${2:?--stamp 需要时间戳}"; shift 2 ;;
    --keep-days) KEEP_DAYS="${2:?--keep-days 需要天数}"; shift 2 ;;
    --mode)      MODE="${2:?--mode 需要 auto|docker|local}"; shift 2 ;;
    --source)    SOURCE="${2:?--source 需要库路径}"; shift 2 ;;
    --no-rotate) ROTATE=0; shift ;;
    -h|--help)   usage; exit 0 ;;
    *)           echo "未知参数：$1（--help 查看用法）" >&2; exit 64 ;;
  esac
done

# 暂存与打包固定落在 data/backups（容器内 /app/data/backups）；--out 指向别处时打包后搬移
WORK_DIR="${BACKUP_DIR:-$ROOT/data/backups}"
CT_WORK_DIR="${CONTAINER_BACKUP_DIR:-/app/data/backups}"

if [[ -z $OUT ]]; then
  if (( DIST )); then OUT="$ROOT/backup"; else OUT="$WORK_DIR"; fi
fi
[[ -z $STAMP ]] && { if (( DIST )); then STAMP="$(date +%Y%m%d)"; else STAMP="$(date +%Y%m%d_%H%M%S)"; fi; }

PKG_NAME="market_data_export_${STAMP}.tar.gz"
STAGE_HOST="$WORK_DIR/$STAMP"
PART_HOST="$WORK_DIR/$PKG_NAME.part"
PKG="$OUT/$PKG_NAME"

log() { printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"; }
die() { local code="${2:-1}"; log "ERROR: $1"; exit "$code"; }
# 宿主路径 → 容器路径（仅 docker 模式下 WORK_DIR 有映射）
cpath() { if [[ $MODE_ACTIVE == docker ]]; then printf '%s' "${1/$WORK_DIR/$CT_WORK_DIR}"; else printf '%s' "$1"; fi; }
run() { if [[ $MODE_ACTIVE == docker ]]; then docker compose exec -T -u "$(id -u):$(id -g)" "$SERVICE" "$@"; else "$@"; fi; }

pick_python() {
  local cand
  for cand in "${PYTHON:-}" python3.11 python3; do
    [[ -n $cand ]] && command -v "$cand" >/dev/null 2>&1 && { printf '%s' "$cand"; return 0; }
  done
  return 1
}

mkdir -p "$WORK_DIR" "$OUT"

# 失败只清理本轮自己的半截包；已校验的成品与暂存目录一律不动
on_exit() {
  local rc=$?
  if (( rc != 0 )) && [[ -f $PART_HOST ]]; then
    rm -f "$PART_HOST"
    log "已删除不完整的备份包 $PKG_NAME.part"
  fi
  exit "$rc"
}
trap on_exit EXIT

# 单实例：锁在暂存目录旁，跨 --out 也只有一个实例能抓库
exec 9>"$WORK_DIR/.backup.lock"
flock -n 9 || die "上一轮备份仍在运行，跳过本次" 2

# ---- 选执行环境 ----
case "$MODE" in
  docker|local) MODE_ACTIVE="$MODE" ;;
  auto)
    if command -v docker >/dev/null 2>&1 \
       && docker compose ps --status running --services 2>/dev/null | grep -qx -- "$SERVICE"; then
      MODE_ACTIVE=docker
    elif [[ -f $ROOT/database/market_data.db ]]; then
      MODE_ACTIVE=local
    else
      die "既没有运行中的 $SERVICE 容器，也没有 database/market_data.db；先 docker compose up -d 或指定 --source" 3
    fi
    ;;
  *) die "--mode 只接受 auto|docker|local" 3 ;;
esac

if [[ $MODE_ACTIVE == docker ]] && ! docker compose ps --status running --services 2>/dev/null | grep -qx -- "$SERVICE"; then
  die "compose 服务 $SERVICE 未运行；docker compose up -d 后重试，或改用 --mode local" 3
fi
if [[ $MODE_ACTIVE == local ]]; then
  [[ -f ${SOURCE:-$ROOT/database/market_data.db} ]] \
    || die "找不到源库 ${SOURCE:-$ROOT/database/market_data.db}；用 --source 指定" 3
fi

# 执行环境里的解释器：容器固定 python3.11；宿主要求 3.11 优先，退化到 python3
if [[ $MODE_ACTIVE == docker ]]; then
  PY="python3.11"
  # 镜像按 COPY . . 打包，拉代码后不重建就会缺新脚本——这里给出可执行的提示而不是含糊报错
  docker compose exec -T "$SERVICE" test -f scripts/ops/finalize_snapshot.py \
    || die "容器内缺 scripts/ops/finalize_snapshot.py：镜像还是旧代码，先 docker compose up -d --build 再备份" 3
else
  PY="$(pick_python)" || die "宿主机找不到 python3 / python3.11；裸机模式必须先装 Python 3.11" 3
fi

[[ -e $PKG ]] && die "同名备份包已存在：$PKG（先删除或换 --stamp）" 4
[[ -e $STAGE_HOST ]] && die "同名暂存目录已存在：$STAGE_HOST（可能是上次失败残留，人工确认后删除）" 4

log "开始备份：$PKG_NAME（模式 $MODE_ACTIVE，保留 $KEEP_DAYS 天）"

# ---- 1. 一致性导出 ----
mkdir -p "$STAGE_HOST"
log "导出快照 → $(cpath "$STAGE_HOST")"
if [[ $MODE_ACTIVE == docker ]]; then
  docker compose exec -T -u "$(id -u):$(id -g)" "$SERVICE" \
    python3.11 scripts/ops/export_db.py --out "$(cpath "$STAGE_HOST")" --no-sql >/dev/null
else
  run "$PY" scripts/ops/export_db.py --source "${SOURCE:-$ROOT/database/market_data.db}" \
    --out "$STAGE_HOST" --no-sql >/dev/null
fi

# ---- 2. 校验（分发版先收缩再校验，清单随之重算） ----
log "校验快照（sha256 / integrity_check / 行数）"
fin_args=("$(cpath "$STAGE_HOST")")
(( DIST )) && fin_args+=(--dist)
run "$PY" scripts/ops/finalize_snapshot.py "${fin_args[@]}" || die "三项校验未全部通过，未打包；暂存目录 $STAGE_HOST 保留供排查" 1

# ---- 3. 打包（原子落盘，内存里直接写 .part） ----
members=(market_data.db manifest.json)
# 分发版加 market_data_export/ 前缀：解压后正好是第三节 `cp market_data_export/market_data.db ...` 的形状
xform=()
if (( DIST )); then
  members+=(导入说明.md)
  xform=(--transform 's|^|market_data_export/|')
fi
log "打包 → $PKG_NAME"
if [[ $MODE_ACTIVE == docker ]]; then
  docker compose exec -T -u "$(id -u):$(id -g)" "$SERVICE" \
    tar -czf "$(cpath "$PART_HOST")" -C "$(cpath "$STAGE_HOST")" "${xform[@]}" "${members[@]}"
else
  tar -czf "$PART_HOST" -C "$STAGE_HOST" "${xform[@]}" "${members[@]}"
fi
[[ -s $PART_HOST ]] || die "打包失败：$PART_HOST 不存在或为空" 1

mv -f "$PART_HOST" "$PKG"
rm -rf "$STAGE_HOST"

# ---- 4. 轮转（仅标准备份；分发版按日期命名，人工管理） ----
if (( ROTATE && ! DIST )); then
  find "$OUT" -maxdepth 1 -type f -name 'market_data_export_*_*.tar.gz' \
    -mtime +"$KEEP_DAYS" -print -delete | sed 's/^/  轮转删除 /'
fi
# 清理校验失败留下的暂存目录（标准 20261206_211530 / 分发 20261206）
find "$WORK_DIR" -maxdepth 1 -type d -regextype posix-extended \
  -regex '.*/[0-9]{8}(_[0-9]{6})?' -mtime +2 -exec rm -rf {} + 2>/dev/null || true

size="$(du -h "$PKG" | cut -f1)"
kept="$(find "$OUT" -maxdepth 1 -type f -name 'market_data_export_*.tar.gz' | wc -l)"
(( DIST )) && log "分发版已生成：可直接按 backup/导入操作说明.md 第三节导入"
log "完成：$PKG_NAME（$size），$OUT 现有 $kept 份"
