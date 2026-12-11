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

/**
 * 交互图表：优先 ECharts（富 tooltip/legend/缩放），spec 缺 echarts_option 时
 * 回退 Recharts。两者都不可用返回 null，调用方回退静态 PNG。
 */
export function InteractiveChart({ spec }: { spec: ChartSpec }) {
  if (spec?.echarts_option) {
    return <EchartsView option={spec.echarts_option} />;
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

  const common = (
    <>
      <CartesianGrid strokeDasharray="3 3" stroke="#e5e7eb" />
      <XAxis dataKey={xKey} tick={{ fontSize: 12 }} />
      <YAxis tick={{ fontSize: 12 }} />
      <Tooltip />
      <Legend />
    </>
  );

  if (type === "pie") {
    const valueKey = yKeys[0] ?? "value";
    return (
      <ResponsiveContainer width="100%" height={CHART_HEIGHT}>
        <PieChart>
          <Tooltip />
          <Legend />
          <Pie
            data={data as object[]}
            dataKey={valueKey}
            nameKey={xKey}
            outerRadius="70%"
            label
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
            <Line key={k} type="monotone" dataKey={k} stroke={PALETTE[0]} />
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
          <Bar key={k} dataKey={k} fill={PALETTE[i % PALETTE.length]} />
        ))}
      </BarChart>
    </ResponsiveContainer>
  );
}

