// 与后端 SSE 流式接口对接的客户端与类型定义

import { AuthError, authHeaders, maybeAuthError } from "@/lib/auth";

export interface StepInfo {
  step_id?: string;
  tool?: string;
  status?: string;
  execution_time_ms?: number;
  attempts?: number;
  error?: string | null;
  error_class?: string | null;
  artifacts?: number;
  digest?: string;
}

export interface ExecutionPlan {
  task_type: string;
  deliverable: string[];
  requires_data?: boolean;
  requires_sql?: boolean;
  requires_python?: boolean;
  requires_report?: boolean;
  workflow: string[];
}

export interface WorkflowProgress {
  done: number;
  total: number;
}

export interface Clarification {
  questions: string[];
  assumptions?: string[];
  objective?: string | null;
}

/** P0-1：语义口径解析结果（后端 semantic_constraint 原样透出）。 */
export interface SemanticResolution {
  metric: string;
  display_name: string;
  description?: string;
  sql_template?: string;
  parameters?: { name: string; type?: string; required?: boolean; default?: string | null; allow_from?: string }[];
  allowed_dimensions?: string[];
  synonyms?: string[];
  grain?: string;
  unit?: string;
  period_type?: string;
  owner?: string;
  version?: string;
  updated_at?: string;
  matched_score?: number;
  matched_terms?: string[];
  unmatched_terms?: string[];
  needs_clarification?: boolean;
  clarification_questions?: string[];
  resolved_caliber?: Record<string, unknown> | null;
}

/** P0-3：结构化分析计划（可编辑后通过 plan_override 重跑）。 */
export interface AnalysisPlanStep {
  id: string;
  objective: string;
  action: string;
  tool: string;
  dependencies?: string[];
  expected_output?: string;
  success_criteria?: string;
  input?: Record<string, unknown> | null;
}

export interface AnalysisPlan {
  goal?: string;
  steps: AnalysisPlanStep[];
  stopping_criteria?: string[];
  risk_points?: string[];
}

/** E3/02：增量轮信息（后端 FINISH 帧下发；全链轮为 null）。 */
export interface IterationInfo {
  /** date_change | granularity | drilldown | filter | generic */
  kind: string;
  stages?: string[];
  skips?: string[];
  attempts?: number;
  guard?: Record<string, unknown> | null;
}

/** E4/04 + E5：质量门禁违规项（severity=BLOCK 表示结论必然错）。 */
export interface QualityIssue {
  code: string;
  /** ANNOTATE（披露）| REPLAN（可补查）| BLOCK（结论必然错） */
  severity: string;
  detail: string;
  metric?: string | null;
  fixable?: boolean;
}

/**
 * D51：指标卡。**后端已归一为 {name, value, comparison}**——
 * 前端不再自己判 name/text/metric 优先级（那等于把口径分叉成两份，
 * 前端这一份永远没人测）。两种原始形态的处理见 app/.../metric_cards.py。
 */
export interface MetricCard {
  name: string;
  value?: string;
  comparison?: string;
}

/** D51：导出预览清单（与真实 zip **同源**构造，故预览不会骗人）。 */
export interface ExportManifestFile {
  name: string;
  bytes: number;
  /** report | sql | trace | data | chart | readme | watermark | other */
  kind: string;
  note?: string;
}

export interface ExportManifest {
  session_id: string;
  /** 与该包的实际脱敏状态一致（前端据此拼下载链接，避免"看了 A 下到 B"）。 */
  masked: boolean;
  total_bytes: number;
  files: ExportManifestFile[];
}

export interface TodoItem {
  content: string;
  status: "pending" | "in_progress" | "completed" | string;
}

export interface ContextCompactionInfo {
  compacted?: boolean;
  omitted?: number;
  kept?: number;
  total_results?: number;
  chars?: number;
  budget_chars?: number;
  archived_keys?: string[];
}

export interface AgentEvent {
  status: string;
  message: string;
  /** CLARIFY/01：需要用户回答的问题（status=CLARIFY 时非空） */
  clarification?: Clarification | null;
  objective?: string | null;
  /** P0-1：语义口径解析结果（命中指标/模板/治理元数据） */
  semantic?: SemanticResolution | null;
  /** P0-3：假设账本（已假设 / 待确认） */
  assumptions?: string[] | null;
  /** P0-3：结构化分析计划（可编辑后通过 plan_override 重跑） */
  plan?: AnalysisPlan | null;
  intent?: ExecutionPlan | null;
  mode?: string | null;
  /** E3/02：本轮是否为增量执行（下钻/改期/换粒度/筛选） */
  iteration?: IterationInfo | null;
  /** E4/04 + E5：本轮触发的质量门禁项 */
  quality_issues?: QualityIssue[] | null;
  /** DEGRADE/01：本轮是否发生 LLM 降级（mock 兜底） */
  degraded?: boolean | null;
  workflow_progress?: WorkflowProgress | null;
  tool?: string | null;
  last_result_ok?: boolean | null;
  step?: StepInfo | null;
  report?: string | null;
  /** D51：指标卡（仅 FINISH 帧下发；无指标为 []，中途帧为 null） */
  metrics?: MetricCard[] | null;
  /** HARNESS/02：循环任务清单（update_todo 维护） */
  todos?: TodoItem[] | null;
  /** HARNESS/02：上下文压缩诊断（旧/大工具结果被压缩时出现） */
  context_compaction?: ContextCompactionInfo | null;
}

/** E3/02：增量类型的用户可读文案（新增一类时只改这里）。 */
export function iterationLabel(kind: string | null | undefined): string {
  return (
    {
      date_change: "改期",
      granularity: "换粒度",
      drilldown: "下钻",
      filter: "筛选",
      generic: "增量",
    }[kind ?? ""] ?? "增量"
  );
}

export type StreamHandler = (ev: AgentEvent) => void;

/**
 * 流被中途掐断（后端仍在跑、但前端收不到帧了）时抛出。
 *
 * 与用户主动停止（AbortError）、后端真失败（ERROR/FAILED 帧）区分开：
 * 连接中断不代表任务失败，UI 应引导「查看进度/重试」而非显示「已停止」。
 */
export class ConnectionLostError extends Error {
  constructor(message = "连接中断") {
    super(message);
    this.name = "ConnectionLostError";
  }
}

const STAGE_ORDER = [
  "INIT",
  "UNDERSTAND",
  "PLAN",
  "EXECUTE",
  "ANALYZE",
  "REFLECT",
  "REPLAN",
  "REPORT",
  "CLARIFY",
  "FINISH",
];

export function stageLabel(status: string): string {
  return (
    {
      UPLOADING: "解析上传的附件",
      INIT: "初始化",
      UNDERSTAND: "解析业务意图",
      PLAN: "制定分析计划",
      EXECUTE: "执行工具获取数据",
      ANALYZE: "分析证据",
      REFLECT: "质检与反思",
      REPLAN: "证据不足，重新规划",
      REPORT: "生成业务报告",
      CLARIFY: "需要澄清",
      FINISH: "完成",
      ERROR: "出错",
      FAILED: "失败",
    }[status] ?? status
  );
}

export function isTerminal(status: string): boolean {
  // CLARIFY 也是终止态：本轮结束等用户回答。漏掉它界面会永久转圈（无后续事件）。
  return (
    status === "FINISH" ||
    status === "ERROR" ||
    status === "FAILED" ||
    status === "CLARIFY"
  );
}

export async function streamAnalyze(
  query: string,
  sessionId: string | null,
  history: { role: string; content: string }[],
  onEvent: StreamHandler,
  signal?: AbortSignal,
  skillIds?: string[],
  planOverride?: AnalysisPlan | null,
): Promise<void> {
  const res = await fetch("/api/v1/chat/analyze/stream", {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: JSON.stringify({
      query,
      session_id: sessionId,
      stream: true,
      history: history.slice(-12),
      // Skills：本次对话勾选的技能 id，仅这些技能注入本轮提示词
      skill_ids: skillIds ?? [],
      // P0-3：用户编辑后的计划直接生效（跳过 planner 首次规划）
      ...(planOverride ? { plan_override: planOverride } : {}),
    }),
    signal,
  });
  if (!res.ok || !res.body) {
    const authErr = maybeAuthError(res, `后端返回 HTTP ${res.status}`);
    if (authErr) throw authErr;
    throw new Error(`后端返回 HTTP ${res.status}`);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  // 追踪是否收到过终止态事件帧。流正常关闭（done=true）但从未收到终止态，
  // 说明连接被中途掐断而非任务跑完——不能静默 return 让 UI 卡在「执行中」。
  let sawTerminal = false;
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    const parts = buf.split("\n\n");
    buf = parts.pop() ?? "";
    for (const part of parts) {
      const line = part.trim();
      // SSE comment / 重连提示行（: keepalive 等）——心跳帧，解析天然忽略。
      if (!line.startsWith("data:")) continue;
      const payload = line.slice(5).trim();
      if (!payload || payload === "[DONE]") continue;
      try {
        const ev = JSON.parse(payload) as AgentEvent;
        if (isTerminal(ev.status)) sawTerminal = true;
        onEvent(ev);
      } catch {
        /* 忽略无法解析的帧 */
      }
    }
  }
  if (!sawTerminal) {
    throw new ConnectionLostError();
  }
}

export { STAGE_ORDER };

// ---------------------------------------------------------------- D51 导出预览

/**
 * 拉取导出预览清单（`GET /analyze/export/{sid}/manifest`）。
 *
 * `masked` 传 `undefined` → **不传参**，由后端按 DLP 策略定缺省（与「导出」按钮
 * 走的是同一条缺省逻辑）。响应里的 `masked` 是**实际生效值**，下载链接据此拼接，
 * 保证"预览的是哪一份，下到的就是哪一份"。
 *
 * 预览**不需要两步授权**：它只暴露文件名与字节数，不暴露任何值。
 */
