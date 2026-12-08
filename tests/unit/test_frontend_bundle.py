"""前端打包（方案 C）的一致性约束。

打包的价值只在「产物与源码同步」时才成立：产物过期会导致改了源码页面不生效，
而产物与源码顺序不一致会导致函数未定义。这里把三条硬约束固化下来：

1. 产物存在且与 `tools/build_frontend.py` 重新生成的结果逐字节一致；
2. 首页只引用 app.js，不再逐个加载 15 个业务脚本（否则请求数没减少）；
3. `JS_ORDER` 覆盖 static/js 下全部业务脚本（新增文件漏加会在这里失败）。
"""
from __future__ import annotations

from pathlib import Path

from tools import build_frontend

BASE = Path(__file__).resolve().parents[2]
INDEX_HTML = BASE / "static" / "index.html"
SRC_DIR = BASE / "static" / "js"


def test_bundle_output_is_up_to_date():
    """产物必须是当前源码的拼接结果；改了源码忘记重新打包会在这里失败。"""
    assert build_frontend.main(["--check"]) == 0


def test_index_html_only_loads_bundle():
    html = INDEX_HTML.read_text(encoding="utf-8")
    assert "/static/dist/app.js" in html
    # 逐个 script 的旧加载方式必须已移除
    for name in build_frontend.JS_ORDER:
        assert f"/static/js/{name}" not in html, f"{name} 仍被单独引用，请求数没有减少"


def test_js_order_covers_every_source_file():
    """新增脚本必须登记到 JS_ORDER，否则打包产物会缺函数。"""
    on_disk = {p.name for p in SRC_DIR.glob("*.js")}
    missing = on_disk - set(build_frontend.JS_ORDER)
    assert not missing, f"以下脚本未加入打包顺序：{sorted(missing)}"


def test_bundle_keeps_modules_in_dependency_order():
    """初始化脚本必须排在最后：它依赖前面所有函数已定义。"""
    order = list(build_frontend.JS_ORDER)
    assert order[-1] == "13-init.js"
    assert order.index("00-state.js") == 0
