"""网络攻击防护：限流、登录防爆破、安全响应头、请求体校验、审计日志。

归属：market_data.security 包（原根目录 security.py）。

设计原则：
1. **零外部依赖**：只用标准库（threading / time / hashlib），不引入 Redis，
   契合本项目「单机 SQLite、2 核小机器」的部署形态。
2. **内存令牌桶**：每类限流一个桶，key 为 IP 或用户；桶数量有上限并定期回收，
   避免被大量伪造 IP 撑爆内存（这本身就是一种 DoS）。
3. **失败不影响主流程**：所有防护逻辑异常时一律放行或拒绝策略可配，
   绝不因限流模块自身故障导致正常请求 500。

限流维度（默认值，可在 config.json 的 security 段覆盖）：
    global   全站总量     —— 挡住整体洪泛
    ip       单 IP 并发   —— 挡住单机刷
    login    登录尝试     —— 挡住密码爆破（失败才计数，成功清零）
    heavy    重接口        —— /api/dashboard、/api/export/* 等 CPU 密集接口
"""
from __future__ import annotations

import hashlib
import ipaddress
import re
import threading
import time
import urllib.parse
from dataclasses import dataclass, field

# ---------------- 配置默认值 ----------------

DEFAULT_SECURITY = {
    "enabled": True,
    # 限流：每分钟允许次数（None/0 表示不限）
    # 阈值来自 2026-12-08 实测（2 核容器，快照命中路径，见 docs/变更说明-2026-12-08.md）：
    #   macro(7KB) 122–154 TPS，etf-broad(29KB) 130–145 TPS，bundle 7 组(140KB) 51–61 TPS；
    #   150 TPS 时 p95 已到 144ms，140 TPS 时 p95 52ms —— 拐点在 ~140 TPS。
    # global 取 6600/min（110 TPS）= 拐点的 ~78%：既不让 2 核打满（打满后 p95 翻倍），
    # 又给「快照重建占满一个核」的窗口留出余量。旧值 3000/min 只有 50 TPS，比单条
    # 最重的 bundle 饱和值（51–61 TPS）还低，正常并发一上来就误伤。
    "rate_limit": {
        "global_per_min": 6600,        # 全站总量 110 TPS（实测拐点 ~140 TPS 的 78%）
        "ip_per_min": 1200,            # 单 IP 20 TPS：正常用户一个视图 1–3 次请求，远低于此；
                                       # 团队共用出口 IP 时也不会互相误伤
        "ip_burst": 200,               # 单 IP 瞬时突发（首屏 + 连点几个视图不会触发）
        "heavy_per_min": 600,          # 重接口（/api/dashboard 等）单 IP 10 TPS
        "login_per_5min": 10,          # 登录尝试（含失败计数）
    },
    # 登录防爆破
    "login_guard": {
        "max_failures": 5,             # 连续失败次数阈值
        "lock_seconds": 900,           # 锁定时长（15 分钟）
        "window_seconds": 300,         # 计数窗口
    },
    # 请求体限制
    "max_body_bytes": 1048576,         # 1 MiB
    "max_query_len": 4096,
    "max_url_len": 2048,
    # 安全响应头
    "headers": {
        "x_content_type_options": "nosniff",
        "x_frame_options": "SAMEORIGIN",
        "referrer_policy": "same-origin",
        "permissions_policy": "geolocation=(), microphone=(), camera=()",
        # 本系统为内网单页应用，CSP 允许内联样式与同源脚本
        "content_security_policy": (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline' 'unsafe-eval'; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; "
            "font-src 'self' data:; "
            "connect-src 'self'; "
            "frame-ancestors 'self'; "
            "base-uri 'self'; "
            "form-action 'self'"
        ),
    },
    # 审计：记录鉴权失败、限流拦截、登录爆破等安全事件
    "audit": True,
    "trust_forwarded_for": False,      # 仅当确实部署在可信反代之后才置 True
    # 可信反代网段（CIDR）。解析 XFF 时从右往左跳过这些地址。
    # 默认覆盖回环与私有网段；反代不在这些范围内时（如云厂商 LB 公网段）显式补进来。
    "trusted_proxies": [],
}