export async function fetchManifest(
  sessionId: string,
  masked?: boolean,
  signal?: AbortSignal,
): Promise<ExportManifest> {
  const qs = masked === undefined ? "" : `?masked=${masked ? 1 : 0}`;
  const res = await fetch(`/api/v1/chat/analyze/export/${sessionId}/manifest${qs}`, {
    headers: { ...authHeaders() },
    signal,
  });
  if (!res.ok) {
    const authErr = maybeAuthError(res, `导出预览失败 HTTP ${res.status}`);
    if (authErr) throw authErr;
    throw new Error(`导出预览失败 HTTP ${res.status}`);
  }
  return (await res.json()) as ExportManifest;
}

// ---------------------------------------------------------------- 附件上传

export interface UploadedAttachment {
  name: string;
  kind: string;
  rows?: number | null;
  columns?: string[] | null;
  sample?: Record<string, unknown>[] | null;
  excerpt?: string | null;
  bytes?: number;
}

export interface UploadResult {
  ok: boolean;
  session_id: string;
  attachment: UploadedAttachment;
  hint?: string | null;
}

/**
 * 把单个文件 POST 到后端 /attachments/upload，绑定到 session。
 * 后端会按类型解析（表格 → 列名/行数/样例；文本 → 摘录），
 * 之后 /chat/analyze 会自动带上这些信息作为上下文。
 */
export async function uploadAttachment(
  file: File,
  sessionId: string,
  signal?: AbortSignal,
): Promise<UploadResult> {
  const fd = new FormData();
  fd.append("file", file, file.name);
  fd.append("session_id", sessionId);
  const res = await fetch("/api/v1/attachments/upload", {
    method: "POST",
    body: fd,
    headers: { ...authHeaders() },
    signal,
  });
  if (!res.ok) {
    const authErr = maybeAuthError(res, `上传失败 HTTP ${res.status}`);
    if (authErr) throw authErr;
    let detail = `上传失败 HTTP ${res.status}`;
    try {
      const j = (await res.json()) as { detail?: string };
      if (j?.detail) detail = j.detail;
    } catch {
      /* 保持默认文案 */
    }
    throw new Error(detail);
  }
  return (await res.json()) as UploadResult;
}

/** 上传多个文件，返回每个的结果 + 各自的错误（不因单个失败中断整批）。 */
export async function uploadAttachments(
  files: File[],
  sessionId: string,
  signal?: AbortSignal,
): Promise<{ ok: UploadResult[]; failed: { name: string; reason: string }[] }> {
  const ok: UploadResult[] = [];
  const failed: { name: string; reason: string }[] = [];
  for (const f of files) {
    try {
      ok.push(await uploadAttachment(f, sessionId, signal));
    } catch (e) {
      failed.push({ name: f.name, reason: e instanceof Error ? e.message : "未知错误" });
    }
  }
  return { ok, failed };
}

// ---------------------------------------------------------------- Budget（用量预算）

export interface BudgetUsage {
  session_ratio: number;
  user_daily_ratio: number;
  tenant_monthly_ratio: number;
  user_daily_used?: number;
  user_daily_limit?: number;
  tenant_monthly_used?: number;
  tenant_monthly_limit?: number;
  overrun_policy?: string;
}

export interface BudgetConfig {
  enabled: boolean;
  per_session_tokens: number;
  per_user_daily_tokens: number;
  per_tenant_monthly_tokens: number;
  overrun_policy: string;
}

/** GET /api/v1/budget/usage —— 当前用户的日/月用量。 */
export async function fetchBudgetUsage(signal?: AbortSignal): Promise<BudgetUsage> {
  const res = await fetch("/api/v1/budget/usage", {
    headers: { ...authHeaders() },
    signal,
  });
  if (!res.ok) {
    const authErr = maybeAuthError(res, `获取用量失败 HTTP ${res.status}`);
    if (authErr) throw authErr;
    throw new Error(`获取用量失败 HTTP ${res.status}`);
  }
  return (await res.json()) as BudgetUsage;
}

/** GET /api/v1/budget/config —— 服务端预算上限。 */
export async function fetchBudgetConfig(signal?: AbortSignal): Promise<BudgetConfig> {
  const res = await fetch("/api/v1/budget/config", {
    headers: { ...authHeaders() },
    signal,
  });
  if (!res.ok) {
    const authErr = maybeAuthError(res, `获取预算配置失败 HTTP ${res.status}`);
    if (authErr) throw authErr;
    throw new Error(`获取预算配置失败 HTTP ${res.status}`);
  }
  return (await res.json()) as BudgetConfig;
}

export { AuthError };

// ---------------------------------------------------------------- 文件库 / 数据源

/** GET /attachments/list 的响应（按 session 分桶）。 */
export interface AttachmentListPayload {
  session_id: string;
  attachments: UploadedAttachment[];
}

/** 拉取某个会话（或默认桶）已上传/已解析的文件清单。 */
export async function fetchAttachments(
  sessionId: string | null,
  signal?: AbortSignal,
): Promise<AttachmentListPayload> {
  const qs = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : "";
  const res = await fetch(`/api/v1/attachments/list${qs}`, {
    headers: { ...authHeaders() },
    signal,
  });
  if (!res.ok) {
    const authErr = maybeAuthError(res, `获取文件列表失败 HTTP ${res.status}`);
    if (authErr) throw authErr;
    throw new Error(`获取文件列表失败 HTTP ${res.status}`);
  }
  return (await res.json()) as AttachmentListPayload;
}

/** GET /health 的子集：数据源页只关心这几个字段。 */
export interface HealthInfo {
  status: string;
  data_source: string;
  data_sources?: string[];
  llm_mode?: string;
  mock_llm?: boolean;
  llm_degraded?: boolean;
  knowledge_enabled?: boolean;
}

/** 拉取服务健康信息（数据源弹窗用）。 */
export async function fetchHealth(signal?: AbortSignal): Promise<HealthInfo> {
  const res = await fetch("/api/v1/health", { signal });
  if (!res.ok) throw new Error(`获取数据源信息失败 HTTP ${res.status}`);
  return (await res.json()) as HealthInfo;
}

// ---------------------------------------------------------------- 数据源（数据库连接配置）

export interface DataSourceConn {
  name: string;
  dialect: string;
  url: string; // 已脱敏
  readonly: boolean;
  /** env（服务端配置）| local（页面「新建连接」落盘，可删除） */
  origin?: "env" | "local";
}

export interface DataSourceListResponse {
  sources: DataSourceConn[];
}

/** 「新建连接」表单字段（Navicat 式）。dialect=sqlite 用 path，其余用 host 系列。 */
export interface DataSourceForm {
  name?: string;
  dialect: "sqlite" | "mysql" | "postgresql";
  host?: string;
  port?: number;
  database?: string;
  username?: string;
  password?: string;
  path?: string;
}

/** POST /api/v1/datasources/test —— 只探活，不落盘。 */
export async function testDataSource(
  form: DataSourceForm,
): Promise<{ ok: boolean; message?: string; error?: string }> {
  const res = await fetch("/api/v1/datasources/test", {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: JSON.stringify(form),
  });
  if (!res.ok) {
    const detail = await res.json().catch(() => null);
    return { ok: false, error: detail?.detail || `测试连接失败 HTTP ${res.status}` };
  }
  return (await res.json()) as { ok: boolean; message?: string; error?: string };
}

/** POST /api/v1/datasources —— 探活通过才落盘；返回脱敏连接。 */
export async function createDataSource(form: DataSourceForm): Promise<DataSourceConn> {
  const res = await fetch("/api/v1/datasources", {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: JSON.stringify(form),
  });
  if (!res.ok) {
    const detail = await res.json().catch(() => null);
    throw new Error(detail?.detail || `新建连接失败 HTTP ${res.status}`);
  }
  return (await res.json()) as DataSourceConn;
}

/** DELETE /api/v1/datasources/{name} —— 仅页面新建（local）的连接可删。 */
export async function deleteDataSource(
  name: string,
): Promise<{ ok: boolean; name: string }> {
  const res = await fetch(`/api/v1/datasources/${encodeURIComponent(name)}`, {
    method: "DELETE",
    headers: { ...authHeaders() },
  });
  if (!res.ok) {
    const detail = await res.json().catch(() => null);
    throw new Error(detail?.detail || `删除连接失败 HTTP ${res.status}`);
  }
  return (await res.json()) as { ok: boolean; name: string };
}

/** GET /api/v1/datasources —— 已配置的数据库连接清单（与「文件库」是两类资产）。 */
export async function fetchDataSources(
  signal?: AbortSignal,
): Promise<DataSourceListResponse> {
  const res = await fetch("/api/v1/datasources", { signal });
  if (!res.ok) throw new Error(`获取数据源失败 HTTP ${res.status}`);
  return (await res.json()) as DataSourceListResponse;
}

// ---------------------------------------------------------------- 知识库（RAG 管理）

export interface KBSource {
  source: string;
  chunks: number;
}

export interface KBStatus {
  enabled: boolean;
  backend: string; // sqlite | milvus
  total_chunks: number;
  sources: number;
}

export interface KBListResponse {
  status: KBStatus;
  documents: KBSource[];
}

export interface KBHit {
  source: string;
  text: string;
  score: number;
}

/** GET /api/v1/documents —— 知识库来源清单 + 整体状态。 */
export async function fetchDocuments(signal?: AbortSignal): Promise<KBListResponse> {
  const res = await fetch("/api/v1/documents", { signal });
  if (!res.ok) throw new Error(`获取知识库失败 HTTP ${res.status}`);
  return (await res.json()) as KBListResponse;
}

/** POST /api/v1/documents/upload —— 浏览器上传文件或粘贴文本入库。 */
export async function uploadDocument(
  payload: { file?: File; text?: string; source?: string },
  signal?: AbortSignal,
): Promise<{ chunks: number; source: string }> {
  const fd = new FormData();
  if (payload.file) fd.append("file", payload.file, payload.file.name);
  if (payload.text) fd.append("text", payload.text);
  if (payload.source) fd.append("source", payload.source);
  const res = await fetch("/api/v1/documents/upload", {
    method: "POST",
    body: fd,
    headers: { ...authHeaders() },
    signal,
  });
  if (!res.ok) {
    const authErr = maybeAuthError(res, `入库失败 HTTP ${res.status}`);
    if (authErr) throw authErr;
    let detail = `入库失败 HTTP ${res.status}`;
    try {
      const j = (await res.json()) as { detail?: string };
      if (j?.detail) detail = j.detail;
    } catch {
      /* keep */
    }
    throw new Error(detail);
  }
  return (await res.json()) as { chunks: number; source: string };
}

