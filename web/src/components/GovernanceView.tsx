import { useCallback, useEffect, useState } from "react";
import type { ReactNode } from "react";
import {
  AlertCircle,
  BarChart3,
  Check,
  Database,
  Gauge,
  Plus,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  TrendingUp,
  XCircle,
} from "@/components/icons";
import {
  approveGovernanceMetric,
  checkSchemaDrift,
  createAlertRule,
  exportGovernancePack,
  exportQualityEvalSet,
  fetchAlertRules,
  fetchGovernanceConflicts,
  fetchGovernanceHistory,
  fetchGovernanceImpact,
  fetchGovernanceMetrics,
  fetchGovernanceStats,
  fetchInsightDigest,
  fetchInsightNotifications,
  fetchInsightSchedulerStatus,
  fetchObservability,
  fetchPerfBaseline,
  fetchQualityCases,
  fetchQualityStats,
  fetchWeeklyReport,
  importGovernancePack,
  profileDataQuality,
  readInsightNotification,
  rejectGovernanceMetric,
  resolveQualityCase,
  rollbackGovernanceMetric,
  runInsightScheduler,
  runQualityEvalRegression,
  runQualityRegression,
  scanInsights,
  startInsightScheduler,
  stopInsightScheduler,
  submitGovernanceMetric,
  syncQualityCases,
  upsertGovernanceMetric,
  validateGovernanceMetric,
  type AlertRule,
  type DataQualityProfile,
  type GovernanceMetric,
  type Insight,
  type InsightNotification,
  type PerfBaseline,
  type QualityCase,
} from "@/lib/api";

type Tab = "semantic" | "quality" | "insights" | "data-quality" | "perf";

const TABS: { key: Tab; label: string; icon: ReactNode }[] = [
  { key: "semantic", label: "语义治理", icon: <ShieldCheck className="h-4 w-4" /> },
  { key: "quality", label: "质量闭环", icon: <Sparkles className="h-4 w-4" /> },
  { key: "insights", label: "主动洞察", icon: <TrendingUp className="h-4 w-4" /> },
  { key: "data-quality", label: "数据质量", icon: <Database className="h-4 w-4" /> },
  { key: "perf", label: "性能基线", icon: <Gauge className="h-4 w-4" /> },
];

function Panel({ title, children, right }: { title: string; children: ReactNode; right?: ReactNode }) {
  return (
    <section className="rounded-panel border border-rule bg-paper p-4 shadow-[var(--shadow-card)]">
      <div className="mb-3 flex items-center gap-2">
        <h2 className="text-small font-semibold text-ink">{title}</h2>
        {right && <div className="ml-auto">{right}</div>}
      </div>
      {children}
    </section>
  );
}

