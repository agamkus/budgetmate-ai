"""Create (or update) the BudgetMate Gateway targets and their API-key credential providers.

Every function is idempotent: running notebook 03 again updates the existing credential
providers and targets instead of failing or creating duplicates. The boto3
``bedrock-agentcore-control`` client is passed in so the logic can be tested offline.

The AgentCore starter toolkit's ``create_mcp_gateway_target`` cannot set a credential prefix,
which ExchangeRate-API needs (``Authorization: Bearer <key>``), so targets are created with the
AgentCore control-plane API directly.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from budgetmate.gateway.specs import list_operations, load_openapi_spec


@dataclass(frozen=True)
class TargetSpec:
    """One Gateway target: an OpenAPI spec plus where the Gateway puts its API key."""

    name: str                      # target name; tools are exposed as <name>___<operationId>
    spec_file: str                 # file in src/budgetmate/gateway/openapi/
    api_key_env: str               # environment variable holding the API key
    credential_location: str       # "QUERY_PARAMETER" or "HEADER"
    credential_parameter_name: str
    credential_prefix: str | None  # e.g. "Bearer " (with the trailing space) for bearer tokens
    description: str


TARGETS: tuple[TargetSpec, ...] = (
    TargetSpec("StockQuote", "stockquote.json", "ALPHAVANTAGE_API_KEY",
               "QUERY_PARAMETER", "apikey", None, "Alpha Vantage stock quotes"),
    TargetSpec("ExchangeRate", "exchangerate.json", "EXCHANGERATE_API_KEY",
               "HEADER", "Authorization", "Bearer ", "ExchangeRate-API exchange rates and conversions"),
)

READY, FAILED_STATUSES = "READY", {"FAILED", "UPDATE_UNSUCCESSFUL", "SYNCHRONIZE_UNSUCCESSFUL"}


def tool_names(targets: tuple[TargetSpec, ...] = TARGETS) -> list[str]:
    """MCP tool names the Gateway exposes for the targets, e.g. ``StockQuote___getStockQuote``."""
    return [f"{t.name}___{op}" for t in targets for op in list_operations(load_openapi_spec(t.spec_file))]


def provider_name(gateway_name: str, target: TargetSpec) -> str:
    """Stable credential-provider name, so re-runs find and update the same provider."""
    return f"{gateway_name}-{target.name}-ApiKey"


def _paginate(call: Callable[..., dict[str, Any]], **kwargs: Any) -> list[dict[str, Any]]:
    items, token = [], None
    while True:
        page = call(**kwargs, **({"nextToken": token} if token else {}))
        items += page.get("items", [])
        token = page.get("nextToken")
        if not token:
            return items


def find_gateway(control: Any, name: str) -> dict[str, Any] | None:
    """Full ``get_gateway`` output for the gateway called ``name``, or None."""
    match = next((g for g in _paginate(control.list_gateways) if g.get("name") == name), None)
    return control.get_gateway(gatewayIdentifier=match["gatewayId"]) if match else None


def ensure_api_key_provider(control: Any, name: str, api_key: str) -> str:
    """Create the API-key credential provider, or update its key if it exists; return its ARN."""
    if not api_key:
        raise ValueError(f"No API key provided for credential provider {name!r}")
    try:
        control.get_api_key_credential_provider(name=name)
        response = control.update_api_key_credential_provider(name=name, apiKey=api_key)
    except control.exceptions.ResourceNotFoundException:
        response = control.create_api_key_credential_provider(name=name, apiKey=api_key)
    return response["credentialProviderArn"]


def target_configuration(target: TargetSpec, provider_arn: str) -> dict[str, Any]:
    """``targetConfiguration`` and ``credentialProviderConfigurations`` for a target."""
    api_key_provider = {
        "providerArn": provider_arn,
        "credentialLocation": target.credential_location,
        "credentialParameterName": target.credential_parameter_name,
    }
    if target.credential_prefix:
        api_key_provider["credentialPrefix"] = target.credential_prefix
    return {
        "targetConfiguration": {"mcp": {"openApiSchema": {
            "inlinePayload": json.dumps(load_openapi_spec(target.spec_file))}}},
        "credentialProviderConfigurations": [{
            "credentialProviderType": "API_KEY",
            "credentialProvider": {"apiKeyCredentialProvider": api_key_provider},
        }],
    }


def ensure_target(control: Any, gateway_id: str, target: TargetSpec, provider_arn: str) -> dict[str, Any]:
    """Create the target, or update it in place if one with the same name exists."""
    request = {"gatewayIdentifier": gateway_id, "name": target.name, "description": target.description,
               **target_configuration(target, provider_arn)}
    existing = next((t for t in _paginate(control.list_gateway_targets, gatewayIdentifier=gateway_id)
                     if t.get("name") == target.name), None)
    if existing:
        return control.update_gateway_target(targetId=existing["targetId"], **request)
    return control.create_gateway_target(**request)


def wait_for_targets(control: Any, gateway_id: str, target_ids: list[str], attempts: int = 30,
                     delay_seconds: float = 5, sleep: Callable[[float], None] = time.sleep) -> dict[str, str]:
    """Wait until every target is READY; raise if one fails or the wait times out."""
    statuses: dict[str, str] = {}
    for _ in range(attempts):
        for target_id in target_ids:
            target = control.get_gateway_target(gatewayIdentifier=gateway_id, targetId=target_id)
            statuses[target["name"]] = target["status"]
            if target["status"] in FAILED_STATUSES:
                raise RuntimeError(f"Target {target['name']} is {target['status']}: {target.get('statusReasons')}")
        if all(s == READY for s in statuses.values()):
            return statuses
        sleep(delay_seconds)
    raise TimeoutError(f"Targets not READY after waiting: {statuses}")


def ensure_targets(control: Any, gateway_id: str, gateway_name: str,
                   env: Mapping[str, str] | None = None, targets: tuple[TargetSpec, ...] = TARGETS,
                   wait: bool = True, log: Callable[[str], None] = print) -> list[dict[str, Any]]:
    """Create or update every BudgetMate target (and credential provider) on a gateway."""
    env = os.environ if env is None else env
    missing = [t.api_key_env for t in targets if not env.get(t.api_key_env)]
    if missing:
        raise ValueError(f"Missing API keys: {', '.join(missing)} (set them in .env)")

    results = []
    for target in targets:
        arn = ensure_api_key_provider(control, provider_name(gateway_name, target), env[target.api_key_env])
        result = ensure_target(control, gateway_id, target, arn)
        log(f"Target {target.name}: {result.get('status', '?')} (key sent as {target.credential_location} "
            f"'{target.credential_parameter_name}'{' with prefix ' + repr(target.credential_prefix) if target.credential_prefix else ''})")
        results.append(result)
    if wait:
        statuses = wait_for_targets(control, gateway_id, [r["targetId"] for r in results])
        log(f"All targets ready: {statuses}")
    return results
