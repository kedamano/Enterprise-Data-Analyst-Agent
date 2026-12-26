import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  Check,
  Plus,
  RefreshCw,
  Send,
  Trash2,
  Users,
  XCircle,
} from "@/components/icons";
import {
  addTeamComment,
  addTeamMember,
  assignTeamSubmission,
  createWorkspace,
  deleteWorkspace,
  fetchTeamActivity,
  fetchWorkspaces,
  removeTeamMember,
  reviewTeamSubmission,
  submitTeam,
  teamHeartbeat,
  type TeamActivity,
  type TeamWorkspace,
} from "@/lib/api";
import { subscribeJson } from "@/lib/sse";

const KIND_LABEL: Record<string, string> = {
  analysis: "分析",
  semantic: "口径",
  report: "报告",
  feedback: "反馈",
};

function statusBadge(status: string): string {
  if (status === "accepted") return "border-verified/30 bg-verified-soft text-verified";
  if (status === "rejected") return "border-danger/30 bg-danger-soft text-danger";
  return "border-attention/30 bg-attention-soft text-attention";
}

export function TeamView() {
  const [workspaces, setWorkspaces] = useState<TeamWorkspace[]>([]);
  const [workspaceId, setWorkspaceId] = useState("");
  const [workspace, setWorkspace] = useState<TeamWorkspace | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [owner, setOwner] = useState("owner");
  const [memberName, setMemberName] = useState("");
  const [memberRole, setMemberRole] = useState("editor");
  const [author, setAuthor] = useState("");
  const [kind, setKind] = useState("analysis");
  const [subTitle, setSubTitle] = useState("");
  const [subContent, setSubContent] = useState("");
  const [reviewer, setReviewer] = useState("");
  const [activity, setActivity] = useState<TeamActivity[]>([]);
  const [commentDrafts, setCommentDrafts] = useState<Record<string, string>>({});
  const [assignee, setAssignee] = useState("");

  const loadWorkspaces = useCallback(async () => {
    try {
      const res = await fetchWorkspaces();
      setWorkspaces(res.workspaces);
      setWorkspaceId((prev) => {
        const next = prev && res.workspaces.some((w) => w.id === prev) ? prev : res.workspaces[0]?.id ?? "";
        setWorkspace(res.workspaces.find((w) => w.id === next) ?? null);
        return next;
      });
      if (res.workspaces.length === 0) setLoading(false);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载团队工作区失败");
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadWorkspaces();
  }, [loadWorkspaces]);

  useEffect(() => {
    const found = workspaces.find((w) => w.id === workspaceId) ?? null;
    setWorkspace(found);
    if (found) {
      setReviewer((prev) => prev || found.members[0]?.name || "");
      setAuthor((prev) => prev || found.members[1]?.name || found.members[0]?.name || "");
      setAssignee((prev) => prev || found.members[1]?.name || found.members[0]?.name || "");
    }
  }, [workspaceId, workspaces]);

  useEffect(() => {
    if (!workspaceId) return;
    let cancelled = false;
    const loadActivity = async () => {
      if (typeof fetchTeamActivity !== "function") return;
      try {
        const res = await fetchTeamActivity(workspaceId);
        if (!cancelled) setActivity(res.activity);
      } catch {
        /* activity is best-effort */
      }
    };
    void loadActivity();
    const unsubscribe = subscribeJson<{ workspace: TeamWorkspace; activity: TeamActivity[] }>(
      `/api/v1/team/workspaces/${encodeURIComponent(workspaceId)}/stream`,
      (payload) => {
        if (cancelled) return;
        if (payload.workspace) setWorkspace(payload.workspace);
        if (payload.activity) setActivity(payload.activity);
      },
    );
    const timer = window.setInterval(() => {
      if (typeof teamHeartbeat === "function" && author.trim()) {
        void teamHeartbeat(workspaceId, author.trim()).catch(() => undefined);
      }
    }, 30000);
    return () => {
      cancelled = true;
      unsubscribe?.();
      window.clearInterval(timer);
    };
  }, [workspaceId, author]);

  const refresh = useCallback(async () => {
    await loadWorkspaces();
  }, [loadWorkspaces]);

  const act = async (fn: () => Promise<unknown>) => {
    try {
      await fn();
      await refresh();
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "操作失败");
    }
  };

  const create = async () => {
    if (!name.trim()) return;
    try {
      const res = await createWorkspace({ name: name.trim(), owner: owner.trim() || "owner" });
      setName("");
      await loadWorkspaces();
      setWorkspaceId(res.workspace.id);
    } catch (e) {
      setError(e instanceof Error ? e.message : "创建团队失败");
    }
  };

  const submit = async () => {
    if (!workspace || !author.trim() || !subTitle.trim()) return;
    await act(async () => {
      await submitTeam(workspace.id, {
        author: author.trim(),
        kind,
        title: subTitle.trim(),
        content: subContent.trim(),
      });
      setSubTitle("");
      setSubContent("");
    });
  };

  return (
    <div className="flex h-full min-h-0 flex-col bg-paper">
      <div className="da-page-header">
        <span className="grid h-8 w-8 shrink-0 place-items-center rounded-control bg-brand-soft text-brand">
          <Users className="h-4 w-4" />
        </span>
        <h1>团队工作区</h1>
        <span className="hidden text-small text-ink-3 sm:inline">
          成员、共享提交与验收协议：分析 / 口径 / 报告 / 反馈
        </span>
        <div className="ml-auto flex items-center gap-2">
          <button
            type="button"
            onClick={() => void refresh()}
            className="grid h-9 w-9 place-items-center rounded-control border border-rule bg-paper text-ink-3 transition hover:border-brand-border hover:bg-brand-soft hover:text-brand-hover"
            title="刷新"
            aria-label="刷新团队工作区"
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
            <div className="grid gap-2 md:grid-cols-[1.5fr_1fr_auto]">
              <input
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="团队名称，例如：经营分析团队"
                aria-label="团队名称"
                className="h-9 rounded-control border border-rule bg-paper px-3 text-small outline-none focus:border-brand"
              />
              <input
                value={owner}
                onChange={(e) => setOwner(e.target.value)}
                placeholder="Owner 名称"
                aria-label="Owner 名称"
                className="h-9 rounded-control border border-rule bg-paper px-3 text-small outline-none focus:border-brand"
              />
              <button
                type="button"
                onClick={() => void create()}
                disabled={!name.trim()}
                className="da-brand-btn inline-flex h-9 items-center justify-center gap-1.5 px-3.5 text-small font-medium disabled:opacity-50"
              >
                <Plus className="h-4 w-4" /> 新建团队
              </button>
            </div>
          </div>

          <div className="grid gap-4 lg:grid-cols-[240px_1fr]">
            <aside className="space-y-2">
              <p className="px-1 text-micro font-semibold uppercase tracking-[0.12em] text-ink-3">团队列表</p>
              {workspaces.length === 0 && !loading ? (
                <p className="rounded-panel border border-dashed border-rule-strong px-3 py-6 text-center text-micro text-ink-3">
                  还没有团队工作区
                </p>
              ) : (
                workspaces.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => setWorkspaceId(item.id)}
                    className={`w-full rounded-panel border px-3 py-2.5 text-left transition ${
                      item.id === workspaceId
                        ? "border-brand-border bg-brand-soft/50"
                        : "border-rule bg-paper hover:border-brand-border"
                    }`}
                  >
                    <p className="truncate text-small font-semibold text-ink">{item.name}</p>
                    <p className="mt-1 text-micro text-ink-3">
                      {item.members.length} 成员 · {item.submissions.length} 提交
                    </p>
                  </button>
                ))
              )}
            </aside>

            <main className="min-w-0">
              {workspace ? (
                <div className="space-y-4">
                  <div className="rounded-panel border border-rule bg-paper p-4 shadow-[var(--shadow-card)]">
                    <div className="flex items-start gap-2">
                      <div className="min-w-0 flex-1">
                        <h2 className="text-title font-semibold text-ink">{workspace.name}</h2>
                        {workspace.description && <p className="mt-1 text-small text-ink-3">{workspace.description}</p>}
                      </div>
                      <button
                        type="button"
                        onClick={() => void act(() => deleteWorkspace(workspace.id))}
                        aria-label={`删除团队 ${workspace.name}`}
                        className="grid h-8 w-8 place-items-center rounded-control text-ink-3 hover:bg-danger-soft hover:text-danger"
                      >
                        <Trash2 className="h-4 w-4" />
                      </button>
                    </div>

                    <h3 className="mt-4 text-small font-semibold text-ink">成员</h3>
                    <div className="mt-2 flex flex-wrap gap-1.5">
                      {workspace.members.map((m) => (
                        <span
                          key={m.id}
                          className="inline-flex items-center gap-1 rounded-full border border-rule bg-canvas px-2 py-0.5 text-micro text-ink-2"
                        >
                          {m.name} · {m.role}
                          {workspace.presence?.[m.name] ? <span className="text-verified" title="在线">●</span> : null}
                          {m.role !== "owner" && (
                            <button
                              type="button"
                              onClick={() => void act(() => removeTeamMember(workspace.id, m.id))}
                              aria-label={`移除成员 ${m.name}`}
                              className="text-ink-3 hover:text-danger"
                            >
                              ×
                            </button>
                          )}
                        </span>
                      ))}
                    </div>
                    <div className="mt-3 flex flex-wrap items-center gap-1.5">
                      <input
                        value={memberName}
                        onChange={(e) => setMemberName(e.target.value)}
                        placeholder="成员名称"
                        aria-label="成员名称"
                        className="h-8 w-40 rounded-control border border-rule bg-paper px-2.5 text-micro outline-none focus:border-brand"
                      />
                      <select
                        value={memberRole}
                        onChange={(e) => setMemberRole(e.target.value)}
                        aria-label="成员角色"
                        className="h-8 rounded-control border border-rule bg-paper px-2 text-micro"
                      >
                        <option value="editor">editor</option>
                        <option value="viewer">viewer</option>
                      </select>
                      <button
                        type="button"
                        disabled={!memberName.trim()}
                        onClick={() => void act(async () => {
                          await addTeamMember(workspace.id, { name: memberName.trim(), role: memberRole });
                          setMemberName("");
                        })}
                        className="da-btn-secondary h-8 px-2.5 text-micro disabled:opacity-50"
                      >
                        添加成员
                      </button>
                    </div>
                  </div>

                  <div className="rounded-panel border border-rule bg-paper p-4 shadow-[var(--shadow-card)]">
                    <h3 className="text-small font-semibold text-ink">协作动态</h3>
                    {activity.length === 0 ? <p className="mt-2 text-micro text-ink-3">暂无动态</p> : (
                      <ul className="mt-2 max-h-40 space-y-1 overflow-y-auto">
                        {activity.slice().reverse().map((a) => (
                          <li key={a.id} className="text-micro text-ink-2"><span className="font-medium">{a.actor || "系统"}</span> · {a.action} {a.detail}</li>
                        ))}
                      </ul>
                    )}
                  </div>

                  <div className="rounded-panel border border-rule bg-paper shadow-[var(--shadow-card)]">
                    <div className="flex items-center gap-2 border-b border-rule px-4 py-3">
                      <Send className="h-4 w-4 text-ink-3" />
                      <h3 className="text-small font-semibold text-ink">提交与验收</h3>
                      <span className="ml-auto text-micro text-ink-3">{workspace.submissions.length} 条</span>
                    </div>
                    {workspace.submissions.length === 0 ? (
                      <p className="px-4 py-8 text-center text-small text-ink-3">暂无提交</p>
                    ) : (
                      <ul className="divide-y divide-rule">
                        {workspace.submissions.map((sub) => (
                          <li key={sub.id} className="px-4 py-3">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="text-small font-semibold text-ink">{sub.title}</span>
                              <span className="rounded-full border border-rule bg-canvas px-2 py-0.5 text-micro text-ink-3">
                                {KIND_LABEL[sub.kind] ?? sub.kind}
                              </span>
                              <span className={`rounded-full border px-2 py-0.5 text-micro font-medium ${statusBadge(sub.status)}`}>
                                {sub.status}
                              </span>
                              <span className="ml-auto text-micro text-ink-3">{sub.author}</span>
                            </div>
                            {sub.content && <p className="mt-1 whitespace-pre-wrap text-small text-ink-2">{sub.content}</p>}
                            {sub.assignee && <p className="mt-1 text-micro text-ink-3">负责人：{sub.assignee}</p>}
                            {(sub.comments ?? []).length > 0 && (
                              <ul className="mt-2 space-y-1 border-l-2 border-rule pl-2">
                                {(sub.comments ?? []).map((c) => (
                                  <li key={c.id} className="text-micro text-ink-2"><span className="font-medium">{c.author}</span>：{c.text}</li>
                                ))}
                              </ul>
                            )}
                            <div className="mt-2 flex flex-wrap items-center gap-1.5">
                              <input
                                value={commentDrafts[sub.id] ?? ""}
                                onChange={(e) => setCommentDrafts((prev) => ({ ...prev, [sub.id]: e.target.value }))}
                                placeholder="添加评论"
                                aria-label={`评论 ${sub.title}`}
                                className="h-7 flex-1 rounded-control border border-rule bg-paper px-2 text-micro outline-none focus:border-brand"
                              />
                              <button
                                type="button"
                                disabled={!author.trim() || !(commentDrafts[sub.id] ?? "").trim()}
                                onClick={() => void act(async () => {
                                  await addTeamComment(workspace.id, sub.id, author.trim(), (commentDrafts[sub.id] ?? "").trim());
                                  setCommentDrafts((prev) => ({ ...prev, [sub.id]: "" }));
                                })}
                                className="da-btn-secondary h-7 px-2 text-micro disabled:opacity-50"
                              >评论</button>
                              <input
                                value={assignee}
                                onChange={(e) => setAssignee(e.target.value)}
                                placeholder="负责人"
                                aria-label={`负责人 ${sub.title}`}
                                className="h-7 w-24 rounded-control border border-rule bg-paper px-2 text-micro outline-none focus:border-brand"
                              />
                              <button
                                type="button"
                                disabled={!assignee.trim()}
                                onClick={() => void act(async () => { await assignTeamSubmission(workspace.id, sub.id, assignee.trim(), author.trim()); })}
                                className="da-btn-secondary h-7 px-2 text-micro disabled:opacity-50"
                              >分配</button>
                            </div>
                            {sub.status === "pending" ? (
                              <div className="mt-2 flex flex-wrap items-center gap-1.5">
                                <input
                                  value={reviewer}
                                  onChange={(e) => setReviewer(e.target.value)}
                                  placeholder="验收人"
                                  aria-label="验收人"
                                  className="h-7 w-28 rounded-control border border-rule bg-paper px-2 text-micro outline-none focus:border-brand"
                                />
                                <button
                                  type="button"
                                  disabled={!reviewer.trim()}
                                  onClick={() => void act(() => reviewTeamSubmission(workspace.id, sub.id, { reviewer: reviewer.trim(), decision: "accepted", note: "验收通过" }))}
                                  className="da-brand-btn inline-flex h-7 items-center gap-1 px-2.5 text-micro font-medium disabled:opacity-50"
                                >
                                  <Check className="h-3 w-3" /> 通过
                                </button>
                                <button
                                  type="button"
                                  disabled={!reviewer.trim()}
                                  onClick={() => void act(() => reviewTeamSubmission(workspace.id, sub.id, { reviewer: reviewer.trim(), decision: "rejected", note: "需补充证据" }))}
                                  className="da-btn-secondary inline-flex h-7 items-center gap-1 px-2.5 text-micro disabled:opacity-50"
                                >
                                  <XCircle className="h-3 w-3" /> 退回
                                </button>
                              </div>
                            ) : (
                              <p className="mt-1 text-micro text-ink-3">
                                验收人：{sub.reviewer} {sub.note ? `· ${sub.note}` : ""}
                              </p>
                            )}
                          </li>
                        ))}
                      </ul>
                    )}
                    <div className="border-t border-rule p-3">
                      <div className="grid gap-2 sm:grid-cols-[120px_100px_1fr]">
                        <input
                          value={author}
                          onChange={(e) => setAuthor(e.target.value)}
                          placeholder="提交人"
                          aria-label="提交人"
                          className="h-9 rounded-control border border-rule bg-paper px-2.5 text-small outline-none focus:border-brand"
                        />
                        <select
                          value={kind}
                          onChange={(e) => setKind(e.target.value)}
                          aria-label="提交类型"
                          className="h-9 rounded-control border border-rule bg-paper px-2 text-small outline-none focus:border-brand"
                        >
                          {Object.entries(KIND_LABEL).map(([k, v]) => (
                            <option key={k} value={k}>{v}</option>
                          ))}
                        </select>
                        <input
                          value={subTitle}
                          onChange={(e) => setSubTitle(e.target.value)}
                          placeholder="提交标题"
                          aria-label="提交标题"
                          className="h-9 rounded-control border border-rule bg-paper px-3 text-small outline-none focus:border-brand"
                        />
                      </div>
                      <textarea
                        value={subContent}
                        onChange={(e) => setSubContent(e.target.value)}
                        rows={2}
                        placeholder="提交内容（可选）"
                        aria-label="提交内容"
                        className="mt-2 w-full resize-none rounded-control border border-rule bg-paper px-3 py-2 text-small outline-none focus:border-brand"
                      />
                      <button
                        type="button"
                        onClick={() => void submit()}
                        disabled={!author.trim() || !subTitle.trim()}
                        className="da-brand-btn mt-2 inline-flex h-8 items-center gap-1.5 px-3 text-micro font-medium disabled:opacity-50"
                      >
                        <Send className="h-3 w-3" /> 提交
                      </button>
                    </div>
                  </div>
                </div>
              ) : (
                <div className="rounded-panel border border-dashed border-rule-strong px-6 py-14 text-center text-small text-ink-3">
                  选择或创建一个团队工作区，开始共享与验收。
                </div>
              )}
            </main>
          </div>
        </div>
      </div>
    </div>
  );
}
