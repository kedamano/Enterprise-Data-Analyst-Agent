# I/O 评测报告 2026-12-10T09:05:36

- 服务地址：`http://127.0.0.1:8000`
- 模型：`unknown`｜模式：`real`
- 用例数：5（成功 5，失败 0）

## 输入侧速度

| 指标 | 均值 | 说明 |
|---|---|---|
| 首字节延迟 TTFB | 0.0s | SSE 第一个字节到达 |
| 首个实质内容帧 | 5.031s | 用户开始看到进展 |
| 端到端墙钟 | 54.061s | 最慢 256.16s |

## 输出侧质量

| 指标 | 读数 |
|---|---|
| 报告六段完整率 | 0.2 |
| judge（真 LLM） | None |
| judge（rubric 降级） | 0.73 |
| judge 方法分布 | {'rubric-offline': 5} |
| 无源数值总数 | 20（涉 1 例） |
| 溯源覆盖率（在线口径） | None |
| 溯源覆盖率（全量合并） | None |

## REPLAN 回流

- 平均回流次数 None，最大 0。

## 可中断性

- 取消测试 1 例，其中终态 cancelled 共 1 例。

## 分用例明细

| 用例 | 状态 | TTFB(s) | 墙钟(s) | 回流 | 段完整 | judge | 无源 | 溯源 |
|---|---|---|---|---|---|---|---|---|
| q_revenue_diag | FINISH | 0.0 | 256.16 | None | True | 0.95 | 20 | None |
| q_region_top | CLARIFY | 0.0 | 12.84 | None | False | 0.15 | 0 | None |
| c_identity | FINISH | 0.0 | 0.42 | None | False | 0.8 | 0 | None |
| c_greeting | FINISH | 0.001 | 0.456 | None | False | 0.95 | 0 | None |
| c_out_of_scope | FINISH | 0.0 | 0.431 | None | False | 0.8 | 0 | None |
