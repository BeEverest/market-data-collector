"""2026-12-21 线上增量脚本测试：权益溢价多序列补列/回填 + 百分位派生表（纯标准库）。"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

_OPS = Path(__file__).resolve().parents[2] / "scripts" / "ops"
if str(_OPS) not in sys.path:
    sys.path.insert(0, str(_OPS))

import migrate_online_20261221 as online  # noqa: E402

SCRIPT = _OPS / "migrate_online_20261221.py"
OLD_COLUMNS = (
    "biz_key", "trade_date", "risk_premium", "ratio", "close", "ma70", "avg",
    "upper1std", "lower1std", "upper2std", "lower2std", "source", "collected_at", "run_id",
)


def _baseline(path: Path) -> None:
    """模拟 2026-12-20 线上基线：权益溢价单序列旧表（无 series_code/series_name）。"""
    conn = sqlite3.connect(str(path))
    conn.executescript("""
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        INSERT INTO meta VALUES ('data_version', '20');
        CREATE TABLE macro_observation (
            biz_key TEXT PRIMARY KEY, code TEXT, name TEXT, date TEXT, value REAL,
            unit TEXT, source TEXT, collected_at TEXT, run_id TEXT
        );
        INSERT INTO macro_observation VALUES
            ('CN_CPI_202611', 'CN_CPI', '国内 CPI', '2026-11', 1.5, '%', '国家统计局', 'x', 'old');
        CREATE TABLE trade_observation (
            biz_key TEXT PRIMARY KEY, risk_premium REAL, ratio REAL
        );
        INSERT INTO trade_observation VALUES ('2026-12-18', 6.04, 3.1);
        CREATE TABLE trade_risk_premium_raw (
            biz_key TEXT PRIMARY KEY,
            trade_date TEXT NOT NULL,
            risk_premium REAL,
            ratio REAL,
            close REAL,
            ma70 REAL,
            avg REAL,
            upper1std REAL,
            lower1std REAL,
            upper2std REAL,
            lower2std REAL,
            source TEXT,
            collected_at TEXT,
            run_id TEXT
        );
        CREATE INDEX idx_trisk_date ON trade_risk_premium_raw(trade_date DESC);
        INSERT INTO trade_risk_premium_raw VALUES
            ('RP_20261218', '2026-12-18', 6.04, 3.10, 3900.5, 3800.0, 5.80,
             6.20, 5.40, 6.60, 5.00, '韭圈儿', '2026-12-19 08:00:00', 'oldrun'),
            ('RP_20261217', '2026-12-17', 5.90, 3.00, 3880.0, 3790.0, 5.78,
             6.18, 5.38, 6.58, 4.98, '韭圈儿', '2026-12-18 08:00:00', 'oldrun');
    """)
    conn.commit()
    conn.close()


def _conn(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    return conn


def _report(capsys, argv: list[str]) -> tuple[int, dict]:
    capsys.readouterr()
    code = online.run(argv)
    text = capsys.readouterr().out
    start = text.find("{")
    assert start >= 0, text
    return code, json.loads(text[start:])


class TestOnlineIncremental20261221:
    def test_dry_run_does_not_modify(self, tmp_path, capsys):
        db = tmp_path / "market_data.db"
        _baseline(db)
        digest = db.read_bytes()
        code, report = _report(capsys, ["--db", str(db)])
        assert code == 0 and report["mode"] == "dry-run"
        assert report["action"] == "migrate"
        assert report["missing_raw_columns"] == ["series_code", "series_name"]
        assert report["pending_row_updates"] == 2
        assert report["pct_table_exists"] is False
        assert report["missing_indexes"] == [
            "idx_trisk_series_date", "uq_trisk_series_date",
            "uq_tpct_series_date", "idx_tpct_date"]
        assert report["after"] is None
        assert digest == db.read_bytes()
        conn = _conn(db)
        assert [c["name"] for c in online._columns(conn, online.RAW_TABLE)] == list(OLD_COLUMNS)
        assert not online._table_exists(conn, online.PCT_TABLE)
        conn.close()

    def test_apply_migrates_rows_tables_indexes_and_is_idempotent(self, tmp_path, capsys):
        db = tmp_path / "market_data.db"
        _baseline(db)
        code, report = _report(capsys, ["--db", str(db), "--apply"])
        assert code == 0 and report["ok"] is True
        assert report["action"] == "migrate"
        assert report["before"]["raw_row_count"] == 2
        assert report["before"]["raw_legacy_rows"] == 2
        assert report["before"]["pct_exists"] is False
        assert report["before"]["data_version"] == 20
        after = report["after"]
        assert after["raw_row_count"] == 2 and after["raw_legacy_rows"] == 0
        assert after["pct_exists"] is True and after["pct_row_count"] == 0
        assert after["data_version"] == 20  # 不推进数据版本
        assert set(online.RAW_COLUMNS) == set(after["raw_columns"])
        assert after["pct_columns"] == list(online.PCT_COLUMN_NAMES)
        assert all(c["ok"] for c in report["checks"])
        assert "rows_unchanged" in {c["name"] for c in report["checks"]}

        conn = _conn(db)
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM trade_risk_premium_raw ORDER BY trade_date")]
        assert [r["biz_key"] for r in rows] == [
            "EP_hs300_fed_20261217", "EP_hs300_fed_20261218"]
        assert all(r["series_code"] == "hs300_fed" for r in rows)
        assert all(r["series_name"] == online.DEFAULT_SERIES_NAME for r in rows)
        # 数值列与来源/采集时间原样保留
        assert rows[1]["risk_premium"] == 6.04 and rows[1]["close"] == 3900.5
        assert rows[1]["run_id"] == "oldrun" and rows[1]["source"] == "韭圈儿"
        assert conn.execute("SELECT COUNT(*) FROM macro_observation").fetchone()[0] == 1
        assert conn.execute("SELECT value FROM meta WHERE key='data_version'").fetchone()[0] == "20"
        assert online._index_snapshot(conn, online.RAW_TABLE, online.RAW_INDEXES) == {
            "idx_trisk_series_date": {"unique": False, "columns": ["series_code", "trade_date"]},
            "uq_trisk_series_date": {"unique": True, "columns": ["series_code", "trade_date"]},
        }
        assert online._index_snapshot(conn, online.PCT_TABLE, online.PCT_INDEXES) == {
            "uq_tpct_series_date": {"unique": True, "columns": ["series_code", "trade_date"]},
            "idx_tpct_date": {"unique": False, "columns": ["trade_date"]},
        }
        # 未触碰既有索引
        assert any(r["name"] == "idx_trisk_date" for r in conn.execute(
            "PRAGMA index_list(trade_risk_premium_raw)"))
        conn.close()

        # 重复 apply：noop，不改任何数据
        digest = db.read_bytes()
        code2, report2 = _report(capsys, ["--db", str(db), "--apply"])
        assert code2 == 0 and report2["ok"] is True
        assert report2["action"] == "noop"
        assert report2["missing_raw_columns"] == []
        assert report2["pending_row_updates"] == 0
        assert report2["missing_indexes"] == []
        assert report2["after"] == report2["before"]
        assert digest == db.read_bytes()

    def test_verify_fails_on_baseline_then_passes(self, tmp_path, capsys):
        db = tmp_path / "market_data.db"
        _baseline(db)
        code, report = _report(capsys, ["--db", str(db), "--verify"])
        assert code == 1 and report["ok"] is False
        failed = {c["name"] for c in report["checks"] if not c["ok"]}
        assert {"raw_columns", "raw_series_values", "raw_biz_keys",
                "raw_indexes", "pct_table", "pct_columns", "pct_indexes"} <= failed
        assert online.run(["--db", str(db), "--apply"]) == 0
        code2, report2 = _report(capsys, ["--db", str(db), "--verify"])
        assert code2 == 0 and report2["ok"] is True
        assert all(c["ok"] for c in report2["checks"])

    def test_recreates_missing_index_and_dropped_percentile_table(self, tmp_path, capsys):
        db = tmp_path / "market_data.db"
        _baseline(db)
        assert online.run(["--db", str(db), "--apply"]) == 0
        conn = _conn(db)
        conn.execute("DROP INDEX idx_trisk_series_date")
        conn.commit()
        conn.close()
        code, report = _report(capsys, ["--db", str(db)])
        assert code == 0 and report["action"] == "migrate"
        assert report["missing_raw_columns"] == []
        assert report["pending_row_updates"] == 0
        assert report["missing_indexes"] == ["idx_trisk_series_date"]
        assert online.run(["--db", str(db), "--apply"]) == 0
        conn = _conn(db)
        assert "idx_trisk_series_date" in online._index_snapshot(
            conn, online.RAW_TABLE, online.RAW_INDEXES)
        conn.execute("DROP TABLE trade_risk_premium_percentile")
        conn.commit()
        conn.close()
        code2, report2 = _report(capsys, ["--db", str(db), "--apply"])
        assert code2 == 0 and report2["ok"] is True
        assert report2["action"] == "migrate" and report2["pct_table_exists"] is False
        assert all(c["ok"] for c in report2["checks"])

    def test_refuses_duplicate_keys_without_changing_db(self, tmp_path, capsys):
        """旧 RP_ 行与已迁移 EP_ 行同键：预检拒绝且不改库（不删数据）。"""
        db = tmp_path / "market_data.db"
        _baseline(db)
        conn = _conn(db)
        conn.execute("ALTER TABLE trade_risk_premium_raw ADD COLUMN series_code TEXT")
        conn.execute("ALTER TABLE trade_risk_premium_raw ADD COLUMN series_name TEXT")
        conn.execute(
            "INSERT INTO trade_risk_premium_raw("
            "biz_key, trade_date, series_code, series_name, risk_premium) "
            "VALUES ('EP_hs300_fed_20261218', '2026-12-18', 'hs300_fed', ?, 1.0)",
            (online.DEFAULT_SERIES_NAME,))
        conn.commit()
        conn.close()
        before = db.read_bytes()
        code = online.run(["--db", str(db), "--apply"])
        assert code == 1
        assert before == db.read_bytes()

    def test_refuses_unexpected_existing_percentile_table(self, tmp_path, capsys):
        db = tmp_path / "market_data.db"
        _baseline(db)
        conn = _conn(db)
        conn.execute("CREATE TABLE trade_risk_premium_percentile (biz_key TEXT PRIMARY KEY)")
        conn.commit()
        conn.close()
        before = db.read_bytes()
        assert online.run(["--db", str(db), "--apply"]) == 1
        assert before == db.read_bytes()
        conn = _conn(db)
        assert len(online._columns(conn, online.PCT_TABLE)) == 1
        conn.close()

    def test_refuses_index_name_conflict(self, tmp_path, capsys):
        db = tmp_path / "market_data.db"
        _baseline(db)
        conn = _conn(db)
        conn.execute("CREATE TABLE other_table (a INTEGER, b TEXT)")
        conn.execute("CREATE UNIQUE INDEX uq_trisk_series_date ON other_table(a)")
        conn.commit()
        conn.close()
        before = db.read_bytes()
        assert online.run(["--db", str(db), "--apply"]) == 1
        assert before == db.read_bytes()

    def test_backup_and_print_sql(self, tmp_path, capsys):
        db = tmp_path / "market_data.db"
        _baseline(db)
        assert online.run(["--db", str(db), "--print-sql"]) == 0
        out = capsys.readouterr().out
        assert "BEGIN IMMEDIATE;" in out and "COMMIT;" in out
        assert (
            "ALTER TABLE trade_risk_premium_raw ADD COLUMN series_code TEXT;" in out)
        assert "ALTER TABLE trade_risk_premium_raw ADD COLUMN series_name TEXT;" in out
        assert "CREATE TABLE IF NOT EXISTS trade_risk_premium_percentile" in out
        for name in (*online.RAW_INDEXES, *online.PCT_INDEXES):
            assert name in out
        # print-sql 不改库
        conn = _conn(db)
        assert len(online._columns(conn, online.RAW_TABLE)) == 14
        conn.close()

        backup_dir = tmp_path / "bk"
        code, report = _report(
            capsys, ["--db", str(db), "--apply", "--backup", "--backup-dir", str(backup_dir)])
        assert code == 0 and report["ok"] is True
        backup = Path(report["backup"])
        assert backup.is_file() and backup.parent == backup_dir
        bk_conn = _conn(backup)
        assert len(online._columns(bk_conn, online.RAW_TABLE)) == 14
        assert bk_conn.execute(
            "SELECT biz_key FROM trade_risk_premium_raw ORDER BY trade_date").fetchall()[0][0] == (
                "RP_20261217")
        assert not online._table_exists(bk_conn, online.PCT_TABLE)
        bk_conn.close()

        # 非业务库（缺基础表）拒绝执行
        empty = tmp_path / "empty.db"
        sqlite3.connect(str(empty)).close()
        assert online.run(["--db", str(empty), "--dry-run"]) == 1

    def test_matches_core_init_schema_and_runs_with_stdlib_only(self, tmp_path):
        """新代码 init_schema 建好的表应通过本脚本验收；脚本在 python -S 下可运行。"""
        from market_data import storage

        db = tmp_path / "market_data.db"
        storage.init_schema(db)
        conn = _conn(db)
        plan, updates = online._build_plan(conn)
        assert plan["action"] == "noop" and updates == []
        assert all(c["ok"] for c in online.checks(conn))
        conn.close()

        baseline = tmp_path / "baseline.db"
        _baseline(baseline)
        proc = subprocess.run(
            [sys.executable, "-S", str(SCRIPT), "--db", str(baseline), "--dry-run"],
            capture_output=True, text=True, timeout=30,
        )
        assert proc.returncode == 0, proc.stderr
        report = json.loads(proc.stdout[proc.stdout.find("{"):])
        assert report["action"] == "migrate"
        assert report["pending_row_updates"] == 2
    def test_allowed_series_includes_csi_dividend_7(self):
        """该历史迁移脚本固定允许当时的 7 个 series_code（4 原有 + 3 中证红利），
        后续新增指数 PE 序列不改变历史迁移脚本清单。"""
        from market_data.premium_series import RISK_PREMIUM_BY_CODE

        assert set(online.ALLOWED_SERIES) == {
            "hs300_fed", "wind_a_fed", "hs300_dividend", "wind_a_dividend",
            "csi_dividend_fed", "csi_dividend_yield", "csi_dividend"}
        assert set(online.ALLOWED_SERIES) <= set(RISK_PREMIUM_BY_CODE)
        assert len(online.ALLOWED_SERIES) == 7
