import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Clock,
  Loader2,
  MessageSquare,
  Plus,
  RefreshCw,
  Sparkles,
  Trash2,
  Users,
} from "@/components/icons";
import { subscribeJson } from "@/lib/sse";
import {
  answerLeadThread,
  confirmLead,
  createLead,
  deleteLead,
  fetchLead,
  fetchLeads,
  runLeadThread,
  type Lead,
  type LeadThread,
} from "@/lib/api";

function stateBadge(state: string): { text: string; cls: string } {
  if (state === "needs_you") return { text: "需要你确认", cls: "border-attention/30 bg-attention-soft text-attention" };
  if (state === "done") return { text: "已完成", cls: "border-verified/30 bg-verified-soft text-verified" };
  if (state === "review") return { text: "待验收", cls: "border-attention/30 bg-attention-soft text-attention" };
  if (state === "running" || state === "doing") return { text: "进行中", cls: "border-brand-border bg-brand-soft text-brand-hover" };
  if (state === "error") return { text: "失败", cls: "border-danger/30 bg-danger-soft text-danger" };
  return { text: "待办", cls: "border-rule bg-canvas text-ink-3" };
}

function ThreadRow({
  leadId,
  thread,
  onRefresh,
}: {
  leadId: string;
  thread: LeadThread;
  onRefresh: () => void;
}) {
  const [answer, setAnswer] = useState("");
  const [busy, setBusy] = useState(false);
  const badge = stateBadge(thread.state);

  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    try {
      await fn();
      onRefresh();
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="rounded-panel border border-rule bg-paper p-3 shadow-[var(--shadow-card)]">
      <div className="flex items-start gap-2">
        <span className="mt-0.5 grid h-5 w-5 shrink-0 place-items-center rounded-full bg-canvas text-micro font-semibold text-ink-3">
          {thread.n}
        </span>
        <div className="min-w-0 flex-1">
          <p className="text-small font-semibold text-ink">{thread.title}</p>
          {thread.brief && <p className="mt-0.5 line-clamp-2 text-micro text-ink-3">{thread.brief}</p>}
        </div>
        <span className={`inline-flex shrink-0 items-center gap-1 rounded-full border px-2 py-0.5 text-micro font-medium ${badge.cls}`}>
          {thread.state === "running" && <Loader2 className="h-3 w-3 animate-spin" />}
          {thread.state === "done" && <CheckCircle2 className="h-3 w-3" />}
          {thread.state === "needs_you" && <AlertCircle className="h-3 w-3" />}
          {badge.text}
        </span>
      </div>
      {thread.last_reply && (
        <p className="mt-2 rounded-control bg-canvas/60 px-2.5 py-2 text-micro leading-relaxed text-ink-2">
          {thread.last_reply}
        </p>
      )}
      {thread.error && (
        <p className="mt-2 rounded-control border border-danger/25 bg-danger-soft px-2.5 py-2 text-micro text-danger">
          {thread.error}
        </p>
      )}
      {thread.needs_you && (
        <div className="mt-2 flex items-center gap-1.5">
          <input
            value={answer}
            onChange={(e) => setAnswer(e.target.value)}
            placeholder="输入口径/维度回答"
            aria-label={`回答 ${thread.title}`}
            className="h-8 flex-1 rounded-control border border-attention/30 bg-paper px-2.5 text-micro outline-none focus:border-attention"
          />
          <button
            type="button"
            disabled={busy || !answer.trim()}
            onClick={() => void act(async () => {
              await answerLeadThread(leadId, thread.card_id, answer.trim());
              setAnswer("");
            })}
            className="inline-flex h-8 items-center gap-1 rounded-control bg-attention px-2.5 text-micro font-medium text-white disabled:opacity-50"
          >
            <MessageSquare className="h-3 w-3" /> 回答
          </button>
        </div>
      )}
      {(thread.state === "todo" || thread.state === "doing" || thread.state === "error") && (
        <button
          type="button"
          disabled={busy}
          onClick={() => void act(() => runLeadThread(leadId, thread.card_id))}
          className="da-btn-secondary mt-2 inline-flex h-7 items-center gap-1 px-2.5 text-micro disabled:opacity-50"
        >
          <Sparkles className="h-3 w-3" /> 运行该线程
        </button>
      )}
    </div>
  );
}

