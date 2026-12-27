"""LLM gateway with circuit-breaker / fallback behaviour.

The agent orchestration only needs one capability from the model layer:
``complete(system, user, stage, json_mode) -> str``. Two implementations are
provided:

* ``OpenAILLM``  – talks to any OpenAI-compatible chat endpoint (OpenAI,
  DeepSeek, Mistral, vLLM, local llama.cpp, ...). Used in production.
* ``MockLLM``    – deterministic, offline responder used when no API key is
  configured (or ``MOCK_LLM=1``). It emits schema-valid JSON for every stage so
  the entire pipeline can be exercised end-to-end with real tool execution.

Failures against the remote endpoint are retried with exponential backoff
(tenacity) and, after exhaustion, fall back to ``MockLLM`` so the service
stays available instead of hard-failing a request.
"""
from __future__ import annotations

import collections
import json
import logging
import os
import random
import re
import threading
from datetime import datetime, timezone
from typing import Any, Callable, Iterator, Optional

from ...config import Settings, get_settings
from . import token_budget
from .circuit_breaker import CircuitBreaker, CircuitOpenError
from .token_budget import SessionTokenBudgetExceeded

logger = logging.getLogger("da.llm")

Stage = str  # "context" | "planner" | "executor" | "analyst" | "reflection" | "reporter"

# HTTP 状态码：无意义重试只会拖慢请求（402=欠费、401/403=鉴权、4xx=参数错）。
# 触发即快速失败→降级或上抛，而不是 tenacity 退避重试数轮。
_NON_RETRYABLE_HTTP = {400, 401, 402, 403, 404, 413, 422}

# 502/504：上游网关处理能力不足（实测 dsh 端点对约 23k 超长 system 返回 502）。
# 重试 5 次 + 指数退避会累积 78s 才 fallback，用户体验是"卡死"。但 502 也可能是
# 瞬时上游抖动，**保留单次重试**（而非 0 次），避免误伤瞬态。达到阈值后按
# ``_retryable_gateway`` 判定为快速失败。
_GATEWAY_ONCE_RETRY = {502, 504}

# 429/503 是**上游共享池限流**，短退避几乎必失败：必须尊重 Retry-After 并给足间隔。
_PROVIDER_ROUTING_HOSTS = ("openrouter.ai",)


class LLMDeadlineExceeded(Exception):
    """LLM 调用超出**墙钟**预算（与传输层 timeout 无关）。

    存在的理由：httpx 的 **read timeout 会在每次收到数据块时重置**。上游只要周期性
    吐 keep-alive 字节（网关/反代很常见），`timeout=` 就**永不触发**——
    2026-09-14 实测：进程在 analyst 的 LLM 调用上挂了 **>3 小时**（CPU=0s，等 I/O），
    而配置是 `LLM_TIMEOUT_S=300` + 5 次重试。

    **不可重试**（见 `_non_retryable`）：重试一个已挂起的调用只会把 deadline 乘上次数。
    """


def _call_with_deadline(fn: Callable[[], Any], deadline_s: float) -> Any:
    """在**墙钟**预算内执行 ``fn``；超时抛 :class:`LLMDeadlineExceeded`。

    实现方式与 `rag/reranker` 的嵌入加载预算一致：daemon 线程 + ``join(deadline)``。
    ``deadline_s <= 0`` → 关闭兜底（退回 SDK timeout 的旧行为，便于排障）。

    ⚠️ **超时后工作线程仍在后台跑**（Python 无法强杀线程）。这是**有意的取舍**：
    宁可漏一个线程 + 一条半开连接，也不能让整条流水线被永久占住。
    """
    value = deadline_s if deadline_s and deadline_s > 0 else 0.0
    if value <= 0:
        return fn()
    holder: dict[str, Any] = {}

    def _run() -> None:
        try:
            holder["v"] = fn()
        except BaseException as exc:  # noqa: BLE001 — intentional:re-raise-in-caller
            holder["e"] = exc

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    t.join(value)
    if t.is_alive():
        logger.error("LLM 调用超出墙钟预算 %.0fs，判定为挂起并放弃等待"
                     "（工作线程仍在后台，可能持有一条半开连接）", value)
        raise LLMDeadlineExceeded(f"LLM call exceeded wall-clock deadline {value:.0f}s")
    if "e" in holder:
        raise holder["e"]
    return holder.get("v")


def _non_retryable(exc: BaseException) -> bool:
    if isinstance(exc, (LLMDeadlineExceeded, SessionTokenBudgetExceeded)):
        # **都不重试**：挂起重试只会把墙钟预算乘上次数；
        # token 熔断重试也不会让预算变多。
        return True
    status = getattr(exc, "status_code", None)
    return isinstance(status, int) and status in _NON_RETRYABLE_HTTP


def _retryable_gateway(exc: BaseException, attempt: int) -> bool:
    """网关类错误（502/504）只重试一次，之后快速失败。

    ``attempt`` 从 1 起（tenacity 的 retry_state.attempt_number）。返回 True 表示
    本次失败值得再试一次；返回 False 表示已试过、交给快速失败路径。
    """
    status = getattr(exc, "status_code", None)
    if not (isinstance(status, int) and status in _GATEWAY_ONCE_RETRY):
        return True
    return attempt == 1


def _is_rate_limited(exc: BaseException) -> bool:
    """429 / 503：免费共享池限流，值得更耐心的退避重试。"""
    status = getattr(exc, "status_code", None)
    if status in (429, 503):
        return True
    text = str(exc)
    return "429" in text and "rate" in text.lower()


def _is_model_gone(exc: BaseException) -> bool:
    """模型 slug 已下架/不存在（404）。

    免费模型池的 slug **随时会被下架**（实测：原 `minimax/minimax-m3:free`
    变成"paid only"，再调就是 404 `This model is unavailable for free`）。
    这类失败是**永久性**的：对同一个 slug 重试/退避毫无意义，必须直接换下一个。
    """
    if getattr(exc, "status_code", None) == 404:
        return True
    text = str(exc)
    return ("No endpoints found" in text) or ("unavailable for free" in text) \
        or ("model not found" in text.lower())


def _is_account_level(exc: BaseException) -> bool:
    """账号级永久错误：402 欠费 / 401、403 鉴权。

    这类错误**与具体模型无关**——换哪个模型都会同样失败。因此遇到它时
    遍历整个回退链纯属浪费（真实场景：5 个备用模型 × 6 次重试 = 30 次无谓请求）。
    识别出来直接**整链快速失败**，不要换模型。
    """
    return getattr(exc, "status_code", None) in (401, 402, 403)


def _config_error(exc: BaseException) -> bool:
    """**配置类**错误：400 参数/模型 ID 非法、404 模型已下架、422 语义错误。

    这类错误说明"这条配置写错了"，**不代表上游服务不可用**，因此：
    - 换下一个候选是对的（`_complete_chain` 已在做，并记忆 `_gone_models`）；
    - 但**绝不能计入熔断器**——否则一个写错的模型名在 5 次之后会把整条服务
      静默降级成 Mock（2026-09-12 真实评测实测：7 条用例里 6 条因此退化）。
    """
    return getattr(exc, "status_code", None) in (400, 404, 422)


def _infer_tool_name_from_args(tools: list[dict[str, Any]], args: dict[str, Any]) -> str:
    """按参数结构反推工具名（兜底：端点把 ``function.name`` 吞成空串时用）。

    打分口径：参数键与该工具 schema ``properties`` 的交集大小为主，
    ``required`` 全部命中额外加权；同分取**声明顺序靠前**的那个（稳定、可预测）。
    一个键都对不上则返回空串——宁可让上层显式报“未知工具”，
    也不瞎猜一个无关工具去执行。
    """
    if not args or not isinstance(tools, list):
        return ""
    keys = set(args.keys())
    best_name, best_score = "", 0
    for spec in tools:
        fn = (spec or {}).get("function") or {}
        name = fn.get("name") or ""
        if not name:
            continue
        params = fn.get("parameters") or {}
        props = set((params.get("properties") or {}).keys())
        required = set(params.get("required") or [])
        score = len(keys & props)
        if required and required <= keys:
            score += len(required)
        if score > best_score:
            best_name, best_score = name, score
    return best_name


