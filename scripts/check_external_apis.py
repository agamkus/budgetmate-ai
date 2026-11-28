"""Call the external finance APIs directly, bypassing the AgentCore Gateway.

Useful for telling apart problems with an API key or provider from problems in the
Gateway configuration. Keys are read from the environment (or a .env file).

Usage:
    uv run python scripts/check_external_apis.py
"""

import argparse
import os
import sys
from typing import Any, Dict, Optional

import requests
from dotenv import load_dotenv


class DirectAPITester:
    """Test external APIs directly"""

    def __init__(self):
        load_dotenv()
        self.api_keys = {
            name: os.environ.get(name, "")
            for name in ("EXCHANGERATE_API_KEY", "ALPHAVANTAGE_API_KEY")
        }

    def _key(self, name: str) -> Optional[str]:
        """Return the API key, or None (with a message) if it is unset or still the placeholder."""
        key = self.api_keys.get(name, "").strip()
        if not key or key == "your-key-here":
            print(f"SKIPPED: {name} is not set in .env (see docs/implementation-guide.md, step 0.2)")
            return None
        return key

    def test_currency_api(self, from_currency: str = "USD", to_currency: str = "EUR",
                          amount: float = 2000) -> Optional[Dict[str, Any]]:
        """Test ExchangeRate-API the same way the Gateway calls it (Authorization: Bearer header)."""
        print(f"Testing Currency API: {amount:g} {from_currency} -> {to_currency}")
        api_key = self._key("EXCHANGERATE_API_KEY")
        if not api_key:
            return None

        url = f"https://v6.exchangerate-api.com/v6/pair/{from_currency}/{to_currency}/{amount:g}"
        try:
            response = requests.get(url, headers={"Authorization": f"Bearer {api_key}"}, timeout=10)
            print(f"   Status: {response.status_code}")
            data = response.json()
        except Exception as e:
            print(f"ERROR: Currency API - Exception: {e}")
            return None

        if response.status_code == 200 and data.get("result") == "success":
            print("Currency API - Success")
            print(f"   {amount:g} {data.get('base_code')} = {data.get('conversion_result')} {data.get('target_code')}"
                  f" (rate {data.get('conversion_rate')})")
            return data

        print(f"ERROR: Currency API - Failed ({data.get('error-type', 'unexpected response')})")
        return None

    def test_stock_quote_api(self, symbol: str = "AAPL") -> Optional[Dict[str, Any]]:
        """Test Alpha Vantage stock quote API directly"""
        print(f"Testing Stock Quote API: {symbol}")
        api_key = self._key("ALPHAVANTAGE_API_KEY")
        if not api_key:
            return None

        params = {"function": "GLOBAL_QUOTE", "symbol": symbol, "apikey": api_key}
        try:
            response = requests.get("https://www.alphavantage.co/query", params=params, timeout=10)
            print(f"   Status: {response.status_code}")
            data = response.json()
        except Exception as e:
            print(f"ERROR: Stock Quote API - Exception: {e}")
            return None

        # Alpha Vantage answers HTTP 200 even for an invalid key or a rate limit,
        # with the reason in "Error Message", "Information" or "Note".
        quote = data.get("Global Quote") or {}
        if response.status_code == 200 and quote.get("05. price"):
            print("Stock Quote API - Success")
            print(f"   {quote.get('01. symbol')}: {quote.get('05. price')} ({quote.get('10. change percent')})")
            return data

        reason = data.get("Error Message") or data.get("Information") or data.get("Note") or "no quote returned"
        print(f"ERROR: Stock Quote API - Failed ({reason})")
        return None

    def run_all_tests(self) -> bool:
        """Run all direct API tests; return True if every API responded successfully."""
        print("Running Direct API Tests")
        print("=" * 50)

        results = {
            "ExchangeRate-API": self.test_currency_api() is not None,
        }
        print()
        results["Alpha Vantage"] = self.test_stock_quote_api() is not None
        print()

        print("=" * 50)
        for name, ok in results.items():
            print(f"[{'PASS' if ok else 'FAIL'}] {name}")
        return all(results.values())


def main():
    """Main function to run direct API tests"""
    argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter).parse_args()
    tester = DirectAPITester()
    sys.exit(0 if tester.run_all_tests() else 1)


if __name__ == "__main__":
    main()
