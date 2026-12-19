"""DeepAnalyze 借鉴能力契约测试：data_prep / parse_semi_structured。"""
from __future__ import annotations

import pytest

from app.config import get_settings


@pytest.fixture(autouse=True)
def _reset_settings():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_data_prep_fill_missing_mean():
    from app.core.tools.data_prep_tool import run
    res = run({
        "data": [{"a": 1, "b": 2}, {"a": None, "b": 3}],
        "operations": ["fill_missing"],
        "fill_strategy": "mean",
    })
    assert res["ok"] is True
    assert res["after"]["missing_cells"] == 0
    assert res["after"]["rows"] == 2


def test_data_prep_drop_duplicates():
    from app.core.tools.data_prep_tool import run
    res = run({
        "data": [{"a": 1}, {"a": 1}, {"a": 2}],
        "operations": ["drop_duplicates"],
    })
    assert res["ok"] is True
    assert res["after"]["rows"] == 2
    assert res["before"]["duplicate_rows"] == 1


def test_data_prep_normalize_minmax():
    from app.core.tools.data_prep_tool import run
    res = run({
        "data": [{"a": 0}, {"a": 10}],
        "operations": ["normalize"],
        "normalize_method": "minmax",
    })
    assert res["ok"] is True
    assert res["result"][0]["a"] == 0.0
    assert res["result"][1]["a"] == 1.0


def test_data_prep_unknown_op():
    from app.core.tools.data_prep_tool import run
    res = run({"data": [{"a": 1}], "operations": ["bogus"]})
    assert res["ok"] is False
    assert "未知操作" in res["error"]


def test_parse_json_list():
    from app.core.tools.parse_structured_tool import run
    res = run({"format": "json", "content": '[{"x": 1}, {"x": 2}]'})
    assert res["ok"] is True
    assert res["row_count"] == 2


def test_parse_csv():
    from app.core.tools.parse_structured_tool import run
    res = run({"format": "csv", "content": "a,b\n1,2\n3,4"})
    assert res["ok"] is True
    assert res["row_count"] == 2


def test_parse_yaml_simple():
    from app.core.tools.parse_structured_tool import run
    res = run({"format": "yaml", "content": "- a: 1\n  b: 2\n- a: 3\n  b: 4"})
    assert res["ok"] is True
    assert res["row_count"] == 2


def test_parse_invalid_format():
    from app.core.tools.parse_structured_tool import run
    res = run({"format": "bogus", "content": "x"})
    assert res["ok"] is False
