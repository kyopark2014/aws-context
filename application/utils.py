import logging
import sys
import json
import traceback
import boto3
import os
from langchain_community.utilities.tavily_search import TavilySearchAPIWrapper

logging.basicConfig(
    level=logging.INFO,  # Default to INFO level
    format='%(filename)s:%(lineno)d | %(message)s',
    handlers=[
        logging.StreamHandler(sys.stderr)
    ]
)
logger = logging.getLogger("utils")

aws_access_key = os.environ.get('AWS_ACCESS_KEY_ID')
aws_secret_key = os.environ.get('AWS_SECRET_ACCESS_KEY')
aws_session_token = os.environ.get('AWS_SESSION_TOKEN')

workingDir = os.path.dirname(os.path.abspath(__file__))
config_path = os.path.join(workingDir, "config.json")
favorite_tools_path = os.path.join(os.path.dirname(config_path), "favorite_tools.json")
SKILLS_DIR = os.path.join(workingDir, "skills")
SESSION_STORAGE_DIR = os.environ.get(
    "SESSION_STORAGE_DIR",
    os.path.join(workingDir, ".session_storage"),
)


def sanitize_user_path_segment(user_id: str | None) -> str | None:
    """Return a safe single path segment for per-user workspace folders, or None."""
    if not user_id:
        return None
    raw = str(user_id).strip()
    if raw.startswith("v1.") and raw.count(".") >= 2:
        logger.warning("Refusing signed session token as artifacts path segment")
        return None
    if len(raw) > 128:
        logger.warning("Refusing oversized user_id as artifacts path segment")
        return None
    segment = (
        raw
        .replace("/", "_")
        .replace("\\", "_")
        .replace("..", "_").lower()
    )
    return segment or None


def get_user_artifacts_dir(user_id: str | None) -> str:
    segment = sanitize_user_path_segment(user_id) or "default"
    return os.path.join(SESSION_STORAGE_DIR, segment, "artifacts")


def ensure_user_artifacts_dir(user_id: str | None) -> str:
    segment = sanitize_user_path_segment(user_id)
    if not segment:
        raise ValueError(
            "Invalid user_id for artifacts path; expected a plain user id, "
            "not a signed session cookie"
        )
    artifacts_dir = os.path.join(SESSION_STORAGE_DIR, segment, "artifacts")
    os.makedirs(artifacts_dir, exist_ok=True)
    return artifacts_dir


def get_user_skills_dir(user_id: str | None) -> str:
    segment = sanitize_user_path_segment(user_id) or "default"
    return os.path.join(SESSION_STORAGE_DIR, segment, "skills")


def ensure_user_skills_dir(user_id: str | None) -> str:
    segment = sanitize_user_path_segment(user_id)
    if not segment:
        raise ValueError(
            "Invalid user_id for skills path; expected a plain user id, "
            "not a signed session cookie"
        )
    skills_dir = os.path.join(SESSION_STORAGE_DIR, segment, "skills")
    os.makedirs(skills_dir, exist_ok=True)
    return skills_dir



def get_user_db_path(user_id: str | None) -> str:
    """Durable per-user tasks/messages DB: {SESSION_STORAGE_DIR}/{user_id}/{user_id}.db."""
    segment = sanitize_user_path_segment(user_id) or "default"
    return os.path.join(SESSION_STORAGE_DIR, segment, f"{segment}.db")


def get_user_skills_list_path(user_id: str | None) -> str:
    segment = sanitize_user_path_segment(user_id) or "default"
    return os.path.join(SESSION_STORAGE_DIR, segment, "skills.list")


def get_user_settings_path(user_id: str | None) -> str:
    """Absolute path to {SESSION_STORAGE_DIR}/{user_id}/settings.json (does not create)."""
    segment = sanitize_user_path_segment(user_id) or "default"
    return os.path.join(SESSION_STORAGE_DIR, segment, "settings.json")


_USER_TASK_FLAG_KEYS = (
    "guardrail_enabled",
    "memory_enabled",
)


def load_user_settings(user_id: str | None) -> dict[str, object]:
    """Load per-user shared task settings (model / Guardrail / Memory).

    Keys are omitted until the user has saved them so callers can fall back to
    their own defaults.
    """
    settings: dict[str, object] = {}
    path = get_user_settings_path(user_id)
    if not os.path.isfile(path):
        return settings
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            for flag in _USER_TASK_FLAG_KEYS:
                if flag in raw:
                    settings[flag] = bool(raw[flag])
            if "model_name" in raw and isinstance(raw.get("model_name"), str):
                name = raw["model_name"].strip()
                if name:
                    settings["model_name"] = name
    except (OSError, json.JSONDecodeError) as e:
        logger.warning("Failed to load user settings %s: %s", path, e)
    return settings


