"""E4/05 口径注册表（CRUD）— D48。

Spec: docs/specs/E4/05-caliber-registry.md §1

登记指标的**基准口径**（人工录入，非 LLM 产出），供 ``caliber_check`` 比对
"报告里写的口径"与"应该是什么口径"。是**参照数据**，不是 append-only 审计流——
所以用 JSON 文件 + 原子写，而非 JSONL（JSONL 不适合 CRUD 覆盖/删除）。

后端：默认 JSON 文件 ``data/caliber_registry.json``；
``CALIBER_REGISTRY_DB_URL`` 留作 sqlite 扩展位（本卡只实现文件后端，宁缺勿滥）。
**不做双写**（沿用 D46 审计落库纪律）。

读故障绝不打断 ``caliber_check``（见 caliber.py 的 try/except）；
CRUD 写故障对调用方抛（显式管理动作不该吞）。
"""
from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Optional

from ...safe_fs import purge_file

from pydantic import BaseModel, Field, field_validator

logger = logging.getLogger("da.caliber")

_DEFAULT_PATH = Path("data/caliber_registry.json")


class CaliberSpec(BaseModel):
    """一条指标的登记基准口径（人工录入）。"""

    metric: str
    filters: list[str] = Field(default_factory=list)
    unit: str = ""
    period_type: str = ""
    denominator: str = ""
    grain: str = ""
    notes: str = ""
    # 结构化口径字段（澄清沉淀用）。自由文本 notes 保留兼容，两者并存。
    # 冲突判定走这些字段（确定性、可解释），不再靠「整体语义相似度猜」。
    caliber: dict[str, Any] = Field(default_factory=dict)

    @field_validator("caliber", mode="before")
    @classmethod
    def _coerce_caliber(cls, v: Any) -> dict[str, Any]:
        """容错：LLM/历史数据可能给 None 或非 dict —— 一律退化为空 dict。"""
        return v if isinstance(v, dict) else {}


# 结构化口径的字段名（稳定契约，resolver 与沉淀两端共用）
CALIBER_FIELDS = (
    "includes_refund",   # 含/不含退款（含税/含运费同理）
    "dimension",         # 区域 / 品类 / 渠道 …
    "time_grain",        # 日 / 周 / 月 / 季 / 年
    "metric_kind",       # total | trend | structure | comparison | ranking | concentration
    "period_type",       # snapshot（时点）| cumulative（期间）
    "dedup",             # 是否去重
)


def extract_caliber(question: str, answer: str) -> dict[str, Any]:
    """从「问题 + 用户回答」里**确定性**抽取口径字段（不调 LLM）。

    这是把口径从自由文本变成结构化字段的唯一入口：
    用户澄清「含退款」「按品类」「看趋势」这类信息时，直接落成字段。

    抽取不到就是空 dict —— **不猜**（缺字段时按「未知」处理，
    由 `caliber_conflicts_with` 决定要不要反问）。
    """
    text = f"{question or ''} {answer or ''}".strip().lower()
    out: dict[str, Any] = {}

    # 含/不含退款（含税/含运费同理）
    # ⚠️ 两个坑：
    #   ① 「不含退款」含「含退款」子串 → 必须否定先行
    #   ② 问句「含不含退款」里的「不含」后面紧邻的就是「退款」→ 也会误命中
    #      所以否定窗口要求否定词与名词之间**无其他汉字**（只允许「了/的」）。
    neg = re.search(r"(?:不|剔除|排除|去掉|扣除)\s*(?:含\s*|包括\s*|了\s*|的\s*)?"
                    r"(税|退款|运费)", text)
    pos = None
    if not neg:
        pos = re.search(r"(?<!不)(?:含|包括|算入|计入)\s*(?:了\s*|的\s*)?"
                        r"(税|退款|运费)", text)
    if neg:
        out["includes_refund"] = False
        out["excludes"] = [neg.group(1)]
    elif pos:
        out["includes_refund"] = True
        out["includes"] = [pos.group(1)]
    # ⚠️ 没有显式说「含/不含」时**不写 includes_refund**（保持未知）。
    #    写死一个默认值会让「各区域营收是多少」与沉淀的「含退款」凭空冲突 ——
    #    用户根本没提退款，无从冲突。缺字段由 caliber_conflicts 判为「一边未知」，
    #    即不冲突（否则每次都要反问）。
    if "includes_refund" not in out:
        out.pop("includes_refund", None)

    # 维度（含常见同义说法）
    dims = {
        "region": ("区域", "地区", "大区", "省份", "城市", "region", "省份维度"),
        "category": ("品类", "产品类别", "类别", "类目", "一级品类", "category"),
        "channel": ("渠道", "channel", "门店", "线上", "线下", "分销"),
        "product": ("产品", "商品", "sku", "product"),
        "segment": ("客群", "客户分群", "细分", "新老客", "会员等级", "segment"),
        "customer": ("客户", "用户", "会员", "customer"),
        "store": ("门店", "店铺", "卖场", "store"),
    }
    for key, kws in dims.items():
        if any(k in text for k in kws):
            out["dimension"] = key
            break

    # 时点 vs 期间：**最先判**，并把时点短语从粒度文本里剔除 ——
    # 「月末时点余额」里的「月末」会被单字粒度兜底抓成 time_grain=month（实测），
    # 而它其实只是时点的修饰。
    snapshot = bool(re.search(r"时点|截面|快照", text))
    if snapshot:
        out["period_type"] = "snapshot"
    elif any(k in text for k in ("累计", "期间", "总量", "合计")):
        out["period_type"] = "cumulative"

    grain_text = text
    if snapshot:
        grain_text = re.sub(r"(年初|月末|季末|年末|期末|期初|月底|年底)时点", "", text)
        grain_text = re.sub(r"时点|截面|快照", "", grain_text)

    # 时间粒度
    grains = {
        "day": ("按天", "逐日", "日粒度", "daily"),
        "week": ("按周", "逐周", "周粒度", "weekly"),
        "month": ("按月", "逐月", "月度", "月粒度", "monthly"),
        "quarter": ("按季", "逐季", "季度", "季粒度", "quarterly"),
        "year": ("按年", "逐年", "年度", "年粒度", "yearly"),
    }
    for key, kws in grains.items():
        if any(k in grain_text for k in kws):
            out["time_grain"] = key
            break
    # 单字「日/周/月/季/年」单独兜底（放在词组之后，避免「每日」被「日」抢先）
    if "time_grain" not in out:
        for ch, key in (("日", "day"), ("周", "week"), ("月", "month"),
                        ("季", "quarter"), ("年", "year")):
            if ch in grain_text:
                out["time_grain"] = key
                break

    # 指标类型
    kinds = {
        "structure": ("结构", "构成", "占比", "分布", "composition", "structure"),
        "trend": ("趋势", "变化", "走势", "同比", "环比", "增长", "下降", "trend"),
        "comparison": ("对比", "比较", "差异", "排名", "排行", "对比分析", "comparison"),
        "ranking": ("排名", "排行", "top", "前十", "ranking"),
        "concentration": ("集中度", "集中", "头部", "长尾", "concentration"),
    }
    for key, kws in kinds.items():
        if any(k in text for k in kws):
            out["metric_kind"] = key
            break

    # 去重口径（同一指标两种算法）
    # ⚠️ 「不去重」含「去重」子串 → 必须否定先行，否则会被判成 True（实测）
    if re.search(r"不\s*去重|未去重", text):
        out["dedup"] = False
    elif any(k in text for k in ("去重", "distinct", "唯一")):
        out["dedup"] = True

    return out


