"""Stateful chat sessions: server-side multi-turn conversation history.

Each session is a list of role-tagged messages. Append a user message via
``POST /api/chat/sessions/{id}/messages`` and the gateway forwards the full
flattened transcript to the worker, then appends the assistant reply to
the session history so the next turn picks up where this one left off.

Streaming variants of the message-append route exist for both native SSE
and OpenAI-compat shapes; cancel works the same way as the stateless
``/api/chat/{model}/stream``.
"""

from __future__ import annotations

import json
import logging

import httpx
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from chat_sessions import (
    ChatMessage,
    OMNI_CHAT_HISTORY_MAX_MESSAGES,
    render_history_for_worker,
)
from config import (
    DEFAULT_INFER_TIMEOUT,
    INFER_MAX_IMAGE_BASE64_CHARS,
    INFER_MAX_NEW_TOKENS,
    INFER_MAX_TEMPERATURE,
    INFER_MAX_TEXT_CHARS,
    INFER_MAX_TOP_P,
    MODEL_INFER_TIMEOUT,
    OMNI_MODEL_SETUP,
)
from routers.workers import _release_worker, _resolve_busy_worker
from state import chat_sessions, worker_registry

logger = logging.getLogger(__name__)

router = APIRouter()


# ---------------------------------------------------------------------------
# Pydantic schemas
# ---------------------------------------------------------------------------
class CreateSessionRequest(BaseModel):
    model: str
    system: str | None = Field(default=None, max_length=INFER_MAX_TEXT_CHARS)
    metadata: dict | None = None


class SessionMessageRequest(BaseModel):
    content: str = Field(default="", max_length=INFER_MAX_TEXT_CHARS)
    image: str | None = Field(default=None, max_length=INFER_MAX_IMAGE_BASE64_CHARS)
    audio: str | None = Field(default=None, max_length=INFER_MAX_IMAGE_BASE64_CHARS)
    video: str | None = Field(default=None, max_length=INFER_MAX_IMAGE_BASE64_CHARS)
    max_new_tokens: int = Field(default=512, ge=1, le=INFER_MAX_NEW_TOKENS)
    temperature: float = Field(default=0.7, ge=0.0, le=INFER_MAX_TEMPERATURE)
    top_p: float = Field(default=0.9, ge=0.0, le=INFER_MAX_TOP_P)
    response_format: dict | None = None


# ---------------------------------------------------------------------------
# CRUD endpoints
# ---------------------------------------------------------------------------
@router.post("/api/chat/sessions", status_code=201)
async def create_session(req: CreateSessionRequest):
    if req.model not in OMNI_MODEL_SETUP:
        raise HTTPException(status_code=400, detail=f"Unknown model: {req.model}")
    session = chat_sessions.create(model=req.model, system=req.system,
                                    metadata=req.metadata)
    return session.summary()


@router.get("/api/chat/sessions")
async def list_sessions():
    return {"sessions": chat_sessions.list_summaries(),
            "history_max_messages": OMNI_CHAT_HISTORY_MAX_MESSAGES}


@router.get("/api/chat/sessions/{session_id}")
async def get_session(session_id: str):
    snap = chat_sessions.snapshot(session_id)
    if snap is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return snap


@router.delete("/api/chat/sessions/{session_id}")
async def delete_session(session_id: str):
    if not chat_sessions.delete(session_id):
        raise HTTPException(status_code=404, detail="Session not found")
    return {"status": "deleted", "session_id": session_id}


