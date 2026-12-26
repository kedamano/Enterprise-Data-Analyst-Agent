"""Agent-loop runtime helpers: prompt assembly, context compaction, todos, skills.

The model-driven loop in ``app/core/agents/data_analyst/agent_loop.py`` is the
main analysis path.  This module keeps the loop's *harness* concerns out of the
loop body, mirroring the pieces that make Claude Code / Alma effective:

* a real analyst system prompt (methodology + loop contract + security clause)
  instead of a one-paragraph instruction;
* bounded, evidence-preserving tool history with archive-and-read-back;
* a visible todo list for long investigations;
* progressive skill loading (catalog in the prompt, body on demand);
* isolated sub-agent delegation as a loop tool.

Everything here is fail-open: a broken skill store, memory backend or archive
must never stop an analysis.  No cross-request business state is stored here.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any, Optional

from ...config import get_settings
from ..context_engineering import ArchiveStore

logger = logging.getLogger("da.harness.loop_runtime")

_ARCHIVE = ArchiveStore(base_dir="data/context_archive")

# Tool names that are loop controls rather than data tools.  They are exposed
# to the model next to the real tools but never enter ``state.tool_results``.
TODO_TOOL = "update_todo"
LOAD_SKILL_TOOL = "load_skill"
DELEGATE_TOOL = "delegate_task"
READ_ARCHIVE_TOOL = "read_archive"
LOOP_CONTROL_TOOLS = (TODO_TOOL, LOAD_SKILL_TOOL, DELEGATE_TOOL, READ_ARCHIVE_TOOL)

_TODO_STATUSES = ("pending", "in_progress", "completed")
_MAX_TODOS = 20
_MAX_TODO_CHARS = 200
_MAX_LOADED_SKILLS = 4
_MAX_SKILL_BODY_CHARS = 8000
_MAX_SUBAGENT_RESULTS = 5


# --------------------------------------------------------------------------- #
# Prompt assembly
# --------------------------------------------------------------------------- #
def _safe_prompt(name: str) -> str:
    try:
        from ..prompts import load_prompt

        return load_prompt(name)
    except Exception as exc:  # noqa: BLE001 — prompt files are optional at runtime
        logger.debug("prompt %s unavailable: %s", name, exc)
        return ""


def _security_clause() -> str:
    try:
        from ..prompts import SECURITY_CLAUSE

        return SECURITY_CLAUSE
    except Exception:
        return ""


def _render_context_summary(state: Any) -> str:
    """Compact, structured context block for the loop system prompt."""
    ctx = getattr(state, "context", None)
    lines: list[str] = []
    if ctx is not None:
        objective = str(getattr(ctx, "objective", "") or "").strip()
        if objective:
            lines.append(f"- 分析目标：{objective[:500]}")
        for label, attr in (
            ("分析对象", "analysis_object"),
            ("指标", "metrics"),
            ("维度", "dimensions"),
            ("约束", "constraints"),
            ("假设", "assumptions"),
        ):
            values = getattr(ctx, attr, None) or []
            if values:
                lines.append(f"- {label}：{'、'.join(str(v)[:120] for v in values[:8])}")
        time_range = getattr(ctx, "time_range", None)
        if time_range is not None:
            start = getattr(time_range, "start", None)
            end = getattr(time_range, "end", None)
            if start or end:
                lines.append(f"- 时间范围：{start or '?'} ~ {end or '?'}")
        comparison = getattr(ctx, "comparison", None)
        if comparison is not None:
            ctype = getattr(comparison, "type", None)
            period = getattr(comparison, "period", None)
            if ctype or period:
                lines.append(f"- 对比基线：{ctype or '?'} / {period or '?'}")

    meta = getattr(state, "metadata", None) or {}
    sem = meta.get("semantic_constraint")
    if isinstance(sem, dict) and sem.get("metric"):
        lines.append(
            f"- 语义指标约束：{sem.get('display_name') or sem.get('metric')} "
            f"（{sem.get('metric')}）；SQL 模板：{str(sem.get('sql_template') or '')[:400]}"
        )
        dims = sem.get("allowed_dimensions") or []
        if dims:
            lines.append(f"- 允许维度：{'、'.join(str(d)[:80] for d in dims[:10])}")
    skill_ids = meta.get("skill_ids") or []
    if skill_ids:
        lines.append(f"- 用户勾选技能：{', '.join(str(s) for s in skill_ids[:8])}")
    expert_ids = meta.get("expert_ids") or []
    if expert_ids:
        lines.append(f"- 启用专家：{', '.join(str(e) for e in expert_ids[:8])}")
    uploaded = meta.get("uploaded_datasets")
    if isinstance(uploaded, list) and uploaded:
        names = [str(u.get("table") or u.get("name") or "") for u in uploaded[:5] if isinstance(u, dict)]
        if names:
            lines.append(f"- 用户上传数据表：{', '.join(n for n in names if n)}")

    plan = getattr(state, "plan", None)
    steps = list(getattr(plan, "steps", None) or [])
    if steps:
        lines.append("- 当前计划：")
        for step in steps[:12]:
            lines.append(
                f"  - {getattr(step, 'id', '?')}: {getattr(step, 'objective', '')[:160]} "
                f"[{getattr(step, 'tool', '?')}]"
            )
    return "\n".join(lines)


def _render_skill_catalog() -> str:
    try:
        from ..skills import get_skill_store

        items = [s for s in get_skill_store().list(include_body=False) if s.get("enabled", True)]
    except Exception as exc:  # noqa: BLE001
        logger.debug("skill catalog unavailable: %s", exc)
        return ""
    if not items:
        return ""
    lines = ["## 可用技能（按需调用 load_skill 读取正文）"]
    for item in items[:20]:
        sid = str(item.get("id") or "")
        name = str(item.get("name") or sid)
        desc = str(item.get("description") or "").replace("\n", " ")[:180]
        lines.append(f"- `{sid}` — {name}" + (f"：{desc}" if desc else ""))
    return "\n".join(lines)


def _render_selected_skills(state: Any) -> str:
    meta = getattr(state, "metadata", None) or {}
    skill_ids = list(meta.get("skill_ids") or [])
    if not skill_ids:
        return ""
    try:
        from ..skills import render_skills

        text = render_skills(skill_ids)
    except Exception:
        text = str(meta.get("skills_text") or "")
    if not text:
        return ""
    return "## 本轮用户勾选的技能（必须遵循）\n" + text[:8000]


def _render_memory(state: Any) -> str:
    try:
        from ..memory import long_term

        hits = long_term.search(getattr(state, "user_query", "") or "", top_k=3)
    except Exception:
        return ""
    lines: list[str] = []
    for hit in hits or []:
        if not isinstance(hit, dict):
            continue
        text = str(hit.get("text") or hit.get("summary") or hit.get("content") or "").strip()
        if text:
            lines.append(f"- {text[:400]}")
    if not lines:
        return ""
    return "## 跨会话记忆（仅作背景，必须用本轮数据验证）\n" + "\n".join(lines[:3])


def _render_todos(state: Any) -> str:
    todos = (getattr(state, "metadata", None) or {}).get("agent_loop_todos") or []
    if not todos:
        return ""
    lines = ["## 当前任务清单（用 update_todo 维护）"]
    for item in todos:
        if not isinstance(item, dict):
            continue
        mark = {"completed": "x", "in_progress": "~"}.get(str(item.get("status")), " ")
        lines.append(f"- [{mark}] {str(item.get('content') or '')[:200]}")
    return "\n".join(lines)


def build_loop_system_prompt(state: Any) -> str:
    """Assemble the loop's system prompt.

    Uses the same analyst methodology as the fixed pipeline (``system.md``),
    adds loop-specific operating rules (``loop.md``), and appends only the
    dynamic context that is actually present.  Falls back to a compact prompt
    if the prompt files are unavailable.
    """
    parts: list[str] = []
    base = _safe_prompt("system")
    if base:
        parts.append(base)
        try:
            if bool(getattr(get_settings(), "persona_in_system_enabled", False)):
                persona = _safe_prompt("persona")
                if persona:
                    parts.append(persona)
        except Exception:
            pass
    loop_rules = _safe_prompt("loop")
    if loop_rules:
        parts.append(loop_rules)
    elif not base:
        parts.append(
            "你是数据分析 agent。自主决定调用哪个工具，收集真实证据后交付可溯源报告。"
            "不要编造数字；证据不足时明确披露缺口。"
        )
    security = _security_clause()
    if security:
        parts.append(security)

    try:
        skills_enabled = bool(getattr(get_settings(), "agent_loop_skills_enabled", True))
        todo_enabled = bool(getattr(get_settings(), "agent_loop_todo_enabled", True))
    except Exception:
        skills_enabled, todo_enabled = True, True
    if skills_enabled:
        catalog = _render_skill_catalog()
        if catalog:
            parts.append(catalog)
        selected = _render_selected_skills(state)
        if selected:
            parts.append(selected)
    context = _render_context_summary(state)
    if context:
        parts.append("## 本轮分析上下文\n" + context)
    if todo_enabled:
        todos = _render_todos(state)
        if todos:
            parts.append(todos)
    memory = _render_memory(state)
    if memory:
        parts.append(memory)
    return "\n\n".join(p for p in parts if p)


# --------------------------------------------------------------------------- #
# Tool history compaction
# --------------------------------------------------------------------------- #
def _json_len(value: Any) -> int:
    try:
        return len(json.dumps(value, ensure_ascii=False, default=str))
    except Exception:
        return len(str(value))


def _truncate_text(value: Any, limit: int) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    if len(text) <= limit:
        return text
    return text[:limit] + f"…[截断，原 {len(text)} 字]"


def _archive_key(state: Any, step_id: str, payload: str) -> Optional[str]:
    """Archive a large tool payload once per step; return its content-hash key."""
    if not step_id or len(payload) <= 2000:
        return None
    meta = getattr(state, "metadata", None)
    cache = meta.setdefault("context_engineering_archive", {}) if isinstance(meta, dict) else {}
    existing = cache.get(step_id)
    if isinstance(existing, str) and existing:
        return existing
    try:
        key = _ARCHIVE.save(payload)
        if isinstance(meta, dict):
            cache[step_id] = key
        return key
    except Exception as exc:  # noqa: BLE001
        logger.debug("archive save failed (ignored): %s", exc)
        return None


def _summarize_output(output: Any, *, full: bool) -> dict[str, Any]:
    if not isinstance(output, dict):
        return {"text": _truncate_text(output, 1200 if full else 300)}
    out: dict[str, Any] = {}
    rows = output.get("rows")
    if isinstance(rows, list):
        data_rows = [r for r in rows if isinstance(r, dict) and "_truncated" not in r]
        out["columns"] = output.get("columns") or (
            list(data_rows[0].keys()) if data_rows else [])
        out["row_count"] = len(data_rows)
        if data_rows:
            out["sample"] = data_rows[: (8 if full else 2)]
        if len(data_rows) > (8 if full else 2):
            out["sample_truncated"] = True
    for key in ("stdout", "stderr", "report", "content", "text", "description"):
        value = output.get(key)
        if isinstance(value, str) and value.strip():
            out[key] = _truncate_text(value, 1600 if full else 350)
    if "tables" in output and isinstance(output["tables"], list):
        tables = []
        for t in output["tables"][:20]:
            if not isinstance(t, dict):
                continue
            cols = []
            for c in (t.get("columns") or [])[:30]:
                cols.append(c.get("name") if isinstance(c, dict) else c)
            tables.append({
                "table": t.get("table"),
                "row_count": t.get("row_count"),
                "columns": cols,
            })
        out["tables"] = tables
    if "columns" in output and "columns" not in out:
        out["columns"] = output.get("columns")
    if "csv_path" in output:
        out["csv_path"] = output.get("csv_path")
    if "artifacts" in output:
        out["artifacts"] = output.get("artifacts")
    if not out:
        out["summary"] = _truncate_text(output, 1200 if full else 300)
    return out


def _summarize_input(tool_input: Any, *, full: bool) -> dict[str, Any]:
    if not isinstance(tool_input, dict):
        return {}
    out: dict[str, Any] = {}
    for key in ("sql", "query", "keyword", "table", "dataset", "source", "chart_type",
                "x", "y", "title", "path", "pattern", "image", "question"):
        value = tool_input.get(key)
        if value is not None:
            out[key] = _truncate_text(value, 800 if full else 240)
    if "code" in tool_input:
        out["code"] = _truncate_text(tool_input.get("code"), 1200 if full else 240)
    return out


def compact_tool_history(
    state: Any,
    *,
    max_chars: Optional[int] = None,
    recent: Optional[int] = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Build a bounded tool history for the next model turn.

    Recent results keep a useful sample; older results become a compact digest.
    Large payloads are archived and can be read back with ``read_archive``.
    The returned diagnostics are written to ``state.metadata`` by the caller so
    compaction is always visible, never silent.
    """
    settings = get_settings()
    if max_chars is None:
        max_chars = int(getattr(settings, "agent_loop_context_max_chars", 12000) or 12000)
    if recent is None:
        recent = int(getattr(settings, "agent_loop_recent_tool_results", 6) or 6)

    results = list(getattr(state, "tool_results", None) or [])
    total = len(results)
    items: list[dict[str, Any]] = []
    archived: list[str] = []

    for idx, tr in enumerate(results):
        try:
            step_id = str(getattr(tr, "step_id", "") or "")
            tool = str(getattr(tr, "tool", "") or "")
            status = str(getattr(tr, "status", "") or "")
            output = getattr(tr, "output", None) or {}
            error = getattr(tr, "error", None)
            tool_input = getattr(tr, "input", None) or {}
            full = (total - idx) <= recent
            item: dict[str, Any] = {
                "step_id": step_id,
                "tool": tool,
                "status": status,
            }
            if error:
                item["error"] = str(error)[:500]
            inp = _summarize_input(tool_input, full=full)
            if inp:
                item["input"] = inp
            item["output"] = _summarize_output(output, full=full)
            if isinstance(output, dict):
                payload = json.dumps(output, ensure_ascii=False, default=str)
                key = _archive_key(state, step_id, payload)
                if key:
                    item["archive_key"] = key
                    item["archived_chars"] = len(payload)
                    archived.append(key)
            items.append(item)
        except Exception as exc:  # noqa: BLE001 — one bad result must not break the loop
            logger.debug("tool history item skipped: %s", exc)

    omitted = 0
    # Enforce the character budget from the oldest end.  First drop samples,
    # then inputs, then whole old items; recent evidence stays longest.
    while _json_len(items) > max_chars and len(items) > 1:
        oldest = items[0]
        out = oldest.get("output")
        if isinstance(out, dict) and out.get("sample"):
            out.pop("sample", None)
            out["sample_omitted"] = "上下文预算：旧结果样本已省略，可用 read_archive 回读"
            continue
        if oldest.get("input"):
            oldest.pop("input", None)
            continue
        items.pop(0)
        omitted += 1

    # If a single recent item is still too large, trim its text fields.
    if _json_len(items) > max_chars and items:
        for item in items:
            out = item.get("output")
            if isinstance(out, dict):
                for key in ("stdout", "stderr", "report", "content", "text", "summary"):
                    if isinstance(out.get(key), str) and len(out[key]) > 400:
                        out[key] = _truncate_text(out[key], 400)
            if _json_len(items) <= max_chars:
                break

    diag = {
        "total_results": total,
        "kept": len(items),
        "omitted": omitted,
        "chars": _json_len(items),
        "budget_chars": max_chars,
        "recent": recent,
        "archived_keys": archived[-20:],
        "compacted": (
            total > recent
            or omitted > 0
            or bool(archived)
            or any(
                isinstance(i.get("output"), dict) and i["output"].get("sample_omitted")
                for i in items
            )
        ),
    }
    return items, diag


