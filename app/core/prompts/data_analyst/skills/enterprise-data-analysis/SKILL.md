---
name: enterprise-data-analysis
description: 企业级数据分析方法论 —— 口径契约、拆解归因、统计严谨、图表选择、报告交付。当分析需要判断口径、做归因、做统计检验、选图表或写业务报告时使用。本技能提供**方法索引**，具体方法按需读取 references/ 下对应文件。
trigger: 口径定义、指标拆解、同比环比、归因分析、统计显著性、A/B 检验、异常诊断、图表选择、业务报告
version: 2.0.0
metadata:
  hermes:
    tags: [data-analysis, methodology, metric-contract, decomposition, statistical-rigor]
---

# Enterprise Data Analysis —— 方法索引

> **本文件是「方法索引」，不是方法本身。**
> 目的：让 Agent 用最小上下文命中正确的方法文件（渐进式披露）。
> 用法：先读这里确定该加载哪个 `references/*.md`，再按需读取。

## When to Use

命中以下任一即启用本技能：

- 需要定义或核对**指标口径**（分子/分母/时间窗/过滤）
- 需要做**归因或拆解**（为什么涨/跌、贡献度、结构效应）
- 需要做**统计判断**（显著性、样本量、置信区间、A/B）
- 需要为结论选择**图表**
- 需要产出**面向业务方的报告**
- 遇到**口径不可比**、**数据质量**、**结论可靠性**的取舍

## Core Principle

> **没有决策的分析只是算术。**

每次分析前先问：**「如果结果是 X 而不是 Y，会有什么改变？」**
如果没有改变，先重构问题。

## Method Index —— 按需加载

| 场景 | 加载文件 |
|---|---|
| 指标口径不清、需要锁口径 | `references/metric-contracts.md` |
| 总量变化要归因、要拆贡献度 | `references/decomposition.md` |
| 要做显著性/对比/样本量判断 | `references/statistical-rigor.md` |
| 要选图表 / 避免图表误导 | `references/chart-selection.md` |
| 要选图表 / 感知诚实 / 色盲安全 / 渲染性能 | `references/visualization-engineering.md` |
| 要写业务报告 / 汇报 | `references/decision-briefs.md` |
| 遇到异常模式、不确定怎么判 | `references/pitfalls.md` |
| **财务**：三表、DCF、可比、单位经济、敏感性 | `references/finance.md` |
| **FP&A**：预算、滚动预测、差异分析、MBR | `references/fpa.md` |
| **销售**：管道速度、覆盖率、商机健康度、预测 | `references/sales-pipeline.md` |
| **实验**：A/B 设计、样本量、功效、早停规则 | `references/experimentation.md` |

**加载原则**：一次只加载当前任务需要的 1–2 个文件。不要全量读取。

## Capability Map —— 六域能力

| 域 | 触发信号 | 方法文件 |
|---|---|---|
| 通用分析（底座） | 所有任务 | metric-contracts / decomposition / statistical-rigor / pitfalls |
| 财务分析 | 营收/成本/利润/预算/估值 | `finance.md` |
| FP&A 规划 | 预算/预测/MBR/年度规划 | `fpa.md` |
| 销售与管道 | 管道/商机/漏斗/佣金 | `sales-pipeline.md` |
| 实验与增长 | 实验/A-B/灰度/功能开关 | `experimentation.md` |
| 可视化工程 | 图表/看板/可视化交付 | `visualization-engineering.md` + `chart-selection.md` |

## Statistical Rigor Checklist（常驻，无需加载文件）

- [ ] 样本量足够吗？（小 N = 置信区间宽到没有意义）
- [ ] 对比组公平吗？（同时间长度、同条件、同定义）
- [ ] 做了多次比较吗？（20 次检验会有 1 次「显著」是巧合）
- [ ] 效应量有意义吗？（统计显著 ≠ 业务重要）
- [ ] 不确定性量化了吗？（给区间，不只给点估计）
- [ ] 相关性被当成因果了吗？

## Core Rules（常驻摘要）

1. **先锁口径再计算**：实体、粒度、分子、分母、时间窗、时区、过滤、排除、来源。
2. **拆开再归因**：量价 / 结构 / 贡献度 / 分层 —— 详见 `references/decomposition.md`。
3. **不可比就说不可比**：时间长度、过滤、定义、粒度任一不一致都要对齐或标注。
4. **证据不足就明说**：宁可「尚不确定」，不要假确定。
5. **用户要求跳过检查时，结论照给，但局限照写**。
6. **每个建议必须带预期影响**。

## Output Standards（常驻）

1. **结论先行**，不是方法先行
2. **量化不确定性** —— 给区间，不只给点估计
3. **写明局限** —— 这份分析不能回答什么
4. **给下一步** —— 什么能加强结论
5. **业务语言**，不是技术语言（字段名/术语保留原文）

## Red Flags —— 出现这些必须停下来处理

- 用户要求「证明」一个预设结论
- 样本量不足以支撑推断
- 数据质量问题会推翻结论
- 存在无法控制的混淆因素
- KPI 定义在本期被改过（同比会失效）
- 同一个比率用了不同分母

## Related Skills

- `sql-query-review` —— 取数 SQL 的正确性与性能审查
- `dataset-profiling` —— 数据画像与质量体检
- `cohort-and-retention` —— 同期群与留存分析
