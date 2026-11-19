"""SEMANTIC/02 语义注册表（CRUD + 原子写 + 同义词查找 + 未命中）—— 生成前约束的数据底座。

Spec: docs/specs/SEMANTIC/01-business-semantics.md 的后续演进（SEMANTIC/02）
与 ``caliber_registry.py`` 完全独立：caliber 是口径参照，semantic 是生成约束
（含 SQL 模板 + 参数定义 + 允许维度 + 同义词）。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core.agents.data_analyst.semantic_registry import (
    SemanticMetric,
    SemanticRegistry,
    TemplateParameter,
)


@pytest.fixture()
def registry(tmp_path: Path) -> SemanticRegistry:
    return SemanticRegistry(path=tmp_path / "semantic_registry.json")


def _metric(metric: str = "region_revenue", **kw) -> SemanticMetric:
    base = dict(
        metric=metric,
        display_name="区域营收",
        description="按区域汇总销售收入",
        sql_template="SELECT {{维度}} AS dim, SUM(revenue) AS revenue FROM fact_sales GROUP BY {{维度}}",
        parameters=[
            TemplateParameter(name="维度", type="string", required=True, default="",
                              allow_from="dim_region.region_id"),
            TemplateParameter(name="限额", type="integer", required=False, default="20"),
        ],
        allowed_dimensions=["region_id"],
        synonyms=["区域销售额", "GMV"],
        join_keys=[{"from_table": "fact_sales", "from_col": "region_id",
                    "to_table": "dim_region", "to_col": "region_id"}],
        grain="region",
        unit="元",
        period_type="累计",
    )
    base.update(kw)
    return SemanticMetric(**base)


# --------------------------------------------------------------------------- #
# CRUD
# --------------------------------------------------------------------------- #
def test_register_then_get(registry: SemanticRegistry):
    spec = _metric()
    registry.register(spec)
    got = registry.get("region_revenue")
    assert got is not None
    assert got.display_name == "区域营收"
    assert got.allowed_dimensions == ["region_id"]
    assert got.sql_template
    assert any(m.metric == "region_revenue" for m in registry.list_all())


def test_register_same_metric_overwrites(registry: SemanticRegistry):
    registry.register(_metric(unit="元"))
    registry.register(_metric(unit="万元"))
    all_specs = registry.list_all()
    assert len([s for s in all_specs if s.metric == "region_revenue"]) == 1
    assert registry.get("region_revenue").unit == "万元"


def test_remove_then_absent(tmp_path: Path):
    reg = SemanticRegistry(path=tmp_path / "s.json")
    reg.register(_metric())
    reg.remove("region_revenue")
    assert reg.get("region_revenue") is None
    reg.remove("region_revenue")  # 不存在也不抛


def test_persists_across_instances(tmp_path: Path):
    p = tmp_path / "s.json"
    SemanticRegistry(path=p).register(_metric())
    assert p.exists()
    fresh = SemanticRegistry(path=p)
    assert fresh.get("region_revenue") is not None


def test_get_missing_returns_none(registry: SemanticRegistry):
    assert registry.get("不存在的指标") is None


def test_list_all_empty(registry: SemanticRegistry):
    assert registry.list_all() == []


def test_register_rejects_blank_metric_and_template(tmp_path: Path):
    reg = SemanticRegistry(path=tmp_path / "s.json")
    with pytest.raises(ValueError):
        reg.register(SemanticMetric(metric="", display_name="x", sql_template="SELECT 1"))
    with pytest.raises(ValueError):
        reg.register(SemanticMetric(metric="m", display_name="x", sql_template=""))


# --------------------------------------------------------------------------- #
# 原子写 / 文件契约
# --------------------------------------------------------------------------- #
def test_json_file_is_valid_json(registry: SemanticRegistry):
    registry.register(_metric("a"))
    registry.register(_metric("b", display_name="渠道订单数"))
    data = json.loads(Path(registry.path).read_text(encoding="utf-8"))
    assert isinstance(data, list)
    assert {d["metric"] for d in data} == {"a", "b"}


def test_atomic_write_leaves_no_tmp_files(tmp_path: Path):
    reg = SemanticRegistry(path=tmp_path / "s.json")
    reg.register(_metric())
    leftovers = [p.name for p in tmp_path.iterdir() if ".tmp" in p.name]
    assert leftovers == [], f"原子写不得残留临时文件：{leftovers}"


def test_corrupt_file_reads_empty(tmp_path: Path):
    p = tmp_path / "s.json"
    p.write_text("{ 这不是合法 JSON ", encoding="utf-8")
    reg = SemanticRegistry(path=p)
    assert reg.list_all() == [], "读故障必须 fail-open（按空表降级，不抛）"


# --------------------------------------------------------------------------- #
# 同义词查找 / 未命中
# --------------------------------------------------------------------------- #
def test_find_by_synonym_exact(registry: SemanticRegistry):
    registry.register(_metric())
    assert [m.metric for m in registry.find_by_synonym("GMV")] == ["region_revenue"]
    assert [m.metric for m in registry.find_by_synonym("区域销售额")] == ["region_revenue"]
    assert [m.metric for m in registry.find_by_synonym("REVENUE BY REGION 不存在")] == []


def test_find_by_synonym_empty(registry: SemanticRegistry):
    assert registry.find_by_synonym("") == []
    assert registry.find_by_synonym("   ") == []


def test_read_failure_never_breaks_callers(monkeypatch, tmp_path: Path):
    """读故障（文件被破坏）→ list 空、get None、find None，绝不抛。"""
    p = tmp_path / "s.json"
    p.write_text("bad json", encoding="utf-8")
    reg = SemanticRegistry(path=p)
    assert reg.list_all() == []
    assert reg.get("anything") is None
    assert reg.find_by_synonym("anything") == []