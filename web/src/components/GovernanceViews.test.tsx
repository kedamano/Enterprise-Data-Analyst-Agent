import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, cleanup, waitFor } from "@testing-library/react";
import { SupportView } from "./SupportView";
import { GovernanceView } from "./GovernanceView";
import {
  addSupportEvidence,
  closeSupportSession,
  confirmSupportEvidence,
  fetchAlertRules,
  fetchGovernanceConflicts,
  fetchGovernanceMetrics,
  fetchGovernanceStats,
  fetchInsightDigest,
  fetchObservability,
  fetchPerfBaseline,
  fetchGovernanceHistory,
  fetchGovernanceImpact,
  fetchQualityCases,
  fetchQualityStats,
  runQualityEvalRegression,
  sendSupportMessage,
  startSupportSession,
  validateGovernanceMetric,
} from "@/lib/api";

vi.mock("@/lib/api", () => ({
  startSupportSession: vi.fn(),
  sendSupportMessage: vi.fn(),
  addSupportEvidence: vi.fn(),
  confirmSupportEvidence: vi.fn(),
  closeSupportSession: vi.fn(),
  fetchGovernanceMetrics: vi.fn(),
  fetchGovernanceStats: vi.fn(),
  fetchGovernanceConflicts: vi.fn(),
  upsertGovernanceMetric: vi.fn(),
  submitGovernanceMetric: vi.fn(),
  approveGovernanceMetric: vi.fn(),
  rejectGovernanceMetric: vi.fn(),
  fetchQualityStats: vi.fn(),
  fetchQualityCases: vi.fn(),
  syncQualityCases: vi.fn(),
  resolveQualityCase: vi.fn(),
  runQualityRegression: vi.fn(),
  fetchAlertRules: vi.fn(),
  fetchInsightDigest: vi.fn(),
  createAlertRule: vi.fn(),
  scanInsights: vi.fn(),
  fetchWeeklyReport: vi.fn(),
  profileDataQuality: vi.fn(),
  checkSchemaDrift: vi.fn(),
  fetchPerfBaseline: vi.fn(),
  fetchObservability: vi.fn(),
  validateGovernanceMetric: vi.fn(),
  fetchGovernanceHistory: vi.fn(),
  rollbackGovernanceMetric: vi.fn(),
  fetchGovernanceImpact: vi.fn(),
  exportGovernancePack: vi.fn(),
  importGovernancePack: vi.fn(),
  runQualityEvalRegression: vi.fn(),
  exportQualityEvalSet: vi.fn(),
  fetchInsightSchedulerStatus: vi.fn(),
  startInsightScheduler: vi.fn(),
  stopInsightScheduler: vi.fn(),
  runInsightScheduler: vi.fn(),
  fetchInsightNotifications: vi.fn(),
  readInsightNotification: vi.fn(),
}));

const session = {
  id: "sup_1",
  created_at: 1,
  last_active: 1,
  expires_at: 2,
  closed: false,
  messages: [
    { role: "assistant", text: "你好，我是零权限使用助手", blocked: false, warning: "", at: 1 },
  ],
  evidence: [],
};

describe("SupportView", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    cleanup();
    vi.mocked(startSupportSession).mockResolvedValue({ session });
    vi.mocked(sendSupportMessage).mockResolvedValue({
      session: {
        ...session,
        messages: [
          ...session.messages,
          { role: "user", text: "任务板怎么用", blocked: false, warning: "", at: 2 },
          { role: "assistant", text: "在分析任务板把问题拆成任务卡", blocked: false, warning: "", at: 3 },
        ],
      },
    });
    vi.mocked(addSupportEvidence).mockResolvedValue({
      evidence: { id: "ev_1", kind: "version", preview: "v0.1.0", confirmed: false, created_at: 1 },
    });
    vi.mocked(confirmSupportEvidence).mockResolvedValue({
      evidence: { id: "ev_1", kind: "version", preview: "v0.1.0", confirmed: true, created_at: 1 },
    });
    vi.mocked(closeSupportSession).mockResolvedValue(undefined);
  });

  it("开始会话并发送问题", async () => {
    render(<SupportView />);
    fireEvent.click(screen.getAllByRole("button", { name: /开始会话/ })[0]);
    expect(await screen.findByText("你好，我是零权限使用助手")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("支持问题"), { target: { value: "任务板怎么用" } });
    fireEvent.click(screen.getByRole("button", { name: /发送/ }));
    await waitFor(() => expect(sendSupportMessage).toHaveBeenCalledWith("sup_1", "任务板怎么用"));
    expect(await screen.findByText("在分析任务板把问题拆成任务卡")).toBeInTheDocument();
  });
});

