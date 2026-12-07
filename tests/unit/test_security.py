"""网络攻击防护的单元测试：限流、防爆破、请求校验、安全头、配置合并。"""
from __future__ import annotations

import time

import pytest

from market_data.security.guard import DEFAULT_SECURITY, KeyedBuckets, LoginGuard, SecurityGuard, TokenBucket, check_request, client_ip, merge_config


class TestTokenBucket:
    def test_burst_then_deny(self):
        b = TokenBucket(60, 3)   # 每分钟 60，突发 3
        assert [b.allow() for _ in range(3)] == [True, True, True]
        assert b.allow() is False

    def test_per_min_zero_means_unlimited(self):
        """关键回归：per_min=0 必须表示不限，而不是「令牌只出不进」。"""
        b = TokenBucket(0, 10)
        assert b.disabled is True
        assert all(b.allow() for _ in range(100))

    def test_refills_over_time(self):
        b = TokenBucket(6000, 1)   # 100 次/秒
        assert b.allow() is True
        assert b.allow() is False
        time.sleep(0.03)           # 约补 3 个令牌
        assert b.allow() is True

    def test_retry_after_positive(self):
        b = TokenBucket(60, 1)
        b.allow()
        b.allow()
        assert b.retry_after() >= 1


class TestKeyedBuckets:
    def test_per_key_isolation(self):
        kb = KeyedBuckets(60, 2)
        assert kb.allow("1.1.1.1")[0] is True
        assert kb.allow("1.1.1.1")[0] is True
        assert kb.allow("1.1.1.1")[0] is False
        # 另一个 IP 不受影响
        assert kb.allow("2.2.2.2")[0] is True

    def test_unlimited_when_zero(self):
        kb = KeyedBuckets(0, 1)
        assert all(kb.allow("x")[0] for _ in range(50))

    def test_key_capacity_bounded(self):
        """大量不同 key 不能无限增长内存（自身也是一种 DoS 面）。"""
        kb = KeyedBuckets(60, 5, max_keys=10)
        for i in range(60):
            kb.allow(f"ip-{i}")
        assert len(kb._buckets) <= 10


class TestLoginGuard:
    def test_lock_after_threshold(self):
        g = LoginGuard(max_failures=3, lock_seconds=60, window_seconds=300)
        k = g.key("1.2.3.4", "admin")
        assert g.record_failure(k)[0] is False
        assert g.record_failure(k)[0] is False
        locked, info = g.record_failure(k)
        assert locked is True and info == 60
        assert g.is_locked(k) > 0

    def test_success_resets(self):
        g = LoginGuard(max_failures=3, lock_seconds=60, window_seconds=300)
        k = g.key("1.2.3.4", "admin")
        g.record_failure(k)
        g.record_failure(k)
        g.reset(k)
        assert g.failure_count(k) == 0
        assert g.is_locked(k) == 0

    def test_key_differs_by_user(self):
        g = LoginGuard(3, 60, 300)
        assert g.key("1.1.1.1", "admin") != g.key("1.1.1.1", "root")

    def test_expired_lock_released(self):
        g = LoginGuard(max_failures=1, lock_seconds=0, window_seconds=300)
        k = g.key("1.1.1.1", "u")
        g.record_failure(k)
        time.sleep(0.01)
        assert g.is_locked(k) == 0


class TestCheckRequest:
    @pytest.mark.parametrize("query,desc", [
        ("x=1%20union%20select%20password", "SQL 注入（编码）"),
        ("q=%3Cscript%3Ealert(1)%3C/script%3E", "XSS（编码）"),
        ("path=../../etc/passwd", "路径穿越"),
        ("p=%2e%2e%2fetc", "编码后路径穿越"),
    ])
    def test_blocks_payloads(self, query, desc):
        r = check_request("/api/data/macro", query, "Mozilla/5.0", 0, 1048576, 4096, 2048)
        assert r.ok is False, f"{desc} 未被拦截"
        assert r.status == 400

    @pytest.mark.parametrize("ua", ["sqlmap/1.7", "Nikto/2.1", "nmap scripting engine", "acunetix"])
    def test_blocks_scanners(self, ua):
        r = check_request("/api/health", "", ua, 0, 1048576, 4096, 2048)
        assert r.ok is False and r.status == 403

    def test_allows_normal(self):
        r = check_request("/api/data/macro", "start=2026-01-01&end=2026-12-31",
                          "Mozilla/5.0 (Macintosh)", 120, 1048576, 4096, 2048)
        assert r.ok is True

    def test_query_too_long(self):
        r = check_request("/api/x", "a" * 5000, "Mozilla", 0, 1048576, 4096, 2048)
        assert r.ok is False and r.status == 414

    def test_body_too_large(self):
        r = check_request("/api/x", "", "Mozilla", 2_000_000, 1048576, 4096, 2048)
        assert r.ok is False and r.status == 413

    def test_bad_encoding(self):
        r = check_request("/api/x", "a=%E0%A4%A", "Mozilla", 0, 1048576, 4096, 2048)
        assert r.ok is False


