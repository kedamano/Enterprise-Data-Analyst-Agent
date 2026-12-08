"""企业级数据分析资产库（脱敏样例，单一数据源）。

这里的数据用于演示一个真实企业分析平台应有的文件分类、指标口径、数据资产、
SQL 模型、经营报告与知识治理记录。企业名称、门店和交易均为脱敏样例，
但字段、口径和跨文件数字保持一致，可直接用于 Agent 的查询、检索与报告演示。

文件库与知识库都从本模块读取，避免「文件一套、知识库另一套」的内容漂移。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class EnterpriseAsset:
    """一个可同时写入文件库与知识库的企业资产。"""

    path: str
    content: str
    mime: str
    kb_index: bool = True
    tags: tuple[str, ...] = ()

    @property
    def name(self) -> str:
        return self.path.rsplit("/", 1)[-1]

    @property
    def folder_path(self) -> str:
        return self.path.rsplit("/", 1)[0] if "/" in self.path else ""

    @property
    def data(self) -> bytes:
        return self.content.encode("utf-8")

    @property
    def byte_size(self) -> int:
        return len(self.data)


DEFAULT_KB_NAME = "企业知识库"
DEFAULT_KB_DESC = (
    "星河零售（脱敏样例）企业数据分析知识库：覆盖指标口径、经营分析、"
    "数据治理、SQL 模型、评审归档与数据资产说明。"
)


ENTERPRISE_ASSETS: tuple[EnterpriseAsset, ...] = (
    EnterpriseAsset(
        path="01-数据治理/01-制度规范/数据分级与访问控制制度.md",
        mime="text/markdown",
        tags=("治理", "权限", "安全"),
        content="""# 数据分级与访问控制制度

> 文档编号：GOV-SEC-001  
> 版本：v2.1  
> 责任部门：数据治理委员会 / 信息安全部  
> 生效日期：2026-07-01  
> 密级：内部  
> 适用主体：星河零售（脱敏样例）数据平台全部租户

## 1. 目的
规范经营数据的分级、授权、使用和留痕，确保分析人员只能访问完成工作所需的最小数据集。

## 2. 数据分级
| 等级 | 定义 | 示例 | 默认策略 |
|---|---|---|---|
| L1 公开 | 可对外披露 | 品牌介绍、公开商品目录 | 可公开访问 |
| L2 内部 | 企业内部经营信息 | 日销售、库存、渠道转化 | 按部门授权 |
| L3 敏感 | 可识别个人或高敏经营信息 | 手机号、收货地址、毛利明细 | 审批后最小授权 |
| L4 核心 | 影响公司安全与资金 | 支付密钥、银行账户、完整成本模型 | 双人审批、禁止导出 |

## 3. 角色权限
- 业务分析师：读取 L1/L2，按审批读取脱敏后的 L3。
- 数据工程师：维护 L1-L3 元数据与管道，不默认读取订单收货地址。
- 财务分析师：读取确认营收、退款与结算数据，不读取用户联系方式。
- 管理员：管理账号与权限，不自动获得业务数据内容访问权。

## 4. 使用要求
1. 分析查询只允许 SELECT，禁止绕过语义层直接访问生产库。
2. L3 数据导出必须脱敏，手机号保留前三位和后四位，邮箱保留域名。
3. 查询结果不得回传超出任务所需字段；附件与报告遵循同一密级。
4. 每月复核一次高权限账号，离职或转岗当日回收权限。

## 5. 审计留痕
记录用户、租户、查询目的、访问表、返回行数、导出动作和时间。审计日志保留 180 天，
涉及 L4 数据的操作保留 365 天。
""",
    ),
    EnterpriseAsset(
        path="01-数据治理/01-制度规范/数据质量SLA与告警手册.md",
        mime="text/markdown",
        tags=("治理", "数据质量", "SLA"),
        content="""# 数据质量 SLA 与告警手册

> 文档编号：GOV-DQ-002  
> 版本：v1.8  
> 责任部门：数据平台部  
> 生效日期：2026-08-01  
> 上游系统：OMS、支付中心、CRM、门店 POS、财务结算

## 1. 核心表 SLA
| 数据域 | 核心表 | 刷新时间 | 时效要求 | 责任团队 |
|---|---|---|---|---|
| 交易 | fact_orders | T+1 06:30 | 06:45 前可用 | 交易数据组 |
| 支付 | fact_payments | T+1 06:30 | 06:45 前可用 | 支付数据组 |
| 商品 | dim_products | 每日 05:00 | 06:00 前可用 | 主数据组 |
| 门店 | dim_stores | 每周一 05:00 | 08:00 前可用 | 主数据组 |
| 会员 | dim_customers | T+1 07:00 | 07:30 前可用 | 会员数据组 |

## 2. 六类质量规则
1. 完整性：订单号、支付单号、门店号、商品号不得为空。
2. 唯一性：fact_orders.order_id、fact_payments.payment_id 必须唯一。
3. 有效性：订单金额大于等于 0，退款金额不得超过实付金额。
4. 一致性：支付成功订单金额应与支付流水金额差异小于 0.5%。
5. 及时性：核心表延迟超过 SLA 15 分钟触发 P2 告警。
6. 准确性：确认营收与财务月结差异超过 0.5% 触发人工复核。

