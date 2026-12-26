"""AGENTLOOP/01：模型驱动的单循环执行器（borrowed from learn-claude-code s01_agent_loop）。

断在哪：现有六节点流水线由**代码写死**编排（planner→executor→analyst→reflection→reporter），
模型只在每个节点内部做局部决策，节点之间的调度路径是固定的。s01 的 insight 是：
**让模型自己拿方向盘** —— 单循环 ``while: LLM 决定调哪个工具 → 执行 → 观察结果 → 喂回``，
模型每步自主决定"下一步调什么 / 传什么参数 / 何时结束"。

ORCH/01：原六节点的每个节点被做成**编排工具**（``make_plan`` / ``execute_plan`` /
``analyze_findings`` / ``reflect_quality``），模型在单循环里自主决定何时调哪一个——
节点不再是写死顺序，而是模型方向盘上的档位。MockLLM 也靠 ``_stage_agent_loop``
确定性脚本驱动同一条循环，离线 eval 不再短路回流水线。

本模块提供一个**可选执行器**（``run_agent_loop``）：仅在 ``agent_loop_enabled=True``
时启用；关闭时 graph 走现有流水线（零影响）。

**复用全部既有护栏**：工具调用一律走 ``execute_tool`` —— rate limit、RBAC、PreToolUse
hook、重试、审计、上下文裁剪全部生效。本模块只负责"让模型决定调哪个"，不绕过任何门禁。

三条纪律：
- **默认关**：``agent_loop_enabled=False``，关时 ``run_agent_loop`` 直接返回 None，
  graph 回落现有流水线。
- **fail-open**：循环内任何异常都不 500；超出最大迭代/工具崩溃时产出 best-effort 报告。
- **模型自由，护栏不动**：模型可自由选择工具与参数，但每一步仍过 ``execute_tool`` 的
  全部护栏（权限/限流/hook/审计）。自由度在"调度"，不在"越权"。
"""
from __future__ import annotations

import contextvars
import logging
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Optional

from ....config import get_settings
from .state import AgentState
from ...harness.capability import (
    RunTrajectory, validate_finish_reason, get_tool_registry,
)
from ...harness.loop_runtime import (
    LOOP_CONTROL_TOOLS,
    READ_ARCHIVE_TOOL,
    build_loop_system_prompt,
    compact_tool_history,
    evidence_digest,
    loop_control_schemas,
    render_archive_reads,
    render_loaded_skills,
    render_subagent_results,
    render_todos,
    run_loop_control,
    seed_todos_from_plan,
)
from ....core.context_engineering import (
    ContextBuilder, ArchiveStore, preview, archive_tool_result,
    deterministic_prefix_order, InputTooLong,
)
from ....core.self_evolving.evolution import ReflexionLoop, ACEExperienceStore

logger = logging.getLogger("da.agents.agent_loop")

# 轨迹记录目录（runs/<时间戳>/ 下保存 answer.md + messages.json）
_TRAJECTORY_ENABLED = True

# 编排工具（ORCH/01）：把原六节点流水线的每个节点暴露成模型可调用的工具。
# 模型在单循环里自主决定"先规划 / 再执行 / 再分析 / 再反思 / 交付"，节点不再是
# 代码写死的顺序——它们成了模型方向盘上的档位。复用 node 函数 => 全部护栏
# （grounding / 验收门禁 / sql_ast_guard / trace span）原样生效。
ORCH_PLAN = "make_plan"
ORCH_EXECUTE = "execute_plan"
ORCH_ANALYZE = "analyze_findings"
ORCH_REFLECT = "reflect_quality"
ORCHESTRATION_TOOLS = (ORCH_PLAN, ORCH_EXECUTE, ORCH_ANALYZE, ORCH_REFLECT)

# 交付工具（模型用它显式结束循环并给出报告）。不进 TOOL_SPECS —— 它是循环控制信号，
# 不是真实数据工具（不执行任何计算）。
FINISH_TOOL = "submit_report"

# 循环内 LLM 调用的有界重试（网络抖动/限流时不立刻放弃模型方向盘）。
LOOP_LLM_RETRIES = 2

# 重复工具收敛护栏：同一数据工具**连续**调用达到该阈值即提示收敛 + 临时移除该工具。
# 真实事故 c_mxk146td：模型已跑完 7 个 sql_query（真实行）后，又连续 11 次 schema_search
# 直到撞 max_iter。纯靠历史模型不收敛，故在调度层强制纠偏（可用 settings 覆盖）。
_REPEAT_GUARD_DEFAULT = 3

# 收敛护栏/02：临近迭代上限且已有真实数据行时，强制收敛到"分析→复核→交付"。
# 取 max_iter-3（最后 4 轮）而非 1-2 轮，给"补分析 → 反思 → 交付"各留一次 LLM 往返。
_CONVERGENCE_TAIL_DEFAULT = 4

# best-effort 交付后写入的标记：报告已由 run_reporter 定稿（含数字来源块）。
# graph._finish_agent_loop 见该标记则跳过 append_citations，避免来源块重复。
_BEST_EFFORT_KEY = "agent_loop_best_effort_report"

# --------------------------------------------------------------------------- #
# ContextEngineering 单例（Phase 3 增量，fail-open）
# --------------------------------------------------------------------------- #
_CTX_BUILDER = ContextBuilder(
    max_input_tokens=int(get_settings().prompt_budget_tokens or 12000),
    reserve=2000,
)
_CTX_ARCHIVE = ArchiveStore(base_dir="data/context_archive")

# --------------------------------------------------------------------------- #
# Self-evolving 单例（Phase 6 增量，fail-open）
# --------------------------------------------------------------------------- #
_REFLEXION = ReflexionLoop(max_attempts=int(get_settings().agent_loop_max_iterations or 24))
_ACE_STORE = ACEExperienceStore(base_dir="data/ace_experiences")

_SYSTEM = (
    "你是数据分析 agent，拥有以下工具。请自主决定每一步调用哪个工具、传什么参数，"
    "以回答用户问题。每轮只能调用一个工具。除了真实数据工具，你还可以调用编排工具"
    f"（{ORCH_PLAN} 生成分析计划 / {ORCH_EXECUTE} 执行计划里的全部数据步骤 / "
    f"{ORCH_ANALYZE} 归纳发现 / {ORCH_REFLECT} 质量复核），由你决定何时调用哪一个。"
    f"一旦 {ORCH_EXECUTE} 或数据工具已返回真实数据行，优先调用 {ORCH_ANALYZE} 归纳发现、"
    f"{ORCH_REFLECT} 复核，不要再用 schema_search / knowledge_search 反复检索空转。"
    "收集到足够证据后，调用 "
    f"{FINISH_TOOL} 工具交付最终报告（report 字段写完整的中文 Markdown 报告，"
    "含结论、关键数字及其来源步骤、口径与缺口披露）。不要凭空编造数字。"
)


# 编排工具的 OpenAI function schema（与真实数据工具并列进协议层 tools=[...]）。
_ORCH_SCHEMAS: dict[str, dict[str, Any]] = {
    ORCH_PLAN: {
        "description": "生成（或重规划）一份结构化分析计划，包含若干数据步骤。"
                       "首次分析或反思要求 REPLAN 时调用。",
        "parameters": {"type": "object", "properties": {}},
    },
    ORCH_EXECUTE: {
        "description": "按依赖波次执行当前计划里的全部数据步骤（SQL / 画像 / Python 等），"
                       "真实工具护栏全部生效。计划生成后调用。",
        "parameters": {"type": "object", "properties": {}},
    },
    ORCH_ANALYZE: {
        "description": "基于已执行的工具结果归纳结构化发现（findings + evidence）。",
        "parameters": {"type": "object", "properties": {}},
    },
    ORCH_REFLECT: {
        "description": "对当前发现做质量复核，返回 PASS / REPLAN / FAIL 决策。",
        "parameters": {"type": "object", "properties": {}},
    },
}


