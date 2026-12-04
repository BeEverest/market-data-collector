"""DWS 汇总层口径一致性测试。

核心约束：DWS 宽表算出的环比/净流入，必须与 `processors.etf_change` 的
pandas 实现逐行一致——否则看板换了数据来源就会悄悄改口径。

同时覆盖：
- 数据版本水位推进（写操作后 ADS 必须失效）；
- DWS 缺失/落后时读取回退到 pandas 计算；
- 月份窗口下推与全量读取结果一致。
"""
from __future__ import annotations

import pandas as pd
import pytest

import market_data.storage as storage
from market_data.processors import dw
from market_data.processors.etf_change import compute_etf_changes


def _seed(db: str) -> None:
    """构造覆盖多代码、含折算日、含零份额边界的 ETF 样本。"""
    rows = [
        # code, date, shares, nav, cap
        ("510050", "2026-10-17", 100.0, 3.500, 350.0),
        ("510050", "2026-10-20", 110.0, 3.600, 396.0),
        ("510050", "2026-10-21", 108.5, 3.550, 385.175),
        # 份额折算日：净值翻倍、份额减半 → 净流入应为空
        ("510300", "2026-10-17", 200.0, 1.000, 200.0),
        ("510300", "2026-10-20", 100.0, 2.000, 200.0),
        ("510300", "2026-10-21", 101.0, 2.010, 203.01),
        # 零份额边界：变化率为空、变化值仍可计算
        ("159915", "2026-10-17", 0.0, 1.200, 0.0),
        ("159915", "2026-10-20", 5.0, 1.250, 6.25),
        # 单日新代码：首日无基准，四项均为空
        ("588080", "2026-10-20", 10.0, 1.100, 11.0),
    ]
    df = pd.DataFrame([
        {"基金代码": c, "基金简称": f"ETF{c}", "交易市场": "SH", "交易日期": d,
         "份额(亿份)": s, "单位净值(元)": n, "规模(亿元)": cap,
         "数据源": "test", "采集时间": d}
        for c, d, s, n, cap in rows
    ])
    storage.upsert_etf(db, df, run_id="test")


def _pandas_reference(db: str) -> pd.DataFrame:
    _, etf = storage.read_etf(db, limit=None)
    return compute_etf_changes(etf).set_index(["基金代码", "交易日期"]).sort_index()


def _dws_frame(db: str) -> pd.DataFrame:
    _, df = storage.read_etf_with_changes(db, limit=None)
    return df.set_index(["基金代码", "交易日期"]).sort_index()


COLUMNS = ["份额变化(亿份)", "份额变化率(%)", "规模变化(亿元)", "规模变化率(%)", "净流入(亿元)"]


class TestDwsMatchesPandas:
    def test_all_change_columns_match(self, tmp_path):
        db = str(tmp_path / "dw.db")
        _seed(db)
        dw.refresh_dws(db, force=True)

        ref = _pandas_reference(db)
        got = _dws_frame(db)
        assert list(got.index) == list(ref.index)
        for col in COLUMNS:
            left = ref[col].astype("float64")
            right = got[col].astype("float64")
            assert left.round(4).fillna(-999).equals(right.round(4).fillna(-999)), (
                f"{col} 与 pandas 口径不一致\n{pd.DataFrame({'pandas': left, 'dws': right})}"
            )

    def test_split_day_net_inflow_is_null(self, tmp_path):
        db = str(tmp_path / "dw.db")
        _seed(db)
        dw.refresh_dws(db, force=True)
        got = _dws_frame(db)
        # 510300 在 2026-10-20 净值翻倍，视为份额折算，净流入置空
        assert pd.isna(got.loc[("510300", "2026-10-20"), "净流入(亿元)"])
        # 折算次日恢复正常计算
        assert got.loc[("510300", "2026-10-21"), "净流入(亿元)"] == pytest.approx(2.01)

    def test_first_record_has_no_change(self, tmp_path):
        db = str(tmp_path / "dw.db")
        _seed(db)
        dw.refresh_dws(db, force=True)
        got = _dws_frame(db)
        first = got.loc[("510050", "2026-10-17")]
        assert pd.isna(first["份额变化(亿份)"])
        assert pd.isna(first["份额变化率(%)"])

    def test_window_months_matches_full_read(self, tmp_path):
        db = str(tmp_path / "dw.db")
        _seed(db)
        dw.refresh_dws(db, force=True)
        total_win, win = storage.read_etf_with_changes(db, window_months=1)
        total_all, all_df = storage.read_etf_with_changes(db, limit=None)
        # 样本都落在最近一个月内，窗口结果应与全量一致
        assert total_win == total_all
        assert len(win) == len(all_df)


