import {
  Sidebar,
  SidebarBody,
} from "@/components/ui/sidebar";
import {
  SquarePlus,
  Database,
  Book,
  FolderTree,
  Flask,
  Server,
  Stack,
  LayoutDashboard,
  Lifebuoy,
  ListChecks,
  Settings,
  LogIn,
  PanelLeftClose,
  ChevronRight,
  Users,
  UserCog,
  MessageSquare,
  ShieldCheck,
  Puzzle,
} from "@/components/icons";
import type { ReactNode } from "react";
import { Avatar } from "@/components/Avatar";
import { roleLabel, useAuth } from "@/lib/user";
import { Logo } from "@/components/Logo";

/**
 * 主区域视图标识。左侧导航点击后**切换主区域内容**（而不是弹小窗）——
 * 知识库/文件库/数据源/技能/MCP/设置都是需要大面积操作的重功能，弹窗装不下。
 */
export type RailView =
  | "chat"
  | "boards"
  | "leads"
  | "swarms"
  | "team"
  | "rearview"
  | "plugins"
  | "governance"
  | "support"
  | "knowledge"
  | "files"
  | "datasources"
  | "skills"
  | "mcp"
  | "settings"
  | "analytics"
  | "providers";

type NavItem = {
  key: string;
  label: string;
  icon: ReactNode;
  view?: RailView;
  action?: "new" | "docs";
};

const NAV_GROUPS: { label: string; items: NavItem[] }[] = [
  {
    label: "工作台",
    items: [
      { key: "chat", label: "对话分析", icon: <SquarePlus />, view: "chat" },
      { key: "boards", label: "分析任务板", icon: <ListChecks />, view: "boards" },
      { key: "leads", label: "分析主管", icon: <Users />, view: "leads" },
      { key: "governance", label: "治理中心", icon: <ShieldCheck />, view: "governance" },
      { key: "analytics", label: "分析控制台", icon: <LayoutDashboard />, view: "analytics" },
    ],
  },
  {
    label: "协作",
    items: [
      { key: "swarms", label: "协作板", icon: <MessageSquare />, view: "swarms" },
      { key: "team", label: "团队工作区", icon: <UserCog />, view: "team" },
    ],
  },
  {
    label: "数据资产",
    items: [
      { key: "datasources", label: "数据源", icon: <Database />, view: "datasources" },
      { key: "knowledge", label: "知识库", icon: <Book />, view: "knowledge" },
      { key: "files", label: "文件库", icon: <FolderTree />, view: "files" },
    ],
  },
  {
    label: "扩展能力",
    items: [
      { key: "skills", label: "技能", icon: <Flask />, view: "skills" },
      { key: "plugins", label: "分析插件", icon: <Puzzle />, view: "plugins" },
      { key: "mcp", label: "MCP 服务器", icon: <Server />, view: "mcp" },
      { key: "providers", label: "模型供应商", icon: <Stack />, view: "providers" },
    ],
  },
  {
    label: "系统",
    items: [
      { key: "rearview", label: "运行足迹", icon: <ShieldCheck />, view: "rearview" },
      { key: "support", label: "支持助手", icon: <Lifebuoy />, view: "support" },
      { key: "docs", label: "使用文档", icon: <Lifebuoy />, action: "docs" },
      { key: "settings", label: "设置", icon: <Settings />, view: "settings" },
    ],
  },
];

function NavButton({
  item,
  active,
  collapsed,
  onClick,
}: {
  item: NavItem;
  active: boolean;
  collapsed: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      title={collapsed ? item.label : undefined}
      aria-label={item.label}
      aria-current={active ? "page" : undefined}
      className={`group relative flex h-9 w-full items-center gap-2.5 rounded-control px-2.5 text-left text-small font-medium transition-colors ${
        active
          ? "bg-paper text-ink shadow-[var(--shadow-card)] ring-1 ring-rule"
          : "text-ink-2 hover:bg-paper/80 hover:text-ink"
      } ${collapsed ? "justify-center px-0" : ""}`}
    >
      {active && !collapsed && (
        <span
          aria-hidden
          className="absolute -left-2 top-1/2 h-4 w-[3px] -translate-y-1/2 rounded-full bg-brand"
        />
      )}
      <span
        className={`grid h-5 w-5 shrink-0 place-items-center transition-colors [&_svg]:h-[17px] [&_svg]:w-[17px] ${
          active ? "text-brand" : "text-ink-3 group-hover:text-ink-2"
        }`}
      >
        {item.icon}
      </span>
      {!collapsed && (
        <span className="hidden min-w-0 flex-1 truncate md:inline">{item.label}</span>
      )}
    </button>
  );
}