## 3. 告警等级
- P1：核心表不可用、金额对账差异超过 2%、敏感数据越权。15 分钟内响应。
- P2：SLA 延迟、空值率异常、主键重复。1 小时内响应。
- P3：分布突变、单维度波动超过 20%。当个工作日响应。

## 4. 止损与回溯
发现严重质量问题后，先冻结下游看板与 Agent 查询，再定位批次。修复后必须重跑
当日分区、更新数据质量记录，并在报告中披露影响范围与口径边界。
""",
    ),
    EnterpriseAsset(
        path="01-数据治理/02-元数据/数据资产目录.json",
        mime="application/json",
        tags=("元数据", "数据目录", "血缘"),
        content="""{
  "catalog_version": "2026.09",
  "company_alias": "星河零售（脱敏样例）",
  "owner": "数据治理委员会",
  "assets": [
    {
      "asset_id": "TRD-ORD-001",
      "name": "fact_orders",
      "display_name": "交易订单事实表",
      "domain": "交易",
      "layer": "DWD",
      "grain": "一行一个订单",
      "primary_key": ["order_id"],
      "source_system": "OMS",
      "refresh": "T+1 06:30",
      "classification": "L2",
      "owner": "交易数据组"
    },
    {
      "asset_id": "TRD-PAY-001",
      "name": "fact_payments",
      "display_name": "支付流水事实表",
      "domain": "支付",
      "layer": "DWD",
      "grain": "一行一笔支付尝试",
      "primary_key": ["payment_id"],
      "source_system": "支付中心",
      "refresh": "T+1 06:30",
      "classification": "L3",
      "owner": "支付数据组"
    },
    {
      "asset_id": "CUS-MEM-001",
      "name": "dim_customers",
      "display_name": "会员维度表",
      "domain": "会员",
      "layer": "DIM",
      "grain": "一行一个会员",
      "primary_key": ["customer_id"],
      "source_system": "CRM",
      "refresh": "T+1 07:00",
      "classification": "L3",
      "owner": "会员数据组"
    },
    {
      "asset_id": "PRD-SKU-001",
      "name": "dim_products",
      "display_name": "商品主数据",
      "domain": "商品",
      "layer": "DIM",
      "grain": "一行一个 SKU",
      "primary_key": ["sku_id"],
      "source_system": "PIM",
      "refresh": "每日 05:00",
      "classification": "L2",
      "owner": "主数据组"
    },
    {
      "asset_id": "STR-ORG-001",
      "name": "dim_stores",
      "display_name": "门店与区域维度",
      "domain": "门店",
      "layer": "DIM",
      "grain": "一行一个门店",
      "primary_key": ["store_id"],
      "source_system": "门店主数据",
      "refresh": "每周一 05:00",
      "classification": "L1",
      "owner": "主数据组"
    }
  ]
}
""",
    ),
    EnterpriseAsset(
        path="01-数据治理/02-元数据/指标血缘与责任矩阵.md",
        mime="text/markdown",
        tags=("元数据", "指标", "责任"),
        content="""# 指标血缘与责任矩阵

> 文档编号：GOV-LIN-003  
> 版本：v1.4  
> 责任部门：数据治理委员会  
> 覆盖周期：2026 年 Q3

## 核心血缘
```text
OMS 订单明细
  -> fact_orders
  -> dws_store_daily
  -> ads_revenue_daily
  -> 经营日报 / 营收分析 Agent

支付中心支付流水
  -> fact_payments
  -> fact_orders.paid_amount
  -> 确认营收、退款率、净营收

CRM 会员行为
  -> dim_customers
  -> dws_customer_cohort
  -> 留存、复购、会员经营分析
```

## 指标责任矩阵
| 指标 | 业务定义人 | 数据责任人 | 下游 | 变更审批 |
|---|---|---|---|---|
| GMV | 交易运营 | 交易数据组 | 经营日报、渠道分析 | 交易运营 + 数据治理 |
| 确认营收 | 财务 BP | 财务数据组 | 财务月报、经营分析 | 财务负责人 |
| 支付转化率 | 增长运营 | 会员数据组 | 漏斗诊断 | 增长负责人 |
| 30 日复购率 | 会员运营 | 会员数据组 | 会员专题 | 会员负责人 |
| 退款率 | 客服运营 | 支付数据组 | 质量周报 | 客服 + 财务 |

## 变更规则
指标新增或口径调整必须提交影响分析，说明历史数据是否重算、影响哪些报表和 Agent 模板。
未经审批不得直接修改语义层字段。
""",
    ),
    EnterpriseAsset(
        path="02-指标口径/企业经营指标字典-v3.2.md",
        mime="text/markdown",
        tags=("指标", "口径", "经营"),
        content="""# 企业经营指标字典

> 文档编号：MET-DICT-032  
> 版本：v3.2  
> 生效日期：2026-09-01  
> 责任部门：数据治理委员会 / 财务 BP  
> 适用范围：经营日报、周报、月报与数据分析 Agent

