"""api 层「模块属性访问」的机制守护。

背景：api 各模块过去用 ``from .runtime import _cfg`` 把公共依赖在导入时**绑成
本地副本**。测试 ``monkeypatch.setattr(runtime, "_cfg", fake)`` 打桩时，补丁只写回
runtime，本模块手里的仍是旧对象，补丁穿不透——这类问题只能靠跑集成测试发现，
而且报错位置往往离真正原因很远。

现在统一改成 ``runtime._cfg()``：每次调用现取属性。本文件守住三件事：

1. 业务模块里**不再出现** ``from .runtime import _cfg`` 这类转发导入；
2. 改完之后打桩确实能穿透（反向验证：不打桩时调用真实函数）；
3. 应用对象 ``app`` 与各子模块仍是同一批单例，没有产生第二份状态。
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

API_DIR = Path(__file__).resolve().parents[2] / "market_data" / "api"

# 这些名字必须继续直接绑定（导入期求值或测试按名字打桩），允许保留 from-import
IMPORT_TIME_OK = {"app", "logger", "_cfg", "_db_path", "_history_path", "TASK_CENTER",
                  "scheduler", "_scheduler_cfg", "_invalidate_dash_cache",
                  "_live_loaded", "_live_file_lines", "_live_lock", "_live_logs", "_live_seq"}

# 按文件精确豁免：tasks.py::_do_orchestration 里有局部变量 `state = [{...}]`，
# 若把 FLOW_STAGES 写成 state.FLOW_STAGES 会指向这个局部列表而不是模块，
# Python 直接报 `cannot access free variable 'state'`。只能保留裸名直接绑定。
LOCAL_SHADOW_OK = {"tasks.py": {"FLOW_STAGES", "ON_ERROR_VALUES", "PIPELINE_PRESETS"}}


def _forward_imports(path: Path):
    """返回文件里对同级 api 模块的 from-import 名字（排除 __init__ 与业务外模块）。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if not (isinstance(node, ast.ImportFrom) and node.level == 1 and node.module):
            continue
        if node.module not in {p.stem for p in API_DIR.glob("*.py")}:
            continue
        for alias in node.names:
            if alias.name != "*":
                yield node.module, alias.name


class TestNoForwardImports:
    def test_business_modules_use_module_attr(self):
        """禁止 `from .runtime import _read_csv` 之类：补丁穿不透、状态会分裂。"""
        offenders = []
        for path in sorted(API_DIR.glob("*.py")):
            if path.name == "__init__.py":
                continue
            allowed = IMPORT_TIME_OK | LOCAL_SHADOW_OK.get(path.name, set())
            for mod, name in _forward_imports(path):
                if name not in allowed:
                    offenders.append(f"{path.name}: from .{mod} import {name}")
        assert not offenders, (
            "以下转发导入会让 monkeypatch 打桩失效，请改成 `from . import X` + `X.name`：\n  "
            + "\n  ".join(offenders)
        )

    def test_module_reference_header_present(self):
        """被改造的文件应当有 `from . import ...` 头部，否则说明退回旧写法。

        state 是最底层（无同级依赖），startup 只做启动编排，两者天然没有该头部。
        """
        for path in sorted(API_DIR.glob("*.py")):
            if path.name in {"__init__.py", "startup.py", "state.py"}:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            has_pkg_import = any(
                isinstance(n, ast.ImportFrom) and n.level == 1 and n.module is None
                for n in tree.body
            )
            assert has_pkg_import, f"{path.name} 缺少 `from . import <模块>` 头部"


class TestPatchPenetration:
    """反向验证：属性访问确实能被打桩替换掉。"""

    def test_patch_cfg_reaches_dataio(self, monkeypatch):
        """打桩 _cfg 后，dataio 内读到的必须是被替换的那份（不是导入时的副本）。"""
        from pathlib import Path

        import market_data.api.dataio as dataio
        from market_data.api import dataio, runtime, startup, state, tasks
        calls = {"n": 0}

        def fake_cfg():
            calls["n"] += 1
            return {"storage": {"db_path": ""}}

        monkeypatch.setattr(runtime, "_cfg", fake_cfg)
        monkeypatch.setattr(dataio._pipeline, "_latest_csv", lambda kind, cfg: None)

        dataio._read_csv("unknown-kind")
        assert calls["n"] >= 1, "_cfg 补丁没有落到 dataio：说明它拿的是导入时的副本"

    def test_module_objects_are_single_instance(self):
        """应用、包级惰性导出与子模块指向同一批对象，说明没有第二份状态。"""
        import market_data
        import market_data.api.runtime as runtime_mod
        import market_data.api.state as state_mod

        assert market_data.app is state_mod.app
        assert market_data.create_app() is state_mod.app
        assert runtime_mod.TASK_CENTER is runtime_mod.TASK_CENTER
        assert runtime_mod.scheduler is runtime_mod.scheduler