# ---------------------------------------------------------------------------
# Send a message (sync)
# ---------------------------------------------------------------------------
@router.post("/api/chat/sessions/{session_id}/messages")
async def send_message(session_id: str, req: SessionMessageRequest):
    session = chat_sessions.get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")

    user_msg = ChatMessage(
        role="user", content=req.content,
        image=req.image, audio=req.audio, video=req.video,
    )
    flattened = render_history_for_worker(session, user_msg)

    worker, _job_id = await _resolve_busy_worker(session.model)
    timeout = MODEL_INFER_TIMEOUT.get(session.model, DEFAULT_INFER_TIMEOUT)
    payload = {
        "text": flattened,
        "image": req.image,
        "audio": req.audio,
        "video": req.video,
        "max_new_tokens": req.max_new_tokens,
        "temperature": req.temperature,
        "top_p": req.top_p,
    }
    if req.response_format:
        payload["response_format"] = req.response_format

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(
                f"http://127.0.0.1:{worker.port}/infer", json=payload,
            )
            if resp.status_code != 200:
                raise HTTPException(status_code=resp.status_code,
                                    detail=f"Worker error: {resp.text[:500]}")
            result = resp.json()
    except httpx.TimeoutException:
        raise HTTPException(status_code=504,
                            detail=f"Inference timed out after {timeout}s")
    except (httpx.ConnectError, httpx.RemoteProtocolError):
        worker_registry.mark_dead(worker.worker_id)
        raise HTTPException(status_code=502,
                            detail="Worker process died during inference")
    finally:
        _release_worker(worker.worker_id)

    assistant_text = (result or {}).get("text", "")
    # Persist both turns so the next call sees full history.
    chat_sessions.append_message(session_id, user_msg)
    assistant_msg = ChatMessage(role="assistant", content=assistant_text)
    chat_sessions.append_message(session_id, assistant_msg)

    return {
        "session_id": session_id,
        "message": assistant_msg.to_dict(),
        "usage": result.get("usage", {"prompt_tokens": -1,
                                       "completion_tokens": -1,
                                       "total_tokens": -1}),
    }


# ---------------------------------------------------------------------------
# Send a message (streaming)
# ---------------------------------------------------------------------------
@router.post("/api/chat/sessions/{session_id}/messages/stream")
async def send_message_stream(session_id: str, req: SessionMessageRequest):
    session = chat_sessions.get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    user_msg = ChatMessage(
        role="user", content=req.content,
        image=req.image, audio=req.audio, video=req.video,
    )
    flattened = render_history_for_worker(session, user_msg)

    worker, job_id = await _resolve_busy_worker(session.model)
    timeout = MODEL_INFER_TIMEOUT.get(session.model, DEFAULT_INFER_TIMEOUT)
    payload = {
        "text": flattened,
        "image": req.image, "audio": req.audio, "video": req.video,
        "max_new_tokens": req.max_new_tokens,
        "temperature": req.temperature, "top_p": req.top_p,
        "job_id": job_id,
    }
    if req.response_format:
        payload["response_format"] = req.response_format

    # Append the user message NOW so /api/chat/sessions/{id} reflects it
    # even if the stream gets cancelled mid-generation.
    chat_sessions.append_message(session_id, user_msg)

    async def _stream_body():
        client = httpx.AsyncClient(timeout=timeout)
        accumulated = []
        try:
            yield ("data: " + json.dumps({"job_id": job_id}) + "\n\n").encode("utf-8")
            async with client.stream(
                "POST", f"http://127.0.0.1:{worker.port}/infer/stream", json=payload,
            ) as resp:
                if resp.status_code != 200:
                    detail = (await resp.aread()).decode("utf-8", errors="replace")[:500]
                    yield ("data: " + json.dumps({"error": f"Worker {resp.status_code}: {detail}"})
                           + "\n\n").encode("utf-8")
                    return
                async for raw in resp.aiter_lines():
                    if not raw or not raw.startswith("data:"):
                        continue
                    body = raw[len("data:"):].strip()
                    try:
                        evt = json.loads(body)
                    except json.JSONDecodeError:
                        continue
                    if "delta" in evt:
                        accumulated.append(evt["delta"])
                    yield (raw + "\n\n").encode("utf-8")
                    if evt.get("done") or evt.get("cancelled") or "error" in evt:
                        return
        except httpx.HTTPError as e:
            yield ("data: " + json.dumps({"error": str(e)})
                   + "\n\n").encode("utf-8")
        finally:
            assistant_text = "".join(accumulated)
            if assistant_text:
                chat_sessions.append_message(
                    session_id,
                    ChatMessage(role="assistant", content=assistant_text),
                )
            await client.aclose()
            _release_worker(worker.worker_id)

    return StreamingResponse(
        _stream_body(), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Job-ID": job_id},
    )