## 交易规模
- **GMV**：统计期内下单成功订单金额之和，含运费、含税，包含后续取消与退款订单。
- **有效 GMV**：GMV 剔除风控拦截、支付超时关闭和下单后 30 分钟内主动取消订单。
- **支付订单数**：成功支付的订单去重数；一个订单多次支付尝试只算一次。
- **客单价 AOV**：确认营收 / 支付订单数，不使用 GMV 作分子。

## 收入与利润
- **确认营收**：已完成履约且满足收入确认条件的订单实付金额，不含运费。
- **净营收**：确认营收 - 退款 - 平台券补贴 - 渠道佣金。
- **毛利**：净营收 - 商品成本 - 履约成本；毛利明细仅 L3 用户可见。

## 用户与转化
- **活跃买家**：统计期内在平台产生至少一笔支付成功订单的去重用户。
- **新客**：首次支付成功发生在统计期内的用户。
- **支付转化率**：支付用户数 / 访问 UV，分子分母均按 user_id 去重。
- **30 日复购率**：首购后 30 天内产生第二笔支付成功订单的用户 / 同期首购用户。

## 统一规则
1. 金额单位默认人民币元，展示时可按万或亿格式化。
2. 时间边界使用左闭右开区间，业务时区为 Asia/Shanghai。
3. 比率类指标必须分别聚合分子和分母，不能对日比率直接取平均。
4. 基期为 0 时增长率无定义，展示绝对增量，不返回 0% 或无穷大。
5. 同比、环比必须标注比较基期和是否重算历史口径。
""",
    ),
    EnterpriseAsset(
        path="02-指标口径/营收确认与退款口径.md",
        mime="text/markdown",
        tags=("营收", "退款", "财务"),
        content="""# 营收确认与退款口径

> 文档编号：MET-REV-007  
> 版本：v2.5  
> 生效日期：2026-07-15  
> 责任部门：财务 BP / 财务数据组

## 1. 收入确认
确认营收以订单完成履约（签收或服务完成）为确认时点，取用户实付金额，不含运费、
不含平台券补贴。跨月履约订单计入履约完成月，不按下单月确认。

## 2. 退款处理
- 权责发生制报表：退款冲减原订单所属期间。
- 现金流分析：退款计入实际退款发生期间。
- 两类口径不得混用，图表标题必须注明“权责口径”或“现金流口径”。

## 3. 渠道佣金
渠道佣金在实际结算月冲减净营收。未完成结算但已确认收入的订单，按合同费率计提，
并在月结时复核差异。

## 4. 对账
确认营收与财务总账差异应小于 0.5%。差异在 0.5%-2% 时标记“需复核”；
超过 2% 时冻结下游经营报告并触发 P1 数据质量事件。

## 5. 常见错误
- 用 GMV 替代确认营收。
- 把退款同时冲减 GMV 和确认营收，造成重复扣减。
- 使用支付时汇率以外的汇率折算跨境订单。
- 将运费计入商品收入，导致毛利率不可比。
""",
    ),
    EnterpriseAsset(
        path="02-指标口径/转化率漏斗与留存口径.md",
        mime="text/markdown",
        tags=("转化率", "漏斗", "留存"),
        content="""# 转化率漏斗与留存口径

> 文档编号：MET-FUN-011  
> 版本：v2.0  
> 责任部门：增长运营 / 会员数据组

## 漏斗层级
访问 UV -> 商品详情 UV -> 加购用户 -> 下单用户 -> 支付用户 -> 履约完成用户。

## 去重与归因
1. 所有层级默认按 user_id 去重，匿名访客用 anonymous_id 暂代。
2. 跨设备用户在登录后合并，历史匿名行为按 CRM 映射回溯 7 天。
3. 默认 7 天点击归因窗口，跨窗口行为不纳入同一漏斗。
4. 漏斗层级用户集合允许交叉，不能假设严格递减；比率必须按各层定义分母计算。

## 留存
- 次日留存：同期群用户在 D+1 有活跃行为。
- 7 日留存：同期群用户在 D+7 有活跃行为。
- 30 日复购：首购后 30 天内完成第二笔支付。
- 同期群分母固定为首购或首次活跃用户数，不随观察期变化。

## 示例
2026 年 9 月访问 UV 2,850,000，加购用户 186,000，支付用户 95,600。
访问到加购转化 6.53%，访问到支付转化 3.35%，加购到支付转化 51.40%。
""",
    ),
    EnterpriseAsset(
        path="03-经营分析/2026Q3经营分析报告.md",
        mime="text/markdown",
        tags=("经营分析", "Q3", "报告"),
        content="""# 星河零售 2026 年 Q3 经营分析报告

> 文档编号：BI-Q3-2026  
> 版本：v1.0  
> 数据截止：2026-09-30  
> 责任部门：经营分析部  
> 数据来源：ADS 经营集市、财务月结、CRM 同期群  
> 公司说明：星河零售为脱敏样例企业

## 1. 经营概览
Q3 GMV 为 5,963.6 万元，确认营收 4,916.7 万元，净营收 4,731.8 万元。
支付订单数 455,300，活跃买家 275,200，支付转化率由 7 月 3.10% 提升至 9 月 3.35%。

