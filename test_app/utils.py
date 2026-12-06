"""Config helpers for the AWS Context test UI."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.json"

_config: Dict[str, Any] | None = None


def load_config(force: bool = False) -> Dict[str, Any]:
    global _config
    if _config is not None and not force:
        return _config
    if not CONFIG_PATH.exists():
        raise FileNotFoundError(
            f"config.json not found at {CONFIG_PATH}. Run installer.py first."
        )
    with CONFIG_PATH.open(encoding="utf-8") as f:
        _config = json.load(f)
    return _config


def require_installed(cfg: Dict[str, Any] | None = None) -> Dict[str, Any]:
    cfg = cfg or load_config(force=True)
    if cfg.get("deploymentStatus") == "uninstalled" or not cfg.get("agent_context_id"):
        raise RuntimeError(
            "AWS Context is not installed. Run `python installer.py` first."
        )
    return cfg
