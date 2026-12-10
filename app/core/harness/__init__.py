"""通用 agent harness 能力层（借鉴 learn-claude-code harness lessons）。

本包承载"与领域无关、任何 agent 都需要"的 harness 地基：
- ``hooks``：agent 循环固定挂点的回调系统（s04）；
- ``tool_registry``：声明式工具注册/绑定层（s02）。

领域护栏（grounding / 验收门禁 / sql 守卫）挂在 harness 之上，不替代它。
"""

from . import hooks, tool_registry  # noqa: F401

__all__ = ["hooks", "tool_registry"]
