#!/usr/bin/env python3
"""前端打包：把 static/js/*.js 按加载顺序拼成单个 app.js。

## 为什么打包

改造前首页引 15 个业务脚本（另有 echarts 与 CSS），首访要发 16 个 JS 请求：
HTTP/1.1 只有 6 条连接，脚本虽标了 defer 仍要排队下载 + 逐个执行；
实测首访 FCP 2232ms、DCL 2356ms，其中相当一部分是这些往返与解析开销。

合并成一个文件后请求数从 16 降到 2（echarts + app），gzip 后体积不变
（压缩率更高的整块），首访少 14 次 RTT。

## 为什么不做压缩/改名

- 压缩：服务端已有 GZipMiddleware（compresslevel=6），传输体积已经最优；
  再引入 terser/esbuild 只会增加一条构建链和一份调试困难，收益 < 5%。
- 改名（app.<hash>.js）：首页由 `/` 动态注入 `?v=<mtime>`（见 api/system.py），
  内容一变 URL 必变，缓存策略已正确，不需要 hash 文件名。

## 用法

    python -m tools.build_frontend          # 生成 static/dist/app.js
    python -m tools.build_frontend --check  # 校验产物与源码一致（CI/测试用）
"""
from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
SRC_DIR = BASE / "static" / "js"
OUT_DIR = BASE / "static" / "dist"
OUT_FILE = OUT_DIR / "app.js"

# 加载顺序 = 依赖顺序：状态 → 内核 → API → UI → 业务视图 → 动作 → 初始化。
# 新增脚本必须加进这里，否则打包产物会缺函数（tests/unit/test_frontend_bundle.py 会拦住）。
JS_ORDER = (
    "00-state.js",
    "01-core.js",
    "02-api.js",
    "03-ui.js",
    "04-live.js",
    "05-tasks.js",
    "06-nav.js",
    "07-components.js",
    "08-sched.js",
    "09-views.js",
    "10-users.js",
    "11-etf.js",
    "12-breadth.js",
    "13-glance.js",
    "12-actions.js",
    "14-assets.js",
    "13-init.js",
)

_HEADER = """/*! 自动生成，请勿直接编辑 —— 源文件在 static/js/*.js，重新生成：python -m tools.build_frontend
 * 合并顺序与依赖关系见 tools/build_frontend.py 的 JS_ORDER。
 */
"""


def build() -> str:
    """按顺序拼接，返回完整内容。文件之间插入 `;` 防止上一条语句缺分号时粘连。"""
    parts: list[str] = [_HEADER]
    for name in JS_ORDER:
        path = SRC_DIR / name
        if not path.exists():
            raise FileNotFoundError(f"缺少源文件：{path}")
        body = path.read_text(encoding="utf-8")
        parts.append(f"\n/* ===== {name} ===== */\n{body.rstrip()}\n;\n")
    return "".join(parts)


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="拼接前端脚本为单个 app.js")
    ap.add_argument("--check", action="store_true", help="只校验产物是否最新")
    args = ap.parse_args(argv)

    content = build()
    if args.check:
        if not OUT_FILE.exists():
            print(f"产物不存在：{OUT_FILE}", file=sys.stderr)
            return 1
        if OUT_FILE.read_text(encoding="utf-8") != content:
            print("产物已过期，请运行：python -m tools.build_frontend", file=sys.stderr)
            return 1
        print(f"产物最新：{OUT_FILE.name} sha={digest(content)}")
        return 0

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text(content, encoding="utf-8")
    src_bytes = sum((SRC_DIR / n).stat().st_size for n in JS_ORDER)
    print(f"已生成 {OUT_FILE.relative_to(BASE)}：{len(JS_ORDER)} 个源文件 "
          f"{src_bytes / 1024:.1f}KB → {len(content.encode('utf-8')) / 1024:.1f}KB "
          f"sha={digest(content)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