# 端点吞掉 ``function.name`` 且参数为 ``{}`` 时（编排工具参数本就为空，无结构可推），
# 只剩模型 content 里自述的意图可依据。按工具名/描述 + 中文意图关键词打分，
# 每个工具配一组"意图短语"——宁可判不出（返回空串）也不误派到写操作。
_INTENT_KEYWORDS: dict[str, tuple[str, ...]] = {
    "make_plan": ("分析计划", "生成计划", "制定计划", "重规划", "重新规划", "分析步骤",
                  "规划分析", "先规划", "规划下一步",
                  "make a plan", "create a plan", "generate a plan", "replan",
                  "an analysis plan", "a plan for the analysis",
                  "planning the analysis", "plan the analysis",
                  "generate the plan", "create the plan", "draft a plan",
                  "creating an analysis plan", "create an analysis plan",
                  "making a plan", "make a plan to", "start by creating",
                  "start by making a plan", "structured analysis plan"),
    "execute_plan": ("执行计划", "运行计划", "执行数据步骤", "执行步骤", "开始执行",
                     "execute the plan", "run the plan", "execute plan",
                     "executing the analysis plan", "execute the analysis plan",
                     "run the analysis plan", "running the analysis plan",
                     "now run", "let's run", "lets run"),
    "analyze_findings": ("归纳发现", "分析结果", "总结发现", "整理发现", "归纳结论",
                         "巩固证据", "整理证据", "归纳成结构化发现", "结构化发现",
                         "analyze findings", "summarize findings", "synthesize",
                         "draw conclusions", "summarize the results",
                         "consolidate the collected evidence", "consolidate evidence",
                         "collected evidence into", "evidence into structured findings"),
    "reflect_quality": ("质量复核", "质量检查", "反思", "复核结果", "review the quality",
                        "reflect", "quality check", "validate findings"),
    "submit_report": ("交付报告", "生成报告", "最终报告", "提交报告", "写出报告",
                      "submit report", "final report", "write the report",
                      "produce the report", "present the report"),
    "schema_search": ("搜索表结构", "查找表", "发现表", "schema search", "find tables",
                      "discover tables", "look up the schema", "explore the schema",
                      "exploring what data", "explore what data", "what data is available",
                      "available data", "look at the data available", "check what data",
                      "list tables", "inspect the schema",
                      # 真实 dsh/minimax 原句改写："I'll start by understanding what data is available"
                      "understanding what data", "understand what data",
                      "what data we have", "what data is there",
                      "reviewing what data", "review what data is available",
                      "start by reviewing what data", "data available for this analysis"),
    "knowledge_search": ("检索知识", "查询口径", "知识库", "search knowledge",
                         "look up knowledge", "business definitions"),
    "dataset_profile": ("数据画像", "表画像", "profile the data", "profile dataset",
                        "data profile", "profile the table", "inspect the data",
                        "data quality", "check the data"),
    "sql_query": ("查询数据", "执行sql", "run sql", "execute sql", "query the data",
                  "run a query", "run the query", "write a query", "write the sql"),
    "python_analysis": ("python 分析", "运行代码", "计算", "run python",
                        "python analysis", "run some code"),
    "freeform": ("自由查询", "freeform", "ad-hoc", "ad hoc query"),
}


def _infer_tool_name_from_text(text: str, tools: list[dict[str, Any]]) -> str:
    """按模型 content 里的自述意图反推工具名（仅用于名字为空 + 参数为空的情形）。

    打分口径：``_INTENT_KEYWORDS`` 中与工具名匹配的短语按**字符长度**累加（长短语
    更具体，如 "executing the analysis plan" 胜过 "an analysis plan"），工具声明里
    的描述文本包含该短语再 +1；同分取声明顺序靠前。只做短语匹配、不做模糊近似——
    宁可判不出（返回空串）也不误派到写操作。只考虑当前 ``tools`` 里声明过的工具，
    本轮不可用的工具绝不会被派出去。
    """
    if not text or not isinstance(tools, list):
        return ""
    low = text.lower()
    best_name, best_score = "", 0
    for spec in tools:
        fn = (spec or {}).get("function") or {}
        name = fn.get("name") or ""
        if not name:
            continue
        desc = str(fn.get("description") or "").lower()
        phrases = _INTENT_KEYWORDS.get(name, ())
        score = 0
        for phrase in phrases:
            p = phrase.lower()
            if p in low:
                score += len(p)
                if p in desc:
                    score += 1
        if score > best_score:
            best_name, best_score = name, score
    return best_name


def _retry_after_s(exc: BaseException) -> Optional[float]:
    """从上游异常里尽力抽取 Retry-After 秒数。

    优先级：HTTP ``Retry-After`` 头（标准位置）→ 错误 message 文本里的
    "retry after N seconds"（OpenRouter 常这么写）。
    """
    resp = getattr(exc, "response", None)
    headers = getattr(resp, "headers", None)
    if headers is not None:
        try:
            raw = (headers.get("retry-after") or headers.get("Retry-After")
                   or headers.get("x-ratelimit-reset-requests"))
            if raw:
                return max(0.0, float(str(raw).strip()))
        except Exception:  # pragma: no cover - header 格式异常不影响主流程
            pass
    m = re.search(r"retry[-\s]?after[^0-9]{0,12}(\d+(?:\.\d+)?)\s*(?:s|sec|seconds)?",
                  str(exc), re.IGNORECASE)
    if m:
        return max(0.0, float(m.group(1)))
    return None


def provider_routing_body(settings: Settings) -> Optional[dict[str, Any]]:
    """OpenRouter provider 动态路由参数：让上游自动挑不拥堵/低价/低延迟的 provider。

    非 OpenRouter 端点对该字段无感（会被忽略或直接 400），因此只在
    ``llm_base_url`` 指向 openrouter.ai 时才注入，避免误伤自建/官方端点。
    """
    if not any(h in (settings.llm_base_url or "") for h in _PROVIDER_ROUTING_HOSTS):
        return None
    routing: dict[str, Any] = {
        "allow_fallbacks": bool(settings.provider_allow_fallbacks),
    }
    sort = (settings.provider_sort or "").strip().lower()
    if sort in {"price", "throughput", "latency"}:
        routing["sort"] = sort
    only = list(settings.llm_provider_only or [])
    ignore = list(settings.llm_provider_ignore or [])
    if only:
        routing["only"] = only
    if ignore:
        routing["ignore"] = ignore
    return routing


def _extra_body(settings: Settings) -> Optional[dict[str, Any]]:
    """openai SDK 的 ``extra_body``：承载 provider 路由等非标准字段。

    - ``provider``：OpenRouter 专有，仅在 base_url 指向 openrouter.ai 时注入；
    - ``reasoning_effort``：**推理模型**的思考预算（none/low/medium/high）。
      实测（glm-5.3，8k prompt）：默认一次调用把 15352/16384 token 花在 reasoning 上、
      正文被截断（`finish=length`）、单次 504s；设 `none` 后 reasoning 降到 ~41 token、
      单次 10s。**推理预算是"能不能用"的开关，不是优化项**。
      留空 = 不注入（默认行为不变，非推理模型不受影响）。
    """
    extra: dict[str, Any] = {}
    routing = provider_routing_body(settings)
    if routing:
        extra["provider"] = routing
    effort = (settings.llm_reasoning_effort or "").strip().lower()
    if effort:
        extra["reasoning_effort"] = effort
    return extra or None


