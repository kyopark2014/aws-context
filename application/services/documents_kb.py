"""Per-user Documents Knowledge Base data source under aws-context-managed-kb.

Creates ``{project}-{user}-s3`` (e.g. ``aws-context-ksdyb-s3``) when missing,
scoped to S3 prefix ``{user}/documents/markdown/``, then starts ingestion sync.
"""

from __future__ import annotations

import json
import logging
import os
import time
import traceback
from typing import Any

import boto3

from application import utils
from application.services.managed_kb import (
    MANAGED_KB_NAME,
    ensure_managed_knowledge_base,
)

logger = logging.getLogger("documents_kb")

_DEFAULT_CONTEXT_PROJECT = "aws-context"
_MARKDOWN_SUBDIR = "markdown"


def context_project_name() -> str:
    """Project name for Documents DS naming (``aws-context-{user}-s3``)."""
    explicit = (utils.config.get("documents_project_name") or "").strip()
    if explicit:
        return explicit
    # Prefer root aws-context/config.json over application/config.json (rag-managed-kb).
    root_cfg_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        "config.json",
    )
    try:
        with open(root_cfg_path, "r", encoding="utf-8") as f:
            root = json.load(f)
        name = (root.get("projectName") or "").strip()
        if name and name != "rag-managed-kb":
            return name
    except (OSError, json.JSONDecodeError, TypeError):
        pass
    return _DEFAULT_CONTEXT_PROJECT


def documents_markdown_prefix(user_id: str | None) -> str:
    segment = utils.sanitize_user_path_segment(user_id) or "default"
    return f"{segment}/documents/{_MARKDOWN_SUBDIR}/"


def documents_data_source_name(user_id: str | None) -> str:
    segment = utils.sanitize_user_path_segment(user_id) or "default"
    raw = f"{context_project_name()}-{segment}-s3"
    return utils.sanitize_data_source_name(raw)


def _persist_kb_ids(kb: dict[str, Any]) -> None:
    """Write Managed KB ids into application config + module globals."""
    kb_id = kb.get("knowledge_base_id") or ""
    if not kb_id:
        return
    utils.config["knowledge_base_id"] = kb_id
    utils.config["knowledge_base_name"] = kb.get(
        "knowledge_base_name", MANAGED_KB_NAME
    )
    if kb.get("knowledge_base_arn"):
        utils.config["knowledge_base_arn"] = kb["knowledge_base_arn"]
    if kb.get("data_source_id"):
        utils.config["data_source_id"] = kb["data_source_id"]
    if kb.get("s3_bucket"):
        utils.config["s3_bucket"] = kb["s3_bucket"]
    if kb.get("s3_docs_prefix"):
        utils.config["s3_docs_prefix"] = kb["s3_docs_prefix"]
        utils.config["s3_uri"] = f"s3://{kb['s3_bucket']}/{kb['s3_docs_prefix']}"
    utils.config["projectName"] = utils.config.get("projectName") or "aws-context"
    try:
        with open(utils.config_path, "w", encoding="utf-8") as f:
            json.dump(utils.config, f, indent=2)
    except OSError:
        logger.warning("Failed to persist knowledge_base_id to config", exc_info=True)
    utils.knowledge_base_id = kb_id
    if kb.get("data_source_id"):
        utils.data_source_id = kb["data_source_id"]


def resolve_documents_knowledge_base_id() -> str | None:
    """Ensure ``aws-context-managed-kb`` exists and return its id."""
    bucket = utils.ensure_s3_bucket()
    account_id = str(utils.accountId or utils.config.get("accountId") or "").strip()
    if not account_id:
        account_id = boto3.client("sts").get_caller_identity()["Account"]
    region = utils.bedrock_region or utils.region or "us-west-2"
    docs_prefix = (
        utils.config.get("s3_docs_prefix")
        or f"docs/{utils.config.get('projectName') or 'aws-context'}/"
    )
    try:
        kb = ensure_managed_knowledge_base(
            region=region,
            account_id=account_id,
            bucket=bucket,
            docs_prefix=docs_prefix,
            ensure_default_ds=True,
        )
        _persist_kb_ids(kb)
        return kb["knowledge_base_id"]
    except Exception:
        logger.error(
            "Failed to ensure %s: %s", MANAGED_KB_NAME, traceback.format_exc()
        )
        kb_id = (
            utils.knowledge_base_id or utils.config.get("knowledge_base_id") or ""
        ).strip()
        return kb_id or None


