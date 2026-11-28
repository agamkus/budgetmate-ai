#!/usr/bin/env python3
"""
Spending Categorizer (BudgetMate AI specialist agent)
Turns raw bank transactions into budget categories, monthly totals and recurring charges.
The categorizing and totals are done by deterministic code (categorize_transactions); the model
only chooses categories for merchants the rules don't recognize.
The unified BudgetMate coach calls this agent through its categorize_spending tool.
Configuration comes from environment variables set on the AgentCore Runtime.
"""

import csv
import json
import os
import re
from collections import defaultdict
from typing import Any, Dict, List, Optional

from bedrock_agentcore.runtime import BedrockAgentCoreApp
from strands import Agent, tool
from strands.models import BedrockModel

MODEL_ID = os.environ.get("MODEL_ID", "openai.gpt-oss-120b-1:0")

CATEGORIES = ("Housing", "Utilities", "Groceries", "Dining", "Transportation", "Shopping", "Subscriptions",
              "Health", "Entertainment", "Travel", "Debt Payments", "Transfers", "Income", "Other")
NOT_SPENDING = {"Income", "Transfers"}

# Ordered (keyword, category) rules; the first keyword found in the description wins,
# so more specific keywords (e.g. "UBER EATS") come before general ones (e.g. "UBER").
MERCHANT_RULES = (
    ("PAYROLL", "Income"), ("DIRECT DEP", "Income"), ("SALARY", "Income"),
    ("ZELLE", "Transfers"), ("VENMO", "Transfers"), ("TRANSFER", "Transfers"),
    ("CREDIT CARD PAYMENT", "Debt Payments"), ("LOAN PAYMENT", "Debt Payments"), ("STUDENT LOAN", "Debt Payments"),
    ("RENT", "Housing"), ("MORTGAGE", "Housing"), ("HOA", "Housing"),
    ("ELECTRIC", "Utilities"), ("WATER", "Utilities"), ("XFINITY", "Utilities"), ("COMCAST", "Utilities"),
    ("VERIZON", "Utilities"), ("T-MOBILE", "Utilities"), ("AT&T", "Utilities"),
    ("UBER EATS", "Dining"), ("DOORDASH", "Dining"), ("GRUBHUB", "Dining"), ("STARBUCKS", "Dining"),
    ("MCDONALD", "Dining"), ("CHIPOTLE", "Dining"), ("RESTAURANT", "Dining"), ("CAFE", "Dining"), ("COFFEE", "Dining"),
    ("WHOLE FOODS", "Groceries"), ("TRADER JOE", "Groceries"), ("KROGER", "Groceries"), ("SAFEWAY", "Groceries"),
    ("ALDI", "Groceries"), ("COSTCO", "Groceries"), ("GROCERY", "Groceries"),
    ("SHELL", "Transportation"), ("CHEVRON", "Transportation"), ("EXXON", "Transportation"), ("UBER", "Transportation"),
    ("LYFT", "Transportation"), ("PARKING", "Transportation"), ("TRANSIT", "Transportation"),
    ("NETFLIX", "Subscriptions"), ("SPOTIFY", "Subscriptions"), ("HULU", "Subscriptions"), ("DISNEY", "Subscriptions"), ("DISNEYPLUS", "Subscriptions"),
    ("YOUTUBE", "Subscriptions"), ("AUDIBLE", "Subscriptions"), ("ADOBE", "Subscriptions"), ("ICLOUD", "Subscriptions"),
    ("PLANET FITNESS", "Health"), ("GYM", "Health"), ("CVS", "Health"), ("WALGREENS", "Health"),
    ("PHARMACY", "Health"), ("DENTAL", "Health"),
    ("AIRBNB", "Travel"), ("HOTEL", "Travel"), ("MARRIOTT", "Travel"), ("AIRLINES", "Travel"),
    ("AMAZON", "Shopping"), ("TARGET", "Shopping"), ("BEST BUY", "Shopping"), ("WALMART", "Shopping"),
    ("CINEMA", "Entertainment"), ("AMC", "Entertainment"), ("TICKETMASTER", "Entertainment"), ("STEAM", "Entertainment"),
)

_AMOUNT = re.compile(r"-?\$?-?\d[\d,]*(?:\.\d{1,2})?")
_DATE = re.compile(r"^(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}(?:/\d{2,4})?)\b")


def _to_amount(text: str) -> Optional[float]:
    try:
        return float(text.strip().replace("$", "").replace(",", ""))
    except ValueError:
        return None


def parse_transactions(text: str) -> tuple:
    """Parse one transaction per line: '[date] description amount', or CSV 'date,description,amount'.

    Returns (transactions, skipped_lines). Each transaction is {"date", "description", "amount"};
    the amount is the last number on the line, negative for refunds or credits.
    """
    transactions, skipped = [], []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.lower().startswith(("date,", "date ")):
            continue
        date = description = amount = None

        fields = next(csv.reader([line])) if line.count(",") >= 2 else []
        if len(fields) >= 3 and _to_amount(fields[-1]) is not None:          # CSV row
            first = fields[0].strip()
            date = first if _DATE.match(first) else None
            description = " ".join(f.strip() for f in fields[1 if date else 0:-1])
            amount = _to_amount(fields[-1])
        else:                                                                  # free text
            date_match = _DATE.match(line)
            start = date_match.end() if date_match else 0
            amounts = [m for m in _AMOUNT.finditer(line) if m.start() >= start]
            if amounts:
                last = amounts[-1]
                date = date_match.group(1) if date_match else None
                amount = _to_amount(last.group())
                description = line[start:last.start()] + line[last.end():]

        description = re.sub(r"\s+", " ", (description or "").strip(" -$,"))
        if amount is None or not description:
            skipped.append(raw)
            continue
        transactions.append({"date": date, "description": description, "amount": round(amount, 2)})
    return transactions, skipped