def save_user_settings(user_id: str | None, **updates: object) -> dict[str, object]:
    """Merge updates into per-user settings.json and return the full settings."""
    segment = sanitize_user_path_segment(user_id)
    if not segment:
        raise ValueError(
            "Invalid user_id for settings path; expected a plain user id, "
            "not a signed session cookie"
        )
    user_dir = os.path.join(SESSION_STORAGE_DIR, segment)
    os.makedirs(user_dir, exist_ok=True)
    settings = load_user_settings(user_id)
    for key, value in updates.items():
        if key in _USER_TASK_FLAG_KEYS:
            settings[key] = bool(value)
        elif key == "model_name":
            name = str(value or "").strip()
            if name:
                settings[key] = name
    path = get_user_settings_path(user_id)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=2, ensure_ascii=False)
        f.write("\n")
    logger.info("user settings saved: %s -> %s", path, settings)
    return settings


def get_user_task_feature_flags(user_id: str | None) -> dict[str, bool]:
    """Per-user Guardrail / Memory defaults (all-tasks scope)."""
    settings = load_user_settings(user_id)
    return {
        "guardrail_enabled": bool(settings.get("guardrail_enabled", False)),
        "memory_enabled": bool(settings.get("memory_enabled", False)),
    }


def get_user_preferred_model(user_id: str | None) -> str | None:
    """Per-user model preference shared across all tasks, if saved."""
    settings = load_user_settings(user_id)
    raw = settings.get("model_name")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return None


def save_user_task_feature_flags(
    user_id: str | None,
    *,
    guardrail_enabled: bool | None = None,
    memory_enabled: bool | None = None,
    model_name: str | None = None,
) -> dict[str, object]:
    """Persist shared task settings so new tasks inherit them."""
    updates: dict[str, object] = {}
    if guardrail_enabled is not None:
        updates["guardrail_enabled"] = guardrail_enabled
    if memory_enabled is not None:
        updates["memory_enabled"] = memory_enabled
    if model_name is not None and str(model_name).strip():
        updates["model_name"] = str(model_name).strip()
    if not updates:
        return load_user_settings(user_id)
    return save_user_settings(user_id, **updates)


def _list_skill_dir_names(skills_dir: str) -> list[str]:
    if not os.path.isdir(skills_dir):
        return []
    names: list[str] = []
    try:
        entries = sorted(os.listdir(skills_dir))
    except OSError as e:
        logger.warning("Failed to list skills directory %s: %s", skills_dir, e)
        return []
    for entry in entries:
        if os.path.isfile(os.path.join(skills_dir, entry, "SKILL.md")):
            names.append(entry)
    return names


def _load_skills_list_file(path: str) -> list[str]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return [
                line.strip()
                for line in f
                if line.strip() and not line.strip().startswith("#")
            ]
    except FileNotFoundError:
        return []
    except OSError as e:
        logger.warning("Failed to read skills.list %s: %s", path, e)
        return []


def _seed_skill_names(user_id: str | None) -> list[str]:
    default_path = os.path.join(workingDir, "skills.list")
    builtin = _load_skills_list_file(default_path)
    user_skills = _list_skill_dir_names(get_user_skills_dir(user_id))
    merged: list[str] = []
    seen: set[str] = set()
    for name in builtin + user_skills:
        if name not in seen:
            merged.append(name)
            seen.add(name)
    return merged


def write_user_skills_list(user_id: str | None, names: list[str] | None = None) -> str:
    ensure_user_skills_dir(user_id)
    path = get_user_skills_list_path(user_id)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    merged = names if names is not None else _seed_skill_names(user_id)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(merged) + ("\n" if merged else ""))
    return path


def _builtin_skill_exists(name: str) -> bool:
    return os.path.isfile(os.path.join(workingDir, "skills", name, "SKILL.md"))


def _user_skill_exists(user_id: str | None, name: str) -> bool:
    return os.path.isfile(
        os.path.join(get_user_skills_dir(user_id), name, "SKILL.md")
    )


def ensure_user_skills_list(user_id: str | None) -> str:
    ensure_user_skills_dir(user_id)
    path = get_user_skills_list_path(user_id)
    if not os.path.isfile(path):
        return write_user_skills_list(user_id)

    existing = _load_skills_list_file(path)
    kept = [
        name
        for name in existing
        if _builtin_skill_exists(name) or _user_skill_exists(user_id, name)
    ]
    seen = set(kept)
    default_path = os.path.join(workingDir, "skills.list")
    candidates = _load_skills_list_file(default_path) + _list_skill_dir_names(
        get_user_skills_dir(user_id)
    )
    appended = [name for name in candidates if name not in seen]
    updated = kept + appended
    if updated != existing:
        return write_user_skills_list(user_id, updated)
    return path


def load_config():
    config = None

    try: 
        with open(config_path, "r", encoding="utf-8") as f:
            config = json.load(f)
    except Exception as e:
        logger.error(f"Error loading config: {e}")
        config = {}

        projectName = "aws-context"
        session = boto3.Session()
        region = session.region_name
        config['region'] = region
        config['projectName'] = projectName
        config['knowledge_base_name'] = "aws-context-managed-kb"
        
        sts = boto3.client("sts")
        response = sts.get_caller_identity()
        accountId = response["Account"]
        config['accountId'] = accountId
        # Dedicated aws-context bucket (not the shared rag-managed-kb bucket).
        config['s3_bucket'] = f'storage-for-aws-context-{accountId}-{region}'
        config['s3_docs_prefix'] = f'docs/{projectName}/'
        config['s3_uri'] = (
            f"s3://{config['s3_bucket']}/docs/{projectName}/"
        )
        
        with open(config_path, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2)    
    return config