## 2. 月度趋势
| 月份 | GMV（万元） | 确认营收（万元） | 支付订单数 | 活跃买家 | 支付转化率 |
|---|---:|---:|---:|---:|---:|
| 2026-07 | 1,842.0 | 1,510.0 | 142,800 | 88,200 | 3.10% |
| 2026-08 | 1,987.6 | 1,635.0 | 151,600 | 91,400 | 3.20% |
| 2026-09 | 2,134.0 | 1,771.7 | 160,900 | 95,600 | 3.35% |

9 月 GMV 环比增长 7.37%，确认营收环比增长 8.36%。增长主要来自华东区域门店、
会员复购和移动端自然流量，不是单一促销活动驱动。

## 3. 结构变化
- 华东区域 GMV 占比由 38.6% 提升至 40.2%，贡献 Q3 增量的 48%。
- 会员支付订单占比由 54.8% 提升至 59.1%，会员 AOV 高于非会员 18.4%。
- 退款率由 7 月 4.3% 降至 9 月 3.9%，客服工单量同步下降 11.2%。

## 4. 风险与建议
1. 华中区域 9 月转化率下降 0.12 个百分点，需检查门店缺货与履约时效。
2. 新客 7 日留存为 31.8%，低于会员整体 39.4%，建议优化首购后第 3 天触达。
3. 毛利率受履约成本上升影响，净营收增长未完全转化为毛利增长。

## 5. 数据边界
本报告按权责发生制确认营收；GMV 含后续退款订单。经营结论不包含未完成月结的
渠道返佣调整，最终以财务月结为准。
""",
    ),
    EnterpriseAsset(
        path="03-经营分析/渠道转化漏斗诊断.md",
        mime="text/markdown",
        tags=("渠道", "漏斗", "增长"),
        content="""# 渠道转化漏斗诊断（2026 年 9 月）

> 文档编号：BI-FUN-202609  
> 版本：v1.1  
> 责任部门：增长运营部  
> 数据来源：埋点宽表、fact_orders、fact_payments

## 诊断结论
9 月访问 UV 2,850,000，商品详情 UV 1,710,000，加购用户 186,000，
下单用户 104,800，支付用户 95,600，履约完成用户 91,900。

| 层级 | 用户数 | 相对上一层转化率 |
|---|---:|---:|
| 访问 | 2,850,000 | - |
| 商品详情 | 1,710,000 | 60.00% |
| 加购 | 186,000 | 10.88% |
| 下单 | 104,800 | 56.34% |
| 支付 | 95,600 | 91.22% |
| 履约完成 | 91,900 | 96.13% |

## 渠道拆分
- 自然搜索：访问占比 36%，支付转化率 3.72%，为最高效率渠道。
- 会员触达：访问占比 22%，支付转化率 4.18%，但新增访问规模受触达频次限制。
- 信息流：访问占比 28%，支付转化率 2.54%，加购后流失偏高。
- 线下扫码：访问占比 14%，支付转化率 3.06%，受门店库存准确率影响。

## 建议
1. 信息流渠道优先排查商品详情到加购的落地页一致性。
2. 会员触达增加高复购 SKU 的个性化推荐，不扩大泛人群投放。
3. 线下扫码与门店库存表做日级对账，缺货门店暂停缺货商品投放。
""",
    ),
    EnterpriseAsset(
        path="03-经营分析/会员留存与复购专题.md",
        mime="text/markdown",
        tags=("会员", "留存", "复购"),
        content="""# 会员留存与复购专题

> 文档编号：BI-CRM-2026Q3  
> 版本：v1.0  
> 责任部门：会员运营部  
> 数据来源：CRM、dws_customer_cohort

## 核心发现
Q3 新增买家 96,400 人，30 日复购率 24.7%，同比提升 2.8 个百分点。
会员用户 30 日复购率 32.9%，非会员 15.6%，会员体系仍是复购的主要抓手。

## 同期群
| 首购月份 | 新增用户 | D1 留存 | D7 留存 | D30 留存 | 30 日复购率 |
|---|---:|---:|---:|---:|---:|
| 2026-07 | 30,800 | 42.1% | 33.5% | 24.9% | 24.2% |
| 2026-08 | 31,900 | 43.4% | 34.8% | 25.6% | 24.9% |
| 2026-09 | 33,700 | 44.0% | 35.1% | 待观察 | 待观察 |

## 关键分群
- 首购后第 3 天完成会员任务的新客，30 日复购率提升到 38.2%。
- 首购品类为家庭清洁的用户，复购周期中位数为 27 天。
- 首单使用大额券的用户复购率低于自然流量用户 6.4 个百分点，需要控制补贴依赖。

## 行动建议
1. 首购后 D+2 发送品类相关补货提醒，不统一发放大额券。
2. 对 30 天未复购但高浏览用户测试第二件折扣。
3. 以首购品类建立复购周期，不再使用全用户统一的 14 天触达节奏。
""",
    ),
    EnterpriseAsset(
        path="04-数据资产/交易域/orders_2026Q3_extract.csv",
        mime="text/csv",
        kb_index=False,
        tags=("订单", "交易", "CSV"),
        content="""order_id,order_date,region,store_id,channel,category,gmv,paid_amount,refund_amount,order_status,delivery_date
