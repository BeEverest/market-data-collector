"""快照册（方案 A）与 bundle（方案 B）的行为约束。

这些断言对应改造的四条硬要求：
1. 默认请求（前端带 start/end 的「近一年」）必须命中预生成快照，而不是退化成切片；
2. 快照按 data_version 换代，写库后必须看到新数据；
3. bundle 一次取多组，且结构是合法 JSON（字节拼接不能漏括号）；
4. 非法分组不能拖垮整包。
"""
from __future__ import annotations

import pytest

from market_data import dash_snapshot


def test_pick_window_normalises_quick_range():
    """前端「近一年」= 去年同日 ~ 最后交易日，必须归一成 window=12。"""
    assert dash_snapshot.pick_window(12, "2025-12-07", "2026-12-07", "2026-12-08") == (12, "", "")
    assert dash_snapshot.pick_window(36, "2023-12-07", "2026-12-07", "2026-12-08") == (36, "", "")


def test_pick_window_keeps_custom_range():
    """用户手选的短区间不能被当成整月窗口，否则会多出窗口外的数据。"""
    assert dash_snapshot.pick_window(12, "2026-09-01", "2026-10-31", "2026-12-08") == (
        0, "2026-09-01", "2026-10-31")


def test_slice_payload_filters_series_and_index():
    payload = {
        "charts": [{
            "id": "c1",
            "series": [{"name": "s", "data": [["2026-09-30", 1], ["2026-10-31", 2], ["2026-11-30", 3]]}],
            "index_data": [["2026-09-30", 10], ["2026-12-01", 11]],
        }],
    }
    out = dash_snapshot.slice_payload(payload, "2026-10-01", "2026-10-31")
    assert [p[0] for p in out["charts"][0]["series"][0]["data"]] == ["2026-10-31"]
    assert out["charts"][0]["index_data"] == []
    # 原 payload 不被修改
    assert len(payload["charts"][0]["series"][0]["data"]) == 3


def test_slice_payload_recomputes_valuation_stats():
    """估值图切片后必须按裁剪出的区间样本重算 stats。

    快照按全量历史构建，slice_payload 只裁曲线点；原来 stats 原样保留，
    导致切换时间区间（快捷/自定义）后 KPI 永远停在全历史值。
    """
    payload = {"charts": [{
        "id": "val_hs300_fed", "layout": "valuation_stats",
        "metric_label": "风险溢价率",
        "series": [
            {"name": "风险溢价率", "y_axis_index": 0,
             "data": [["2026-09-30", 4.0], ["2026-10-31", 5.0],
                      ["2026-11-30", 6.0], ["2026-12-01", 8.0]]},
            {"name": "沪深300", "y_axis_index": 1,
             "data": [["2026-09-30", 3900.0], ["2026-10-31", 3950.0],
                      ["2026-11-30", 4000.0], ["2026-12-01", 4100.0]]},
        ],
        "stats": {"date": "2026-12-01", "n": 4, "value": 8.0, "mean": 5.75,
                  "p20": 4.8, "p50": 6.0, "p80": 7.2, "cur_pct": 87.5},
    }]}

    # 裁剪到最后 2 天 [6, 8]：均值 7、线性分位 6.2/6.4/7/7.6/7.8、当前百分位 (1+0.5×1)/2×100=75
    out = dash_snapshot.slice_payload(payload, "2026-11-01", "2026-12-31")
    chart = out["charts"][0]
    assert chart["series"][0]["data"] == [["2026-11-30", 6.0], ["2026-12-01", 8.0]]
    st = chart["stats"]
    assert st["date"] == "2026-12-01"
    assert st["n"] == 2 and st["value"] == 8.0
    assert st["mean"] == 7.0
    assert st["p10"] == 6.2 and st["p20"] == 6.4 and st["p50"] == 7.0
    assert st["p80"] == 7.6 and st["p90"] == 7.8
    assert st["cur_pct"] == 75.0
    ir = st["index_return"]
    assert ir["pct"] == pytest.approx(2.5)
    assert ir["high"] == {"date": "2026-12-01", "value": 4100.0}
    assert ir["low"] == {"date": "2026-11-30", "value": 4000.0}
    # 原 payload 不被修改
    assert payload["charts"][0]["stats"]["n"] == 4

    # 裁剪后仅剩 1 天：分位全等、当前百分位 50%
    one = dash_snapshot.slice_payload(payload, "2026-12-01", "2026-12-31")
    st1 = one["charts"][0]["stats"]
    assert st1["n"] == 1 and st1["mean"] == 8.0
    assert (st1["p10"] == 8.0 and st1["p20"] == 8.0 and st1["p50"] == 8.0
            and st1["p80"] == 8.0 and st1["p90"] == 8.0)
    assert st1["cur_pct"] == 50.0

    # 窗口裁剪同样重算（slice_window → slice_payload）
    win = dash_snapshot.slice_window(payload, 1)
    assert win["charts"][0]["stats"]["date"] == "2026-12-01"

    # 非估值图不受影响
    other = {"charts": [{"id": "c1", "series": [{"data": [["2026-12-01", 1]]}],
                         "stats": {"n": 9}}]}
    assert dash_snapshot.slice_payload(other, "2026-12-01", "2026-12-31")["charts"][0]["stats"] == {"n": 9}


