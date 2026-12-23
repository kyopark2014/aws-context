"""MCP server registry for aws-context application."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Any

logger = logging.getLogger("mcp-config")

_APP_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _APP_DIR.parent
_AWS_CONTEXT_DIR = _PROJECT_ROOT / "MCP" / "aws-context"
_AWS_CONTEXT_SERVER = _AWS_CONTEXT_DIR / "mcp_server_aws_context.py"
_CONFIG_JSON = _PROJECT_ROOT / "config.json"

_AWS_CONTEXT_MCP_TYPES = (
    "aws-context",
    "aws_context",
    "search-context",
    "search_context",
    "context",
)


def _python_cmd() -> str:
    return sys.executable or "python3"


def load_config(mcp_type: str) -> dict[str, Any]:
    """Return mcpServers fragment for a named server."""
    if mcp_type in _AWS_CONTEXT_MCP_TYPES:
        if not _AWS_CONTEXT_SERVER.is_file():
            logger.error("aws-context MCP missing: %s", _AWS_CONTEXT_SERVER)
            return {}
        env = {
            "AWS_CONTEXT_CONFIG": str(_CONFIG_JSON),
            "PYTHONPATH": str(_AWS_CONTEXT_DIR),
        }
        # Preserve existing PYTHONPATH if set
        existing = os.environ.get("PYTHONPATH")
        if existing:
            env["PYTHONPATH"] = f"{_AWS_CONTEXT_DIR}{os.pathsep}{existing}"
        return {
            "mcpServers": {
                "aws-context": {
                    "command": _python_cmd(),
                    "args": [str(_AWS_CONTEXT_SERVER)],
                    "env": env,
                }
            }
        }

    logger.warning("Unknown MCP type: %s", mcp_type)
    return {}


def load_selected_config(mcp_servers: list | dict | None) -> dict[str, Any]:
    """Merge selected MCP server configs."""
    if mcp_servers is None:
        names: list[str] = ["aws-context"]
    elif isinstance(mcp_servers, dict):
        names = list(mcp_servers.keys()) if mcp_servers else ["aws-context"]
    else:
        names = [n for n in mcp_servers if isinstance(n, str) and n.strip()]
        if not names:
            names = ["aws-context"]

    logger.info("mcp_servers: %s", names)
    loaded: dict[str, Any] = {}
    for name in names:
        fragment = load_config(name)
        if fragment:
            loaded.update(fragment.get("mcpServers") or {})
    return {"mcpServers": loaded}


def default_mcp_servers() -> list[str]:
    return ["aws-context"]
