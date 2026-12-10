"""I/O 基准：从 HTTP 入口实测 Agent 的**输入侧时延**与**输出侧质量**。

与 :mod:`app.eval.runner` 的区别——runner 在进程内直接调 ``run_analysis``，测的是
**引擎能力**；本模块走 FastAPI 的真实 HTTP 端点（SSE / async / trace / viz），测的是
**用户与前端真实感知**的链路：首帧延迟、逐帧增量、分段耗时、可中断性、结构化端点可用性。

评测维度：

* **输入侧速度**：SSE 首字节延迟（TTFB）、首个实质内容帧、端到端墙钟、逐帧时序、
  从 trace spans 拆解 context/planner/executor/analyst/reflection/reporter 分段耗时、
  REPLAN 回流次数。
* **输出侧质量**：报告六段结构完整性、``judge_score``（真 LLM，失败显式降级并标注
  ``method``，绝不假绿）、溯源覆盖率（``trace_coverage`` 唯一口径）、无源数值、
  工具成功率、token/成本、报告长度。
* **交互体验**：可中断性（async 提交 → cancel → 终态校验）、流式逐条进度、
  快路径零取数直答、结构化 viz 端点可用性。

用法::

    python -m app.eval.io_bench --base-url http://127.0.0.1:8000 --ids c_identity q_region_top

真实模型较慢，单例可达数分钟；建议用 ``--ids`` 选小子集，``--timeout`` 放宽。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import uuid
from collections import Counter
from pathlib import Path

import requests

from .golden import GOLDEN
from .runner import compute_cost_usd, ungrounded_numbers

# Windows 控制台默认 GBK，直接 print 含 ▶/✓/⏹ 的进度会 UnicodeEncodeError。
# 模块导入即重配 stdout/stderr 为 UTF-8，保证在任意终端都能正常输出。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

# 报告模板六段：中文（persona.md）与英文（report_tool.py 兜底）两套标题都要接受。
SECTION_PATTERNS: dict[str, tuple[str, ...]] = {
    "摘要": ("摘要", "executive summary"),
    "关键指标": ("关键指标", "key metrics"),
    "关键发现": ("关键发现", "key findings"),
    "根因": ("根因", "hypotheses", "根因分析"),
    "建议": ("建议", "recommendations"),
    "数据质量与限制": ("数据质量与限制", "limitations", "数据质量"),
}

_SSE_DATA_RE = re.compile(r"^data:\s?(.*)$")


def _parse_cases(ids: list[str] | None) -> list:
    """按 id 选 golden 用例；``--ids`` 为空则取全部。"""
    if not ids:
        return list(GOLDEN)
    wanted = {i.strip() for i in ids if i.strip()}
    picked = [c for c in GOLDEN if c.id in wanted]
    missing = wanted - {c.id for c in picked}
    if missing:
        raise SystemExit(f"未知用例 id: {sorted(missing)}")
    return picked


def _read_sse(response: requests.Response,
              deadline_s: float | None = None) -> tuple[list[dict], dict, bool]:
    """读取 SSE 流，返回 ``(事件列表, 时延指标, 是否触达截止)``。

    每个事件记录其**到达时刻**（相对请求发起的秒数），供首帧/逐帧时延分析。
    ``deadline_s`` 给出墙钟上限：真实慢模型偶发 SSE 不回关时，逐行读取会在
    socket 上阻塞，若不限上限整轮评测会被一条用例拖死。到点即关闭连接、
    返回已收到的事件，由调用方从 checkpoint 兜底取终态。
    """
    t0 = time.perf_counter()
    events: list[dict] = []
    ttfb: float | None = None
    hit_deadline = False
    for raw in response.iter_lines(decode_unicode=True):
        if not raw:
            continue
        now = time.perf_counter() - t0
        if deadline_s is not None and now >= deadline_s:
            hit_deadline = True
            break
        if ttfb is None:
            ttfb = now
        m = _SSE_DATA_RE.match(raw.strip())
        if not m:
            continue
        payload = m.group(1).strip()
        if payload == "[DONE]":
            events.append({"_at": round(now, 3), "_done": True})
            continue
        try:
            ev = json.loads(payload)
        except json.JSONDecodeError:
            continue
        ev["_at"] = round(now, 3)
        events.append(ev)
    if hit_deadline:
        try:
            response.close()
        except Exception:
            pass
    metrics = {
        "ttfb_s": round(ttfb, 3) if ttfb is not None else None,
        "first_event_s": round(events[0]["_at"], 3) if events else None,
    }
    return events, metrics, hit_deadline


def _first_substantive_s(events: list[dict]) -> float | None:
    """首个**有实质内容**的帧（非 INIT 空壳），即用户实际开始看到进展的时刻。"""
    for ev in events:
        if ev.get("_done"):
            break
        status = str(ev.get("status") or "")
        if status and status != "INIT":
            return ev.get("_at")
    return None


def _status_sequence(events: list[dict]) -> list[str]:
    """按到达顺序取出状态序列（合并连续重复项，保留回流轨迹）。"""
    seq: list[str] = []
    for ev in events:
        if ev.get("_done"):
            break
        status = str(ev.get("status") or "")
        if status and (not seq or seq[-1] != status):
            seq.append(status)
    return seq


def _last_content_s(events: list[dict]) -> float | None:
    """最后一个**有实质内容**的帧到达时刻（不含 [DONE] 哨兵）。

    真实慢模型偶发"分析已完成、流不回关"时，wall_s 会被死等拖长，而
    ``last_content_s`` 才是内容真正落底的时刻——两者并用才能诚实反映时延。
    """
    ts: list[float] = [
        ev["_at"] for ev in events
        if not ev.get("_done") and "_at" in ev
    ]
    return round(max(ts), 3) if ts else None


def _final_event(events: list[dict]) -> dict:
    for ev in reversed(events):
        if ev.get("_done"):
            continue
        if ev.get("report") or ev.get("status") in ("FINISH", "CLARIFY", "ERROR"):
            return ev
    return events[-1] if events else {}


def _report_sections(report_text: str) -> dict:
    """检测报告六段结构完整性（中英标题都算）。"""
    lowered = (report_text or "").lower()
    return {
        name: any(a.lower() in lowered for a in aliases)
        for name, aliases in SECTION_PATTERNS.items()
    }


def _analyze_spans(session_id: str, trace_dir: Path | None) -> dict:
    """从持久化 trace 拆解分段耗时与 REPLAN 回流次数。"""
    try:
        from app.infrastructure.observability.tracing import load_run

        spans = load_run(session_id, trace_dir=trace_dir)
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}
    spans = [s for s in spans if "spans" not in s]  # 去掉 summary 行
    if not spans:
        return {}

    by_stage: dict[str, list[float]] = {}
    statuses: list[str] = []
    for s in spans:
        stage = str(s.get("stage") or "")
        dur = s.get("duration_ms")
        if stage and dur is not None:
            by_stage.setdefault(stage, []).append(float(dur))
        statuses.append(str(s.get("status") or ""))

    # REPLAN 回流：reflection 之后再次出现 planner，即一次回流。
    seq = [s.get("stage") for s in spans]
    iterations = 0
    seen_reflect = False
    for stage in seq:
        if stage == "reflection":
            seen_reflect = True
        elif stage == "planner" and seen_reflect:
            iterations += 1
            seen_reflect = False

    def _sum(stage: str) -> float | None:
        vals = by_stage.get(stage)
        return round(sum(vals), 1) if vals else None

    return {
        "span_count": len(spans),
        "error_spans": sum(1 for s in statuses if s == "ERROR"),
        "stage_ms": {k: round(sum(v), 1) for k, v in by_stage.items()},
        "stage_total_ms": {
            "context": _sum("context"),
            "planner": _sum("planner"),
            "executor": _sum("executor"),
            "analyst": _sum("analyst"),
            "reflection": _sum("reflection"),
            "reporter": _sum("reporter"),
        },
        "replan_iterations": iterations,
        "stage_sequence": seq,
    }


def _findings_text(state) -> str:
    """把 checkpoint 里的 findings 拼成文本，供 judge 使用。"""
    if not state:
        return ""
    analysis = state.get("analysis") or {}
    parts: list[str] = []
    for f in analysis.get("findings") or []:
        title = f.get("title") or f.get("headline") or ""
        detail = f.get("detail") or f.get("analysis") or ""
        parts.append(f"{title}\n{detail}".strip())
    return "\n\n".join(parts)


def _checkpoint(session_id: str, base_url: str, timeout: float):
    """读会话 checkpoint（真实查询结果行 + findings），用于无源数值复核。"""
    try:
        from app.core.agents.data_analyst.checkpoint import load as cp_load

        state = cp_load(session_id)
        if state is None:
            return None
        if hasattr(state, "model_dump"):
            return state.model_dump(mode="json")
        return state
    except Exception:
        pass
    # 跨进程兜底：服务在另一个进程跑，本地 checkpoint 可能读不到 → 走 artifacts 端点。
    try:
        resp = requests.get(
            f"{base_url}/api/v1/chat/analyze/artifacts/{session_id}", timeout=timeout
        )
        return resp.json() if resp.ok else None
    except Exception:
        return None


def _trace_coverage(session_id: str, base_url: str, timeout: float) -> dict:
    """溯源覆盖率：走在线唯一口径 ``/trace``（与 SSE FINISH、/metrics 同源）。"""
    try:
        resp = requests.get(
            f"{base_url}/api/v1/chat/analyze/trace/{session_id}", timeout=timeout
        )
        if resp.ok:
            cov = resp.json().get("coverage") or {}
            return {
                k: cov.get(k)
                for k in ("numeric_claims", "traced_claims", "coverage",
                          "hallucination_rate")
            }
    except Exception:
        pass
    return {}


def run_stream_case(case, base_url: str, timeout: float) -> dict:
    """跑单个 SSE 用例，采集输入侧时延 + 输出侧质量。"""
    session_id = f"io_{uuid.uuid4().hex[:10]}"
    payload = {"query": case.query, "session_id": session_id, "history": []}
    url = f"{base_url}/api/v1/chat/analyze/stream"

    t0 = time.perf_counter()
    try:
        resp = requests.post(url, json=payload, stream=True,
                             timeout=(10, max(timeout, 120)))
        resp.raise_for_status()
    except requests.RequestException as exc:
        return {"case_id": case.id, "error": f"{type(exc).__name__}: {exc}"}

    # SSE 墙钟上限：真实慢模型偶发"分析已完成、checkpoint 已落盘但流不回关"，
    # 逐行读取会在 socket 上死等。到点即收，转用 checkpoint 兜底终态。
    sse_deadline = max(timeout * 2.0, 600.0)
    events, latency, hit_deadline = _read_sse(resp, deadline_s=sse_deadline)
    wall = round(time.perf_counter() - t0, 3)
    final = _final_event(events)
    stream_closed = not hit_deadline

    # 输入侧：分段耗时从持久化 trace 拆解（trace_id 即 session_id）。
    trace_dir = Path(os.environ.get("EVAL_TRACE_DIR", "data/traces"))
    spans = _analyze_spans(session_id, trace_dir)

    # 触达 SSE 截止时，从 checkpoint 兜底取终态与报告。
    fallback_state = _checkpoint(session_id, base_url, timeout) if hit_deadline else None
    if hit_deadline and fallback_state:
        fb_status = fallback_state.get("status") or "UNKNOWN"
        if fb_status not in ("INIT", "RUNNING", "UNKNOWN"):
            final = dict(final)
            final["status"] = fb_status
            final.setdefault("report", fallback_state.get("report") or "")
            stream_closed = False

    report = final.get("report") or ""
    status = final.get("status") or "UNKNOWN"

    if hit_deadline and not fallback_state:
        status = status if status != "UNKNOWN" else "SSE_TIMEOUT"

    # 输出侧：溯源覆盖率（在线唯一口径）。
    coverage = _trace_coverage(session_id, base_url, timeout)

    # 无源数值复核：需要真实查询结果行（本进程或 artifacts 端点）。
    state = fallback_state if hit_deadline and fallback_state else _checkpoint(session_id, base_url, timeout)
    ungrounded: list[str] = []
    claims_detail: list[dict] = []
    if state:
        tool_results = state.get("tool_results") or []
        findings = (state.get("analysis") or {}).get("findings") or []
        try:
            ungrounded = ungrounded_numbers(
                report, tool_results, findings,
            )
            claims_detail = [
                {
                    "value": getattr(ev, "value", None),
                    "sql_id": getattr(ev, "sql_id", None),
                    "step_id": getattr(ev, "step_id", None),
                }
                for f in findings for ev in (getattr(f, "evidence", None) or [])
            ]
        except Exception as exc:
            ungrounded = [f"复核失败({type(exc).__name__})"]

    # judge：真 LLM 优先，失败显式降级标注。
    judge = {"score": None, "method": None, "rationale": ""}
    try:
        from .judge import judge_case

        jr = judge_case(case, report, _findings_text(state))
        judge = {"score": jr.score, "method": jr.method, "rationale": jr.rationale}
    except Exception as exc:
        judge = {"score": None, "method": f"judge-error:{type(exc).__name__}"}

    return {
        "case_id": case.id,
        "query": case.query,
        "session_id": session_id,
        "status": status,
        "error": (final.get("error")
                  or (spans.get("error_spans") and "存在 ERROR span" or None)),
        # ---- 输入侧速度 ----
        "latency": {
            **latency,
            "first_substantive_s": _first_substantive_s(events),
            "last_content_s": _last_content_s(events),
            "wall_s": wall,
            "event_count": len(events),
        },
        "stream_closed": stream_closed,
        "sse_deadline_hit": hit_deadline,
        "status_sequence": _status_sequence(events),
        "replan_iterations": spans.get("replan_iterations"),
        "stage_ms": spans.get("stage_ms"),
        "stage_total_ms": spans.get("stage_total_ms"),
        "span_count": spans.get("span_count"),
        # ---- 输出侧质量 ----
        "report_len": len(report),
        "report_sections": _report_sections(report),
        "sections_complete": all(_report_sections(report).values()),
        "trace_coverage": coverage,
        "ungrounded_numbers": ungrounded,
        "claims_detail": claims_detail,
        "judge": judge,
        "metrics_cards": len(final.get("metrics") or []),
        "quality_issues": final.get("quality_issues") or [],
        "degraded": bool(final.get("degraded")),
        "expected_tools": list(case.expected_tools),
    }


def run_interrupt_case(case, base_url: str, timeout: float, wait_s: float) -> dict:
    """可中断性：async 提交 → 等待 → cancel → 校验终态为 cancelled。"""
    session_id = f"io_{uuid.uuid4().hex[:10]}"
    payload = {"query": case.query, "session_id": session_id, "history": []}
    out: dict = {"case_id": case.id, "query": case.query, "session_id": session_id}
    try:
        resp = requests.post(f"{base_url}/api/v1/chat/analyze/async", json=payload,
                             timeout=timeout)
        resp.raise_for_status()
        task_id = resp.json().get("task_id")
        out["task_id"] = task_id
    except requests.RequestException as exc:
        out["error"] = f"async 提交失败: {type(exc).__name__}: {exc}"
        return out

    t0 = time.perf_counter()
    time.sleep(max(0.0, wait_s))
    cancel_s = round(time.perf_counter() - t0, 3)
    try:
        cresp = requests.post(
            f"{base_url}/api/v1/chat/analyze/task/{task_id}/cancel", timeout=timeout
        )
        out["cancel_http"] = cresp.status_code
    except requests.RequestException as exc:
        out["cancel_error"] = f"{type(exc).__name__}: {exc}"

    # 轮询直到终态（cancelled / done / failed），确认取消真的生效。
    terminal = None
    deadline = time.perf_counter() + max(timeout, 60)
    while time.perf_counter() < deadline:
        try:
            presp = requests.get(
                f"{base_url}/api/v1/chat/analyze/task/{task_id}", timeout=timeout
            )
            if presp.ok:
                status = presp.json().get("status")
                if status in ("cancelled", "done", "failed"):
                    terminal = status
                    break
        except requests.RequestException:
            pass
        time.sleep(1.0)
    out["terminal_status"] = terminal
    out["cancel_to_terminal_s"] = round(time.perf_counter() - t0 - cancel_s, 3)
    out["interruptible"] = terminal == "cancelled"
    return out


def check_viz_endpoint(session_id: str, base_url: str, timeout: float) -> dict:
    """结构化可视化端点可用性：返回 ``{metrics, charts[], table, summary}`` 是否齐备。"""
    try:
        resp = requests.get(
            f"{base_url}/api/v1/chat/analyze/report/viz/{session_id}", timeout=timeout
        )
        if not resp.ok:
            return {"available": False, "http": resp.status_code, "error": resp.text[:200]}
        data = resp.json()
        charts = data.get("charts") or []
        return {
            "available": True,
            "has_metrics": bool(data.get("metrics")),
            "chart_count": len(charts),
            "chart_has_spec": any(c.get("chart_spec") for c in charts),
            "table_rows": (data.get("table") or {}).get("row_count"),
            "summary_len": len(data.get("summary") or ""),
        }
    except requests.RequestException as exc:
        return {"available": False, "error": f"{type(exc).__name__}: {exc}"}


def _aggregate(results: list[dict], interrupts: list[dict]) -> dict:
    """跨用例聚合，给出对标 Codex/WorkBuddy 所需的关键统计。"""
    stream = [r for r in results if not r.get("error")]
    failed = [r for r in results if r.get("error")]

    def _mean(vals) -> float | None:
        nums = [float(v) for v in vals if v is not None]
        return round(sum(nums) / len(nums), 3) if nums else None

    lat = [r.get("latency") or {} for r in stream]
    judges = [r.get("judge") or {} for r in stream]
    llm_judge = [j.get("score") for j in judges if str(j.get("method", "")).startswith("llm")]
    rubric_judge = [j.get("score") for j in judges
                    if not str(j.get("method", "")).startswith("llm")]
    sections_ok = [r.get("sections_complete") for r in stream]
    ungrounded = [len(r.get("ungrounded_numbers") or []) for r in stream]
    coverage = [(r.get("trace_coverage") or {}).get("coverage") for r in stream]
    traced = [(r.get("trace_coverage") or {}).get("traced_claims") for r in stream]
    claims = [(r.get("trace_coverage") or {}).get("numeric_claims") for r in stream]
    total_claims = sum(int(c or 0) for c in claims)
    total_traced = sum(int(t or 0) for t in traced)

    return {
        "total_cases": len(results),
        "ok_cases": len(stream),
        "error_cases": len(failed),
        "errors": [{"case_id": r["case_id"], "error": r["error"]} for r in failed],
        "latency": {
            "mean_ttfb_s": _mean([l.get("ttfb_s") for l in lat]),
            "mean_first_substantive_s": _mean([l.get("first_substantive_s") for l in lat]),
            "mean_wall_s": _mean([l.get("wall_s") for l in lat]),
            "max_wall_s": max((l.get("wall_s") for l in lat if l.get("wall_s") is not None),
                              default=None),
        },
        "replan": {
            "mean_iterations": _mean([r.get("replan_iterations") for r in stream]),
            "max_iterations": max((r.get("replan_iterations") or 0 for r in stream), default=0),
        },
        "quality": {
            "sections_complete_rate": (
                round(sum(1 for s in sections_ok if s) / len(sections_ok), 3)
                if sections_ok else None
            ),
            "mean_judge_llm": _mean(llm_judge),
            "mean_judge_rubric": _mean(rubric_judge),
            "judge_methods": dict(Counter(j.get("method") for j in judges)),
            "ungrounded_total": sum(ungrounded),
            "cases_with_ungrounded": sum(1 for u in ungrounded if u > 0),
            "trace_coverage_mean": _mean(coverage),
            "trace_coverage_overall": (
                round(total_traced / total_claims, 4) if total_claims else None
            ),
        },
        "interrupt": {
            "cases": len(interrupts),
            "cancelled": sum(1 for i in interrupts if i.get("terminal_status") == "cancelled"),
        },
    }


def render_markdown(report: dict) -> str:
    """渲染人类可读的评测报告（Markdown）。"""
    agg = report["aggregate"]
    lat = agg["latency"]
    qual = agg["quality"]
    lines = [
        f"# I/O 评测报告 {report['generated_at']}",
        "",
        f"- 服务地址：`{report['base_url']}`",
        f"- 模型：`{report['model']}`｜模式：`{report['llm_mode']}`",
        f"- 用例数：{agg['total_cases']}（成功 {agg['ok_cases']}，失败 {agg['error_cases']}）",
        "",
        "## 输入侧速度",
        "",
        "| 指标 | 均值 | 说明 |",
        "|---|---|---|",
        f"| 首字节延迟 TTFB | {lat['mean_ttfb_s']}s | SSE 第一个字节到达 |",
        f"| 首个实质内容帧 | {lat['mean_first_substantive_s']}s | 用户开始看到进展 |",
        f"| 端到端墙钟 | {lat['mean_wall_s']}s | 最慢 {lat['max_wall_s']}s |",
        "",
        "## 输出侧质量",
        "",
        "| 指标 | 读数 |",
        "|---|---|",
        f"| 报告六段完整率 | {qual['sections_complete_rate']} |",
        f"| judge（真 LLM） | {qual['mean_judge_llm']} |",
        f"| judge（rubric 降级） | {qual['mean_judge_rubric']} |",
        f"| judge 方法分布 | {qual['judge_methods']} |",
        f"| 无源数值总数 | {qual['ungrounded_total']}（涉 {qual['cases_with_ungrounded']} 例） |",
        f"| 溯源覆盖率（在线口径） | {qual['trace_coverage_mean']} |",
        f"| 溯源覆盖率（全量合并） | {qual['trace_coverage_overall']} |",
        "",
        "## REPLAN 回流",
        "",
        f"- 平均回流次数 {agg['replan']['mean_iterations']}，最大 {agg['replan']['max_iterations']}。",
        "",
        "## 可中断性",
        "",
        f"- 取消测试 {agg['interrupt']['cases']} 例，其中终态 cancelled 共 "
        f"{agg['interrupt']['cancelled']} 例。",
        "",
        "## 分用例明细",
        "",
        "| 用例 | 状态 | TTFB(s) | 墙钟(s) | 回流 | 段完整 | judge | 无源 | 溯源 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in report["cases"]:
        if r.get("error"):
            lines.append(f"| {r['case_id']} | ERROR | - | - | - | - | - | - | "
                         f"{r['error'][:30]} |")
            continue
        l = r.get("latency") or {}
        cov = r.get("trace_coverage") or {}
        j = r.get("judge") or {}
        lines.append(
            f"| {r['case_id']} | {r['status']} | {l.get('ttfb_s')} | {l.get('wall_s')} | "
            f"{r.get('replan_iterations')} | {r.get('sections_complete')} | {j.get('score')} | "
            f"{len(r.get('ungrounded_numbers') or [])} | {cov.get('coverage')} |"
        )
    lines.append("")
    return "\n".join(lines)


def _probe_health(base_url: str, timeout: float) -> dict:
    """探测服务健康与 LLM 模式，避免在 mock 模式上误当真实评测。"""
    try:
        resp = requests.get(f"{base_url}/api/v1/health", timeout=timeout)
        if resp.ok:
            return resp.json()
    except requests.RequestException:
        pass
    return {}


def main() -> None:
    ap = argparse.ArgumentParser(description="Agent I/O 基准评测（HTTP 驱动）")
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--ids", nargs="*", default=None, help="要跑的 golden 用例 id")
    ap.add_argument("--out", default=None, help="JSON 输出路径")
    ap.add_argument("--timeout", type=float, default=300.0, help="单请求读超时（秒）")
    ap.add_argument("--judge", action="store_true",
                    help="启用真 LLM judge（需 JUDGE_USE_LLM=1 + LLM_API_KEY）")
    ap.add_argument("--interrupt", action="store_true", help="追加可中断性测试")
    ap.add_argument("--interrupt-wait", type=float, default=5.0, help="取消前等待秒数")
    args = ap.parse_args()

    if args.judge:
        os.environ["JUDGE_USE_LLM"] = "1"

    health = _probe_health(args.base_url, 10.0)
    if not health:
        raise SystemExit(f"服务不可达: {args.base_url}/api/v1/health")

    cases = _parse_cases(args.ids)
    model = health.get("model") or os.getenv("LLM_MODEL", "unknown")
    print(f"[io_bench] base={args.base_url} model={model} "
          f"llm_mode={health.get('llm_mode')} cases={len(cases)}", flush=True)

    results: list[dict] = []
    for case in cases:
        print(f"[io_bench] ▶ {case.id}: {case.query[:40]}", flush=True)
        t0 = time.perf_counter()
        r = run_stream_case(case, args.base_url, args.timeout)
        r["elapsed_s"] = round(time.perf_counter() - t0, 3)
        results.append(r)
        lat = r.get("latency") or {}
        print(f"[io_bench]   ✓ {r.get('status')} ttfb={lat.get('ttfb_s')}s "
              f"wall={lat.get('wall_s')}s replan={r.get('replan_iterations')}", flush=True)

    interrupts: list[dict] = []
    if args.interrupt:
        target = next((c for c in cases if c.expected_tools or "诊断" in c.query), cases[0])
        print(f"[io_bench] ⏹ 可中断性测试: {target.id}", flush=True)
        interrupts.append(
            run_interrupt_case(target, args.base_url, args.timeout, args.interrupt_wait)
        )
        print(f"[io_bench]   取消终态: {interrupts[-1].get('terminal_status')}", flush=True)

    # 结构化 viz 端点：对最后一个成功的会话探测。
    viz: dict = {}
    for r in reversed(results):
        sid = r.get("session_id")
        if sid and not r.get("error"):
            viz = check_viz_endpoint(sid, args.base_url, args.timeout)
            break

    report = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "base_url": args.base_url,
        "model": model,
        "llm_mode": health.get("llm_mode"),
        "health": health,
        "cases": results,
        "interrupts": interrupts,
        "viz_endpoint": viz,
        "aggregate": _aggregate(results, interrupts),
    }

    md = render_markdown(report)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        out.with_suffix(".md").write_text(md, encoding="utf-8")
        print(f"[io_bench] 已写出 {out} 与 {out.with_suffix('.md')}", flush=True)
    else:
        print(md, flush=True)


if __name__ == "__main__":
    main()
