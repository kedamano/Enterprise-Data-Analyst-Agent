import { useState } from "react";
import { Timeline } from "@/components/ui/timeline";
import type { TimelineTone } from "@/components/ui/timeline";
import {
  CheckCircle2,
  XCircle,
  Wrench,
  Sparkles,
  ChevronDown,
  ChevronUp,
  ListChecks,
  Bot,
  Database,
  Table,
  Clock,
  AlertCircle,
} from "@/components/icons";
import type { AgentEvent } from "@/lib/api";
import { stageLabel } from "@/lib/api";

/** 工具名 → 图标：让"这一步做了什么"在流里一眼可辨。 */
function toolIcon(tool: string) {
  const t = (tool || "").toLowerCase();
  if (t.includes("sql") || t.includes("query")) {
    return <Database className="h-3.5 w-3.5 text-brand" />;
  }
  if (t.includes("python") || t.includes("code") || t.includes("freeform")) {
    return <Table className="h-3.5 w-3.5 text-brand" />;
  }
  return <Wrench className="h-3.5 w-3.5 text-brand" />;
}

function fmtDuration(ms: number): string {
  if (ms < 1000) return `${Math.round(ms)}ms`;
  return `${(ms / 1000).toFixed(2)}s`;
}

export function StageTimeline({
  events,
  defaultExpanded,
  done,
  hasError,
}: {
  events: AgentEvent[];
  defaultExpanded?: boolean;
  /** 消息是否已终止（含连接中断/主动停止等非 FINISH 终止）。 */
  done?: boolean;
  /** 连接中断或主动停止：事件流没有终止态帧，需据此把时间线判为已停。 */
  hasError?: boolean;
}) {
  const [expanded, setExpanded] = useState(defaultExpanded ?? false);
  /** 展开某一行详情（扁平流里点一行看全文，不跳回嵌套卡片）。 */
  const [openRow, setOpenRow] = useState<number | null>(null);

  const execEvents = events.filter((e) => e.status === "EXECUTE" && e.step);
  const execTools = execEvents.map((e) => e.step?.tool).filter(Boolean) as string[];
  const successCount = execEvents.filter((e) => e.step?.status === "SUCCESS").length;
  const failed = events.some(
    (e) =>
      e.status === "ERROR" ||
      e.status === "FAILED" ||
      e.step?.status === "FAILED" ||
      e.step?.status === "ERROR",
  );
  const finished = events.some((e) => e.status === "FINISH");
  // CLARIFY/01：澄清是终止态（等用户回答），既不是失败也不该显示成"仍在运行"
  const clarified = events.some((e) => e.status === "CLARIFY");
  // 父级标记消息已终止（连接中断/主动停止）时，即使事件流停在 INIT 也不能显示「执行中」。
  const stoppedExternally = Boolean(done && hasError && !finished && !failed && !clarified);
  const running =
    !finished && !failed && !clarified && !stoppedExternally && events.length > 0;

  // 折叠态
  if (!expanded) {
    return (
      <button
        onClick={() => setExpanded(true)}
        className="flex w-full items-center gap-3 rounded-panel border border-rule bg-paper px-4 py-3 text-left shadow-[var(--shadow-card)] transition hover:border-brand-border hover:bg-[#fcfcff]"
      >
        <span className="grid h-7 w-7 shrink-0 place-items-center rounded-control bg-brand-soft text-brand"><ListChecks className="h-4 w-4" /></span>
        <span className="flex-1 truncate text-small text-ink-2">
          {running ? (
            <span className="inline-flex items-center gap-2">
              <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-brand" />
              执行中 ·{" "}
              {events[events.length - 1]?.status
                ? stageLabel(events[events.length - 1].status)
                : "..."}
            </span>
          ) : failed ? (
            <span className="text-danger">
              执行异常 · {successCount}/{execTools.length} 个工具成功
            </span>
          ) : stoppedExternally ? (
            <span className="text-danger">执行中断 · 连接已断开</span>
          ) : (
            <span>
              执行完成 · {execTools.length} 个工具
              {execTools.length > 0 && (
                <span className="ml-1.5 text-ink-3">({execTools.join(" / ")})</span>
              )}
            </span>
          )}
        </span>
        <ChevronDown className="h-5 w-5 shrink-0 text-ink-3" />
      </button>
    );
  }

  const data = events.map((ev, i) => {
    const isExec = ev.status === "EXECUTE" && !!ev.step;
    const terminal =
      ev.status === "FINISH" || ev.status === "ERROR" || ev.status === "FAILED";
    const isRunning = !terminal && i === events.length - 1;

    let content: React.ReactNode = null;
    let title = stageLabel(ev.status);
    let icon: React.ReactNode = null;
    let duration: string | undefined;

    if (isExec && ev.step) {
      const step = ev.step;
      const tool = step.tool ?? stageLabel(ev.status);
      title = tool;
      icon = toolIcon(tool);
      if (typeof step.execution_time_ms === "number") {
        duration = fmtDuration(step.execution_time_ms);
      }
      // 摘要常驻一行（截断），全文按需展开——避免每行都是一张卡片。
      const digest = step.digest?.trim();
      const hasMore = Boolean(digest && digest.length > 90);
      const open = openRow === i;
      content = (
        <>
          {digest && (
            <p
              className={`mt-0.5 font-mono text-small leading-snug text-ink-3 ${
                open ? "whitespace-pre-wrap break-words" : "truncate"
              }`}
            >
              {digest}
            </p>
          )}
          {step.error && (
            <p className="mt-0.5 text-small leading-snug text-danger">{step.error}</p>
          )}
          {hasMore && (
            <button
              onClick={(e) => {
                e.stopPropagation();
                setOpenRow(open ? null : i);
              }}
              className="mt-0.5 inline-flex items-center gap-0.5 text-small text-ink-2 transition hover:underline"
            >
              {open ? "收起详情" : "展开详情"}
              {open ? (
                <ChevronUp className="h-3 w-3" />
              ) : (
                <ChevronDown className="h-3 w-3" />
              )}
            </button>
          )}
        </>
      );
    } else if (ev.status === "UNDERSTAND" && ev.objective) {
      title = "理解业务目标";
       icon = <Bot className="h-3.5 w-3.5 text-brand" />;
      content = (
        <p className="mt-0.5 text-small leading-snug text-ink-2">{ev.objective}</p>
      );
    } else if (ev.status === "PLAN") {
      title = "生成分析计划";
       icon = <Sparkles className="h-3.5 w-3.5 text-brand" />;
      content = (
        <p className="mt-0.5 text-small leading-snug text-ink-3">
          已生成分析计划，将依次调用工具取证。
        </p>
      );
    } else if (ev.status === "REPORT") {
      title = "撰写分析报告";
       icon = <Sparkles className="h-3.5 w-3.5 text-brand" />;
      content = (
        <p className="mt-0.5 text-small leading-snug text-ink-2">正在撰写业务报告…</p>
      );
    } else if (ev.status === "CLARIFY") {
      title = "等待澄清";
      icon = <AlertCircle className="h-3.5 w-3.5 text-attention" />;
      content = (
        <p className="mt-0.5 text-small leading-snug text-attention">
          需要你补充口径后才能继续。
        </p>
      );
    } else if (terminal) {
      title = ev.status === "FINISH" ? "分析完成" : "流程终止";
      icon =
        ev.status === "FINISH" ? (
          <CheckCircle2 className="h-3.5 w-3.5 text-verified" />
        ) : (
          <XCircle className="h-3.5 w-3.5 text-danger" />
        );
      content = (
        <p className="mt-0.5 text-small leading-snug text-ink-3">
          {ev.status === "FINISH" ? "报告已生成，见下方结果。" : "流程异常终止。"}
        </p>
      );
    } else {
      title = stageLabel(ev.status);
       icon = <Clock className="h-3.5 w-3.5 text-brand" />;
      content = (
        <p className="mt-0.5 text-small leading-snug text-ink-3">
          {stageLabel(ev.status)}…
        </p>
      );
    }

    let tone: TimelineTone = "idle";
    if (ev.status === "ERROR" || ev.status === "FAILED") {
      tone = "error";
    } else if (ev.step?.status === "FAILED" || ev.step?.status === "ERROR") {
      tone = "error";
    } else if (isRunning) {
      tone = "active";
    } else if (ev.status === "REPORT" || ev.status === "CLARIFY") {
      tone = "warn";
    } else if (ev.status === "FINISH") {
      tone = "success";
    } else if (ev.status === "EXECUTE" && ev.step?.status === "SUCCESS") {
      tone = "success";
    } else if (
      ["INIT", "UNDERSTAND", "PLAN", "ANALYZE", "REFLECT"].includes(ev.status)
    ) {
      tone = "success";
    }

    return { title, content, tone, icon, duration };
  });

  return (
    <div>
      <div className="mb-3 flex items-center justify-between">
        <span className="text-small font-medium text-ink-3">执行过程</span>
        <button
          onClick={() => setExpanded(false)}
          className="inline-flex items-center gap-1 rounded-control px-2 py-1 text-small text-ink-3 transition hover:bg-canvas hover:text-ink"
        >
          收起 <ChevronUp className="h-4 w-4" />
        </button>
      </div>
      <Timeline data={data} />
    </div>
  );
}
