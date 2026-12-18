"""数据库可执行变更脚本测试：股指期货原始表结构迁移（旧 TinySoft 口径 → 中金所持仓+基差）。"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

_SCRIPTS_OPS = Path(__file__).resolve().parents[2] / "scripts" / "ops"
if str(_SCRIPTS_OPS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_OPS))

import migrate_index_futures_schema as mig  # noqa: E402


OLD_TABLE_DDL = """
CREATE TABLE trade_index_futures_raw (
    biz_key TEXT PRIMARY KEY,
    trade_date TEXT NOT NULL,
    variety TEXT NOT NULL,
    variety_name TEXT,
    spot_code TEXT,
    main_contract TEXT,
    futures_price REAL,
    spot_price REAL,
    basis REAL,
    expiry_date TEXT,
    days_to_expiry INTEGER,
    period_dividend REAL,
    adjusted_basis REAL,
    main_annual_basis_pct REAL,
    annual_basis_pct REAL,
    next_main_contract TEXT,
    next_main_price REAL,
    next_main_basis REAL,
    next_main_expiry_date TEXT,
    next_main_days_to_expiry INTEGER,
    next_main_period_dividend REAL,
    next_main_adjusted_basis REAL,
    next_main_annual_basis_pct REAL,
    source TEXT,
    collected_at TEXT,
    run_id TEXT
);
"""

NEW_ROW_LOG_DDL = """
CREATE TABLE new_row_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    run_date TEXT,
    category TEXT NOT NULL,
    code TEXT NOT NULL,
    collected_at TEXT
);
"""


def _make_legacy_db(path: Path) -> None:
    con = sqlite3.connect(path)
    try:
        con.executescript(OLD_TABLE_DDL + NEW_ROW_LOG_DDL)
        con.execute(
            "INSERT INTO trade_index_futures_raw(biz_key, trade_date, variety, main_contract,"
            " futures_price, spot_price, basis, source, collected_at, run_id)"
            " VALUES('IF_20261217', '2026-12-17', 'IF', 'IF2612', 4000.0, 4010.0, 10.0,"
            " 'old-source', '2026-12-17 11:00:00', 'old-run')"
        )
        con.executemany(
            "INSERT INTO new_row_log(run_id, run_date, category, code, collected_at)"
            " VALUES(?,?,?,?,?)",
            [
                ("old-run-1", "2026-12-17", "交易", "index_futures", "2026-12-17 11:00:00"),
                ("old-run-2", "2026-12-18", "交易", "index_futures", "2026-12-18 11:00:00"),
                ("old-run-3", "2026-12-18", "交易", "margin", "2026-12-18 11:00:00"),
                ("old-run-4", "2026-12-18", "宏观", "M1", "2026-12-18 11:00:00"),
            ],
        )
        con.commit()
    finally:
        con.close()


def _objects(db: Path) -> set[tuple[str, str]]:
    con = sqlite3.connect(db)
    try:
        return {(r[0], r[1]) for r in con.execute("SELECT type, name FROM sqlite_master")}
    finally:
        con.close()


def _columns(db: Path, table: str = "trade_index_futures_raw") -> list[str]:
    con = sqlite3.connect(db)
    try:
        return [r[1] for r in con.execute(f"PRAGMA table_info({table})")]
    finally:
        con.close()


def test_legacy_db_rebuilt_with_backup_and_old_log_cleaned(tmp_path):
    db = tmp_path / "market_data.db"
    _make_legacy_db(db)

    assert mig.main(["--db", str(db), "--apply"]) == 0

    assert _columns(db) == mig.NEW_COLUMN_NAMES
    objs = _objects(db)
    assert ("index", "idx_tif_date") in objs
    assert ("trigger", "trg_tif_new_row") in objs
    assert _columns(db, "new_row_log")

    con = sqlite3.connect(db)
    try:
        assert con.execute("SELECT COUNT(*) FROM trade_index_futures_raw").fetchone()[0] == 0
        remaining = con.execute("SELECT category, code FROM new_row_log ORDER BY id").fetchall()
        assert ("交易", "margin") in remaining
        assert ("宏观", "M1") in remaining
        assert ("交易", "index_futures") not in remaining

        # 新结构写入命中触发器，写入 new_row_log
        con.execute(
            "INSERT INTO trade_index_futures_raw(biz_key, trade_date, variety, contract,"
            " long_oi, short_oi, collected_at, run_id)"
            " VALUES('IF_20261218', '2026-12-18', 'IF', 'IF2612', 112113, 137263,"
            " '2026-12-18 15:10:00', 'new-run')"
        )
        con.commit()
        assert con.execute(
            "SELECT run_id, run_date, category, code FROM new_row_log WHERE run_id='new-run'"
        ).fetchone() == ("new-run", "2026-12-18", "交易", "index_futures")
    finally:
        con.close()

    # 重建前自动备份，备份保留旧表旧数据
    backups = list(tmp_path.glob("market_data.db.bak-*"))
    assert len(backups) == 1
    bcon = sqlite3.connect(backups[0])
    try:
        assert "long_oi" not in _columns(backups[0])
        assert bcon.execute("SELECT COUNT(*) FROM trade_index_futures_raw").fetchone()[0] == 1
    finally:
        bcon.close()


def test_default_is_dry_run_and_changes_nothing(tmp_path):
    db = tmp_path / "market_data.db"
    _make_legacy_db(db)
    before_objs = _objects(db)

    assert mig.main(["--db", str(db)]) == 0

    assert "long_oi" not in _columns(db)
    assert _objects(db) == before_objs
    con = sqlite3.connect(db)
    try:
        assert con.execute("SELECT COUNT(*) FROM trade_index_futures_raw").fetchone()[0] == 1
        assert con.execute(
            "SELECT COUNT(*) FROM new_row_log WHERE code='index_futures'").fetchone()[0] == 2
    finally:
        con.close()
    assert list(tmp_path.glob("market_data.db.bak-*")) == []


def test_fresh_db_creates_table_index_trigger(tmp_path):
    db = tmp_path / "fresh.db"
    sqlite3.connect(db).close()

    assert mig.main(["--db", str(db), "--apply"]) == 0

    assert _columns(db) == mig.NEW_COLUMN_NAMES
    objs = _objects(db)
    assert ("index", "idx_tif_date") in objs
    assert ("trigger", "trg_tif_new_row") in objs
    assert _columns(db, "new_row_log")
    assert list(tmp_path.glob("fresh.db.bak-*")) == []


def test_current_schema_is_noop_and_keeps_rows(tmp_path, capsys):
    db = tmp_path / "market_data.db"
    sqlite3.connect(db).close()
    assert mig.main(["--db", str(db), "--apply"]) == 0
    capsys.readouterr()

    con = sqlite3.connect(db)
    try:
        con.execute(
            "INSERT INTO trade_index_futures_raw(biz_key, trade_date, variety, contract)"
            " VALUES('IF_20261218', '2026-12-18', 'IF', 'IF2612')"
        )
        con.commit()
    finally:
        con.close()

    assert mig.main(["--db", str(db), "--apply"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["action"] == "noop"
    assert report["after_rows"] == 1
    assert report["backup"] is None
    assert list(tmp_path.glob("market_data.db.bak-*")) == []

    con = sqlite3.connect(db)
    try:
        assert con.execute("SELECT contract FROM trade_index_futures_raw").fetchone()[0] == "IF2612"
        # 幂等重跑后触发器仍可继续记录新增流水
        assert con.execute(
            "SELECT COUNT(*) FROM new_row_log WHERE code='index_futures'").fetchone()[0] == 1
    finally:
        con.close()


def test_current_schema_repairs_missing_trigger_and_index(tmp_path, capsys):
    db = tmp_path / "market_data.db"
    sqlite3.connect(db).close()
    assert mig.main(["--db", str(db), "--apply"]) == 0
    capsys.readouterr()

    con = sqlite3.connect(db)
    try:
        con.execute("DROP TRIGGER trg_tif_new_row")
        con.execute("DROP INDEX idx_tif_date")
        con.execute(
            "INSERT INTO trade_index_futures_raw(biz_key, trade_date, variety)"
            " VALUES('IF_20261218', '2026-12-18', 'IF')"
        )
        con.commit()
    finally:
        con.close()

    assert mig.main(["--db", str(db), "--apply"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["action"] == "ensure"
    assert report["after_rows"] == 1
    objs = _objects(db)
    assert ("index", "idx_tif_date") in objs
    assert ("trigger", "trg_tif_new_row") in objs


def test_unknown_partial_schema_is_refused(tmp_path):
    db = tmp_path / "partial.db"
    con = sqlite3.connect(db)
    try:
        con.execute("CREATE TABLE trade_index_futures_raw (biz_key TEXT PRIMARY KEY, long_oi INTEGER)")
        con.execute("INSERT INTO trade_index_futures_raw VALUES('IF_20261218', 1)")
        con.commit()
    finally:
        con.close()

    assert mig.main(["--db", str(db), "--apply"]) == 1
    assert _columns(db) == ["biz_key", "long_oi"]
    con = sqlite3.connect(db)
    try:
        assert con.execute("SELECT long_oi FROM trade_index_futures_raw").fetchone()[0] == 1
    finally:
        con.close()
    assert list(tmp_path.glob("partial.db.bak-*")) == []


def test_missing_db_file_returns_error(tmp_path):
    assert mig.main(["--db", str(tmp_path / "nope.db"), "--apply"]) == 1


def test_sql_file_migrates_legacy_db(tmp_path):
    sql_file = _SCRIPTS_OPS / "migrate_index_futures_schema.sql"
    db = tmp_path / "market_data.db"
    _make_legacy_db(db)

    con = sqlite3.connect(db)
    try:
        con.executescript(sql_file.read_text(encoding="utf-8"))
    finally:
        con.close()

    assert _columns(db) == mig.NEW_COLUMN_NAMES
    objs = _objects(db)
    assert ("index", "idx_tif_date") in objs
    assert ("trigger", "trg_tif_new_row") in objs
    con = sqlite3.connect(db)
    try:
        assert con.execute("SELECT COUNT(*) FROM trade_index_futures_raw").fetchone()[0] == 0
        remaining = con.execute("SELECT category, code FROM new_row_log").fetchall()
        assert ("交易", "margin") in remaining
        assert ("交易", "index_futures") not in remaining
        con.execute(
            "INSERT INTO trade_index_futures_raw(biz_key, trade_date, variety, collected_at, run_id)"
            " VALUES('IF_20261218', '2026-12-18', 'IF', '2026-12-18 15:10:00', 'sql-run')"
        )
        con.commit()
        assert con.execute(
            "SELECT code FROM new_row_log WHERE run_id='sql-run'").fetchone()[0] == "index_futures"
    finally:
        con.close()


def test_no_backup_and_print_sql(tmp_path, capsys):
    db = tmp_path / "market_data.db"
    _make_legacy_db(db)

    assert mig.main(["--db", str(db), "--apply", "--no-backup"]) == 0
    assert list(tmp_path.glob("market_data.db.bak-*")) == []

    db2 = tmp_path / "legacy2.db"
    _make_legacy_db(db2)
    capsys.readouterr()
    assert mig.main(["--db", str(db2), "--print-sql"]) == 0
    sql_out = capsys.readouterr().out
    assert "CREATE TABLE IF NOT EXISTS trade_index_futures_raw" in sql_out
    assert "DROP TABLE IF EXISTS trade_index_futures_raw" in sql_out
    assert "DELETE FROM new_row_log" in sql_out
    assert "long_oi" not in _columns(db2)
    assert list(tmp_path.glob("legacy2.db.bak-*")) == []
