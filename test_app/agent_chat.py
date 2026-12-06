"""Slim ReAct agent that uses search-context MCP tools (+ Skills over MCP guide)."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from pathlib import Path
from typing import Any, Callable

from botocore.config import Config
from langchain.mcp import MCPAdapter
from langchain_aws import ChatBedrockConverse
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.prebuilt import create_react_agent

from application import mcp_config
from application.utils import load_config

logger = logging.getLogger("agent-chat")

_SKILL_MD = (
    Path(__file__).resolve().parent.parent
    / "MCP"
    / "search-context"
    / "skills"
    / "search-context"
    / "SKILL.md"
)

_BASE_SYSTEM = """\
당신은 AWS Context 테스트 어시스턴트입니다.
search-context MCP 도구로 Agent Context(Managed KB + Glue businfo)를 조회합니다.
추측으로 숫자·인용을 만들지 말고, 도구 결과만 근거로 한국어(합니다체)로 답하세요.
"""


def _load_skill_body() -> str:
    if _SKILL_MD.is_file():
        return _SKILL_MD.read_text(encoding="utf-8")
    return ""


def _resolve_llm_gateway(cfg: dict[str, Any]) -> tuple[str, str] | None:
    url = (cfg.get("llm_gateway_url") or "").strip().rstrip("/")
    key = (cfg.get("llm_gateway_key") or "").strip()
    if url and key:
        return url, key
    rag_cfg = (
        Path(__file__).resolve().parent.parent.parent
        / "rag-managed-kb"
        / "application"
        / "config.json"
    )
    if rag_cfg.is_file():
        data = json.loads(rag_cfg.read_text(encoding="utf-8"))
        url = (data.get("llm_gateway_url") or "").strip().rstrip("/")
        key = (data.get("llm_gateway_key") or "").strip()
        if url and key:
            return url, key
    return None


def _build_chat_model(cfg: dict[str, Any]):
    gateway = _resolve_llm_gateway(cfg)
    if gateway:
        from langchain_anthropic import ChatAnthropic

        url, key = gateway
        # Gateway Claude aliases go through Anthropic Messages (/v1/messages),
        # not OpenAI chat/completions — same pattern as rag-managed-kb.
        model = (
            (cfg.get("llm_gateway_model") or cfg.get("chat_model_id") or "")
            .strip()
            or "claude-sonnet-5"
        )
        logger.info("Using LLM gateway (Anthropic): %s model=%s", url, model)
        return ChatAnthropic(
            model=model,
            api_key=key,
            base_url=url,
            max_tokens=4096,
            default_headers={"Authorization": f"Bearer {key}"},
        )

    region = cfg.get("region") or "us-west-2"
    model_id = cfg.get("chat_model_id") or "us.anthropic.claude-sonnet-5"
    logger.info("Using Bedrock Converse: %s @ %s", model_id, region)
    return ChatBedrockConverse(
        model=model_id,
        region_name=region,
        temperature=0.2,
        max_tokens=4096,
        config=Config(read_timeout=120, retries={"max_attempts": 3}),
    )


def _mcp_adapter_config(mcp_servers: list[str] | None) -> dict[str, Any]:
    fragment = mcp_config.load_selected_config(mcp_servers or ["search-context"])
    servers = fragment.get("mcpServers") or {}
    out: dict[str, Any] = {}
    for name, cfg in servers.items():
        out[name] = {
            "transport": "stdio",
            "command": cfg.get("command", "python"),
            "args": cfg.get("args", []),
            "env": cfg.get("env", {}),
        }
    return {"mcpServers": out}


def _message_text(msg: Any) -> str:
    content = getattr(msg, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text") or "")
            elif isinstance(block, str):
                parts.append(block)
        return "".join(parts)
    return str(content or "")


async def _run_agent_async(
    prompt: str,
    *,
    mcp_servers: list[str] | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    cfg = load_config(force=True)
    adapter_cfg = _mcp_adapter_config(mcp_servers)
    if not adapter_cfg.get("mcpServers"):
        raise RuntimeError("No MCP servers configured (expected search-context)")

    skill_body = _load_skill_body()
    system = _BASE_SYSTEM
    if skill_body:
        system += (
            "\n\n# search-context skill (skill://search-context/SKILL.md)\n"
            "MCP Skills over MCP로 게시된 지침입니다. 도구 선택 시 따르세요.\n\n"
            f"{skill_body}\n"
        )

    events: list[dict[str, Any]] = []
    final_answer = ""

    def emit(event: dict[str, Any]) -> None:
        events.append(event)
        if on_event:
            on_event(event)

    # Keep MCPAdapter open for the whole agent run so tool calls work.
    async with MCPAdapter(adapter_cfg) as adapter:
        tools = await adapter.list_tools()
        if not tools:
            raise RuntimeError("No MCP tools loaded from search-context")
        emit({"type": "status", "message": f"MCP tools: {[t.name for t in tools]}"})

        model = _build_chat_model(cfg)
        agent = create_react_agent(model, tools, prompt=system)

        async for chunk in agent.astream(
            {"messages": [HumanMessage(content=prompt)]},
            stream_mode="updates",
        ):
            if not isinstance(chunk, dict):
                continue
            for node_name, update in chunk.items():
                messages = []
                if isinstance(update, dict):
                    messages = update.get("messages") or []
                elif isinstance(update, list):
                    messages = update
                for msg in messages:
                    if isinstance(msg, AIMessage):
                        text = _message_text(msg)
                        tool_calls = getattr(msg, "tool_calls", None) or []
                        if tool_calls:
                            for tc in tool_calls:
                                emit(
                                    {
                                        "type": "tool",
                                        "name": tc.get("name"),
                                        "args": tc.get("args"),
                                        "id": tc.get("id"),
                                    }
                                )
                        if text:
                            final_answer = text
                            emit(
                                {
                                    "type": "token",
                                    "text": text,
                                    "node": node_name,
                                }
                            )
                    elif isinstance(msg, ToolMessage):
                        emit(
                            {
                                "type": "tool_result",
                                "name": getattr(msg, "name", None),
                                "content": _message_text(msg)[:4000],
                                "tool_call_id": getattr(msg, "tool_call_id", None),
                            }
                        )

    emit({"type": "done", "answer": final_answer})
    return {"answer": final_answer, "events": events}


_loop: asyncio.AbstractEventLoop | None = None
_loop_lock = threading.Lock()


def _get_loop() -> asyncio.AbstractEventLoop:
    global _loop
    with _loop_lock:
        if _loop is None or _loop.is_closed():
            _loop = asyncio.new_event_loop()

            def _runner() -> None:
                asyncio.set_event_loop(_loop)
                _loop.run_forever()

            t = threading.Thread(target=_runner, daemon=True, name="aws-context-agent")
            t.start()
        return _loop


def run_agent(
    prompt: str,
    *,
    mcp_servers: list[str] | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Sync entry for FastAPI routes."""
    loop = _get_loop()
    fut = asyncio.run_coroutine_threadsafe(
        _run_agent_async(prompt, mcp_servers=mcp_servers, on_event=on_event),
        loop,
    )
    return fut.result(timeout=300)
