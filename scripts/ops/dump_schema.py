#!/usr/bin/env python3
"""从运行中的 SQLite 导出完整表结构与元数据，生成数据字典。

产物：
  docs/数据字典.md        人读：分组导航 + 逐表字段表 + 索引 + 触发器
  docs/schema_snapshot.json  机读：结构快照，可用于版本间 diff

设计：
- 只读打开（mode=ro），不写任何业务表；
- 结构与统计全部现取（pragma / dbstat / count），不硬编码行数与体积；
- 表用途、字段释义、索引用途维护在下方 NOTES/INDEXES 里，改 schema 时只补这里；
- 依赖标准库，裸机与容器内都能跑：python3 scripts/ops/dump_schema.py

用法：
  python3 scripts/ops/dump_schema.py                    # 默认读 database/market_data.db
  python3 scripts/ops/dump_schema.py --db /path/x.db --out docs/数据字典.md
  python3 scripts/ops/dump_schema.py --json-only        # 只出快照
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = ROOT / "database" / "market_data.db"
DEFAULT_MD = ROOT / "docs" / "数据字典.md"
DEFAULT_JSON = ROOT / "docs" / "schema_snapshot.json"

# 表用途、字段释义、索引用途全部来自包内单一真相源（与 Web「数据资产」模块共用）
sys.path.insert(0, str(ROOT))

from market_data.schema_catalog import (  # noqa: E402 - 需先把仓库根加入 sys.path
    COMMON_COLUMNS,
    DATE_COLUMNS,
    GROUPS,
    INDEXES,
    TABLES,
    TRIGGER_NOTE,
)
# ---------------------------------------------------------------- 提取
def _index_detail(conn: sqlite3.Connection, table: str) -> list[dict]:
    out = []
    for row in conn.execute(f'PRAGMA index_list("{table}")'):
        name, unique, origin = row[1], bool(row[2]), row[3]
        if name.startswith("sqlite_autoindex_"):
            # 主键 / UNIQUE 约束自动创建，已在字段表里体现，不单独列为索引
            continue
        cols = [r[2] for r in conn.execute(f'PRAGMA index_info("{name}")') if r[2] is not None]
        sql = conn.execute("SELECT sql FROM sqlite_master WHERE name = ?", (name,)).fetchone()
        where = ""
        if sql and sql[0] and " WHERE " in sql[0]:
            where = " ".join(sql[0].split(" WHERE ", 1)[1].split())
        out.append({
            "name": name,
            "unique": unique,
            "origin": origin,          # c=CREATE INDEX, u=UNIQUE 约束, pk=主键
            "columns": cols,
            "where": where,
        })
    return sorted(out, key=lambda x: (x["origin"] != "pk", x["name"]))


def _table_bytes(conn: sqlite3.Connection) -> dict[str, int]:
    try:
        return {r[0]: r[1] for r in conn.execute(
            "SELECT name, SUM(pgsize) FROM dbstat GROUP BY name")}
    except sqlite3.Error:
        return {}


def collect(db: Path) -> dict:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        names = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        bytes_map = _table_bytes(conn)
        tables = {}
        for t in names:
            cols = [dict(r) for r in conn.execute(f'PRAGMA table_info("{t}")')]
            idxs = _index_detail(conn, t)
            # UNIQUE 约束（含 SQLite 自动建的 sqlite_autoindex_*）要看完整索引清单
            idx_all = list(conn.execute(f'PRAGMA index_list("{t}")'))
            uniq_cols = set()
            for r in idx_all:
                if r[2]:
                    for ir in conn.execute(f'PRAGMA index_info("{r[1]}")'):
                        if ir[2]:
                            uniq_cols.add(ir[2])
            rows = conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]

            span = None
            colnames = [c["name"] for c in cols]
            for cand in DATE_COLUMNS:
                if cand in colnames:
                    mn, mx = conn.execute(f'SELECT MIN("{cand}"), MAX("{cand}") FROM "{t}"').fetchone()
                    if mn is not None:
                        span = {"column": cand, "min": mn, "max": mx}
                    break

            size = bytes_map.get(t, 0) + sum(bytes_map.get(r[1], 0) for r in idx_all)
            tables[t] = {
                "rows": rows,
                "size_bytes": size,
                "columns": cols,
                "indexes": idxs,
                "unique_columns": sorted(uniq_cols),
                "span": span,
            }

        triggers = [dict(r) for r in conn.execute(
            "SELECT name, tbl_name, sql FROM sqlite_master WHERE type='trigger' ORDER BY tbl_name")]
        meta = {}
        try:
            meta = {r[0]: r[1] for r in conn.execute("SELECT key, value FROM meta")}
        except sqlite3.Error:
            pass

        page = conn.execute("PRAGMA page_size").fetchone()[0]
        pages = conn.execute("PRAGMA page_count").fetchone()[0]
        freelist = conn.execute("PRAGMA freelist_count").fetchone()[0]
        journal = conn.execute("PRAGMA journal_mode").fetchone()[0]
        enc = conn.execute("PRAGMA encoding").fetchone()[0]
        fk = conn.execute("PRAGMA foreign_keys").fetchone()[0]
    finally:
        conn.close()

    return {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "database": str(db),
        "file_bytes": db.stat().st_size,
        "page_size": page,
        "page_count": pages,
        "freelist_pages": freelist,
        "journal_mode": journal,
        "encoding": enc,
        "foreign_keys_on": bool(fk),
        "schema_version": meta.get("schema_version"),
        "data_version": meta.get("data_version"),
        "meta": meta,
        "tables": tables,
        "triggers": triggers,
        "index_count": sum(len(v["indexes"]) for v in tables.values()),
    }


# ---------------------------------------------------------------- 渲染
def _fmt_bytes(n: int) -> str:
    if n >= 1048576:
        return f"{n / 1048576:.2f} MiB"
    if n >= 1024:
        return f"{n / 1024:.0f} KiB"
    return f"{n} B"


def _esc(s: str) -> str:
    return (s or "").replace("|", "\\|").replace("\n", " ")


def _type_cell(col: dict, table: dict) -> str:
    parts = [col["type"]] if col["type"] else []
    flags = []
    if col["pk"]:
        flags.append("PK")
    elif col["notnull"]:
        flags.append("NOT NULL")
    if col["dflt_value"] is not None:
        flags.append(f"DEFAULT {col['dflt_value']}")
    if not col["pk"] and col["name"] in table["unique_columns"]:
        flags.append("UNIQUE")
    return " / ".join(parts + flags) or "—"


def render_md(data: dict) -> str:
    tables = data["tables"]
    today = data["generated_at"]
    total_rows = sum(v["rows"] for v in tables.values())
    L: list[str] = []

    L.append("# 数据库表结构与元数据")
    L.append("")
    L.append(f"> 由 `scripts/ops/dump_schema.py` 从运行库直接提取，生成于 **{today}**。"
             "结构与统计每次现取，字段释义来自 `market_data/schema_catalog.py`（与「数据资产」模块共用）；改表后重跑即可，不要手改本文件。")
    L.append("")
    L.append(f"库文件 `{Path(data['database']).name}`，{_fmt_bytes(data['file_bytes'])}，"
             f"{len(tables)} 张表 / {data['index_count']} 个索引 / {len(data['triggers'])} 个触发器，"
             f"共 **{total_rows:,} 行**。")
    L.append("")

    L.append("## 一、总览")
    L.append("")
    L.append("| 项 | 值 |")
    L.append("|---|---|")
    L.append(f"| 库文件 | `{Path(data['database']).name}`（{_fmt_bytes(data['file_bytes'])}） |")
    L.append(f"| 页 | {data['page_size']} B × {data['page_count']:,} 页，空闲 {data['freelist_pages']:,} 页 |")
    L.append(f"| 日志模式 | `{data['journal_mode']}` |")
    L.append(f"| 编码 | `{data['encoding']}` |")
    L.append(f"| 外键约束 | {'开启' if data['foreign_keys_on'] else '关闭（本库不使用外键）'} |")
    L.append(f"| schema_version | `{data['schema_version']}` |")
    L.append(f"| data_version | `{data['data_version']}`（缓存失效水位，写入即自增） |")
    L.append(f"| 表 / 索引 / 触发器 | {len(tables)} / {data['index_count']} / {len(data['triggers'])} |")
    L.append(f"| 总行数 | {total_rows:,} |")
    L.append("")

    L.append("### 分组")
    L.append("")
    L.append("| 分组 | 表 | 行数 | 体积 |")
    L.append("|---|---|---:|---:|")
    for g in GROUPS:
        gname, gdesc, glist = g["name"], g["desc"], g["tables"]
        present = [t for t in glist if t in tables]
        if not present:
            continue
        r = sum(tables[t]["rows"] for t in present)
        b = sum(tables[t]["size_bytes"] for t in present)
        L.append(f"| {gname} | {len(present)} 张 | {r:,} | {_fmt_bytes(b)} |")
    L.append("")

    L.append("### 体积 Top 10")
    L.append("")
    L.append("| 表 | 行数 | 体积（含索引） |")
    L.append("|---|---:|---:|")
    for t, v in sorted(tables.items(), key=lambda kv: -kv[1]["size_bytes"])[:10]:
        L.append(f"| `{t}` | {v['rows']:,} | {_fmt_bytes(v['size_bytes'])} |")
    L.append("")

    L.append("### 数据覆盖区间")
    L.append("")
    L.append("| 表 | 日期列 | 最早 | 最晚 | 行数 |")
    L.append("|---|---|---|---|---:|")
    for g in GROUPS:
        gname, glist = g["name"], g["tables"]
        for t in glist:
            v = tables.get(t)
            if not v or not v["span"]:
                continue
            s = v["span"]
            L.append(f"| `{t}` | `{s['column']}` | {s['min']} | {s['max']} | {v['rows']:,} |")
    L.append("")

    L.append("## 二、公共字段约定")
    L.append("")
    L.append("多数采集表共享下面几个字段，逐表不再重复解释：")
    L.append("")
    L.append("| 字段 | 含义 |")
    L.append("|---|---|")
    for k, v in COMMON_COLUMNS.items():
        L.append(f"| `{k}` | {_esc(v)} |")
    L.append("")
    L.append("`biz_key` 不是业务主键的别名，而是**幂等写入用的哈希键**：由代码里的业务字段拼成，"
             "`INSERT ... ON CONFLICT(biz_key) DO UPDATE` 靠它判断「这行是否已存在」。因此它不参与业务查询，"
             "查询走 `code` / `trade_date` 等真实字段上的索引。")
    L.append("")
    L.append("**分层**：ODS（采集原样落库）→ 交易层汇合为 `trade_observation` → DWS（窗口函数算好的宽表）"
             "→ ADS（结果快照）。下游只读上游，采集层不回写汇总表。")
    L.append("")

    L.append("## 三、逐表结构")
    L.append("")
    for g in GROUPS:
        gname, gdesc, glist = g["name"], g["desc"], g["tables"]
        present = [t for t in glist if t in tables]
        if not present:
            continue
        L.append(f"### {gname}")
        L.append("")
        L.append(f"*{gdesc}*")
        L.append("")
        for t in present:
            v = tables[t]
            info = TABLES.get(t, {})
            L.append(f"#### `{t}`")
            L.append("")
            if info.get("purpose"):
                L.append(info["purpose"])
                L.append("")
            pk = [c["name"] for c in v["columns"] if c["pk"]]
            span = v["span"]
            L.append("| 项 | 值 |")
            L.append("|---|---|")
            L.append(f"| 行数 | {v['rows']:,} |")
            L.append(f"| 体积 | {_fmt_bytes(v['size_bytes'])}（含索引） |")
            L.append(f"| 主键 | {', '.join(f'`{c}`' for c in pk) if pk else '—'} |")
            if span:
                L.append(f"| 数据范围 | {span['min']} → {span['max']}（`{span['column']}`） |")
            L.append("")
            if info.get("note"):
                L.append(f"> {info['note']}")
                L.append("")
            L.append("| 字段 | 类型 / 约束 | 说明 |")
            L.append("|---|---|---|")
            for c in v["columns"]:
                desc = info.get("columns", {}).get(c["name"]) or COMMON_COLUMNS.get(c["name"], "")
                L.append(f"| `{c['name']}` | {_type_cell(c, v)} | {_esc(desc)} |")
            L.append("")
            user_idx = [i for i in v["indexes"] if i["origin"] != "pk" and not i["unique"]]
            uniq_idx = [i for i in v["indexes"] if i["unique"] or i["origin"] == "u"]
            if user_idx or uniq_idx:
                L.append("索引：")
                L.append("")
                for i in v["indexes"]:
                    if i["origin"] == "pk":
                        continue
                    cols = ", ".join(f"`{c}`" for c in i["columns"])
                    if i["where"]:
                        kind = "部分索引"
                    elif i["unique"]:
                        kind = "唯一"
                    else:
                        kind = "普通"
                    where = f"，条件 `{_esc(i['where'])}`" if i["where"] else ""
                    note = INDEXES.get(i["name"], "")
                    L.append(f"- `{i['name']}`（{kind}）：{cols}{where}" + (f" —— {note}" if note else ""))
                L.append("")
            trig = [tr for tr in data["triggers"] if tr["tbl_name"] == t]
            if trig:
                L.append("触发器：" + "，".join(f"`{tr['name']}`" for tr in trig))
                L.append("")

    L.append("## 四、触发器")
    L.append("")
    L.append(f"{len(data['triggers'])} 个触发器全部是 AFTER INSERT 型，作用一致：把新增行记进 `new_row_log`。")
    L.append("")
    L.append(TRIGGER_NOTE)
    L.append("")
    L.append("| 触发器 | 监听表 | 写入的分类 | code 取值 |")
    L.append("|---|---|---|---|")
    cat_map = {"trg_macro_new_row": "宏观", "trg_etf_new_row": "ETF", "trg_index_new_row": "指数",
               "trg_tex_new_row": "交易", "trg_tmargin_new_row": "交易", "trg_tsnap_new_row": "交易",
               "trg_tbreadth_new_row": "交易", "trg_tcongestion_new_row": "交易", "trg_trisk_new_row": "交易"}
    for tr in data["triggers"]:
        name = tr["name"]
        detail = ""
        sql = tr["sql"] or ""
        if "NEW.code" in sql:
            detail = "NEW.code（标的代码）"
        elif "'snapshot'" in sql:
            detail = "`snapshot`（固定字面量）"
        for lit in ("'exchange'", "'margin'", "'breadth'", "'congestion'", "'risk_premium'"):
            if lit in sql:
                detail = f"`{lit.strip(chr(39))}`（固定字面量）"
        L.append(f"| `{name}` | `{tr['tbl_name']}` | {cat_map.get(name, '—')} | {detail} |")
    L.append("")
    L.append("口径影响：`collection_stat.rows` 统计接口返回行数（含覆盖写），"
             "`new_row_log` 只记真实新增。看板「当日净新增」读后者，两者不一致是正常的。")
    L.append("")

    L.append("## 五、运维要点")
    L.append("")
    L.append("| 场景 | 做法 |")
    L.append("|---|---|")
    L.append("| 备份 | `scripts/ops/backup_snapshot.sh`，走 SQLite backup API，自动合并 WAL |")
    L.append("| 恢复 | 停容器 → 删 `-wal`/`-shm` → 覆盖 `.db` → 起容器（见 `backup/导入操作说明.md` 第八节） |")
    L.append("| 分发 | `--dist` 会剔除 `app_user` / `app_session` / `api_timing` / `new_row_log` 并 VACUUM |")
    L.append("| 体积治理 | `VACUUM` 回收空闲页；`api_timing` 只留 3 天；`new_row_log` 与 `interface_run` 可按月归档 |")
    L.append("| 缓存失效 | 改业务数据后 `meta.data_version` 自增，ADS 旧快照自然失效，无需手动清表 |")
    L.append("| 改表结构 | 只允许 `ALTER TABLE ADD COLUMN`（`core.py` 的 `_ensure_column`），不重建表、不删原数据 |")
    L.append("")
    L.append("> 本库不使用外键（`PRAGMA foreign_keys` 关闭），表间关系全靠约定：`app_session.user_id → app_user.id`、"
             "`interface_run.run_id → collection_stat.run_id`、`dws_etf_period.code → dws_etf_code_daily.code`。"
             "删除父行不会级联，清理时要自己保证一致性。")
    L.append("")

    return "\n".join(L)


def main() -> int:
    ap = argparse.ArgumentParser(description="导出 SQLite 表结构与元数据")
    ap.add_argument("--db", default=str(DEFAULT_DB), help="库路径")
    ap.add_argument("--out", default=str(DEFAULT_MD), help="Markdown 输出路径")
    ap.add_argument("--json", default=str(DEFAULT_JSON), help="JSON 快照输出路径")
    ap.add_argument("--json-only", action="store_true", help="只写 JSON 快照")
    ap.add_argument("--stdout", action="store_true", help="输出到标准输出，不写文件")
    args = ap.parse_args()

    db = Path(args.db)
    if not db.exists():
        print(f"库不存在：{db}", file=sys.stderr)
        return 3

    data = collect(db)
    if args.stdout:
        try:
            sys.stdout.write(render_md(data))
        except BrokenPipeError:      # `| head` 提前关闭管道属正常用法
            sys.stdout = open(os.devnull, "w")  # noqa: SIM115 - 进程即将退出
        return 0

    if not args.json_only:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(render_md(data), encoding="utf-8")
        print(f"已写 {out}（{len(data['tables'])} 表 / {data['index_count']} 索引）")

    if args.json:
        jp = Path(args.json)
        jp.parent.mkdir(parents=True, exist_ok=True)
        jp.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        print(f"已写 {jp}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())