"""AWS Context API helpers for search-context MCP."""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import boto3
from botocore.config import Config

logger = logging.getLogger("search-context.client")

_ROOT = Path(__file__).resolve().parent
# Local MCP / Docker image → parent aws-context project config.
_DEFAULT_CANDIDATES = (
    _ROOT / "config.json",
    _ROOT.parent.parent / "config.json",
)


def config_path() -> Path:
    env = os.environ.get("AWS_CONTEXT_CONFIG")
    if env:
        return Path(env)
    for candidate in _DEFAULT_CANDIDATES:
        if candidate.is_file():
            return candidate
    return _DEFAULT_CANDIDATES[-1]


def load_config() -> dict[str, Any]:
    path = config_path()
    if not path.is_file():
        raise FileNotFoundError(
            f"config.json not found at {path}. Run aws-context/installer.py "
            "(Agent Context) then MCP/search-context/installer.py, "
            "or set AWS_CONTEXT_CONFIG."
        )
    with path.open(encoding="utf-8") as f:
        cfg = json.load(f)
    if not cfg.get("agent_context_id"):
        raise RuntimeError(
            "agent_context_id missing in config.json — run installer.py first."
        )
    return cfg


def to_json(payload: Any) -> str:
    return json.dumps(_jsonable(payload), ensure_ascii=False, indent=2)


def _jsonable(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _jsonable(v) for k, v in obj.items() if k != "ResponseMetadata"}
    if isinstance(obj, list):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, bytes):
        return obj.decode("utf-8", errors="replace")
    return obj


def context_client(region: str | None = None):
    cfg = load_config()
    return boto3.client(
        "context",
        region_name=region or cfg.get("region") or "us-west-2",
        config=Config(read_timeout=180, retries={"max_attempts": 5}),
    )


def _cell_value(cell: dict[str, Any]) -> Any:
    for key in (
        "stringValue",
        "longValue",
        "doubleValue",
        "booleanValue",
        "nullValue",
    ):
        if key in cell:
            return None if key == "nullValue" else cell[key]
    return cell


def rows_to_table(resp: dict[str, Any]) -> dict[str, Any]:
    columns = [c.get("name") for c in resp.get("columnMetadata", [])]
    rows = []
    for row in resp.get("rows", []):
        values = row.get("values") or []
        rows.append([_cell_value(v) if isinstance(v, dict) else v for v in values])
    return {"columns": columns, "rows": rows}


def search(
    query: str,
    *,
    search_type: str = "AUTO",
    max_results: int = 10,
) -> dict[str, Any]:
    cfg = load_config()
    client = context_client(cfg.get("region"))
    resp = client.search_agent_context(
        agentContextId=cfg["agent_context_id"],
        query=query,
        searchType=search_type or "AUTO",
        maxResults=max(1, min(int(max_results), 50)),
    )
    return {
        "ok": True,
        "agent_context_id": cfg["agent_context_id"],
        "items": _jsonable(resp.get("items") or []),
        "nextToken": resp.get("nextToken"),
    }


def traverse(
    node_id: str,
    *,
    direction: str = "BOTH",
    max_depth: int = 1,
    max_results: int = 20,
) -> dict[str, Any]:
    cfg = load_config()
    client = context_client(cfg.get("region"))
    resp = client.traverse_agent_context(
        agentContextId=cfg["agent_context_id"],
        nodeId=node_id,
        maxResults=max(1, min(int(max_results), 50)),
        traversalStrategy={
            "direction": direction or "BOTH",
            "maxDepth": max(1, min(int(max_depth), 3)),
        },
    )
    return {
        "ok": True,
        "nodeId": node_id,
        "items": _jsonable(resp.get("items") or []),
        "nextToken": resp.get("nextToken"),
    }


def execute_sql(
    statement: str,
    *,
    table_arns: list[str] | None = None,
    connection_id: str | None = None,
) -> dict[str, Any]:
    cfg = load_config()
    client = context_client(cfg.get("region"))
    arns = table_arns or [cfg["glue_query_table_arn"]]
    conn = connection_id or cfg["glue_connection_id"]
    resp = client.execute_sql(
        agentContextId=cfg["agent_context_id"],
        connectionId=conn,
        query={
            "sql": {
                "statement": statement,
                "tables": [{"glueTableArn": arn} for arn in arns],
            }
        },
    )
    table = rows_to_table(resp)
    return {
        "ok": True,
        "connection_id": conn,
        "tables": arns,
        **table,
    }


