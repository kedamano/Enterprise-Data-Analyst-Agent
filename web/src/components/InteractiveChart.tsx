import { useEffect, useRef } from "react";
import * as echarts from "echarts";
import {
  ResponsiveContainer,
  BarChart,
  LineChart,
  PieChart,
  Bar,
  Line,
  Pie,
  XAxis,
  YAxis,
  Tooltip,
  Legend,
  CartesianGrid,
  Cell,
} from "recharts";
import type { ChartSpec } from "@/lib/api";

/** Recharts 默认色板（与 ECharts 默认主题近似，二者视觉一致）。 */
const PALETTE = [
  "#5470c6",
  "#91cc75",
  "#fac858",
  "#ee6666",
  "#73c0de",
  "#3ba272",
  "#fc8452",
  "#9a60b4",
];

const CHART_HEIGHT = 320;

/** 数据键（label/value…）不是业务词——业务读者只认 display 里的中文展示名。 */
const RAW_KEY = /^(label|value|x|y|data|category|name|series)$/i;

function isRawKey(name: string | undefined | null): boolean {
  return !!name && RAW_KEY.test(name.trim());
}

/**
 * 业务展示名：display（后端新产物）> recharts 预编译 label > 中文兜底。
 * 任何原始数据键（label/value）都视为缺失——绝不让字段名出现在坐标轴/图例上。
 */
function displayLabel(spec: ChartSpec, axis: "x" | "y"): string {
  const r = spec.recharts;
  const candidates = [
    spec.display?.[axis],
    axis === "x" ? r?.xLabel : r?.yLabel,
  ];
  for (const c of candidates) {
    const t = (c ?? "").trim();
    if (t && !isRawKey(t)) return t;
  }
  return axis === "x" ? "分类" : "数值";
}

/** 大额数值读成「3,279 万」而不是「32790899.18」——业务读者按数量级理解。 */
function fmtValue(v: unknown): string {
  const n = typeof v === "number" ? v : Number(v);
  if (!Number.isFinite(n)) return String(v ?? "");
  const abs = Math.abs(n);
  if (abs >= 1e8) return `${(n / 1e8).toFixed(2)} 亿`;
  if (abs >= 1e4) return `${(n / 1e4).toFixed(1)} 万`;
  return n.toLocaleString("zh-CN");
}

/**
 * 后端预编译的 echarts_option 里轴名/系列名可能是原始数据键（label/value）——
 * 这是旧 checkpoint 的形态。这里把通用键换成业务展示名，保证图例/tooltip/坐标轴
 * 不露出字段名。只改**看起来是原始键**的字符串，业务名（销售额）原样保留。
 */
function localizeEchartsOption(
  option: Record<string, unknown>,
  xLabel: string,
  yLabel: string,
): Record<string, unknown> {
  const opt = { ...option } as Record<string, any>;
  const fix = (s: unknown, fallback: string): string => {
    const t = typeof s === "string" ? s.trim() : "";
    return !t || isRawKey(t) ? fallback : t;
  };
  if (opt.xAxis && typeof opt.xAxis === "object" && !Array.isArray(opt.xAxis)) {
    opt.xAxis = { ...opt.xAxis, name: fix(opt.xAxis.name, xLabel) };
  }
  if (opt.yAxis && typeof opt.yAxis === "object" && !Array.isArray(opt.yAxis)) {
    opt.yAxis = { ...opt.yAxis, name: fix(opt.yAxis.name, yLabel) };
  }
  if (Array.isArray(opt.series)) {
    opt.series = opt.series.map((s: any) =>
      s && typeof s === "object" ? { ...s, name: fix(s.name, yLabel) } : s,
    );
  }
  if (opt.title && typeof opt.title === "object") {
    opt.title = { ...opt.title, text: fix(opt.title.text, yLabel) };
  }
  return opt;
}

/**
 * 交互图表：优先 ECharts（富 tooltip/legend/缩放），spec 缺 echarts_option 时
 * 回退 Recharts。两者都不可用返回 null，调用方回退静态 PNG。
 */
