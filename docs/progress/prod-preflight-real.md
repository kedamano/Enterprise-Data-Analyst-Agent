# Production Preflight Report

- Target: `http://127.0.0.1:8001`
- Time: 2026-12-27 03:02:36
- Summary: **11 PASS / 6 WARN / 0 FAIL**

| Check | Status | Detail |
|---|---|---|
| env.llm_real | PASS | MOCK_LLM=false 且 LLM_API_KEY 已配置 |
| env.no_fallback | PASS | LLM_NO_FALLBACK=true：失败不会静默降级 |
| env.auth | WARN | AUTH_ENABLED=false：匿名全权限，公网暴露前必须加网关鉴权 |
| env.middleware | WARN | 未配置 Redis/PG/Milvus：单副本可用，多副本会话/记忆不共享 |
| env.datasource | WARN | 未配置 DATA_DB_URL/DATA_SOURCES：默认使用 SQLite 样例库 |
| http.primary.health | PASS | HTTP 200 |
| http.primary.status | PASS | status=ok |
| http.primary.llm_mode | PASS | llm_mode=real |
| http.primary.llm_degraded | PASS | 无 LLM 降级 |
| http.primary.knowledge | PASS | knowledge_backend=sqlite |
| http.primary.budget | PASS | budget_backend=ok |
| http.primary.datasource | WARN | 服务当前主源为 SQLite：sqlite:///./data/sample_enterprise.db |
| http.llm_probe | PASS | reachable=true model=trae/DeepSeek-V4-Flash latency_ms=1870.8 |
| http.datasources | PASS | 1 个数据源，DSN 已脱敏 |
| http.metrics | PASS | Prometheus 文本可抓取，含 http_requests_total |
| auth.protected | WARN | AUTH_ENABLED=false：跳过受保护端点鉴权验证 |
| http.analyze | WARN | --skip-analyze：未做端到端分析冒烟 |