def _rate_limit_wait_s(settings: Settings, exc: BaseException, attempt: int = 1) -> float:
    """限流退避秒数：不早于 Retry-After，按下限指数放大，封顶 90s。"""
    base = settings.llm_rate_limit_wait_s or 3.0
    floor = max(base, _retry_after_s(exc) or 0.0)
    grown = floor * (2 ** max(0, attempt - 1))
    return float(min(max(90.0, floor), grown))


def _backoff_for(settings: Settings) -> Any:
    """构造 tenacity ``wait=`` 策略：``(retry_state) -> float`` 秒数。

    ⚠️ 踩坑：tenacity 的 ``DoSleep`` 是 ``float`` 的子类，``wait`` 返回的**必须
    是秒数**。早先写成"返回 ``wait_exponential`` 对象"的链式 wait，触发
    ``float() argument must be a string or a real number, not 'wait_exponential'``
    —— wait 对象不是 float，无法构造 DoSleep。
    """
    from tenacity import wait_exponential

    light = wait_exponential(multiplier=1.5, min=2, max=20)

    def _inner(retry_state: Any) -> float:
        exc: BaseException = RuntimeError("retry")
        try:
            outcome = getattr(retry_state, "outcome", None)
            # tenacity 里 outcome 是**属性**；但传入自定义对象时可能是方法 → 兜底调用。
            if callable(outcome):
                outcome = outcome()
            if outcome is not None:
                exc = outcome.exception() or exc
        except Exception:
            pass
        try:
            if _is_rate_limited(exc):
                attempt = getattr(retry_state, "attempt_number", 1) or 1
                return _rate_limit_wait_s(settings, exc, int(attempt))
            return float(light(retry_state))
        except Exception:
            # retry_state 结构异常 / 上游异常无法判定 → 轻量固定退避，绝不炸
            return 2.0

    return _inner


class LLMError(RuntimeError):
    pass


# --------------------------------------------------------------------------- #
# Fallback tracking (TDD integrity + runtime visibility)
#
# ``fallback_occurred`` lets tests assert that no real-LLM call silently
# degraded to MockLLM ("fake green"). Reset together with the client cache.
#
# DEGRADE/01：降级还必须对**运行态**可见——事件带 run_id 归因、
# 记录最近一次调用结果，供 /health 与 /chat/analyze 透出，
# 避免 D18 那种"配置 true、实际全程 mock 兜底，对外一切正常"。
# --------------------------------------------------------------------------- #
_MAX_ERROR_LEN = 300  # 402 body 很长，不能整段回给前端
_MAX_FALLBACK_EVENTS = 100  # ARCH/08: 有界队列，防止内存泄漏
_fallback_events: collections.deque[dict[str, Any]] = collections.deque(maxlen=_MAX_FALLBACK_EVENTS)
_llm_state: dict[str, Any] = {"last_degraded": False}


def record_fallback(stage: Stage, error: Any) -> None:
    run_id = None
    try:  # 归因到当前 trace 上下文（无上下文时为 None，仍记入全量事件）
        from ..observability.tracing import current_run_id

        run_id = current_run_id()
    except Exception:
        run_id = None
    _fallback_events.append({
        "stage": stage,
        "error": str(error)[:_MAX_ERROR_LEN],
        "run_id": run_id,
        "ts": datetime.now(timezone.utc).isoformat(),
    })
    _llm_state["last_degraded"] = True
    # D44：降级率是本项目最该盯的 SLI（"降级必须可见"的另一半是"可被大盘统计"）。
    # 此前只有进程内 `fallback_events()`，多副本下不聚合、也不进 /metrics。
    try:
        from ..observability.metrics import metrics as _m

        _m.inc("llm_fallbacks_total")
    except Exception:
        pass


def record_llm_success() -> None:
    """真实调用成功 → 清除"最近一次降级"标记（降级是**当前**状态，不是历史）。"""
    _llm_state["last_degraded"] = False


def fallback_events(run_id: Optional[str] = None) -> list[dict[str, Any]]:
    """降级事件。``run_id`` 给定则只返回该次运行的事件（缺省返回全部，向后兼容）。"""
    if run_id is None:
        return list(_fallback_events)
    return [e for e in _fallback_events if e.get("run_id") == run_id]


def fallback_occurred() -> bool:
    return bool(_fallback_events)


def llm_last_degraded() -> bool:
    """最近一次真实 LLM 调用是否降级（观测值；与配置值 ``use_mock_llm`` 区分）。"""
    # Configured-Mock is an intentional choice, never degradation (DEGRADE/01).
    # Defense-in-depth: even if someone later calls record_fallback() on the
    # configured-Mock path, /health still will not misreport it as degraded.
    from ...config import get_settings

    if get_settings().use_mock_llm:
        return False
    return bool(_llm_state.get("last_degraded"))


def reset_fallback_events() -> None:
    _fallback_events.clear()
    _llm_state["last_degraded"] = False


class BaseLLM:
    def complete(
        self,
        system: str,
        user: str,
        stage: Stage = "",
        json_mode: bool = False,
        temperature: Optional[float] = None,
    ) -> str:
        """Guard entry point: sanitize → harden → dispatch to ``_do_complete``.

        Fail-open: any guard error passes original ``system``/``user`` through.
        """
        from .guard import PromptGuard, set_guard_ctx
        from ...config import get_settings

        settings = get_settings()
        result = None
        hardened_system = system  # fallback if harden fails
        # try 只包 PromptGuard 的 prepare 段；`_do_complete` 在 try 外，
        # 其异常向上传播（由 tenacity/circuit_breaker 按错误码决定重试还是 fail-fast）。
        # 此前 try 包住 _do_complete 会误把网络/402/500 当 guard 异常吞掉并重试一次，
        # 导致 LLM 调用次数翻倍（ref: tests/test_retry_policy.py root-cause）。
        try:
            if getattr(settings, "prompt_guard_enabled", True) and user:
                result = PromptGuard.sanitize_user_input(user, stage or "")
                hardened_system = PromptGuard.harden_system_prompt(system, result)
        except Exception as exc:  # noqa: BLE001 — intentional:fail-open-guard
            logger.warning("PromptGuard 异常，fail-open 放行: %s", exc)
        set_guard_ctx(result)
        if result is not None:
            return self._do_complete(
                hardened_system, result.text, stage, json_mode, temperature,
            )
        return self._do_complete(system, user, stage, json_mode, temperature)

    def complete_with_tools(
        self,
        system: str,
        user: str,
        tools: list[dict],
        tool_choice: Any = "auto",
        stage: Stage = "",
        temperature: Optional[float] = None,
    ) -> dict[str, Any]:
        """Native function-calling (protocol-level ``tools=`` / ``tool_choice=``).

        Returns ``{"tool_calls": [{name, arguments}], "content": str}``; on models/
        endpoints without function-calling support the subclass raises and callers
        fall back to JSON-mode planning. MockLLM overrides with a deterministic reply.
        """
        return self._do_complete_with_tools(
            system, user, tools, tool_choice, stage, temperature,
        )

    def _do_complete_with_tools(
        self,
        system: str,
        user: str,
        tools: list[dict],
        tool_choice: Any,
        stage: Stage,
        temperature: Optional[float],
    ) -> dict[str, Any]:
        raise NotImplementedError

    def _do_complete(
        self,
        system: str,
        user: str,
        stage: Stage = "",
        json_mode: bool = False,
        temperature: Optional[float] = None,
    ) -> str:
        """Actual LLM dispatch — subclass hook."""
        raise NotImplementedError

    def vision(
        self,
        system: str,
        user: str,
        image_paths: list[str],
        stage: Stage = "vision",
        json_mode: bool = False,
        temperature: Optional[float] = None,
    ) -> str:
        """P2-2：多模态（视觉）补全。``image_paths`` 为本地图片绝对路径列表。

        默认实现不支多模态；子类（OpenAILLM）覆盖。MockLLM 覆盖为离线响应。
        """
        raise NotImplementedError


