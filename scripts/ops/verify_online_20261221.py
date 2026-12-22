#!/usr/bin/env python3
"""线上部署只读验收（2026-12-21 二期：中证红利7指标 + 宏观9图重排/默认3年 + 社零1月补全）。

只发 GET 请求（不触发采集、不写库），逐项验收代码版本、目录、宏观 9 图、默认区间、
自适应坐标轴、社零 1 月数据与估值 7 图/中证红利数据是否生效。

用法：
    python3 scripts/ops/verify_online_20261221.py
    python3 scripts/ops/verify_online_20261221.py --base http://127.0.0.1:8000
    python3 scripts/ops/verify_online_20261221.py --json
"""
from __future__ import annotations

import argparse
import json
import urllib.error
import urllib.request
from typing import Any

DEFAULT_BASE = "http://43.138.227.115:8000"
MACRO_ORDER = [
    "gdp_trade", "import_export", "price", "credit",
    "money_gap", "loan_new_chart", "hh_deposit", "gold", "m2_market",
]
MACRO_TITLES = [
    "图1：GDP", "图2：进出口", "图3：生产及消费", "图4：社融及人民币贷款",
    "图5：货币增速", "图6：人民币存款", "图7：居民存款", "图8：黄金当月新增/吨",
    "图9：A股总市值/M2",
]
VALUATION_IDS = [
    "val_hs300_fed", "val_hs300_dividend", "val_wind_fed", "val_wind_dividend",
    "val_csi_dividend_fed", "val_csi_dividend_yield", "val_csi_dividend",
]
CSI_CODES = {"csi_dividend_fed", "csi_dividend_yield"}


def _get(base: str, path: str, timeout: float) -> tuple[int, str]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(base.rstrip("/") + path, headers={"User-Agent": "mdc-verify/1.0"})
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")


def _json_get(base: str, path: str, timeout: float) -> dict:
    code, body = _get(base, path, timeout)
    if code != 200:
        raise RuntimeError(f"HTTP {code}")
    data = json.loads(body)
    if not isinstance(data, dict):
        raise RuntimeError("响应不是 JSON 对象")
    return data


