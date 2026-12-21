# Enterprise Data Analyst Agent

企业级数据分析智能体（DAA） — 基于 DeepSeek Harness 的多智能体数据分析系统。

本仓库集成了 [how-agentic](https://github.com/kedamano/how-agentic) 9 张能力文件的完整能力层，覆盖运行循环、工具接入、上下文工程、跨会话记忆、多智能体协作、自进化、Agent Infra 沙盒七大模块，保持与现有 DAA 核心代码 100% 兼容。

## 项目结构

```
app/
  core/
    agents/data_analyst/   # DAA 原有核心（agent_loop.py, supervisor.py, handoff.py, ...）
    harness/
      capability.py        # ToolRegistry / VersionedStore / RunTrajectory / MCP 双阶段接入
    memory/
      dual_time_memory.py  # 跨会话记忆：双时间维度 / 四类记忆 / 提取确认 / 撤回标记
    multiagent/
      collaboration.py     # 委派式协作 / Handoff 状态机 / 依赖图调度 / 检查修订循环
    self_evolving/
      evolution.py         # Reflexion 反思循环 / ACE 经验增量 / SkillOpt / Meta-Harness
    infra/
      sandbox.py           # 沙盒生命周期 / 三态中断恢复 / 持久化预算 / Fencing Token / 可观测性
    context_engineering.py # 上下文工程：必选内容保护 / 压缩回读归档 / KV 前缀缓存复用
```

## 集成能力概览

| 模块 | 核心能力 | 关键文件 |
|------|----------|----------|
| 运行循环 | 轨迹持久化、`finish_reason` 校验、所有返回路径 best-effort 交付 | `app/core/agents/data_analyst/agent_loop.py` |
| 工具接入与 Harness | `ToolRegistry` 统一执行流水线、MCP 双阶段接入、`VersionedStore` TOCTOU 安全原子替换、`RunTrajectory` 轨迹保存 | `app/core/harness/capability.py` |
| 上下文工程 | 必选内容保护（超预算抛 `InputTooLong`）、压缩回读归档（内容哈希 key）、KV/前缀缓存复用验证 | `app/core/context_engineering.py` |
| 跨会话记忆 | 双时间维度 `valid_from`/`received_on`、`current`/`latest_revision` 分离、四类记忆、`store.decide` 提取确认、撤回标记非物理删除 | `app/core/memory/dual_time_memory.py` |
| 多智能体协作 | 委派式三层（共同背景同步）、`HandoffMachine` 原子更新路由、`DependencyGraphScheduler` 原子领取、`RevisionLoop` 硬上限+达标退出 | `app/core/multiagent/collaboration.py` |
| 自进化智能体 | `ReflexionLoop` 反思循环、`ACEExperienceStore` 经验增量、`SkillOpt` 有界编辑+双集验证、`MetaHarness` 独立验收器（严禁篡改评价逻辑） | `app/core/self_evolving/evolution.py` |
| Agent Infra 沙盒 | 沙盒生命周期（容器+工作卷）、三态中断恢复、持久化预算（事务原子扣减，未确认不自动退回）、`FencingToken`、`SpanTrace` 可观测性 | `app/core/infra/sandbox.py` |

## 设计约束

1. **增量不破坏**：现有 `execute_tool`、`TOOL_SPECS`、`REGISTRY`、`supervisor.run_supervisor`、`handoff.build_handoff_note` 等全部保留，新能力仅叠加在现有层之上，现网行为 100% 不变。
2. **fail-open**：各能力层任何异常均不抛 500，回落现有行为。
3. **零跨请求业务状态**：注册表/轨迹/归档均为部署期静态或请求级隔离，不跨请求泄漏业务状态。

## 快速开始

### 环境准备

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

### 验证新增模块

```bash
python -c "
from app.core.harness.capability import ToolRegistry, VersionedStore
from app.core.context_engineering import ContextBuilder, ArchiveStore
from app.core.memory.dual_time_memory import DualTimeMemoryStore
from app.core.multiagent.collaboration import DelegationManager
from app.core.self_evolving.evolution import ReflexionLoop
from app.core.infra.sandbox import SandboxInfra
print('All capability modules imported successfully')
"
```

### 运行编译检查

```bash
python -c "import py_compile; py_compile.compile('app/core/context_engineering.py', doraise=True)"
```

## 不适用能力（Phase 8）

| 能力 | 不适用原因 |
|------|-----------|
| `embodied-vla-agent` | 需物理形态/GPU/SAPIEN，纯软件 DAA 不适用 |
| `agentic-rl-training` | 需 GPU+verl，DAA 暂无相关训练基础设施 |

## 贡献

所有新增模块遵循 `fail-open` 增量原则，不修改现有核心逻辑，仅通过叠加层扩展能力。

## 许可证

请参阅项目 LICENSE 文件。
