"""轻量容器守护进程。

由 docker-compose.override.yml 中的 watchdog 服务运行，通过 Docker Engine API
（Unix socket）检查目标容器：进程退出或健康检查连续失败时自动重启。

设计要点：
- 不依赖 docker CLI / requests，只用 Python 标准库，镜像用 python:3.11-slim 即可；
- 容器不存在（部署/重建中）或 Docker 暂不可用时跳过，避免误操作；
- 重启后设置冷却窗口，防止健康检查恢复慢导致反复重启；
- 需要临时停掉守护时执行 `docker exec market-data-watchdog touch /app/.watchdog-disabled`，
  恢复时执行 `docker exec market-data-watchdog rm -f /app/.watchdog-disabled`。
"""
from __future__ import annotations

import http.client
import json
import logging
import os
import socket
import time

DOCKER_SOCKET = os.getenv("DOCKER_SOCKET", "/var/run/docker.sock")
TARGETS = [x.strip() for x in os.getenv("WATCHDOG_TARGETS", "").split(",") if x.strip()]
INTERVAL = max(5, int(os.getenv("WATCHDOG_INTERVAL", "30") or 30))
FAILS = max(1, int(os.getenv("WATCHDOG_FAILS", "3") or 3))
COOLDOWN = max(30, int(os.getenv("WATCHDOG_COOLDOWN", "120") or 120))
DISABLE_FLAG = "/app/.watchdog-disabled"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [watchdog] %(levelname)s %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("watchdog")


class UnixHTTPConnection(http.client.HTTPConnection):
    """把 HTTPConnection 的请求转发到 Unix domain socket。"""

    def __init__(self, path: str, timeout: float = 5.0):
        super().__init__("docker", timeout=timeout)
        self._unix_path = path

    def connect(self) -> None:  # noqa: D102
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self._unix_path)
        self.sock = sock


def api(method: str, path: str) -> dict | None:
    """调用 Docker Engine API；404 返回 None，其他错误抛出异常。"""
    conn = UnixHTTPConnection(DOCKER_SOCKET, timeout=5.0)
    try:
        conn.request(method, path, headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        raw = resp.read()
        if resp.status == 404:
            return None
        if resp.status >= 400:
            raise RuntimeError(f"Docker API {method} {path} -> HTTP {resp.status}: {raw[:200]!r}")
        return json.loads(raw) if raw else None
    finally:
        conn.close()


def restart(name: str) -> None:
    api("POST", f"/containers/{name}/restart")
    log.warning("已自动重启容器：%s", name)


def check(name: str, consecutive: dict[str, int], last_action: dict[str, float]) -> None:
    now = time.monotonic()
    if now - last_action.get(name, 0) < COOLDOWN:
        return

    try:
        info = api("GET", f"/containers/{name}/json")
    except Exception as exc:  # noqa: BLE001 - 单次失败不影响整体流程
        log.warning("无法检查 %s（Docker API 暂不可用）：%s", name, exc)
        return
    if info is None:
        # 容器正在重建或尚未创建，交给 Compose 自己处理
        log.info("容器 %s 当前不存在，跳过", name)
        consecutive[name] = 0
        return

    state = info.get("State") or {}
    running = bool(state.get("Running"))
    health = (state.get("Health") or {}).get("Status") or "none"
    healthy = running and health in ("healthy", "none", "starting")

    if healthy:
        if consecutive.get(name, 0):
            log.info("%s 恢复正常（running=%s, health=%s）", name, running, health)
        consecutive[name] = 0
        return

    consecutive[name] = consecutive.get(name, 0) + 1
    log.warning("%s 异常：running=%s, health=%s（连续 %d/%d 次）",
                name, running, health, consecutive[name], FAILS)
    if consecutive[name] >= FAILS:
        try:
            restart(name)
        except Exception as exc:  # noqa: BLE001 - 单次失败不影响整体流程
            log.error("重启 %s 失败：%s", name, exc)
        else:
            consecutive[name] = 0
            last_action[name] = time.monotonic()


def main() -> None:
    if not TARGETS:
        log.error("未配置 WATCHDOG_TARGETS，退出")
        return
    log.info("启动：目标=%s，检查间隔=%ss，连续失败阈值=%s，重启冷却=%ss",
             ",".join(TARGETS), INTERVAL, FAILS, COOLDOWN)
    consecutive: dict[str, int] = {}
    last_action: dict[str, float] = {}

    while True:
        try:
            if os.path.exists(DISABLE_FLAG):
                log.info("检测到 .watchdog-disabled，守护暂停中")
            else:
                for name in TARGETS:
                    try:
                        check(name, consecutive, last_action)
                    except Exception as exc:  # noqa: BLE001 - 单次失败不影响整体流程
                        log.error("检查 %s 时未预期异常：%s", name, exc)
        except Exception as exc:  # noqa: BLE001 - 单次失败不影响整体流程
            log.error("主循环异常：%s", exc)
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
