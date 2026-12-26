import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, cleanup, waitFor, fireEvent } from "@testing-library/react";
import { AuthCentre } from "./AuthCentre";

vi.mock("@/lib/auth", () => ({ setApiKey: vi.fn() }));
vi.mock("@/lib/user", () => ({
  login: vi.fn(),
  register: vi.fn(),
}));

import { setApiKey } from "@/lib/auth";
import { login, register } from "@/lib/user";

function submitButton(name: string | RegExp) {
  const btn = screen.getAllByRole("button", { name }).find((b) => (b as HTMLButtonElement).type === "submit");
  if (!btn) throw new Error(`找不到提交按钮：${name}`);
  return btn;
}

describe("AuthCentre OIDC 流程", () => {
  let fetchSpy: ReturnType<typeof vi.spyOn>;
  let setHref: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(login).mockReset();
    vi.mocked(register).mockReset();
    vi.mocked(setApiKey).mockReset();
    cleanup();

    setHref = vi.fn();
    const originalLocation = window.location;
    Object.defineProperty(window, "location", {
      configurable: true,
      value: new Proxy(originalLocation, {
        set(_t, prop, value) {
          if (prop === "href") setHref(String(value));
          return true;
        },
      }),
    });

    fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ configured: false, issuer: null }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
  });

  afterEach(() => {
    fetchSpy?.mockRestore();
    cleanup();
  });

  it("默认渲染：用户名输入框可见；OIDC 按钮隐藏", async () => {
    render(<AuthCentre onAuthed={vi.fn()} />);
    expect(screen.getByPlaceholderText("请输入用户名")).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.queryByText("使用企业账号登录")).not.toBeInTheDocument();
    });
  });

  it("OIDC 配置探测成功 → OIDC 按钮显示", async () => {
    fetchSpy.mockResolvedValue(
      new Response(JSON.stringify({ configured: true, issuer: "https://auth.example.com" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    render(<AuthCentre onAuthed={vi.fn()} />);
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "使用企业账号登录" })).toBeInTheDocument();
    });
  });

  it("OIDC 跳转：点 OIDC 按钮 → location.href 含 /api/v1/auth/oidc/login", async () => {
    fetchSpy.mockResolvedValue(
      new Response(JSON.stringify({ configured: true, issuer: "https://auth.example.com" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    render(<AuthCentre onAuthed={vi.fn()} />);
    const oidcBtn = await screen.findByRole("button", { name: "使用企业账号登录" });
    fireEvent.click(oidcBtn);
    await waitFor(() => {
      expect(setHref).toHaveBeenCalled();
      expect(String(setHref.mock.calls[0]?.[0])).toContain("/api/v1/auth/oidc/login");
    });
  });

  it("登录失败：login 返回错误 + fallback 也失败 → 显示错误提示", async () => {
    vi.mocked(login).mockRejectedValue(new Error("认证失败"));
    vi.mocked(setApiKey).mockImplementation(() => {
      throw new Error("本地写入失败");
    });
    const onAuthed = vi.fn();
    render(<AuthCentre onAuthed={onAuthed} />);
    fireEvent.change(screen.getByPlaceholderText("请输入用户名"), { target: { value: "baduser" } });
    fireEvent.change(screen.getByPlaceholderText("请输入访问密钥"), { target: { value: "wrongpwd" } });
    fireEvent.click(submitButton(/登录/));
    await waitFor(() => {
      const errEl = document.querySelector(".text-danger");
      expect(errEl?.textContent).toBeTruthy();
    });
    expect(onAuthed).not.toHaveBeenCalled();
  });

  it("登录成功：login 成功 → onAuthed 调用", async () => {
    vi.mocked(login).mockResolvedValue({ id: "1", username: "alice", role: "admin" } as never);
    const onAuthed = vi.fn();
    render(<AuthCentre onAuthed={onAuthed} />);
    fireEvent.change(screen.getByPlaceholderText("请输入用户名"), { target: { value: "alice" } });
    fireEvent.change(screen.getByPlaceholderText("请输入访问密钥"), { target: { value: "correctPwd" } });
    fireEvent.click(submitButton(/登录/));
    await waitFor(() => expect(onAuthed).toHaveBeenCalledTimes(1));
  });
});