def load_favorite_tools() -> dict[str, list[str]]:
    """Load favorite tool defaults for initial selections."""
    fallback = {"MCP": [], "SKILL": []}
    try:
        with open(favorite_tools_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        logger.warning("favorite_tools.json not found: %s", favorite_tools_path)
        return fallback
    except Exception as e:
        logger.warning("Failed to load favorite_tools.json: %s", e)
        return fallback

    if not isinstance(data, dict):
        return fallback

    favorites: dict[str, list[str]] = {}
    for key in ("MCP", "SKILL"):
        values = data.get(key, [])
        if isinstance(values, list):
            favorites[key] = [v for v in values if isinstance(v, str) and v.strip()]
        else:
            favorites[key] = []
    return favorites


def save_favorite_tools(
    *, skills: list[str] | None = None, mcp_servers: list[str] | None = None
) -> dict[str, list[str]]:
    """Persist favorite tool defaults in favorite_tools.json."""
    favorites = load_favorite_tools()
    if skills is not None:
        favorites["SKILL"] = [v for v in skills if isinstance(v, str) and v.strip()]
    if mcp_servers is not None:
        favorites["MCP"] = [v for v in mcp_servers if isinstance(v, str) and v.strip()]

    with open(favorite_tools_path, "w", encoding="utf-8") as f:
        json.dump(favorites, f, ensure_ascii=False, indent=2)
    return favorites


def get_initial_tool_defaults() -> tuple[list[str], list[str]]:
    """Return initial skill/MCP defaults from favorite_tools.json."""
    favorite_tools = load_favorite_tools()
    default_skills = favorite_tools.get("SKILL") or []
    default_mcp_servers = favorite_tools.get("MCP") or []
    return default_skills, default_mcp_servers

config = load_config()

accountId = config.get('accountId')
if not accountId:
    sts = boto3.client("sts")
    response = sts.get_caller_identity()
    accountId = response["Account"]
    config['accountId'] = accountId
    with open(config_path, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)

bedrock_region = config.get('region', 'us-west-2')
logger.info(f"bedrock_region: {bedrock_region}")
projectName = config.get('projectName', 'mop')
logger.info(f"projectName: {projectName}")


def persist_config_updates(updates):
    """Merge values fetched from Secrets Manager into config and write config.json."""
    global config
    if not updates:
        return
    changed = False
    for key, value in updates.items():
        if value is None:
            continue
        s = value.strip() if isinstance(value, str) else str(value)
        if not s:
            continue
        if config.get(key) != s:
            config[key] = s
            changed = True
    if not changed:
        return
    try:
        with open(config_path, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2, ensure_ascii=False)
        logger.info(
            "Saved Secrets Manager values to config.json: %s",
            ", ".join(str(k) for k in updates if updates.get(k)),
        )
    except Exception as e:
        logger.warning("Failed to write config.json: %s", e)


def get_contents_type(file_name):
    if file_name.lower().endswith((".jpg", ".jpeg")):
        content_type = "image/jpeg"
    elif file_name.lower().endswith((".pdf")):
        content_type = "application/pdf"
    elif file_name.lower().endswith((".txt")):
        content_type = "text/plain"
    elif file_name.lower().endswith((".csv")):
        content_type = "text/csv"
    elif file_name.lower().endswith((".ppt", ".pptx")):
        content_type = "application/vnd.ms-powerpoint"
    elif file_name.lower().endswith((".doc", ".docx")):
        content_type = "application/msword"
    elif file_name.lower().endswith((".xls")):
        content_type = "application/vnd.ms-excel"
    elif file_name.lower().endswith((".py")):
        content_type = "text/x-python"
    elif file_name.lower().endswith((".js")):
        content_type = "application/javascript"
    elif file_name.lower().endswith((".md")):
        content_type = "text/markdown"
    elif file_name.lower().endswith((".png")):
        content_type = "image/png"
    else:
        content_type = "no info"    
    return content_type

def load_mcp_env():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    mcp_env_path = os.path.join(script_dir, "mcp.env")
    
    with open(mcp_env_path, "r", encoding="utf-8") as f:
        mcp_env = json.load(f)
    return mcp_env

def save_mcp_env(mcp_env):
    script_dir = os.path.dirname(os.path.abspath(__file__))
    mcp_env_path = os.path.join(script_dir, "mcp.env")
    
    with open(mcp_env_path, "w", encoding="utf-8") as f:
        json.dump(mcp_env, f)

def sanitize_data_source_name(name):
    """
    Sanitize a name to comply with AWS Bedrock data source name pattern:
    ([0-9a-zA-Z][_-]?){1,100}
    - Pattern means: alphanumeric, optionally followed by underscore or hyphen, repeated 1-100 times
    - Cannot have consecutive underscores or hyphens
    - Must start with alphanumeric
    """
    import re
    # Remove any characters that are not alphanumeric, underscore, or hyphen
    sanitized = re.sub(r'[^0-9a-zA-Z_-]', '', name)
    
    # Replace consecutive underscores/hyphens with single hyphen
    # This ensures the pattern [0-9a-zA-Z][_-]? is followed correctly
    sanitized = re.sub(r'[_-]{2,}', '-', sanitized)
    
    # Ensure it starts with alphanumeric character
    if sanitized and not sanitized[0].isalnum():
        sanitized = 'ds' + sanitized
    
    # Remove trailing hyphens/underscores (they must be followed by alphanumeric per pattern)
    sanitized = sanitized.rstrip('_-')
    
    # Ensure it's not empty and limit to 100 characters
    if not sanitized:
        sanitized = 'datasource'
    
    # Final validation: ensure it matches the pattern exactly
    pattern = re.compile(r'^([0-9a-zA-Z][_-]?){1,100}$')
    if not pattern.match(sanitized):
        # If still doesn't match, create a safe default name
        # Use project name or create a simple alphanumeric name
        safe_name = re.sub(r'[^0-9a-zA-Z]', '', name.lower())
        if not safe_name:
            safe_name = 'datasource'
        sanitized = safe_name[:100]
    
    return sanitized[:100]

knowledge_base_id = config.get('knowledge_base_id')
data_source_id = config.get('data_source_id')
region = config.get('region', 'us-west-2')
s3_bucket = config.get(
    's3_bucket',
    f'storage-for-aws-context-{accountId}-{region}',
)
# Migrate away from the shared rag-managed-kb bucket if still configured.
if isinstance(s3_bucket, str) and s3_bucket.startswith("storage-for-rag-project-"):
    s3_bucket = f"storage-for-aws-context-{accountId}-{region}"
    config["s3_bucket"] = s3_bucket
s3_docs_prefix = config.get('s3_docs_prefix', f'docs/{projectName}/')
s3_uri = config.get(
    's3_uri',
    f's3://{s3_bucket}/{s3_docs_prefix.lstrip("/")}',
)
if s3_bucket and not str(s3_uri).startswith(f"s3://{s3_bucket}/"):
    s3_uri = f"s3://{s3_bucket}/{str(s3_docs_prefix).lstrip('/')}"
    config["s3_uri"] = s3_uri
sharing_url = config.get('sharing_url', '')


def ensure_s3_bucket(bucket_name: str | None = None) -> str:
    """Create ``storage-for-aws-context-{account}-{region}`` if it does not exist."""
    from botocore.exceptions import ClientError

    global s3_bucket
    name = (bucket_name or s3_bucket or "").strip()
    if not name:
        name = f"storage-for-aws-context-{accountId}-{bedrock_region}"
    region_name = bedrock_region or region or "us-west-2"
    s3_client = boto3.client("s3", region_name=region_name)

    def _create() -> None:
        logger.info("Creating S3 bucket: %s", name)
        if region_name == "us-east-1":
            s3_client.create_bucket(Bucket=name)
        else:
            s3_client.create_bucket(
                Bucket=name,
                CreateBucketConfiguration={"LocationConstraint": region_name},
            )
        s3_client.put_public_access_block(
            Bucket=name,
            PublicAccessBlockConfiguration={
                "BlockPublicAcls": True,
                "IgnorePublicAcls": True,
                "BlockPublicPolicy": True,
                "RestrictPublicBuckets": True,
            },
        )
        s3_client.put_bucket_cors(
            Bucket=name,
            CORSConfiguration={
                "CORSRules": [
                    {
                        "AllowedHeaders": ["*"],
                        "AllowedMethods": ["GET", "POST", "PUT", "HEAD"],
                        "AllowedOrigins": ["*"],
                        "MaxAgeSeconds": 3000,
                    }
                ]
            },
        )
        logger.info("S3 bucket created: %s", name)

    try:
        s3_client.head_bucket(Bucket=name)
        logger.info("Using existing S3 bucket: %s", name)
    except ClientError as exc:
        error_code = str((exc.response or {}).get("Error", {}).get("Code") or "")
        http_status = (exc.response or {}).get("ResponseMetadata", {}).get(
            "HTTPStatusCode"
        )
        missing = error_code in ("404", "NoSuchBucket", "NotFound") or http_status == 404
        if missing:
            try:
                _create()
            except ClientError as create_exc:
                create_code = str(
                    (create_exc.response or {}).get("Error", {}).get("Code") or ""
                )
                if create_code not in (
                    "BucketAlreadyOwnedByYou",
                    "BucketAlreadyExists",
                ):
                    logger.error(
                        "Failed to ensure S3 bucket %s: %s",
                        name,
                        traceback.format_exc(),
                    )
                    raise
                logger.info("S3 bucket already exists: %s", name)
        else:
            # 403 often means the bucket exists but HeadBucket is denied.
            logger.warning(
                "head_bucket(%s) failed (%s); assuming bucket is usable",
                name,
                error_code or http_status,
            )

    s3_bucket = name
    if config.get("s3_bucket") != name or not str(
        config.get("s3_uri") or ""
    ).startswith(f"s3://{name}/"):
        config["s3_bucket"] = name
        config["s3_uri"] = f"s3://{name}/{str(s3_docs_prefix).lstrip('/')}"
        try:
            with open(config_path, "w", encoding="utf-8") as f:
                json.dump(config, f, indent=2)
                f.write("\n")
        except OSError as e:
            logger.warning("Failed to persist s3_bucket to config: %s", e)
    return name

# Shared CloudFront used by rag-managed-kb / aws-context (see README).
SHARED_CLOUDFRONT_DISTRIBUTION_ID = "E3JDPI9KDXGKCH"
AWS_CONTEXT_CF_ORIGIN_ID = "s3-aws-context"


def _persist_sharing_config(url: str, dist_id: str | None = None) -> str:
    config["sharing_url"] = url
    if dist_id:
        config["cloudfront_distribution_id"] = dist_id
    try:
        with open(config_path, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2)
            f.write("\n")
    except OSError as e:
        logger.warning("Failed to persist sharing_url: %s", e)
    return url


def _cf_behavior_for_origin(origin_id: str, path_pattern: str, template: dict) -> dict:
    behavior = {
        "PathPattern": path_pattern,
        "TargetOriginId": origin_id,
        "ViewerProtocolPolicy": template.get(
            "ViewerProtocolPolicy", "redirect-to-https"
        ),
        "AllowedMethods": template.get(
            "AllowedMethods",
            {
                "Quantity": 2,
                "Items": ["HEAD", "GET"],
                "CachedMethods": {"Quantity": 2, "Items": ["HEAD", "GET"]},
            },
        ),
        "SmoothStreaming": template.get("SmoothStreaming", False),
        "Compress": template.get("Compress", True),
        "LambdaFunctionAssociations": template.get(
            "LambdaFunctionAssociations", {"Quantity": 0}
        ),
        "FunctionAssociations": template.get(
            "FunctionAssociations", {"Quantity": 0}
        ),
        "FieldLevelEncryptionId": template.get("FieldLevelEncryptionId", ""),
        "TrustedSigners": template.get(
            "TrustedSigners", {"Enabled": False, "Quantity": 0}
        ),
        "TrustedKeyGroups": template.get(
            "TrustedKeyGroups", {"Enabled": False, "Quantity": 0}
        ),
        "GrpcConfig": template.get("GrpcConfig", {"Enabled": False}),
    }
    if template.get("CachePolicyId"):
        behavior["CachePolicyId"] = template["CachePolicyId"]
    if template.get("OriginRequestPolicyId"):
        behavior["OriginRequestPolicyId"] = template["OriginRequestPolicyId"]
    if template.get("ResponseHeadersPolicyId"):
        behavior["ResponseHeadersPolicyId"] = template["ResponseHeadersPolicyId"]
    return behavior


def ensure_cloudfront_aws_context_origin(
    *,
    dist_id: str | None = None,
    bucket: str | None = None,
) -> str | None:
    """Ensure shared CF has origin ``s3-aws-context`` for the aws-context bucket."""
    from botocore.exceptions import ClientError

    distribution_id = (
        dist_id
        or config.get("cloudfront_distribution_id")
        or SHARED_CLOUDFRONT_DISTRIBUTION_ID
    )
    bucket_name = (bucket or s3_bucket or "").strip()
    if not bucket_name:
        bucket_name = f"storage-for-aws-context-{accountId}-{region}"
    origin_id = AWS_CONTEXT_CF_ORIGIN_ID
    region_name = bedrock_region or region or "us-west-2"
    origin_domain = f"{bucket_name}.s3.{region_name}.amazonaws.com"
    # Only aws-context prefix — do NOT use ``*/documents/*``.
    # That pattern also matched ``docs/rag-managed-kb/.../documents/...`` and
    # routed those objects to the aws-context bucket → CloudFront 403.
    path_patterns = [
        "docs/aws-context/*",
    ]

    cf_client = boto3.client("cloudfront", region_name=region)
    try:
        resp = cf_client.get_distribution_config(Id=distribution_id)
    except ClientError as e:
        logger.warning("CloudFront %s not found: %s", distribution_id, e)
        return None

    etag = resp["ETag"]
    cfg = resp["DistributionConfig"]
    origins = cfg.setdefault("Origins", {"Quantity": 0, "Items": []})
    items = origins.setdefault("Items", [])
    default_behavior = cfg.get("DefaultCacheBehavior") or {}

    # Reuse OAI from an existing S3 origin when present.
    oai_path = ""
    for origin in items:
        oai_path = (
            (origin.get("S3OriginConfig") or {}).get("OriginAccessIdentity") or ""
        ).strip()
        if oai_path:
            break
    if not oai_path:
        logger.warning(
            "CloudFront %s has no S3 OAI; cannot attach %s safely",
            distribution_id,
            origin_id,
        )
        return f"https://{cf_client.get_distribution(Id=distribution_id)['Distribution']['DomainName']}"

    existing = next((o for o in items if o.get("Id") == origin_id), None)
    changed = False
    if existing:
        if existing.get("DomainName") != origin_domain:
            existing["DomainName"] = origin_domain
            existing["S3OriginConfig"] = {
                "OriginAccessIdentity": oai_path,
                "OriginReadTimeout": 30,
            }
            changed = True
            logger.info("Updated CloudFront origin %s → %s", origin_id, origin_domain)
    else:
        items.append(
            {
                "Id": origin_id,
                "DomainName": origin_domain,
                "OriginPath": "",
                "CustomHeaders": {"Quantity": 0},
                "S3OriginConfig": {
                    "OriginAccessIdentity": oai_path,
                    "OriginReadTimeout": 30,
                },
                "ConnectionAttempts": 3,
                "ConnectionTimeout": 10,
                "OriginShield": {"Enabled": False},
                "OriginAccessControlId": "",
            }
        )
        changed = True
        logger.info("Added CloudFront origin %s → %s", origin_id, origin_domain)

    origins["Quantity"] = len(items)

    cache = cfg.setdefault("CacheBehaviors", {"Quantity": 0, "Items": []})
    behaviors = cache.setdefault("Items", [])
    for pattern in path_patterns:
        match = next(
            (b for b in behaviors if b.get("PathPattern") == pattern), None
        )
        if match:
            if match.get("TargetOriginId") != origin_id:
                match["TargetOriginId"] = origin_id
                changed = True
            continue
        behaviors.append(
            _cf_behavior_for_origin(origin_id, pattern, default_behavior)
        )
        changed = True
        logger.info(
            "Added CloudFront cache behavior %s → %s", pattern, origin_id
        )
    cache["Quantity"] = len(behaviors)
    # CloudFront matches more-specific patterns first when ordered;
    # keep aws-context behaviors ahead of any catch-alls.
    behaviors.sort(
        key=lambda b: (
            0 if (b.get("PathPattern") or "").startswith("docs/") else 1,
            b.get("PathPattern") or "",
        )
    )

    if changed:
        cf_client.update_distribution(
            Id=distribution_id,
            IfMatch=etag,
            DistributionConfig=cfg,
        )
        logger.info("Updated CloudFront distribution %s", distribution_id)

    # Bucket policy: allow the shared OAI to read this bucket.
    oai_id = oai_path.rsplit("/", 1)[-1]
    s3_client = boto3.client("s3", region_name=region_name)
    policy_doc = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "AllowCloudFrontAccess",
                "Effect": "Allow",
                "Principal": {
                    "AWS": (
                        "arn:aws:iam::cloudfront:user/"
                        f"CloudFront Origin Access Identity {oai_id}"
                    )
                },
                "Action": "s3:GetObject",
                "Resource": [f"arn:aws:s3:::{bucket_name}/*"],
            }
        ],
    }
    try:
        s3_client.put_bucket_policy(
            Bucket=bucket_name, Policy=json.dumps(policy_doc)
        )
        logger.info("Ensured OAI bucket policy on %s", bucket_name)
    except ClientError as e:
        logger.warning("Failed to set bucket policy on %s: %s", bucket_name, e)

    domain = cf_client.get_distribution(Id=distribution_id)["Distribution"][
        "DomainName"
    ]
    return f"https://{domain}"


