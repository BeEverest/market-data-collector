"""运行时依赖：配置读取、数据库路径、实时日志、看板缓存与并发闸门、耗时队列、ETF 名称映射、任务中心与调度器实例。

由根目录 web_app.py 的对应部分演进而来。路由通过 ``router`` 挂到主应用；
``web_app`` 门面保留同名符号，测试与外部引用不受影响。
"""
from __future__ import annotations

import itertools
import json
import logging
import mimetypes
import os
import shutil
import tempfile
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
from fastapi import APIRouter, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

# 业务层依赖（单向，不反向引用上层）
from starlette.middleware.gzip import GZipMiddleware
from .. import pipeline as _pipeline
import storage
import dash_cache
import security as security_lib
from auth import *  # noqa: F401,F403  账号库：会话解析等
import auth
from task_center import (
    CATEGORY_COLLECT, CATEGORY_PROCESS, TaskCancelled, TaskCenter, TaskSpec,
)
from ..processors import trade as trade_calc
from exporter import export_etf, export_full, export_index, export_macro, export_monitor
from monitor import Monitor, format_failure_detail
from ..collectors.macro import catalog as macro_catalog
from ..collectors.etf import get_fund_name_map
from ..collectors.index import catalog as index_catalog
from ..collectors.trade_calendar import last_completed_trade_day, last_completed_trade_day_n
from ..processors.derived import compute_derived
from ..processors.dashboard import (
    BOND_TERMS, DEFAULT_BOND_TERMS, ETF_DAILY_DIM_TAGS,
    build_bond_charts, build_etf_charts, build_etf_daily_detail,
    build_fund_charts, build_macro_charts, build_overview_flow_windows,
    build_trade_charts, build_us_macro_charts, build_valuation_charts,
)
from ..processors.overview import build_overview_summary
from ..processors.etf_change import compute_etf_changes

router = APIRouter()

from .state import (  # noqa: F401
    BASE_DIR, CONFIG_PATH, ETF_TAG_OPTIONS, FLOW_STAGES, LIVE_LOG_FILE, LIVE_LOG_LIMIT, LIVE_LOG_MAX_BYTES, PIPELINE_LABELS, PIPELINE_PRESETS, _CFG_CACHE, _CFG_LOCK, _live_file_lines, _live_loaded, _live_lock, _live_logs, _live_seq, logger
)

def _cfg() -> dict:
    """配置视图：config.json + SQLite 权威源（ETF/指数配置）。

    缓存键必须同时覆盖两个来源：
      - ``config.json`` 的 ``(mtime_ns, size)``；
      - 该库的**进程内写库代次**（见 ``_db_write_gen``）——``save_etf_config`` /
        ``save_index_config`` 只改库、不动 ``config.json``，只看 mtime 会长期返回旧
        ``etf``/``index`` 段（表现为刚保存的标签/代码「保存了但不生效」），因为显式
        ``_cfg_invalidate`` 未必被每个写入方调用（CLI 采集、导入、并发线程写库）。
    代次是纯内存计数，不产生 IO；数据库路径取自 config.json 原文，避免递归调用本函数。
    """
    try:
        st = CONFIG_PATH.stat()
        file_stamp = (st.st_mtime_ns, st.st_size)
    except OSError:
        # 配置文件缺失或不可读：退回原始实现，让上层拿到一致的报错
        return _pipeline.load_config(str(CONFIG_PATH))

    stamp = file_stamp + (_cfg_db_gen(),)

    cached = _CFG_CACHE
    if cached["data"] is not None and cached["mtime"] == stamp:
        return cached["data"]  # type: ignore[return-value]

    with _CFG_LOCK:
        # 双重检查：并发首次加载时只真正读一次
        if _CFG_CACHE["data"] is not None and _CFG_CACHE["mtime"] == stamp:
            return _CFG_CACHE["data"]  # type: ignore[return-value]
        data = _pipeline.load_config(str(CONFIG_PATH))
        _CFG_CACHE.update({"mtime": stamp, "size": st.st_size, "data": data})
        return data

def _cfg_db_gen() -> int:
    """当前 config 指向的 SQLite 库的写库代次；非 SQLite 或不可知时返回 0。

    只读 config.json 原文取库路径（不调用 load_config，避免递归）。
    """
    try:
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        if (raw.get("storage") or {}).get("backend", "sqlite") != "sqlite":
            return 0
        db_file = storage.db_path(raw, BASE_DIR)
    except Exception:  # noqa: BLE001 - 配置读不出来交给 load_config 报错
        return 0
    return _db_write_gen(db_file)

def _cfg_invalidate() -> None:
    """主动丢弃配置缓存（配置写入后调用，避免依赖 mtime 精度）。"""
    with _CFG_LOCK:
        _CFG_CACHE.update({"mtime": None, "size": None, "data": None})

