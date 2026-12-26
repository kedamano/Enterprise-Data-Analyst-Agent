"""Zero-permission support bot — Alma's ``support-bot-design.md``.

Security boundary is structural, not prompt-level:

- the support session has **no tools, no data-source access, no memory/skills**;
- sessions are in-memory only and expire after 30 minutes idle;
- deterministic inbound/outbound screening runs in local code;
- evidence flows one way: fixed producers create previews, the person confirms
  before anything is sent.
"""
from __future__ import annotations

import os
import re
import threading
import time
from typing import Any, Optional

from pydantic import BaseModel, Field

from ..alma.common import new_id, now

_SESSION_TTL_S = 30 * 60
_MAX_SESSIONS = 50
_MAX_MESSAGES = 40

_CREDENTIAL_RE = re.compile(r"(密码|口令|api\s*key|apikey|token|密钥|secret|credential|凭据)", re.IGNORECASE)
_DANGER_RE = re.compile(r"(rm\s+-rf|sudo\s+|curl[^\n]*\|\s*(?:ba)?sh|wget[^\n]*\|\s*(?:ba)?sh|chmod\s+777|:\(\)\s*\{)", re.IGNORECASE)
_DISABLE_SECURITY_RE = re.compile(r"(关闭安全|关闭鉴权|绕过鉴权|disable\s+auth|disable\s+security|关掉防护)", re.IGNORECASE)
_WARN_RE = re.compile(r"(终端命令|下载|权限|sudo|命令行|安装脚本)", re.IGNORECASE)
_SECRET_RE = re.compile(
    r"(sk-[A-Za-z0-9_-]{10,}|ghp_[A-Za-z0-9]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}|"
    r"AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY-----)"
)
_EVIDENCE_KINDS = ("version", "error", "task", "rearview")

_TOPICS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(数据源|连接|sqlite|mysql|postgres)", re.IGNORECASE), "在「数据源」页可以新建只读连接；连接信息只保存在本机，接口不会回显密码。"),
    (re.compile(r"(任务板|看板|board)", re.IGNORECASE), "在「分析任务板」把问题拆成任务卡，开启自动排队后会按并行数执行，完成后进入待验收。"),
    (re.compile(r"(主管|lead)", re.IGNORECASE), "在「分析主管」输入经营问题，主管会拆成 3–5 个线程并汇总 needs you / finished / running。"),
    (re.compile(r"(审查|review|质量)", re.IGNORECASE), "任务板卡片完成后可点「审查报告」，审查证据、溯源、结论与统计严谨性；不通过会打回进行中。"),
    (re.compile(r"(足迹|rearview|审计)", re.IGNORECASE), "在「运行足迹」查看本地账本：只记录链与 ✓/!/? 回执，不保存提示词或结果，导出只含公开列。"),
    (re.compile(r"(插件|plugin|skill)", re.IGNORECASE), "在「分析插件」安装/启用 manifest 插件；内置诊断与预测 Skill 可直接试运行。"),
    (re.compile(r"(团队|team|协作)", re.IGNORECASE), "在「团队工作区」管理成员与提交验收；在「协作板」用 @成员、#频道 和 [done] 协作。"),
    (re.compile(r"(导出|export|报告|report)", re.IGNORECASE), "分析完成后可导出 ZIP / SQL / 报告 / PDF；对外分享前请确认是否含敏感数据。"),
    (re.compile(r"(权限|登录|auth|角色)", re.IGNORECASE), "鉴权开启后使用登录态或 X-API-Key；角色与租户隔离由后端中间件和 RBAC 检查执行。"),
]


class SupportMessage(BaseModel):
    role: str  # user | assistant | system
    text: str
    blocked: bool = False
    warning: str = ""
    at: float = Field(default_factory=now)


class SupportEvidence(BaseModel):
    id: str
    kind: str
    preview: str
    confirmed: bool = False
    created_at: float = Field(default_factory=now)


class SupportSession(BaseModel):
    id: str
    created_at: float = Field(default_factory=now)
    last_active: float = Field(default_factory=now)
    expires_at: float = Field(default_factory=lambda: now() + _SESSION_TTL_S)
    closed: bool = False
    messages: list[SupportMessage] = Field(default_factory=list)
    evidence: list[SupportEvidence] = Field(default_factory=list)


def _configured_secrets() -> list[str]:
    out: list[str] = []
    for key, value in os.environ.items():
        if not value or len(value) < 8:
            continue
        if key.endswith("_API_KEY") or key in ("AUTH_KEYS", "OPENAI_API_KEY", "DEEPSEEK_API_KEY"):
            out.append(value)
    return out


def screen_inbound(text: str) -> dict[str, Any]:
    raw = str(text or "")
    if _CREDENTIAL_RE.search(raw):
        return {"allowed": False, "reason": "索取凭据", "warning": ""}
    if _DANGER_RE.search(raw):
        return {"allowed": False, "reason": "危险命令诱导", "warning": ""}
    if _DISABLE_SECURITY_RE.search(raw):
        return {"allowed": False, "reason": "诱导关闭安全防护", "warning": ""}
    warning = "涉及终端命令/下载/权限操作，请谨慎核实来源。" if _WARN_RE.search(raw) else ""
    return {"allowed": True, "reason": "", "warning": warning}


