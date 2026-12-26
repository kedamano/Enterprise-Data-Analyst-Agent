import { useEffect, useState } from "react";
import { SkeletonLine } from "@/components/ui/skeleton";
import { fetchBudgetConfig, fetchBudgetUsage } from "@/lib/api";
import type { BudgetConfig, BudgetUsage } from "@/lib/api";

/** 0..1 转颜色类（<70% 蓝 / 70-90% 黄 / >90% 红） */
function ratioColor(ratio: number): string {
  if (ratio >= 0.9) return "bg-danger";
  if (ratio >= 0.7) return "bg-attention";
  return "bg-brand";
}

function ratioTextColor(ratio: number): string {
  if (ratio >= 0.9) return "text-danger";
  if (ratio >= 0.7) return "text-attention";
  return "text-brand";
}

function formatTokens(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(0)}k`;
  return String(n);
}

/**
 * 单条用量计：标签 + 数值 + 迷你进度条。
 *
 * 用量是**参考信息**而不是主内容，压成一行塞在 header 之下，
 * 既不跟对话标题抢注意力，也不用为它让出几十像素的竖向空间。
 */
function Meter({
  label,
  used,
  limit,
  ratio,
}: {
  label: string;
  used: number;
  limit: number;
  ratio: number;
}) {
  return (
    <span className="flex items-center gap-1.5">
      <span className="text-[11px] text-ink-3">{label}</span>
      <span className={`text-[11px] tabular-nums ${ratioTextColor(ratio)}`}>
        {formatTokens(used)} / {formatTokens(limit)}
      </span>
      <span className="h-1 w-11 overflow-hidden rounded-full bg-canvas ring-1 ring-rule">
        <span
          className={`block h-full rounded-full transition-all ${ratioColor(ratio)}`}
          style={{ width: `${Math.min(100, ratio * 100)}%` }}
        />
      </span>
    </span>
  );
}

export function BudgetBar() {
  const [usage, setUsage] = useState<BudgetUsage | null>(null);
  const [config, setConfig] = useState<BudgetConfig | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const ac = new AbortController();
    Promise.all([
      fetchBudgetUsage(ac.signal).catch(() => null),
      fetchBudgetConfig(ac.signal).catch(() => null),
    ])
      .then(([u, c]) => {
        if (u) setUsage(u);
        if (c) setConfig(c);
      })
      .finally(() => setLoading(false));
    return () => ac.abort();
  }, []);

  // mock 模式（config.enabled=false 或 usage 有特定标记）或 loading 分支
  if (loading) {
    return (
      <div className="flex items-center gap-4 border-b border-rule bg-paper px-6 py-2">
        <SkeletonLine className="h-3 w-32" />
      </div>
    );
  }

  // 预算未启用 → 不渲染进度条
  if (!config?.enabled) {
    return null;
  }

  const dailyRatio = usage?.user_daily_ratio ?? 0;
  const monthlyRatio = usage?.tenant_monthly_ratio ?? 0;
  const dailyExceeded = dailyRatio >= 1.0;
  const monthlyExceeded = monthlyRatio >= 1.0;

  return (
    <div className="flex shrink-0 items-center gap-4 border-b border-rule bg-paper px-6 py-1.5">
      <span className="text-micro font-medium text-ink-2">用量</span>
      <Meter
        label="日"
        used={usage?.user_daily_used ?? 0}
        limit={config.per_user_daily_tokens}
        ratio={dailyRatio}
      />
      <Meter
        label="月"
        used={usage?.tenant_monthly_used ?? 0}
        limit={config.per_tenant_monthly_tokens}
        ratio={monthlyRatio}
      />
      {(dailyExceeded || monthlyExceeded) && (
        <span className="rounded-full border border-danger bg-danger-soft px-1.5 py-0.5 text-[10px] font-semibold text-danger">
          已超限
        </span>
      )}
    </div>
  );
}
