#!/usr/bin/env python3
"""按前端实际用到的图标生成 Tabler 图标字体子集。

Tabler 全量 woff2 约 800K，而页面只用到几十个图标。此脚本：
1. 从 style.css 解析 `.ti-xxx:before{content:"\\fxxx"}` 得到图标名 -> 码点映射；
2. 从 app.js / index.html 中收集所有字符串字面量当作候选图标名
   （覆盖 icon:'x'、statCard('x')、模板里三元表达式等动态写法）；
3. 求交集后用 pyftsubset 生成子集 woff2。

用法：python3 docker/subset_icons.py [--check]
  --check 只打印统计，不写文件。
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
CSS = BASE / "static" / "style.css"
FONT_DIR = BASE / "static" / "fonts"
FULL = BASE / "docker" / "tabler-icons.full.css"
SRC_WOFF2 = FONT_DIR / "tabler-icons.woff2"
SRC_WOFF = FONT_DIR / "tabler-icons.woff"
OUT_WOFF2 = FONT_DIR / "tabler-icons.subset.woff2"
OUT_WOFF = FONT_DIR / "tabler-icons.subset.woff"

ICON_RULE = re.compile(r'\.(ti-[a-z0-9-]+):before\{content:"\\([0-9a-fA-F]{2,6})"')
# 字符串字面量（单引号 / 双引号 / 反引号内的简单片段）
LITERAL = re.compile(r"""['"`]([A-Za-z0-9_-]{2,40})['"`]""")
TI_CLASS = re.compile(r"\bti-([a-z0-9-]+)\b")
VER_RULE = re.compile(r"(tabler-icons\.subset\.woff2?\?v=)subset(\d+)")


def bump_css_version() -> int:
    """递增 @font-face 上的 `?v=subsetN`，强制浏览器重新下载字体。

    子集字形一变，旧缓存里的字体就缺字形，表现为「类名对、content 有值，
    但图标是空白」——不报错、不 404，最难排查。所以只要重写了字体文件，
    必须同时换版本号。
    """
    css = CSS.read_text(encoding="utf-8")
    m = VER_RULE.search(css)
    new_ver = (int(m.group(2)) + 1) if m else 1
    css = VER_RULE.sub(rf"\g<1>subset{new_ver}", css)
    CSS.write_text(css, encoding="utf-8")
    return new_ver



def parse_css_icons() -> dict[str, int]:
    """图标名 -> 码点。优先读全量源文件：style.css 已按用量裁剪，不含未用图标。"""
    source = FULL if FULL.exists() else CSS
    text = source.read_text(encoding="utf-8", errors="ignore")
    icons: dict[str, int] = {}
    for name, code in ICON_RULE.findall(text):
        icons.setdefault(name, int(code, 16))
    return icons


def collect_candidates() -> set[str]:
    names: set[str] = set()
    # 前端按职责拆分为 static/js/*.js，逐个收集，外加 index.html。
    srcs: list[Path] = sorted((BASE / "static" / "js").glob("*.js"))
    srcs.append(BASE / "static" / "index.html")
    for p in srcs:
        if not p.exists():
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        # 字面量同时按原样与加 ti- 前缀两种形式收录：CSS 侧键名为 ti-xxx。
        lits = LITERAL.findall(text)
        names.update(lits)
        names.update("ti-" + x for x in lits)
        names.update("ti-" + x for x in TI_CLASS.findall(text))
    return names


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()

    css_icons = parse_css_icons()
    if not css_icons:
        print("未能从 style.css 解析出图标映射", file=sys.stderr)
        return 1

    used = sorted(set(css_icons) & collect_candidates())
    if not used:
        print("未找到被使用的图标", file=sys.stderr)
        return 1

    codes = sorted({css_icons[n] for n in used})
    print(f"字体中共 {len(css_icons)} 个图标，页面用到 {len(used)} 个")
    print("保留：" + " ".join(n[3:] for n in used))

    if args.check:
        return 0

    unicodes = ",".join(f"U+{c:04X}" for c in codes)
    for src, out in ((SRC_WOFF2, OUT_WOFF2), (SRC_WOFF, OUT_WOFF)):
        if not src.exists():
            continue
        cmd = [
            sys.executable, "-m", "fontTools.subset", str(src),
            f"--unicodes={unicodes}",
            "--layout-features=*",
            "--no-hinting",
            "--desubroutinize",
            f"--output-file={out}",
            "--flavor=woff2" if out.suffix == ".woff2" else "--flavor=woff",
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            print(res.stdout + res.stderr, file=sys.stderr)
            return 1
        print(f"{src.name} {src.stat().st_size // 1024}K -> {out.name} {out.stat().st_size // 1024}K")

    ver = bump_css_version()
    print(f"CSS 字体版本 -> subset{ver}（浏览器将重新拉取字体）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
