# 真实 LLM 全场景评测收敛 - 当前状态

> 更新时间：2026-12-16 23:00 Asia/Shanghai

## 结论

- dsh 端点 `http://127.0.0.1:8326/v1` 可用，模型列表返回正常。
- 单条冒烟用例 `q_revenue_diag` 已真实跑通并 **PASS**。
- 完整真实子集 `--only-real` 已启动，但第二个 case 长时间未收敛，本轮按预算中止。
- Milvus Lite 目录锁冲突仍出现，但已正确回退 SQLite，不阻塞评测。

## 冒烟结果

- 模式：`real`
- 用例：`q_revenue_diag`
- 状态：FINISH / 断言 ✅ / 总体 PASS
- 耗时：1280.206s（约 21 分钟）
- 工具调用：18 次，成功率 94.4%
- LLM 调用：4 次
- 溯源：21/21，覆盖率 100%，疑似幻觉率 0%
- Reflection PASS 率：0.0（当前模型未走 reflection 决策，需后续观察）
- LLM-judge：0.95，方法 `rubric-offline`
- 报告长度：4268 字符

## 未完成 / 风险

1. 完整 `requires_real` 子集包含多个案例，单条可能 10-30 分钟，全量成本较高。
2. 第二个案例在 `planner` 阶段耗时 114s 后未继续收敛，本轮已中止。
3. 真实 LLM 评测应配合超时熔断/单 case 预算，避免前端或 CI 长期挂起。
4. Milvus Lite 锁冲突来自本地另一进程持有目录锁，建议排查常驻 uvicorn / 重复进程。

## 复跑命令

```powershell
# 单条冒烟
.venv\Scripts\python.exe -m app.eval.runner --mode real --ids q_revenue_diag --out docs/progress/eval-real-smoke.md

# 完整真实子集（耗时可能较长）
.venv\Scripts\python.exe -m app.eval.runner --mode real --only-real --out docs/progress/eval-real-latest.md
```
