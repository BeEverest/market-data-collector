"""权益溢价多窗口百分位：纯计算口径 + 存储读写 + 旧表迁移。"""
from __future__ import annotations

import sqlite3

import pandas as pd
import pytest

import market_data.storage as storage
from market_data.premium_series import (
    PERCENTILE_KEYS,
    compute_csi_dividend_premium_rows,
    compute_premium_percentile_rows,
    shift_months,
)


def _rows(values, code="hs300_fed", start_day="2026-11-18", name=""):
    out = []
    for i, v in enumerate(values):
        day = str(pd.Timestamp(start_day) + pd.Timedelta(days=i))[:10]
        out.append({"trade_date": day, "series_code": code, "series_name": name,
                    "risk_premium": v})
    return out


class TestPremiumPercentileMath:
    def test_shift_months_clamps_month_end(self):
        assert shift_months("2026-08-31", -6) == "2026-02-28"
        assert shift_months("2026-12-18", -6) == "2026-06-18"
        assert shift_months("2026-12-18", -12) == "2025-12-18"
        assert shift_months("2024-02-29", -12) == "2023-02-28"

    def test_median_rank_formula_with_ties(self):
        out = compute_premium_percentile_rows(_rows([1.0, 1.0, 2.0]))
        assert [r["pct_all"] for r in out] == [50.0, 50.0, 83.33]
        assert [r["n_all"] for r in out] == [1, 2, 3]

    def test_six_windows_and_insufficient_history_uses_available(self):
        out = compute_premium_percentile_rows(_rows([1.0, 2.0, 3.0]))
        for r in out:
            assert set(PERCENTILE_KEYS) <= {k.split("_", 1)[1] for k in r if k.startswith("pct_")}
            # 只有 3 天历史：近10年/全部等大窗口都按已有 3 个样本计算，不置空
            assert r["n_6m"] == r["n_1y"] == r["n_3y"] == r["n_5y"] == r["n_10y"] == r["n_all"]
        last = out[-1]
        assert last["n_all"] == 3
        assert last["pct_all"] == pytest.approx(83.33)
        assert last["pct_10y"] == pytest.approx(83.33)

    def test_half_year_window_is_calendar_months(self):
        # 2026-06-17 在 2026-12-18 回推 6 个自然月（2026-06-18）之外；06-18 含端点
        rows = [
            {"trade_date": "2026-06-17", "series_code": "hs300_fed", "risk_premium": 1.0},
            {"trade_date": "2026-06-18", "series_code": "hs300_fed", "risk_premium": 2.0},
            {"trade_date": "2026-12-18", "series_code": "hs300_fed", "risk_premium": 3.0},
        ]
        out = compute_premium_percentile_rows(rows)
        last = out[-1]
        assert last["n_6m"] == 2           # 06-18 与 12-18
        assert last["n_1y"] == 3           # 1 年窗口含 06-17
        assert last["pct_6m"] == pytest.approx(75.0)   # (1 less + 0.5) / 2
        assert last["pct_1y"] == pytest.approx(83.33)

    def test_series_are_computed_independently(self):
        rows = _rows([1.0, 2.0, 3.0], code="hs300_fed")
        rows += _rows([10.0, 20.0, 30.0], code="wind_a_fed")
        out = compute_premium_percentile_rows(rows)
        assert len(out) == 6
        by_code = {}
        for r in out:
            by_code.setdefault(r["series_code"], []).append(r)
        assert [r["pct_all"] for r in by_code["wind_a_fed"]] == [50.0, 75.0, 83.33]
        assert by_code["wind_a_fed"][0]["series_name"] == "万得全A风险溢价率(FED差值)"
        assert by_code["wind_a_fed"][0]["biz_key"] == "PCT_wind_a_fed_20261118"