def evidence_digest(state: Any, *, max_items: int = 12) -> list[dict[str, Any]]:
    """Compact list of successful data-bearing results for prompts/subagents."""
    out: list[dict[str, Any]] = []
    for tr in list(getattr(state, "tool_results", None) or [])[-max_items:]:
        try:
            if str(getattr(tr, "status", "")) != "SUCCESS":
                continue
            output = getattr(tr, "output", None) or {}
            if not isinstance(output, dict):
                continue
            rows = output.get("rows")
            if not isinstance(rows, list) or not rows:
                continue
            data_rows = [r for r in rows if isinstance(r, dict) and "_truncated" not in r]
            out.append({
                "step_id": str(getattr(tr, "step_id", "") or ""),
                "tool": str(getattr(tr, "tool", "") or ""),
                "columns": output.get("columns") or (
                    list(data_rows[0].keys()) if data_rows else []),
                "row_count": len(data_rows),
                "sample": data_rows[:3],
            })
        except Exception:
            continue
    return out


# --------------------------------------------------------------------------- #
# Todo list
# --------------------------------------------------------------------------- #
def normalize_todos(items: Any) -> list[dict[str, str]]:
    if not isinstance(items, list):
        return []
    out: list[dict[str, str]] = []
    for raw in items[:_MAX_TODOS]:
        if isinstance(raw, str):
            content, status = raw, "pending"
        elif isinstance(raw, dict):
            content = str(raw.get("content") or raw.get("task") or raw.get("title") or "").strip()
            status = str(raw.get("status") or "pending").strip().lower()
        else:
            continue
        if not content:
            continue
        if status not in _TODO_STATUSES:
            status = "pending"
        out.append({"content": content[:_MAX_TODO_CHARS], "status": status})
    return out


