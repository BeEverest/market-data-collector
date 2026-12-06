"""备份快照的校验 / 收缩 / 分发封装（供 backup_snapshot.sh 调用）。

职责三件：
1. 三项校验：sha256 与 manifest 一致、``PRAGMA integrity_check`` 为 ok、逐表行数与
   manifest 一致。任一不过即退出码 1，绝不产出"看起来成功"的包。
2. ``--dist``：剔除 4 张非业务表（登录 token / 密码哈希 / 接口耗时 / 变更流水）、
   VACUUM 收缩、重算 manifest，并写入与仓库 ``backup/导入操作说明.md`` 第三节口径
   一致的包内 ``导入说明.md``——分发出去就能直接按第三节导入。
3. ``--verify-only``：只校验不改动，用于事后复查某份旧备份。

用法：
    python3 scripts/ops/finalize_snapshot.py data/backups/20261206_2110
    python3 scripts/ops/finalize_snapshot.py data/backups/20261206_2110 --dist
    python3 scripts/ops/finalize_snapshot.py data/backups/20261206_2110 --verify-only

退出码：0 全部通过 / 1 校验失败或操作失败。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

# 分发版剔除项：凭据与压测/变更流水，随代码分发前必须清掉
DIST_EXCLUDE = ("app_session", "app_user", "api_timing", "new_row_log")
DIST_EXCLUDE_REASON = (
    "app_session=登录token / app_user=密码哈希 / api_timing=接口耗时 / new_row_log=变更流水"
)

IMPORT_DOC = """# 数据库迁移包说明

本目录是投研大盘数据采集系统的 SQLite 主库一致性快照，导出时间 `{exported_at}`。

## 包内文件

| 文件 | 用途 |
|---|---|
| `market_data.db` | **主交付物**。完整 SQLite 单文件快照（已切回 DELETE 日志模式，无 WAL 副作用），放到新环境的 `database/` 目录即可 |
| `manifest.json` | 导出时间、表行数、SHA256 校验和、完整性检查结果、本包剔除项 |
| `导入说明.md` | 本文件 |

校验命令：

```bash
python3 -c "import json,hashlib,pathlib;m=json.load(open('market_data_export/manifest.json'));h=hashlib.sha256(pathlib.Path('market_data_export/market_data.db').read_bytes()).hexdigest();print('OK' if h==m['snapshot_sha256'] else '校验失败')"
```

## 本包相对完整生产库的裁剪

为避免把登录凭据与压测/变更流水随代码分发，导出后剔除了 4 张非业务表（行数见 `manifest.json` 的 `excluded_tables`）：

| 表 | 剔除原因 |
|---|---|
| `app_session` | 有效登录 token |
| `app_user` | 密码哈希 |
| `api_timing` | 接口耗时明细（含历史压测记录） |
| `new_row_log` | 逐行变更流水 |

其余 {business_tables} 张业务表（宏观 / ETF / 指数 / 交易原始与派生 / 数仓分层 / 定时任务配置等）完整保留，共 {total_rows:,} 行，库 {size_mib:.1f} MiB。

> 新环境首次启动时，权限初始化会自动创建默认管理员 **admin / admin123**，登录后请立即修改密码；原环境的其他账号需要在新环境重新创建。

## 目录布局（先看这个）

新版本把数据库与运行数据分开放，Docker Compose 建两个挂载点：

| 宿主目录 | 容器路径 | 内容 |
|---|---|---|
| `./database` | `/app/database` | 仅 `market_data.db`（含 `-wal`/`-shm`） |
| `./data` | `/app/data` | 导出 `exports/`、监控 `monitor/`、`live_monitor.log`、报告、备份包 `backups/` |

两个目录都在 `.gitignore` 里，不进版本库；重建或升级容器不会删数据（bind mount，`docker compose down -v` 也不受影响）。

## 导入到 Docker 部署（推荐）

1. 新环境 clone 代码后，建两个挂载目录：
   ```bash
   mkdir -p database data
   ```
2. 把本包中的 `market_data.db` 复制到 `database/`：
   ```bash
   cp market_data_export/market_data.db database/market_data.db
   ```
3. 启动（`docker-compose.override.yml` 会自动带上守护容器 watchdog）：
   ```bash
   docker compose up -d --build
   ```
4. 验证：
   ```bash
   curl http://localhost:8000/api/health          # {{"status":"ok"}}
   docker compose ps                              # market-data 应 healthy
   docker compose exec -T market-data python3.11 -c \\
     "import sqlite3;c=sqlite3.connect('/app/database/market_data.db');print(c.execute('select count(*) from etf_observation').fetchone()[0])"
   ```
5. 浏览器打开 `http://localhost:8000/`，`admin / admin123` 登录，四个维度页签都能出图即迁移完成。

> 注意：**只复制 `market_data.db`**，不要把 `.tar.gz` 或任何 `-wal`/`-shm` 文件放进 `database/`。`.tar.gz` 属于归档产物，放 `data/backups/`；`-wal`/`-shm` 是运行期副产物，拷进来会让 SQLite 把旧事务重放到新库。

## 迁移完成后

