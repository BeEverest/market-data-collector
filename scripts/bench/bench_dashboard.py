#!/usr/bin/env python3
"""看板接口压测脚本（自研，无外部依赖，仅用标准库）。

设计要点：
- 用固定数量的线程模拟并发用户，每线程 keep-alive 复用连接（贴近真实浏览器行为）；
- 统计 TPS / P50 / P90 / P95 / P99 / 平均延迟 / 错误率 / 响应体积；
- 支持预热与多档并发扫描，便于找出容量拐点。

用法：
  python3 scripts/bench/bench_dashboard.py --url http://127.0.0.1:3001/api/dashboard \\
      --concurrency 16 --duration 20
  python3 scripts/bench/bench_dashboard.py --sweep 1,2,4,8,16,32 --duration 15
"""
from __future__ import annotations

import argparse
import http.client
import statistics
import sys
import threading
import time
from urllib.parse import urlsplit


class Bench:
    def __init__(self, url: str, timeout: float = 10.0, headers: dict | None = None):
        parts = urlsplit(url)
        self.host = parts.hostname or "127.0.0.1"
        self.port = parts.port or (443 if parts.scheme == "https" else 80)
        self.https = parts.scheme == "https"
        self.path = parts.path + (("?" + parts.query) if parts.query else "")
        self.timeout = timeout
        # 额外请求头（如 Authorization / Cookie），压测真实鉴权后的路径
        self.headers = {"Accept-Encoding": "gzip"}
        if headers:
            self.headers.update(headers)

    def _conn(self) -> http.client.HTTPConnection:
        cls = http.client.HTTPSConnection if self.https else http.client.HTTPConnection
        return cls(self.host, self.port, timeout=self.timeout)

    def one(self, conn=None):
        """发一次请求，返回 (耗时秒, 状态码, 响应字节数)。"""
        own = conn is None
        c = conn or self._conn()
        try:
            t0 = time.perf_counter()
            c.request("GET", self.path, headers=self.headers)
            resp = c.getresponse()
            body = resp.read()
            dt = time.perf_counter() - t0
            return dt, resp.status, len(body)
        finally:
            if own:
                c.close()


def run(url: str, concurrency: int, duration: float, warmup: float = 3.0,
        headers: dict | None = None) -> dict:
    bench = Bench(url, headers=headers)
    # 预热：避免把首次建连、首屏实算计入统计
    warm_conn = bench._conn()
    for _ in range(3):
        bench.one(warm_conn)
    warm_conn.close()

    lat: list[float] = []
    errors = 0
    bytes_total = 0
    lock = threading.Lock()
    stop_at = time.perf_counter() + duration
    start_at = time.perf_counter()

    def worker():
        nonlocal errors, bytes_total
        local_lat: list[float] = []
        local_err = 0
        local_bytes = 0
        try:
            conn = bench._conn()
        except Exception:  # noqa: BLE001 - 单次失败不影响整体流程
            with lock:
                errors += 1
            return
        while time.perf_counter() < stop_at:
            try:
                dt, status, n = bench.one(conn)
                local_lat.append(dt)
                local_bytes += n
                if status >= 400:
                    local_err += 1
            except Exception:  # noqa: BLE001 - 单次失败不影响整体流程
                local_err += 1
                try:
                    conn.close()
                except Exception:  # noqa: BLE001 - 单次失败不影响整体流程
                    pass
                try:
                    conn = bench._conn()
                except Exception:  # noqa: BLE001 - 单次失败不影响整体流程
                    break
        try:
            conn.close()
        except Exception:  # noqa: BLE001 - 单次失败不影响整体流程
            pass
        with lock:
            lat.extend(local_lat)
            errors += local_err
            bytes_total += local_bytes

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(concurrency)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    elapsed = time.perf_counter() - start_at

    if not lat:
        return {"concurrency": concurrency, "tps": 0, "errors": errors, "n": 0}

    lat_sorted = sorted(lat)
    def pct(p: float) -> float:
        idx = min(len(lat_sorted) - 1, int(round(p / 100 * (len(lat_sorted) - 1))))
        return lat_sorted[idx] * 1000

    return {
        "concurrency": concurrency,
        "n": len(lat),
        "tps": len(lat) / elapsed,
        "avg_ms": statistics.fmean(lat) * 1000,
        "p50_ms": pct(50),
        "p90_ms": pct(90),
        "p95_ms": pct(95),
        "p99_ms": pct(99),
        "max_ms": lat_sorted[-1] * 1000,
        "err_rate": errors / max(1, len(lat) + errors) * 100,
        "avg_kb": bytes_total / max(1, len(lat)) / 1024,
    }


