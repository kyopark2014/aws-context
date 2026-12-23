"""MCP server registry for aws-context Agent UI."""

from __future__ import annotations

import json
import logging
import os
import sys

import boto3
import utils

logging.basicConfig(
    level=logging.INFO,
    format="%(filename)s:%(lineno)d | %(message)s",
    handlers=[logging.StreamHandler(sys.stderr)],
)
logger = logging.getLogger("mcp-config")

script_dir = os.path.dirname(os.path.abspath(__file__))
workingDir = script_dir
project_root = os.path.dirname(workingDir)
aws_context_dir = os.path.join(project_root, "MCP", "aws-context")
aws_context_server = os.path.join(aws_context_dir, "mcp_server_aws_context.py")
project_config_path = os.path.join(project_root, "config.json")

config = utils.load_config()
logger.info("config keys: %s", list(config.keys())[:12])

region = config.get("region", "us-west-2")
projectName = config.get("projectName", "aws-context")
contents_dir = os.path.join(project_root, "contents")
logger.info("workingDir=%s aws_context=%s", workingDir, aws_context_dir)

mcp_user_config = {}

_AWS_CONTEXT_MCP_TYPES = (
    "aws-context",
    "aws_context",
    "search-context",
    "search_context",
    "context",
)


def get_secret_value(secret_name):
    session = boto3.Session()
    client = session.client("secretsmanager", region_name=region)
    try:
        response = client.get_secret_value(SecretId=secret_name)
        return response["SecretString"]
    except client.exceptions.ResourceNotFoundException:
        logger.info("Secret not found: %s", secret_name)
        return None
    except Exception as e:
        logger.error("Error getting secret value: %s", e)
        return None


def get_agentcore_gateway_mcp_url(gateway_name: str, gateway_region: str) -> str | None:
    client = boto3.client("bedrock-agentcore-control", region_name=gateway_region)
    try:
        response = client.list_gateways()
        for item in response.get("items", []):
            if item.get("name") != gateway_name:
                continue
            gateway_id = item["gatewayId"]
            gateway = client.get_gateway(gatewayIdentifier=gateway_id)
            return gateway["gatewayUrl"].rstrip("/")
    except Exception as e:
        logger.error("Error resolving AgentCore gateway URL for %s: %s", gateway_name, e)
    return None


def _python_cmd() -> str:
    return sys.executable or "python3"


def _aws_context_remote_url() -> tuple[str, str] | None:
    """Prefer AgentCore Runtime URL from parent/MCP config (installer output)."""
    for path in (
        project_config_path,
        os.path.join(aws_context_dir, "config.json"),
        os.path.join(workingDir, "config.json"),
    ):
        if not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        url = (
            (
                data.get("aws_context_mcp_url")
                or data.get("search_context_mcp_url")
                or data.get("mcp_url")
                or ""
            )
            .strip()
            .rstrip("/")
        )
        if url:
            auth_region = (
                data.get("aws_context_mcp_region")
                or data.get("search_context_mcp_region")
                or data.get("region")
                or region
                or "us-west-2"
            )
            return url, str(auth_region)
    return None


def load_config(mcp_type):
    if mcp_type in ("knowledge base", "RAG"):
        mcp_type = "kb-retrieve"

    if mcp_type in _AWS_CONTEXT_MCP_TYPES:
        remote = _aws_context_remote_url()
        if remote:
            url, auth_region = remote
            logger.info("Using aws-context AgentCore Runtime: %s", url)
            return {
                "mcpServers": {
                    "aws-context": {
                        "type": "streamable_http",
                        "url": url,
                        "auth_type": "aws_sigv4",
                        "auth_region": auth_region,
                        "auth_service": "bedrock-agentcore",
                    }
                }
            }
        if not os.path.isfile(aws_context_server):
            logger.error("aws-context MCP missing: %s", aws_context_server)
            return {}
        env = {
            "AWS_CONTEXT_CONFIG": project_config_path
            if os.path.isfile(project_config_path)
            else os.path.join(workingDir, "config.json"),
            "PYTHONPATH": aws_context_dir,
            "MCP_TRANSPORT": "stdio",
        }
        existing = os.environ.get("PYTHONPATH")
        if existing:
            env["PYTHONPATH"] = f"{aws_context_dir}{os.pathsep}{existing}"
        logger.info("Using local aws-context stdio MCP (AgentCore not installed)")
        return {
            "mcpServers": {
                "aws-context": {
                    "command": _python_cmd(),
                    "args": [aws_context_server],
                    "env": env,
                }
            }
        }

    if mcp_type == "kb-retrieve":
        return {
            "mcpServers": {
                "kb-retrieve": {
                    "command": "python",
                    "args": [f"{workingDir}/mcp_server_retrieve.py"],
                }
            }
        }

    if mcp_type == "aws_documentation":
        return {
            "mcpServers": {
                "awslabs.aws-documentation-mcp-server": {
                    "command": "uvx",
                    "args": ["awslabs.aws-documentation-mcp-server@latest"],
                    "env": {"FASTMCP_LOG_LEVEL": "ERROR"},
                }
            }
        }

    if mcp_type == "web_fetch":
        # Now an in-process tool set (web_fetch_tools.py), attached by create_agent when
        # "web_fetch" is selected. The old stdio mcp-server-fetch-typescript needed
        # Playwright/Chromium, which the runtime image does not ship.
        return {}

    if mcp_type == "text_extraction":
        return {
            "mcpServers": {
                "text_extraction": {
                    "command": "python",
                    "args": [f"{workingDir}/mcp_server_text_extraction.py"],
                }
            }
        }

    if mcp_type == "websearch":
        gateway_url = get_agentcore_gateway_mcp_url("agent-gateway", "us-west-2")
        if not gateway_url:
            logger.info("AgentCore gateway websearch MCP skipped")
            return {}
        return {
            "mcpServers": {
                "agent-gateway": {
                    "type": "streamable_http",
                    "url": gateway_url,
                    "auth_type": "aws_sigv4",
                    "auth_region": "us-west-2",
                    "auth_service": "bedrock-agentcore",
                }
            }
        }

    if mcp_type == "사용자 설정":
        return mcp_user_config

    logger.warning("Unknown MCP type: %s", mcp_type)
    return {}


def load_selected_config(mcp_servers: dict):
    logger.info("mcp_servers: %s", mcp_servers)
    loaded_config = {}
    for server in mcp_servers:
        cfg = load_config(server)
        if cfg:
            loaded_config.update(cfg["mcpServers"])
    return {"mcpServers": loaded_config}
