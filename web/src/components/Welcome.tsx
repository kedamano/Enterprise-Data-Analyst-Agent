import {
  ArrowUp,
  BookOpen,
  Database,
  ShieldCheck,
  Sparkles,
  Upload,
} from "@/components/icons";

const EXAMPLES = [
  "对比各区域营收表现，识别增长最快的地区",
  "分析最近半年的月度销售趋势并预测下个月",
  "找出销售额异常波动的产品并解释原因",
  "统计各客户类别的消费占比与复购率",
  "诊断数据质量：缺失值、重复记录与异常分布",
  "查询 orders 表的总行数",
];

/**
 * 三张能力卡各自对应左侧导航里的一个真实资产，不是营销词：
 * 数据源 / 知识库 / 报告溯源。三者互不重复，且都可在本产品内验证。
 */
const HIGHLIGHTS = [
  {
    icon: Database,
    title: "连接真实数据",
    desc: "只读接入主数据库与命名数据源，也可直接上传 CSV / Excel 文件。",
  },
  {
    icon: BookOpen,
    title: "引用业务口径",
    desc: "指标定义、区域划分等口径文档入库后，回答会标出引用来源。",
  },
  {
    icon: ShieldCheck,
    title: "结论可追溯",
    desc: "每条结论附带工具调用与数据依据，可导出交付包供他人复核。",
  },
];

/**
 * 落地首页（聊天区为空时展示）。
 * 三个快速入口直接打开真实资产面板（上传文件 / 加知识 / 连数据源），
 * 不放只读的 vanity 仪表盘，也不放「新建分析」——落地页本身已是空白新会话。
 */
export function Welcome({
  onPick,
  onUpload,
  onAddKnowledge,
  onDataSources,
}: {
  onPick: (q: string) => void;
  onUpload?: () => void;
  onAddKnowledge?: () => void;
  onDataSources?: () => void;
}) {
  return (
    <div className="relative flex h-full flex-col overflow-y-auto bg-paper px-4 sm:px-6">
      {/* 低对比网格只做空间锚点，不铺装饰光晕 */}
      <div
        aria-hidden
        className="da-grid-bg pointer-events-none absolute inset-x-0 top-0 h-[420px]"
      />

      <div className="da-fade-up relative z-10 mx-auto my-auto w-full max-w-4xl pb-6 pt-10 text-center">
        <div className="mx-auto mb-5 inline-flex items-center gap-1.5 rounded-full border border-rule bg-paper px-3 py-1 text-micro font-medium text-ink-2 shadow-[var(--shadow-card)]">
          <Sparkles className="h-3.5 w-3.5 text-brand" />
          企业级数据分析工作台
        </div>

        <h1 className="text-balance text-display font-semibold tracking-tight text-ink">
          数据分析智能体
        </h1>

        <p className="mx-auto mt-3.5 max-w-2xl text-body leading-relaxed text-ink-2">
          描述一个业务问题，智能体会自行取数、计算并给出结论，每一步都留下可复核的依据。
        </p>

        {/* 能力说明：三张卡各自对应一个真实资产 */}
        <div className="mt-8 grid grid-cols-1 gap-3 text-left sm:grid-cols-3">
          {HIGHLIGHTS.map(({ icon: Icon, title, desc }) => (
            <div
              key={title}
              className="da-card group p-4"
            >
              <div className="mb-3 flex items-center gap-2.5">
                <div className="grid h-8 w-8 shrink-0 place-items-center rounded-control bg-brand-soft text-brand ring-1 ring-brand-border/60">
                  <Icon className="h-4 w-4" />
                </div>
                <h3 className="text-small font-semibold text-ink">{title}</h3>
              </div>
              <p className="text-small leading-relaxed text-ink-3">{desc}</p>
            </div>
          ))}
        </div>

        {/* 快速开始：三个真实资产入口 */}
        <div className="mt-4 flex flex-wrap items-center justify-center gap-2">
          {onUpload && (
            <button
              type="button"
              onClick={onUpload}
              className="da-btn-secondary"
            >
              <Upload className="h-4 w-4 text-brand" /> 上传文件
            </button>
          )}
          {onAddKnowledge && (
            <button
              type="button"
              onClick={onAddKnowledge}
              className="da-btn-secondary"
            >
              <BookOpen className="h-4 w-4 text-brand" /> 添加知识
            </button>
          )}
          {onDataSources && (
            <button
              type="button"
              onClick={onDataSources}
              className="da-btn-secondary"
            >
              <Database className="h-4 w-4 text-brand" /> 查看数据源
            </button>
          )}
        </div>

        {/* 示例问题 */}
        <div className="mt-10 text-left">
          <div className="mb-3 flex items-baseline justify-between">
            <span className="da-eyebrow">示例问题</span>
            <span className="hidden text-small text-ink-3 sm:block">
              点击即发送，或在下方输入自己的问题
            </span>
          </div>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {EXAMPLES.map((ex) => (
              <button
                key={ex}
                onClick={() => onPick(ex)}
                className="group flex items-center justify-between gap-3 rounded-panel border border-rule bg-paper px-3.5 py-2.5 text-left text-small text-ink-2 shadow-[var(--shadow-card)] transition hover:border-brand-border hover:bg-brand-soft/60 hover:text-ink"
              >
                <span className="truncate">{ex}</span>
                <ArrowUp className="h-3.5 w-3.5 shrink-0 rotate-45 text-ink-3 transition group-hover:text-brand" />
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
