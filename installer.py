#!/usr/bin/env python3
"""
AWS Context installer.

Creates:
  1) Glue Data Catalog connection scoped to analytics-for-bus-schedule `businfo`
  2) Bedrock Managed Knowledge Base ``aws-context-managed-kb`` (+ Context connection)
  3) Agent Context that maps both connections
  4) IAM ingestion / data-access roles
  5) aws-context MCP AgentCore Runtime via ``MCP/aws-context/installer.py``

Creates the Managed KB if missing. Glue ``businfo`` must already exist.
"""

from __future__ import annotations

import argparse
import json
import logging
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
project_name = "aws-context"
region = "us-west-2"

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"
APP_CONFIG_PATH = ROOT / "application" / "config.json"
BUS_CONFIG_PATH = ROOT.parent / "analytics-for-bus-schedule" / "config.json"
MANAGED_KB_NAME = "aws-context-managed-kb"
DEFAULT_DOCS_PREFIX = "docs/aws-context/"

GLUE_DATABASE = "businfo"
GLUE_TABLE = "businfo"
# Context ExecuteSql rejects JSON tables with non-Hive partition paths
# (YYYY/MM/DD/HH). Materialize a flat Parquet table for reliable querying.
GLUE_QUERY_TABLE = "businfo_parquet"
# Staging table/prefix used to refresh the snapshot without DROP-ing the live table.
GLUE_QUERY_REFRESH_TABLE = "businfo_parquet_refresh"
AGENT_CONTEXT_NAME = "aws-context"
GLUE_CONNECTION_NAME = "aws-context-glue-businfo"
KB_CONNECTION_NAME = "aws-context-managed-kb"

DATA_ONTOLOGY_ARN = f"arn:aws:context:{region}::ontology/data"
ENTERPRISE_ONTOLOGY_ARN = f"arn:aws:context:{region}::ontology/enterprise"
BUSINESS_PROCESS_ONTOLOGY_ARN = f"arn:aws:context:{region}::ontology/business-process"


def setup_logging(level: int = logging.INFO) -> logging.Logger:
    logging.basicConfig(
        level=level,
        format="%(asctime)s - %(levelname)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[logging.StreamHandler()],
    )
    return logging.getLogger(__name__)


logger = setup_logging()

sts = boto3.client("sts", region_name=region)
account_id = sts.get_caller_identity()["Account"]

