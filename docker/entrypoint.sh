#!/bin/sh
# 容器入口：只做目录准备与进程启动，绝不清理/覆盖任何采集原数据。
set -e

PORT="${PORT:-8000}"

# 两个持久化挂载点：
#   宿主机 ./database -> 容器 /app/database  （仅 SQLite 主库及 WAL）
#   宿主机 ./data     -> 容器 /app/data      （导出、监控历史、报告、日志、备份包）
mkdir -p /app/database /app/data/monitor /app/data/exports

# 若用户把迁移包里的 market_data.db 预先放进 ./database，下面不会碰它；
# 只有目录为空时，系统才会按自身初始化逻辑新建空库。
echo "[entrypoint] 数据库 /app/database，数据目录 /app/data，监听端口 ${PORT}，时区 ${TZ:-Asia/Shanghai}"

exec python3.11 -u -m market_data.entrypoints.web --host 0.0.0.0 --port "${PORT}"
