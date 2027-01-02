"""估值总览：12 指数 PE/PB + 中证红利/沪深300 风险溢价率/股息率/股息溢价率。"""
from __future__ import annotations

import pandas as pd

from market_data.processors.dashboard import (
    VALUATION_DIM_KEYS,
    build_valuation_overview,
    valuation_payload_for_dim,
)

EXPECTED_INDEXES = [
    "万得全A", "上证指数", "沪深300", "中证红利", "科创50", "科创综指",
    "创业板指", "中证500", "中证1000", "中证2000", "纳斯达克100", "标普500",
]


def _pct_df():
    codes = [
        "pe_wind_a", "pb_wind_a", "pe_sh", "pb_sh", "pe_hs300", "pb_hs300",
        "pe_zzhl", "pb_zzhl", "pe_kc50", "pb_kc50", "pe_kczz", "pb_kczz",
        "pe_cyb", "pb_cyb", "pe_csi500", "pb_csi500", "pe_csi1000", "pb_csi1000",
        "pe_csi2000", "pb_csi2000", "pe_ndx", "pb_ndx", "pe_spx", "pb_spx",
        "hs300_fed", "hs300_dividend", "csi_dividend_fed", "csi_dividend_yield",
        "csi_dividend",
    ]
    rows = []
    for i, code in enumerate(codes):
        # 每个序列两行：较早一行用于校验只取最新一行
        rows.append({
            "trade_date": "2026-12-30", "series_code": code,
            "value": 1.0, "pct_3y": 1.0, "pct_5y": 1.0, "pct_10y": 1.0,
            "n_3y": 10, "n_5y": 10, "n_10y": 10,
        })
        rows.append({
            "trade_date": "2026-12-31", "series_code": code,
            "value": 10.0 + i, "pct_3y": 10.0 + i, "pct_5y": 20.0 + i,
            "pct_10y": 30.0 + i, "n_3y": 727, "n_5y": 1212, "n_10y": 2428,
        })
    # 溢价/股息类最新日期为 2026-12-28（与 PE/PB 不同步）
    for r in rows:
        if r["series_code"] in ("hs300_fed", "hs300_dividend", "csi_dividend_fed",
                                "csi_dividend_yield", "csi_dividend"):
            r["trade_date"] = "2026-12-28"
    return pd.DataFrame(rows)


def test_overview_covers_all_indexes_and_extra_metrics():
    ov = build_valuation_overview(_pct_df())
    assert [ix["name"] for ix in ov["indexes"]] == EXPECTED_INDEXES
    assert "overview" in VALUATION_DIM_KEYS
    flat = [(ix["name"], r["metric"]) for ix in ov["indexes"] for r in ix["rows"]]
    # 12 指数 × PE/PB = 24 行；中证红利 +3（含股息率）、沪深300 +2（不含股息率），共 29 行
    assert len(flat) == 29
    assert ("沪深300", "股息率") not in flat
    hs = next(ix for ix in ov["indexes"] if ix["name"] == "沪深300")
    csi = next(ix for ix in ov["indexes"] if ix["name"] == "中证红利")
    assert [r["metric"] for r in hs["rows"]] == [
        "PE", "PB", "风险溢价率", "股息溢价率"]
    assert [r["metric"] for r in csi["rows"]] == [
        "PE", "PB", "风险溢价率", "股息率", "股息溢价率"]
    # 额外指标：百分位方向反向（越高越便宜）
    assert all(r["invert"] is True for r in hs["rows"][2:] + csi["rows"][2:])
    assert all(r["invert"] is False for r in hs["rows"][:2] + csi["rows"][:2])


def test_overview_highlight_focus_and_latest_row():
    ov = build_valuation_overview(_pct_df())
    rows = [(ix["name"], r["metric"], r) for ix in ov["indexes"] for r in ix["rows"]]
    highlight = [(name, metric) for name, metric, r in rows if r["highlight"]]
    assert highlight == [("沪深300", "风险溢价率"), ("中证红利", "股息溢价率")]
    focus = [(name, metric) for name, metric, r in rows if r["focus"]]
    assert focus == [("上证指数", "PE"), ("科创50", "PE"), ("创业板指", "PE")]
    # 取每个序列最新一行：pe_wind_a 是 codes[0] → 最新值 10.0、3y 10.0；日期 12-31
    pe_wind = next(r for name, metric, r in rows if name == "万得全A" and metric == "PE")
    assert pe_wind["value"] == 10.0
    assert pe_wind["pct_3y"] == 10.0 and pe_wind["n_10y"] == 2428
    assert pe_wind["date"] == "2026-12-31" and pe_wind["unit"] == "倍"
    # 溢价类日期与单位
    hs_fed = next(r for name, metric, r in rows if name == "沪深300" and metric == "风险溢价率")
    assert hs_fed["date"] == "2026-12-28" and hs_fed["unit"] == "%"
    assert ov["updated"] == {"pe_pb": "2026-12-31", "premium": "2026-12-28"}
    assert ov["thresholds"] == {"3y": 700, "5y": 1180, "10y": 2400}


def test_overview_handles_empty_and_payload_dim_filter():
    ov = build_valuation_overview(None)
    assert len(ov["indexes"]) == 12
    assert sum(len(ix["rows"]) for ix in ov["indexes"]) == 29
    assert ov["updated"] == {"pe_pb": "", "premium": ""}
    assert all(r["value"] is None and r["date"] == ""
               for ix in ov["indexes"] for r in ix["rows"])

    payload = {
        "charts": [
            {"id": "val_pe_sh", "dim": "sh"},
            {"id": "val_pe_ndl", "dim": "overview"},
        ],
        "overview": ov,
    }
    ov_out = valuation_payload_for_dim(payload, "overview")
    assert [c["id"] for c in ov_out["charts"]] == ["val_pe_ndl"]
    assert "overview" in ov_out and ov_out["dim"] == "overview"
    sh_out = valuation_payload_for_dim(payload, "sh")
    assert [c["id"] for c in sh_out["charts"]] == ["val_pe_sh"]
    assert "overview" not in sh_out
