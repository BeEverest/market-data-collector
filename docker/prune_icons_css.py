#!/usr/bin/env python3
"""按前端实际用到的图标裁剪 style.css 中的图标类定义。

Tabler Icons 全量 5936 条 `.ti-xxx:before` 规则约占 CSS 240KB（gzip 后约 40KB），
而页面只用到几十个图标。此脚本以 ``docker/tabler-icons.full.css`` 为唯一源，
重新生成 style.css 里的图标段，只保留被引用的规则：

1. 从 static/js/*.js 与 index.html 收集字符串字面量（覆盖 `icon:'x'`、
   `statCard('x')`、`ti-${x}` 等动态写法）；
2. 保留命中的 `.ti-xxx` 规则，@font-face 与 `.ti` 基础样式原样保留；
3. 用生成结果替换 style.css 中 `@font-face{font-family:"tabler-icons"` 到
   `/*# sourceMappingURL=tabler-icons.min.css.map */` 之间的整段。

新增图标后重跑本脚本即可（同时需跑 subset_icons.py 重建字体子集）。
用法：python3 docker/prune_icons_css.py [--check]
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
CSS = BASE / "static" / "style.css"
FULL = BASE / "docker" / "tabler-icons.full.css"

ICON_RULE = re.compile(r'(\.ti-[a-z0-9-]+:before\{content:"\\[0-9a-fA-F]+")')
LITERAL = re.compile(r"""['"`]([A-Za-z0-9_-]{2,40})['"`]""")
TI_CLASS = re.compile(r"\bti-([a-z0-9-]+)\b")
START = '@font-face{font-family:"tabler-icons"'
END = "/*# sourceMappingURL=tabler-icons.min.css.map */"


def collect_used() -> set[str]:
    names: set[str] = set()
    srcs = sorted((BASE / "static" / "js").glob("*.js")) + [BASE / "static" / "index.html"]
    for p in srcs:
        if not p.exists():
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        lits = LITERAL.findall(text)
        names.update(lits)
        names.update("ti-" + x for x in lits)
        names.update("ti-" + x for x in TI_CLASS.findall(text))
    return names


def prune_block(block: str, used: set[str]) -> tuple[str, int, int]:
    rules = list(ICON_RULE.finditer(block))
    keep_names = {r.group(1).split(":before")[0][1:] for r in rules} & used
    out_parts: list[str] = []
    cursor = 0
    kept = 0
    for m in rules:
        name = m.group(1).split(":before")[0][1:]
        out_parts.append(block[cursor:m.start()])
        if name in keep_names:
            out_parts.append(m.group(1) + "}")
            kept += 1
        cursor = m.end()
    out_parts.append(block[cursor:])
    return "".join(out_parts), len(rules), kept


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()

    if not FULL.exists():
        print(f"缺少全量图标源：{FULL}", file=sys.stderr)
        return 1
    full = FULL.read_text(encoding="utf-8")
    used = collect_used()
    pruned, total, kept = prune_block(full, used)
    print(f"图标规则 {total} 条，保留 {kept} 条，裁掉 {total - kept} 条")

    css = CSS.read_text(encoding="utf-8")
    start = css.find(START)
    end = css.find(END, start)
    if start < 0 or end < 0:
        print("style.css 中未找到图标段边界", file=sys.stderr)
        return 1
    end += len(END)
    new_css = css[:start] + pruned + css[end:]
    if args.check:
        return 0
    CSS.write_text(new_css, encoding="utf-8")
    print(f"style.css {len(css) // 1024}K -> {len(new_css) // 1024}K")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
