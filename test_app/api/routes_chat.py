"""Chat endpoint that runs the search-context MCP agent."""

from __future__ import annotations

import json
import logging
import queue
from typing import Any, Iterator, List, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from application.agent_chat import run_agent
from application.mcp_config import default_mcp_servers

logger = logging.getLogger("routes-chat")
router = APIRouter(prefix="/api", tags=["chat"])


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1)
    mcp_servers: Optional[List[str]] = None


def _sse(event: dict[str, Any]) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


@router.post("/chat")
def chat(body: ChatRequest) -> StreamingResponse:
    message = body.message.strip()
    if not message:
        raise HTTPException(status_code=400, detail="message is required")

    mcp_servers = body.mcp_servers or default_mcp_servers()
    q: queue.Queue = queue.Queue()

    def worker() -> None:
        try:
            run_agent(
                message,
                mcp_servers=mcp_servers,
                on_event=lambda ev: q.put(ev),
            )
        except Exception as e:
            logger.exception("chat agent failed")
            q.put({"type": "error", "detail": str(e)})
        finally:
            q.put(None)

    def stream() -> Iterator[str]:
        import threading

        t = threading.Thread(target=worker, daemon=True)
        t.start()
        yield _sse({"type": "status", "message": f"mcp={mcp_servers}"})
        while True:
            item = q.get()
            if item is None:
                break
            yield _sse(item)

    return StreamingResponse(stream(), media_type="text/event-stream")


@router.post("/chat/sync")
def chat_sync(body: ChatRequest) -> dict[str, Any]:
    message = body.message.strip()
    if not message:
        raise HTTPException(status_code=400, detail="message is required")
    mcp_servers = body.mcp_servers or default_mcp_servers()
    try:
        return run_agent(message, mcp_servers=mcp_servers)
    except Exception as e:
        logger.exception("chat sync failed")
        raise HTTPException(status_code=500, detail=str(e)) from e
