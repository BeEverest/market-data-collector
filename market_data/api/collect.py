"""采集触发、目录、ETF 导入、精确采集、数据清理与重试接口。

路由通过 ``router`` 挂到主应用（装配见 ``market_data/asgi.py``）。
"""
from __future__ import annotations

import shutil
import tempfile
import time
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile

# 业务层依赖（单向，不反向引用上层）
import market_data.storage as storage
from market_data.monitoring import Monitor
from ..collectors.index import catalog as index_catalog
from ..collectors.index import resolve_meta as resolve_index_meta
from ..collectors.macro import catalog as macro_catalog

router = APIRouter()

from . import dataio, runtime, state, tasks  # 模块级引用：调用时才取属性，测试打桩才能穿透
from .state import logger  # 导入期使用（装饰器等），必须直接绑定

@router.post("/api/collect")
def api_collect(payload: dict | None = None):
    payload = payload or {}
    macro_only = bool(payload.get("macro_only", False))
    etf_only = bool(payload.get("etf_only", False))
    index_only = bool(payload.get("index_only", False))
    start = str(payload.get("start") or "").strip() or None
    end = str(payload.get("end") or "").strip() or None
    partial = macro_only or etf_only or index_only
    kind = "collect_partial" if partial else "collect_full"
    scope = ("宏观" if macro_only else ("ETF" if etf_only else ("指数" if index_only else "全部")))
    job_id = tasks._submit(kind, lambda: tasks._do_collect(macro_only, etf_only, index_only, start, end),
                     name=f"{'精确' if partial else '全量'}采集（{scope}）",
                     params={"macro_only": macro_only, "etf_only": etf_only,
                             "index_only": index_only, "start": start, "end": end})
    return {"job_id": job_id}

@router.get("/api/catalog")
def api_catalog():
    """目录接口：结果缓存 120s。原实现每次都要重读全量 CSV 再 groupby（约 0.6s），
    而目录是配置清单、变化极少，每次刷新都重算纯属浪费。"""
    now = time.time()
    data = state._CATALOG_CACHE.get("data")
    if data is not None and now - float(state._CATALOG_CACHE.get("at") or 0) < state._CATALOG_TTL_SEC:
        return data
    data = _build_catalog()
    state._CATALOG_CACHE.update({"at": now, "data": data})
    return data

