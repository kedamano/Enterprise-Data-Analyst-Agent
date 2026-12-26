import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, cleanup, waitFor } from "@testing-library/react";
import { AssumptionLedger } from "./AssumptionLedger";
import { correctSemanticMetric } from "@/lib/api";

vi.mock("@/lib/api", () => ({
  correctSemanticMetric: vi.fn(),
}));

const semantic = {
  metric: "region_revenue",
  display_name: "区域营收",
  description: "按区域汇总销售收入",
  unit: "元",
  grain: "region",
  period_type: "累计",
  owner: "数据治理组",
  version: "1.2",
  matched_score: 3,
  matched_terms: ["区域营收"],
};

describe("AssumptionLedger", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    cleanup();
  });

  it("展示命中口径、治理元数据与假设", () => {
    render(
      <AssumptionLedger
        semantic={semantic}
        assumptions={["时间范围自动推断为最近可用区间"]}
      />,
    );
    expect(screen.getByText("口径与假设")).toBeInTheDocument();
    expect(screen.getByText("区域营收")).toBeInTheDocument();
    expect(screen.getByText("region_revenue")).toBeInTheDocument();
    expect(screen.getByText("v1.2")).toBeInTheDocument();
    expect(screen.getByText("维护人 数据治理组")).toBeInTheDocument();
    expect(screen.getByText("时间范围自动推断为最近可用区间")).toBeInTheDocument();
  });

  it("无口径且无假设时不渲染", () => {
    const { container } = render(<AssumptionLedger assumptions={[]} />);
    expect(container.firstChild).toBeNull();
  });

  it("提交口径纠正并提示已记录", async () => {
    vi.mocked(correctSemanticMetric).mockResolvedValue({
      ok: true,
      metric: "region_revenue",
      correction: "营收不含退款",
    });
    render(<AssumptionLedger semantic={semantic} sessionId="s1" question="各区域营收" />);

    fireEvent.click(screen.getByRole("button", { name: /纠正口径/ }));
    const input = screen.getByLabelText("口径纠正");
    fireEvent.change(input, { target: { value: "营收不含退款" } });
    fireEvent.click(screen.getByRole("button", { name: /保存纠正/ }));

    await waitFor(() => {
      expect(correctSemanticMetric).toHaveBeenCalledWith(
        "region_revenue",
        "营收不含退款",
        { question: "各区域营收", sessionId: "s1" },
      );
    });
    expect(await screen.findByText(/已记录口径纠正/)).toBeInTheDocument();
  });
});