export function InteractiveChart({ spec }: { spec: ChartSpec }) {
  if (spec?.echarts_option) {
    return (
      <EchartsView
        option={localizeEchartsOption(
          spec.echarts_option,
          displayLabel(spec, "x"),
          displayLabel(spec, "y"),
        )}
      />
    );
  }
  if (spec?.recharts || (spec?.type && spec?.data?.length)) {
    return <RechartsView spec={spec} />;
  }
  return null;
}

function EchartsView({ option }: { option: Record<string, unknown> }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!ref.current) return;
    const chart = echarts.init(ref.current);
    chart.setOption(option);
    const onResize = () => chart.resize();
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
      chart.dispose();
    };
  }, [option]);
  return <div ref={ref} style={{ width: "100%", height: CHART_HEIGHT }} />;
}

function RechartsView({ spec }: { spec: ChartSpec }) {
  const r = spec.recharts;
  const type = (r?.type ?? spec.type ?? "bar").toLowerCase();
  const data = r?.data ?? spec.data ?? [];
  if (!data.length) return null;
  // 防御：早期 checkpoint 的 chart_spec 把 x/y 覆写成业务列名，但 data 行键是
  // {label,value}，按 x/y 取值会全 undefined → 空白图。首行不含该键时退回
  // label/value，保证图永远画得出（真数据仍在，只是轴名回落）。
  const probe = data[0] as Record<string, unknown>;
  const rawX = r?.xKey ?? spec.x ?? "label";
  const rawY = r?.yKeys ?? [spec.y ?? "value"];
  const xKey = rawX in probe ? rawX : "label";
  const yKeys = rawY.map((k) => (k in probe ? k : "value"));
  // 数据键是通用 label/value，业务读者应看到"区域/销售额"这类中文名。
  // displayLabel 保证永不回退到原始键（label/value）——旧 checkpoint 也能画。
  const xLabel = displayLabel(spec, "x");
  const yLabel = displayLabel(spec, "y");

  const common = (
    <>
      <CartesianGrid strokeDasharray="3 3" stroke="#e5e7eb" />
      <XAxis
        dataKey={xKey}
        tick={{ fontSize: 12 }}
        label={{ value: xLabel, position: "insideBottom", offset: -4, fontSize: 12 }}
      />
      <YAxis
        tick={{ fontSize: 12 }}
        tickFormatter={(v) => fmtValue(v)}
        label={{ value: yLabel, angle: -90, position: "insideLeft", fontSize: 12 }}
      />
      <Tooltip
        labelFormatter={(l) => `${xLabel}：${l}`}
        formatter={(v: unknown) => [fmtValue(v), yLabel]}
      />
      <Legend />
    </>
  );

  if (type === "pie") {
    const valueKey = yKeys[0] ?? "value";
    return (
      <ResponsiveContainer width="100%" height={CHART_HEIGHT}>
        <PieChart>
          <Tooltip
            labelFormatter={(l) => `${xLabel}：${l}`}
            formatter={(v: unknown) => [fmtValue(v), yLabel]}
          />
          <Legend />
          <Pie
            data={data as object[]}
            dataKey={valueKey}
            nameKey={xKey}
            outerRadius="70%"
            label={(p: { name?: string; value?: unknown }) =>
              `${p.name ?? ""} ${fmtValue(p.value)}`
            }
          >
            {(data as object[]).map((_, i) => (
              <Cell key={i} fill={PALETTE[i % PALETTE.length]} />
            ))}
          </Pie>
        </PieChart>
      </ResponsiveContainer>
    );
  }

  if (type === "line") {
    return (
      <ResponsiveContainer width="100%" height={CHART_HEIGHT}>
        <LineChart data={data as object[]}>
          {common}
          {yKeys.map((k) => (
            <Line key={k} type="monotone" dataKey={k} name={yLabel} stroke={PALETTE[0]} />
          ))}
        </LineChart>
      </ResponsiveContainer>
    );
  }

  // 默认柱状图：yKeys 全部画成 Bar（多度量时自动多色）
  return (
    <ResponsiveContainer width="100%" height={CHART_HEIGHT}>
      <BarChart data={data as object[]}>
        {common}
        {yKeys.map((k, i) => (
          <Bar key={k} dataKey={k} name={yLabel} fill={PALETTE[i % PALETTE.length]} />
        ))}
      </BarChart>
    </ResponsiveContainer>
  );
}