describe("GovernanceView", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    cleanup();
    vi.mocked(fetchGovernanceMetrics).mockResolvedValue({
      metrics: [
        {
          metric: "region_revenue",
          display_name: "区域营收",
          description: "",
          sql_template: "SELECT region, SUM(amount) FROM orders GROUP BY region",
          parameters: [],
          allowed_dimensions: [],
          synonyms: [],
          join_keys: [],
          grain: "",
          unit: "",
          period_type: "",
          owner: "alice",
          version: "1.0",
          status: "draft",
          lineage: [],
          review_note: "",
          updated_at: "",
          created_at: 1,
        },
      ],
    });
    vi.mocked(fetchGovernanceStats).mockResolvedValue({ total: 1, by_status: { draft: 1 }, conflicts: 0, owners: 1 });
    vi.mocked(fetchGovernanceConflicts).mockResolvedValue({ conflicts: [] });
    vi.mocked(fetchQualityStats).mockResolvedValue({
      total: 1,
      by_status: { open: 1 },
      by_source: { feedback: 1 },
      regression: { total: 1, resolved: 0, with_expected: 1, pass_rate: 0, threshold: 0.8, passed: false },
    });
    vi.mocked(fetchQualityCases).mockResolvedValue({ cases: [] });
    vi.mocked(fetchAlertRules).mockResolvedValue({ rules: [] });
    vi.mocked(fetchInsightDigest).mockResolvedValue({ open: 0, by_severity: {}, text: "主动洞察：0 条待处理", insights: [] });
    vi.mocked(fetchPerfBaseline).mockResolvedValue({
      generated_at: 1,
      python: "3.12",
      platform: "test",
      iterations: 1,
      results: [{ name: "boards.list", iterations: 1, avg_ms: 1, min_ms: 1, max_ms: 1, p95_ms: 1, ok: true, error: "" }],
      observability: { spans: {}, total_spans: 0, total_errors: 0 },
    });
    vi.mocked(fetchObservability).mockResolvedValue({ spans: {}, total_spans: 0, total_errors: 0 });
  });

  it("渲染语义治理指标目录", async () => {
    render(<GovernanceView />);
    expect(await screen.findByText("区域营收")).toBeInTheDocument();
    expect(screen.getByText("指标总数")).toBeInTheDocument();
  });

  it("切换到质量闭环 tab 加载反馈案例", async () => {
    render(<GovernanceView />);
    await screen.findByText("区域营收");
    fireEvent.click(screen.getByRole("button", { name: /质量闭环/ }));
    await waitFor(() => expect(fetchQualityStats).toHaveBeenCalled());
    expect((await screen.findAllByText("反馈案例")).length).toBeGreaterThan(0);
  });

  it("校验指标并展示历史与影响面", async () => {
    vi.mocked(validateGovernanceMetric).mockResolvedValue({ ok: true, violations: [] });
    vi.mocked(fetchGovernanceHistory).mockResolvedValue({ metric: "region_revenue", history: [{ version: "1.0", at: "2026-12-26", actor: "alice" }] });
    vi.mocked(fetchGovernanceImpact).mockResolvedValue({ metric: "region_revenue", upstream: ["orders"], downstream: ["gmv"] });
    render(<GovernanceView />);
    await screen.findByText("区域营收");
    fireEvent.click(screen.getByRole("button", { name: "校验/历史" }));
    expect(await screen.findByText("SQL 校验")).toBeInTheDocument();
    expect(await screen.findByText("v1.0 · alice")).toBeInTheDocument();
    expect(screen.getByText(/下游：gmv/)).toBeInTheDocument();
  });

  it("质量闭环可跑评测回归", async () => {
    vi.mocked(runQualityEvalRegression).mockResolvedValue({ mode: "mock", cases: 5, pass_rate: 1, threshold: 0.8, passed: true, gates_ok: true });
    render(<GovernanceView />);
    await screen.findByText("区域营收");
    fireEvent.click(screen.getByRole("button", { name: /质量闭环/ }));
    await screen.findAllByText("反馈案例");
    fireEvent.click(screen.getByRole("button", { name: "评测回归" }));
    expect(await screen.findByText(/评测回归（mock）/)).toBeInTheDocument();
  });
});