class TestFallbackAndWatermark:
    def test_falls_back_to_pandas_without_dws(self, tmp_path):
        db = str(tmp_path / "dw.db")
        _seed(db)
        # 未构建 DWS：读取应自动回退，且结果仍然正确
        storage.set_meta(db, dw.DWS_ETF_VERSION_KEY, "-1")
        total, df = storage.read_etf_with_changes(db, limit=None)
        assert total == 9
        ref = _pandas_reference(db)
        got = df.set_index(["基金代码", "交易日期"]).sort_index()
        for col in COLUMNS:
            assert ref[col].round(4).fillna(-999).equals(
                got[col].astype("float64").round(4).fillna(-999)
            )

    def test_stale_dws_is_detected(self, tmp_path):
        db = str(tmp_path / "dw.db")
        _seed(db)
        dw.refresh_dws(db, force=True)
        assert dw.dws_status(db)["up_to_date"] is True

        # 再写一条数据：data_version 前进，DWS 水位落后
        storage.upsert_etf(db, pd.DataFrame([{
            "基金代码": "510050", "基金简称": "ETF510050", "交易市场": "SH",
            "交易日期": "2026-10-22", "份额(亿份)": 109.0, "单位净值(元)": 3.6,
            "规模(亿元)": 392.4, "数据源": "test", "采集时间": "2026-10-22",
        }]), run_id="test")
        assert dw.dws_status(db)["up_to_date"] is False

        # 水位落后时读取回退到 pandas，保证读到的永远是最新数据
        total, df = storage.read_etf_with_changes(db, limit=None)
        assert total == 10

        # 刷新后水位对齐
        dw.refresh_dws(db)
        assert dw.dws_status(db)["up_to_date"] is True

    def test_data_version_increases_on_write(self, tmp_path):
        db = str(tmp_path / "dw.db")
        _seed(db)
        v1 = storage.data_version(db)
        assert v1 > 0
        storage.upsert_etf(db, pd.DataFrame([{
            "基金代码": "510050", "基金简称": "ETF510050", "交易市场": "SH",
            "交易日期": "2026-10-23", "份额(亿份)": 110.0, "单位净值(元)": 3.6,
            "规模(亿元)": 396.0, "数据源": "test", "采集时间": "2026-10-23",
        }]), run_id="test")
        assert storage.data_version(db) > v1


class TestAdsSnapshot:
    def test_snapshot_roundtrip(self, tmp_path):
        db = str(tmp_path / "dw.db")
        _seed(db)
        version = storage.data_version(db)
        payload = {"charts": [{"id": "x", "name": "中文"}], "months": 12}
        storage.write_dashboard_snapshot(db, "k1", version, payload, build_ms=5)

        assert storage.read_dashboard_snapshot(db, "k1", version)["months"] == 12
        # 版本不一致视为未命中
        assert storage.read_dashboard_snapshot(db, "k1", version + 1) is None
        # 不存在的键
        assert storage.read_dashboard_snapshot(db, "nope", version) is None

    def test_snapshot_pruned_to_max(self, tmp_path):
        db = str(tmp_path / "dw.db")
        _seed(db)
        version = storage.data_version(db)
        for i in range(storage.ADS_SNAPSHOT_MAX + 5):
            storage.write_dashboard_snapshot(db, f"k{i}", version, {"i": i})
        left = storage.read_dashboard_snapshot(db, f"k{storage.ADS_SNAPSHOT_MAX + 4}", version)
        assert left is not None
        assert storage.read_dashboard_snapshot(db, "k0", version) is None

    def test_clear_snapshots(self, tmp_path):
        db = str(tmp_path / "dw.db")
        _seed(db)
        version = storage.data_version(db)
        storage.write_dashboard_snapshot(db, "k1", version, {"a": 1})
        assert storage.clear_dashboard_snapshots(db) == 1
        assert storage.read_dashboard_snapshot(db, "k1", version) is None

    def test_stale_version_purged_on_new_snapshot(self, tmp_path):
        """写入新版本快照时，旧版本的快照应被清理，避免无谓占空间。"""
        db = str(tmp_path / "dw.db")
        _seed(db)
        v1 = storage.data_version(db)
        storage.write_dashboard_snapshot(db, "k1", v1, {"a": 1})
        storage.write_dashboard_snapshot(db, "k2", v1 + 1, {"a": 2})
        # 旧版本快照已清掉；新版本可正常命中
        assert storage.read_dashboard_snapshot(db, "k1", v1) is None
        assert storage.read_dashboard_snapshot(db, "k2", v1 + 1) == {"a": 2}


