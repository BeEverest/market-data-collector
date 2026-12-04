"""看板响应缓存（预序列化 + 预压缩 + ETag）的单元测试。

覆盖改造的核心承诺：命中路径不做 json/gzip、时间戳能替换、304 生效、
LRU 不整表清空、Accept-Encoding 解析正确。
"""
from __future__ import annotations

import gzip
import json
import time

import pytest

import market_data.dash_cache as dash_cache
from market_data.dash_cache import CachedResponse, DashboardCache, accepts_gzip, etag_matches


def _payload(**extra):
    base = {
        "generated_at": "2026-01-01 00:00:00",
        "cached": False,
        "months": 12,
        "macro": {"charts": [{"id": "m1", "series": [{"name": "a", "data": [1, 2, 3]}]}]},
    }
    base.update(extra)
    return base


class TestCachedResponse:
    def test_body_is_byte_identical_to_template(self):
        """命中路径直接返回缓存字节，不重新序列化。"""
        cached = CachedResponse(_payload())
        got = json.loads(cached.body(gzip_ok=False))
        # 正文里的时间戳是定长哨兵，真实时间走响应头
        assert got["generated_at"] == dash_cache.TS_SENTINEL
        assert got["months"] == 12
        assert got["macro"]["charts"][0]["id"] == "m1"

    def test_repeated_calls_return_same_object(self):
        """多次命中必须返回同一个 bytes 对象（证明没有重算）。"""
        cached = CachedResponse(_payload())
        assert cached.body(gzip_ok=True) is cached.body(gzip_ok=True)
        assert cached.body(gzip_ok=False) is cached.body(gzip_ok=False)

    def test_gzip_body_is_valid_and_smaller(self):
        cached = CachedResponse(_payload())
        gz = cached.body(gzip_ok=True)
        raw = cached.body(gzip_ok=False)
        assert gzip.decompress(gz) == raw
        assert len(gz) <= len(raw)

    def test_etag_ignores_timestamp(self):
        """ETag 基于模板（不含时间戳），时间变化不应改变 ETag。"""
        a = CachedResponse(_payload(generated_at="2020-01-01 00:00:00"))
        b = CachedResponse(_payload(generated_at="2099-01-01 00:00:00"))
        assert a.etag == b.etag

    def test_etag_changes_with_content(self):
        a = CachedResponse(_payload(months=12))
        b = CachedResponse(_payload(months=6))
        assert a.etag != b.etag


class TestDashboardCache:
    def test_put_get_roundtrip(self):
        cache = DashboardCache(max_entries=4, ttl=60)
        cache.put(("k1",), _payload())
        assert cache.get(("k1",)) is not None
        assert cache.get(("nope",)) is None

    def test_ttl_expiry(self, monkeypatch):
        cache = DashboardCache(max_entries=4, ttl=0.01)
        cache.put(("k",), _payload())
        import time
        time.sleep(0.02)
        assert cache.get(("k",)) is None

    def test_lru_evicts_one_not_all(self):
        """关键回归：旧实现是 len>=MAX 就 clear()，新实现只淘汰最久未用的。"""
        cache = DashboardCache(max_entries=3, ttl=60)
        for i in range(3):
            cache.put((i,), _payload())
        cache.get((0,))          # 让 0 变成最近使用
        cache.put((3,), _payload())  # 触发淘汰，应淘汰 1（最久未用）
        assert cache.get((0,)) is not None
        assert cache.get((1,)) is None
        assert cache.get((3,)) is not None
        assert len(cache) == 3

    def test_clear(self):
        cache = DashboardCache(max_entries=4, ttl=60)
        cache.put(("a",), _payload())
        cache.clear()
        assert len(cache) == 0

    def test_stats(self):
        cache = DashboardCache(max_entries=4, ttl=60)
        cache.put(("a",), _payload())
        s = cache.stats()
        assert s["entries"] == 1 and s["max_entries"] == 4
        assert s["gz_bytes"] > 0 and s["raw_bytes"] > s["gz_bytes"]

    def test_stats_hit_rate(self):
        """命中率是运维最关心的指标，口径必须是 命中/(命中+未命中)。"""
        cache = DashboardCache(max_entries=4, ttl=60)
        cache.put(("a",), _payload())
        for _ in range(3):
            assert cache.get(("a",)) is not None
        for _ in range(1):
            assert cache.get(("nope",)) is None
        s = cache.stats()
        assert (s["hits"], s["misses"], s["builds"]) == (3, 1, 1)
        assert s["hit_rate"] == 75.0

    def test_stats_hit_rate_empty_is_zero(self):
        """一次查询都没有时不能除零。"""
        assert DashboardCache().stats()["hit_rate"] == 0.0

    def test_stats_expired_counts_as_miss(self):
        """过期条目被取用时算未命中，不能算命中，否则命中率虚高。"""
        cache = DashboardCache(max_entries=4, ttl=0.01)
        cache.put(("a",), _payload())
        time.sleep(0.05)
        assert cache.get(("a",)) is None
        s = cache.stats()
        assert s["hits"] == 0 and s["misses"] == 1


class TestAcceptEncoding:
    @pytest.mark.parametrize("header,expected", [
        ("gzip", True),
        ("gzip, deflate, br", True),
        ("deflate", False),
        ("gzip;q=0", False),
        ("*", True),
        ("*;q=0", False),
        ("", False),
        (None, False),
        ("br, gzip;q=0.5", True),
    ])
    def test_parse(self, header, expected):
        assert accepts_gzip(header) is expected


class TestEtagMatch:
    def test_basic(self):
        assert etag_matches('W/"abc"', 'W/"abc"')
        assert etag_matches('"abc"', 'W/"abc"')
        assert not etag_matches('"xyz"', 'W/"abc"')
        assert not etag_matches(None, 'W/"abc"')

    def test_star(self):
        assert etag_matches("*", 'W/"abc"')

    def test_list(self):
        assert etag_matches('"x", W/"abc"', 'W/"abc"')
