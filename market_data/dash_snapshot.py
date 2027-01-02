"""看板快照册：按数据版本预计算全部基元，请求路径零计算、零锁、零 SQL。

## 为什么要这一层

改造前（实测，2 核容器 + 线上 4 天 2 万条 api_timing）：

- 冷请求要现读 pandas（`read_macro` 110ms / `read_trade` 382ms / `read_etf_period` 299ms）
  再逐图聚合（`build_etf_daily_detail` 296ms），单次 miss 均值 623ms、最坏 13.4s；
- 缓存键含 `months/dim/period/overlay/start/end`，参数面爆炸，命中率仅 543/8000；
- 构建持锁 + 抢 CPU，导致**命中请求** p90 也到 640ms（p95 804ms）；
- `refresh_dws()` 挂在请求路径上，数据版本一变，第一个访客替所有人付 0.8–2.7s。

本模块把「读表 + 计算 + 序列化 + gzip」整体挪到数据变更之后：

1. `build_all()` 按 `data_version` 构建全部基元的**全量**payload（months=0）；
2. 再按常用窗口（6/12/36/60/全部）切出展示副本，各自预序列化 + 预 gzip；
3. 整本 `entries` **一次性替换**（引用赋值，原子），读路径只做一次 dict 查找。

## 关键设计

- **读无锁**：`get()` 只是 `self._entries.get(key)`；构建中的新版本在临时 dict 里
  建好后才整体替换，读者永远看到完整的一本，不会读到半成品。
- **参数归一化**：`window_key()` 把「months + start/end」折成窗口签名。前端快捷范围
  每天都会算出新的 start/end（`近一年` = 今天往前推 12 个月），若不归一化，
  每天第一次打开必然是 miss；归一化后日常请求全部命中预生成条目。
- **回退优先正确**：窗口/区间未预生成时，从全量 raw 切片并序列化（3–10ms），
  仍远低于改造前的 300–1300ms；`etf_daily` 含区间合计，不切片，直接按窗口预生成。
- **失效靠版本**：`data_version` 变化即整本作废，旧本继续服务到新本构建完成
  （stale-while-revalidate），不会出现「清空缓存的瞬间全部打到数据库」。
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Iterable

from .dash_cache import CachedResponse
from .premium_series import shift_months

logger = logging.getLogger(__name__)

# 预生成的展示窗口（月）：0 表示全部历史。覆盖看板全部快捷范围按钮。
WINDOWS: tuple[int, ...] = (6, 12, 36, 60, 0)

# 与前端「近1年」默认值一致
DEFAULT_WINDOW = 12

# 版本探测的最小间隔（秒）：避免每个请求都查一次 SQLite。
# 2 秒的最终一致对看板完全够用：数据只在采集结束后变化，且写操作会主动 invalidate。
VERSION_CHECK_INTERVAL = 2.0


def snapshot_key(group: str, dim: str = "", period: str = "",
                 overlay: str = "", window: int = DEFAULT_WINDOW) -> str:
    """条目键：分组 + 维度 + 周期 + 叠加指数 + 窗口。空位统一写 '-'，避免分隔符歧义。"""
    return "|".join((
        group or "-", dim or "-", period or "-",
        overlay or "-", str(int(window)),
    ))


def raw_key(group: str, dim: str = "", period: str = "", overlay: str = "") -> str:
    """全量原始条目键（window=0），切片回退时用。"""
    return snapshot_key(group, dim, period, overlay, 0)


def _month_back(month: str, delta: int) -> str:
    """YYYY-MM 往前推 delta 个月（delta 为负表示往前），与 processors 同口径。"""
    year, mon = int(str(month)[:4]), int(str(month)[5:7])
    total = year * 12 + (mon - 1) + delta
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def _point_in(point: object, start: str, end: str) -> bool:
    """单点是否落在 [start, end] 内；兼容 YYYY-MM 与 YYYY-MM-DD。"""
    raw = str(point or "")
    if not raw:
        return False
    date = raw + "-01" if len(raw) == 7 else raw
    if start and date < start:
        return False
    if end and date > end:
        return False
    return True


def _valuation_stats(series: object) -> dict:
    """切片后按指标曲线重算估值图 stats（口径与 processors.dashboard 同源）。"""
    from .processors.dashboard import valuation_stats_from_series

    return valuation_stats_from_series(series if isinstance(series, list) else [])


def slice_payload(payload: dict, start: str = "", end: str = "") -> dict:
    """按绝对日期区间裁剪一份 payload（深拷贝必要层级，原 payload 不被修改）。

    只处理看板图表的两种时间序列载体：`charts[].series[].data` 与 `charts[].index_data`，
    两者都是 `[[日期, 值], ...]`。其它字段（标题/轴/汇总）原样保留，
    唯一例外是估值图（`layout == "valuation_stats"`）的 `stats`：
    均值 / 20-50-80 分位 / 当前百分位 / 样本数必须跟随裁剪后的区间重算，
    否则切换时间区间 KPI 仍停在全量快照时的全历史值。
    """
    if not start and not end:
        return payload
    out = dict(payload)
    charts = []
    for chart in payload.get("charts") or []:
        if not isinstance(chart, dict):
            charts.append(chart)
            continue
        item = dict(chart)
        series = []
        for s in chart.get("series") or []:
            if not isinstance(s, dict):
                series.append(s)
                continue
            copy = dict(s)
            data = s.get("data")
            if isinstance(data, list):
                copy["data"] = [p for p in data
                                if not (isinstance(p, (list, tuple)) and p)
                                or _point_in(p[0], start, end)]
            series.append(copy)
        item["series"] = series
        idx = chart.get("index_data")
        if isinstance(idx, list):
            item["index_data"] = [p for p in idx
                                  if not (isinstance(p, (list, tuple)) and p)
                                  or _point_in(p[0], start, end)]
        fg = chart.get("fear_greed")
        if isinstance(fg, dict) and isinstance(fg.get("data"), list):
            fg_copy = dict(fg)
            fg_copy["data"] = [p for p in fg["data"]
                               if not (isinstance(p, (list, tuple)) and p)
                               or _point_in(p[0], start, end)]
            item["fear_greed"] = fg_copy
        if chart.get("layout") == "valuation_stats" and "stats" in chart:
            item["stats"] = _valuation_stats(item.get("series"))
        charts.append(item)
    out["charts"] = charts
    return out


def slice_window(payload: dict, months: int) -> dict:
    """按「最近 N 个月」裁剪；months<=0 表示全部，原样返回。

    日频数据（YYYY-MM-DD）按「最新数据日往前滚动 N 个自然月（含端点）」裁剪，
    例如最新日 2026-12-21 的近 1 年覆盖 2025-12-21 起，而不是对齐到 2026-01-01；
    月频数据（YYYY-MM）没有日粒度，仍按「含最新月在内的 N 个自然月」裁剪。
    """
    if not months or months <= 0:
        return payload
    charts = payload.get("charts") or []
    last = ""
    last_month = ""
    for chart in charts:
        if not isinstance(chart, dict):
            continue
        data_lists = [s.get("data") for s in (chart.get("series") or []) if isinstance(s, dict)]
        fg = chart.get("fear_greed")
        if isinstance(fg, dict) and isinstance(fg.get("data"), list):
            data_lists.append(fg.get("data"))
        for data in data_lists:
            for point in (data or [])[-3:]:
                # 数据按日期升序存放（builder 保证），末点即最新；
                # 排名图（etf_rank）的 x 轴是 ETF 名称，必须按日期格式过滤掉
                if not isinstance(point, (list, tuple)) or not point:
                    continue
                head = str(point[0])
                if len(head) >= 10 and head[:4].isdigit() and head[4] == "-" and head[7] == "-":
                    last = max(last, head[:10])
                elif len(head) >= 7 and head[:4].isdigit() and head[4] == "-":
                    last_month = max(last_month, head[:7])
    if last:
        start = shift_months(last, -int(months))
    elif last_month:
        start = f"{_month_back(last_month, -(int(months) - 1))}-01"
    else:
        return payload
    return slice_payload(payload, start=start, end="")


class SnapshotBook:
    """一本版本化快照：读无锁，构建在临时字典完成后原子替换。

    `builder` 由调用方注入（`api.dashboard` 提供具体分组构建），本类不依赖业务层，
    因此可以被单测直接构造。
    """

    def __init__(self) -> None:
        self._entries: dict[str, CachedResponse] = {}
        self._raw: dict[str, dict] = {}
        # 构建期附带的辅助数据（叠加指数序列池 / 最新交易日），随版本一起原子替换
        self._extras: dict = {}
        # 已构建完成的版本；-1 表示尚未构建
        self._version = -1
        self._lock = threading.Lock()
        self._building = False
        self._checked_at = 0.0
        self._last_build_ms = 0
        self._build_failures = 0
        # 代数：每次 invalidate() 自增。构建开始时记下代数，完成时若已变化就丢弃结果，
        # 否则「后台构建还在跑 → 竞态清空（测试换库 / 写操作）→ 旧结果落地」会把
        # 过期数据装回来（真实踩过：全量跑测试时 etf-daily 用例偶发读到上一个库的快照）。
        self._gen = 0

    # ---- 读路径（无锁） ---------------------------------------------------
    def get(self, key: str) -> CachedResponse | None:
        return self._entries.get(key)

    def raw(self, key: str) -> dict | None:
        return self._raw.get(key)

    def extra(self, name: str, default=None):
        return self._extras.get(name, default)

    @property
    def version(self) -> int:
        return self._version

    @property
    def size(self) -> int:
        return len(self._entries)

    def stats(self) -> dict:
        return {
            "version": self._version,
            "entries": len(self._entries),
            "raw": len(self._raw),
            "build_ms": self._last_build_ms,
            "failures": self._build_failures,
            "building": self._building,
        }

    # ---- 写路径（构建） ---------------------------------------------------
    def replace(self, version: int, payloads: dict[str, dict],
                build_ms: int, extras: dict | None = None) -> None:
        """原子替换整本；读者要么看到旧本，要么看到新本。

        `payloads` 是「键 → 字典」的完整展示表（各窗口已切好、已带 group/params），
        本类只做序列化 + gzip：构建方负责语义，存储方负责字节。
        """
        entries = {key: CachedResponse(payload) for key, payload in payloads.items()}
        self._raw = payloads
        self._entries = entries
        self._extras = dict(extras or {})
        self._version = int(version)
        self._last_build_ms = int(build_ms)

    def invalidate(self) -> None:
        """丢弃当前版本，并让进行中的后台构建作废（测试与写操作后使用）。"""
        self._gen += 1
        self._entries = {}
        self._raw = {}
        self._extras = {}
        self._version = -1
        self._checked_at = 0.0

    def needs_build(self, version: int) -> bool:
        return self._version != int(version)

    def ensure(self, db_version: int,
               builder: Callable[[], tuple],
               *, background: bool = True) -> None:
        """确保当前版本可服务。

        - 版本一致：什么都不做（0 成本）；
        - 版本变化且已有旧本：后台重建，旧本继续服务（stale-while-revalidate）；
        - 版本变化且**没有**任何可服务内容：同步构建，避免返回空看板。
        """
        if not self.needs_build(db_version):
            return
        # 一律后台构建：空本时请求会走「单组现算 + 增量填充」（见 put），
        # 让首个访客只付自己那一组的成本，而不是全量 175 条的 5–6 秒。
        if not background:
            self._build_now(builder)
        else:
            self._build_async(builder)

    def put(self, key: str, payload: dict) -> CachedResponse:
        """增量填充一条（现算兜底后写回，避免同一组反复重算）。

        写时复制：`{**old, key: new}` 整体替换引用，读者不会看到半成品。
        """
        cached = CachedResponse(payload)
        with self._lock:
            entries = dict(self._entries)
            entries[key] = cached
            self._entries = entries
        return cached

    def request_rebuild(self, builder: Callable[[], tuple]) -> None:
        """外部显式触发（采集/写操作结束后调用）。"""
        self._build_async(builder)

    # ---- 内部 -------------------------------------------------------------
    def _build_async(self, builder) -> None:
        with self._lock:
            if self._building:
                return
            self._building = True
            token = self._gen
        threading.Thread(target=self._build_now, args=(builder, token),
                         name="dash-snapshot-build", daemon=True).start()

    def _build_now(self, builder, token: int | None = None) -> None:
        with self._lock:
            if not self._building:
                self._building = True
            if token is None:
                token = self._gen
        started = time.perf_counter()
        try:
            built = builder()
            version, payloads = int(built[0]), built[1]
            extras = built[2] if len(built) > 2 else {}
            if token != self._gen:
                # 构建期间被 invalidate（换库 / 写操作）：结果已过期，丢弃比装回去安全
                logger.debug("丢弃过期快照构建：token=%s → gen=%s", token, self._gen)
                return
            self.replace(version, payloads, int((time.perf_counter() - started) * 1000), extras)
            self._build_failures = 0
            logger.debug("看板快照重建完成：version=%s，%d 条（含窗口副本），%dms",
                         version, len(payloads), self._last_build_ms)
        except Exception as exc:  # noqa: BLE001 - 构建失败不能影响在服务端跑着的旧本
            self._build_failures += 1
            logger.warning("看板快照重建失败（保留旧版本 version=%s）：%s", self._version, exc)
        finally:
            with self._lock:
                self._building = False

    def check_version(self, reader: Callable[[], int],
                      builder: Callable[[], tuple]) -> int:
        """节流探测数据库版本；不一致时触发重建。返回当前看到的版本。"""
        now = time.monotonic()
        if not self._entries or now - self._checked_at >= VERSION_CHECK_INTERVAL:
            self._checked_at = now
            try:
                version = int(reader())
            except Exception as exc:  # noqa: BLE001 - 读版本失败按「不变」处理
                logger.debug("读取 data_version 失败：%s", exc)
                return self._version
            self.ensure(version, builder)
        return self._version


def pick_window(months: int, start: str | None, end: str | None,
                last_date: str | None) -> tuple[int, str, str]:
    """把 (months, start, end) 归一成窗口签名。

    返回 `(window, '', '')` 表示命中预生成窗口；返回 `(0, start, end)` 表示自定义区间。

    为什么必须归一：前端「近一年」会把快捷范围写进日期框（`start=去年同日`、
    `end=最后交易日`）。若不归一，每天算出的 start/end 都不同，键永远对不上，
    预生成的窗口条目全部失效——这正是改造前「每天第一次打开必 miss」的根因。

    判定用「终点贴近最新数据日（±容差）+ 起点贴近滚动 N 月起点（±12 天）」，
    而不是逐日精确比对：各分组的最新日不同（指数比 ETF 多一天），精确比对会让 etf 组永远 miss。
    """
    s = str(start or "").strip()[:10]
    e = str(end or "").strip()[:10]
    if not s and not e:
        return (int(months or 0), "", "")
    m = int(months or 0)
    if not (s and e and m):
        return (0, s, e)
    # `last_date` 来自快照册（构建期才知道）。空表示「快照还没建好」——启动预热那 8 秒里
    # 每个请求都会走到这里，若此时直接放弃归一化，键就退化成 ...|0 且带 start/end，
    # 缓存永远命中不了，同一份数据被反复现算（实测 300–1200ms/次）。因此缺 last_date
    # 时改用「请求终点」作为参照：跨度校验仍然有效，自定义区间照样能识别出来。
    last = str(last_date or e)[:10]
    try:
        from datetime import date as _date
        y, mo, d = (int(x) for x in last.split("-"))
        lag = (_date(y, mo, d) - _date(*[int(x) for x in e.split("-")])).days
        # 起点应与「最新数据日往前滚动 N 个自然月」一致（前端按系统日历可能晚 1-2 天）
        expected = shift_months(last, -m)
        ty, tmo, td = (int(x) for x in expected.split("-"))
        off = (_date(*[int(x) for x in s.split("-")]) - _date(ty, tmo, td)).days
    except (ValueError, TypeError):
        return (0, s, e)
    # 终点必须贴近最新日：前端可能按系统交易日历略晚于数据最新日（最多 2 天），
    # 早于最新日超过 10 天则判定为用户自选的早期区间
    if lag < -2 or lag > 10:
        return (0, s, e)
    # 起点偏离滚动起点 12 天以内视为快捷范围（同一天经月末截断/闰年误差）
    if abs(off) <= 12:
        return (m, "", "")
    return (0, s, e)


def iter_keys(entries: dict[str, CachedResponse]) -> Iterable[str]:
    """调试用：列出全部条目键。"""
    return entries.keys()
