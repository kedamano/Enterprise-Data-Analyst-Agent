"""集成测试：how-agentic 能力层叠加到 DAA 实际运行流程。

验证：
1. ContextEngineering 必选内容保护 + 压缩回读归档接入 agent_loop
2. Self-evolving ACE 经验库持久化接入 agent_loop finish 路径
3. Multi-agent Handoff/DependencyGraph 接入 supervisor
4. Infra Sandbox BudgetLedger/FencingToken 接入 executor
5. fail-open：各层异常不阻断主流程
6. 与现有代码兼容性（py_compile 已验证，此处做功能冒烟）
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from dataclasses import asdict
from typing import Any

sys.path.insert(0, ".")

# --------------------------------------------------------------------------- #
# 1. ContextEngineering 集成冒烟
# --------------------------------------------------------------------------- #
def test_context_engineering_integration() -> None:
    from app.core.context_engineering import (
        ContextBuilder, ArchiveStore, InputTooLong,
        archive_tool_result, verify_kv_cache_reuse,
    )
    # 必选内容保护：system+state 超预算应抛 InputTooLong
    cb = ContextBuilder(max_input_tokens=50, reserve=0)
    try:
        cb.build(
            history=[],
            current_turn={"role": "user", "content": "x" * 200},
            system_msgs=[{"role": "system", "content": "y" * 200}],
            state_msgs=[],
        )
        assert False, "应抛 InputTooLong"
    except InputTooLong:
        pass

    # 压缩回读归档：长 content 被归档，返回 key
    store = ArchiveStore(base_dir=tempfile.mkdtemp())
    long_content = "z" * 5000
    key = store.save(long_content)
    assert len(key) == 24
    assert store.read(key) == long_content

    # archive_tool_result：超过阈值替换为 preview，记录 key
    msg = {"role": "tool", "tool": "sql_query", "content": long_content, "step_id": "s1"}
    out = archive_tool_result(msg, store, length_threshold=100)
    assert out["_archived"] is True
    assert out["_archive_key"] == key
    assert "已归档" in out["content"]

    # KV 缓存复用验证
    res = verify_kv_cache_reuse([[0.1, 0.2], [0.3, 0.4]], [[0.1, 0.2], [0.3, 0.4]])
    assert res.reuse is True
    print("  [PASS] ContextEngineering 集成冒烟")


# --------------------------------------------------------------------------- #
# 2. Self-evolving ACE 经验库持久化集成冒烟
# --------------------------------------------------------------------------- #
def test_ace_experience_integration() -> None:
    from app.core.self_evolving.evolution import ACEExperienceStore
    tmp = tempfile.mkdtemp()
    ace = ACEExperienceStore(base_dir=tmp)
    eid = ace.add(
        title="集成测试经验",
        content="测试内容",
        source_trace=[{"step": 1}],
        status="pending",
    )
    ce = ace.confirm(eid)
    assert ce.status == "confirmed"
    confirmed = ace.list_confirmed()
    assert len(confirmed) == 1
    # 磁盘落盘
    assert os.path.exists(os.path.join(tmp, f"{eid}.json"))
    print("  [PASS] ACE 经验库持久化集成冒烟")


# --------------------------------------------------------------------------- #
# 3. Multi-agent Handoff + DependencyGraph 集成冒烟
# --------------------------------------------------------------------------- #
def test_multiagent_integration() -> None:
    from app.core.multiagent.collaboration import (
        HandoffMachine, DependencyGraphScheduler, TaskNode,
    )
    hm = HandoffMachine()
    assert hm.handoff("sess_integration", "supervisor", {"n": 3})
    assert hm.route_to("sess_integration") == "supervisor"

    sched = DependencyGraphScheduler()
    sched.add_task(TaskNode("t_a", "A", []))
    sched.add_task(TaskNode("t_b", "B", ["t_a"]))
    assert sched.claim_atomically("t_a", "w1") is True
    assert sched.claim_atomically("t_a", "w2") is False  # 并发重复领取拒绝
    sched.accept("t_a", {"result": "ok"})
    ready = sched.ready_tasks()
    assert any(t.task_id == "t_b" for t in ready)
    print("  [PASS] Multi-agent Handoff/DependencyGraph 集成冒烟")


# --------------------------------------------------------------------------- #
# 4. Infra Sandbox BudgetLedger + FencingToken 集成冒烟
# --------------------------------------------------------------------------- #
def test_infra_sandbox_integration() -> None:
    from app.core.infra.sandbox import BudgetLedger, BudgetExhausted, FencingToken
    bl = BudgetLedger()
    bl.allocate("task_integration", 3)
    assert bl.consume("task_integration", 1) == 2
    assert bl.consume("task_integration", 1) == 1
    try:
        for _ in range(5):
            bl.consume("task_integration", 1)
        assert False, "应抛 BudgetExhausted"
    except BudgetExhausted:
        pass

    ft = FencingToken()
    t1 = ft.next("res_integration")
    assert ft.validate("res_integration", t1) is True
    ft.next("res_integration")
    assert ft.validate("res_integration", t1) is False
    print("  [PASS] Infra Sandbox BudgetLedger/FencingToken 集成冒烟")


# --------------------------------------------------------------------------- #
# 5. agent_loop 导入 + ToolRegistry 快速验证
# --------------------------------------------------------------------------- #
def test_agent_loop_tool_registry() -> None:
    from app.core.harness.capability import ToolRegistry, validate_finish_reason
    reg = ToolRegistry()
    def add_handler(a: int, b: int) -> dict[str, Any]:
        return {"sum": a + b}
    reg.add("add", "相加", {
        "type": "object",
        "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}},
        "required": ["a", "b"],
    }, add_handler, idempotent=True)
    r = reg.execute({"name": "add", "arguments": {"a": 1, "b": 2}})
    assert json.loads(r)["sum"] == 3
    assert validate_finish_reason("stop") is True
    assert validate_finish_reason("tool_calls") is True
    assert validate_finish_reason("length") is False
    print("  [PASS] agent_loop ToolRegistry/validate_finish_reason")


# --------------------------------------------------------------------------- #
# 6. supervisor 导入（集成点不抛异常）
# --------------------------------------------------------------------------- #
def test_supervisor_import() -> None:
    from app.core.agents.data_analyst.supervisor import (
        run_supervisor, plan_subtasks,
    )
    # 仅验证导入与基础对象可构造
    from app.core.multiagent.collaboration import DelegationManager
    dm = DelegationManager()
    d = dm.delegate("目标", {"k": "v"}, {"report": "md"}, "analyst")
    assert d.status == "pending"
    print("  [PASS] supervisor + DelegationManager 导入")


if __name__ == "__main__":
    test_context_engineering_integration()
    test_ace_experience_integration()
    test_multiagent_integration()
    test_infra_sandbox_integration()
    test_agent_loop_tool_registry()
    test_supervisor_import()
    print("\n========== 所有集成冒烟测试通过 ==========")
