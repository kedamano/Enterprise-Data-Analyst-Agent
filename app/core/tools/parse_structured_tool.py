"""``parse_semi_structured`` tool – 半结构化 / 非结构化数据解析（DeepAnalyze 多源数据借鉴）。

DeepAnalyze 支持 DB / CSV / Excel / JSON / XML / YAML / TXT / MD 多源输入。
本项目此前只面向 SQL 与 CSV；模型拿到 JSON / XML / YAML / TXT / Markdown 时
没有工具能统一解析成表格。本工具补上这一层，让"任意数据源自主探索"成立。

本工具用声明式注册表（TOOLREG/01）注册，受 ``PARSE_SEMI_STRUCTURED_ENABLED``
开关门禁：默认关时只声明契约、不进运行期 REGISTRY，现网行为不变。

设计约束：
- **纯函数**：输入文本 → 结构化行；不落盘、不写库。
- **有界输出**：``max_rows`` 默认 5000，防大文本撑爆上下文。
- **无新依赖**：只用标准库 json / xml / csv + 项目已有 yaml（若可用则回退）。
"""
from __future__ import annotations

import csv
import io
import json
import re
import xml.etree.ElementTree as ET
from typing import Any


def _json_to_rows(text: str, max_rows: int) -> list[dict[str, Any]]:
    data = json.loads(text)
    if isinstance(data, list):
        rows = [r for r in data if isinstance(r, dict)]
    elif isinstance(data, dict):
        # 字典可能是单行，也可能是 {key: [values]} 列式
        if data and all(isinstance(v, list) for v in data.values()):
            rows = pd_dict_to_rows(data)
        else:
            rows = [data]
    else:
        rows = [{"value": data}]
    return rows[:max_rows]


def pd_dict_to_rows(data: dict[str, list[Any]]) -> list[dict[str, Any]]:
    max_len = max((len(v) for v in data.values()), default=0)
    return [dict(zip(data.keys(), [v[i] if i < len(v) else None
                                   for v in data.values()]))
            for i in range(max_len)]


def _xml_to_rows(text: str, max_rows: int) -> list[dict[str, Any]]:
    root = ET.fromstring(text)
    # 找最内层重复元素（叶子行）
    rows: list[dict[str, Any]] = []
    for elem in root.iter():
        if list(elem) and all(not list(child) for child in elem):
            rows.append({child.tag: (child.text or "").strip() for child in elem})
            if len(rows) >= max_rows:
                break
    if not rows:
        rows.append({root.tag: (root.text or "").strip()})
    return rows[:max_rows]


def _yaml_to_rows(text: str, max_rows: int) -> list[dict[str, Any]]:
    try:
        import yaml  # type: ignore
    except Exception:
        # 极简 YAML 子集：仅支持顶层 list of dict（常见报表结构）
        return _simple_yaml(text, max_rows)
    data = yaml.safe_load(text)
    if isinstance(data, list):
        return [r for r in data if isinstance(r, dict)][:max_rows]
    if isinstance(data, dict):
        if data and all(isinstance(v, list) for v in data.values()):
            return pd_dict_to_rows(data)[:max_rows]
        return [data]
    return [{"value": data}]


def _simple_yaml(text: str, max_rows: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    current: dict[str, Any] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        m = re.match(r"^-?\s*([^:]+):\s*(.*)$", stripped)
        if m:
            key = m.group(1).strip().strip("'\"")
            val = m.group(2).strip().strip("'\"")
            if line.lstrip().startswith("-") and current:
                rows.append(current)
                current = {}
            current[key] = val
    if current:
        rows.append(current)
    return rows[:max_rows]


def _txt_to_rows(text: str, max_rows: int) -> list[dict[str, Any]]:
    rows = []
    for line in text.splitlines()[:max_rows]:
        if line.strip():
            rows.append({"line": line.rstrip(), "line_no": len(rows) + 1})
    return rows


def _md_to_rows(text: str, max_rows: int) -> list[dict[str, Any]]:
    rows = []
    for line in text.splitlines()[:max_rows]:
        if line.strip():
            rows.append({"text": line.rstrip(), "line_no": len(rows) + 1})
    return rows


def _csv_to_rows(text: str, max_rows: int) -> list[dict[str, Any]]:
    reader = csv.DictReader(io.StringIO(text))
    return [dict(row) for row in reader][:max_rows]


def run(params: dict[str, Any]) -> dict[str, Any]:
    fmt = str(params.get("format") or "").lower()
    content = params.get("content") or ""
    if not content.strip():
        return {"ok": False, "error": "content 不能为空"}
    max_rows = max(1, int(params.get("max_rows") or 5000))
    try:
        if fmt == "json":
            rows = _json_to_rows(content, max_rows)
        elif fmt == "xml":
            rows = _xml_to_rows(content, max_rows)
        elif fmt == "yaml":
            rows = _yaml_to_rows(content, max_rows)
        elif fmt == "csv":
            rows = _csv_to_rows(content, max_rows)
        elif fmt == "txt":
            rows = _txt_to_rows(content, max_rows)
        elif fmt == "md":
            rows = _md_to_rows(content, max_rows)
        else:
            return {"ok": False, "error": f"未知格式: {fmt}"}
    except Exception as exc:
        return {"ok": False, "error": f"解析失败（{fmt}）: {exc}"}
    return {
        "ok": True,
        "format": fmt,
        "rows": rows,
        "row_count": len(rows),
    }


def register() -> None:
    """声明式注册（由 tools/__init__.py 在所有模块加载完成后调用）。

    延迟构造 spec + 延迟 import harness，避免 parse_semi_structured 模块级依赖
    工具注册表造成循环 import（harness.tool_registry → tools 包 → 本模块 → harness）。
    """
    from ..harness.tool_registry import register_tool
    from ..harness.tool_registry import _BINDINGS, _bind_handler

    # 幂等：绑定表里已有 parse_semi_structured 就跳过；被清空后重新注册
    if "parse_semi_structured" in _BINDINGS:
        return
    from .specs import ToolPermission, ToolSpec
    spec = ToolSpec(
        name="parse_semi_structured",
        description=("Parse semi-structured or unstructured text (JSON / XML / YAML / CSV / TXT / Markdown) "
                     "into tabular rows for downstream analysis."),
        permission=ToolPermission.READ_DATA,
        timeout_s=15,
        data_scope="text:in-memory",
        rate_limit_per_min=30,
        input_schema={
            "type": "object",
            "properties": {
                "format": {"type": "string", "enum": ["json", "xml", "yaml", "csv", "txt", "md"]},
                "content": {"type": "string", "description": "原始文本内容"},
                "max_rows": {"type": "integer", "default": 5000},
            },
            "required": ["format", "content"],
        },
    )
    from ..tools.specs import TOOL_SPECS

    if "parse_semi_structured" in TOOL_SPECS:
        # spec 已在权威表但绑定丢失（自愈路径）：直接重建绑定，绕过重名检查
        _bind_handler("parse_semi_structured", run)
        try:
            setattr(run, "tool_spec", spec)
        except Exception:
            pass
    else:
        register_tool(spec, handler=run)