iam = boto3.client("iam", region_name=region)
glue = boto3.client("glue", region_name=region)
athena = boto3.client("athena", region_name=region)
bedrock_agent = boto3.client("bedrock-agent", region_name=region)
context = boto3.client(
    "context",
    region_name=region,
    config=Config(read_timeout=180, retries={"max_attempts": 10}),
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def load_json(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def save_config(data: Dict[str, Any]) -> None:
    with CONFIG_PATH.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    logger.info(f"Saved config → {CONFIG_PATH}")


def _docs_bucket_name() -> str:
    return f"storage-for-aws-context-{account_id}-{region}"


def ensure_docs_s3_bucket() -> str:
    """Ensure dedicated aws-context S3 bucket exists."""
    import botocore

    bucket = _docs_bucket_name()
    s3 = boto3.client("s3", region_name=region)
    try:
        s3.head_bucket(Bucket=bucket)
        logger.info(f"  Using S3 bucket: {bucket}")
        return bucket
    except botocore.exceptions.ClientError:
        pass
    logger.info(f"  Creating S3 bucket: {bucket}")
    if region == "us-east-1":
        s3.create_bucket(Bucket=bucket)
    else:
        s3.create_bucket(
            Bucket=bucket,
            CreateBucketConfiguration={"LocationConstraint": region},
        )
    s3.put_public_access_block(
        Bucket=bucket,
        PublicAccessBlockConfiguration={
            "BlockPublicAcls": True,
            "IgnorePublicAcls": True,
            "BlockPublicPolicy": True,
            "RestrictPublicBuckets": True,
        },
    )
    return bucket


def resolve_knowledge_base() -> Dict[str, str]:
    """Create or reuse Managed KB ``aws-context-managed-kb``."""
    # Import locally so installer stays runnable without package install.
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from application.services.managed_kb import ensure_managed_knowledge_base

    bucket = ensure_docs_s3_bucket()
    kb = ensure_managed_knowledge_base(
        region=region,
        account_id=account_id,
        bucket=bucket,
        docs_prefix=DEFAULT_DOCS_PREFIX,
        ensure_default_ds=True,
    )
    # Keep application/config.json in sync for the Agent UI.
    app_cfg = load_json(APP_CONFIG_PATH)
    app_cfg.update(
        {
            "region": region,
            "projectName": project_name,
            "accountId": account_id,
            "s3_bucket": bucket,
            "s3_docs_prefix": kb.get("s3_docs_prefix") or DEFAULT_DOCS_PREFIX,
            "s3_uri": (
                f"s3://{bucket}/"
                f"{(kb.get('s3_docs_prefix') or DEFAULT_DOCS_PREFIX).lstrip('/')}"
            ),
            "knowledge_base_id": kb["knowledge_base_id"],
            "knowledge_base_arn": kb["knowledge_base_arn"],
            "knowledge_base_name": kb["knowledge_base_name"],
            "data_source_id": kb.get("data_source_id") or None,
        }
    )
    with APP_CONFIG_PATH.open("w", encoding="utf-8") as f:
        json.dump(app_cfg, f, indent=2)
        f.write("\n")
    logger.info(
        f"  ✓ Managed KB: {kb['knowledge_base_name']} ({kb['knowledge_base_id']})"
    )
    return kb


def resolve_businfo() -> Dict[str, str]:
    """Validate Glue businfo database/table and resolve S3 location."""
    bus_cfg = load_json(BUS_CONFIG_PATH)
    try:
        glue.get_database(Name=GLUE_DATABASE)
    except ClientError as e:
        raise RuntimeError(
            f"Glue database '{GLUE_DATABASE}' not found. "
            "Install analytics-for-bus-schedule first."
        ) from e

    table = glue.get_table(DatabaseName=GLUE_DATABASE, Name=GLUE_TABLE)["Table"]
    location = (table.get("StorageDescriptor") or {}).get("Location", "")
    bucket = bus_cfg.get("bucketName") or f"businfo-{account_id}-{region}"
    if location.startswith("s3://"):
        bucket = location[5:].split("/", 1)[0]

    return {
        "glue_database": GLUE_DATABASE,
        "glue_table": GLUE_TABLE,
        "glue_table_arn": (
            f"arn:aws:glue:{region}:{account_id}:table/{GLUE_DATABASE}/{GLUE_TABLE}"
        ),
        "glue_query_table": GLUE_QUERY_TABLE,
        "glue_query_table_arn": (
            f"arn:aws:glue:{region}:{account_id}:table/{GLUE_DATABASE}/{GLUE_QUERY_TABLE}"
        ),
        "s3_bucket": bucket,
        "s3_location": location or f"s3://{bucket}/businfo/",
        "catalog_arn": f"arn:aws:glue:{region}:{account_id}:catalog",
    }


def _run_athena(sql: str, database: str, output_location: str, timeout: int = 180) -> str:
    qe = athena.start_query_execution(
        QueryString=sql,
        QueryExecutionContext={"Database": database},
        ResultConfiguration={"OutputLocation": output_location},
    )["QueryExecutionId"]
    deadline = time.time() + timeout
    while time.time() < deadline:
        status = athena.get_query_execution(QueryExecutionId=qe)["QueryExecution"][
            "Status"
        ]
        state = status["State"]
        if state == "SUCCEEDED":
            return qe
        if state in ("FAILED", "CANCELLED"):
            raise RuntimeError(
                f"Athena {state}: {status.get('StateChangeReason', status)}"
            )
        time.sleep(1)
    raise TimeoutError(f"Athena query {qe} timed out")


def _normalize_s3_location(location: str) -> str:
    location = (location or "").strip()
    if location and not location.endswith("/"):
        location += "/"
    return location


def _glue_table_exists(name: str) -> bool:
    try:
        glue.get_table(DatabaseName=GLUE_DATABASE, Name=name)
        return True
    except ClientError as e:
        if e.response["Error"]["Code"] == "EntityNotFoundException":
            return False
        raise


def _wait_for_glue_table(name: str, timeout: int = 60) -> Dict[str, Any]:
    deadline = time.time() + timeout
    last_err: Optional[Exception] = None
    while time.time() < deadline:
        try:
            return glue.get_table(DatabaseName=GLUE_DATABASE, Name=name)["Table"]
        except ClientError as e:
            if e.response["Error"]["Code"] != "EntityNotFoundException":
                raise
            last_err = e
            time.sleep(1)
    raise TimeoutError(
        f"Glue table {GLUE_DATABASE}.{name} not visible within {timeout}s"
    ) from last_err


def _clear_s3_prefix(bucket: str, prefix: str) -> None:
    s3 = boto3.client("s3", region_name=region)
    paginator = s3.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
        objs = [{"Key": o["Key"]} for o in page.get("Contents", [])]
        if objs:
            s3.delete_objects(Bucket=bucket, Delete={"Objects": objs})


def _delete_glue_table_metadata(name: str) -> None:
    """Remove Glue metadata only so CTAS snapshot files stay intact."""
    try:
        glue.delete_table(DatabaseName=GLUE_DATABASE, Name=name)
    except ClientError as e:
        if e.response["Error"]["Code"] != "EntityNotFoundException":
            raise


def _ctas_parquet_table(table: str, location: str, athena_out: str) -> None:
    _run_athena(
        f"""
        CREATE TABLE {table}
        WITH (
          format = 'PARQUET',
          external_location = '{location}'
        ) AS
        SELECT timestamp, routeid, remainseatcnt, plateno, predicttime,
               partition_0, partition_1, partition_2, partition_3
        FROM {GLUE_TABLE}
        """.strip(),
        GLUE_DATABASE,
        athena_out,
    )
    _wait_for_glue_table(table)


def ensure_businfo_parquet_table(bus: Dict[str, str]) -> Dict[str, str]:
    """
    Materialize a non-partitioned Parquet table for AWS Context ExecuteSql.

    Firehose lands JSON under YYYY/MM/DD/HH (non-Hive). Context rejects those
    partitions for CSV/JSON tables; Parquet without partitions works.

    Refresh writes a staging snapshot and retargets the live table location so
    ExecuteSql never sees businfo_parquet disappear (DROP TABLE race).
    """
    logger.info("[2.5/7] Ensuring Glue query table (Parquet) for ExecuteSql")
    bucket = bus["s3_bucket"]
    canonical = f"s3://{bucket}/{GLUE_QUERY_TABLE}/"
    refresh_location = f"s3://{bucket}/{GLUE_QUERY_REFRESH_TABLE}/"
    athena_out = f"s3://aws-athena-query-results-{account_id}-{region}/"

    if not _glue_table_exists(GLUE_QUERY_TABLE):
        # Leftover objects make CTAS fail if the prefix is not empty.
        _clear_s3_prefix(bucket, f"{GLUE_QUERY_TABLE}/")
        _ctas_parquet_table(GLUE_QUERY_TABLE, canonical, athena_out)
    else:
        current = _normalize_s3_location(
            (
                glue.get_table(DatabaseName=GLUE_DATABASE, Name=GLUE_QUERY_TABLE)[
                    "Table"
                ].get("StorageDescriptor")
                or {}
            ).get("Location")
            or canonical
        )
        target = refresh_location if current == canonical else canonical
        target_prefix = (
            f"{GLUE_QUERY_REFRESH_TABLE}/"
            if target == refresh_location
            else f"{GLUE_QUERY_TABLE}/"
        )
        stale_prefix = (
            f"{GLUE_QUERY_TABLE}/"
            if target == refresh_location
            else f"{GLUE_QUERY_REFRESH_TABLE}/"
        )

        logger.info(
            f"  Refreshing {GLUE_QUERY_TABLE} via staging CTAS → {target}"
        )
        _delete_glue_table_metadata(GLUE_QUERY_REFRESH_TABLE)
        _clear_s3_prefix(bucket, target_prefix)
        _ctas_parquet_table(GLUE_QUERY_REFRESH_TABLE, target, athena_out)
        _run_athena(
            f"ALTER TABLE {GLUE_QUERY_TABLE} SET LOCATION '{target}'",
            GLUE_DATABASE,
            athena_out,
        )
        _delete_glue_table_metadata(GLUE_QUERY_REFRESH_TABLE)
        _clear_s3_prefix(bucket, stale_prefix)

    table = _wait_for_glue_table(GLUE_QUERY_TABLE)
    location = _normalize_s3_location(
        table["StorageDescriptor"].get("Location") or canonical
    )
    logger.info(f"  ✓ {GLUE_QUERY_TABLE} @ {location}")
    return {
        "glue_query_table": GLUE_QUERY_TABLE,
        "glue_query_table_arn": bus["glue_query_table_arn"],
        "glue_query_s3_location": location,
    }


def ensure_catalog_discovery() -> str:
    """Enable Glue auto-discovery (required for Context metadata push)."""
    logger.info("[1/7] Ensuring Glue catalog auto-discovery")
    current = glue.get_catalog_discovery().get("Mode", "OPTED_OUT")
    if current == "OPTED_IN":
        logger.info("  ✓ Already OPTED_IN")
        return current

    glue.put_catalog_discovery(Mode="OPTED_IN")
    mode = glue.get_catalog_discovery().get("Mode", "UNKNOWN")
    logger.info(f"  ✓ Enabled auto-discovery → {mode}")
    return mode


def create_or_update_role(
    role_name: str,
    trust_policy: Dict[str, Any],
    description: str,
) -> str:
    try:
        resp = iam.create_role(
            RoleName=role_name,
            AssumeRolePolicyDocument=json.dumps(trust_policy),
            Description=description,
            Path="/",
        )
        role_arn = resp["Role"]["Arn"]
        logger.info(f"  ✓ Created role: {role_name}")
        time.sleep(8)  # allow IAM propagation
        return role_arn
    except ClientError as e:
        if e.response["Error"]["Code"] != "EntityAlreadyExists":
            raise
        iam.update_assume_role_policy(
            RoleName=role_name,
            PolicyDocument=json.dumps(trust_policy),
        )
        role_arn = iam.get_role(RoleName=role_name)["Role"]["Arn"]
        logger.info(f"  ✓ Reusing role: {role_name}")
        return role_arn


def put_inline_policy(role_name: str, policy_name: str, document: Dict[str, Any]) -> None:
    iam.put_role_policy(
        RoleName=role_name,
        PolicyName=policy_name,
        PolicyDocument=json.dumps(document),
    )


def create_iam_roles(kb_arn: str, bus: Dict[str, str]) -> Dict[str, str]:
    """Create ingestion + data-access roles for Glue and Managed KB."""
    logger.info("[2/7] Creating IAM roles")

    catalog_arn = bus["catalog_arn"]
    bucket = bus["s3_bucket"]
    db = bus["glue_database"]

    glue_ingestion_name = f"role-context-glue-ingestion-for-{project_name}"
    glue_access_name = f"role-context-glue-access-for-{project_name}"
    kb_ingestion_name = f"role-context-kb-ingestion-for-{project_name}"
    kb_access_name = f"role-context-kb-access-for-{project_name}"

    glue_ingestion_arn = create_or_update_role(
        glue_ingestion_name,
        {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Sid": "AllowGlueToAssumeRole",
                    "Effect": "Allow",
                    "Principal": {"Service": "glue.amazonaws.com"},
                    "Action": "sts:AssumeRole",
                    "Condition": {
                        "StringEquals": {"aws:SourceAccount": account_id},
                        "ArnLike": {
                            "aws:SourceArn": [
                                catalog_arn,
                                f"{catalog_arn}/*",
                            ]
                        },
                    },
                }
            ],
        },
        "AWS Context Glue Data Catalog ingestion role",
    )
    put_inline_policy(
        glue_ingestion_name,
        "context-glue-ingestion",
        {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Sid": "IngestFromGlueDataCatalog",
                    "Effect": "Allow",
                    "Action": "context:IngestAgentContext",
                    "Resource": "*",
                    "Condition": {
                        "ArnLike": {
                            "context:SourceArn": [
                                catalog_arn,
                                f"{catalog_arn}/*",
                            ]
                        },
                        "StringEquals": {
                            "aws:ResourceAccount": "${aws:PrincipalAccount}"
                        },
                    },
                },
                {
                    "Sid": "SendGlueMetadata",
                    "Effect": "Allow",
                    "Action": "glue:SendMetadata",
                    "Resource": catalog_arn,
                },
            ],
        },
    )

    glue_access_arn = create_or_update_role(
        glue_access_name,
        {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Sid": "AllowAWSContextToAssumeRole",
                    "Effect": "Allow",
                    "Principal": {"Service": "context.amazonaws.com"},
                    "Action": ["sts:AssumeRole", "sts:SetContext"],
                    "Condition": {
                        "StringEquals": {"aws:SourceAccount": account_id},
                        "ArnLike": {
                            "aws:SourceArn": f"arn:aws:context:{region}:{account_id}:*"
                        },
                    },
                }
            ],
        },
        "AWS Context Glue data access role for businfo",
    )
    put_inline_policy(
        glue_access_name,
        "context-glue-data-access",
        {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Sid": "ReadGlueTable",
                    "Effect": "Allow",
                    "Action": [
                        "glue:GetDatabase",
                        "glue:GetDatabases",
                        "glue:GetTable",
                        "glue:GetTables",
                        "glue:GetPartition",
                        "glue:GetPartitions",
                    ],
                    "Resource": [
                        catalog_arn,
                        f"arn:aws:glue:{region}:{account_id}:database/{db}",
                        f"arn:aws:glue:{region}:{account_id}:table/{db}/*",
                    ],
                },
                {
                    "Sid": "ReadTableData",
                    "Effect": "Allow",
                    "Action": ["s3:ListBucket", "s3:GetObject"],
                    "Resource": [
                        f"arn:aws:s3:::{bucket}",
                        f"arn:aws:s3:::{bucket}/*",
                    ],
                    "Condition": {
                        "StringEquals": {"aws:ResourceAccount": account_id}
                    },
                },
                {
                    "Sid": "GetLakeFormationDataAccess",
                    "Effect": "Allow",
                    "Action": "lakeformation:GetDataAccess",
                    "Resource": "*",
                },
            ],
        },
    )

    kb_ingestion_arn = create_or_update_role(
        kb_ingestion_name,
        {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Sid": "AllowBedrockToAssumeRole",
                    "Effect": "Allow",
                    "Principal": {"Service": "bedrock.amazonaws.com"},
                    "Action": "sts:AssumeRole",
                    "Condition": {
                        "StringEquals": {"aws:SourceAccount": account_id},
                        "ArnEquals": {"aws:SourceArn": kb_arn},
                    },
                }
            ],
        },
        "AWS Context Managed KB ingestion role",
    )
    put_inline_policy(
        kb_ingestion_name,
        "context-kb-ingestion",
        {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Sid": "IngestFromKnowledgeBase",
                    "Effect": "Allow",
                    "Action": "context:IngestAgentContext",
                    "Resource": "*",
                    "Condition": {
                        "ArnEquals": {"context:SourceArn": kb_arn},
                    },
                },
                {
                    "Sid": "SendKnowledgeBaseEntities",
                    "Effect": "Allow",
                    "Action": "bedrock:SendKnowledgeBaseEntities",
                    "Resource": kb_arn,
                },
            ],
        },
    )

    kb_access_arn = create_or_update_role(
        kb_access_name,
        {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Sid": "AllowAWSContextToAssumeRole",
                    "Effect": "Allow",
                    "Principal": {"Service": "context.amazonaws.com"},
                    "Action": ["sts:AssumeRole", "sts:SetContext"],
                    "Condition": {
                        "StringEquals": {"aws:SourceAccount": account_id},
                        "ArnLike": {
                            "aws:SourceArn": f"arn:aws:context:{region}:{account_id}:*"
                        },
                    },
                }
            ],
        },
        "AWS Context Managed KB data access role",
    )
    put_inline_policy(
        kb_access_name,
        "context-kb-data-access",
        {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Sid": "ReadKnowledgeBase",
                    "Effect": "Allow",
                    "Action": [
                        "bedrock:Retrieve",
                        "bedrock:GetDocumentContent",
                        "bedrock:GetKnowledgeBase",
                    ],
                    "Resource": kb_arn,
                }
            ],
        },
    )

    return {
        "glue_ingestion_role_name": glue_ingestion_name,
        "glue_ingestion_role_arn": glue_ingestion_arn,
        "glue_access_role_name": glue_access_name,
        "glue_access_role_arn": glue_access_arn,
        "kb_ingestion_role_name": kb_ingestion_name,
        "kb_ingestion_role_arn": kb_ingestion_arn,
        "kb_access_role_name": kb_access_name,
        "kb_access_role_arn": kb_access_arn,
    }


