"""Frozen replay 离线层（P1-1 §2.4）：CI 零网络、零 key、字节级可复现。

``--mode frozen`` 只读录制好的 LLM 响应，不访问网络、不消耗 token。
fixture 目录结构::

    tests/fixtures/eval_frozen/
      MANIFEST.json                  # 块清单 + 每块 sha256，防篡改
      <case_id>/<stage>.<i>.json     # 该用例第 i 次 stage 调用的原始响应

fixture 缺失、MANIFEST 缺失、块缺失或 sha256 不一致，一律抛
``FrozenFixtureError``；**绝不回退到 MockLLM 伪造答案**。

录制（需要能跑 mock 的后端，不需要真实 key）::

    python -m app.eval.runner --mode frozen --record-fixtures tests/fixtures/eval_frozen
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

FIXTURE_ROOT = Path("tests/fixtures/eval_frozen")
MANIFEST_NAME = "MANIFEST.json"
RECORDED_AT = "frozen-replay P1-1"


class FrozenFixtureError(RuntimeError):
    """fixture 缺失或损坏：拒绝运行，而不是伪造结果。"""


@dataclass(frozen=True)
class Manifest:
    root: Path
    sha256: dict[str, str]
    recorded_at: str

    @property
    def blocks(self) -> int:
        return sum(1 for k in self.sha256 if k.endswith(".json") and k != MANIFEST_NAME)


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_manifest(root: str | Path | None = None) -> Manifest:
    """读取并校验 MANIFEST；任何缺失/漂移都抛 FrozenFixtureError。"""
    root = Path(root) if root else FIXTURE_ROOT
    if not root.is_dir():
        raise FrozenFixtureError(
            f"frozen fixture 目录不存在: {root}。拒绝运行，先录制："
            "python -m app.eval.runner --mode frozen --record-fixtures <dir>")
    manifest_path = root / MANIFEST_NAME
    if not manifest_path.is_file():
        raise FrozenFixtureError(
            f"缺少 {manifest_path}：fixture 未录制或录制不完整，拒绝运行")
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    sha = {str(k): str(v) for k, v in (raw.get("sha256") or {}).items()}
    if not sha:
        raise FrozenFixtureError(f"{manifest_path} 中没有登记任何 fixture 块")
    for rel, expect in sha.items():
        p = root / rel
        if not p.is_file():
            raise FrozenFixtureError(
                f"fixture 块缺失: {p}（MANIFEST 中有登记）。拒绝运行")
        actual = sha256_of(p)
        if actual != expect:
            raise FrozenFixtureError(
                f"fixture sha256 不一致: {p}（期望 {expect}，实际 {actual}）。"
                "请重新录制，不要手工修改 fixture")
    return Manifest(root=root, sha256=sha,
                    recorded_at=str(raw.get("recorded_at") or ""))


def _case_key(case_id: str) -> str:
    # Windows 不允许路径中出现 `:` 等字符，统一替换为下划线。
    return "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in case_id)


class FrozenReplay:
    """按 (stage, 该 stage 第几次调用) 回放录制响应。"""

    def __init__(self, root: Path, case_id: str, *, require: bool = True) -> None:
        self.root = Path(root)
        self.case_id = case_id
        self.dir = self.root / _case_key(case_id)
        self._counters: dict[str, int] = {}
        self._sink = None
        if require and not self.dir.is_dir():
            raise FrozenFixtureError(
                f"fixture 中缺少用例 {case_id} 的目录: {self.dir}")

    def start_recording(self, sink) -> None:
        self._sink = sink
        self._counters = {}

    def block_path(self, stage: str, seq: int) -> Path:
        return self.dir / f"{_case_key(stage)}.{seq}.json"

    def call(self, stage: str, item: dict[str, Any]) -> str:
        seq = self._counters.get(stage, 0)
        self._counters[stage] = seq + 1
        sink = self._sink
        if sink is not None:
            text = item["text"]
            p = self.block_path(stage, seq)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
            sink(str(p.relative_to(self.root)).replace("\\", "/"), stage, seq,
                 item.get("request_sha256") or "")
            return text
        p = self.block_path(stage, seq)
        if not p.is_file():
            raise FrozenFixtureError(
                f"fixture 块缺失: {p}（stage={stage} 第 {seq} 次调用）。"
                "拒绝运行，请重新录制")
        return p.read_text(encoding="utf-8")


def write_manifest(root: str | Path, entries: dict[str, dict[str, Any]]) -> Path:
    """重写 MANIFEST：登记全部块与 sha256（UTF-8，稳定排序）。"""
    root = Path(root)
    blocks = sorted(p for p in root.rglob("*.json") if p.name != MANIFEST_NAME)
    raw = {
        "backend": RECORDED_AT,
        "zero_network": True,
        "blocks": len(blocks),
        "registered": entries,
        "sha256": {str(p.relative_to(root)).replace("\\", "/"): sha256_of(p)
                   for p in blocks},
    }
    p = root / MANIFEST_NAME
    p.write_text(json.dumps(raw, ensure_ascii=False, indent=1, sort_keys=True),
                 encoding="utf-8")
    return p
