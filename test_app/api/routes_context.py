"""REST endpoints wrapping AWS Context APIs for the test UI."""

from __future__ import annotations

import json
import logging
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from application.mcp_config import default_mcp_servers
from application.utils import load_config, require_installed

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["context"])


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


def _context_client(region: str):
    return boto3.client(
        "context",
        region_name=region,
        config=Config(read_timeout=180, retries={"max_attempts": 5}),
    )


def _cell_value(cell: Dict[str, Any]) -> Any:
    for key in (
        "stringValue",
        "longValue",
        "doubleValue",
        "booleanValue",
        "nullValue",
    ):
        if key in cell:
            if key == "nullValue":
                return None
            return cell[key]
    return cell


def _rows_to_table(resp: Dict[str, Any]) -> Dict[str, Any]:
    columns = [c.get("name") for c in resp.get("columnMetadata", [])]
    rows = []
    for row in resp.get("rows", []):
        values = row.get("values") or []
        rows.append([_cell_value(v) if isinstance(v, dict) else v for v in values])
    return {"columns": columns, "rows": rows}


class SearchRequest(BaseModel):
    query: str = Field(..., min_length=1)
    searchType: str = Field(default="AUTO")
    maxResults: int = Field(default=10, ge=1, le=50)


class TraverseRequest(BaseModel):
    nodeId: str = Field(..., min_length=1)
    direction: str = Field(default="BOTH")
    maxDepth: int = Field(default=1, ge=1, le=3)
    maxResults: int = Field(default=20, ge=1, le=50)


class ExecuteSqlRequest(BaseModel):
    statement: str = Field(..., min_length=1)
    tableArns: Optional[List[str]] = None
    connectionId: Optional[str] = None


class AgenticRetrieveRequest(BaseModel):
    message: str = Field(..., min_length=1)
    sessionId: Optional[str] = None


@router.get("/health")
def health() -> Dict[str, str]:
    return {"status": "ok"}


@router.get("/config")
def get_config() -> Dict[str, Any]:
    try:
        cfg = require_installed()
    except (FileNotFoundError, RuntimeError) as e:
        raise HTTPException(status_code=503, detail=str(e)) from e

    return {
        "projectName": cfg.get("projectName"),
        "region": cfg.get("region"),
        "accountId": cfg.get("accountId"),
        "deploymentStatus": cfg.get("deploymentStatus"),
        "agent_context_id": cfg.get("agent_context_id"),
        "agent_context_name": cfg.get("agent_context_name"),
        "glue_connection_id": cfg.get("glue_connection_id"),
        "glue_connection_name": cfg.get("glue_connection_name"),
        "kb_connection_id": cfg.get("kb_connection_id"),
        "kb_connection_name": cfg.get("kb_connection_name"),
        "knowledge_base_id": cfg.get("knowledge_base_id"),
        "knowledge_base_name": cfg.get("knowledge_base_name"),
        "glue_database": cfg.get("glue_database"),
        "glue_table": cfg.get("glue_table"),
        "glue_query_table": cfg.get("glue_query_table"),
        "glue_query_table_arn": cfg.get("glue_query_table_arn"),
        "glue_table_arn": cfg.get("glue_table_arn"),
        "businfo_s3_location": cfg.get("businfo_s3_location"),
        "ontologies": cfg.get("ontologies"),
        "sampleSql": (
            f'SELECT COUNT(*) AS "cnt" FROM "{cfg.get("glue_query_table_arn")}"'
        ),
        "sampleSqlRows": (
            f'SELECT "routeid", "plateno", "predicttime" '
            f'FROM "{cfg.get("glue_query_table_arn")}" LIMIT 10'
        ),
        "mcp_servers": default_mcp_servers(),
        "default_mcp_servers": default_mcp_servers(),
    }


@router.post("/context/search")
def search_context(body: SearchRequest) -> Dict[str, Any]:
    cfg = require_installed()
    client = _context_client(cfg["region"])
    try:
        resp = client.search_agent_context(
            agentContextId=cfg["agent_context_id"],
            query=body.query,
            searchType=body.searchType,
            maxResults=body.maxResults,
        )
    except ClientError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {
        "items": _jsonable(resp.get("items", [])),
        "nextToken": resp.get("nextToken"),
    }


@router.post("/context/traverse")
def traverse_context(body: TraverseRequest) -> Dict[str, Any]:
    cfg = require_installed()
    client = _context_client(cfg["region"])
    try:
        resp = client.traverse_agent_context(
            agentContextId=cfg["agent_context_id"],
            nodeId=body.nodeId,
            maxResults=body.maxResults,
            traversalStrategy={
                "direction": body.direction,
                "maxDepth": body.maxDepth,
            },
        )
    except ClientError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {
        "items": _jsonable(resp.get("items", [])),
        "nextToken": resp.get("nextToken"),
    }


@router.post("/context/execute-sql")
def execute_sql(body: ExecuteSqlRequest) -> Dict[str, Any]:
    cfg = require_installed()
    client = _context_client(cfg["region"])
    connection_id = body.connectionId or cfg["glue_connection_id"]
    table_arns = body.tableArns or [cfg["glue_query_table_arn"]]
    try:
        resp = client.execute_sql(
            agentContextId=cfg["agent_context_id"],
            connectionId=connection_id,
            query={
                "sql": {
                    "statement": body.statement,
                    "tables": [{"glueTableArn": arn} for arn in table_arns],
                }
            },
        )
    except ClientError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    table = _rows_to_table(resp)
    return {
        **table,
        "raw": _jsonable(resp),
    }


@router.post("/context/agentic-retrieve")
def agentic_retrieve(body: AgenticRetrieveRequest) -> Dict[str, Any]:
    cfg = require_installed()
    client = _context_client(cfg["region"])
    kwargs: Dict[str, Any] = {
        "agentContextId": cfg["agent_context_id"],
        "messages": [{"role": "USER", "content": body.message}],
    }
    if body.sessionId:
        kwargs["sessionId"] = body.sessionId

    try:
        resp = client.agentic_retrieve(**kwargs)
    except ClientError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    retrieved = _jsonable(resp.get("retrievedContext") or [])
    # Normalize content text for UI
    for item in retrieved:
        content = item.get("content") or {}
        if isinstance(content, dict) and "text" in content:
            item["text"] = content.get("text")
        elif isinstance(content, str):
            item["text"] = content

    return {
        "answer": resp.get("answer") or "",
        "citations": _jsonable(resp.get("citations") or []),
        "retrievedContext": retrieved,
        "authorizationRequired": _jsonable(resp.get("authorizationRequired")),
        "raw": _jsonable(resp),
    }


@router.get("/context/status")
def context_status() -> Dict[str, Any]:
    """Live status of Agent Context + connections."""
    try:
        cfg = load_config(force=True)
    except FileNotFoundError as e:
        raise HTTPException(status_code=503, detail=str(e)) from e

    if not cfg.get("agent_context_id"):
        return {"installed": False, "config": cfg}

    client = _context_client(cfg.get("region", "us-west-2"))
    out: Dict[str, Any] = {"installed": True}

    try:
        ac = client.get_agent_context(agentContextId=cfg["agent_context_id"])
        out["agentContext"] = {
            "id": ac.get("id"),
            "name": ac.get("name"),
            "status": ac.get("status"),
            "connectionMappings": _jsonable(ac.get("connectionMappings") or []),
        }
    except ClientError as e:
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
        except ClientError as e:
            out[f"{label}Error"] = str(e)

    return out