def seed_todos_from_plan(state: Any) -> list[dict[str, str]]:
    """Seed the todo list from the current plan if it is still empty."""
    meta = getattr(state, "metadata", None)
    if not isinstance(meta, dict):
        return []
    if meta.get("agent_loop_todos"):
        return list(meta["agent_loop_todos"])
    steps = list(getattr(getattr(state, "plan", None), "steps", None) or [])
    if not steps:
        return []
    todos = normalize_todos([
        {"content": f"{getattr(s, 'id', '')}: {getattr(s, 'objective', '')}".strip(": "),
         "status": "pending"}
        for s in steps
    ])
    if todos:
        meta["agent_loop_todos"] = todos
        meta["agent_loop_todos_source"] = "plan"
    return todos


def update_todos(state: Any, items: Any) -> dict[str, Any]:
    meta = getattr(state, "metadata", None)
    if not isinstance(meta, dict):
        return {"ok": False, "error": "state.metadata unavailable"}
    todos = normalize_todos(items)
    meta["agent_loop_todos"] = todos
    meta["agent_loop_todos_source"] = "model"
    meta["agent_loop_todos_updated_at"] = time.time()
    done = sum(1 for t in todos if t["status"] == "completed")
    return {"ok": True, "todos": todos, "completed": done, "total": len(todos)}