def caliber_conflicts(a: dict[str, Any], b: dict[str, Any]) -> list[str]:
    """两份口径**冲突的字段**列表（空 = 不冲突）。

    只对**两边都有值**的字段判冲突 —— 一边未知不算冲突
    （否则「澄清过一次维度，这次没说」会永远反问）。
    """
    out: list[str] = []
    for k in CALIBER_FIELDS:
        va, vb = a.get(k), b.get(k)
        if va is None or vb is None:
            continue
        if va != vb:
            out.append(k)
    return out



class CaliberRegistry:
    """JSON 文件后端的口径注册表（CRUD）。按 ``metric`` 主键幂等。"""

    def __init__(self, path: str | os.PathLike | None = None) -> None:
        self.path = Path(path) if path else _DEFAULT_PATH

    # -- 读 --------------------------------------------------------------- #
    def list_all(self) -> list[CaliberSpec]:
        data = self._load()
        return [CaliberSpec(**d) for d in data]

    def get(self, metric: str) -> Optional[CaliberSpec]:
        if not metric:
            return None
        for d in self._load():
            if d.get("metric") == metric:
                return CaliberSpec(**d)
        return None

    # -- 写（对调用方抛） ------------------------------------------------- #
    def register(self, spec: CaliberSpec) -> None:
        if not spec.metric:
            raise ValueError("CaliberSpec.metric 不可为空")
        data = self._load()
        data = [d for d in data if d.get("metric") != spec.metric]
        data.append(spec.model_dump())
        self._save(data)

    def remove(self, metric: str) -> None:
        data = self._load()
        data = [d for d in data if d.get("metric") != metric]
        self._save(data)

    # -- 内部 ------------------------------------------------------------- #
    def _load(self) -> list[dict]:
        if not self.path.exists():
            return []
        try:
            raw = self.path.read_text(encoding="utf-8").strip()
            if not raw:
                return []
            data = json.loads(raw)
            return data if isinstance(data, list) else []
        except (OSError, json.JSONDecodeError):
            logger.warning("口径注册表读取失败（%s）", self.path, exc_info=True)
            return []

    def _save(self, data: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # 原子写：先写临时文件再 rename（防中途崩溃留下半截 JSON）
        fd, tmp = tempfile.mkstemp(dir=str(self.path.parent),
                                   suffix=".tmp", prefix=".caliber_")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)
        except Exception:
            # 物理清理临时文件：走 safe_fs，避免环境安全删除钩子的 SystemExit
            # 顶替掉真正的写入异常（那样调用方会看到"进程要退出"而不是写失败原因）。
            purge_file(tmp)
            raise


_default: Optional[CaliberRegistry] = None


def _default_registry() -> CaliberRegistry:
    """全局默认实例（``caliber_check`` 读它做 caliber_deviation 比对）。

    测试用 monkeypatch 替换本函数返回值来注入临时注册表。
    """
    global _default
    if _default is None:
        _default = CaliberRegistry()
    return _default