def _available_tools(state: AgentState) -> list[str]:
    """可选工具名单：可规划工具（排除 generate_report 等不可规划项）。"""
    from ....core.tools.specs import NOT_PLANNABLE_TOOLS, TOOL_SPECS
    names = [n for n in TOOL_SPECS if n not in NOT_PLANNABLE_TOOLS]
    try:
        from .tool_drawer import open_drawer
        names = open_drawer(state.user_query, names)
    except Exception:
        pass  # 抽屉故障 → 用全量可规划名单（fail-open）
    return names


def _openai_tools(tool_names: list[str], *, include_delegate: bool = False) -> list[dict[str, Any]]:
    """把工具 spec + 编排工具 + 循环控制工具转成协议层 ``tools=[...]``。"""
    from ....core.tools.specs import TOOL_SPECS

    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _add(name: str, description: str, parameters: dict[str, Any]) -> None:
        if name in seen:
            return
        seen.add(name)
        out.append({
            "type": "function",
            "function": {
                "name": name,
                "description": description[:400],
                "parameters": parameters,
            },
        })

    for name in tool_names:
        spec = TOOL_SPECS.get(name)
        if spec is None:
            continue
        _add(name, spec.description or "", spec.input_schema or {"type": "object", "properties": {}})

    for name in ORCHESTRATION_TOOLS:
        sch = _ORCH_SCHEMAS[name]
        _add(name, sch["description"], sch["parameters"])

    control_schemas = loop_control_schemas(include_delegate=include_delegate)
    try:
        _settings = get_settings()
        if not getattr(_settings, "agent_loop_todo_enabled", True):
            control_schemas.pop("update_todo", None)
        if not getattr(_settings, "agent_loop_skills_enabled", True):
            control_schemas.pop("load_skill", None)
        if not getattr(_settings, "agent_loop_context_compact_enabled", True):
            control_schemas.pop("read_archive", None)
    except Exception:
        pass
    for name, sch in control_schemas.items():
        _add(name, sch["description"], sch["parameters"])

    _add(
        FINISH_TOOL,
        "交付最终分析报告并结束循环。所有工具调用完毕后必须调用本工具。",
        {
            "type": "object",
            "properties": {
                "report": {"type": "string", "description": "完整的中文 Markdown 分析报告"},
                "key_findings": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选：关键发现短句列表，写入结构化分析供溯源与质量门禁使用",
                },
                "limitations": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选：数据质量、口径与证据缺口",
                },
                "confidence": {"type": "number", "description": "可选：整体置信度 0-1"},
            },
            "required": ["report"],
        },
    )
    return out


def _is_orchestration(name: str) -> bool:
    return name in ORCHESTRATION_TOOLS


def _has_data_evidence(state: AgentState) -> bool:
    """是否已有**真实数据行**（足以支撑 best-effort 交付）。

    只认成功且有 ``rows`` 的数据工具结果——单有 schema_search（发现表名）不算证据，
    否则"搜到表"就会被误判成"分析完成"。
    """
    for tr in getattr(state, "tool_results", []) or []:
        try:
            if str(getattr(tr, "status", "")) != "SUCCESS":
                continue
            if getattr(tr, "skipped", False):
                continue
            rows = (getattr(tr, "output", None) or {}).get("rows")
            if isinstance(rows, list) and rows:
                return True
        except Exception:
            continue
    return False


def _best_effort_deliver(state: AgentState) -> bool:
    """迭代耗尽但有数据时的兜底交付：分析 → 出报告，而非硬 FAILED。

    复刻固定流水线 Analyst→Reporter 的质量（grounding / 溯源 / 验收门禁 / 配图都经
    各自节点跑过），把"异常终止"变成"降级但仍交付"。任一步失败都 fail-open：
    返回 False 由调用方维持 FAILED，绝不因兜底本身抛错。
    """
    from .nodes import run_analyst, run_reporter

    try:
        if state.analysis is None or not getattr(state.analysis, "findings", None):
            run_analyst(state)
        run_reporter(state)  # 结束时置 status=FINISH
        # 断在哪：真实冒烟（q_region_top）里报告定稿质量不错，但 analyst 产出 0 条
        # findings，交付前 Reflection 因 "no_analysis" 被跳过，eval 判 "0 findings"。
        # 交付前门禁在 submit_report 路径已回填；best-effort 路径同样回填一次。
        if state.analysis is None or not getattr(state.analysis, "findings", None):
            _backfill_findings_from_report(state)
        if getattr(state, "report", ""):
            state.status = "REPORT"  # graph._finish_agent_loop 据此转 FINISH
            state.metadata[_BEST_EFFORT_KEY] = True
            return True
    except Exception as exc:  # noqa: BLE001 — 兜底失败不掩盖原始 max_iter 错误
        logger.warning("agent loop best-effort 交付失败（fail-open）: %s", exc)
        state.metadata["agent_loop_best_effort_error"] = str(exc)[:300]
    return False


def _run_orchestration(name: str, state: AgentState,
                       on_step: Optional[Callable[[AgentState], None]] = None) -> None:
    """把编排工具调用分派到对应流水线节点（原地改 state）。

    复用 node 函数意味着 trace span / grounding / 验收门禁 / sql 守卫 / 上下文
    预算等所有既有护栏原样生效——单循环只是换了"谁按下开关"，没换机器。
    """
    # 经 graph 模块的装配入口调用 node 函数：单循环的编排工具与固定流水线
    # 共享同一份可替换引用（测试 patch graph.run_planner 才能同时影响两条路径），
    # 也保证"单循环换的是控制流、不是机器"的语义成立。
    from . import graph as _graph
    from .nodes import run_analyst, run_executor_all, run_reflection

    if name == ORCH_PLAN:
        _graph.run_planner(state)
        # HARNESS/02：计划生成后自动播种任务清单（模型可用 update_todo 更新）。
        try:
            if getattr(get_settings(), "agent_loop_todo_enabled", True):
                seed_todos_from_plan(state)
        except Exception:
            pass
        # DELIVERY-GATE/01：REPLAN 被退回后重新规划 = 新一轮分析，旧的反思结论
        # 已过期。若不重置，交付门禁每轮读到同一份旧 REPLAN，循环空转到迭代耗尽。
        # replan_count 由 run_reflection 维护（额度），这里只清结论与编排轨迹。
        if state.reflection is not None:
            state.reflection = None
            state.metadata["agent_loop_replan_reset_reflection"] = True
        orch_calls = state.metadata.get("agent_loop_orch_calls")
        if orch_calls:
            state.metadata["agent_loop_orch_calls"] = [
                c for c in orch_calls if c != ORCH_REFLECT]
    elif name == ORCH_EXECUTE:
        # 逐帧执行：execute_plan 用流式执行器，每完成一个数据步骤回调一次
        # on_step，前端"执行一条显示一条"的可见性不因换成编排工具而退化
        # （否则整个执行阶段坍缩成单帧，SSE 只在末尾收到一帧）。
        from .nodes import iter_executor_all
        for snap in iter_executor_all(state):
            # 过滤空帧：iter_executor_all 会在执行器启动时 yield 一帧 tool_results
            # 为空的快照（流式路径消费它做"阶段启动"信号）。SSE 前端的口径是
            # "每个 EXECUTE 帧至少带一个已完成工具"，空帧在前端会被当成"工具数为 0"，
            # 故这里跳过（非空帧照发）。fail-open：不因过滤逻辑异常影响执行。
            if not snap.tool_results:
                continue
            if on_step is not None:
                on_step(snap)
    elif name == ORCH_ANALYZE:
        # REPLAN-QUOTA/01：单循环里 analyze_findings 可被模型反复调用，每次触发
        # 一次完整 analyst 重跑（真实 qoder/auto 在 q_category_orders 上 19 分钟重跑
        # 9 次不收敛）。旧流水线由 run_reflection 维护 replan_count 额度，但单循环的
        # _delivery_reflection_gate 只在 FINISH/content 时触发，模型反复调 analyze 时
        # 永远撞不到门禁。这里加**重复 analyze 额度**：replan_count 已达 max_replans
        # 且已有数据证据时，跳过重复 analyst 重跑（fail-open 记录，不抛错）。
        replan_count = int(getattr(state, "replan_count", 0) or 0)
        max_replans = int(getattr(state, "max_replans", 2) or 2)
        if replan_count >= max_replans and _has_data_evidence(state):
            state.metadata["agent_loop_analyze_quota_skip"] = {
                "replan_count": replan_count,
                "max_replans": max_replans,
            }
            logger.info(
                "agent loop analyze_findings：replan_count=%d >= max_replans=%d 且已有数据，"
                "跳过重复 analyst 重跑（防不收敛空转）",
                replan_count, max_replans,
            )
            return
        run_analyst(state)
    elif name == ORCH_REFLECT:
        run_reflection(state)
    else:  # pragma: no cover — 上层已用 _is_orchestration 过滤
        raise ValueError(f"未知的编排工具：{name}")


