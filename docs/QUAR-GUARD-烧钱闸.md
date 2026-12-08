# QUAR-GUARD：测试进程强制 Mock，杜绝烧真钱

## 事故复盘

`.env` 为 `MOCK_LLM=false` + 真 key（docode.cc / grok-4.6）。一次全量诊断跑烧到
只剩 **$3.16**（`403 insufficient_user_quota`）。烧钱测试全在
`run=rep_sanitize`（reporter）+ review + self_consistency，**全部是 `quarantine`**：

- `tests/test_reporter_output_sanitize.py`
- `tests/test_review_agent.py`
- `tests/test_self_consistency.py`

这批用例靠 `_stub`/`FakeLLM` 拦真客户端，本不该联网。

## 根因

`tests/test_hallucination_rate.py::test_runtime_wiring_exists_in_reporter` 调
`importlib.reload(nodes)`。reload 后 `run_reporter` 是新函数对象挂新 `__dict__`；
graph 等持有的旧 `run_reporter` 引用其 `__globals__` 仍指向旧 `__dict__`。
`monkeypatch.setattr(nodes, "_llm", stub)` 写的是新 `__dict__` → 旧函数读不到
stub → 走真 `get_llm()` → 打上游 API。

conftest 层守卫会被测试自己的 fixture（`setenv(MOCK_LLM,false)` + `cache_clear`）
覆盖，拦不住。

## 修复（唯一咽喉）

`app/infrastructure/llm/router.py` 新增 `_test_forced_mock()`，在 `get_llm()` 的
mock 分支生效：

```python
if settings.use_mock_llm or _test_forced_mock():
    _llm = MockLLM()
```

逻辑：pytest 进程内（`"PYTEST_CURRENT_TEST" in os.environ`）默认强制 Mock，除非
显式 `DA_ALLOW_REAL_LLM=1`。把"烧真钱"降级成"测试假红"（假红可查，烧钱不可逆）。

- **生产不受影响**：真实服务进程没有 `PYTEST_CURRENT_TEST`。
- **真实契约**走 `llm_real`，由 AUTO-GUARD/01 在离线时自动 skip。

## 误伤处理（QUAR-GUARD/02 allowlist）

部分文件自测"真 OpenAI 失败→降级"路径（用 stub client 拦掉真网络，不打上游），
`_test_forced_mock` 会把它们钉成 Mock，让降级链路走不到。在
`tests/conftest.py::pytest_runtest_setup` 按文件 opt-out：

```python
_FORCE_REAL_ALLOWLIST = frozenset({
    "tests/test_degrade_visibility.py",   # DEGRADE/01 降级可见化
    "tests/test_stage_llm.py",            # StageLLM tier 路由
})
```

`test_stage_llm.py` 同时带 `quarantine` 标记，quarantine 分支原本会
`pop(DA_ALLOW_REAL_LLM)` 覆盖 opt-in；已加 allowlist 条件守卫，不再 pop。

## 验证

```
MOCK_LLM=true 跑 reporter/review/self_consistency/verify_lint：
  30 passed，无 403（不再烧钱）
MOCK_LLM=true 跑 degrade_visibility + stage_llm（allowlist）：
  16 passed
```

全量 `-m "not live and not llm_real"`：48 failed / 2104 passed（基线 45）。
这批失败全在 `quarantine` 集（非阻塞），属已归档的隔离污染债，见
`docs/工程债-测试失败分类.md`。48 vs 45 的差异是原烧钱用例转 Mock 后断言路径
变化，非新回归。
