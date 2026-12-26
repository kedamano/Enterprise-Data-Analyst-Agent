import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, cleanup, waitFor } from "@testing-library/react";
import type { AuthUser } from "@/lib/user";
import { AuthCentre } from "./AuthCentre";

vi.mock("@/lib/auth", () => ({ setApiKey: vi.fn() }));
vi.mock("@/lib/user", () => ({
  login: vi.fn(),
  register: vi.fn(),
}));

import { setApiKey } from "@/lib/auth";
import { login, register } from "@/lib/user";

function renderAuth() {
  const onAuthed = vi.fn();
  render(<AuthCentre onAuthed={onAuthed} />);
  return { onAuthed };
}

function switchToRegister() {
  fireEvent.click(screen.getByRole("button", { name: "注册" }));
}
function switchToLogin() {
  fireEvent.click(screen.getByRole("button", { name: "登录" }));
}
function submitButton(name: string | RegExp) {
  const btn = screen.getAllByRole("button", { name }).find((b) => (b as HTMLButtonElement).type === "submit");
  if (!btn) throw new Error(`找不到提交按钮：${name}`);
  return btn;
}

describe("AuthCentre", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(login).mockReset();
    vi.mocked(register).mockReset();
    vi.mocked(setApiKey).mockReset();
    cleanup();
  });

  it("初始态显示登录表单，空字段时提交按钮 disabled", () => {
    renderAuth();
    expect(screen.getByRole("heading", { name: "欢迎回来" })).toBeInTheDocument();
    expect(screen.getByPlaceholderText("请输入用户名")).toBeInTheDocument();
    expect(screen.getByPlaceholderText("请输入访问密钥")).toBeInTheDocument();
    expect(submitButton(/登录/)).toBeDisabled();
  });

  it("切换到注册模式：显示创建账号表单", () => {
    renderAuth();
    switchToRegister();
    expect(screen.getByRole("heading", { name: "创建账号" })).toBeInTheDocument();
    expect(screen.getByPlaceholderText("至少 6 位")).toBeInTheDocument();
    expect(screen.getByPlaceholderText("再输一次")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /创建账号/ })).toBeInTheDocument();
  });

  it("可以切回登录模式", () => {
    renderAuth();
    switchToRegister();
    switchToLogin();
    expect(screen.getByRole("heading", { name: "欢迎回来" })).toBeInTheDocument();
  });

  it("注册：访问密钥不足 6 位时显示错误且不调用 onAuthed", () => {
    const { onAuthed } = renderAuth();
    switchToRegister();
    fireEvent.change(screen.getByPlaceholderText("请输入用户名"), { target: { value: "alice" } });
    fireEvent.change(screen.getByPlaceholderText("至少 6 位"), { target: { value: "12345" } });
    fireEvent.change(screen.getByPlaceholderText("再输一次"), { target: { value: "12345" } });
    fireEvent.click(screen.getByRole("button", { name: /创建账号/ }));
    expect(screen.getByText("访问密钥至少 6 位")).toBeInTheDocument();
    expect(register).not.toHaveBeenCalled();
    expect(onAuthed).not.toHaveBeenCalled();
  });

  it("注册：两次密钥不一致显示错误", () => {
    const { onAuthed } = renderAuth();
    switchToRegister();
    fireEvent.change(screen.getByPlaceholderText("请输入用户名"), { target: { value: "alice" } });
    fireEvent.change(screen.getByPlaceholderText("至少 6 位"), { target: { value: "123456" } });
    fireEvent.change(screen.getByPlaceholderText("再输一次"), { target: { value: "654321" } });
    fireEvent.click(screen.getByRole("button", { name: /创建账号/ }));
    expect(screen.getByText("两次输入的密钥不一致")).toBeInTheDocument();
    expect(register).not.toHaveBeenCalled();
    expect(onAuthed).not.toHaveBeenCalled();
  });

  it("注册成功：调用 register 并触发 onAuthed", async () => {
    const { onAuthed } = renderAuth();
    vi.mocked(register).mockResolvedValue({ id: "1", username: "alice", role: "admin" } as unknown as AuthUser);
    switchToRegister();
    fireEvent.change(screen.getByPlaceholderText("请输入用户名"), { target: { value: "alice" } });
    fireEvent.change(screen.getByPlaceholderText("至少 6 位"), { target: { value: "123456" } });
    fireEvent.change(screen.getByPlaceholderText("再输一次"), { target: { value: "123456" } });
    fireEvent.click(screen.getByRole("button", { name: /创建账号/ }));
    await waitFor(() => expect(register).toHaveBeenCalledWith("alice", "123456", { email: undefined }));
    expect(onAuthed).toHaveBeenCalledTimes(1);
  });

  it("注册时后端不可达：fallback 到 setApiKey", async () => {
    const { onAuthed } = renderAuth();
    vi.mocked(register).mockRejectedValue(new Error("network down"));
    switchToRegister();
    fireEvent.change(screen.getByPlaceholderText("请输入用户名"), { target: { value: "bob" } });
    fireEvent.change(screen.getByPlaceholderText("至少 6 位"), { target: { value: "abcdef" } });
    fireEvent.change(screen.getByPlaceholderText("再输一次"), { target: { value: "abcdef" } });
    fireEvent.click(screen.getByRole("button", { name: /创建账号/ }));
    await waitFor(() => expect(setApiKey).toHaveBeenCalledWith("abcdef"));
    expect(onAuthed).toHaveBeenCalledTimes(1);
  });

  it("登录成功：调用 login 并触发 onAuthed", async () => {
    const { onAuthed } = renderAuth();
    vi.mocked(login).mockResolvedValue({ id: "1", username: "admin", role: "admin" } as unknown as AuthUser);
    fireEvent.change(screen.getByPlaceholderText("请输入用户名"), { target: { value: "admin" } });
    fireEvent.change(screen.getByPlaceholderText("请输入访问密钥"), { target: { value: "secretkey" } });
    fireEvent.click(submitButton(/登录/));
    await waitFor(() => expect(login).toHaveBeenCalledWith("admin", "secretkey"));
    expect(onAuthed).toHaveBeenCalledTimes(1);
  });

  it("登录时后端不可达：fallback 到 setApiKey", async () => {
    const { onAuthed } = renderAuth();
    vi.mocked(login).mockRejectedValue(new Error("connection refused"));
    fireEvent.change(screen.getByPlaceholderText("请输入用户名"), { target: { value: "admin" } });
    fireEvent.change(screen.getByPlaceholderText("请输入访问密钥"), { target: { value: "123456" } });
    fireEvent.click(submitButton(/登录/));
    await waitFor(() => expect(setApiKey).toHaveBeenCalledWith("123456"));
    expect(onAuthed).toHaveBeenCalledTimes(1);
  });

  it("登录：空字段按钮 disabled，不触发任何调用", () => {
    const { onAuthed } = renderAuth();
    const submit = submitButton(/登录/);
    expect(submit).toBeDisabled();
    fireEvent.click(submit);
    expect(login).not.toHaveBeenCalled();
    expect(onAuthed).not.toHaveBeenCalled();
  });

  it("注册表单 Enter 键触发 submit", async () => {
    const { onAuthed } = renderAuth();
    vi.mocked(register).mockResolvedValue({ id: "1", username: "bob", role: "viewer" } as unknown as AuthUser);
    switchToRegister();
    fireEvent.change(screen.getByPlaceholderText("请输入用户名"), { target: { value: "bob" } });
    fireEvent.change(screen.getByPlaceholderText("至少 6 位"), { target: { value: "123456" } });
    const confirm = screen.getByPlaceholderText("再输一次");
    fireEvent.change(confirm, { target: { value: "123456" } });
    fireEvent.keyDown(confirm, { key: "Enter" });
    await waitFor(() => expect(register).toHaveBeenCalled());
    expect(onAuthed).toHaveBeenCalledTimes(1);
  });

  it("密钥显隐按钮切换 input type", () => {
    renderAuth();
    const input = screen.getByPlaceholderText("请输入访问密钥") as HTMLInputElement;
    expect(input.type).toBe("password");
    fireEvent.click(screen.getByRole("button", { name: "显示密钥" }));
    expect(input.type).toBe("text");
  });
});
