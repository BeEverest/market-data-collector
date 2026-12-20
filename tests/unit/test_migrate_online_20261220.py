"""2026-12-20 线上结构增量脚本测试：融资回报明细表 + 3 索引（纯标准库）。"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

_OPS = Path(__file__).resolve().parents[2] / "scripts" / "ops"
if str(_OPS) not in sys.path:
    sys.path.insert(0, str(_OPS))

import migrate_online_20261220 as online  # noqa: E402

SCRIPT = _OPS / "migrate_online_20261220.py"


def _baseline(path: Path) -> None:
    """模拟 2026-12-19 线上基线：有基础业务表，无融资回报表。"""
    conn = sqlite3.connect(str(path))
    conn.executescript("""
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        INSERT INTO meta VALUES ('data_version', '12');
        CREATE TABLE macro_observation (
            biz_key TEXT PRIMARY KEY, code TEXT, name TEXT, date TEXT, value REAL,
            unit TEXT, source TEXT, collected_at TEXT, run_id TEXT
        );
        INSERT INTO macro_observation VALUES
            ('CN_CPI_202601', 'CN_CPI', '国内 CPI', '2026-01', 1.5, '%', '国家统计局', 'x', 'old');
    """)
    conn.commit()
    conn.close()


def _conn(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    return conn


def _report(capsys, argv: list[str]) -> tuple[int, dict]:
    capsys.readouterr()  # 丢弃同测内前序直接调用的 stdout，避免混入 JSON
    code = online.run(argv)
    text = capsys.readouterr().out
    start = text.find("{")
    assert start >= 0, text
    return code, json.loads(text[start:])


class TestOnlineSchemaIncremental20261220:
    def test_dry_run_does_not_modify(self, tmp_path, capsys):
        db = tmp_path / "market_data.db"
        _baseline(db)
        digest = db.read_bytes()
        code, report = _report(capsys, ["--db", str(db)])
        assert code == 0 and report["mode"] == "dry-run"
        assert report["action"] == "create"
        assert report["missing_indexes"] == [
            "uq_financing_natural", "idx_financing_year_cat", "idx_financing_name"]
        assert report["after"] is None
        assert digest == db.read_bytes()
        conn = _conn(db)
        assert not online._table_exists(conn, online.TABLE)
        conn.close()

    def test_apply_creates_table_and_indexes_then_idempotent(self, tmp_path, capsys):
        db = tmp_path / "market_data.db"
        _baseline(db)
        code, report = _report(capsys, ["--db", str(db), "--apply"])
        assert code == 0 and report["ok"] is True
        assert report["action"] == "create"
        assert report["before"]["table_exists"] is False
        assert report["before"]["data_version"] == 12
        assert report["after"]["table_exists"] is True
        assert report["after"]["row_count"] == 0
        assert report["after"]["data_version"] == 12  # 纯结构增量，不推进数据版本
        assert report["after"]["columns"] == list(online.COLUMN_NAMES)
        assert set(report["after"]["indexes"]) == set(online.EXPECTED_INDEXES)
        assert all(c["ok"] for c in report["checks"])
        assert {c["name"] for c in report["checks"]} == {
            "schema_table", "schema_columns", "schema_indexes"}

        conn = _conn(db)
        assert conn.execute("SELECT COUNT(*) FROM macro_observation").fetchone()[0] == 1
        assert conn.execute("SELECT value FROM meta WHERE key='data_version'").fetchone()[0] == "12"
        conn.close()

        # 重复 apply：noop，不重建、不改数据
        code2, report2 = _report(capsys, ["--db", str(db), "--apply"])
        assert code2 == 0 and report2["ok"] is True
        assert report2["action"] == "noop" and report2["missing_indexes"] == []
        assert report2["after"] == report2["before"]
        assert all(c["ok"] for c in report2["checks"])
        assert "rows_unchanged" in {c["name"] for c in report2["checks"]}

    def test_verify_fails_on_baseline_then_passes(self, tmp_path, capsys):
        db = tmp_path / "market_data.db"
        _baseline(db)
        code, report = _report(capsys, ["--db", str(db), "--verify"])
        assert code == 1 and report["ok"] is False
        failed = {c["name"] for c in report["checks"] if not c["ok"]}
        assert {"schema_table", "schema_columns", "schema_indexes"} <= failed
        assert online.run(["--db", str(db), "--apply"]) == 0
        code2, report2 = _report(capsys, ["--db", str(db), "--verify"])
        assert code2 == 0 and report2["ok"] is True
        assert all(c["ok"] for c in report2["checks"])

    def test_ensure_recreates_missing_index_only(self, tmp_path, capsys):
        db = tmp_path / "market_data.db"
        _baseline(db)
        assert online.run(["--db", str(db), "--apply"]) == 0
        conn = _conn(db)
        conn.execute("DROP INDEX idx_financing_name")
        conn.commit()
        conn.close()

        code, report = _report(capsys, ["--db", str(db)])
        assert code == 0 and report["action"] == "ensure"
        assert report["missing_indexes"] == ["idx_financing_name"]
        assert online.run(["--db", str(db), "--apply"]) == 0
        conn = _conn(db)
        assert "idx_financing_name" in online._index_snapshot(conn)
        conn.close()

    def test_refuses_unexpected_existing_table_structure(self, tmp_path, capsys):
        db = tmp_path / "market_data.db"
        _baseline(db)
        conn = _conn(db)
        conn.execute("CREATE TABLE financing_return_observation (biz_key TEXT PRIMARY KEY)")
        conn.commit()
        conn.close()
        before = db.read_bytes()
        code = online.run(["--db", str(db), "--apply"])
        assert code == 1
        assert before == db.read_bytes()
        conn = _conn(db)
        assert online._columns(conn)[0]["name"] == "biz_key"
        assert len(online._columns(conn)) == 1
        conn.close()

    def test_backup_and_print_sql_and_precheck(self, tmp_path, capsys):
        db = tmp_path / "market_data.db"
        _baseline(db)
        # print-sql 只打印 DDL，不改库
        assert online.run(["--db", str(db), "--print-sql"]) == 0
        out = capsys.readouterr().out
        assert "CREATE TABLE IF NOT EXISTS financing_return_observation" in out
        for name in online.EXPECTED_INDEXES:
            assert name in out
        conn = _conn(db)
        assert not online._table_exists(conn, online.TABLE)
        conn.close()

        backup_dir = tmp_path / "bk"
        code, report = _report(
            capsys, ["--db", str(db), "--apply", "--backup", "--backup-dir", str(backup_dir)])
        assert code == 0 and report["ok"] is True
        backup = Path(report["backup"])
        assert backup.is_file() and backup.parent == backup_dir
        bk_conn = _conn(backup)
        assert not online._table_exists(bk_conn, online.TABLE)  # 备份是变更前状态
        bk_conn.close()

        # 非业务库（缺基础表）拒绝执行
        empty = tmp_path / "empty.db"
        sqlite3.connect(str(empty)).close()
        assert online.run(["--db", str(empty), "--dry-run"]) == 1

    def test_matches_core_init_schema_and_runs_with_stdlib_only(self, tmp_path):
        """核心 init_schema 建的表应通过本脚本 verify；--dry-run 在 python -S 下可运行。"""
        from market_data import storage

        db = tmp_path / "market_data.db"
        storage.init_schema(db)
        conn = _conn(db)
        assert online.detect_state(conn) == ("noop", [])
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
        assert report["action"] == "create"