def _render_history(state: AgentState) -> list[dict[str, Any]]:
    """把已有工具调用历史渲染成循环上下文（供模型观察上一步结果）。"""
    history: list[dict[str, Any]] = []
    for tr in getattr(state, "tool_results", []) or []:
        try:
            history.append({
                "step_id": tr.step_id,
                "tool": tr.tool,
                "status": tr.status,
                "input": tr.input,
                "output": tr.output,
                "error": tr.error,
            })
        except Exception:
            continue
    return history


def _reflection_decision_value(state: AgentState) -> str:
    """取当前 reflection 决策的字符串值（'PASS'/'REPLAN'/'FAIL'）。

    注意 Python 3.11+ 的 str(StrEnum) 返回 'ReflectionDecision.PASS' 而非 'PASS'，
    必须取 .value（与 graph.py 同一纪律）。
    """
    raw = getattr(getattr(state, "reflection", None), "decision", None)
    if raw is None:
        return ""
    return str(getattr(raw, "value", raw))


def _render_orch_history(state: AgentState) -> list[dict[str, Any]]:
    """读取编排工具调用历史（make_plan/execute_plan/... 已调过哪些）。

    编排工具不进 tool_results（它们操作 state 本身，不是数据步骤），mock 脚本
    据此判断"下一档该挂哪个"。
    """
    return list(state.metadata.get("agent_loop_orch_calls") or [])


def _synthesize_analysis_before_delivery(state: AgentState) -> bool:
    """DELIVERY-GATE/01+：交付前若**有数据却没发现**，先补一次结构化分析。

    断在哪：模型常直接从"拿到数据"跳到 ``submit_report``，跳过 ``analyze_findings``。
    此时 ``state.analysis.findings`` 为空，Reflection / 验收门禁 / grounding / 口径
    检查全被当作"无发现可审"跳过——报告正文可能写对了，但结构化结论与溯源全缺，
    eval 里表现为 ``findings=0`` 的假失败（见 a_period_mismatch / r_anomaly 真跑）。

    复用 ``run_analyst``（trace span / auto_trace / 验收门禁原样生效），只跑一次。
    返回 ``True`` 表示已经补过分析（不论产出几条发现）。任何异常 fail-open。
    """
    try:
        if state.analysis is not None and getattr(state.analysis, "findings", None):
            return False
        if not _has_data_evidence(state):
            return False
        if state.metadata.get("agent_loop_synth_analysis_ran"):
            return False
        state.metadata["agent_loop_synth_analysis_ran"] = True
        from .nodes import run_analyst

        run_analyst(state)
        findings = list(getattr(state.analysis, "findings", None) or [])
        state.metadata["agent_loop_synth_analysis"] = {"findings": len(findings)}
        logger.info("agent loop 交付前补跑结构化分析：产出 %d 条发现", len(findings))
        return True
    except Exception as exc:  # noqa: BLE001 — 补分析故障放行交付
        logger.warning("交付前补跑分析异常（fail-open，放行）: %s", exc)
        state.metadata["agent_loop_synth_analysis_error"] = str(exc)[:300]
        return False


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