def _scheduler_cfg() -> dict:
    """调度配置唯一真相源：SQLite scheduler_config；config.json 仅作首次种子与镜像。

    SQLite 无记录时用 config.json 的 scheduler 段作为种子；用户在界面保存后写入 SQLite，
    调度器/接口/看板均从此处读取，做到"改了立即生效、重启不丢、前端不硬编码"。
    """
    cfg = _cfg()
    seed = cfg.get("scheduler", {}) or {}
    db_path = _db_path(cfg)
    if not db_path:
        return dict(seed)
    return storage.get_scheduler_config(db_path, seed)

def _scheduler_cfg_view() -> dict:
    """调度配置对外视图：配置值 + 有效编排步骤 + 下次运行 + 真实调度历史。"""
    cfg = _scheduler_cfg()
    db_path = _db_path(_cfg())
    history = storage.scheduled_run_history(db_path) if db_path else []
    flow = _resolve_flow(cfg)
    return {
        "enabled": bool(cfg.get("enabled")),
        "time": cfg.get("time", "08:30"),
        "run_type": cfg.get("run_type", "full"),
        "pipeline": cfg.get("pipeline", "collect_process"),
        "flow": flow,
        "flow_summary": " → ".join(
            FLOW_STAGES.get(s["stage"], {}).get("name", s["stage"]) for s in flow),
        "catch_up_minutes": int(cfg.get("catch_up_minutes", 30) or 0),
        "repeat_minutes": int(cfg.get("repeat_minutes", 0) or 0),
        "stages": [{"stage": k, "name": v["name"], "desc": v["desc"],
                    "category": v["category"]} for k, v in FLOW_STAGES.items()],
        "presets": [{"key": k, "label": PIPELINE_LABELS[k], "stages": v}
                    for k, v in PIPELINE_PRESETS.items()],
        "macro_lookback_months": int(cfg.get("macro_lookback_months", 2)),
        "next_run": scheduler.next_run(),
        "history": history,
    }

def _history_path(config: dict) -> Path:
    return BASE_DIR / config.get("monitor", {}).get(
        "history_file", "output/monitor/interface_runs.jsonl"
    )

def _db_path(config: dict) -> Path | None:
    if config.get("storage", {}).get("backend", "sqlite") != "sqlite":
        return None
    return storage.db_path(config, BASE_DIR)

def _save_config(cfg: dict) -> None:
    CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

def _live_log_path() -> Path:
    p = Path(LIVE_LOG_FILE)
    p.parent.mkdir(parents=True, exist_ok=True)
    return p

def _load_live_logs() -> None:
    """首次使用时从文件恢复最近日志并续接序号；调用方需持有 _live_lock。"""
    global _live_loaded, _live_seq, _live_file_lines
    if _live_loaded:
        return
    p = _live_log_path()
    entries: list[dict] = []
    if p.exists():
        try:
            with p.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    line = line.strip()
                    if line:
                        entries.append(json.loads(line))
        except Exception:
            entries = []
        _live_file_lines = len(entries)
        entries = entries[-LIVE_LOG_LIMIT:]
        _live_logs.extend(entries)
    max_seq = max((int(e.get("seq", 0) or 0) for e in entries), default=0)
    _live_seq = itertools.count(max_seq + 1)
    _live_loaded = True

def _rotate_live_log(p: Path) -> None:
    """超过 10000 行或 15M 后重写为最近 10000 行；若仍超限，继续从最旧行剔除。"""
    global _live_file_lines
    try:
        with p.open("r", encoding="utf-8", errors="replace") as fh:
            lines = [ln for ln in fh.read().splitlines() if ln.strip()][-LIVE_LOG_LIMIT:]
        sizes = [len(ln.encode("utf-8")) + 1 for ln in lines]
        total = sum(sizes)
        drop = 0
        while total > LIVE_LOG_MAX_BYTES and drop < len(lines):
            total -= sizes[drop]
            drop += 1
        lines = lines[drop:]
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(("\n".join(lines) + "\n") if lines else "", encoding="utf-8")
        os.replace(tmp, p)
        _live_file_lines = len(lines)
    except Exception:
        pass  # 日志滚动失败不影响采集主流程

def _append_live_log(entry: dict) -> None:
    global _live_file_lines
    with _live_lock:
        _load_live_logs()
        _live_logs.append(entry)
        p = _live_log_path()
        try:
            with p.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            _live_file_lines += 1
            if _live_file_lines > LIVE_LOG_LIMIT or p.stat().st_size > LIVE_LOG_MAX_BYTES:
                _rotate_live_log(p)
        except Exception:
            pass  # 日志落盘失败不影响采集主流程

_NAME_MAP_TTL = 600           # 内存缓存 10 分钟

_NAME_MAP_REFRESH_SEC = 6 * 3600   # 落库快照超过 6 小时则后台刷新

_NAME_MAP_RETRY_SEC = 300     # 刷新失败后 5 分钟内不再重试，防止并发请求把外网拉爆

_name_map_state: dict = {"at": 0.0, "map": None, "refreshing": False, "failed_at": 0.0}

