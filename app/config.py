from __future__ import annotations

import json
from functools import lru_cache
from typing import Annotated, Any, Optional

from pydantic import Json, ValidationInfo, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _as_list(v: Any) -> Any:
    """Allow list-like settings to be given as a JSON string in ``.env``.

    ``Json`` metadata keeps pydantic-settings from force-parsing the raw env
    string as JSON, so we can accept the friendlier comma-separated form too.
    Empty string → ``[]``; a ``[``/``{`` opener is delegated to ``json.loads``.
    """
    if v is None:
        return []
    if isinstance(v, str):
        s = v.strip()
        if not s:
            return []
        if s[0] in "[{":
            try:
                return json.loads(s)
            except json.JSONDecodeError:
                return [item.strip() for item in s.split(",") if item.strip()]
        return [item.strip() for item in s.split(",") if item.strip()]
    return v


# ``Json()`` (an *instance* — the bare class does NOT match) marks the field
# non-complex to pydantic-settings, so the raw env string reaches our validator
# instead of being force-decoded as JSON. That lets ``.env`` use a friendly
# comma-separated list while still accepting a JSON array.
StrList = Annotated[list[str], Json()]
DictList = Annotated[list[dict[str, Any]], Json()]
AnyList = Annotated[list[Any], Json()]


