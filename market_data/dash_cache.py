"""看板响应载体：预序列化 + 预压缩 + ETag，命中路径零计算。

归属：market_data.dash_cache。

定位（改造后）：**只做字节载体，不再承担缓存策略**。
缓存策略已上移到 ``dash_snapshot.SnapshotBook``（按数据版本整本替换、读无锁）；
本模块保留 `CachedResponse` 这一「已序列化 + 已 gzip + 带 ETag」的不可变对象，
供快照册与 bundle 拼接复用。

历史（改造前实测，2 核限制）：
    单个 /api/dashboard 响应体 344 KB，缓存命中后仍要
    `json.dumps` 5.4ms + `gzip level6` 12.9ms，加上同步查库，单核约 16 TPS，
    且 TPS 完全不随并发增长（请求全在事件循环里排队）。

设计要点：
    1. 序列化时把 `generated_at` 固定为哨兵值，**真实生成时间通过响应头
       `x-dash-generated-at` 下发**，这样同一份内容可以跨请求复用（否则时间戳
       每请求都变，字节不可复用，gzip 后也无法做字符串替换）。
    2. `cached` 统一置 True：这份字节本身就是快照内容，所有拿到它的请求都是命中。
    3. gzip 用 1 级：实测 344KB→107KB 仅 2.3ms，而 level6 要 12.9ms 只多省 20KB；
       压缩在构建时做一次，命中零成本。
    4. ETag 取内容指纹（不含真实时间戳），配合 `If-None-Match` 支持 304。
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


class CachedBytes:
    """已经拼装好的响应字节（bundle 用）：只做 gzip + ETag，不再解析/序列化。

    为什么要这个类：bundle 一次拼 7 个分组，若先 `json.loads` 再 `json.dumps`
    整体，200KB 的解析+重建在 2 核上 8 并发会把 p95 顶到 1.6s（实测）。
    直接拼未压缩字节后统一 gzip，成本降到 3–5ms。
    """

    __slots__ = ("template", "gzipped", "etag", "size", "gz_size")

    def __init__(self, template: bytes):
        self.template = template
        self.gzipped = gzip.compress(template, GZIP_LEVEL)
        self.etag = 'W/"%s"' % hashlib.blake2b(template, digest_size=10).hexdigest()
        self.size = len(template)
        self.gz_size = len(self.gzipped)

    def body(self, gzip_ok: bool) -> bytes:
        return self.gzipped if gzip_ok else self.template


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