def test_slice_window_ignores_non_date_axis():
    """排名图的 x 轴是 ETF 名称，不能被当成日期参与窗口计算（曾导致 ValueError）。"""
    payload = {"charts": [{
        "id": "rank",
        "series": [{"name": "rank", "data": [["中证1000ETF华夏", 1.2]]}],
    }]}
    assert dash_snapshot.slice_window(payload, 12) is payload


class TestSnapshotBook:
    def _builder(self, version=1):
        return lambda: (version, {
            dash_snapshot.snapshot_key("macro", window=12): {"charts": [], "params": {"months": 12}},
        }, {"last_date": "2026-12-08"})

    def test_put_is_incremental_and_visible(self):
        book = dash_snapshot.SnapshotBook()
        book.put("k1", {"a": 1})
        assert book.get("k1") is not None

    def test_replace_swaps_whole_book(self):
        book = dash_snapshot.SnapshotBook()
        book.put("old", {"a": 1})
        book.replace(3, {"new": {"a": 2}}, 5, {})
        assert book.version == 3
        assert book.get("old") is None and book.get("new") is not None

    def test_stale_build_discarded_after_invalidate(self):
        """构建期间被 invalidate（换库/写操作）时，过期结果必须丢弃。

        真实故障：全量跑测试时，上一个库触发的后台构建在换库后才完成，
        把旧数据整本装回去，`etf-daily` 用例偶发读到上个库的口径。
        """
        import threading

        book = dash_snapshot.SnapshotBook()
        started, release = threading.Event(), threading.Event()

        def builder():
            started.set()
            release.wait(5)          # 卡住构建，模拟耗时构建
            return 1, {"k": {"charts": []}}, {}

        book.ensure(1, builder, background=True)
        assert started.wait(5)
        book.invalidate()             # 构建还没完成就换库
        release.set()
        for _ in range(200):          # 等后台线程收尾
            if not book.stats()["building"]:
                break
            threading.Event().wait(0.01)
        assert book.get("k") is None, "过期构建把旧快照装回去了"
        assert book.version == -1

    def test_build_after_invalidate_is_applied(self):
        """换库后新建的构建必须正常落地，不能被代数保护误杀。"""
        book = dash_snapshot.SnapshotBook()
        book.invalidate()
        book.ensure(7, lambda: (7, {"k2": {"charts": []}}, {}), background=False)
        assert book.get("k2") is not None and book.version == 7


