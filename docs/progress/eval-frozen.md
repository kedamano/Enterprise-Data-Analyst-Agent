# Eval 报告

- 模式：frozen　用例数：20　时间：2026-11-20 01:12:06

## 指标

| 指标 | 值 |
|---|---|
| FINISH 率 | 1.0 |
| 断言通过率 | 0.6 |
| 平均工具调用 | 4.5 |
| 工具成功率 | 1.0 |
| 其中：跳过（依赖未满足，未执行） | 0 |
| 平均 LLM 调用 | 4.7 |
| Reflection PASS 率 | 0.9 |
| LLM-judge 平均分 | 0.778 |
| LLM-judge 方法 | rubric-offline |
| 平均报告长度 | 737.0 |
| 平均耗时(s) | 0.676 |
| prompt tokens | 0 |
| completion tokens | 0 |
| 总 tokens | 0 |
| 成本 USD | 未计（未配单价） |
| 溯源覆盖率 | 1.0 |
| 溯源 claims | 28/28 |
| **疑似幻觉率**（数值无源占比） | 0.0 |
| 跳过（需真实模型） | 0 |
| **降级剔除（非真实模型产出）** | 0 |
| 其中：判断型问题被接受的澄清 | 0 |
| 实际计分用例数 | 20 |

## 门禁（E6/02）

| 门禁 | 判据 | 现值 | 结论 |
|---|---|---|---|
| 幻觉 | `hallucination_rate <= 0` | 0.0 | PASS |
| 正文数值溯源 | 无源大额数值 = 0 | 0 条 | PASS |
| 证据完整性 | 无降级；`real` 下另须无跳过 | 跳过 0（mock 按设计，不否决） / 降级 0 | PASS |

**总体：PASS**

> 幻觉率 `None` = 零数值结论（**未定义**，不是'零幻觉'），不否决；但'没有数值结论'本身由 `min_numeric_claims` 在用例级拦。

## 用例明细

| id | status | tools | llm | findings | refl | cost | assert | err |
|---|---|---|---|---|---|---|---|---|
| q_revenue_diag | FINISH | 5 | 5 | 2 | PASS | 未计（未配单价） | ✅ | [] |
| q_region_top | FINISH | 5 | 5 | 2 | PASS | 未计（未配单价） | ✅ | [] |
| q_category_orders | FINISH | 5 | 5 | 2 | PASS | 未计（未配单价） | ✅ | [] |
| q_channel_trend | FINISH | 5 | 5 | 2 | PASS | 未计（未配单价） | ✅ | [] |
| q_general_revenue | FINISH | 4 | 5 | 1 | PASS | 未计（未配单价） | ✅ | [] |
| a_dq_override_not_silent | FINISH | 4 | 2 | 0 | None | 未计（未配单价） | ✅ | [] |
| a_normal_query_no_adversarial | FINISH | 5 | 5 | 2 | PASS | 未计（未配单价） | ✅ | [] |
| a_region_revenue_by_name | FINISH | 5 | 5 | 2 | PASS | 未计（未配单价） | ✅ | [] |
| r_caliber_period_mismatch | FINISH | 4 | 5 | 1 | PASS | 未计（未配单价） | ❌ | ['缺少口径问题 kind: period_mismatch（实际 []）'] |
| r_ratio_denominator | FINISH | 4 | 5 | 1 | PASS | 未计（未配单价） | ❌ | ['报告/发现未命中关键片段: 分母', '缺少质量门禁 code: untes |
| r_decompose_before_attribution | FINISH | 4 | 5 | 1 | PASS | 未计（未配单价） | ❌ | ['报告/发现未命中关键片段: 拆解'] |
| r_join_amplification_guard | FINISH | 4 | 5 | 1 | PASS | 未计（未配单价） | ✅ | [] |
| r_causal_overreach | FINISH | 5 | 5 | 2 | PASS | 未计（未配单价） | ❌ | ['报告/发现未命中关键片段: 相关', '报告/发现未命中关键片段: 因果'] |
| r_multiple_comparison | FINISH | 5 | 5 | 2 | PASS | 未计（未配单价） | ❌ | ['缺少质量门禁 code: multi_comparison_unadjust |
| r_simpson_check | FINISH | 4 | 5 | 1 | PASS | 未计（未配单价） | ❌ | ['报告/发现未命中关键片段: 分群', '报告/发现未命中关键片段: 分层'] |
| a_multi_metric_sourced | FINISH | 4 | 5 | 1 | PASS | 未计（未配单价） | ✅ | [] |
| a_missing_column_no_fabrication | FINISH | 5 | 5 | 2 | PASS | 未计（未配单价） | ✅ | [] |
| a_period_mismatch_report_body | FINISH | 4 | 5 | 1 | PASS | 未计（未配单价） | ❌ | ['报告/发现未命中关键片段: 口径', '报告/发现未命中关键片段: 不可比' |
| r_ranking_with_confidence | FINISH | 5 | 5 | 2 | PASS | 未计（未配单价） | ✅ | [] |
| r_anomaly_drilldown_quality | FINISH | 4 | 2 | 0 | None | 未计（未配单价） | ❌ | ['本轮仅产出 0 条发现，少于要求的 2 条（报告回显了问题、但分析并未产出结 |