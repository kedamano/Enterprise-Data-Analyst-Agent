"""``data_prep`` tool – 数据准备与预处理（DeepAnalyze 数据科学全流程借鉴）。

DeepAnalyze 把"自主数据科学"作为核心：拿到数据后不是直接跑模型，而是先做
数据准备（缺失值、去重、类型推断、标准化、采样）。本项目此前只有 SQL 取数与
Python 分析，缺一个**可被模型直接调度**的预处理步骤。

本工具用声明式注册表（TOOLREG/01）注册，受 ``DATA_PREP_ENABLED`` 开关门禁：
默认关时只声明契约、不进运行期 REGISTRY，现网行为不变。

设计约束：
- **纯函数、无副作用**：只做 pandas 内存变换，不写库、不落盘，返回结构化摘要。
- **有界输入**：``max_rows`` 默认 5000，超出的行在**采样后**才处理，防大表拖死。
- **幂等安全**：重复调用同一 params 产出同一结果（无随机种子时用固定 seed=42）。
- **不引入新依赖**：只依赖 pandas / numpy（项目核心依赖已有）。
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

def _coerce_df(data: Any) -> pd.DataFrame | None:
    """把常见数据形态（list[dict] / dict[str,list] / DataFrame）转成 DataFrame。"""
    if data is None:
        return None
    if isinstance(data, pd.DataFrame):
        return data.copy()
    if isinstance(data, list) and data and all(isinstance(x, dict) for x in data):
        return pd.DataFrame(data)
    if isinstance(data, dict):
        return pd.DataFrame(data)
    return None


def _numeric_columns(df: pd.DataFrame) -> list[str]:
    return [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])]


def _categorical_columns(df: pd.DataFrame) -> list[str]:
    return [c for c in df.columns if not pd.api.types.is_numeric_dtype(df[c])]


def _fill_missing(df: pd.DataFrame, strategy: str = "median") -> pd.DataFrame:
    """按策略填充缺失值：median / mean / mode / drop / zero。"""
    out = df.copy()
    if strategy == "drop":
        return out.dropna()
    for col in out.columns:
        if out[col].isna().sum() == 0:
            continue
        if strategy == "zero":
            out[col] = out[col].fillna(0)
        elif strategy in ("median", "mean") and pd.api.types.is_numeric_dtype(out[col]):
            val = out[col].median() if strategy == "median" else out[col].mean()
            out[col] = out[col].fillna(val)
        elif strategy == "mode":
            try:
                mode = out[col].mode(dropna=True)
                out[col] = out[col].fillna(mode.iloc[0] if len(mode) else None)
            except Exception:
                out[col] = out[col].fillna("")
        else:
            out[col] = out[col].fillna("")
    return out


def _drop_duplicates(df: pd.DataFrame, subset: list[str] | None = None) -> pd.DataFrame:
    subset = subset or list(df.columns)
    return df.drop_duplicates(subset=subset, keep="first")


def _infer_types(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for col in out.columns:
        if out[col].dtype == object:
            try:
                out[col] = pd.to_numeric(out[col], errors="ignore")
            except Exception:
                pass
            if out[col].dtype == object:
                try:
                    out[col] = pd.to_datetime(out[col], errors="ignore")
                except Exception:
                    pass
    return out


def _normalize(df: pd.DataFrame, method: str = "minmax") -> pd.DataFrame:
    out = df.copy()
    cols = _numeric_columns(out)
    for col in cols:
        if method == "zscore":
            mu = out[col].mean()
            sd = out[col].std(ddof=0)
            if sd and not np.isnan(sd):
                out[col] = (out[col] - mu) / sd
        else:  # minmax
            lo, hi = out[col].min(), out[col].max()
            if hi != lo and not np.isnan(hi - lo):
                out[col] = (out[col] - lo) / (hi - lo)
    return out


def _sample(df: pd.DataFrame, n: int, seed: int = 42) -> pd.DataFrame:
    if len(df) <= n:
        return df
    return df.sample(n=n, random_state=seed)


def _summary(df: pd.DataFrame) -> dict[str, Any]:
    total = int(len(df))
    return {
        "rows": total,
        "columns": int(len(df.columns)),
        "missing_cells": int(df.isna().sum().sum()),
        "missing_by_column": {
            str(c): int(n) for c, n in df.isna().sum().items() if int(n) > 0
        },
        "duplicate_rows": int(df.duplicated().sum()),
        "numeric_columns": _numeric_columns(df),
        "categorical_columns": _categorical_columns(df),
        "sample_rows": df.head(20).to_dict(orient="records"),
    }


def run(params: dict[str, Any]) -> dict[str, Any]:
    """执行数据准备流水线，返回结构化摘要（不写库、不落盘）。"""
    df = _coerce_df(params.get("data"))
    if df is None or df.empty:
        return {"ok": False, "error": "data 必须是非空的行列表或列字典"}

    max_rows = max(1, int(params.get("max_rows") or 5000))
    if len(df) > max_rows:
        df = _sample(df, max_rows, seed=42)

    ops = params.get("operations") or []
    fill_strategy = params.get("fill_strategy") or "median"
    normalize_method = params.get("normalize_method") or "minmax"
    dedup_subset = params.get("dedup_subset")
    sample_size = max(1, int(params.get("sample_size") or 1000))

    before = _summary(df)
    for op in ops:
        if op == "fill_missing":
            df = _fill_missing(df, fill_strategy)
        elif op == "drop_duplicates":
            df = _drop_duplicates(df, dedup_subset)
        elif op == "infer_types":
            df = _infer_types(df)
        elif op == "normalize":
            df = _normalize(df, normalize_method)
        elif op == "sample":
            df = _sample(df, sample_size, seed=42)
        else:
            return {"ok": False, "error": f"未知操作: {op}"}

    after = _summary(df)
    return {
        "ok": True,
        "before": before,
        "after": after,
        "operations": list(ops),
        "result": df.head(100).to_dict(orient="records"),
    }


def register() -> None:
    """声明式注册（由 tools/__init__.py 在所有模块加载完成后调用）。

    延迟构造 spec + 延迟 import harness，避免 data_prep 模块级依赖工具注册表
    造成循环 import（harness.tool_registry → tools 包 → data_prep_tool → harness）。
    """
    from ..harness.tool_registry import register_tool
    from ..harness.tool_registry import _BINDINGS, _bind_handler

    # 幂等：绑定表里已有 data_prep 就跳过；被清空后重新注册（sync_bindings_into 自愈路径）
    if "data_prep" in _BINDINGS:
        return
    from .specs import ToolPermission, ToolSpec
    spec = ToolSpec(
        name="data_prep",
        description=("Data preparation & preprocessing: fill missing values, deduplicate, "
                     "infer types, normalize numeric columns, and sample large frames."),
        permission=ToolPermission.COMPUTE,
        timeout_s=30,
        data_scope="sandbox:in-memory-frame",
        rate_limit_per_min=20,
        input_schema={
            "type": "object",
            "properties": {
                "data": {"type": "array", "items": {"type": "object"},
                         "description": "输入数据行（list[dict] 或 dict[str,list]）"},
                "operations": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "按序执行：fill_missing / drop_duplicates / infer_types / normalize / sample",
                },
                "fill_strategy": {"type": "string", "default": "median",
                                  "enum": ["median", "mean", "mode", "drop", "zero"]},
                "normalize_method": {"type": "string", "default": "minmax",
                                     "enum": ["minmax", "zscore"]},
                "dedup_subset": {"type": "array", "items": {"type": "string"}},
                "max_rows": {"type": "integer", "default": 5000},
                "sample_size": {"type": "integer", "default": 1000},
            },
            "required": ["data"],
        },
    )
    from ..tools.specs import TOOL_SPECS

    if "data_prep" in TOOL_SPECS:
        # spec 已在权威表但绑定丢失（自愈路径）：直接重建绑定，绕过重名检查
        _bind_handler("data_prep", run)
        try:
            setattr(run, "tool_spec", spec)
        except Exception:
            pass
    else:
        register_tool(spec, handler=run)