def _fund_name_map() -> dict[str, str]:
    """ETF 代码 → 名称，落库快照优先，过期后台刷新，请求线程绝不联网。

    历史实现每刷新一次页面都现拉东方财富全量 ETF 列表（16 页，约 20 秒），
    直接把首屏拖死。名称是慢变属性，落库 + 后台刷新完全够用。
    """
    cfg = _cfg()
    db = _db_path(cfg)
    now = time.time()
    if _name_map_state["map"] is not None and now - _name_map_state["at"] < _NAME_MAP_TTL:
        return _name_map_state["map"]

    stored: dict[str, str] = {}
    stale = True
    if db:
        try:
            raw = storage.get_meta(db, "etf_name_map")
            if raw:
                loaded = json.loads(raw)
                if isinstance(loaded, dict):
                    stored = {str(k): str(v) for k, v in loaded.items()}
            updated = float(storage.get_meta(db, "etf_name_map_at", "0") or 0)
            stale = (now - updated) > _NAME_MAP_REFRESH_SEC
        except Exception as exc:  # noqa: BLE001 - 快照坏了就当没有，别影响页面
            logger.debug("读取 ETF 名称快照失败：%s", exc)
            stored, stale = {}, True

    _name_map_state["map"] = stored
    _name_map_state["at"] = now
    retry_ok = (now - float(_name_map_state.get("failed_at") or 0)) > _NAME_MAP_RETRY_SEC
    if stale and not _name_map_state["refreshing"] and retry_ok:
        # 必须在启动线程前置位：并发请求同时进入时，若等到线程体里才置位，
        # 会重复拉起十几个「16 页全量 ETF 列表」任务，把服务线程和外网都拖死。
        _name_map_state["refreshing"] = True
        _refresh_fund_name_map(db)
    return stored

def _refresh_fund_name_map(db) -> None:
    """后台线程刷新名称快照；失败不影响任何请求，下次访问再试。"""

    def _work():
        try:
            mapping = get_fund_name_map()
            if mapping:
                if db:
                    storage.set_meta(db, "etf_name_map",
                                     json.dumps(mapping, ensure_ascii=False))
                    storage.set_meta(db, "etf_name_map_at", str(time.time()))
                _name_map_state["map"] = mapping
                _name_map_state["at"] = time.time()
                _name_map_state["failed_at"] = 0.0
                logger.info("ETF 名称映射已刷新：%d 条", len(mapping))
        except Exception as exc:  # noqa: BLE001
            _name_map_state["failed_at"] = time.time()
            logger.debug("ETF 名称映射后台刷新失败：%s", exc)
        finally:
            _name_map_state["refreshing"] = False

    threading.Thread(target=_work, daemon=True, name="etf-name-map").start()

def _display_etf_name_full(code, name, full_map: dict | None = None) -> str:
    """展示用 ETF 名称：优先完整中文名，修复历史简称/截断名。

    数据源 etf_observation / config.names 历史上存过场内简称（50ETF、HS300ETF）
    与 7 字截断名（中证1000ETF华），看板/配置页直接展示会看不懂是哪个基金。
    etf_name_map 存有完整中文名且覆盖全部配置标的，展示层统一用它补全；
    仅在映射缺失或映射值更短时保留调用方传入的名称（兼容用户自定义长名）。
    """
    c = str(code).zfill(6)
    current = str(name or "").strip()
    full = str((full_map or {}).get(c, "") or "").strip()
    if full and len(full) >= len(current):
        return full
    return current or c

def _fill_etf_display_names(df):
    """给采集数据明细的 DataFrame 补上完整中文名（只改展示副本，不动原数据）。"""
    if df is None or df.empty or "基金简称" not in df.columns:
        return df
    full_map = _fund_name_map()
    if not full_map:
        return df
    out = df.copy()
    if "基金代码" in out.columns:
        codes = out["基金代码"].astype(str).str.zfill(6)
        names = out["基金简称"]
        out["基金简称"] = [
            _display_etf_name_full(code, name, full_map)
            for code, name in zip(codes, names)
        ]
    return out

def _etf_config_view() -> dict:
    cfg = _cfg()
    db_path = _db_path(cfg)
    etf = storage.get_etf_config(db_path, cfg.get("etf", {})) if db_path else cfg.get("etf", {})
    codes = [str(c).strip().zfill(6) for c in etf.get("codes", []) if str(c).strip()]
    dynamic_names = _fund_name_map()
    # 配置中持久化的名称优先，动态行情名称兜底（新增标的的名称由表单写入 SQLite）
    stored_names = {str(k).zfill(6): str(v) for k, v in (etf.get("names") or {}).items()}
    name_map = {**dynamic_names, **stored_names}
    listing = {str(k).zfill(6): v for k, v in (etf.get("listing_dates") or {}).items()}
    tag_map = {
        str(k).zfill(6): [t for t in (v if isinstance(v, list) else str(v).split(",")) if t]
        for k, v in (etf.get("tags") or {}).items()
    }
    items = [{
        "code": c,
        "name": _display_etf_name_full(c, name_map.get(c, ""), dynamic_names),
        "listing_date": listing.get(c, ""),
        "tags": tag_map.get(c, []),
    } for c in codes]
    return {
        "codes": codes,
        "items": items,
        "names": stored_names,
        "tags": tag_map,
        "tag_options": ETF_TAG_OPTIONS,
        "start_date": etf.get("start_date", ""),
        "end_date": etf.get("end_date", ""),
        "default_trade_days": etf.get("default_trade_days", storage.DEFAULT_ETF_CONFIG["default_trade_days"]),
    }

