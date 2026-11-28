"""Project-wide settings and file locations for BudgetMate AI.

Every value can be overridden with an environment variable, so the same code runs
locally, in notebooks, and in CI without edits.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

PACKAGE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE_DIR.parents[1]
SPECS_DIR = PACKAGE_DIR / "gateway" / "openapi"

# Generated, account-specific deployment state (IDs, ARNs, OAuth secrets). Git-ignored.
STATE_DIR = Path(os.environ.get("BUDGETMATE_STATE_DIR", PROJECT_ROOT / ".state"))

DEFAULT_REGION = "us-east-1"
DEFAULT_MODEL_ID = "openai.gpt-oss-120b-1:0"


def get_region() -> str:
    """AWS region from AWS_REGION / AWS_DEFAULT_REGION, falling back to us-east-1."""
    return os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or DEFAULT_REGION


def get_model_id() -> str:
    """Amazon Bedrock model ID from MODEL_ID, falling back to the project default."""
    return os.environ.get("MODEL_ID") or DEFAULT_MODEL_ID


def state_path(name: str) -> Path:
    """Path of a state file inside STATE_DIR (the directory is created if needed)."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    return STATE_DIR / name


def load_state(name: str) -> dict[str, Any] | None:
    """Load a JSON state file, or return None if it does not exist or is empty."""
    path = state_path(name)
    if not path.exists() or path.stat().st_size == 0:
        return None
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def save_state(name: str, data: dict[str, Any]) -> Path:
    """Write a JSON state file and return its path."""
    path = state_path(name)
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    return path