/** GET /api/v1/documents/search —— 检索预览。 */
export async function searchDocuments(
  q: string,
  topK = 5,
  signal?: AbortSignal,
): Promise<{ query: string; hits: KBHit[] }> {
  const qs = `?q=${encodeURIComponent(q)}&top_k=${topK}`;
  const res = await fetch(`/api/v1/documents/search${qs}`, { signal });
  if (!res.ok) throw new Error(`检索失败 HTTP ${res.status}`);
  return (await res.json()) as { query: string; hits: KBHit[] };
}

/** DELETE /api/v1/documents?source= —— 删除某个来源。 */
export async function deleteDocument(
  source: string,
  signal?: AbortSignal,
): Promise<{ source: string; deleted: number }> {
  const res = await fetch(
    `/api/v1/documents?source=${encodeURIComponent(source)}`,
    { method: "DELETE", headers: { ...authHeaders() }, signal },
  );
  if (!res.ok) throw new Error(`删除失败 HTTP ${res.status}`);
  return (await res.json()) as { source: string; deleted: number };
}

// ---------------------------------------------------------------- 多知识库（“我的知识库”）
//
// 与上面的 /documents 扁平接口的区别：这里以「知识库」为资产单位——一个库
// 有名字/类型/可见性，内部装若干文档，可单独检索、改名、删除。

export interface KbBase {
  id: string;
  name: string;
  description: string;
  /** general（通用知识库） | website（网站知识库） */
  kb_type: string;
  /** private | public */
  visibility: string;
  owner: string;
  created_at: string;
  updated_at: string;
  documents: number;
  chunks: number;
}

export interface KbBaseListResponse {
  bases: KbBase[];
  backend: string;
  total_chunks: number;
}