export function LeadView() {
  const [leads, setLeads] = useState<Lead[]>([]);
  const [leadId, setLeadId] = useState("");
  const [lead, setLead] = useState<Lead | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [title, setTitle] = useState("");
  const [goal, setGoal] = useState("");
  const [parallel, setParallel] = useState(2);
  const [autoRun, setAutoRun] = useState(false);
  const [reviewMode, setReviewMode] = useState("final");
  const [formation, setFormation] = useState("pincer");

  const loadLeads = useCallback(async () => {
    try {
      const res = await fetchLeads();
      setLeads(res.leads);
      setLeadId((prev) => (prev && res.leads.some((l) => l.id === prev) ? prev : res.leads[0]?.id ?? ""));
      if (res.leads.length === 0) setLoading(false);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载主管失败");
      setLoading(false);
    }
  }, []);

  const loadLead = useCallback(async (id: string, silent = false) => {
    if (!id) {
      setLead(null);
      return;
    }
    if (!silent) setLoading(true);
    try {
      const res = await fetchLead(id);
      setLead(res.lead);
      setError(null);
    } catch (e) {
      if (!silent) setError(e instanceof Error ? e.message : "加载主管失败");
    } finally {
      if (!silent) setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadLeads();
  }, [loadLeads]);

  useEffect(() => {
    void loadLead(leadId);
  }, [leadId, loadLead]);

  useEffect(() => {
    if (!leadId) return;
    const close = subscribeJson<{ lead: Lead }>(
      `/api/v1/leads/${encodeURIComponent(leadId)}/stream`,
      (data) => setLead(data.lead),
    );
    if (close) return close;
    const timer = window.setInterval(() => void loadLead(leadId, true), 3000);
    return () => window.clearInterval(timer);
  }, [leadId, loadLead]);

  const refresh = useCallback(() => {
    void loadLead(leadId, true);
    void loadLeads();
  }, [leadId, loadLead, loadLeads]);

  const create = async () => {
    if (!goal.trim()) return;
    try {
      const res = await createLead({
        title: title.trim() || "分析主管",
        goal: goal.trim(),
        parallel,
        auto_run: autoRun,
        review_mode: reviewMode,
        formation,
      });
      setTitle("");
      setGoal("");
      await loadLeads();
      setLeadId(res.lead.id);
      setLead(res.lead);
    } catch (e) {
      setError(e instanceof Error ? e.message : "创建主管失败");
    }
  };

  const remove = async (id: string) => {
    try {
      await deleteLead(id);
      await loadLeads();
    } catch (e) {
      setError(e instanceof Error ? e.message : "删除主管失败");
    }
  };

  return (
    <div className="flex h-full min-h-0 flex-col bg-paper">
      <div className="da-page-header">
        <span className="grid h-8 w-8 shrink-0 place-items-center rounded-control bg-brand-soft text-brand">
          <Users className="h-4 w-4" />
        </span>
        <h1>分析主管</h1>
        <span className="hidden text-small text-ink-3 sm:inline">
          只拆目标、编排线程、汇总汇报，不直接查数
        </span>
        <div className="ml-auto flex items-center gap-2">
          <button
            type="button"
            onClick={refresh}
            className="grid h-9 w-9 place-items-center rounded-control border border-rule bg-paper text-ink-3 transition hover:border-brand-border hover:bg-brand-soft hover:text-brand-hover"
            title="刷新"
            aria-label="刷新主管"
          >
            <RefreshCw className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} />
          </button>
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="da-page max-w-[1200px]">
          {error && (
            <div className="mb-4 flex items-center gap-2 rounded-panel border border-danger/25 bg-danger-soft px-4 py-3 text-small text-danger">
              <AlertCircle className="h-4 w-4 shrink-0" /> {error}
            </div>
          )}

          <div className="mb-4 rounded-panel border border-brand-border bg-brand-soft/30 p-4">
            <div className="grid gap-2 md:grid-cols-[1fr_2fr_auto]">
              <input
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="主管名称（可选）"
                aria-label="主管名称"
                className="h-9 rounded-control border border-rule bg-paper px-3 text-small outline-none focus:border-brand"
              />
              <input
                value={goal}
                onChange={(e) => setGoal(e.target.value)}
                placeholder="经营问题，例如：分析各区域营收、渠道订单和客户复购"
                aria-label="经营问题"
                className="h-9 rounded-control border border-rule bg-paper px-3 text-small outline-none focus:border-brand"
              />
              <button
                type="button"
                onClick={() => void create()}
                disabled={!goal.trim()}
                className="da-brand-btn inline-flex h-9 items-center justify-center gap-1.5 px-3.5 text-small font-medium disabled:opacity-50"
              >
                <Plus className="h-4 w-4" /> 交给主管
              </button>
            </div>
            <div className="mt-2 flex flex-wrap items-center gap-3 text-micro text-ink-2">
              <label className="flex items-center gap-1.5">
                并行
                <input
                  type="number"
                  min={1}
                  max={10}
                  value={parallel}
                  onChange={(e) => setParallel(Math.max(1, Number(e.target.value) || 1))}
                  className="h-7 w-14 rounded-control border border-rule bg-paper px-2 text-micro"
                />
              </label>
              <label className="flex items-center gap-1.5">
                编队
                <select
                  value={formation}
                  onChange={(e) => setFormation(e.target.value)}
                  className="h-7 rounded-control border border-rule bg-paper px-2 text-micro"
                >
                  <option value="pincer">pincer 分区域并行</option>
                  <option value="relay">relay 串行</option>
                  <option value="race">race 多方案竞争</option>
                  <option value="cover">cover 每步审查</option>
                </select>
              </label>
              <label className="flex items-center gap-1.5">
                审查
                <select
                  value={reviewMode}
                  onChange={(e) => setReviewMode(e.target.value)}
                  className="h-7 rounded-control border border-rule bg-paper px-2 text-micro"
                >
                  <option value="final">完成后审查</option>
                  <option value="step">每步审查</option>
                  <option value="none">不自动审查</option>
                </select>
              </label>
              <label className="flex items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={autoRun}
                  onChange={(e) => setAutoRun(e.target.checked)}
                  className="h-3.5 w-3.5 accent-[var(--color-brand)]"
                />
                自动排队
              </label>
            </div>
          </div>

          <div className="grid gap-4 lg:grid-cols-[260px_1fr]">
            <aside className="space-y-2">
              <p className="px-1 text-micro font-semibold uppercase tracking-[0.12em] text-ink-3">主管列表</p>
              {leads.length === 0 && !loading ? (
                <p className="rounded-panel border border-dashed border-rule-strong px-3 py-6 text-center text-micro text-ink-3">
                  还没有主管，先提一个经营问题
                </p>
              ) : (
                leads.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => setLeadId(item.id)}
                    className={`w-full rounded-panel border px-3 py-2.5 text-left transition ${
                      item.id === leadId
                        ? "border-brand-border bg-brand-soft/50"
                        : "border-rule bg-paper hover:border-brand-border"
                    }`}
                  >
                    <div className="flex items-center gap-2">
                      <span className="min-w-0 flex-1 truncate text-small font-semibold text-ink">{item.title}</span>
                      <span className="text-micro text-ink-3">{item.threads.length} 线程</span>
                    </div>
                    <p className="mt-1 line-clamp-2 text-micro text-ink-3">{item.goal}</p>
                  </button>
                ))
              )}
            </aside>

            <main className="min-w-0">
              {lead ? (
                <div className="space-y-4">
                  <div className="rounded-panel border border-rule bg-paper p-4 shadow-[var(--shadow-card)]">
                    <div className="flex items-start gap-2">
                      <div className="min-w-0 flex-1">
                        <h2 className="text-title font-semibold text-ink">{lead.title}</h2>
                        <p className="mt-1 text-small text-ink-3">{lead.goal}</p>
                      </div>
                      <button
                        type="button"
                        onClick={() => void remove(lead.id)}
                        aria-label={`删除主管 ${lead.title}`}
                        className="grid h-8 w-8 place-items-center rounded-control text-ink-3 hover:bg-danger-soft hover:text-danger"
                      >
                        <Trash2 className="h-4 w-4" />
                      </button>
                    </div>
                    <div className="mt-3 flex flex-wrap items-center gap-2 text-micro text-ink-3">
                      <span className="inline-flex items-center gap-1 rounded-full border border-rule bg-canvas px-2 py-0.5">
                        <Clock className="h-3 w-3" /> 状态：{lead.status}
                      </span>
                      <span className="inline-flex items-center gap-1 rounded-full border border-rule bg-canvas px-2 py-0.5">
                        计划：{lead.plan_status === "confirmed" ? "已确认" : "待确认"} · {lead.plan_source}
                      </span>
                      <span>任务板：{lead.board_id}</span>
                      {lead.plan_status !== "confirmed" && (
                        <button
                          type="button"
                          onClick={() => void (async () => {
                            try {
                              const res = await confirmLead(lead.id);
                              setLead(res.lead);
                              refresh();
                            } catch (e) {
                              setError(e instanceof Error ? e.message : "确认计划失败");
                            }
                          })()}
                          className="da-brand-btn ml-auto inline-flex h-7 items-center gap-1 px-2.5 text-micro font-medium"
                        >
                          <CheckCircle2 className="h-3 w-3" /> 确认计划并启动
                        </button>
                      )}
                    </div>
                    <pre className="mt-3 whitespace-pre-wrap rounded-control border border-rule bg-canvas/50 p-3 text-micro leading-relaxed text-ink-2">
                      {lead.digest}
                    </pre>
                  </div>

                  <div className="space-y-2">
                    <p className="px-1 text-micro font-semibold uppercase tracking-[0.12em] text-ink-3">
                      线程（{lead.threads.length}）
                    </p>
                    {lead.threads.map((thread) => (
                      <ThreadRow key={thread.card_id} leadId={lead.id} thread={thread} onRefresh={refresh} />
                    ))}
                  </div>
                </div>
              ) : (
                <div className="rounded-panel border border-dashed border-rule-strong px-6 py-14 text-center text-small text-ink-3">
                  选择或创建一个主管，查看拆解出的分析线程与汇总。
                </div>
              )}
            </main>
          </div>
        </div>
      </div>
    </div>
  );
}
