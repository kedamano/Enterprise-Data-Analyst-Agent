import { useCallback, useEffect, useState } from "react";
import { AlertCircle, Clock, Download, RefreshCw, ShieldCheck } from "@/components/icons";
import {
  exportRearview,
  fetchFootprints,
  fetchRearviewStats,
  freezeRearview,
  type Footprint,
  type RearviewStats,
} from "@/lib/api";

const MARK_STYLE: Record<string, string> = {
  "✓": "border-verified/30 bg-verified-soft text-verified",
  "!": "border-danger/30 bg-danger-soft text-danger",
  "?": "border-attention/30 bg-attention-soft text-attention",
};

export function RearviewView() {
  const [stats, setStats] = useState<RearviewStats | null>(null);
  const [footprints, setFootprints] = useState<Footprint[]>([]);
  const [mark, setMark] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [snapshot, setSnapshot] = useState<string>("");

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [s, f] = await Promise.all([
        fetchRearviewStats(),
        fetchFootprints({ limit: 100, mark: mark || undefined }),
      ]);
      setStats(s);
      setFootprints(f.footprints);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载运行足迹失败");
    } finally {
      setLoading(false);
    }
  }, [mark]);

  useEffect(() => {
    void load();
  }, [load]);

  const freeze = async () => {
    try {
      const res = await freezeRearview();
      setSnapshot(res.content || "（空账本）");
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "冻结快照失败");
    }
  };

  const exportPublic = async () => {
    try {
      const res = await exportRearview();
      setSnapshot(JSON.stringify(res.rows, null, 2));
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "导出失败");
    }
  };

  return (
    <div className="flex h-full min-h-0 flex-col bg-paper">
      <div className="da-page-header">
        <span className="grid h-8 w-8 shrink-0 place-items-center rounded-control bg-brand-soft text-brand">
          <ShieldCheck className="h-4 w-4" />
        </span>
        <h1>运行足迹</h1>
        <span className="hidden text-small text-ink-3 sm:inline">
          Rearview 账本：封闭词表 + 诚实回执，只导出公开列
        </span>
        <div className="ml-auto flex items-center gap-2">
          <button
            type="button"
            onClick={() => void load()}
            className="grid h-9 w-9 place-items-center rounded-control border border-rule bg-paper text-ink-3 transition hover:border-brand-border hover:bg-brand-soft hover:text-brand-hover"
            title="刷新"
            aria-label="刷新运行足迹"
          >
            <RefreshCw className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} />
          </button>
          <button
            type="button"
            onClick={() => void freeze()}
            className="da-brand-btn inline-flex h-9 items-center gap-1.5 px-3.5 text-small font-medium"
          >
            <Download className="h-4 w-4" /> 冻结快照
          </button>
          <button
            type="button"
            onClick={() => void exportPublic()}
            className="da-btn-secondary inline-flex h-9 items-center gap-1.5 px-3.5 text-small"
          >
            导出公开列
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

          <div className="mb-4 grid gap-3 sm:grid-cols-4">
            {[
              { label: "总足迹", value: stats?.total ?? 0, cls: "text-ink" },
              { label: "✓ 完成回执", value: stats?.by_mark?.["✓"] ?? 0, cls: "text-verified" },
              { label: "! 明确失败", value: stats?.by_mark?.["!"] ?? 0, cls: "text-danger" },
              { label: "? 无可靠回执", value: stats?.by_mark?.["?"] ?? 0, cls: "text-attention" },
            ].map((item) => (
              <div key={item.label} className="rounded-panel border border-rule bg-paper p-4 shadow-[var(--shadow-card)]">
                <p className="text-micro text-ink-3">{item.label}</p>
                <p className={`mt-1 text-title font-semibold tabular-nums ${item.cls}`}>{item.value}</p>
              </div>
            ))}
          </div>

          <div className="mb-3 flex flex-wrap items-center gap-2">
            <span className="text-small text-ink-2">筛选：</span>
            {[
              { key: "", label: "全部" },
              { key: "✓", label: "✓ 完成" },
              { key: "!", label: "! 失败" },
              { key: "?", label: "? 未知" },
            ].map((item) => (
              <button
                key={item.key}
                type="button"
                onClick={() => setMark(item.key)}
                className={`h-8 rounded-control border px-3 text-micro font-medium transition ${
                  mark === item.key
                    ? "border-brand-border bg-brand-soft text-brand-hover"
                    : "border-rule bg-paper text-ink-2 hover:border-brand-border"
                }`}
              >
                {item.label}
              </button>
            ))}
          </div>

          <div className="rounded-panel border border-rule bg-paper shadow-[var(--shadow-card)]">
            <div className="flex items-center gap-2 border-b border-rule px-4 py-3">
              <Clock className="h-4 w-4 text-ink-3" />
              <h2 className="text-small font-semibold text-ink">最近足迹</h2>
              <span className="ml-auto text-micro text-ink-3">{footprints.length} 条</span>
            </div>
            {footprints.length === 0 ? (
              <p className="px-4 py-10 text-center text-small text-ink-3">
                暂无足迹。运行分析任务板、审查、协作或插件后会自动记录。
              </p>
            ) : (
              <ul className="divide-y divide-rule">
                {footprints.map((fp) => (
                  <li key={fp.id} className="flex flex-wrap items-center gap-2 px-4 py-2.5 text-small">
                    <span className="font-mono text-micro text-ink-3">{fp.at}</span>
                    <span className={`inline-flex h-6 w-6 items-center justify-center rounded-full border text-micro font-semibold ${MARK_STYLE[fp.mark] ?? MARK_STYLE["?"]}`}>
                      {fp.mark}
                    </span>
                    <span className="font-mono text-micro text-ink-2">{fp.chain.join(" › ")}</span>
                    {fp.kind && (
                      <span className="ml-auto rounded-full border border-rule bg-canvas px-2 py-0.5 text-micro text-ink-3">
                        {fp.kind}
                      </span>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </div>

          {snapshot && (
            <div className="mt-4 rounded-panel border border-rule bg-canvas/40 p-4">
              <div className="mb-2 flex items-center justify-between">
                <h2 className="text-small font-semibold text-ink">公开列快照</h2>
                <button
                  type="button"
                  onClick={() => setSnapshot("")}
                  className="text-micro text-ink-3 hover:text-ink"
                >
                  关闭
                </button>
              </div>
              <pre className="max-h-72 overflow-auto whitespace-pre-wrap font-mono text-micro leading-relaxed text-ink-2">
                {snapshot}
              </pre>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