class OpenAILLM(BaseLLM):
    def __init__(self, settings: Settings) -> None:
        try:
            from openai import OpenAI  # lazy import – keep deps optional at boot
        except ImportError as exc:  # pragma: no cover
            raise LLMError("openai package not installed") from exc
        self._client = OpenAI(api_key=settings.llm_api_key or "sk-not-configured", base_url=settings.llm_base_url)
        self._settings = settings
        self._breaker = CircuitBreaker(
            failure_threshold=settings.cb_failure_threshold,
            recovery_timeout_s=settings.cb_recovery_timeout_s,
        )

    # ------------------------------------------------------------------ #
    # 低层调用：一次「单模型 × 多模态内容」的请求（带熔断 + 限流感知退避）
    # ------------------------------------------------------------------ #
    def _call_model(
        self,
        *,
        model: str,
        system: str,
        content: Any,
        stage: Stage,
        json_mode: bool,
        temperature: Optional[float],
        tools: Optional[list[dict[str, Any]]] = None,
        tool_choice: Any = "auto",
        usage: Optional[dict[str, int]] = None,
        extra_body_override: Optional[dict[str, Any]] = None,
    ) -> str:
        from tenacity import retry, stop_after_attempt

        extra_body = (
            extra_body_override
            if extra_body_override is not None
            else _extra_body(self._settings)
        )

        # 网关类错误（502/504）只重试一次；其余按 _non_retryable 判定。
        # 用自定义谓词而非 retry_if_exception：需要访问 attempt_number 区分
        # "第一次失败（可再试）" 与 "重试后再失败（快速失败）"。
        def _should_retry(state: Any) -> bool:
            exc = state.outcome.exception() if state.outcome else None
            if exc is None:
                return False
            if _non_retryable(exc):
                return False
            return _retryable_gateway(exc, getattr(state, "attempt_number", 1) or 1)

        @retry(
            stop=stop_after_attempt(self._settings.llm_max_retries),
            wait=_backoff_for(self._settings),
            retry=_should_retry,
            reraise=True,
        )
        def _call() -> str:
            kwargs: dict[str, Any] = dict(
                model=model,
                temperature=temperature if temperature is not None else self._settings.llm_temperature,
                max_tokens=self._settings.llm_max_tokens,
                timeout=self._settings.llm_timeout_s,
                response_format={"type": "json_object"} if (json_mode and not tools) else None,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": content},
                ],
            )
            # TOOL/01：原生 function-calling。``tools`` 非空时透传协议层参数；
            # 协议要求 tools 与 response_format=json_object 互斥，故上面已关掉 json 模式。
            if tools:
                kwargs["tools"] = tools
                kwargs["tool_choice"] = tool_choice
            if extra_body:
                kwargs["extra_body"] = extra_body
            # D43：调用**之前**检查单会话 token 预算（拒绝下一次，而非事后报警）。
            # 放在重试内部：每一轮重试都要重新过闸，否则重试风暴可以绕过熔断。
            token_budget.check_and_reserve(self._settings.session_token_budget)
            # D40：SDK 的 `timeout=` 兜不住"半开连接 + 周期性心跳"（read timeout 被重置），
            # 故再套一层**与传输无关的墙钟**。见 `_call_with_deadline` 的说明。
            resp = _call_with_deadline(
                lambda: self._client.chat.completions.create(**kwargs),
                deadline_s=self._settings.llm_hard_deadline_s)
            u = getattr(resp, "usage", None)
            if u is not None:
                prompt_n = int(getattr(u, "prompt_tokens", 0) or 0)
                completion_n = int(getattr(u, "completion_tokens", 0) or 0)
                if usage is not None:
                    usage["prompt"] = prompt_n
                    usage["completion"] = completion_n
                # D43：**记账不依赖调用方是否要 usage**。此前写在 `usage is not None` 里面，
                # 于是不传 usage 的路径（如 judge）烧了 token 却从不计数 →
                # 熔断永远不会触发。测试 `test_call_model_refuses_after_budget` 当场抓到。
                token_budget.record(prompt_n + completion_n)
            msg = resp.choices[0].message
            # tools 模式返回完整 message，调用方需读取 msg.tool_calls / msg.content
            return msg if tools else (msg.content or "")

        # Circuit breaker around the (internally-retried) call:
        # success → close/reset; failure → count; OPEN → skip network fast.
        # **配置类错误不计入熔断**（写错的模型 ID 不该拖垮整条服务，见 _config_error）
        return self._breaker(_call, count_failure=lambda exc: not _config_error(exc))

    def _record_usage(self, usage: dict[str, int]) -> None:
        if usage:
            from ...infrastructure.observability.tracing import record_tokens

            record_tokens(usage.get("prompt", 0), usage.get("completion", 0))

    # ------------------------------------------------------------------ #
    # 动态模型回退链：主模型被限流/失败时，按序自动尝试备用模型
    # ------------------------------------------------------------------ #
    def _model_chain(self, primary: str) -> list[str]:
        """主模型在前，其后是按配置追加的备用模型（去重、去空、跳过主模型本身）。"""
        chain: list[str] = []
        for m in [primary, *_fallback_models(self._settings)]:
            m = (m or "").strip()
            if m and m not in chain:
                chain.append(m)
        return chain or [primary]

    def _do_complete(
        self,
        system: str,
        user: str,
        stage: Stage = "",
        json_mode: bool = False,
        temperature: Optional[float] = None,
    ) -> str:
        try:
            return self._complete_chain(
                system=system, content=user, stage=stage,
                json_mode=json_mode, temperature=temperature,
            )
        except Exception as exc:
            if isinstance(exc, CircuitOpenError):
                logger.error("LLM circuit open (%s); skipping network call: %s", stage, exc)
            if self._settings.llm_no_fallback:
                logger.error("LLM call failed (%s) and LLM_NO_FALLBACK is set; re-raising", stage)
                raise
            # DEGRADE/01：降级用 error 级（可被告警规则捕获），不再"悄悄 warning 一下"
            logger.error("LLM call failed (%s); falling back to mock: %s", stage, exc)
            record_fallback(stage, exc)
            return MockLLM()._do_complete(system, user, stage, json_mode, temperature)

    def _do_complete_with_tools(
        self,
        system: str,
        user: str,
        tools: list[dict[str, Any]],
        tool_choice: Any = "auto",
        stage: Stage = "",
        temperature: Optional[float] = None,
    ) -> dict[str, Any]:
        """原生 function-calling 实现（TOOL/01）。

        返回 ``{"tool_calls": [{name, arguments}], "content": str}``；
        失败时沿用 ``_do_complete`` 的降级策略（mock + record_fallback），
        mock 侧返回空 tool_calls，由上层回退到自研 JSON 计划器。
        """
        import json as _json

        def _parse(msg: Any) -> tuple[list[dict[str, Any]], bool]:
            """解析 tool_calls；返回 (calls, has_unnamed)——has_unnamed 表示
            存在名字为空且 content 也无法推断的调用（需补名重试）。"""
            calls: list[dict[str, Any]] = []
            has_unnamed = False
            for tc in (getattr(msg, "tool_calls", None) or []):
                fn = getattr(tc, "function", None)
                name = getattr(fn, "name", "") or ""
                raw_args = getattr(fn, "arguments", "") or "{}"
                try:
                    args = _json.loads(raw_args)
                except Exception:
                    logger.warning("tool_call 参数非合法 JSON，置空（stage=%s, name=%s）: %r", stage, name, raw_args[:200])
                    args = {}
                if not name:
                    # 部分兼容端点（实测 minimax/MiniMax-M3 经网关）会把
                    # `tool_calls[].function.name` 吞成空串，但参数结构合法。
                    # 直接丢弃会让 agent loop 连撞 24 次“未知工具”耗尽迭代。
                    name = _infer_tool_name_from_args(tools, args)
                    if name:
                        logger.info("tool_call 名字为空，按参数结构推断为 %s（stage=%s）", name, stage)
                    elif not args:
                        # 编排工具参数本就是 `{}`，没有结构可推；此时只剩模型
                        # content 里自述的意图（如 "I'll start by generating an analysis plan"）。
                        content_text = getattr(msg, "content", "") or ""
                        name = _infer_tool_name_from_text(content_text, tools)
                        if name:
                            logger.info("tool_call 名字与参数均为空，按 content 意图推断为 %s（stage=%s）",
                                        name, stage)
                        else:
                            has_unnamed = True
                            logger.warning(
                                "tool_call 名字为空且无法推断（stage=%s, raw_args=%r, content=%r）",
                                stage, raw_args[:200], content_text[:120],
                            )
                    else:
                        logger.warning(
                            "tool_call 名字为空且参数无匹配（stage=%s, raw_args=%r）",
                            stage, raw_args[:200],
                        )
                calls.append({"name": name, "arguments": args})
            return calls, has_unnamed

        try:
            msg = self._complete_chain(
                system=system, content=user, stage=stage,
                json_mode=False, temperature=temperature,
                tools=tools, tool_choice=tool_choice,
            )
        except Exception as exc:
            if isinstance(exc, CircuitOpenError):
                logger.error("LLM circuit open (%s); skipping native tool call: %s", stage, exc)
            if self._settings.llm_no_fallback:
                raise
            logger.error("native tool call failed (%s); falling back to mock: %s", stage, exc)
            record_fallback(stage, exc)
            return MockLLM()._do_complete_with_tools(system, user, tools, tool_choice, stage, temperature)

        calls, has_unnamed = _parse(msg)
        if has_unnamed:
            # 补名重试：推理模型偶发"空名 + 空 content"（reasoning 占满预算）。
            # 兼容网关只支持 auto/none（实测 dsh 端点拒绝 required → 400），故用
            # auto + 显式"必须给出工具名"提示 + 关闭 reasoning_effort，逼模型给
            # 结构化工具调用；只试一次，失败则保留原始（空名）调用交给上层熔断。
            retry_user = (
                f"{user}\n\n[系统提示] 上一步的 tool_call 没有携带工具名。"
                f"请**只输出一个带明确 name 的工具调用**（本轮可选："
                f"{', '.join(t['function']['name'] for t in tools)}），不要只写文字。"
            )
            try:
                retry_msg = self._complete_chain(
                    system=system, content=retry_user, stage=stage,
                    json_mode=False, temperature=temperature,
                    tools=tools, tool_choice="auto",
                    extra_body_override={},  # 不带 reasoning_effort
                )
                retry_calls, retry_unnamed = _parse(retry_msg)
                if retry_calls and not retry_unnamed:
                    logger.info("空名补名重试成功（stage=%s）", stage)
                    return {
                        "tool_calls": retry_calls,
                        "content": getattr(retry_msg, "content", "") or "",
                    }
                logger.warning("空名补名重试仍未给出可识别工具名（stage=%s）", stage)
            except Exception as exc:  # noqa: BLE001 — 补名失败不改变主结果
                logger.warning("空名补名重试失败（stage=%s）: %s", stage, exc)
        return {"tool_calls": calls, "content": getattr(msg, "content", "") or ""}

    def _complete_chain(
        self, *, system: str, content: Any, stage: Stage,
        json_mode: bool, temperature: Optional[float],
        primary: Optional[str] = None,
        tools: Optional[list[dict[str, Any]]] = None,
        tool_choice: Any = "auto",
        extra_body_override: Optional[dict[str, Any]] = None,
    ) -> Any:
        usage: dict[str, int] = {}
        last: Optional[BaseException] = None
        chain = self._model_chain(primary or self._settings.llm_model)
        # 已确认下架的 slug：同一进程内不再重复尝试（免费池 slug 随时会消失，
        # 每次都撞一遍 404 纯属浪费一次网络往返）。
        gone: set[str] = getattr(self, "_gone_models", None) or set()
        self._gone_models = gone
        for idx, model in enumerate(chain):
            if model in gone:
                logger.info("跳过已下架模型：%s", model)
                continue
            try:
                out = self._call_model(
                    model=model, system=system, content=content, stage=stage,
                    json_mode=json_mode, temperature=temperature, usage=usage,
                    tools=tools, tool_choice=tool_choice,
                    extra_body_override=extra_body_override,
                )
                record_llm_success()
                self._record_usage(usage)
                if idx:
                    logger.warning(
                        "模型回退生效：主模型不可用，改用 %s（stage=%s）", model, stage,
                    )
                return out
            except Exception as exc:
                last = exc
                if _is_account_level(exc):
                    # 账号级永久错误（402 欠费 / 401·403 鉴权）：换模型也没用，
                    # 立即整链失败，避免 N 个备用模型 × M 次重试的无谓放大。
                    logger.error(
                        "账号级错误（%s），跳过回退链直接失败：%s", stage, exc,
                    )
                    break
                if _is_model_gone(exc):
                    gone.add(model)
                    logger.warning("模型 %s 已下架/不可用（stage=%s），永久跳过：%s",
                                   model, stage, exc)
                elif idx + 1 < len(chain):
                    logger.warning(
                        "模型 %s 调用失败（%s），尝试下一个备用模型：%s",
                        model, stage, exc,
                    )
        raise last if last is not None else LLMError("no model candidates")

    def vision(
        self,
        system: str,
        user: str,
        image_paths: list[str],
        stage: Stage = "vision",
        json_mode: bool = False,
        temperature: Optional[float] = None,
    ) -> str:
        """P2-2：多模态补全。把本地图片编码成 base64 data URL，作为 image_url
        内容块发给视觉模型（OpenAI 兼容端点通用写法）。"""
        model = self._settings.llm_vision_model or self._settings.llm_model
        model = model.strip()
        content: list[dict[str, Any]] = [{"type": "text", "text": user}]
        _MIME = {
            ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp",
            ".svg": "image/svg+xml",
        }
        for p in image_paths:
            try:
                import base64
                from pathlib import Path as _P
                raw = _P(p).read_bytes()
                mime = _MIME.get(_P(p).suffix.lower(), "image/png")
                b64 = base64.b64encode(raw).decode("ascii")
                content.append({
                    "type": "image_url",
                    "image_url": {"url": f"data:{mime};base64,{b64}"},
                })
            except Exception as exc:
                logger.warning("vision: 读取图片失败 %s: %s", p, exc)

        try:
            return self._complete_chain(
                system=system, content=content, stage=stage,
                json_mode=json_mode, temperature=temperature, primary=model,
            )
        except Exception as exc:
            if isinstance(exc, CircuitOpenError):
                logger.error("LLM circuit open (%s); skipping network vision call: %s", stage, exc)
            if self._settings.llm_no_fallback:
                logger.error("vision LLM call failed (%s) and LLM_NO_FALLBACK is set; re-raising", stage)
                raise
            logger.error("vision LLM call failed (%s); falling back to mock: %s", stage, exc)
            record_fallback(stage, exc)
            return MockLLM().vision(system, user, image_paths, stage, json_mode, temperature)