SO2607000181,2026-07-02,华东,SH-001,自然搜索,家庭清洁,328.00,298.00,0.00,已完成,2026-07-04
SO2607000194,2026-07-05,华南,GZ-003,信息流,个人护理,186.00,166.00,18.00,部分退款,2026-07-07
SO2607000228,2026-07-11,华北,BJ-002,会员触达,食品饮料,245.00,215.00,0.00,已完成,2026-07-12
SO2607000256,2026-07-18,华中,WH-001,线下扫码,家居用品,419.00,389.00,0.00,已完成,2026-07-21
SO2607000303,2026-07-26,华东,HZ-004,信息流,数码配件,699.00,649.00,59.00,部分退款,2026-07-29
SO2608000411,2026-08-03,华东,SH-001,会员触达,家庭清洁,356.00,326.00,0.00,已完成,2026-08-05
SO2608000468,2026-08-09,华南,SZ-005,自然搜索,食品饮料,278.00,248.00,0.00,已完成,2026-08-10
SO2608000512,2026-08-16,华北,BJ-002,信息流,个人护理,209.00,179.00,21.00,部分退款,2026-08-18
SO2608000577,2026-08-24,华中,CS-006,线下扫码,家居用品,468.00,438.00,0.00,已完成,2026-08-27
SO2609000681,2026-09-01,华东,HZ-004,自然搜索,数码配件,729.00,699.00,0.00,已完成,2026-09-03
SO2609000725,2026-09-08,华南,GZ-003,会员触达,家庭清洁,389.00,359.00,0.00,已完成,2026-09-10
SO2609000782,2026-09-15,华北,TJ-007,信息流,食品饮料,231.00,201.00,12.00,部分退款,2026-09-17
SO2609000844,2026-09-22,华东,SH-001,会员触达,个人护理,298.00,268.00,0.00,已完成,2026-09-24
SO2609000907,2026-09-28,华中,WH-001,线下扫码,家居用品,512.00,482.00,0.00,已完成,2026-10-01
""",
    ),
    EnterpriseAsset(
        path="04-数据资产/交易域/daily_sales_2026Q3.csv",
        mime="text/csv",
        kb_index=False,
        tags=("销售", "日汇总", "CSV"),
        content="""sales_date,month,region,channel,gmv,confirmed_revenue,paid_orders,active_buyers,refund_amount,refund_rate
2026-07-01,2026-07,华东,自然搜索,214800.00,176200.00,1640,1510,6120.00,0.0347
2026-07-01,2026-07,华南,信息流,183600.00,149500.00,1420,1308,8120.00,0.0543
2026-07-15,2026-07,华北,会员触达,232500.00,191300.00,1490,1264,6740.00,0.0352
2026-07-31,2026-07,华中,线下扫码,168900.00,137600.00,1230,1129,7310.00,0.0531
2026-08-01,2026-08,华东,自然搜索,228600.00,188400.00,1710,1572,5840.00,0.0310
2026-08-01,2026-08,华南,信息流,197200.00,160800.00,1500,1381,7950.00,0.0494
2026-08-15,2026-08,华北,会员触达,251400.00,206700.00,1570,1322,6180.00,0.0299
2026-08-31,2026-08,华中,线下扫码,179800.00,146300.00,1280,1174,6890.00,0.0471
2026-09-01,2026-09,华东,自然搜索,241900.00,201100.00,1780,1638,5230.00,0.0260
2026-09-01,2026-09,华南,信息流,205700.00,168600.00,1540,1420,7170.00,0.0425
2026-09-15,2026-09,华北,会员触达,268300.00,221900.00,1640,1389,5720.00,0.0258
2026-09-30,2026-09,华中,线下扫码,191600.00,155800.00,1330,1217,6440.00,0.0413
""",
    ),
    EnterpriseAsset(
        path="04-数据资产/商品域/products_master.csv",
        mime="text/csv",
        kb_index=False,
        tags=("商品", "主数据", "CSV"),
        content="""sku_id,product_name,category,brand,list_price,standard_cost,launch_date,status,owner_department
SKU-CLN-1001,植萃多效清洁剂,家庭清洁,清屿,129.00,58.00,2025-03-12,在售,家庭清洁事业部
SKU-CLN-1002,厨房重油清洁泡沫,家庭清洁,清屿,99.00,42.00,2025-08-01,在售,家庭清洁事业部
SKU-CLN-1003,浴室除垢喷雾,家庭清洁,清屿,89.00,36.00,2026-02-18,在售,家庭清洁事业部
SKU-CAR-2001,氨基酸洗发水,个人护理,沐野,159.00,67.00,2024-11-20,在售,个人护理事业部
SKU-CAR-2002,修护护发精油,个人护理,沐野,119.00,49.00,2025-12-05,在售,个人护理事业部
SKU-FOD-3001,低糖坚果能量包,食品饮料,山野集,69.00,31.00,2026-01-08,在售,食品事业部
SKU-FOD-3002,冷萃咖啡液组合,食品饮料,山野集,139.00,62.00,2025-06-15,在售,食品事业部
SKU-HOM-4001,可折叠收纳箱,家居用品,序居,229.00,102.00,2025-09-22,在售,家居事业部
SKU-DIG-5001,65W 氮化镓充电器,数码配件,弦电,299.00,136.00,2025-05-14,在售,数码事业部
SKU-DIG-5002,磁吸移动电源,数码配件,弦电,399.00,184.00,2026-04-06,在售,数码事业部
""",
    ),
    EnterpriseAsset(
        path="04-数据资产/门店域/stores_master.csv",
        mime="text/csv",
        kb_index=False,
        tags=("门店", "区域", "主数据"),
        content="""store_id,store_name,region,city,store_type,open_date,sales_manager,status