def render_todos(state: Any) -> str:
    return _render_todos(state)


# --------------------------------------------------------------------------- #
# Skills
# --------------------------------------------------------------------------- #
def available_skills() -> list[dict[str, Any]]:
    try:
        from ..skills import get_skill_store

        return [
            {"id": s.get("id"), "name": s.get("name"), "description": s.get("description")}
            for s in get_skill_store().list(include_body=False)
            if s.get("enabled", True)
        ]
    except Exception:
        return []


def load_skill(state: Any, skill_id: str) -> dict[str, Any]:
    sid = str(skill_id or "").strip()
    if not sid:
        return {"ok": False, "error": "缺少 skill_id"}
    try:
        from ..skills import get_skill_store

        item = get_skill_store().get(sid, include_body=True)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"技能读取失败：{exc}"}
    if not item:
        return {"ok": False, "error": f"技能不存在：{sid}"}
    if not item.get("enabled", True):
        return {"ok": False, "error": f"技能已禁用：{sid}"}
    body = str(item.get("body") or "")[:_MAX_SKILL_BODY_CHARS]
    meta = getattr(state, "metadata", None)
    if isinstance(meta, dict):
        loaded = meta.setdefault("agent_loop_loaded_skills", [])
        if isinstance(loaded, list):
            loaded[:] = [x for x in loaded if not (isinstance(x, dict) and x.get("skill_id") == sid)]
            loaded.append({"skill_id": sid, "name": item.get("name") or sid, "body": body})
            del loaded[:-_MAX_LOADED_SKILLS]
    return {"ok": True, "skill_id": sid, "name": item.get("name") or sid, "body": body}


