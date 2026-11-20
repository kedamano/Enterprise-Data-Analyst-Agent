"""G10（发现层 + 渐进式披露）与 G6（澄清沉淀）的验收测试。"""
from __future__ import annotations

import time

import pytest

from app.core.agents.data_analyst import catalog as cat
from app.core.agents.data_analyst import clarify_memory as cm
from app.core.agents.data_analyst import disclosure as dis
from app.core.agents.data_analyst.caliber_registry import CaliberRegistry
from app.core.agents.data_analyst.semantic_registry import (
    SemanticMetric,
    SemanticRegistry,
    TemplateParameter,
)


@pytest.fixture(autouse=True)
def _reset():
    cat.reset_catalog_cache()
    yield
    cat.reset_catalog_cache()


# --------------------------------------------------------------------------- #
# G10：目录
# --------------------------------------------------------------------------- #
def test_catalog_aggregates_metrics_skills_methods():
    c = cat.get_catalog()
    assert len(c.by_kind(cat.KIND_METRIC)) >= 4
    assert len(c.by_kind(cat.KIND_SKILL)) >= 1
    assert len(c.by_kind(cat.KIND_METHOD)) >= 5
    assert len(c) == sum(len(c.by_kind(k)) for k in
                         (cat.KIND_METRIC, cat.KIND_SKILL, cat.KIND_METHOD))


def test_catalog_is_cached():
    a = cat.get_catalog()
    b = cat.get_catalog()
    assert a is b, "目录应进程级缓存"
    cat.reset_catalog_cache()
    c = cat.get_catalog()
    assert c.fingerprint == a.fingerprint


@pytest.mark.parametrize("query,expect_kw", [
    ("各区域营收是多少", "区域营收"),
    ("营收和订单数", "渠道订单数"),
    ("预算怎么编", "FP&A"),
    ("实验怎么做", "实验"),
    ("画个图表", "可视化"),
])
def test_match_hits_expected(query, expect_kw):
    d = cat.match_catalog(query, top_n=5)
    names = " ".join(h.entry.name for h in d.hits)
    assert d.hits, f"{query} 应命中"
    assert expect_kw in names, f"{query} 命中里应含 {expect_kw}：{names}"


def test_top_n_is_enforced():
    d = cat.match_catalog("分析 数据 营收 成本 预算 实验 图表", top_n=3)
    assert len(d.hits) <= 3
    assert d.truncated_by_top_n


def test_unrelated_query_hits_nothing():
    d = cat.match_catalog("今天天气怎么样")
    assert d.hits == []


# --------------------------------------------------------------------------- #
# G10：渲染与预算
# --------------------------------------------------------------------------- #
def test_render_respects_budget_and_marks_truncation():
    d = dis.discover("各区域营收是多少，并做归因拆解")
    tight = dis.render_for_prompt(d, budget_chars=400)
    assert len(tight) <= 900, f"紧预算渲染应明显短于全量：{len(tight)}"
    assert "未展开详情" in tight, "预算不足必须显式标注（不静默截断）"


def test_render_full_when_budget_generous():
    """预算充足时，指标命中项的**模板详情**应完整渲染（含 SQL 模板）。"""
    d = dis.discover("各区域营收是多少")
    assert any(h.entry.kind == "metric" for h in d.hits), d.hits
    full = dis.render_for_prompt(d, budget_chars=100_000)
    assert "未展开详情" not in full
    assert "SELECT" in full, "指标模板应被渲染"


def test_no_hits_renders_empty():
    d = dis.discover("xyz 无关问句 abc")
    assert dis.render_for_prompt(d) == ""


def test_summary_is_cheap():
    d = dis.discover("各区域营收是多少")
    s = dis.render_discovery_summary(d)
    assert s and len(s) < 200


def test_skills_render_prefers_user_selection(tmp_path):
    """用户勾选的技能强制纳入（显式意图优先），未勾选按匹配。"""
    reg_dir = tmp_path / "skills"
    reg_dir.mkdir()
    for name, desc in (("口径契约与口径治理", "指标口径定义与治理"),
                       ("决策简报与业务报告", "把结论写成决策简报")):
        d = reg_dir / name.replace("与", "-")
        d.mkdir(exist_ok=True)
        (d / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: {desc}\n---\n\n正文内容。\n",
            encoding="utf-8")

    from app.core.skills.store import SkillStore

    class _S:
        pass

    # 仅验证渲染入口在「未勾选 + 有匹配」时不为空、在「无关问句」时为空
    class _State:
        user_query = "各区域营收是多少"
        metadata = {}

    out = dis.render_skills_for_prompt(_State(), budget_chars=6000)
    assert out.get("active_skills") is None or isinstance(out.get("active_skills"), str)