def find_connection_by_name(name: str) -> Optional[Dict[str, Any]]:
    token = None
    while True:
        kwargs: Dict[str, Any] = {"maxResults": 50}
        if token:
            kwargs["nextToken"] = token
        resp = context.list_connections(**kwargs)
        for item in resp.get("items", []):
            if item.get("name") == name:
                return item
        token = resp.get("nextToken")
        if not token:
            return None


def find_agent_context_by_name(name: str) -> Optional[Dict[str, Any]]:
    token = None
    while True:
        kwargs: Dict[str, Any] = {"maxResults": 50}
        if token:
            kwargs["nextToken"] = token
        resp = context.list_agent_contexts(**kwargs)
        for item in resp.get("items", []):
            if item.get("name") == name:
                return item
        token = resp.get("nextToken")
        if not token:
            return None


def wait_connection_active(connection_id: str, timeout: int = 180) -> Dict[str, Any]:
    deadline = time.time() + timeout
    while time.time() < deadline:
        conn = context.get_connection(connectionId=connection_id)
        status = conn.get("status")
        if status == "ACTIVE":
            return conn
        if status == "FAILED":
            raise RuntimeError(f"Connection {connection_id} FAILED: {conn.get('failure')}")
        time.sleep(5)
    raise TimeoutError(f"Connection {connection_id} not ACTIVE within {timeout}s")