def _login(url: str, username: str = "admin", password: str = "admin123") -> str:
    """从目标服务取一个会话令牌，用于压测鉴权后的真实路径。"""
    import json as _json
    parts = urlsplit(url)
    host = parts.hostname or "127.0.0.1"
    port = parts.port or (443 if parts.scheme == "https" else 80)
    cls = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    c = cls(host, port, timeout=10)
    try:
        body = _json.dumps({"username": username, "password": password})
        c.request("POST", "/api/auth/login", body=body,
                  headers={"Content-Type": "application/json"})
        resp = c.getresponse()
        data = _json.loads(resp.read() or b"{}")
        return str(data.get("token") or "")
    except Exception:  # noqa: BLE001 - 单次失败不影响整体流程
        return ""
    finally:
        c.close()


def fmt(r: dict) -> str:
    return (f"并发 {r['concurrency']:>3}  TPS {r['tps']:>8.1f}  "
            f"P50 {r['p50_ms']:>7.1f}ms  P95 {r['p95_ms']:>7.1f}ms  "
            f"P99 {r['p99_ms']:>7.1f}ms  错误 {r['err_rate']:>5.2f}%  "
            f"{r['avg_kb']:>6.1f}KB/次")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:3000/api/dashboard")
    ap.add_argument("--concurrency", type=int, default=16)
    ap.add_argument("--duration", type=float, default=15.0)
    ap.add_argument("--sweep", default="", help="逗号分隔的并发档位，扫描找拐点")
    ap.add_argument("--json", action="store_true", help="输出 JSON 便于比对")
    ap.add_argument("--token", default="", help="Bearer 令牌（鉴权开启时需要）")
    ap.add_argument("--login", action="store_true",
                    help="自动用 admin/admin123 登录取令牌")
    args = ap.parse_args()

    headers: dict[str, str] = {}
    token = args.token
    if args.login and not token:
        token = _login(args.url)
        if not token:
            print("登录失败：无法取得令牌，压测结果无意义（鉴权会全部拦下）。"
                  "请确认账号密码、或该 IP 是否已被登录锁定。", file=sys.stderr)
            return 2
    if token:
        headers["Authorization"] = "Bearer " + token

    levels = ([int(x) for x in args.sweep.split(",") if x.strip()]
              if args.sweep else [args.concurrency])
    results = []
    print(f"目标 {args.url}  每档 {args.duration:.0f}s")
    print("-" * 96)
    for lv in levels:
        r = run(args.url, lv, args.duration, headers=headers)
        results.append(r)
        print(fmt(r))
    print("-" * 96)

    if args.json:
        import json as _json
        print(_json.dumps(results, ensure_ascii=False, indent=2))

    # 达标判定：取最高档的 TPS 与 P95
    best = max(results, key=lambda x: x["tps"])
    print(f"峰值 TPS {best['tps']:.1f}（并发 {best['concurrency']}），"
          f"P95 {best['p95_ms']:.1f}ms，错误率 {best['err_rate']:.2f}%")
    return 0 if best["err_rate"] < 1 else 1


if __name__ == "__main__":
    raise SystemExit(main())
