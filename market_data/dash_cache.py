"""看板响应缓存：预序列化 + 预压缩 + ETag，命中路径零计算。

归属：market_data.dash_cache（原根目录 dash_cache.py）。

背景（改造前实测，2 核限制）：
    单个 /api/dashboard 响应体 344 KB，缓存命中后仍要
    `json.dumps` 5.4ms + `gzip level6` 12.9ms，加上同步查库，单核约 16 TPS，
    且 TPS 完全不随并发增长（请求全在事件循环里排队）。

设计：
    1. 实算完成后把结果序列化成 bytes **并立刻 gzip 一次**，两份都缓存。
       命中时不做任何序列化/压缩，直接返回缓存字节。
    2. `generated_at` 是每请求变化的时间戳，无法放进"可复用字节"里
       （gzip 之后字节流被重排，无法再做字符串替换）。
       解法：正文里的 `generated_at` 固定为一个哨兵值，**真实生成时间通过
       响应头 `x-dash-generated-at` 下发**。前端并不读取正文里的该字段，
       接口契约仍保留（值为哨兵），不破坏既有结构。
    3. ETag = 模板内容摘要；带 If-None-Match 且未变时回 304，连字节都不发。
    4. LRU 淘汰而非整表 clear：旧实现 `len>=16 就 clear()` 会在真实使用中
       频繁抖动，反复走数百毫秒的实算路径。

线程安全：读写都持锁，临界区只做 dict 操作，不阻塞事件循环。
"""
from __future__ import annotations

import gzip
import hashlib
import json
import threading
import time
from collections import OrderedDict
from typing import Any

# 正文中 generated_at 的占位值；真实时间走响应头 x-dash-generated-at。
TS_SENTINEL = "1970-01-01 00:00:00"
# gzip 用 1 级：实测 344KB→107KB 仅 2.3ms，而 level6 要 12.9ms 只多省 20KB。
# 压缩在实算时做一次并缓存，命中时零成本；选 L1 也让实算路径更快。
GZIP_LEVEL = 1


def _dumps(payload: dict[str, Any]) -> bytes:
    """序列化并把 generated_at 固定为哨兵，得到可复用的模板字节。

    `cached` 统一置 True：这份字节本身就是缓存内容，所有拿到它的请求都是缓存命中
    （实算那一次也紧接着写入缓存并从这里返回，语义一致）。旧实现里实算返回
    `cached:false`、命中返回 `cached:true`，但两者内容完全相同，没有区分价值。
    """
    data = dict(payload)
    data["generated_at"] = TS_SENTINEL
    data["cached"] = True
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return raw.encode("utf-8")


class CachedResponse:
    """一份已序列化、已压缩的看板响应。命中时直接取字节，不做任何计算。"""

    __slots__ = ("template", "gzipped", "etag", "built_at", "size", "gz_size")

    def __init__(self, payload: dict[str, Any]):
        self.template = _dumps(payload)
        self.gzipped = gzip.compress(self.template, GZIP_LEVEL)
        # ETag 取内容指纹（模板不含真实时间戳，故与生成时间无关）
        self.etag = 'W/"%s"' % hashlib.blake2b(self.template, digest_size=10).hexdigest()
        self.built_at = time.time()
        self.size = len(self.template)
        self.gz_size = len(self.gzipped)

    def body(self, gzip_ok: bool) -> bytes:
        """返回本次响应体：直接给出预生成的字节。"""
        return self.gzipped if gzip_ok else self.template


class DashboardCache:
    """带 LRU 与 TTL 的看板响应缓存。"""

    def __init__(self, max_entries: int = 64, ttl: float = 120.0):
        self._data: OrderedDict[Any, CachedResponse] = OrderedDict()
        self._lock = threading.Lock()
        self.max_entries = max_entries
        self.ttl = ttl
        # 命中统计：运维要看的核心指标是命中率，光看条目数没意义
        self._hits = 0
        self._misses = 0
        self._builds = 0

    def get(self, key: Any) -> CachedResponse | None:
        with self._lock:
            item = self._data.get(key)
            if item is None:
                self._misses += 1
                return None
            if time.time() - item.built_at >= self.ttl:
                self._data.pop(key, None)
                self._misses += 1
                return None
            self._data.move_to_end(key)  # LRU：命中即提升
            self._hits += 1
            return item

    def put(self, key: Any, payload: dict[str, Any]) -> CachedResponse:
        item = CachedResponse(payload)
        with self._lock:
            self._data[key] = item
            self._data.move_to_end(key)
            self._builds += 1
            # 淘汰最久未用的，直到不超过上限；不再整表清空
            while len(self._data) > self.max_entries:
                self._data.popitem(last=False)
        return item

    def clear(self) -> None:
        with self._lock:
            self._data.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._data)

    def stats(self) -> dict[str, Any]:
        with self._lock:
            items = list(self._data.values())
            hits, misses, builds = self._hits, self._misses, self._builds
        lookups = hits + misses
        return {
            "entries": len(items),
            "max_entries": self.max_entries,
            "ttl_sec": self.ttl,
            "raw_bytes": sum(i.size for i in items),
            "gz_bytes": sum(i.gz_size for i in items),
            "hits": hits,
            "misses": misses,
            "builds": builds,
            # 命中率 = 命中 / 全部查询，保留两位小数百分数，便于直接展示
            "hit_rate": round(hits * 100.0 / lookups, 2) if lookups else 0.0,
        }


def accepts_gzip(accept_encoding: str | None) -> bool:
    """解析 Accept-Encoding 判断能否下发 gzip。

    规则（按 RFC 9110 简化实现）：
    - 显式 `gzip` 的 q 值优先；
    - 没有显式 gzip 时看 `*` 的 q 值；
    - 两者都没有则视为不接受（不主动假设客户端支持）。
    """
    if not accept_encoding:
        return False
    gzip_q: float | None = None
    star_q: float | None = None
    for part in accept_encoding.lower().split(","):
        token, _, params = part.strip().partition(";")
        token = token.strip()
        if token not in ("gzip", "*"):
            continue
        q = 1.0
        for p in params.split(";"):
            k, _, v = p.strip().partition("=")
            if k.strip() == "q":
                try:
                    q = float(v)
                except ValueError:
                    q = 1.0
        if token == "gzip":
            gzip_q = q
        else:
            star_q = q
    if gzip_q is not None:
        return gzip_q > 0
    if star_q is not None:
        return star_q > 0
    return False


def etag_matches(if_none_match: str | None, etag: str) -> bool:
    """判断 If-None-Match 是否命中（支持弱校验与 *）。"""
    if not if_none_match:
        return False
    if if_none_match.strip() == "*":
        return True
    target = etag.lstrip("W/").strip('"')
    for raw in if_none_match.split(","):
        cand = raw.strip().lstrip("W/").strip('"')
        if cand == target:
            return True
    return False
