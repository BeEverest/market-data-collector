#!/usr/bin/env python3
"""把页面新增的 Tabler 图标合并进字体子集。

背景：项目为减小首屏体积，只打包了部分图标字形
（`static/fonts/tabler-icons.subset.woff2`，约 75 个字形）。
全量 `tabler-icons.woff2` 有 5880 个字形、体积大得多。

问题：CSS 里 `.ti-xxx` 的码位是全量表带过来的，类名一定存在，
但**子集里没有对应字形时图标渲染为空白**，宽度为 0。
这种问题不会报错、不会 404，只能靠肉眼或测宽度发现。

用法：
    # 1) 先确认要保留的全部图标（从 app.js / index.html 里扫出来）
    python3 scripts/ops/build_icon_subset.py --scan
    # 2) 合并进子集（自动从全量字体取字形）
    python3 scripts/ops/build_icon_subset.py --merge
    # 3) 校验：列出仍在用但子集里缺字形的图标
    python3 scripts/ops/build_icon_subset.py --check

脚本会同时产出 .woff2 与 .woff，并把 CSS 里的版本号参数递增，
避免浏览器继续用旧缓存。
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

try:
    from fontTools.ttLib import TTFont
    from fontTools.subset import Subsetter, Options
except ImportError:  # pragma: no cover
    sys.exit("需要 fonttools：pip install fonttools brotli")

BASE = Path(__file__).resolve().parents[2]
FONTS = BASE / "static" / "fonts"
FULL_WOFF2 = FONTS / "tabler-icons.woff2"
FULL_WOFF = FONTS / "tabler-icons.woff"
SUB_WOFF2 = FONTS / "tabler-icons.subset.woff2"
SUB_WOFF = FONTS / "tabler-icons.subset.woff"
STYLE = BASE / "static" / "style.css"
# 前端按职责拆成 static/js/*.js（app.js 已不存在），扫描源改为整个 js 目录 + index.html
SOURCES = [BASE / "static" / "index.html", *sorted((BASE / "static" / "js").glob("*.js"))]


def used_icons() -> set[str]:
    """扫描源码里实际用到的 ti-* 图标名。

    两类写法都要覆盖：
      1) 字面量：`<i class="ti ti-chart-bar">`、`'ti-xxx'`、模板串 `ti-${...}`（后者拿不到名字，忽略）
      2) 配置对象里的简写：`icon:'calendar-stats'`、`icon:'calendar-week'`
         —— 这类名字只在运行时拼进 `ti-${icon}`，源码里没有 `ti-` 前缀，
         早期版本漏掉了这种写法，导致「新增图标但子集没更新」查不出来。
    """
    pat_class = re.compile(r"\bti-([a-z0-9]+(?:-[a-z0-9]+)*)\b")
    pat_prop = re.compile(r"\bicon\s*:\s*['\"]([a-z0-9]+(?:-[a-z0-9]+)*)['\"]")
    names: set[str] = set()
    for f in SOURCES:
        if not f.exists():
            continue
        text = f.read_text(encoding="utf-8", errors="ignore")
        names.update(pat_class.findall(text))
        names.update(pat_prop.findall(text))
    return {n for n in names if n}


def css_codepoints() -> dict[str, int]:
    """从 style.css 解析 `.ti-<name>:before{content:"\\xxxx"}` 得到 名称 -> 码位。"""
    text = STYLE.read_text(encoding="utf-8", errors="ignore")
    out: dict[str, int] = {}
    for m in re.finditer(r'\.ti-([a-z0-9-]+):before\{content:"\\([0-9a-fA-F]{4,6})"\}', text):
        out[m.group(1)] = int(m.group(2), 16)
    return out


def subset_codepoints(path: Path) -> set[int]:
    return set(TTFont(str(path), fontNumber=0).getBestCmap() or {})


def do_scan() -> None:
    used = used_icons()
    print(f"源码中用到图标 {len(used)} 个")


def do_check() -> int:
    used = used_icons()
    have = subset_codepoints(SUB_WOFF2)
    cps = css_codepoints()
    missing = sorted(n for n in used if cps.get(n) and cps[n] not in have)
    unknown = sorted(n for n in used if n not in cps)
    if unknown:
        print(f"CSS 中无定义（拼写错误？）{len(unknown)} 个：")
        for n in unknown:
            print("  -", n)
    if not missing:
        print(f"✓ 全部 {len(used)} 个在用图标都在子集内")
        return 0
    print(f"✗ 子集缺少 {len(missing)} 个图标字形：")
    for n in missing:
        print(f"  - ti-{n} (U+{cps[n]:04X})")
    return 1


def do_merge() -> int:
    used = used_icons()
    cps = css_codepoints()
    want = {cps[n] for n in used if n in cps}
    have = subset_codepoints(SUB_WOFF2)
    need = want - have
    if not need:
        print("子集已包含全部在用图标，无需重建")
        return 0
    print(f"需要补充 {len(need)} 个字形：" + " ".join(f"U+{c:04X}" for c in sorted(need)))

    full = TTFont(str(FULL_WOFF2))
    full_cmap = set(full.getBestCmap() or {})
    absent = need - full_cmap
    if absent:
        print("全量字体里也没有这些码位（CSS 定义有误）：", " ".join(f"U+{c:04X}" for c in sorted(absent)))
    keep = sorted((want | have) - absent)

    # 从全量字体按码位裁剪出目标集合，保持字形顺序与度量不变
    sub = TTFont(str(FULL_WOFF2))
    opts = Options()
    opts.layout_features = ["*"]
    opts.name_IDs = ["*"]
    opts.notdef_outline = True
    opts.recalc_bounds = True
    subsetter = Subsetter(options=opts)
    subsetter.populate(unicodes=keep)
    subsetter.subset(sub)

    sub.flavor = "woff2"
    sub.save(str(SUB_WOFF2))
    sub.flavor = "woff"
    sub.save(str(SUB_WOFF))

    # 递增 CSS 版本参数，强制浏览器重新拉取字体
    css = STYLE.read_text(encoding="utf-8")
    m = re.search(r"tabler-icons\.subset\.woff2\?v=subset(\d+)", css)
    new_ver = (int(m.group(1)) + 1) if m else 3
    css = re.sub(r"(tabler-icons\.subset\.woff2\?v=)subset\d+", rf"\g<1>subset{new_ver}", css)
    css = re.sub(r"(tabler-icons\.subset\.woff\?v=)subset\d+", rf"\g<1>subset{new_ver}", css)
    STYLE.write_text(css, encoding="utf-8")

    print(f"已写入子集：{len(keep)} 个字形，CSS 版本 -> subset{new_ver}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Tabler 图标子集维护工具")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--scan", action="store_true", help="统计源码中用到的图标数量")
    g.add_argument("--check", action="store_true", help="校验在用图标是否都在子集内")
    g.add_argument("--merge", action="store_true", help="把缺失字形从全量字体合并进子集")
    a = ap.parse_args()
    if a.scan:
        do_scan()
        return 0
    if a.check:
        return do_check()
    return do_merge()


if __name__ == "__main__":
    raise SystemExit(main())