class TestClientIp:
    def test_ignores_xff_by_default(self):
        """默认不信任 X-Forwarded-For，否则伪造该头即可绕过全部按 IP 的限流。"""
        assert client_ip({"x-forwarded-for": "1.2.3.4"}, "10.0.0.1", False) == "10.0.0.1"

    def test_unknown_peer(self):
        assert client_ip({}, None, False) == "unknown"

    # ---- 信任反代后：必须从右往左跳过可信代理，取第一个不可信地址 ----

    def test_single_proxy_takes_leftmost_client(self):
        """单级反代：`客户端, 反代` —— 取客户端那一跳。"""
        assert client_ip({"x-forwarded-for": "1.2.3.4, 10.0.0.5"}, "10.0.0.5", True) == "1.2.3.4"

    def test_multi_proxy_chain(self):
        """两级反代：跳过右侧两个私有网段，取客户端。"""
        assert client_ip({"x-forwarded-for": "1.2.3.4, 10.0.0.5, 172.16.0.9"},
                         "172.16.0.9", True) == "1.2.3.4"

    def test_forged_xff_cannot_spoof(self):
        """**关键安全用例**：客户端自带伪造 XFF，反代在右侧追加。

        攻击者发 `X-Forwarded-For: 9.9.9.9`，nginx 用 `$proxy_add_x_forwarded_for`
        追加成 `9.9.9.9, 1.2.3.4`，再经内网反代追加一跳 `10.0.0.5`。
        最左侧 `9.9.9.9` 完全由攻击者控制；若实现取 `xff.split(",")[0]`，
        每次换一个假 IP 就拿到全新令牌桶，限流形同虚设。
        正确实现必须跳过可信跳，返回真实客户端 `1.2.3.4`。
        """
        headers = {"x-forwarded-for": "9.9.9.9, 1.2.3.4, 10.0.0.5"}
        assert client_ip(headers, "10.0.0.5", True) == "1.2.3.4"

    def test_append_mode_with_single_proxy(self):
        """单级反代 + 追加模式：`伪造, 真实` + peer 为反代。

        反代覆盖模式（proxy_set_header X-Forwarded-For $remote_addr）下
        XFF 只有真实 IP；追加模式下则是 `伪造, 真实`。两种都必须返回真实 IP。
        """
        assert client_ip({"x-forwarded-for": "9.9.9.9, 1.2.3.4"}, "127.0.0.1", True) == "1.2.3.4"

    def test_override_mode_ignores_forged(self):
        """覆盖模式：nginx 已用真实来源替换了 XFF，伪造值根本进不来。"""
        assert client_ip({"x-forwarded-for": "1.2.3.4"}, "127.0.0.1", True) == "1.2.3.4"

    def test_all_trusted_chain_falls_back_to_peer(self):
        """整条链都是内网（无客户端信息）：退化为最左可信跳，不影响可用性。"""
        assert client_ip({"x-forwarded-for": "192.168.1.7, 10.0.0.5"},
                         "10.0.0.5", True) == "192.168.1.7"

    def test_malformed_hop_falls_back_to_peer(self):
        """链中夹畸形值不可信，直接退回 peer，不能把垃圾字符串当 IP 用。"""
        assert client_ip({"x-forwarded-for": "not-an-ip, 10.0.0.5"}, "10.0.0.5", True) == "10.0.0.5"

    def test_ipv4_mapped_ipv6_normalized(self):
        assert client_ip({"x-forwarded-for": "::ffff:1.2.3.4, 10.0.0.5"},
                         "10.0.0.5", True) == "1.2.3.4"

    def test_strips_port(self):
        assert client_ip({"x-forwarded-for": "1.2.3.4:5678, 10.0.0.5"},
                         "10.0.0.5", True) == "1.2.3.4"

    def test_x_real_ip_used_when_no_xff(self):
        assert client_ip({"x-real-ip": "1.2.3.4"}, "10.0.0.5", True) == "1.2.3.4"

    def test_custom_trusted_proxies(self):
        """反代在公网段（云 LB）时，需显式配置 trusted_proxies 才会被跳过。"""
        hdr = {"x-forwarded-for": "1.2.3.4, 203.0.113.7"}
        assert client_ip(hdr, "203.0.113.7", True, []) == "203.0.113.7"
        assert client_ip(hdr, "203.0.113.7", True, ["203.0.113.0/24"]) == "1.2.3.4"

    def test_non_trusted_path_immune_to_forged_header(self):
        """关闭信任时，伪造头完全无效。"""
        assert client_ip({"x-forwarded-for": "9.9.9.9"}, "10.0.0.5", False) == "10.0.0.5"

    def test_public_direct_peer_ignores_xff_even_when_trust_on(self):
        """**直连公网 + 误开 trust_forwarded_for**：XFF 一律不采信。

        这是最常见的 XFF 绕过场景：服务直接监听公网端口，攻击者自带
        `X-Forwarded-For: 1.2.3.4` 就能换 IP。直连对端不在可信段内时必须忽略该头。
        """
        assert client_ip({"x-forwarded-for": "1.2.3.4"}, "8.8.8.8", True) == "8.8.8.8"
        # 连 X-Real-IP 也不能作为兜底被采信
        assert client_ip({"x-real-ip": "1.2.3.4"}, "8.8.8.8", True) == "8.8.8.8"


