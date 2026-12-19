"""数据库可执行变更脚本测试：线上新增标准 18 列；旧 TinySoft 表重建并删除旧列。"""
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

OLD_MISSING_COLUMNS = [
    "contract", "long_oi", "long_oi_chg", "short_oi", "short_oi_chg",
    "net_position", "futures_settle", "spot_close", "spot_change",
]
OLD_ONLY_COLUMNS = [
    "main_contract", "futures_price", "spot_price", "expiry_date", "days_to_expiry",
    "period_dividend", "adjusted_basis", "main_annual_basis_pct", "annual_basis_pct",
    "next_main_contract", "next_main_price", "next_main_basis", "next_main_expiry_date",
    "next_main_days_to_expiry", "next_main_period_dividend", "next_main_adjusted_basis",
    "next_main_annual_basis_pct",
]
SHARED_COLUMNS = [
    "biz_key", "trade_date", "variety", "variety_name", "spot_code",
    "basis", "source", "collected_at", "run_id",
]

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
            "INSERT INTO trade_index_futures_raw(biz_key, trade_date, variety, variety_name,"
            " spot_code, main_contract, futures_price, spot_price, basis, annual_basis_pct,"
            " source, collected_at, run_id)"
            " VALUES('IF_20261217', '2026-12-17', 'IF', '沪深300股指期货', '000300', 'IF2612',"
            " 4000.0, 4010.0, 10.0, 1.5, 'old-source', '2026-12-17 11:00:00', 'old-run')"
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


