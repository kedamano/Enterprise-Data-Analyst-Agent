import { useState } from "react";
import { ChevronDown, ChevronUp, ListChecks, Plus, Sparkles, Trash2 } from "@/components/icons";
import type { AnalysisPlan, AnalysisPlanStep } from "@/lib/api";

const TOOL_OPTIONS = [
  { value: "sql_query", label: "SQL 查询" },
  { value: "schema_search", label: "Schema 发现" },
  { value: "python", label: "Python 计算" },
  { value: "knowledge_search", label: "知识检索" },
  { value: "visualization", label: "图表生成" },
  { value: "freeform", label: "自由步骤" },
];

function normalize(plan: AnalysisPlan): AnalysisPlan {
  return {
    ...plan,
    steps: plan.steps.map((s, i) => ({
      ...s,
      id: s.id || `step_${i + 1}`,
      objective: s.objective.trim(),
      action: s.action || s.objective.trim(),
      tool: s.tool || "sql_query",
    })),
  };
}

/**
 * P0-3：可编辑分析计划。
 *
 * 用户不再只能被动等报告：展开后可以改每一步的目标/工具、删步骤或加步骤，
 * 然后按修改后的计划重跑（后端通过 plan_override 跳过 planner 首次规划）。
 */
export function PlanEditor({
  plan,
  onRerun,
  disabled,
}: {
  plan: AnalysisPlan;
  onRerun?: (plan: AnalysisPlan) => void;
  disabled?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState<AnalysisPlan>(() => normalize(plan));

  if (!plan.steps || plan.steps.length === 0) return null;

  const updateStep = (index: number, patch: Partial<AnalysisPlanStep>) => {
    setDraft((prev) => ({
      ...prev,
      steps: prev.steps.map((s, i) => (i === index ? { ...s, ...patch } : s)),
    }));
  };

  const removeStep = (index: number) => {
    setDraft((prev) => ({
      ...prev,
      steps: prev.steps.filter((_, i) => i !== index),
    }));
  };

  const addStep = () => {
    setDraft((prev) => ({
      ...prev,
      steps: [
        ...prev.steps,
        {
          id: `step_${prev.steps.length + 1}`,
          objective: "",
          action: "",
          tool: "sql_query",
        },
      ],
    }));
  };

  const rerun = () => {
    const next = normalize(draft);
    if (next.steps.length === 0 || next.steps.some((s) => !s.objective)) return;
    onRerun?.(next);
  };

  return (
    <div
      className="mb-3 rounded-panel border border-rule bg-paper shadow-[var(--shadow-card)]"
      data-testid="plan-editor"
    >
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="flex w-full items-center gap-2.5 px-3.5 py-3 text-left"
      >
        <span className="grid h-6 w-6 shrink-0 place-items-center rounded-control bg-brand-soft text-brand">
          <ListChecks className="h-3.5 w-3.5" />
        </span>
        <span className="text-small font-medium text-ink-2">分析计划</span>
        <span className="rounded-full bg-canvas px-2 py-0.5 text-micro text-ink-3">
          {draft.steps.length} 步
        </span>
        <span className="ml-auto text-micro text-ink-3">
          {open ? "收起" : "查看 / 编辑"}
        </span>
        {open ? (
          <ChevronUp className="h-4 w-4 shrink-0 text-ink-3" />
        ) : (
          <ChevronDown className="h-4 w-4 shrink-0 text-ink-3" />
        )}
      </button>

      {open && (
        <div className="border-t border-rule px-3.5 pb-3.5 pt-3">
          {draft.goal && (
            <p className="mb-2.5 text-small leading-relaxed text-ink-2">
              <span className="font-medium text-ink">目标：</span>
              {draft.goal}
            </p>
          )}
          <ol className="space-y-2">
            {draft.steps.map((step, i) => (
              <li
                key={step.id || i}
                className="rounded-control border border-rule bg-canvas/40 p-2.5"
              >
                <div className="mb-1.5 flex items-center gap-2">
                  <span className="grid h-5 w-5 shrink-0 place-items-center rounded-full bg-paper text-micro font-semibold text-ink-3 ring-1 ring-rule">
                    {i + 1}
                  </span>
                  <select
                    value={step.tool}
                    onChange={(e) => updateStep(i, { tool: e.target.value })}
                    aria-label={`第 ${i + 1} 步工具`}
                    className="rounded-control border border-rule bg-paper px-2 py-1 text-micro text-ink-2 outline-none focus:border-brand"
                  >
                    {TOOL_OPTIONS.some((o) => o.value === step.tool) ? null : (
                      <option value={step.tool}>{step.tool}</option>
                    )}
                    {TOOL_OPTIONS.map((o) => (
                      <option key={o.value} value={o.value}>
                        {o.label}
                      </option>
                    ))}
                  </select>
                  <button
                    type="button"
                    onClick={() => removeStep(i)}
                    aria-label={`删除第 ${i + 1} 步`}
                    className="ml-auto grid h-6 w-6 place-items-center rounded-control text-ink-3 transition hover:bg-danger-soft hover:text-danger"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
                <input
                  value={step.objective}
                  onChange={(e) => updateStep(i, { objective: e.target.value })}
                  aria-label={`第 ${i + 1} 步目标`}
                  placeholder="这一步要完成什么"
                  className="w-full rounded-control border border-rule bg-paper px-2.5 py-1.5 text-small text-ink outline-none transition placeholder:text-ink-3 focus:border-brand focus:ring-2 focus:ring-brand/15"
                />
              </li>
            ))}
          </ol>

          <div className="mt-2.5 flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={addStep}
              className="da-btn-secondary h-8"
            >
              <Plus className="h-3.5 w-3.5" /> 添加步骤
            </button>
            {onRerun && (
              <button
                type="button"
                onClick={rerun}
                disabled={disabled || draft.steps.length === 0 || draft.steps.some((s) => !s.objective.trim())}
                className="da-brand-btn inline-flex h-8 items-center gap-1.5 px-3 text-small font-medium disabled:opacity-50"
              >
                <Sparkles className="h-3.5 w-3.5" /> 按此计划重新分析
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
