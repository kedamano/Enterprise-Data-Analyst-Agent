import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ClipboardEvent,
  type DragEvent,
  type KeyboardEvent,
} from "react";
import {
  ArrowUp,
  Check,
  FileCode2,
  FileText,
  Image as ImageIcon,
  Loader2,
  Lock,
  Paperclip,
  Plus,
  Square,
  Sparkles,
  X,
} from "@/components/icons";
import { AnimatePresence, motion } from "motion/react";
import { cn } from "@/lib/utils";
import { fetchSkills, type Skill } from "@/lib/api";
import type { Attachment } from "@/lib/types";

/**
 * 占位提示固定为一句。
 *
 * 输入框只该安静地说明「这里能做什么」；示例问题轮播会每隔几秒自行变化，
 * 容易被误读成「框里已经有内容」。
 */
const PLACEHOLDER = "描述你的业务问题，或上传 CSV / Excel 文件让智能体分析";

const ACCEPT = "image/*,.pdf,.csv,.tsv,.txt,.md,.json,.xlsx,.xls,.docx,.doc,.log,.py,.sql";

/** 把 File / Blob 转成可在 UI 预览的 blob URL。调用方负责 revoke。 */
function fileToPreviewUrl(file: File): string {
  return URL.createObjectURL(file);
}

function inferKind(file: File): Attachment["kind"] {
  return file.type.startsWith("image/") ? "image" : "file";
}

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

/** 圆形操作键：主操作（发送）与次操作（＋）共用同一几何。 */
function RoundButton({
  onClick,
  disabled,
  variant,
  label,
  title,
  children,
}: {
  onClick?: () => void;
  disabled?: boolean;
  variant: "primary" | "muted";
  label: string;
  title: string;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      aria-label={label}
      title={title}
      className={cn(
        "grid h-9 w-9 shrink-0 place-items-center rounded-full transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand focus-visible:ring-offset-2 focus-visible:ring-offset-white",
        variant === "primary" &&
          "bg-brand text-white shadow-[var(--shadow-hover)] hover:bg-brand-hover disabled:cursor-not-allowed disabled:bg-paper disabled:text-ink-3 disabled:shadow-none",
        variant === "muted" &&
          "text-ink-3 hover:bg-brand-soft hover:text-brand-hover",
      )}
    >
      {children}
    </button>
  );
}