class TestEtfPeriodDimension:
    """日/周/月时间维度：周/月聚合表与日频宽表口径一致，且与 pandas 回退相同。"""

    @staticmethod
    def _seed_week(db: str) -> None:
        rows = [
            ("510050", "2026-11-02", 100.0, 3.0, 300.0),
            ("510050", "2026-11-03", 110.0, 3.2, 352.0),
            ("510050", "2026-11-04", 108.0, 3.1, 334.8),
            ("510050", "2026-11-09", 108.0, 3.1, 334.8),
            ("510050", "2026-11-10", 120.0, 3.0, 360.0),
        ]
        df = pd.DataFrame([
            {"基金代码": c, "基金简称": "ETF" + c, "交易市场": "SH", "交易日期": d,
             "份额(亿份)": s, "单位净值(元)": n, "规模(亿元)": cap,
             "数据源": "test", "采集时间": d}
            for c, d, s, n, cap in rows
        ])
        storage.upsert_etf(db, df, run_id="test")

    def test_week_month_aggregation_matches_daily_sum(self, tmp_path):
        db = str(tmp_path / "dw.db")
        self._seed_week(db)
        assert dw.refresh_dws(db, force=True)["period_rows"] == 3
        with storage.connect(db) as conn:
            rows = { (r["period_type"], r["period_start"]): r
                     for r in conn.execute("SELECT * FROM dws_etf_period") }

        # 第一周：份额变化 10 + (-2) = 8；净流入 10*3.2 + (-2)*3.1 = 25.8
        w1 = rows[("week", "2026-11-02")]
        assert w1["shares_chg"] == pytest.approx(8.0)
        assert w1["net_inflow"] == pytest.approx(25.8)
        assert w1["trading_days"] == 3
        assert w1["shares"] == pytest.approx(108.0)  # 存量取期末
        w2 = rows[("week", "2026-11-09")]
        assert w2["shares_chg"] == pytest.approx(12.0)
        assert w2["net_inflow"] == pytest.approx(36.0)
        assert w2["trading_days"] == 2

        # 月度 = 各周之和（可 telescoping 成期末−期初存量），净流入同为各周之和
        m = rows[("month", "2026-11-01")]
        assert m["shares_chg"] == pytest.approx(w1["shares_chg"] + w2["shares_chg"])
        assert m["net_inflow"] == pytest.approx(w1["net_inflow"] + w2["net_inflow"])
        assert m["trading_days"] == 5
        assert m["shares"] == pytest.approx(120.0)

    def test_read_etf_period_and_fallback_agree(self, tmp_path):
        db = str(tmp_path / "dw.db")
        self._seed_week(db)
        dw.refresh_dws(db, force=True)

        total, week = storage.read_etf_period(db, "week")
        assert total == 2
        row = week[week["交易日期"] == "2026-11-02"].iloc[0]
        assert row["份额变化(亿份)"] == pytest.approx(8.0)
        assert row["净流入(亿元)"] == pytest.approx(25.8)

        _, month = storage.read_etf_period(db, "month")
        assert list(month["交易日期"]) == ["2026-11-01"]
        assert month.iloc[0]["份额变化(亿份)"] == pytest.approx(20.0)

        # DWS 水位落后时走 pandas 回退，结果与 SQL 聚合一致
        storage.set_meta(db, dw.DWS_ETF_VERSION_KEY, "-1")
        total_fb, week_fb = storage.read_etf_period(db, "week")
        assert total_fb == total
        for col in ["份额变化(亿份)", "净流入(亿元)", "份额(亿份)"]:
            left = week.set_index("交易日期")[col].sort_index().round(4)
            right = week_fb.set_index("交易日期")[col].sort_index().round(4)
            assert left.fillna(-999).equals(right.fillna(-999)), col

    def test_status_tracks_period_table(self, tmp_path):
        db = str(tmp_path / "dw.db")
        self._seed_week(db)
        dw.refresh_dws(db, force=True)
        status = dw.dws_status(db)
        assert status["etf_period"]["rows"] == 3
        assert status["etf_period"]["types"] == ["week", "month"]
        assert status["up_to_date"] is True

        # 新写入数据后水位落后，读取仍应回退到最新口径
        storage.upsert_etf(db, pd.DataFrame([{
            "基金代码": "510050", "基金简称": "ETF510050", "交易市场": "SH",
            "交易日期": "2026-11-11", "份额(亿份)": 122.0, "单位净值(元)": 3.1,
            "规模(亿元)": 378.2, "数据源": "test", "采集时间": "2026-11-11",
        }]), run_id="test")
        assert dw.dws_status(db)["up_to_date"] is False
        dw.refresh_dws(db)
        assert dw.dws_status(db)["up_to_date"] is True