def wait_agent_context_active(agent_context_id: str, timeout: int = 600) -> Dict[str, Any]:
    deadline = time.time() + timeout
    while time.time() < deadline:
        ac = context.get_agent_context(agentContextId=agent_context_id)
        status = ac.get("status")
        if status == "ACTIVE":
            return ac
        if status == "FAILED":
            raise RuntimeError(f"Agent Context {agent_context_id} FAILED: {ac}")
        logger.info(f"  Agent Context status={status} …")
        time.sleep(10)
    raise TimeoutError(f"Agent Context {agent_context_id} not ACTIVE within {timeout}s")


def create_glue_connection(roles: Dict[str, str], bus: Dict[str, str]) -> Dict[str, str]:
    logger.info("[3/7] Creating Glue Data Catalog connection (businfo)")
    existing = find_connection_by_name(GLUE_CONNECTION_NAME)
    if existing:
        conn = wait_connection_active(existing["id"])
        logger.info(f"  ✓ Reusing connection: {conn['id']}")
        return {"connection_id": conn["id"], "connection_arn": conn["arn"]}

    resp = context.create_connection(
        name=GLUE_CONNECTION_NAME,
        dataSource={
            "type": "GLUE_DATA_CATALOG",
            "location": {"arn": bus["catalog_arn"]},
        },
        # Scope to Glue service; mapping pathSegments further limit to businfo DB.
        scope={
            "selectors": [
                {
                    "path": [
                        {"level": "glueService", "id": "GLUE"},
                        {"level": "glueDatabase", "id": bus["glue_database"]},
                    ]
                }
            ]
        },
        accessConfig={"iamRole": {"roleArn": roles["glue_access_role_arn"]}},
        ingestionConfig={"roleArn": roles["glue_ingestion_role_arn"]},
    )
    conn = wait_connection_active(resp["id"])
    logger.info(f"  ✓ Created connection: {conn['id']}")
    return {"connection_id": conn["id"], "connection_arn": conn["arn"]}