class TestMergeConfig:
    def test_defaults_when_empty(self):
        cfg = merge_config(None)
        assert cfg["enabled"] is True
        assert cfg["rate_limit"]["ip_per_min"] == DEFAULT_SECURITY["rate_limit"]["ip_per_min"]

    def test_partial_override_keeps_other_keys(self):
        cfg = merge_config({"rate_limit": {"ip_per_min": 5}})
        assert cfg["rate_limit"]["ip_per_min"] == 5
        # 未覆盖的键保留默认值
        assert cfg["rate_limit"]["global_per_min"] == DEFAULT_SECURITY["rate_limit"]["global_per_min"]
        assert cfg["login_guard"]["max_failures"] == DEFAULT_SECURITY["login_guard"]["max_failures"]


class TestSecurityGuard:
    def test_security_headers_present(self):
        g = SecurityGuard(None)
        h = g.security_headers()
        assert h["X-Content-Type-Options"] == "nosniff"
        assert h["X-Frame-Options"] == "SAMEORIGIN"
        assert "default-src" in h["Content-Security-Policy"]

    def test_heavy_path_detection(self):
        g = SecurityGuard(None)
        assert g.is_heavy("/api/dashboard") is True
        assert g.is_heavy("/api/export/full") is True
        assert g.is_heavy("/api/data/macro") is False

    def test_limit_scope_only_api(self):
        """静态资源不受限流（一次页面加载几十个文件，否则正常用户会被误伤）。"""
        g = SecurityGuard(None)
        assert g.limit_paths("/api/dashboard") is True
        assert g.limit_paths("/static/js/00-state.js") is False
        assert g.limit_paths("/") is False

    def test_audit_records_and_counts(self):
        g = SecurityGuard(None)
        g.audit.add("rate_limited", "1.1.1.1", "/api/x", "too many")
        g.audit.add("rate_limited", "1.1.1.1", "/api/y", "too many")
        g.audit.add("login_failed", "2.2.2.2", "/api/auth/login", "admin")
        assert g.audit.counts()["rate_limited"] == 2
        recent = g.audit.recent(limit=10)
        assert recent[0]["event"] == "login_failed"   # 最新的在前
        assert len(g.audit.recent(event="rate_limited")) == 2
