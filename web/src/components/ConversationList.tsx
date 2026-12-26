import { motion, AnimatePresence } from "motion/react";
import { MessageSquare, Trash2, PanelLeftClose, SquarePlus } from "@/components/icons";
import type { Conversation } from "@/lib/types";

function timeAgo(ts: number): string {
  const d = Math.floor((Date.now() - ts) / 1000);
  if (d < 60) return "刚刚";
  if (d < 3600) return `${Math.floor(d / 60)} 分钟前`;
  if (d < 86400) return `${Math.floor(d / 3600)} 小时前`;
  return `${Math.floor(d / 86400)} 天前`;
}

/**
 * 空态里给出的两条可直接点击的示例。
 * 空态如果只是描述现状（"还没有会话"），用户读完仍然不知道下一步该点哪里；
 * 给两个能立刻跑起来的问题，空态才是一个出口而不是一句话。
 */
const EMPTY_STATE_EXAMPLES = [
  "查询 orders 表的总行数",
  "对比各区域营收表现",
];

export function ConversationList({
  conversations,
  activeId,
  open,
  onSelect,
  onNew,
  onDelete,
  onToggle,
  onPick,
  runtime,
}: {
  conversations: Conversation[];
  activeId: string | null;
  open: boolean;
  onSelect: (id: string) => void;
  onNew: () => void;
  onDelete: (id: string) => void;
  onToggle: () => void;
  onPick?: (q: string) => void;
  runtime?: { label: string; tone: "neutral" | "ok" | "warn" };
}) {
  return (
    <AnimatePresence initial={false}>
      {open && (
        <motion.aside
          initial={{ width: 0, opacity: 0 }}
          animate={{ width: 280, opacity: 1 }}
          exit={{ width: 0, opacity: 0 }}
          transition={{ duration: 0.22 }}
          className="hidden shrink-0 overflow-hidden border-r border-rule bg-paper md:block"
        >
          <div className="flex h-full w-[280px] flex-col">
            {/* 标题 + 收起 */}
            <div className="flex h-14 shrink-0 items-center justify-between border-b border-rule px-4">
              <div className="flex min-w-0 flex-col leading-tight">
                <span className="truncate text-small font-semibold text-ink">
                  会话历史
                </span>
                <span className="truncate text-micro text-ink-3">
                  最近的分析记录
                </span>
              </div>
              <button
                onClick={onToggle}
                aria-label="收起会话列表"
                title="收起会话列表"
                className="grid h-7 w-7 shrink-0 place-items-center rounded-control text-ink-3 transition hover:bg-canvas hover:text-ink"
              >
                <PanelLeftClose className="h-4 w-4" />
              </button>
            </div>

            <div className="shrink-0 px-3 pt-3">
              <button
                type="button"
                onClick={onNew}
                className="da-btn-secondary w-full justify-center"
              >
                <SquarePlus className="h-4 w-4 text-brand" /> 新对话
              </button>
            </div>

            <div className="flex shrink-0 items-center justify-between px-4 pb-1 pt-4">
              <span className="da-eyebrow">全部会话</span>
              <span className="rounded-full bg-canvas px-1.5 text-micro tabular-nums text-ink-3">
                {conversations.length}
              </span>
            </div>

            <div className="mt-1 min-h-0 flex-1 space-y-0.5 overflow-y-auto px-2 pb-2">
              {conversations.length === 0 && (
                <div className="mx-1.5 rounded-panel border border-dashed border-rule px-3 py-5">
                  <p className="text-center text-small text-ink-3">还没有会话</p>
                  {onPick && (
                    <>
                      <p className="mt-1 text-center text-micro text-ink-3">
                        点下面任意一条即可开始
                      </p>
                      <div className="mt-3 space-y-1.5">
                        {EMPTY_STATE_EXAMPLES.map((ex) => (
                          <button
                            key={ex}
                            type="button"
                            onClick={() => onPick(ex)}
                            className="w-full truncate rounded-control border border-rule bg-paper px-2.5 py-2 text-left text-small text-ink-2 transition hover:border-brand-border hover:bg-brand-soft hover:text-brand-hover"
                          >
                            {ex}
                          </button>
                        ))}
                      </div>
                    </>
                  )}
                </div>
              )}
              {conversations.map((c) => {
                const active = c.id === activeId;
                return (
                  <div
                    key={c.id}
                    onClick={() => onSelect(c.id)}
                    className={`group relative flex cursor-pointer items-center gap-2 rounded-control px-2.5 py-2 transition ${
                      active
                        ? "bg-brand-soft text-brand-hover"
                        : "text-ink-2 hover:bg-canvas hover:text-ink"
                    }`}
                  >
                    {active && (
                      <span
                        aria-hidden
                        className="absolute left-0 top-1/2 h-4 w-[2px] -translate-y-1/2 rounded-full bg-brand"
                      />
                    )}
                    <MessageSquare
                      className={`h-4 w-4 shrink-0 ${
                        active ? "text-brand" : "text-ink-3"
                      }`}
                    />
                    <span className="min-w-0 flex-1 truncate text-small font-medium leading-snug">
                      {c.title || "新对话"}
                    </span>
                    {/* 时间与删除按钮共用同一固定宽度，hover 切换不产生位移 */}
                    <span className="relative grid h-6 w-12 shrink-0 place-items-center">
                      <span className="absolute right-0 text-micro tabular-nums text-ink-3 transition group-hover:opacity-0">
                        {timeAgo(c.updatedAt).replace(" ", "")}
                      </span>
                      <button
                        onClick={(e) => {
                          e.stopPropagation();
                          onDelete(c.id);
                        }}
                        aria-label="删除会话"
                        title="删除会话"
                        className="absolute right-0 grid h-6 w-6 place-items-center rounded-control text-ink-3 opacity-0 transition hover:bg-danger-soft hover:text-danger group-hover:opacity-100"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </span>
                  </div>
                );
              })}
            </div>

            {/* 底部状态条只陈述一件真实的事：模型当前什么状态。 */}
            <div className="flex shrink-0 items-center gap-1.5 border-t border-rule px-4 py-2.5 text-micro text-ink-3">
              <span
                className={`h-1.5 w-1.5 shrink-0 rounded-full ${
                  runtime?.tone === "warn"
                    ? "bg-attention"
                    : runtime?.tone === "ok"
                      ? "bg-verified"
                      : "bg-ink-3"
                }`}
              />
              {runtime?.label ?? "正在连接模型"}
            </div>
          </div>
        </motion.aside>
      )}
    </AnimatePresence>
  );
}