def create_kb_connection(roles: Dict[str, str], kb: Dict[str, str]) -> Dict[str, str]:
    logger.info("[4/7] Creating Bedrock Managed KB connection")
    target_arn = kb["knowledge_base_arn"]
    existing = find_connection_by_name(KB_CONNECTION_NAME)
    if existing:
        conn = wait_connection_active(existing["id"])
        current_arn = (
            (conn.get("dataSource") or {}).get("location") or {}
        ).get("arn")
        if current_arn == target_arn:
            logger.info(f"  ✓ Reusing connection: {conn['id']}")
            return {"connection_id": conn["id"], "connection_arn": conn["arn"]}
        logger.warning(
            f"  Connection points to {current_arn}; recreating for {target_arn}"
        )
        # UpdateConnection cannot change dataSource ARN — unlink from Agent
        # Context first, then delete + recreate.
        ac = find_agent_context_by_name(AGENT_CONTEXT_NAME)
        if ac:
            ac_full = context.get_agent_context(agentContextId=ac["id"])
            unlink_ids = {
                x
                for x in (conn.get("id"), conn.get("arn"))
                if x
            }
            kept = []
            for m in ac_full.get("connectionMappings") or []:
                mid = m.get("connectionId") or ""
                if mid in unlink_ids or mid.endswith(f"/{conn['id']}"):
                    continue
                # UpdateAgentContext expects short connection ids.
                short_id = mid.rsplit("/", 1)[-1] if "/" in mid else mid
                kept.append(
                    {
                        "connectionId": short_id,
                        "ontologyMappings": m.get("ontologyMappings") or [],
                        **(
                            {"pathSegments": m["pathSegments"]}
                            if m.get("pathSegments")
                            else {}
                        ),
                    }
                )
            if not kept:
                glue = find_connection_by_name(GLUE_CONNECTION_NAME)
                if glue:
                    kept = [
                        {
                            "connectionId": glue["id"],
                            "ontologyMappings": [
                                {"ontologyId": DATA_ONTOLOGY_ARN}
                            ],
                            "pathSegments": [
                                {
                                    "level": "glueDatabase",
                                    "id": "businfo",
                                }
                            ],
                        }
                    ]
            logger.info("  Unlinking KB connection from Agent Context")
            context.update_agent_context(
                agentContextId=ac["id"],
                connectionMappings=kept,
            )
            wait_agent_context_active(ac["id"])
        context.delete_connection(
            connectionId=conn["id"], deletionMode="DELETE"
        )
        for _ in range(60):
            if not find_connection_by_name(KB_CONNECTION_NAME):
                break
            time.sleep(5)

    resp = context.create_connection(
        name=KB_CONNECTION_NAME,
        dataSource={
            "type": "BEDROCK_KNOWLEDGE_BASE",
            "location": {"arn": target_arn},
        },
        accessConfig={"iamRole": {"roleArn": roles["kb_access_role_arn"]}},
        ingestionConfig={"roleArn": roles["kb_ingestion_role_arn"]},
    )
    conn = wait_connection_active(resp["id"])
    logger.info(f"  ✓ Created connection: {conn['id']}")
    return {"connection_id": conn["id"], "connection_arn": conn["arn"]}


