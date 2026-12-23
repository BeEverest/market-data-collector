"""导出与文件下载接口。

路由通过 ``router`` 挂到主应用（装配见 ``market_data/asgi.py``）。
"""
from __future__ import annotations

from datetime import datetime

import pandas as pd
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, Response

# 业务层依赖（单向，不反向引用上层）
import market_data.storage as storage
from market_data.transfer.exporter import export_etf, export_full, export_index, export_macro, export_monitor
from ..processors.dashboard import ETF_BROAD_INDEX_SLUGS, build_etf_daily_detail

router = APIRouter()

from . import dataio, runtime, state  # 模块级引用：调用时才取属性，测试打桩才能穿透

@router.get("/api/files")
def api_files():
    out_dir = state.BASE_DIR / runtime._cfg().get("output", {}).get("dir", "data")
    files = []
    for path in sorted(out_dir.rglob("*")):
        # 导出文件由「导出」功能自动生成与下载，不在「输出文件」Tab 展示
        if not path.is_file():
            continue
        rel = path.relative_to(out_dir)
        if rel.parts and rel.parts[0] == "exports":
            continue
        files.append({
            "name": str(rel),
            "size": round(path.stat().st_size / 1024, 1),
            "mtime": datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M"),
        })
    return {"files": files}

@router.get("/api/download")
def api_download(name: str):
    out_dir = (state.BASE_DIR / runtime._cfg().get("output", {}).get("dir", "data")).resolve()
    target = (out_dir / name).resolve()
    if not str(target).startswith(str(out_dir)) or not target.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    return FileResponse(target, filename=target.name)

@router.post("/api/export/macro")
def api_export_macro():
    config = runtime._cfg()
    db_path = dataio._require_db(config)
    _, df = storage.read_macro(db_path)
    files = export_macro(df, state.BASE_DIR, config)
    storage.log_export(db_path, "macro", files[-1], {"rows": len(df)})
    return {"files": dataio._export_names(files, config)}

@router.post("/api/export/etf")
def api_export_etf():
    config = runtime._cfg()
    db_path = dataio._require_db(config)
    _, df = storage.read_etf_with_changes(db_path)
    df = runtime._attach_etf_tags(df)
    files = export_etf(df, state.BASE_DIR, config)
    storage.log_export(db_path, "etf", files[-1], {"rows": len(df)})
    return {"files": dataio._export_names(files, config)}

@router.get("/api/export/etfcalc")
def api_export_etfcalc(dim: str = "huijin", months: int = 12,
                       start: str | None = None, end: str | None = None,
                       index_type: str | None = None):
    """数据处理·ETF 计算：按当前维度、指数类型筛选与所选时间区间导出汇总 CSV。"""
    config = runtime._cfg()
    db_path = dataio._require_db(config)
    months = max(0, min(int(months or 0), 240))
    # 显式日期区间优先：此时取下全量历史，由 build_etf_daily_detail 精确截取
    win = months if (not start and not end) else None
    _, etf_df = storage.read_etf_with_changes(db_path, limit=None, window_months=win)
    etf_cfg = storage.get_etf_config(db_path, config.get("etf", {}))
    res = build_etf_daily_detail(etf_df, etf_cfg.get("tags", {}), months,
                                 start=start, end=end, view="total", dim=dim,
                                 index_type=index_type)
    dim = res.get("dim") or ("broad" if str(dim).lower() == "broad" else "huijin")
    idx_type = res.get("index_type") or ""
    label = idx_type if (dim == "broad" and idx_type) else ("宽基" if dim == "broad" else "汇金")
    cols = [
        ("交易日", "date"),
        (f"{label}总份额(亿份)", "shares"),
        (f"{label}总规模(亿元)", "cap"),
        ("份额变化(亿份)", "change"),
        ("申赎净流入(亿元)", "net"),
        ("累计份额变化(亿份)", "cum_share"),
        ("累计申赎净流入(亿元)", "cum_net"),
    ]
    if dim == "huijin":
        cols.append(("累计规模变化(亿元)", "cum_cap"))
    cols.append(("ETF数", "count"))
    rows = [{title: r.get(key) for title, key in cols} for r in res.get("rows", [])]
    df = pd.DataFrame(rows, columns=[title for title, _ in cols])
    scope = f"{start or 'all'}_{end or 'all'}" if (start or end) else f"months{months}"
    # HTTP 头文件名必须是 ASCII：中文指数类型映射为短码（如 沪深300 → hs300）
    type_slug = ETF_BROAD_INDEX_SLUGS.get(idx_type, "")
    filename = f"etfcalc_{dim}{'_' + type_slug if type_slug else ''}_{scope}.csv"
    storage.log_export(db_path, "etfcalc", filename,
                       {"dim": dim, "index_type": idx_type or None,
                        "start": start, "end": end,
                        "months": months, "rows": len(df)})
    return Response(
        content=df.to_csv(index=False).encode("utf-8-sig"),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )

@router.post("/api/export/index")
def api_export_index():
    config = runtime._cfg()
    db_path = dataio._require_db(config)
    _, df = storage.read_index(db_path)
    files = export_index(df, state.BASE_DIR, config)
    storage.log_export(db_path, "index", files[-1], {"rows": len(df)})
    return {"files": dataio._export_names(files, config)}

@router.post("/api/export/monitor")
def api_export_monitor():
    config = runtime._cfg()
    db_path = dataio._require_db(config)
    history = storage.read_interface_runs(db_path)
    files = export_monitor(history, state.BASE_DIR, config)
    storage.log_export(db_path, "monitor", files[-1], {"rows": len(history)})
    return {"files": dataio._export_names(files, config)}

@router.post("/api/export/api-timing")
def api_export_api_timing(start: str | None = None, end: str | None = None):
    """导出看板接口耗时明细（CSV），与采集监控导出分开。"""
    config = runtime._cfg()
    db_path = dataio._require_db(config)
    df = storage.read_api_timing(db_path, start=start, end=end, limit=20000)
    out_dir = (state.BASE_DIR / config.get("output", {}).get("dir", "data")).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = out_dir / f"看板接口耗时_{stamp}.csv"
    df.to_csv(path, index=False, encoding="utf-8-sig")
    storage.log_export(db_path, "api_timing", str(path), {"rows": len(df)})
    return {"files": [dataio._export_names([str(path)], config)[0]]}

@router.post("/api/export/full")
def api_export_full():
    config = runtime._cfg()
    db_path = dataio._require_db(config)
    _, macro_df = storage.read_macro(db_path)
    _, etf_df = storage.read_etf_with_changes(db_path)
    etf_df = runtime._attach_etf_tags(etf_df)
    history = storage.read_interface_runs(db_path)
    files = export_full(macro_df, etf_df, history, state.BASE_DIR, config)
    storage.log_export(db_path, "full", files[-1], {
        "macro": len(macro_df), "etf": len(etf_df), "monitor": len(history),
    })
    return {"files": dataio._export_names(files, config)}
