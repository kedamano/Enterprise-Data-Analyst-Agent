import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, cleanup, waitFor } from "@testing-library/react";
import { LeadView } from "./LeadView";
import { RearviewView } from "./RearviewView";
import { SwarmView } from "./SwarmView";
import { PluginsView } from "./PluginsView";
import { TeamView } from "./TeamView";
import {
  addSwarmMember,
  checkSwarmStall,
  createLead,
  createSwarm,
  createSwarmChannel,
  createWorkspace,
  fetchFootprints,
  fetchLead,
  fetchLeads,
  fetchPlugins,
  fetchRearviewStats,
  fetchSwarm,
  fetchSwarms,
  fetchWorkspaces,
  invokePlugin,
  postSwarm,
  togglePlugin,
} from "@/lib/api";

vi.mock("@/lib/api", () => ({
  fetchLeads: vi.fn(),
  fetchLead: vi.fn(),
  createLead: vi.fn(),
  confirmLead: vi.fn(),
  deleteLead: vi.fn(),
  answerLeadThread: vi.fn(),
  runLeadThread: vi.fn(),
  fetchRearviewStats: vi.fn(),
  fetchFootprints: vi.fn(),
  freezeRearview: vi.fn(),
  exportRearview: vi.fn(),
  fetchSwarms: vi.fn(),
  fetchSwarm: vi.fn(),
  createSwarm: vi.fn(),
  addSwarmMember: vi.fn(),
  createSwarmChannel: vi.fn(),
  postSwarm: vi.fn(),
  checkSwarmStall: vi.fn(),
  deleteSwarm: vi.fn(),
  fetchPlugins: vi.fn(),
  installPlugin: vi.fn(),
  togglePlugin: vi.fn(),
  deletePlugin: vi.fn(),
  invokePlugin: vi.fn(),
  fetchWorkspaces: vi.fn(),
  createWorkspace: vi.fn(),
  addTeamMember: vi.fn(),
  removeTeamMember: vi.fn(),
  submitTeam: vi.fn(),
  reviewTeamSubmission: vi.fn(),
  deleteWorkspace: vi.fn(),
  fetchTeamActivity: vi.fn(),
  addTeamComment: vi.fn(),
  assignTeamSubmission: vi.fn(),
  teamHeartbeat: vi.fn(),
}));

const lead = {
  id: "lead_1",
  title: "周度经营主管",
  goal: "分析各区域营收",
  active: true,
  board_id: "b_1",
  status: "running",
  plan_status: "draft",
  plan_source: "rules",
  threads: [
    {
      card_id: "c_1",
      n: 1,
      title: "各区域营收：核心指标与趋势",
      brief: "来自主管目标",
      state: "running",
      last_reply: "",
      needs_you: false,
      error: "",
      updated_at: 1,
    },
  ],
  digest: "主管汇总：周度经营主管\n## 进行中\n- 各区域营收：核心指标与趋势（running）",
  created_at: 1,
  updated_at: 1,
};

const swarm = {
  id: "sw_1",
  title: "双十一复盘",
  task: "分析流量与转化",
  channels: [{ name: "main", description: "主频道", archived: false, created_at: 1 }],
  members: [
    { name: "coordinator", role: "coordinator", status: "idle", parent: "", done: false, last_seen: 1, joined_at: 1 },
    { name: "alpha", role: "worker", status: "working", parent: "", done: false, last_seen: 1, joined_at: 1 },
  ],
  posts: [
    { seq: 1, agent: "coordinator", text: "任务简报：分析流量与转化", time: 1, channel: "main", to: [], all: false, kind: "brief", refs: [] },
  ],
  plan: {},
  stall_count: 0,
  last_stall_at: 0,
  created_at: 1,
  updated_at: 1,
};

const plugin = {
  id: "diagnostic-skill",
  name: "诊断分析 Skill",
  version: "1.0.0",
  description: "诊断清单",
  author: "EDA",
  type: "skill",
  entry: "builtin:diagnostic",
  permissions: ["analysis:read"],
  config: {},
  enabled: true,
  source: "builtin",
  path: "",
  created_at: 1,
  updated_at: 1,
};