# ---------------- 工具 ----------------


def merge_config(raw: dict | None) -> dict:
    """把用户配置与默认值做深合并（只覆盖显式给出的键）。"""
    base = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DEFAULT_SECURITY.items()}
    if not isinstance(raw, dict):
        return base
    for key, value in raw.items():
        current = base.get(key)
        if isinstance(value, dict) and isinstance(current, dict):
            merged = dict(current)
            merged.update(value)
            base[key] = merged
        else:
            base[key] = value
    return base


class TokenBucket:
    """线程安全的令牌桶。容量 = burst，匀速按 rate/min 补充。"""

    __slots__ = ("capacity", "rate_per_sec", "tokens", "updated", "lock", "disabled")

    def __init__(self, per_min: float, burst: float):
        # per_min <= 0 表示「不限制」：必须显式短路，否则 rate=0 会让令牌只出不进，
        # 突发额度耗尽后永久拒绝所有请求（这是一个真实踩过的坑）。
        self.disabled = float(per_min or 0) <= 0
        self.capacity = float(max(1.0, burst))
        self.rate_per_sec = float(per_min or 0) / 60.0
        self.tokens = self.capacity
        self.updated = time.monotonic()
        self.lock = threading.Lock()

    def allow(self, cost: float = 1.0) -> bool:
        if self.disabled:
            return True
        with self.lock:
            now = time.monotonic()
            self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.rate_per_sec)
            self.updated = now
            if self.tokens >= cost:
                self.tokens -= cost
                return True
            return False

    def retry_after(self) -> int:
        """建议客户端等待秒数（够补 1 个令牌）。"""
        if self.disabled or self.rate_per_sec <= 0:
            return 1
        with self.lock:
            need = max(0.0, 1.0 - self.tokens)
        return max(1, int(need / self.rate_per_sec) + 1)