def _fallback_models(settings: Settings) -> list[str]:
    """解析 LLM_FALLBACK_MODELS：支持字符串 id 或 {model: ...} 两种写法。"""
    out: list[str] = []
    for item in settings.llm_fallback_models or []:
        if isinstance(item, str):
            out.append(item)
        elif isinstance(item, dict) and item.get("model"):
            out.append(str(item["model"]))
    return out


class MockLLM(BaseLLM):
    """Offline responder good enough to drive the whole graph with real tools."""

    _JSON_RE = re.compile(r"\{.*\}", re.DOTALL)
    # §21 信封：结构化 payload 一律在 <task_context> 里，用户原话在 <user_request> 里。
    # 降级路径必须**只**从 task_context 取 JSON —— 否则贪婪正则会把用户原话里的
    # `{}`、或工具输出里的花括号一起吞进来，json.loads 直接失败，
    # 于 Mock analyst 看到空的 tool_results、永远回报「未获取到事实数据」，
    # 触发无意义的 REPLAN 空转（这正是 sleep.csv 案例三轮打转的根因之一）。
    _CTX_RE = re.compile(r"<task_context>\s*(.*?)\s*</task_context>", re.DOTALL)

    def _do_complete(
        self,
        system: str,
        user: str,
        stage: Stage = "",
        json_mode: bool = False,
        temperature: Optional[float] = None,
    ) -> str:
        handler = getattr(self, f"_stage_{stage}", None)
        if handler is None:
            if not json_mode:
                return f"[mock:{stage}] （无离线响应）"
            return json.dumps({"note": f"mock has no handler for stage={stage}"})
        result = handler(user)
        if isinstance(result, str):
            return result if not json_mode else json.dumps({"text": result})
        return json.dumps(result)

    def _do_complete_with_tools(
        self,
        system: str,
        user: str,
        tools: list[dict[str, Any]],
        tool_choice: Any = "auto",
        stage: Stage = "",
        temperature: Optional[float] = None,
    ) -> dict[str, Any]:
        """离线环境不支持原生 function-calling：返回空 tool_calls，
        上层（Planner）据此回退到自研 JSON 计划器。"""
        # ORCH/01：单循环 stage 走确定性脚本，让离线 eval 也跑同一条 while 路径。
        if stage == "agent_loop":
            return self._stage_agent_loop(system, user, tools)
        return {"tool_calls": [], "content": f"[mock:{stage}] （离线模式不支持原生 tool calling）"}

    def _stage_memory_summary(self, user: str) -> str:
        lines = [ln.strip() for ln in (user or "").splitlines() if ln.strip()]
        head = " | ".join(lines[:3])[:160]
        return f"[记忆摘要] 已压缩 {len(lines)} 条历史。{head}…"

    def _stage_python_code_gen(self, user: str) -> str:
        """E2 自由 Python：确定性可跑脚本（df 由 sandbox prelude 从 DATA_CSV 装载）。"""
        return (
            "import pandas as pd\n"
            "summary = {}\n"
            "if df is not None:\n"
            "    summary['rows'] = int(df.shape[0])\n"
            "    summary['cols'] = list(df.columns)\n"
            "    summary['by_region'] = (df.groupby(df.columns[0]) if df.shape[1] > 0 else None)\n"
            "    if summary['by_region'] is not None:\n"
            "        summary['head'] = df.head(3).to_dict('records')\n"
            "print(_json.dumps(summary, default=str))"
        )

    # ----- stage handlers -------------------------------------------------
    def _stage_context(self, user: str) -> dict:
        q = self._extract_user_query(user)
        metrics = []
        for kw, m in [
            ("营收|收入|revenue", "revenue"),
            ("订单|order", "orders"),
            ("用户|user|customer", "users"),
            ("转化率|conversion", "conversion_rate"),
            ("成本|cost", "cost"),
            ("利润|profit", "profit"),
        ]:
            if re.search(kw, q, re.IGNORECASE):
                metrics.append(m)
        dims = []
        for kw, d in [
            ("地区|区域|region", "region"),
            ("产品|product", "product"),
            ("渠道|channel", "channel"),
            ("客户分群|segment", "customer_segment"),
        ]:
            if re.search(kw, q, re.IGNORECASE):
                dims.append(d)
        objective = q.strip().split("\n")[0][:200]
        return {
            "objective": objective or "分析业务数据并给出洞察",
            "analysis_object": metrics[:1] or ["business_metric"],
            "metrics": metrics or ["key_metric"],
            "dimensions": dims,
            "filters": {},
            "time_range": {"start": "auto", "end": "auto", "timezone": "Asia/Shanghai"},
            "comparison": {"type": "previous_period", "period": "auto"},
            "output_format": "report",
            "constraints": [],
            "assumptions": ["时间范围自动推断为最近可用区间"],
            "clarification_required": False,
            "clarification_questions": [],
        }

    def _stage_planner(self, user: str) -> dict:
        ctx = self._extract_json(user) or {}
        # P2-2：用户上传了图片 → 首步用 image_analyze 实际读取（确定性保底，
        # 与 uploaded_datasets 的附件计划同源思路：小模型/降级容易忽略多模态输入）。
        steps = []
        imgs = ctx.get("uploaded_images") or []
        if imgs:
            first_img = imgs[0].get("name") or imgs[0].get("path") or "uploaded_image"
            steps.append({
                "id": "step_0",
                "objective": "识别上传图片中的业务数据",
                "action": "调用 image_analyze 读取图表/截图",
                "tool": "image_analyze",
                "dependencies": [],
                "expected_output": "图片中的关键数据/指标/趋势",
                "success_criteria": "返回图片内容的结构化描述",
                "input": {"image": first_img,
                          "question": "提取图中的关键数据、指标、维度与趋势"},
            })
        steps += [
            {"id": "step_1", "objective": "发现可用数据表与字段", "action": "检索schema", "tool": "schema_search", "dependencies": [], "expected_output": "相关表与字段", "success_criteria": "找到与目标指标相关的表"},
            {"id": "step_2", "objective": "探查数据质量", "action": "对核心表做数据画像", "tool": "dataset_profile", "dependencies": ["step_1"], "expected_output": "缺失/重复/分布摘要", "success_criteria": "识别主要数据质量问题"},
            {"id": "step_3", "objective": "计算核心指标", "action": "执行SQL聚合查询", "tool": "sql_query", "dependencies": ["step_1"], "expected_output": "指标当期/对比期数值", "success_criteria": "返回非空结果"},
        ]
        if ctx.get("dimensions"):
            steps.append({"id": "step_4", "objective": "维度下钻", "action": "按维度分组聚合", "tool": "sql_query", "dependencies": ["step_3"], "expected_output": "维度贡献度", "success_criteria": "定位主要贡献维度"})
        steps.append({"id": "step_5", "objective": "统计与可视化", "action": "Python做趋势/相关性分析并出图", "tool": "python_analysis", "dependencies": ["step_3"], "expected_output": "统计结果与图表", "success_criteria": "生成1张以上图表"})
        return {
            "goal": ctx.get("objective", "完成分析"),
            "steps": steps[: get_settings().max_plan_steps],
            "stopping_criteria": ["核心业务问题已回答", "关键发现具备证据"],
            "risk_points": ["数据口径不一致", "对比基线缺失"],
        }

    @staticmethod
    def _stable_tool_detail(value: Any) -> Any:
        """去掉工具输出里的耗时/临时路径，保证同一查询的 Mock 报告可复现。"""
        if isinstance(value, dict):
            return {k: MockLLM._stable_tool_detail(v) for k, v in value.items()
                    if k not in ("execution_time_ms", "duration_ms", "elapsed_ms", "artifacts")}
        if isinstance(value, list):
            return [MockLLM._stable_tool_detail(v) for v in value]
        return value

    def _stage_analyst(self, user: str) -> dict:
        results = self._extract_json(user) or {}
        tool_outputs = results.get("tool_results", [])
        findings = []
        for tr in tool_outputs:
            out = tr.get("output", {})
            if "rows" in out and out.get("rows"):
                sample = out["rows"][0]
                findings.append({
                    "finding": f"工具 {tr.get('tool')} 返回 {len(out['rows'])} 行结果，首行示例：{json.dumps(sample, ensure_ascii=False)[:300]}",
                    "evidence": [{"source": tr.get("tool"), "metric": "result", "value": str(len(out["rows"])), "comparison": "n/a", "impact": "提供事实依据"}],
                    "interpretation": "已通过工具获取真实数据，可作为结论支撑。",
                    "confidence": 0.9,
                })
        # 证据摘要形态（Analyst/Reflection payload 的唯一口径）：只认 SUCCESS 步骤，
        # 用摘要里的 sample/output 作为事实，失败步骤不得伪造证据。
        for d in results.get("evidence_digest", []) or []:
            if str(d.get("status") or "").upper() != "SUCCESS":
                continue
            sample = d.get("sample") or []
            row_count = d.get("row_count", len(sample))
            detail = json.dumps(
                self._stable_tool_detail(sample[0] if sample else d.get("output") or {}),
                ensure_ascii=False,
            )[:300]
            findings.append({
                "finding": f"工具 {d.get('step_id')}:{d.get('tool')} 返回 {row_count} 行结果，示例：{detail}",
                "evidence": [{"source": str(d.get("step_id") or d.get("tool")), "metric": "result", "value": str(row_count), "comparison": "n/a", "impact": "提供事实依据"}],
                "interpretation": "已通过工具获取真实数据，可作为结论支撑。",
                "confidence": 0.9,
            })
        if not findings:
            findings.append({"finding": "暂未获取到可支撑的事实数据", "evidence": [], "interpretation": "需要更多工具调用", "confidence": 0.3})
        return {
            "metrics": [],
            "findings": findings,
            "hypotheses": [],
            "recommendations": [{"problem": "需结合业务行动", "evidence": "见发现", "action": "针对主要贡献维度制定改进措施", "expected_impact": "提升核心指标"}],
            "limitations": ["当前处于降级模式（未启用真实模型），结论仅基于工具返回的原始数据，未做深度统计推断。"],
        }

    def _stage_reflection(self, user: str) -> dict:
        results = self._extract_json(user) or {}
        # findings may sit at top-level or nested under "analysis"
        findings = results.get("findings") or results.get("analysis", {}).get("findings", [])
        evidence_ok = any(f.get("evidence") for f in findings)
        decision = "PASS" if evidence_ok else "REPLAN"
        conf = 0.9 if evidence_ok else 0.5
        return {
            "decision": decision,
            "confidence": conf,
            "data_quality": {"score": 0.8, "issues": []},
            "metric_quality": {"score": 0.8, "issues": []},
            "evidence_coverage": {"score": 0.9 if evidence_ok else 0.4, "issues": [] if evidence_ok else ["部分发现缺少证据"]},
            "logical_validity": {"score": 0.85, "issues": []},
            "completeness": {"score": 0.8, "issues": []},
            "business_relevance": {"score": 0.85, "issues": []},
            "missing_evidence": [],
            "replan_objectives": [] if evidence_ok else ["补充关键维度的工具调用"],
            "summary": "证据充分" if evidence_ok else "证据不足，需要补充分析",
        }

    def _stage_reporter(self, user: str) -> dict:
        # reporter returns a markdown string (not json) per the spec.
        return {"__markdown__": True}  # signal handled by node

    def _stage_agent_loop(self, system: str, user: str, tools: list[dict[str, Any]]) -> dict[str, Any]:
        """ORCH/01：MockLLM 的**单循环确定性脚本**——离线环境里"模型自主决策"的替身。

        与真实 LLM 共用同一条 ``while`` 路径：解析 task_context 看上一轮做了什么，
        决定下一步调**编排工具**（make_plan/execute_plan/analyze_findings/reflect_quality）
        还是 **submit_report** 交付。每轮一个工具，与单循环语义一致。

        脚本顺序：plan → execute → analyze → reflect；
        reflect=PASS → submit_report（用 report_tool 模板生成真实 Markdown，
        与旧流水线的 Mock reporter 同源）；
        reflect=REPLAN 且未达上限 → 回 make_plan（run_reflection 每轮自增
        replan_count，达上限后脚本改走 submit_report，不会无限空转）；
        reflect=FAIL → submit_report 兜底（把缺口写进报告）。
        """
        ctx = self._extract_json(user) or {}
        # 编排工具不进 tool_results（它们操作 state 本身），graph 在 task_context
        # 里单列 orch_history 记录已调过的编排工具名——脚本据此判断"下一档该挂哪个"。
        orchestrations_done = set(ctx.get("orch_history") or [])
        replan_count = int(ctx.get("replan_count") or 0)
        max_replans = int(ctx.get("max_replans") or 2)

        # 编排工具名（与 agent_loop.ORCHESTRATION_TOOLS 对齐；此处不 import 避免
        # 循环依赖——用字面量）。
        has_plan = "make_plan" in orchestrations_done
        has_execute = "execute_plan" in orchestrations_done
        has_analyze = "analyze_findings" in orchestrations_done
        has_reflect = "reflect_quality" in orchestrations_done

        if not has_plan:
            return {"tool_calls": [{"name": "make_plan", "arguments": {}}], "content": ""}
        if not has_execute:
            return {"tool_calls": [{"name": "execute_plan", "arguments": {}}], "content": ""}
        if not has_analyze:
            return {"tool_calls": [{"name": "analyze_findings", "arguments": {}}], "content": ""}
        if not has_reflect:
            return {"tool_calls": [{"name": "reflect_quality", "arguments": {}}], "content": ""}

        # 四个编排都已跑过：看 reflection 决策。决策落在最近一次 analyze/reflect
        # 的产物里，但脚本侧只能从 task_context 读 tool_history（编排工具不进
        # tool_results）——所以直接读 ctx 里 reflection 决策（graph 会注入）。
        decision = str(ctx.get("reflection_decision") or "").upper()
        if decision == "REPLAN" and replan_count < max_replans:
            # 让循环回到 make_plan 再规划一次。run_reflection 在 REPLAN 时已自增
            # replan_count，所以下一轮到这里 replan_count 变大；达到上限就走兜底
            # 交付（与旧流水线 best-effort 语义一致）。防死循环交给 loop 的
            # max_iterations（mock 侧 max_iter 已抬到 >=8）。
            return {"tool_calls": [{"name": "make_plan", "arguments": {}}], "content": ""}

        # PASS / FAIL / 已 replan 过 → 交付报告（用 report_tool 模板，与旧流水线同源）
        report_md = self._mock_loop_report(ctx)
        return {"tool_calls": [{"name": "submit_report",
                                "arguments": {"report": report_md}}], "content": ""}

    def _mock_loop_report(self, ctx: dict) -> str:
        """离线单循环报告：复用 report_tool 模板，与旧流水线 Mock reporter 同源。

        ctx 需携带 analysis/reflection 的 dict（graph 侧注入 task_context）。
        缺失或构造失败 → 退化为极简 Markdown（fail-open，不阻断交付）。
        """
        try:
            from app.core.agents.data_analyst.state import (
                AnalysisResult, ReflectionResult,
            )
            from app.core.tools.report_tool import run as _report_run
            analysis = AnalysisResult.model_validate(ctx.get("analysis") or {})
            refl_raw = ctx.get("reflection")
            reflection = ReflectionResult.model_validate(refl_raw) if refl_raw else None
            out = _report_run({
                "analysis": analysis.model_dump(),
                "reflection": reflection.model_dump() if reflection else None,
                "objective": ctx.get("objective") or ctx.get("user_query") or "业务分析",
            })
            md = out.get("report") or ""
            if md.strip():
                return md
        except Exception:
            pass
        # 兜底：极简 Markdown，保证 submit_report 永远有内容可交付
        q = str(ctx.get("user_query") or "业务分析")
        return f"# 数据分析报告\n\n针对「{q[:120]}」的分析已完成。详见工具调用历史。\n"

    def _stage_caliber(self, user: str) -> dict:
        """E4/03 LLM 语义口径判读：离线确定性近似 —— 只在"明显歧义"时给一个 issue。

        规则（保守）：报告里出现含/不含（退款）对比（即含 + 不含 同段出现），
        或出现两个数字被同比/环比直接比较但未声明口径一致 → 给一个 semantic_mismatch；
        否则当空。与线上 LLM 的"只收紧"铁律一致：离线绝不误报。
        """
        import re as _re
        import json as _json

        text = ""
        try:
            ctx = _json.loads(user) if isinstance(user, str) else {}
            text = str(ctx.get("report") or "")
        except json.JSONDecodeError:
            text = str(user or "")
        issues: list[dict] = []
        has_include = _re.search(r"(含|包含|包括|仅含|只含)\s*(退款|退货)", text)
        has_exclude = _re.search(r"(不含|不包含|不包括|剔除|排除|扣除)\s*(退款|退货)", text)
        if has_include and has_exclude:
            issues.append({
                "metric": None,
                "detail": "报告同段内同时出现含/不含退款的比较，限定词口径不一致",
                "rationale": "原文同时出现"
                             f"「{has_include.group(0)}」与「{has_exclude.group(0)}」，"
                             "直接比较会失真"})
        return {"semantic_issues": issues}

    # ----- P2-2：离线视觉响应 ------------------------------------------
    def vision(self, system, user, image_paths, stage="vision", json_mode=False,
               temperature=None) -> str:
        """离线视觉：返回确定性、可被 Analyst 当作证据使用的结构化描述。

        与 sleep.csv 案例一致——Mock 必须给出**具体数值**，否则下游 Analyst
        会报「未获取到事实数据」、触发无意义的 REPLAN。
        """
        names = ", ".join(image_paths) if image_paths else "（无图片）"
        description = (
            f"[vision-mock] 已识别图片：{names}。\n"
            "图中为一份示例业务图表：包含「区域 / 销售额 / 环比」三列，"
            "Region A 销售额最高（约 1200），Region C 环比下滑最明显（-18%）。"
        )
        if json_mode:
            return json.dumps({
                "description": description,
                "chart_type": "bar",
                "text_elements": ["Region A", "Region C", "销售额", "环比"],
                "structured_data": [
                    {"region": "Region A", "sales": 1200, "mom": 0.05},
                    {"region": "Region C", "sales": 640, "mom": -0.18},
                ],
            }, ensure_ascii=False)
        return description

    # ----- helpers --------------------------------------------------------
    _ENVELOPE_RE = re.compile(r"<user_request>\n?(.*?)\n?</user_request>", re.DOTALL)

    @classmethod
    def _extract_user_query(cls, user: str) -> str:
        """§21 信封兼容：优先取 <user_request> 数据块内的用户原话。"""
        m = cls._ENVELOPE_RE.search(user)
        return m.group(1).strip() if m else user

    @staticmethod
    def _extract_json(text: str) -> Optional[dict]:
        if not isinstance(text, str):
            return None
        # 1) 首选：显式信封里的 <task_context>（结构化 payload 的唯一合法位置）
        m = MockLLM._CTX_RE.search(text)
        if m:
            try:
                loaded = json.loads(m.group(1))
                if isinstance(loaded, dict):
                    return loaded
            except json.JSONDecodeError:
                pass
        # 2) 兜底：整段文本里的第一个平衡 JSON 对象
        for blob in MockLLM._balanced_objects(text):
            try:
                loaded = json.loads(blob)
            except json.JSONDecodeError:
                continue
            if isinstance(loaded, dict):
                return loaded
        return None

    @staticmethod
    def _balanced_objects(text: str) -> Iterator[str]:
        """按括号配对切出候选 JSON 对象（比贪婪 ``\\{.*\\}`` 稳）。

        贪婪正则会把「第一个 { 到最后一个 }」整段取出，一旦中间混入非 JSON
        内容（用户原话、日志、多段 payload）就整体解析失败；这里逐个配对，
        第一个能成功 json.loads 的即为答案。
        """
        depth = 0
        start = -1
        in_str = False
        esc = False
        for i, ch in enumerate(text):
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                if depth == 0:
                    start = i
                depth += 1
            elif ch == "}":
                if depth > 0:
                    depth -= 1
                    if depth == 0 and start >= 0:
                        yield text[start:i + 1]
                        start = -1


