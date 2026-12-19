"""线上统一增量变更脚本测试：结构 + 美国宏观东财口径数据。"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

_OPS = Path(__file__).resolve().parents[2] / "scripts" / "ops"
if str(_OPS) not in sys.path:
    sys.path.insert(0, str(_OPS))

import generate_macro_usa_em_incremental as gen  # noqa: E402
import migrate_online_20261219 as online  # noqa: E402
import usa_macro_meta as ops_meta  # noqa: E402
from market_data.collectors.macro_usa_em import (  # noqa: E402
    US_EM_CODES as REAL_EM_CODES,
    US_EM_SOURCE as REAL_EM_SOURCE,
    US_LEGACY_CODES as REAL_LEGACY_CODES,
)

LEGACY = (
    "US_GDP", "US_CPI", "US_CORE_CPI", "US_PPI",
    "US_NONFARM", "US_RATE_UPPER", "US_RATE_LOWER",
)


def _baseline(path: Path) -> None:
    """模拟线上基线：旧 FRED 口径 7 指标 + 国内宏观 + meta + new_row_log，无期货表。"""
    conn = sqlite3.connect(str(path))
    conn.executescript("""
        CREATE TABLE macro_observation (
            biz_key TEXT PRIMARY KEY, code TEXT, name TEXT, date TEXT, value REAL,
            unit TEXT, yoy_pct REAL, mom_pct REAL, source TEXT, collected_at TEXT, run_id TEXT
        );
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE new_row_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, run_date TEXT,
            category TEXT NOT NULL, code TEXT NOT NULL, collected_at TEXT
        );
        INSERT INTO meta VALUES('data_version', '12');
        INSERT INTO new_row_log(run_id, run_date, category, code, collected_at)
          VALUES('old', '2026-12-18', '宏观', 'cn_cpi', '2026-12-18 10:00:00');
    """)
    for code in LEGACY:
        conn.execute(
            "INSERT INTO macro_observation VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (f"{code}_202601", code, "旧口径", "2026-01", 1.0, "%",
             None, None, "FRED", "x", "old"),
        )
    for i in range(30):
        conn.execute(
            "INSERT INTO macro_observation VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (f"CN_CPI_2026{i:02d}", "CN_CPI", "国内", f"2026-{i % 12 + 1:02d}",
             1.0, "%", None, None, "国家统计局", "x", "old"),
        )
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
    def test_apply_baseline_full(self, tmp_path, capsys):
        db = tmp_path / "market_data.db"
        _baseline(db)
        code, report = _report(capsys, ["--db", str(db), "--apply"])
        assert code == 0 and report["ok"] is True
        assert report["schema"]["action"] == "create"
        assert report["data"]["planned_rows"] == 1507
        assert report["before"]["us_rows"] == 7
        assert report["after"]["us_rows"] == 1507
        assert report["after"]["non_em_rows"] == 0
        assert report["after"]["data_version"] == 13
        assert set(report["after"]["us_by_code"]) == set(online.US_EM_CODES)
        assert all(c["ok"] for c in report["checks"])

        c = _conn(db)
        assert c.execute("SELECT COUNT(*) FROM macro_observation WHERE code='CN_CPI'").fetchone()[0] == 30
        assert c.execute("SELECT COUNT(*) FROM macro_observation WHERE code='US_PPI'").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM trade_index_futures_raw").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM trade_index_futures_contract_raw").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM new_row_log").fetchone()[0] == 1
        assert c.execute(
            "SELECT COUNT(*) FROM macro_observation WHERE code='US_UNEMPLOYMENT_RATE' AND date='2026-11'"
        ).fetchone()[0] == 1
        c.close()

    def test_dry_run_does_not_modify(self, tmp_path, capsys):
        db = tmp_path / "market_data.db"
        _baseline(db)
        digest = db.read_bytes()
        code, report = _report(capsys, ["--db", str(db)])
        assert code == 0 and report["mode"] == "dry-run"
        assert report["schema"]["action"] == "create"
        assert report["data"]["execute"] is False
        assert report["before"]["us_rows"] == 7
        assert digest == db.read_bytes()

    def test_verify_fails_on_baseline_then_passes(self, tmp_path, capsys):
        db = tmp_path / "market_data.db"
        _baseline(db)
        code, report = _report(capsys, ["--db", str(db), "--verify"])
        assert code == 1 and report["ok"] is False
        failed = {c["name"] for c in report["checks"] if not c["ok"]}
        assert {"schema_objects", "us_codes", "us_rows", "us_coverage"} <= failed
        assert online.run(["--db", str(db), "--apply"]) == 0
        capsys.readouterr()
        code, report = _report(capsys, ["--db", str(db), "--verify"])
        assert code == 0 and report["ok"] is True
        assert all(c["ok"] for c in report["checks"])

    def test_repeat_apply_is_idempotent(self, tmp_path, capsys):
        db = tmp_path / "market_data.db"
        _baseline(db)
        assert online.run(["--db", str(db), "--apply"]) == 0
        capsys.readouterr()
        code, report = _report(capsys, ["--db", str(db), "--apply"])
        assert code == 0 and report["ok"] is True
        assert report["schema"]["action"] == "noop"
        assert report["after"]["us_rows"] == 1507
        assert report["after"]["other_macro_rows"] == 30
        assert all(c["ok"] for c in report["checks"])
        c = _conn(db)
        assert c.execute("SELECT COUNT(*) FROM macro_observation").fetchone()[0] == 1537
        assert c.execute("SELECT COUNT(*) FROM new_row_log").fetchone()[0] == 1
        c.close()

    def test_backup_keeps_pre_change_state(self, tmp_path, capsys):
        db = tmp_path / "market_data.db"
        backup_dir = tmp_path / "bak"
        _baseline(db)
        code, report = _report(
            capsys, ["--db", str(db), "--apply", "--backup", "--backup-dir", str(backup_dir)])
        assert code == 0
        backup = Path(report["backup"])
        assert backup.is_file()
        c = _conn(backup)
        assert c.execute("SELECT COUNT(*) FROM macro_observation WHERE code='US_PPI'").fetchone()[0] == 1
        assert c.execute("SELECT COUNT(*) FROM macro_observation WHERE code='US_UNEMPLOYMENT_RATE'").fetchone()[0] == 0
        assert c.execute("SELECT value FROM meta WHERE key='data_version'").fetchone()[0] == "12"
        c.close()

    def test_only_schema_and_only_data(self, tmp_path, capsys):
        schema_db = tmp_path / "schema.db"
        data_db = tmp_path / "data.db"
        _baseline(schema_db)
        _baseline(data_db)
        code, report = _report(capsys, ["--db", str(schema_db), "--apply", "--only", "schema"])
        assert code == 0 and report["ok"] is True
        assert report["data"]["execute"] is False
        c = _conn(schema_db)
        assert c.execute("SELECT COUNT(*) FROM macro_observation WHERE code='US_PPI'").fetchone()[0] == 1
        c.close()

        code, report = _report(capsys, ["--db", str(data_db), "--apply", "--only", "data"])
        assert code == 0 and report["ok"] is True
        assert report["after"]["us_rows"] == 1507
        # 只跑数据段：结构增量未执行，校验不含结构项
        assert all(c["name"] not in ("schema_objects", "index_futures_columns")
                   for c in report["checks"])

    def test_print_sql_and_missing_db(self, tmp_path, capsys):
        db = tmp_path / "market_data.db"
        _baseline(db)
        assert online.run(["--db", str(db), "--print-sql"]) == 0
        out = capsys.readouterr().out
        assert "阶段 1 结构增量" in out and "阶段 2 数据增量" in out
        assert "CREATE TABLE IF NOT EXISTS trade_index_futures_raw" in out
        assert "US_UNEMPLOYMENT_RATE" in out
        assert online.run(["--db", str(tmp_path / "none.db"), "--apply"]) == 1


class TestIncrementalSqlGenerator:
    def test_generated_sql_matches_shipped_artifact(self, tmp_path, capsys):
        """从 apply 后的临时库重新导出，应与仓库内离线 SQL 完全一致（可复现）。"""
        db = tmp_path / "market_data.db"
        _baseline(db)
        assert online.run(["--db", str(db), "--apply"]) == 0
        capsys.readouterr()
        out = tmp_path / "incremental.sql"
        assert gen.main(["--db", str(db), "--out", str(out)]) == 0
        assert out.read_text(encoding="utf-8") == online.DATA_SQL.read_text(encoding="utf-8")
        assert gen.main(["--db", str(db), "--out", str(out), "--check"]) == 0
        stale = tmp_path / "stale.sql"
        stale.write_text("-- 陈旧产物", encoding="utf-8")
        assert gen.main(["--db", str(db), "--out", str(stale), "--check"]) == 1


class TestBarePythonCompatibility:
    def test_ops_constants_match_collector(self):
        """运维脚本常量与采集模块保持同源，防止口径漂移。"""
        assert ops_meta.US_EM_CODES == REAL_EM_CODES
        assert ops_meta.US_LEGACY_CODES == REAL_LEGACY_CODES
        assert ops_meta.US_EM_SOURCE == REAL_EM_SOURCE

    def test_ops_scripts_run_without_third_party_packages(self, tmp_path):
        """服务器系统 python3 没有 pandas，运维脚本必须只依赖标准库。"""
        db = tmp_path / "market_data.db"
        _baseline(db)
        for script in ("migrate_online_20261219.py", "generate_macro_usa_em_incremental.py"):
            result = subprocess.run(
                [sys.executable, "-S", str(_OPS / script), "--help"],
                capture_output=True, text=True,
            )
            assert result.returncode == 0, result.stderr
            assert "ModuleNotFoundError" not in result.stderr + result.stdout
            assert "pandas" not in result.stderr
        # 真实执行路径（--verify）同样不能拉起 pandas
        result = subprocess.run(
            [sys.executable, "-S", str(_OPS / "migrate_online_20261219.py"),
             "--db", str(db), "--verify"],
            capture_output=True, text=True,
        )
        assert "pandas" not in result.stderr
