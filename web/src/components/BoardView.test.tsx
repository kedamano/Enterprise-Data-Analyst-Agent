import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, cleanup, waitFor } from "@testing-library/react";
import { BoardView } from "./BoardView";
import { fetchBoards, fetchBoard, runBoardCard } from "@/lib/api";

vi.mock("@/lib/api", () => ({
  fetchBoards: vi.fn(),
  fetchBoard: vi.fn(),
  createBoard: vi.fn(),
  createBoardCard: vi.fn(),
  updateBoard: vi.fn(),
  updateBoardCard: vi.fn(),
  deleteBoardCard: vi.fn(),
  runBoardCard: vi.fn(),
  answerBoardCard: vi.fn(),
  reviewBoardCard: vi.fn(),
}));

const board = {
  id: "b_1",
  name: "周度经营分析",
  description: "经营任务",
  parallel: 1,
  auto_run: false,
  cards: [],
  counts: { todo: 1, doing: 0, review: 0, done: 0, needs_you: 0 },
  created_at: 1,
  updated_at: 1,
};

const card = {
  id: "c_1",
  title: "各区域营收",
  body: "按区域汇总",
  column: "todo" as const,
  order: 0,
  session_id: "",
  status: "idle",
  needs_you: false,
  last_reply: "",
  report: "",
  error: "",
  created_at: 1,
  updated_at: 1,
};

describe("BoardView", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    cleanup();
    vi.mocked(fetchBoards).mockResolvedValue({ boards: [board] });
    vi.mocked(fetchBoard).mockResolvedValue({ board, cards: [card] });
    vi.mocked(runBoardCard).mockResolvedValue({ card: { ...card, status: "running" } });
  });

  it("渲染四列看板与任务卡", async () => {
    render(<BoardView />);
    expect(await screen.findByText("各区域营收")).toBeInTheDocument();
    expect(screen.getByText("待办")).toBeInTheDocument();
    expect(screen.getByText("进行中")).toBeInTheDocument();
    expect(screen.getByText("待验收")).toBeInTheDocument();
    expect(screen.getByText("完成")).toBeInTheDocument();
  });

  it("点击开始分析调用 runBoardCard", async () => {
    render(<BoardView />);
    const btn = await screen.findByRole("button", { name: /开始分析/ });
    fireEvent.click(btn);
    await waitFor(() => {
      expect(runBoardCard).toHaveBeenCalledWith("c_1");
    });
  });
});