def update_sharing_url():
    """Resolve sharing_url from shared CloudFront (E3JDPI9KDXGKCH) + aws-context origin."""
    try:
        dist_id = (
            config.get("cloudfront_distribution_id")
            or SHARED_CLOUDFRONT_DISTRIBUTION_ID
        )
        url = ensure_cloudfront_aws_context_origin(
            dist_id=dist_id, bucket=s3_bucket
        )
        if url:
            logger.info("sharing_url found: %s", url)
            return _persist_sharing_config(url, dist_id)

        # Fallback: match by origin id or bucket domain.
        cf_client = boto3.client("cloudfront", region_name=region)
        target_origin_ids = {
            AWS_CONTEXT_CF_ORIGIN_ID,
            f"s3-{projectName}",
            "s3-agent-skills",
            "s3-rag-managed-kb",
        }
        bucket_domain_prefix = f"{s3_bucket}.s3." if s3_bucket else ""
        paginator = cf_client.get_paginator("list_distributions")
        for page in paginator.paginate():
            for dist in page.get("DistributionList", {}).get("Items", []):
                for origin in dist.get("Origins", {}).get("Items", []):
                    oid = origin.get("Id") or ""
                    domain_name = origin.get("DomainName") or ""
                    if oid in target_origin_ids or (
                        bucket_domain_prefix
                        and domain_name.startswith(bucket_domain_prefix)
                    ):
                        url = f"https://{dist['DomainName']}"
                        logger.info("sharing_url found: %s (origin=%s)", url, oid)
                        return _persist_sharing_config(url, dist.get("Id"))

        logger.warning(
            "CloudFront distribution for aws-context sharing_url not found "
            "(tried %s / origins %s)",
            dist_id,
            sorted(target_origin_ids),
        )
    except Exception:
        logger.info("Failed to look up sharing_url: %s", traceback.format_exc())
    return ""


