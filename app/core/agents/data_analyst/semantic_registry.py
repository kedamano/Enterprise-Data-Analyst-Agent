"""SEMANTIC/02 语义注册表（生成前约束）—— CRUD + 参数化模板。

上游结论（GitHub Qubot 复盘）：语义层才是企业 Agent 的灵魂。顺序从
「先生成、后校验」改为「先约束、后生成」：命中语义模板的指标必须**套模板
填参数**产出 SQL，不允许自由编写该指标的 SQL；映射不上就反问澄清，不瞎猜。

与 ``caliber_registry.py`` 的分工：
- caliber_registry：口径**参照**（「应该是什么口径」，只做比对，不约束 SQL）；
- 本注册表：**生成约束**（指标唯一名 + 审核过的 SQL 模板 + 允许维度 + 参数定义）。

存储与纪律
- 后端：``data/semantic_registry.json``（原子写：临时文件 + os.replace），
  与 caliber_registry 同款 ``_save``，写失败清理临时文件走 ``purge_file``。
- 读取故障绝不影响主流程（与 caliber 同款 fail-open）。
- **不做双写**：CRUD 只写这一个 JSON 文件。
"""
from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, Field

from ...safe_fs import purge_file

logger = logging.getLogger("da.semantic")

_DEFAULT_PATH = Path("data/semantic_registry.json")

# 模板占位符：{{维度}} / {{时间列}} / {{限额}} 这类明确语法，见 SemanticMetric.sql_template
_PLACEHOLDER_RE = re.compile(r"\{\{([^{}]+)\}\}")


class TemplateParameter(BaseModel):
    """模板参数定义。``allow_from`` 表示该取值来自哪张维表的哪一列
    （如 ``dim_region.region_name``），供参数校验/反查取值。"""

    name: str                           # 与 sql_template 里 {{name}} 对应
    type: Literal["string", "integer", "float", "date"] = "string"
    required: bool = True
    default: Optional[str] = None
    allow_from: str = ""                # "dim_region.region_name" 形式，空=自由取值


class SemanticMetric(BaseModel):
    """一条语义指标的**生成约束**（人工录入/审核，非 LLM 产出）。"""

    metric: str                                    # 唯一名，如 region_revenue
    display_name: str                              # 中文业务名，如「区域营收」
    description: str = ""
    sql_template: str                              # 参数化 SQLite 模板（{{...}} 占位）
    parameters: list[TemplateParameter] = Field(default_factory=list)
    allowed_dimensions: list[str] = Field(default_factory=list)  # 允许切分的列名
    synonyms: list[str] = Field(default_factory=list)            # 同义词/别名
    join_keys: list[dict[str, str]] = Field(default_factory=list)  # 表对+键
    grain: str = ""
    unit: str = ""
    period_type: str = ""
    # 治理元数据：让口径可解释、可追责、可版本化（不参与 SQL 生成）
    owner: str = ""
    version: str = "1.0"
    updated_at: str = ""


class SemanticRegistry:
    """JSON 文件后端的语义注册表（CRUD）。按 ``metric`` 主键幂等（同名覆盖）。"""

    def __init__(self, path: str | os.PathLike | None = None) -> None:
        self.path = Path(path) if path else _DEFAULT_PATH

    # -- 读 ---------------------------------------------------------------- #
    def list_all(self) -> list[SemanticMetric]:
        data = self._load()
        return [SemanticMetric(**d) for d in data]

    def get(self, metric: str) -> Optional[SemanticMetric]:
        if not metric:
            return None
        for d in self._load():
            if d.get("metric") == metric:
                return SemanticMetric(**d)
        return None

    def find_by_synonym(self, term: str) -> list[SemanticMetric]:
        """按同义词（含 display_name/metric 本身）反查指标，大小写不敏感。"""
        if not term:
            return []
        low = str(term).strip().lower()
        if not low:
            return []
        out = []
        for d in self._load():
            cands = [d.get("metric", ""), d.get("display_name", "")] + list(d.get("synonyms", []) or [])
            if any(str(c).lower() == low for c in cands if c):
                out.append(SemanticMetric(**d))
        return out

    # -- 写（对调用方抛） -------------------------------------------------- #
    def register(self, spec: SemanticMetric) -> None:
        if not spec.metric:
            raise ValueError("SemanticMetric.metric 不可为空")
        if not spec.sql_template:
            raise ValueError("SemanticMetric.sql_template 不可为空")
        if not spec.updated_at:
            spec = spec.model_copy(update={
                "updated_at": datetime.now(timezone.utc).isoformat()
            })
        data = self._load()
        data = [d for d in data if d.get("metric") != spec.metric]
        data.append(spec.model_dump())
        self._save(data)

    def remove(self, metric: str) -> None:
        data = self._load()
        data = [d for d in data if d.get("metric") != metric]
        self._save(data)

    # -- 内部 -------------------------------------------------------------- #
    def _load(self) -> list[dict]:
        if not self.path.exists():
            return []
        try:
            raw = self.path.read_text(encoding="utf-8").strip()
            if not raw:
                return []
            data = json.loads(raw)
            return data if isinstance(data, list) else []
        except (OSError, json.JSONDecodeError):
            logger.warning("语义注册表读取失败（%s），按空表降级", self.path, exc_info=True)
            return []

    def _save(self, data: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # 原子写：先写临时文件再 rename，防中途崩溃留下半截 JSON
        fd, tmp = tempfile.mkstemp(dir=str(self.path.parent),
                                   suffix=".tmp", prefix=".semantic_")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)
        except Exception:
            # 物理清理临时文件走 safe_fs（沙箱删除守卫可能抛 SystemExit，
            # 不 purge 会顶替掉真正的写入异常）
            purge_file(tmp)
            raise


_default: Optional[SemanticRegistry] = None


def _default_registry() -> SemanticRegistry:
    """全局默认实例：编排层读它做 resolve（测试用 monkeypatch 替换返回值）。"""
    global _default
    if _default is None:
        _default = SemanticRegistry()
    return _default


__all__ = ["SemanticMetric", "SemanticRegistry", "TemplateParameter",
           "_default_registry", "_DEFAULT_PATH"]