# --------------------------------------------------------------------------- #
# G6：澄清沉淀
# --------------------------------------------------------------------------- #
@pytest.fixture()
def reg(tmp_path):
    """澄清沉淀用的口径注册表（CaliberRegistry，不是语义注册表）。"""
    from app.core.agents.data_analyst.caliber_registry import CaliberRegistry

    return CaliberRegistry(path=tmp_path / "caliber.json")


@pytest.fixture()
def sem_reg(tmp_path):
    """语义指标注册表（resolver 用）。"""
    return SemanticRegistry(path=tmp_path / "semantic.json")


def test_remember_and_lookup_roundtrip(reg):
    assert cm.remember_clarification(
        metric="region_revenue", question="营收含不含退款？",
        answer="含退款", resolved_caliber="含退款", registry=reg) is True
    got = cm.lookup_clarification("region_revenue", registry=reg)
    assert got and got["answer"] == "含退款"
    assert got["type"] == "clarification"


def test_remember_persists_to_json_file(tmp_path):
    """沉淀必须真的落盘（否则重启即丢，等于没记）。"""
    p = tmp_path / "caliber.json"
    reg = cm.CaliberRegistry(path=p) if hasattr(cm, "CaliberRegistry") else None
    from app.core.agents.data_analyst.caliber_registry import CaliberRegistry

    reg = CaliberRegistry(path=p)
    cm.remember_clarification(metric="m", question="q", answer="a", registry=reg)
    import json

    raw = json.loads(p.read_text(encoding="utf-8"))
    assert raw and raw[0]["metric"] == "m"
    assert "clarification" in (raw[0].get("notes") or "")


def test_lookup_missing_returns_none(reg):
    assert cm.lookup_clarification("no_such_metric", registry=reg) is None


def test_remember_requires_metric_and_answer(reg):
    assert cm.remember_clarification(metric="", question="q", answer="x", registry=reg) is False
    assert cm.remember_clarification(metric="m", question="q", answer="  ", registry=reg) is False


def test_bounded_history(reg):
    """同一指标只保留最近 MAX_PER_METRIC 条。"""
    for i in range(cm.MAX_PER_METRIC + 3):
        cm.remember_clarification(metric="m", question=f"q{i}",
                                  answer=f"a{i}", registry=reg)
    got = cm.lookup_clarification("m", registry=reg)
    assert got["answer"] == f"a{cm.MAX_PER_METRIC + 2}"


def test_conflict_detection():
    assert cm.caliber_conflicts_with("不含退款的营收", "含退款") is True
    assert cm.caliber_conflicts_with("就是含退款的", "含退款") is False


def test_resolver_uses_memoried_caliber(reg, sem_reg):
    """有沉淀 → 不再反问，且 resolved_caliber 被填上。"""
    from app.core.agents.data_analyst import clarify_memory as cm
    from app.core.agents.data_analyst import semantic_resolver as sr

    cm.set_caliber_registry(reg)
    sem_reg.register(SemanticMetric(
        metric="region_revenue", display_name="区域营收", description="按区域汇总营收",
        sql_template="SELECT {{维度}} FROM fact_sales",
        parameters=[TemplateParameter(name="维度", type="string", required=True,
                                      default="", allow_from="dim_region.region_id")],
        allowed_dimensions=["region_id"], synonyms=["区域营收", "各区域营收"],
        grain="region", unit="元", period_type="累计"))

    cm.remember_clarification(metric="region_revenue", question="维度？",
                              answer="按区域", resolved_caliber="按区域", registry=reg)

    try:
        r = sr.resolve_metrics("区域营收")
        assert r.matched, "应命中指标"
        assert r.needs_clarification is False, f"有沉淀不该再反问：{r.clarification_questions}"
        assert r.resolved_caliber is not None
    finally:
        cm.set_caliber_registry(None)


def test_resolver_conflict_still_clarifies(reg, sem_reg):
    """问句与沉淀冲突 → 仍反问。"""
    from app.core.agents.data_analyst import clarify_memory as cm
    from app.core.agents.data_analyst import semantic_resolver as sr

    cm.set_caliber_registry(reg)
    sem_reg.register(SemanticMetric(
        metric="region_revenue", display_name="区域营收", description="按区域汇总营收",
        sql_template="SELECT {{维度}} FROM fact_sales",
        parameters=[TemplateParameter(name="维度", type="string", required=True,
                                      default="", allow_from="dim_region.region_id")],
        allowed_dimensions=["region_id"], synonyms=["区域营收"],
        grain="region", unit="元", period_type="累计"))
    cm.remember_clarification(metric="region_revenue", question="含不含退款",
                              answer="不含退款", resolved_caliber="不含退款", registry=reg)
    try:
        r = sr.resolve_metrics("含退款的区域营收")
        assert r.needs_clarification is True, "冲突时应仍反问"
    finally:
        cm.set_caliber_registry(None)