if not sharing_url:
    sharing_url = update_sharing_url()
else:
    # Keep module global aligned if config already has sharing_url.
    sharing_url = str(sharing_url).rstrip("/")

def update_rag_info():
    knowledge_base_id = None
    data_source_id = None
    try: 
        client = boto3.client(
            service_name='bedrock-agent',
            region_name=region
        )

        response = client.list_knowledge_bases(
            maxResults=50
        )
        logger.info(f"(list_knowledge_bases) response: {response}")
        
        knowledge_base_name = (
            config.get("knowledge_base_name")
            or "aws-context-managed-kb"
        )
        if "knowledgeBaseSummaries" in response:
            summaries = response["knowledgeBaseSummaries"]
            for summary in summaries:
                if summary["name"] == knowledge_base_name:
                    knowledge_base_id = summary["knowledgeBaseId"]
                    logger.info(f"knowledge_base_id: {knowledge_base_id}")

        if not knowledge_base_id:
            logger.warning(f"Knowledge Base not found: {knowledge_base_name}")
            return knowledge_base_id, data_source_id

        if not s3_bucket:
            logger.warning(f"s3_bucket is not configured, skipping data source lookup")
            return knowledge_base_id, data_source_id

        response = client.list_data_sources(
            knowledgeBaseId=knowledge_base_id,
            maxResults=10
        )        
        logger.info(f"(list_data_sources) response: {response}")
        
        preferred_ds_names = {
            "aws-context-managed-kb-s3",
            sanitize_data_source_name(s3_bucket),
            sanitize_data_source_name(f"{projectName}-s3"),
        }
        if 'dataSourceSummaries' in response:
            for data_source in response['dataSourceSummaries']:
                logger.info(f"data_source: {data_source}")
                if data_source.get('name') in preferred_ds_names:
                    data_source_id = data_source['dataSourceId']
                    logger.info(f"data_source_id: {data_source_id}")
                    break    
        
        # save config
        config['knowledge_base_id'] = knowledge_base_id
        config['knowledge_base_name'] = knowledge_base_name
        config['data_source_id'] = data_source_id
        config['s3_bucket'] = s3_bucket
        config['region'] = region
        config['projectName'] = projectName
        config['accountId'] = accountId
        with open(config_path, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2)

    except Exception:
        err_msg = traceback.format_exc()
        logger.info(f"error message: {err_msg}")

    return knowledge_base_id, data_source_id