class TestPremiumPercentileStorage:
    def test_replace_and_upsert_roundtrip(self, db_path):
        computed = compute_premium_percentile_rows(_rows([1.0, 2.0, 3.0]))
        df = pd.DataFrame(computed).assign(computed_at="2026-12-21 10:00:00", run_id="r1")
        assert storage.replace_trade_risk_premium_percentile(db_path, df, "r1") == 3
        got = storage.read_trade_premium_percentile(db_path)
        assert len(got) == 3
        assert got["trade_date"].tolist() == ["2026-11-20", "2026-11-19", "2026-11-18"]
        assert got.iloc[0]["pct_all"] == pytest.approx(83.33)
        assert got.iloc[0]["n_all"] == 3

        # 增量 upsert 覆盖同 biz_key，不删除其它日期
        one = pd.DataFrame(computed[:1]).assign(
            computed_at="2026-12-21 11:00:00", run_id="r2")
        one["pct_all"] = 12.34
        assert storage.upsert_trade_risk_premium_percentile(db_path, one, "r2") == 1
        got2 = storage.read_trade_premium_percentile(
            db_path, series_code="hs300_fed", trade_date="2026-11-18")
        assert len(got2) == 1 and got2.iloc[0]["pct_all"] == pytest.approx(12.34)
        assert len(storage.read_trade_premium_percentile(db_path)) == 3

        # 按区间筛选
        sub = storage.read_trade_premium_percentile(db_path, start="2026-11-19", end="2026-11-20")
        assert len(sub) == 2

    def test_replace_empty_clears_table(self, db_path):
        computed = compute_premium_percentile_rows(_rows([1.0, 2.0, 3.0]))
        storage.replace_trade_risk_premium_percentile(db_path, pd.DataFrame(computed), "r1")
        assert storage.replace_trade_risk_premium_percentile(db_path, pd.DataFrame(), "r2") == 0
        assert storage.read_trade_premium_percentile(db_path).empty

    def test_old_single_series_table_migrates_to_long_format(self, tmp_path):
        db = tmp_path / "legacy.db"
        con = sqlite3.connect(db)
        con.executescript(
            """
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
            INSERT INTO trade_risk_premium_raw(
                biz_key, trade_date, risk_premium, ratio, close, source, collected_at, run_id
            ) VALUES ('RP_20261126', '2026-11-26', 5.8757, 4.6926, 3898.24,
                      '韭圈儿', '2026-11-27 08:00:00', 'old');
            """
        )
        con.commit()
        con.close()

        storage.init_schema(db)
        df = storage.read_trade_raw(db, "risk_premium")
        assert len(df) == 1
        row = df.iloc[0]
        assert row["biz_key"] == "EP_hs300_fed_20261126"
        assert row["series_code"] == "hs300_fed"
        assert row["series_name"] == "沪深300风险溢价率(FED差值)"
        assert row["risk_premium"] == pytest.approx(5.8757)

        # 唯一索引存在：同序列同日不可重复插入
        with storage.connect(db) as conn:
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO trade_risk_premium_raw(biz_key, trade_date, series_code, "
                    "series_name, risk_premium) VALUES ('EP_hs300_fed_20261126x', "
                    "'2026-11-26', 'hs300_fed', 'dup', 1.0)")

    def test_upsert_raw_defaults_series_code_compat(self, db_path):
        rp = pd.DataFrame([{
            "trade_date": "2026-11-26", "risk_premium": 5.8757,
            "source": "funddb", "collected_at": "now",
        }])
        storage.upsert_trade_risk_premium(db_path, rp, "r1")
        got = storage.read_trade_raw(db_path, "risk_premium")
        assert got.iloc[0]["biz_key"] == "EP_hs300_fed_20261126"
        assert got.iloc[0]["series_code"] == "hs300_fed"
        assert got.iloc[0]["series_name"] == "沪深300风险溢价率(FED差值)"