def collect(base: str, timeout: float) -> tuple[list[dict], dict]:
    out: list[dict] = []
    raw: dict[str, Any] = {}

    def add(name: str, ok: bool, detail: str) -> None:
        out.append({"name": name, "ok": bool(ok), "detail": detail})

    try:
        health = _json_get(base, "/api/health", timeout)
        add("health", health.get("status") == "ok", f"status={health.get('status')}")
    except Exception as exc:  # noqa: BLE001
        add("health", False, f"请求失败：{exc}")
        return out, raw

    # 前端产物标记
    try:
        code, app_js = _get(base, "/static/dist/app.js", timeout)
        marks = [m for m in (
            "import_export", "adaptive_axis", "macro:'9 张图",
            "grp==='valuation'||grp==='macro'||grp==='macro_us'||grp==='fund'",
        ) if m in app_js]
        add("frontend_bundle", code == 200 and len(marks) == 4,
            f"HTTP {code}，新版标记 {marks}，{len(app_js)} 字符")
    except Exception as exc:  # noqa: BLE001
        add("frontend_bundle", False, f"请求失败：{exc}")

    # 采集目录：权益溢价与中证红利 7 指标
    try:
        catalog = _json_get(base, "/api/catalog", timeout)
        trade = catalog.get("trade") or []
        rp = next((x for x in trade if isinstance(x, dict) and x.get("code") == "risk_premium"), {})
        name = str(rp.get("name") or "")
        fields = str(rp.get("fields") or "")
        ok = "7 指标" in name and "中证红利" in fields
        add("catalog_trade", ok, f"risk_premium 名称={name!r}，fields 含中证红利={'中证红利' in fields}")
    except Exception as exc:  # noqa: BLE001
        add("catalog_trade", False, f"请求失败：{exc}")

    # 中国宏观：默认 36 个月、9 图顺序/标题/类型/自适应轴
    macro: dict = {}
    try:
        macro = _json_get(base, "/api/dashboard/macro", timeout)
        charts = [c for c in macro.get("charts") or [] if isinstance(c, dict)]
        by_id = {str(c.get("id")): c for c in charts}
        ids = [str(c.get("id")) for c in charts]
        titles = [str(c.get("title")) for c in charts]
        months = (macro.get("params") or {}).get("months")
        add("macro_default_months", months == 36, f"params.months={months}")
        add("macro_chart_order", ids == MACRO_ORDER, f"{len(charts)} 图：{ids}")
        add("macro_chart_titles", titles == MACRO_TITLES, f"titles={titles}")

        ok_details: list[str] = []
        failures: list[str] = []

        def expect(cond: bool, label: str) -> None:
            (ok_details if cond else failures).append(label)

        gdp = by_id.get("gdp_trade") or {}
        expect([s.get("name") for s in gdp.get("series") or []] == ["GDP", "GDP同比"], "图1 GDP系列")
        trade_c = by_id.get("import_export") or {}
        expect([(s.get("name"), s.get("type")) for s in trade_c.get("series") or []] ==
               [("进口额", "bar"), ("出口额", "bar"), ("进出口同比", "line")], "图2 进出口系列")
        price = by_id.get("price") or {}
        gap: dict = next((s for s in price.get("series") or [] if s.get("name") == "CPI-PPI剪刀差"), {})
        expect(gap.get("type") == "bar", "图3 CPI-PPI剪刀差为柱")
        credit = by_id.get("credit") or {}
        expect(credit.get("adaptive_axis") == [0], "图4 仅左轴自适应")
        mg = by_id.get("money_gap") or {}
        mg_gap: dict = next((s for s in mg.get("series") or [] if s.get("name") == "M1-M2剪刀差"), {})
        expect(mg_gap.get("type") == "bar" and mg_gap.get("y_axis_index") == 1
               and mg.get("adaptive_axis") == [0], "图5 M1-M2次轴柱+主轴上自适应")
        dep = by_id.get("loan_new_chart") or {}
        expect([s.get("name") for s in dep.get("series") or []] ==
               ["人民币存款当月新增", "人民币存款当月新增同比"]
               and dep.get("adaptive_axis") == [1], "图6 人民币存款系列+右轴自适应")
        hh = by_id.get("hh_deposit") or {}
        expect(hh.get("adaptive_axis") == [1], "图7 居民存款右轴自适应")
        expect((by_id.get("m2_market") or {}).get("adaptive_axis") is True, "图9 全轴自适应")
        add("macro_chart_config", not failures,
            "全部符合" if not failures else "未通过：" + "；".join(failures))
        raw["macro_ids"] = ids
        raw["macro_titles"] = titles
    except Exception as exc:  # noqa: BLE001
        add("macro_chart_order", False, f"请求失败：{exc}")

    # 社零 1 月数据：图3 社零同比应含每年 1 月点
    try:
        price = next(c for c in macro.get("charts") or [] if c.get("id") == "price")
        retail = next(s for s in price.get("series") or [] if s.get("name") == "社零同比")
        jan_dates = [d for d, v in retail.get("data") or [] if str(d).endswith("-01") and v is not None]
        add("retail_jan_data", len(jan_dates) >= 3,
            f"近3年社零同比 1 月点 {jan_dates}（期望含 3 个年度 1 月）")
        raw["retail_jan_dates"] = jan_dates
    except Exception as exc:  # noqa: BLE001
        add("retail_jan_data", False, f"解析失败：{exc}")

    # 美国宏观 / 基金行业默认 36 个月
    try:
        us = _json_get(base, "/api/dashboard/macro-us", timeout)
        fund = _json_get(base, "/api/dashboard/fund", timeout)
        us_m = (us.get("params") or {}).get("months")
        fund_m = (fund.get("params") or {}).get("months")
        add("other_dim_default_months", us_m == 36 and fund_m == 36
            and len(us.get("charts") or []) == 4 and len(fund.get("charts") or []) == 2,
            f"macro_us months={us_m}/{len(us.get('charts') or [])}图，"
            f"fund months={fund_m}/{len(fund.get('charts') or [])}图")
    except Exception as exc:  # noqa: BLE001
        add("other_dim_default_months", False, f"请求失败：{exc}")

    # 估值 7 图 + 中证红利数据已回补
    try:
        val = _json_get(base, "/api/dashboard/valuation", timeout)
        charts = [c for c in val.get("charts") or [] if isinstance(c, dict)]
        ids = [str(c.get("id")) for c in charts]
        months = (val.get("params") or {}).get("months")
        by_id = {str(c.get("id")): c for c in charts}
        csi_ok = True
        details: list[str] = []
        for cid in ("val_csi_dividend_fed", "val_csi_dividend_yield", "val_csi_dividend"):
            c = by_id.get(cid) or {}
            stats = c.get("stats") or {}
            series = c.get("series") or []
            n_points = len(series[0].get("data") or []) if series else 0
            ok = bool(series) and n_points > 100 and stats.get("cur_pct") is not None \
                and stats.get("value") is not None
            csi_ok = csi_ok and ok
            details.append(f"{cid}:{n_points}点/{stats.get('cur_pct')}")
        add("valuation_charts", ids == VALUATION_IDS and months == 36,
            f"months={months}，{len(charts)} 图：{ids}")
        add("csi_dividend_data", csi_ok, "；".join(details))
        raw["valuation_ids"] = ids
    except Exception as exc:  # noqa: BLE001
        add("valuation_charts", False, f"请求失败：{exc}")

    return out, raw


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="线上部署只读验收（2026-12-21 二期）")
    p.add_argument("--base", default=DEFAULT_BASE, help="服务根地址")
    p.add_argument("--timeout", type=float, default=20.0)
    p.add_argument("--json", action="store_true", help="只输出 JSON 报告")
    args = p.parse_args(argv)
    checks, raw = collect(args.base, args.timeout)
    ok = all(c["ok"] for c in checks)
    report: dict[str, Any] = {"base": args.base, "ok": ok, "checks": checks, "facts": raw}
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"线上部署验收：{args.base}")
        for c in checks:
            print(f"  [{'PASS' if c['ok'] else 'FAIL'}] {c['name']}: {c['detail']}")
        print(f"结论：{'全部通过，2026-12-21 二期改造已上线' if ok else '未通过 —— 线上尚未部署最新提交或数据尚未回补'}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
