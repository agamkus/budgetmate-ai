"""OpenAPI specs for the external finance APIs exposed through the AgentCore Gateway."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from typing import Any

from budgetmate.config import SPECS_DIR

# Environment variable holding the API key for each Gateway target.
REQUIRED_API_KEYS: tuple[str, ...] = (
    "ALPHAVANTAGE_API_KEY",
    "EXCHANGERATE_API_KEY",
)

# spec file -> environment variable with its API key
SPEC_FILES: dict[str, str] = {
    "stockquote.json": "ALPHAVANTAGE_API_KEY",
    "exchangerate.json": "EXCHANGERATE_API_KEY",
}


def load_openapi_spec(filename: str) -> dict[str, Any]:
    """Load one of the bundled OpenAPI specs by file name (e.g. ``"stockquote.json"``)."""
    path = SPECS_DIR / filename
    if not path.is_file():
        raise FileNotFoundError(f"Unknown OpenAPI spec {filename!r}; available: {sorted(SPEC_FILES)}")
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def list_operations(spec: Mapping[str, Any]) -> list[str]:
    """Return the operationIds defined in a spec, in file order."""
    return [
        details["operationId"]
        for methods in spec.get("paths", {}).values()
        for details in methods.values()
        if isinstance(details, dict) and "operationId" in details
    ]


def missing_api_keys(env: Mapping[str, str] | None = None) -> list[str]:
    """Names of required API key variables that are unset or empty."""
    env = os.environ if env is None else env
    return [name for name in REQUIRED_API_KEYS if not env.get(name)]