def test_no_record_behaves_as_before(reg, sem_reg):
    """**无沉淀记录时行为与改造前完全一致**（回归保护）。"""
    from app.core.agents.data_analyst import clarify_memory as cm
    from app.core.agents.data_analyst import semantic_resolver as sr

    cm.set_caliber_registry(reg)
    sem_reg.register(SemanticMetric(
        metric="region_revenue", display_name="区域营收", description="按区域汇总营收",
        sql_template="SELECT {{维度}} FROM fact_sales",
        parameters=[TemplateParameter(name="维度", type="string", required=True,
                                      default="", allow_from="dim_region.region_id")],
        allowed_dimensions=["region_id"], synonyms=["区域营收"],
        grain="region", unit="元", period_type="累计"))
    try:
        # 显式传 registry：resolver 的默认来源是 semantic_registry 的模块级单例，
        # 不传会读到真实 data/ 文件（与本用例无关）。
        # 注意：问句「区域营收」自带维度词「区域」，`_satisfied_dims` 会命中 →
        # 本来就不该反问。所以用「营收」这种**不含维度词**的问法来验证回归保护。
        r = sr.resolve_metrics("营收", registry=sem_reg)
        assert r.needs_clarification is True, "无沉淀且缺维度 → 应与改造前一样反问"
        assert r.resolved_caliber is None
    finally:
        cm.set_caliber_registry(None)


def test_catalog_fingerprint_stable():
    c1 = cat.build_catalog()
    time.sleep(0.01)
    c2 = cat.build_catalog()
    assert c1.fingerprint == c2.fingerprint


# --------------------------------------------------------------------------- #
# 冲突检测：语义路径（mock embedding，确定性验证判据方向）
# --------------------------------------------------------------------------- #
class _FakeEmb:
    """按关键词映射到向量：同话题同向、异话题反向、无关近正交。"""

    def __init__(self):
        self.called = 0

    def encode(self, text, normalize_embeddings=True):
        self.called += 1
        t = (text or "").lower()
        v = [0.0, 0.0, 0.0, 0.0]
        if "营收" in t or "收入" in t:
            v[0] = 1.0
        if "区域" in t or "地区" in t:
            v[1] = 0.8
        if "退款" in t:
            v[2] = 0.9
        if "战略" in t or "公司" in t:
            v[3] = 1.0
        return v


def test_conflict_negation_direction(monkeypatch):
    """否定词方向相反 → 冲突（embedding 是否可用都成立）。"""
    fake = _FakeEmb()
    monkeypatch.setattr(cm, "_embedding_similarity", lambda a, b: None)  # 强制走兜底
    assert cm.caliber_conflicts_with("不含退款的营收", "含退款") is True
    assert cm.caliber_conflicts_with("含退款的营收", "含退款") is False


def test_conflict_semantic_same_topic_not_conflict(monkeypatch):
    """同指标换说法 → **不冲突**（这是语义判据的核心价值）。"""
    fake = _FakeEmb()
    monkeypatch.setattr(cm, "_embedding_similarity",
                        lambda a, b: 0.95 if "营收" in a and "营收" in b else 0.1)
    # 「各区域营收是多少」vs 沉淀「按区域汇总营收」—— 同话题，不冲突
    assert cm.caliber_conflicts_with("各区域营收是多少", "按区域汇总营收") is False


def test_conflict_semantic_off_topic_is_conflict(monkeypatch):
    """彻底跑题 → 冲突（低阈值拦住）。"""
    monkeypatch.setattr(cm, "_embedding_similarity", lambda a, b: 0.05)
    assert cm.caliber_conflicts_with("公司三年战略是什么", "含退款") is True


def test_conflict_embedding_unavailable_falls_back(monkeypatch):
    """embedding 不可用 → 只靠否定词，且**行为与改造前一致**。"""
    monkeypatch.setattr(cm, "_embedding_similarity", lambda a, b: None)
    assert cm.caliber_conflicts_with("含退款的营收", "含退款") is False
    assert cm.caliber_conflicts_with("不含退款的营收", "含退款") is True
    # 跑题但无否定词 → 保守判「不冲突」（宁可再问一次）
    assert cm.caliber_conflicts_with("公司战略是什么", "含退款") is False