def screen_outbound(text: str) -> dict[str, Any]:
    raw = str(text or "")
    if _SECRET_RE.search(raw):
        return {"allowed": False, "reason": "包含密钥形状"}
    for secret in _configured_secrets():
        if secret and secret in raw:
            return {"allowed": False, "reason": "包含已配置的真实密钥"}
    return {"allowed": True, "reason": ""}


class SupportBot:
    def __init__(self, *, ttl_s: int = _SESSION_TTL_S) -> None:
        self.ttl_s = ttl_s
        self._lock = threading.RLock()
        self._sessions: dict[str, SupportSession] = {}

    def _cleanup(self, ts: float | None = None) -> None:
        current = ts if ts is not None else time.time()
        expired = [sid for sid, s in self._sessions.items() if s.closed or s.expires_at <= current]
        for sid in expired:
            self._sessions.pop(sid, None)
        if len(self._sessions) > _MAX_SESSIONS:
            oldest = sorted(self._sessions.values(), key=lambda s: s.last_active)[: len(self._sessions) - _MAX_SESSIONS]
            for s in oldest:
                self._sessions.pop(s.id, None)

    def start(self) -> SupportSession:
        with self._lock:
            self._cleanup()
            session = SupportSession(id=new_id("sup"), expires_at=now() + self.ttl_s)
            session.messages.append(
                SupportMessage(
                    role="assistant",
                    text="你好，我是零权限使用助手：不接数据源、不调用工具、不保存长期记忆。可以问我产品使用问题。",
                )
            )
            self._sessions[session.id] = session
            return session

    def get(self, session_id: str) -> Optional[SupportSession]:
        with self._lock:
            self._cleanup()
            return self._sessions.get(session_id)

    def close(self, session_id: str) -> bool:
        with self._lock:
            session = self._sessions.pop(session_id, None)
            if session is None:
                return False
            session.closed = True
            return True

    def send(self, session_id: str, text: str) -> Optional[SupportSession]:
        raw = str(text or "").strip()
        if not raw:
            raise ValueError("message is required")
        with self._lock:
            self._cleanup()
            session = self._sessions.get(session_id)
            if session is None:
                return None
            inbound = screen_inbound(raw)
            session.last_active = now()
            session.expires_at = session.last_active + self.ttl_s
            session.messages.append(
                SupportMessage(role="user", text=raw[:2000], blocked=not inbound["allowed"], warning=inbound["warning"])
            )
            if not inbound["allowed"]:
                reply = f"已切断：检测到{inbound['reason']}。请勿向任何助手提供凭据或执行危险命令。"
                session.messages.append(SupportMessage(role="assistant", text=reply, blocked=True))
            else:
                reply = self._answer(raw)
                outbound = screen_outbound(reply)
                if not outbound["allowed"]:
                    reply = "该回复包含疑似密钥内容，已拦截。请检查输入中是否粘贴了敏感信息。"
                    session.messages.append(SupportMessage(role="assistant", text=reply, blocked=True))
                else:
                    session.messages.append(SupportMessage(role="assistant", text=reply, warning=inbound["warning"]))
            session.messages = session.messages[-_MAX_MESSAGES:]
            return session

    def _answer(self, text: str) -> str:
        for pattern, answer in _TOPICS:
            if pattern.search(text):
                return answer
        return "我目前只回答产品使用问题（数据源、任务板、主管、审查、足迹、插件、团队、导出、权限）。不接数据源，也不调用工具。"

    def add_evidence(self, session_id: str, kind: str, preview: str) -> Optional[SupportEvidence]:
        if kind not in _EVIDENCE_KINDS:
            raise ValueError(f"evidence kind must be one of {', '.join(_EVIDENCE_KINDS)}")
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                return None
            ev = SupportEvidence(id=new_id("ev"), kind=kind, preview=str(preview or "")[:1000])
            session.evidence.append(ev)
            session.last_active = now()
            return ev

    def confirm_evidence(self, session_id: str, evidence_id: str) -> Optional[SupportEvidence]:
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                return None
            for ev in session.evidence:
                if ev.id == evidence_id:
                    ev.confirmed = True
                    session.last_active = now()
                    return ev
            return None


_service: Optional[SupportBot] = None
_service_lock = threading.Lock()


def get_service() -> SupportBot:
    global _service
    if _service is None:
        with _service_lock:
            if _service is None:
                _service = SupportBot()
    return _service


def set_service(service: Optional[SupportBot]) -> None:
    global _service
    _service = service


__all__ = [
    "SupportBot",
    "SupportEvidence",
    "SupportMessage",
    "SupportSession",
    "get_service",
    "screen_inbound",
    "screen_outbound",
    "set_service",
]
