import { useEffect, useState } from "react";
import type { ReactNode } from "react";
import { setApiKey } from "@/lib/auth";
import { login, register } from "@/lib/user";
import { Logo } from "@/components/Logo";
import {
  Lock,
  User as UserIcon,
  Mail,
  Eye,
  EyeOff,
  KeyRound,
  ArrowRight,
  Sparkles,
  BarChart3,
  Database,
  Check,
} from "@/components/icons";

type OidcConfig = { configured: boolean; issuer: string | null };

async function fetchOidcConfig(): Promise<OidcConfig> {
  try {
    const r = await fetch("/api/v1/auth/oidc/config");
    if (!r.ok) return { configured: false, issuer: null };
    const data = await r.json();
    return { configured: Boolean(data.configured), issuer: data.issuer ?? null };
  } catch {
    return { configured: false, issuer: null };
  }
}

/**
 * 强制鉴权落地页（登录 / 注册）。
 *
 * 设计取向：现代简约分屏——左侧品牌展示区（靛蓝底 + 能力点 + 装饰光斑），
 * 右侧表单区用 tab 在「登录 / 注册」间切换，取代旧的双卡横滑样式。
 *
 * 门禁语义：本组件是**唯一入口**，未登录用户看不到主界面，也没有「跳过」。
 * 登录成功后 `onAuthed` 由 App 层放行。后端不可达时仍保留 X-API-Key 兜底，
 * 保证离线 / 单机场景能点进来（与既有 X-API-Key 中间件并存的设计）。
 */

type Mode = "login" | "register";