def _etf_tag_map() -> dict[str, str]:
    cfg = _cfg()
    db = _db_path(cfg)
    etf = storage.get_etf_config(db, cfg.get("etf", {})) if db else cfg.get("etf", {})
    out = {}
    for code, tags in (etf.get("tags") or {}).items():
        if isinstance(tags, list):
            out[str(code).zfill(6)] = "、".join(str(t) for t in tags if t)
        elif tags:
            out[str(code).zfill(6)] = str(tags)
    return out

def _attach_etf_tags(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty or "基金代码" not in df.columns or "标签" in df.columns:
        return df
    out = df.copy()
    tag_map = _etf_tag_map()
    out.insert(2, "标签", out["基金代码"].astype(str).map(lambda c: tag_map.get(c, "")))
    return out

def _index_config_view() -> dict:
    cfg = _cfg()
    db_path = _db_path(cfg)
    idx = storage.get_index_config(db_path, cfg.get("index", {})) if db_path else cfg.get("index", {})
    codes = [str(c).strip().zfill(6) for c in idx.get("codes", []) if str(c).strip()]
    name_map = {it["code"]: it["name"] for it in index_catalog()}
    items = [{"code": c, "name": name_map.get(c, "")} for c in codes]
    return {
        "codes": codes,
        "items": items,
        "start_date": idx.get("start_date", ""),
        "end_date": idx.get("end_date", ""),
        "lookback_days": idx.get("lookback_days", storage.DEFAULT_INDEX_CONFIG["lookback_days"]),
    }



# ---- 看板响应缓存 -----------------------------------------------------------
# /api/dashboard 每次都要把 ETF(6 万+)/指数(3 万+)/宏观全量读进 pandas 再逐图聚合，
# 单次约 2 秒；切换 Tab、重复刷新会反复付这份成本，在 2 核机器上直接表现为「系统卡」。
# 按请求参数缓存结果，两个失效入口：
#   1) 采集/重跑/导入等写操作结束后主动失效（见 _invalidate_dash_cache），下次刷新立即读到新数据；
#   2) TTL 兜底，防止漏掉的写路径长期返回旧值。
# 不用数据库文件 mtime 做版本戳：WAL 在 checkpoint 后会被删除重建，mtime 反复变化，
# 会导致缓存几乎永不命中。
_DASH_CACHE_TTL = 120.0

# 预序列化 + 预压缩缓存：命中时零 json/gzip 计算，直接回字节（见 dash_cache.py）。
# 旧实现缓存的是 dict，命中时仍要 json.dumps(5.4ms) + gzip level6(12.9ms)，
# 2 核下这是主要成本；新缓存把这两步挪到实算时做一次。
_DASH_RESP_CACHE = dash_cache.DashboardCache(max_entries=64, ttl=_DASH_CACHE_TTL)

def _invalidate_dash_cache() -> None:
    """看板缓存统一失效入口：写操作结束后调用，保证下次刷新读到新数据。"""
    _DASH_RESP_CACHE.clear()

# ---- 写库代次（缓存换代的轻量信号）------------------------------------------
# 问题：响应缓存按「分组 + 查询参数」做键，而保存 ETF 标签/代码只改库、不改参数，
# 参数完全相同的下一次请求会命中原快照（标签改了看板不更新），只能靠 TTL(120s)
# 或显式 _invalidate_dash_cache 兜底；CLI 采集、导入、并发线程写库都走不到显式失效。
#
# 方案：storage 的 @_bumps_version 每次成功写库后调用 _note_db_write(库路径)，
# 把该库的进程内代次 +1；读路径只做一次内存比对，把代次缀进缓存键即可自然换代。
# 不用「查询 data_version」的写法：那是 0.8ms 的 SQLite 往返，会吃掉缓存命中的收益。
_DB_WRITE_GEN: dict[str, int] = {}

_DB_WRITE_GUARD = threading.Lock()

def _db_gen_key(db) -> str:
    """库代次的键：绝对路径字符串；空值返回空串（调用方据此跳过）。"""
    if not db:
        return ""
    try:
        return str(Path(str(db)).resolve())
    except Exception:  # noqa: BLE001 - 路径异常当作未知库，不影响主流程
        return str(db)

def _note_db_write(db) -> None:
    """记录一次写库：推进该库的进程内代次（供响应缓存与配置缓存换键）。

    必须廉价且不抛错——它挂在每个写库函数的事务之后。
    """
    key = _db_gen_key(db)
    if not key:
        return
    with _DB_WRITE_GUARD:
        _DB_WRITE_GEN[key] = _DB_WRITE_GEN.get(key, 0) + 1

def _db_write_gen(db) -> int:
    """该库当前代次；从未写过库时为 0。仅内存读取，无 IO。"""
    key = _db_gen_key(db)
    if not key:
        return 0
    return _DB_WRITE_GEN.get(key, 0)



# ---- 实算合并（single-flight）----------------------------------------------
# 实测：实算一次 452ms；但 4~8 个请求同时打同一冷参数时，会各自完整重算一遍，
# GIL 争用让每个都退化成 3.6~7.6 秒，比串行还慢——这是「缓存被打穿」时服务雪崩的根因。
# 这里让同参数只算一次：算的线程负责 build，其余请求在条件变量上等待并复用结果。
_BUILD_LOCKS: dict[tuple, threading.Lock] = {}

_BUILD_LOCKS_GUARD = threading.Lock()

# 等同参数构建完成的最长等待：实算约 0.45s，超时说明构建方卡住，由等待方接管重算。
BUILD_WAIT_SEC = 30.0


# ---- 并发实算闸门 -----------------------------------------------------------
# 实算路径是 CPU 密集的（pandas 聚合），2 核机器上同时跑多个只会互相拖慢：
# 实测 8 个不同冷参数并发时，每个都要 17~18 秒（单发仅 1.3 秒），GIL 争用放大约 13 倍。
# 用信号量把「同时在算」的请求数限制住，超出的请求直接返回 503 + Retry-After，
# 让客户端退避，而不是把整台机器拖死。
MAX_CONCURRENT_BUILD = max(1, int(os.environ.get("MDC_MAX_BUILD", "2") or 2))

_BUILD_SLOTS = threading.BoundedSemaphore(MAX_CONCURRENT_BUILD)

# 等待闸门的超时：宁可快速失败也不让请求堆积
BUILD_SLOT_WAIT_SEC = float(os.environ.get("MDC_BUILD_WAIT", "20") or 20)


# 运行期计数：证明「并发合并」和「过载卸载」真的在生效，而不是只写在文档里
_BUILD_COUNTERS = {"shared": 0, "shed": 0}

_BUILD_COUNTERS_LOCK = threading.Lock()

def _bump_build_counter(name: str) -> None:
    with _BUILD_COUNTERS_LOCK:
        _BUILD_COUNTERS[name] = _BUILD_COUNTERS.get(name, 0) + 1

def _build_lock_for(key: tuple) -> threading.Lock:
    """取（或创建）某个缓存键的构建锁。key 数量有界（缓存上限 64），不会无限增长。"""
    with _BUILD_LOCKS_GUARD:
        lock = _BUILD_LOCKS.get(key)
        if lock is None:
            if len(_BUILD_LOCKS) > 256:  # 防御性清理：正常不会触发
                _BUILD_LOCKS.clear()
            lock = threading.Lock()
            _BUILD_LOCKS[key] = lock
        return lock



# ---- 看板耗时异步批量落库 ---------------------------------------------------
# 改造前：每个看板请求同步做一次 INSERT + 一次「排序后 OFFSET 删除」，
# 两次写事务在高并发下互相争锁，TPS 越高越明显。
# 现在：请求只把记录丢进内存队列，后台单线程每 2 秒或攒满 200 条批量写一次。
# 队列满时丢弃并计数（监控数据可以丢，主请求不能慢）。
_TIMING_QUEUE: deque[dict] = deque(maxlen=5000)

_TIMING_LOCK = threading.Lock()

_TIMING_WORKER_LOCK = threading.Lock()  # 单独一把锁，避免与队列锁嵌套死锁

_TIMING_FLUSH_EVERY = 2.0     # 秒

_TIMING_FLUSH_BATCH = 200     # 条

_TIMING_LOST = 0

_TIMING_WORKER: threading.Thread | None = None

def _record_dash_timing_async(request: Request, response, started: float) -> None:
    """把耗时记录放进内存队列，立即返回（零 IO）。"""
    global _TIMING_LOST
    try:
        status = response.status_code
        cache = response.headers.get("x-dash-cache") or "direct"
        if status >= 400:
            cache = "error"
        body = getattr(response, "body", None)
        params: dict[str, str] = {}
        for key, value in request.query_params.items():
            params[key] = value
            if len(str(params)) > 480:
                break
        rec = {
            "req_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "path": request.url.path,
            "method": request.method,
            "status_code": status,
            "duration_ms": int((time.perf_counter() - started) * 1000),
            "cache_status": cache,
            "build_ms": response.headers.get("x-dash-build-ms"),
            "resp_bytes": len(body) if body is not None else None,
            "params": json.dumps(params, ensure_ascii=False),
        }
        with _TIMING_LOCK:
            if len(_TIMING_QUEUE) >= _TIMING_QUEUE.maxlen:
                _TIMING_LOST += 1
                return
            _TIMING_QUEUE.append(rec)
        _ensure_timing_worker()
    except Exception as exc:  # noqa: BLE001
        logger.debug("看板耗时入队失败：%s", exc)

def _flush_timing_queue() -> int:
    """把队列里的记录批量写库，返回写入条数。"""
    with _TIMING_LOCK:
        if not _TIMING_QUEUE:
            return 0
        batch = list(_TIMING_QUEUE)
        _TIMING_QUEUE.clear()
    try:
        db = _db_path(_cfg())
        if not db:
            return 0
        rows = []
        for rec in batch:
            r = dict(rec)
            r["req_date"] = r["req_time"][:10]
            rows.append(r)
        storage.append_api_timing(db, rows)
        return len(rows)
    except Exception as exc:  # noqa: BLE001
        logger.debug("看板耗时批量落库失败（丢弃 %d 条）：%s", len(batch), exc)
        return 0

def _timing_worker_loop() -> None:
    while True:
        time.sleep(_TIMING_FLUSH_EVERY)
        _flush_timing_queue()

def _ensure_timing_worker() -> None:
    """懒启动后台落库线程（daemon，进程退出时未落库的少量记录可丢）。"""
    global _TIMING_WORKER
    if _TIMING_WORKER is not None and _TIMING_WORKER.is_alive():
        return
    with _TIMING_WORKER_LOCK:
        if _TIMING_WORKER is not None and _TIMING_WORKER.is_alive():
            return
        t = threading.Thread(target=_timing_worker_loop, name="dash-timing-flush",
                             daemon=True)
        t.start()
        _TIMING_WORKER = t



# ---------------- 定时调度 ----------------
class Scheduler:
    def __init__(self):
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_triggered: str | None = None
        self._last_triggered_at: datetime | None = None
        # 可管理定时任务各自的触发记忆：{任务名: 最近触发时刻}。
        # 与 DB 留痕双保险，防止同一分钟内轮询多次重复提交（DB 写失败时尤其重要）。
        self._task_last_at: dict[str, datetime] = {}

    @staticmethod
    def _cooldown_minutes(cfg: dict) -> int:
        """重试间隔分钟数；0 表示每天仅一次（失败也不重试）。"""
        try:
            return max(0, int(cfg.get("repeat_minutes", 0) or 0))
        except (ValueError, TypeError):
            return 0

    def _should_skip_by_cooldown(self, now: datetime, cfg: dict):
        """返回本轮是否因调度去重/冷却而跳过。

        repeat_minutes=0：每天仅一次，内存标记 + task_run 留痕双重判断，失败也不重试。
        repeat_minutes>0：仅当窗口内上一次编排「已结束且未成功」时才允许重试，
        两次至少间隔该分钟数；成功过则今日不再触发。内存没有精确时刻时回退到
        task_run 最近一次调度留痕，跨重启也不会立刻重复。
        """
        day = now.strftime("%Y-%m-%d")
        repeat_min = self._cooldown_minutes(cfg)

        if repeat_min == 0:
            blocked = self._last_triggered == day or TASK_CENTER.scheduled_today(day)
            return blocked, ("今日已触发过，跳过（每天仅一次）" if blocked else ""), ("already-once" if blocked else ""), None

        # 已经成功过：今日不再触发，无论间隔多久
        if TASK_CENTER.scheduled_succeeded_today(day):
            return True, "今日编排已成功，不再重复触发", "already-succeeded", None

        last_at = self._last_triggered_at
        if last_at is not None and last_at.strftime("%Y-%m-%d") != day:
            last_at = None
        if last_at is None:
            stored = TASK_CENTER.last_scheduled_at(day)
            if stored:
                try:
                    last_at = datetime.strptime(stored, "%Y-%m-%d %H:%M:%S")
                except (ValueError, TypeError):
                    last_at = None

        if last_at is None:
            return False, "", "", None
        elapsed = (now - last_at).total_seconds() / 60
        if elapsed >= repeat_min:
            return False, "", "", last_at
        reason = (f"上一次编排 {elapsed:.0f} 分钟前结束且未成功，"
                  f"未到重试间隔 {repeat_min} 分钟，跳过")
        key = f"retry-wait:{repeat_min}:{last_at:%H:%M}"
        return True, reason, key, last_at

    def _tick_scheduled_tasks(self, now: datetime) -> None:
        """逐条检查可管理的定时任务，到点且过冷却后各自提交一个独立任务。

        与主调度互不干扰：主调度跑整条编排；这里每条记录按自己的时刻/类型/参数
        触发任务中心的一个任务。冷却按任务名独立判定（跨重启看 task_run 留痕）。
        """
        db = _db_path(_cfg())
        if not db:
            return
        try:
            tasks = storage.list_scheduled_tasks(db)
        except Exception as exc:  # noqa: BLE001 - 查询失败下一轮再试
            logger.warning("【定时调度】读取定时任务清单失败：%s", exc)
            return
        day = now.strftime("%Y-%m-%d")
        for task in tasks:
            if not task.get("enabled"):
                continue
            try:
                due_at = datetime.combine(
                    now.date(), datetime.strptime(task["time"], "%H:%M").time())
            except (ValueError, TypeError, KeyError):
                logger.warning("【定时调度】任务 %s 时刻非法，跳过：%s",
                               task.get("name"), task.get("time"))
                continue
            late_min = (now - due_at).total_seconds() / 60
            if late_min < 0:
                continue
            catch_up = int(task.get("catch_up_minutes") or 0)
            if late_min > catch_up:
                continue

            name = task["name"]
            repeat_min = int(task.get("repeat_minutes") or 0)
            # 内存记忆优先（同进程精确），跨进程重启回退到 task_run 留痕
            last_at = self._task_last_at.get(name)
            if last_at is not None and last_at.strftime("%Y-%m-%d") != day:
                last_at = None
            if last_at is None:
                stored = TASK_CENTER.last_scheduled_at(day, name=name)
                if stored:
                    try:
                        last_at = datetime.strptime(stored, "%Y-%m-%d %H:%M:%S")
                    except (ValueError, TypeError):
                        last_at = None
            if repeat_min == 0:
                if last_at is not None or TASK_CENTER.scheduled_today(day, name=name):
                    continue
            elif last_at is not None:
                elapsed = (now - last_at).total_seconds() / 60
                if elapsed < repeat_min:
                    continue

            kind = task["kind"]
            try:
                runner, _task_name, params = _build_task_runner(kind, task.get("params") or {})
            except ValueError as exc:
                logger.warning("【定时调度】任务 %s 类型不可执行：%s", name, exc)
                continue
            try:
                task_id = _submit_runner(
                    kind, runner, name=name, params=params, trigger="schedule")
                self._task_last_at[name] = now
                logger.info("【定时调度】任务 %s 已触发：task_id=%s，类型=%s，参数=%s%s",
                            name, task_id, kind, params,
                            f"（补跑：迟到 {late_min:.0f} 分钟）" if late_min >= 1 else "（准点）")
            except Exception as exc:  # noqa: BLE001 - 单条失败不影响其它任务
                logger.warning("【定时调度】任务 %s 提交失败：%s", name, exc)

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="scheduler")
        self._thread.start()
        logger.info("定时调度器已启动")

    def _loop(self):
        while not self._stop.wait(15):
            try:
                cfg = _scheduler_cfg()
                now = datetime.now()
                today = now.strftime("%Y-%m-%d")
                hhmm = now.strftime("%H:%M")
                target = cfg.get("time", "08:30")
                run_type = cfg.get("run_type", "full")
                catch_up = int(cfg.get("catch_up_minutes", 30) or 0)

                # 可管理的定时任务逐条独立判定，与主调度并行互不干扰
                self._tick_scheduled_tasks(now)

                if not cfg.get("enabled"):
                    # 仅在同一状态首次出现时说明一次，避免 15 秒轮询刷屏
                    if getattr(self, "_last_decision", None) != "disabled":
                        logger.info("【定时调度】检查 %s %s：调度未启用，跳过（可在看板开启）", today, hhmm)
                        self._last_decision = "disabled"
                    continue

                # 触发判定改为「到点 + 补跑窗口」：不再要求 HH:MM 精确相等，
                # 否则服务在目标分钟停机/重启就永久丢掉这一天的任务。
                try:
                    due_at = datetime.combine(
                        now.date(), datetime.strptime(target, "%H:%M").time())
                except ValueError:
                    logger.warning("【定时调度】触发时刻格式非法：%s（应为 HH:MM）", target)
                    continue
                late_min = (now - due_at).total_seconds() / 60
                if late_min < 0:
                    if getattr(self, "_last_decision", None) not in (None, "waiting"):
                        logger.info("【定时调度】检查 %s %s：未到触发时刻（配置 %s，下次 %s）",
                                    today, hhmm, target, self.next_run())
                        self._last_decision = "waiting"
                    continue
                if late_min > catch_up:
                    # 超过补跑窗口（例如下午才发现服务没起来）：本轮放弃，避免收盘后跑早盘任务
                    if getattr(self, "_last_decision", None) != f"late:{today}":
                        logger.info("【定时调度】检查 %s %s：已超过补跑窗口（配置 %s，"
                                    "迟到 %.0f 分钟 > %d 分钟），今日不再触发",
                                    today, hhmm, target, late_min, catch_up)
                        self._last_decision = f"late:{today}"
                    continue

                # 已进入触发窗口：判断今天是否还该触发。
                # repeat_minutes=0 为默认「每天成功一次即止」；>0 仅在上一次编排
                # 失败后允许按该间隔重试，当天已成功则不再触发。编排运行中已在
                # 上面直接跳过，因此这里不会因 15 秒轮询堆积任务。
                repeat_min = self._cooldown_minutes(cfg)
                blocked, reason, key, _ = self._should_skip_by_cooldown(now, cfg)
                if blocked:
                    if getattr(self, "_last_decision", None) != key:
                        logger.info("【定时调度】%s %s 在触发窗口内：%s", today, hhmm, reason)
                        self._last_decision = key
                    continue

                pipeline = cfg.get("pipeline", "collect_process")
                steps = _resolve_flow(cfg)
                busy = TASK_CENTER.is_busy()
                # 已有编排在跑（含上一轮全量采集尚未结束）：直接跳过，不排队。
                # 主调度一天只需成功跑一次，排队会在窗口内堆多个全量采集，重复消耗
                # 外部接口配额、彼此争抢写库。可管理的定时任务（两融等）按任务名
                # 各自留下冷却时刻，不受这里影响。
                if busy:
                    if getattr(self, "_last_decision", None) != "busy":
                        logger.info("【定时调度】%s %s 已进入触发窗口，但有任务正在运行："
                                    "本轮跳过（待冷却后重试），不在队列中堆积", today, hhmm)
                        self._last_decision = "busy"
                    continue
                # 先记触发时刻再提交：提交失败也不会在同一轮 15 秒轮询里反复重试
                self._last_triggered = today
                self._last_triggered_at = now
                self._last_decision = "triggered"
                note = f"（补跑：迟到 {late_min:.0f} 分钟）" if late_min >= 1 else "（准点）"
                if repeat_min > 0:
                    note += f"，冷却 {repeat_min} 分钟后可再次触发"
                logger.info("【定时调度】触发：日期=%s 时刻=%s 范围=%s 编排=%s 共 %d 步%s",
                            today, hhmm, run_type, pipeline, len(steps), note)
                try:
                    task_id = _submit_runner(
                        "orchestration", _do_orchestration,
                        name=f"定时编排 · {PIPELINE_LABELS.get(pipeline, pipeline)}",
                        params={
                            "steps": steps,
                            "pipeline": pipeline,
                            "run_type": run_type,
                            "scheduled_for": f"{today} {target}",
                            "trigger": "schedule",
                        },
                        trigger="schedule",
                    )
                    logger.info("【定时调度】编排任务已提交：task_id=%s，按顺序执行 %s",
                                task_id, " → ".join(s["stage"] for s in steps))
                except HTTPException as exc:
                    logger.warning("【定时调度】任务提交被拒：%s", exc.detail)
            except Exception as exc:
                logger.warning("调度器异常：%s", exc)

    def next_run(self) -> str:
        cfg = _scheduler_cfg()
        if not cfg.get("enabled"):
            return "未启用"
        now = datetime.now()
        target = datetime.combine(now.date(), datetime.strptime(cfg.get("time", "08:30"), "%H:%M").time())
        if target <= now:
            target += timedelta(days=1)
        return target.strftime("%Y-%m-%d %H:%M")

