"""GUARD/01：同工具失败熔断 —— Executor 循环里按工具名计**连续**失败次数。

断在哪：``_executor_all_steps`` 的"依赖失败占位"只在 **依赖图** 卡住时兜底；
它管不到 **同一工具反复独立失败** 的场景——planner 连发 5 条同方言写错的 SQL，
每条都会跑一次真实执行、失败一次、然后 Analyst/Reflection 再花一轮 token 去重试，
整条流水线就在同一个坑里烧预算。借鉴 dsh 生态 ``FenrirCait/dsh-fail-guard`` 的
思路：**同一工具连续失败 N 次，直接熔断，不再让同类型步骤进 executor**。

三条纪律（与本仓库其它接入一致）：
- **纯函数**：计数器由调用方持有，本模块只做「读计数 → 判定 → 返回下一步动作」，
  不碰 state、不发新查询、不花 LLM。
- **按工具名计，不按 step_id**：planner 重试时 step_id 会换（``__retry``、新编号），
  只有 tool 名稳定；同工具连续失败才是"这个工具现在用不了"的信号。
- **fail-open**：任何异常都不打断 executor 主路径；熔断是增益，不是依赖。

metadata 落点：``state.metadata["fail_guard_triggered"]`` =
``{"tool": "sql_query", "count": 3, "last_error": "..."}``。
"""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("da.fail_guard")


def observe_step(tool_name: str,
                 step_failed: bool,
                 counters: dict[str, int]) -> None:
    """累计/清零单个步骤对应对工具的**连续**失败计数。

    成功即清零（连续性语义）；失败 +1。调用方持有 ``counters``（dict），本函数就地改。
    """
    if step_failed:
        counters[tool_name] = counters.get(tool_name, 0) + 1
    else:
        counters[tool_name] = 0


def tripped_tool(counters: dict[str, int], max_n: int) -> str | None:
    """返回第一个触发熔断的工具名（连续失败 ≥ max_n）；未触发返回 None。

    max_n <= 0 视为关闭（永远不触发）。多个工具同时触发出**字典序最小**的那个，
    保证在并发批次里结果确定（测试可重复）。
    """
    if max_n <= 0:
        return None
    tripped = sorted(t for t, n in counters.items() if n >= max_n)
    return tripped[0] if tripped else None


def last_error_of(results: list[Any]) -> str:
    """从一组 ToolResult 里取最后一条错误的简短描述；没有错误返回空串。"""
    for r in reversed(results or []):
        if getattr(r, "status", None) == "FAILED":
            return str(getattr(r, "error", "") or "")[:200]
    return ""