SH-001,上海静安旗舰店,华东,上海,体验店,2023-05-18,周宁,营业中
BJ-002,北京朝阳社区店,华北,北京,社区店,2024-03-08,李然,营业中
GZ-003,广州天河中心店,华南,广州,体验店,2023-09-22,陈嘉,营业中
HZ-004,杭州滨江仓店,华东,杭州,仓店一体,2025-01-16,吴桐,营业中
SZ-005,深圳南山快取店,华南,深圳,快取店,2025-06-11,林悦,营业中
CS-006,长沙岳麓社区店,华中,长沙,社区店,2025-10-20,黄琪,营业中
TJ-007,天津和平体验店,华北,天津,体验店,2026-02-14,赵凡,营业中
WH-001,武汉光谷中心店,华中,武汉,体验店,2023-12-02,孙可,营业中
""",
    ),
    EnterpriseAsset(
        path="04-数据资产/客户域/customer_cohorts_2026.csv",
        mime="text/csv",
        kb_index=False,
        tags=("客户", "同期群", "留存"),
        content="""cohort_month,first_order_users,member_users,non_member_users,d1_retention,d7_retention,d30_retention,d30_repurchase_rate,avg_first_order_amount
2026-01,28500,16900,11600,0.418,0.329,0.238,0.226,132.40
2026-02,24600,14500,10100,0.405,0.316,0.229,0.218,128.70
2026-03,27800,16500,11300,0.412,0.323,0.235,0.221,130.20
2026-04,29100,17300,11800,0.417,0.328,0.241,0.229,131.80
2026-05,30200,18100,12100,0.424,0.335,0.246,0.236,133.10
2026-06,31400,19000,12400,0.430,0.340,0.251,0.242,134.60
2026-07,30800,18700,12100,0.421,0.335,0.249,0.242,135.20
2026-08,31900,19500,12400,0.434,0.348,0.256,0.249,136.80
2026-09,33700,20800,12900,0.440,0.351,,,138.40
""",
    ),
    EnterpriseAsset(
        path="05-SQL与分析模型/01_metric_revenue_daily.sql",
        mime="application/sql",
        tags=("SQL", "营收", "日指标"),
        content="""-- 文档编号：SQL-MET-001 | 版本 v2.1 | 责任：财务数据组
-- 口径：确认营收按履约完成时点确认；时间区间左闭右开。
WITH fulfilled_orders AS (
    SELECT
        CAST(order_date AS DATE) AS business_date,
        store_id,
        order_id,
        paid_amount,
        refund_amount
    FROM fact_orders
    WHERE order_status = '已完成'
      AND order_date >= :start_date
      AND order_date < :end_date
),
daily AS (
    SELECT
        business_date,
        store_id,
        SUM(paid_amount) AS confirmed_revenue,
        SUM(refund_amount) AS refund_amount,
        COUNT(DISTINCT order_id) AS paid_orders
    FROM fulfilled_orders
    GROUP BY business_date, store_id
)
SELECT
    d.business_date,
    s.region,
    d.store_id,
    d.confirmed_revenue,
    d.refund_amount,
    d.paid_orders,
    ROUND(d.confirmed_revenue / NULLIF(d.paid_orders, 0), 2) AS avg_order_value
FROM daily d
LEFT JOIN dim_stores s ON s.store_id = d.store_id
ORDER BY d.business_date, d.store_id;
""",
    ),
    EnterpriseAsset(
        path="05-SQL与分析模型/02_funnel_conversion.sql",
        mime="application/sql",
        tags=("SQL", "漏斗", "转化率"),
        content="""-- 文档编号：SQL-FUN-002 | 版本 v1.6 | 责任：会员数据组
