import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Clock,
  Loader2,
  MessageSquare,
  Plus,
  RefreshCw,
  Send,
  Trash2,
  Users,
} from "@/components/icons";
import { subscribeJson } from "@/lib/sse";
import {
  addSwarmMember,
  checkSwarmStall,
  createSwarm,
  createSwarmChannel,
  deleteSwarm,
  fetchSwarm,
  fetchSwarms,
  postSwarm,
  type Swarm,
} from "@/lib/api";

function memberBadge(status: string, done: boolean): string {
  if (done) return "border-verified/30 bg-verified-soft text-verified";
  if (status === "working") return "border-brand-border bg-brand-soft text-brand-hover";
  if (status === "stalled") return "border-attention/30 bg-attention-soft text-attention";
  return "border-rule bg-canvas text-ink-3";
}

export function SwarmView() {
  const [swarms, setSwarms] = useState<Swarm[]>([]);
  const [swarmId, setSwarmId] = useState("");
  const [swarm, setSwarm] = useState<Swarm | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [title, setTitle] = useState("");
  const [task, setTask] = useState("");
  const [memberName, setMemberName] = useState("");
  const [channelName, setChannelName] = useState("");
  const [agent, setAgent] = useState("coordinator");
  const [text, setText] = useState("");
  const [channel, setChannel] = useState("main");

  const loadSwarms = useCallback(async () => {
    try {
      const res = await fetchSwarms();
      setSwarms(res.swarms);
      setSwarmId((prev) => (prev && res.swarms.some((s) => s.id === prev) ? prev : res.swarms[0]?.id ?? ""));
      if (res.swarms.length === 0) setLoading(false);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载协作板失败");
      setLoading(false);
    }
  }, []);

  const loadSwarm = useCallback(async (id: string, silent = false) => {
    if (!id) {
      setSwarm(null);
      return;
    }
    if (!silent) setLoading(true);
    try {
      const res = await fetchSwarm(id);
      setSwarm(res.swarm);
      setError(null);
    } catch (e) {
      if (!silent) setError(e instanceof Error ? e.message : "加载协作板失败");
    } finally {
      if (!silent) setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadSwarms();
  }, [loadSwarms]);

  useEffect(() => {
    void loadSwarm(swarmId);
  }, [swarmId, loadSwarm]);

  useEffect(() => {
    if (!swarmId) return;
    const close = subscribeJson<{ swarm: Swarm }>(
      `/api/v1/swarms/${encodeURIComponent(swarmId)}/stream`,
      (data) => setSwarm(data.swarm),
    );
    if (close) return close;
    const timer = window.setInterval(() => void loadSwarm(swarmId, true), 3000);
    return () => window.clearInterval(timer);
  }, [swarmId, loadSwarm]);

  const refresh = useCallback(() => {
    void loadSwarm(swarmId, true);
    void loadSwarms();
  }, [swarmId, loadSwarm, loadSwarms]);

  const act = async (fn: () => Promise<unknown>) => {
    try {
      await fn();
      refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "操作失败");
    }
  };

  const create = async () => {
    if (!task.trim()) return;
    try {
      const res = await createSwarm({ title: title.trim() || "分析协作", task: task.trim() });
      setTitle("");
      setTask("");
      await loadSwarms();
      setSwarmId(res.swarm.id);
      setSwarm(res.swarm);
    } catch (e) {
      setError(e instanceof Error ? e.message : "创建协作板失败");
    }
  };

  const send = async () => {
    if (!swarm || !text.trim()) return;
    try {
      await postSwarm(swarm.id, { agent: agent.trim() || "coordinator", text: text.trim(), channel });
      setText("");
      refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "发送失败");
    }
  };

  return (
    <div className="flex h-full min-h-0 flex-col bg-paper">
      <div className="da-page-header">
        <span className="grid h-8 w-8 shrink-0 place-items-center rounded-control bg-brand-soft text-brand">
          <Users className="h-4 w-4" />
        </span>
        <h1>协作板</h1>
        <span className="hidden text-small text-ink-3 sm:inline">
          Swarm 式多线程协作：@成员、#频道、[done] 与停滞提醒
        </span>
        <div className="ml-auto flex items-center gap-2">
          <button
            type="button"
            onClick={refresh}
            className="grid h-9 w-9 place-items-center rounded-control border border-rule bg-paper text-ink-3 transition hover:border-brand-border hover:bg-brand-soft hover:text-brand-hover"
            title="刷新"
            aria-label="刷新协作板"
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
                placeholder="协作标题（可选）"
                aria-label="协作标题"
                className="h-9 rounded-control border border-rule bg-paper px-3 text-small outline-none focus:border-brand"
              />
              <input
                value={task}
                onChange={(e) => setTask(e.target.value)}
                placeholder="专题任务，例如：双十一复盘"
                aria-label="专题任务"
                className="h-9 rounded-control border border-rule bg-paper px-3 text-small outline-none focus:border-brand"
              />
              <button
                type="button"
                onClick={() => void create()}
                disabled={!task.trim()}
                className="da-brand-btn inline-flex h-9 items-center justify-center gap-1.5 px-3.5 text-small font-medium disabled:opacity-50"
              >
                <Plus className="h-4 w-4" /> 新建协作
              </button>
            </div>
          </div>

          <div className="grid gap-4 lg:grid-cols-[240px_1fr]">
            <aside className="space-y-2">
              <p className="px-1 text-micro font-semibold uppercase tracking-[0.12em] text-ink-3">协作列表</p>
              {swarms.length === 0 && !loading ? (
                <p className="rounded-panel border border-dashed border-rule-strong px-3 py-6 text-center text-micro text-ink-3">
                  还没有协作板
                </p>
              ) : (
                swarms.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => setSwarmId(item.id)}
                    className={`w-full rounded-panel border px-3 py-2.5 text-left transition ${
                      item.id === swarmId
                        ? "border-brand-border bg-brand-soft/50"
                        : "border-rule bg-paper hover:border-brand-border"
                    }`}
                  >
                    <p className="truncate text-small font-semibold text-ink">{item.title}</p>
                    <p className="mt-1 line-clamp-2 text-micro text-ink-3">{item.task}</p>
                  </button>
                ))
              )}
            </aside>

            <main className="min-w-0">
              {swarm ? (
                <div className="space-y-4">
                  <div className="rounded-panel border border-rule bg-paper p-4 shadow-[var(--shadow-card)]">
                    <div className="flex items-start gap-2">
                      <div className="min-w-0 flex-1">
                        <h2 className="text-title font-semibold text-ink">{swarm.title}</h2>
                        <p className="mt-1 text-small text-ink-3">{swarm.task}</p>
                      </div>
                      <button
                        type="button"
                        onClick={() => void act(() => deleteSwarm(swarm.id))}
                        aria-label={`删除协作 ${swarm.title}`}
                        className="grid h-8 w-8 place-items-center rounded-control text-ink-3 hover:bg-danger-soft hover:text-danger"
                      >
                        <Trash2 className="h-4 w-4" />
                      </button>
                    </div>
                    <div className="mt-3 flex flex-wrap items-center gap-2">
                      {swarm.channels.map((ch) => (
                        <button
                          key={ch.name}
                          type="button"
                          onClick={() => setChannel(ch.name)}
                          className={`rounded-full border px-2.5 py-0.5 text-micro font-medium ${
                            channel === ch.name
                              ? "border-brand-border bg-brand-soft text-brand-hover"
                              : "border-rule bg-canvas text-ink-3"
                          }`}
                        >
                          #{ch.name}
                        </button>
                      ))}
                      <span className="ml-auto text-micro text-ink-3">停滞提醒 {swarm.stall_count} 次</span>
                    </div>
                  </div>

                  <div className="grid gap-4 md:grid-cols-2">
                    <div className="rounded-panel border border-rule bg-paper p-4">
                      <h3 className="text-small font-semibold text-ink">成员</h3>
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        {swarm.members.map((m) => (
                          <span
                            key={m.name}
                            className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-micro font-medium ${memberBadge(m.status, m.done)}`}
                          >
                            {m.done && <CheckCircle2 className="h-3 w-3" />}
                            {m.status === "working" && <Loader2 className="h-3 w-3 animate-spin" />}
                            {m.name} · {m.role}
                          </span>
                        ))}
                      </div>
                      <div className="mt-3 flex items-center gap-1.5">
                        <input
                          value={memberName}
                          onChange={(e) => setMemberName(e.target.value)}
                          placeholder="添加成员，例如 alpha"
                          aria-label="成员名称"
                          className="h-8 flex-1 rounded-control border border-rule bg-paper px-2.5 text-micro outline-none focus:border-brand"
                        />
                        <button
                          type="button"
                          disabled={!memberName.trim()}
                          onClick={() => void act(async () => {
                            await addSwarmMember(swarm.id, { name: memberName.trim(), role: "worker" });
                            setMemberName("");
                          })}
                          className="da-btn-secondary h-8 px-2.5 text-micro disabled:opacity-50"
                        >
                          添加
                        </button>
                      </div>
                    </div>

                    <div className="rounded-panel border border-rule bg-paper p-4">
                      <h3 className="text-small font-semibold text-ink">频道</h3>
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        {swarm.channels.map((ch) => (
                          <span key={ch.name} className="rounded-full border border-rule bg-canvas px-2 py-0.5 text-micro text-ink-2">
                            #{ch.name}
                          </span>
                        ))}
                      </div>
                      <div className="mt-3 flex items-center gap-1.5">
                        <input
                          value={channelName}
                          onChange={(e) => setChannelName(e.target.value)}
                          placeholder="新频道名，例如 traffic"
                          aria-label="频道名称"
                          className="h-8 flex-1 rounded-control border border-rule bg-paper px-2.5 text-micro outline-none focus:border-brand"
                        />
                        <button
                          type="button"
                          disabled={!channelName.trim()}
                          onClick={() => void act(async () => {
                            await createSwarmChannel(swarm.id, { name: channelName.trim() });
                            setChannelName("");
                          })}
                          className="da-btn-secondary h-8 px-2.5 text-micro disabled:opacity-50"
                        >
                          创建
                        </button>
                      </div>
                      <button
                        type="button"
                        onClick={() => void act(() => checkSwarmStall(swarm.id))}
                        className="da-btn-secondary mt-3 inline-flex h-8 items-center gap-1 px-2.5 text-micro"
                      >
                        <Clock className="h-3 w-3" /> 检查停滞
                      </button>
                    </div>
                  </div>

                  <div className="rounded-panel border border-rule bg-paper shadow-[var(--shadow-card)]">
                    <div className="flex items-center gap-2 border-b border-rule px-4 py-3">
                      <MessageSquare className="h-4 w-4 text-ink-3" />
                      <h3 className="text-small font-semibold text-ink">帖子</h3>
                      <span className="ml-auto text-micro text-ink-3">{swarm.posts.length} 条</span>
                    </div>
                    <ul className="max-h-80 divide-y divide-rule overflow-y-auto">
                      {swarm.posts.map((p) => (
                        <li key={p.seq} className="px-4 py-2.5">
                          <div className="flex flex-wrap items-center gap-2 text-micro">
                            <span className="font-semibold text-ink">{p.agent}</span>
                            <span className="rounded-full border border-rule bg-canvas px-1.5 text-ink-3">#{p.channel}</span>
                            {p.kind !== "post" && (
                              <span className="rounded-full border border-brand-border bg-brand-soft px-1.5 text-brand-hover">{p.kind}</span>
                            )}
                            <span className="ml-auto font-mono text-ink-3">#{p.seq}</span>
                          </div>
                          <p className="mt-1 whitespace-pre-wrap text-small text-ink-2">{p.text}</p>
                          {p.to.length > 0 && (
                            <p className="mt-1 text-micro text-ink-3">通知：{p.to.map((t) => `@${t}`).join(" ")}</p>
                          )}
                        </li>
                      ))}
                    </ul>
                    <div className="border-t border-rule p-3">
                      <div className="grid gap-2 sm:grid-cols-[120px_1fr_auto]">
                        <input
                          value={agent}
                          onChange={(e) => setAgent(e.target.value)}
                          aria-label="发帖成员"
                          placeholder="成员"
                          className="h-9 rounded-control border border-rule bg-paper px-2.5 text-small outline-none focus:border-brand"
                        />
                        <input
                          value={text}
                          onChange={(e) => setText(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === "Enter") void send();
                          }}
                          aria-label="帖子内容"
                          placeholder="输入内容，支持 @成员、#频道、[done]"
                          className="h-9 rounded-control border border-rule bg-paper px-3 text-small outline-none focus:border-brand"
                        />
                        <button
                          type="button"
                          onClick={() => void send()}
                          disabled={!text.trim()}
                          className="da-brand-btn inline-flex h-9 items-center justify-center gap-1.5 px-3.5 text-small font-medium disabled:opacity-50"
                        >
                          <Send className="h-4 w-4" /> 发送
                        </button>
                      </div>
                    </div>
                  </div>
                </div>
              ) : (
                <div className="rounded-panel border border-dashed border-rule-strong px-6 py-14 text-center text-small text-ink-3">
                  选择或创建一个协作板，开始多线程分析。
                </div>
              )}
            </main>
          </div>
        </div>
      </div>
    </div>
  );
}
