import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  ListChecks,
  Loader2,
  MessageSquare,
  Plus,
  RefreshCw,
  Sparkles,
  Trash2,
} from "@/components/icons";
import { subscribeJson } from "@/lib/sse";
import {
  answerBoardCard,
  createBoard,
  createBoardCard,
  deleteBoardCard,
  fetchBoard,
  fetchBoards,
  reviewBoardCard,
  runBoardCard,
  updateBoard,
  updateBoardCard,
  type Board,
  type BoardCard,
} from "@/lib/api";

const COLUMNS: { key: BoardCard["column"]; label: string; hint: string; dot: string }[] = [
  { key: "todo", label: "待办", hint: "等待开始", dot: "bg-ink-3" },
  { key: "doing", label: "进行中", hint: "运行或等待你确认", dot: "bg-brand" },
  { key: "review", label: "待验收", hint: "分析完成，等待复核", dot: "bg-attention" },
  { key: "done", label: "完成", hint: "已验收", dot: "bg-verified" },
];

function statusLabel(card: BoardCard): { text: string; cls: string } {
  if (card.needs_you) return { text: "需要你确认", cls: "border-attention/30 bg-attention-soft text-attention" };
  if (card.status === "running") return { text: "分析中", cls: "border-brand-border bg-brand-soft text-brand-hover" };
  if (card.status === "done") return { text: "已完成", cls: "border-verified/30 bg-verified-soft text-verified" };
  if (card.status === "error") return { text: "失败", cls: "border-danger/30 bg-danger-soft text-danger" };
  return { text: "待开始", cls: "border-rule bg-canvas text-ink-3" };
}