def _agent_context_mappings(
    glue_conn: Dict[str, str],
    kb_conn: Dict[str, str],
    bus: Dict[str, str],
) -> List[Dict[str, Any]]:
    return [
        {
            "connectionId": glue_conn["connection_id"],
            "ontologyMappings": [{"ontologyId": DATA_ONTOLOGY_ARN}],
            "pathSegments": [
                {"level": "glueDatabase", "id": bus["glue_database"]},
            ],
        },
        {
            "connectionId": kb_conn["connection_id"],
            "ontologyMappings": [
                {"ontologyId": ENTERPRISE_ONTOLOGY_ARN},
                {"ontologyId": BUSINESS_PROCESS_ONTOLOGY_ARN},
            ],
        },
    ]


def create_agent_context(
    glue_conn: Dict[str, str],
    kb_conn: Dict[str, str],
    bus: Dict[str, str],
) -> Dict[str, str]:
    logger.info("[5/7] Creating Agent Context")
    mappings = _agent_context_mappings(glue_conn, kb_conn, bus)
    existing = find_agent_context_by_name(AGENT_CONTEXT_NAME)
    if existing:
        ac = wait_agent_context_active(existing["id"])
        ac_full = context.get_agent_context(agentContextId=ac["id"])
        mapped_short = set()
        for m in ac_full.get("connectionMappings") or []:
            mid = m.get("connectionId") or ""
            mapped_short.add(mid.rsplit("/", 1)[-1] if "/" in mid else mid)
        needed = {glue_conn["connection_id"], kb_conn["connection_id"]}
        if needed.issubset(mapped_short):
            logger.info(f"  ✓ Reusing Agent Context: {ac['id']}")
            return {"agent_context_id": ac["id"], "agent_context_arn": ac["arn"]}
        logger.info("  Updating Agent Context connection mappings")
        context.update_agent_context(
            agentContextId=ac["id"],
            description=(
                f"Agent Context for {MANAGED_KB_NAME} documents "
                "+ businfo Glue analytics data"
            ),
            connectionMappings=mappings,
        )
        ac = wait_agent_context_active(ac["id"])
        logger.info(f"  ✓ Agent Context updated: {ac['id']}")
        return {"agent_context_id": ac["id"], "agent_context_arn": ac["arn"]}

    resp = context.create_agent_context(
        name=AGENT_CONTEXT_NAME,
        description=(
            f"Agent Context for {MANAGED_KB_NAME} documents "
            "+ businfo Glue analytics data"
        ),
        connectionMappings=mappings,
    )
    ac = wait_agent_context_active(resp["id"])
    logger.info(f"  ✓ Agent Context ACTIVE: {ac['id']}")
    return {"agent_context_id": ac["id"], "agent_context_arn": ac["arn"]}


def _is_transient_glue_table_miss(exc: Exception) -> bool:
    msg = str(exc).lower()
    return (
        "failed to resolve the glue table" in msg
        or "table businfo_parquet not found" in msg
        or ("glue table" in msg and "not found" in msg)
    )


