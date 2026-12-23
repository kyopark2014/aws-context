#!/usr/bin/env python3
"""
AWS Context uninstaller.

Deletes:
  1) aws-context MCP AgentCore Runtime via ``MCP/aws-context/uninstaller.py``
  2) project-owned Agent Context, Connections, and IAM roles

Does NOT delete:
  - rag-managed-kb Managed Knowledge Base / S3 / CloudFront
  - analytics-for-bus-schedule Glue database, S3, or collection pipeline
  - Glue catalog auto-discovery setting (account-wide)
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
from botocore.exceptions import ClientError

project_name = "aws-context"
region = "us-west-2"

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"

AGENT_CONTEXT_NAME = "aws-context"
GLUE_CONNECTION_NAME = "aws-context-glue-businfo"
KB_CONNECTION_NAME = "aws-context-managed-kb"

ROLE_NAMES = [
    f"role-context-glue-ingestion-for-{project_name}",
    f"role-context-glue-access-for-{project_name}",
    f"role-context-kb-ingestion-for-{project_name}",
    f"role-context-kb-access-for-{project_name}",
]

GLUE_QUERY_TABLE = "businfo_parquet"
GLUE_QUERY_REFRESH_TABLE = "businfo_parquet_refresh"
GLUE_DATABASE = "businfo"


def setup_logging() -> logging.Logger:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    return logging.getLogger(__name__)


logger = setup_logging()

sts = boto3.client("sts", region_name=region)
account_id = sts.get_caller_identity()["Account"]
iam = boto3.client("iam", region_name=region)
glue = boto3.client("glue", region_name=region)
s3 = boto3.client("s3", region_name=region)
athena = boto3.client("athena", region_name=region)
context = boto3.client("context", region_name=region)


def load_config() -> Dict[str, Any]:
    if not CONFIG_PATH.exists():
        return {}
    with CONFIG_PATH.open(encoding="utf-8") as f:
        return json.load(f)


def save_config(data: Dict[str, Any]) -> None:
    with CONFIG_PATH.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")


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


def wait_gone_agent_context(agent_context_id: str, timeout: int = 300) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            status = context.get_agent_context(agentContextId=agent_context_id).get(
                "status"
            )
            if status == "DELETED":
                return
            logger.info(f"  Waiting for Agent Context delete… status={status}")
        except ClientError as e:
            code = e.response["Error"]["Code"]
            if code in ("ResourceNotFoundException", "NotFoundException"):
                return
            raise
        time.sleep(5)
    raise TimeoutError(f"Agent Context {agent_context_id} still present after {timeout}s")


def wait_gone_connection(connection_id: str, timeout: int = 180) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            status = context.get_connection(connectionId=connection_id).get("status")
            if status == "DELETED":
                return
            logger.info(f"  Waiting for Connection delete… status={status}")
        except ClientError as e:
            code = e.response["Error"]["Code"]
            if code in ("ResourceNotFoundException", "NotFoundException"):
                return
            raise
        time.sleep(5)
    raise TimeoutError(f"Connection {connection_id} still present after {timeout}s")


def delete_agent_context(cfg: Dict[str, Any]) -> bool:
    logger.info("[1/4] Deleting Agent Context")
    ac_id = cfg.get("agent_context_id")
    found = find_agent_context_by_name(AGENT_CONTEXT_NAME)
    if found:
        ac_id = found["id"]
    if not ac_id:
        logger.info("  No Agent Context to delete")
        return False

    try:
        context.delete_agent_context(agentContextId=ac_id)
        wait_gone_agent_context(ac_id)
        logger.info(f"  ✓ Deleted Agent Context: {ac_id}")
        return True
    except ClientError as e:
        if e.response["Error"]["Code"] in (
            "ResourceNotFoundException",
            "NotFoundException",
        ):
            logger.info(f"  Already gone: {ac_id}")
            return False
        raise


def delete_connections(cfg: Dict[str, Any]) -> List[str]:
    logger.info("[2/4] Deleting Connections")
    deleted: List[str] = []
    candidates = []

    for key, name in (
        ("glue_connection_id", GLUE_CONNECTION_NAME),
        ("kb_connection_id", KB_CONNECTION_NAME),
    ):
        cid = cfg.get(key)
        found = find_connection_by_name(name)
        if found:
            candidates.append(found["id"])
        elif cid:
            candidates.append(cid)

    # Deduplicate while preserving order
    seen = set()
    ordered = []
    for cid in candidates:
        if cid not in seen:
            seen.add(cid)
            ordered.append(cid)

    if not ordered:
        logger.info("  No Connections to delete")
        return deleted

    for cid in ordered:
        try:
            context.delete_connection(connectionId=cid, deletionMode="DELETE")
            wait_gone_connection(cid)
            logger.info(f"  ✓ Deleted Connection: {cid}")
            deleted.append(cid)
        except ClientError as e:
            code = e.response["Error"]["Code"]
            if code in ("ResourceNotFoundException", "NotFoundException"):
                logger.info(f"  Already gone: {cid}")
            else:
                logger.error(f"  Failed to delete {cid}: {e}")
                raise
    return deleted


def delete_role(role_name: str) -> bool:
    try:
        iam.get_role(RoleName=role_name)
    except ClientError as e:
        if e.response["Error"]["Code"] == "NoSuchEntity":
            return False
        raise

    # Detach managed policies
    attached = iam.list_attached_role_policies(RoleName=role_name).get(
        "AttachedPolicies", []
    )
    for p in attached:
        iam.detach_role_policy(RoleName=role_name, PolicyArn=p["PolicyArn"])

    # Delete inline policies
    for pname in iam.list_role_policies(RoleName=role_name).get("PolicyNames", []):
        iam.delete_role_policy(RoleName=role_name, PolicyName=pname)

    iam.delete_role(RoleName=role_name)
    logger.info(f"  ✓ Deleted role: {role_name}")
    return True


def delete_iam_roles(cfg: Dict[str, Any]) -> List[str]:
    logger.info("[3/4] Deleting IAM roles")
    names = list(ROLE_NAMES)
    for key in (
        "glue_ingestion_role_name",
        "glue_access_role_name",
        "kb_ingestion_role_name",
        "kb_access_role_name",
    ):
        if cfg.get(key) and cfg[key] not in names:
            names.append(cfg[key])

    deleted: List[str] = []
    for name in names:
        try:
            if delete_role(name):
                deleted.append(name)
            else:
                logger.info(f"  Role not found: {name}")
        except ClientError as e:
            logger.warning(f"  Could not delete {name}: {e}")
    return deleted


def delete_query_table(cfg: Dict[str, Any]) -> bool:
    """Drop installer-created Parquet query table (not the live businfo JSON table)."""
    logger.info("[4/4] Deleting Parquet query table (businfo_parquet)")
    table = cfg.get("glue_query_table") or GLUE_QUERY_TABLE
    database = cfg.get("glue_database") or GLUE_DATABASE
    bucket = cfg.get("businfo_s3_bucket") or f"businfo-{account_id}-{region}"
    prefix = f"{table}/"
    removed = False

    athena_out = f"s3://aws-athena-query-results-{account_id}-{region}/"

    def _drop_table(name: str) -> bool:
        try:
            glue.get_table(DatabaseName=database, Name=name)
        except ClientError as e:
            if e.response["Error"]["Code"] == "EntityNotFoundException":
                logger.info(f"  Table not found: {database}.{name}")
                return False
            raise
        qe = athena.start_query_execution(
            QueryString=f"DROP TABLE IF EXISTS {name}",
            QueryExecutionContext={"Database": database},
            ResultConfiguration={"OutputLocation": athena_out},
        )["QueryExecutionId"]
        for _ in range(60):
            st = athena.get_query_execution(QueryExecutionId=qe)["QueryExecution"][
                "Status"
            ]["State"]
            if st in ("SUCCEEDED", "FAILED", "CANCELLED"):
                break
            time.sleep(1)
        logger.info(f"  ✓ Dropped Glue table {database}.{name}")
        return True

    try:
        if _drop_table(table):
            removed = True
        _drop_table(GLUE_QUERY_REFRESH_TABLE)
    except ClientError as e:
        logger.warning(f"  Could not drop table: {e}")

    # Clear leftover Parquet objects (canonical + refresh prefixes)
    try:
        paginator = s3.get_paginator("list_objects_v2")
        deleted_objs = 0
        for clear_prefix in (prefix, f"{GLUE_QUERY_REFRESH_TABLE}/"):
            for page in paginator.paginate(Bucket=bucket, Prefix=clear_prefix):
                objs = [{"Key": o["Key"]} for o in page.get("Contents", [])]
                if not objs:
                    continue
                s3.delete_objects(Bucket=bucket, Delete={"Objects": objs})
                deleted_objs += len(objs)
        if deleted_objs:
            logger.info(
                f"  ✓ Deleted {deleted_objs} S3 objects under "
                f"s3://{bucket}/{prefix} (+ refresh prefix)"
            )
            removed = True
        else:
            logger.info(f"  No S3 objects under s3://{bucket}/{prefix}")
    except ClientError as e:
        logger.warning(f"  Could not clean S3 prefix: {e}")

    return removed


def uninstall_aws_context_mcp(*, yes: bool = False) -> int:
    """Remove aws-context MCP runtime/ECR/role via MCP uninstaller."""
    script = ROOT / "MCP" / "aws-context" / "uninstaller.py"
    logger.info(
        "[aws-context] Uninstall MCP/aws-context AgentCore Runtime (%s)",
        script,
    )
    if not script.is_file():
        logger.error("Missing %s", script)
        return 1
    cmd = [sys.executable, str(script)]
    if yes:
        cmd.append("--yes")
    result = subprocess.run(cmd, cwd=str(script.parent), check=False)
    return int(result.returncode)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Uninstall AWS Context resources and aws-context MCP AgentCore Runtime"
        )
    )
    parser.add_argument(
        "--yes",
        "-y",
        action="store_true",
        help="Skip confirmation prompt",
    )
    parser.add_argument(
        "--aws-context-only",
        "--search-context-only",
        action="store_true",
        dest="aws_context_only",
        help="Delete only the aws-context MCP runtime (MCP/aws-context/uninstaller.py).",
    )
    parser.add_argument(
        "--skip-aws-context",
        "--skip-search-context",
        action="store_true",
        dest="skip_aws_context",
        help="Skip aws-context MCP cleanup (Agent Context stack only).",
    )
    args = parser.parse_args()

    if args.aws_context_only:
        return uninstall_aws_context_mcp(yes=args.yes)

    cfg = load_config()
    print("Will delete:")
    if not args.skip_aws_context:
        print("  - aws-context MCP AgentCore Runtime / ECR / IAM role")
    print(f"  - Agent Context '{AGENT_CONTEXT_NAME}'")
    print(f"  - Connections '{GLUE_CONNECTION_NAME}', '{KB_CONNECTION_NAME}'")
    print(f"  - IAM roles: {', '.join(ROLE_NAMES)}")
    print(f"  - Glue query table '{GLUE_DATABASE}.{GLUE_QUERY_TABLE}' (+ S3 parquet prefix)")
    print("Will KEEP:")
    print("  - rag-managed-kb Managed Knowledge Base / S3 / CloudFront")
    print("  - analytics-for-bus-schedule live Glue table/S3/pipeline (businfo)")
    print("  - Glue catalog auto-discovery setting")

    if not args.yes:
        answer = input("Proceed? [y/N] ").strip().lower()
        if answer not in ("y", "yes"):
            print("Aborted.")
            return 1

    logger.info("=" * 60)
    logger.info(f"AWS Context uninstaller (account={account_id}, region={region})")
    logger.info("=" * 60)

    summary: Dict[str, Any] = {
        "awsContextMcp": None,
        "agentContext": False,
        "connections": [],
        "iamRoles": [],
        "queryTable": False,
    }

    # MCP first — it depends on Agent Context ARNs in config for policy cleanup.
    if not args.skip_aws_context:
        rc = uninstall_aws_context_mcp(yes=True)
        summary["awsContextMcp"] = rc
        if rc != 0:
            logger.warning(
                "aws-context MCP uninstall returned %s; continuing with stack cleanup",
                rc,
            )
        cfg = load_config()
    else:
        logger.info("Skipping aws-context MCP uninstall (--skip-aws-context)")

    summary["agentContext"] = delete_agent_context(cfg)
    summary["connections"] = delete_connections(cfg)
    summary["iamRoles"] = delete_iam_roles(cfg)
    summary["queryTable"] = delete_query_table(cfg)

    cfg = load_config()
    cfg.update(
        {
            "deploymentStatus": "uninstalled",
            "deletionSummary": summary,
        }
    )
    # Clear live resource IDs but keep source references for reinstall.
    for key in (
        "agent_context_id",
        "agent_context_arn",
        "glue_connection_id",
        "glue_connection_arn",
        "kb_connection_id",
        "kb_connection_arn",
        "smokeTest",
        "smokeTestError",
    ):
        cfg.pop(key, None)
    for key in list(cfg.keys()):
        if key.startswith("aws_context_mcp_") or key.startswith("search_context_mcp_"):
            cfg.pop(key, None)

    save_config(cfg)
    logger.info("✓ Uninstall complete")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
