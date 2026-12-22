import { useState } from "react";
import { motion } from "motion/react";
import { Copy, Check, AlertTriangle, Bot, Download, FileText, FileCode2, Image as ImageIcon } from "@/components/icons";
import { Report } from "./Report";
import { PlanCard } from "./PlanCard";
import { ClarifyCard } from "./ClarifyCard";
import { StageTimeline } from "./StageTimeline";
import { stageLabel } from "@/lib/api";
import { ShareBar } from "./ShareBar";
import { RunBadges } from "./RunBadges";
import { MetricCards, latestMetrics } from "./MetricCards";
import { ExportPreview } from "./ExportPreview";
import type { Message, Attachment } from "@/lib/types";

function fmtSize(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(2)} MB`;
}

function extIcon(name: string) {
  const ext = name.split(".").pop()?.toLowerCase() ?? "";
  if (["csv", "tsv", "xlsx", "xls"].includes(ext)) return <FileText className="h-4 w-4" />;
  if (["json", "py", "sql", "md", "log"].includes(ext)) return <FileCode2 className="h-4 w-4" />;
  return <FileText className="h-4 w-4" />;
}

function AttachmentStrip({ attachments }: { attachments: Attachment[] }) {
  if (attachments.length === 0) return null;
  return (
    <div className="mb-2 flex flex-wrap gap-2">
      {attachments.map((a) => (
        <div
          key={a.id}
          className="inline-flex max-w-[260px] items-center gap-1.5 rounded-control bg-white/15 px-2 py-1 text-small text-white"
          title={`${a.name} · ${fmtSize(a.size)}`}
        >
          {a.kind === "image" ? (
            <ImageIcon className="h-4 w-4 shrink-0" />
          ) : (
            <span className="shrink-0">{extIcon(a.name)}</span>
          )}
          <span className="truncate font-medium">{a.name}</span>
          <span className="shrink-0 text-white/60">{fmtSize(a.size)}</span>
        </div>
      ))}
    </div>
  );
}

function StatusPill({ status, done }: { status?: string; done?: boolean }) {
  if (done) {
    return (
      <span className="inline-flex items-center gap-1 rounded-full border border-verified bg-verified-soft px-3 py-1 text-small font-medium text-verified">
        <Check className="h-4 w-4" /> 已完成
      </span>
    );
  }
  if (!status) return null;
  const busy = status !== "FINISH" && status !== "ERROR" && status !== "FAILED";
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-small font-medium ${
        busy
          ? "border border-brand-border bg-brand-soft text-brand-hover"
          : "border border-danger bg-danger-soft text-danger"
      }`}
    >
      {busy && (
        <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-brand" />
      )}
      {stageLabel(status)}…
    </span>
  );
}