export interface KbDocument {
  id: string;
  kb_id: string;
  name: string;
  source: string;
  /** file | text | website */
  doc_type: string;
  mime: string;
  bytes: number;
  chunks: number;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface KbIngestResponse {
  ok: boolean;
  document: KbDocument;
  hint?: string | null;
}

export interface KbPreviewResponse {
  kb_id: string;
  doc_id: string;
  name: string;
  doc_type: string;
  source: string;
  previewable: boolean;
  truncated: boolean;
  text: string | null;
  chars: number;
  chunks: number;
  reason: string | null;
  /** 渲染模式：text | markdown | table | code | unsupported */
  render?: string;
}

/** 统一的请求包装：把后端 400 的 `detail` 抬成 Error message，便于直接展示。 */
async function requestJson<T>(input: string, init?: RequestInit): Promise<T> {
  const res = await fetch(input, {
    ...init,
    headers: { ...(init?.body instanceof FormData ? {} : { "Content-Type": "application/json" }), ...authHeaders(), ...(init?.headers ?? {}) },
  });
  if (!res.ok) {
    const authErr = maybeAuthError(res, `请求失败 HTTP ${res.status}`);
    if (authErr) throw authErr;
    let detail = `请求失败 HTTP ${res.status}`;
    try {
      const j = (await res.json()) as { detail?: string };
      if (j?.detail) detail = j.detail;
    } catch {
      /* 保留默认信息 */
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export function fetchKbBases(signal?: AbortSignal): Promise<KbBaseListResponse> {
  return requestJson<KbBaseListResponse>("/api/v1/knowledge-bases", { signal });
}

export function createKbBase(req: {
  name: string;
  description?: string;
  kb_type?: string;
  visibility?: string;
}): Promise<KbBase> {
  return requestJson<KbBase>("/api/v1/knowledge-bases", {
    method: "POST",
    body: JSON.stringify(req),
  });
}

export function updateKbBase(
  kbId: string,
  req: { name?: string; description?: string; kb_type?: string; visibility?: string },
): Promise<KbBase> {
  return requestJson<KbBase>(`/api/v1/knowledge-bases/${kbId}`, {
    method: "PATCH",
    body: JSON.stringify(req),
  });
}

export function deleteKbBase(kbId: string): Promise<{ ok: boolean; deleted_chunks: number }> {
  return requestJson(`/api/v1/knowledge-bases/${kbId}`, { method: "DELETE" });
}

export function fetchKbDocuments(
  kbId: string,
  signal?: AbortSignal,
): Promise<{ kb_id: string; documents: KbDocument[] }> {
  return requestJson(`/api/v1/knowledge-bases/${kbId}/documents`, { signal });
}

export function uploadKbDocument(kbId: string, file: File): Promise<KbIngestResponse> {
  const fd = new FormData();
  fd.append("file", file, file.name);
  return requestJson<KbIngestResponse>(
    `/api/v1/knowledge-bases/${kbId}/documents/upload`,
    { method: "POST", body: fd },
  );
}

export function addKbText(
  kbId: string,
  text: string,
  name: string,
): Promise<KbIngestResponse> {
  return requestJson<KbIngestResponse>(
    `/api/v1/knowledge-bases/${kbId}/documents/text`,
    { method: "POST", body: JSON.stringify({ text, name }) },
  );
}

export function addKbWebsite(
  kbId: string,
  url: string,
  title?: string,
): Promise<KbIngestResponse> {
  return requestJson<KbIngestResponse>(
    `/api/v1/knowledge-bases/${kbId}/documents/website`,
    { method: "POST", body: JSON.stringify({ url, title }) },
  );
}

export function deleteKbDocument(
  kbId: string,
  docId: string,
): Promise<{ source: string; deleted: number }> {
  return requestJson(`/api/v1/knowledge-bases/${kbId}/documents/${docId}`, {
    method: "DELETE",
  });
}

export function searchKb(
  kbId: string,
  q: string,
  topK = 5,
  signal?: AbortSignal,
): Promise<{ query: string; hits: KBHit[] }> {
  const qs = `?q=${encodeURIComponent(q)}&top_k=${topK}`;
  return requestJson(`/api/v1/knowledge-bases/${kbId}/search${qs}`, { signal });
}

/** 拉取知识库文档的预览全文（按分块拼回，截断到 ~50KB）。 */
export function previewKbDocument(
  kbId: string,
  docId: string,
  signal?: AbortSignal,
): Promise<KbPreviewResponse> {
  return requestJson<KbPreviewResponse>(
    `/api/v1/knowledge-bases/${kbId}/documents/${docId}/preview`, { signal },
  );
}

// ---------------------------------------------------------------- 文件库（企业文件管理）

export interface FsPreviewResponse {
  id: string;
  name: string;
  mime: string;
  previewable: boolean;
  truncated: boolean;
  text: string | null;
  chars: number;
  encoding: string | null;
  reason: string | null;
  /** 渲染模式：text | code | markdown | table | image | pdf | unsupported */
  render?: string;
}

export interface FsNode {
  id: string;
  parent_id: string;
  name: string;
  is_dir: boolean;
  bytes: number;
  mime: string;
  size_label: string;
  created_at: string;
  updated_at: string;
  /** 搜索结果携带完整路径，如 /数据集/2024/orders.csv */
  path?: string | null;
}

export interface FsTreeResponse {
  nodes: FsNode[];
  stats: { folders?: number; files?: number; bytes?: number };
}

export interface FsListResponse {
  parent_id: string;
  breadcrumb: FsNode[];
  nodes: FsNode[];
}

export function fetchFsTree(signal?: AbortSignal): Promise<FsTreeResponse> {
  return requestJson<FsTreeResponse>("/api/v1/files/tree", { signal });
}

export function fetchFsList(
  parentId = "",
  signal?: AbortSignal,
): Promise<FsListResponse> {
  const qs = parentId ? `?parent_id=${encodeURIComponent(parentId)}` : "";
  return requestJson<FsListResponse>(`/api/v1/files/list${qs}`, { signal });
}

export function searchFs(q: string, signal?: AbortSignal): Promise<{ query: string; results: FsNode[] }> {
  return requestJson(`/api/v1/files/search?q=${encodeURIComponent(q)}`, { signal });
}

export function createFsFolder(parentId: string, name: string): Promise<FsNode> {
  return requestJson<FsNode>("/api/v1/files/folder", {
    method: "POST",
    body: JSON.stringify({ parent_id: parentId, name }),
  });
}

export function uploadFsFile(parentId: string, file: File): Promise<FsNode> {
  const fd = new FormData();
  fd.append("parent_id", parentId);
  fd.append("file", file, file.name);
  return requestJson<FsNode>("/api/v1/files/upload", { method: "POST", body: fd });
}

export function renameFsNode(nodeId: string, name: string): Promise<FsNode> {
  return requestJson<FsNode>(`/api/v1/files/node/${nodeId}`, {
    method: "PATCH",
    body: JSON.stringify({ name }),
  });
}

export function deleteFsNode(nodeId: string): Promise<{ ok: boolean; deleted: number }> {
  return requestJson(`/api/v1/files/node/${nodeId}`, { method: "DELETE" });
}

/** 下载直链（浏览器原生下载，不走 fetch，避免大文件占用内存）。 */
export function fsDownloadUrl(nodeId: string): string {
  return `/api/v1/files/download/${nodeId}`;
}

/** 内嵌预览直链（返回原始字节 + inline Content-Disposition，img/pdf/iframe 可直接渲染）。 */
export function fsRawUrl(nodeId: string): string {
  return `/api/v1/files/raw/${nodeId}`;
}

/** 拉取文件预览内容（文本类文件返回全文，非文本返回 previewable=false）。 */
export async function previewFsFile(
  nodeId: string,
  signal?: AbortSignal,
): Promise<FsPreviewResponse> {
  return requestJson<FsPreviewResponse>(`/api/v1/files/preview/${nodeId}`, { signal });
}

// ---------------------------------------------------------------- 技能（Skills）

export interface Skill {
  id: string;
  name: string;
  description: string;
  enabled: boolean;
  /** manual（界面新建）| imported（zip 导入） */
  origin: string;
  created_at: string;
  updated_at: string;
  /** 正文字数（列表页展示用，不必拉全文） */
  chars: number;
  path: string;
  version?: string;
  allowed_tools?: string | string[];
  /** 仅详情接口返回 */
  body?: string;
}

export interface SkillListResponse {
  skills: Skill[];
  total: number;
}

export interface SkillForm {
  name: string;
  description?: string;
  body?: string;
  enabled?: boolean;
}

export function fetchSkills(signal?: AbortSignal): Promise<SkillListResponse> {
  return requestJson<SkillListResponse>("/api/v1/skills", { signal });
}

export function fetchSkill(id: string, signal?: AbortSignal): Promise<Skill> {
  return requestJson<Skill>(`/api/v1/skills/${encodeURIComponent(id)}`, { signal });
}

export function createSkill(form: SkillForm): Promise<Skill> {
  return requestJson<Skill>("/api/v1/skills", {
    method: "POST",
    body: JSON.stringify(form),
  });
}

export function updateSkill(
  id: string,
  patch: Partial<SkillForm>,
): Promise<Skill> {
  return requestJson<Skill>(`/api/v1/skills/${encodeURIComponent(id)}`, {
    method: "PUT",
    body: JSON.stringify(patch),
  });
}

export function deleteSkill(id: string): Promise<{ ok: boolean; id: string }> {
  return requestJson(`/api/v1/skills/${encodeURIComponent(id)}`, { method: "DELETE" });
}

export function setSkillEnabled(id: string, enabled: boolean): Promise<Skill> {
  return requestJson<Skill>(`/api/v1/skills/${encodeURIComponent(id)}/enabled`, {
    method: "POST",
    body: JSON.stringify({ enabled }),
  });
}

/** zip 导入（含 SKILL.md 的目录形态）；单个失败不中断其余。 */
export function importSkillsZip(
  file: File,
): Promise<{ imported: Skill[]; errors: string[] }> {
  const fd = new FormData();
  fd.append("file", file, file.name);
  return requestJson("/api/v1/skills/import", { method: "POST", body: fd });
}

// ---------------------------------------------------------------- MCP 客户端管理
//
// 注意：这里管理的是「**我们要去连的**外部 MCP server」（stdio/sse/http）。
// 与把本产品的只读工具**暴露出去**（/api/v1/mcp/tools）方向相反。

export type MCPTransport = "stdio" | "sse" | "http";

export interface MCPServer {
  id: string;
  name: string;
  transport: MCPTransport;
  command: string;
  args: string[];
  env: Record<string, string>;
  url: string;
  headers: Record<string, string>;
  enabled: boolean;
  description?: string;
  created_at: string;
  updated_at: string;
}

export interface MCPTool {
  name: string;
  description: string;
  input_schema: Record<string, unknown>;
}

export interface MCPProbeResult {
  ok: boolean;
  tools: MCPTool[];
  tool_count: number;
  error: string | null;
  /** timeout | config | connection */
  error_kind?: string | null;
  latency_ms: number;
  target: string;
}

export interface MCPServerForm {
  name: string;
  transport: MCPTransport;
  command?: string;
  args?: string[];
  env?: Record<string, string>;
  url?: string;
  headers?: Record<string, string>;
  enabled?: boolean;
  description?: string;
}

export function fetchMcpServers(signal?: AbortSignal): Promise<{ servers: MCPServer[]; total: number }> {
  return requestJson("/api/v1/mcp/servers", { signal });
}

export function createMcpServer(form: MCPServerForm): Promise<MCPServer> {
  return requestJson<MCPServer>("/api/v1/mcp/servers", {
    method: "POST",
    body: JSON.stringify(form),
  });
}

export function updateMcpServer(
  id: string,
  patch: Partial<MCPServerForm>,
): Promise<MCPServer> {
  return requestJson<MCPServer>(`/api/v1/mcp/servers/${encodeURIComponent(id)}`, {
    method: "PUT",
    body: JSON.stringify(patch),
  });
}

export function deleteMcpServer(id: string): Promise<{ ok: boolean; id: string }> {
  return requestJson(`/api/v1/mcp/servers/${encodeURIComponent(id)}`, { method: "DELETE" });
}

export function setMcpServerEnabled(id: string, enabled: boolean): Promise<MCPServer> {
  return requestJson<MCPServer>(
    `/api/v1/mcp/servers/${encodeURIComponent(id)}/enabled`,
    { method: "POST", body: JSON.stringify({ enabled }) },
  );
}

/** 连接测试已保存的 server（连上 → initialize → list_tools → 断开）。 */
export function testMcpServer(id: string): Promise<MCPProbeResult> {
  return requestJson<MCPProbeResult>(
    `/api/v1/mcp/servers/${encodeURIComponent(id)}/test`,
    { method: "POST" },
  );
}

/** 测试**尚未保存**的配置（界面里先测再存）。 */
export function testMcpServerAdHoc(form: MCPServerForm): Promise<MCPProbeResult> {
  return requestJson<MCPProbeResult>("/api/v1/mcp/servers/test", {
    method: "POST",
    body: JSON.stringify(form),
  });
}

export function fetchMcpServerTools(
  id: string,
  signal?: AbortSignal,
): Promise<{ server_id: string; ok: boolean; tools: MCPTool[]; tool_count: number; error: string | null; latency_ms: number }> {
  return requestJson(
    `/api/v1/mcp/servers/${encodeURIComponent(id)}/tools`,
    { signal },
  );
}

// ---------------------------------------------------------------- Analytics

export interface AnalyticsStats {
  range: string;
  totals: {
    runs: number;
    success: number;
    failed: number;
    success_rate: number;
    avg_duration_ms: number;
    p95_duration_ms: number;
    total_prompt_tokens: number;
    total_completion_tokens: number;
    total_cost_usd: number;
    avg_tool_calls_per_run: number;
    avg_runs_per_hour: number;
  };
  by_stage: { stage: string; avg_ms: number; count: number }[];
  by_tool: { tool: string; count: number; avg_ms: number; success_rate: number }[];
  daily: { hour: string; runs: number; tokens: number }[];
  recent_runs: { session_id: string; ts: number; duration_ms: number; status: string; tokens: number }[];
  process_metrics: {
    counters: Record<string, number>;
    gauges: Record<string, number>;
    histograms: Record<string, { n: number; p50: number; p95: number; p99: number; max: number }>;
  };
}

/** GET /api/v1/analytics/stats – aggregated trace statistics. */
export async function fetchAnalyticsStats(
  range = "24h",
  sessionId?: string | null,
  signal?: AbortSignal,
): Promise<AnalyticsStats> {
  const params = new URLSearchParams({ range });
  if (sessionId) params.set("session_id", sessionId);
  return requestJson<AnalyticsStats>(`/api/v1/analytics/stats?${params}`, { signal });
}

// ---------------------------------------------------------------- Analysis Boards

export interface BoardCard {
  id: string;
  title: string;
  body: string;
  column: "todo" | "doing" | "review" | "done";
  order: number;
  session_id: string;
  status: "idle" | "running" | "needs_you" | "done" | "error" | string;
  needs_you: boolean;
  ask?: { questions?: string[]; assumptions?: string[]; objective?: string | null; review?: ReviewRecord | null } | null;
  last_reply: string;
  report: string;
  error: string;
  review?: ReviewRecord | null;
  review_status?: "" | "passed" | "failed" | string;
  review_score?: number;
  created_at: number;
  updated_at: number;
  started_at?: number | null;
  finished_at?: number | null;
  history?: { at: number; event: string; from?: string; to?: string; note?: string }[];
}

export interface Board {
  id: string;
  name: string;
  description: string;
  parallel: number;
  auto_run: boolean;
  formation?: "relay" | "pincer" | "race" | "cover" | string;
  review_mode?: "none" | "final" | "step" | string;
  lead_id?: string;
  cards: BoardCard[];
  counts: { todo: number; doing: number; review: number; done: number; needs_you: number };
  created_at: number;
  updated_at: number;
}

export async function fetchBoards(signal?: AbortSignal): Promise<{ boards: Board[] }> {
  return requestJson<{ boards: Board[] }>("/api/v1/boards", { signal });
}

export async function createBoard(payload: {
  name: string;
  description?: string;
  parallel?: number;
  auto_run?: boolean;
  formation?: string;
  review_mode?: string;
}): Promise<{ board: Board }> {
  return requestJson<{ board: Board }>("/api/v1/boards", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function fetchBoard(boardId: string, signal?: AbortSignal): Promise<{ board: Board; cards: BoardCard[] }> {
  return requestJson<{ board: Board; cards: BoardCard[] }>(
    `/api/v1/boards/${encodeURIComponent(boardId)}`,
    { signal },
  );
}

export async function updateBoard(
  boardId: string,
  payload: { name?: string; description?: string; parallel?: number; auto_run?: boolean; formation?: string; review_mode?: string },
): Promise<{ board: Board }> {
  return requestJson<{ board: Board }>(`/api/v1/boards/${encodeURIComponent(boardId)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function deleteBoard(boardId: string): Promise<void> {
  await requestJson(`/api/v1/boards/${encodeURIComponent(boardId)}`, { method: "DELETE" });
}

export async function createBoardCard(
  boardId: string,
  payload: { title: string; body?: string; column?: string },
): Promise<{ card: BoardCard }> {
  return requestJson<{ card: BoardCard }>(
    `/api/v1/boards/${encodeURIComponent(boardId)}/cards`,
    { method: "POST", body: JSON.stringify(payload) },
  );
}

export async function updateBoardCard(
  cardId: string,
  payload: { title?: string; body?: string; column?: string; order?: number },
): Promise<{ card: BoardCard }> {
  return requestJson<{ card: BoardCard }>(
    `/api/v1/boards/cards/${encodeURIComponent(cardId)}`,
    { method: "PATCH", body: JSON.stringify(payload) },
  );
}

export async function deleteBoardCard(cardId: string): Promise<void> {
  await requestJson(`/api/v1/boards/cards/${encodeURIComponent(cardId)}`, { method: "DELETE" });
}

export async function runBoardCard(cardId: string): Promise<{ card: BoardCard }> {
  return requestJson<{ card: BoardCard }>(
    `/api/v1/boards/cards/${encodeURIComponent(cardId)}/run`,
    { method: "POST" },
  );
}

export async function answerBoardCard(cardId: string, answer: string): Promise<{ card: BoardCard }> {
  return requestJson<{ card: BoardCard }>(
    `/api/v1/boards/cards/${encodeURIComponent(cardId)}/answer`,
    { method: "POST", body: JSON.stringify({ answer }) },
  );
}

// ---------------------------------------------------------------- Reviewer

export interface ReviewCheck {
  name: string;
  passed: boolean;
  detail: string;
  required?: boolean;
}

export interface ReviewRecord {
  id: string;
  card_id: string;
  passed: boolean;
  score: number;
  checks: ReviewCheck[];
  questions: string[];
  summary: string;
  created_at: number;
}

export async function reviewBoardCard(cardId: string, enforce = true): Promise<{ review: ReviewRecord }> {
  return requestJson<{ review: ReviewRecord }>(
    `/api/v1/reviews/cards/${encodeURIComponent(cardId)}`,
    { method: "POST", body: JSON.stringify({ enforce }) },
  );
}

export async function fetchLatestReview(cardId: string): Promise<{ review: ReviewRecord } | null> {
  try {
    return await requestJson<{ review: ReviewRecord }>(
      `/api/v1/reviews/cards/${encodeURIComponent(cardId)}`,
    );
  } catch {
    return null;
  }
}

// ---------------------------------------------------------------- Lead

export interface LeadThread {
  card_id: string;
  n: number;
  title: string;
  brief: string;
  state: string;
  last_reply: string;
  needs_you: boolean;
  error: string;
  updated_at: number;
}

export interface Lead {
  id: string;
  title: string;
  goal: string;
  active: boolean;
  board_id: string;
  status: string;
  plan_status: string;
  plan_source: string;
  threads: LeadThread[];
  digest: string;
  created_at: number;
  updated_at: number;
}

export async function fetchLeads(signal?: AbortSignal): Promise<{ leads: Lead[] }> {
  return requestJson<{ leads: Lead[] }>("/api/v1/leads", { signal });
}

export async function createLead(payload: {
  title?: string;
  goal: string;
  parallel?: number;
  auto_run?: boolean;
  review_mode?: string;
  formation?: string;
}): Promise<{ lead: Lead }> {
  return requestJson<{ lead: Lead }>("/api/v1/leads", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function fetchLead(leadId: string, signal?: AbortSignal): Promise<{ lead: Lead }> {
  return requestJson<{ lead: Lead }>(`/api/v1/leads/${encodeURIComponent(leadId)}`, { signal });
}

export async function answerLeadThread(leadId: string, cardId: string, answer: string): Promise<{ lead: Lead }> {
  return requestJson<{ lead: Lead }>(
    `/api/v1/leads/${encodeURIComponent(leadId)}/threads/${encodeURIComponent(cardId)}/answer`,
    { method: "POST", body: JSON.stringify({ answer }) },
  );
}

export async function runLeadThread(leadId: string, cardId: string): Promise<{ lead: Lead }> {
  return requestJson<{ lead: Lead }>(
    `/api/v1/leads/${encodeURIComponent(leadId)}/threads/${encodeURIComponent(cardId)}/run`,
    { method: "POST" },
  );
}

export async function confirmLead(leadId: string, items?: string[]): Promise<{ lead: Lead }> {
  return requestJson<{ lead: Lead }>(`/api/v1/leads/${encodeURIComponent(leadId)}/confirm`, {
    method: "POST",
    body: JSON.stringify(items ? { items } : {}),
  });
}

export async function deleteLead(leadId: string): Promise<void> {
  await requestJson(`/api/v1/leads/${encodeURIComponent(leadId)}`, { method: "DELETE" });
}

// ---------------------------------------------------------------- Rearview

export interface Footprint {
  id: string;
  at: string;
  chain: string[];
  mark: "✓" | "!" | "?" | string;
  kind?: string;
  thread_id?: string;
  session_id?: string;
  created_at?: number;
}

export interface RearviewStats {
  total: number;
  by_mark: Record<string, number>;
  by_kind: Record<string, number>;
  by_waypoint: Record<string, number>;
  recent: { id: string; at: string; chain: string[]; mark: string }[];
}

export async function fetchFootprints(params: { limit?: number; mark?: string; kind?: string } = {}): Promise<{ footprints: Footprint[] }> {
  const q = new URLSearchParams();
  if (params.limit) q.set("limit", String(params.limit));
  if (params.mark) q.set("mark", params.mark);
  if (params.kind) q.set("kind", params.kind);
  const suffix = q.toString() ? `?${q}` : "";
  return requestJson<{ footprints: Footprint[] }>(`/api/v1/rearview/footprints${suffix}`);
}

export async function fetchRearviewStats(signal?: AbortSignal): Promise<RearviewStats> {
  return requestJson<RearviewStats>("/api/v1/rearview/stats", { signal });
}

export async function freezeRearview(): Promise<{ path: string; count: number; content: string }> {
  return requestJson<{ path: string; count: number; content: string }>("/api/v1/rearview/freeze", { method: "POST" });
}

export async function exportRearview(): Promise<{ rows: { id: string; at: string; chain: string[]; mark: string }[]; count: number }> {
  return requestJson<{ rows: { id: string; at: string; chain: string[]; mark: string }[]; count: number }>("/api/v1/rearview/export");
}

// ---------------------------------------------------------------- Swarm

export interface SwarmMember {
  name: string;
  role: string;
  status: string;
  parent: string;
  done: boolean;
  last_seen: number;
  joined_at: number;
}

export interface SwarmChannel {
  name: string;
  description: string;
  archived: boolean;
  created_at: number;
}

export interface SwarmPost {
  seq: number;
  agent: string;
  text: string;
  time: number;
  channel: string;
  to: string[];
  all: boolean;
  kind: string;
  refs: string[];
}

export interface Swarm {
  id: string;
  title: string;
  task: string;
  channels: SwarmChannel[];
  members: SwarmMember[];
  posts: SwarmPost[];
  plan: Record<string, unknown>;
  stall_count: number;
  last_stall_at: number;
  created_at: number;
  updated_at: number;
}

export async function fetchSwarms(signal?: AbortSignal): Promise<{ swarms: Swarm[] }> {
  return requestJson<{ swarms: Swarm[] }>("/api/v1/swarms", { signal });
}

export async function createSwarm(payload: { title?: string; task: string; coordinator?: string }): Promise<{ swarm: Swarm }> {
  return requestJson<{ swarm: Swarm }>("/api/v1/swarms", { method: "POST", body: JSON.stringify(payload) });
}

export async function fetchSwarm(swarmId: string, signal?: AbortSignal): Promise<{ swarm: Swarm }> {
  return requestJson<{ swarm: Swarm }>(`/api/v1/swarms/${encodeURIComponent(swarmId)}`, { signal });
}

export async function addSwarmMember(swarmId: string, payload: { name: string; role?: string; parent?: string }): Promise<{ member: SwarmMember }> {
  return requestJson<{ member: SwarmMember }>(`/api/v1/swarms/${encodeURIComponent(swarmId)}/members`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function createSwarmChannel(swarmId: string, payload: { name: string; description?: string }): Promise<{ channel: SwarmChannel }> {
  return requestJson<{ channel: SwarmChannel }>(`/api/v1/swarms/${encodeURIComponent(swarmId)}/channels`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function postSwarm(swarmId: string, payload: { agent: string; text: string; channel?: string; to?: string[]; all?: boolean; kind?: string }): Promise<{ post: SwarmPost }> {
  return requestJson<{ post: SwarmPost }>(`/api/v1/swarms/${encodeURIComponent(swarmId)}/posts`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function checkSwarmStall(swarmId: string): Promise<{ post: SwarmPost | null }> {
  return requestJson<{ post: SwarmPost | null }>(`/api/v1/swarms/${encodeURIComponent(swarmId)}/stall-check`, {
    method: "POST",
    body: JSON.stringify({}),
  });
}

export async function deleteSwarm(swarmId: string): Promise<void> {
  await requestJson(`/api/v1/swarms/${encodeURIComponent(swarmId)}`, { method: "DELETE" });
}

// ---------------------------------------------------------------- Plugins

export interface PluginManifest {
  id: string;
  name: string;
  version: string;
  description: string;
  author: string;
  type: string;
  entry: string;
  permissions: string[];
  config: Record<string, unknown>;
  enabled: boolean;
  source: string;
  path: string;
  created_at: number;
  updated_at: number;
}

export async function fetchPlugins(signal?: AbortSignal): Promise<{ plugins: PluginManifest[] }> {
  return requestJson<{ plugins: PluginManifest[] }>("/api/v1/plugins", { signal });
}

export async function installPlugin(payload: {
  id: string;
  name: string;
  version?: string;
  description?: string;
  author?: string;
  type?: string;
  entry: string;
  permissions?: string[];
  config?: Record<string, unknown>;
  enabled?: boolean;
}): Promise<{ plugin: PluginManifest }> {
  return requestJson<{ plugin: PluginManifest }>("/api/v1/plugins", { method: "POST", body: JSON.stringify(payload) });
}

export async function togglePlugin(pluginId: string, enabled: boolean): Promise<{ plugin: PluginManifest }> {
  return requestJson<{ plugin: PluginManifest }>(`/api/v1/plugins/${encodeURIComponent(pluginId)}`, {
    method: "PATCH",
    body: JSON.stringify({ enabled }),
  });
}

export async function deletePlugin(pluginId: string): Promise<void> {
  await requestJson(`/api/v1/plugins/${encodeURIComponent(pluginId)}`, { method: "DELETE" });
}

export async function invokePlugin(pluginId: string, payload: Record<string, unknown> = {}): Promise<{ plugin: string; type: string; result: Record<string, unknown>; context: Record<string, unknown> }> {
  return requestJson(`/api/v1/plugins/${encodeURIComponent(pluginId)}/invoke`, {
    method: "POST",
    body: JSON.stringify({ payload }),
  });
}

// ---------------------------------------------------------------- Team Workspace

export interface TeamMember {
  id: string;
  name: string;
  role: string;
  email: string;
  joined_at: number;
}

export interface SubmissionComment {
  id: string;
  author: string;
  text: string;
  created_at: number;
}

export interface Submission {
  id: string;
  author: string;
  kind: string;
  title: string;
  content: string;
  status: string;
  reviewer: string;
  note: string;
  assignee?: string;
  due_at?: number;
  comments?: SubmissionComment[];
  created_at: number;
  updated_at: number;
}

export interface TeamWorkspace {
  id: string;
  name: string;
  description: string;
  members: TeamMember[];
  submissions: Submission[];
  activities?: TeamActivity[];
  presence?: Record<string, number>;
  created_at: number;
  updated_at: number;
}

export async function fetchWorkspaces(signal?: AbortSignal): Promise<{ workspaces: TeamWorkspace[] }> {
  return requestJson<{ workspaces: TeamWorkspace[] }>("/api/v1/team/workspaces", { signal });
}

export async function createWorkspace(payload: { name: string; owner?: string; description?: string }): Promise<{ workspace: TeamWorkspace }> {
  return requestJson<{ workspace: TeamWorkspace }>("/api/v1/team/workspaces", { method: "POST", body: JSON.stringify(payload) });
}

export async function addTeamMember(workspaceId: string, payload: { name: string; role?: string; email?: string }): Promise<{ member: TeamMember }> {
  return requestJson<{ member: TeamMember }>(`/api/v1/team/workspaces/${encodeURIComponent(workspaceId)}/members`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function removeTeamMember(workspaceId: string, memberId: string): Promise<void> {
  await requestJson(`/api/v1/team/workspaces/${encodeURIComponent(workspaceId)}/members/${encodeURIComponent(memberId)}`, { method: "DELETE" });
}

export async function submitTeam(workspaceId: string, payload: { author: string; kind?: string; title: string; content?: string }): Promise<{ submission: Submission }> {
  return requestJson<{ submission: Submission }>(`/api/v1/team/workspaces/${encodeURIComponent(workspaceId)}/submissions`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function reviewTeamSubmission(workspaceId: string, submissionId: string, payload: { reviewer: string; decision: string; note?: string }): Promise<{ submission: Submission }> {
  return requestJson<{ submission: Submission }>(
    `/api/v1/team/workspaces/${encodeURIComponent(workspaceId)}/submissions/${encodeURIComponent(submissionId)}`,
    { method: "PATCH", body: JSON.stringify(payload) },
  );
}

export async function deleteWorkspace(workspaceId: string): Promise<void> {
  await requestJson(`/api/v1/team/workspaces/${encodeURIComponent(workspaceId)}`, { method: "DELETE" });
}

// ---------------------------------------------------------------- Feedback Loop

export interface FeedbackPayload {
  rating: 1 | -1;
  comment?: string;
  correction?: string;
  stage_breakdown?: Record<string, number>;
}

export interface FeedbackRecord {
  id: number;
  session_id: string;
  rating: number;
  comment?: string | null;
  correction?: string | null;
  report_snippet?: string | null;
  stage_breakdown?: Record<string, number> | null;
  created_at: string;
}

/** P0-1：提交用户对口径/指标映射的纠正（沉淀到澄清记忆）。 */
export async function correctSemanticMetric(
  metric: string,
  correction: string,
  opts: { question?: string; sessionId?: string } = {},
): Promise<{ ok: boolean; metric: string; correction: string }> {
  return requestJson<{ ok: boolean; metric: string; correction: string }>(
    "/api/v1/chat/analyze/semantic/correct",
    {
      method: "POST",
      body: JSON.stringify({
        metric,
        correction,
        question: opts.question ?? "",
        session_id: opts.sessionId ?? "",
      }),
    },
  );
}

export async function submitFeedback(sessionId: string, payload: FeedbackPayload): Promise<void> {
  const res = await fetch(`/api/v1/feedback/${encodeURIComponent(sessionId)}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const authErr = maybeAuthError(res, `提交反馈失败 HTTP ${res.status}`);
    if (authErr) throw authErr;
    let detail = `提交反馈失败 HTTP ${res.status}`;
    try {
      const j = (await res.json()) as { detail?: string };
      if (j?.detail) detail = j.detail;
    } catch {
      /* keep */
    }
    throw new Error(detail);
  }
}

export async function fetchFeedback(sessionId: string): Promise<FeedbackRecord | null> {
  const res = await fetch(`/api/v1/feedback/${encodeURIComponent(sessionId)}`, {
    headers: { ...authHeaders() },
  });
  if (res.status === 404) return null;
  if (!res.ok) {
    const authErr = maybeAuthError(res, `获取反馈失败 HTTP ${res.status}`);
    if (authErr) throw authErr;
    throw new Error(`获取反馈失败 HTTP ${res.status}`);
  }
  return (await res.json()) as FeedbackRecord;
}

// ---------------------------------------------------------------- Feedback stats (admin)

export interface FeedbackStats {
  total: number;
  thumbs_up: number;
  thumbs_down: number;
  satisfaction_rate: number;
  recent_10: { session_id: string; rating: number; comment: string | null; report_snippet: string | null; created_at: string }[];
  comments_with_text: { session_id: string; rating: number; comment: string | null; created_at: string }[];
}

export async function fetchFeedbackStats(signal?: AbortSignal): Promise<FeedbackStats> {
  return requestJson<FeedbackStats>("/api/v1/feedback/stats", { signal });
}

// ---------------------------------------------------------------- LLM Providers

export interface Provider {
  id: number;
  name: string;
  base_url: string;
  api_key: string;
  is_active: boolean;
  available_models: string[];
  created_at: number;
  updated_at: number;
}

export interface ActiveProviderInfo {
  provider: Provider | null;
  live: {
    base_url: string;
    api_key_masked: string;
    model: string;
    is_mock: boolean;
  };
}

function providerHeaders(extra: Record<string, string> = {}): Record<string, string> {
  return { "Content-Type": "application/json", ...authHeaders(), ...extra };
}

export async function fetchProviders(): Promise<{ providers: Provider[] }> {
  return requestJson<{ providers: Provider[] }>("/api/v1/providers");
}

export async function fetchActiveProvider(): Promise<ActiveProviderInfo> {
  return requestJson<ActiveProviderInfo>("/api/v1/providers/active");
}

export async function createProvider(form: {
  name: string;
  base_url: string;
  api_key: string;
}): Promise<Provider> {
  return requestJson<Provider>("/api/v1/providers", {
    method: "POST",
    headers: providerHeaders(),
    body: JSON.stringify(form),
  });
}

export async function updateProvider(
  id: number,
  form: Partial<{ name: string; base_url: string; api_key: string }>,
): Promise<Provider> {
  return requestJson<Provider>(`/api/v1/providers/${id}`, {
    method: "PUT",
    headers: providerHeaders(),
    body: JSON.stringify(form),
  });
}

export async function deleteProvider(id: number): Promise<{ status: string }> {
  return requestJson<{ status: string }>(`/api/v1/providers/${id}`, {
    method: "DELETE",
    headers: authHeaders(),
  });
}

export async function probeProvider(id: Promise<number> | number): Promise<{
  id: number;
  ok: boolean;
  models: string[];
  count: number;
}> {
  const pid = typeof id === "number" ? id : id;
  return requestJson(`/api/v1/providers/${pid}/probe`, {
    method: "POST",
    headers: authHeaders(),
  });
}

export async function testProvider(
  id: number,
  model?: string,
): Promise<{ id: number; ok: boolean; detail: string; model_tested: string }> {
  return requestJson(`/api/v1/providers/${id}/test`, {
    method: "POST",
    headers: providerHeaders(),
    body: JSON.stringify(model ? { model } : {}),
  });
}

export async function activateProvider(id: number, model?: string): Promise<{
  status: string;
  id: number;
  name: string;
  model: string;
}> {
  return requestJson(`/api/v1/providers/${id}/activate`, {
    method: "POST",
    headers: providerHeaders(),
    body: JSON.stringify(model ? { model } : {}),
  });
}

// ---------------------------------------------------------------- VIZ/04 交互图表

/** 单张图表的结构化 spec：type/x/y/data 通用形状 + 预编译的 echarts_option/recharts。 */
export interface ChartSpec {
  type?: string;
  title?: string;
  x?: string;
  y?: string;
    /**
     * 业务展示名（区域/销售额…）。x/y 是**数据键**（label/value 等），绝不能当
     * 轴名/图例给读者看——业务读者只认 display。
     */
    display?: { x?: string; y?: string };
  data?: Record<string, unknown>[];
  echarts_option?: Record<string, unknown>;
  recharts?: {
    type?: string;
    data?: Record<string, unknown>[];
    xKey?: string;
    yKeys?: string[];
    xLabel?: string;
    yLabel?: string;
  };
}

export interface ReportVizChart {
  name: string;
  title: string;
  chart_type: string;
  step_id: string;
  url: string;
  chart_spec?: ChartSpec | null;
}

export interface ReportVizResponse {
  session_id: string;
  objective: string;
  summary: string;
  metrics: Record<string, unknown>[];
  charts: ReportVizChart[];
  table: Record<string, unknown>;
  degraded: boolean;
}

/**
 * 拉取结构化可视化报告（`GET /analyze/report/viz/{sid}`）。
 *
 * 前端用它把报告里的静态 PNG 图升级成 ECharts/Recharts 交互图：按图名把
 * chart_spec 关联到报告 markdown 内嵌的 `analyze/chart/{sid}/{name}` 图源上。
 * 404/失败一律返回 null，调用方回退静态图（图表不是报告的必需品）。
 */
export async function fetchReportViz(
  sessionId: string,
  signal?: AbortSignal,
): Promise<ReportVizResponse | null> {
  try {
    const res = await fetch(`/api/v1/chat/analyze/report/viz/${sessionId}`, {
      headers: { ...authHeaders() },
      signal,
    });
    if (!res.ok) return null;
    return (await res.json()) as ReportVizResponse;
  } catch {
    return null;
  }
}

// ---------------------------------------------------------------- Support Bot

export interface SupportMessage {
  role: string;
  text: string;
  blocked: boolean;
  warning: string;
  at: number;
}

export interface SupportEvidence {
  id: string;
  kind: string;
  preview: string;
  confirmed: boolean;
  created_at: number;
}

export interface SupportSession {
  id: string;
  created_at: number;
  last_active: number;
  expires_at: number;
  closed: boolean;
  messages: SupportMessage[];
  evidence: SupportEvidence[];
}

export async function startSupportSession(): Promise<{ session: SupportSession }> {
  return requestJson<{ session: SupportSession }>("/api/v1/support/sessions", { method: "POST" });
}

export async function sendSupportMessage(sessionId: string, text: string): Promise<{ session: SupportSession }> {
  return requestJson<{ session: SupportSession }>(`/api/v1/support/sessions/${encodeURIComponent(sessionId)}/messages`, {
    method: "POST",
    body: JSON.stringify({ text }),
  });
}

export async function addSupportEvidence(sessionId: string, kind: string, preview: string): Promise<{ evidence: SupportEvidence }> {
  return requestJson<{ evidence: SupportEvidence }>(`/api/v1/support/sessions/${encodeURIComponent(sessionId)}/evidence`, {
    method: "POST",
    body: JSON.stringify({ kind, preview }),
  });
}

export async function confirmSupportEvidence(sessionId: string, evidenceId: string): Promise<{ evidence: SupportEvidence }> {
  return requestJson<{ evidence: SupportEvidence }>(
    `/api/v1/support/sessions/${encodeURIComponent(sessionId)}/evidence/${encodeURIComponent(evidenceId)}/confirm`,
    { method: "POST" },
  );
}

export async function closeSupportSession(sessionId: string): Promise<void> {
  await requestJson(`/api/v1/support/sessions/${encodeURIComponent(sessionId)}`, { method: "DELETE" });
}

// ---------------------------------------------------------------- Perf / Observability

export interface PerfResult {
  name: string;
  iterations: number;
  avg_ms: number;
  min_ms: number;
  max_ms: number;
  p95_ms: number;
  ok: boolean;
  error: string;
}

export interface PerfBaseline {
  generated_at: number;
  python: string;
  platform: string;
  iterations: number;
  results: PerfResult[];
  observability: { spans: Record<string, { count: number; errors: number; avg_ms: number; p95_ms: number }>; total_spans: number; total_errors: number };
}

export async function fetchPerfBaseline(iterations = 3): Promise<PerfBaseline> {
  return requestJson<PerfBaseline>(`/api/v1/perf/baseline?iterations=${iterations}`);
}

export async function fetchObservability(): Promise<PerfBaseline["observability"]> {
  return requestJson<PerfBaseline["observability"]>("/api/v1/perf/observability");
}

// ---------------------------------------------------------------- Semantic Governance

export interface GovernanceMetric {
  metric: string;
  display_name: string;
  description: string;
  sql_template: string;
  parameters: Record<string, unknown>[];
  allowed_dimensions: string[];
  synonyms: string[];
  join_keys: Record<string, string>[];
  grain: string;
  unit: string;
  period_type: string;
  owner: string;
  version: string;
  status: string;
  lineage: Record<string, string>[];
  review_note: string;
  updated_at: string;
  created_at: number;
}

export async function fetchGovernanceMetrics(status?: string): Promise<{ metrics: GovernanceMetric[] }> {
  const q = status ? `?status=${encodeURIComponent(status)}` : "";
  return requestJson<{ metrics: GovernanceMetric[] }>(`/api/v1/semantic-governance/metrics${q}`);
}

export async function upsertGovernanceMetric(payload: Partial<GovernanceMetric> & { metric: string; display_name: string; sql_template: string }): Promise<{ metric: GovernanceMetric }> {
  return requestJson<{ metric: GovernanceMetric }>("/api/v1/semantic-governance/metrics", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function submitGovernanceMetric(metric: string): Promise<{ metric: GovernanceMetric }> {
  return requestJson<{ metric: GovernanceMetric }>(`/api/v1/semantic-governance/metrics/${encodeURIComponent(metric)}/submit`, { method: "POST" });
}

export async function approveGovernanceMetric(metric: string, reviewer = "", note = ""): Promise<{ metric: GovernanceMetric }> {
  return requestJson<{ metric: GovernanceMetric }>(`/api/v1/semantic-governance/metrics/${encodeURIComponent(metric)}/approve`, {
    method: "POST",
    body: JSON.stringify({ reviewer, note }),
  });
}

export async function rejectGovernanceMetric(metric: string, reviewer = "", note = ""): Promise<{ metric: GovernanceMetric }> {
  return requestJson<{ metric: GovernanceMetric }>(`/api/v1/semantic-governance/metrics/${encodeURIComponent(metric)}/reject`, {
    method: "POST",
    body: JSON.stringify({ reviewer, note }),
  });
}

export async function fetchGovernanceConflicts(): Promise<{ conflicts: { metric_a: string; metric_b: string; reasons: string[] }[] }> {
  return requestJson<{ conflicts: { metric_a: string; metric_b: string; reasons: string[] }[] }>("/api/v1/semantic-governance/conflicts");
}

export async function fetchGovernanceStats(): Promise<{ total: number; by_status: Record<string, number>; conflicts: number; owners: number }> {
  return requestJson("/api/v1/semantic-governance/stats");
}

// ---------------------------------------------------------------- Quality Loop

export interface QualityCase {
  id: string;
  session_id: string;
  source: string;
  rating: number;
  comment: string;
  correction: string;
  report_snippet: string;
  status: string;
  created_at: number;
  updated_at: number;
}

export async function fetchQualityStats(): Promise<{ total: number; by_status: Record<string, number>; by_source: Record<string, number>; regression: { total: number; resolved: number; with_expected: number; pass_rate: number; threshold: number; passed: boolean } }> {
  return requestJson("/api/v1/quality/stats");
}

export async function syncQualityCases(): Promise<{ synced: number; total: number }> {
  return requestJson("/api/v1/quality/sync", { method: "POST" });
}

export async function fetchQualityCases(status?: string): Promise<{ cases: QualityCase[] }> {
  const q = status ? `?status=${encodeURIComponent(status)}` : "";
  return requestJson<{ cases: QualityCase[] }>(`/api/v1/quality/cases${q}`);
}

export async function resolveQualityCase(caseId: string, note = ""): Promise<{ case: QualityCase }> {
  return requestJson<{ case: QualityCase }>(`/api/v1/quality/cases/${encodeURIComponent(caseId)}/resolve`, {
    method: "POST",
    body: JSON.stringify({ note }),
  });
}

export async function runQualityRegression(threshold = 0.8): Promise<{ total: number; resolved: number; with_expected: number; pass_rate: number; threshold: number; passed: boolean }> {
  return requestJson(`/api/v1/quality/regression?threshold=${threshold}`, { method: "POST" });
}

// ---------------------------------------------------------------- Analytics Skills

export async function fetchAnalyticsSkills(): Promise<{ skills: string[] }> {
  return requestJson<{ skills: string[] }>("/api/v1/analytics-skills");
}

export async function runAnalyticsSkill(skill: string, payload: Record<string, unknown>): Promise<{ skill: string; result: Record<string, unknown> }> {
  return requestJson<{ skill: string; result: Record<string, unknown> }>("/api/v1/analytics-skills/run", {
    method: "POST",
    body: JSON.stringify({ skill, payload }),
  });
}

// ---------------------------------------------------------------- Proactive Insights

export interface AlertRule {
  id: string;
  name: string;
  metric: string;
  condition: string;
  threshold: number;
  enabled: boolean;
  created_at: number;
}

export interface Insight {
  id: string;
  rule_id: string;
  title: string;
  detail: string;
  severity: string;
  metric: string;
  value: number;
  previous: number;
  change_pct: number;
  status: string;
  created_at: number;
}

export async function fetchAlertRules(): Promise<{ rules: AlertRule[] }> {
  return requestJson<{ rules: AlertRule[] }>("/api/v1/insights/rules");
}

export async function createAlertRule(payload: { name: string; metric: string; condition?: string; threshold?: number; enabled?: boolean }): Promise<{ rule: AlertRule }> {
  return requestJson<{ rule: AlertRule }>("/api/v1/insights/rules", { method: "POST", body: JSON.stringify(payload) });
}

export async function deleteAlertRule(ruleId: string): Promise<void> {
  await requestJson(`/api/v1/insights/rules/${encodeURIComponent(ruleId)}`, { method: "DELETE" });
}

export async function scanInsights(series: Record<string, number[]>): Promise<{ insights: Insight[] }> {
  return requestJson<{ insights: Insight[] }>("/api/v1/insights/scan", { method: "POST", body: JSON.stringify({ series }) });
}

export async function fetchInsightDigest(): Promise<{ open: number; by_severity: Record<string, number>; text: string; insights: Insight[] }> {
  return requestJson("/api/v1/insights/digest");
}

export async function fetchWeeklyReport(series: Record<string, number[]>): Promise<{ rows: Record<string, unknown>[]; text: string }> {
  return requestJson("/api/v1/insights/weekly-report", { method: "POST", body: JSON.stringify({ series }) });
}

// ---------------------------------------------------------------- Data Quality

export interface DataQualityProfile {
  table?: string;
  row_count: number;
  columns: { name: string; null_count: number; null_rate: number; distinct: number }[];
  duplicate_rows: number;
  freshness_days: number | null;
  tables?: DataQualityProfile[];
}

export async function profileDataQuality(payload: { path?: string; table?: string; rows?: Record<string, unknown>[] }): Promise<DataQualityProfile> {
  return requestJson<DataQualityProfile>("/api/v1/data-quality/profile", { method: "POST", body: JSON.stringify(payload) });
}

export async function checkSchemaDrift(expected: Record<string, string[]>, actual: Record<string, string[]>): Promise<{ drifted: boolean; tables: { table: string; added_columns: string[]; removed_columns: string[]; missing_table: boolean; new_table: boolean }[] }> {
  return requestJson("/api/v1/data-quality/schema-drift", { method: "POST", body: JSON.stringify({ expected, actual }) });
}

// ---------------------------------------------------------------- Report Delivery

export interface ShareLink {
  token: string;
  session_id: string;
  created_by: string;
  expires_at: number;
  revoked: boolean;
  created_at: number;
}

export interface ReportAnnotation {
  id: string;
  session_id: string;
  author: string;
  text: string;
  anchor: string;
  created_at: number;
}

export interface ReportTemplate {
  id: string;
  name: string;
  description: string;
  sections: string[];
  builtin: boolean;
}

export async function createShareLink(sessionId: string, ttlHours = 72): Promise<{ share: ShareLink }> {
  return requestJson<{ share: ShareLink }>("/api/v1/reports/share", {
    method: "POST",
    body: JSON.stringify({ session_id: sessionId, ttl_hours: ttlHours }),
  });
}

export async function fetchShareLink(token: string): Promise<{ share: ShareLink; report: string }> {
  return requestJson<{ share: ShareLink; report: string }>(`/api/v1/reports/share/${encodeURIComponent(token)}`);
}

export async function revokeShareLink(token: string): Promise<void> {
  await requestJson(`/api/v1/reports/share/${encodeURIComponent(token)}`, { method: "DELETE" });
}

export async function fetchAnnotations(sessionId: string): Promise<{ annotations: ReportAnnotation[] }> {
  return requestJson<{ annotations: ReportAnnotation[] }>(`/api/v1/reports/annotations?session_id=${encodeURIComponent(sessionId)}`);
}

export async function addAnnotation(sessionId: string, text: string, author = "", anchor = ""): Promise<{ annotation: ReportAnnotation }> {
  return requestJson<{ annotation: ReportAnnotation }>("/api/v1/reports/annotations", {
    method: "POST",
    body: JSON.stringify({ session_id: sessionId, author, text, anchor }),
  });
}

export async function fetchReportTemplates(): Promise<{ templates: ReportTemplate[] }> {
  return requestJson<{ templates: ReportTemplate[] }>("/api/v1/reports/templates");
}

export async function exportReportXlsx(report: string, tables: Record<string, unknown>[] = []): Promise<Blob> {
  const res = await fetch("/api/v1/reports/export/xlsx", {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: JSON.stringify({ report, tables }),
  });
  if (!res.ok) throw new Error(`导出 XLSX 失败 HTTP ${res.status}`);
  return res.blob();
}

export async function exportReportPptx(title: string, lines: string[]): Promise<Blob> {
  const res = await fetch("/api/v1/reports/export/pptx", {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: JSON.stringify({ title, lines }),
  });
  if (!res.ok) throw new Error(`导出 PPTX 失败 HTTP ${res.status}`);
  return res.blob();
}

// ---------------------------------------------------------------- Governance extras
export async function validateGovernanceMetric(metric: string): Promise<{ ok: boolean; violations: Record<string, unknown>[]; detail?: string }> {
  return requestJson(`/api/v1/semantic-governance/metrics/${encodeURIComponent(metric)}/validate`, { method: "POST" });
}

export async function fetchGovernanceHistory(metric: string): Promise<{ metric: string; history: { version: string; at: string; actor: string }[] }> {
  return requestJson(`/api/v1/semantic-governance/metrics/${encodeURIComponent(metric)}/history`);
}

export async function rollbackGovernanceMetric(metric: string, version: string): Promise<{ metric: GovernanceMetric }> {
  return requestJson(`/api/v1/semantic-governance/metrics/${encodeURIComponent(metric)}/rollback`, { method: "POST", body: JSON.stringify({ version }) });
}

export async function fetchGovernanceImpact(metric: string): Promise<{ metric: string; upstream: string[]; downstream: string[] }> {
  return requestJson(`/api/v1/semantic-governance/metrics/${encodeURIComponent(metric)}/impact`);
}

export async function exportGovernancePack(): Promise<{ version: number; metrics: GovernanceMetric[] }> {
  return requestJson("/api/v1/semantic-governance/export");
}

export async function importGovernancePack(metrics: Record<string, unknown>[]): Promise<{ imported: number }> {
  return requestJson("/api/v1/semantic-governance/import", { method: "POST", body: JSON.stringify({ metrics }) });
}

// ---------------------------------------------------------------- Quality extras
export async function runQualityEvalRegression(mode = "mock", threshold = 0.8): Promise<{ mode: string; cases: number; pass_rate: number; threshold: number; passed: boolean; gates_ok: boolean }> {
  return requestJson(`/api/v1/quality/regression/eval?mode=${encodeURIComponent(mode)}&threshold=${threshold}`, { method: "POST" });
}

export async function exportQualityEvalSet(): Promise<{ path: string; count: number }> {
  return requestJson("/api/v1/quality/eval-set/export", { method: "POST" });
}

// ---------------------------------------------------------------- Insight scheduler & notifications
export interface InsightNotification {
  id: string;
  insight_id: string;
  channel: string;
  target: string;
  title: string;
  body: string;
  status: string;
  error: string;
  read_at: number;
  created_at: number;
}

export async function fetchInsightSchedulerStatus(): Promise<{ running: boolean; interval_s: number; channels: string[]; runs: number; last_run_at: number }> {
  return requestJson("/api/v1/insights/scheduler/status");
}

export async function startInsightScheduler(payload: { interval_s?: number; channels?: string[]; webhook_url?: string; email_to?: string }): Promise<{ running: boolean; interval_s: number }> {
  return requestJson("/api/v1/insights/scheduler/start", { method: "POST", body: JSON.stringify(payload) });
}

export async function stopInsightScheduler(): Promise<{ running: boolean }> {
  return requestJson("/api/v1/insights/scheduler/stop", { method: "POST" });
}

export async function runInsightScheduler(series?: Record<string, number[]>): Promise<{ created: number; notifications: InsightNotification[] }> {
  return requestJson("/api/v1/insights/scheduler/run", { method: "POST", body: JSON.stringify(series ? { series } : {}) });
}

export async function fetchInsightNotifications(unreadOnly = false): Promise<{ notifications: InsightNotification[] }> {
  return requestJson(`/api/v1/insights/notifications?unread_only=${unreadOnly}`);
}

export async function readInsightNotification(id: string): Promise<{ notification: InsightNotification }> {
  return requestJson(`/api/v1/insights/notifications/${encodeURIComponent(id)}/read`, { method: "POST" });
}

// ---------------------------------------------------------------- Report extras
export interface ReportVersion {
  id: string;
  session_id: string;
  version: number;
  report: string;
  author: string;
  note: string;
  created_at: number;
}

export async function exportReportHtml(report: string, title = "分析报告", annotations: string[] = []): Promise<Blob> {
  const res = await fetch("/api/v1/reports/export/html", {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: JSON.stringify({ report, title, annotations }),
  });
  if (!res.ok) throw new Error(`导出 HTML 失败 HTTP ${res.status}`);
  return res.blob();
}

export async function exportReportCsv(tables: Record<string, unknown>[]): Promise<Blob> {
  const res = await fetch("/api/v1/reports/export/csv", {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: JSON.stringify({ tables }),
  });
  if (!res.ok) throw new Error(`导出 CSV 失败 HTTP ${res.status}`);
  return res.blob();
}

export async function saveReportVersion(sessionId: string, report: string, note = ""): Promise<{ version: ReportVersion }> {
  return requestJson("/api/v1/reports/versions", { method: "POST", body: JSON.stringify({ session_id: sessionId, report, note }) });
}

export async function fetchReportVersions(sessionId: string): Promise<{ versions: ReportVersion[] }> {
  return requestJson(`/api/v1/reports/versions?session_id=${encodeURIComponent(sessionId)}`);
}

export async function diffReportVersions(versionA: string, versionB: string): Promise<{ diff: string }> {
  return requestJson("/api/v1/reports/versions/diff", { method: "POST", body: JSON.stringify({ version_a: versionA, version_b: versionB }) });
}

// ---------------------------------------------------------------- Team collaboration extras
export interface TeamActivity {
  id: string;
  actor: string;
  action: string;
  detail: string;
  created_at: number;
}

export async function fetchTeamActivity(workspaceId: string, limit = 50): Promise<{ activity: TeamActivity[] }> {
  return requestJson(`/api/v1/team/workspaces/${encodeURIComponent(workspaceId)}/activity?limit=${limit}`);
}

export async function addTeamComment(workspaceId: string, submissionId: string, author: string, text: string): Promise<{ comment: { id: string; author: string; text: string; created_at: number } }> {
  return requestJson(`/api/v1/team/workspaces/${encodeURIComponent(workspaceId)}/submissions/${encodeURIComponent(submissionId)}/comments`, {
    method: "POST",
    body: JSON.stringify({ author, text }),
  });
}

export async function assignTeamSubmission(workspaceId: string, submissionId: string, assignee: string, actor = ""): Promise<{ submission: Submission }> {
  return requestJson(`/api/v1/team/workspaces/${encodeURIComponent(workspaceId)}/submissions/${encodeURIComponent(submissionId)}/assign`, {
    method: "POST",
    body: JSON.stringify({ assignee, actor }),
  });
}

export async function teamHeartbeat(workspaceId: string, member: string): Promise<{ presence: Record<string, number> }> {
  return requestJson(`/api/v1/team/workspaces/${encodeURIComponent(workspaceId)}/heartbeat`, {
    method: "POST",
    body: JSON.stringify({ member }),
  });
}