export function AuthCentre({
  onAuthed,
}: {
  onAuthed: () => void;
}) {
  const [mode, setMode] = useState<Mode>("login");
  const [showOidc, setShowOidc] = useState(false);
  const [loginName, setLoginName] = useState("");
  const [loginKey, setLoginKey] = useState("");
  const [regName, setRegName] = useState("");
  const [regEmail, setRegEmail] = useState("");
  const [regKey, setRegKey] = useState("");
  const [regConfirm, setRegConfirm] = useState("");
  const [showLoginKey, setShowLoginKey] = useState(false);
  const [showRegKey, setShowRegKey] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetchOidcConfig().then((cfg) => setShowOidc(cfg.configured));
  }, []);

  const switchMode = (m: Mode) => {
    setError(null);
    setMode(m);
  };

  const submitLogin = async () => {
    const name = loginName.trim();
    const key = loginKey.trim();
    if (!name || !key || submitting) return;
    setError(null);
    setSubmitting(true);
    try {
      await login(name, key);
      onAuthed();
      return;
    } catch (err) {
      // 后端不可达：fallback 到 api key 直写
      try {
        setApiKey(key);
        onAuthed();
        return;
      } catch {
        setError(err instanceof Error ? err.message : "登录失败");
      }
    } finally {
      setSubmitting(false);
    }
  };

  const submitRegister = async () => {
    const name = regName.trim();
    const key = regKey.trim();
    if (!name || !key || submitting) return;
    if (key.length < 6) {
      setError("访问密钥至少 6 位");
      return;
    }
    if (key !== regConfirm) {
      setError("两次输入的密钥不一致");
      return;
    }
    setError(null);
    setSubmitting(true);
    try {
      await register(name, key, { email: regEmail.trim() || undefined });
      onAuthed();
      return;
    } catch (err) {
      try {
        setApiKey(key);
        onAuthed();
        return;
      } catch {
        setError(err instanceof Error ? err.message : "注册失败");
      }
    } finally {
      setSubmitting(false);
    }
  };

  const isRegister = mode === "register";

  return (
    <div className="fixed inset-0 z-[100] flex items-center justify-center bg-canvas px-4 py-6">
      <div className="da-fade-up flex h-[560px] w-full max-w-[980px] overflow-hidden rounded-panel bg-paper shadow-2xl">
        {/* ---- 左侧品牌展示区 ---- */}
        <aside className="relative hidden w-[42%] shrink-0 flex-col justify-between overflow-hidden bg-brand p-10 text-white lg:flex">
          {/* 装饰光斑：缓慢流动，不喧宾夺主 */}
          <div
            className="da-gradient-flow pointer-events-none absolute -left-24 -top-24 h-72 w-72 rounded-full bg-white/10 blur-3xl"
            aria-hidden
          />
          <div
            className="pointer-events-none absolute -bottom-24 -right-16 h-80 w-80 rounded-full bg-brand-hover/40 blur-3xl"
            aria-hidden
          />

          <div className="relative flex items-center gap-3">
            <div className="grid h-11 w-11 place-items-center rounded-panel border border-white/20 bg-white/10 backdrop-blur">
              <Logo className="h-6 w-6" />
            </div>
            <span className="text-heading font-semibold tracking-tight">
              企业数据分析智能体
            </span>
          </div>

          <div className="relative">
            <h1 className="text-display font-semibold leading-tight">
              自然语言驱动的
              <br />
              企业级数据分析
            </h1>
            <p className="mt-4 max-w-xs text-small leading-relaxed text-white/70">
              从数据探查、口径对齐到报告生成，一个入口完成全流程，结论可溯源、可复核。
            </p>

            <ul className="mt-8 flex flex-col gap-3.5">
              {[
                { icon: Database, text: "多数据源接入，SQL 即问即查" },
                { icon: BarChart3, text: "图表与报告自动生成" },
                { icon: Sparkles, text: "智能拆解任务，自动规划执行" },
              ].map(({ icon: Icon, text }) => (
                <li key={text} className="flex items-center gap-3">
                  <span className="grid h-9 w-9 shrink-0 place-items-center rounded-control bg-white/10 ring-1 ring-white/15">
                    <Icon className="h-5 w-5" />
                  </span>
                  <span className="text-small text-white/85">{text}</span>
                </li>
              ))}
            </ul>
          </div>

          <p className="relative text-micro text-white/50">
            企业级安全 · 权限分级 · 全链路审计
          </p>
        </aside>

        {/* ---- 右侧表单区 ---- */}
        <div className="flex flex-1 flex-col">
          {/* Tab 切换 */}
          <div className="flex items-center gap-1 border-b border-rule px-8 pt-6">
            {(["login", "register"] as Mode[]).map((m) => (
              <button
                key={m}
                type="button"
                onClick={() => switchMode(m)}
                className={[
                  "relative -mb-px px-4 py-2.5 text-body font-medium transition-colors",
                  mode === m ? "text-brand" : "text-ink-3 hover:text-ink-2",
                ].join(" ")}
              >
                {m === "login" ? "登录" : "注册"}
                {mode === m && (
                  <span className="absolute inset-x-2 -bottom-px h-0.5 rounded-full bg-brand" />
                )}
              </button>
            ))}
          </div>

          <div className="flex flex-1 items-center justify-center px-8 py-8">
            <div className="w-full max-w-[340px]">
              {isRegister ? (
                <>
                  <h2 className="text-title font-semibold text-ink">创建账号</h2>
                  <p className="mt-1.5 text-small text-ink-3">
                    填写信息即可开始使用分析能力
                  </p>

                  <div className="mt-6 flex flex-col gap-4">
                    <Field label="用户名" icon={<UserIcon className="h-4 w-4" />}>
                      <input
                        type="text"
                        value={regName}
                        autoFocus
                        onChange={(e) => setRegName(e.target.value)}
                        placeholder="请输入用户名"
                        aria-label="用户名"
                        className="da-input"
                      />
                    </Field>
                    <Field label="邮箱（可选）" icon={<Mail className="h-4 w-4" />}>
                      <input
                        type="email"
                        value={regEmail}
                        onChange={(e) => setRegEmail(e.target.value)}
                        placeholder="name@company.com"
                        aria-label="邮箱"
                        className="da-input"
                      />
                    </Field>
                    <Field label="访问密钥" icon={<KeyRound className="h-4 w-4" />}>
                      <div className="relative">
                        <input
                          type={showRegKey ? "text" : "password"}
                          value={regKey}
                          onChange={(e) => setRegKey(e.target.value)}
                          placeholder="至少 6 位"
                          aria-label="访问密钥"
                          className="da-input pr-11"
                        />
                        <ToggleEye
                          show={showRegKey}
                          onToggle={() => setShowRegKey((s) => !s)}
                        />
                      </div>
                    </Field>
                    <Field label="确认访问密钥" icon={<Lock className="h-4 w-4" />}>
                      <div className="relative">
                        <input
                          type={showRegKey ? "text" : "password"}
                          value={regConfirm}
                          onChange={(e) => setRegConfirm(e.target.value)}
                          onKeyDown={(e) => e.key === "Enter" && submitRegister()}
                          placeholder="再输一次"
                          aria-label="确认访问密钥"
                          className="da-input pr-11"
                        />
                        <ToggleEye
                          show={showRegKey}
                          onToggle={() => setShowRegKey((s) => !s)}
                        />
                      </div>
                    </Field>
                  </div>

                  {error && (
                    <p className="mt-4 text-small text-danger">{error}</p>
                  )}

                  <button
                    type="submit"
                    onClick={submitRegister}
                    disabled={!regName.trim() || !regKey.trim() || submitting}
                    className="da-brand-btn mt-6 flex h-[42px] w-full items-center justify-center gap-2 text-body font-medium disabled:opacity-50"
                  >
                    {submitting ? "创建中…" : "创建账号"}
                    {!submitting && <ArrowRight className="h-4 w-4" />}
                  </button>
                </>
              ) : (
                <>
                  <h2 className="text-title font-semibold text-ink">欢迎回来</h2>
                  <p className="mt-1.5 text-small text-ink-3">
                    登录以继续使用你的分析会话
                  </p>

                  {showOidc && (
                    <button
                      type="button"
                      onClick={() => { location.href = "/api/v1/auth/oidc/login"; }}
                      className="mt-5 flex h-[42px] w-full items-center justify-center gap-2 rounded-control border border-brand-border bg-brand-soft text-body font-medium text-brand-hover transition hover:bg-brand-soft/70"
                    >
                      <ShieldIcon className="h-4 w-4" />
                      使用企业账号登录
                    </button>
                  )}

                  <div className={`mt-5 flex flex-col gap-4 ${showOidc ? "" : "mt-6"}`}>
                    <Field label="用户名" icon={<UserIcon className="h-4 w-4" />}>
                      <input
                        type="text"
                        value={loginName}
                        autoFocus={!showOidc}
                        onChange={(e) => setLoginName(e.target.value)}
                        placeholder="请输入用户名"
                        aria-label="用户名"
                        className="da-input"
                      />
                    </Field>
                    <Field label="访问密钥" icon={<KeyRound className="h-4 w-4" />}>
                      <div className="relative">
                        <input
                          type={showLoginKey ? "text" : "password"}
                          value={loginKey}
                          onChange={(e) => setLoginKey(e.target.value)}
                          onKeyDown={(e) => e.key === "Enter" && submitLogin()}
                          placeholder="请输入访问密钥"
                          aria-label="访问密钥"
                          className="da-input pr-11"
                        />
                        <ToggleEye
                          show={showLoginKey}
                          onToggle={() => setShowLoginKey((s) => !s)}
                        />
                      </div>
                    </Field>
                  </div>

                  {error && (
                    <p className="mt-4 text-small text-danger">{error}</p>
                  )}

                  <button
                    type="submit"
                    onClick={submitLogin}
                    disabled={!loginName.trim() || !loginKey.trim() || submitting}
                    className="da-brand-btn mt-6 flex h-[42px] w-full items-center justify-center gap-2 text-body font-medium disabled:opacity-50"
                  >
                    {submitting ? "登录中…" : "登录"}
                    {!submitting && <ArrowRight className="h-4 w-4" />}
                  </button>

                  <p className="mt-5 flex items-center justify-center gap-1.5 text-micro text-ink-3">
                    <Check className="h-3.5 w-3.5 text-verified" />
                    首次部署可直接注册创建管理员账号
                  </p>
                </>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

/** 表单字段：左侧图标 + 标签，下方输入。 */
function Field({
  label,
  icon,
  children,
}: {
  label: string;
  icon: ReactNode;
  children: ReactNode;
}) {
  return (
    <label className="block">
      <span className="mb-1.5 flex items-center gap-1.5 text-micro font-medium text-ink-2">
        <span className="text-ink-3">{icon}</span>
        {label}
      </span>
      {children}
    </label>
  );
}

/** 输入框右侧的显隐切换小图标按钮。 */
function ToggleEye({
  show,
  onToggle,
}: {
  show: boolean;
  onToggle: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onToggle}
      aria-label={show ? "隐藏密钥" : "显示密钥"}
      tabIndex={-1}
      className="absolute right-2.5 top-1/2 grid h-7 w-7 -translate-y-1/2 place-items-center rounded-control text-ink-3 transition hover:text-ink-2"
    >
      {show ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
    </button>
  );
}

/** OIDC 登录按钮的盾形图标（内联，不依赖额外库）。 */
function ShieldIcon({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      aria-hidden="true"
    >
      <path d="M12 2 4 5v6c0 5 3.4 8.5 8 11 4.6-2.5 8-6 8-11V5l-8-3Z" />
      <path d="m9 12 2 2 4-4" />
    </svg>
  );
}
