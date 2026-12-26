import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, cleanup } from "@testing-library/react";
import { PlanEditor } from "./PlanEditor";
import type { AnalysisPlan } from "@/lib/api";

const plan: AnalysisPlan = {
  goal: "按区域汇总营收",
  steps: [
    {
      id: "step_1",
      objective: "取区域营收",
      action: "执行 SQL 聚合",
      tool: "sql_query",
    },
  ],
};

describe("PlanEditor", () => {
  beforeEach(() => cleanup());

  it("默认折叠，点击后展示步骤", () => {
    render(<PlanEditor plan={plan} />);
    expect(screen.getByText("分析计划")).toBeInTheDocument();
    expect(screen.queryByLabelText("第 1 步目标")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: /分析计划/ }));
    expect(screen.getByLabelText("第 1 步目标")).toHaveValue("取区域营收");
  });

  it("编辑目标后按修改后的计划重跑", () => {
    const onRerun = vi.fn();
    render(<PlanEditor plan={plan} onRerun={onRerun} />);
    fireEvent.click(screen.getByRole("button", { name: /分析计划/ }));

    fireEvent.change(screen.getByLabelText("第 1 步目标"), {
      target: { value: "按区域汇总净营收" },
    });
    fireEvent.click(screen.getByRole("button", { name: /按此计划重新分析/ }));

    expect(onRerun).toHaveBeenCalledTimes(1);
    expect(onRerun.mock.calls[0][0].steps[0].objective).toBe("按区域汇总净营收");
  });

  it("支持添加与删除步骤", () => {
    render(<PlanEditor plan={plan} />);
    fireEvent.click(screen.getByRole("button", { name: /分析计划/ }));

    fireEvent.click(screen.getByRole("button", { name: /添加步骤/ }));
    expect(screen.getByLabelText("第 2 步目标")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "删除第 2 步" }));
    expect(screen.queryByLabelText("第 2 步目标")).toBeNull();
  });
});
