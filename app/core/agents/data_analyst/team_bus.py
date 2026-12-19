"""Lightweight multi-agent message bus contract.

This is intentionally small and dependency-free. The supervisor already
coordinates sub-agents through direct pipelines; this module gives future
agents a file/in-process style inbox/outbox without coupling them to the
supervisor implementation.
"""
from __future__ import annotations

import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Deque


@dataclass
class TeamMessage:
    """One message between agents."""

    sender: str
    receiver: str
    kind: str
    payload: dict[str, Any] = field(default_factory=dict)
    message_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "message_id": self.message_id,
            "sender": self.sender,
            "receiver": self.receiver,
            "kind": self.kind,
            "payload": dict(self.payload),
            "created_at": self.created_at,
        }


class TeamBus:
    """In-process inbox/outbox bus for agent teams.

    The design is intentionally simple:
    - ``send`` appends to a target agent's inbox.
    - ``poll`` returns and removes one message for the agent.
    - ``drain`` returns all currently queued messages without blocking.
    """

    def __init__(self) -> None:
        self._inboxes: dict[str, Deque[TeamMessage]] = {}

    def send(
        self,
        sender: str,
        receiver: str,
        kind: str,
        payload: dict[str, Any] | None = None,
    ) -> TeamMessage:
        msg = TeamMessage(
            sender=sender,
            receiver=receiver,
            kind=kind,
            payload=dict(payload or {}),
        )
        self._inboxes.setdefault(receiver, deque()).append(msg)
        return msg

    def poll(self, receiver: str) -> TeamMessage | None:
        queue = self._inboxes.get(receiver)
        if not queue:
            return None
        return queue.popleft()

    def drain(self, receiver: str) -> list[TeamMessage]:
        queue = self._inboxes.get(receiver)
        if not queue:
            return []
        messages = list(queue)
        queue.clear()
        return messages

    def pending_count(self, receiver: str) -> int:
        return len(self._inboxes.get(receiver, ()))


def team_bus_message(message: TeamMessage) -> dict[str, Any]:
    """Stable public representation for metadata/audit."""
    return message.to_dict()