def _extract_report_conclusions(body: str) -> list[str]:
    """从子报告 Markdown 中确定性抽取结论句（不调 LLM）。

    - ``## 一句话结论`` / ``## 核心结论`` 等标题下的第一段非空正文；
    - ``## 关键发现`` 下的列表项，**含其下 ``###`` 子小节内的列表项**
      （r_anomaly 实测：子报告先用 ``### 1. xxx（Confirmed）`` 分组，
      随后才是 ``-`` 列表——早期实现把子标题当成区间结束，整段被跳过）。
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
                # 粗体子标题（``**子任务：xxx**``）不是结论，跳过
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


def _merge_supervisor_findings(state: AgentState) -> bool:
    """SUPERVISOR-FOLD/01：把 supervisor 子任务的发现与证据回填进主 state。

    断在哪：r_anomaly 真跑里 supervisor 并行出 4 个子报告，结论都在
    ``metadata.supervisor.full_reports[*].contract`` 的 key_findings / metrics 里，
    但 findings 只存在于**子 state**——主 state 的 ``analysis.findings`` 恒为 0，
    于是 eval 判"本轮仅产出 0 条发现"，Reflection / 验收门禁也无发现可审。

    只用 supervisor 已算好的产物（不重跑 LLM），返回是否真的回填了发现。
    来源优先级：子 state 的结构化 findings（最可信，含 evidence）→
    ``contract.key_findings``（确定性蒸馏产物）→ 从 ``full_report`` 正文抽取
    结论句（正文兜底）。

    SUPERVISOR-EVIDENCE/01：子报告正文里的数字，唯一出处是**子 state 的
    ``tool_results``**。这里把子工具结果并入主 ``state.tool_results``（按 step_id
    去重，冲突时加子任务前缀并同步改写 evidence.sql_id），否则 eval 溯源 / 验收
    门禁只看到空的主 tool_results，会把真查出来的数字判成幻觉。
    """
    try:
        sup = (state.metadata or {}).get("supervisor") or {}
        reports = sup.get("full_reports") or {}
        if not reports:
            return False
        from .state import AnalysisResult, Evidence, Finding, ToolResult

        merged_tools = _merge_supervisor_tool_results(state, reports, ToolResult)

        if state.analysis is not None and getattr(state.analysis, "findings", None):
            return False

        findings: list[Finding] = []
        for sub_id, rep in reports.items():
            if not isinstance(rep, dict):
                continue
            if str(rep.get("status") or "").upper() in ("ERROR", "FAILED", "NOT_EXECUTED"):
                continue
            structured = rep.get("findings") or []
            if isinstance(structured, list):
                for f in structured:
                    if isinstance(f, dict) and f.get("finding"):
                        findings.append(_finding_from_supervisor(f, sub_id, Evidence, Finding))
                    elif isinstance(f, str) and f.strip():
                        findings.append(Finding(finding=f.strip()[:300], confidence=0.6))
            candidates: list[str] = []
            contract = rep.get("contract") or {}
            key_findings = contract.get("key_findings") if isinstance(contract, dict) else None
            if isinstance(key_findings, list):
                candidates.extend(str(k) for k in key_findings if str(k).strip())
            if not candidates:
                candidates = _extract_report_conclusions(str(rep.get("full_report") or ""))
            for text in candidates:
                text = (text or "").strip()[:300]
                if text and all(text != g.finding for g in findings):
                    findings.append(Finding(finding=text, confidence=0.6))
        if not findings:
            if merged_tools:
                state.metadata["agent_loop_supervisor_evidence"] = {"tool_results": merged_tools}
            return False
        existing = state.analysis if state.analysis is not None else AnalysisResult()
        for f in findings:
            if all(f.finding != g.finding for g in existing.findings):
                existing.findings.append(f)
        state.analysis = existing
        state.metadata["agent_loop_supervisor_fold"] = {
            "findings": len(findings), "tool_results": merged_tools}
        logger.info("supervisor 子报告回填：%d 条发现 / %d 条工具结果",
                    len(findings), merged_tools)
        return True
    except Exception as exc:  # noqa: BLE001 — 回填故障放行
        logger.warning("supervisor 子报告回填异常（fail-open）: %s", exc)
        state.metadata["agent_loop_supervisor_fold_error"] = str(exc)[:300]
        return False


def _finding_from_supervisor(rep_finding: dict, sub_id: str, Evidence: Any,
                             Finding: Any) -> Any:
    """用 supervisor 落盘的 ``{finding, confidence, evidence[]}`` 重建 Finding。

    evidence 只保留可溯源字段（sql_id / value / note），缺 sql_id 的证据照样保留
    （由 eval 的"悬空 sql_id 不算出处"规则判定），不在此处臆造来源。
    """
    evidence = []
    for e in (rep_finding.get("evidence") or []):
        if not isinstance(e, dict):
            continue
        try:
            evidence.append(Evidence(
                source=str(e.get("source") or f"supervisor:{sub_id}"),
                metric=e.get("metric"),
                value=e.get("value"),
                sql_id=(str(e["sql_id"]) if e.get("sql_id") else None),
                impact=(str(e["note"]) if e.get("note") else None),
            ))
        except Exception:  # noqa: BLE001 — 单条证据坏掉不影响其它证据
            continue
    return Finding(
        finding=str(rep_finding.get("finding") or "")[:300],
        confidence=float(rep_finding.get("confidence") or 0.6),
        evidence=evidence,
    )


def _merge_supervisor_tool_results(state: AgentState, reports: dict, ToolResult: Any) -> int:
    """把子 state 的工具结果并入主 state（去重 step_id），返回新增条数。

    step_id 冲突时改为 ``{sub_id}__{step_id}``，并同步改写该子任务 evidence 的
    sql_id，保证"证据 -> 结果"的链不断。
    """
    existing = list(getattr(state, "tool_results", None) or [])
    seen = {str(getattr(tr, "step_id", "")) for tr in existing}
    added = 0
    for sub_id, rep in reports.items():
        if not isinstance(rep, dict):
            continue
        if str(rep.get("status") or "").upper() in ("ERROR", "FAILED", "NOT_EXECUTED"):
            continue
        for tr in (rep.get("tool_results") or []):
            if not isinstance(tr, dict):
                continue
            step_id = str(tr.get("step_id") or "")
            if not step_id:
                continue
            renamed = False
            if step_id in seen:
                step_id = f"{sub_id}__{step_id}"
                renamed = True
                if step_id in seen:
                    continue
            try:
                merged = ToolResult(
                    step_id=step_id,
                    tool=str(tr.get("tool") or ""),
                    status=str(tr.get("status") or "SUCCESS"),
                    output=tr.get("output") if isinstance(tr.get("output"), dict) else {},
                )
            except Exception:  # noqa: BLE001 — 坏数据跳过
                continue
            existing.append(merged)
            seen.add(step_id)
            added += 1
            if renamed:
                for f in (rep.get("findings") or []):
                    if not isinstance(f, dict):
                        continue
                    for e in (f.get("evidence") or []):
                        if isinstance(e, dict) and str(e.get("sql_id") or "") == str(tr.get("step_id")):
                            e["sql_id"] = step_id
    if added:
        state.tool_results = existing
    return added


def _backfill_findings_from_report(state: AgentState) -> bool:
    """REPORT-FOLD/01：交付前若 findings 仍为空但**报告已定稿**，从正文回填结论。

    断在哪：a_period_mismatch 真跑里模型直接 ``submit_report`` 出一份质量不错的
    报告（含结论摘要、口径修正、周快照修正表），但 ``analysis.findings=[]``，
    于是 eval 判 "0 findings"、口径复算 / Reflection 也无发现可审。
    supervisor 已走 ``_merge_supervisor_findings``；单循环路径这里补一条。

    只从正文的**结论类标题**下抽取（与 supervisor 回填共用 ``_extract_report_conclusions``），
    不扫正文全文——避免把中间过程/表格行当成结论。最多 4 条，confidence 标 0.5
    （低于结构化分析产出的发现），便于下游区分来源。任何异常 fail-open。
    """
    try:
        if state.analysis is not None and getattr(state.analysis, "findings", None):
            return False
        body = state.report or ""
        if not isinstance(body, str) or len(body) < 40:
            return False
        candidates = _extract_report_conclusions(body)
        if not candidates:
            return False
        from .state import AnalysisResult, Finding

        existing = state.analysis if state.analysis is not None else AnalysisResult()
        for text in candidates:
            if all(text != g.finding for g in existing.findings):
                existing.findings.append(Finding(finding=text[:300], confidence=0.5))
        state.analysis = existing
        state.metadata["agent_loop_report_fold"] = {
            "findings": len(getattr(existing, "findings", []) or [])}
        logger.info("报告正文回填结论：%d 条发现",
                    len(getattr(existing, "findings", []) or []))
        return True
    except Exception as exc:  # noqa: BLE001 — 回填故障放行
        logger.warning("报告正文回填异常（fail-open）: %s", exc)
        state.metadata["agent_loop_report_fold_error"] = str(exc)[:300]
        return False


def _delivery_reflection_gate(state: AgentState) -> str:
    """DELIVERY-GATE/01：模型准备交付前强制过一次 Reflection 质量复核。

    断在哪：单循环里 Reflection 只是模型**可选**调用的编排工具——模型直接
    ``submit_report`` 时反思整段被跳过，eval 里 ``reflect_decision`` 恒为 None，
    验收门禁 / grounding / 口径检查这些挂在 Reflection 上的护栏也随之失效。

    返回 ``"proceed"``（放行交付）或 ``"replan"``（拦截，回到循环继续取证）。
    纪律：
    - 已有 PASS 的 reflection 不再重复跑（零额外成本）。
    - 有数据却没 analysis（模型跳过了 analyze_findings）时先补跑一次结构化分析，
      再进复核——否则"无发现可审"会让所有挂在 Reflection 上的护栏静默失效。
    - 仍无发现可审时跳过，只记 metadata（fail-open）。
    - REPLAN 且 replan 额度未耗尽 → 拦截；``run_reflection`` 每次 REPLAN 自增
      ``replan_count``，到上限后自然放行，绝不空转。
    - 任何异常都放行（fail-open），质量复核故障不能吞掉交付。
    """
    try:
        decision = _reflection_decision_value(state)
        if decision == "PASS":
            return "proceed"
        if state.analysis is None or not getattr(state.analysis, "findings", None):
            _merge_supervisor_findings(state)
        if state.analysis is None or not getattr(state.analysis, "findings", None):
            _synthesize_analysis_before_delivery(state)
        if state.analysis is None or not getattr(state.analysis, "findings", None):
            # 补分析没拿到（无数据证据或 LLM 失败）时，最后兜底：报告已定稿，
            # 从正文结论回填，保证 Reflection / 口径复算有发现可审。
            _backfill_findings_from_report(state)
        if state.analysis is None or not getattr(state.analysis, "findings", None):
            state.metadata["agent_loop_delivery_reflection"] = {"skipped": "no_analysis"}
            return "proceed"
        from .nodes import run_reflection

        before = int(getattr(state, "replan_count", 0) or 0)
        run_reflection(state)
        decision = _reflection_decision_value(state)
        state.metadata["agent_loop_delivery_reflection"] = {
            "decision": decision,
            "replan_count": int(getattr(state, "replan_count", 0) or 0),
        }
        if decision == "REPLAN" and int(getattr(state, "replan_count", 0) or 0) > before:
            if int(getattr(state, "replan_count", 0) or 0) <= int(
                    getattr(state, "max_replans", 2) or 2):
                return "replan"
        return "proceed"
    except Exception as exc:  # noqa: BLE001 — 质量复核故障放行交付
        logger.warning("交付前 Reflection 复核异常（fail-open，放行）: %s", exc)
        state.metadata["agent_loop_delivery_reflection_error"] = str(exc)[:300]
        return "proceed"


def _note_reflection_gate(state: AgentState) -> None:
    """把 Reflection 拦截事实记进编排轨迹，让下一轮模型看见"为何被退回"。"""
    orch_calls = state.metadata.setdefault("agent_loop_orch_calls", [])
    if ORCH_REFLECT not in orch_calls:
        orch_calls.append(ORCH_REFLECT)
    state.status = "EXECUTE" if state.status == "FAILED" else state.status


def _goal_judge_gate(state: AgentState) -> str:
    """Independent goal judge before delivery (anti early-stopping).

    Returns ``"proceed"`` or ``"replan"``.  Disabled by default; fail-open on
    any judge error.  The judge sees only the goal + findings digest, never the
    full report, so it cannot be talked into accepting a polished non-answer.
    """
    settings = get_settings()
    if not getattr(settings, "goal_judge_enabled", False) or settings.use_mock_llm:
        return "proceed"
    try:
        from .goal_judge import judge_goal, should_replan_from_judge

        verdict = judge_goal(state)
        if verdict is None:
            return "proceed"
        state.metadata["goal_judge_last"] = (
            verdict.model_dump() if hasattr(verdict, "model_dump") else dict(verdict)
        )
        should, why = should_replan_from_judge(state, verdict)
        if not should:
            return "proceed"
        used = int(state.metadata.get("goal_judge_replans", 0) or 0) + 1
        state.metadata["goal_judge_replans"] = used
        state.metadata["goal_judge_replan_reason"] = why
        state.metadata["goal_judge_next_objectives"] = list(
            getattr(verdict, "next_objectives", None) or []
        )
        logger.info("agent loop 交付前 Goal Judge 判未达成，追加第 %d 轮取证：%s", used, why)
        return "replan"
    except Exception as exc:  # noqa: BLE001 — judge failure must not block delivery
        logger.warning("goal judge gate failed (fail-open): %s", exc)
        state.metadata["goal_judge_error"] = str(exc)[:300]
        return "proceed"


def _apply_submit_metadata(state: AgentState, args: dict[str, Any]) -> None:
    """Fold optional structured fields from submit_report into state.analysis.

    The report remains the primary deliverable; these fields let the model
    supply structured findings/limitations without a second analyst call, so
    grounding and the acceptance gate see the same claims the report makes.
    """
    try:
        from .state import AnalysisResult, Finding

        analysis = state.analysis if state.analysis is not None else AnalysisResult()
        existing = {str(f.finding) for f in analysis.findings}
        raw_conf = args.get("confidence")
        try:
            confidence = max(0.0, min(1.0, float(raw_conf))) if raw_conf is not None else 0.7
        except (TypeError, ValueError):
            confidence = 0.7
        for item in (args.get("key_findings") or []):
            if isinstance(item, dict):
                text = str(item.get("finding") or item.get("text") or "").strip()
            else:
                text = str(item or "").strip()
            text = text[:300]
            if text and text not in existing:
                analysis.findings.append(Finding(finding=text, confidence=confidence))
                existing.add(text)
        for item in (args.get("limitations") or []):
            text = str(item or "").strip()[:300]
            if text and text not in analysis.limitations:
                analysis.limitations.append(text)
        state.analysis = analysis
        if raw_conf is not None:
            state.metadata["agent_loop_submit_confidence"] = confidence
    except Exception as exc:  # noqa: BLE001 — structured fold is best-effort
        logger.debug("submit_report structured fold failed (ignored): %s", exc)


def _persist_ace_experience(state: AgentState, title: str) -> None:
    """Best-effort self-evolving experience write (never blocks delivery)."""
    try:
        _ACE_STORE.add(
            title=title,
            content=state.report or "",
            source_trace=[
                tr.model_dump() if hasattr(tr, "model_dump") else tr
                for tr in state.tool_results
            ],
            status="pending",
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("ACE 经验持久化异常（忽略）: %s", exc)


def run_agent_loop(
    state: AgentState,
    on_step: Optional[Callable[[AgentState], None]] = None,
) -> Optional[AgentState]:
    """模型驱动的单循环执行器。返回更新后的 state；不可用/关闭返回 None（graph 回落）。

    ``on_step``：每执行完一个真实工具后回调（传入当前 state），供流式路径逐帧
    yield 进度快照——前端据此"执行一条、显示一条"动态下翻，而非只在头尾各拿一帧。
    回调异常不阻断循环（fail-open）。

    ORCH/01：mock 模式下 MockLLM 靠 ``_stage_agent_loop`` 确定性脚本驱动循环，
    与真实 LLM 共用同一条 ``while`` 路径——离线 eval 也走单循环，不再短路。
    """
    settings = get_settings()
    if not getattr(settings, "agent_loop_enabled", False):
        return None

    from ....infrastructure.llm.router import get_llm
    from ...prompts import build_user_message
    from ....core.tools import execute_tool

    llm = get_llm()
    if not hasattr(llm, "complete_with_tools"):
        return None

    # HARNESS/02：用完整分析师方法论 + 循环操作规则组装 system prompt，
    # 而不是一段极简指令。技能目录/上下文/任务清单/长期记忆按需附加（fail-open）。
    try:
        system_prompt = build_loop_system_prompt(state)
    except Exception as exc:  # noqa: BLE001 — prompt assembly must never block analysis
        logger.warning("loop system prompt assembly failed (fallback): %s", exc)
        system_prompt = _SYSTEM
    if not system_prompt or not system_prompt.strip():
        system_prompt = _SYSTEM

    # 运行轨迹记录（agent-loop-run §I.5）：runs/<时间戳>/ 下保存 answer.md + messages.json
    trajectory = RunTrajectory() if _TRAJECTORY_ENABLED else None
    if trajectory is not None:
        trajectory.append({
            "role": "system",
            "content": system_prompt,
            "ts": time.time(),
        })

    try:
        if getattr(settings, "agent_loop_todo_enabled", True):
            seed_todos_from_plan(state)
    except Exception:
        pass

    tool_names = _available_tools(state)
    include_delegate = bool(getattr(settings, "subagent_delegation_enabled", False))
    tools = _openai_tools(tool_names, include_delegate=include_delegate)
    if not tools:
        return None

    max_iter = int(getattr(settings, "agent_loop_max_iterations", 24) or 24)
    repeat_guard = int(getattr(settings, "agent_loop_repeat_guard", _REPEAT_GUARD_DEFAULT) or 0)
    parallel_enabled = bool(getattr(settings, "agent_loop_parallel_tools_enabled", True))
    max_parallel = max(1, int(getattr(settings, "agent_loop_max_parallel_tools", 4) or 4))
    compact_enabled = bool(getattr(settings, "agent_loop_context_compact_enabled", True))
    # PIPELINE-WALL/02：单循环同样受整条流水线墙钟总熔断约束。
    # 真实事故：qoder/auto 在 q_category_orders 上 reflection↔analyst 反复重跑，
    # 24 轮 × ~90s ≈ 36 分钟，远超 pipeline_wall_deadline_s(900)。graph 六节点路径
    # 有墙钟检查，但单循环路径此前完全漏掉——这是"后端还在跑、前端却停止/卡初始化"
    # 的根因之一。这里在**每轮循环开头**检查总墙钟，超限立即 best-effort 交付。
    wall_start = time.monotonic()
    wall_deadline = float(getattr(settings, "pipeline_wall_deadline_s", 0) or 0)
    # 重复工具收敛护栏的状态：当前连续同名数据工具调用名与次数；以及本轮被临时移除的
    # 工具名（仅当轮生效，下一轮恢复——收敛提示注入后给模型一次换路机会）。
    consecutive_tool = ""
    consecutive_count = 0
    disabled_tool: Optional[str] = None
    # mock 脚本 5 轮即可跑完（plan→execute→analyze→reflect→submit），无需 24 轮。
    # 但保留真实 LLM 默认 24 的余量（模型可能中途多调几个数据工具）。
    if settings.use_mock_llm and max_iter < 8:
        max_iter = 8
    goal = (getattr(state.context, "objective", "") if state.context else "") \
        or state.user_query

    def _notify(_snap: Optional[AgentState] = None) -> None:
        if on_step is None:
            return
        try:
            # _snap 参数：iter_executor_all 逐帧传过来的（同一 state 原地演进），
            # 真实数据工具路径忽略它、用外层闭包的 state。两者等价（同一对象）。
            on_step(state)
        except Exception as exc:  # noqa: BLE001 — 逐帧回调故障不影响循环
            logger.debug("agent loop on_step 回调异常（忽略）: %s", exc)

    def _decide(system: str, user: str, tools: list[dict[str, Any]],
                iteration: int = 0) -> dict[str, Any]:
        """单轮 LLM 决策，带有界重试。全部失败则抛出（由外层按 no_action/fail-open 处理）。"""
        last_exc: Exception | None = None
        for attempt in range(LOOP_LLM_RETRIES + 1):
            try:
                return llm.complete_with_tools(
                    system, user, tools, tool_choice="auto", stage="agent_loop",
                )
            except Exception as exc:  # noqa: BLE001 — 网络抖动/限流先重试
                last_exc = exc
                logger.warning("agent loop 第 %d 轮 LLM 调用失败（%d/%d）: %s",
                               iteration, attempt + 1, LOOP_LLM_RETRIES + 1, exc)
        assert last_exc is not None
        raise last_exc

    try:
        for i in range(1, max_iter + 1):
            if wall_deadline > 0:
                elapsed = time.monotonic() - wall_start
                if elapsed >= wall_deadline:
                    state.metadata["agent_loop_wall_deadline_hit"] = {
                        "iteration": i,
                        "elapsed_s": round(elapsed, 1),
                        "deadline_s": wall_deadline,
                    }
                    state.metadata["agent_loop_wall_deadline_message"] = (
                        f"PIPELINE_WALL: 单循环总时长 {elapsed:.0f}s 超过上限 "
                        f"{wall_deadline:.0f}s，提前收尾（多轮 replan / 慢模型叠加）"
                    )
                    logger.warning(
                        "agent loop 第 %d 轮：墙钟 %.0fs 超过上限 %.0fs，提前收尾",
                        i, elapsed, wall_deadline,
                    )
                    if _has_data_evidence(state) and _best_effort_deliver(state):
                        state.metadata["agent_loop"] = {
                            "iterations": i, "ended": "wall_deadline_best_effort",
                        }
                        if trajectory is not None:
                            trajectory.set_final(state.report or "", "wall_deadline_best_effort")
                            trajectory.persist()
                        return state
                    state.status = "FAILED"
                    state.error = state.metadata["agent_loop_wall_deadline_message"]
                    state.metadata["agent_loop"] = {
                        "iterations": i, "ended": "wall_deadline_failed",
                    }
                    if trajectory is not None:
                        trajectory.set_final(state.report or "", "wall_deadline_failed")
                        trajectory.persist()
                    return state
            state.metadata["agent_loop_iteration"] = i
            # HARNESS/02：上下文压缩——旧/大工具结果压成摘要并归档，最近结果保留样本；
            # 压缩诊断写入 metadata（降级可见），模型可用 read_archive 回读完整内容。
            if compact_enabled:
                try:
                    tool_history, compaction_diag = compact_tool_history(state)
                    state.metadata["agent_loop_context_compaction"] = compaction_diag
                except Exception as exc:  # noqa: BLE001 — compaction failure falls back to raw
                    logger.debug("tool history compaction failed (fallback): %s", exc)
                    tool_history, compaction_diag = _render_history(state), None
            else:
                tool_history, compaction_diag = _render_history(state), None
            task_context = {
                "goal": goal,
                "objective": (getattr(state.context, "objective", "") if state.context else "")
                or state.user_query,
                "user_query": state.user_query,
                "tool_history": tool_history,
                # ORCH/01：编排工具调用轨迹（make_plan/execute_plan/... 已调过哪些）。
                # 编排不进 tool_results，mock 脚本据此判断"下一档该挂哪个"。
                "orch_history": _render_orch_history(state),
                "iteration": f"{i}/{max_iter}",
                # ORCH/01：给 MockLLM 单循环脚本的决策输入（真实 LLM 也会看到，
                # 有助于它判断"是否已反思过 / 是否需要交付"）。
                "replan_count": int(getattr(state, "replan_count", 0) or 0),
                "max_replans": int(getattr(state, "max_replans", 2) or 2),
                "reflection_decision": _reflection_decision_value(state),
                "instruction": (
                    "根据历史工具结果，决定下一步：继续调用一个或多个工具收集证据，"
                    f"或调用 {FINISH_TOOL} 交付最终报告。"
                ),
            }
            # HARNESS/02：任务清单 / 已加载技能 / 子 agent 结论 / 证据摘要。
            try:
                todos_text = render_todos(state)
                if todos_text:
                    task_context["todos"] = todos_text
                loaded_skills = render_loaded_skills(state)
                if loaded_skills:
                    task_context["loaded_skills"] = loaded_skills
                subagent_text = render_subagent_results(state)
                if subagent_text:
                    task_context["subagent_results"] = subagent_text
                archive_text = render_archive_reads(state)
                if archive_text:
                    task_context["archive_reads"] = archive_text
                digest = evidence_digest(state)
                if digest:
                    task_context["evidence_digest"] = digest
                    state.metadata["agent_loop_evidence_digest"] = digest
                if compaction_diag and compaction_diag.get("compacted"):
                    task_context["context_compaction"] = {
                        "note": (
                            "旧/大工具结果已压缩以适配上下文；完整内容可用 "
                            f"{READ_ARCHIVE_TOOL} 按 archive_key 回读。"
                        ),
                        "omitted": compaction_diag.get("omitted", 0),
                        "archived_keys": compaction_diag.get("archived_keys", []),
                    }
                if state.metadata.get("goal_judge_replan_reason"):
                    task_context["goal_judge_feedback"] = {
                        "reason": state.metadata.get("goal_judge_replan_reason"),
                        "next_objectives": state.metadata.get("goal_judge_next_objectives") or [],
                        "note": "独立目标判官认为证据尚未充分回答目标；请针对缺口补充取证后再交付。",
                    }
            except Exception as exc:  # noqa: BLE001 — context enrichment is best-effort
                logger.debug("loop context enrichment failed (ignored): %s", exc)
            # 收敛护栏：上一轮刚触发重复工具提示 → 把纠偏指令与"该工具本轮不可用"
            # 注入上下文，明确告诉模型换路或直接交付（纯靠历史它没收敛）。
            if disabled_tool:
                task_context["convergence"] = {
                    "tool": disabled_tool,
                    "note": (
                        f"已连续多次调用 {disabled_tool} 但没有带来新证据。证据可能已经"
                        f"足够——请改用 sql_query 取数、其他工具补充，或直接调用 "
                        f"{FINISH_TOOL} 交付报告。{disabled_tool} 本轮暂不可用。"
                    ),
                }
            if settings.use_mock_llm:
                # MockLLM 报告模板需要 analysis/reflection dict 才能产出与旧流水线
                # 同源的 Markdown；真实 LLM 自己写报告，不需要这俩大字段占上下文。
                if state.analysis is not None:
                    try:
                        task_context["analysis"] = state.analysis.model_dump()
                    except Exception:
                        pass
                if state.reflection is not None:
                    try:
                        task_context["reflection"] = state.reflection.model_dump()
                    except Exception:
                        pass
            # 空名自纠：上一轮端点没回填工具名（推断也失败）时，本轮直接告诉模型
            # "那一步已被跳过 + 本轮真正可用的工具清单"，避免它再猜一个不存在的名字。
            unresolved = state.metadata.pop("agent_loop_unresolved_call", None)
            if unresolved:
                task_context["tool_call_recovery"] = {
                    "note": (
                        "上一步的 tool_call 没有携带可识别的工具名，已被跳过（未执行任何工具）。"
                        f"本轮可用工具只有：{', '.join(unresolved.get('available') or [])}。"
                        "请从这些工具中选择一个并明确其名称；若无需要补充的证据，直接交付。"
                    ),
                }
            user = build_user_message(
                state.user_query, task_context,
                budget_tokens=settings.prompt_budget_tokens,
            )
            # --- ContextEngineering Phase 3 增量（fail-open）-------------------
            # 1. 压缩回读归档：旧 tool_result 超阈值后 archive.save 以内容哈希为 key 保存，
            #    完整正文写入外部归档，state.tool_results 中仅保留 short preview。
            try:
                for tr in state.tool_results:
                    try:
                        d = tr.model_dump() if hasattr(tr, "model_dump") else tr
                    except Exception:
                        continue
                    content = d.get("output") or d.get("content") or ""
                    if isinstance(content, str) and len(content) > 2000:
                        key = _CTX_ARCHIVE.save(content)
                        # 只在 metadata 里记录归档 key，不改动 ToolResult 本身
                        # (保持与现有节点契约一致，fail-open)
                        state.metadata.setdefault("context_engineering_archive", {})[d.get("step_id", "")] = key
            except Exception as exc:  # noqa: BLE001 — fail-open
                logger.debug("context archive 处理异常（忽略）: %s", exc)
            # 2. 必选内容保护：system+state+current 超预算抛 InputTooLong，
            #    不静默丢弃依据。
            try:
                essential_msgs = [
                    {"role": "system", "content": system_prompt},
                    {"role": "system", "content": json.dumps(task_context, ensure_ascii=False)},
                    {"role": "user", "content": state.user_query},
                ]
                view, _diag = _CTX_BUILDER.build(
                    history=[], current_turn={"role": "user", "content": state.user_query},
                    system_msgs=essential_msgs[:2], state_msgs=[],
                )
                state.metadata["context_engineering_view"] = view
            except InputTooLong as exc:
                logger.warning("context_engineering 必选内容保护拦截: %s", exc)
                state.metadata["context_engineering_input_too_long"] = str(exc)[:300]
            except Exception as exc:  # noqa: BLE001 — fail-open
                logger.debug("context_engineering 构建异常（忽略）: %s", exc)
            # -----------------------------------------------------------------
            # 收敛护栏：上一轮刚提示收敛 → 本轮从可选工具里临时移除该重复工具，
            # 迫使模型换路或直接交付（仅当轮；下一轮恢复）。
            turn_tools = (
                [t for t in tools if t["function"]["name"] != disabled_tool]
                if disabled_tool else tools
            )
            disabled_tool = None
            # 收敛护栏/02：临近上限且已有真实数据行 → 只保留"分析→复核→交付"，
            # 逼模型结束检索空转（真实冒烟 q_region_top 在 24 轮里反复 schema/
            # knowledge 检索，从未 analyze）。仍由模型自己决定三步顺序。
            # mock 脚本有固定轮次，不受影响。
            tail = int(getattr(settings, "agent_loop_convergence_tail",
                               _CONVERGENCE_TAIL_DEFAULT) or 0)
            if (tail > 0 and not settings.use_mock_llm and i > max_iter - tail
                    and _has_data_evidence(state)):
                task_context["convergence_tail"] = {
                    "note": ("已有真实数据行，且接近迭代上限。停止 schema/knowledge 检索，"
                             f"依次调用 {ORCH_ANALYZE} → {ORCH_REFLECT} → {FINISH_TOOL}。"),
                }
                user = build_user_message(
                    state.user_query, task_context,
                    budget_tokens=settings.prompt_budget_tokens,
                )
                keep = {ORCH_ANALYZE, ORCH_REFLECT, FINISH_TOOL}
                turn_tools = [t for t in turn_tools if t["function"]["name"] in keep]
                state.metadata["agent_loop_convergence_tail"] = {
                    "iteration": i, "remaining": max_iter - i + 1}
                logger.info("agent loop 第 %d 轮：临近上限且已有数据，收敛到分析/复核/交付", i)
            result = _decide(system_prompt, user, turn_tools, iteration=i)
            calls = result.get("tool_calls") or []
            content = result.get("content") or ""
            finish_reason = result.get("finish_reason")

            # agent-loop-run §I.5：运行轨迹记录——模型回复追加到 messages（含 finish_reason）
            if trajectory is not None:
                trajectory.append({
                    "role": "assistant",
                    "content": content,
                    "tool_calls": calls or None,
                    "finish_reason": finish_reason,
                    "iteration": i,
                    "ts": time.time(),
                })

            # agent-loop-run §I.2/CE-004：只接受 stop 和 tool_calls 两种结束状态，
            # 拒绝截断/被拒输出，避免将不完整输出误当作完整结果。
            if finish_reason is not None and not validate_finish_reason(finish_reason):
                state.metadata["agent_loop_invalid_finish_reason"] = finish_reason
                logger.warning(
                    "agent loop 第 %d 轮：finish_reason=%s 非正常结束（非 stop/tool_calls），拒绝",
                    i, finish_reason,
                )
                if _has_data_evidence(state) and _best_effort_deliver(state):
                    state.metadata["agent_loop"] = {
                        "iterations": i, "ended": "invalid_finish_reason_best_effort",
                    }
                    if trajectory is not None:
                        trajectory.set_final(state.report or "", "invalid_finish_reason_best_effort")
                        trajectory.persist()
                    return state
                state.status = "FAILED"
                state.error = f"agent loop 第 {i} 轮模型输出未正常结束（finish_reason={finish_reason}）"
                state.metadata["agent_loop"] = {"iterations": i, "ended": "invalid_finish_reason"}
                if trajectory is not None:
                    trajectory.set_final(state.report or "", "invalid_finish_reason")
                    trajectory.persist()
                return state

            if not calls:
                # 模型不再调工具：若有内容则视作报告，否则视为放弃
                if content.strip():
                    if _delivery_reflection_gate(state) == "replan":
                        _note_reflection_gate(state)
                        state.metadata["agent_loop_content_held_for_replan"] = True
                        continue
                    if _goal_judge_gate(state) == "replan":
                        _note_reflection_gate(state)
                        state.metadata["agent_loop_content_held_for_replan"] = True
                        continue
                    state.report = content
                    state.status = "REPORT"
                    state.metadata["agent_loop"] = {"iterations": i, "ended": "content"}
                    if trajectory is not None:
                        trajectory.set_final(content, "content")
                        trajectory.persist()
                    return state
                state.status = "FAILED"
                state.error = f"agent loop 第 {i} 轮模型既不调工具也无内容"
                state.metadata["agent_loop"] = {"iterations": i, "ended": "no_action"}
                if trajectory is not None:
                    trajectory.set_final(state.report or "", "no_action")
                    trajectory.persist()
                return state

            # HARNESS/02：一轮可返回多个 tool_call。独立数据工具并发执行（Claude Code
            # 式并行读），编排/控制工具按序执行（它们原地改 state），submit_report 最后处理。
            normalized: list[tuple[int, dict[str, Any], str, dict[str, Any]]] = []
            for idx, raw_call in enumerate(calls):
                if not isinstance(raw_call, dict):
                    continue
                cname = str(raw_call.get("name") or "")
                cargs = raw_call.get("arguments") or {}
                if not isinstance(cargs, dict):
                    cargs = {}
                normalized.append((idx, raw_call, cname, cargs))

            named = [x for x in normalized if x[2]]
            unnamed = [x for x in normalized if not x[2]]

            if unnamed:
                # 端点吞名且推断失败：不派发成失败工具；记录跳过并让下一轮提示可用工具。
                available = [t["function"]["name"] for t in turn_tools]
                skipped = state.metadata.setdefault("agent_loop_skipped_unnamed", [])
                skipped.append(i)
                state.metadata.setdefault("agent_loop_orch_calls", []).append(
                    f"skipped_unnamed_call#{i}"
                )
                state.metadata["agent_loop_unresolved_call"] = {
                    "iteration": i, "available": available,
                }
                logger.info(
                    "agent loop 第 %d 轮：%d 个 tool_call 无工具名，已跳过",
                    i, len(unnamed),
                )

            if not named:
                # 全部空名：沿用熔断逻辑（连续 N 次空转 → best-effort / FAILED）。
                unnamed_streak = state.metadata.get("agent_loop_unnamed_streak", 0) + 1
                state.metadata["agent_loop_unnamed_streak"] = unnamed_streak
                breaker = int(getattr(settings, "agent_loop_unnamed_breaker", 3) or 0)
                if breaker and unnamed_streak >= breaker:
                    state.metadata["agent_loop_unnamed_breaker_tripped"] = {
                        "iteration": i, "streak": unnamed_streak,
                    }
                    logger.warning(
                        "agent loop 连续 %d 次 tool_call 无工具名，熔断（第 %d 轮）",
                        unnamed_streak, i,
                    )
                    if _has_data_evidence(state) and _best_effort_deliver(state):
                        state.metadata["agent_loop"] = {
                            "iterations": i, "ended": "unnamed_breaker_best_effort",
                        }
                        if trajectory is not None:
                            trajectory.set_final(state.report or "", "unnamed_breaker_best_effort")
                            trajectory.persist()
                        return state
                    state.status = "FAILED"
                    state.error = (
                        f"agent loop 连续 {unnamed_streak} 次 tool_call 无工具名，熔断终止"
                    )
                    state.metadata["agent_loop"] = {
                        "iterations": i, "ended": "unnamed_breaker",
                    }
                    if trajectory is not None:
                        trajectory.set_final(state.report or "", "unnamed_breaker")
                        trajectory.persist()
                    return state
                continue

            # 一旦拿到合法工具名，清空空转计数（熔断只针对"连续"空转）。
            state.metadata["agent_loop_unnamed_streak"] = 0

            finish_item = next((x for x in named if x[2] == FINISH_TOOL), None)
            non_finish = [x for x in named if x[2] != FINISH_TOOL]
            control_items = [
                x for x in non_finish
                if _is_orchestration(x[2]) or x[2] in LOOP_CONTROL_TOOLS
            ]
            data_items = [
                x for x in non_finish
                if not (_is_orchestration(x[2]) or x[2] in LOOP_CONTROL_TOOLS)
            ]

            # 1) 编排/控制工具：按模型给出的顺序执行（原地改 state）。
            for _idx, _call, cname, cargs in control_items:
                if _is_orchestration(cname):
                    _run_orchestration(cname, state, on_step=_notify)
                    _orch_calls = state.metadata.setdefault("agent_loop_orch_calls", [])
                    _orch_calls.append(cname)
                    state.metadata["agent_loop_last_orch"] = cname
                else:
                    try:
                        ctrl_result = run_loop_control(cname, cargs, state)
                    except Exception as exc:  # noqa: BLE001 — control failure is feedback
                        ctrl_result = {"ok": False, "error": str(exc)[:300]}
                    state.metadata.setdefault("agent_loop_control_calls", []).append(
                        {"iteration": i, "tool": cname, "ok": bool(ctrl_result.get("ok"))}
                    )
                    state.metadata.setdefault("agent_loop_orch_calls", []).append(cname)
                    state.metadata["agent_loop_last_orch"] = cname

            # 2) 真实数据工具：独立调用可并发；结果按模型给出的顺序落盘。
            if data_items:
                multi = len(data_items) > 1
                step_ids = [
                    f"loop_s{i}" if not multi else f"loop_s{i}_{j + 1}"
                    for j in range(len(data_items))
                ]
                if parallel_enabled and multi:
                    workers = min(max_parallel, len(data_items))
                    state.metadata["agent_loop_parallel"] = {
                        "iteration": i,
                        "tools": [cname for _idx, _call, cname, _args in data_items],
                        "workers": workers,
                    }
                    # 每个任务复制一份 contextvars（RBAC principal / trace 上下文），
                    # 否则工作线程里 current_principal() 会丢身份，权限门禁误拒。
                    contexts = [contextvars.copy_context() for _ in data_items]
                    with ThreadPoolExecutor(max_workers=workers) as pool:
                        futures = [
                            pool.submit(
                                ctx.run, execute_tool, sid, cname, cargs,
                                session_id=state.session_id,
                            )
                            for ctx, sid, (_idx, _call, cname, cargs) in zip(
                                contexts, step_ids, data_items)
                        ]
                        results = [fut.result() for fut in futures]
                else:
                    results = [
                        execute_tool(sid, cname, cargs, session_id=state.session_id)
                        for sid, (_idx, _call, cname, cargs) in zip(step_ids, data_items)
                    ]

                for (idx, raw_call, cname, cargs), step_id, tr in zip(
                        data_items, step_ids, results):
                    state.tool_results.append(tr)
                    state.current_step_index = i

                    # agent-loop-run §I.3：工具结果以 role:tool + tool_call_id 关联写回。
                    call_id = raw_call.get("id") or raw_call.get("tool_call_id") or step_id
                    if trajectory is not None:
                        trajectory.append({
                            "role": "tool",
                            "tool_call_id": call_id,
                            "content": json.dumps(
                                {"status": tr.status, "output": tr.output, "error": tr.error},
                                ensure_ascii=False,
                            ),
                            "tool": tr.tool,
                            "iteration": i,
                            "ts": time.time(),
                        })

                    # 收敛护栏：统计连续同名数据工具；达阈值则提示收敛 + 下一轮临时移除。
                    if cname == consecutive_tool:
                        consecutive_count += 1
                    else:
                        consecutive_tool, consecutive_count = cname, 1
                    if repeat_guard > 0 and consecutive_count >= repeat_guard:
                        disabled_tool = cname
                        state.metadata["agent_loop_convergence_nudge"] = {
                            "iteration": i, "tool": cname, "repeat": consecutive_count,
                        }
                        logger.info(
                            "agent loop 第 %d 轮：%s 已连续调用 %d 次，提示收敛并临时禁用该工具",
                            i, cname, consecutive_count,
                        )
                    _notify()

            # 3) 交付：放在本轮其它工具执行之后，保证报告能看到最新证据。
            if finish_item is not None:
                _idx, _call, _cname, cargs = finish_item
                _apply_submit_metadata(state, cargs)
                if _delivery_reflection_gate(state) == "replan":
                    # 反思要求补证据：不交付半成品，回到循环让模型按 REPLAN 重新取证。
                    _note_reflection_gate(state)
                    logger.info("agent loop 第 %d 轮：交付前 Reflection 判 REPLAN，拦截交付", i)
                    continue
                if _goal_judge_gate(state) == "replan":
                    _note_reflection_gate(state)
                    logger.info("agent loop 第 %d 轮：交付前 Goal Judge 判未达成，拦截交付", i)
                    continue
                state.report = str(cargs.get("report") or content or "")
                state.status = "REPORT"
                state.metadata["agent_loop"] = {"iterations": i, "ended": FINISH_TOOL}
                if trajectory is not None:
                    trajectory.set_final(state.report, FINISH_TOOL)
                    trajectory.persist()
                _persist_ace_experience(state, f"agent_loop_finish_{state.session_id}_{i}")
                logger.info("agent loop 在第 %d 轮交付报告", i)
                return state

        # 迭代耗尽：有真实数据证据 → 兜底交付（分析 + 报告，降级但不"异常终止"）；
        # 完全没有数据证据才判 FAILED。
        ended = "max_iterations"
        if _has_data_evidence(state):
            if _delivery_reflection_gate(state) == "replan":
                # 额度耗尽前的最后反思仍要求 REPLAN 但已无迭代可用：按 best-effort
                # 交付，同时把反思结论留在 state.reflection 供报告/eval 读取。
                state.metadata["agent_loop_replan_at_max_iter"] = True
        if _has_data_evidence(state) and _best_effort_deliver(state):
            ended = "max_iterations_best_effort"
            logger.info("agent loop 迭代耗尽但有数据，已 best-effort 交付报告")
        else:
            state.status = "FAILED"
            state.error = f"agent loop 达到最大迭代数（{max_iter}）未交付报告"
        state.metadata["agent_loop"] = {"iterations": max_iter, "ended": ended}
        if trajectory is not None:
            trajectory.set_final(state.report or "", ended)
            trajectory.persist()
        # --- Self-evolving Phase 6 增量：ACE 经验增量（fail-open）---
        try:
            _ACE_STORE.add(
                title=f"agent_loop_maxiter_{state.session_id}",
                content=state.report or "",
                source_trace=[
                    tr.model_dump() if hasattr(tr, "model_dump") else tr
                    for tr in state.tool_results
                ],
                status="pending",
            )
        except Exception as exc:  # noqa: BLE001 — fail-open
            logger.debug("ACE 经验持久化异常（忽略）: %s", exc)
        # -----------------------------------------------------------
        return state
    except Exception as exc:  # noqa: BLE001 — fail-open：循环故障交回现有流水线
        logger.warning("agent loop 异常（fail-open，回落现有流水线）: %s", exc)
        state.metadata["agent_loop_error"] = str(exc)[:300]
        if trajectory is not None:
            trajectory.set_final(state.report or "", "exception")
            trajectory.persist()
        return None
