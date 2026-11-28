"""Smoke test for the deployed BudgetMate AgentCore Gateway.

Reads the Gateway settings that notebook 03 saved in .state/gateway_info.json, gets an OAuth
token from Cognito (client-credentials flow), checks that every expected MCP tool is listed,
and calls each tool through the Gateway.

Usage:
    uv run python scripts/gateway_smoke_test.py

Exit status is 1 if any check fails.
"""

import argparse
import sys

from dotenv import load_dotenv

from budgetmate.config import load_state
from budgetmate.gateway.mcp import GatewayError, call_tool, list_tools, token_from_state, tool_json
from budgetmate.gateway.targets import tool_names

CHECKS = [
    ("StockQuote___getStockQuote", {"function": "GLOBAL_QUOTE", "symbol": "AAPL"},
     lambda r: "Global Quote" in r and r["Global Quote"].get("05. price"),
     lambda r: f"AAPL {r['Global Quote']['05. price']} ({r['Global Quote'].get('10. change percent')})"),
    ("ExchangeRate___getExchangeRates", {"base_currency": "USD"},
     lambda r: r.get("result") == "success" and "EUR" in r.get("conversion_rates", {}),
     lambda r: f"1 USD = {r['conversion_rates']['EUR']} EUR, {r['conversion_rates'].get('GBP')} GBP"),
    ("ExchangeRate___convertCurrency", {"from_currency": "USD", "to_currency": "EUR", "amount": 2000},
     lambda r: r.get("result") == "success" and r.get("conversion_result") is not None,
     lambda r: f"2000 USD = {r['conversion_result']} EUR (rate {r['conversion_rate']})"),
]


def main() -> int:
    argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter).parse_args()
    load_dotenv()
    gateway_info = load_state("gateway_info.json")
    if not gateway_info:
        print("ERROR: .state/gateway_info.json not found. Run notebook 03 first.")
        return 2

    url = gateway_info["mcp_endpoint"]
    print(f"Gateway: {gateway_info.get('gateway_name')} ({url})\n")
    results = {}

    try:
        token = token_from_state(gateway_info)
        results["OAuth token (client credentials)"] = True
        print("[PASS] OAuth token (client credentials)")
    except (GatewayError, KeyError) as e:
        print(f"[FAIL] OAuth token: {e}")
        return 1

    try:
        listed = set(list_tools(url, token))
    except GatewayError as e:
        print(f"[FAIL] tools/list: {e}")
        return 1
    missing = [name for name in tool_names() if name not in listed]
    results["tools/list"] = not missing
    print(f"[{'PASS' if not missing else 'FAIL'}] tools/list: {len(listed)} tools"
          + (f", missing {missing}" if missing else ""))

    for name, arguments, ok, describe in CHECKS:
        try:
            body = tool_json(call_tool(url, token, name, arguments))
            passed = bool(ok(body))
            detail = describe(body) if passed else str(body)[:200]
        except (GatewayError, ValueError, KeyError) as e:
            passed, detail = False, str(e)[:200]
        results[name] = passed
        print(f"[{'PASS' if passed else 'FAIL'}] {name}: {detail}")

    passed = sum(results.values())
    print(f"\n{passed}/{len(results)} checks passed")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
