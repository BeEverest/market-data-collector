"""2026-12-25 线上增量变更脚本测试：3 张新表 + turnover_rate 列 + 旧月行清理。"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest

_OPS = Path(__file__).resolve().parents[2] / "scripts" / "ops"
if str(_OPS) not in sys.path:
    sys.path.insert(0, str(_OPS))

import migrate_online_20261225 as online  # noqa: E402

from market_data.storage import init_schema  # noqa: E402

OBS_COLUMNS = (
    "biz_key", "trade_date", "total_amount", "concentration5", "risk_premium",
    "margin_ratio", "margin_financing_ratio", "margin_balance", "financing_balance",
    "securities_balance", "financing_to_float_mv", "financing_buy_pct",
    "debt_investors", "active_investors", "cn_1y", "cn_5y", "cn_10y", "cn_30y",
    "us_1y", "us_5y", "us_10y", "us_30y", "up_count", "down_count", "flat_count",
    "source_set", "computed_at", "run_id",
)


def _baseline(path: Path, *, legacy_monthly: bool = True) -> None:
    """模拟线上基线：trade_observation 28 列 + 3 张旧原始表 + meta + 派生月行。"""
    col_defs = []
    for name in OBS_COLUMNS:
        if name == "biz_key":
            col_defs.append("biz_key TEXT PRIMARY KEY")
        elif name in ("trade_date",):
            col_defs.append(f"{name} TEXT NOT NULL")
        elif name in ("up_count", "down_count", "flat_count"):
            col_defs.append(f"{name} INTEGER")
        elif name in ("source_set", "computed_at", "run_id"):
            col_defs.append(f"{name} TEXT")
        else:
            col_defs.append(f"{name} REAL")
    conn = sqlite3.connect(str(path))
    conn.executescript(f"""
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        INSERT INTO meta VALUES('data_version', '1100');
        CREATE TABLE trade_observation ({', '.join(col_defs)});
        CREATE INDEX idx_tobs_date ON trade_observation(trade_date DESC);
        INSERT INTO trade_observation(biz_key, trade_date, total_amount)
            VALUES('TO_20261223', '2026-12-23', 12000.0);
        CREATE TABLE trade_exchange_raw (
            biz_key TEXT PRIMARY KEY, trade_date TEXT NOT NULL,
            sse_total_mv REAL, szse_total_mv REAL
        );
        INSERT INTO trade_exchange_raw VALUES('EX_20261223', '2026-12-23', 600000.0, 40000000000000.0);
        CREATE TABLE derived_indicator (
            biz_key TEXT PRIMARY KEY, code TEXT NOT NULL, name TEXT, date TEXT NOT NULL,
            value REAL, unit TEXT, formula TEXT, grp TEXT, source TEXT,
            computed_at TEXT, run_id TEXT
        );
    """)
    rows = [
        ("derived_REAL_RATE_20261223", "REAL_RATE", "中国实际利率", "2026-12-23", 0.95),
        ("derived_A_SHARE_MC_M2_202611", "A_SHARE_MC_M2", "A股总市值/M2", "2026-11", 28.0),
    ]
    if legacy_monthly:
        rows += [
            ("derived_BUFFETT_RATIO_202610", "BUFFETT_RATIO", "巴菲特指标", "2026-10", 66.5),
            ("derived_REAL_RATE_US_202610", "REAL_RATE_US", "美国实际利率", "2026-10", 1.4),
        ]
    conn.executemany(
        "INSERT INTO derived_indicator(biz_key, code, name, date, value) VALUES(?,?,?,?,?)",
        rows,
    )
    conn.commit()
    conn.close()


def _conn(path: Path) -> sqlite3.Connection:
    c = sqlite3.connect(str(path))
    c.row_factory = sqlite3.Row
    return c


def _report(capsys: pytest.CaptureFixture[str], argv: list[str]) -> tuple[int, dict]:
    code = online.run(argv)
    text = capsys.readouterr().out
    start = text.find("{")
    assert start >= 0, text
    return code, json.loads(text[start:])


class TestOnlineIncremental20261225:
    def test_dry_run_does_not_write(self, tmp_path, capsys):
        db = tmp_path / "market_data.db"
        _baseline(db)
        code, report = _report(capsys, ["--db", str(db), "--dry-run"])
        assert code == 0 and report["action"] == "migrate" and report["ok"] is None
        assert report["missing_tables"] == [
            "trade_a_share_mc_raw", "trade_index_roe_raw", "trade_high_low_raw"]
        assert report["missing_obs_columns"] == ["turnover_rate", "cn_2y", "us_2y"]
        assert report["missing_indexes"] == ["idx_tamc_date", "idx_tiroe_date", "idx_thl_date"]
        assert report["derived_monthly_legacy_rows"] == 2
        with _conn(db) as c:
            assert c.execute("SELECT value FROM meta WHERE key='data_version'").fetchone()[0] == "1100"
            assert c.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE name='trade_a_share_mc_raw'"
            ).fetchone()[0] == 0

    def test_apply_and_verify_idempotent(self, tmp_path, capsys):
        db = tmp_path / "market_data.db"
        _baseline(db)
        code, report = _report(capsys, ["--db", str(db), "--apply"])
        assert code == 0 and report["ok"] is True and report["action"] == "migrate"
        assert report["after"]["obs_rows"] == 1
        assert report["after"]["data_version"] == 1101
        assert report["after"]["new_table_rows"] == {
            "trade_a_share_mc_raw": 0, "trade_index_roe_raw": 0, "trade_high_low_raw": 0}
        assert report["after"]["derived_monthly_legacy_rows"] == 0
        assert all(c["ok"] for c in report["checks"])

        with _conn(db) as c:
            obs_cols = {r[1] for r in c.execute("PRAGMA table_info(trade_observation)")}
            assert "turnover_rate" in obs_cols and "cn_2y" in obs_cols and "us_2y" in obs_cols
            assert len(obs_cols) == 31
            codes = {r[0]: r[1] for r in c.execute(
                "SELECT code, date FROM derived_indicator")}
            assert codes == {
                "REAL_RATE": "2026-12-23",
                "A_SHARE_MC_M2": "2026-11",
            }

        code, verify = _report(capsys, ["--db", str(db), "--verify"])
        assert code == 0 and verify["ok"] is True
        assert all(c["ok"] for c in verify["checks"])

        code, again = _report(capsys, ["--db", str(db), "--apply"])
        assert code == 0 and again["action"] == "noop" and again["ok"] is True
        assert again["after"]["data_version"] == 1101

    def test_verify_before_apply_fails(self, tmp_path, capsys):
        db = tmp_path / "market_data.db"
        _baseline(db)
        code, verify = _report(capsys, ["--db", str(db), "--verify"])
        assert code == 1 and verify["ok"] is False

    def test_existing_new_tables_accepted(self, tmp_path, capsys):
        """新代码若先启动（init_schema 已建表/补列），脚本应幂等 noop 而非报错。"""
        db = tmp_path / "market_data.db"
        _baseline(db, legacy_monthly=False)
        init_schema(db)
        code, report = _report(capsys, ["--db", str(db), "--apply"])
        assert code == 0 and report["action"] == "noop" and report["ok"] is True
        assert report["after"]["data_version"] == 1100

    def test_legacy_monthly_only_still_cleans(self, tmp_path, capsys):
        db = tmp_path / "market_data.db"
        _baseline(db, legacy_monthly=True)
        init_schema(db)
        code, report = _report(capsys, ["--db", str(db), "--apply"])
        assert code == 0 and report["action"] == "migrate" and report["ok"] is True
        assert report["after"]["derived_monthly_legacy_rows"] == 0
        assert report["after"]["data_version"] == 1101

    def test_rogue_column_rejected(self, tmp_path):
        db = tmp_path / "market_data.db"
        _baseline(db)
        with _conn(db) as c:
            c.execute("ALTER TABLE trade_observation ADD COLUMN rogue TEXT")
            c.commit()
        assert online.run(["--db", str(db), "--apply"]) == 1
        with _conn(db) as c:
            assert c.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE name='trade_a_share_mc_raw'"
            ).fetchone()[0] == 0
            assert c.execute("SELECT value FROM meta WHERE key='data_version'").fetchone()[0] == "1100"

    def test_bad_new_table_schema_rejected(self, tmp_path):
        db = tmp_path / "market_data.db"
        _baseline(db)
        with _conn(db) as c:
            c.execute("CREATE TABLE trade_high_low_raw (biz_key TEXT PRIMARY KEY, trade_date TEXT)")
            c.commit()
        assert online.run(["--db", str(db), "--apply"]) == 1
        with _conn(db) as c:
            assert c.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE name='trade_index_roe_raw'"
            ).fetchone()[0] == 0

    def test_matches_init_schema(self, tmp_path):
        """迁移后的新表列序/约束/索引与 storage.init_schema 新建库完全一致。"""
        migrated = tmp_path / "migrated.db"
        fresh = tmp_path / "fresh.db"
        _baseline(migrated)
        assert online.run(["--db", str(migrated), "--apply"]) == 0
        init_schema(fresh)

        def table_schema(path: Path, table: str) -> tuple:
            with _conn(path) as c:
                cols = [tuple(r)[1:] for r in c.execute(f"PRAGMA table_info({table})")]
                indexes = sorted(
                    (str(r["name"]), bool(r["unique"]),
                     tuple(x[2] for x in c.execute(f'PRAGMA index_info("{r["name"]}")')))
                    for r in c.execute(f"PRAGMA index_list({table})")
                    if not str(r["name"]).startswith("sqlite_autoindex")
                )
                return tuple(cols), tuple(indexes)

        for table in online.NEW_TABLES:
            assert table_schema(migrated, table) == table_schema(fresh, table)
        with _conn(migrated) as c:
            migrated_cols = {r[1]: tuple(r)[2:] for r in c.execute(
                "PRAGMA table_info(trade_observation)")}
        with _conn(fresh) as c:
            fresh_cols = {r[1]: tuple(r)[2:] for r in c.execute(
                "PRAGMA table_info(trade_observation)")}
        assert migrated_cols == fresh_cols

    def test_print_sql(self, tmp_path, capsys):
        db = tmp_path / "market_data.db"
        _baseline(db)
        assert online.run(["--db", str(db), "--print-sql"]) == 0
        out = capsys.readouterr().out
        assert "BEGIN IMMEDIATE;" in out
        assert "CREATE TABLE IF NOT EXISTS trade_a_share_mc_raw" in out
        assert "ALTER TABLE trade_observation ADD COLUMN turnover_rate REAL;" in out
        assert "DELETE FROM derived_indicator WHERE length(date)=7" in out
        assert out.rstrip().endswith("COMMIT;")
