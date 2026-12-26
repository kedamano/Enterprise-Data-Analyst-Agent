import { useState } from "react";
import { Download, MessageSquare, Share2, ShieldCheck } from "@/components/icons";
import {
  addAnnotation,
  createShareLink,
  exportReportHtml,
  exportReportPptx,
  exportReportXlsx,
  fetchAnnotations,
  saveReportVersion,
  type ReportAnnotation,
} from "@/lib/api";

function downloadBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

export function ShareBar({ sessionId }: { sessionId: string | null }) {
  const [note, setNote] = useState<string | null>(null);
  const [annotations, setAnnotations] = useState<ReportAnnotation[]>([]);
  const [showComments, setShowComments] = useState(false);
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);

  const share = async () => {
    if (!sessionId) return;
    setBusy(true);
    try {
      const res = await createShareLink(sessionId);
      const link = `${location.origin}/ui#conv=${sessionId}&share=${res.share.token}`;
      try {
        await navigator.clipboard?.writeText(link);
        setNote("只读分享链接已复制（72 小时有效）");
      } catch {
        setNote(link);
      }
    } catch (e) {
      setNote(e instanceof Error ? e.message : "创建分享链接失败");
    } finally {
      setBusy(false);
    }
  };

  const toggleComments = async () => {
    if (!sessionId) return;
    const next = !showComments;
    setShowComments(next);
    if (next) {
      try {
        const res = await fetchAnnotations(sessionId);
        setAnnotations(res.annotations);
      } catch (e) {
        setNote(e instanceof Error ? e.message : "加载批注失败");
      }
    }
  };

  const submitComment = async () => {
    if (!sessionId || !comment.trim()) return;
    setBusy(true);
    try {
      const res = await addAnnotation(sessionId, comment.trim());
      setAnnotations((prev) => [...prev, res.annotation]);
      setComment("");
    } catch (e) {
      setNote(e instanceof Error ? e.message : "添加批注失败");
    } finally {
      setBusy(false);
    }
  };

  const fetchReport = async (): Promise<string> => {
    if (!sessionId) return "";
    const res = await fetch(`/api/v1/chat/analyze/export/${encodeURIComponent(sessionId)}?format=report`);
    return res.ok ? await res.text() : "";
  };

  const exportXlsx = async () => {
    if (!sessionId) return;
    setBusy(true);
    try {
      const report = await fetchReport();
      const blob = await exportReportXlsx(report);
      downloadBlob(blob, `analysis-${sessionId}.xlsx`);
      setNote("Excel 已导出");
    } catch (e) {
      setNote(e instanceof Error ? e.message : "导出 Excel 失败");
    } finally {
      setBusy(false);
    }
  };

  const exportPptx = async () => {
    if (!sessionId) return;
    setBusy(true);
    try {
      const report = await fetchReport();
      const lines = report.split("\n").filter((l) => l.trim()).slice(0, 12);
      const blob = await exportReportPptx("分析报告", lines);
      downloadBlob(blob, `analysis-${sessionId}.pptx`);
      setNote("PPT 已导出");
    } catch (e) {
      setNote(e instanceof Error ? e.message : "导出 PPT 失败");
    } finally {
      setBusy(false);
    }
  };

  const exportHtml = async () => {
    if (!sessionId) return;
    setBusy(true);
    try {
      const report = await fetchReport();
      const blob = await exportReportHtml(report, "分析报告", annotations.map((a) => a.text));
      downloadBlob(blob, `analysis-${sessionId}.html`);
      setNote("HTML 已导出");
    } catch (e) {
      setNote(e instanceof Error ? e.message : "导出 HTML 失败");
    } finally {
      setBusy(false);
    }
  };

  const saveVersion = async () => {
    if (!sessionId) return;
    setBusy(true);
    try {
      const report = await fetchReport();
      const res = await saveReportVersion(sessionId, report, "手动保存");
      setNote(`已保存版本 v${res.version.version}`);
    } catch (e) {
      setNote(e instanceof Error ? e.message : "保存版本失败");
    } finally {
      setBusy(false);
    }
  };

  const permission = () => setNote("数据权限：接 #1 Principal 范围（allowed_tables / row_filters）");

  const btn =
    "inline-flex h-7 items-center gap-1 rounded-control px-2 text-small text-ink-3 transition hover:bg-paper hover:text-ink disabled:opacity-50";

  return (
    <div className="relative flex flex-wrap items-center gap-1.5">
      <button onClick={() => void share()} disabled={busy} className={btn} aria-label="分享">
        <Share2 className="h-4 w-4" /> 分享
      </button>
      <button onClick={() => void toggleComments()} className={btn} aria-label="评论">
        <MessageSquare className="h-4 w-4" /> 评论
      </button>
      <button onClick={() => void exportXlsx()} disabled={busy} className={btn} aria-label="导出 Excel">
        <Download className="h-4 w-4" /> Excel
      </button>
      <button onClick={() => void exportPptx()} disabled={busy} className={btn} aria-label="导出 PPT">
        <Download className="h-4 w-4" /> PPT
      </button>
      <button onClick={() => void exportHtml()} disabled={busy} className={btn} aria-label="导出 HTML">
        <Download className="h-4 w-4" /> HTML
      </button>
      <button onClick={() => void saveVersion()} disabled={busy} className={btn} aria-label="保存版本">
        存版本
      </button>
      <button onClick={permission} className={btn} aria-label="权限">
        <ShieldCheck className="h-4 w-4" /> 权限
      </button>
      {note && (
        <span className="ml-1 text-micro text-ink-3" role="status">
          {note}
        </span>
      )}
      {showComments && sessionId && (
        <div className="absolute right-0 top-9 z-20 w-72 rounded-panel border border-rule bg-paper p-3 shadow-lg">
          <p className="text-micro font-semibold text-ink-2">批注</p>
          <ul className="mt-2 max-h-40 space-y-1.5 overflow-y-auto">
            {annotations.length === 0 ? (
              <li className="text-micro text-ink-3">暂无批注</li>
            ) : (
              annotations.map((a) => (
                <li key={a.id} className="rounded-control bg-canvas/60 px-2 py-1.5 text-micro text-ink-2">
                  {a.text}
                </li>
              ))
            )}
          </ul>
          <div className="mt-2 flex gap-1.5">
            <input
              value={comment}
              onChange={(e) => setComment(e.target.value)}
              placeholder="添加批注"
              aria-label="批注内容"
              className="h-8 flex-1 rounded-control border border-rule bg-paper px-2 text-micro outline-none focus:border-brand"
            />
            <button
              type="button"
              onClick={() => void submitComment()}
              disabled={busy || !comment.trim()}
              className="da-brand-btn h-8 px-2.5 text-micro font-medium disabled:opacity-50"
            >
              发送
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