- **挂日常备份**：`scripts/ops/backup_daily.sh` 已随仓库分发，`chmod +x` 后加 crontab `10 21 * * *`，产出落 `data/backups/`，默认保留 14 天。详见仓库 `backup/导入操作说明.md` 第 7 节。
- **公网访问**：本方案不再内置 ngrok 隧道，只监听宿主机端口（默认 8000，可用 `HOST_PORT=9000` 覆盖）。需要外网访问时在宿主机做反向代理（caddy/nginx + 域名证书）。
- **MCP 网关**：`MCP_URL` 环境变量可覆盖内网默认地址；新环境通常解析不了，未设置时涨跌家数会自动降级为新浪全A快照派生，不影响启动与看板。

## 数据保护约定

- 采集原表（`*_raw` / `*_observation` / `dw*` 等）只读导入，不做任何清理、删除、覆盖。
- 应用启动/重启为只读动作，不会清空数据，也不会触发采集。
- 采集与定时调度写入的仍是同一份挂载卷中的 SQLite（`database/market_data.db`）。
- 调度时刻、ETF/指数/交易配置的真相源是库内 `scheduler_config` 等表，`config.json` 只作镜像种子，**新环境无需重新配置**。
"""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _table_counts(conn: sqlite3.Connection) -> dict[str, int]:
    names = [
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
    ]
    counts: dict[str, int] = {}
    for name in names:
        try:
            counts[name] = int(conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0])
        except sqlite3.DatabaseError:
            counts[name] = -1
    return counts


def verify(stage: Path) -> dict:
    """三项校验；返回摘要，失败抛 RuntimeError（带逐项结果）。"""
    db = stage / "market_data.db"
    manifest_file = stage / "manifest.json"
    if not db.is_file():
        raise RuntimeError(f"快照不存在：{db}")
    if not manifest_file.is_file():
        raise RuntimeError(f"清单不存在：{manifest_file}")
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))

    digest = _sha256(db)
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        counts = _table_counts(conn)
    finally:
        conn.close()

    expected = manifest.get("tables", {})
    diff = {
        table: (want, counts.get(table, -1))
        for table, want in expected.items()
        if want >= 0 and counts.get(table, -1) != want
    }
    total = sum(v for v in counts.values() if v > 0)

    checks = {
        "sha256": digest == manifest.get("snapshot_sha256"),
        "integrity": integrity == "ok",
        "rows": not diff and total == manifest.get("total_rows", -1),
    }
    summary = {
        **checks,
        "size_mib": db.stat().st_size / 1048576,
        "total_rows": total,
        "row_diff": diff,
        "integrity_value": integrity,
    }
    return summary


def print_summary(summary: dict) -> None:
    for key in ("sha256", "integrity", "rows"):
        print(f"  {key:<10} {'OK' if summary[key] else 'FAIL'}")
    print(f"  size       {summary['size_mib']:.1f} MiB")
    print(f"  total_rows {summary['total_rows']}")
    if summary["row_diff"]:
        print(f"  行数不一致  {summary['row_diff']}")
    if not summary["integrity"]:
        print(f"  integrity   {summary['integrity_value']}")


def shrink(stage: Path) -> dict:
    """剔除 4 张非业务表 + VACUUM + 重算 manifest，返回新 manifest。"""
    db = stage / "market_data.db"
    manifest_file = stage / "manifest.json"
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))

    conn = sqlite3.connect(db)
    try:
        excluded: dict[str, int] = {}
        for table in DIST_EXCLUDE:
            try:
                excluded[table] = conn.execute(f'DELETE FROM "{table}"').rowcount
            except sqlite3.DatabaseError as exc:  # 表不存在时跳过，不阻断分发
                print(f"  WARN {table}: {exc}", file=sys.stderr)
                excluded[table] = -1
        conn.commit()
        conn.execute("VACUUM")
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        counts = _table_counts(conn)
    finally:
        conn.close()

    if integrity != "ok":
        raise RuntimeError(f"收缩后完整性校验失败：{integrity}")

    manifest.update(
        {
            "exported_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "snapshot_sha256": _sha256(db),
            "snapshot_size_bytes": db.stat().st_size,
            "integrity_check": integrity,
            "tables": counts,
            "total_rows": sum(v for v in counts.values() if v > 0),
            "excluded_tables": excluded,
            "excluded_reason": DIST_EXCLUDE_REASON,
        }
    )
    manifest_file.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def write_import_doc(stage: Path, manifest: dict) -> Path:
    """写出包内 导入说明.md，让分发包自带与仓库第三节一致的导入流程。"""
    business = sum(1 for t, n in manifest["tables"].items() if n > 0)
    text = IMPORT_DOC.format(
        exported_at=manifest.get("exported_at", "未知"),
        business_tables=business,
        total_rows=manifest.get("total_rows", 0),
        size_mib=manifest.get("snapshot_size_bytes", 0) / 1048576,
    )
    path = stage / "导入说明.md"
    path.write_text(text, encoding="utf-8")
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description="备份快照校验 / 收缩 / 生成分发说明")
    parser.add_argument("stage", help="包含 market_data.db 与 manifest.json 的目录")
    parser.add_argument("--dist", action="store_true", help="剔除敏感表 + VACUUM + 重算清单 + 生成导入说明")
    parser.add_argument("--verify-only", action="store_true", help="只校验，不改动快照")
    args = parser.parse_args()

    stage = Path(args.stage)
    try:
        if args.dist:
            manifest = shrink(stage)
            write_import_doc(stage, manifest)
        summary = verify(stage)
    except (RuntimeError, FileNotFoundError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print_summary(summary)
    if not all(summary[key] for key in ("sha256", "integrity", "rows")):
        return 1
    if args.dist:
        print("  dist       OK（已剔除 4 张非业务表并重算清单）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