def test_legacy_db_rebuilt_to_exactly_18_columns_preserves_rows_and_logs(tmp_path, capsys):
    db = tmp_path / "market_data.db"
    _make_legacy_db(db)

    assert mig.main(["--db", str(db), "--apply"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["action"] == "rebuild"
    assert report["added_columns"] == OLD_MISSING_COLUMNS
    assert report["removed_columns"] == OLD_ONLY_COLUMNS
    assert report["copy_columns"] == SHARED_COLUMNS
    assert report["before_rows"] == 1 and report["after_rows"] == 1
    assert report["backup"] is None

    # 最终表恰好为标准 18 列，旧 TinySoft 列全部删除
    assert _columns(db) == mig.NEW_COLUMN_NAMES
    temp_table = "trade_index_futures_raw__v2"
    assert temp_table not in {name for _, name in _objects(db)}
    objs = _objects(db)
    assert ("index", "idx_tif_date") in objs
    assert ("trigger", "trg_tif_new_row") in objs
    assert _columns(db, "new_row_log")

    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    try:
        assert con.execute("SELECT COUNT(*) FROM trade_index_futures_raw").fetchone()[0] == 1
        row = con.execute("SELECT * FROM trade_index_futures_raw").fetchone()
        # 旧行保留：共有标准列值原样复制，新列为 NULL
        assert row["biz_key"] == "IF_20261217"
        assert row["variety_name"] == "沪深300股指期货" and row["spot_code"] == "000300"
        assert row["basis"] == 10.0
        assert row["source"] == "old-source" and row["run_id"] == "old-run"
        assert row["contract"] is None and row["long_oi"] is None

        # 旧 new_row_log 流水不清理
        logs = [tuple(r) for r in con.execute(
            "SELECT category, code FROM new_row_log ORDER BY id").fetchall()]
        assert logs.count(("交易", "index_futures")) == 2
        assert ("交易", "margin") in logs and ("宏观", "M1") in logs

        # 回补按 biz_key 幂等 upsert 覆盖新口径列
        con.execute(
            "INSERT INTO trade_index_futures_raw(biz_key, trade_date, variety, contract,"
            " long_oi, long_oi_chg, short_oi, short_oi_chg, net_position, futures_settle,"
            " spot_close, spot_change, basis, source, collected_at, run_id)"
            " VALUES('IF_20261217', '2026-12-17', 'IF', 'IF2612', 112113, 5684, 137263,"
            " 6208, -25150, 4426.60, 4507.39, 47.237, 80.793, 'new-source',"
            " '2026-12-18 15:10:00', 'new-run')"
            " ON CONFLICT(biz_key) DO UPDATE SET contract=excluded.contract,"
            " long_oi=excluded.long_oi, long_oi_chg=excluded.long_oi_chg,"
            " short_oi=excluded.short_oi, short_oi_chg=excluded.short_oi_chg,"
            " net_position=excluded.net_position, futures_settle=excluded.futures_settle,"
            " spot_close=excluded.spot_close, spot_change=excluded.spot_change,"
            " basis=excluded.basis, source=excluded.source,"
            " collected_at=excluded.collected_at, run_id=excluded.run_id"
        )
        con.execute(
            "INSERT INTO trade_index_futures_raw(biz_key, trade_date, variety, contract,"
            " long_oi, short_oi, collected_at, run_id)"
            " VALUES('IF_20261218', '2026-12-18', 'IF', 'IF2612', 1, 2,"
            " '2026-12-18 15:10:00', 'new-run-2')"
        )
        con.commit()
        assert con.execute("SELECT COUNT(*) FROM trade_index_futures_raw").fetchone()[0] == 2
        row = con.execute(
            "SELECT * FROM trade_index_futures_raw WHERE biz_key='IF_20261217'").fetchone()
        assert row["long_oi"] == 112113 and row["basis"] == 80.793
        # 触发器只对真正 INSERT 生效（ON CONFLICT UPDATE 不记新流水）
        assert con.execute(
            "SELECT COUNT(*) FROM new_row_log WHERE run_id='new-run'").fetchone()[0] == 0
        assert tuple(con.execute(
            "SELECT run_id, run_date, category, code FROM new_row_log"
            " WHERE run_id='new-run-2'").fetchone()) == (
                "new-run-2", "2026-12-18", "交易", "index_futures")
    finally:
        con.close()

    assert list(tmp_path.glob("market_data.db.bak-*")) == []


def test_default_is_dry_run_and_changes_nothing(tmp_path, capsys):
    db = tmp_path / "market_data.db"
    _make_legacy_db(db)
    before_objs = _objects(db)

    assert mig.main(["--db", str(db)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["dry_run"] is True
    assert report["action"] == "rebuild"
    assert report["added_columns"] == OLD_MISSING_COLUMNS
    assert report["removed_columns"] == OLD_ONLY_COLUMNS
    assert report["before_rows"] == 1 and report["after_rows"] is None

    assert "long_oi" not in _columns(db)
    assert "futures_price" in _columns(db)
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


def test_online_baseline_adds_table_without_touching_existing_data(tmp_path, capsys):
    """线上基线：已有表与 new_row_log 原样保留，仅新增域名期货表及索引/触发器。"""
    db = tmp_path / "online.db"
    con = sqlite3.connect(db)
    try:
        con.execute("CREATE TABLE trade_exchange_raw (biz_key TEXT PRIMARY KEY, trade_date TEXT)")
        con.execute("INSERT INTO trade_exchange_raw VALUES('EX_20261217', '2026-12-17')")
        con.execute(
            "CREATE TABLE new_row_log (id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT,"
            " run_date TEXT, category TEXT NOT NULL, code TEXT NOT NULL, collected_at TEXT)")
        con.execute("CREATE INDEX idx_newlog_date ON new_row_log(run_date, category)")
        con.execute("INSERT INTO new_row_log(run_id, run_date, category, code, collected_at)"
                    " VALUES('old', '2026-12-17', '交易', 'margin', 'x')")
        con.commit()
    finally:
        con.close()
    before = _objects(db)

    assert mig.main(["--db", str(db), "--apply"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["action"] == "create"
    assert report["before_rows"] is None and report["after_rows"] == 0
    assert report["added_columns"] == [] and report["removed_columns"] == []

    after = _objects(db)
    added = after - before
    assert {x for x in added if not x[1].startswith("sqlite_")} == {
        ("table", "trade_index_futures_raw"),
        ("index", "idx_tif_date"),
        ("trigger", "trg_tif_new_row"),
        ("table", "trade_index_futures_contract_raw"),
        ("index", "idx_tifc_contract_date"),
        ("index", "idx_tifc_date"),
    }
    assert before - after == set()
    assert _columns(db) == mig.NEW_COLUMN_NAMES
    assert _columns(db, "trade_index_futures_contract_raw") == mig.NEW_COLUMN_NAMES
    con = sqlite3.connect(db)
    try:
        assert con.execute("SELECT biz_key FROM trade_exchange_raw").fetchone()[0] == "EX_20261217"
        assert con.execute("SELECT run_id FROM new_row_log").fetchall() == [("old",)]
    finally:
        con.close()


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


def test_current_schema_creates_missing_contract_table(tmp_path, capsys):
    """已是标准主力表但缺全合约表（旧版本库）：ensure 补齐全合约表与索引。"""
    db = tmp_path / "market_data.db"
    sqlite3.connect(db).close()
    assert mig.main(["--db", str(db), "--apply"]) == 0
    capsys.readouterr()
    con = sqlite3.connect(db)
    try:
        con.execute("DROP TABLE trade_index_futures_contract_raw")
        con.execute(
            "INSERT INTO trade_index_futures_raw(biz_key, trade_date, variety, contract)"
            " VALUES('IF_20261218', '2026-12-18', 'IF', 'IF2612')"
        )
        con.commit()
    finally:
        con.close()

    assert mig.main(["--db", str(db), "--apply"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["action"] == "ensure"
    assert report["after_rows"] == 1
    assert _columns(db, "trade_index_futures_contract_raw") == mig.NEW_COLUMN_NAMES
    objs = _objects(db)
    assert ("index", "idx_tifc_contract_date") in objs
    assert ("index", "idx_tifc_date") in objs


def test_current_18_columns_with_extra_legacy_column_rebuilt(tmp_path, capsys):
    db = tmp_path / "extra.db"
    sqlite3.connect(db).close()
    assert mig.main(["--db", str(db), "--apply"]) == 0
    capsys.readouterr()
    con = sqlite3.connect(db)
    try:
        con.execute("ALTER TABLE trade_index_futures_raw ADD COLUMN futures_price REAL")
        con.execute(
            "INSERT INTO trade_index_futures_raw(biz_key, trade_date, variety, contract,"
            " long_oi, basis, futures_price)"
            " VALUES('IF_20261218', '2026-12-18', 'IF', 'IF2612', 100, 5.5, 4000.0)"
        )
        con.commit()
    finally:
        con.close()

    assert mig.main(["--db", str(db), "--apply"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["action"] == "rebuild"
    assert report["removed_columns"] == ["futures_price"]
    assert report["added_columns"] == []
    assert _columns(db) == mig.NEW_COLUMN_NAMES
    con = sqlite3.connect(db)
    try:
        row = con.execute(
            "SELECT contract, long_oi, basis FROM trade_index_futures_raw").fetchone()
        assert row == ("IF2612", 100, 5.5)
    finally:
        con.close()


def test_partial_schema_rebuilt_and_preserves_shared_values(tmp_path, capsys):
    db = tmp_path / "partial.db"
    con = sqlite3.connect(db)
    try:
        con.execute(
            "CREATE TABLE trade_index_futures_raw (biz_key TEXT PRIMARY KEY,"
            " trade_date TEXT, variety TEXT, long_oi INTEGER)")
        con.execute(
            "INSERT INTO trade_index_futures_raw VALUES('IF_20261218', '2026-12-18', 'IF', 5)")
        con.commit()
    finally:
        con.close()

    assert mig.main(["--db", str(db), "--apply"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["action"] == "rebuild"
    assert "long_oi" not in report["added_columns"]
    assert "contract" in report["added_columns"]
    assert report["removed_columns"] == []
    assert report["copy_columns"] == ["biz_key", "trade_date", "variety", "long_oi"]

    assert _columns(db) == mig.NEW_COLUMN_NAMES
    con = sqlite3.connect(db)
    try:
        row = con.execute(
            "SELECT biz_key, long_oi, contract FROM trade_index_futures_raw").fetchone()
        assert row == ("IF_20261218", 5, None)
    finally:
        con.close()


def test_unknown_schema_missing_base_columns_is_refused(tmp_path):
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


def test_backup_option_creates_consistent_backup(tmp_path, capsys):
    db = tmp_path / "market_data.db"
    backup_dir = tmp_path / "backups"
    _make_legacy_db(db)

    assert mig.main(["--db", str(db), "--apply", "--backup",
                     "--backup-dir", str(backup_dir)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["action"] == "rebuild"
    backup = Path(report["backup"])
    assert backup.parent == backup_dir and backup.is_file()
    # 备份保留迁移前完整旧结构（含旧 TinySoft 列）
    assert "futures_price" in _columns(backup) and "long_oi" not in _columns(backup)
    bcon = sqlite3.connect(backup)
    try:
        assert bcon.execute("SELECT COUNT(*) FROM trade_index_futures_raw").fetchone()[0] == 1
    finally:
        bcon.close()


def test_print_sql_shows_rebuild_and_no_log_delete(tmp_path, capsys):
    db = tmp_path / "market_data.db"
    _make_legacy_db(db)

    assert mig.main(["--db", str(db), "--print-sql"]) == 0
    sql_out = capsys.readouterr().out
    assert "CREATE TABLE trade_index_futures_raw__v2" in sql_out
    assert "INSERT INTO trade_index_futures_raw__v2" in sql_out
    assert "SELECT" in sql_out and "FROM trade_index_futures_raw" in sql_out
    assert "DROP TABLE trade_index_futures_raw" in sql_out
    assert "ALTER TABLE trade_index_futures_raw__v2 RENAME TO trade_index_futures_raw" in sql_out
    assert "CREATE INDEX IF NOT EXISTS idx_tif_date" in sql_out
    assert "CREATE TRIGGER IF NOT EXISTS trg_tif_new_row" in sql_out
    assert "DELETE FROM" not in sql_out
    assert "long_oi" not in _columns(db)
    assert list(tmp_path.glob("market_data.db.bak-*")) == []


def test_sql_file_creates_table_on_online_baseline_and_is_idempotent(tmp_path):
    """线上基线（无该表 + 已有 new_row_log）执行 SQL：新增标准 18 列表，可重复执行。"""
    sql_file = _SCRIPTS_OPS / "migrate_index_futures_schema.sql"
    db = tmp_path / "online.db"
    con = sqlite3.connect(db, isolation_level=None)
    try:
        con.execute(
            "CREATE TABLE new_row_log (id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT,"
            " run_date TEXT, category TEXT NOT NULL, code TEXT NOT NULL, collected_at TEXT)")
        con.execute("INSERT INTO new_row_log(run_id, run_date, category, code, collected_at)"
                    " VALUES('keep', '2026-12-17', '交易', 'margin', 'x')")
        sql = sql_file.read_text(encoding="utf-8")
        con.executescript(sql)
        # 幂等：重复执行不报错、不丢流水
        con.executescript(sql)

        assert _columns(db) == mig.NEW_COLUMN_NAMES
        assert _columns(db, "trade_index_futures_contract_raw") == mig.NEW_COLUMN_NAMES
        objs = _objects(db)
        assert ("index", "idx_tif_date") in objs
        assert ("trigger", "trg_tif_new_row") in objs
        assert ("index", "idx_tifc_contract_date") in objs
        assert ("index", "idx_tifc_date") in objs
        assert con.execute("SELECT COUNT(*) FROM new_row_log WHERE run_id='keep'").fetchone()[0] == 1

        con.execute(
            "INSERT INTO trade_index_futures_raw(biz_key, trade_date, variety, contract,"
            " long_oi, short_oi, collected_at, run_id)"
            " VALUES('IF_20261218', '2026-12-18', 'IF', 'IF2612', 1, 2,"
            " '2026-12-18 15:10:00', 'sql-run')")
        assert con.execute(
            "SELECT code FROM new_row_log WHERE run_id='sql-run'").fetchone()[0] == "index_futures"
    finally:
        con.close()
    assert list(tmp_path.glob("online.db.bak-*")) == []