export function GovernanceView() {
  const [tab, setTab] = useState<Tab>("semantic");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const [metrics, setMetrics] = useState<GovernanceMetric[]>([]);
  const [semStats, setSemStats] = useState<{ total: number; by_status: Record<string, number>; conflicts: number; owners: number } | null>(null);
  const [conflicts, setConflicts] = useState<{ metric_a: string; metric_b: string; reasons: string[] }[]>([]);
  const [selectedMetric, setSelectedMetric] = useState<string | null>(null);
  const [metricValidation, setMetricValidation] = useState<{ ok: boolean; detail?: string } | null>(null);
  const [metricHistory, setMetricHistory] = useState<{ version: string; at: string; actor: string }[]>([]);
  const [metricImpact, setMetricImpact] = useState<{ upstream: string[]; downstream: string[] } | null>(null);
  const [packText, setPackText] = useState("");
  const [metric, setMetric] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [sqlTemplate, setSqlTemplate] = useState("");
  const [owner, setOwner] = useState("");
  const [synonyms, setSynonyms] = useState("");

  const [qStats, setQStats] = useState<{ total: number; by_status: Record<string, number>; regression: { total: number; resolved: number; pass_rate: number; passed: boolean } } | null>(null);
  const [qCases, setQCases] = useState<QualityCase[]>([]);
  const [evalResult, setEvalResult] = useState<{ mode: string; cases: number; pass_rate: number; passed: boolean } | null>(null);

  const [rules, setRules] = useState<AlertRule[]>([]);
  const [digest, setDigest] = useState<{ open: number; text: string; insights: Insight[] } | null>(null);
  const [ruleName, setRuleName] = useState("");
  const [ruleMetric, setRuleMetric] = useState("revenue");
  const [ruleCondition, setRuleCondition] = useState("change_pct_gt");
  const [ruleThreshold, setRuleThreshold] = useState(10);
  const [seriesText, setSeriesText] = useState('{"revenue": [100, 120, 150]}');
  const [weeklyText, setWeeklyText] = useState("");
  const [scheduler, setScheduler] = useState<{ running: boolean; interval_s?: number; runs?: number } | null>(null);
  const [notifications, setNotifications] = useState<InsightNotification[]>([]);

  const [profile, setProfile] = useState<DataQualityProfile | null>(null);
  const [rowsText, setRowsText] = useState('[{"id":1,"region":"华东","amount":100,"updated_at":"2026-12-25"}]');
  const [driftText, setDriftText] = useState('{"expected":{"orders":["id","amount"]},"actual":{"orders":["id","amount","region"]}}');
  const [drift, setDrift] = useState<{ drifted: boolean; tables: { table: string; added_columns: string[]; removed_columns: string[] }[] } | null>(null);

  const [baseline, setBaseline] = useState<PerfBaseline | null>(null);
  const [observability, setObservability] = useState<PerfBaseline["observability"] | null>(null);

  const loadSemantic = useCallback(async () => {
    try {
      const [m, s, c] = await Promise.all([
        fetchGovernanceMetrics(),
        fetchGovernanceStats(),
        fetchGovernanceConflicts(),
      ]);
      setMetrics(m.metrics);
      setSemStats(s);
      setConflicts(c.conflicts);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载语义治理失败");
    }
  }, []);

  const loadQuality = useCallback(async () => {
    try {
      const [s, c] = await Promise.all([fetchQualityStats(), fetchQualityCases()]);
      setQStats(s);
      setQCases(c.cases);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载质量闭环失败");
    }
  }, []);

  const loadInsights = useCallback(async () => {
    try {
      const [r, d, s, n] = await Promise.all([
        fetchAlertRules(),
        fetchInsightDigest(),
        fetchInsightSchedulerStatus(),
        fetchInsightNotifications(),
      ]);
      setRules(r.rules);
      setDigest(d);
      setScheduler(s);
      setNotifications(n.notifications);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载主动洞察失败");
    }
  }, []);

  const loadPerf = useCallback(async () => {
    try {
      const [b, o] = await Promise.all([fetchPerfBaseline(2), fetchObservability()]);
      setBaseline(b);
      setObservability(o);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载性能基线失败");
    }
  }, []);

  useEffect(() => {
    setLoading(true);
    const run = async () => {
      if (tab === "semantic") await loadSemantic();
      else if (tab === "quality") await loadQuality();
      else if (tab === "insights") await loadInsights();
      else if (tab === "perf") await loadPerf();
      setLoading(false);
    };
    void run();
  }, [tab, loadSemantic, loadQuality, loadInsights, loadPerf]);

  const act = async (fn: () => Promise<unknown>) => {
    setLoading(true);
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError(e instanceof Error ? e.message : "操作失败");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="flex h-full min-h-0 flex-col bg-paper">
      <div className="da-page-header">
        <span className="grid h-8 w-8 shrink-0 place-items-center rounded-control bg-brand-soft text-brand">
          <ShieldCheck className="h-4 w-4" />
        </span>
        <h1>治理中心</h1>
        <span className="hidden text-small text-ink-3 sm:inline">
          语义治理 · 质量闭环 · 主动洞察 · 数据质量 · 性能基线
        </span>
        <div className="ml-auto flex items-center gap-2">
          <button
            type="button"
            onClick={() => {
              if (tab === "semantic") void loadSemantic();
              else if (tab === "quality") void loadQuality();
              else if (tab === "insights") void loadInsights();
              else if (tab === "perf") void loadPerf();
            }}
            className="grid h-9 w-9 place-items-center rounded-control border border-rule bg-paper text-ink-3 transition hover:border-brand-border hover:bg-brand-soft hover:text-brand-hover"
            title="刷新"
            aria-label="刷新治理中心"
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

          <div className="mb-4 flex flex-wrap gap-1.5 rounded-panel border border-rule bg-canvas/40 p-1.5">
            {TABS.map((t) => (
              <button
                key={t.key}
                type="button"
                onClick={() => setTab(t.key)}
                className={`inline-flex h-8 items-center gap-1.5 rounded-control px-3 text-small font-medium transition ${
                  tab === t.key ? "bg-paper text-ink shadow-[var(--shadow-card)] ring-1 ring-rule" : "text-ink-3 hover:text-ink"
                }`}
              >
                {t.icon} {t.label}
              </button>
            ))}
          </div>

          {tab === "semantic" && (
            <div className="space-y-4">
              <div className="grid gap-3 sm:grid-cols-4">
                {[
                  { label: "指标总数", value: semStats?.total ?? metrics.length },
                  { label: "已批准", value: semStats?.by_status?.approved ?? 0 },
                  { label: "待审核", value: semStats?.by_status?.pending ?? 0 },
                  { label: "冲突", value: semStats?.conflicts ?? conflicts.length },
                ].map((item) => (
                  <div key={item.label} className="rounded-panel border border-rule bg-paper p-4 shadow-[var(--shadow-card)]">
                    <p className="text-micro text-ink-3">{item.label}</p>
                    <p className="mt-1 text-title font-semibold tabular-nums text-ink">{item.value}</p>
                  </div>
                ))}
              </div>

              <Panel title="登记指标">
                <div className="grid gap-2 md:grid-cols-3">
                  <input value={metric} onChange={(e) => setMetric(e.target.value)} placeholder="metric，例如 region_revenue" aria-label="指标名" className="h-9 rounded-control border border-rule bg-paper px-2.5 text-small outline-none focus:border-brand" />
                  <input value={displayName} onChange={(e) => setDisplayName(e.target.value)} placeholder="业务名，例如 区域营收" aria-label="指标业务名" className="h-9 rounded-control border border-rule bg-paper px-2.5 text-small outline-none focus:border-brand" />
                  <input value={owner} onChange={(e) => setOwner(e.target.value)} placeholder="Owner" aria-label="指标 Owner" className="h-9 rounded-control border border-rule bg-paper px-2.5 text-small outline-none focus:border-brand" />
                </div>
                <textarea value={sqlTemplate} onChange={(e) => setSqlTemplate(e.target.value)} rows={2} placeholder="SQL 模板，例如 SELECT region, SUM(amount) FROM orders GROUP BY region" aria-label="SQL 模板" className="mt-2 w-full resize-none rounded-control border border-rule bg-paper px-2.5 py-2 font-mono text-micro outline-none focus:border-brand" />
                <div className="mt-2 flex flex-wrap items-center gap-2">
                  <input value={synonyms} onChange={(e) => setSynonyms(e.target.value)} placeholder="同义词，逗号分隔" aria-label="同义词" className="h-8 flex-1 rounded-control border border-rule bg-paper px-2.5 text-micro outline-none focus:border-brand" />
                  <button
                    type="button"
                    disabled={!metric.trim() || !displayName.trim() || !sqlTemplate.trim()}
                    onClick={() => void act(async () => {
                      await upsertGovernanceMetric({
                        metric: metric.trim(),
                        display_name: displayName.trim(),
                        sql_template: sqlTemplate.trim(),
                        owner: owner.trim(),
                        synonyms: synonyms.split(",").map((s) => s.trim()).filter(Boolean),
                      });
                      setMetric("");
                      setDisplayName("");
                      setSqlTemplate("");
                      setOwner("");
                      setSynonyms("");
                      await loadSemantic();
                    })}
                    className="da-brand-btn inline-flex h-8 items-center gap-1 px-3 text-micro font-medium disabled:opacity-50"
                  >
                    <Plus className="h-3 w-3" /> 保存草稿
                  </button>
                </div>
              </Panel>

              <Panel title="指标目录">
                {metrics.length === 0 ? (
                  <p className="py-6 text-center text-small text-ink-3">暂无指标，先登记一条。</p>
                ) : (
                  <ul className="divide-y divide-rule">
                    {metrics.map((m) => (
                      <li key={m.metric} className="flex flex-wrap items-center gap-2 py-2.5">
                        <div className="min-w-0 flex-1">
                          <p className="text-small font-semibold text-ink">{m.display_name} <span className="font-mono text-micro text-ink-3">{m.metric}</span></p>
                          <p className="mt-0.5 truncate font-mono text-micro text-ink-3">{m.sql_template}</p>
                        </div>
                        <span className={`rounded-full border px-2 py-0.5 text-micro font-medium ${
                          m.status === "approved" ? "border-verified/30 bg-verified-soft text-verified"
                            : m.status === "rejected" ? "border-danger/30 bg-danger-soft text-danger"
                              : m.status === "pending" ? "border-attention/30 bg-attention-soft text-attention"
                                : "border-rule bg-canvas text-ink-3"
                        }`}>{m.status}</span>
                        {m.status === "draft" && (
                          <button type="button" onClick={() => void act(async () => { await submitGovernanceMetric(m.metric); await loadSemantic(); })} className="da-btn-secondary h-7 px-2 text-micro">提交审核</button>
                        )}
                        {m.status === "pending" && (
                          <>
                            <button type="button" onClick={() => void act(async () => { await approveGovernanceMetric(m.metric, "reviewer"); await loadSemantic(); })} className="da-brand-btn inline-flex h-7 items-center gap-1 px-2 text-micro font-medium"><Check className="h-3 w-3" /> 批准</button>
                            <button type="button" onClick={() => void act(async () => { await rejectGovernanceMetric(m.metric, "reviewer", "需补充口径"); await loadSemantic(); })} className="da-btn-secondary inline-flex h-7 items-center gap-1 px-2 text-micro"><XCircle className="h-3 w-3" /> 驳回</button>
                          </>
                        )}
                        <button type="button" onClick={() => void act(async () => { setSelectedMetric(m.metric); const [v, h, i] = await Promise.all([validateGovernanceMetric(m.metric), fetchGovernanceHistory(m.metric), fetchGovernanceImpact(m.metric)]); setMetricValidation(v); setMetricHistory(h.history); setMetricImpact(i); })} className="da-btn-secondary h-7 px-2 text-micro">校验/历史</button>
                      </li>
                    ))}
                  </ul>
                )}
              </Panel>

              {conflicts.length > 0 && (
                <Panel title="口径冲突">
                  <ul className="space-y-1.5 text-small text-danger">
                    {conflicts.map((c, i) => (
                      <li key={i}>· {c.metric_a} ↔ {c.metric_b}：{c.reasons.join("；")}</li>
                    ))}
                  </ul>
                </Panel>
              )}

              {selectedMetric && (
                <Panel title={`指标详情 · ${selectedMetric}`} right={<button type="button" onClick={() => setSelectedMetric(null)} className="da-btn-secondary h-7 px-2 text-micro">关闭</button>}>
                  <div className="grid gap-3 md:grid-cols-3">
                    <div className="rounded-control border border-rule bg-canvas/50 p-3 text-micro">
                      <p className="font-semibold text-ink-2">SQL 校验</p>
                      <p className={`mt-1 ${metricValidation?.ok ? "text-verified" : "text-danger"}`}>{metricValidation ? (metricValidation.ok ? "通过" : `未通过：${metricValidation.detail ?? "存在违规"}`) : "—"}</p>
                    </div>
                    <div className="rounded-control border border-rule bg-canvas/50 p-3 text-micro">
                      <p className="font-semibold text-ink-2">影响面</p>
                      <p className="mt-1 text-ink-3">上游：{metricImpact?.upstream.join("、") || "无"}</p>
                      <p className="text-ink-3">下游：{metricImpact?.downstream.join("、") || "无"}</p>
                    </div>
                    <div className="rounded-control border border-rule bg-canvas/50 p-3 text-micro">
                      <p className="font-semibold text-ink-2">版本历史</p>
                      {metricHistory.length === 0 ? <p className="mt-1 text-ink-3">暂无历史版本</p> : (
                        <ul className="mt-1 space-y-1">
                          {metricHistory.map((h) => (
                            <li key={`${h.version}-${h.at}`} className="flex items-center gap-1.5 text-ink-3">
                              <span>v{h.version} · {h.actor || "—"}</span>
                              <button type="button" onClick={() => void act(async () => { await rollbackGovernanceMetric(selectedMetric, h.version); await loadSemantic(); })} className="text-brand hover:underline">回滚</button>
                            </li>
                          ))}
                        </ul>
                      )}
                    </div>
                  </div>
                </Panel>
              )}

              <Panel title="语义包导入 / 导出" right={
                <div className="flex gap-2">
                  <button type="button" onClick={() => void act(async () => { const pack = await exportGovernancePack(); setPackText(JSON.stringify(pack, null, 2)); })} className="da-btn-secondary h-7 px-2 text-micro">导出 JSON</button>
                  <button type="button" disabled={!packText.trim()} onClick={() => void act(async () => { const parsed = JSON.parse(packText) as { metrics?: Record<string, unknown>[] }; await importGovernancePack(parsed.metrics ?? []); await loadSemantic(); })} className="da-brand-btn h-7 px-2 text-micro font-medium disabled:opacity-50">导入</button>
                </div>
              }>
                <textarea value={packText} onChange={(e) => setPackText(e.target.value)} rows={4} placeholder="语义包 JSON" aria-label="语义包 JSON" className="w-full resize-none rounded-control border border-rule bg-paper px-2.5 py-2 font-mono text-micro outline-none focus:border-brand" />
              </Panel>
            </div>
          )}

          {tab === "quality" && (
            <div className="space-y-4">
              <div className="grid gap-3 sm:grid-cols-4">
                {[
                  { label: "反馈案例", value: qStats?.total ?? qCases.length },
                  { label: "已解决", value: qStats?.by_status?.resolved ?? 0 },
                  { label: "回归通过率", value: `${Math.round((qStats?.regression?.pass_rate ?? 0) * 100)}%` },
                  { label: "门禁", value: qStats?.regression?.passed ? "通过" : "未通过" },
                ].map((item) => (
                  <div key={item.label} className="rounded-panel border border-rule bg-paper p-4 shadow-[var(--shadow-card)]">
                    <p className="text-micro text-ink-3">{item.label}</p>
                    <p className="mt-1 text-title font-semibold tabular-nums text-ink">{item.value}</p>
                  </div>
                ))}
              </div>
              <Panel
                title="反馈案例"
                right={
                  <div className="flex flex-wrap gap-2">
                    <button type="button" onClick={() => void act(async () => { await syncQualityCases(); await loadQuality(); })} className="da-btn-secondary h-8 px-2.5 text-micro">同步反馈</button>
                    <button type="button" onClick={() => void act(async () => { await runQualityRegression(); await loadQuality(); })} className="da-brand-btn h-8 px-2.5 text-micro font-medium">跑回归门禁</button>
                    <button type="button" onClick={() => void act(async () => { setEvalResult(await runQualityEvalRegression()); })} className="da-btn-secondary h-8 px-2.5 text-micro">评测回归</button>
                    <button type="button" onClick={() => void act(async () => { await exportQualityEvalSet(); })} className="da-btn-secondary h-8 px-2.5 text-micro">导出评测集</button>
                  </div>
                }
              >
                {evalResult && (
                  <p className={`mb-3 rounded-control border px-3 py-2 text-micro ${evalResult.passed ? "border-verified/30 bg-verified-soft text-verified" : "border-danger/30 bg-danger-soft text-danger"}`}>
                    评测回归（{evalResult.mode}）：{evalResult.cases} 用例 · 通过率 {Math.round(evalResult.pass_rate * 100)}% · {evalResult.passed ? "通过" : "未通过"}
                  </p>
                )}
                {qCases.length === 0 ? (
                  <p className="py-6 text-center text-small text-ink-3">暂无反馈案例。点踩或口径纠正后点「同步反馈」。</p>
                ) : (
                  <ul className="divide-y divide-rule">
                    {qCases.map((c) => (
                      <li key={c.id} className="py-2.5">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-small font-semibold text-ink">{c.session_id || c.id}</span>
                          <span className="rounded-full border border-rule bg-canvas px-2 py-0.5 text-micro text-ink-3">{c.source}</span>
                          <span className={`rounded-full border px-2 py-0.5 text-micro ${c.status === "resolved" ? "border-verified/30 bg-verified-soft text-verified" : "border-attention/30 bg-attention-soft text-attention"}`}>{c.status}</span>
                          {c.status !== "resolved" && (
                            <button type="button" onClick={() => void act(async () => { await resolveQualityCase(c.id, "已复核"); await loadQuality(); })} className="da-btn-secondary ml-auto h-7 px-2 text-micro">标记已解决</button>
                          )}
                        </div>
                        {(c.comment || c.correction) && <p className="mt-1 text-micro text-ink-2">{c.correction || c.comment}</p>}
                      </li>
                    ))}
                  </ul>
                )}
              </Panel>
            </div>
          )}

          {tab === "insights" && (
            <div className="space-y-4">
              <Panel title="告警规则">
                <div className="grid gap-2 md:grid-cols-5">
                  <input value={ruleName} onChange={(e) => setRuleName(e.target.value)} placeholder="规则名" aria-label="规则名" className="h-9 rounded-control border border-rule bg-paper px-2.5 text-small outline-none focus:border-brand" />
                  <input value={ruleMetric} onChange={(e) => setRuleMetric(e.target.value)} placeholder="指标" aria-label="规则指标" className="h-9 rounded-control border border-rule bg-paper px-2.5 text-small outline-none focus:border-brand" />
                  <select value={ruleCondition} onChange={(e) => setRuleCondition(e.target.value)} aria-label="规则条件" className="h-9 rounded-control border border-rule bg-paper px-2 text-small">
                    <option value="change_pct_gt">涨幅超过</option>
                    <option value="change_pct_lt">跌幅超过</option>
                    <option value="gt">大于</option>
                    <option value="lt">小于</option>
                  </select>
                  <input type="number" value={ruleThreshold} onChange={(e) => setRuleThreshold(Number(e.target.value) || 0)} aria-label="阈值" className="h-9 rounded-control border border-rule bg-paper px-2.5 text-small" />
                  <button type="button" disabled={!ruleName.trim()} onClick={() => void act(async () => { await createAlertRule({ name: ruleName.trim(), metric: ruleMetric.trim(), condition: ruleCondition, threshold: ruleThreshold }); setRuleName(""); await loadInsights(); })} className="da-brand-btn inline-flex h-9 items-center justify-center gap-1 px-3 text-small font-medium disabled:opacity-50"><Plus className="h-4 w-4" /> 添加规则</button>
                </div>
                <div className="mt-3 flex flex-wrap gap-1.5">
                  {rules.map((r) => (
                    <span key={r.id} className="rounded-full border border-rule bg-canvas px-2.5 py-1 text-micro text-ink-2">{r.name} · {r.metric} {r.condition} {r.threshold}</span>
                  ))}
                </div>
              </Panel>
              <Panel title="扫描与周报">
                <textarea value={seriesText} onChange={(e) => setSeriesText(e.target.value)} rows={2} aria-label="指标序列" className="w-full resize-none rounded-control border border-rule bg-paper px-2.5 py-2 font-mono text-micro outline-none focus:border-brand" />
                <div className="mt-2 flex flex-wrap gap-2">
                  <button type="button" onClick={() => void act(async () => { const series = JSON.parse(seriesText) as Record<string, number[]>; await scanInsights(series); await loadInsights(); })} className="da-brand-btn h-8 px-3 text-micro font-medium">扫描洞察</button>
                  <button type="button" onClick={() => void act(async () => { const series = JSON.parse(seriesText) as Record<string, number[]>; const res = await fetchWeeklyReport(series); setWeeklyText(res.text); })} className="da-btn-secondary h-8 px-3 text-micro">生成本周变化报告</button>
                </div>
                {digest && (
                  <pre className="mt-3 whitespace-pre-wrap rounded-control border border-rule bg-canvas/50 p-3 text-micro text-ink-2">{digest.text}</pre>
                )}
                {weeklyText && (
                  <pre className="mt-3 whitespace-pre-wrap rounded-control border border-rule bg-canvas/50 p-3 text-micro text-ink-2">{weeklyText}</pre>
                )}
              </Panel>
              <Panel title="调度与通知" right={
                <div className="flex gap-2">
                  <button type="button" onClick={() => void act(async () => { setScheduler(await startInsightScheduler({ interval_s: 300, channels: ["in_app"] })); })} className="da-brand-btn h-7 px-2 text-micro font-medium">启动调度</button>
                  <button type="button" onClick={() => void act(async () => { setScheduler(await stopInsightScheduler()); })} className="da-btn-secondary h-7 px-2 text-micro">停止</button>
                  <button type="button" onClick={() => void act(async () => { const series = JSON.parse(seriesText) as Record<string, number[]>; await runInsightScheduler(series); await loadInsights(); })} className="da-btn-secondary h-7 px-2 text-micro">立即扫描</button>
                </div>
              }>
                <p className="text-micro text-ink-3">
                  调度状态：{scheduler?.running ? `运行中（每 ${scheduler.interval_s ?? 300}s，已跑 ${scheduler.runs ?? 0} 次）` : "已停止"}
                </p>
                <ul className="mt-2 space-y-1.5">
                  {notifications.length === 0 ? <li className="text-micro text-ink-3">暂无通知</li> : notifications.map((n) => (
                    <li key={n.id} className="flex items-center gap-2 rounded-control border border-rule bg-canvas/40 px-2.5 py-1.5 text-micro">
                      <span className="font-medium text-ink-2">{n.title}</span>
                      <span className="text-ink-3">{n.channel} · {n.status}</span>
                      {!n.read_at && <button type="button" onClick={() => void act(async () => { await readInsightNotification(n.id); await loadInsights(); })} className="ml-auto text-brand hover:underline">标记已读</button>}
                    </li>
                  ))}
                </ul>
              </Panel>
            </div>
          )}

          {tab === "data-quality" && (
            <div className="space-y-4">
              <Panel title="数据画像">
                <textarea value={rowsText} onChange={(e) => setRowsText(e.target.value)} rows={3} aria-label="数据行 JSON" className="w-full resize-none rounded-control border border-rule bg-paper px-2.5 py-2 font-mono text-micro outline-none focus:border-brand" />
                <button type="button" onClick={() => void act(async () => { const rows = JSON.parse(rowsText) as Record<string, unknown>[]; setProfile(await profileDataQuality({ rows, table: "sample" })); })} className="da-brand-btn mt-2 h-8 px-3 text-micro font-medium">生成画像</button>
                {profile && (
                  <div className="mt-3 grid gap-2 sm:grid-cols-3">
                    <div className="rounded-control border border-rule bg-canvas/50 p-3 text-micro"><p className="text-ink-3">行数</p><p className="text-title font-semibold text-ink">{profile.row_count}</p></div>
                    <div className="rounded-control border border-rule bg-canvas/50 p-3 text-micro"><p className="text-ink-3">重复行</p><p className="text-title font-semibold text-ink">{profile.duplicate_rows}</p></div>
                    <div className="rounded-control border border-rule bg-canvas/50 p-3 text-micro"><p className="text-ink-3">新鲜度（天）</p><p className="text-title font-semibold text-ink">{profile.freshness_days ?? "—"}</p></div>
                    <div className="sm:col-span-3">
                      <ul className="space-y-1 text-micro text-ink-2">
                        {profile.columns.map((c) => <li key={c.name}>· {c.name}：空值率 {Math.round(c.null_rate * 100)}%，distinct {c.distinct}</li>)}
                      </ul>
                    </div>
                  </div>
                )}
              </Panel>
              <Panel title="Schema Drift">
                <textarea value={driftText} onChange={(e) => setDriftText(e.target.value)} rows={3} aria-label="Schema JSON" className="w-full resize-none rounded-control border border-rule bg-paper px-2.5 py-2 font-mono text-micro outline-none focus:border-brand" />
                <button type="button" onClick={() => void act(async () => { const parsed = JSON.parse(driftText) as { expected: Record<string, string[]>; actual: Record<string, string[]> }; setDrift(await checkSchemaDrift(parsed.expected, parsed.actual)); })} className="da-brand-btn mt-2 h-8 px-3 text-micro font-medium">检查漂移</button>
                {drift && (
                  <p className={`mt-2 text-small ${drift.drifted ? "text-danger" : "text-verified"}`}>
                    {drift.drifted ? `检测到漂移：${drift.tables.map((t) => `${t.table}(+${t.added_columns.join(",")} -${t.removed_columns.join(",")})`).join("；")}` : "无 schema 漂移"}
                  </p>
                )}
              </Panel>
            </div>
          )}

          {tab === "perf" && (
            <div className="space-y-4">
              <Panel title="性能基线" right={<button type="button" onClick={() => void loadPerf()} className="da-btn-secondary h-8 px-2.5 text-micro">重新测量</button>}>
                {baseline ? (
                  <div className="overflow-x-auto">
                    <table className="w-full text-small">
                      <thead>
                        <tr className="border-b border-rule text-left text-micro text-ink-3">
                          <th className="py-2">项目</th><th>次数</th><th>平均 ms</th><th>P95 ms</th><th>状态</th>
                        </tr>
                      </thead>
                      <tbody>
                        {baseline.results.map((r) => (
                          <tr key={r.name} className="border-b border-rule/60">
                            <td className="py-2 font-mono text-micro text-ink-2">{r.name}</td>
                            <td className="text-micro">{r.iterations}</td>
                            <td className="text-micro tabular-nums">{r.avg_ms}</td>
                            <td className="text-micro tabular-nums">{r.p95_ms}</td>
                            <td className={`text-micro ${r.ok ? "text-verified" : "text-danger"}`}>{r.ok ? "OK" : r.error}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : <p className="text-small text-ink-3">正在测量…</p>}
              </Panel>
              <Panel title="可观测性">
                {observability ? (
                  <div className="grid gap-2 sm:grid-cols-2">
                    {Object.entries(observability.spans).map(([name, s]) => (
                      <div key={name} className="rounded-control border border-rule bg-canvas/50 p-3 text-micro">
                        <p className="font-mono text-ink-2">{name}</p>
                        <p className="mt-1 text-ink-3">count {s.count} · errors {s.errors} · avg {s.avg_ms}ms · p95 {s.p95_ms}ms</p>
                      </div>
                    ))}
                  </div>
                ) : <p className="text-small text-ink-3">暂无 span 数据</p>}
              </Panel>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
