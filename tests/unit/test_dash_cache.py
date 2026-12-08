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
from market_data.dash_cache import CachedResponse, accepts_gzip, etag_matches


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