class Settings(BaseSettings):
    """Application configuration loaded from environment / ``.env`` file.

    Mirrors the ``project-python`` layout: every external system is optional and
    degrades to an in-process fallback when its connection string is absent, so
    the service can boot and be developed locally without a full middleware
    stack.
    """

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", case_sensitive=False
    )

    # --- App ---
    app_name: str = "Enterprise Data Analyst Agent"
    environment: str = "development"
    log_level: str = "INFO"
    log_format: str = "text"  # "text" | "json"（结构化 JSON 输出，便于 Loki/ELK 消费）
    api_prefix: str = "/api/v1"
    cors_origins: list[str] = []

    @field_validator(
        "llm_routes", "llm_fallback_models", "llm_provider_only", "llm_provider_ignore",
        mode="plain",
    )
    @classmethod
    def _normalize_list_fields(cls, v: Any) -> Any:
        return _as_list(v)

    # --- LLM gateway (OpenAI-compatible) ---
    llm_api_key: str = ""
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-4o-mini"
    # P2-2：视觉（多模态）模型。空 = 复用 llm_model（多数兼容端点 gpt-4o-mini
    # 本身支持视觉）。若视觉能力在独立模型/端点上，可单独配置。
    llm_vision_model: str = ""
    # 0.0 for reproducible evaluation / production; raise for creative variation.
    llm_temperature: float = 0.0
    # 默认不超过常见免费/低额度上游（如 OpenRouter）的剩余余额，避免 402。
    # 真实环境若额度充足可调高；agent 各阶段 JSON 响应通常在 2k 以内。
    llm_max_tokens: int = 2048
    llm_timeout_s: int = 120
    # **墙钟兜底**（秒）：与传输层 timeout 无关的硬上限。
    #
    # 为什么需要它：httpx 的 read timeout **每收到一块数据就重置**——上游只要周期性
    # 吐 keep-alive 字节（网关/反代常见），`llm_timeout_s` 就**永不触发**。
    # 2026-09-14 实测：进程在 analyst 的 LLM 调用上挂了 **>3 小时**（CPU=0s，等 I/O），
    # 而配置是 timeout=300 + 5 次重试 —— 整轮评测被永久占住，且无任何告警。
    #
    # 必须**大于** llm_timeout_s（否则会误杀正常但慢的调用：实测单次 context 调用可到 253s）。
    # 设为 0 = 关闭兜底（退回旧行为，便于排障）。
    llm_hard_deadline_s: float = 600.0
    llm_max_retries: int = 5
    # D42：**prompt 预算强制**（tokens，按 CJK 感知的字符代理估算）。
    #
    # 此前 `memory/budget.py` 的 `fit_to_budget` **只在测试里被调用过**（app/ 下零命中），
    # 于是 `build_user_message` 直接 `json.dumps(task_context)`——而 analyst 的 payload
    # 带 `tool_results[].output.rows`，8 个工具结果轻易把单次 prompt 推到十几万字符。
    #
    # 超预算时按优先级压缩（先砍行数据 → 再丢最旧工具结果 → 最后只留 context/plan），
    # **压缩说明会写进 prompt 的 `<context_budget>` 块**（不许静默）。
    # 实测正常单次 prompt 约 5–9k tokens，16000 只兜异常大的尾巴、不动正常链路。
    # 设 0 = 关闭（退回旧行为）。
    prompt_budget_tokens: int = 16000
    # D43：**单会话（按 run）token 熔断**。
    #
    # 单次运行的成本此前**没有硬上限**：REPLAN 循环 / 失败重试 / 多模型链回落，
    # 任一环节打滑都会让同一轮不断发请求。实测一次 `--only-real` 全量约 **91 万** tokens
    # （正常），但没有任何东西阻止它变成 9000 万。
    #
    # 默认 **200 万**：明显高于一次正常全量（≈91 万），给重规划留足余量，
    # 又能兜住真正的打滑。**默认值不能打断正常跑**——这条与 D42 同源。
    # 设 0 = 关闭。
    session_token_budget: int = 2_000_000
    # D44：**日志采样比例**（1.0 = 不采样）。高并发下每个节点一条 [span] INFO，
    # 量级随请求线性上涨。**只采"正常"，失败永不采样**——采掉失败日志等于故障自愈。
    # 写成 0/负数 = 不采样（而不是全丢弃：静音日志不是采样，是失明）。
    log_sample_ratio: float = 1.0
    # **推理模型**的思考预算：none | low | medium | high。
    # 留空 = 不注入该字段（默认行为，非推理模型不受影响）。
    # 为什么必须有这个开关（实测 glm-5.3，8k prompt）：
    #   不给约束 → 15352/16384 token 花在 reasoning、正文被截断（finish=length）、单次 504s；
    #   设 none   → reasoning ~41 token、单次 ~10s。
    # 即"推理预算"决定这个模型**能不能用**，不是性能优化。
    llm_reasoning_effort: str = ""
    # token 计费价（USD / 每百万 token）。
    # **未设置 = 单价未知** → eval 报 `cost=None`（"不知道多少钱"）；
    # **显式设 0 = 已知免费** → eval 报 `0.0`（"确实不花钱"）。
    # 这两件事必须能区分：此前用 0.0 兼表"未知"，于是免费模型（真 0）与
    # 没配单价在报告里长得一模一样，成本列**恒为 None**，谁也没法发现。
    cost_input_per_mtok: Optional[float] = None
    cost_output_per_mtok: Optional[float] = None
    # 三态熔断（project-python circuit_breaker 同款）：连续失败超过阈值 → OPEN，
    # Open 态跳过网络直降级；recovery 后进 HALF_OPEN 放行一次探测。
    cb_failure_threshold: int = 5
    cb_recovery_timeout_s: float = 60.0
    # 多供应商路由（可选）：JSON 数组，每项 {model, base_url?, api_key?, priority?, weight?}
    # 例：[{"model":"deepseek/deepseek-chat","base_url":"https://openrouter.ai/api/v1","priority":0,"weight":3},
    #       {"model":"gpt-4o-mini","base_url":"https://api.openai.com/v1","priority":1,"weight":1}]
    # 未配置时退化为单模型 OpenAILLM。
    llm_routes: DictList = []
    # Dynamic provider routing（OpenRouter）：让上游在多个 provider 间挑不拥堵的那个。
    #   provider_sort: "price" | "throughput" | "latency"  → 排序偏好
    #   provider_allow_fallbacks: 允许上游在同模型的其他 provider 间自动故障转移
    #   provider_only/ignore:    白/黑名单（逗号分隔），如 only="Google AI Studio"
    # 非 OpenRouter 端点会忽略这些字段，因此默认开启是安全的。
    provider_sort: str = "throughput"
    provider_allow_fallbacks: bool = True
    llm_provider_only: StrList = []
    llm_provider_ignore: StrList = []
    # LLM_ROUTES_FALLBACK：主模型/主端点失败或被限流时，按序自动尝试的备用模型链。
    # 每项为模型 id 字符串（复用 llm_base_url/llm_api_key），或 {model, base_url?, api_key?}。
    # 典型用途：OpenRouter 免费池某模型 429（上游共享池限流）时自动切到下一免费模型。
    # 例：["google/gemma-4-31b-it:free", "nvidia/nemotron-nano-12b-v2-vl:free"]
    llm_fallback_models: AnyList = []
    # P0-4/RATE：429/5xx 等限流错误即使被标记为"可重试"，也要尊重上游 Retry-After
    # 并给足退避；0 = 使用内置默认（起 3s、封顶 90s、指数 2x、最多 llm_max_retries 次）。
    llm_rate_limit_wait_s: float = 0.0
    # 测试/调试时设为 true：真实 LLM 调用失败直接抛错，禁止静默降级到 Mock（避免假绿）
    llm_no_fallback: bool = False
    # When true (or when no api key is set) the orchestration uses a deterministic
    # mock responder so the full pipeline can run end-to-end without network access.
    mock_llm: bool = False

    # --- Prompt 注入防御 ---
    # 双层防御：结构清洗 + 注入检测（fail-open；guard 异常绝不影响主分析）。
    prompt_guard_enabled: bool = True
    prompt_guard_action: str = "redact"    # passthrough | redact | block
    prompt_guard_log_level: str = "WARNING"

    # --- Enterprise analytical data source (what the agent queries) ---
    # Demo default points to a bundled SQLite sample; production overrides with a
    # postgres/warehouse DSN. Supports dialects: sqlite, postgresql, mysql.
    data_db_url: str = "sqlite:///./data/sample_enterprise.db"
    data_db_dialect: str = "sqlite"
    # E7/01 命名数据源（可选）：JSON 数组或 `name=url` 逗号列表。
    # 不填 = 只用主源；配置写坏会被忽略并 warning（不阻塞启动）。
    # 明确不做跨源 JOIN —— 需要跨源请在各自源取数后用 python_analysis 合并。
    data_sources: str = ""
    # E7/02 页面「新建连接」的落盘文件：与 DATA_SOURCES 合并（local 同名覆盖 env，
    # default 主源不可覆盖）。明文密码信任边界与 .env 相同。
    datasource_store_path: str = "data/datasources.json"

    # --- Knowledge base (RAG) ---
    knowledge_enabled: bool = True
    # Milvus 接法（三选一，优先级从上到下）：
    #   1) milvus_lite_path = "./data/milvus_lite"  → **Milvus Lite** 嵌入式本地库
    #      （会创建同名目录；pymilvus 硬要求 URI 以 .db 结尾，适配层会自动补后缀），
    #      无需服务端，便于本机/CI 真实验证。
    #      ⚠️ 必须用**独立**环境变量 MILVUS_LITE_PATH：pymilvus 自身会读 MILVUS_URI 并在
    #      import 时按 http(s):// 解析，若把文件路径塞进 MILVUS_URI 会导致 pymilvus 直接崩。
    #   2) milvus_uri = "http://host:19530"（真实服务端，与 pymilvus 原生变量一致）
    #   3) milvus_host + milvus_port（向后兼容）
    milvus_lite_path: str = ""
    milvus_uri: str = ""
    milvus_host: str = ""
    milvus_port: int = 19530
    milvus_collection: str = "da_knowledge"
    # Milvus 连接墙钟预算（秒）：Milvus Lite 目录锁被其他进程持有（如常驻
    # uvicorn 仍在运行）时 ``MilvusClient(uri=...)`` 会**无限阻塞**在文件锁上，
    # 不抛异常——表现为"CPU 不动、无 traceback、回退 SQLite 永远走不到"。
    # 超时后按 fail_ttl 缓存失败，避免每步都重新撞锁。
    milvus_connect_timeout_s: float = 5.0
    milvus_fail_ttl_s: float = 300.0
    embed_model: str = "all-MiniLM-L6-v2"
    rerank_enabled: bool = True
    # 可选的 cross-encoder 重排模型（空 = 用确定性短语亲和重排，避免依赖外部模型）
    rerank_cross_encoder: str = ""
    # 嵌入模型加载墙钟预算（秒）：超时即禁用嵌入、降级为纯 BM25 检索，避免
    # sentence-transformers 在本机联网校验/首次加载时无限阻塞入库与检索。
    embed_load_timeout_s: float = 25.0
    # RAG-01 低置信兜底：首条短语亲和分低于此值即判「低置信」，**内容不下发**给模型。
    #
    # 0.15 是**量出来的**，不是拍的：黄金集 6 正例的首条亲和分为 0.188~0.500，
    # 唯一负例 0.111（字面沾边）或 0.000（无重合）。两侧余量都不大，改这个值
    # 必须重跑 `tests/test_rag_confidence.py::test_calibration_holds_on_the_real_golden_set`
    # 与 `::test_golden_positive_queries_stay_high_confidence`。标定表见
    # `docs/specs/RAG/01-low-confidence-fallback.md` §2.1.1。
    #
    # ⚠️ 别拿 `rerank_score` 当阈值：它是 `0.8×亲和 + 0.2×RRF归一`，归一化项有**地板分**
    # （完全无关的首条也能拿到 0.2×1.0），同一批样本在 RERANK_ENABLED 开/关下会得出
    # 相反的结论。判级只用亲和分这一个尺度。
    rag_min_confidence: float = 0.15
    # RAG-01 §4：字面重合但语义无关的 echo（如 FAQ 问句的复述首条）靠亲和分压不下去，
    # 需要 cross-encoder / embedding。当 CE 启用时，confidence 改以首条 `rerank_score`
    # 为判据，并用本字段独立校准；CE 停用/失败时退回 `rag_min_confidence` + phrase_affinity。
    # 默认 0.5 = 中等锚点；真 CE golden 标定时按 §2.1.1 两侧余量方法重算回填。
    rag_cross_encoder_confidence_threshold: float = 0.5

    # E4/03 caliber LLM 语义判读：默认关（"标 [待真实验验证]"）；打开后由 LLM 给报告里的
    # 指标口径/限定词做语义复核，产出 semantic_mismatch issues（仅收紧，不触 REPLAN）。
    caliber_llm_enabled: bool = False

    # D59 嵌入版本迁移：写入 chunk 的嵌入模型快照；rotate() 不自动 reembed
    embed_model_version: str = "v1"  # 字符串标签（"v1"/"bge-v1.5"），非数值
    # D58 嵌入失败自愈：重试预算、批大小、调度间隔、TTL
    embed_retry_max: int = 3        # 失败次数超过此值 → abandoned
    embed_retry_batch: int = 100    # 单次 scheduler tick 最多重试的 chunk 数
    embed_retry_interval_s: int = 3600  # 后台 scheduler 运行间隔（秒），0=禁用
    # D60 多跳检索 + 子问题拆分
    rag_multi_hop_enabled: bool = True          # 总开关；关闭 → 单跳直通
    rag_multi_hop_max_splits: int = 3            # 单 query 最多拆成几个子 query
    rag_multi_hop_min_query_len: int = 20        # query 低于此长度不拆
    rag_multi_hop_min_piece_len: int = 4         # 每段至少这么多字符才算有效段
    # D61 Query 改写：在检索前把口语 query 压成关键词短语 + 同义 phrasing
    rag_query_rewrite_enabled: bool = True        # 总开关；False → 整个改写层短路
    rag_query_rewrite_synonym_path: str = ""      # 行业词表文件路径（空 = 不解词）
    rag_query_rewrite_max_alternatives: int = 2   # 改写后保留的同义 phrasing 上限
    rag_query_rewrite_min_len: int = 4            # 改写后 < 此长度 → 退回原 query
    # D62 字面回声检测：首条 = 问题的字面复述 → 判 low（basis=echo_question）
    rag_echo_demotion_enabled: bool = True        # 总开关；False → 退化回 D53 判级
    rag_echo_ratio_max: float = 1.5               # chunk 长度 ≤ ratio_max × query → echo
    rag_echo_min_chars: int = 8                   # query 至少这么长才进场（极短 query 避误伤）

    @field_validator("rag_multi_hop_max_splits", "rag_multi_hop_min_query_len",
                     "rag_multi_hop_min_piece_len",
                     "rag_query_rewrite_max_alternatives", "rag_query_rewrite_min_len",
                     mode="before")
    @classmethod
    def _coerce_positive_int(cls, v: Any, info: ValidationInfo) -> int:
        try:
            n = int(v)
        except (TypeError, ValueError):
            # 非法 → 退回该字段默认值
            return {"rag_multi_hop_max_splits": 3,
                    "rag_multi_hop_min_query_len": 20,
                    "rag_multi_hop_min_piece_len": 4,
                    "rag_query_rewrite_max_alternatives": 2,
                    "rag_query_rewrite_min_len": 4}.get(info.field_name or "", 1)
        return max(1, n)

    @field_validator("rag_echo_ratio_max", mode="before")
    @classmethod
    def _lenient_echo_ratio(cls, v: Any) -> Any:
        """非法 echo ratio（非数/非正数）退回默认，不抛——配置错不该让检索崩。"""
        try:
            parsed = float(v)
        except (TypeError, ValueError):
            return 1.5
        return 1.5 if parsed <= 0 else parsed

    # D58 embed_failed TTL：过期后物理清理
    embed_failed_ttl_s: int = 2592000   # embed_failed chunk 最长存活（秒），默认 30 天

    @field_validator("rag_min_confidence", "rag_cross_encoder_confidence_threshold", mode="before")
    @classmethod
    def _lenient_confidence_threshold(cls, v: Any, info: ValidationInfo) -> Any:
        """非法阈值（非数/负数）退回该字段默认值，**不抛**——配置写错不该让检索整体不可用。"""
        default = {"rag_min_confidence": 0.15,
                   "rag_cross_encoder_confidence_threshold": 0.5}.get(info.field_name or "", 0.15)
        try:
            parsed = float(v)
        except (TypeError, ValueError):
            return default
        return default if parsed < 0 else parsed

    # --- Memory / cache ---
    redis_url: str = ""
    postgres_dsn: str = ""
    # DEGRADE/02：中间件「配了但没起」时必须快速失败，不能把 OS 级 TCP 超时
    # （本机 ~2s）平摊到每个流水线节点上。跨机房部署请上调这两个值。
    redis_connect_timeout_s: float = 0.2
    redis_socket_timeout_s: float = 0.5

    # --- Multi-tenant (memory & knowledge) ---
    # 空 = 单租户/全局（现有行为不变）；非空时记忆与知识检索强制按该租户隔离。
    default_tenant: str = ""

    # --- AUTH/01 用户级鉴权与数据权限 ---
    # **默认关**：既有本地开发与全部用例行为不变；生产务必打开并配 AUTH_KEYS。
    auth_enabled: bool = False
    # 生产环境是否强制要求鉴权（默认 True）。生产 + auth_enabled=False + 本项=True → 拒绝启动。
    auth_required_in_production: bool = True
    # JSON 数组：[{key, user_id, tenant, roles?, allowed_tables?, denied_columns?,
    #             row_filters?, quota_per_min?}]，见 docs/specs/AUTH/01 §5
    auth_keys: str = ""
    auth_anonymous_tenant: str = ""

    # --- AUTH/02 用户账号体系（注册 / 登录 / 资料 / 角色 / 微信扫码）---
    # 与 AUTH/01 的分工：AUTH_KEYS 是**机器身份**（CI / 外部 Agent 的静态 key），
    # 这里是**人**——账号密码、头像、角色、可吊销的登录会话。二者共用同一个
    # Principal，所以数据权限与工具 RBAC 只有一份实现。
    #
    # ⚠️ `user_auth_enabled` 只控制**账号体系是否可用**，不是强制登录开关：
    #    登录/注册/资料接口在它关闭时也照常工作（否则本地开发想试点一下都进不去）。
    #    **强制校验**仍是 `auth_enabled`（默认关 = 匿名全权限，既有行为不变）。
    user_auth_enabled: bool = True
    user_db_path: str = "data/users.db"
    user_avatar_dir: str = "data/avatars"
    # 登录会话有效期（小时）。改密/停用会立即吊销，不依赖这个过期时间。
    session_ttl_hours: float = 72.0
    # 密码最短长度。低于 8 会被硬下限顶住（配置写错不该把口令体系废掉）。
    password_min_length: int = 8
    # 登录失败锁：同一用户名在 lockout 窗口内失败 max_fail 次即暂时锁定。
    # 设 max_fail=0 关闭锁定（不推荐，等于开放暴力破解）。
    user_login_max_failures: int = 8
    user_login_lockout_s: int = 300
    # 自托管便利：库里一个用户都没有时，首个注册者成为管理员。
    # **生产务必关闭**并改用下面的 bootstrap 凭据（否则谁先注册谁接管）。
    user_first_registrant_is_admin: bool = True
    # 可选：按配置播种初始管理员（幂等，已存在则不动）。
    user_bootstrap_admin_username: str = ""
    user_bootstrap_admin_password: str = ""
    user_bootstrap_admin_email: str = ""
    # 允许公开注册（false = 只有管理员能建号，首用户仍可注册以免锁死）
    user_registration_open: bool = True

    # --- 微信扫码登录（微信开放平台「网站应用」）---
    # ⚠️ 真实扫码需要**已认证的微信开放平台网站应用**（企业主体 + 300 元认证），
    #    拿到 appid/appsecret 并在开放平台登记本服务的回调域名。未配置这三项时，
    #    后端**不会伪造登录**：接口如实返回 configured=false，前端给出配置指引。
    wechat_appid: str = ""
    wechat_appsecret: str = ""
    # 授权回调地址，必须与开放平台登记的一致（如 https://da.example.com/api/v1/auth/wechat/callback）
    wechat_redirect_uri: str = ""
    # 登录二维码 state 有效期（秒）
    wechat_state_ttl_s: int = 600
    # 开发联调开关：**未配置凭据**时允许走本地模拟通道，把整条 UI/状态机链路
    # （state → 轮询 → 换 token → 建号）跑通。默认关；打开时接口会明确标注
    # `simulated: true`，绝不冒充真实微信授权。
    wechat_dev_simulate: bool = False

    # --- D45 两步授权（HITL）：高危动作需二次确认 ---
    # **默认关**：既有 950+ 用例与本地开发行为零影响。
    # 打开后，`export_raw`（导出未脱敏原始值）/ `deliver_python`（交付模型写的脚本）
    # / 以及**任何未登记的动作**都需人工确认后才执行。
    hitl_enabled: bool = False
    # 审计落盘路径（允许与拒绝**都记**——只记拒绝无法复盘，同 AUTH/01 的取舍）
    hitl_audit_log: str = "data/audit/hitl.jsonl"

    # --- D46 审计落库（SQLite / PostgreSQL）---
    # jsonl（默认，既有行为一字不变）| sqlite | postgres
    # 缺口原文："审计为文件非不可篡改库、无 SQL 审计查询"。
    # **不做双写**：写两处会立刻带来"以哪份为准"的新问题；只写一处，由配置决定，
    # 历史 JSONL 用 `audit_store.import_jsonl()` 一次性迁入（内容指纹保证幂等）。
    audit_backend: str = "jsonl"
    # 留空时：sqlite → ./data/audit.db；postgres → 复用 POSTGRES_DSN
    audit_db_url: str = ""
    # --- Safety ---
    sql_max_rows: int = 5000
    # E4/04 质量门禁阈值：join 放大倍数 / 列缺失率（超阈值才提示）
    profile_join_amp_threshold: float = 1.5
    profile_null_high_ratio: float = 0.3
    # dataset_profile 逐列 COUNT(DISTINCT) 的**批量大小**。
    # 原实现每列发一条查询 → N 次全表扫描（1M×9 列实测 PG 3.7s / MySQL 12.6s，
    # 随**列数**线性恶化，100 列外推 ≈22s）。合并为每批一条聚合后
    # N 列 → ceil(N/batch) 次扫描，**结果完全等价**（非抽样、非近似）。
    # 调小可降低单条 SQL 的宽度（超宽表/代理限制），调大减少扫描次数。
    profile_column_batch: int = 16
    # 宽表上界：最多画像多少列（**0 = 不限制**，向后兼容）。
    # 批量化只省"重复扫表"，省不掉每列 COUNT(DISTINCT) 的去重开销 → 列数因子仍线性。
    # 超此上限时按优先级保留（声明的键/日期列优先），未画像的列记入 `columns_skipped`。
    # 默认 40：常见分析表（≤40 列）行为与之前完全一致；超宽表才触发截断。
    profile_max_columns: int = 40
    # E4/02 输出脱敏：**默认开**。敏感列的值不进 LLM 上下文（CSV 产物不脱敏）。
    mask_pii_enabled: bool = True
    mask_level: str = "sample"        # none | sample | strict
    mask_pii_columns: str = ""        # 额外敏感列（逗号分隔，列名未命中模式表时用）
    # E4/06 DLP 细粒度：按角色/字段级策略（JSON：{role: {default_level, column_levels, deny_columns}}）
    # 空 = 不激活策略，导出行为与 E4/02 一字不变（默认零影响）
    dlp_policy: str = ""
    # 导出水印密钥（HMAC）。空 = 不出水印（默认零影响）
    dlp_watermark_secret: str = ""
    # D50 MCP 接入层：**默认关**。把只读工具按 MCP 协议暴露给外部 Agent（Claude Desktop /
    # Cursor）。开启后 `/api/v1/mcp/*` 生效；关闭时两端点返回 503（不静默空跑）。
    # 接入层只做编排，鉴权/限流/守卫/审计全部委托 execute_tool（不重写安全）。
    mcp_enabled: bool = False
    # MCP 调用的归集 session_id（供限流/审计）。不伪造真实会话，默认 "mcp"。
    mcp_session_id: str = "mcp"

    # --- Skills（技能）---
    # 技能是"给大模型的分析方法论/口径/领域知识"包，用户按需在对话中勾选注入本轮提示词。
    # 存储约定：`<skills_dir>/<id>/SKILL.md`（YAML frontmatter: name/description + markdown 正文），
    # 旁挂 `.meta.json` 存 enabled/created_at/origin —— SKILL.md 保持可移植（兼容 Anthropic Skills）。
    skills_enabled: bool = True
    skills_dir: str = "data/skills"
    # 单个技能正文注入上限（字符）。多个技能合计仍受 prompt 预算约束（见 prompts/budget）。
    skill_max_chars: int = 8000
    # 单次请求最多注入多少个技能（防"全选"把上下文撑爆）。
    skill_max_per_request: int = 8
    # G10 渐进式披露：命中项详情的注入预算（字符）。
    # 未命中项不占预算；超出时保留名称占位并**显式标注**（不静默截断）。
    disclosure_budget_chars: int = 6000
    # CONTEXT-BUDGET/01：**总**上下文预算（字符），planner / context 阶段生效。
    # 断在哪：渐进式披露（6000）、技能正文（8000）、MCP 描述（无上限）各自有预算，
    # 但**没人对总量负责**——接入第三方 MCP server 后 planner 的 task_context
    # 突破 6000 契约（实测 6276）。这里是唯一的总量协调点。
    # 0 = 关闭（不压），保持与旧行为完全一致。
    context_budget_chars: int = 5600
    # EXPERT/01 专家名册：单专家指导正文注入上限（字符）。
    # 名册是内置常量（app/core/agents/data_analyst/experts.py），无文件/DB 依赖。
    expert_max_chars: int = 4000

    # --- MCP 客户端管理（连接外部 MCP server 的配置面）---
    # 与上面的 `mcp_enabled`（服务端：把我们的只读工具暴露出去）**方向相反**：
    # 这里管理"我们要去连的**外部** MCP server"（如 context7 / fetch / time）。
    # 本轮只交付 配置 CRUD + 连接测试 + 工具列表，不把外部工具接入 Agent。
    mcp_servers_enabled: bool = True
    mcp_servers_path: str = "data/mcp_servers.json"
    # 连接测试/列工具的超时（秒）。外部 server 冷启动（npx 拉包）可能较慢，给足余量。
    mcp_client_timeout_s: float = 30.0
    # P1-3：planner 已启用工具路由时，外部 MCP 工具最多注入几个（防 prompt 被撑爆）。
    # 工具少时直接全给（与内置工具路由同一套“小集合不路由”原则）。
    mcp_tool_top_k: int = 4
    # SEMANTIC/01 业务语义层：维表枚举采集上限与缓存时长
    profile_enum_max_cardinality: int = 20   # > 此基数的列不采枚举（避免高基数列）
    profile_enum_max_values: int = 20        # 每个维表最多取多少个取值
    semantics_ttl_s: float = 3600.0          # 语义缓存 TTL（秒）
    # 短期记忆（Redis `da:st:<session>` hash）的滑动过期时间。
    # <=0 表示不过期（仅本地调试）；默认 24h 比参考实现的 60min 长，因为会话可能停在
    # CLARIFY 等用户回答、跨天回来还要能续跑。不设过期会让会话键在 Redis 里只增不减。
    short_term_ttl_s: float = 86400.0
    sql_readonly: bool = True
    python_sandbox_enabled: bool = True
    python_max_exec_s: int = 30
    # python_analysis 执行后端：subprocess（默认，AST+子进程）| docker（受限容器，
    # 参考 DeepAnalyze docker_executor）| auto（docker 可用则用，否则子进程）
    python_sandbox_mode: str = "subprocess"
    python_sandbox_image: str = "da-python-sandbox"
    # 插件代码沙箱：subprocess（默认，python -I + 审计钩子）| docker（受限容器，
    # 无网络/只读根/非 root/丢弃全部 capability）| auto（docker 可用则用，否则子进程）
    plugin_sandbox_mode: str = "subprocess"
    plugin_sandbox_image: str = "python:3.12-slim"
    # 错误处理协议（§23）：RETRYABLE 错误的最大重试次数（规格建议 2~3，禁止无限重试）
    max_tool_retries: int = 2

    # --- Orchestration ---
    # Orchestration
    max_replans: int = 2
    # PIPELINE-WALL/01：整条流水线的**墙钟总时长熔断**（秒）。
    # 断在哪：``llm_hard_deadline_s`` 只管**单次** LLM 调用，而真实卡死场景是"慢模型
    # 多轮 replan"——每轮都在单次超时内、但轮数 × 单轮时长叠加可到 26+ 分钟，没有任何
    # 总闸。本字段给整条 pipeline 一个墙钟上限：同步/流式驱动在**每轮循环开始**检查
    # 已耗时，超限即判 FAILED（error 带 PIPELINE_WALL 前缀供前端识别），把剩余预算
    # 交给 run_reporter 出 best-effort 报告，而不是空转到 safety=10 才停。
    # 设 0 = 关闭总闸（退回旧行为，便于排障）。
    # 默认 900（15 分钟）：远大于单次 llm_hard_deadline_s(600)，不会误杀"一次慢调用
    # + 少量正常轮次"的正常路径，只拦真正的叠加空转。
    pipeline_wall_deadline_s: float = 900.0
    # EVAL-CASE-WALL/01：eval 单用例**墙钟熔断**（秒）。
    # 断在哪：pipeline_wall_deadline_s 只约束单条 run_analysis，但 eval runner 逐条
    # 同步跑，慢模型下一条卡住会把**整次评测**拖死（实测第二个 requires_real 用例在
    # planner 阶段 114s 后不再收敛）。本字段给每个 evaluate_case 独立超时：超时记
    # TIMEOUT（不计分、不进真实基线），其余用例继续，不带走整跑。
    # 设 0 = 关闭（退回无限等待，便于排障）。默认 1200（20 分钟），大于
    # pipeline_wall_deadline_s(900)，正常路径不受影响，只拦真正卡死。
    eval_case_wall_deadline_s: float = 1200.0
    max_plan_steps: int = 8
    # INTERVIEW/01 ③：工具数超过此阈值才启用语义路由（工具少时全给，路由是负收益）
    tool_routing_threshold: int = 12
    # INTERVIEW/01 ④：请求级缓存（同问重复问直接命中，省下整条链的 LLM 调用）
    # 按会话隔离；只缓存 FINISH；force_full_rerun 绕过并刷新
    response_cache_enabled: bool = True
    response_cache_ttl_s: float = 3600.0
    # Semantic 缓存（与 response_cache 并列）：exact-match 未命中时再走语义。
    # 同 session 内 embedding cosine >= threshold 即命中，不调 LLM。
    # 用 hashing trick（无需外部模型），存储 SQLite。
    semantic_cache_enabled: bool = True
    semantic_cache_similarity_threshold: float = 0.92
    semantic_cache_embedding_dim: int = 64
    # P1-1 并行化：依赖无关的计划步骤按「波次」并发执行（线程池）。
    # <=1 表示关闭并行、退化为逐步骤顺序执行（与原行为一致）。
    parallel_executor_workers: int = 4
    # Dxx Supervisor：多 Agent 并行子任务分析
    supervisor_enabled: bool = True        # 总开关；False → 即使复杂问题也不拆分
    max_subtasks: int = 4                  # 单次最多拆成多少子任务
    supervisor_max_parallel: int = 4       # ThreadPoolExecutor 并发 worker 数
    supervisor_timeout_per_subtask_s: float = 120.0  # 单子任务墙钟超时（秒）
    # --- Self-Consistency / 多次采样投票 ---
    # 对 analyst 阶段的「核心结论 + 数值」跑 N 次独立采样（temperature=0.7），
    # 用启发式协同取共识结果 + 入 consistency metadata。
    # force_full_rerun 时跳过（用户显式要求重算，不走投票）；MockLLM 模式跳过（每次输出相同）。
    self_consistency_enabled: bool = True
    self_consistency_n: int = 3          # 投票次数（采样次数）
    self_consistency_temperature: float = 0.7  # 采样 temperature（提升多样性）
    self_consensus_threshold: float = 0.6  # 单指标需 >= 60% 投票一致（ceil(N * 0.6)）

    # ---- REVIEW/01：子 Agent 委托 —— 报告评审 Agent（critic / 第二意见） ----
    # 开启后，报告定稿前由独立的评审子 Agent 复核结论的证据支撑、口径与幻觉；
    # 评审意见以「同行评审」块并入报告（供采纳），不阻断交付。
    # 默认关：不增加延迟与 token 成本，现网行为不变。
    review_enabled: bool = False
    review_prompt_chars: int = 6000   # 喂给评审 Agent 的报告/证据最大字符数
    review_fail_open: bool = True     # 评审 Agent 自身故障不阻断主报告（默认开）

    # ---- TOOL/01：协议层 tool_choice / 原生 tools=[...] ----
    # 开启后，Planner 优先走 OpenAI 原生 function-calling（模型在协议层输出 tool_calls，
    # 可同帧并行提出多个调用）；解析失败或模型不支持时自动回退既有 JSON 计划 + 波次调度。
    # 默认关：保留自研波次调度路径，换更强模型时再打开以解锁协议层上限。
    native_tool_calling_enabled: bool = False

    # ---- ASYNC/01：长任务异步化（提交即返回 task_id，后台跑 + 轮询/SSE） ----
    # 开启后暴露 POST /chat/analyze/async 与 GET /chat/analyze/task/{id}[ /stream]。
    async_analysis_enabled: bool = True
    async_analysis_max_tasks: int = 64        # 全局在途异步分析任务上限（超限 429）
    async_analysis_task_ttl_s: float = 3600.0 # 终态任务保留时长（过期清理）

    # ---- VIZ/01：报告强制配图（Reporter 定稿后，基于真实查询结果行自动补 1-2 张图） ----
    # 开启后报告不再依赖 Planner 是否调度了 visualization 工具——"偶尔有图"变"必有图"。
    # 生成失败一律 fail-open（不打断报告交付），与 run_reporter 里其它接入同一条纪律。
    auto_report_charts_enabled: bool = True
    auto_report_charts_max: int = 2           # 最多自动补几张（配 0 等价于关闭）

    # ---- LINT/01：报告正文数字 lint（定稿前对报告 Markdown 出现的数字做机械校验） ----
    # 与 sources.trace_coverage 互补：后者只管 findings/evidence 的溯源，管不到
    # 模型在报告正文里"顺手写"的数字。未命中真实查询行的数字打 warning，不阻断交付。
    report_lint_enabled: bool = True
    # 数值容差（相对）：报告里的 12.34 与证据行的 12.345 视为同一数字
    report_lint_tolerance: float = 0.005

    # ---- GROUND/01：报告正文大额数值溯源护栏（生产侧） ----
    # 与 eval 的 max_ungrounded_numbers 同一口径：报告定稿前检查正文里的大额数值
    # 是否能在工具结果/证据中找到出处；无源数字替换为 [数值待核实] 并显式披露。
    # 默认开；任何异常 fail-open，不阻断报告交付。
    report_grounding_guard_enabled: bool = True
    report_grounding_min_abs: float = 1000.0

    # ---- GUARD/01：同工具失败熔断（Executor 波次循环里按工具名计连续失败） ----
    # 同一工具连续失败 N 次直接停，比"依赖失败占位"更早介入，避免 planner 反复
    # 生成同类型坏 SQL 时把整条流水线烧完。0 = 关闭（默认 3）。
    fail_guard_max: int = 3

    # ---- ACCEPT/01：验收证据门禁（Analyst 出口校验数值 evidence 是否溯源成功） ----
    # 把 sources.unresolved_numeric_claims 从"仅记录"提升为"强制可见"：未过溯源契约的
    # finding 全部落到 metadata["acceptance_gate"]，并写 quality_notes 披露。
    # 默认关，避免误伤——开启后 reflection 会看到明确的验收缺口。
    acceptance_gate_enabled: bool = False
    # ---- ACCEPT/01 +：验收门禁 → Reflection 决策联动 ----
    # 断在哪：acceptance_gate 只写 quality_notes（Reporter 的一行小字），Reflection 的
    # decision 完全看不到验收缺口。开启后：run_reflection 把 audit.failed 的未溯源
    # 数值结论追加到 reflection.missing_evidence，让验收缺口成为 REPLAN 判定的输入。
    # 默认关；仅在 acceptance_gate_enabled=True 时生效（复用同一开关，不另立）。
    acceptance_gate_reflection_link: bool = False
    # ---- GATE-BLOCK/01：验收门禁阈值自适应（按实测误报率决定是否收紧到 BLOCK） ----
    # 断在哪：acceptance_gate 目前是纯"披露"（写 quality_notes），永不参与决策——
    # 因为没人知道它的误报率，不敢收紧。有了 ACCEPT-03 的离线复核（false_positive
    # = gate 判 failed 但复核后其实都有出处）后，可按误报率动态决定严格度：
    # 误报率低 → 收紧到 BLOCK（未溯源的数值结论抬升 Reflection 决策）；
    # 误报率高 → 保持披露并报出可疑清单。这是从"固定开关"到"按实测校准"的升级。
    # 默认关；仅在 acceptance_gate_enabled=True 时生效。
    acceptance_gate_block_enabled: bool = False
    # 收紧到 BLOCK 的误报率上限（0~1）。实测误报率 ≤ 该值才收紧，否则保持披露。
    acceptance_gate_block_fp_threshold: float = 0.1
    # 离线校准的**先验误报率**（0~1 或 None）。这是 GATE-BLOCK/01 自适应的误报率来源：
    # 单条线上请求给不出比率，真值必须由 ACCEPT-03 对抗快照回放离线测出（switch_matrix
    # suite=adversarial 的 acceptance_gate_false_positive_rate），运营者据此配置本字段。
    # 优先级：本轮 metadata["acceptance_gate_fp_rate"]（显式注入）> 本先验 > None（不收紧）。
    # 默认 None = 未校准 → 永不收紧（保守；没测过误报率就不敢收紧）。
    acceptance_gate_block_calibrated_fp_rate: Optional[float] = None

    @field_validator("acceptance_gate_block_calibrated_fp_rate", mode="before")
    @classmethod
    def _calibrated_fp_rate_empty_to_none(cls, v: Any) -> Any:
        """空串 / ``__UNSET__`` → None（未校准）。

        ``.env.example`` 该字段默认空 = 未校准。pydantic-settings 从 env 读到
        空字符串时会按 ``float`` 解析而报错，把空值/测试哨兵归一成 None，
        与默认值语义一致（空 → 永不收紧）。测试通过 conftest 设
        ``ACCEPTANCE_GATE_BLOCK_CALIBRATED_FP_RATE=__UNSET__`` 覆盖 ``.env`` 的
        真实校准值，让"未校准基线"用例不依赖工作区现场。
        """
        if v is None:
            return None
        if isinstance(v, str) and v.strip().lower() in ("", "__unset__", "none", "null"):
            return None
        return v

    # ---- ACCEPT/01 strict：逐字引用门（借鉴 dsh-a-hallucination 的 strict 等级） ----
    # 断在哪：上面 acceptance_gate 只校验 evidence.sql_id 能 resolve 到一次 SUCCESS 的
    # sql_query——**不校验 value 是否真的出现在那条 tool_result 的输出里**。于是"编造
    # 一个数字 + 挂一个真实的 sql_id"就能通过验收（ACCEPT-03 的 FN 快照正是这一形态）。
    # 开启后提升为 strict：数值不仅要有有效 sql_id，还必须逐字出现在该步骤 output 的
    # rows 中（数值相等或字符串包含），否则视为"查无出处的引用"判 failed。
    # 默认关，避免误伤（老数据 sql_id 可能指向口径不完全一致的聚合行）；开启后 FN 会
    # 被 gate 抓住而不是漏给复核。
    acceptance_gate_strict_value_grounded: bool = False
    # ---- ACCEPT/01 any-tool：统一出处口径（借鉴 dsh-a-hallucination 的 ledger 原则） ----
    # 断在哪：gate 判出处只认 sql_query/freeform，而 eval 复核 _ground_index 认任意
    # SUCCESS 工具输出——这个口径差产生了 fp_rate=0.5 的"真误报"（数值真在
    # dataset_profile 输出里、gate 却判 failed）。开启后 gate 切换到**同口径**：
    # 任意 SUCCESS 工具步骤都可作源头，只有 sql_id 悬空/指向 FAILED 步骤才判 failed。
    # 这是把"误报来自两侧定义不一致"修成"两侧一致后自然归零"——不靠调阈值，而是
    # 修根因。开启后应先离线跑对抗快照确认 fp_rate 降到 0，再收紧到 BLOCK。
    # 默认关（保守；开启前应跑一遍 calibration 确认收益）。
    acceptance_gate_any_tool_source: bool = False

    # ---- MEM/02：工具级 pitfall 记忆（工具失败时按 (tool, error_class) 沉淀到 long_term） ----
    # 断在哪：nodes._persist_lessons 只看整轮成败，管不到"同一工具反复独立失败"的细粒度。
    # 默认关——长期记忆是共享资产，未开启时绝不写入；Planner 召回通道始终可读。
    pitfall_memory_enabled: bool = False

    # ---- REV/02：盲评（blind review）—— 评审 Agent 只看证据不看报告，独立给第二意见 ----
    # 断在哪：run_review 是"对着报告挑刺"，评审员会被报告口径带跑；盲评先只喂 evidence
    # 让它独立写结论，再与主报告对比，暴露报告"漏说了什么"（missed_signal）。
    # 默认关，且仅在 review_enabled=True 时生效。
    blind_review_enabled: bool = False

    # ---- TOOL/01：工具渐进披露（Tool Drawer）—— 核心工具常驻、条件工具按关键词上桌 ----
    # 断在哪：现有 routing（INTERVIEW/01 ③）是 TF-IDF 相似度路由，工具数未超阈值时
    # "回退全量"，本仓库当前 8 个工具实际不触发；Tool Drawer 用规则触发补另一维：
    # 只有确实要画图/做假设检验时才把对应工具摆上桌，降低 token 与小模型选错率。
    # 默认关（保持与现状一致）；开启后仅作用于内置工具，MCP 外部工具不受影响。
    tool_drawer_enabled: bool = False

    # ---- CTX/01：手写 handoff note（结构化交接摘要） ----
    # 断在哪：_compress_context 是"截断式"压缩（保留最近 2 个 tool_result + 压缩 report），
    # 缩小了上下文但没为"下一步"留显式交接；REPLAN 时 Planner 只能零散推断，易原样重跑。
    # handoff 在压缩后 token 仍偏高时，额外注入一份五段结构化 note（目标/已做/发现/下一步/风险）
    # 给 Planner，作为"继续做"的显式锚点。非破坏性：不清空任何 state 字段。
    # 默认关，且仅在 context_compression_enabled=True 时生效。
    handoff_compression_enabled: bool = False
    # 触发 handoff 的 token 阈值系数（相对 context_max_tokens）。压缩后仍超过
    # max_tokens * 该系数 时才注入 note，避免小任务被无谓打断。
    handoff_trigger_ratio: float = 0.6

    # ---- ROUTE/01：视觉 fallback 路由（含图输入自动切 vision tier） ----
    # 断在哪：stage_router 原本只有 light/heavy 两档，vision() 强制走 heavy——
    # 无法单独为视觉请求配置便宜的多模态模型（如 qwen-vl），也无法让 vision 请求
    # 绕过纯文本 heavy 池。开启后 llm_routes 可声明 tier=vision 的条目，
    # vision() 自动归 vision 池；未配置 vision 池仍回退 heavy/legacy（向后兼容）。
    vision_routing_enabled: bool = False

    # ---- ROUTE/02：难度路由（按 query 复杂度调 tier + 失败自动降档）----
    # 现状：stage_router 只按 stage 静态选 tier（analyst/reporter 恒 heavy）。
    # 但很多 query 其实很轻（单指标、单表、无对比），用 heavy 纯属浪费成本。
    # difficulty_routing_enabled=True 时，对 analyst/reporter 这两个默认 heavy 的
    # stage 做启发式判档：query 形态简单 → 降到 light 省钱；仍重 → 保持 heavy。
    # 纯函数实现：每请求按传入文本独立判，不存跨请求状态（StageLLM 是进程单例，
    # 存状态会跨请求污染）。默认关，不影响现有路由语义。
    difficulty_routing_enabled: bool = False
    # 失败自动降档：heavy tier 调用抛错时，若配置了 light 池则降一档重试一次，
    # 仍失败再走原有 legacy 回退。提升慢/贵模型不可用时的可用性。
    difficulty_escalate_on_failure: bool = True

    # ---- HARNESS/01：通用 agent harness 能力层（借鉴 learn-claude-code） ----
    # 五项能力各自独立开关，全部默认关（灰度推进，现网行为不变）。

    # HOOK/01（s04）：agent 循环固定挂点回调（UserPromptSubmit/PreToolUse/PostToolUse/Stop）。
    # 开启后 execute_tool 走 PreToolUse→invoke→PostToolUse 包裹；PreToolUse 可 deny 一次调用。
    harness_hooks_enabled: bool = False

    # TOOLREG/01（s02）：声明式工具注册表。门禁 sync_bindings_into——默认关时扩展注册
    # （@register_tool）只声明契约、不接入可执行 REGISTRY，现网行为不变；开启后才把扩展
    # handler 合并进运行期。内置工具不受此开关影响（本就在 REGISTRY，不靠本层合并）。
    tool_registry_extensions_enabled: bool = False

    # DATAPREP/01（DeepAnalyze 数据准备借鉴）：声明式 data_prep 工具。
    # 默认关：只在 tool_registry_extensions_enabled=True 且本开关开启时接入运行期。
    data_prep_enabled: bool = False

    # PARSESTRUCT/01（DeepAnalyze 多源数据借鉴）：parse_semi_structured 工具。
    # 默认关：只在 tool_registry_extensions_enabled=True 且本开关开启时接入运行期。
    parse_semi_structured_enabled: bool = False

    # PDFEXPORT/01：PDF 报告导出端点（可选依赖 weasyprint / xhtml2pdf）。
    # 默认关：不开启时 /analyze/export?format=pdf 返回 501，提示安装依赖。
    pdf_export_enabled: bool = False

    # CTX-ACT/01（s08）：LLM 主动上下文压缩。断在哪：_compress_context 是纯截断式（regex
    # 抓数字 + 首尾保留），压缩质量差、丢语义。开启后对被压缩的旧 tool_result 先走一次
    # light-tier LLM 摘要（关键指标+口径+下一步），失败回退截断。仅在
    # context_compression_enabled=True 时生效。默认关。
    context_active_compression_enabled: bool = False
    # 主动压缩最多处理几条旧 tool_result（防 light-tier 成本失控）。0 = 不限制。
    context_active_compression_max_items: int = 6

    # SYSTEM/02：persona 层是否注入 system prompt。断在哪：真实 dsh 端点对超长
    # system（约 23k 字符 = system.md + persona.md + stage.md + SECURITY_CLAUSE）
    # 会返回 502 / 慢响应，重试退避累积 78s 才 fallback。persona.md（约 4.7k 字符）
    # 是"人设层"，与 system.md 的方法纪律有内容重叠；默认关可把 system 从约 23k
    # 降到约 13k，避开上游慢响应阈值。关掉会少一层人设约束（行为略有变化），
    # 因此用开关控制、灰度推进，不破坏既有离线测试与 mock 行为。
    persona_in_system_enabled: bool = False

    # GOALJUDGE/01（s17）：独立 Goal 判官（反早停）。断在哪：Reflection 既当"执行者"（写
    # quality_notes / 判 REPLAN）又当"裁判"（decision 直接决定终态），自我评审易早停——
    # 模型倾向认为"我做的够了"。开启后 Reporter 定稿前由独立判官用不同 stage 复核：
    # 目标是否真被回答 / 关键证据是否齐 / 是否有未披露的重大缺口，verdict!=satisfied
    # 且 replan 额度未用尽 → 追加一轮 REPLAN。默认关，且仅在非 mock 下生效。
    goal_judge_enabled: bool = False
    # 判官可追加的最大 REPLAN 轮数（叠加在 state.max_replans 之上，防无限循环）。
    goal_judge_max_extra_replans: int = 1

    # SUBAGENT/01（s06）：真·子 agent 独立上下文委托。断在哪：experts.py 是"同上下文换
    # persona"，review.py 盲评有独立上下文但只覆盖报告评审一个点。开启后提供一个通用
    # ``run_subagent``：为每个委托任务开全新上下文（只喂任务 brief + 必要证据），与主
    # pipeline 上下文完全隔离，产出结构化结论并入 metadata。默认关。
    subagent_delegation_enabled: bool = False
    subagent_max_chars: int = 6000

    # AGENTLOOP/01：模型驱动的单循环执行器。断在哪：现有六节点流水线由**代码写死**编排
    # （planner→executor→analyst→...），模型只在节点内部做局部决策。本开关开启后改用
    # 单循环 ``while: 模型决定调哪个工具 → 执行 → 观察结果 → 喂回``，**模型拿方向盘**，
    # 由协议层 ``tools=[...]`` + ``tool_choice`` 驱动。默认开启（模型自主调度为主路径）；
    # mock / 无 key / 循环异常时自动回落固定流水线，不影响离线测试与降级可用性。
    agent_loop_enabled: bool = True
    # 单循环最大迭代轮数（每轮模型可发起 ≤1 个工具调用；超出强制终止防无限跑）。
    agent_loop_max_iterations: int = 24
    # 重复工具收敛护栏：同一数据工具连续调用达到该次数即提示收敛并临时禁用该工具
    # （0 = 关闭）。真实事故里模型连续 11 次 schema_search 撞 max_iter，此值兜住它。
    agent_loop_repeat_guard: int = 3
    # 尾段收敛护栏：最后 N 轮若已有真实数据行，可选工具收敛为
    # analyze_findings / reflect_quality / submit_report（0 = 关闭）。
    # 真实冒烟里模型有数据仍反复 schema/knowledge 检索，直到撞 24 轮上限。
    agent_loop_convergence_tail: int = 4
    # 空名熔断：端点偶发返回"空名 + 空 content"病态 tool_call（实测 minimax/MiniMax-M3
    # 推理模型），每轮一次完整 LLM 调用纯空转。连续达到该次数即熔断（有数据行则
    # best-effort 交付，否则 FAILED），避免 24 轮空转耗尽预算。0 = 关闭熔断。
    agent_loop_unnamed_breaker: int = 3
    # HARNESS/02：单循环 harness 增强（Claude Code / Alma 式）。
    # 并行工具调用：同一轮模型返回多个独立数据工具调用时并发执行（编排/控制工具
    # 仍按序执行，结果按模型给出的顺序落盘，保证可复现）。
    agent_loop_parallel_tools_enabled: bool = True
    agent_loop_max_parallel_tools: int = 4
    # 上下文压缩：旧/大工具结果压缩为摘要并归档，模型可用 read_archive 回读。
    agent_loop_context_compact_enabled: bool = True
    agent_loop_context_max_chars: int = 12000
    agent_loop_recent_tool_results: int = 6
    # 任务清单：模型用 update_todo 维护长任务进度；计划生成后自动从计划播种。
    agent_loop_todo_enabled: bool = True
    # 技能渐进式加载：系统提示只列目录，模型用 load_skill 按需读取正文。
    agent_loop_skills_enabled: bool = True

    # AgentState 检查点目录（可回放/可续跑）
    checkpoint_dir: str = "data/checkpoints"
    # 长期记忆（跨会话）JSONL 落盘路径（PG 可用时走 PG；此处是可测试/可迁移的兜底位置）
    long_term_path: str = "data/long_term.jsonl"

    # --- 多级 LLM 用量预算 ---
    budget_enabled: bool = True
    budget_per_session_tokens: int = 50_000
    budget_per_user_daily_tokens: int = 200_000
    budget_per_tenant_monthly_tokens: int = 10_000_000
    # 超限策略：deny（直接 429）| degrade（降级到便宜模型）| queue（入队择机重试，MVP 走 degrade 兜底）
    budget_overrun_policy: str = "degrade"
    # 降级模型名（budget_overrun_policy=degrade 时生效；空 = 不降级，走 deny 语义）
    budget_degraded_model: str = ""
    # 预算 DB 路径（空 = 默认 data/budget/budget.db）；多实例或测试隔离时设置
    budget_db_path: str = ""

    # --- 多轮上下文窗口治理 ---
    # **默认开**：长对话场景下自动压缩旧 tool_result / 旧 report 为摘要，防 token 溢出。
    # 关闭时 run_cycle 不做任何上下文压缩，messages 持续累增（退回旧行为，便于排障 / 评测基线）。
    context_compression_enabled: bool = True
    # 目标上下文上限（工程约束，非模型限制）。总 token 估算超过 compress_threshold × 此值时触发压缩。
    context_max_tokens: int = 60_000
    # 触发压缩的阈值比例（0.0~1.0）。0.8 = tokens 达到 max_tokens 的 80% 时开始压缩。
    context_compress_threshold: float = 0.8
    # 硬上限：压缩后仍超此值 → 抛 ContextOverflow → status="CONTEXT_OVERFLOW" → 前端提示"请精简问题 / 新开对话"。
    context_hard_max_tokens: int = 80_000
    # 压缩后单个 tool_result 的最大字符数（超出部分截断 + 首尾保留 + 行数统计）。
    context_compress_tool_result_chars: int = 500
    # 历史 report 压缩为 executive_summary 的最大字符数（保留核心指标数值 + 1-2 句结论）。
    context_compress_report_chars: int = 300

    # ---- Workflow Jobs（定时 / 一次性调度 + webhook 回调） ----
    # **默认开**：启用后用户可创建定时 job；分析结果按 schedule 自动跑并推 webhook。
    workflow_jobs_enabled: bool = True
    # 单用户最大 job 数（超限 POST 返回 429）。
    workflow_jobs_max_per_user: int = 10

    # ---- LangFuse 远程可观测（env 开关；不配 LANGFUSE_SECRET_KEY 则纯本地 trace） ----
    # **默认关**：本地 trace JSONL 不受影响；配对 key 后每个 span 双写到 LangFuse 云端。
    langfuse_secret_key: str = ""
    langfuse_public_key: str = ""
    langfuse_host: str = "https://cloud.langfuse.com"

    # --- AUTH/03 OIDC (Authorization Code Flow, env-gated, fail-open) ---
    # 与 AUTH/01/02 的分工：前两套解决**身份**（机器 key / 人账号），
    # 这里解决**外部 IdP 托管认证**（企业微信 / Okta / AzureAD 等 OIDC 兼容方）。
    # **默认全空** → 整条 OIDC 链路静默不启用，既有行为零影响。
    # OIDC_ISSUER 配了才算"打开"，缺失其余三项时 build_authorization_url 抛 OIDCNotConfigured。
    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    oidc_redirect_uri: str = "https://localhost:8000/api/v1/auth/oidc/callback"
    # .well-known/openid-configuration 的 HTTP 缓存时长（秒）。
    oidc_discovery_ttl_s: int = 3600
    # IdP 的 HTTP 请求超时（秒）。
    oidc_http_timeout_s: float = 10.0
    # signed cookie 密钥（缺则按启动时间随机生成——重启前端的 state 会失效，
    # 开发环境够用；生产请显式配一个稳定值）。
    oidc_cookie_secret: str = ""
    # cookie 有效期（秒）。
    oidc_state_ttl_s: int = 600
    # 授权 URL 上的 scope 列表（空格分隔）。默认 "openid email profile"。
    # 按需加 "offline_access" 让 IdP 返回 refresh_token。
    oidc_scope: str = "openid email profile"
    # 校验 id_token 允许的签名算法（逗号分隔）。默认 RS256,ES256。
    oidc_id_token_algos: str = "RS256,ES256"
    # token_endpoint 的 client 认证方式：client_secret_post（默认）/ client_secret_basic。
    oidc_token_endpoint_auth_method: str = "client_secret_post"

    # --- HTTPS / mTLS（env-gated，fail-open） ---
    # 配 SSL_CERT_FILE / SSL_KEY_FILE 即启用 HTTPS 入口（uvicorn ssl_* 参数）。
    # 都不配 → 退化为纯 HTTP（既有行为不变）。
    # SSL_CLIENT_CA 配了时 uvicorn 启用 mTLS（验证客户端证书）。
    ssl_cert_file: str = "certs/server.crt"
    ssl_key_file: str = "certs/server.key"
    ssl_client_ca: str = ""
    # HTTP 监听端口（HTTPS 启用后 HTTP 仅做 308 重定向）。
    ssl_http_port: int = 8000
    ssl_https_port: int = 8443
    # 是否做 HTTP→HTTPS 308 重定向（需要同时开一个 HTTP uvicorn 入口；
    # 单进程做不到，所以默认关——生产前端的 HTTPS 直接用不着这个）。
    ssl_return_redirect: bool = False

    @property
    def use_mock_llm(self) -> bool:
        return self.mock_llm or not self.llm_api_key

    @property
    def oidc_enabled(self) -> bool:
        """OIDC 总开关：issuer + client_id 都配了才算。"""
        return bool(self.oidc_issuer) and bool(self.oidc_client_id)


@lru_cache
def get_settings() -> Settings:
    return Settings()