def render_loaded_skills(state: Any) -> str:
    meta = getattr(state, "metadata", None) or {}
    loaded = meta.get("agent_loop_loaded_skills") or []
    if not isinstance(loaded, list) or not loaded:
        return ""
    blocks = []
    for item in loaded[-_MAX_LOADED_SKILLS:]:
        if not isinstance(item, dict):
            continue
        blocks.append(
            f"### 已加载技能：{item.get('name') or item.get('skill_id')}\n"
            f"{str(item.get('body') or '')[:4000]}"
        )
    return "\n\n".join(blocks)


# --------------------------------------------------------------------------- #
# Sub-agent delegation
# --------------------------------------------------------------------------- #
def delegate_task(state: Any, args: dict[str, Any]) -> dict[str, Any]:
    brief = str(args.get("task_brief") or args.get("task") or "").strip()
    if not brief:
        return {"ok": False, "error": "缺少 task_brief"}
    evidence = args.get("evidence")
    if not isinstance(evidence, list) or not evidence:
        evidence = evidence_digest(state, max_items=5)
    try:
        from ..agents.data_analyst.subagent import record_subagent, run_subagent

        result = run_subagent(
            brief,
            evidence=evidence,
            persona=str(args.get("persona") or ""),
            tier=args.get("tier"),
        )
        record_subagent(state, name=brief[:80], result=result)
    except Exception as exc:  # noqa: BLE001 — fail-open
        result = {"ok": False, "result": {}, "error": str(exc)[:300], "chars": 0}
    meta = getattr(state, "metadata", None)
    if isinstance(meta, dict):
        results = meta.setdefault("agent_loop_subagent_results", [])
        if isinstance(results, list):
            results.append({"task_brief": brief[:300], **result})
            del results[:-_MAX_SUBAGENT_RESULTS]
    return result


