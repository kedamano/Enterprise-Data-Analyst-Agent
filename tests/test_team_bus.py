from __future__ import annotations

from app.core.agents.data_analyst.team_bus import TeamBus, team_bus_message


def test_team_bus_send_poll_roundtrip():
    bus = TeamBus()
    msg = bus.send("planner", "analyst", "handoff", {"metric": "revenue"})
    assert bus.pending_count("analyst") == 1
    got = bus.poll("analyst")
    assert got is msg
    assert got.sender == "planner"
    assert got.receiver == "analyst"
    assert got.kind == "handoff"
    assert got.payload == {"metric": "revenue"}
    assert bus.pending_count("analyst") == 0


def test_team_bus_drain_and_isolation():
    bus = TeamBus()
    bus.send("a", "b", "note", {"n": 1})
    bus.send("a", "b", "note", {"n": 2})
    bus.send("a", "c", "note", {"n": 3})
    assert bus.pending_count("b") == 2
    assert bus.pending_count("c") == 1
    drained = bus.drain("b")
    assert len(drained) == 2
    assert bus.pending_count("b") == 0
    assert bus.pending_count("c") == 1


def test_team_bus_message_serializable():
    bus = TeamBus()
    msg = bus.send("reviewer", "reporter", "opinion", {"decision": "PASS"})
    data = team_bus_message(msg)
    assert data["message_id"] == msg.message_id
    assert data["kind"] == "opinion"
    assert data["payload"] == {"decision": "PASS"}
