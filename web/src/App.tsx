import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { QueryClientProvider } from "@tanstack/react-query";
import { queryClient } from "@/lib/query";
import { SidebarProvider } from "@/components/ui/sidebar";
import { CommandPalette } from "@/components/CommandPalette";
import {
  ModalProvider,
  Modal,
  ModalBody,
  ModalContent,
} from "@/components/ui/animated-modal";
import { History, MessagesSquare, Settings2 } from "@/components/icons";
import { FeedbackWidget } from "@/components/FeedbackWidget";
import { SideRail } from "@/components/SideRail";
import { ConversationList } from "@/components/ConversationList";
import { Welcome } from "@/components/Welcome";
import { Composer } from "@/components/Composer";
import { ChatMessage } from "@/components/ChatMessage";
import { useLocalStorage, uid } from "@/lib/storage";
import { streamAnalyze, isTerminal, uploadAttachments, fetchHealth, ConnectionLostError } from "@/lib/api";
import type { AgentEvent, AnalysisPlan, HealthInfo } from "@/lib/api";
import { AuthError } from "@/lib/api";
import { AuthCentre } from "@/components/AuthCentre";
import { useOidcCallbackListener } from "@/lib/oidc";
const KnowledgeView = lazy(() => import("@/components/KnowledgeView").then((m) => ({ default: m.KnowledgeView })));
const FilesView = lazy(() => import("@/components/FilesView").then((m) => ({ default: m.FilesView })));
const DataSourcesView = lazy(() => import("@/components/DataSourcesView").then((m) => ({ default: m.DataSourcesView })));
const SkillsView = lazy(() => import("@/components/SkillsView").then((m) => ({ default: m.SkillsView })));
const McpView = lazy(() => import("@/components/McpView").then((m) => ({ default: m.McpView })));
const SettingsView = lazy(() => import("@/components/SettingsView").then((m) => ({ default: m.SettingsView })));
const AnalyticsView = lazy(() => import("@/components/AnalyticsView").then((m) => ({ default: m.AnalyticsView })));
const BoardView = lazy(() => import("@/components/BoardView").then((m) => ({ default: m.BoardView })));
const LeadView = lazy(() => import("@/components/LeadView").then((m) => ({ default: m.LeadView })));
const RearviewView = lazy(() => import("@/components/RearviewView").then((m) => ({ default: m.RearviewView })));
const SwarmView = lazy(() => import("@/components/SwarmView").then((m) => ({ default: m.SwarmView })));
const PluginsView = lazy(() => import("@/components/PluginsView").then((m) => ({ default: m.PluginsView })));
const TeamView = lazy(() => import("@/components/TeamView").then((m) => ({ default: m.TeamView })));
const SupportView = lazy(() => import("@/components/SupportView").then((m) => ({ default: m.SupportView })));
const GovernanceView = lazy(() => import("@/components/GovernanceView").then((m) => ({ default: m.GovernanceView })));
const ProvidersView = lazy(() => import("@/components/ProvidersView").then((m) => ({ default: m.ProvidersView })));
import { BudgetBar } from "@/components/BudgetBar";
import { refreshAuth, useAuth } from "@/lib/user";
import type { RailView } from "@/components/SideRail";
import type { Conversation, Message, Attachment } from "@/lib/types";

const STORE_KEY = "da_conversations_v1";

