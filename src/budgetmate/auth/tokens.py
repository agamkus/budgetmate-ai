"""Cognito user authentication for the BudgetMate test user."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os

import boto3

from budgetmate.auth.cognito import COGNITO_CONFIG_NAME
from budgetmate.config import get_region, load_state


def compute_secret_hash(username: str, client_id: str, client_secret: str) -> str:
    """Cognito SECRET_HASH: base64(HMAC-SHA256(client_secret, username + client_id))."""
    digest = hmac.new(
        client_secret.encode("utf-8"),
        (username + client_id).encode("utf-8"),
        digestmod=hashlib.sha256,
    ).digest()
    return base64.b64encode(digest).decode("utf-8")


def reauthenticate_user(client_id: str, username: str | None = None, password: str | None = None) -> str | None:
    """Sign the test user in with USER_PASSWORD_AUTH and return an access token.

    Credentials default to the COGNITO_TEST_USERNAME / COGNITO_TEST_PASSWORD environment
    variables so no password is stored in source. Returns None on any failure.
    """
    username = username or os.environ.get("COGNITO_TEST_USERNAME", "testuser")
    password = password or os.environ.get("COGNITO_TEST_PASSWORD")
    if not password:
        print("Authentication failed: set COGNITO_TEST_PASSWORD (or pass password=...)")
        return None

    try:
        config = load_state(COGNITO_CONFIG_NAME)
        if not config:
            print("Authentication failed: no Cognito config found. Run notebook 03 first.")
            return None

        secret_hash = compute_secret_hash(username, client_id, config["client_info"]["client_secret"])
        cognito_client = boto3.client("cognito-idp", region_name=get_region())
        response = cognito_client.initiate_auth(
            ClientId=client_id,
            AuthFlow="USER_PASSWORD_AUTH",
            AuthParameters={
                "USERNAME": username,
                "PASSWORD": password,
                "SECRET_HASH": secret_hash,
            },
        )
        return response["AuthenticationResult"]["AccessToken"]
    except Exception as e:
        print(f"Authentication failed: {e}")
        return None