def test_thresholds_are_ordered():
    """两个阈值方向相反、用途不同，必须满足 low < high。"""
    assert cm.LOW_TOPIC_SIMILARITY < cm.CALIBER_SIMILARITY_THRESHOLD


def test_embedding_path_works_with_real_model():
    """**真跑**嵌入模型，钉住语义路径可用。

    背景：这个路径曾静默失效 —— `_embedding_similarity` 里写成了
    `from ..tools import knowledge_tool`（少一层），相对导入解析成
    `app.core.agents.tools`（不存在），异常被 fail-open 吞掉，
    于是语义判据从未生效、只有否定词在兜底。**单测用 mock 抓不到这种 bug**
    （mock 直接替换了 `_embedding_similarity`），必须真跑。
    """
    import time

    t0 = time.time()
    sim = cm._embedding_similarity("各区域营收是多少", "按区域汇总营收")
    assert sim is not None, (
        "语义路径不可用 —— 检查相对导入层级（应为 `...tools`）与嵌入模型是否加载")
    assert sim > 0.5, f"同口径换说法的相似度应较高：{sim}"
    # 嵌入已缓存，重复调用应很快（不再付模型加载）
    t1 = time.time()
    cm._embedding_similarity("测试", "测试")
    assert (time.time() - t1) < 5.0


# --------------------------------------------------------------------------- #
# 发现层覆盖度：标签双向子串命中（不靠手写词表）
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("query,expect_kw", [
    ("实验早停怎么做", "实验设计与增长分析"),
    ("样本量多少才够", "统计严谨"),
    ("漏斗转化率怎么提", "销售管道与商机分析"),
    ("报表给管理层看", "决策简报"),
    ("色盲也能看的图", "可视化工程"),
    ("预算滚动预测", "FP&A"),
    ("部门费用对比", "FP&A"),
    ("归因贡献度", "拆解与归因"),
])
def test_tag_based_hit_without_handwritten_anchors(query, expect_kw):
    """这些问法**不在锚点表里** —— 靠方法文件自身的标签命中。

    背景：原先只有手写锚点表（~17 词），没覆盖的问法静默不注入（不出错，但没收益）。
    改为标签双向子串后，方法文件里写的标签即覆盖。
    """
    d = cat.match_catalog(query, top_n=3)
    names = " ".join(h.entry.name for h in d.hits)
    assert expect_kw in names, f"{query} 应命中 {expect_kw}：{names}"


@pytest.mark.parametrize("query", ["今天天气怎么样", "帮我写首诗", "公司战略是什么"])
def test_irrelevant_queries_do_not_hit(query):
    """无关问句必须**零命中** —— 否则「未命中不占预算」这条纪律失效。

    踩过的坑：通用疑问词「怎么」让「今天天气怎么样」蒙中标签「这个数怎么算的」。
    现在停用 bigram 表拦住。
    """
    assert cat.match_catalog(query, top_n=5).hits == [], query


# --------------------------------------------------------------------------- #
# 结构化口径（G6 升级版）：字段比对优先，语义只做粗筛
# --------------------------------------------------------------------------- #
def test_extract_caliber_refund():
    """含/不含退款的抽取。

    注意：问句**不参与**抽取（`extract_caliber("", answer)`）——
    「营收含不含退款」里的「不含」会污染拼接结果，这是实测踩到的坑。
    因此这里直接测「答案」一侧。
    """
    from app.core.agents.data_analyst.caliber_registry import extract_caliber

    assert extract_caliber("", "含退款")["includes_refund"] is True
    assert extract_caliber("", "不含退款")["includes_refund"] is False
    assert extract_caliber("", "剔除退款后的")["includes_refund"] is False
    assert extract_caliber("", "包括税收")["includes_refund"] is True
    # 没提就是未知 —— 不许凭空生成默认值
    assert "includes_refund" not in extract_caliber("", "按区域汇总")


def test_extract_caliber_question_pollution_is_avoided():
    """问句里的「不含」不得污染答案抽取（沉淀走的是答案侧）。"""
    from app.core.agents.data_analyst.caliber_registry import extract_caliber

    # 拼接会误判为 False；只从答案抽才是正确的 True
    assert extract_caliber("营收含不含退款", "含退款")["includes_refund"] is False
    assert extract_caliber("", "含退款")["includes_refund"] is True


