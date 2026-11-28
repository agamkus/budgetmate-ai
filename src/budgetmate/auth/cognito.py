"""Cognito OAuth configuration for the AgentCore Gateway.

The configuration created for a gateway is saved to ``.state/cognito_config.json`` so
re-running a notebook reuses the existing user pool instead of creating a new one.
"""

from __future__ import annotations

from typing import Any

import boto3

from budgetmate.config import get_region, load_state, save_state, state_path

COGNITO_CONFIG_NAME = "cognito_config.json"


def save_cognito_config(cognito_result: dict[str, Any], gateway_name: str) -> None:
    """Persist the Cognito authorizer and client info for a gateway."""
    config = {
        "gateway_name": gateway_name,
        "authorizer_config": cognito_result["authorizer_config"],
        "client_info": cognito_result["client_info"],
    }
    path = save_state(COGNITO_CONFIG_NAME, config)
    print(f"Cognito config saved to {path}")


def load_cognito_config(gateway_name: str) -> dict[str, Any] | None:
    """Return the saved Cognito config for ``gateway_name``, or None if there is none."""
    try:
        config = load_state(COGNITO_CONFIG_NAME)
    except (OSError, ValueError) as e:
        print(f"WARNING: Error loading Cognito config from {state_path(COGNITO_CONFIG_NAME)}: {e}")
        return None

    if not config or config.get("gateway_name") != gateway_name:
        return None

    print(f"Loaded existing Cognito config for {gateway_name}")
    return {
        "authorizer_config": config["authorizer_config"],
        "client_info": config["client_info"],
    }


def ensure_user_password_auth(client_id: str, user_pool_id: str, region: str | None = None) -> None:
    """Make sure the app client allows USER_PASSWORD_AUTH (used by the test user)."""
    cognito_client = boto3.client("cognito-idp", region_name=region or get_region())

    try:
        response = cognito_client.describe_user_pool_client(UserPoolId=user_pool_id, ClientId=client_id)
        current_flows = response["UserPoolClient"].get("ExplicitAuthFlows", [])

        if "ALLOW_USER_PASSWORD_AUTH" in current_flows:
            print("USER_PASSWORD_AUTH already enabled")
            return

        print("Enabling USER_PASSWORD_AUTH flow...")
        updated_flows = sorted(set(current_flows) | {"ALLOW_USER_PASSWORD_AUTH", "ALLOW_REFRESH_TOKEN_AUTH"})
        cognito_client.update_user_pool_client(
            UserPoolId=user_pool_id,
            ClientId=client_id,
            ExplicitAuthFlows=updated_flows,
        )
        print("USER_PASSWORD_AUTH flow enabled")
    except Exception as e:
        print(f"WARNING: Error updating auth flows: {e}")


def activate_oauth_client_credentials(client_info: dict[str, Any], region: str | None = None) -> None:
    """Enable the client_credentials OAuth flow that the Gateway authorizer requires."""
    cognito_client = boto3.client("cognito-idp", region_name=region or get_region())

    try:
        cognito_client.update_user_pool_client(
            UserPoolId=client_info["user_pool_id"],
            ClientId=client_info["client_id"],
            AllowedOAuthFlows=["client_credentials"],
            AllowedOAuthScopes=[client_info["scope"]],
            AllowedOAuthFlowsUserPoolClient=True,
        )
        print("Enabled client_credentials OAuth flow")
    except Exception as e:
        print(f"WARNING: Error enabling OAuth flow: {e}")
        raise


def setup_cognito_oauth(client: Any, gateway_name: str) -> dict[str, Any]:
    """Return Cognito OAuth config for the gateway, reusing a saved one when available.

    ``client`` is a ``GatewayClient`` from the AgentCore starter toolkit.
    """
    cognito_result = load_cognito_config(gateway_name)
    if cognito_result:
        # Re-apply the OAuth flow in case the client was modified outside this project.
        activate_oauth_client_credentials(cognito_result["client_info"])
        return cognito_result

    print("Creating new Cognito OAuth configuration...")
    cognito_result = client.create_oauth_authorizer_with_cognito(gateway_name)
    save_cognito_config(cognito_result, gateway_name)

    ensure_user_password_auth(
        cognito_result["client_info"]["client_id"],
        cognito_result["client_info"]["user_pool_id"],
    )
    activate_oauth_client_credentials(cognito_result["client_info"])
    return cognito_result
