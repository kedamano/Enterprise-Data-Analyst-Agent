"""Pytest fixtures for REAL-LLM testing of the Data Analyst Agent.

IMPORTANT (TDD integrity):
- 真模型套件的 endpoint / model / key 一律由 **`.env` 或 shell 环境变量**提供。
  本文件**不设** `LLM_BASE_URL` / `LLM_MODEL` 的默认值——设了会盖过 `.env`
  并把 key 发到错误端点（详见下方注释，这是一次被误判数轮的假红）。
- ``LLM_NO_FALLBACK`` is forced on so that a failed real-LLM call raises the
  real error instead of silently degrading to MockLLM (which would fake green).
  When credits run out or the endpoint is rate-limited, the test simply ERRORS —
  that is an upstream condition, not a code defect, and we do NOT special-case it.
"""
from __future__ import annotations

import os
from pathlib import Path

# PyCharm 默认工作目录可能是 tests/ —— 所有相对路径（.env / data/）基于项目根解析，
# 在导入任何 app 模块之前切到项目根，保证从任意目录启动 pytest 行为一致。
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
os.chdir(_PROJECT_ROOT)

# --- Must be set BEFORE any `app` module is imported (pydantic-settings reads
#     env at first get_settings() call). ---
#
# 这里**故意不再 setdefault(LLM_BASE_URL / LLM_MODEL)**。
# 原因（2026-09-15 实测）：`setdefault` 一旦生效，写进 os.environ 的值**优先级高于 .env**
# （pydantic-settings：环境变量 > .env 文件）。旧代码把 base_url 默认成 openrouter，
# 于是 .env 里的真 key 被发到了**另一个端点**，症状是
# `401 Missing Authentication header` —— 被连着几轮误读成"没有 key / 余额不足"（假红）。
# endpoint/model 一律由 .env 或 shell 提供；两者都没有时 settings 有自己的默认值
# （app/config.py），且因 key 为空 `use_mock_llm` 为真，
# `test_agent_real.py::test_llm_backend_is_real` 会**当场失败**——不会静默跑 mock（假绿）。
# QUAR/02：仅在调用方**没有显式**指定 MOCK_LLM 时才强制 false（真模型套件依赖它）。
# 此前无条件覆盖 → 本地有 .env（含真 key）时跑离线 pytest，即使命令行传了
# MOCK_LLM=true 也会被这里改成 false，于是 `use_mock_llm()` 判 False、**真打上游 API**
# 烧钱（实测一次全量复现被扣额度、403 insufficient_user_quota）。CI 无 .env 不受影响。
os.environ.setdefault("MOCK_LLM", "false")
# Real failures must surface as real errors (no silent mock fallback).
os.environ["LLM_NO_FALLBACK"] = "true"
# 测试默认与 .env 的中间件配置隔离（进程内 dict / JSONL / SQLite），
# 防止普通测试污染 live Redis/PG/Milvus；live 测试文件自行 monkeypatch 开启。
for _var in ("REDIS_URL", "POSTGRES_DSN", "MILVUS_HOST"):
    os.environ.setdefault(_var, "")

# --- 知识库两条 SQLite 路径隔离（必须在任何 `app` 导入之前设置）---
#
# `knowledge_tool._DB_PATH` 与 `knowledge_catalog._DB_PATH` 都是**模块级常量**，
# 在导入时求值。它们默认指向真实 `data/`，于是：
#   * 测试调 `get_catalog().create_base("诊断测试库")` 会往**真实目录**塞一条空库
#     （实测累积 16 条，直接出现在用户的知识库界面上）；
#   * 任何走 `get_store()` 的用例都会写真实分块表。
#
# 这里把两者指向真实库的**临时副本**：写入被隔离，而既有已种子内容（企业知识库
# 137 分块）仍然可见——测试若依赖它不会因此假红。
import shutil as _shutil
import tempfile as _tempfile