_llm: Optional[BaseLLM] = None


def _test_forced_mock() -> bool:
    """QUAR-GUARD/01：pytest 进程内默认强制 Mock，杜绝测试烧真钱。

    烧钱事故（实测 $3.16，403 insufficient_user_quota）的通道：reporter/review
    这批用例靠 ``monkeypatch`` 拦真客户端，全量 ordering 下 stub 失效 → 走真
    ``get_llm()`` → 打上游 API。conftest 层的 mock 会被测试自己的 fixture
    （``setenv(MOCK_LLM,false)`` + ``cache_clear``）覆盖，拦不住。这里是**唯一
    咽喉**：只要在 pytest 进程内且未显式 ``DA_ALLOW_REAL_LLM=1``，一律 Mock——
    把"烧真钱"降级成"测试假红"（假红可查，烧钱不可逆）。

    生产不受影响：真实服务进程没有 ``PYTEST_CURRENT_TEST``。真实契约用例
    （``llm_real``）由 conftest 在 setup 阶段显式 opt-in ``DA_ALLOW_REAL_LLM=1``。
    """
    if os.environ.get("DA_ALLOW_REAL_LLM", "").strip() == "1":
        return False
    return "PYTEST_CURRENT_TEST" in os.environ


def get_llm(settings: Optional[Settings] = None) -> BaseLLM:
    """Return a cached LLM client: Mock → StageLLM → weighted RouterLLM → single OpenAILLM."""
    global _llm
    settings = settings or get_settings()
    if _llm is None:
        from .model_router import parse_routes

        if settings.use_mock_llm or _test_forced_mock():
            logger.info("Using MockLLM (no API key / MOCK_LLM=1)")
            _llm = MockLLM()
        elif settings.llm_routes and any(
            isinstance(r, dict) and r.get("tier") for r in parse_routes(settings.llm_routes)
        ):
            # At least one route carries a `tier` field -> enable StageLLM.
            from .stage_router import StageLLM

            _llm = StageLLM(settings)
            logger.info("StageLLM enabled (tiered routing)")
        elif settings.llm_routes:
            from .model_router import ModelConfig, RouterLLM

            configs = [ModelConfig.from_dict(d, settings) for d in parse_routes(settings.llm_routes)]
            logger.info("Using RouterLLM with %d providers", len(configs))
            _llm = RouterLLM.from_configs(configs, settings)
        else:
            _llm = OpenAILLM(settings)
    return _llm


def reset_llm() -> None:
    global _llm
    _llm = None
    reset_fallback_events()


def apply_provider(
    base_url: str,
    api_key: str,
    model: str | None = None,
) -> str:
    """Switch the active LLM provider at runtime (called by provider management API).

    Updates the cached settings, resets the LLM singleton so the next call picks
    up the new config. Returns the effective model name.
    """
    global _llm
    s = get_settings()
    s.llm_base_url = base_url
    s.llm_api_key = api_key
    if model:
        s.llm_model = model
    # Toggle off mock — we now have a real key
    s.mock_llm = False
    _llm = None  # force next get_llm() to build a fresh client
    logger.info(
        "Switched LLM provider -> base_url=%s model=%s",
        base_url, s.llm_model,
    )
    return s.llm_model


def get_active_config() -> dict[str, Any]:
    """Return the currently-active LLM config (for display in UI)."""
    s = get_settings()
    return {
        "base_url": s.llm_base_url,
        "api_key_masked": _mask_key(s.llm_api_key),
        "model": s.llm_model,
        "is_mock": s.mock_llm or not s.llm_api_key,
    }


def _mask_key(key: str) -> str:
    if len(key) <= 4:
        return "*" * len(key)
    return "*" * (len(key) - 4) + key[-4:]
