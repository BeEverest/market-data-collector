"""2026-12-23 线上增量变更脚本测试：无 DDL 变更 + 固定资产投资额数据回补。"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

_OPS = Path(__file__).resolve().parents[2] / "scripts" / "ops"
if str(_OPS) not in sys.path:
    sys.path.insert(0, str(_OPS))

import generate_fai_cum_yoy_incremental as gen  # noqa: E402
import migrate_online_20261223 as online  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
SOURCE_DB = ROOT / "database" / "market_data.db"


def _baseline(path: Path, *, rogue_column: bool = False) -> None:
    """模拟线上基线：macro_observation 11 列 + 3 索引 + meta + 一条其他宏观行。"""
    conn = sqlite3.connect(str(path))
    conn.executescript("""
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        INSERT INTO meta VALUES('data_version', '950');
        CREATE TABLE macro_observation (
            biz_key TEXT PRIMARY KEY, code TEXT NOT NULL, name TEXT NOT NULL,
            date TEXT NOT NULL, value REAL, unit TEXT, yoy_pct REAL, mom_pct REAL,
            source TEXT, collected_at TEXT, run_id TEXT
        );
        CREATE INDEX idx_macro_code_date ON macro_observation(code, date DESC);
        CREATE INDEX idx_macro_date_code ON macro_observation(date, code);
        CREATE INDEX idx_macro_run ON macro_observation(run_id) WHERE run_id IS NOT NULL;
        INSERT INTO macro_observation VALUES
          ('M2_202611','M2','M2','2026-11',100.0,'%',NULL,NULL,'央行',NULL,NULL);
    """)
    if rogue_column:
        conn.execute("ALTER TABLE macro_observation ADD COLUMN rogue TEXT")
    conn.commit()
    conn.close()


def _conn(path: Path) -> sqlite3.Connection:
    c = sqlite3.connect(str(path))
    c.row_factory = sqlite3.Row
    return c


def _report(capsys, argv: list[str]) -> tuple[int, dict]:
    code = online.run(argv)
    text = capsys.readouterr().out
    start = text.find("{")
    assert start >= 0, text
    return code, json.loads(text[start:])


class TestOnlineIncremental:
    def test_generated_sql_matches_source(self):
        if not SOURCE_DB.is_file():
            return
        expected = gen.build_sql(gen._rows(SOURCE_DB))
        assert expected == online._sql_body()

    def test_dry_run_does_not_write(self, tmp_path, capsys):
        db = tmp_path / "market_data.db"
        _baseline(db)
        code, report = _report(capsys, ["--db", str(db), "--dry-run"])
        assert code == 0 and report["ok"] is None
        assert report["before"]["fai_rows"] == 0
        with _conn(db) as c:
            assert c.execute("SELECT value FROM meta WHERE key='data_version'").fetchone()[0] == "950"

    def test_apply_and_verify_idempotent(self, tmp_path, capsys):
        db = tmp_path / "market_data.db"
        _baseline(db)
        code, report = _report(capsys, ["--db", str(db), "--apply"])
        assert code == 0 and report["ok"] is True
        assert report["after"]["fai_rows"] == online.EXPECTED_ROWS
        assert report["after"]["macro_other"] == 1
        assert report["after"]["data_version"] == 951
        assert all(c["ok"] for c in report["checks"])

        code, verify = _report(capsys, ["--db", str(db), "--verify"])
        assert code == 0 and verify["ok"] is True
        assert all(c["ok"] for c in verify["checks"])

        code, again = _report(capsys, ["--db", str(db), "--apply"])
        assert code == 0 and again["ok"] is True
        assert again["after"]["fai_rows"] == online.EXPECTED_ROWS
        assert again["after"]["macro_other"] == 1

    def test_ddl_mismatch_rejected(self, tmp_path):
        db = tmp_path / "market_data.db"
        _baseline(db, rogue_column=True)
        assert online.run(["--db", str(db), "--apply"]) == 1
        with _conn(db) as c:
            assert c.execute("SELECT COUNT(*) FROM macro_observation").fetchone()[0] == 1

    def test_print_sql(self, capsys):
        assert online.run(["--print-sql"]) == 0
        out = capsys.readouterr().out
        assert "BEGIN IMMEDIATE;" in out
        assert "DELETE FROM macro_observation WHERE code = 'FAI_CUM_YOY';" in out
