import { useState } from "react";
import { BookOpen, Check, Loader2, Pencil, ShieldCheck } from "@/components/icons";
import { correctSemanticMetric, type SemanticResolution } from "@/lib/api";

/**
 * P0-1：口径与假设账本。
 *
 * 企业分析里「结论对不对」首先取决于「口径理解对不对」。这里把后端确定性
 * 语义解析的结果摊开给用户：命中了哪个指标、单位/粒度/期间、谁维护、版本，
 * 以及本轮已经做出的假设；并允许用户直接纠正口径，纠正会沉淀到澄清记忆，
 * 下次解析优先采用。
 */
export function AssumptionLedger({
  semantic,
  assumptions,
  sessionId,
  question,
}: {
  semantic?: SemanticResolution | null;
  assumptions?: string[] | null;
  sessionId?: string;
  question?: string;
}) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState("");
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const items = (assumptions ?? []).filter(Boolean);
  if (!semantic && items.length === 0) return null;

  const submit = async () => {
    if (!semantic || !text.trim()) return;
    setSaving(true);
    setError(null);
    try {
      await correctSemanticMetric(semantic.metric, text.trim(), {
        question: question ?? "",
        sessionId: sessionId ?? "",
      });
      setSaved(true);
      setEditing(false);
      setText("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "保存失败，请重试");
    } finally {
      setSaving(false);
    }
  };

  const meta = [
    semantic?.unit ? `单位 ${semantic.unit}` : "",
    semantic?.grain ? `粒度 ${semantic.grain}` : "",
    semantic?.period_type ? `期间 ${semantic.period_type}` : "",
  ].filter(Boolean);

  return (
    <div
      className="mb-3 rounded-panel border border-rule bg-paper p-3.5 shadow-[var(--shadow-card)]"
      data-testid="assumption-ledger"
    >
      <div className="mb-2.5 flex items-center gap-2">
        <span className="grid h-6 w-6 place-items-center rounded-control bg-brand-soft text-brand">
          <ShieldCheck className="h-3.5 w-3.5" />
        </span>
        <span className="text-small font-medium text-ink-2">口径与假设</span>
        {semantic && (
          <span className="rounded-full border border-brand-border bg-brand-soft px-2 py-0.5 text-micro font-medium text-brand-hover">
            可纠正
          </span>
        )}
      </div>

      {semantic && (
        <div className="rounded-control border border-rule bg-canvas/50 px-3 py-2.5">
          <div className="flex flex-wrap items-center gap-2">
            <BookOpen className="h-4 w-4 shrink-0 text-brand" />
            <span className="text-small font-semibold text-ink">
              {semantic.display_name}
            </span>
            <code className="rounded bg-paper px-1.5 py-0.5 font-mono text-micro text-ink-3 ring-1 ring-rule">
              {semantic.metric}
            </code>
            {semantic.version && (
              <span className="text-micro text-ink-3">v{semantic.version}</span>
            )}
            {semantic.owner && (
              <span className="text-micro text-ink-3">维护人 {semantic.owner}</span>
            )}
            <button
              type="button"
              onClick={() => {
                setEditing((v) => !v);
                setSaved(false);
              }}
              className="ml-auto inline-flex items-center gap-1 rounded-control px-2 py-1 text-micro font-medium text-ink-3 transition hover:bg-paper hover:text-brand-hover"
            >
              <Pencil className="h-3 w-3" /> 纠正口径
            </button>
          </div>
          {meta.length > 0 && (
            <div className="mt-1.5 flex flex-wrap gap-1.5">
              {meta.map((m) => (
                <span
                  key={m}
                  className="rounded-control bg-paper px-1.5 py-0.5 text-micro text-ink-3 ring-1 ring-rule"
                >
                  {m}
                </span>
              ))}
            </div>
          )}
          {semantic.description && (
            <p className="mt-1.5 text-small leading-relaxed text-ink-3">
              {semantic.description}
            </p>
          )}
          {semantic.resolved_caliber && (
            <p className="mt-1.5 text-micro text-verified">
              已采用你之前澄清过的口径，本次不再重复反问。
            </p>
          )}
        </div>
      )}

      {editing && semantic && (
        <div className="mt-2.5">
          <textarea
            value={text}
            onChange={(e) => setText(e.target.value)}
            rows={2}
            aria-label="口径纠正"
            placeholder="例如：营收不含退款，按自然月统计"
            className="w-full resize-none rounded-control border border-rule bg-paper px-3 py-2 text-small text-ink outline-none transition placeholder:text-ink-3 focus:border-brand focus:ring-2 focus:ring-brand/15"
          />
          <div className="mt-1.5 flex items-center gap-2">
            <button
              type="button"
              onClick={() => void submit()}
              disabled={saving || !text.trim()}
              className="da-brand-btn inline-flex h-8 items-center gap-1.5 px-3 text-small font-medium disabled:opacity-50"
            >
              {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Check className="h-3.5 w-3.5" />}
              保存纠正
            </button>
            <button
              type="button"
              onClick={() => setEditing(false)}
              className="da-btn-ghost h-8"
            >
              取消
            </button>
            {error && <span className="text-micro text-danger">{error}</span>}
          </div>
        </div>
      )}

      {saved && (
        <p className="mt-2 text-micro font-medium text-verified">
          已记录口径纠正，下次解析会优先采用。
        </p>
      )}

      {items.length > 0 && (
        <div className="mt-2.5">
          <div className="mb-1 text-micro font-medium text-ink-3">已假设</div>
          <ul className="space-y-1">
            {items.map((a, i) => (
              <li key={`${i}-${a}`} className="flex items-start gap-1.5 text-small leading-snug text-ink-2">
                <span className="mt-1.5 h-1 w-1 shrink-0 rounded-full bg-ink-3" />
                <span>{a}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
