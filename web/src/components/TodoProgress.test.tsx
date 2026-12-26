import { describe, it, expect, beforeEach } from "vitest";
import { render, screen, cleanup } from "@testing-library/react";
import { TodoProgress, latestTodos } from "./TodoProgress";
import type { AgentEvent } from "@/lib/api";

const events = [
  {
    status: "EXECUTE",
    message: "",
    todos: [
      { content: "核对口径", status: "completed" },
      { content: "取数", status: "in_progress" },
      { content: "写报告", status: "pending" },
    ],
  },
  {
    status: "EXECUTE",
    message: "",
    todos: [
      { content: "核对口径", status: "completed" },
      { content: "取数", status: "completed" },
      { content: "写报告", status: "in_progress" },
    ],
  },
] as AgentEvent[];

describe("TodoProgress", () => {
  beforeEach(() => cleanup());

  it("renders the latest todo list and progress count", () => {
    render(<TodoProgress events={events} />);
    expect(screen.getByTestId("todo-progress")).toBeInTheDocument();
    expect(screen.getByText("2/3")).toBeInTheDocument();
    expect(screen.getByText("写报告")).toBeInTheDocument();
  });

  it("latestTodos picks the last non-empty list", () => {
    expect(latestTodos(events).map((t) => t.status)).toEqual([
      "completed",
      "completed",
      "in_progress",
    ]);
    expect(latestTodos([])).toEqual([]);
  });

  it("renders nothing without todos", () => {
    const { container } = render(<TodoProgress events={[{ status: "INIT", message: "" }]} />);
    expect(container.firstChild).toBeNull();
  });
});
