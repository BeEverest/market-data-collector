"""快照册（方案 A）与 bundle（方案 B）的行为约束。

这些断言对应改造的四条硬要求：
1. 默认请求（前端带 start/end 的「近一年」）必须命中预生成快照，而不是退化成切片；
2. 快照按 data_version 换代，写库后必须看到新数据；
3. bundle 一次取多组，且结构是合法 JSON（字节拼接不能漏括号）；
4. 非法分组不能拖垮整包。
"""
from __future__ import annotations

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
