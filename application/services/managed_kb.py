"""Ensure Bedrock Managed Knowledge Base ``aws-context-managed-kb``.

Owns the dedicated KB for aws-context Documents + Context AgenticRetrieve
(no longer reuses ``rag-managed-kb``).
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any

import boto3
from botocore.exceptions import ClientError

logger = logging.getLogger("managed_kb")

MANAGED_KB_NAME = "aws-context-managed-kb"
DEFAULT_DOCS_PREFIX = "docs/aws-context/"


def _role_name(region: str) -> str:
    return f"role-knowledge-base-for-{MANAGED_KB_NAME}-{region}"


def _create_or_update_role(
    iam,
    role_name: str,
    assume_role_policy: dict[str, Any],
    description: str,
) -> str:
    try:
        resp = iam.create_role(
            RoleName=role_name,
            AssumeRolePolicyDocument=json.dumps(assume_role_policy),
            Description=description,
        )
        logger.info("Created IAM role: %s", role_name)
        return resp["Role"]["Arn"]
    except ClientError as e:
        if e.response["Error"]["Code"] != "EntityAlreadyExists":
            raise
        iam.update_assume_role_policy(
            RoleName=role_name,
            PolicyDocument=json.dumps(assume_role_policy),
        )
        arn = iam.get_role(RoleName=role_name)["Role"]["Arn"]
        logger.info("Reusing IAM role: %s", role_name)
        return arn


def _ob_note_bucket(account_id: str, region: str) -> str:
    return f"storage-for-ob-note-{account_id}-{region}"


def ensure_managed_kb_role(
    *,
    region: str,
    account_id: str,
    bucket: str,
    extra_buckets: list[str] | None = None,
) -> str:
    """IAM role for Managed KB (S3 read + Bedrock invoke).

    Grants ListBucket/GetObject on ``bucket`` plus any ``extra_buckets``
    (e.g. ob-note vault ``storage-for-ob-note-…`` used by Context data sources).
    """
    iam = boto3.client("iam", region_name=region)
    role_name = _role_name(region)
    trust = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"Service": "bedrock.amazonaws.com"},
                "Action": "sts:AssumeRole",
                "Condition": {
                    "StringEquals": {"aws:SourceAccount": account_id},
                    "ArnLike": {
                        "aws:SourceArn": (
                            f"arn:aws:bedrock:{region}:{account_id}:knowledge-base/*"
                        )
                    },
                },
            }
        ],
    }
    role_arn = _create_or_update_role(
        iam,
        role_name,
        trust,
        f"Managed Knowledge Base role for {MANAGED_KB_NAME}",
    )
    iam.put_role_policy(
        RoleName=role_name,
        PolicyName=f"bedrock-invoke-for-{MANAGED_KB_NAME}",
        PolicyDocument=json.dumps(
            {
                "Version": "2012-10-17",
                "Statement": [
                    {
                        "Sid": "BedrockInvoke",
                        "Effect": "Allow",
                        "Action": [
                            "bedrock:InvokeModel",
                            "bedrock:InvokeModelWithResponseStream",
                            "bedrock:GetInferenceProfile",
                            "bedrock:GetFoundationModel",
                            "bedrock:Rerank",
                        ],
                        "Resource": "*",
                    }
                ],
            }
        ),
    )
    buckets = [bucket]
    for b in extra_buckets or []:
        b = (b or "").strip()
        if b and b not in buckets:
            buckets.append(b)
    # Default: allow reading ob-note vault when data sources point there.
    ob_bucket = _ob_note_bucket(account_id, region)
    if ob_bucket not in buckets:
        buckets.append(ob_bucket)
    iam.put_role_policy(
        RoleName=role_name,
        PolicyName=f"kb-s3-for-{MANAGED_KB_NAME}",
        PolicyDocument=json.dumps(
            {
                "Version": "2012-10-17",
                "Statement": [
                    {
                        "Sid": "S3ListBucket",
                        "Effect": "Allow",
                        "Action": ["s3:ListBucket", "s3:GetBucketLocation"],
                        "Resource": [f"arn:aws:s3:::{b}" for b in buckets],
                    },
                    {
                        "Sid": "S3GetObjects",
                        "Effect": "Allow",
                        "Action": ["s3:GetObject", "s3:GetObjectVersion"],
                        "Resource": [f"arn:aws:s3:::{b}/*" for b in buckets],
                    },
                ],
            }
        ),
    )
    logger.info(
        "KB role %s S3 buckets: %s", role_name, ", ".join(buckets)
    )
    logger.info("Waiting for IAM role propagation...")
    time.sleep(10)
    return role_arn


def find_kb_by_name(client, name: str) -> dict[str, Any] | None:
    token = None
    while True:
        kwargs: dict[str, Any] = {"maxResults": 100}
        if token:
            kwargs["nextToken"] = token
        resp = client.list_knowledge_bases(**kwargs)
        for item in resp.get("knowledgeBaseSummaries", []):
            if item.get("name") == name:
                return item
        token = resp.get("nextToken")
        if not token:
            return None


def wait_kb_active(client, kb_id: str, timeout: int = 600) -> dict[str, Any]:
    deadline = time.time() + timeout
    while time.time() < deadline:
        kb = client.get_knowledge_base(knowledgeBaseId=kb_id)["knowledgeBase"]
        status = kb.get("status")
        if status == "ACTIVE":
            logger.info("Knowledge Base ACTIVE: %s", kb_id)
            return kb
        if status == "FAILED":
            raise RuntimeError(f"Knowledge Base {kb_id} FAILED")
        if status == "DELETING":
            raise RuntimeError(f"Knowledge Base {kb_id} is DELETING")
        logger.info("KB status=%s (waiting…)", status)
        time.sleep(10)
    raise TimeoutError(f"KB {kb_id} not ACTIVE within {timeout}s")


def wait_data_source_available(
    client, kb_id: str, ds_id: str, timeout: int = 600
) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        status = client.get_data_source(
            knowledgeBaseId=kb_id, dataSourceId=ds_id
        )["dataSource"]["status"]
        if status in ("AVAILABLE", "ACTIVE"):
            logger.info("Data source %s: %s", status, ds_id)
            return
        if status in ("FAILED", "DELETE_UNSUCCESSFUL"):
            raise RuntimeError(f"Data source {ds_id} status={status}")
        time.sleep(10)
    raise TimeoutError(f"Data source {ds_id} not available within {timeout}s")


def _managed_s3_ds_configuration(
    *,
    bucket: str,
    account_id: str,
    prefix: str,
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
                "filterConfiguration": {
                    "inclusionPrefixes": [prefix],
                },
            },
        },
    }


def ensure_default_docs_data_source(
    client,
    *,
    knowledge_base_id: str,
    bucket: str,
    account_id: str,
    docs_prefix: str = DEFAULT_DOCS_PREFIX,
) -> str:
    """Create/reuse project-level S3 DS under ``docs/aws-context/``."""
    if not docs_prefix.endswith("/"):
        docs_prefix = docs_prefix + "/"
    ds_name = f"{MANAGED_KB_NAME}-s3"

    listed = client.list_data_sources(
        knowledgeBaseId=knowledge_base_id, maxResults=100
    )
    for summary in listed.get("dataSourceSummaries") or []:
        if summary.get("name") != ds_name:
            continue
        ds_id = summary["dataSourceId"]
        details = client.get_data_source(
            knowledgeBaseId=knowledge_base_id, dataSourceId=ds_id
        )["dataSource"]
        connector = (
            details.get("dataSourceConfiguration", {})
            .get("managedKnowledgeBaseConnectorConfiguration", {})
        )
        params = connector.get("connectorParameters") or {}
        if isinstance(params, str):
            try:
                params = json.loads(params)
            except json.JSONDecodeError:
                params = {}
        connection = params.get("connectionConfiguration") or {}
        filters = params.get("filterConfiguration") or {}
        prefixes = list(filters.get("inclusionPrefixes") or [])
        if connection.get("bucketName") == bucket and docs_prefix in prefixes:
            logger.info("Reusing default docs data source %s (%s)", ds_name, ds_id)
            return ds_id

        logger.warning("Default docs DS mismatch; recreating %s", ds_id)
        client.delete_data_source(
            knowledgeBaseId=knowledge_base_id, dataSourceId=ds_id
        )
        for _ in range(60):
            ids = [
                x["dataSourceId"]
                for x in client.list_data_sources(
                    knowledgeBaseId=knowledge_base_id, maxResults=100
                ).get("dataSourceSummaries", [])
            ]
            if ds_id not in ids:
                break
            time.sleep(5)
        break

    logger.info(
        "Creating default docs data source %s (prefix=%s)", ds_name, docs_prefix
    )
    response = client.create_data_source(
        knowledgeBaseId=knowledge_base_id,
        name=ds_name,
        description=f"Default docs for {MANAGED_KB_NAME} ({docs_prefix})",
        dataDeletionPolicy="RETAIN",
        dataSourceConfiguration=_managed_s3_ds_configuration(
            bucket=bucket,
            account_id=account_id,
            prefix=docs_prefix,
        ),
        vectorIngestionConfiguration={
            "parsingConfiguration": {"parsingStrategy": "SMART_PARSING"},
        },
    )
    ds_id = response["dataSource"]["dataSourceId"]
    wait_data_source_available(client, knowledge_base_id, ds_id)
    return ds_id


def ensure_managed_knowledge_base(
    *,
    region: str,
    account_id: str,
    bucket: str,
    docs_prefix: str = DEFAULT_DOCS_PREFIX,
    ensure_default_ds: bool = True,
) -> dict[str, str]:
    """Create or reuse Managed KB ``aws-context-managed-kb``.

    Returns ``knowledge_base_id``, ``knowledge_base_arn``, ``knowledge_base_name``,
    and optional ``data_source_id`` for the default docs prefix DS.
    """
    client = boto3.client("bedrock-agent", region_name=region)
    # Always refresh role policies (docs bucket + ob-note vault) so Context
    # data sources pointing at storage-for-ob-note-… can validate.
    role_arn = ensure_managed_kb_role(
        region=region, account_id=account_id, bucket=bucket
    )
    existing = find_kb_by_name(client, MANAGED_KB_NAME)

    if existing:
        kb_id = existing["knowledgeBaseId"]
        details = client.get_knowledge_base(knowledgeBaseId=kb_id)["knowledgeBase"]
        status = (details.get("status") or "").upper()
        if status == "DELETING":
            raise RuntimeError(
                f"{MANAGED_KB_NAME} ({kb_id}) is DELETING; retry after it finishes"
            )
        kb_type = (
            details.get("knowledgeBaseConfiguration", {}).get("type") or ""
        ).upper()
        if kb_type != "MANAGED":
            raise RuntimeError(
                f"{MANAGED_KB_NAME} exists as type={kb_type}; delete it before recreating"
            )
        details = wait_kb_active(client, kb_id)
        result = {
            "knowledge_base_id": kb_id,
            "knowledge_base_arn": details["knowledgeBaseArn"],
            "knowledge_base_name": MANAGED_KB_NAME,
            "data_source_id": "",
            "s3_bucket": bucket,
            "s3_docs_prefix": docs_prefix if docs_prefix.endswith("/") else docs_prefix + "/",
            "role_arn": role_arn,
        }
        if ensure_default_ds:
            result["data_source_id"] = ensure_default_docs_data_source(
                client,
                knowledge_base_id=kb_id,
                bucket=bucket,
                account_id=account_id,
                docs_prefix=docs_prefix,
            )
        return result

    logger.info("Creating Managed Knowledge Base: %s", MANAGED_KB_NAME)
    response = client.create_knowledge_base(
        name=MANAGED_KB_NAME,
        description=(
            "Fully managed Knowledge Base for aws-context Documents "
            "and Agent Context AgenticRetrieve"
        ),
        roleArn=role_arn,
        tags={
            "project": "aws-context",
            "kb-type": "managed",
            "name": MANAGED_KB_NAME,
        },
        knowledgeBaseConfiguration={
            "type": "MANAGED",
            "managedKnowledgeBaseConfiguration": {
                "embeddingModelType": "MANAGED",
            },
        },
    )
    kb = response["knowledgeBase"]
    kb_id = kb["knowledgeBaseId"]
    kb_arn = kb["knowledgeBaseArn"]
    logger.info("Created Managed KB: %s", kb_id)
    details = wait_kb_active(client, kb_id)

    result = {
        "knowledge_base_id": kb_id,
        "knowledge_base_arn": details.get("knowledgeBaseArn") or kb_arn,
        "knowledge_base_name": MANAGED_KB_NAME,
        "data_source_id": "",
        "s3_bucket": bucket,
        "s3_docs_prefix": docs_prefix if docs_prefix.endswith("/") else docs_prefix + "/",
    }
    if ensure_default_ds:
        result["data_source_id"] = ensure_default_docs_data_source(
            client,
            knowledge_base_id=kb_id,
            bucket=bucket,
            account_id=account_id,
            docs_prefix=docs_prefix,
        )
    return result