def render_subagent_results(state: Any) -> str:
    meta = getattr(state, "metadata", None) or {}
    results = meta.get("agent_loop_subagent_results") or []
    if not isinstance(results, list) or not results:
        return ""
    blocks = []
    for item in results[-3:]:
        if not isinstance(item, dict):
            continue
        if item.get("ok"):
            body = json.dumps(item.get("result") or {}, ensure_ascii=False, default=str)
            blocks.append(f"- 任务：{item.get('task_brief', '')[:160]}\n  结论：{body[:1200]}")
        else:
            blocks.append(
                f"- 任务：{item.get('task_brief', '')[:160]}\n  失败：{item.get('error') or '未知错误'}"
            )
    return "\n".join(blocks)


# --------------------------------------------------------------------------- #
# Loop control dispatch
# --------------------------------------------------------------------------- #
def read_archive(state: Any, archive_key: str) -> dict[str, Any]:
    key = str(archive_key or "").strip()
    if not key:
        return {"ok": False, "error": "缺少 archive_key"}
    try:
        from ..tools.archive_tool import run as _read

        result = _read({"archive_key": key})
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"归档读取失败：{exc}"}
    if result.get("ok"):
        meta = getattr(state, "metadata", None)
        if isinstance(meta, dict):
            reads = meta.setdefault("agent_loop_archive_reads", [])
            if isinstance(reads, list):
                reads[:] = [r for r in reads if not (isinstance(r, dict) and r.get("archive_key") == key)]
                reads.append({"archive_key": key, "content": result.get("content", "")})
                if len(reads) > 2:
                    del reads[:-2]
    return result


