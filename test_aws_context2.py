#!/usr/bin/env python3
"""Manual smoke tests for AWS Context (search-context client).

Run from repo:
  cd aws-context && python3 test_aws_context.py
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CLIENT_DIR = ROOT / "MCP" / "search-context"
if str(CLIENT_DIR) not in sys.path:
    sys.path.insert(0, str(CLIENT_DIR))

import context_client as ctx  # noqa: E402


QUERY = "보일러 에러 코드?"


def test_agentic_retrieve_insurance_features() -> dict:
    """Call AgenticRetrieve with the insurance-features query and print summary."""
    print(f"calling agentic_retrieve: {QUERY!r}")
    t0 = time.time()
    out = ctx.agentic_retrieve(QUERY)
    elapsed = time.time() - t0

    assert out.get("ok") is True, out
    citations = out.get("citations") or []
    retrieved = out.get("retrievedContext") or []
    answer = out.get("answer") or ""

    print(f"elapsed_sec={elapsed:.1f}")
    print(
        f"ok={out.get('ok')} "
        f"citationCount={out.get('citationCount', len(citations))} "
        f"retrievedCount={out.get('retrievedCount', len(retrieved))}"
    )
    print(f"payload_bytes={len(json.dumps(out, ensure_ascii=False))}")
    print("--- answer ---")
    print(answer)
    print("--- citations ---")
    print(json.dumps(citations, ensure_ascii=False, indent=2))
    print("--- retrievedContext (documentId + text) ---")
    for i, doc in enumerate(retrieved):
        text = doc.get("text") or ""
        print(f"[{i}] documentId={doc.get('documentId')}")
        print(f"    text={text}")

    assert answer.strip(), "expected non-empty answer"
    assert citations or retrieved, "expected citations or retrievedContext"
    return out


def main() -> int:
    try:
        test_agentic_retrieve_insurance_features()
    except Exception as exc:
        print(f"FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
