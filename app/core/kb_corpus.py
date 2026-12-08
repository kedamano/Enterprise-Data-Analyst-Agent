"""企业数据分析知识库的兼容入口。

文件库、知识库和离线灌库脚本统一从 :mod:`app.core.enterprise_assets`
读取同一份企业资产，避免两套语料随版本演进逐渐漂移。
"""
from __future__ import annotations

from .enterprise_assets import (
    DEFAULT_KB_DESC,
    DEFAULT_KB_NAME,
    knowledge_docs,
)

DOCS: list[tuple[str, str]] = knowledge_docs()