def render_archive_reads(state: Any) -> str:
    meta = getattr(state, "metadata", None) or {}
    reads = meta.get("agent_loop_archive_reads") or []
    if not isinstance(reads, list) or not reads:
        return ""
    blocks = []
    for item in reads[-2:]:
        if not isinstance(item, dict):
            continue
        blocks.append(
            f"### 归档回读 {item.get('archive_key')}\n"
            f"{str(item.get('content') or '')[:4000]}"
        )
    return "\n\n".join(blocks)


def run_loop_control(name: str, args: dict[str, Any], state: Any) -> dict[str, Any]:
    """Execute a loop-control tool and return a small result for diagnostics."""
    if name == TODO_TOOL:
        return update_todos(state, args.get("todos"))
    if name == LOAD_SKILL_TOOL:
        return load_skill(state, str(args.get("skill_id") or args.get("id") or ""))
    if name == DELEGATE_TOOL:
        return delegate_task(state, args)
    if name == READ_ARCHIVE_TOOL:
        return read_archive(state, str(args.get("archive_key") or args.get("key") or ""))
    return {"ok": False, "error": f"未知循环控制工具：{name}"}


def loop_control_schemas(*, include_delegate: bool = False) -> dict[str, dict[str, Any]]:
    schemas: dict[str, dict[str, Any]] = {
        TODO_TOOL: {
            "description": "维护当前分析的任务清单（长任务必备）。每完成一步就更新状态，"
                           "让用户和后续步骤都能看到进度。",
            "parameters": {
                "type": "object",
                "properties": {
                    "todos": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "content": {"type": "string"},
                                "status": {
                                    "type": "string",
                                    "enum": list(_TODO_STATUSES),
                                },
                            },
                            "required": ["content", "status"],
                        },
                    },
                },
                "required": ["todos"],
            },
        },
        LOAD_SKILL_TOOL: {
            "description": "按需加载一个技能的完整 SKILL.md 正文（方法论/口径/领域约束）。"
                           "系统提示里只列技能目录；需要时再调用本工具读取正文。",
            "parameters": {
                "type": "object",
                "properties": {"skill_id": {"type": "string"}},
                "required": ["skill_id"],
            },
        },
        READ_ARCHIVE_TOOL: {
            "description": "按 archive_key 回读被上下文压缩归档的完整工具结果。"
                           "需要核对被省略的明细时使用，不要重复执行同一查询。",
            "parameters": {
                "type": "object",
                "properties": {
                    "archive_key": {"type": "string"},
                },
                "required": ["archive_key"],
            },
        },
    }
    if include_delegate:
        schemas[DELEGATE_TOOL] = {
            "description": "把独立的子问题委托给隔离上下文的子 agent，返回结构化结论。"
                           "适合并行验证假设、独立复核或专项分析；不要把主任务整体外包。",
            "parameters": {
                "type": "object",
                "properties": {
                    "task_brief": {"type": "string"},
                    "persona": {"type": "string"},
                    "tier": {"type": "string"},
                    "evidence": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["task_brief"],
            },
        }
    return schemas


__all__ = [
    "TODO_TOOL",
    "LOAD_SKILL_TOOL",
    "DELEGATE_TOOL",
    "READ_ARCHIVE_TOOL",
    "LOOP_CONTROL_TOOLS",
    "build_loop_system_prompt",
    "compact_tool_history",
    "evidence_digest",
    "normalize_todos",
    "seed_todos_from_plan",
    "update_todos",
    "render_todos",
    "available_skills",
    "load_skill",
    "render_loaded_skills",
    "delegate_task",
    "render_subagent_results",
    "read_archive",
    "render_archive_reads",
    "run_loop_control",
    "loop_control_schemas",
]