function UserEntry({
  active,
  collapsed,
  onClick,
}: {
  active: boolean;
  collapsed: boolean;
  onClick: () => void;
}) {
  const { user, ready } = useAuth();

  if (!ready) {
    return (
      <span
        className={`grid h-9 place-items-center rounded-control ${
          collapsed ? "w-9" : "w-full"
        }`}
      >
        <span className="h-7 w-7 animate-pulse rounded-full bg-rule" />
      </span>
    );
  }

  if (!user) {
    return (
      <button
        type="button"
        onClick={onClick}
        title="登录 / 注册"
        aria-label="登录 / 注册"
        className={`flex h-9 items-center gap-2.5 rounded-control px-2.5 text-small font-medium text-ink-2 transition hover:bg-paper hover:text-ink ${
          collapsed ? "w-9 justify-center px-0" : "w-full"
        }`}
      >
        <LogIn className="h-[17px] w-[17px] shrink-0 text-ink-3" />
        {!collapsed && <span className="hidden md:inline">登录 / 注册</span>}
      </button>
    );
  }

  const name = user.display_name || user.username;
  return (
    <button
      type="button"
      onClick={onClick}
      title={`${name} · ${roleLabel(user.role)}`}
      aria-label={`账号设置：${name}`}
      aria-current={active ? "page" : undefined}
      className={`flex h-11 items-center gap-2.5 rounded-control px-2 text-left transition hover:bg-paper ${
        collapsed ? "w-9 justify-center px-0" : "w-full"
      } ${active ? "bg-paper ring-1 ring-rule" : ""}`}
    >
      <Avatar user={user} size="xs" />
      {!collapsed && (
        <span className="hidden min-w-0 flex-1 flex-col leading-tight md:flex">
          <span className="truncate text-small font-medium text-ink">{name}</span>
          <span className="truncate text-micro text-ink-3">{roleLabel(user.role)}</span>
        </span>
      )}
      {!collapsed && (
        <ChevronRight className="hidden h-3.5 w-3.5 shrink-0 text-ink-3 md:block" />
      )}
    </button>
  );
}

export function SideRail({
  view,
  onNavigate,
  onNew,
  onOpenDocs,
  collapsed = false,
  onToggleCollapse,
}: {
  view: RailView;
  onNavigate: (v: RailView) => void;
  onNew: () => void;
  onOpenDocs: () => void;
  collapsed?: boolean;
  onToggleCollapse?: () => void;
}) {
  return (
    <Sidebar open={false} setOpen={() => undefined} animate={false}>
      <SidebarBody
        className={`hidden shrink-0 flex-col border-r border-rule bg-canvas md:flex ${
          collapsed ? "w-[68px] !w-[68px] px-2.5" : "w-[244px] !w-[244px] px-3"
        }`}
        style={{ width: collapsed ? 68 : 244 }}
      >
        {/* 品牌区 */}
        <div
          className={`flex h-14 shrink-0 items-center ${
            collapsed ? "justify-center" : "justify-between gap-2 px-1"
          }`}
        >
          <div className="flex min-w-0 items-center gap-2.5">
            <Logo className="h-8 w-8 shrink-0" />
            {!collapsed && (
              <div className="hidden min-w-0 flex-col leading-tight md:flex">
                <span className="truncate text-small font-semibold tracking-tight text-ink">
                  数据分析智能体
                </span>
                <span className="truncate text-[10px] font-medium uppercase tracking-[0.12em] text-ink-3">
                  Enterprise
                </span>
              </div>
            )}
          </div>
          {!collapsed && onToggleCollapse && (
            <button
              type="button"
              onClick={onToggleCollapse}
              title="收起侧栏"
              aria-label="收起侧栏"
              className="hidden h-7 w-7 shrink-0 place-items-center rounded-control text-ink-3 transition hover:bg-paper hover:text-ink md:grid"
            >
              <PanelLeftClose className="h-4 w-4" />
            </button>
          )}
        </div>

        {/* 新对话主操作 */}
        <div className="mb-3 shrink-0">
          <button
            type="button"
            onClick={() => {
              onNew();
              onNavigate("chat");
            }}
            title={collapsed ? "新对话" : undefined}
            aria-label="新对话"
            className={`da-brand-btn flex h-9 w-full items-center justify-center gap-2 text-small font-medium ${
              collapsed ? "px-0" : "px-3"
            }`}
          >
            <SquarePlus className="h-4 w-4 shrink-0" />
            {!collapsed && <span className="hidden md:inline">新对话</span>}
          </button>
        </div>

        {/* 导航分组 */}
        <nav
          aria-label="主导航"
          className="min-h-0 flex-1 space-y-4 overflow-y-auto pb-3"
        >
          {NAV_GROUPS.map((group) => (
            <div key={group.label}>
              {!collapsed && (
                <div className="mb-1.5 hidden px-2.5 text-[10px] font-semibold uppercase tracking-[0.12em] text-ink-3 md:block">
                  {group.label}
                </div>
              )}
              {collapsed && (
                <div aria-hidden className="mx-auto mb-2 h-px w-6 bg-rule" />
              )}
              <div className="space-y-0.5">
                {group.items.map((item) => {
                  const active = item.view === view;
                  return (
                    <NavButton
                      key={item.key}
                      item={item}
                      active={active}
                      collapsed={collapsed}
                      onClick={() => {
                        if (item.action === "docs") onOpenDocs();
                        else if (item.action === "new") {
                          onNew();
                          onNavigate("chat");
                        } else if (item.view) onNavigate(item.view);
                      }}
                    />
                  );
                })}
              </div>
            </div>
          ))}
        </nav>

        {/* 底部账号区 */}
        <div className="shrink-0 border-t border-rule pt-2">
          <UserEntry
            active={view === "settings"}
            collapsed={collapsed}
            onClick={() => onNavigate("settings")}
          />
          {collapsed && onToggleCollapse && (
            <button
              type="button"
              onClick={onToggleCollapse}
              title="展开侧栏"
              aria-label="展开侧栏"
              className="mt-1 grid h-8 w-full place-items-center rounded-control text-ink-3 transition hover:bg-paper hover:text-ink"
            >
              <ChevronRight className="h-4 w-4" />
            </button>
          )}
        </div>
      </SidebarBody>
    </Sidebar>
  );
}
