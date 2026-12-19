#!/usr/bin/env python3
"""线上部署只读验收：判定 2026-12-19 这批改造是否已真正上线。

线上 43.138.227.115 由服务器周期拉取 + 重建镜像部署，本机无法 SSH 触发；本脚本只发
GET 请求（不触发采集、不写库），把「代码版本 / 采集目录 / 看板图 / 数据口径」四层
逐项验收，输出清单并用退出码给结论（0=全部通过，1=未通过/未部署完成）。

检查项：
  1. /api/health                     服务存活
  2. /static/dist/app.js             含 us_employment、东方财富美国（新版前端产物）
  3. /api/catalog                    宏观目录 53 项、8 个 em_usa_*、0 个 fred_*
  4. /api/dashboard/macro-us         4 图（含 us_employment 双系列、核心 PPI 同比）
  5. /api/dashboard/futures          8 图（股指期货双口径，旧提交已带）
  6. 数据口径                        us_employment 的「美国失业率」有有效数值
                                      （说明离线增量 SQL 已在线上执行）

用法：
    python3 scripts/ops/verify_online_20261219.py
    python3 scripts/ops/verify_online_20261219.py --base http://127.0.0.1:8000
    python3 scripts/ops/verify_online_20261219.py --json
"""
from __future__ import annotations

import argparse
import json
import urllib.error
import urllib.request
from typing import Any

DEFAULT_BASE = "http://43.138.227.115:8000"
EXPECTED_MICRO = 53
EXPECTED_EM_IFACES = {
    "em_usa_gdp", "em_usa_cpi_yoy", "em_usa_core_cpi_yoy", "em_usa_core_ppi_yoy",
    "em_usa_nonfarm", "em_usa_rate_upper", "em_usa_rate_lower",
    "em_usa_unemployment_rate",
}
EXPECTED_US_CHARTS = {"us_gdp", "us_prices", "us_employment", "us_rates"}


def _get(base: str, path: str, timeout: float) -> tuple[int, str]:
    # 直连公网 IP：显式禁用环境代理，避免本机 HTTP_PROXY 把请求转走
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
    raw: dict = {}

    def add(name: str, ok: bool, detail: str) -> None:
        out.append({"name": name, "ok": bool(ok), "detail": detail})

    try:
        health = _json_get(base, "/api/health", timeout)
        add("health", health.get("status") == "ok", f"status={health.get('status')}")
    except Exception as exc:  # noqa: BLE001 - 网络异常统一转成一个未通过项
        add("health", False, f"请求失败：{exc}")
        return out, raw

    # 前端产物（新版标记）
    try:
        code, app_js = _get(base, "/static/dist/app.js", timeout)
        new_marks = [m for m in ("us_employment", "东方财富美国") if m in app_js]
        add("frontend_bundle", code == 200 and len(new_marks) == 2,
            f"HTTP {code}，新版标记 {new_marks or '无'}，{len(app_js)} 字符")
    except Exception as exc:  # noqa: BLE001
        add("frontend_bundle", False, f"请求失败：{exc}")

    # 采集目录
    try:
        catalog = _json_get(base, "/api/catalog", timeout)
        macro = catalog.get("macro") or []
        ifaces = {str(x.get("iface")) for x in macro if isinstance(x, dict)}
        em = ifaces & EXPECTED_EM_IFACES
        fred = sorted(i for i in ifaces if i.startswith("fred_"))
        add("catalog_macro", len(macro) == EXPECTED_MICRO and em == EXPECTED_EM_IFACES and not fred,
            f"宏观 {len(macro)} 项，em_usa_* {len(em)}/8，fred_* {len(fred)}"
            + (f" ({','.join(fred)})" if fred else ""))
        raw["catalog_macro"] = len(macro)
        raw["fred_ifaces"] = fred
    except Exception as exc:  # noqa: BLE001
        add("catalog_macro", False, f"请求失败：{exc}")

    # 美国宏观看板
    us: dict = {}
    try:
        us = _json_get(base, "/api/dashboard/macro-us?months=12", timeout)
        charts = us.get("charts") or []
        ids = {str(c.get("id")) for c in charts if isinstance(c, dict)}
        add("macro_us_charts", ids == EXPECTED_US_CHARTS,
            f"{len(charts)} 图：{sorted(ids)}")
        raw["macro_us_charts"] = sorted(ids)
    except Exception as exc:  # noqa: BLE001
        add("macro_us_charts", False, f"请求失败：{exc}")

    # 新口径数据（失业率 + 核心 PPI 同比）
    try:
        by_id = {str(c.get("id")): c for c in us.get("charts") or [] if isinstance(c, dict)}
        emp = by_id.get("us_employment", {})
        prices = by_id.get("us_prices", {})
        price_names = {str(s.get("name")) for s in prices.get("series") or []}
        unemployment = next((s for s in emp.get("series") or []
                             if str(s.get("name")) == "美国失业率"), None)
        values = [v for _, v in (unemployment or {}).get("data") or [] if v is not None]
        add("us_data", unemployment is not None and bool(values)
            and "美国核心PPI同比" in price_names and "美国PPI同比" not in price_names,
            f"失业率 {'有' if unemployment is not None else '无'}系列/{len(values)} 个有效值，"
            f"价格图系列 {sorted(price_names)}")
        raw["unemployment_last"] = values[-1] if values else None
    except Exception as exc:  # noqa: BLE001
        add("us_data", False, f"解析失败：{exc}")

    # 股指期货双口径（较早提交已带，用于确认线上确实重建过镜像）
    try:
        fut = _json_get(base, "/api/dashboard/futures?months=0", timeout)
        n = len(fut.get("charts") or [])
        add("futures_charts", n == 8, f"{n} 图（期望 8）")
    except Exception as exc:  # noqa: BLE001
        add("futures_charts", False, f"请求失败：{exc}")

    return out, raw


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="线上部署只读验收（2026-12-19）")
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
        print(f"结论：{'全部通过，2026-12-19 改造已上线' if ok else '未通过 —— 线上尚未部署到 1a9ca40 或增量 SQL 未执行'}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