-- 分子分母统一按 user_id 去重；默认 7 天归因窗口。
WITH attribution_base AS (
    SELECT
        user_id,
        anonymous_id,
        event_time,
        event_name,
        landing_channel
    FROM dwd_user_event
    WHERE event_time >= :start_ts
      AND event_time < :end_ts
),
user_level AS (
    SELECT
        COALESCE(user_id, anonymous_id) AS visitor_key,
        MAX(CASE WHEN event_name = 'view' THEN 1 ELSE 0 END) AS visited,
        MAX(CASE WHEN event_name = 'product_view' THEN 1 ELSE 0 END) AS product_viewed,
        MAX(CASE WHEN event_name = 'add_to_cart' THEN 1 ELSE 0 END) AS added_to_cart,
        MAX(CASE WHEN event_name = 'place_order' THEN 1 ELSE 0 END) AS placed_order,
        MAX(CASE WHEN event_name = 'pay_success' THEN 1 ELSE 0 END) AS paid
    FROM attribution_base
    GROUP BY COALESCE(user_id, anonymous_id)
)
SELECT
    SUM(product_viewed) / NULLIF(SUM(visited), 0) AS visit_to_detail_rate,
    SUM(added_to_cart) / NULLIF(SUM(product_viewed), 0) AS detail_to_cart_rate,
    SUM(placed_order) / NULLIF(SUM(added_to_cart), 0) AS cart_to_order_rate,
    SUM(paid) / NULLIF(SUM(placed_order), 0) AS order_to_pay_rate,
    SUM(paid) / NULLIF(SUM(visited), 0) AS visit_to_pay_rate
FROM user_level;
""",
    ),
    EnterpriseAsset(
        path="05-SQL与分析模型/03_cohort_retention.sql",
        mime="application/sql",
        tags=("SQL", "留存", "同期群"),
        content="""-- 文档编号：SQL-CRM-003 | 版本 v1.3 | 责任：会员数据组
-- 同期群分母固定为首次支付用户数。
WITH first_paid AS (
    SELECT
        customer_id,
        MIN(CAST(payment_date AS DATE)) AS first_paid_date
    FROM fact_payments
    WHERE payment_status = 'SUCCESS'
    GROUP BY customer_id
),
cohorts AS (
    SELECT
        customer_id,
        DATE_TRUNC('month', first_paid_date) AS cohort_month,
        first_paid_date
    FROM first_paid
),
activities AS (
    SELECT
        p.customer_id,
        CAST(p.payment_date AS DATE) AS active_date
    FROM fact_payments p
    WHERE p.payment_status = 'SUCCESS'
)
SELECT
    c.cohort_month,
    COUNT(DISTINCT c.customer_id) AS cohort_users,
    COUNT(DISTINCT CASE
        WHEN a.active_date = c.first_paid_date + INTERVAL '1 day'
        THEN a.customer_id END) AS d1_users,
    COUNT(DISTINCT CASE
        WHEN a.active_date = c.first_paid_date + INTERVAL '7 day'
        THEN a.customer_id END) AS d7_users,
    COUNT(DISTINCT CASE
        WHEN a.active_date = c.first_paid_date + INTERVAL '30 day'
        THEN a.customer_id END) AS d30_users
FROM cohorts c
LEFT JOIN activities a ON a.customer_id = c.customer_id
GROUP BY c.cohort_month
ORDER BY c.cohort_month;
""",
    ),
    EnterpriseAsset(
        path="05-SQL与分析模型/04_data_quality_checks.sql",
        mime="application/sql",
        tags=("SQL", "数据质量", "校验"),
        content="""-- 文档编号：SQL-DQ-004 | 版本 v1.2 | 责任：数据平台部
-- 每日批次执行；任一 query 返回行即生成质量事件。

-- 1. 订单主键重复
SELECT order_id, COUNT(*) AS duplicate_rows
FROM fact_orders
WHERE dt = :batch_date
GROUP BY order_id
HAVING COUNT(*) > 1;

-- 2. 退款超过实付
SELECT order_id, paid_amount, refund_amount
FROM fact_orders
WHERE dt = :batch_date
  AND refund_amount > paid_amount;

-- 3. 支付成功但订单不存在
SELECT p.payment_id, p.order_id
FROM fact_payments p
LEFT JOIN fact_orders o ON o.order_id = p.order_id
WHERE p.dt = :batch_date
  AND p.payment_status = 'SUCCESS'
  AND o.order_id IS NULL;

-- 4. 门店维度缺失
SELECT o.store_id, COUNT(*) AS affected_orders
FROM fact_orders o
LEFT JOIN dim_stores s ON s.store_id = o.store_id
WHERE o.dt = :batch_date
  AND s.store_id IS NULL
GROUP BY o.store_id;
""",
    ),
    EnterpriseAsset(
        path="06-评审与归档/分析评审检查表.md",
        mime="text/markdown",
        tags=("评审", "质量", "归档"),
        content="""# 分析评审检查表

> 文档编号：REV-CHK-001  
> 版本：v3.0  
> 责任部门：经营分析部 / 数据治理委员会  
> 适用：经营报告、专题分析、Agent 自动生成报告

## 1. 问题定义
- [ ] 业务问题、分析对象和决策动作明确。
- [ ] 统计期、对比基期、业务时区明确。
- [ ] 口径与数据边界写清，未使用模糊词替代定义。

## 2. 数据与证据
- [ ] 每个数值结论可追溯到查询结果或原始资产。
- [ ] 关键指标同时展示分子、分母和单位。
- [ ] 数据质量问题、缺失与延迟影响已披露。
- [ ] 不使用旧测试数据或无法解释来源的数据。

## 3. 分析方法
- [ ] 同比、环比、贡献度和归因方法与指标类型匹配。
- [ ] 相关关系没有被表述为因果关系。
- [ ] 样本量不足、异常值和极端值被单独说明。
- [ ] 对关键结论进行了交叉验证或第二意见评审。