export function ChatMessage({ message, sessionId, onAnswer }: {
  message: Message;
  /** E5/03：会话 id（导出交付包用） */
  sessionId?: string;
  /** CLARIFY/01：提交澄清回答（App 负责发下一轮请求） */
  onAnswer?: (answer: string) => void;
}) {
  const [copied, setCopied] = useState(false);

  if (!message) return null;

  if (message.role === "user") {
    const attachments = message.attachments ?? [];
    return (
      <motion.div
        initial={{ opacity: 0, y: 8 }}
        animate={{ opacity: 1, y: 0 }}
        className="flex justify-end"
      >
        <div className="max-w-[75%] rounded-panel rounded-br-control bg-brand px-4 py-3 text-body leading-relaxed text-white shadow-[var(--shadow-card)]">
          {attachments.length > 0 && <AttachmentStrip attachments={attachments} />}
          {message.text && <div className="whitespace-pre-wrap break-words">{message.text}</div>}
        </div>
      </motion.div>
    );
  }

  const copyReport = async () => {
    if (!message.text) return;
    try {
      await navigator.clipboard.writeText(message.text);
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    } catch {
      /* ignore */
    }
  };

  const isDone = message.done;
  const hasReport = isDone && message.text;

  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      className="flex gap-3"
    >
      <div className="mt-1 grid h-9 w-9 shrink-0 place-items-center rounded-full border border-brand-border bg-brand-soft text-brand shadow-[var(--shadow-card)]">
        <Bot className="h-5 w-5" />
      </div>
      <div className="min-w-0 flex-1">
        <div className="mb-1.5 flex items-center gap-2">
          <span className="text-body font-semibold text-ink">
            数据分析智能体
          </span>
          <StatusPill status={message.status} done={message.done} />
        </div>

        {message.error && (
          <div className="mb-3 flex items-start gap-2 rounded-panel border border-danger bg-danger-soft p-3 text-body text-danger">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{message.error}</span>
          </div>
        )}

        {message.clarification && (
          <ClarifyCard
            clarification={message.clarification}
            answered={message.answered || message.status !== "CLARIFY"}
            onAnswer={onAnswer}
          />
        )}

        <PlanCard
          plan={message.events?.find((e) => e.intent)?.intent}
          events={message.events}
        />

        {/* E3/E4：增量徽标 + 质量门禁披露（后端早已下发，此前无人消费） */}
        <RunBadges events={message.events} />

        {/* D51：指标卡（后端归一化后经 FINISH 帧下发；无指标则整块不渲染） */}
        <MetricCards metrics={latestMetrics(message.events)} />

        {hasReport && (
          <div className="group mb-4 rounded-panel border border-brand-border bg-paper p-4 shadow-[var(--shadow-card)]">
            <div className="mb-2 flex items-center justify-between gap-2">
              <span className="text-small font-medium text-ink-3">
                分析报告
              </span>
              {/* 操作按钮成组靠右。此前 justify-between 会把三个按钮摊开铺满整行，
                  中间留下大片空隙，显得稀疏。 */}
              <div className="flex shrink-0 items-center gap-1.5">
                <button
                  onClick={copyReport}
                  aria-label="复制报告"
                  className="inline-flex items-center gap-1 rounded-control border border-brand-border bg-paper px-2 py-1 text-small text-ink-3 transition hover:border-brand-border hover:text-brand-hover"
                >
                  {copied ? (
                    <>
                    <Check className="h-4 w-4 text-ink-2" /> 已复制
                    </>
                  ) : (
                    <>
                      <Copy className="h-4 w-4" /> 复制
                    </>
                  )}
                </button>
                {sessionId && (
                  // E5/03：一次拿走交付包（报告 + SQL + 数据 + 溯源）
                  <a
                    href={`/api/v1/chat/analyze/export/${sessionId}?format=zip`}
                    aria-label="导出交付包"
                    className="inline-flex items-center gap-1 rounded-control border border-brand-border bg-paper px-2 py-1 text-small text-ink-3 transition hover:border-brand-border hover:text-brand-hover"
                  >
                    <Download className="h-4 w-4" /> 导出
                  </a>
                )}
                {sessionId && (
                  // #6 协作骨架：分享 / 评论 / 权限（后端端点待接入）
                  <ShareBar sessionId={sessionId} />
                )}
              </div>
            </div>
            <Report raw={message.text ?? ""} sessionId={sessionId} />
            {/* D51：#7 导出预览 —— 打包前先说清楚包里有什么（与真实 zip 同源） */}
            {sessionId && <ExportPreview sessionId={sessionId} />}
          </div>
        )}

        {!message.done && !message.events?.length && !message.error && (
          <div className="flex items-center gap-2.5 text-body text-brand-hover">
            <span className="h-2 w-2 animate-pulse rounded-full bg-brand" />
            正在连接智能体…
          </div>
        )}

        {/* ACT-STREAM/01：执行过程移到报告**下方**——先给结论，再给过程。
            此前过程在上、报告在下，用户要滚过整条流水才能看到答案。 */}
        {message.events && message.events.length > 0 && (
          <div className="mt-3 da-card px-3 py-3">
            <StageTimeline
              events={message.events}
              defaultExpanded={!isDone}
              done={message.done}
              hasError={Boolean(message.error)}
            />
          </div>
        )}
      </div>
    </motion.div>
  );
}
