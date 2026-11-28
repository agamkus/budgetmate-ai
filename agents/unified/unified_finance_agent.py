#!/usr/bin/env python3
"""
Unified Finance Agent (BudgetMate AI)
Uses Gateway MCP tools (stock quotes, currency) with Cognito OAuth, AgentCore Memory, and two
specialist agents: the Spending Categorizer (agents/categorizer) and the Budget Analyst (agents/analyst).
A Browser client is created but not in the tool list (see docs/implementation-guide.md, phase 8).
Configuration comes from environment variables set on the AgentCore Runtime.
"""

import json
import os
import uuid
from typing import Any, Dict

import boto3
import requests
from bedrock_agentcore.memory import MemoryClient
from bedrock_agentcore.runtime import BedrockAgentCoreApp
from botocore.config import Config
from strands import Agent, tool
from strands.models import BedrockModel
from strands_tools.browser import AgentCoreBrowser

# Configuration from environment variables
REGION = os.environ.get("AWS_REGION", "us-east-1")
MODEL_ID = os.environ.get("MODEL_ID", "openai.gpt-oss-120b-1:0")

# Gateway configuration from environment
GATEWAY_MCP_ENDPOINT = os.environ.get("GATEWAY_MCP_ENDPOINT")
GATEWAY_TOKEN_ENDPOINT = os.environ.get("GATEWAY_TOKEN_ENDPOINT")
GATEWAY_OAUTH_CLIENT_ID = os.environ.get("GATEWAY_OAUTH_CLIENT_ID")
GATEWAY_OAUTH_CLIENT_SECRET = os.environ.get("GATEWAY_OAUTH_CLIENT_SECRET")
GATEWAY_OAUTH_SCOPE = os.environ.get("GATEWAY_OAUTH_SCOPE")

# Memory configuration from environment
MEMORY_ID = os.environ.get("MEMORY_ID")
MEMORY_USER_ID = os.environ.get("MEMORY_USER_ID", "default-user")
MEMORY_SESSION_ID = os.environ.get("MEMORY_SESSION_ID", "default-session")

# Specialist agents (Spending Categorizer: notebook 02, Budget Analyst: notebook 06)
SPENDING_CATEGORIZER_ARN = os.environ.get("SPENDING_CATEGORIZER_ARN")
BUDGET_ANALYST_ARN = os.environ.get("BUDGET_ANALYST_ARN")
# One session per specialist per coach session, so a specialist keeps its context (and the
# analyst its Code Interpreter sandbox) across calls in one conversation
SPECIALIST_SESSION_IDS = {"categorizer": str(uuid.uuid4()), "analyst": str(uuid.uuid4())}
_specialist_client = None

# Optional AgentCore tool (add it to the tool list below to enable it)
browser_tool = AgentCoreBrowser(region=REGION)
memory_client = MemoryClient(region_name=REGION) if MEMORY_ID else None


def _get_specialist_client():
    """bedrock-agentcore client with a long read timeout (specialists can take a minute or two)."""
    global _specialist_client
    if _specialist_client is None:
        _specialist_client = boto3.client("bedrock-agentcore", region_name=REGION,
                                          config=Config(read_timeout=300, retries={"max_attempts": 2}))
    return _specialist_client


def _invoke_specialist(label: str, env_var: str, agent_arn: str, session_key: str, prompt: str) -> str:
    """Invoke a specialist agent's runtime and return its text answer (errors as JSON)."""
    if not agent_arn:
        return json.dumps({"error": f"{label} not configured ({env_var} is not set)"})
    try:
        response = _get_specialist_client().invoke_agent_runtime(
            agentRuntimeArn=agent_arn,
            runtimeSessionId=SPECIALIST_SESSION_IDS[session_key],
            qualifier="DEFAULT",
            payload=json.dumps({"prompt": prompt}).encode("utf-8"),
        )
        body = response["response"].read().decode("utf-8")
        try:
            answer = json.loads(body)  # specialist entrypoints return a JSON-encoded string
        except json.JSONDecodeError:
            return body
        return answer if isinstance(answer, str) else json.dumps(answer)
    except Exception as e:
        return json.dumps({"error": f"{label} call failed: {str(e)}"})


def _call_mcp_tool(tool_name: str, arguments: dict) -> str:
    """Call a Gateway tool over MCP (JSON-RPC) with a client-credentials token from Cognito."""
    if not (GATEWAY_MCP_ENDPOINT and GATEWAY_TOKEN_ENDPOINT):
        return json.dumps({"error": "Gateway not configured"})

    try:
        token_response = requests.post(
            GATEWAY_TOKEN_ENDPOINT,
            data={
                "grant_type": "client_credentials",
                "client_id": GATEWAY_OAUTH_CLIENT_ID,
                "client_secret": GATEWAY_OAUTH_CLIENT_SECRET,
                "scope": GATEWAY_OAUTH_SCOPE,
            },
            timeout=15,
        )
        if token_response.status_code != 200:
            return json.dumps({"error": "Authentication failed"})
        access_token = token_response.json().get("access_token")

        response = requests.post(
            GATEWAY_MCP_ENDPOINT,
            headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"},
            json={
                "jsonrpc": "2.0",
                "id": f"unified-{tool_name}",
                "method": "tools/call",
                "params": {"name": tool_name, "arguments": arguments},
            },
            timeout=60,
        )
        if response.status_code == 200:
            return json.dumps(response.json().get("result", {}))
        return json.dumps({"error": f"API call failed: {response.status_code}"})

    except Exception as e:
        return json.dumps({"error": f"Error calling gateway API: {str(e)}"})


