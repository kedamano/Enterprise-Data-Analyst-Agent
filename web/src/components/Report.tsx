import { FeedbackWidget } from "./FeedbackWidget";
import { Markdown, type ChartSpecMap } from "./Markdown";
import { useEffect, useState } from "react";
import {
  fetchReportViz,
  type ChartSpec,
  type ReportVizChart,
  type ReportVizResponse,
} from "@/lib/api";

/**
 * 剥离报告里**所有** `## 图表` 区段（从图表标题到下一个同级/更高级标题）。
 *
 * 旧 checkpoint 常带**两组**图表标题，且 alt 是英文字段名
 * （`![total_rev（按region_name）](...)`）——业务读者看不懂，还会和内嵌图重复。
 * 渲染前统一剥掉，交由下方按结构化 spec 重建一个中文图段。
 */
function stripChartSections(md: string): string {
  const out: string[] = [];
  let skipping = false;
  let skipLevel = 0;
  for (const line of md.split("\n")) {
    const m = /^\s*(#{1,6})\s+/.exec(line);
    if (skipping) {
      if (m && m[1].length <= skipLevel) skipping = false;
      else continue;
    }
    if (/^\s*#{1,6}\s*图表\s*$/.test(line)) {
      skipping = true;
      skipLevel = (/^\s*(#+)/.exec(line)?.[1] ?? "#").length;
      continue;
    }
    out.push(line);
  }
  return out.join("\n").replace(/\n{3,}/g, "\n\n").trimEnd();
}

/** 数据键不是业务词——轴名/标题里的 label/value 一律视为缺失。 */
const RAW_KEY = /^(label|value|x|y|data|category|name|series)$/i;

function chartDisplayTitle(c: ReportVizChart): string {
  const spec = c.chart_spec as ChartSpec | undefined;
  const dx = spec?.display?.x?.trim();
  const dy = spec?.display?.y?.trim();
  if (dy && dx) return `${dy}（按${dx}）`;
  if (dy) return dy;
  const t = (c.title ?? "").trim();
  if (t && !RAW_KEY.test(t)) return t;
  return "分析图表";
}

/**
 * 用后端结构化图表重建**一个**中文 `## 图表` 段。没有 spec 时沿用报告自带的
 * 图引用（已被 stripChartSections 剥掉的旧段不再还原），避免空段。
 */
function buildChartSection(charts: ReportVizChart[]): string {
  const lines: string[] = [];
  for (const c of charts) {
    if (!c.url) continue;
    const alt = chartDisplayTitle(c).replace(/[[\]]/g, "");
    lines.push(`![${alt}](${c.url})`);
    lines.push("");
  }
  return lines.length ? `\n## 图表\n\n${lines.join("\n")}` : "";
}

/**
 * 报告归一化：
 *  - 后端 reporter 的真实输出是 Markdown 字符串
 *  - 某些路径（MockLLM 信号、JSON 双重序列化等）会发来形如 `{"__markdown__": true}` 的
 *    "信号包"，无实质内容——这种渲染前必须降级到友好提示，绝不能让原始 JSON 字面量
 *    泄露到 UI 上。
 *  - 容忍两种 JSON 包装：① 仅含 `__markdown__: true` 信号；② 包了 Markdown 文本字段。
 */
function unwrapReport(raw: string): { content: string; degraded: boolean } {
  const text = (raw ?? "").trim();
  if (!text) return { content: "", degraded: true };

  // 仅在文本像 JSON 时才尝试解析（避免把 `# 标题` 当 JSON 解析）
  const looksJson = text.startsWith("{") && text.endsWith("}");
  if (!looksJson) return { content: raw, degraded: false };

  try {
    const obj = JSON.parse(text);
    if (obj && typeof obj === "object") {
      // 仅信号、无实质内容
      if (
        Object.keys(obj).length <= 3 &&
        "__markdown__" in obj &&
        !obj.content &&
        !obj.markdown &&
        !obj.text &&
        !obj.report
      ) {
        return { content: "", degraded: true };
      }
      // 包了 Markdown 内容字段 → 取出
      const inner =
        obj.content ?? obj.markdown ?? obj.text ?? obj.report ?? null;
      if (typeof inner === "string" && inner.trim().length > 0) {
        return { content: inner, degraded: false };
      }
    }
  } catch {
    /* 不是合法 JSON，当成 Markdown */
  }
  return { content: raw, degraded: false };
}

/**
 * 推断"单行连续管道符"里的列数（表头长度）。三个层次：
 *  1. snake_case 前导块（SQL 列名预览，如 channel_id / channel_name）
 *  2. 首个数字单元格出现在 i，则列数 = i - 1（假定首列非数字）
 *  3. 兜底：偶数个单元格 → 对半
 * 无法可靠推断时返回 0，调用方原样保留，避免「越修越坏」。
 */
function inferColCount(cells: string[]): number {
  if (cells.length < 4) return 0;
  const snake = /^[a-z_][a-z0-9_]*$/;
  let lead = 0;
  while (lead < cells.length && snake.test(cells[lead])) lead++;
  if (lead >= 2 && lead < cells.length) return lead;
  const numish = /^[¥$]?-?\d[\d,]*(\.\d+)?%?(万|亿|千|百)?$/;
  for (let i = 3; i < cells.length; i++) {
    if (numish.test(cells[i])) return i - 1;
  }
  if (cells.length % 2 === 0) return cells.length / 2;
  return 0;
}

/**
 * 保护代码内容用的哨兵字符（Unicode 私用区，几乎不会与 LLM 输出撞车）。
 *
 * 关键约束：哨兵**绝不能含换行**。
 * 早期实现用 `\n__CODE_BLOCK_0__\n` 做占位，于是
 *   `| 事实表 | `fact_sales`（销售额、数量） |`
 * 被从中间劈成三行，表格结构当场崩坏；随后"缺分隔线"补偿逻辑又按碎片行
 * 补出一条 `| --- | --- | --- |`，报告里于是多出一行孤零零的 `---`。
 * 同时哨兵也不能含竖线——否则单元格切分会把代码里的 `|` 当成列分隔符。
 */
const GUARD_OPEN = "\uE000";
const GUARD_CLOSE = "\uE001";

/** 把一行管道行切成单元格（消掉首尾管道产生的空串）。 */
function splitCells(line: string): string[] {
  let s = line.trim();
  if (s.startsWith("|")) s = s.slice(1);
  if (s.endsWith("|")) s = s.slice(0, -1);
  if (!s.trim()) return [];
  return s.split("|");
}

/** 是否是「表格行」：以 `|` 开头且至少两列。 */
function isTableRow(line: string): boolean {
  const t = line.trim();
  return t.startsWith("|") && splitCells(t).length >= 2;
}

/** 是否是 GFM 分隔行（`|---|---|` / `|:---:|`）。 */
function isSeparatorRow(line: string): boolean {
  const t = line.trim();
  if (!t.startsWith("|")) return false;
  const cells = splitCells(t);
  return cells.length >= 2 && cells.every((c) => /^:?-+:?$/.test(c.trim()));
}

/** 生成与表头等宽的分隔行。 */
function separatorRow(header: string): string {
  const cols = Math.max(splitCells(header).length, 2);
  return `|${Array(cols).fill(" --- ").join("|")}|`;
}

/**
 * 把 LLM / 工具_digest 里常见的"伪表格"修成标准 GFM 表格：
 *  1. 单行连续管道符：`预览： | a | b | | 1 | 2 | ...`
 *  2. 多行有表头但没分隔线：`| a | b |\n| 1 | 2 |`
 *
 * 处理时保护 fenced code block 内的内容不被破坏。
 */
function normalizeMarkdownTables(md: string): string {
  if (!md) return md;

  // 先把代码内容占位保护起来（哨兵不含换行 / 竖线，见 GUARD_OPEN 注释）
  const codeBlocks: string[] = [];
  const codeSpans: string[] = [];
  const guard = (kind: "blk" | "cod", i: number) =>
    `${GUARD_OPEN}${kind}${i}${GUARD_CLOSE}`;

  // fenced block（整块，含换行）→ 单 token；末尾未闭合的也一并保护
  let text = md.replace(/```[\s\S]*?```|```[\s\S]*$/g, (m) => {
    codeBlocks.push(m);
    return guard("blk", codeBlocks.length - 1);
  });
  // 行内代码 → 单 token
  text = text.replace(/`[^`\n]+`/g, (m) => {
    codeSpans.push(m);
    return guard("cod", codeSpans.length - 1);
  });

  // 1) 单行连续管道：把 "前缀： |a|b| |1|2| |3|4" 拆成多行表格
  text = text.replace(
    /([^\n|]*?\s*[:：]\s*)((?:\s*\|\s*[^|\n]+){2,}\s*\|[^\n]*)/g,
    (_match, prefix, pipePart) => {
      const cells = pipePart
        .split("|")
        .map((s: string) => s.trim())
        .filter((s: string) => s !== "");
      const colCount = inferColCount(cells);
      if (colCount < 2 || colCount >= cells.length) return _match;

      const header = cells.slice(0, colCount);
      const bodyRows: string[][] = [];
      for (let i = colCount; i < cells.length; i += colCount) {
        bodyRows.push(cells.slice(i, i + colCount));
      }
      const sep = Array(colCount).fill("---");
      const renderRow = (row: string[]) =>
        "| " + row.map((c) => c || " ").join(" | ") + " |";
      return (
        prefix.trim() +
        "\n\n" +
        [
          renderRow(header),
          renderRow(sep),
          ...bodyRows.map(renderRow),
        ].join("\n")
      );
    },
  );

  // 2) 多行表格缺分隔线。
  //    GFM 表格 = 表头 + 分隔行 + 数据行，整块连续。LLM 常常漏掉分隔行，
  //    整块会被当成普通段落。这里按「连续表格行」分块，只在块首补一条分隔行。
  //    分块处理保证不会把分隔行插到数据行中间（早期实现按"上一行不是表格行"
  //    判断，遇到被劈开的碎片行就会误插出一条多余的 `| --- | --- | --- |`）。
  const lines = text.split("\n");
  const out: string[] = [];
  let block: string[] = [];
  const flush = () => {
    if (block.length === 0) return;
    // 块内第二行已经是分隔行 → 不重复补
    const needsSep = block.length >= 2 && !isSeparatorRow(block[1]);
    out.push(
      ...(needsSep
        ? [block[0], separatorRow(block[0]), ...block.slice(1)]
        : block),
    );
    block = [];
  };
  for (const line of lines) {
    if (isTableRow(line)) {
      block.push(line);
    } else {
      flush();
      out.push(line);
    }
  }
  flush();
  text = out.join("\n");

  // 还原代码内容
  text = text.replace(
    new RegExp(`${GUARD_OPEN}(blk|cod)(\\d+)${GUARD_CLOSE}`, "g"),
    (_m, kind, idx) =>
      kind === "blk" ? codeBlocks[Number(idx)] : codeSpans[Number(idx)],
  );

  return text;
}

export function Report({ raw, sessionId }: { raw: string; sessionId?: string }) {
  const { content, degraded } = unwrapReport(raw);
  // VIZ/04：拉本会话的结构化可视化报告，按图名建 name→spec 映射，
  // 交给 Markdown 把报告里的静态 PNG 升级成 ECharts/Recharts 交互图。
  // 失败/404 一律回退静态图，图表不是报告的必需品。手动 fetch 而非 react-query：
  // 报告是一次性快照，无需缓存失效语义，也免去宿主必须包 QueryClientProvider。
  const [viz, setViz] = useState<ReportVizResponse | null>(null);
  useEffect(() => {
    if (!sessionId || degraded) {
      setViz(null);
      return;
    }
    const ac = new AbortController();
    let alive = true;
    fetchReportViz(sessionId, ac.signal).then((r) => {
      if (alive) setViz(r);
    });
    return () => {
      alive = false;
      ac.abort();
    };
  }, [sessionId, degraded]);
  const chartSpecs: ChartSpecMap | undefined = viz?.charts?.length
    ? Object.fromEntries(
        viz.charts
          .filter((c) => c.chart_spec)
          .map((c) => [c.name, c.chart_spec as ChartSpecMap[string]]),
      )
    : undefined;

  if (degraded) {
    return (
      <div className="rounded-panel border border-attention/30 bg-attention-soft p-4 text-body text-attention">
        <div className="mb-1 font-medium">报告未生成</div>
        <p className="text-small leading-relaxed text-attention">
          智能体在报告生成阶段未产出有效内容（可能是上游 LLM
          暂时不可用）。请稍后重试，或换一个表述更具体的问题再试。
        </p>
      </div>
    );
  }

  // 旧报告常带两组英文字段名图表段；有结构化 spec 时按中文展示名重建一个，
  // 没有 spec 时只去重（保留报告自带的合法图引用）。
  const vizCharts = viz?.charts ?? [];
  const hasSpec = vizCharts.some((c) => c.chart_spec);
  const stripped = stripChartSections(content);
  const body = hasSpec ? stripped + buildChartSection(vizCharts) : stripped;

  return (
    <>
      <Markdown chartSpecs={chartSpecs}>{normalizeMarkdownTables(body)}</Markdown>
      {sessionId ? <FeedbackWidget sessionId={sessionId} /> : null}
    </>
  );
}
