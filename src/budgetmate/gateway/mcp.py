"""Minimal MCP-over-HTTP client for calling the BudgetMate Gateway from notebooks and scripts.

The Gateway speaks JSON-RPC 2.0 (``tools/list``, ``tools/call``) and requires an OAuth access
token from Cognito (client-credentials flow).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import requests


class GatewayError(RuntimeError):
    """The Gateway returned an HTTP or JSON-RPC error."""


def _post(post: Callable[..., Any] | None, url: str, **kwargs: Any) -> Any:
    """POST with ``requests`` (looked up at call time); network errors become GatewayError."""
    try:
        return (post or requests.post)(url, **kwargs)
    except requests.RequestException as e:
        raise GatewayError(f"Request to {url} failed: {e}") from e


def get_access_token(token_endpoint: str, client_id: str, client_secret: str, scope: str,
                     post: Callable[..., Any] | None = None, timeout: float = 15) -> str:
    """Client-credentials access token for the Gateway."""
    response = _post(post, token_endpoint,
                     data={"grant_type": "client_credentials", "client_id": client_id,
                           "client_secret": client_secret, "scope": scope},
                     headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=timeout)
    if response.status_code != 200:
        raise GatewayError(f"Token request failed ({response.status_code}): {response.text[:200]}")
    return response.json()["access_token"]


def token_from_state(gateway_info: dict[str, Any], post: Callable[..., Any] | None = None) -> str:
    """Access token using the values notebook 03 saves in ``.state/gateway_info.json``."""
    return get_access_token(gateway_info["token_endpoint"], gateway_info["oauth_client_id"],
                            gateway_info["oauth_client_secret"], gateway_info["oauth_scope"], post=post)


def mcp_request(url: str, token: str, method: str, params: dict[str, Any] | None = None,
                request_id: str = "budgetmate", post: Callable[..., Any] | None = None,
                timeout: float = 60) -> dict[str, Any]:
    """Send one JSON-RPC request to the Gateway and return its ``result``."""
    response = _post(post, url, headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                     json={"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}},
                     timeout=timeout)
    if response.status_code != 200:
        raise GatewayError(f"{method} failed ({response.status_code}): {response.text[:300]}")
    body = response.json()
    if "error" in body:
        raise GatewayError(f"{method} error: {body['error']}")
    return body.get("result", {})


def list_tools(url: str, token: str, post: Callable[..., Any] | None = None) -> list[str]:
    """Names of all tools on the Gateway (follows ``nextCursor`` pagination)."""
    names, cursor = [], None
    while True:
        result = mcp_request(url, token, "tools/list", {"cursor": cursor} if cursor else {}, "list-tools", post)
        names += [t["name"] for t in result.get("tools", [])]
        cursor = result.get("nextCursor")
        if not cursor:
            return names


def call_tool(url: str, token: str, name: str, arguments: dict[str, Any],
              post: Callable[..., Any] | None = None) -> dict[str, Any]:
    """Call one tool; raise GatewayError if the tool reports an error."""
    result = mcp_request(url, token, "tools/call", {"name": name, "arguments": arguments}, f"call-{name}", post)
    if result.get("isError"):
        raise GatewayError(f"{name} returned an error: {tool_text(result)[:300]}")
    return result


def tool_text(result: dict[str, Any]) -> str:
    """Text content of a ``tools/call`` result."""
    return "\n".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")


def tool_json(result: dict[str, Any]) -> Any:
    """``tools/call`` result text parsed as JSON (the APIs here return JSON bodies)."""
    return json.loads(tool_text(result))
