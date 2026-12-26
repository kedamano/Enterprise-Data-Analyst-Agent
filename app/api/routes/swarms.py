"""Swarm API — shared board for several analysis threads."""
from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ...core.swarm.swarm import get_service

router = APIRouter(prefix="/swarms", tags=["swarms"])


class SwarmCreate(BaseModel):
    title: str = ""
    task: str = Field(..., min_length=1)
    coordinator: str = "coordinator"


class MemberCreate(BaseModel):
    name: str = Field(..., min_length=1)
    role: str = "worker"
    parent: str = ""


class ChannelCreate(BaseModel):
    name: str = Field(..., min_length=1)
    description: str = ""


class PostCreate(BaseModel):
    agent: str = Field(..., min_length=1)
    text: str = Field(..., min_length=1)
    channel: str = "main"
    to: list[str] = Field(default_factory=list)
    all: bool = False
    kind: str = "post"


class StallCheckRequest(BaseModel):
    idle_seconds: float = 180.0
    repeat_seconds: float = 600.0
    max_stalls: int = 3
    now_ts: float | None = None


class LinkLeadRequest(BaseModel):
    lead_id: str = Field(..., min_length=1)


class PostToCardRequest(BaseModel):
    board_id: str = Field(..., min_length=1)


@router.get("")
def list_swarms():
    return {"swarms": [s.model_dump() for s in get_service().list_swarms()]}


@router.post("", status_code=201)
def create_swarm(body: SwarmCreate):
    try:
        swarm = get_service().create_swarm(body.title, body.task, coordinator=body.coordinator)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"swarm": swarm.model_dump()}


@router.get("/{swarm_id}/stream")
async def stream_swarm(swarm_id: str, max_events: int = Query(default=0, ge=0), interval: float = Query(default=0.5, ge=0.05, le=5.0)):
    svc = get_service()
    if svc.get_swarm(swarm_id) is None:
        raise HTTPException(status_code=404, detail="swarm not found")

    async def gen():
        sent = 0
        while max_events == 0 or sent < max_events:
            swarm = svc.get_swarm(swarm_id)
            if swarm is None:
                yield "event: close\ndata: {}\n\n"
                break
            yield f"data: {json.dumps({'swarm': swarm.model_dump()}, ensure_ascii=False)}\n\n"
            sent += 1
            await asyncio.sleep(interval)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/{swarm_id}")
def get_swarm(swarm_id: str):
    swarm = get_service().get_swarm(swarm_id)
    if swarm is None:
        raise HTTPException(status_code=404, detail="swarm not found")
    return {"swarm": swarm.model_dump()}


@router.delete("/{swarm_id}")
def delete_swarm(swarm_id: str):
    if not get_service().delete_swarm(swarm_id):
        raise HTTPException(status_code=404, detail="swarm not found")
    return {"ok": True}


@router.post("/{swarm_id}/members", status_code=201)
def add_member(swarm_id: str, body: MemberCreate):
    try:
        member = get_service().add_member(swarm_id, body.name, role=body.role, parent=body.parent)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if member is None:
        raise HTTPException(status_code=404, detail="swarm not found")
    return {"member": member.model_dump()}


@router.post("/{swarm_id}/channels", status_code=201)
def create_channel(swarm_id: str, body: ChannelCreate):
    try:
        channel = get_service().create_channel(swarm_id, body.name, description=body.description)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if channel is None:
        raise HTTPException(status_code=404, detail="swarm not found")
    return {"channel": channel.model_dump()}


@router.post("/{swarm_id}/posts", status_code=201)
def post(swarm_id: str, body: PostCreate):
    try:
        post = get_service().post(
            swarm_id,
            body.agent,
            body.text,
            channel=body.channel,
            to=body.to,
            all=body.all,
            kind=body.kind,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if post is None:
        raise HTTPException(status_code=404, detail="swarm not found")
    return {"post": post.model_dump()}


@router.get("/{swarm_id}/posts")
def read_posts(
    swarm_id: str,
    channel: str | None = Query(default=None),
    since: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=600),
):
    if get_service().get_swarm(swarm_id) is None:
        raise HTTPException(status_code=404, detail="swarm not found")
    posts = get_service().read(swarm_id, channel=channel, since=since, limit=limit)
    return {"posts": [p.model_dump() for p in posts]}


@router.post("/{swarm_id}/lead")
def link_lead(swarm_id: str, body: LinkLeadRequest):
    swarm = get_service().link_lead(swarm_id, body.lead_id)
    if swarm is None:
        raise HTTPException(status_code=404, detail="swarm not found")
    return {"swarm": swarm.model_dump()}


@router.post("/{swarm_id}/posts/{seq}/to-card", status_code=201)
def post_to_card(swarm_id: str, seq: int, body: PostToCardRequest):
    card = get_service().post_to_card(swarm_id, seq, body.board_id)
    if card is None:
        raise HTTPException(status_code=404, detail="swarm, post or board not found")
    return {"card": card}


@router.post("/{swarm_id}/stall-check")
def stall_check(swarm_id: str, body: StallCheckRequest | None = None):
    body = body or StallCheckRequest()
    post = get_service().stall_check(
        swarm_id,
        now_ts=body.now_ts,
        idle_seconds=body.idle_seconds,
        repeat_seconds=body.repeat_seconds,
        max_stalls=body.max_stalls,
    )
    if get_service().get_swarm(swarm_id) is None:
        raise HTTPException(status_code=404, detail="swarm not found")
    return {"post": post.model_dump() if post else None}
