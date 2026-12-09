// Report: renders Markdown directly, unwraps JSON envelope, degraded state
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, cleanup, within } from "@testing-library/react";
import { Report } from "./Report";

const MARKDOWN = `# 营收分析

| 渠道 | 营收 |
|------|------|
| 线上 | 100 |
| 线下 | 80 |

总营收 180 万元。
`;

// Report 只接受 content / markdown / text / report 字段
const JSON_ENVELOPE = JSON.stringify({
  content: "# 营收分析\n\n| 渠道 | 营收 |\n|------|------|\n| 线上 | 100 |\n\n总营收 100 万元。",
  status_code: 0,
});

const JSON_DEGRADED = JSON.stringify({ __markdown__: true, status_code: 0, ts: 1 });

describe("Report", () => {
  beforeEach(() => cleanup());

  it("Markdown 直接传入：渲染为 <h1> 与 <table>", () => {
    render(<Report raw={MARKDOWN} />);
    expect(screen.getByRole("heading", { level: 1, name: "营收分析" })).toBeInTheDocument();
    const table = screen.getByRole("table");
    expect(within(table).getByText("线上")).toBeInTheDocument();
    expect(within(table).getByText("100")).toBeInTheDocument();
  });

  it("JSON 包膜：自动解析 content 字段后渲染", () => {
    render(<Report raw={JSON_ENVELOPE} />);
    expect(screen.getByRole("heading", { level: 1, name: "营收分析" })).toBeInTheDocument();
  });

  it("JSON 仅有 __markdown__ 信号：降级为友好提示", () => {
    render(<Report raw={JSON_DEGRADED} />);
    // degraded 节点同时渲染 h 级别的"报告未生成"与段落说明
    expect(screen.getByText("报告未生成")).toBeInTheDocument();
    expect(screen.getByText(/请稍后重试/)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { level: 1 })).toBeNull();
  });

  it("空 / 空白字符串：降级提示", () => {
    render(<Report raw={"   "} />);
    expect(screen.getByText("报告未生成")).toBeInTheDocument();
  });

  it("不可解析的 JSON 字符串：按纯文本渲染", () => {
    render(<Report raw={"plain text not json"} />);
    expect(screen.getByText(/plain text not json/)).toBeInTheDocument();
  });

  it("有 sessionId 时：渲染 FeedbackWidget", () => {
    render(<Report raw={MARKDOWN} sessionId="sess-1" />);
    expect(screen.getByText(/这个分析结果对你有帮助吗/)).toBeInTheDocument();
  });

  it("无 sessionId 时：不渲染 FeedbackWidget", () => {
    render(<Report raw={MARKDOWN} />);
    expect(screen.queryByText(/这个分析结果对你有帮助吗/)).toBeNull();
  });

  // 回归：行内代码的哨兵含换行时，`| 事实表 | `fact_sales`（销售额、数量） |`
  // 会被劈成三行，导致列错位 + 多出一条孤立的 `---` 行。
  it("表格单元格内含行内代码：整行不被劈开，无孤立分隔行", () => {
    const md = [
      "## 当前已声明的可分析结构",
      "",
      "| 分析维度 | 事实表 |",
      "|---|---|",
      "| 事实表 | `fact_sales`（销售额、数量） |",
      "| 区域维 | `dim_region`（区域） |",
      "| 产品维 | `dim_product`（品类） |",
      "| 渠道维 | `dim_channel`（渠道） |",
    ].join("\n");

    render(<Report raw={md} />);

    const rows = screen.getAllByRole("row");
    // 表头 + 4 个数据行
    expect(rows).toHaveLength(5);

    // 每行列数必须一致（表头 2 列 + 数据行 2 列）
    rows.forEach((row, idx) => {
      const role = idx === 0 ? "columnheader" : "cell";
      expect(within(row).getAllByRole(role).length).toBe(2);
    });

    // 关键单元格：行内代码与括号说明在同一个 td 内
    const cells = screen.getAllByRole("cell");
    const factCell = cells.find((c) => c.textContent?.includes("fact_sales"));
    expect(factCell).toBeDefined();
    expect(factCell?.textContent).toContain("（销售额、数量）");

    // 不允许出现孤立的 `---` 数据行
    const orphanSep = rows.filter(
      (row) =>
        within(row).queryAllByRole("cell").length === 0 &&
        /^-{3,}$/.test(row.textContent?.trim() ?? ""),
    );
    expect(orphanSep).toHaveLength(0);
  });

  // 回归：全局把 `<br>` 替换成 `\n` 会把表格行劈开；
  // 正确做法是在组件层还原成真正的 <br/> 元素。
  it("表格单元格内含 <br>：整行不被劈开，单元格内保留换行", () => {
    const md = [
      "| 指标 | 说明 |",
      "|---|---|",
      "| 营收 | 线上 + 线下<br>含税 |",
    ].join("\n");

    render(<Report raw={md} />);

    const rows = screen.getAllByRole("row");
    expect(rows).toHaveLength(2);

    const cell = screen.getByText(/线上 \+ 线下/);
    expect(cell.querySelector("br")).not.toBeNull();
  });
});