def _execute_sql_when_table_ready(
    agent_context_id: str,
    connection_id: str,
    statement: str,
    table_arn: str,
    table_name: str,
    timeout: int = 60,
) -> Dict[str, Any]:
    """Retry ExecuteSql while a concurrent refresh briefly hides the Glue table."""
    deadline = time.time() + timeout
    last_err: Optional[Exception] = None
    while time.time() < deadline:
        try:
            _wait_for_glue_table(table_name, timeout=5)
            return context.execute_sql(
                agentContextId=agent_context_id,
                connectionId=connection_id,
                query={
                    "sql": {
                        "statement": statement,
                        "tables": [{"glueTableArn": table_arn}],
                    }
                },
            )
        except TimeoutError as e:
            last_err = e
            logger.warning(f"  Waiting for Glue table {table_name} …")
            time.sleep(2)
        except ClientError as e:
            if not _is_transient_glue_table_miss(e):
                raise
            last_err = e
            logger.warning(f"  ExecuteSql waiting for {table_name}: {e}")
            time.sleep(3)
    raise RuntimeError(
        f"ExecuteSql could not resolve {GLUE_DATABASE}.{table_name} within {timeout}s"
    ) from last_err


def smoke_test(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Search graph + ExecuteSql against businfo_parquet + AgenticRetrieve (KB)."""
    logger.info("[6/7] Running smoke tests")
    agent_context_id = cfg["agent_context_id"]
    glue_connection_id = cfg["glue_connection_id"]
    table_arn = cfg["glue_query_table_arn"]
    results: Dict[str, Any] = {}

    # 1) SearchAgentContext (graph may still be ingesting shortly after create)
    search = context.search_agent_context(
        agentContextId=agent_context_id,
        query="businfo bus arrival schedule",
        searchType="AUTO",
        maxResults=5,
    )
    items = search.get("items", [])
    results["search_count"] = len(items)
    results["search_top"] = [
        {
            "nodeId": i.get("nodeId"),
            "score": i.get("score"),
            "summary": (i.get("summary") or "")[:160],
        }
        for i in items[:3]
    ]
    logger.info(f"  ✓ SearchAgentContext → {len(items)} hits")

    # 2) ExecuteSql on Parquet query table
    sql = f'SELECT COUNT(*) AS "cnt" FROM "{table_arn}"'
    sql_resp = _execute_sql_when_table_ready(
        agent_context_id,
        glue_connection_id,
        sql,
        table_arn,
        cfg.get("glue_query_table", GLUE_QUERY_TABLE),
    )
    rows = sql_resp.get("rows", [])
    results["sql_table"] = cfg.get("glue_query_table", GLUE_QUERY_TABLE)
    results["sql_columns"] = [c.get("name") for c in sql_resp.get("columnMetadata", [])]
    results["sql_rows"] = rows
    logger.info(f"  ✓ ExecuteSql COUNT(*) on {results['sql_table']} → {rows}")

    sample = _execute_sql_when_table_ready(
        agent_context_id,
        glue_connection_id,
        (
            f'SELECT "routeid", "plateno", "predicttime" '
            f'FROM "{table_arn}" LIMIT 3'
        ),
        table_arn,
        cfg.get("glue_query_table", GLUE_QUERY_TABLE),
    )
    results["sql_sample_rows"] = sample.get("rows", [])
    logger.info(f"  ✓ ExecuteSql sample → {results['sql_sample_rows']}")

    # 3) AgenticRetrieve against Managed KB content
    try:
        ar = context.agentic_retrieve(
            agentContextId=agent_context_id,
            messages=[
                {
                    "role": "USER",
                    "content": (
                        "지식베이스에 있는 문서 중 보험 또는 정책 관련 내용을 "
                        "한 문장으로 요약해 주세요."
                    ),
                }
            ],
        )
        preview = json.dumps(ar, default=str)[:800]
        results["agentic_retrieve_preview"] = preview
        results["agentic_retrieve_docs"] = len(ar.get("retrievedContext") or [])
        logger.info(
            f"  ✓ AgenticRetrieve → {results['agentic_retrieve_docs']} retrieved docs"
        )
    except ClientError as e:
        results["agentic_retrieve_error"] = str(e)
        logger.warning(f"  AgenticRetrieve skipped/failed: {e}")

    return results


def deploy_aws_context_mcp() -> int:
    """Deploy / update aws-context MCP via ``MCP/aws-context/installer.py``."""
    installer = ROOT / "MCP" / "aws-context" / "installer.py"
    logger.info(
        "[aws-context] Deploy MCP/aws-context AgentCore Runtime (%s)",
        installer,
    )
    if not installer.is_file():
        logger.error("Missing %s", installer)
        return 1
    result = subprocess.run(
        [sys.executable, str(installer)],
        cwd=str(installer.parent),
        check=False,
    )
    return int(result.returncode)


def install_agent_context_stack() -> Dict[str, Any]:
    """Create Agent Context + connections + IAM + smoke test; return config."""
    logger.info("=" * 60)
    logger.info("AWS Context installer")
    logger.info(f"Account={account_id} Region={region}")
    logger.info("=" * 60)

    kb = resolve_knowledge_base()
    bus = resolve_businfo()
    logger.info(f"  KB: {kb['knowledge_base_id']} ({kb['knowledge_base_name']})")
    logger.info(
        f"  Glue: {bus['glue_database']}.{bus['glue_table']} @ {bus['s3_location']}"
    )

    discovery_mode = ensure_catalog_discovery()
    roles = create_iam_roles(kb["knowledge_base_arn"], bus)
    query_table = ensure_businfo_parquet_table(bus)
    glue_conn = create_glue_connection(roles, bus)
    kb_conn = create_kb_connection(roles, kb)
    agent_ctx = create_agent_context(glue_conn, kb_conn, bus)

    cfg: Dict[str, Any] = {
        "projectName": project_name,
        "accountId": account_id,
        "region": region,
        "deploymentStatus": "installed",
        "catalogDiscoveryMode": discovery_mode,
        "agent_context_id": agent_ctx["agent_context_id"],
        "agent_context_arn": agent_ctx["agent_context_arn"],
        "agent_context_name": AGENT_CONTEXT_NAME,
        "glue_connection_id": glue_conn["connection_id"],
        "glue_connection_arn": glue_conn["connection_arn"],
        "glue_connection_name": GLUE_CONNECTION_NAME,
        "kb_connection_id": kb_conn["connection_id"],
        "kb_connection_arn": kb_conn["connection_arn"],
        "kb_connection_name": KB_CONNECTION_NAME,
        "knowledge_base_id": kb["knowledge_base_id"],
        "knowledge_base_arn": kb["knowledge_base_arn"],
        "knowledge_base_name": kb["knowledge_base_name"],
        "data_source_id": kb.get("data_source_id", ""),
        "glue_database": bus["glue_database"],
        "glue_table": bus["glue_table"],
        "glue_table_arn": bus["glue_table_arn"],
        "glue_query_table": query_table["glue_query_table"],
        "glue_query_table_arn": query_table["glue_query_table_arn"],
        "glue_query_s3_location": query_table["glue_query_s3_location"],
        "businfo_s3_bucket": bus["s3_bucket"],
        "businfo_s3_location": bus["s3_location"],
        "catalog_arn": bus["catalog_arn"],
        **roles,
        "ontologies": {
            "glue": DATA_ONTOLOGY_ARN,
            "kb": [ENTERPRISE_ONTOLOGY_ARN, BUSINESS_PROCESS_ONTOLOGY_ARN],
        },
    }

    # Preserve already-synced MCP keys if reinstalling Agent Context only.
    existing = load_json(CONFIG_PATH)
    for key, value in existing.items():
        if (
            key.startswith("aws_context_mcp_") or key.startswith("search_context_mcp_")
        ) and key not in cfg:
            cfg[key] = value

    logger.info("[7/8] Persisting config + smoke test")
    save_config(cfg)

    try:
        test_results = smoke_test(cfg)
        cfg["smokeTest"] = test_results
        save_config(cfg)
        logger.info("✓ Installation + smoke test complete")
    except Exception as e:
        cfg["smokeTestError"] = str(e)
        save_config(cfg)
        logger.error(f"Smoke test failed: {e}")
        raise

    print("\nSummary")
    print(f"  Agent Context : {cfg['agent_context_id']}")
    print(f"  Glue conn     : {cfg['glue_connection_id']} → {cfg['glue_database']}")
    print(f"  KB conn       : {cfg['kb_connection_id']} → {cfg['knowledge_base_id']}")
    print(f"  Config        : {CONFIG_PATH}")
    return cfg


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Deploy AWS Context (Agent Context + connections) and "
            "aws-context MCP AgentCore Runtime"
        )
    )
    parser.add_argument(
        "--skip-aws-context",
        "--skip-search-context",
        action="store_true",
        dest="skip_aws_context",
        help="Skip aws-context MCP AgentCore Runtime deploy (Agent Context only).",
    )
    parser.add_argument(
        "--aws-context-only",
        "--search-context-only",
        action="store_true",
        dest="aws_context_only",
        help="Deploy only the aws-context MCP runtime (MCP/aws-context/installer.py).",
    )
    args = parser.parse_args(argv)

    if args.aws_context_only:
        return deploy_aws_context_mcp()

    install_agent_context_stack()

    if args.skip_aws_context:
        logger.info("Skipping aws-context MCP deploy (--skip-aws-context)")
        return 0

    logger.info("[8/8] Deploying aws-context MCP AgentCore Runtime")
    rc = deploy_aws_context_mcp()
    if rc != 0:
        logger.error(
            "aws-context MCP deploy failed (exit %s); "
            "retry: python installer.py --aws-context-only",
            rc,
        )
        return rc

    cfg = load_json(CONFIG_PATH)
    print("\naws-context MCP")
    print(
        "  Runtime ARN : "
        f"{cfg.get('aws_context_mcp_runtime_arn') or cfg.get('search_context_mcp_runtime_arn')}"
    )
    print(
        "  MCP URL     : "
        f"{cfg.get('aws_context_mcp_url') or cfg.get('search_context_mcp_url')}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
