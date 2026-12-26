"""Diagnostic / forecast skills — deterministic analyst primitives."""
from __future__ import annotations

import math
import statistics
from typing import Any


def detect_anomalies(values: list[float], *, method: str = "zscore", threshold: float = 2.0) -> dict[str, Any]:
    nums = [float(v) for v in values]
    if len(nums) < 3:
        return {"method": method, "threshold": threshold, "anomalies": []}
    anomalies: list[dict[str, Any]] = []
    if method == "iqr":
        ordered = sorted(nums)

        def _pct(p: float) -> float:
            pos = (len(ordered) - 1) * p
            lo = int(math.floor(pos))
            hi = int(math.ceil(pos))
            if lo == hi:
                return ordered[lo]
            return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)

        q1 = _pct(0.25)
        q3 = _pct(0.75)
        iqr = q3 - q1
        low, high = q1 - 1.5 * iqr, q3 + 1.5 * iqr
        for i, v in enumerate(nums):
            if v < low or v > high:
                anomalies.append({"index": i, "value": v, "score": round(max(low - v, v - high), 4), "method": "iqr"})
    else:
        mean = statistics.mean(nums)
        std = statistics.pstdev(nums) or 1.0
        for i, v in enumerate(nums):
            z = (v - mean) / std
            if abs(z) >= threshold:
                anomalies.append({"index": i, "value": v, "score": round(z, 4), "method": "zscore"})
    return {"method": method, "threshold": threshold, "mean": round(statistics.mean(nums), 4), "anomalies": anomalies}


def contribution_decomposition(parts: list[dict[str, Any]]) -> dict[str, Any]:
    clean = [(str(p.get("name") or i), float(p.get("value") or 0)) for i, p in enumerate(parts)]
    total = sum(v for _, v in clean)
    rows = []
    for name, value in clean:
        rows.append({
            "name": name,
            "value": value,
            "share": round(value / total, 4) if total else 0.0,
            "contribution": round(value, 4),
        })
    rows.sort(key=lambda r: abs(r["value"]), reverse=True)
    return {"total": round(total, 4), "parts": rows}


def cohort_retention(rows: list[dict[str, Any]]) -> dict[str, Any]:
    out: list[dict[str, Any]] = []
    for row in rows:
        total = float(row.get("total") or 0)
        retained = float(row.get("retained") or 0)
        out.append({
            "cohort": str(row.get("cohort") or ""),
            "period": str(row.get("period") or ""),
            "retained": retained,
            "total": total,
            "retention": round(retained / total, 4) if total else 0.0,
        })
    return {"rows": out}


def forecast(values: list[float], *, periods: int = 3, confidence: float = 0.95) -> dict[str, Any]:
    nums = [float(v) for v in values]
    n = len(nums)
    if n < 2:
        raise ValueError("forecast needs at least 2 points")
    xs = list(range(n))
    mean_x = statistics.mean(xs)
    mean_y = statistics.mean(nums)
    denom = sum((x - mean_x) ** 2 for x in xs) or 1.0
    slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, nums)) / denom
    intercept = mean_y - slope * mean_x
    residuals = [y - (intercept + slope * x) for x, y in zip(xs, nums)]
    rmse = math.sqrt(sum(r * r for r in residuals) / max(1, n - 2))
    z = 1.96 if confidence >= 0.95 else 1.645
    preds, lower, upper = [], [], []
    for step in range(1, max(1, periods) + 1):
        x = n - 1 + step
        pred = intercept + slope * x
        margin = z * rmse * math.sqrt(1 + 1 / n + ((x - mean_x) ** 2) / denom)
        preds.append(round(pred, 4))
        lower.append(round(pred - margin, 4))
        upper.append(round(pred + margin, 4))
    return {
        "method": "linear_trend",
        "slope": round(slope, 6),
        "intercept": round(intercept, 6),
        "rmse": round(rmse, 4),
        "confidence": confidence,
        "forecast": preds,
        "lower": lower,
        "upper": upper,
    }


def causal_did(
    treatment_pre: float,
    treatment_post: float,
    control_pre: float,
    control_post: float,
) -> dict[str, Any]:
    treatment_change = treatment_post - treatment_pre
    control_change = control_post - control_pre
    did = treatment_change - control_change
    return {
        "method": "difference_in_differences",
        "treatment_change": round(treatment_change, 4),
        "control_change": round(control_change, 4),
        "did": round(did, 4),
        "interpretation": "处理组相对对照组的净变化" if did >= 0 else "处理组相对对照组净下降",
    }


def psm_estimate(
    treated: list[dict[str, Any]],
    control: list[dict[str, Any]],
    *,
    score_key: str = "score",
    outcome_key: str = "outcome",
) -> dict[str, Any]:
    available = list(control)
    diffs: list[float] = []
    for t in treated:
        if not available:
            break
        score = float(t.get(score_key) or 0)
        best = min(available, key=lambda c: abs(float(c.get(score_key) or 0) - score))
        available.remove(best)
        diffs.append(float(t.get(outcome_key) or 0) - float(best.get(outcome_key) or 0))
    att = sum(diffs) / len(diffs) if diffs else 0.0
    return {"method": "propensity_score_matching", "matched": len(diffs), "att": round(att, 4)}


SKILLS = {
    "anomaly_detection": detect_anomalies,
    "contribution_decomposition": contribution_decomposition,
    "cohort_retention": cohort_retention,
    "forecast": forecast,
    "causal_did": causal_did,
    "causal_psm": psm_estimate,
}


def run_skill(name: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    fn = SKILLS.get(name)
    if fn is None:
        raise ValueError(f"unknown skill: {name}")
    data = payload or {}
    if name == "anomaly_detection":
        result = fn(data.get("values") or [], method=str(data.get("method") or "zscore"), threshold=float(data.get("threshold") or 2.0))
    elif name == "contribution_decomposition":
        result = fn(data.get("parts") or [])
    elif name == "cohort_retention":
        result = fn(data.get("rows") or [])
    elif name == "forecast":
        result = fn(data.get("values") or [], periods=int(data.get("periods") or 3), confidence=float(data.get("confidence") or 0.95))
    elif name == "causal_did":
        result = fn(
            float(data.get("treatment_pre") or 0),
            float(data.get("treatment_post") or 0),
            float(data.get("control_pre") or 0),
            float(data.get("control_post") or 0),
        )
    else:
        result = fn(data.get("treated") or [], data.get("control") or [])
    return {"skill": name, "result": result}


__all__ = [
    "SKILLS",
    "causal_did",
    "cohort_retention",
    "contribution_decomposition",
    "detect_anomalies",
    "forecast",
    "psm_estimate",
    "run_skill",
]