_KB_ISOLATION_DIR = Path(_tempfile.mkdtemp(prefix="da_kb_isolation_"))
for _db_name, _env_var in (("knowledge.db", "KNOWLEDGE_DB_PATH"),
                           ("knowledge_meta.db", "KNOWLEDGE_META_DB")):
    _src = _PROJECT_ROOT / "data" / _db_name
    _dst = _KB_ISOLATION_DIR / _db_name
    if _src.exists():
        _shutil.copy2(_src, _dst)   # 拷贝而非移动：真实库只读不动
    os.environ[_env_var] = str(_dst)

# MCP 预置隔离：data/mcp_servers.json 现在预置了本地只读 server（DBHub/DuckDB/Excel）。
# 普通测试不应在跑流水线时真的拉起 npx/uvx 子进程；需要测 MCP 的用例自己 monkeypatch 路径。
_MCP_ISOLATION_DIR = Path(_tempfile.mkdtemp(prefix="da_mcp_isolation_"))
os.environ.setdefault("MCP_SERVERS_PATH", str(_MCP_ISOLATION_DIR / "mcp_servers.json"))

import pytest

from app.config import get_settings
from app.infrastructure.llm.router import (
    OpenAILLM,
    get_llm,
    reset_llm,
)

# GATE-BLOCK/01 测试隔离：校准先验（ACCEPTANCE_GATE_BLOCK_CALIBRATED_FP_RATE）
# 从真实 `.env` 读入（本地实测已写回 0.0），而多数测试假设"未校准 → None"基线。
# 不能靠删除环境变量隔离：pydantic-settings 的 env_file=".env" 会在每次
# get_settings.cache_clear() 后重新从文件读入。这里在 setup 时备份 `.env`，
# 把该行临时清空，teardown 时按原始字节恢复（避免破坏用户真实配置）。
_CALIB_ENV_KEY = "ACCEPTANCE_GATE_BLOCK_CALIBRATED_FP_RATE"
_ENV_FILE = _PROJECT_ROOT / ".env"
_CALIB_ENV_BACKUP: dict[str, bytes | None] = {}


def pytest_collection_modifyitems(config, items):
    """AUTO-GUARD/01：按运行环境自动隔离危险用例，消除"忘带 -m 就烧钱"风险。

    三个 marker 的自动策略：

    - ``llm_real``：离线/mock 模式（MOCK_LLM=true 或无可用 key）下自动 skip。
      conftest 顶部 ``setdefault("MOCK_LLM","false")`` 意味着没显式设时默认真模型
      —— 本地有 .env（含真 key）时若忘带 ``-m "not llm_real"``，会真打上游烧钱
      （实测一次烧 $3.16 额度，403 insufficient_user_quota）。本钩子在检测到离线
      环境时主动拦下，显式设 ``MOCK_LLM=false`` 且有 key 时仍可手动跑。
    - ``quarantine`` / ``live``：不自动 skip（保持现有显式 ``-m`` 排除语义），
      因为它们不会产生费用或副作用，只是噪音/依赖问题。
    """
    import os as _os

    mock_env = _os.environ.get("MOCK_LLM", "").lower() in ("1", "true", "yes", "on")
    # 有真 key 且显式关 mock 才算"在线"；否则视作离线（CI 无 key / 本地忘设）
    has_key = bool(
        _os.environ.get("LLM_API_KEY", "").strip()
        or _os.environ.get("OPENAI_API_KEY", "").strip()
    )
    explicit_offline = mock_env or not has_key

    if not explicit_offline:
        return

    skip_llm_real = pytest.mark.skip(
        reason="AUTO-GUARD: llm_real 用例在离线/mock 模式下自动跳过（防烧钱）；"
        "显式设 MOCK_LLM=false + 提供 key 可覆盖此行为。"
    )
    for item in items:
        if "llm_real" in item.keywords:
            item.add_marker(skip_llm_real)


