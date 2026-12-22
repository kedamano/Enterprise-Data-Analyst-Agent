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
  Settings,
  LogIn,
} from "@/components/icons";
import type { ReactNode } from "react";
import { Avatar } from "@/components/Avatar";
import { roleLabel, useAuth } from "@/lib/user";
import { Logo } from "@/components/Logo";

/**
 * 主区域视图标识。左侧细导航点击后**切换主区域内容**（而不是弹小窗）——
 * 知识库/文件库/数据源/技能/MCP/设置都是需要大面积操作的重功能，弹窗装不下。
 */
export type RailView =
  | "chat"
  | "knowledge"
  | "files"
  | "datasources"
  | "skills"
  | "mcp"
  | "settings"
  | "analytics"
  | "providers";

/**
 * 图标按钮（图标-only 模式），tooltip 用原生 title 属性显示。
 * 固定 40px 方块，永远不撑开容器。
 */
function RailLink({
  onClick,
  title,
  active,
  children,
}: {
  onClick?: (e: React.MouseEvent) => void;
  title: string;
  active?: boolean;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      title={title}
      aria-label={title}
      aria-current={active ? "page" : undefined}
      className={`grid h-10 w-10 place-items-center rounded-panel transition ${
        active
          ? "bg-brand-soft text-brand"
          : "text-ink-3 hover:bg-brand-soft hover:text-brand-hover"
      }`}
    >
      <span className="transition [&_svg]:h-5 [&_svg]:w-5">{children}</span>
    </button>
  );
}

/**
 * 底部用户区。
 *
 * 刻意**不用 `mt-auto` 贴底**：那是上一版在 900px 高窗口里留下大段空白的原因。
 * 这里始终跟在导航图标下方（用细线分隔），账号状态与导航成为一个连续的视觉块——
 * 窗口变高时下方留白属于"面板的自然余量"，不会插在图标中间。
 */
function UserEntry({
  active,
  onClick,
}: {
  active: boolean;
  onClick: () => void;
}) {
  const { user, ready } = useAuth();

  if (!ready) {
    return <span className="grid h-10 w-10 place-items-center rounded-full bg-paper" />;
  }

  if (!user) {
    return (
      <button
        type="button"
        onClick={onClick}
        title="登录 / 注册"
        aria-label="登录 / 注册"
      className="grid h-10 w-10 place-items-center rounded-panel text-ink-3 transition hover:bg-brand-soft hover:text-brand focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
      >
        <LogIn className="h-5 w-5" />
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
      className={`grid h-10 w-10 place-items-center rounded-panel transition ${
        active ? "bg-paper" : "hover:bg-paper"
      }`}
    >
      <Avatar user={user} size="xs" />
    </button>
  );
}

export function SideRail({
  view,
  onNavigate,
  onNew,
  onOpenDocs,
}: {
  view: RailView;
  onNavigate: (v: RailView) => void;
  onNew: () => void;
  onOpenDocs: () => void;
}) {
  return (
    <Sidebar open={false} setOpen={() => undefined} animate={false}>
      <SidebarBody
        className="w-[68px] !w-[68px] shrink-0 flex-col items-center border-r border-brand-border bg-paper px-2 py-4"
        style={{ width: 68 }}
      >
        <Logo />

        {/*
          按语义分四组，组间细线分隔：
          会话 / 数据 / 扩展 / 系统。
          不做 mt-auto 贴底（在 900px 窗口里会留大段空洞），
          也不做垂直居中（会把空洞劈成两段）。
        */}
        <div className="mt-3 flex w-full flex-col items-center gap-1">
          {/* 会话组 */}
          <RailLink
            onClick={(e) => {
              e.preventDefault();
              onNew();
              onNavigate("chat");
            }}
            title="新对话"
            active={view === "chat"}
          >
            <SquarePlus />
          </RailLink>

          <span aria-hidden className="my-1 h-px w-7 shrink-0 bg-rule" />

          {/* 数据组 */}
          <RailLink
            onClick={(e) => {
              e.preventDefault();
              onNavigate("datasources");
            }}
            title="数据源"
            active={view === "datasources"}
          >
            <Database />
          </RailLink>
          <RailLink
            onClick={(e) => {
              e.preventDefault();
              onNavigate("knowledge");
            }}
            title="知识库"
            active={view === "knowledge"}
          >
            <Book />
          </RailLink>
          <RailLink
            onClick={(e) => {
              e.preventDefault();
              onNavigate("files");
            }}
            title="文件库"
            active={view === "files"}
          >
            <FolderTree />
          </RailLink>

          <span aria-hidden className="my-1 h-px w-7 shrink-0 bg-rule" />

          {/* 扩展组 */}
          <RailLink
            onClick={(e) => {
              e.preventDefault();
              onNavigate("skills");
            }}
            title="技能"
            active={view === "skills"}
          >
            <Flask />
          </RailLink>
          <RailLink
            onClick={(e) => {
              e.preventDefault();
              onNavigate("mcp");
            }}
            title="MCP 服务器"
            active={view === "mcp"}
          >
            <Server />
          </RailLink>
          <RailLink
            onClick={(e) => {
              e.preventDefault();
              onNavigate("providers");
            }}
            title="模型供应商"
            active={view === "providers"}
          >
            <Stack />
          </RailLink>
          <RailLink
            onClick={(e) => {
              e.preventDefault();
              onNavigate("analytics");
            }}
            title="分析控制台"
            active={view === "analytics"}
          >
            <LayoutDashboard />
          </RailLink>

          <span aria-hidden className="my-1 h-px w-7 shrink-0 bg-rule" />

          {/* 系统组 */}
          <RailLink
            onClick={(e) => {
              e.preventDefault();
              onOpenDocs();
            }}
            title="使用文档"
          >
            <Lifebuoy />
          </RailLink>
          <RailLink
            onClick={(e) => {
              e.preventDefault();
              onNavigate("settings");
            }}
            title="设置"
            active={view === "settings"}
          >
            <Settings className="h-5 w-5" />
          </RailLink>

          <span aria-hidden className="my-1 h-px w-7 shrink-0 bg-rule" />

          {/* 账号：未登录=登录入口，已登录=头像（点击进设置） */}
          <UserEntry active={view === "settings"} onClick={() => onNavigate("settings")} />
        </div>
      </SidebarBody>
    </Sidebar>
  );
}