def _bedrock_agent():
    return boto3.client(
        service_name="bedrock-agent",
        region_name=utils.bedrock_region or utils.region,
    )


def _parse_connector_params(connector: dict[str, Any]) -> dict[str, Any]:
    params = connector.get("connectorParameters") or {}
    if isinstance(params, str):
        try:
            params = json.loads(params)
        except json.JSONDecodeError:
            params = {}
    return params if isinstance(params, dict) else {}


def _managed_ds_configuration(
    *,
    bucket: str,
    account_id: str,
    prefixes: list[str],
) -> dict[str, Any]:
    return {
        "type": "MANAGED_KNOWLEDGE_BASE_CONNECTOR",
        "managedKnowledgeBaseConnectorConfiguration": {
            "mediaExtractionConfiguration": {
                "imageExtractionConfiguration": {
                    "imageExtractionStatus": "ENABLED"
                },
                "audioExtractionConfiguration": {
                    "audioExtractionStatus": "ENABLED"
                },
                "videoExtractionConfiguration": {
                    "videoExtractionStatus": "ENABLED"
                },
            },
            "deletionProtectionConfiguration": {
                "deletionProtectionStatus": "DISABLED",
            },
            "connectorParameters": {
                "type": "S3",
                "version": "1",
                "connectionConfiguration": {
                    "bucketName": bucket,
                    "bucketOwnerAccountId": account_id,
                },
                # Prefixes only — inclusionPatterns on .md can yield scanned=0.
                "filterConfiguration": {
                    "inclusionPrefixes": prefixes,
                },
            },
        },
    }


def _wait_data_source_available(
    client,
    knowledge_base_id: str,
    data_source_id: str,
    *,
    timeout_sec: int = 300,
) -> None:
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        details = client.get_data_source(
            knowledgeBaseId=knowledge_base_id,
            dataSourceId=data_source_id,
        )
        status = (details.get("dataSource") or {}).get("status") or ""
        if status in ("AVAILABLE", "ACTIVE"):
            return
        if status in ("FAILED", "DELETE_UNSUCCESSFUL"):
            raise RuntimeError(
                f"Data source {data_source_id} entered status: {status}"
            )
        time.sleep(5)
    raise TimeoutError(f"Timed out waiting for data source {data_source_id}")