def pytest_runtest_setup(item):
    """QUAR-GUARD/01：``quarantine`` 用例一律 mock，杜绝全量跑时烧真钱。

    ``quarantine`` 的定义就是"已知隔离噪音 / 真实 API 依赖 / 历史 ordering flake"，
    按设计**不该依赖真网络**（真网契约走 ``llm_real``，由 AUTO-GUARD/01 兜底）。
    实测烧钱通道：reporter / review 这批 quarantine 用例显式 ``MOCK_LLM=false``，
    靠 ``_stub``/``FakeLLM`` 拦真客户端；全量 ordering 下 stub 失效 → 走真
    ``get_llm()`` → 烧光额度（实测 $3.16，403 insufficient_user_quota）。

    这里在 setup 阶段就把 ``mock_llm`` 钉成 True，把"烧真钱"降级成"测试假红"
    （假红可查，烧钱不可逆）。CI 的 quarantine job 本就无 ``.env`` 走 MockLLM，
    行为不变；本地有 ``.env`` 时从此不再因跑 quarantine 而烧钱。
    """
    # QUAR-GUARD/02：这批文件自测"真 OpenAI 失败→降级"路径，已用 stub client
    # 拦掉真网络（见 test_degrade_visibility._patch_openai_failure），不打上游。
    # _test_forced_mock 会把它们钉成 Mock，让降级链路走不到。按文件 opt-out。
    _FORCE_REAL_ALLOWLIST = frozenset({
        "tests/test_degrade_visibility.py",
        "tests/test_stage_llm.py",
    })
    import os as _os
    if item.nodeid.split("::")[0].replace("\\", "/") in _FORCE_REAL_ALLOWLIST:
        _os.environ["DA_ALLOW_REAL_LLM"] = "1"
    if "quarantine" not in item.keywords:
        return
    from app.config import get_settings
    from app.infrastructure.llm.router import reset_llm

    try:
        get_settings().mock_llm = True
    except Exception:
        pass
    reset_llm()
    # quarantine 按定义是离线用例：清掉可能让下游判"在线"的显式关闭意图。
    # 但 allowlist 文件已 opt-in，不能 pop 掉（它们靠这个变量走真降级路径）。
    _nodeid_file = item.nodeid.split("::")[0].replace("\\", "/")
    if _nodeid_file not in _FORCE_REAL_ALLOWLIST:
        _os.environ.pop("DA_ALLOW_REAL_LLM", None)


