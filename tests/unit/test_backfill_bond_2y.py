"""回填脚本：中美 2 年期国债收益率补数（幂等、只写 2 年两列、仅已存在日期）。"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pandas as pd

import market_data.storage as storage

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "ops" / "backfill_bond_2y.py"


def _load():
    spec = importlib.util.spec_from_file_location("backfill_bond_2y", _SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def test_backfill_two_year_fills_only_existing_dates_and_columns(tmp_path):
    mod = _load()
    db = tmp_path / "market.db"
    storage.init_schema(db)
    storage.upsert_trade_bond_yield(db, pd.DataFrame([
        {"trade_date": "2026-12-01", "cn_1y": 1.17, "cn_10y": 1.56, "us_10y": 5.06},
        {"trade_date": "2026-12-02", "cn_1y": 1.18, "cn_10y": 1.55, "us_10y": 5.05},
    ]), "seed")
    storage.upsert_trade(db, pd.DataFrame([
        {"trade_date": "2026-12-01", "total_amount": 1000.0, "cn_10y": 1.56, "us_10y": 5.06},
    ]), "seed")
    before = storage.data_version(db)

    values = {
        "2026-12-01": (1.2035, 4.6234),
        "2026-12-02": (None, 4.65),  # 中国 2 年缺值：只补美债，不回填中国列
        "2026-12-03": (1.30, 4.70),  # 库内无该交易日：不新增行
    }
    stats = mod.backfill(db, values)
    assert stats["raw_matched"] == 2 and stats["raw_updated"] == 2
    assert stats["obs_matched"] == 1 and stats["obs_updated"] == 1
    assert stats["raw_missing"] == 1
    assert stats["version"] == before + 1

    raw = {r["trade_date"]: r for _, r in storage.read_trade_raw(db, "bond_yield").iterrows()}
    assert set(raw) == {"2026-12-01", "2026-12-02"}  # 不新增交易日
    assert raw["2026-12-01"]["cn_2y"] == 1.2035 and raw["2026-12-01"]["us_2y"] == 4.6234
    assert raw["2026-12-01"]["cn_10y"] == 1.56  # 既有列不动
    assert pd.isna(raw["2026-12-02"]["cn_2y"]) and raw["2026-12-02"]["us_2y"] == 4.65
    wide = storage.read_trade(db).iloc[0]
    assert wide["cn_2y"] == 1.2035 and wide["us_2y"] == 4.6234
    assert wide["cn_10y"] == 1.56

    # 幂等：重复执行不再改动，也不推进 data_version
    again = mod.backfill(db, values)
    assert again["raw_updated"] == 0 and again["obs_updated"] == 0
    assert again["version"] is None
    assert storage.data_version(db) == before + 1


def test_fetch_two_year_values_parses_source_and_skips_empty(tmp_path, monkeypatch):
    mod = _load()
    import sys
    import types

    fake_df = pd.DataFrame([
        {"日期": "2026-12-01", "中国国债收益率2年": 1.2035, "美国国债收益率2年": 4.6234},
        {"日期": "2026-12-02", "中国国债收益率2年": float("nan"), "美国国债收益率2年": 4.65},
        {"日期": "2026-12-03", "中国国债收益率2年": float("nan"), "美国国债收益率2年": float("nan")},
        {"日期": "2005-12-30", "中国国债收益率2年": 1.0, "美国国债收益率2年": 4.0},
    ])
    fake = types.SimpleNamespace(bond_zh_us_yield_em=lambda start_date: fake_df)
    monkeypatch.setitem(sys.modules, "akshare", fake)
    vals = mod.fetch_two_year_values("2006-01-01")
    assert vals == {
        "2026-12-01": (1.2035, 4.6234),
        "2026-12-02": (None, 4.65),
    }
    import json
    json.dumps(vals)  # 保证值可序列化（无 numpy nan）