def _has_keyword(text: str, keyword: str) -> bool:
    """Whole-word match, so 'WATER' matches 'CITY WATER DEPT' but not 'WATERFRONT CAFE'."""
    return re.search(rf"(?<![A-Z0-9]){re.escape(keyword.upper())}(?![A-Z0-9])", text) is not None


def categorize(description: str, extra_rules: Optional[Dict[str, str]] = None) -> Optional[str]:
    """Category for a description from extra_rules first, then MERCHANT_RULES; None if unknown."""
    text = description.upper()
    for keyword, category in list((extra_rules or {}).items()) + list(MERCHANT_RULES):
        if category in CATEGORIES and _has_keyword(text, keyword):
            return category
    return None


def merchant_key(description: str) -> str:
    """Normalized merchant name for recurring-charge detection ('NETFLIX.COM 866-579' -> 'NETFLIX.COM')."""
    words = [w for w in re.sub(r"[#*]\S*|\d+", " ", description.upper()).split() if len(w) > 1]
    return " ".join(words[:2]) or description.upper()


def summarize(transactions: List[Dict[str, Any]], extra_rules: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Category totals, income, recurring charges and uncategorized items for parsed transactions."""
    by_category: Dict[str, Dict[str, Any]] = defaultdict(lambda: {"total": 0.0, "count": 0})
    uncategorized, merchants = [], defaultdict(list)
    income = transfers = 0.0
    for t in transactions:
        category = categorize(t["description"], extra_rules)
        if category is None:
            uncategorized.append(t["description"])
            category = "Other"
        if category == "Income":
            income += abs(t["amount"])
            continue
        if category == "Transfers":
            transfers += t["amount"]
            continue
        by_category[category]["total"] += t["amount"]
        by_category[category]["count"] += 1
        merchants[merchant_key(t["description"])].append((t["amount"], category))

    recurring = []
    for merchant, charges in merchants.items():
        amounts = [a for a, _ in charges]
        same_amount = len(amounts) >= 2 and max(amounts) - min(amounts) <= 0.05 * max(abs(a) for a in amounts)
        if same_amount or charges[0][1] == "Subscriptions":
            recurring.append({"merchant": merchant, "amount": round(amounts[-1], 2), "times": len(amounts),
                              "yearly_cost": round(amounts[-1] * 12, 2)})

    totals = {c: {"total": round(v["total"], 2), "count": v["count"]}
              for c, v in sorted(by_category.items(), key=lambda kv: -kv[1]["total"])}
    return {
        "transactions": len(transactions),
        "total_spending": round(sum(v["total"] for v in totals.values()), 2),
        "by_category": totals,
        "income": round(income, 2),
        "transfers": round(transfers, 2),
        "recurring_charges": sorted(recurring, key=lambda r: -r["yearly_cost"]),
        "uncategorized": uncategorized,
    }


@tool
def categorize_transactions(transactions: str, extra_rules: Optional[Dict[str, str]] = None) -> str:
    """Categorize bank transactions and total them per budget category.

    Args:
        transactions: The transactions exactly as the user gave them, one per line
            ("[date] description amount").
        extra_rules: Optional {"KEYWORD": "Category"} rules for merchants listed as uncategorized in a
            previous call. Category must be one of: Housing, Utilities, Groceries, Dining, Transportation,
            Shopping, Subscriptions, Health, Entertainment, Travel, Debt Payments, Transfers, Income, Other.
    """
    parsed, skipped = parse_transactions(transactions)
    result = summarize(parsed, extra_rules)
    result["skipped_lines"] = skipped
    return json.dumps(result)


SYSTEM_PROMPT = """
You are the Spending Categorizer, a specialist working for BudgetMate AI, a personal finance coach.
You receive bank transactions and organize them into budget categories.

Rules:
- Always call categorize_transactions with the transactions exactly as given. Never add up amounts yourself.
- If the result lists uncategorized transactions, call categorize_transactions again with extra_rules
  mapping a keyword from each of those descriptions to the most likely category.
- Report the totals exactly as the tool returns them.
- Reply in exactly this format:
  Summary: total spending, the number of transactions and the largest category.
  Categories: each category with its total and number of transactions, largest first.
  Recurring charges: each recurring charge with its amount and yearly cost (or "none").
  Notes: income, transfers, skipped lines and any category you had to choose yourself.
- Do not give financial advice; only organize the data.
- If the request contains no transactions, reply that you need transactions to categorize.
"""

categorizer = Agent(
    model=BedrockModel(model_id=MODEL_ID),
    tools=[categorize_transactions],
    system_prompt=SYSTEM_PROMPT,
    callback_handler=None,
)

app = BedrockAgentCoreApp()


@app.entrypoint
def invoke_spending_categorizer(payload: Dict[str, Any]) -> str:
    """AgentCore Runtime entrypoint: {"prompt": "<transactions and request>"} -> categorized summary"""
    request = str(payload.get("prompt", "")).strip()
    if not request:
        return "Please send transactions to categorize in the 'prompt' field."
    try:
        # str(result) joins every text block and skips reasoning blocks
        return str(categorizer(request)).strip()
    except Exception as e:
        return f"Error processing request: {str(e)}"


if __name__ == "__main__":
    app.run()