@pytest.fixture(autouse=True)
def _reset_state():
    """Fresh LLM/settings/cache/env/singletons — every test starts clean.

    覆盖的泄漏通道：
    - env var (AUTH_ENABLED / DATA_DB_URL / RESPONSE_CACHE_ENABLED / SHORT_TERM_TTL_S / ...)
    - settings lru_cache
    - LLM router 单例 (_llm)
    - response_cache / semantic_cache（跨测试持久化命中）
    - 模块级单例：QueryRewriter / reranker._ce_model / users_core._store
    - knowledge_tool EMV override
    """
    from app.core.tools.knowledge_tool import set_emv_override
    import os as _os

    # D61：把默认 QueryRewriter 单例归零。
    try:
        from app.core.rag.rewrite import reset_default_rewriter
        reset_default_rewriter()
    except Exception:
        pass

    reset_llm()
    # 顺序不能反：set_emv_override 内部 _resolve_emv() 会调 get_settings()。
    set_emv_override(None)

    # GATE-BLOCK/01 隔离：备份 .env 并把校准先验行临时清空（每测试恢复）。
    # 放在 get_settings.cache_clear() **之前**，这样重读时读到的是清空后的 .env。
    try:
        if _ENV_FILE.exists():
            _raw = _ENV_FILE.read_bytes()
            _CALIB_ENV_BACKUP["raw"] = _raw
            _lines = _raw.decode("utf-8").splitlines(keepends=True)
            _cleared = False
            _out = []
            for _line in _lines:
                if _line.lstrip().startswith(_CALIB_ENV_KEY + "="):
                    _out.append(f"{_CALIB_ENV_KEY}=\n")
                    _cleared = True
                else:
                    _out.append(_line)
            if _cleared:
                _ENV_FILE.write_bytes("".join(_out).encode("utf-8"))
    except Exception:
        _CALIB_ENV_BACKUP.pop("raw", None)

    get_settings.cache_clear()

    # 跨测试缓存隔离：response_cache._MEM 与 semantic_cache (SQLite)。
    try:
        from app.core.agents.data_analyst.response_cache import clear as _clear_resp
        _clear_resp()
    except Exception:
        pass
    try:
        from app.core.agents.data_analyst.semantic_cache import clear_semantic, _reset_connection
        clear_semantic(None)
        _reset_connection()
    except Exception:
        pass

    # 模块级单例归零（reranker CE model / token_budget / user store / knowledge_tool store）。
    try:
        from app.core.rag import rerank as _rr
        setattr(_rr, "_ce_model", None)
        setattr(_rr, "_ce_error", None)
    except Exception:
        pass
    try:
        from app.core.security import users_core as _uc
        setattr(_uc, "_store", None)
    except Exception:
        pass
    try:
        from app.core.memory import token_budget as _tb
        if hasattr(_tb, "_budgets"):
            getattr(_tb, "_budgets").clear()
    except Exception:
        pass

    # 记录 teardown 需要 restore 的 env vars（在 setup 时当前值未知，统一在 teardown 清理）。
    _leaked_env_keys = (
        "AUTH_ENABLED", "DATA_DB_URL", "RESPONSE_CACHE_ENABLED",
        "SHORT_TERM_TTL_S", "LONG_TERM_PATH", "CHECKPOINT_DIR",
    )

    # QUAR/01：快照当前 Settings 实例的**全部字段**。测试常直接
    # ``get_settings().xxx = True`` 改行为开关（review / blind_review / pitfall /
    # acceptance_gate / fail_guard_max / llm_hard_deadline_s …）；靠 cache_clear() 换新实例
    # 只在"下一个测试不读旧实例"时有效——任何持旧引用的代码仍读到脏值。这里在 setup
    # 抓一份快照，teardown 用 dataclass 字段逐个还原到**当前**实例，治本而非治标。
    try:
        import dataclasses as _dc
        _s_snapshot = get_settings()
        _snap = {f.name: getattr(_s_snapshot, f.name)
                 for f in _dc.fields(_s_snapshot) if hasattr(_s_snapshot, f.name)}
    except Exception:
        _snap = None

    # 外层（本次 pytest 运行）的 mock 意图，以 setup 时的 Settings 为准。
    # 不能靠 teardown 时读 os.environ["MOCK_LLM"]：monkeypatch 的 env 恢复发生在
    # 本 fixture teardown 之前，测试里 setenv(false) 已被还原，读不到真实意图。
    _outer_mock_intent = bool(_snap and _snap.get("mock_llm"))

    yield

    # ---- Teardown：逆向恢复 ----
    set_emv_override(None)
    reset_llm()
    # 先按快照还原字段（在 cache_clear 之前：还原到当前实例，任何持引用者都看到干净值），
    # 再 cache_clear 兜底换新实例。
    if _snap:
        try:
            _s_now = get_settings()
            for _k, _v in _snap.items():
                try:
                    setattr(_s_now, _k, _v)
                except Exception:
                    pass
        except Exception:
            pass
    get_settings.cache_clear()

    # QUAR/02 收尾：pydantic-settings 优先级是「env var > .env」只在**实例构造时**生效。
    # 上面的快照恢复把 fixture 临时改过的字段（如 reporter 测试 setenv MOCK_LLM=false 后
    # 写回 mock_llm=False）还原到旧实例，cache_clear() 换新实例时又从 .env 重读
    # mock_llm=False（.env 有真 key），从而绕过外层的 MOCK_LLM=true —— 下一个测试
    # get_llm() 会走真客户端烧钱（实测一轮烧 $3.16 额度，403 insufficient_user_quota）。
    # 这里在 cache_clear 之后**强制把环境变量的意图写回新实例**，是最后的兜底闸。
    # 无条件兜底：只要外层是 mock 模式（或进程显式设了 MOCK_LLM truthy），就把
    # mock_llm 钉回 True。烧钱事故（实测 $3.16，403 insufficient_user_quota）的
    # 通道正是：测试 A 显式 setenv(MOCK_LLM,false) → teardown 换新实例时从 .env
    # 重读 false → 测试 B 的 stub 被 ordering 破坏后走真客户端。这里在
    # cache_clear 之后强制写回，把"烧真钱"降级成"测试假红"（可查、不烧钱）。
    _env_mock = _os.environ.get("MOCK_LLM", "").lower() in ("1", "true", "yes", "on")
    if _outer_mock_intent or _env_mock:
        try:
            _s_final = get_settings()
            _s_final.mock_llm = True
        except Exception:
            pass

    for _k in _leaked_env_keys:
        _os.environ.pop(_k, None)

    # GATE-BLOCK/01 隔离 teardown：把 .env 恢复到测试前的原始字节（含校准先验）。
    # 放在 _os.environ 清理之后、下一次 cache_clear 之前，确保后续测试读到真实配置。
    try:
        if "raw" in _CALIB_ENV_BACKUP:
            _ENV_FILE.write_bytes(_CALIB_ENV_BACKUP.pop("raw"))
    except Exception:
        _CALIB_ENV_BACKUP.pop("raw", None)

    try:
        from app.core.agents.data_analyst.response_cache import clear as _clear_resp
        _clear_resp()
    except Exception:
        pass
    try:
        from app.core.agents.data_analyst.semantic_cache import clear_semantic, _reset_connection
        clear_semantic(None)
        _reset_connection()
    except Exception:
        pass
    try:
        from app.core.rag import rerank as _rr
        setattr(_rr, "_ce_model", None)
        setattr(_rr, "_ce_error", None)
    except Exception:
        pass
    try:
        from app.core.security import users_core as _uc
        setattr(_uc, "_store", None)
    except Exception:
        pass
    try:
        from app.core.memory import token_budget as _tb
        if hasattr(_tb, "_budgets"):
            getattr(_tb, "_budgets").clear()
    except Exception:
        pass

    # QUAR/01（续）：短期记忆 store 与工具覆盖栈是另外两个高频污染源。
    # - short_term._store：跨测试持久化的会话状态（TTL 测试 / tenant 测试会留脏键）
    # - 工具覆盖栈：replay / thread-safety 测试会 push overrides；若没 pop 干净，
    #   下一个测试的 sql_query 工具会看到上一轮的覆盖实现。
    try:
        from app.core.memory import short_term as _st
        if hasattr(_st, "_store") and isinstance(getattr(_st, "_store"), dict):
            getattr(_st, "_store").clear()
    except Exception:
        pass
    try:
        from app.core.agents.data_analyst import graph as _graph
        if hasattr(_graph, "_clear_tool_overrides"):
            _graph._clear_tool_overrides()
    except Exception:
        pass

@pytest.fixture
def session_id() -> str:
    import uuid

    return "real_" + uuid.uuid4().hex[:10]


@pytest.fixture(scope="session", autouse=True)
def _ensure_sample_db():
    """Make sure the SQLite sample exists so tool tests are deterministic."""
    import pathlib

    db = pathlib.Path("data/sample_enterprise.db")
    corrupted = False
    if db.exists():
        # 并发 pytest 进程曾把库写坏（"database disk image is malformed"）。
        # 这里做一次轻量完整性校验；损坏即重建，避免一轮测试集体假红。
        try:
            import sqlite3

            conn = sqlite3.connect(str(db))
            try:
                row = conn.execute("PRAGMA integrity_check").fetchone()
                corrupted = not row or str(row[0]).lower() != "ok"
            finally:
                conn.close()
        except sqlite3.Error:
            corrupted = True
    if corrupted:
        db.unlink(missing_ok=True)
    if not db.exists():
        from scripts.generate_sample import main as gen_main

        gen_main()
    yield