function CardItem({
  card,
  onRefresh,
}: {
  card: BoardCard;
  onRefresh: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [answerOpen, setAnswerOpen] = useState(false);
  const [answer, setAnswer] = useState("");
  const [error, setError] = useState<string | null>(null);
  const badge = statusLabel(card);

  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await fn();
      onRefresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "操作失败");
    } finally {
      setBusy(false);
    }
  };

  const submitAnswer = () => {
    if (!answer.trim()) return;
    void act(async () => {
      await answerBoardCard(card.id, answer.trim());
      setAnswer("");
      setAnswerOpen(false);
    });
  };

  return (
    <div className="rounded-panel border border-rule bg-paper p-3 shadow-[var(--shadow-card)] transition hover:border-brand-border">
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <p className="text-small font-semibold leading-snug text-ink">{card.title}</p>
          {card.body && (
            <p className="mt-1 line-clamp-2 text-micro leading-relaxed text-ink-3">{card.body}</p>
          )}
        </div>
        <button
          type="button"
          onClick={() => void act(() => deleteBoardCard(card.id))}
          disabled={busy}
          aria-label={`删除任务 ${card.title}`}
          className="grid h-6 w-6 shrink-0 place-items-center rounded-control text-ink-3 transition hover:bg-danger-soft hover:text-danger disabled:opacity-50"
        >
          <Trash2 className="h-3.5 w-3.5" />
        </button>
      </div>

      <div className="mt-2 flex flex-wrap items-center gap-1.5">
        <span className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-micro font-medium ${badge.cls}`}>
          {card.status === "running" && <Loader2 className="h-3 w-3 animate-spin" />}
          {card.needs_you && <AlertCircle className="h-3 w-3" />}
          {card.status === "done" && <CheckCircle2 className="h-3 w-3" />}
          {badge.text}
        </span>
        {card.review_status && (
          <span
            className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-micro font-medium ${
              card.review_status === "passed"
                ? "border-verified/30 bg-verified-soft text-verified"
                : "border-danger/30 bg-danger-soft text-danger"
            }`}
          >
            {card.review_status === "passed" ? "审查通过" : "审查未通过"} · {card.review_score ?? 0}
          </span>
        )}
        {card.session_id && (
          <span className="truncate font-mono text-[10px] text-ink-3" title={card.session_id}>
            {card.session_id.slice(0, 18)}
          </span>
        )}
      </div>

      {card.last_reply && (
        <p className="mt-2 line-clamp-3 rounded-control bg-canvas/60 px-2.5 py-2 text-micro leading-relaxed text-ink-2">
          {card.last_reply}
        </p>
      )}

      {card.error && (
        <p className="mt-2 rounded-control border border-danger/25 bg-danger-soft px-2.5 py-2 text-micro text-danger">
          {card.error}
        </p>
      )}

      {card.needs_you && card.ask?.questions?.length ? (
        <div className="mt-2 rounded-control border border-attention/30 bg-attention-soft px-2.5 py-2">
          <p className="text-micro font-medium text-attention">需要你确认</p>
          <ul className="mt-1 space-y-0.5 text-micro text-attention">
            {card.ask.questions.map((q, i) => (
              <li key={i}>· {q}</li>
            ))}
          </ul>
          {!answerOpen ? (
            <button
              type="button"
              onClick={() => setAnswerOpen(true)}
              className="mt-2 inline-flex h-7 items-center gap-1 rounded-control bg-paper px-2 text-micro font-medium text-attention ring-1 ring-attention/30 transition hover:bg-attention-soft"
            >
              <MessageSquare className="h-3 w-3" /> 回答并继续
            </button>
          ) : (
            <div className="mt-2">
              <textarea
                value={answer}
                onChange={(e) => setAnswer(e.target.value)}
                rows={2}
                aria-label={`回答任务 ${card.title}`}
                placeholder="输入你的口径/维度回答"
                className="w-full resize-none rounded-control border border-attention/30 bg-paper px-2 py-1.5 text-micro text-ink outline-none focus:border-attention"
              />
              <div className="mt-1.5 flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={submitAnswer}
                  disabled={busy || !answer.trim()}
                  className="inline-flex h-7 items-center gap-1 rounded-control bg-attention px-2.5 text-micro font-medium text-white disabled:opacity-50"
                >
                  提交回答
                </button>
                <button
                  type="button"
                  onClick={() => setAnswerOpen(false)}
                  className="h-7 rounded-control px-2 text-micro text-ink-3 hover:bg-paper"
                >
                  取消
                </button>
              </div>
            </div>
          )}
        </div>
      ) : null}

      {error && <p className="mt-2 text-micro text-danger">{error}</p>}

      <div className="mt-2.5 flex flex-wrap items-center gap-1.5 border-t border-rule pt-2">
        {card.column === "todo" && (
          <button
            type="button"
            onClick={() => void act(() => runBoardCard(card.id))}
            disabled={busy}
            className="da-brand-btn inline-flex h-7 items-center gap-1 px-2.5 text-micro font-medium disabled:opacity-50"
          >
            <Sparkles className="h-3 w-3" /> 开始分析
          </button>
        )}
        {card.column === "doing" && !card.needs_you && card.status !== "running" && (
          <button
            type="button"
            onClick={() => void act(() => runBoardCard(card.id))}
            disabled={busy}
            className="da-btn-secondary h-7 px-2.5 text-micro"
          >
            <Sparkles className="h-3 w-3" /> 重新运行
          </button>
        )}
        {card.column === "review" && (
          <>
            <button
              type="button"
              onClick={() => void act(() => updateBoardCard(card.id, { column: "done" }))}
              disabled={busy}
              className="da-brand-btn inline-flex h-7 items-center gap-1 px-2.5 text-micro font-medium disabled:opacity-50"
            >
              <Check className="h-3 w-3" /> 通过验收
            </button>
            <button
              type="button"
              onClick={() => void act(() => reviewBoardCard(card.id))}
              disabled={busy}
              className="da-btn-secondary h-7 px-2.5 text-micro"
            >
              审查报告
            </button>
            <button
              type="button"
              onClick={() => void act(() => runBoardCard(card.id))}
              disabled={busy}
              className="da-btn-secondary h-7 px-2.5 text-micro"
            >
              <Sparkles className="h-3 w-3" /> 重跑
            </button>
          </>
        )}
        {card.column === "done" && (
          <button
            type="button"
            onClick={() => void act(() => updateBoardCard(card.id, { column: "review" }))}
            disabled={busy}
            className="da-btn-secondary h-7 px-2.5 text-micro"
          >
            退回待验收
          </button>
        )}
        {(card.report || card.last_reply) && (
          <button
            type="button"
            onClick={() => setExpanded((v) => !v)}
            className="ml-auto inline-flex h-7 items-center gap-1 rounded-control px-2 text-micro text-ink-3 transition hover:bg-canvas hover:text-ink"
          >
            {expanded ? "收起报告" : "查看报告"}
            {expanded ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
          </button>
        )}
      </div>

      {expanded && (
        <div className="mt-2 space-y-2">
          {card.review && (
            <div className="rounded-control border border-rule bg-canvas/40 p-2.5">
              <p className="text-micro font-semibold text-ink-2">
                审查结果：{card.review.passed ? "通过" : "未通过"} · {card.review.score} 分
              </p>
              <ul className="mt-1 space-y-0.5 text-micro text-ink-3">
                {card.review.checks?.map((check) => (
                  <li key={check.name} className={check.passed ? "text-verified" : "text-danger"}>
                    {check.passed ? "✓" : "✗"} {check.detail}
                  </li>
                ))}
              </ul>
            </div>
          )}
          <div className="max-h-72 overflow-y-auto whitespace-pre-wrap rounded-control border border-rule bg-canvas/40 p-2.5 text-micro leading-relaxed text-ink-2">
            {card.report || card.last_reply}
          </div>
        </div>
      )}
    </div>
  );
}

