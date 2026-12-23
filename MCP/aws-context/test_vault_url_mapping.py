"""Unit tests: vault + Documents URLs avoid CloudFront AccessDenied traps."""

from __future__ import annotations

import importlib.util
from pathlib import Path

_CLIENT_PATH = Path(__file__).resolve().parent / "context_client.py"
_SPEC = importlib.util.spec_from_file_location("aws_context_search_client", _CLIENT_PATH)
assert _SPEC and _SPEC.loader
_client = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_client)

CFG = {
    "sharing_url": "https://d2o5dvd6brbwot.cloudfront.net",
    "ob_docs_url": "https://vault.my-agentic-ai.click",
    "ob_note_s3_bucket": "storage-for-ob-note-262976740991-us-west-2",
    "ob_note_s3_prefix": "kyopark2014@gmail.com/vault/",
}

NOTE = "AI/Anthropic/claude-ai-mcp.md"
S3_URI = (
    "s3://storage-for-ob-note-262976740991-us-west-2/"
    f"kyopark2014@gmail.com/vault/{NOTE}"
)
BROKEN_CF = (
    "https://d2o5dvd6brbwot.cloudfront.net/"
    "kyopark2014%40gmail.com/vault/AI/Anthropic/claude-ai-mcp.md"
)

DOC_MD_S3 = (
    "s3://storage-for-aws-context-262976740991-us-west-2/"
    "ksdyb/documents/markdown/policy.md"
)
DOC_ORIGINAL_S3 = (
    "s3://storage-for-aws-context-262976740991-us-west-2/"
    "ksdyb/documents/docs/policy.pdf"
)


def test_vault_s3_uri_maps_to_note_viewer():
    url = _client._s3_uri_to_http(S3_URI, CFG["sharing_url"], cfg=CFG)
    assert url is not None
    assert url.startswith("https://vault.my-agentic-ai.click/?note=")
    assert "claude-ai-mcp.md" in url
    assert "cloudfront.net" not in url


def test_broken_cloudfront_vault_url_is_rewritten():
    url = _client._s3_uri_to_http(BROKEN_CF, CFG["sharing_url"], cfg=CFG)
    assert url is not None
    assert url.startswith("https://vault.my-agentic-ai.click/?note=")
    assert "cloudfront.net" not in url
    assert "AI/Anthropic/claude-ai-mcp.md" in url or "claude-ai-mcp.md" in url


def test_documents_markdown_s3_maps_to_api_viewer():
    url = _client._s3_uri_to_http(DOC_MD_S3, CFG["sharing_url"], cfg=CFG)
    assert (
        url
        == "https://d2o5dvd6brbwot.cloudfront.net/api/documents/policy.md/markdown"
    )


def test_documents_original_docs_maps_to_pdf_viewer():
    url = _client._s3_uri_to_http(DOC_ORIGINAL_S3, CFG["sharing_url"], cfg=CFG)
    assert (
        url
        == "https://d2o5dvd6brbwot.cloudfront.net/api/documents/policy.pdf/pdf"
    )


if __name__ == "__main__":
    test_vault_s3_uri_maps_to_note_viewer()
    test_broken_cloudfront_vault_url_is_rewritten()
    test_documents_markdown_s3_maps_to_api_viewer()
    test_documents_original_docs_maps_to_pdf_viewer()
    print("ok")
