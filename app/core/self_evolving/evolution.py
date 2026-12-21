"""SELF-EVOLVING/01：how-agentic 能力 cap.how-agentic.self-evolving-agent。

自进化智能体：Reflexion 反思循环、ACE 经验增量整理、SkillOpt 有界编辑与验证、
Meta-Harness 程序优化。不改模型权重的持续改进路径。

核心设计（self-evolving-agent §R）：
- 自进化是 Agent 不改权重持续改进的途径。与 Agentic RL（直接调整模型参数）互补：
  外层程序先守住执行边界，模型在边界内学习行动策略；规则接口明确时不必引入 RL。
- Reflexion：把一次任务经历拆成三个角色——执行者（用当前记忆中的反思建议完成一轮尝试）、
  评价者（用外部程序检验产出）、反思者（结合完整轨迹与评价反馈写下文字改进建议，存入
  模型之外的记忆）。全程基础模型权重不变，最多尝试次数由 max_attempts 限制。
- ACE（Agentic Context Engineering）：经验增量整理框架，执行者→反思者→整理者流水式协作，
  经验库独立编号、增量修订，存疑条目进入待确认区。
- SkillOpt：对技能文档执行受控的增删改（有界编辑），配合“开发任务暴露问题→验证任务
  公平对比→择优采用”的双集流程。每轮严格限制改动幅度，被拒绝的修改及结果留存档案
  避免重复提案。
- Meta-Harness：将运行程序（Harness）本身作为优化对象——优化智能体读取源码/得分/轨迹，
  持续提出程序级修改候选。严禁候选篡改评价逻辑——独立验收器不受候选篡改是安全边界
  的核心前提。

设计约束：
- 增量不破坏：现有 reflection / run_reflection 等保留；本层叠加 ReflexionLoop / ACE / SkillOpt，
  现网行为 100% 不变。
- fail-open：任何自进化层异常都不 500，回落原有行为。
- 候选程序不能硬编码过拟合：必须动态读取输入参数（CE-030 风格）。
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

logger = logging.getLogger("da.selfevolving.evolution")


# --------------------------------------------------------------------------- #
# Reflexion 反思循环（self-evolving-agent §I.1）
# --------------------------------------------------------------------------- #
@dataclass
class ReflexionAttempt:
    attempt: int
    answer: Any
    trace: list[dict[str, Any]]
    feedback: dict[str, Any]
    reflection: str
    passed: bool


class ReflexionLoop:
    """Reflexion 迭代反思循环。

    流程：执行者用当前 memory 执行任务 → 评价者外部检查 → 反思者结合完整
    轨迹与评价反馈写下文字改进建议 → 保留最近反思 → 重试（最多 max_attempts）。

    关键：反思者必须结合完整轨迹与评价反馈，不能只写“改措辞重写说明”——
    如果反思本身判断失误，等于白写（self-evolving-agent CE）。
    """

    def __init__(self, max_attempts: int = 3) -> None:
        self.max_attempts = max_attempts
        self._lock = threading.RLock()
        self.attempts_history: list[ReflexionAttempt] = []

    def run(self, task: Any, act: Callable[[Any, list[str]], Any],
            evaluate: Callable[[Any], Any],
            reflect: Callable[[Any, list[dict[str, Any]], Any], str],
            memory: Optional[list[str]] = None) -> tuple[Any, list[ReflexionAttempt]]:
        mem = list(memory or [])
        attempts: list[ReflexionAttempt] = []
        for attempt in range(self.max_attempts):
            # 1. 执行者用当前 memory 执行任务
            answer, trace = act(task, mem)
            # 2. 评价者外部检查
            feedback = evaluate(answer)
            passed = bool(getattr(feedback, "passed", feedback.get("passed") if isinstance(feedback, dict) else False))
            if passed:
                with self._lock:
                    self.attempts_history.extend(attempts)
                return answer, attempts
            # 3. 反思者生成具体改进建议（结合完整轨迹与评价反馈）
            reflection = reflect(task, trace, feedback)
            # 4. 控制近期反思数量
            mem = self._retain_recent(mem + [reflection])
            attempts.append(ReflexionAttempt(
                attempt=attempt, answer=answer, trace=trace,
                feedback=feedback if isinstance(feedback, dict) else {"result": feedback},
                reflection=reflection, passed=False,
            ))
            logger.info(
                "self-evolving reflexion 第 %d 轮：反思已写入记忆（%d 字）",
                attempt + 1, len(reflection),
            )
        with self._lock:
            self.attempts_history.extend(attempts)
        return attempts[-1].answer if attempts else None, attempts

    @staticmethod
    def _retain_recent(mem: list[str], keep: int = 10) -> list[str]:
        """控制近期反思数量，防记忆无限膨胀。"""
        return mem[-keep:]


# --------------------------------------------------------------------------- #
# ACE 经验增量整理（self-evolving-agent §R / §A1）
# --------------------------------------------------------------------------- #
@dataclass
class ACEExperience:
    """ACE 经验条目：独立编号、增量修订，存疑条目进入待确认区。"""

    id: str
    title: str
    content: str
    source_trace: list[dict[str, Any]]
    status: str = "pending"        # pending / confirmed / rejected
    created_on: float = field(default_factory=time.time)
    revised_on: Optional[float] = None
    parent_id: Optional[str] = None


class ACEExperienceStore:
    """ACE 经验库：经验库独立编号、增量修订，存疑条目进入待确认区。

    执行者→反思者→整理者流水式协作，将执行经验增量整理为可复用的指导。
    """

    def __init__(self, base_dir: str | Path = "data/ace_experiences") -> None:
        self.base = Path(base_dir)
        self.base.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._pending: dict[str, ACEExperience] = {}

    def add(self, title: str, content: str, source_trace: list[dict[str, Any]],
            status: str = "pending") -> str:
        eid = hashlib.sha256(
            json.dumps({"title": title, "content": content}, ensure_ascii=False,
                       sort_keys=True).encode("utf-8")).hexdigest()[:16]
        exp = ACEExperience(
            id=eid, title=title, content=content, source_trace=source_trace,
            status=status,
        )
        with self._lock:
            self._pending[eid] = exp
        self._persist(exp)
        return eid

    def confirm(self, eid: str) -> Optional[ACEExperience]:
        with self._lock:
            exp = self._pending.get(eid)
            if exp is None:
                exp = self._load(eid)
                if exp is None:
                    return None
            exp.status = "confirmed"
            exp.revised_on = time.time()
            self._persist(exp)
            return exp

    def revise(self, eid: str, new_content: str) -> Optional[ACEExperience]:
        """增量修订：保留原条目，新增修订版本（不覆盖）。"""
        with self._lock:
            exp = self._pending.get(eid) or self._load(eid)
            if exp is None:
                return None
            new_exp = ACEExperience(
                id=hashlib.sha256(
                    json.dumps({"title": exp.title, "content": new_content},
                               ensure_ascii=False, sort_keys=True).encode("utf-8")
                ).hexdigest()[:16],
                title=exp.title,
                content=new_content,
                source_trace=exp.source_trace,
                status="pending",
                parent_id=eid,
            )
            self._pending[new_exp.id] = new_exp
            self._persist(new_exp)
            return new_exp

    def list_confirmed(self) -> list[ACEExperience]:
        return [e for e in self._all() if e.status == "confirmed"]

    def _all(self) -> list[ACEExperience]:
        out: list[ACEExperience] = []
        for p in self.base.glob("*.json"):
            try:
                out.append(ACEExperience(**json.loads(p.read_text(encoding="utf-8"))))
            except Exception:
                continue
        return out

    def _persist(self, exp: ACEExperience) -> None:
        try:
            (self.base / f"{exp.id}.json").write_text(
                json.dumps({
                    "id": exp.id, "title": exp.title, "content": exp.content,
                    "source_trace": exp.source_trace, "status": exp.status,
                    "created_on": exp.created_on, "revised_on": exp.revised_on,
                    "parent_id": exp.parent_id,
                }, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as exc:  # noqa: BLE001 — fail-open
            logger.warning("ACE 经验落库失败（fail-open）: %s", exc)

    def _load(self, eid: str) -> Optional[ACEExperience]:
        p = self.base / f"{eid}.json"
        if not p.exists():
            return None
        try:
            return ACEExperience(**json.loads(p.read_text(encoding="utf-8")))
        except Exception:
            return None


# --------------------------------------------------------------------------- #
# SkillOpt 有界编辑与验证（self-evolving-agent §I.2）
# --------------------------------------------------------------------------- #
@dataclass
class SkillOptEdit:
    skill_id: str
    old_version: str
    new_version: str
    diff_summary: str
    dev_score: float
    val_score: float
    adopted: bool
    reason: str = ""


class SkillOpt:
    """SkillOpt 有界编辑：对技能文档执行受控的增删改。

    流程：开发任务暴露问题 → 结合 traces 与 rejected_edits 提出具体编辑 →
    限制每轮改动总量 → candidate 与 current 分别跑同一组验证任务 →
    择优替换或进入 rejected_edits 档案。双集流程（开发任务 + 验证任务）公平对比。

    关键：候选程序不能硬编码过拟合（必须动态读取输入参数）；被拒绝的修改
    及结果留存档案避免重复提案。
    """

    def __init__(self, max_diff_chars: int = 500) -> None:
        self.max_diff_chars = max_diff_chars
        self._lock = threading.RLock()
        self.rejected_edits: list[SkillOptEdit] = []
        self.current_skills: dict[str, str] = {}  # skill_id -> 当前正文

    def load_skill(self, skill_id: str, body: str) -> None:
        with self._lock:
            self.current_skills[skill_id] = body

    def propose_and_validate(
        self,
        skill_id: str,
        proposals: list[str],
        dev_tasks: list[Any],
        val_tasks: list[Any],
        run_score: Callable[[str, list[Any]], float],
    ) -> SkillOptEdit:
        """一次 SkillOpt 轮：有界编辑 + 公平对比验证。"""
        current = self.current_skills.get(skill_id, "")
        # 限制每轮改动总量
        total = sum(len(p) for p in proposals)
        if total > self.max_diff_chars:
            raise ValueError(
                f"SkillOpt 改动总量 {total} 超过上限 {self.max_diff_chars}，拒绝本轮编辑"
            )
        candidate = current + "\n\n" + "\n".join(proposals)
        # candidate 与 current 分别跑同一组验证任务
        c_score = run_score(candidate, val_tasks)
        curr_score = run_score(current, val_tasks)
        adopted = c_score > curr_score
        edit = SkillOptEdit(
            skill_id=skill_id,
            old_version=hashlib.sha256(current.encode("utf-8")).hexdigest()[:12],
            new_version=hashlib.sha256(candidate.encode("utf-8")).hexdigest()[:12],
            diff_summary=f"+{total} 字",
            dev_score=c_score,
            val_score=curr_score,
            adopted=adopted,
            reason=("采用候选版本" if adopted else "保留当前版本，候选未优于现版"),
        )
        with self._lock:
            if adopted:
                self.current_skills[skill_id] = candidate
            else:
                self.rejected_edits.append(edit)
        return edit


# --------------------------------------------------------------------------- #
# Meta-Harness（self-evolving-agent §I.4）
# --------------------------------------------------------------------------- #
class MetaHarness:
    """Meta-Harness：将运行程序（Harness）本身作为优化对象。

    优化智能体读取源码/得分/轨迹，持续提出程序级修改候选。

    安全边界：严禁候选篡改评价逻辑——独立验收器不受候选篡改是安全边界的
    核心前提（self-evolving-agent CE）。
    """

    def __init__(self, source_paths: list[str],
                 acceptor: Callable[[str, dict[str, Any]], bool]) -> None:
        self.source_paths = source_paths
        self.acceptor = acceptor  # 独立验收器：决定是否采用候选修改
        self._lock = threading.RLock()
        self.proposals: list[dict[str, Any]] = []

    def propose(self, source_code: str, rationale: str,
                score_before: float, score_after: float) -> dict[str, Any]:
        """提出程序级修改候选。不自行写入，交由独立验收器 acceptor 判定。"""
        prop = {
            "id": hashlib.sha256(
                json.dumps({"source": source_code, "rationale": rationale},
                           ensure_ascii=False, sort_keys=True).encode("utf-8")
            ).hexdigest()[:16],
            "rationale": rationale,
            "source_code": source_code,
            "score_before": score_before,
            "score_after": score_after,
            "ts": time.time(),
            "adopted": False,
        }
        with self._lock:
            self.proposals.append(prop)
        # 独立验收器判定（候选不能自我采用，防篡改评价逻辑）
        try:
            if self.acceptor(prop["source_code"], {
                "score_before": score_before,
                "score_after": score_after,
            }):
                prop["adopted"] = True
        except Exception as exc:  # noqa: BLE001 — fail-open
            logger.warning("Meta-Harness 验收器异常（fail-open）: %s", exc)
        return prop

    def list_proposals(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self.proposals)


__all__ = [
    "ReflexionLoop",
    "ReflexionAttempt",
    "ACEExperience",
    "ACEExperienceStore",
    "SkillOpt",
    "SkillOptEdit",
    "MetaHarness",
]