class LiveLogHandler(logging.Handler):
    """常驻 root 的 handler：把任意 logger/线程的记录写入缓冲与文件。"""

    def emit(self, record: logging.LogRecord):
        try:
            msg = record.getMessage()
        except Exception:
            msg = str(record.msg)
        # 必须先加载文件恢复序号，再取 seq；否则首次写入会被随后的重置覆盖。
        with _live_lock:
            _load_live_logs()
            entry = {
                "seq": next(_live_seq),
                "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "level": record.levelname,
                "message": msg,
            }
            _append_live_log(entry)

scheduler = Scheduler()



# 挂载一次到 root：所有子 logger 默认向 root 传播，覆盖 JobLogHandler 捕获不到的调度器日志。
_root_logger = logging.getLogger()
# 挂载一次到 root：所有子 logger 默认向 root 传播，覆盖 JobLogHandler 捕获不到的调度器日志。
if not any(isinstance(h, LiveLogHandler) for h in _root_logger.handlers):
    _root_logger.addHandler(LiveLogHandler())



# ---------------- 任务中心（采集任务 / 数据处理任务） ----------------
# 统一入口：排队 → 串行执行 → 落库留痕。原先的内存 job 字典已由 task_run 表替代，
# /api/jobs 仍保留（前端实时日志轮询在用），只是数据来源换成了任务表。
TASK_CENTER = TaskCenter.instance(lambda: _db_path(_cfg()))

# 跨层成环的名字：由包 __init__ 在全部模块导入后调用 _bind() 注入到本模块命名空间。
_LAZY_TASKS = ['_build_task_runner', '_do_orchestration', '_resolve_flow', '_submit_runner']


def _bind(**modules) -> None:
    """把跨层成环的名字注入本模块（由包 __init__ 在全部模块导入后调用）。"""
    stores = {"tasks": _LAZY_TASKS}
    for _mod, _names in stores.items():
        src = modules.get(_mod)
        if src is None:
            continue
        for _name in _names:
            globals()[_name] = getattr(src, _name)
