import { Children, type ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { lazy, Suspense } from "react";
import type { ChartSpec } from "@/lib/api";

// VIZ/04：图表库（echarts+recharts）体积大，懒加载——只有报告里真出现交互图时
// 才拉这坨 JS，报告纯文本首屏不背这 1.5MB+。
const InteractiveChart = lazy(() =>
  import("./InteractiveChart").then((m) => ({ default: m.InteractiveChart })),
);

const BR_PATTERN = /<br\s*\/?>/i;

/**
 * 把被降级成纯文本的 `<br>` 还原成真正的换行元素。
 *
 * react-markdown v10 默认不渲染 raw HTML——markdown 里的 `<br>` 会作为**纯文本**
 * 原样吐到页面上。早期实现是"渲染前把 `<br>` 替换成 `\n`"，有两个问题：
 *  1. 表格单元格里的 `<br>` 换行后会把**整行表格**劈开 → 列错位、表头错行；
 *  2. 没有 remark-breaks 时，段落里的 `\n` 只渲染成一个空格，根本不是换行。
 * 所以改成在组件层还原：`<br>` 在任何行内位置都变成真正的 `<br/>` 元素，
 * 段落、列表、表格单元格都能正常换行，且不引入 rehype-raw（不扩大 XSS 面）。
 */
function renderBreaks(children: ReactNode): ReactNode {
  const out: ReactNode[] = [];
  let seq = 0;
  Children.forEach(children, (child) => {
    if (typeof child === "string" && BR_PATTERN.test(child)) {
      child.split(BR_PATTERN).forEach((part, i) => {
        if (i > 0) out.push(<br key={`br-${seq++}`} />);
        if (part) out.push(part);
      });
      return;
    }
    out.push(child);
  });
  return out.length === 1 ? out[0] : out;
}

/** 一个单元格是否"看起来是数字"（金额/百分比/带千分位/正负号/括号负数）。 */
const NUMERIC_CELL = /^[¥$€£]?\s*[+-]?\(?\d[\d,\s]*(\.\d+)?\)?\s*(%|％|万|亿|千|元|人|天|次|单|倍)?$/;

function isNumericCell(raw: string): boolean {
  // 剥掉行内 HTML 标签（如单元格里的 `<br>`），只看纯文本数值
  const s = raw.replace(/<[^>]*>/g, "").trim();
  if (!s || s === "-" || s === "—" || s === "/" || s === "N/A") return false;
  return NUMERIC_CELL.test(s);
}

function splitRow(line: string): string[] {
  return line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|");
}

/**
 * 报告表格的数字列右对齐。
 *
 * GFM 的列对齐由分隔行（`|:---:|`）决定，而 LLM 输出的表格几乎从不带对齐标记——
 * 于是数字列一律左对齐，位数参差时无法按位比较，这是数据表最影响可读性的缺陷。
 * 这里按**列内容**推断：正文行里数字占比达标的列，就在分隔行上补 `---:`，
 * 交给 remark-gfm 解析后由 th/td 渲染成右对齐 + tabular-nums。
 *
 * 只在数据行数 ≥2 时判定，避免小样本误判；标题行不参与统计。
 */
function alignNumericColumns(md: string): string {
  const lines = md.split("\n");
  for (let i = 0; i < lines.length - 1; i += 1) {
    const head = lines[i].trim();
    const delim = lines[i + 1]?.trim() ?? "";
    const isTable = head.startsWith("|") && /^\|[\s:|-]+\|?$/.test(delim) && delim.includes("-");
    if (!isTable) continue;

    // 收集本表数据行
    const body: string[][] = [];
    let j = i + 2;
    while (j < lines.length && lines[j].trim().startsWith("|")) {
      body.push(splitRow(lines[j]));
      j += 1;
    }
    if (body.length < 2) continue;

    const cols = splitRow(head).length;
    const delims = splitRow(delim);
    const next = [...delims];

    // 只遍历分隔行**实际存在**的列：LLM 输出的表格常有表头列数与分隔行列数不一致
    // （如表头 3 列、分隔行只写 2 个 `---`）。此时 next[c] 为 undefined，
    // 朴素写法 next[c].includes(...) 会抛 TypeError —— 而这是在渲染路径上，
    // 一抛就是整个报告卡片白屏。列数不匹配时以分隔行为准，不擅自扩充结构。
    for (let c = 0; c < Math.min(cols, next.length); c += 1) {
      const values = body.map((r) => r[c] ?? "").filter((v) => v.trim() !== "");
      if (values.length < 2) continue;
      const numeric = values.filter(isNumericCell).length;
      if (numeric / values.length >= 0.6 && !(next[c] ?? "").includes(":")) {
        next[c] = "---:"; // 右对齐，且让 remark-gfm 把它交给 td 渲染成 text-right
      }
    }
    lines[i + 1] = `|${next.join("|")}|`;
  }
  return lines.join("\n");
}

/** 图名 → 交互 spec。命中时报告里那张静态 PNG 升级成 ECharts/Recharts 交互图。 */
export type ChartSpecMap = Record<string, ChartSpec>;

/** 从报告内嵌图源 `/api/v1/chat/analyze/chart/{sid}/{name}` 提取图名。 */
function chartNameFromSrc(src: unknown): string | null {
  const url = typeof src === "string" ? src : (src as { src?: string } | undefined)?.src;
  if (!url) return null;
  const idx = url.lastIndexOf("/");
  return idx >= 0 ? decodeURIComponent(url.slice(idx + 1)) : null;
}

export function Markdown({
  children,
  chartSpecs,
}: {
  children: string;
  chartSpecs?: ChartSpecMap;
}) {
  return (
    <div className="da-markdown text-body leading-[1.8] text-ink-2">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          h1: ({ children, ...p }) => (
            <h1
              className="mt-5 mb-2 text-title font-semibold text-ink"
              {...p}
            >
              {renderBreaks(children)}
            </h1>
          ),
          h2: ({ children, ...p }) => (
            <h2
              className="mt-5 mb-2 text-heading font-semibold text-ink border-b border-rule pb-1"
              {...p}
            >
              {renderBreaks(children)}
            </h2>
          ),
          h3: ({ children, ...p }) => (
            <h3
              className="mt-4 mb-1.5 text-heading font-semibold text-ink"
              {...p}
            >
              {renderBreaks(children)}
            </h3>
          ),
          p: ({ children, ...p }) => (
            <p className="my-2.5">{renderBreaks(children)}</p>
          ),
          ul: ({ ...p }) => (
            <ul className="my-2.5 list-disc pl-5 space-y-1" {...p} />
          ),
          ol: ({ ...p }) => (
            <ol className="my-2.5 list-decimal pl-5 space-y-1" {...p} />
          ),
          li: ({ children, ...p }) => (
            <li className="pl-1">{renderBreaks(children)}</li>
          ),
          a: ({ ...p }) => (
            <a
              className="text-brand underline underline-offset-2 hover:text-brand"
              target="_blank"
              rel="noopener noreferrer"
              {...p}
            />
          ),
          // D51：报告图内嵌的图源（`![标题](/api/v1/chat/analyze/chart/...)`）。
          // 后端只提供位图（不含 svg）——同源 inline 的 SVG 可带脚本。
          // VIZ/04：命中 chartSpecs 的图升级成 ECharts/Recharts 交互图（tooltip/hover），
          // 未命中（旧产物/无 spec）回退静态 PNG，保证报告永不为空。
          img: ({ src, alt, ...p }) => {
            const name = chartNameFromSrc(src);
            const spec = name && chartSpecs ? chartSpecs[name] : undefined;
            if (spec) {
              return (
                <div className="my-3 rounded-control border border-rule bg-white p-2">
                  <Suspense
                    fallback={
                      <div
                        className="h-72 animate-pulse rounded bg-canvas"
                        aria-label="图表加载中"
                      />
                    }
                  >
                    <InteractiveChart spec={spec} />
                  </Suspense>
                </div>
              );
            }
            return (
              <img
                className="my-3 h-auto max-w-full rounded-control border border-rule bg-white"
                loading="lazy"
                src={src}
                alt={alt}
                {...p}
              />
            );
          },
          strong: ({ ...p }) => (
            <strong className="font-semibold text-ink" {...p} />
          ),
          blockquote: ({ children, ...p }) => (
            <blockquote
              className="my-3 border-l-2 border-brand pl-3 text-ink-3 italic"
              {...p}
            >
              {renderBreaks(children)}
            </blockquote>
          ),
          code: ({ className, children, ...props }) => {
            const isBlock = /language-/.test(className || "");
            if (isBlock) {
              return (
                <code
                  className="block rounded-control bg-ink border border-rule-strong p-3 my-3 overflow-x-auto text-small text-verified font-mono"
                  {...props}
                >
                  {children}
                </code>
              );
            }
            return (
              <code
                className="rounded bg-brand-soft px-1.5 py-0.5 text-small text-brand font-mono"
                {...props}
              >
                {children}
              </code>
            );
          },
          pre: ({ ...p }) => (
            <pre className="bg-transparent p-0 my-0" {...p} />
          ),
          table: ({ ...p }) => (
            <div className="my-3 overflow-x-auto rounded-control border border-rule">
              <table
                className="w-full border-collapse text-small leading-snug"
                {...p}
              />
            </div>
          ),
          th: ({ ...p }) => (
            <th
              className="border-b border-rule bg-canvas px-3 py-1.5 text-left font-semibold text-ink"
              {...p}
            />
          ),
          // tabular-nums：等宽数字。右对齐只有在位数能对齐时才真正可读，
          // 否则 "1,204.50" 与 "980.00" 的小数点仍然错位。
          td: ({ children, ...p }) => (
            <td
              className="border-b border-rule px-3 py-1.5 align-top text-ink-2 tabular-nums"
              {...p}
            >
              {renderBreaks(children)}
            </td>
          ),
          hr: ({ ...p }) => <hr className="my-4 border-rule" {...p} />,
        }}
      >
        {alignNumericColumns(children)}
      </ReactMarkdown>
    </div>
  );
}
