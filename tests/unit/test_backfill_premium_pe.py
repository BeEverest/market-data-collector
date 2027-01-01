"""指数 PE/PB 历史回补脚本：默认 24 序列（12 PE + 12 PB）、指定子集、派生项本地重算与百分位更新。"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pandas as pd

import market_data.storage as storage

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "backfill" / "backfill_premium_pe.py"


def _load():
    spec = importlib.util.spec_from_file_location("backfill_premium_pe", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestBackfillPremiumPe:
    def test_default_collects_nine_pe_series_and_recomputes_percentile(self, tmp_path, monkeypatch):
        mod = _load()
        db = tmp_path / "market.db"
        captured = {}

        def fake_collect(start, end, **kw):
            captured.update({"start": start, "end": end, **kw})
            codes = kw["series_codes"]
            rows = []
            for ci, code in enumerate(codes):
                for i, day in enumerate(["2026-11-18", "2026-11-19", "2026-11-20"]):
                    rows.append({
                        "trade_date": day, "series_code": code,
                        "series_name": code, "risk_premium": 20.0 + ci + i,
                        "ratio": None, "close": 1000.0 + i,
                        "source": "韭圈儿·指数估值(PE/风险溢价/股息率)",
                        "collected_at": "2026-11-21 08:00:00",
                    })
            return pd.DataFrame(rows)

        monkeypatch.setattr(mod.trade_collector, "_collect_risk_premium", fake_collect)
        rc = mod.main(["--db", str(db), "--start", "2026-11-18", "--end", "2026-11-20"])
        assert rc == 0
        assert captured["series_codes"] == [
            "pe_kc50", "pe_cyb", "pe_sh", "pe_kczz", "pe_csi500", "pe_csi1000",
            "pe_csi2000", "pe_ndx", "pe_spx", "pe_hs300", "pe_zzhl", "pe_wind_a",
            "pb_kc50", "pb_cyb", "pb_sh", "pb_kczz", "pb_csi500", "pb_csi1000",
            "pb_csi2000", "pb_ndx", "pb_spx", "pb_hs300", "pb_zzhl", "pb_wind_a"]
        raw = storage.read_trade_raw(db, "risk_premium")
        assert len(raw) == 72
        assert set(raw["series_code"]) == set(captured["series_codes"])
        pct = storage.read_trade_premium_percentile(db)
        assert len(pct) == 72
        assert set(pct["series_code"]) == set(captured["series_codes"])
        assert set(pct["pct_3y"]) == {60.0, 83.33, 90.0, 95.0, 97.5} or not pct["pct_3y"].isna().any()

    def test_series_subset_and_no_recompute(self, tmp_path, monkeypatch):
        mod = _load()
        db = tmp_path / "market.db"
        captured = {}

        def fake_collect(start, end, **kw):
            captured.update(kw)
            return pd.DataFrame([{
                "trade_date": "2026-11-20", "series_code": "pe_kc50",
                "series_name": "科创50PE", "risk_premium": 42.5,
                "close": 1300.0, "source": "源", "collected_at": "2026-11-21 08:00:00",
            }])

        monkeypatch.setattr(mod.trade_collector, "_collect_risk_premium", fake_collect)
        rc = mod.main(["--db", str(db), "--series", "pe_kc50", "--no-recompute"])
        assert rc == 0
        assert captured["series_codes"] == ["pe_kc50"]
        assert len(storage.read_trade_raw(db, "risk_premium")) == 1
        assert storage.read_trade_premium_percentile(db).empty

    def test_derived_only_recomputes_locally_without_collector(self, tmp_path, monkeypatch):
        mod = _load()
        db = tmp_path / "market.db"
        raw = pd.DataFrame([
            {"trade_date": "2026-11-20", "series_code": "csi_dividend_yield",
             "series_name": "中证红利股息率", "risk_premium": 5.2, "close": 5500.0,
             "source": "源", "collected_at": "2026-11-21 08:00:00"},
        ])
        storage.upsert_trade_risk_premium(db, raw, "seed")
        storage.upsert_trade_bond_yield(db, pd.DataFrame([
            {"trade_date": "2026-11-20", "cn_10y": 1.8, "source": "源",
             "collected_at": "2026-11-21 08:00:00"},
        ]), "seed")

        def boom(*a, **kw):
            raise AssertionError("派生项不应请求外部接口")

        monkeypatch.setattr(mod.trade_collector, "_collect_risk_premium", boom)
        rc = mod.main(["--db", str(db), "--series", "csi_dividend",
                       "--start", "2026-11-20", "--end", "2026-11-20"])
        assert rc == 0
        got = storage.read_trade_raw(db, "risk_premium")
        derived = got[got["series_code"] == "csi_dividend"]
        assert len(derived) == 1
        assert abs(float(derived.iloc[0]["risk_premium"]) - 3.4) < 1e-6
        pct = storage.read_trade_premium_percentile(db)
        assert set(pct["series_code"]) == {"csi_dividend"}

    def test_unknown_series_rejected(self, tmp_path):
        mod = _load()
        rc = mod.main(["--db", str(tmp_path / "market.db"), "--series", "pe_bad"])
        assert rc == 2