def _slim_retrieved_context(items: list[Any]) -> list[dict[str, Any]]:
    """Flatten retrievedContext for tool-result UI (citations / text first)."""
    out: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        content = item.get("content") or {}
        text = ""
        mime = None
        if isinstance(content, dict):
            text = content.get("text") or ""
            mime = content.get("mimeType")
        elif isinstance(content, str):
            text = content
        entry: dict[str, Any] = {
            "documentId": item.get("documentId"),
            "entityType": item.get("entityType"),
            "text": text,
        }
        if mime:
            entry["mimeType"] = mime
        for key in ("score", "title", "source", "location"):
            if item.get(key) is not None:
                entry[key] = item[key]
        out.append(entry)
    return out


def agentic_retrieve(message: str, *, session_id: str | None = None) -> dict[str, Any]:
    cfg = load_config()
    client = context_client(cfg.get("region"))
    kwargs: dict[str, Any] = {
        "agentContextId": cfg["agent_context_id"],
        "messages": [{"role": "USER", "content": message}],
    }
    if session_id:
        kwargs["sessionId"] = session_id

    preview = (message[:80] + "…") if len(message) > 80 else message
    logger.info(
        "agentic_retrieve start agentContextId=%s session=%s message=%r",
        cfg.get("agent_context_id"),
        bool(session_id),
        preview,
    )
    t0 = time.monotonic()
    try:
        resp = client.agentic_retrieve(**kwargs)
    except Exception:
        logger.exception(
            "agentic_retrieve API failed after %.1fs message=%r",
            time.monotonic() - t0,
            preview,
        )
        raise

    citations = _jsonable(resp.get("citations") or [])
    retrieved = _slim_retrieved_context(_jsonable(resp.get("retrievedContext") or []))
    answer = resp.get("answer") or ""
    # citations / retrievedContext first so Agent UI stream truncation still shows them.
    out = {
        "ok": True,
        "citationCount": len(citations),
        "retrievedCount": len(retrieved),
        "citations": citations,
        "retrievedContext": retrieved,
        "answer": answer,
    }
    payload_bytes = len(to_json(out))
    doc_ids = sorted(
        {
            str(d.get("documentId"))
            for d in retrieved
            if isinstance(d, dict) and d.get("documentId")
        }
    )
    logger.info(
        "agentic_retrieve done elapsed=%.1fs citations=%s retrieved=%s "
        "answer_chars=%s payload_bytes=%s docs=%s",
        time.monotonic() - t0,
        len(citations),
        len(retrieved),
        len(answer),
        payload_bytes,
        doc_ids[:5],
    )
    return out


def status() -> dict[str, Any]:
    cfg = load_config()
    client = context_client(cfg.get("region"))
    out: dict[str, Any] = {
        "ok": True,
        "config": {
            "agent_context_id": cfg.get("agent_context_id"),
            "agent_context_name": cfg.get("agent_context_name"),
            "region": cfg.get("region"),
            "glue_query_table": cfg.get("glue_query_table"),
            "glue_query_table_arn": cfg.get("glue_query_table_arn"),
            "knowledge_base_id": cfg.get("knowledge_base_id"),
            "glue_connection_id": cfg.get("glue_connection_id"),
            "kb_connection_id": cfg.get("kb_connection_id"),
        },
    }
    try:
        ac = client.get_agent_context(agentContextId=cfg["agent_context_id"])
        out["agentContext"] = {
            "id": ac.get("id"),
            "name": ac.get("name"),
            "status": ac.get("status"),
        }
    except Exception as e:
        out["agentContextError"] = str(e)

    for key, label in (
        ("glue_connection_id", "glue"),
        ("kb_connection_id", "kb"),
    ):
        cid = cfg.get(key)
        if not cid:
            continue
        try:
            conn = client.get_connection(connectionId=cid)
            out[label] = {
                "id": conn.get("id"),
                "name": conn.get("name"),
                "status": conn.get("status"),
                "type": (conn.get("dataSource") or {}).get("type"),
            }
        except Exception as e:
            out[f"{label}Error"] = str(e)
    return out