// SPA 视图 ↔ URL hash 双向绑定
// - 初始化读 hash：#view=knowledge 等对应到 view state；缺省 = chat
// - 切换 view 时写 history.replaceState，不留下历史节点
// - 浏览器 Back/Forward 通过 hashchange 事件回到对应视图
function readViewFromHash(): RailView {
  const v = window.location.hash.replace(/^#/, "").split("&")[0];
  if (!v) return "chat";
  const name = v.startsWith("view=") ? v.slice(5) : "";
  const allowed: RailView[] = [
    "chat", "boards", "leads", "swarms", "team", "rearview", "plugins", "governance", "support",
    "knowledge", "files", "datasources", "skills", "mcp", "settings", "analytics", "providers",
  ];
  return allowed.includes(name as RailView) ? (name as RailView) : "chat";
}

function writeViewToHash(v: RailView) {
  // 保留已有的 conv= 段，避免 setView 覆盖会话路由
  const existingConv = readConvFromHash();
  const parts: string[] = [];
  if (v !== "chat") parts.push(`view=${v}`);
  if (existingConv) parts.push(`conv=${existingConv}`);
  const href = window.location.pathname + (parts.length ? `#${parts.join("&")}` : "");
  window.history.replaceState(null, "", href);
}

// 活动会话 ↔ URL hash #conv=<id> 双向绑定（与 view= 共享同一个 hash 段，
// hash 格式：view=knowledge&conv=xxx 或纯 #conv=xxx）
function readConvFromHash(): string | null {
  const hash = window.location.hash.replace(/^#/, "");
  if (!hash) return null;
  for (const pair of hash.split("&")) {
    if (pair.startsWith("conv=")) return pair.slice(5) || null;
  }
  return null;
}

function writeConvToHash(convId: string | null, view: RailView) {
  const parts: string[] = [];
  if (view !== "chat") parts.push(`view=${view}`);
  if (convId) parts.push(`conv=${convId}`);
  const href = window.location.pathname + (parts.length ? `#${parts.join("&")}` : "");
  window.history.replaceState(null, "", href);
}

function DocsModal({ open, onClose }: { open: boolean; onClose?: () => void }) {
  return (
    <Modal open={open} onClose={onClose}>
      <ModalBody className="max-w-xl">
        <ModalContent>
          <h2 className="text-title font-semibold text-ink">使用指南</h2>
          <p className="mt-3 text-body leading-relaxed text-ink-3">
            这是一个企业级数据分析智能体的可视化控制台。你可以用自然语言提出业务问题，
            智能体会自动完成以下六阶段编排：
          </p>
          <ul className="mt-4 space-y-2 text-body text-ink-2">
            {[
              "意图理解 — 解析你的业务目标与约束",
              "制定计划 — 规划需要调用的工具与步骤",
              "执行取数 — 运行 SQL / Python / 知识检索等工具",
              "证据分析 — 对返回数据做统计与洞察",
              "质检反思 — 校验证据充分性与偏见",
              "生成报告 — 输出结构化、可读的分析结论",
            ].map((s) => (
              <li key={s} className="flex gap-2">
                <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-brand" />
                {s}
              </li>
            ))}
          </ul>
          <p className="mt-4 text-small text-ink-3">
            所有工具均为只读 / 计算，不会对数据源产生写操作。
          </p>
        </ModalContent>
      </ModalBody>
    </Modal>
  );
}

/**
 * 页头运行状态徽章。
 *
 * 这里刻意**不写死**「已就绪」——模型降级或离线时那句话就是在骗人，
 * 而用户会据此误判结论的可信度。文案只陈述可观测事实：
 * 探活失败就说「状态未知」，降级就说「降级中」，不发明好听的措辞。
 */
/**
 * 把 /health 的探活结果翻成一句用户读得懂的状态。
 *
 * 抽成函数是因为同一个状态要在两处呈现（页头徽章 + 会话侧栏底部状态条），
 * 两处各写一遍就会对不上——页头说"降级中"、侧栏说"正常"是最糟的界面。
 */
function runtimeState(
  health: HealthInfo | null,
  failed: boolean,
): { label: string; tone: "neutral" | "ok" | "warn"; detail: string } {
  if (failed) {
    return {
      label: "模型状态未知",
      tone: "neutral",
      detail: "无法连接后端服务，页面功能可能不可用",
    };
  }
  if (health?.llm_degraded) {
    return {
      label: "模型降级中",
      tone: "warn",
      detail: "模型调用失败，已回退到降级通道，结论可信度可能下降",
    };
  }
  if (health?.mock_llm) {
    return {
      label: "模拟模式",
      tone: "warn",
      detail: "当前使用模拟模型，输出仅用于演示，不代表真实分析",
    };
  }
  if (health) {
    return {
      label: "模型正常",
      tone: "ok",
      detail: "模型响应正常，数据源已连接",
    };
  }
  return { label: "正在连接模型", tone: "neutral", detail: "" };
}

function RuntimeBadge({
  health,
  failed,
}: {
  health: HealthInfo | null;
  failed: boolean;
}) {
  const { label, tone, detail } = runtimeState(health, failed);

  const cls =
    tone === "ok"
      ? "border-brand-border bg-paper text-ink-2"
      : tone === "warn"
        ? "border-attention bg-attention-soft text-attention"
        : "border-brand-border bg-paper text-ink-3";
  const dot =
    tone === "ok" ? "bg-ink-3" : tone === "warn" ? "bg-attention" : "bg-ink-3";

  return (
    <span
      role="status"
      title={detail}
      className={`hidden items-center gap-1.5 rounded-full border px-2.5 py-1 text-micro font-medium sm:inline-flex ${cls}`}
    >
      <span className={`h-1.5 w-1.5 rounded-full ${dot}`} />
      {label}
    </span>
  );
}

export default function App() {
  const [conversations, setConversations] = useLocalStorage<Conversation[]>(
    STORE_KEY,
    [],
  );
  // 启动时从 #conv= 恢复活动会话（F5 刷新 / 深链分享）
  const [activeId, setActiveId] = useState<string | null>(readConvFromHash);
  // 会话列表默认收起：不再常驻左侧占位，由 rail 的「会话历史」按钮按需展开。
  const [showList, setShowList] = useState(false);
  const [railCollapsed, setRailCollapsed] = useLocalStorage("da_rail_collapsed_v1", false);
  const [streaming, setStreaming] = useState(false);
  const [docsOpen, setDocsOpen] = useState(false);
  // UI 视图：SPA 单页内切换，与 URL hash 双向绑定（见 readViewFromHash / writeViewToHash）
  const [view, setViewState] = useState<RailView>(readViewFromHash);
  const setView = useCallback(
    (next: RailView) => {
      setViewState((prev) => (prev === next ? prev : next));
      writeViewToHash(next);
    },
    [],
  );

  // 浏览器 Back/Forward → hashchange → 同步到 view + activeId
  useEffect(() => {
    const onHash = () => {
      setViewState(readViewFromHash());
      const conv = readConvFromHash();
      if (conv) setActiveId(conv);
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  // 登录态门禁：后端账号体系开启且当前未登录时，整屏只显示登录落地页，
  // 没有「跳过」入口。运行时 401/503 也会把 pendingRef 暂存的发送参数保留，
  // 登录成功后由 handleAuthed 自动重试。
  const auth = useAuth();
  const needAuth = auth.ready && !auth.user && auth.config?.user_auth_enabled !== false;
  // 页头的运行状态徽章要反映**真实**后端状态，不能写死一句「已就绪」——
  // 模型降级/离线时那句话就是在骗人。探活失败就退回中性表述，不谎报。
  const [health, setHealth] = useState<HealthInfo | null>(null);
  const [healthFailed, setHealthFailed] = useState(false);

  useEffect(() => {
    const ac = new AbortController();
    fetchHealth(ac.signal)
      .then((h) => {
        setHealth(h);
        setHealthFailed(false);
      })
      // 同上：StrictMode 的第一次 effect 会被 abort，别把取消当成探活失败
      .catch(() => {
        if (!ac.signal.aborted) setHealthFailed(true);
      });
    return () => ac.abort();
  }, []);

  // AUTH/02：启动时探一次"我是谁"。
  // 放在 App 而非设置页——令牌可能在别处失效，导航栏的用户头像要能反映真实登录态。
  useEffect(() => {
    void refreshAuth();
  }, []);

  // cmdk 命令面板：主题切换 + 反馈弹窗开关
  const [feedbackSessionId, setFeedbackSessionId] = useState<string | null>(null);
  const [themeDark, setThemeDark] = useState(false);
  const toggleTheme = useCallback(() => {
    setThemeDark((d) => !d);
    document.documentElement.classList.toggle("dark");
  }, []);

  const clearAllConversations = useCallback(() => {
    setConversations([]);
    setActiveId(null);
  }, [setConversations]);
  const pendingRef = useRef<{
    text: string;
    attachments: Attachment[];
    skillIds: string[];
    planOverride?: AnalysisPlan | null;
  } | null>(null);

  const abortRef = useRef<AbortController | null>(null);
  const scrollRef = useRef<HTMLDivElement | null>(null);
  /** 内容容器：高度变了就说明有新东西长出来 → 需要重新贴底 */
  const contentRef = useRef<HTMLDivElement | null>(null);
  /** ACT-STREAM/01：用户是否"贴着底部"。
      此前每次消息更新都无条件滚到底——用户想回看上面某条结论时，
      新事件会把视口硬拽走。现在只在用户本就贴着底部时跟随。 */
  const stickToBottomRef = useRef(true);

  useEffect(() => {
    const m = window.location.hash.match(/#conv=([\w-]+)/);
    if (m && conversations.some((c) => c.id === m[1])) {
      setActiveId(m[1]);
    }
  }, [conversations]);

  const active = useMemo(
    () => conversations.find((c) => c.id === activeId) ?? null,
    [conversations, activeId],
  );

  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    if (stickToBottomRef.current) {
      el.scrollTo({ top: el.scrollHeight });
    }
  }, [active?.messages]);

  /** 切换会话 = 用户主动换上下文，回到底部并恢复跟随。 */
  useEffect(() => {
    stickToBottomRef.current = true;
  }, [activeId]);

  /** 记录用户是否手动上滚离开底部；回到底部则恢复跟随。 */
  const handleScroll = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    const distanceToBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    stickToBottomRef.current = distanceToBottom <= 120;
  }, []);

  /** ACT-STREAM/01：内容**变高**就重新贴底。
      只在 [messages] 变化时滚一次是不够的——报告是 markdown，
      渲染完比占位文本高得多，等那一帧长出来时视口已经停在半截，
      "执行一条、往下翻一页"就断了。
      同时观察滚动容器本身：流式时 composer 换成「正在分析」条，
      容器高度一变，已贴底的位置又偏了。
      依赖 view：切到别的页再切回来时容器会重建，需要重新挂观察。 */
  useEffect(() => {
    const el = scrollRef.current;
    const content = contentRef.current;
    if (!el || !content) return;
    const ro = new ResizeObserver(() => {
      if (stickToBottomRef.current) {
        el.scrollTo({ top: el.scrollHeight });
      }
    });
    ro.observe(content);
    ro.observe(el);
    return () => ro.disconnect();
  }, [view]);

  const patchConversation = useCallback(
    (id: string, fn: (c: Conversation) => Conversation) => {
      setConversations((prev) => prev.map((c) => (c.id === id ? fn(c) : c)));
    },
    [setConversations],
  );

  const patchMessage = useCallback(
    (convId: string, msgId: string, fn: (m: Message) => Message) => {
      patchConversation(convId, (c) => ({
        ...c,
        updatedAt: Date.now(),
        messages: c.messages.map((m) => (m.id === msgId ? fn(m) : m)),
      }));
    },
    [patchConversation],
  );

  const newConversation = useCallback(() => {
    const id = uid();
    const conv: Conversation = {
      id,
      title: "新对话",
      messages: [],
      createdAt: Date.now(),
      updatedAt: Date.now(),
    };
    setConversations((prev) => [conv, ...prev]);
    setActiveId(id);
    writeConvToHash(id, view);
  }, [setConversations, view]);

  const deleteConversation = useCallback(
    (id: string) => {
      setConversations((prev) => prev.filter((c) => c.id !== id));
      if (activeId === id) setActiveId(null);
    },
    [activeId, setConversations],
  );

  const ensureActive = useCallback((): string => {
    if (activeId && conversations.some((c) => c.id === activeId))
      return activeId;
    const id = uid();
    const conv: Conversation = {
      id,
      title: "新对话",
      messages: [],
      createdAt: Date.now(),
      updatedAt: Date.now(),
    };
    setConversations((prev) => [conv, ...prev]);
    setActiveId(id);
    return id;
  }, [activeId, conversations, setConversations]);

  const send = useCallback(
    async (
      text: string,
      attachments: Attachment[] = [],
      skillIds: string[] = [],
      planOverride?: AnalysisPlan | null,
    ) => {
      const convId = ensureActive();

      // 清理 previewUrl —— 那是 blob URL，关掉页面就失效，存进 localStorage 也无意义
      const cleanedAttachments = attachments.map(({ previewUrl: _u, ...rest }) => rest);

      const userMsg: Message = {
        id: uid("m"),
        role: "user",
        text,
        attachments: cleanedAttachments.length > 0 ? cleanedAttachments : undefined,
      };
      const botMsg: Message = {
        id: uid("m"),
        role: "assistant",
        events: [],
        status: "INIT",
        done: false,
      };

      patchConversation(convId, (c) => ({
        ...c,
        title: c.messages.length === 0 ? text.slice(0, 24) || "附件分析" : c.title,
        updatedAt: Date.now(),
        messages: [...c.messages, userMsg, botMsg],
      }));

      // 先把文件真正传到后端（后端解析表格列名/行数/样例并绑定 session），
      // 再发起分析；这样 Planner 能拿到附件结构而不是只有一个文件名。
      let uploadHint = "";
      if (cleanedAttachments.length > 0) {
        const rawFiles = attachments
          .map((a) => a.file)
          .filter((f): f is File => Boolean(f));
        if (rawFiles.length > 0) {
          patchMessage(convId, botMsg.id, (m) => ({ ...m, status: "UPLOADING" }));
          const { ok, failed } = await uploadAttachments(rawFiles, convId);
          const parts: string[] = [];
          if (ok.length > 0) {
            parts.push(
              `已解析：${ok
                .map((r) =>
                  r.attachment.kind === "table"
                    ? `${r.attachment.name}(${r.attachment.rows} 行)`
                    : r.attachment.name,
                )
                .join("、")}`,
            );
          }
          if (failed.length > 0) {
            parts.push(`上传失败：${failed.map((f) => `${f.name}（${f.reason}）`).join("、")}`);
          }
          uploadHint = parts.join("；");
        }
      }

      // 兜底线索：即便文件没传成功，也把文件名写进 query，避免模型完全失去上下文
      const hint = uploadHint || null;
      const enrichedQuery =
        cleanedAttachments.length > 0
          ? `${text}\n\n[附件：${cleanedAttachments.map((a) => a.name).join("、")}]${hint ? `\n（${hint}）` : ""}`
          : text;

      const history = (
        conversations.find((c) => c.id === convId)?.messages ?? []
      )
        .filter((m) => m.text)
        .map((m) => ({ role: m.role, content: m.text! }));

      const controller = new AbortController();
      abortRef.current = controller;
      setStreaming(true);

      const appendEvent = (ev: AgentEvent) => {
        patchMessage(convId, botMsg.id, (m) => ({
          ...m,
          status: ev.status,
          objective: ev.objective ?? m.objective,
          events: [...(m.events ?? []), ev],
          done: isTerminal(ev.status),
          error:
            ev.status === "ERROR" || ev.status === "FAILED"
              ? ev.message
              : m.error,
          // CLARIFY/01：澄清不是错误，单独存结构化问题（卡片据此渲染）
          clarification:
            ev.status === "CLARIFY" ? ev.clarification ?? null : m.clarification,
          text: ev.status === "FINISH" ? ev.report ?? m.text : m.text,
        }));
      };

      try {
        await streamAnalyze(
          enrichedQuery,
          convId,
          history,
          appendEvent,
          controller.signal,
          skillIds,
          planOverride,
        );
      } catch (err) {
        if (err instanceof AuthError) {
          // 鉴权失败 → 存待重试参数，重新探一次登录态；未登录时派生门禁自动落到登录页，
          // 用户登录后由 handleAuthed 自动重试本轮（无「跳过」入口）。
          pendingRef.current = { text, attachments, skillIds, planOverride };
          void refreshAuth();
          patchMessage(convId, botMsg.id, (m) => ({
            ...m,
            done: true,
            error: "需要 API Key 才能继续（请在登录页填写）",
          }));
          return;
        }
        patchMessage(convId, botMsg.id, (m) => ({
          ...m,
          done: true,
          error: (() => {
            if (err instanceof DOMException && err.name === "AbortError") return "已停止";
            // 连接被中途掐断（后端可能仍在跑）：不是用户主动停止，也不是任务失败。
            // 提示用户去会话历史/重试，而不是把这次误标成「已停止」。
            if (err instanceof ConnectionLostError)
              return "连接中断（后端可能仍在执行），可稍后在会话历史中查看结果或重新提问";
            return `连接失败：${(err as Error).message}`;
          })(),
        }));
      } finally {
        setStreaming(false);
        abortRef.current = null;
      }
    },
    [conversations, ensureActive, patchConversation, patchMessage],
  );

  // 用户主动中断本次分析：abort 触发后端断流，消息标为「已停止」。
  const stop = useCallback(() => {
    abortRef.current?.abort();
  }, []);

  // #1：落地页登录成功（已写入 localStorage）→ 用暂存参数重试刚才被 401 拦截的分析
  const handleAuthed = useCallback(() => {
    const p = pendingRef.current;
    pendingRef.current = null;
    if (p) void send(p.text, p.attachments, p.skillIds, p.planOverride);
  }, [send]);

  // OIDC callback 页在另一个 tab 写完 token 后通过 CustomEvent 通知主页面
  useOidcCallbackListener(handleAuthed);

  // 未登录门禁：整屏只呈现登录/注册，主应用与所有 Provider 都不挂载。
  // 不是"在界面上盖一层遮罩"——那样底层侧栏、对话区、输入框仍会渲染并可被访问，
  // 未登录用户其实仍能"使用"。这里直接早返回，主界面根本不存在。
  if (needAuth) {
    return <AuthCentre onAuthed={handleAuthed} />;
  }

  return (
    <QueryClientProvider client={queryClient}>
    <ModalProvider>
      <SidebarProvider>
        <div className="flex h-full w-full overflow-hidden bg-canvas text-ink">
          <SideRail
            view={view}
            onNavigate={setView}
            onNew={newConversation}
            onOpenDocs={() => setDocsOpen(true)}
            collapsed={railCollapsed}
            onToggleCollapse={() => setRailCollapsed((v) => !v)}
          />

          <ConversationList
            conversations={conversations}
            activeId={activeId}
            open={showList}
            onSelect={(id) => {
              setActiveId(id);
              setView("chat");
              writeConvToHash(id, "chat");
            }}
            onNew={() => {
              newConversation();
              setView("chat");
            }}
            onDelete={deleteConversation}
            onToggle={() => setShowList((s) => !s)}
            onPick={(q) => {
              setView("chat");
              void send(q);
            }}
            runtime={runtimeState(health, healthFailed)}
          />

          <main className="relative flex min-w-0 flex-1 flex-col bg-paper md:rounded-l-[18px] md:border-l md:border-rule">
            {view !== "chat" ? (
              <div className="min-h-0 flex-1 overflow-hidden">
                <Suspense fallback={<div className="grid h-full place-items-center text-small text-ink-3">加载中…</div>}>
                  {view === "boards" && <BoardView />}
                  {view === "leads" && <LeadView />}
                  {view === "swarms" && <SwarmView />}
                  {view === "team" && <TeamView />}
                  {view === "rearview" && <RearviewView />}
                  {view === "plugins" && <PluginsView />}
                  {view === "governance" && <GovernanceView />}
                  {view === "support" && <SupportView />}
                  {view === "knowledge" && <KnowledgeView />}
                  {view === "files" && <FilesView />}
                  {view === "datasources" && <DataSourcesView />}
                  {view === "skills" && <SkillsView />}
                  {view === "mcp" && <McpView />}
                  {view === "providers" && <ProvidersView />}
                  {view === "settings" && (
                    <SettingsView onClearAll={clearAllConversations} />
                  )}
                  {view === "analytics" && <AnalyticsView />}
                </Suspense>
              </div>
            ) : (
              <>
                {/* 顶部 header：白色 + 细线分隔（h-52px 与会话侧栏头部齐平） */}
            <header className="flex h-14 shrink-0 items-center justify-between border-b border-rule bg-paper/90 px-4 backdrop-blur sm:px-6">
              <div className="flex min-w-0 items-center gap-3">
                <div className="hidden h-7 w-7 shrink-0 place-items-center rounded-control bg-brand-soft text-brand sm:grid">
                  <MessagesSquare className="h-4 w-4" />
                </div>
                <div className="flex min-w-0 flex-col leading-tight">
                  <span className="truncate text-small font-semibold text-ink">
                    {active?.title || "数据分析智能体"}
                  </span>
                  <span className="truncate text-micro text-ink-3">
                    {active ? "对话分析 · 可追溯的取数与结论" : "自然语言驱动的数据分析"}
                  </span>
                </div>
              </div>
              <div className="flex shrink-0 items-center gap-1.5">
                <RuntimeBadge health={health} failed={healthFailed} />
                {/* 会话历史入口：挂在顶部工具栏，按需展开左侧列表 */}
                <button
                  onClick={() => setShowList((s) => !s)}
                  aria-label={showList ? "收起会话历史" : "会话历史"}
                  title={showList ? "收起会话历史" : "会话历史"}
                  aria-pressed={showList}
                  className={`inline-flex h-8 items-center gap-1.5 rounded-control px-2.5 text-small font-medium transition ${
                    showList
                      ? "bg-brand-soft text-brand-hover"
                      : "text-ink-2 hover:bg-canvas hover:text-ink"
                  }`}
                >
                  <MessagesSquare className="h-4 w-4" />
                  <span className="hidden sm:inline">会话历史</span>
                </button>
                <button
                  onClick={newConversation}
                  className="da-btn-secondary h-8 px-3"
                >
                  <History className="h-4 w-4" />
                  <span className="hidden sm:inline">新对话</span>
                </button>
                <button
                  onClick={() => setDocsOpen(true)}
                  className="grid h-8 w-8 place-items-center rounded-control text-ink-3 transition hover:bg-canvas hover:text-ink"
                  title="使用文档"
                  aria-label="使用文档"
                >
                  <Settings2 className="h-4 w-4" />
                </button>
              </div>
            </header>

              {/* 用量条：贴在 header **之下**（不是之上）——
                  否则会把 header 顶离与侧栏头部的对齐位 */}
              {view === "chat" && <BudgetBar />}

            <div
              ref={scrollRef}
              onScroll={handleScroll}
              data-testid="chat-scroll"
              className="flex-1 overflow-y-auto"
            >
              <div ref={contentRef}>
                {!active || active.messages.length === 0 ? (
                  <Welcome
                    onPick={send}
                    onUpload={() => setView("files")}
                    onAddKnowledge={() => setView("knowledge")}
                    onDataSources={() => setView("datasources")}
                  />
                ) : (
                  <div className="mx-auto flex max-w-4xl flex-col gap-5 px-4 pb-10 pt-7 sm:px-6">
                    {active.messages.map((m, idx) => {
                      const prevUser = [...active.messages.slice(0, idx)]
                        .reverse()
                        .find((x) => x.role === "user");
                      return (
                        <ChatMessage
                          key={m.id}
                          message={m}
                          sessionId={active.id}
                          question={prevUser?.text}
                          onAnswer={(answer) => {
                            // CLARIFY/01：回答即发下一轮，后端会带着 pending 澄清继续跑
                            patchMessage(active.id, m.id, (msg) => ({
                              ...msg,
                              answered: true,
                            }));
                            void send(answer);
                          }}
                          onRerun={(plan) => {
                            const q = prevUser?.text || active.title || "重新分析";
                            void send(q, [], [], plan);
                          }}
                        />
                      );
                    })}
                  </div>
                )}
              </div>
            </div>

            {/* 底部 composer —— 白底 + 阴影 + 顶部细线（宽度与消息流对齐，避免上下错位） */}
            <div className="shrink-0 border-t border-rule/80 bg-paper/95 px-4 pb-4 pt-3 backdrop-blur sm:px-6">
              <div className="mx-auto max-w-4xl">
                <Composer onSubmit={send} onStop={stop} streaming={streaming} />
              </div>
            </div>
              </>
            )}
          </main>
        </div>
      </SidebarProvider>

      <DocsModal open={docsOpen} onClose={() => setDocsOpen(false)} />

      {/* cmdk 命令面板 —— Ctrl/Cmd+K 打开 */}
      <CommandPalette
        onSwitchView={(v) => setView(v as RailView)}
        onToggleTheme={toggleTheme}
        onFeedbackOpen={() => setFeedbackSessionId(activeId)}
        onNewConversation={() => {
          newConversation();
          setView("chat");
        }}
      />
      {feedbackSessionId && (
        <FeedbackWidget sessionId={feedbackSessionId} />
      )}
    </ModalProvider>
    </QueryClientProvider>
  );
}