def _build_catalog():
    """返回可精确采集的指标/基金清单，供前端下拉。"""
    cfg = runtime._cfg()
    macro_items = macro_catalog()
    # 用最新数据补充每个指标的数据条数与日期范围，便于用户选择
    macro_df = dataio._read_csv("macro")
    if not macro_df.empty:
        stats = macro_df.groupby("指标代码")["日期"].agg(["count", "min", "max"]).to_dict("index")
        for item in macro_items:
            s = stats.get(item["code"])
            if s:
                item["rows"] = int(s["count"])
                item["last_date"] = str(s["max"])
                item["first_date"] = str(s["min"])
    for item in macro_items:
        item.setdefault("rows", 0)
        item.setdefault("last_date", "")
        item.setdefault("first_date", "")

    etf_view = runtime._etf_config_view()
    etf_codes = etf_view["codes"]
    name_map = {it["code"]: it["name"] for it in etf_view["items"]}
    listing = {it["code"]: it["listing_date"] for it in etf_view["items"]}
    etf_stats = dataio._data_coverage("etf", "基金代码", "交易日期")
    etf_items = []
    for code in etf_codes:
        item = {
            "code": code, "name": name_map.get(code, ""), "iface": "etf.shares+nav",
            "unit": "亿份 / 亿元", "granularity": "交易日",
            "source": "上交所/深交所份额 + 天天基金净值",
            "listing_date": listing.get(code, ""),
        }
        s = etf_stats.get(code)
        if s:
            item["rows"] = int(s["count"])
            item["last_date"] = str(s["max"])
            item["first_date"] = str(s["min"])
        item.setdefault("rows", 0)
        item.setdefault("last_date", "")
        item.setdefault("first_date", "")
        etf_items.append(item)

    index_view = runtime._index_config_view()
    index_stats = dataio._data_coverage("index", "指数代码", "交易日期")
    # 目录项自带接口/单位/数据源：COMEX 黄金走外盘期货接口、单位是美元/盎司，
    # 不能再按 A 股指数的「index.<code> / 点 / 新浪财经」硬编码展示。
    index_meta = {it["code"]: it for it in index_catalog()}
    index_items = []
    for it in index_view["items"]:
        code = it["code"]
        # 目录外新增的指数（如 399330 深证100）不在 catalog 里，按代码前缀回退推断，
        # 否则精确采集下拉会显示成 index.399330 这种不存在的接口名。
        meta = index_meta.get(code) or (resolve_index_meta(code) or {})
        item = {
            "code": code, "name": it.get("name", ""),
            "iface": meta.get("iface_key") or meta.get("iface") or f"index.{code}",
            "unit": meta.get("unit", "点"), "granularity": "交易日",
            "source": meta.get("source", "新浪财经（akshare）"),
        }
        s = index_stats.get(code)
        if s:
            item["rows"] = int(s["count"])
            item["last_date"] = str(s["max"])
            item["first_date"] = str(s["min"])
        item.setdefault("rows", 0)
        item.setdefault("last_date", "")
        item.setdefault("first_date", "")
        index_items.append(item)

    # 交易：三类原始数据源
    from market_data.collectors.trade import catalog as trade_source_catalog
    trade_items = []
    for it in trade_source_catalog():
        item = dict(it)
        item.setdefault("rows", 0)
        item.setdefault("last_date", "")
        item.setdefault("first_date", "")
        try:
            db = runtime._db_path(cfg)
            if db is None:  # file 模式没有 SQLite 库，覆盖概况留空
                trade_items.append(item)
                continue
            dates = storage.trade_raw_dates(db, it["code"])
            if dates:
                item["rows"] = len(dates) if it["code"] != "snapshot" else "—"
                item["first_date"] = dates[0]
                item["last_date"] = dates[-1]
        except Exception:  # noqa: BLE001 - 概况统计是只读探测，单表缺列或库结构差异不应让整页接口 500
            pass
        trade_items.append(item)

    return {
        "macro": macro_items,
        "etf": etf_items,
        "index": index_items,
        "trade": trade_items,
        "defaults": {
            "macro_start": cfg.get("macro", {}).get("start_date", ""),
            "etf_start": cfg.get("etf", {}).get("start_date", ""),
            "etf_end": cfg.get("etf", {}).get("end_date", ""),
            "index_start": cfg.get("index", {}).get("start_date", ""),
            "index_end": cfg.get("index", {}).get("end_date", ""),
            "index_lookback": cfg.get("index", {}).get("lookback_days", 1),
        },
        "keep_snapshots": cfg.get("output", {}).get("keep_snapshots", 3),
    }