export function BoardView() {
  const [boards, setBoards] = useState<Board[]>([]);
  const [boardId, setBoardId] = useState<string>("");
  const [board, setBoard] = useState<Board | null>(null);
  const [cards, setCards] = useState<BoardCard[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [newName, setNewName] = useState("");
  const [newTitle, setNewTitle] = useState("");
  const [newBody, setNewBody] = useState("");
  const [showNewCard, setShowNewCard] = useState(false);

  const loadBoards = useCallback(async () => {
    try {
      const res = await fetchBoards();
      setBoards(res.boards);
      setBoardId((prev) => {
        if (prev && res.boards.some((b) => b.id === prev)) return prev;
        return res.boards[0]?.id ?? "";
      });
      if (res.boards.length === 0) setLoading(false);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载任务板失败");
      setLoading(false);
    }
  }, []);

  const loadBoard = useCallback(async (id: string, silent = false) => {
    if (!id) {
      setBoard(null);
      setCards([]);
      return;
    }
    if (!silent) setLoading(true);
    try {
      const res = await fetchBoard(id);
      setBoard(res.board);
      setCards(res.cards);
      setError(null);
    } catch (e) {
      if (!silent) setError(e instanceof Error ? e.message : "加载任务板失败");
    } finally {
      if (!silent) setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadBoards();
  }, [loadBoards]);

  useEffect(() => {
    void loadBoard(boardId);
  }, [boardId, loadBoard]);

  const hasRunning = useMemo(() => cards.some((c) => c.status === "running"), [cards]);
  useEffect(() => {
    if (!boardId) return;
    const close = subscribeJson<{ board: Board; cards: BoardCard[] }>(
      `/api/v1/boards/${encodeURIComponent(boardId)}/stream`,
      (data) => {
        setBoard(data.board);
        setCards(data.cards);
      },
    );
    if (close) return close;
    const timer = window.setInterval(() => {
      void loadBoard(boardId, true);
    }, hasRunning ? 1500 : 4000);
    return () => window.clearInterval(timer);
  }, [boardId, hasRunning, loadBoard]);

  const refresh = useCallback(() => {
    void loadBoard(boardId, true);
    void loadBoards();
  }, [boardId, loadBoard, loadBoards]);

  const createNewBoard = async () => {
    if (!newName.trim()) return;
    try {
      const res = await createBoard({ name: newName.trim(), parallel: 1 });
      setNewName("");
      setCreating(false);
      await loadBoards();
      setBoardId(res.board.id);
    } catch (e) {
      setError(e instanceof Error ? e.message : "创建任务板失败");
    }
  };

  const addCard = async () => {
    if (!boardId || !newTitle.trim()) return;
    try {
      await createBoardCard(boardId, { title: newTitle.trim(), body: newBody.trim() });
      setNewTitle("");
      setNewBody("");
      setShowNewCard(false);
      refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "创建任务失败");
    }
  };

  const patchBoard = async (patch: { auto_run?: boolean; parallel?: number; formation?: string; review_mode?: string }) => {
    if (!boardId) return;
    try {
      await updateBoard(boardId, patch);
      refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "更新任务板失败");
    }
  };

  return (
    <div className="flex h-full min-h-0 flex-col bg-paper">
      <div className="da-page-header">
        <span className="grid h-8 w-8 shrink-0 place-items-center rounded-control bg-brand-soft text-brand">
          <ListChecks className="h-4 w-4" />
        </span>
        <h1>分析任务板</h1>
        <span className="hidden text-small text-ink-3 sm:inline">
          把业务问题拆成任务卡，自动排队分析，人工验收
        </span>
        <div className="ml-auto flex items-center gap-2">
          <button
            type="button"
            onClick={refresh}
            className="grid h-9 w-9 place-items-center rounded-control border border-rule bg-paper text-ink-3 transition hover:border-brand-border hover:bg-brand-soft hover:text-brand-hover"
            title="刷新"
            aria-label="刷新任务板"
          >
            <RefreshCw className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} />
          </button>
          <button
            type="button"
            onClick={() => setShowNewCard((v) => !v)}
            disabled={!boardId}
            className="da-brand-btn inline-flex h-9 items-center gap-1.5 px-3.5 text-small font-medium disabled:opacity-50"
          >
            <Plus className="h-4 w-4" /> 新建任务
          </button>
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="da-page max-w-[1400px]">
          {error && (
            <div className="mb-4 flex items-center gap-2 rounded-panel border border-danger/25 bg-danger-soft px-4 py-3 text-small text-danger">
              <AlertCircle className="h-4 w-4 shrink-0" /> {error}
            </div>
          )}

          {boards.length === 0 && !loading ? (
            <div className="rounded-panel border border-dashed border-rule-strong bg-canvas/60 px-6 py-14 text-center">
              <span className="mx-auto grid h-12 w-12 place-items-center rounded-panel border border-rule bg-paper text-ink-3 shadow-[var(--shadow-card)]">
                <ListChecks className="h-5 w-5" />
              </span>
              <p className="mt-3 text-body font-medium text-ink-2">还没有分析任务板</p>
              <p className="mt-1.5 text-small text-ink-3">
                建一个任务板，把经营问题拆成卡片，让智能体自动排队分析。
              </p>
              {creating ? (
                <div className="mx-auto mt-4 flex max-w-sm items-center gap-2">
                  <input
                    value={newName}
                    onChange={(e) => setNewName(e.target.value)}
                    placeholder="任务板名称，例如：周度经营分析"
                    aria-label="任务板名称"
                    className="h-9 flex-1 rounded-control border border-rule bg-paper px-3 text-small outline-none focus:border-brand focus:ring-2 focus:ring-brand/15"
                  />
                  <button
                    type="button"
                    onClick={() => void createNewBoard()}
                    disabled={!newName.trim()}
                    className="da-brand-btn h-9 px-3 text-small font-medium disabled:opacity-50"
                  >
                    创建
                  </button>
                </div>
              ) : (
                <button
                  type="button"
                  onClick={() => setCreating(true)}
                  className="da-brand-btn mt-4 inline-flex h-9 items-center gap-1.5 px-3.5 text-small font-medium"
                >
                  <Plus className="h-4 w-4" /> 新建任务板
                </button>
              )}
            </div>
          ) : (
            <>
              {/* 任务板工具栏 */}
              <div className="mb-4 flex flex-wrap items-center gap-3 rounded-panel border border-rule bg-canvas/40 px-4 py-3">
                <select
                  value={boardId}
                  onChange={(e) => setBoardId(e.target.value)}
                  aria-label="选择任务板"
                  className="h-8 rounded-control border border-rule bg-paper px-2.5 text-small font-medium text-ink outline-none focus:border-brand"
                >
                  {boards.map((b) => (
                    <option key={b.id} value={b.id}>
                      {b.name}
                    </option>
                  ))}
                </select>
                {board?.description && (
                  <span className="hidden text-small text-ink-3 md:inline">{board.description}</span>
                )}
                <div className="ml-auto flex flex-wrap items-center gap-3">
                  <label className="flex items-center gap-2 text-small text-ink-2">
                    <input
                      type="checkbox"
                      checked={Boolean(board?.auto_run)}
                      onChange={(e) => void patchBoard({ auto_run: e.target.checked })}
                      className="h-4 w-4 accent-[var(--color-brand)]"
                    />
                    自动排队
                  </label>
                  <label className="flex items-center gap-1.5 text-small text-ink-2">
                    <span>编队</span>
                    <select
                      value={board?.formation ?? "relay"}
                      onChange={(e) => void patchBoard({ formation: e.target.value })}
                      aria-label="编队"
                      className="h-8 rounded-control border border-rule bg-paper px-2 text-small outline-none focus:border-brand"
                    >
                      <option value="relay">relay</option>
                      <option value="pincer">pincer</option>
                      <option value="race">race</option>
                      <option value="cover">cover</option>
                    </select>
                  </label>
                  <label className="flex items-center gap-1.5 text-small text-ink-2">
                    <span>审查</span>
                    <select
                      value={board?.review_mode ?? "none"}
                      onChange={(e) => void patchBoard({ review_mode: e.target.value })}
                      aria-label="审查模式"
                      className="h-8 rounded-control border border-rule bg-paper px-2 text-small outline-none focus:border-brand"
                    >
                      <option value="none">关闭</option>
                      <option value="final">完成后</option>
                      <option value="step">每步</option>
                    </select>
                  </label>
                  <div className="flex items-center gap-1.5 text-small text-ink-2">
                    <span>并行</span>
                    <button
                      type="button"
                      onClick={() => void patchBoard({ parallel: Math.max(0, (board?.parallel ?? 1) - 1) })}
                      className="grid h-7 w-7 place-items-center rounded-control border border-rule bg-paper text-ink-2 hover:bg-brand-soft"
                      aria-label="减少并行数"
                    >
                      −
                    </button>
                    <span className="w-5 text-center text-small font-semibold tabular-nums text-ink">
                      {board?.parallel ?? 1}
                    </span>
                    <button
                      type="button"
                      onClick={() => void patchBoard({ parallel: Math.min(20, (board?.parallel ?? 1) + 1) })}
                      className="grid h-7 w-7 place-items-center rounded-control border border-rule bg-paper text-ink-2 hover:bg-brand-soft"
                      aria-label="增加并行数"
                    >
                      +
                    </button>
                  </div>
                  <span className="inline-flex items-center gap-1 rounded-full border border-rule bg-paper px-2 py-0.5 text-micro text-ink-3">
                    <Clock className="h-3 w-3" />
                    {cards.filter((c) => c.needs_you).length} 个待确认
                  </span>
                </div>
              </div>

              {showNewCard && (
                <div className="mb-4 rounded-panel border border-brand-border bg-brand-soft/40 p-3.5">
                  <div className="grid gap-2 sm:grid-cols-[1fr_1.5fr_auto]">
                    <input
                      value={newTitle}
                      onChange={(e) => setNewTitle(e.target.value)}
                      placeholder="任务标题，例如：各区域营收趋势"
                      aria-label="任务标题"
                      className="h-9 rounded-control border border-rule bg-paper px-3 text-small outline-none focus:border-brand focus:ring-2 focus:ring-brand/15"
                    />
                    <input
                      value={newBody}
                      onChange={(e) => setNewBody(e.target.value)}
                      placeholder="补充说明（可选）：时间范围、维度、口径"
                      aria-label="任务说明"
                      className="h-9 rounded-control border border-rule bg-paper px-3 text-small outline-none focus:border-brand focus:ring-2 focus:ring-brand/15"
                    />
                    <button
                      type="button"
                      onClick={() => void addCard()}
                      disabled={!newTitle.trim()}
                      className="da-brand-btn h-9 px-3.5 text-small font-medium disabled:opacity-50"
                    >
                      添加任务
                    </button>
                  </div>
                </div>
              )}

              {/* 四列看板 */}
              <div className="grid gap-3 lg:grid-cols-4">
                {COLUMNS.map((col) => {
                  const colCards = cards
                    .filter((c) => c.column === col.key)
                    .sort((a, b) => a.order - b.order || a.created_at - b.created_at);
                  return (
                    <section key={col.key} className="min-w-0">
                      <div className="mb-2 flex items-center gap-2 px-1">
                        <span className={`h-2 w-2 rounded-full ${col.dot}`} />
                        <h2 className="text-small font-semibold text-ink">{col.label}</h2>
                        <span className="rounded-full bg-canvas px-1.5 text-micro tabular-nums text-ink-3">
                          {colCards.length}
                        </span>
                        <span className="ml-auto hidden text-micro text-ink-3 xl:inline">{col.hint}</span>
                      </div>
                      <div className="space-y-2 rounded-panel border border-rule bg-canvas/30 p-2">
                        {colCards.length === 0 ? (
                          <p className="px-2 py-6 text-center text-micro text-ink-3">暂无任务</p>
                        ) : (
                          colCards.map((card) => (
                            <CardItem key={card.id} card={card} onRefresh={refresh} />
                          ))
                        )}
                      </div>
                    </section>
                  );
                })}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