if not knowledge_base_id or not data_source_id:
    knowledge_base_id, data_source_id = update_rag_info()

def sync_data_source():
    """Start a Knowledge Base ingestion job for the configured data source."""
    global knowledge_base_id, data_source_id
    if not knowledge_base_id or not data_source_id:
        knowledge_base_id, data_source_id = update_rag_info()
    if not knowledge_base_id or not data_source_id:
        logger.error("knowledge_base_id or data_source_id is not configured")
        return None

    try:
        bedrock_client = boto3.client(
            service_name='bedrock-agent',
            region_name=region
        )
        response = bedrock_client.start_ingestion_job(
            knowledgeBaseId=knowledge_base_id,
            dataSourceId=data_source_id
        )
        logger.info(f"(start_ingestion_job) response: {response}")
        job = response.get("ingestionJob", {})
        return {
            "ingestion_job_id": job.get("ingestionJobId"),
            "status": job.get("status"),
        }
    except Exception:
        err_msg = traceback.format_exc()
        logger.info(f"error message: {err_msg}")
        return None


ACTIVE_INGESTION_STATUSES = ("STARTING", "IN_PROGRESS")


def get_active_ingestion_job() -> dict | None:
    """Return an in-flight ingestion job if Knowledge Base sync is already running."""
    global knowledge_base_id, data_source_id
    if not knowledge_base_id or not data_source_id:
        knowledge_base_id, data_source_id = update_rag_info()
    if not knowledge_base_id or not data_source_id:
        logger.error("knowledge_base_id or data_source_id is not configured")
        return None

    try:
        bedrock_client = boto3.client(
            service_name="bedrock-agent",
            region_name=region,
        )
        for status in ACTIVE_INGESTION_STATUSES:
            response = bedrock_client.list_ingestion_jobs(
                knowledgeBaseId=knowledge_base_id,
                dataSourceId=data_source_id,
                filters=[
                    {
                        "attribute": "STATUS",
                        "operator": "EQ",
                        "values": [status],
                    }
                ],
                maxResults=1,
                sortBy={
                    "attribute": "STARTED_AT",
                    "order": "DESCENDING",
                },
            )
            summaries = response.get("ingestionJobSummaries") or []
            if not summaries:
                continue
            job = summaries[0]
            return {
                "ingestion_job_id": job.get("ingestionJobId"),
                "status": job.get("status"),
                "started_at": str(job["startedAt"]) if job.get("startedAt") else None,
            }
        return None
    except Exception:
        logger.error("Error listing ingestion jobs: %s", traceback.format_exc())
        raise


