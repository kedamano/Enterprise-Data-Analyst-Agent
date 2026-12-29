"""REPORT-FOLD：报告正文结论回填 findings（固定流水线与单循环共用）。

断在哪：真实 LLM 评测里 analyst 可能产出 0 条 findings，但报告正文已经有
「结论摘要 / 关键发现」等结构化结论。此时 eval 判 "0 findings"、Reflection /
验收门禁也无发现可审。这里从**已定稿报告正文**确定性抽取结论句回填，
不调 LLM、不扫正文全文（只认结论类标题），任何异常 fail-open。
"""
from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger("da.report_fold")

_CONCLUSION_HEADINGS = ("一句话结论", "核心结论", "结论摘要", "关键发现", "核心发现")
# 真实报告常写「## 一、结论摘要」「## 3. 关键发现」——带中文/阿拉伯数字序号
# 与分隔符的写法，标题前缀会被序号隔开，导致 startswith 命不中。
_LEADING_NUM_RE = re.compile(
    r"^(?:[一二三四五六七八九十]+[、.．)]|\d+[、.．)])+\s*")
# 兜底：标题里同时出现「结论/发现」与「摘要/要点/概览」，视为结论区间
_CONCLUSION_LOOSE_RE = re.compile(r"(?:结论|发现).*(?:摘要|要点|概览|一览)")


def _strip_md(text: str) -> str:
    """去掉 Markdown 强调/引用/反引号，保留正文文字。"""
    out = text.strip().lstrip(">").strip()
    for ch in ("**", "__", "`", "*"):
        out = out.replace(ch, "")
    return out.strip()


def extract_report_conclusions(body: str) -> list[str]:
    """从报告 Markdown 中确定性抽取结论句（不调 LLM）。

    - `## 一句话结论` / `## 核心结论` 等标题下的第一段非空正文；
    - `## 关键发现` 下的列表项，**含其下 `###` 子小节内的列表项**
      （r_anomaly 实测：子报告先用 `### 1. xxx（Confirmed）` 分组，
      随后才是 `-` 列表——早期实现把子标题当成区间结束，整段被跳过）。
    每条裁剪到 200 字，最多 4 条，避免把整篇报告塞进 findings。
    """
    lines = (body or "").splitlines()
    out: list[str] = []
    in_section = ""
    section_level = 0
    for raw in lines:
        line = raw.strip()
        if line.startswith("#"):
            level = len(line) - len(line.lstrip("#"))
            title = _LEADING_NUM_RE.sub("", _strip_md(line.lstrip("#")))
            hit = next((h for h in _CONCLUSION_HEADINGS if title.startswith(h)), "")
            if not hit and _CONCLUSION_LOOSE_RE.search(title):
                # 松散命中（如「结论摘要」「关键发现一览」）按「关键发现」处理，
                # 让下面的列表项被采集，纯段落则按摘要处理。
                hit = "关键发现" if "发现" in title else "结论摘要"
            if hit:
                in_section, section_level = hit, level
            elif in_section and level > section_level:
                continue  # 小节内的子标题：保持当前结论区间
            else:
                in_section = ""
            continue
        if not in_section or not line:
            continue
        is_bullet = line.startswith(("- ", "* ", "+ "))
        if line.startswith(("|", ">")):
            continue
        if is_bullet:
            if in_section in ("关键发现", "核心发现"):
                text = _strip_md(line[1:])
                # 粗体子标题（`**子任务：xxx**`）不是结论，跳过
                if text.startswith("**") and text.endswith("**"):
                    continue
                if text:
                    out.append(text[:200])
            continue
        if in_section in ("一句话结论", "核心结论", "结论摘要"):
            text = _strip_md(line)
            if text:
                out.append(text[:200])
                in_section = ""  # 只取第一段
        if len(out) >= 4:
            break
    return out[:4]


def backfill_findings_from_report(state: Any, *,
                                  metadata_key: str = "report_fold") -> bool:
    """交付前若 findings 仍为空但**报告已定稿**，从正文回填结论。

    只从正文的**结论类标题**下抽取（与 supervisor 回填共用
    :func:`extract_report_conclusions`），不扫正文全文——避免把中间过程/表格行
    当成结论。最多 4 条，confidence 标 0.5（低于结构化分析产出的发现），
    便于下游区分来源。任何异常 fail-open。
    """
    try:
        if state.analysis is not None and getattr(state.analysis, "findings", None):
            return False
        body = state.report or ""
        if not isinstance(body, str) or len(body) < 40:
            return False
        candidates = extract_report_conclusions(body)
        if not candidates:
            return False
        from .state import AnalysisResult, Finding

        existing = state.analysis if state.analysis is not None else AnalysisResult()
        for text in candidates:
            if all(text != g.finding for g in existing.findings):
                existing.findings.append(Finding(finding=text[:300], confidence=0.5))
        state.analysis = existing
        state.metadata[metadata_key] = {
            "findings": len(getattr(existing, "findings", []) or []),
            "source": "report_body",
        }
        logger.info("报告正文回填结论：%d 条发现",
                    len(getattr(existing, "findings", []) or []))
        return True
    except Exception as exc:  # noqa: BLE001 — 回填故障放行
        logger.warning("报告正文回填异常（fail-open）: %s", exc)
        state.metadata[f"{metadata_key}_error"] = str(exc)[:300]
        return False