class TestCsiDividendPremiumDerivation:
    """中证红利股息溢价率 = 中证红利股息率 − 当日 cn_10y（纯函数 + 处理器落库）。"""

    def test_derive_only_when_yield_and_bond_both_present(self):
        raw_rows = [
            {"trade_date": "2026-12-16", "series_code": "csi_dividend_yield",
             "risk_premium": 4.30, "close": 5510.0},
            {"trade_date": "2026-12-17", "series_code": "csi_dividend_fed",
             "risk_premium": 9.80, "close": 5520.0},
            {"trade_date": "2026-12-17", "series_code": "csi_dividend_yield",
             "risk_premium": 4.2251, "close": 5528.6},
            {"trade_date": "2026-12-18", "series_code": "csi_dividend_yield",
             "risk_premium": 4.10, "close": None},  # 无当日债券收益率 → 跳过
        ]
        bond_rows = [
            {"trade_date": "2026-12-16", "cn_10y": 1.5018},
            {"trade_date": "2026-12-17", "cn_10y": 1.4908},
            {"trade_date": "2026-12-18", "cn_10y": None},
        ]
        out = compute_csi_dividend_premium_rows(
            raw_rows, bond_rows, collected_at="2026-12-18 09:00:00", run_id="r1")
        assert [r["trade_date"] for r in out] == ["2026-12-16", "2026-12-17"]
        first, second = out
        assert first["series_code"] == "csi_dividend"
        assert first["series_name"] == "中证红利股息溢价率"
        assert first["risk_premium"] == pytest.approx(2.7982)
        assert first["biz_key"] == "EP_csi_dividend_20261216"
        assert first["close"] == pytest.approx(5510.0)
        assert first["source"].startswith("派生：")
        assert first["run_id"] == "r1" and first["collected_at"] == "2026-12-18 09:00:00"
        assert second["risk_premium"] == pytest.approx(2.7343)
        # 股息行 close 缺失时可回退到同日的 csi_dividend_fed 收盘
        assert second["close"] == pytest.approx(5528.6)

    def test_recompute_writes_derived_row_and_percentile(self, db_path):
        from market_data.processors.trade import recompute_trade_premium_percentiles

        raw = pd.DataFrame([
            {"trade_date": "2026-12-16", "series_code": "csi_dividend_fed",
             "series_name": "中证红利风险溢价率(FED差值)", "risk_premium": 9.80,
             "close": 5510.0, "source": "测试"},
            {"trade_date": "2026-12-16", "series_code": "csi_dividend_yield",
             "series_name": "中证红利股息率", "risk_premium": 4.30,
             "close": 5510.0, "source": "测试"},
            {"trade_date": "2026-12-17", "series_code": "csi_dividend_yield",
             "series_name": "中证红利股息率", "risk_premium": 4.2251,
             "close": 5528.6, "source": "测试"},
        ])
        bond = pd.DataFrame([
            {"trade_date": "2026-12-16", "cn_10y": 1.5018},
            {"trade_date": "2026-12-17", "cn_10y": 1.4908},
        ])
        storage.upsert_trade_risk_premium(db_path, raw, "seed")
        storage.upsert_trade_bond_yield(db_path, bond, "seed")
        assert recompute_trade_premium_percentiles(db_path, run_id="", full=True) == 5

        got_raw = storage.read_trade_raw(db_path, "risk_premium")
        derived = got_raw[got_raw["series_code"] == "csi_dividend"].sort_values("trade_date")
        assert len(derived) == 2
        assert derived["risk_premium"].tolist() == pytest.approx([2.7982, 2.7343])
        assert derived.iloc[0]["close"] == pytest.approx(5510.0)

        pct = storage.read_trade_premium_percentile(db_path)
        assert set(pct["series_code"]) == {
            "csi_dividend_fed", "csi_dividend_yield", "csi_dividend"}
        assert len(pct[pct["series_code"] == "csi_dividend"]) == 2
        last = pct[(pct["series_code"] == "csi_dividend")
                   & (pct["trade_date"] == "2026-12-17")].iloc[0]
        assert last["value"] == pytest.approx(2.7343)