## 4. 结果表达
- [ ] 报告结论先于过程，图表标题包含指标、期间和口径。
- [ ] 图表与正文数字一致，避免重复堆叠无信息图表。
- [ ] 风险、限制条件和下一步动作清晰。
- [ ] 已按密级要求脱敏，不包含 L3/L4 原始敏感字段。

## 5. 归档
- [ ] 报告版本、作者、评审人、数据截止日期齐全。
- [ ] 查询 SQL、数据快照和知识入库记录已关联。
- [ ] 口径变更或历史重算已记录在版本发布记录中。
""",
    ),
    EnterpriseAsset(
        path="06-评审与归档/知识入库清单.json",
        mime="application/json",
        kb_index=False,
        tags=("知识库", "入库", "清单"),
        content="""{
  "corpus_id": "STAR-RETAIL-DA-2026Q3",
  "company_alias": "星河零售（脱敏样例）",
  "version": "1.0.0",
  "owner": "数据治理委员会",
  "effective_date": "2026-10-01",
  "classification": "internal_demo",
  "storage_policy": {
    "file_library": "按治理、口径、经营、资产、SQL、评审六类归档",
    "knowledge_base": "全部文本资产入库；数据资产 CSV 用于元数据与字段口径检索",
    "snapshot_retention": "180 days",
    "audit_retention": "365 days"
  },
  "knowledge_documents": [
    "01-数据治理/01-制度规范/数据分级与访问控制制度.md",
    "01-数据治理/01-制度规范/数据质量SLA与告警手册.md",
    "01-数据治理/02-元数据/数据资产目录.json",
    "01-数据治理/02-元数据/指标血缘与责任矩阵.md",
    "02-指标口径/企业经营指标字典-v3.2.md",
    "02-指标口径/营收确认与退款口径.md",
    "02-指标口径/转化率漏斗与留存口径.md",
    "03-经营分析/2026Q3经营分析报告.md",
    "03-经营分析/渠道转化漏斗诊断.md",
    "03-经营分析/会员留存与复购专题.md",
    "05-SQL与分析模型/01_metric_revenue_daily.sql",
    "05-SQL与分析模型/02_funnel_conversion.sql",
    "05-SQL与分析模型/03_cohort_retention.sql",
    "05-SQL与分析模型/04_data_quality_checks.sql",
    "06-评审与归档/分析评审检查表.md",
    "06-评审与归档/版本发布记录.md"
  ],
  "data_assets": [
    "04-数据资产/交易域/orders_2026Q3_extract.csv",
    "04-数据资产/交易域/daily_sales_2026Q3.csv",
    "04-数据资产/商品域/products_master.csv",
    "04-数据资产/门店域/stores_master.csv",
    "04-数据资产/客户域/customer_cohorts_2026.csv"
  ],
  "quality_gate": {
    "source_trace_required": true,
    "numeric_claim_grounding": "required",
    "manual_review_required_for_finance": true
  }
}
""",
    ),
    EnterpriseAsset(
        path="06-评审与归档/版本发布记录.md",
        mime="text/markdown",
        tags=("版本", "发布", "归档"),
        content="""# 企业分析资产版本发布记录

> 资产包：STAR-RETAIL-DA-2026Q3  
> 责任部门：数据治理委员会  
> 当前版本：1.0.0  
> 发布状态：已发布

| 版本 | 发布日期 | 变更内容 | 影响范围 | 评审人 |
|---|---|---|---|---|
| 0.9.0 | 2026-09-20 | 建立指标字典与数据目录初稿 | 经营分析、财务 | 王珂 |
| 0.9.5 | 2026-09-27 | 补充 Q3 经营报告与同期群数据 | 会员运营、增长 | 刘畅 |
| 1.0.0 | 2026-10-01 | 完成口径评审、数据质量规则和知识入库 | 全部分析 Agent | 数据治理委员会 |

## 发布说明
- 本版本作为企业级数据分析 Agent 的默认演示资产包。
- 所有企业名称、门店、用户与交易均为脱敏样例，不代表任何真实企业经营结果。
- 指标口径优先于视觉呈现；图表、报告和知识库检索均以本版本口径为准。
- 后续口径变更须增加版本号，并在本记录中说明历史重算范围。
""",
    ),
)


def asset_folders() -> tuple[str, ...]:
    """返回需要创建的全部目录路径（父目录在子目录之前）。"""
    folders: set[str] = set()
    for asset in ENTERPRISE_ASSETS:
        parts = asset.folder_path.split("/")
        for i in range(1, len(parts) + 1):
            folders.add("/".join(parts[:i]))
    return tuple(sorted(folders, key=lambda p: (p.count("/"), p)))


def knowledge_assets() -> tuple[EnterpriseAsset, ...]:
    return tuple(a for a in ENTERPRISE_ASSETS if a.kb_index)


def knowledge_docs() -> list[tuple[str, str]]:
    """兼容旧调用方：返回 (source, content) 列表。"""
    return [(a.path, a.content) for a in knowledge_assets()]