def ensure_documents_data_source(user_id: str) -> dict[str, Any]:
    """Ensure ``{project}-{user}-s3`` exists for ``{user}/documents/markdown/``.

    Returns ``{knowledge_base_id, data_source_id, data_source_name, prefix}``.
    """
    kb_id = resolve_documents_knowledge_base_id()
    if not kb_id:
        raise RuntimeError(
            f"Knowledge Base id not configured ({MANAGED_KB_NAME})"
        )
    bucket = utils.ensure_s3_bucket()
    if not bucket:
        raise RuntimeError("s3_bucket is not configured")
    account_id = str(utils.accountId or utils.config.get("accountId") or "").strip()
    if not account_id:
        account_id = boto3.client("sts").get_caller_identity()["Account"]

    prefix = documents_markdown_prefix(user_id)
    ds_name = documents_data_source_name(user_id)
    client = _bedrock_agent()

    kb_details = client.get_knowledge_base(knowledgeBaseId=kb_id)["knowledgeBase"]
    kb_status = (kb_details.get("status") or "").upper()
    if kb_status not in {"ACTIVE", "AVAILABLE"}:
        raise RuntimeError(
            f"Knowledge Base {kb_id} is {kb_status}; cannot manage Documents data source"
        )

    listed = client.list_data_sources(knowledgeBaseId=kb_id, maxResults=100)
    for summary in listed.get("dataSourceSummaries") or []:
        if summary.get("name") != ds_name:
            continue
        ds_id = summary["dataSourceId"]
        details = client.get_data_source(
            knowledgeBaseId=kb_id, dataSourceId=ds_id
        )["dataSource"]
        connector = (
            details.get("dataSourceConfiguration", {})
            .get("managedKnowledgeBaseConnectorConfiguration", {})
        )
        params = _parse_connector_params(connector)
        connection = params.get("connectionConfiguration") or {}
        filters = params.get("filterConfiguration") or {}
        prefixes = list(filters.get("inclusionPrefixes") or [])
        bucket_ok = connection.get("bucketName") == bucket
        prefix_ok = prefix in prefixes
        has_patterns = bool(filters.get("inclusionPatterns"))
        if bucket_ok and prefix_ok and not has_patterns:
            logger.info(
                "Reusing Documents data source %s (%s) prefix=%s",
                ds_name,
                ds_id,
                prefix,
            )
            return {
                "knowledge_base_id": kb_id,
                "data_source_id": ds_id,
                "data_source_name": ds_name,
                "prefix": prefix,
                "created": False,
            }

        logger.warning(
            "Documents data source %s mismatch (bucket/prefix/patterns); recreating",
            ds_id,
        )
        client.delete_data_source(knowledgeBaseId=kb_id, dataSourceId=ds_id)
        for _ in range(60):
            ids = [
                x["dataSourceId"]
                for x in client.list_data_sources(
                    knowledgeBaseId=kb_id, maxResults=100
                ).get("dataSourceSummaries", [])
            ]
            if ds_id not in ids:
                break
            time.sleep(5)
        break

    logger.info(
        "Creating Documents data source %s (Smart Parsing, prefix=%s)",
        ds_name,
        prefix,
    )
    response = client.create_data_source(
        knowledgeBaseId=kb_id,
        name=ds_name,
        description=(
            f"Documents markdown for {utils.sanitize_user_path_segment(user_id)} "
            f"(prefix={prefix})"
        ),
        dataDeletionPolicy="RETAIN",
        dataSourceConfiguration=_managed_ds_configuration(
            bucket=bucket,
            account_id=account_id,
            prefixes=[prefix],
        ),
        vectorIngestionConfiguration={
            "parsingConfiguration": {"parsingStrategy": "SMART_PARSING"},
        },
    )
    ds_id = response["dataSource"]["dataSourceId"]
    _wait_data_source_available(client, kb_id, ds_id)
    logger.info("Documents data source created: %s → %s", ds_name, ds_id)
    return {
        "knowledge_base_id": kb_id,
        "data_source_id": ds_id,
        "data_source_name": ds_name,
        "prefix": prefix,
        "created": True,
    }


def sync_documents_data_source(user_id: str) -> dict[str, Any] | None:
    """Ensure user DS exists and start a Knowledge Base ingestion job."""
    try:
        info = ensure_documents_data_source(user_id)
    except Exception:
        logger.error(
            "Failed to ensure Documents data source for %s: %s",
            user_id,
            traceback.format_exc(),
        )
        return None

    kb_id = info["knowledge_base_id"]
    ds_id = info["data_source_id"]
    try:
        client = _bedrock_agent()
        # Skip starting a duplicate job if one is already running.
        try:
            for status in ("STARTING", "IN_PROGRESS"):
                jobs = client.list_ingestion_jobs(
                    knowledgeBaseId=kb_id,
                    dataSourceId=ds_id,
                    maxResults=1,
                    filters=[
                        {
                            "attribute": "STATUS",
                            "operator": "EQ",
                            "values": [status],
                        }
                    ],
                    sortBy={
                        "attribute": "STARTED_AT",
                        "order": "DESCENDING",
                    },
                )
                active = jobs.get("ingestionJobSummaries") or []
                if not active:
                    continue
                job = active[0]
                logger.info(
                    "Documents KB sync already running: %s status=%s",
                    job.get("ingestionJobId"),
                    job.get("status"),
                )
                return {
                    **info,
                    "ingestion_job_id": job.get("ingestionJobId"),
                    "status": job.get("status"),
                    "skipped_active": True,
                }
        except Exception:
            logger.debug(
                "list_ingestion_jobs filter failed; starting new job",
                exc_info=True,
            )

        response = client.start_ingestion_job(
            knowledgeBaseId=kb_id,
            dataSourceId=ds_id,
        )
        job = response.get("ingestionJob") or {}
        logger.info(
            "Documents KB sync started: ds=%s job=%s status=%s",
            ds_id,
            job.get("ingestionJobId"),
            job.get("status"),
        )
        return {
            **info,
            "ingestion_job_id": job.get("ingestionJobId"),
            "status": job.get("status"),
            "skipped_active": False,
        }
    except Exception:
        logger.error(
            "Failed to sync Documents data source %s: %s",
            ds_id,
            traceback.format_exc(),
        )
        return None