class KeyedBuckets:
    """按 key（IP / 用户名）分桶，带容量上限与过期回收，防止内存被撑爆。"""

    def __init__(self, per_min: float, burst: float, max_keys: int = 20000, idle_sec: float = 600):
        self.per_min = per_min
        self.burst = burst
        self.max_keys = max_keys
        self.idle_sec = idle_sec
        self._buckets: dict[str, TokenBucket] = {}
        self._seen: dict[str, float] = {}
        self._lock = threading.Lock()
        self._last_gc = time.monotonic()

    def _gc(self, now: float) -> None:
        if now - self._last_gc < 60:
            return
        self._last_gc = now
        dead = [k for k, t in self._seen.items() if now - t > self.idle_sec]
        for k in dead:
            self._seen.pop(k, None)
            self._buckets.pop(k, None)

    def allow(self, key: str) -> tuple[bool, int]:
        if self.per_min <= 0:
            return True, 0
        now = time.monotonic()
        with self._lock:
            self._gc(now)
            bucket = self._buckets.get(key)
            if bucket is None:
                if len(self._buckets) >= self.max_keys:
                    # 超上限：淘汰最久未活跃的 1/4，而不是拒绝服务
                    victims = sorted(self._seen.items(), key=lambda x: x[1])[: max(1, self.max_keys // 4)]
                    for k, _ in victims:
                        self._seen.pop(k, None)
                        self._buckets.pop(k, None)
                bucket = TokenBucket(self.per_min, self.burst)
                self._buckets[key] = bucket
            self._seen[key] = now
        ok = bucket.allow()
        return ok, (0 if ok else bucket.retry_after())


class LoginGuard:
    """登录防爆破：窗口内失败次数超阈值即锁定该 IP + 用户名组合。"""

    def __init__(self, max_failures: int, lock_seconds: int, window_seconds: int,
                 max_keys: int = 50000):
        self.max_failures = max(1, int(max_failures))
        self.lock_seconds = float(lock_seconds)
        self.window_seconds = float(window_seconds)
        self.max_keys = max_keys
        self._state: dict[str, list[float]] = {}   # key -> 失败时间戳列表
        self._locked: dict[str, float] = {}        # key -> 解锁时间
        self._lock = threading.Lock()

    @staticmethod
    def key(ip: str, username: str) -> str:
        return hashlib.blake2b(f"{ip}|{username}".encode(), digest_size=12).hexdigest()

    def is_locked(self, key: str) -> int:
        """返回剩余锁定秒数（0 表示未锁定）。"""
        now = time.monotonic()
        with self._lock:
            until = self._locked.get(key)
            if until is None:
                return 0
            if until <= now:
                self._locked.pop(key, None)
                self._state.pop(key, None)
                return 0
            return int(until - now) + 1

    def record_failure(self, key: str) -> tuple[bool, int]:
        """记录一次失败。返回 (是否已锁定, 剩余次数或锁定秒数)。"""
        now = time.monotonic()
        with self._lock:
            if len(self._state) >= self.max_keys:
                # 清掉已过期的窗口，避免无限增长
                cutoff = now - self.window_seconds
                for k in [k for k, v in self._state.items() if not v or v[-1] < cutoff]:
                    self._state.pop(k, None)
                    self._locked.pop(k, None)
            stamps = [t for t in self._state.get(key, []) if now - t <= self.window_seconds]
            stamps.append(now)
            self._state[key] = stamps
            if len(stamps) >= self.max_failures:
                self._locked[key] = now + self.lock_seconds
                return True, int(self.lock_seconds)
            return False, self.max_failures - len(stamps)

    def reset(self, key: str) -> None:
        with self._lock:
            self._state.pop(key, None)
            self._locked.pop(key, None)

    def failure_count(self, key: str) -> int:
        now = time.monotonic()
        with self._lock:
            return len([t for t in self._state.get(key, []) if now - t <= self.window_seconds])


# ---------------- 请求校验 ----------------

# 明显的攻击载荷特征：路径穿越、SQL 注入片段、常见扫描器 UA
_SUSPICIOUS_PATTERNS = [
    re.compile(r"\.\.[/\\]"),                    # 路径穿越
    re.compile(r"(%2e%2e[/\\])", re.I),          # 编码后的穿越
    re.compile(r"<\s*script", re.I),             # XSS
    re.compile(r"\bunion\s+select\b", re.I),     # SQL 注入
    re.compile(r"\b(select|insert|update|delete)\b.*\bfrom\b", re.I),
    re.compile(r"\b(exec|execute)\s*\(", re.I),
]
_SCANNER_UA = re.compile(
    r"(sqlmap|nikto|nmap|masscan|acunetix|nessus|dirbuster|gobuster|wfuzz|"
    r"zgrab|nuclei|whatweb|wpscan|hydra)",
    re.I,
)


@dataclass
class CheckResult:
    ok: bool
    reason: str = ""
    status: int = 400


def check_request(path: str, query: str, user_agent: str, content_length: int,
                  max_body: int, max_query: int, max_url: int) -> CheckResult:
    """请求准入检查：尺寸、可疑载荷、扫描器 UA。

    注意：query 传进来时仍是 URL 编码状态（如 `%20`、`%27`），直接做正则匹配会漏掉
    `union%20select`、`%3Cscript%3E` 这类编码载荷，所以先解码再检查。
    解码失败（畸形编码）本身就可疑，直接拒绝。
    """
    if len(path) + len(query) > max_url:
        return CheckResult(False, "URL 过长", 414)
    if len(query) > max_query:
        return CheckResult(False, "查询参数过长", 414)
    if content_length > max_body:
        return CheckResult(False, "请求体过大", 413)

    try:
        decoded_path = urllib.parse.unquote(path, errors="strict")
        decoded_query = urllib.parse.unquote(query, errors="strict")
    except (UnicodeDecodeError, ValueError):
        return CheckResult(False, "请求编码非法", 400)

    # 同时检查原始串与解码串：双重编码（%252e%252e）解码一层即可暴露
    for target in (f"{path}?{query}", f"{decoded_path}?{decoded_query}"):
        for pat in _SUSPICIOUS_PATTERNS:
            if pat.search(target):
                return CheckResult(False, "请求包含可疑载荷", 400)
    if user_agent and _SCANNER_UA.search(user_agent):
        return CheckResult(False, "拒绝自动化扫描器", 403)
    return CheckResult(True)


# ---------------- 客户端 IP ----------------

# 可信反代所在的内网/回环网段：解析 XFF 时把这些地址当作「可信跳」跳过。
# 必须从右往左扫，因为**只有最右侧的几跳是本机反代追加的，最左侧完全由客户端控制**。
_DEFAULT_TRUSTED_PROXIES = (
    "127.0.0.0/8",
    "::1/128",
    "10.0.0.0/8",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "169.254.0.0/16",
    "fc00::/7",
    "fe80::/10",
)

_DEFAULT_NETS_PARSED: tuple | None = None


def _default_nets() -> tuple:
    """默认可信网段（只解析一次）。"""
    global _DEFAULT_NETS_PARSED
    if _DEFAULT_NETS_PARSED is None:
        nets = []
        for n in _DEFAULT_TRUSTED_PROXIES:
            try:
                nets.append(ipaddress.ip_network(n, strict=False))
            except ValueError:
                continue
        _DEFAULT_NETS_PARSED = tuple(nets)
    return _DEFAULT_NETS_PARSED


def _trusted_nets(cfg_extra=None) -> tuple:
    """可信代理网段 = 默认网段 ∪ 配置额外网段。

    **默认网段始终生效**：即使配置里写 `trusted_proxies: []`，也必须保留回环与私有网段。
    否则「反代就在 127.0.0.1 / 10.x 上」这一最常见部署会完全不跳过可信跳，
    从右往左取到的第一跳就是反代自己追加的伪造值——等于信任被关掉、限流被绕过。
    """
    nets = list(_default_nets())
    for item in (cfg_extra or []):
        try:
            net = ipaddress.ip_network(str(item).strip(), strict=False)
        except ValueError:
            continue
        if net not in nets:
            nets.append(net)
    return tuple(nets)


def _is_trusted(addr: str, nets: tuple) -> bool:
    try:
        ip = ipaddress.ip_address(addr.strip().strip('"[]'))
    except ValueError:
        return False
    return any(ip in n for n in nets)


def _normalize_ip(addr: str) -> str:
    """规范化并校验；非法返回空串。IPv4-mapped IPv6（::ffff:1.2.3.4）归一成 IPv4。"""
    raw = addr.strip().strip('"').strip("[]")
    if not raw:
        return ""
    # 去掉 :port（1.2.3.4:5678），但不能误伤裸 IPv6
    if raw.count(":") == 1 and "." in raw:
        raw = raw.split(":")[0]
    try:
        ip = ipaddress.ip_address(raw)
    except ValueError:
        return ""
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return str(ip)


def client_ip(headers: dict, peer: str | None, trust_forwarded: bool,
              trusted_proxies=None) -> str:
    """取客户端 IP。只有显式信任反代时才采信 X-Forwarded-For。

    默认不信任：否则攻击者只要伪造 X-Forwarded-For 就能绕过所有按 IP 的限流。

    信任开启后**必须从右往左解析**：XFF 形如 `客户端, 反代1, 反代2`，只有右侧几跳
    是自己反代追加的，最左侧那一段是客户端随手写的。取最左侧等于把限流开关交给攻击者
    ——换一个假 IP 就换一个全新令牌桶。正确做法是跳过可信代理，取第一个不可信地址。
    """
    peer_clean = _normalize_ip(peer or "") or (peer or "unknown")[:64]
    if not trust_forwarded:
        return peer_clean

    nets = _trusted_nets(trusted_proxies)
    # 关键护栏：只有「直连对端本身就是可信反代」时才解析 XFF。
    # 否则服务直接暴露公网时，攻击者自带 X-Forwarded-For 就能伪造任意客户端 IP，
    # 换一个假 IP 就换一个全新令牌桶，按 IP 的限流与登录锁定全部失效。
    if not _is_trusted(peer_clean, nets):
        return peer_clean

    xff = headers.get("x-forwarded-for") or ""
    if xff:
        parts = [p for p in (s.strip() for s in xff.split(",")) if p]
        if parts:
            # 从右往左：跳过可信反代，第一个不可信的就是真实客户端
            for hop in reversed(parts):
                addr = _normalize_ip(hop)
                if not addr:          # 畸形跳视为不可信，直接用 peer 兜底
                    return peer_clean
                if not _is_trusted(addr, nets):
                    return addr
            # 整条链都是可信内网：最常见的单级反代场景，即最左侧那一跳
            last = _normalize_ip(parts[0])
            return last or peer_clean

    real = headers.get("x-real-ip") or ""
    if real:
        addr = _normalize_ip(real)
        if addr:
            return addr
    return peer_clean


# ---------------- 审计日志 ----------------


@dataclass
class AuditEntry:
    ts: float
    event: str
    ip: str
    path: str
    detail: str = ""
    extra: dict = field(default_factory=dict)


class AuditLog:
    """内存环形审计日志 + 可选落文件。只记安全事件，不记正常请求（避免 IO 放大）。"""

    def __init__(self, capacity: int = 2000):
        self.capacity = capacity
        self._items: list[AuditEntry] = []
        self._lock = threading.Lock()
        self._counts: dict[str, int] = {}

    def add(self, event: str, ip: str, path: str, detail: str = "") -> None:
        entry = AuditEntry(time.time(), event, ip, path, detail)
        with self._lock:
            if len(self._items) >= self.capacity:
                del self._items[: self.capacity // 4]
            self._items.append(entry)
            self._counts[event] = self._counts.get(event, 0) + 1

    def recent(self, limit: int = 200, event: str | None = None) -> list[dict]:
        with self._lock:
            items = self._items if not event else [i for i in self._items if i.event == event]
            picked = list(items[-limit:])[::-1]
        return [{
            "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(i.ts)),
            "event": i.event, "ip": i.ip, "path": i.path, "detail": i.detail,
        } for i in picked]

    def counts(self) -> dict[str, int]:
        with self._lock:
            return dict(self._counts)


# ---------------- 统一门面 ----------------


class SecurityGuard:
    """把上面各组件组装成一个门面，供中间件调用。"""

    HEAVY_PREFIXES = (
        "/api/dashboard", "/api/export/", "/api/collect", "/api/derived/recompute",
        "/api/trade/recompute", "/api/dw/rebuild", "/api/import/", "/api/clean",
    )

    def __init__(self, cfg: dict | None = None):
        self.configure(cfg)

    def configure(self, cfg: dict | None) -> None:
        self.cfg = merge_config(cfg)
        rl = self.cfg["rate_limit"]
        self.enabled = bool(self.cfg.get("enabled", True))
        self.global_bucket = TokenBucket(rl["global_per_min"], max(60, rl["global_per_min"] // 10))
        self.ip_buckets = KeyedBuckets(rl["ip_per_min"], rl["ip_burst"])
        self.heavy_buckets = KeyedBuckets(rl["heavy_per_min"], max(20, rl["heavy_per_min"] // 5))
        lg = self.cfg["login_guard"]
        self.login_guard = LoginGuard(lg["max_failures"], lg["lock_seconds"], lg["window_seconds"])
        self.audit = AuditLog()

    @property
    def trust_forwarded(self) -> bool:
        return bool(self.cfg.get("trust_forwarded_for", False))

    def is_heavy(self, path: str) -> bool:
        return path.startswith(self.HEAVY_PREFIXES)

    def limit_paths(self, path: str) -> bool:
        """限流语义上只覆盖 /api/*，静态资源与首页不受限（浏览器一次加载几十个静态文件）。"""
        return path.startswith("/api/")

    def ip_of(self, headers: dict, peer: str | None) -> str:
        return client_ip(headers, peer, self.trust_forwarded,
                         self.cfg.get("trusted_proxies") or [])

    def security_headers(self) -> dict[str, str]:
        """安全响应头；HSTS 仅在 https 下有意义，这里给出但由上层决定是否加。"""
        h = self.cfg.get("headers", {}) or {}
        out = {
            "X-Content-Type-Options": h.get("x_content_type_options", "nosniff"),
            "X-Frame-Options": h.get("x_frame_options", "SAMEORIGIN"),
            "Referrer-Policy": h.get("referrer_policy", "same-origin"),
            "Permissions-Policy": h.get("permissions_policy", ""),
            "Content-Security-Policy": h.get("content_security_policy", ""),
        }
        return {k: v for k, v in out.items() if v}