@router.post("/api/import/etf")
async def api_import_etf(files: list[UploadFile] = File(...)):
    """导入 Choice「份额与规模_<代码>.xlsx」文件，作为 ETF 采集数据写入 SQLite。"""
    from market_data.transfer.importer import check_file_limit, code_from_filename, import_choice_file

    try:
        check_file_limit(files)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    cfg = runtime._cfg()
    db_path = runtime._db_path(cfg)
    if not db_path:
        raise HTTPException(status_code=400, detail="当前为文件模式，导入需要启用 SQLite 存储")
    # 文件导入仅允许已在 ETF 采样配置中的标的；文件名代码不在配置内时返回报错信息
    allowed_codes = set(runtime._etf_config_view()["codes"])

    results: list[dict] = []
    errors: list[dict] = []
    run_id = datetime.now().strftime("%Y%m%d_%H%M%S_import")
    # 导入计入接口监控：每个文件一条记录（成功/失败、行数、耗时、真实运行时刻）
    monitor = Monitor(state.MAIN_BASE, run_type="import",
                      history_path=runtime._history_path(cfg), db_path=db_path)
    monitor.run_id = run_id  # 与 ETF 数据行 run_id 保持一致，便于追溯
    logger.info("ETF 文件导入开始：run_id=%s，共 %d 个文件", run_id, len(files))
    # 文件名是标的代码的来源（份额与规模_<代码>.xlsx），临时目录内必须保留原名
    tmp_dir = Path(tempfile.mkdtemp(prefix="etf_import_"))
    try:
        for upload in files:
            name = Path(upload.filename or "").name
            if not name.lower().endswith((".xlsx", ".xlsm")):
                msg = "仅支持 .xlsx/.xlsm 文件"
                logger.warning("ETF 文件导入跳过 [%s]：%s", name, msg)
                errors.append({"file": name, "error": msg})
                continue
            # 校验标的是否已在 ETF 采样配置中：仅文件名符合命名规则且代码在配置内才允许导入
            try:
                fcode = code_from_filename(name)
            except ValueError as exc:
                msg = str(exc)
                logger.warning("ETF 文件导入跳过 [%s]：%s", name, msg)
                errors.append({"file": name, "error": msg})
                continue
            if fcode not in allowed_codes:
                msg = f"标的 {fcode} 不在 ETF 采样配置中，请先在「ETF 标的配置」添加后再导入"
                logger.warning("ETF 文件导入拒绝 [%s]：%s", name, msg)
                errors.append({"file": name, "error": msg})
                continue
            target = tmp_dir / name
            try:
                with target.open("wb") as handle:
                    handle.write(await upload.read())
                summary = import_choice_file(target, db_path, run_id=run_id,
                                             display_name=name, monitor=monitor)
                results.append(summary)
                logger.info("ETF 文件导入成功 [%s]：标的 %s，%d 行（%s ~ %s）",
                            name, summary["code"], summary["rows"], summary["start"], summary["end"])
            except Exception as exc:  # noqa: BLE001 - 批量导入：单文件失败要汇总进 errors 并继续处理其余文件
                logger.warning("ETF 文件导入失败 [%s]：%s", name, exc)
                errors.append({"file": name, "error": str(exc)})
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    # 前置校验失败（扩展名 / 文件名格式 / 标的未配置）也补一条监控记录，保证文件数统计完整
    precheck_errors = ("仅支持 .xlsx/.xlsm 文件", "文件名需符合", "不在 ETF 采样配置中")
    for err in errors:
        if any(mark in err["error"] for mark in precheck_errors) and not any(
            rec["interface_name"].endswith(f"({err['file']})") for rec in monitor.records
        ):
            monitor.record(
                category="ETF", interface_key="etf.import",
                interface_name=f"Choice份额规模导入({err['file']})",
                status="failed", attempts=1, rows=0, error=err["error"],
                params={"file": err["file"]}, duration_sec=0.0,
            )
    monitor.save()
    logger.info("ETF 文件导入结束：run_id=%s，成功 %d / 失败 %d / 共 %d 行",
                run_id, len(results), len(errors), sum(r["rows"] for r in results))

    return {
        "ok": not errors,
        "run_id": run_id,
        "imported": results,
        "errors": errors,
        "total_rows": sum(r["rows"] for r in results),
    }