def test_pick_window_without_last_date_still_normalises():
    """快照未构建时 `last_date` 为空，仍要把「近一年」归一成窗口。

    否则启动预热的 8 秒里每个请求都退化成现算（实测 300–1200ms/次）。
    """
    assert dash_snapshot.pick_window(12, "2025-12-07", "2026-12-07", None) == (12, "", "")
    assert dash_snapshot.pick_window(12, "2025-12-07", "2026-12-07", "") == (12, "", "")
    # 自定义区间在缺 last_date 时也不能被误判成整年窗口
    assert dash_snapshot.pick_window(12, "2026-09-01", "2026-10-31", None) == (
        0, "2026-09-01", "2026-10-31")


class TestSharedDashLoader:
    """冷启动兜底现算：同一 (库, 版本) 的读表缓存必须复用，且并发只真读一次。"""

    def test_same_db_and_version_reuses_loader(self):
        from market_data.api import dashboard as dash_api

        dash_api._LOADER_SHARED.clear()
        a = dash_api._shared_loader("/tmp/x.db", {}, 7)
        b = dash_api._shared_loader("/tmp/x.db", {}, 7)
        c = dash_api._shared_loader("/tmp/x.db", {}, 8)
        assert a is b
        assert c is not a
        # 换代后只保留当前版本，避免历史 DataFrame 常驻
        assert list(dash_api._LOADER_SHARED) == [("/tmp/x.db", 8)]

    def test_concurrent_reads_hit_underlying_source_once(self):
        import threading
        import time

        from market_data.api import dashboard as dash_api

        loader = dash_api.DashDataLoader("/tmp/x.db", {}, 1)
        calls: list[int] = []
        got: list[int] = []

        def slow_read():
            calls.append(1)
            time.sleep(0.05)
            return 42

        def worker():
            got.append(loader._get(("same",), slow_read))

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert calls == [1], f"同一 key 被重复读取 {len(calls)} 次"
        assert got == [42] * 8


def test_slice_window_daily_rolls_months_from_latest_date():
    """日频窗口以最新数据日为终点往前滚动自然月，不再对齐到月初。"""
    payload = {"charts": [{"id": "c", "series": [{"data": [
        ["2025-12-19", 1.0], ["2025-12-22", 2.0], ["2026-12-21", 3.0],
    ]}]}]}
    win = dash_snapshot.slice_window(payload, 12)
    assert [p[0] for p in win["charts"][0]["series"][0]["data"]] == [
        "2025-12-22", "2026-12-21"]
    # 自定义月数同样滚动：近半年从 2026-06-21 起
    half = dash_snapshot.slice_window({"charts": [{"id": "c", "series": [{"data": [
        ["2026-06-19", 1.0], ["2026-06-22", 2.0], ["2026-12-21", 3.0],
    ]}]}]}, 6)
    assert [p[0] for p in half["charts"][0]["series"][0]["data"]] == [
        "2026-06-22", "2026-12-21"]


def test_slice_window_monthly_series_keeps_calendar_months():
    """月频序列（YYYY-MM）没有日粒度，仍按含最新月的 N 个自然月裁剪。"""
    payload = {"charts": [{"id": "m", "series": [{"data": [
        ["2025-11", 1.0], ["2025-12", 2.0], ["2026-11", 3.0],
    ]}]}]}
    win = dash_snapshot.slice_window(payload, 12)
    assert [p[0] for p in win["charts"][0]["series"][0]["data"]] == [
        "2025-12", "2026-11"]


def test_pick_window_rolling_boundaries():
    """滚动起点匹配：±12 天内归一为窗口；月初截断的旧口径起点不再误判成整年。"""
    assert dash_snapshot.pick_window(12, "2025-12-21", "2026-12-21", "2026-12-21") == (
        12, "", "")
    assert dash_snapshot.pick_window(12, "2025-12-22", "2026-12-21", "2026-12-21") == (
        12, "", "")
    assert dash_snapshot.pick_window(12, "2025-12-01", "2026-12-21", "2026-12-21") == (
        0, "2025-12-01", "2026-12-21")
    # 前端按系统日历比数据最新日晚 1 天仍可归一（终点容差 -2 天）
    assert dash_snapshot.pick_window(12, "2025-12-22", "2026-12-22", "2026-12-21") == (
        12, "", "")