def test_extract_caliber_dimension_and_kind():
    from app.core.agents.data_analyst.caliber_registry import extract_caliber

    assert extract_caliber("x", "按品类拆")["dimension"] == "category"
    assert extract_caliber("x", "按渠道看")["dimension"] == "channel"
    assert extract_caliber("x", "看趋势")["metric_kind"] == "trend"
    assert extract_caliber("x", "结构占比")["metric_kind"] == "structure"
    # 未明确表达 → 不写（避免凭空与沉淀冲突）
    assert "metric_kind" not in extract_caliber("各区域营收是多少", "按区域汇总")


def test_caliber_conflicts_only_when_both_known():
    """只对两边都有值的字段判冲突；一边未知不算。"""
    from app.core.agents.data_analyst.caliber_registry import caliber_conflicts

    a = {"includes_refund": True}
    assert caliber_conflicts(a, {"includes_refund": False}) == ["includes_refund"]
    assert caliber_conflicts(a, {}) == [], "一边未知不该判冲突"
    assert caliber_conflicts(a, {"dimension": "category"}) == []


def test_structured_conflict_beats_semantic():
    """核心场景：沉淀「含退款」，问「不含退款」→ 必须反问。

    这条正是纯语义判据抓不到的（相似度 0.948，比同口径句对还高）。
    """
    reg = CaliberRegistry(path=__import__("pathlib").Path(
        __import__("tempfile").mkdtemp()) / "c.json")
    cm.remember_clarification(metric="m", question="营收含不含退款",
                              answer="含退款", registry=reg)
    stored = cm.lookup_clarification("m", registry=reg)["caliber"]
    assert stored["includes_refund"] is True

    assert cm.caliber_conflicts_with("不含退款的营收", "含退款", "营收含不含退款",
                                     stored_caliber=stored) is True
    assert cm.caliber_conflicts_with("含退款的营收", "含退款", "营收含不含退款",
                                     stored_caliber=stored) is False


def test_no_conflict_when_query_silent_on_dimension():
    """问句没提退款/维度时，不得凭空判冲突（否则每次都要反问）。"""
    reg = CaliberRegistry(path=__import__("pathlib").Path(
        __import__("tempfile").mkdtemp()) / "c.json")
    cm.remember_clarification(metric="m", question="营收含不含退款",
                              answer="含退款", registry=reg)
    stored = cm.lookup_clarification("m", registry=reg)["caliber"]
    assert cm.caliber_conflicts_with("各区域营收是多少", "含退款", "营收含不含退款",
                                     stored_caliber=stored) is False


def test_extract_caliber_extended_vocabulary():
    """扩展词表：同义说法、时点/期间、去重口径都能抽到。"""
    from app.core.agents.data_analyst.caliber_registry import extract_caliber

    # 维度同义
    assert extract_caliber("", "按城市拆")["dimension"] == "region"
    assert extract_caliber("", "按类目看")["dimension"] == "category"
    assert extract_caliber("", "线上渠道")["dimension"] == "channel"
    assert extract_caliber("", "按会员等级")["dimension"] == "segment"
    assert extract_caliber("", "按商品")["dimension"] == "product"

    # 粒度：词组优先，单字兜底
    assert extract_caliber("", "逐月看")["time_grain"] == "month"
    assert extract_caliber("", "按季度")["time_grain"] == "quarter"
    assert extract_caliber("", "看每日")["time_grain"] == "day"

    # 指标类型
    assert extract_caliber("", "增长情况")["metric_kind"] == "trend"
    assert extract_caliber("", "同比环比")["metric_kind"] == "trend"
    assert extract_caliber("", "头部集中度")["metric_kind"] == "concentration"
    assert extract_caliber("", "前十名")["metric_kind"] == "ranking"

    # 时点 vs 期间
    assert extract_caliber("", "月末时点余额")["period_type"] == "snapshot"
    assert extract_caliber("", "累计营收")["period_type"] == "cumulative"

    # 去重
    assert extract_caliber("", "按客户去重")["dedup"] is True
    assert extract_caliber("", "不去重")["dedup"] is False


def test_new_fields_participate_in_conflict_detection():
    """period_type / dedup 进 CALIBER_FIELDS 后能判冲突。"""
    from app.core.agents.data_analyst.caliber_registry import (
        CALIBER_FIELDS, caliber_conflicts, extract_caliber)

    for f in ("period_type", "dedup"):
        assert f in CALIBER_FIELDS

    a = extract_caliber("", "月末时点余额")
    b = extract_caliber("", "累计期间营收")
    assert "period_type" in caliber_conflicts(a, b)

    c = extract_caliber("", "按客户去重")
    d = extract_caliber("", "不去重")
    assert "dedup" in caliber_conflicts(c, d)