@router.post("/api/import/financing")
async def api_import_financing(file: UploadFile = File(...)):
    """人工导入融资回报模板（只解析 ``00_数据导入模板``，合计行跳过、同键覆盖增量写入）。"""
    from market_data.transfer.financing_importer import import_financing_return

    db_path = runtime._db_path(runtime._cfg())
    if not db_path:
        raise HTTPException(status_code=400, detail="当前为文件模式，导入需要启用 SQLite 存储")
    name = Path(file.filename or "").name
    if not name.lower().endswith((".xlsx", ".xlsm")):
        raise HTTPException(status_code=400, detail="仅支持 .xlsx/.xlsm 文件")
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="文件为空")
    if len(raw) > 10 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="文件超过 10MB 限制")
    try:
        result = import_financing_return(raw, db_path, source_name=name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    runtime._invalidate_dash_cache()  # 融资回报看板立即感知导入的新数据
    return result


@router.post("/api/import/high_low")
def api_import_high_low(payload: dict):
    """人工导入 20/60/120 日新高新低原始数据（按交易日幂等 upsert）。

    body：``{"rows": [{trade_date, new_high_cnt, ..., new_low120_cnt, source?, collected_at?}],
    "source": "可选默认来源", "run_id": "可选"}``；单次最多 5000 行，校验失败的行跳过并在
    ``invalid`` 返回原因。用于把本地已算好的历史数据导入另一实例，不触发外部采集。
    """
    import pandas as pd

    from market_data.collectors.trade import HIGH_LOW_COUNT_COLUMNS

    rows = payload.get("rows") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or not rows:
        raise HTTPException(status_code=400, detail="rows 需为非空数组")
    if len(rows) > 5000:
        raise HTTPException(status_code=400, detail="单次导入不超过 5000 行")
    db = runtime._db_path(runtime._cfg())
    if not db:
        raise HTTPException(status_code=400, detail="当前为文件模式，导入需要启用 SQLite 存储")
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    default_source = str(payload.get("source") or "本地数据导入")
    run_id = str(payload.get("run_id") or f"{datetime.now():%Y%m%d_%H%M%S}_high_low_import")
    cleaned: list[dict] = []
    invalid: list[dict] = []
    for idx, item in enumerate(rows):
        if not isinstance(item, dict):
            invalid.append({"index": idx, "error": "行需为对象"})
            continue
        date = str(item.get("trade_date") or "").strip()[:10]
        try:
            datetime.strptime(date, "%Y-%m-%d")
        except ValueError:
            invalid.append({"index": idx, "error": f"交易日期无效：{date!r}"})
            continue
        rec: dict = {
            "trade_date": date,
            "source": str(item.get("source") or default_source),
            "collected_at": str(item.get("collected_at") or now),
        }
        bad = False
        for col in HIGH_LOW_COUNT_COLUMNS:
            value = item.get(col)
            if value is None or value == "":
                rec[col] = None
                continue
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                invalid.append({"index": idx, "date": date,
                                "error": f"{col} 需为非负整数：{value!r}"})
                bad = True
                break
            rec[col] = value
        if not bad:
            cleaned.append(rec)
    if not cleaned:
        raise HTTPException(status_code=400,
                            detail={"message": "没有可导入的有效行", "invalid": invalid[:20]})
    upserted = storage.upsert_trade_high_low(db, pd.DataFrame(cleaned), run_id=run_id)
    runtime._invalidate_dash_cache()
    dates = [r["trade_date"] for r in cleaned]
    logger.info("Web 导入新高新低原始数据：%d 行（%s ~ %s），跳过 %d 行",
                upserted, min(dates), max(dates), len(invalid))
    return {"ok": True, "upserted": upserted, "skipped": len(invalid),
            "invalid": invalid[:20], "first_date": min(dates), "last_date": max(dates),
            "run_id": run_id}


@router.post("/api/import/ma_stats")
def api_import_ma_stats(payload: dict):
    """人工导入 5/20/60 日均线统计原始数据（按交易日幂等 upsert）。

    body：``{"rows": [{trade_date, ma5_above_pct, ..., constituent_stock_cnt,
    source?, collected_at?}], "source": "可选默认来源", "run_id": "可选"}``；
    单次最多 5000 行，校验失败的行跳过并在 ``invalid`` 返回原因。占比为 0~100 的数字，
    数量列（上方家数、当日参与统计股票数、自算成分股总数）为非负整数或空。
    用于把本地已算好的历史数据导入另一实例，不触发外部采集。
    """
    import pandas as pd

    from market_data.collectors.trade import MA_STATS_COLUMNS, MA_STATS_SELF_COUNT_COLUMNS

    rows = payload.get("rows") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or not rows:
        raise HTTPException(status_code=400, detail="rows 需为非空数组")
    if len(rows) > 5000:
        raise HTTPException(status_code=400, detail="单次导入不超过 5000 行")
    db = runtime._db_path(runtime._cfg())
    if not db:
        raise HTTPException(status_code=400, detail="当前为文件模式，导入需要启用 SQLite 存储")
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    default_source = str(payload.get("source") or "本地数据导入")
    run_id = str(payload.get("run_id") or f"{datetime.now():%Y%m%d_%H%M%S}_ma_stats_import")
    cleaned: list[dict] = []
    invalid: list[dict] = []
    for idx, item in enumerate(rows):
        if not isinstance(item, dict):
            invalid.append({"index": idx, "error": "行需为对象"})
            continue
        date = str(item.get("trade_date") or "").strip()[:10]
        try:
            datetime.strptime(date, "%Y-%m-%d")
        except ValueError:
            invalid.append({"index": idx, "error": f"交易日期无效：{date!r}"})
            continue
        rec: dict = {
            "trade_date": date,
            "source": str(item.get("source") or default_source),
            "collected_at": str(item.get("collected_at") or now),
        }
        bad = False
        for col in MA_STATS_COLUMNS:
            value = item.get(col)
            if value is None or value == "":
                rec[col] = None
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                invalid.append({"index": idx, "date": date,
                                "error": f"{col} 需为 0~100 数字：{value!r}"})
                bad = True
                break
            pct = float(value)
            if pd.isna(pct) or pct < 0 or pct > 100:
                invalid.append({"index": idx, "date": date,
                                "error": f"{col} 需为 0~100 数字：{value!r}"})
                bad = True
                break
            rec[col] = round(pct, 1)
        if bad:
            continue
        for col in MA_STATS_SELF_COUNT_COLUMNS:
            value = item.get(col)
            if value is None or value == "":
                rec[col] = None
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                invalid.append({"index": idx, "date": date,
                                "error": f"{col} 需为非负整数：{value!r}"})
                bad = True
                break
            num = float(value)
            if pd.isna(num) or num < 0 or not num.is_integer():
                invalid.append({"index": idx, "date": date,
                                "error": f"{col} 需为非负整数：{value!r}"})
                bad = True
                break
            rec[col] = int(num)
        if not bad:
            cleaned.append(rec)
    if not cleaned:
        raise HTTPException(status_code=400,
                            detail={"message": "没有可导入的有效行", "invalid": invalid[:20]})
    upserted = storage.upsert_trade_ma_statistics(db, pd.DataFrame(cleaned), run_id=run_id)
    runtime._invalidate_dash_cache()
    dates = [r["trade_date"] for r in cleaned]
    logger.info("Web 导入均线统计原始数据：%d 行（%s ~ %s），跳过 %d 行",
                upserted, min(dates), max(dates), len(invalid))
    return {"ok": True, "upserted": upserted, "skipped": len(invalid),
            "invalid": invalid[:20], "first_date": min(dates), "last_date": max(dates),
            "run_id": run_id}


@router.post("/api/import/hs300_dd")
def api_import_hs300_dd(payload: dict):
    """人工导入沪深300回撤超50%占比原始数据（按交易日幂等 upsert）。

    body：``{"rows": [{trade_date, dd50_ratio, dd50_count, valid_count, hs300_close,
    source?, collected_at?}], "source": "可选默认来源", "run_id": "可选"}``；
    单次最多 5000 行，校验失败的行跳过并在 ``invalid`` 返回原因。占比为 0~100 的数字，
    只数/样本数为非负整数或空，指数收盘为数字或空。用于把本地已算好的历史数据导入另一实例。
    """
    import pandas as pd

    rows = payload.get("rows") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or not rows:
        raise HTTPException(status_code=400, detail="rows 需为非空数组")
    if len(rows) > 5000:
        raise HTTPException(status_code=400, detail="单次导入不超过 5000 行")
    db = runtime._db_path(runtime._cfg())
    if not db:
        raise HTTPException(status_code=400, detail="当前为文件模式，导入需要启用 SQLite 存储")
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    default_source = str(payload.get("source") or "本地数据导入")
    run_id = str(payload.get("run_id") or f"{datetime.now():%Y%m%d_%H%M%S}_hs300_dd_import")
    cleaned: list[dict] = []
    invalid: list[dict] = []
    for idx, item in enumerate(rows):
        if not isinstance(item, dict):
            invalid.append({"index": idx, "error": "行需为对象"})
            continue
        date = str(item.get("trade_date") or "").strip()[:10]
        try:
            datetime.strptime(date, "%Y-%m-%d")
        except ValueError:
            invalid.append({"index": idx, "error": f"交易日期无效：{date!r}"})
            continue
        rec: dict = {
            "trade_date": date,
            "source": str(item.get("source") or default_source),
            "collected_at": str(item.get("collected_at") or now),
        }
        bad = False
        ratio = item.get("dd50_ratio")
        if ratio is None or ratio == "":
            rec["dd50_ratio"] = None
        elif isinstance(ratio, bool) or not isinstance(ratio, (int, float)) or pd.isna(ratio) or not (0 <= ratio <= 100):
            invalid.append({"index": idx, "date": date,
                            "error": f"dd50_ratio 需为 0~100 数字：{ratio!r}"})
            bad = True
        else:
            rec["dd50_ratio"] = round(float(ratio), 2)
        if not bad:
            for col in ("dd50_count", "valid_count"):
                value = item.get(col)
                if value is None or value == "":
                    rec[col] = None
                    continue
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    invalid.append({"index": idx, "date": date,
                                    "error": f"{col} 需为非负整数：{value!r}"})
                    bad = True
                    break
                num = float(value)
                if pd.isna(num) or num < 0 or not num.is_integer():
                    invalid.append({"index": idx, "date": date,
                                    "error": f"{col} 需为非负整数：{value!r}"})
                    bad = True
                    break
                rec[col] = int(num)
        if not bad:
            close = item.get("hs300_close")
            if close is None or close == "":
                rec["hs300_close"] = None
            elif isinstance(close, bool) or not isinstance(close, (int, float)) or pd.isna(close):
                invalid.append({"index": idx, "date": date,
                                "error": f"hs300_close 需为数字：{close!r}"})
                bad = True
            else:
                rec["hs300_close"] = float(close)
        if not bad:
            cleaned.append(rec)
    if not cleaned:
        raise HTTPException(status_code=400,
                            detail={"message": "没有可导入的有效行", "invalid": invalid[:20]})
    upserted = storage.upsert_trade_hs300_drawdown(db, pd.DataFrame(cleaned), run_id=run_id)
    runtime._invalidate_dash_cache()
    dates = [r["trade_date"] for r in cleaned]
    logger.info("Web 导入沪深300回撤占比原始数据：%d 行（%s ~ %s），跳过 %d 行",
                upserted, min(dates), max(dates), len(invalid))
    return {"ok": True, "upserted": upserted, "skipped": len(invalid),
            "invalid": invalid[:20], "first_date": min(dates), "last_date": max(dates),
            "run_id": run_id}


@router.post("/api/import/risk_premium")
def api_import_risk_premium(payload: dict):
    """人工导入权益溢价/指数 PE/PB 原始数据（幂等 upsert，可重算所选序列百分位）。

    body：``{"rows": [{trade_date, series_code, risk_premium, close?, ratio?, source?, collected_at?}],
    "source": "可选默认来源", "run_id": "可选", "recompute": true}``；单次最多 5000 行。
    ``series_code`` 必须为 premium_series.RISK_PREMIUM_SERIES 中的已定义代码；校验失败的行跳过并在
    ``invalid`` 返回原因。导入完成后默认重算所选序列的 6 窗口百分位（写入 trade_risk_premium_percentile）。
    """
    import math

    import pandas as pd

    from market_data.premium_series import RISK_PREMIUM_BY_CODE
    from market_data.processors.trade import recompute_premium_percentiles_for_series

    rows = payload.get("rows") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or not rows:
        raise HTTPException(status_code=400, detail="rows 需为非空数组")
    if len(rows) > 5000:
        raise HTTPException(status_code=400, detail="单次导入不超过 5000 行")
    db = runtime._db_path(runtime._cfg())
    if not db:
        raise HTTPException(status_code=400, detail="当前为文件模式，导入需要启用 SQLite 存储")
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    default_source = str(payload.get("source") or "本地数据导入")
    run_id = str(payload.get("run_id") or f"{datetime.now():%Y%m%d_%H%M%S}_risk_premium_import")
    cleaned: list[dict] = []
    invalid: list[dict] = []
    for idx, item in enumerate(rows):
        if not isinstance(item, dict):
            invalid.append({"index": idx, "error": "行需为对象"})
            continue
        date = str(item.get("trade_date") or "").strip()[:10]
        try:
            datetime.strptime(date, "%Y-%m-%d")
        except ValueError:
            invalid.append({"index": idx, "error": f"交易日期无效：{date!r}"})
            continue
        code = str(item.get("series_code") or "").strip()
        meta = RISK_PREMIUM_BY_CODE.get(code)
        if meta is None:
            invalid.append({"index": idx, "date": date, "error": f"未知序列代码：{code!r}"})
            continue
        raw_val = item.get("risk_premium")
        if raw_val is None or raw_val == "":
            value = None
        elif (isinstance(raw_val, bool) or not isinstance(raw_val, (int, float))
              or not math.isfinite(float(raw_val))):
            invalid.append({"index": idx, "date": date,
                            "error": f"risk_premium 需为数字：{raw_val!r}"})
            continue
        else:
            value = float(raw_val)
        raw_close = item.get("close")
        if raw_close is None or raw_close == "":
            close = None
        elif (isinstance(raw_close, bool) or not isinstance(raw_close, (int, float))
              or not math.isfinite(float(raw_close))):
            invalid.append({"index": idx, "date": date, "error": f"close 需为数字：{raw_close!r}"})
            continue
        else:
            close = float(raw_close)
        cleaned.append({
            "trade_date": date, "series_code": code,
            "series_name": str(item.get("series_name") or meta.get("name") or code),
            "risk_premium": value, "close": close, "ratio": None,
            "source": str(item.get("source") or default_source),
            "collected_at": str(item.get("collected_at") or now),
        })
    if not cleaned:
        raise HTTPException(status_code=400,
                            detail={"message": "没有可导入的有效行", "invalid": invalid[:20]})
    upserted = storage.upsert_trade_risk_premium(db, pd.DataFrame(cleaned), run_id=run_id)
    codes = sorted({r["series_code"] for r in cleaned})
    pct_n = 0
    if payload.get("recompute", True):
        pct_n = recompute_premium_percentiles_for_series(db, codes, run_id=run_id)
    runtime._invalidate_dash_cache()
    dates = [r["trade_date"] for r in cleaned]
    logger.info("Web 导入权益溢价/指数估值原始数据：%d 行（%s ~ %s），跳过 %d 行，重算百分位 %d 行",
                upserted, min(dates), max(dates), len(invalid), pct_n)
    return {"ok": True, "upserted": upserted, "skipped": len(invalid),
            "invalid": invalid[:20], "first_date": min(dates), "last_date": max(dates),
            "series_codes": codes, "percentile_rows": pct_n, "run_id": run_id}


@router.post("/api/import/index_roe")
def api_import_index_roe(payload: dict):
    """人工导入指数 ROE_TTM 原始数据（按 index_code + trade_date 幂等 upsert）。

    body：``{"rows": [{trade_date, index_code, index_name?, roe_ttm, source?, collected_at?}],
    "source": "可选默认来源", "run_id": "可选"}``；单次最多 5000 行。
    ``index_code`` 必须为 premium_series.INDEX_ROE_SERIES 中的已定义内码（11 指数，不含万得全A）。
    """
    import math

    import pandas as pd

    from market_data.premium_series import INDEX_ROE_BY_CODE

    rows = payload.get("rows") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or not rows:
        raise HTTPException(status_code=400, detail="rows 需为非空数组")
    if len(rows) > 5000:
        raise HTTPException(status_code=400, detail="单次导入不超过 5000 行")
    db = runtime._db_path(runtime._cfg())
    if not db:
        raise HTTPException(status_code=400, detail="当前为文件模式，导入需要启用 SQLite 存储")
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    default_source = str(payload.get("source") or "本地数据导入")
    run_id = str(payload.get("run_id") or f"{datetime.now():%Y%m%d_%H%M%S}_index_roe_import")
    cleaned: list[dict] = []
    invalid: list[dict] = []
    for idx, item in enumerate(rows):
        if not isinstance(item, dict):
            invalid.append({"index": idx, "error": "行需为对象"})
            continue
        date = str(item.get("trade_date") or "").strip()[:10]
        try:
            datetime.strptime(date, "%Y-%m-%d")
        except ValueError:
            invalid.append({"index": idx, "error": f"交易日期无效：{date!r}"})
            continue
        code = str(item.get("index_code") or "").strip()
        meta = INDEX_ROE_BY_CODE.get(code)
        if meta is None:
            invalid.append({"index": idx, "date": date, "error": f"未知指数内码：{code!r}"})
            continue
        raw_val = item.get("roe_ttm")
        if raw_val is None or raw_val == "":
            value = None
        elif (isinstance(raw_val, bool) or not isinstance(raw_val, (int, float))
              or not math.isfinite(float(raw_val))):
            invalid.append({"index": idx, "date": date, "error": f"roe_ttm 需为数字：{raw_val!r}"})
            continue
        else:
            value = round(float(raw_val), 4)
        cleaned.append({
            "trade_date": date, "index_code": code,
            "index_name": str(item.get("index_name") or meta.get("name") or code),
            "roe_ttm": value,
            "source": str(item.get("source") or default_source),
            "collected_at": str(item.get("collected_at") or now),
        })
    if not cleaned:
        raise HTTPException(status_code=400,
                            detail={"message": "没有可导入的有效行", "invalid": invalid[:20]})
    upserted = storage.upsert_trade_index_roe(db, pd.DataFrame(cleaned), run_id=run_id)
    runtime._invalidate_dash_cache()
    dates = [r["trade_date"] for r in cleaned]
    logger.info("Web 导入指数 ROE 原始数据：%d 行（%s ~ %s），跳过 %d 行",
                upserted, min(dates), max(dates), len(invalid))
    return {"ok": True, "upserted": upserted, "skipped": len(invalid),
            "invalid": invalid[:20], "first_date": min(dates), "last_date": max(dates),
            "run_id": run_id}


@router.post("/api/collect/interface")
def api_collect_interface(payload: dict):
    """按类别 + 指标/基金/指数代码 + 时间范围精确采集。"""
    category = payload.get("category")
    if category == "trade":
        raw_sources = payload.get("codes") or payload.get("sources") or []
        try:
            sources, series_codes = tasks.normalize_trade_collect_request(
                raw_sources, payload.get("series_codes"))
            tasks.validate_trade_collect_window(
                sources, (payload.get("start") or "").strip() or None,
                (payload.get("end") or "").strip() or None)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        start = (payload.get("start") or "").strip() or None
        end = (payload.get("end") or "").strip() or None
        job_name = tasks.trade_job_name(sources, series_codes)
        job_id = tasks._submit(
            "collect_trade",
            lambda: tasks._do_collect_trade(sources or None, start, end,
                                            series_codes=series_codes),
            name=job_name,
            params={"sources": sources or [], "start": start, "end": end,
                    "series_codes": series_codes or []})
        return {"job_id": job_id}
    if category not in ("macro", "etf", "index"):
        raise HTTPException(status_code=400, detail="category 应为 macro、etf、index 或 trade")
    raw_codes = payload.get("codes") or []
    if isinstance(raw_codes, str):
        raw_codes = [c.strip() for c in raw_codes.split(",") if c.strip()]
    codes = [str(c).strip() for c in raw_codes if str(c).strip()]
    if category == "macro":
        from market_data.collectors.macro import resolve_target_codes

        try:
            resolve_target_codes(codes)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    start = (payload.get("start") or "").strip() or None
    end = (payload.get("end") or "").strip() or None
    job_id = tasks._submit("collect_partial", lambda: tasks._do_collect_interface(category, codes, start, end),
                     name=f"精确采集（{category} · {len(codes)} 项）",
                     params={"category": category, "codes": codes, "start": start, "end": end})
    return {"job_id": job_id}

@router.post("/api/clean/preview")
def api_clean_preview(payload: dict | None = None):
    """预览按类别/细分口径/时间范围将删除的行数（只读，不修改数据）。"""
    payload = payload or {}
    category = payload.get("category")
    if category not in storage.CLEAN_TARGETS:
        raise HTTPException(status_code=400, detail="category 应为 macro、etf 或 index")
    code = str(payload.get("code") or "").strip() or None
    start = str(payload.get("start") or "").strip() or None
    end = str(payload.get("end") or "").strip() or None
    db = runtime._db_path(runtime._cfg())
    if not db:
        raise HTTPException(status_code=400, detail="未配置 SQLite 主存储，无法清理")
    try:
        return storage.preview_clean(db, category, code, start, end)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

@router.post("/api/clean")
def api_clean(payload: dict | None = None):
    """执行清理：必须显式 confirm=true；不触发采集，不影响配置与监控数据。"""
    payload = payload or {}
    if payload.get("confirm") is not True:
        raise HTTPException(status_code=400, detail="缺少 confirm=true，拒绝清理")
    category = payload.get("category")
    if category not in storage.CLEAN_TARGETS:
        raise HTTPException(status_code=400, detail="category 应为 macro、etf 或 index")
    code = str(payload.get("code") or "").strip() or None
    start = str(payload.get("start") or "").strip() or None
    end = str(payload.get("end") or "").strip() or None
    db = runtime._db_path(runtime._cfg())
    if not db:
        raise HTTPException(status_code=400, detail="未配置 SQLite 主存储，无法清理")
    try:
        result = storage.clean_data(db, category, code, start, end)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    logger.warning("Web 触发数据清理：%s", result)
    runtime._invalidate_dash_cache()  # 清理改动了业务表，看板缓存失效
    return result

@router.post("/api/retry")
def api_retry():
    job_id = tasks._submit("retry_failed", tasks._do_retry, name="失败接口重跑", trigger="retry")
    return {"job_id": job_id}

@router.post("/api/retry/task")
def api_retry_task(payload: dict):
    """监控失败明细：按任务ID重跑单条失败任务。"""
    task_id = str(payload.get("task_id") or "").strip()
    if not task_id:
        raise HTTPException(status_code=400, detail="缺少 task_id")
    job_id = tasks._submit("retry_failed", lambda: tasks._do_retry_task(task_id),
                     name="失败任务重跑", params={"source_task": task_id}, trigger="retry")
    return {"job_id": job_id}
