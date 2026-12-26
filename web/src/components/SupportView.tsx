import { useState } from "react";
import { AlertCircle, Check, Lifebuoy, Send, ShieldCheck, X } from "@/components/icons";
import {
  addSupportEvidence,
  closeSupportSession,
  confirmSupportEvidence,
  sendSupportMessage,
  startSupportSession,
  type SupportSession,
} from "@/lib/api";

export function SupportView() {
  const [session, setSession] = useState<SupportSession | null>(null);
  const [text, setText] = useState("");
  const [evidenceKind, setEvidenceKind] = useState("version");
  const [evidencePreview, setEvidencePreview] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError(e instanceof Error ? e.message : "操作失败");
    } finally {
      setBusy(false);
    }
  };

  const start = () => void act(async () => {
    const res = await startSupportSession();
    setSession(res.session);
  });

  const send = () => {
    if (!session || !text.trim()) return;
    void act(async () => {
      const res = await sendSupportMessage(session.id, text.trim());
      setSession(res.session);
      setText("");
    });
  };

  const addEvidence = () => {
    if (!session || !evidencePreview.trim()) return;
    void act(async () => {
      const res = await addSupportEvidence(session.id, evidenceKind, evidencePreview.trim());
      setSession((prev) => prev ? { ...prev, evidence: [...prev.evidence, res.evidence] } : prev);
      setEvidencePreview("");
    });
  };

  return (
    <div className="flex h-full min-h-0 flex-col bg-paper">
      <div className="da-page-header">
        <span className="grid h-8 w-8 shrink-0 place-items-center rounded-control bg-brand-soft text-brand">
          <Lifebuoy className="h-4 w-4" />
        </span>
        <h1>零权限支持助手</h1>
        <span className="hidden text-small text-ink-3 sm:inline">
          空工具集 · 短命会话 · 确定性拦截 · 证据手动确认
        </span>
        <div className="ml-auto flex items-center gap-2">
          {session ? (
            <button
              type="button"
              onClick={() => void act(async () => {
                await closeSupportSession(session.id);
                setSession(null);
              })}
              className="da-btn-secondary inline-flex h-9 items-center gap-1.5 px-3 text-small"
            >
              <X className="h-4 w-4" /> 结束会话
            </button>
          ) : (
            <button type="button" onClick={start} className="da-brand-btn inline-flex h-9 items-center gap-1.5 px-3.5 text-small font-medium">
              开始会话
            </button>
          )}
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="da-page max-w-[1000px]">
          {error && (
            <div className="mb-4 flex items-center gap-2 rounded-panel border border-danger/25 bg-danger-soft px-4 py-3 text-small text-danger">
              <AlertCircle className="h-4 w-4 shrink-0" /> {error}
            </div>
          )}

          {!session ? (
            <div className="rounded-panel border border-dashed border-rule-strong bg-canvas/50 px-6 py-14 text-center">
              <span className="mx-auto grid h-12 w-12 place-items-center rounded-panel border border-rule bg-paper text-ink-3 shadow-[var(--shadow-card)]">
                <ShieldCheck className="h-5 w-5" />
              </span>
              <p className="mt-3 text-body font-medium text-ink-2">零权限使用助手</p>
              <p className="mx-auto mt-1.5 max-w-md text-small text-ink-3">
                不接数据源、不调用工具、不写长期记忆；只回答产品使用问题。会话仅存内存，30 分钟闲置自动销毁。
              </p>
              <button type="button" onClick={start} className="da-brand-btn mt-4 inline-flex h-9 items-center gap-1.5 px-3.5 text-small font-medium">
                开始会话
              </button>
            </div>
          ) : (
            <div className="grid gap-4 lg:grid-cols-[1fr_320px]">
              <div className="rounded-panel border border-rule bg-paper shadow-[var(--shadow-card)]">
                <div className="flex items-center gap-2 border-b border-rule px-4 py-3">
                  <ShieldCheck className="h-4 w-4 text-verified" />
                  <h2 className="text-small font-semibold text-ink">会话</h2>
                  <span className="ml-auto font-mono text-micro text-ink-3">{session.id}</span>
                </div>
                <ul className="max-h-[420px] space-y-3 overflow-y-auto p-4">
                  {session.messages.map((m, i) => (
                    <li key={i} className={`flex ${m.role === "user" ? "justify-end" : "justify-start"}`}>
                      <div className={`max-w-[85%] rounded-panel px-3 py-2 text-small leading-relaxed ${
                        m.blocked
                          ? "border border-danger/30 bg-danger-soft text-danger"
                          : m.role === "user"
                            ? "bg-brand text-white"
                            : "border border-rule bg-canvas/60 text-ink-2"
                      }`}>
                        <p className="whitespace-pre-wrap">{m.text}</p>
                        {m.warning && <p className="mt-1 text-micro text-attention">{m.warning}</p>}
                      </div>
                    </li>
                  ))}
                </ul>
                <div className="border-t border-rule p-3">
                  <div className="flex items-center gap-2">
                    <input
                      value={text}
                      onChange={(e) => setText(e.target.value)}
                      onKeyDown={(e) => e.key === "Enter" && send()}
                      placeholder="问产品使用问题，例如：任务板怎么自动排队？"
                      aria-label="支持问题"
                      className="h-9 flex-1 rounded-control border border-rule bg-paper px-3 text-small outline-none focus:border-brand"
                    />
                    <button
                      type="button"
                      onClick={send}
                      disabled={busy || !text.trim()}
                      className="da-brand-btn inline-flex h-9 items-center gap-1.5 px-3.5 text-small font-medium disabled:opacity-50"
                    >
                      <Send className="h-4 w-4" /> 发送
                    </button>
                  </div>
                </div>
              </div>

              <aside className="space-y-4">
                <div className="rounded-panel border border-rule bg-paper p-4">
                  <h3 className="text-small font-semibold text-ink">证据预览（手动确认）</h3>
                  <p className="mt-1 text-micro text-ink-3">证据不会自动附加，只有你确认后才会进入发送内容。</p>
                  <select
                    value={evidenceKind}
                    onChange={(e) => setEvidenceKind(e.target.value)}
                    aria-label="证据类型"
                    className="mt-3 h-8 w-full rounded-control border border-rule bg-paper px-2 text-small"
                  >
                    <option value="version">版本信息</option>
                    <option value="error">错误摘要</option>
                    <option value="task">任务状态</option>
                    <option value="rearview">运行足迹片段</option>
                  </select>
                  <textarea
                    value={evidencePreview}
                    onChange={(e) => setEvidencePreview(e.target.value)}
                    rows={3}
                    placeholder="粘贴/生成证据预览"
                    aria-label="证据预览"
                    className="mt-2 w-full resize-none rounded-control border border-rule bg-paper px-2.5 py-2 text-micro outline-none focus:border-brand"
                  />
                  <button
                    type="button"
                    onClick={addEvidence}
                    disabled={busy || !evidencePreview.trim()}
                    className="da-btn-secondary mt-2 h-8 w-full text-micro disabled:opacity-50"
                  >
                    生成预览
                  </button>
                  <ul className="mt-3 space-y-2">
                    {session.evidence.map((ev) => (
                      <li key={ev.id} className="rounded-control border border-rule bg-canvas/50 p-2 text-micro">
                        <div className="flex items-center gap-1.5">
                          <span className="font-semibold text-ink-2">{ev.kind}</span>
                          {ev.confirmed ? (
                            <span className="inline-flex items-center gap-1 text-verified"><Check className="h-3 w-3" /> 已确认</span>
                          ) : (
                            <button
                              type="button"
                              onClick={() => void act(async () => {
                                const res = await confirmSupportEvidence(session.id, ev.id);
                                setSession((prev) => prev ? {
                                  ...prev,
                                  evidence: prev.evidence.map((x) => x.id === ev.id ? res.evidence : x),
                                } : prev);
                              })}
                              className="ml-auto text-brand hover:underline"
                            >
                              确认
                            </button>
                          )}
                        </div>
                        <p className="mt-1 line-clamp-3 text-ink-3">{ev.preview}</p>
                      </li>
                    ))}
                  </ul>
                </div>
                <div className="rounded-panel border border-rule bg-canvas/40 p-3 text-micro text-ink-3">
                  <p className="font-semibold text-ink-2">安全边界</p>
                  <ul className="mt-1 space-y-1">
                    <li>· 无工具、无数据源、无记忆、无技能</li>
                    <li>· 入站拦截凭据索取 / 危险命令 / 关闭安全</li>
                    <li>· 出站拦截 API Key 与密钥形状</li>
                    <li>· 会话关闭或 30 分钟闲置即销毁</li>
                  </ul>
                </div>
              </aside>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