def docs_s3_prefix(project: str | None = None) -> str:
    name = (project or projectName or "").strip().strip("/")
    if not name:
        name = "default"
    return f"docs/{name}"


def upload_to_s3(
    file_bytes: bytes,
    file_name: str,
    user_id: str | None = None,
) -> dict | None:
    """Upload a file to S3 under docs/{projectName}/ (or images/) and return metadata."""
    from urllib import parse

    bucket = ensure_s3_bucket()
    if not bucket:
        logger.error("s3_bucket is not configured")
        return None

    try:
        s3_client = boto3.client(service_name="s3", region_name=bedrock_region)
        content_type = get_contents_type(file_name)
        logger.info("content_type: %s", content_type)

        prefix = (
            "images"
            if isinstance(content_type, str) and content_type.startswith("image/")
            else docs_s3_prefix()
        )
        user_segment = sanitize_user_path_segment(user_id)
        if user_segment:
            s3_key = f"{prefix}/{user_segment}/{file_name}"
            relative_url_path = f"{prefix}/{parse.quote(user_segment)}/{parse.quote(file_name)}"
        else:
            s3_key = f"{prefix}/{file_name}"
            relative_url_path = f"{prefix}/{parse.quote(file_name)}"
        user_meta = {"content_type": content_type}

        put_params = {
            "Bucket": bucket,
            "Key": s3_key,
            "Metadata": user_meta,
            "Body": file_bytes,
        }
        if content_type and content_type != "no info":
            put_params["ContentType"] = content_type
        if content_type == "application/pdf":
            put_params["ContentDisposition"] = "inline"

        response = s3_client.put_object(**put_params)
        logger.info("upload response: %s", response)

        url = None
        if s3_key:
            url = generate_presigned_get(s3_bucket, s3_key) or (
                f"{sharing_url.rstrip('/')}/{relative_url_path}"
                if sharing_url
                else None
            )

        return {
            "file_name": file_name,
            "s3_key": s3_key,
            "content_type": content_type,
            "url": url,
        }
    except Exception:
        logger.error("Error uploading to S3: %s", traceback.format_exc())
        return None


