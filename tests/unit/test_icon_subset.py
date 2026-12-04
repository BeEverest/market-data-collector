"""图标字体子集与前端引用的完整性校验。

背景：`static/style.css` 里定义了数千个 `.ti-xxx` 图标，但真正下发的是
`docker/subset_icons.py` 生成的字体子集（只含页面用到的几十个码点）。
一旦前端引用了 CSS 里不存在的图标名（如早期误用的 `timer`），或新增图标后
忘记重建子集，导航/卡片上的图标就会变成空白方块，且没有任何报错——只能靠
肉眼发现。这里用两条断言把它钉死。
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parents[2]
CSS = BASE / "static" / "style.css"
APP_JS_DIR = BASE / "static" / "js"          # 前端按职责拆分（00-state … 13-init）
INDEX_HTML = BASE / "static" / "index.html"
FONT_WOFF2 = BASE / "static" / "fonts" / "tabler-icons.subset.woff2"

ICON_RULE = re.compile(r'\.(ti-[a-z0-9-]+):before\{content:"\\([0-9a-fA-F]{2,6})"')
# 前端引用图标的两种写法：icon:'x' 与 class="ti ti-x"
ICON_LITERAL = re.compile(r"icon:\s*'([a-z0-9-]+)'")
TI_CLASS = re.compile(r"\bti-([a-z0-9-]+)\b")


def _frontend_js_texts() -> list[str]:
    """前端全部 js 源码文本（static/js/*.js）。"""
    return [p.read_text(encoding="utf-8", errors="ignore")
            for p in sorted(APP_JS_DIR.glob("*.js"))]


def _css_icons() -> dict[str, int]:
    text = CSS.read_text(encoding="utf-8", errors="ignore")
    icons: dict[str, int] = {}
    for name, code in ICON_RULE.findall(text):
        icons.setdefault(name[3:], int(code, 16))
    return icons


def _referenced() -> set[str]:
    names: set[str] = set()
    texts = _frontend_js_texts() + [INDEX_HTML.read_text(encoding="utf-8", errors="ignore")]
    for text in texts:
        names.update(ICON_LITERAL.findall(text))
        names.update(TI_CLASS.findall(text))
    return names


def test_referenced_icons_exist_in_css():
    """前端引用的每个图标名都必须在 CSS 里有定义，否则渲染为空白。"""
    have = _css_icons()
    missing = sorted(n for n in _referenced() if n not in have)
    assert not missing, f"以下图标在 style.css 中不存在（会显示空白）：{missing}"


def test_subset_font_covers_referenced_icons():
    """子集字体必须覆盖全部被引用图标，否则需重跑 docker/subset_icons.py。"""
    pytest.importorskip("fontTools")
    from fontTools.ttLib import TTFont

    if not FONT_WOFF2.exists():
        pytest.skip("子集字体未生成（运行 docker/subset_icons.py）")

    have = _css_icons()
    cmap = TTFont(str(FONT_WOFF2)).getBestCmap()
    missing = sorted(
        f"{name}(U+{have[name]:04X})"
        for name in _referenced()
        if name in have and have[name] not in cmap
    )
    assert not missing, (
        "子集字体缺少以下图标码点，请运行 python3 docker/subset_icons.py 重建："
        f"{missing}"
    )


def test_nav_icon_for_api_timing_is_stopwatch():
    """看板接口耗时导航项使用字体中真实存在的 stopwatch 图标。

    历史上这里误用了 Tabler v1.2.0 不存在的 `timer`，导致图标空白。
    """
    text = "\n".join(_frontend_js_texts())
    assert "{id:'mon-timing',name:'看板接口耗时',icon:'stopwatch'}" in text
    assert "icon:'timer'" not in text