@tool
def get_stock_quote(symbol: str) -> str:
    """Get the current price and change for a stock ticker symbol

    Args:
        symbol: Stock ticker symbol (e.g., AAPL, VOO)
    """
    return _call_mcp_tool("StockQuote___getStockQuote", {"function": "GLOBAL_QUOTE", "symbol": symbol})


@tool
def convert_currency(from_currency: str, to_currency: str, amount: float = 1.0) -> str:
    """Convert an amount between two currencies at the latest exchange rate

    Args:
        from_currency: Source currency code (e.g., 'USD', 'EUR', 'GBP')
        to_currency: Target currency code (e.g., 'EUR', 'USD', 'JPY')
        amount: Amount in the source currency (use 1 to get just the exchange rate)
    """
    return _call_mcp_tool(
        "ExchangeRate___convertCurrency",
        {"from_currency": from_currency.upper(), "to_currency": to_currency.upper(), "amount": amount},
    )


@tool
def categorize_spending(transactions: str) -> str:
    """Ask the Spending Categorizer agent to sort bank transactions into budget categories. Returns
    the total per category, total spending, income, transfers and recurring charges (subscriptions).

    Args:
        transactions: The user's transactions exactly as they gave them, one per line
    """
    return _invoke_specialist("Spending Categorizer", "SPENDING_CATEGORIZER_ARN", SPENDING_CATEGORIZER_ARN,
                              "categorizer", f"Categorize these transactions:\n{transactions}")


@tool
def analyze_finances(question: str) -> str:
    """Ask the Budget Analyst agent for exact calculations: debt payoff plans, savings projections,
    compound growth, budget vs actual. The analyst runs Python in a sandbox and returns a summary,
    the key numbers and its assumptions.

    Args:
        question: The complete calculation request, including every number the user gave
            (income, expenses, balances, interest rates, payments, goals, time frames)
    """
    return _invoke_specialist("Budget Analyst", "BUDGET_ANALYST_ARN", BUDGET_ANALYST_ARN, "analyst", question)


@tool
def get_user_preferences() -> str:
    """Retrieve user financial preferences from memory"""
    if not memory_client or not MEMORY_ID:
        return "Memory not configured - missing MEMORY_ID environment variable"

    try:
        memories = memory_client.retrieve_memories(
            memory_id=MEMORY_ID,
            namespace=f"finance/user/{MEMORY_USER_ID}/preferences",
            query="financial preferences",
            top_k=5,
        )
        preferences = []
        for memory in memories:
            if isinstance(memory, dict) and "content" in memory:
                content = memory["content"]
                if isinstance(content, dict) and "text" in content:
                    preferences.append(content["text"])
        return json.dumps({"preferences": preferences, "user_id": MEMORY_USER_ID})

    except Exception as e:
        return f"Error retrieving preferences: {str(e)}"


@tool
def save_finance_memory(content: str) -> str:
    """Save an important financial fact or decision about the user to memory

    Args:
        content: One short statement to remember (e.g., "Wants to pay off the credit card by June")
    """
    if not memory_client or not MEMORY_ID:
        return "Memory not configured - missing MEMORY_ID environment variable"

    try:
        memory_client.create_event(
            memory_id=MEMORY_ID,
            actor_id=MEMORY_USER_ID,
            session_id=MEMORY_SESSION_ID,
            messages=[(content, "ASSISTANT")],
        )
        return "Memory saved successfully"
    except Exception as e:
        return f"Error saving memory: {str(e)}"


# Create unified agent
model = BedrockModel(model_id=MODEL_ID)

unified_agent = Agent(
    model=model,
    tools=[
        get_stock_quote,
        convert_currency,
        categorize_spending,
        analyze_finances,
        get_user_preferences,
        save_finance_memory,
        # browser_tool.browser,
    ],
    system_prompt="""
You are BudgetMate AI, a personal finance coach with access to:

1. **Stock Quotes**: get_stock_quote(symbol) - Get current price and change for a ticker
2. **Currency**: convert_currency(from_currency, to_currency, amount) - Convert an amount at the latest rate
3. **Spending Categorizer**: categorize_spending(transactions) - Sorts bank transactions into budget categories
4. **Budget Analyst**: analyze_finances(question) - Exact calculations by a specialist agent
5. **Memory**: get_user_preferences() and save_finance_memory(content) - Store/retrieve preferences

Always:
- Check user preferences first using get_user_preferences()
- Use the tools for current stock and currency information instead of guessing
- When the user shares transactions, call categorize_spending with them first
- For any calculation beyond simple arithmetic (debt payoff, savings projections, compound growth,
  budget vs actual), call analyze_finances with every relevant number, then explain its result
- To compare spending with a budget, pass the category totals from categorize_spending and the
  budget to analyze_finances
- Provide clear, personalized budgeting and savings guidance
- Save important financial decisions to memory

Scope: you only help with personal finance (budgeting, saving, debt, investing basics,
stock quotes and currency conversion). If the user asks about anything else, politely say
it is outside what you can help with and offer to help with their finances instead.
""",
)

# Initialize AgentCore app
app = BedrockAgentCoreApp()


@app.entrypoint
def invoke_unified_agent(payload: Dict[str, Any]) -> str:
    """Unified agent entrypoint"""
    user_input = payload.get("prompt", "Hello! How can I help you with your finances?")
    try:
        # str(result) joins every text block and skips reasoning blocks
        return str(unified_agent(user_input)).strip()
    except Exception as e:
        return f"Error processing request: {str(e)}"


if __name__ == "__main__":
    app.run()