def _s3_client_for_presign():
    """S3 client for browser-safe regional, virtual-hosted_presigned URLs.

    Prefer ``https://{bucket}.s3.{region}.amazonaws.com/...`` via SigV4 so
    browsers do not follow a TemporaryRedirect that breaks the signature.
    """
    from botocore.config import Config

    region_name = bedrock_region or region or "us-west-2"
    return boto3.client(
        service_name="s3",
        region_name=region_name,
        endpoint_url=f"https://s3.{region_name}.amazonaws.com",
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "virtual"},
        ),
    )


def _presign_expires_in(requested: int = 3600) -> int:
    """Cap GET expiry by the remaining lifetime of temporary AWS credentials."""
    expires = max(60, int(requested))
    try:
        creds = _s3_client_for_presign()._request_signer._credentials
        expiry = getattr(creds, "_expiry_time", None)
        if expiry is None:
            return expires
        from datetime import datetime, timezone

        if getattr(expiry, "tzinfo", None) is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        remaining = int((expiry - datetime.now(timezone.utc)).total_seconds()) - 30
        if remaining > 0:
            expires = min(expires, remaining)
    except Exception:
        logger.debug("could not read credential expiry for_presign", exc_info=True)
    return max(60, expires)


def generate_presigned_get(
    bucket: str | None,
    key: str | None,
    *,
    expires_in: int = 3600,
    inline: bool = True,
    file_name: str | None = None,
) -> str | None:
    """Return a short-lived S3 GET URL for browser open/download, or None."""
    from urllib.parse import quote

    b = (bucket or "").strip()
    k = (key or "").lstrip("/")
    if not b or not k:
        return None
    name = (
        (file_name or os.path.basename(k) or "download")
        .replace('"', "")
        .replace("\r", "")
        .replace("\n", "")
    )
    ascii_name = name.encode("ascii", "ignore").decode("ascii").strip(" .") or "download"
    disposition = (
        f'inline; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(name)}'
        if inline
        else f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(name)}'
    )
    try:
        client = _s3_client_for_presign()
        params: dict = {
            "Bucket": b,
            "Key": k,
            "ResponseContentDisposition": disposition,
        }
        content_type = get_contents_type(name)
        if content_type and content_type != "no info":
            params["ResponseContentType"] = content_type
        return client.generate_presigned_url(
            ClientMethod="get_object",
            Params=params,
            ExpiresIn=_presign_expires_in(expires_in),
            HttpMethod="GET",
        )
    except Exception:
        logger.warning(
            "presigned GET failed for s3://%s/%s", b, k, exc_info=True
        )
        return None


def generate_presigned_get_for_s3_uri(
    uri: str | None,
    *,
    expires_in: int = 3600,
    inline: bool = True,
) -> str | None:
    """Presign ``s3://bucket/key`` (or return None if not an s3 URI)."""
    if not uri or not isinstance(uri, str):
        return None
    u = uri.strip()
    if not u.startswith("s3://"):
        return None
    rest = u[5:]
    slash = rest.find("/")
    if slash < 0:
        return None
    bucket = rest[:slash]
    key = rest[slash + 1 :]
    if not key:
        return None
    return generate_presigned_get(
        bucket, key, expires_in=expires_in, inline=inline
    )