const workspace = {
  id: "team_1",
  name: "经营分析团队",
  description: "",
  members: [
    { id: "m_1", name: "alice", role: "owner", email: "", joined_at: 1 },
    { id: "m_2", name: "bob", role: "editor", email: "", joined_at: 1 },
  ],
  submissions: [],
  created_at: 1,
  updated_at: 1,
};

describe("Alma views", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    cleanup();
    vi.mocked(fetchLeads).mockResolvedValue({ leads: [lead] });
    vi.mocked(fetchLead).mockResolvedValue({ lead });
    vi.mocked(createLead).mockResolvedValue({ lead });
    vi.mocked(fetchRearviewStats).mockResolvedValue({
      total: 3,
      by_mark: { "✓": 2, "!": 0, "?": 1 },
      by_kind: { board: 3 },
      by_waypoint: { turn: 3 },
      recent: [],
    });
    vi.mocked(fetchFootprints).mockResolvedValue({
      footprints: [
        { id: "rv_1", at: "2026-12-26T01:00Z", chain: ["turn", "task", "provider"], mark: "✓", kind: "board" },
      ],
    });
    vi.mocked(fetchSwarms).mockResolvedValue({ swarms: [swarm] });
    vi.mocked(fetchSwarm).mockResolvedValue({ swarm });
    vi.mocked(createSwarm).mockResolvedValue({ swarm });
    vi.mocked(addSwarmMember).mockResolvedValue({ member: swarm.members[1] });
    vi.mocked(createSwarmChannel).mockResolvedValue({ channel: swarm.channels[0] });
    vi.mocked(postSwarm).mockResolvedValue({ post: swarm.posts[0] });
    vi.mocked(checkSwarmStall).mockResolvedValue({ post: null });
    vi.mocked(fetchPlugins).mockResolvedValue({ plugins: [plugin] });
    vi.mocked(togglePlugin).mockResolvedValue({ plugin: { ...plugin, enabled: false } });
    vi.mocked(invokePlugin).mockResolvedValue({
      plugin: "diagnostic-skill",
      type: "skill",
      result: { steps: ["a", "b", "c"] },
      context: {},
    });
    vi.mocked(fetchWorkspaces).mockResolvedValue({ workspaces: [workspace] });
    vi.mocked(createWorkspace).mockResolvedValue({ workspace });
  });

  it("LeadView 渲染主管摘要与线程", async () => {
    render(<LeadView />);
    expect(await screen.findByText("周度经营主管")).toBeInTheDocument();
    expect(await screen.findByText(/主管汇总/)).toBeInTheDocument();
    expect(screen.getByText("各区域营收：核心指标与趋势")).toBeInTheDocument();
  });

  it("LeadView 提交经营问题调用 createLead", async () => {
    render(<LeadView />);
    const input = await screen.findByLabelText("经营问题");
    fireEvent.change(input, { target: { value: "分析渠道订单" } });
    fireEvent.click(screen.getByRole("button", { name: /交给主管/ }));
    await waitFor(() => expect(createLead).toHaveBeenCalled());
  });

  it("RearviewView 渲染统计与足迹链", async () => {
    render(<RearviewView />);
    expect(await screen.findByText("turn › task › provider")).toBeInTheDocument();
    expect(screen.getByText("总足迹")).toBeInTheDocument();
  });

  it("SwarmView 渲染协作板并发送帖子", async () => {
    render(<SwarmView />);
    expect(await screen.findByText("双十一复盘")).toBeInTheDocument();
    const input = await screen.findByLabelText("帖子内容");
    fireEvent.change(input, { target: { value: "@alpha 请分析流量" } });
    fireEvent.click(screen.getByRole("button", { name: /发送/ }));
    await waitFor(() => expect(postSwarm).toHaveBeenCalled());
  });

  it("PluginsView 渲染内置插件并切换启用状态", async () => {
    render(<PluginsView />);
    expect(await screen.findByText("诊断分析 Skill")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "停用" }));
    await waitFor(() => expect(togglePlugin).toHaveBeenCalledWith("diagnostic-skill", false));
  });

  it("TeamView 渲染团队与成员", async () => {
    render(<TeamView />);
    expect((await screen.findAllByText("经营分析团队")).length).toBeGreaterThan(0);
    expect(screen.getByText(/alice/)).toBeInTheDocument();
  });
});