export function Composer({
  onSubmit,
  onStop,
  streaming,
}: {
  onSubmit: (text: string, attachments: Attachment[], skillIds: string[]) => void;
  onStop: () => void;
  streaming: boolean;
}) {
  const [text, setText] = useState("");
  const [attachments, setAttachments] = useState<Attachment[]>([]);
  const [dragging, setDragging] = useState(false);
  // Skills：本次对话要注入的技能（仅已启用的才出现在选择器里）。
  // 选择**跨消息保留**——用户勾一次，后续提问继续生效，直到手动取消。
  const [skills, setSkills] = useState<Skill[]>([]);
  const [selectedSkills, setSelectedSkills] = useState<string[]>([]);
  const [pickerOpen, setPickerOpen] = useState(false);

  const fileInputRef = useRef<HTMLInputElement>(null);
  const taRef = useRef<HTMLTextAreaElement>(null);
  // 记录 blob URL，组件卸载时统一 revoke
  useEffect(() => {
    const urls = attachments.map((a) => a.previewUrl).filter((u): u is string => Boolean(u));
    return () => {
      urls.forEach((u) => URL.revokeObjectURL(u));
    };
  }, [attachments]);

  // 自动撑高 textarea（1~8 行）
  useEffect(() => {
    const ta = taRef.current;
    if (!ta) return;
    ta.style.height = "auto";
    const lineH = 22;
    const next = Math.min(8, Math.max(1, Math.round(ta.scrollHeight / lineH)));
    ta.style.height = `${next * lineH + 18}px`;
  }, [text]);

  const addFiles = useCallback((files: FileList | File[]) => {
    const arr = Array.from(files);
    if (arr.length === 0) return;
    setAttachments((prev) => [
      ...prev,
      ...arr.map((f) => ({
        id: crypto.randomUUID(),
        name: f.name,
        mime: f.type || "application/octet-stream",
        size: f.size,
        kind: inferKind(f),
        previewUrl: f.type.startsWith("image/") ? fileToPreviewUrl(f) : undefined,
        file: f, // 保留原始 File，供 App 真正 POST 到后端
      })),
    ]);
    taRef.current?.focus();
  }, []);

  const removeAttachment = useCallback((id: string) => {
    setAttachments((prev) => {
      const tgt = prev.find((a) => a.id === id);
      if (tgt?.previewUrl) URL.revokeObjectURL(tgt.previewUrl);
      return prev.filter((a) => a.id !== id);
    });
  }, []);

  const onFilePick = (e: React.ChangeEvent<HTMLInputElement>) => {
    if (e.target.files) addFiles(e.target.files);
    e.target.value = "";
  };

  // 拖拽
  const onDragEnter = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.stopPropagation();
    if (e.dataTransfer.types.includes("Files")) setDragging(true);
  };
  const onDragOver = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.stopPropagation();
  };
  const onDragLeave = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.stopPropagation();
    if (e.currentTarget.contains(e.relatedTarget as Node)) return;
    setDragging(false);
  };
  const onDrop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.stopPropagation();
    setDragging(false);
    if (e.dataTransfer.files?.length) addFiles(e.dataTransfer.files);
  };

  // 粘贴（图片 + 文件）
  const onPaste = (e: ClipboardEvent<HTMLTextAreaElement>) => {
    const items = e.clipboardData?.items;
    if (!items) return;
    const files: File[] = [];
    for (let i = 0; i < items.length; i++) {
      const it = items[i];
      if (it.kind === "file") {
        const f = it.getAsFile();
        if (f) {
          // 粘贴板里的图片常常没有文件名，给它补一个
          if (!f.name) {
            const ext = (f.type.split("/")[1] || "png").split(";")[0];
            const renamed = new File([f], `pasted-${Date.now()}.${ext}`, { type: f.type });
            files.push(renamed);
          } else {
            files.push(f);
          }
        }
      }
    }
    if (files.length) {
      e.preventDefault();
      addFiles(files);
    }
  };

  const submit = () => {
    const t = text.trim();
    if (!t && attachments.length === 0) return;
    onSubmit(t, attachments, selectedSkills);
    setText("");
    setAttachments([]);
    requestAnimationFrame(() => {
      const ta = taRef.current;
      if (ta) ta.style.height = "auto";
    });
  };

  // 拉取已启用技能供勾选。失败静默——技能是增强项，不能挡住输入框。
  useEffect(() => {
    let alive = true;
    fetchSkills()
      .then((r) => {
        if (!alive) return;
        setSkills((r.skills ?? []).filter((s) => s.enabled));
      })
      .catch(() => {
        /* 技能不可用时选择器留空即可 */
      });
    return () => {
      alive = false;
    };
  }, []);

  const toggleSkill = (id: string) => {
    setSelectedSkills((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id],
    );
  };

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
      e.preventDefault();
      submit();
    }
  };

  // 流式：文本输入锁定（不渲染 textarea），但保留「停止」按钮让用户能随时中断。
  if (streaming) {
    return (
      <div className="flex items-center gap-2.5 rounded-panel border border-brand-border bg-brand-soft px-4 py-3 shadow-none">
        <span className="relative flex h-2 w-2 shrink-0">
          <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-brand opacity-60" />
          <span className="relative inline-flex h-2 w-2 rounded-full bg-brand" />
        </span>
        <span className="text-small font-medium text-brand-hover">智能体正在分析…</span>
        <span className="inline-flex items-center gap-1.5 text-micro text-ink-3">
          <Lock className="h-3.5 w-3.5" /> 输入已锁定
        </span>
        <button
          type="button"
          onClick={onStop}
          aria-label="停止"
          title="停止本次分析"
          className="ml-auto inline-flex h-9 items-center gap-2 rounded-full border border-brand-border bg-paper px-4 text-small font-medium text-ink-2 transition hover:border-danger hover:text-danger focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand focus-visible:ring-offset-2 focus-visible:ring-offset-paper"
        >
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
          <Square className="h-3 w-3 fill-current" />
          停止
        </button>
      </div>
    );
  }

  const canSubmit = Boolean(text.trim()) || attachments.length > 0;

  return (
    <div
      onDragEnter={onDragEnter}
      onDragOver={onDragOver}
      onDragLeave={onDragLeave}
      onDrop={onDrop}
      className={cn(
        "relative rounded-panel border border-brand-border bg-paper shadow-[var(--shadow-composer)] transition",
        "focus-within:border-brand focus-within:ring-2 focus-within:ring-brand/20",
        dragging ? "border-brand ring-2 ring-brand/30 ring-offset-2 ring-offset-paper" : "",
      )}
    >
      {/* 拖拽时的提示层 */}
      <AnimatePresence>
        {dragging && (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            className="pointer-events-none absolute inset-0 z-20 flex flex-col items-center justify-center rounded-panel border-2 border-dashed border-brand bg-brand-soft/90 backdrop-blur-sm"
          >
                <Paperclip className="h-6 w-6 text-brand" />
                <p className="mt-2 text-body font-medium text-brand-hover">松开即可上传文件或图片</p>
              <p className="mt-0.5 text-small text-ink-2">支持图片 · CSV · Excel · PDF · JSON · 代码文件</p>
          </motion.div>
        )}
      </AnimatePresence>

      {/* 已选附件 */}
      {attachments.length > 0 && (
        <div className="flex flex-wrap gap-2 px-3 pt-3">
          {attachments.map((a) =>
            a.kind === "image" && a.previewUrl ? (
              <div
                key={a.id}
                className="group relative h-16 w-16 overflow-hidden rounded-control border border-brand-border bg-brand-soft shadow-[var(--shadow-card)]"
                title={`${a.name} · ${fmtSize(a.size)}`}
              >
                <img src={a.previewUrl} alt={a.name} className="h-full w-full object-cover" />
                <button
                  type="button"
                  onClick={() => removeAttachment(a.id)}
                  aria-label="移除附件"
                  className="absolute right-0.5 top-0.5 grid h-5 w-5 place-items-center rounded-full bg-ink/85 text-white opacity-0 transition group-hover:opacity-100"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>
            ) : (
              <div
                key={a.id}
                className="group inline-flex max-w-[220px] items-center gap-1.5 rounded-control border border-brand-border bg-brand-soft px-2 py-1.5 text-small text-ink-2 shadow-[var(--shadow-card)]"
                title={`${a.name} · ${fmtSize(a.size)}`}
              >
                {extIcon(a.name)}
                <span className="truncate font-medium">{a.name}</span>
                <span className="shrink-0 text-ink-3">{fmtSize(a.size)}</span>
                <button
                  type="button"
                  onClick={() => removeAttachment(a.id)}
                  aria-label="移除附件"
                  className="rounded p-0.5 text-ink-3 transition hover:bg-brand-soft hover:text-brand-hover"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>
            ),
          )}
        </div>
      )}

      {/* 文本输入 */}
      <textarea
        ref={taRef}
        value={text}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={onKeyDown}
        onPaste={onPaste}
        rows={1}
        aria-label="提问输入框"
        placeholder={PLACEHOLDER}
        className="block w-full resize-none bg-transparent px-4 pt-3.5 pb-1 text-body leading-[22px] text-ink placeholder:text-ink-3 focus:outline-none focus:ring-0"
      />

      {/* ＋ 菜单：在卡片内展开，撑高输入区而不是悬浮盖住示例问题 */}
      {pickerOpen && (
        <>
          <div className="fixed inset-0 z-30" aria-hidden onClick={() => setPickerOpen(false)} />
          <div
            role="menu"
            aria-label="添加内容"
          className="relative z-40 mx-2.5 mb-1 overflow-hidden rounded-panel border border-brand-border bg-paper p-1.5 shadow-[var(--shadow-card)]"
          >
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                setPickerOpen(false);
                fileInputRef.current?.click();
              }}
              className="flex w-full items-center gap-2.5 rounded-control px-2.5 py-2 text-left text-small text-ink transition hover:bg-brand-soft"
            >
              <Paperclip className="h-4 w-4 text-brand" />
              上传附件
            </button>
            <div className="my-1 h-px bg-rule" />
            <div className="px-2.5 pb-1 pt-1 text-micro font-medium text-ink-3">注入技能</div>
            <div className="max-h-48 overflow-y-auto">
              {skills.length === 0 ? (
                <p className="px-2.5 pb-2 pt-1 text-small leading-relaxed text-ink-3">
                  还没有已启用的技能。到左侧「技能」页新建或导入。
                </p>
              ) : (
                skills.map((s) => {
                  const on = selectedSkills.includes(s.id);
                  return (
                    <button
                      key={s.id}
                      type="button"
                      role="menuitemcheckbox"
                      aria-checked={on}
                      onClick={() => toggleSkill(s.id)}
                      className="flex w-full items-start gap-2.5 rounded-control px-2.5 py-2 text-left transition hover:bg-brand-soft"
                    >
                      <span
                        className={cn(
                          "mt-0.5 grid h-4 w-4 shrink-0 place-items-center rounded border",
                          on ? "border-brand bg-brand text-white" : "border-brand",
                        )}
                      >
                        {on && <Check className="h-3 w-3" />}
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-small font-medium text-ink">{s.name}</span>
                        {s.description && (
                          <span className="mt-0.5 block line-clamp-1 text-micro text-ink-3">
                            {s.description}
                          </span>
                        )}
                      </span>
                    </button>
                  );
                })
              )}
            </div>
          </div>
        </>
      )}

      {/* 底部操作栏 */}
      <div className="flex items-center gap-1.5 px-2.5 pb-2.5 pt-1">
        <input
          ref={fileInputRef}
          type="file"
          className="hidden"
          multiple
          accept={ACCEPT}
          onChange={onFilePick}
        />

        <RoundButton
          variant="muted"
          onClick={() => setPickerOpen((v) => !v)}
          label="添加"
          title="添加附件或技能"
        >
          <Plus className="h-5 w-5" />
        </RoundButton>

        {/* 已勾选技能（跨消息保留，可逐个移除） */}
        {selectedSkills.length > 0 && (
          <div className="flex min-w-0 flex-wrap items-center gap-1.5">
            {selectedSkills.map((id) => {
              const s = skills.find((x) => x.id === id);
              return (
                <span
                  key={id}
                  className="inline-flex items-center gap-1 rounded-control border border-brand-border bg-brand-soft px-2 py-1 text-small font-medium text-brand-hover shadow-[var(--shadow-card)]"
                >
                  <Sparkles className="h-3.5 w-3.5" />
                  {s?.name ?? id}
                  <button
                    type="button"
                    onClick={() => toggleSkill(id)}
                    aria-label={`移除技能 ${s?.name ?? id}`}
                    className="rounded p-0.5 transition hover:bg-brand"
                  >
                    <X className="h-3 w-3" />
                  </button>
                </span>
              );
            })}
          </div>
        )}

        <div className="ml-auto flex items-center gap-2.5">
          <span className="hidden text-micro text-ink-3 sm:inline">
            <span className="rounded bg-brand-soft px-1 py-0.5 font-mono text-brand-hover">⌘/Ctrl</span> + Enter
          </span>
          <RoundButton
            variant="primary"
            onClick={submit}
            disabled={!canSubmit}
            label="发送"
            title="发送（⌘/Ctrl + Enter）"
          >
            <ArrowUp className="h-5 w-5" />
          </RoundButton>
        </div>
      </div>

    </div>
  );
}
