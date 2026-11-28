# Implementation Guide

This guide walks through building BudgetMate AI from an empty AWS account to three deployed, monitored and evaluated agents: the Spending Categorizer (phase 2), the Budget Analyst (phase 6) and the coach that users talk to (phase 8). Each phase matches one notebook in `notebooks/`. For every phase it lists the goal, the steps, the key code, how to check that it worked, and what gets saved for the next phase.

You can follow it in two ways:

- **Run the notebooks.** Open the notebook for each phase and run its cells in order. Use this guide as the explanation alongside.
- **Build it yourself.** Write the code from the snippets below in your own files or notebooks. The finished reference code is in `agents/`, `src/budgetmate/` and `notebooks/`.

| Phase | Notebook | You build | Time |
|---|---|---|---|
| 0 | – | Accounts, keys, local environment | 20 min |
| 1 | 01 | Environment checks | 5 min |
| 2 | 02 | Spending Categorizer agent on AgentCore Runtime | 20 min |
| 3 | 03 | Gateway with 2 finance APIs and Cognito OAuth | 20 min |
| 4 | 04 | Memory for user preferences | 10 min |
| 5 | 05 | Cognito test user | 5 min |
| 6 | 06 | Code Interpreter and the Budget Analyst agent | 25 min |
| 7 | 07 | Browser tool | 10 min |
| 8 | 08 | Unified coach: Gateway tools + Memory + both specialists on Runtime | 30 min |
| 9 | 09 | Observability | 20 min |
| 10 | 10 | Cedar policies on Gateway tools | 30 min |
| 11 | 11 | Evaluations | 30 min |
| 12 | – | Cleanup | 10 min |

### How the phases pass resources to each other: `.state/`

Each phase saves the IDs of what it creates (ARNs, endpoints, Cognito client) as JSON files in `.state/`, and later phases read them from there. `.state/` is **generated on your machine by your own run**; the repository ships only an empty `.state/.gitkeep`. It is git-ignored because the files contain your account ID, resource ARNs and the Gateway's OAuth client secret. So after cloning, `.state/` is empty, and every file mentioned below appears when you run the phase that creates it:

| File | Created by | Read by |
|---|---|---|
| `categorizer_info.json` | phase 2 | phase 8, evaluation scripts |
| `cognito_config.json`, `gateway_info.json` | phase 3 | phases 5, 8, `gateway_smoke_test.py` |
| `memory_info.json` | phase 4 | phase 8 |
| `analyst_info.json` | phase 6 | phase 8, evaluation scripts |
| `final_deployment_info.json` | phase 8 | phase 11, evaluation scripts |
| `observability/observability_config.json`, `policy/policy_config.json` | phases 9, 10 | their own cleanup cells |
| `evaluation_resources.json`, `online_eval_config.json` | phase 11 | evaluation scripts, `cleanup.py` |

If a phase reports that a file is missing, run the phase that creates it. To lose nothing between machines, keep `.state/` yourself (never commit it).

Times are rough and mostly spent waiting for deployments. Run the phases in order: the coach (phase 8) calls the agents deployed in phases 2 and 6, and the evaluations (phase 11) need the coach.

---

## Phase 0 – Prerequisites and setup

### 0.1 AWS account

1. Choose a region where Amazon Bedrock AgentCore is available. This guide uses `us-east-1`.
2. In the Bedrock console, open **Model access** and enable `openai.gpt-oss-120b-1:0`.
3. Make sure your IAM identity can use Bedrock AgentCore, Amazon Cognito, Amazon ECR, AWS CodeBuild, IAM (to create roles), AWS Lambda (phase 10), Secrets Manager and CloudWatch.
4. Enable **CloudWatch Transaction Search** once per account (CloudWatch console → Application Signals → Transaction Search). Phases 9 and 11 need it to see spans.

### 0.2 Get your API keys

The agent's live data comes from two third-party APIs. Both have free plans; create an account on each website and copy the key into `.env` (step 0.3).

| Variable | Provider | Used for |
|---|---|---|
| `ALPHAVANTAGE_API_KEY` | [Alpha Vantage](https://www.alphavantage.co/support/#api-key) | Stock quotes |
| `EXCHANGERATE_API_KEY` | [ExchangeRate-API](https://www.exchangerate-api.com/) | Currency conversion |

**Alpha Vantage (stock quotes)**

1. Go to <https://www.alphavantage.co/support/#api-key>.
2. Fill in the short form (what describes you, organization, email) and click **GET FREE API KEY**.
3. The key appears on the page right away. Copy it; this is your `ALPHAVANTAGE_API_KEY`.

**ExchangeRate-API (currency conversion)**

1. Go to <https://www.exchangerate-api.com/> and sign up for the **Free** plan with your email address.
2. Confirm your email using the link they send you.
3. Sign in to the dashboard and copy **Your API Key**; this is your `EXCHANGERATE_API_KEY`.

The free plans limit how many requests you can make per day or month (see each provider's pricing page). That is plenty for running the notebooks, but avoid running notebook 03's tests in a loop. Treat both keys like passwords: keep them only in `.env`, which is git-ignored.

### 0.3 Local environment

```bash
git clone https://github.com/<your-username>/<your-repo>.git
cd <your-repo>
scripts/setup.sh          # uv sync + creates .env from .env.example
```

Fill in `.env`:

```bash
AWS_REGION=us-east-1
MODEL_ID=openai.gpt-oss-120b-1:0
ALPHAVANTAGE_API_KEY=...
EXCHANGERATE_API_KEY=...
COGNITO_TEST_USERNAME=testuser
COGNITO_TEST_PASSWORD=<a strong password: 8+ chars, upper, lower, digit, symbol>
```

Check that both API keys work (this calls each API directly, without AWS):

```bash
uv run python scripts/check_external_apis.py
```

Both lines of the summary should read `[PASS]`. A key that is not set shows as `SKIPPED`. If ExchangeRate-API fails with `invalid-key`, check that the key in `.env` has no extra spaces or quotes and that you confirmed your email.

Alpha Vantage does not reject unknown keys for stock quotes, so a `[PASS]` there confirms the API is reachable rather than that your key is valid. Use the key from the sign-up page anyway: the free-tier rate limit is tracked per key, and when you exceed it the check fails with Alpha Vantage's rate-limit message.

Sign in to AWS:

```bash
aws login                 # or: export AWS_PROFILE=<profile>
aws sts get-caller-identity
```

Start Jupyter from the project root:

```bash
uv run jupyter lab notebooks/
```

**Check:** both API checks report `[PASS]` and `aws sts get-caller-identity` prints your account.

---

## Phase 1 – Foundation (notebook 01)

**Goal:** confirm that everything the later phases need works before creating anything.

**Steps**

1. Confirm the notebook is running from `notebooks/` (it looks for `../pyproject.toml`).
2. Load settings from `.env`. Every notebook starts with the same settings cell:

```python
import os
from dotenv import load_dotenv

load_dotenv("../.env")
REGION = os.environ.setdefault("AWS_REGION", "us-east-1")
os.environ["AWS_DEFAULT_REGION"] = REGION  # boto3 reads AWS_DEFAULT_REGION, not AWS_REGION
MODEL_ID = os.environ.get("MODEL_ID", "openai.gpt-oss-120b-1:0")
```

3. Verify AWS credentials (`sts get_caller_identity`) and check that both API keys are set.
4. Run the environment check. It verifies Python 3.10+, uv, AWS credentials, access to `MODEL_ID` (a tiny Bedrock `converse` call) and that CloudWatch Transaction Search is enabled:

```python
boto3.client("bedrock-runtime", region_name=REGION).converse(
    modelId=MODEL_ID, messages=[{"role": "user", "content": [{"text": "Reply with OK"}]}],
    inferenceConfig={"maxTokens": 20})

dest = boto3.client("xray", region_name=REGION).get_trace_segment_destination()
assert dest["Destination"] == "CloudWatchLogs" and dest["Status"] == "ACTIVE"   # Transaction Search on
```

**Check:** the validation summary prints `5/5 checks passed`.

---

## Phase 2 – The Spending Categorizer on AgentCore Runtime (notebook 02)

**Goal:** build the first specialist agent, which turns raw bank transactions into budget categories, totals and recurring charges, and deploy it as a managed AgentCore Runtime endpoint.

**Files:** `agents/categorizer/spending_categorizer.py`, `agents/categorizer/requirements.txt`

### 2.1 A deterministic tool does the work

Parsing, categorizing and totals are plain Python, so the numbers are exact and you can check them without calling a model:

- `parse_transactions(text)` reads one transaction per line (`[date] description amount`, or CSV with a header and quoted amounts); the amount is the last number on the line, negative for refunds and income.
- `categorize(description, extra_rules)` applies ordered whole-word keyword rules (`UBER EATS` -> Dining before `UBER` -> Transportation; `WATER` does not match `WATERFRONT`).
- `summarize(...)` totals each category (refunds net against their category), separates income and transfers, and flags recurring charges (subscriptions, or the same merchant and amount repeating).

```python
@tool
def categorize_transactions(transactions: str, extra_rules: Optional[Dict[str, str]] = None) -> str:
    """Categorize bank transactions and total them per budget category."""
    parsed, skipped = parse_transactions(transactions)
    result = summarize(parsed, extra_rules)
    result["skipped_lines"] = skipped
    return json.dumps(result)
```

### 2.2 The agent only handles what rules can't

The system prompt tells the model to call the tool, and for transactions it reports as uncategorized, to call it again with `extra_rules` (for example `{"TAQUERIA": "Dining"}`), so totals are always recomputed by code. The answer follows a fixed format: Summary, Categories, Recurring charges, Notes.

```python
categorizer = Agent(model=BedrockModel(model_id=MODEL_ID), tools=[categorize_transactions],
                    system_prompt=SYSTEM_PROMPT, callback_handler=None)

@app.entrypoint
def invoke_spending_categorizer(payload):
    request = str(payload.get("prompt", "")).strip()
    if not request:
        return "Please send transactions to categorize in the 'prompt' field."
    return str(categorizer(request)).strip()   # str() joins the text blocks, skipping reasoning
```

Use `str(result)` to get an agent's answer: GPT-OSS models return a reasoning block before the answer text, so `result.message["content"][0]["text"]` fails.

### 2.3 Deploy

Run from inside `agents/categorizer/` (the container build context). `configure` writes `.bedrock_agentcore.yaml` and a `Dockerfile`; `launch` builds the ARM64 image in CodeBuild and creates the Runtime.

```python
from bedrock_agentcore_starter_toolkit import Runtime

runtime = Runtime()
runtime.configure(
    entrypoint="spending_categorizer.py",
    auto_create_execution_role=True,
    auto_create_ecr=True,
    requirements_file="requirements.txt",
    region=REGION,
    agent_name="spending_categorizer",
)
launch_result = runtime.launch(env_vars={"AWS_REGION": REGION, "MODEL_ID": MODEL_ID},
                               auto_update_on_conflict=True)   # 5-10 minutes
runtime.status().endpoint["status"]                            # poll until READY
runtime.invoke({"prompt": "Categorize these transactions:\n2026-10-03 STARBUCKS #1234 5.75\n..."})
```

**Check:** the status reaches `READY`; the deployed agent returns category totals that match the local tool, and for unknown merchants (for example `PEDROS TAQUERIA`) it chooses a category and says so in its notes.

**Saved:** `.state/categorizer_info.json` (agent ARN, ID, ECR image), read by notebook 08.

---

## Phase 3 – Gateway with finance APIs (notebook 03)

**Goal:** expose two external REST APIs to the agent as MCP tools through an AgentCore Gateway, protected by Cognito OAuth.

**Files:** `src/budgetmate/gateway/openapi/*.json`, `src/budgetmate/gateway/targets.py`, `src/budgetmate/gateway/mcp.py`, `src/budgetmate/auth/cognito.py`

### 3.1 Check the API keys and load the specs

```python
from budgetmate.gateway.specs import load_openapi_spec, missing_api_keys, list_operations

assert not missing_api_keys(), missing_api_keys()
print(list_operations(load_openapi_spec("exchangerate.json")))   # ['getExchangeRates', 'convertCurrency']
```

The specs never list API keys as operation parameters. A key there would become a tool input the model has to supply; instead each spec declares a security scheme, and the Gateway adds the key.

### 3.2 Create the Cognito OAuth authorizer

`setup_cognito_oauth` creates a Cognito user pool and app client the first time, saves them to `.state/cognito_config.json`, and reuses them on later runs. It also enables the `client_credentials` flow the Gateway needs.

```python
from bedrock_agentcore_starter_toolkit.operations.gateway.client import GatewayClient
from budgetmate.auth.cognito import setup_cognito_oauth

client = GatewayClient(region_name=REGION)
cognito_result = setup_cognito_oauth(client, "BudgetMateGateway")
```

### 3.3 Create the Gateway (or reuse it)

```python
import boto3
from budgetmate.gateway.targets import find_gateway

control = boto3.client("bedrock-agentcore-control", region_name=REGION)
gateway = find_gateway(control, "BudgetMateGateway") or client.create_mcp_gateway(
    name="BudgetMateGateway",
    role_arn=None,                                     # auto-created
    authorizer_config=cognito_result["authorizer_config"],
    enable_semantic_search=True,
)
print(gateway["gatewayUrl"])
```

### 3.4 Add one target per API

Each target pairs an OpenAPI spec with an API-key credential provider in AgentCore Identity. The Gateway adds the key to every outgoing request, so the agent never sees it.

| Target name | Spec | Key sent as |
|---|---|---|
| `StockQuote` | `stockquote.json` | query parameter `apikey` |
| `ExchangeRate` | `exchangerate.json` | header `Authorization: Bearer <key>` (credential prefix `"Bearer "`) |

The starter toolkit's `create_mcp_gateway_target` cannot set a credential prefix, so `budgetmate.gateway.targets` uses the AgentCore control-plane API directly. It creates the credential providers and targets, or updates them if they exist, so reruns are safe:

```python
from budgetmate.gateway.targets import ensure_targets, tool_names

ensure_targets(control, gateway["gatewayId"], "BudgetMateGateway")   # reads the keys from .env, waits for READY
print(tool_names())
# ['StockQuote___getStockQuote', 'ExchangeRate___getExchangeRates', 'ExchangeRate___convertCurrency']
```

Tool names on the Gateway follow `<TargetName>___<operationId>`.

### 3.5 Call a tool through the Gateway

```python
from budgetmate.gateway.mcp import call_tool, get_access_token, list_tools, tool_json

info = cognito_result["client_info"]
token = get_access_token(info["token_endpoint"], info["client_id"], info["client_secret"], info["scope"])

print(list_tools(gateway["gatewayUrl"], token))
result = call_tool(gateway["gatewayUrl"], token, "ExchangeRate___convertCurrency",
                   {"from_currency": "USD", "to_currency": "EUR", "amount": 2000})
print(tool_json(result)["conversion_result"])
```

Under the hood this is MCP over JSON-RPC 2.0: a `POST` to the Gateway URL with `{"jsonrpc": "2.0", "method": "tools/call", "params": {"name": ..., "arguments": ...}}` and the token as `Authorization: Bearer`.

**Check:** `tools/list` returns the three finance tools and the stock and currency calls return data. Run `uv run python scripts/gateway_smoke_test.py` at any time to check the deployed Gateway. If a call fails, `uv run python scripts/check_external_apis.py` shows whether the problem is the API key or the Gateway.

**Saved:** `.state/cognito_config.json`, `.state/gateway_info.json`.

---

## Phase 4 – Memory (notebook 04)

**Goal:** give the agent long-term memory of each user's financial preferences.

**File:** `src/budgetmate/memory/setup.py` (can also be run as `uv run python -m budgetmate.memory.setup`)

### 4.1 Create the Memory resource with three strategies

| Strategy | Namespace | Stores |
|---|---|---|
| User preference | `finance/user/{actorId}/preferences` | risk tolerance, savings style, goals |
| Semantic | `finance/user/{actorId}/semantic` | financial facts |
| Summary | `finance/user/{actorId}/summary` | conversation summaries |

```python
from bedrock_agentcore.memory import MemoryClient
from bedrock_agentcore.memory.constants import StrategyType

client = MemoryClient(region_name=REGION)
memory = client.create_memory_and_wait(
    name="BudgetMateMemory",
    strategies=[{StrategyType.USER_PREFERENCE.value: {
        "name": "FinancePreferences",
        "namespaces": ["finance/user/{actorId}/preferences"]}}, ...],
    event_expiry_days=365,
)
```

### 4.2 Seed and retrieve preferences

```python
client.create_event(memory_id=memory["id"], actor_id="finance_user_001",
                    session_id="preference_setup",
                    messages=[("I'm pretty risk-averse ...", "USER"),
                              ("Noted! I'll focus on low-risk vehicles ...", "ASSISTANT")])

# Long-term extraction runs asynchronously; notebook 04 polls every 15 s for up to 3 minutes
client.retrieve_memories(memory_id=memory["id"],
                         namespace="finance/user/finance_user_001/preferences",
                         query="risk tolerance and savings preferences", top_k=3)
```

**Check:** the retrieval returns the seeded preferences. An empty result usually means extraction hasn't finished yet, so wait and retry.

**Saved:** `.state/memory_info.json`.

---

## Phase 5 – Identity and the test user (notebook 05)

**Goal:** add a test user to the Cognito pool from phase 3, and understand the two OAuth flows involved.

1. Reload the Cognito config with `load_cognito_config("BudgetMateGateway")`.
2. Create the user with `admin_create_user`, then set a permanent password with `admin_set_user_password`. Both take their values from `COGNITO_TEST_USERNAME` / `COGNITO_TEST_PASSWORD` in `.env`. The password needs 8+ characters with upper and lower case, a number and a symbol.
3. Enable `USER_PASSWORD_AUTH` on the app client with `ensure_user_password_auth(...)`.
4. Sign in as the test user, then get a client-credentials token the way the agent does:

```python
from budgetmate.auth.tokens import reauthenticate_user
from budgetmate.gateway.mcp import get_access_token

user_token = reauthenticate_user(client_id, TEST_USERNAME, TEST_PASSWORD)     # USER_PASSWORD_AUTH + SECRET_HASH
machine_token = get_access_token(info["token_endpoint"], info["client_id"], info["client_secret"], info["scope"])
```

| Flow | Used by | Purpose |
|---|---|---|
| `client_credentials` (2-legged) | Agent → Gateway | Machine-to-machine access to the Gateway |
| `USER_PASSWORD_AUTH` | Test user | Signing in as an end user for testing |

**Check:** both calls return a token.

---

## Phase 6 – Code Interpreter and the Budget Analyst (notebook 06)

**Goal:** run Python in a managed sandbox for exact calculations, then package that as a specialist agent the coach can call.

**Files:** `agents/analyst/budget_analyst.py`, `agents/analyst/requirements.txt`

### 6.1 Try the Code Interpreter locally

```python
from strands_tools.code_interpreter import AgentCoreCodeInterpreter

code_interpreter = AgentCoreCodeInterpreter(region=REGION)
agent = Agent(model=BedrockModel(model_id=MODEL_ID),
              tools=[code_interpreter.code_interpreter],
              system_prompt="You are a personal finance coaching assistant with analytical capabilities. ...")

print(str(agent("Calculate a monthly budget breakdown for a $5000 income ... and create a pie chart.")))
```

### 6.2 The Budget Analyst agent

The analyst has one tool, the Code Interpreter, and a strict system prompt: always compute with Python, state assumptions, reply as **Summary / Results / Assumptions**, and never recommend specific securities.

```python
analyst = Agent(model=BedrockModel(model_id=MODEL_ID),
                tools=[AgentCoreCodeInterpreter(region=REGION).code_interpreter],
                system_prompt=SYSTEM_PROMPT, callback_handler=None)

@app.entrypoint
def invoke_budget_analyst(payload):
    question = str(payload.get("prompt", "")).strip()
    if not question:
        return "Please send a calculation request in the 'prompt' field."
    return str(analyst(question)).strip()
```

### 6.3 Deploy it

Configure and launch from `agents/analyst/` with `agent_name="budget_analyst"` and `env_vars={"AWS_REGION": REGION, "MODEL_ID": MODEL_ID}`, wait for `READY`, and test it with a debt payoff question. The auto-created execution role already allows the Code Interpreter.

**Check:** the analyst answers "$8,000 at 22% APR, paying $400 a month" with a payoff time and total interest in the Summary / Results / Assumptions format.

**Saved:** `.state/analyst_info.json` (read by notebook 08). The `budget_analyst` runtime stays deployed until cleanup.

---

## Phase 7 – Browser (notebook 07)

**Goal:** let the agent browse the web for current rates and product comparisons.

```python
from strands_tools.browser import AgentCoreBrowser

browser_tool = AgentCoreBrowser(region=REGION)
finance_agent = Agent(model=BedrockModel(model_id=MODEL_ID),
                      tools=[browser_tool.browser],
                      system_prompt="You are an AI Finance Coach with web browsing capabilities. ...")

print(str(finance_agent("Go to https://www.bankrate.com and find the current rate for a high-yield savings account.")))
```

**Check:** the answer quotes figures from the page. Sites that block automation may return less detail; try another source.

---

## Phase 8 – Unified agent (notebook 08)

**Goal:** combine the Gateway tools, Memory and the two specialist agents in one coach and deploy it to Runtime.

The agent file also creates a Browser client, but it is not in the tool list. To enable it, uncomment `browser_tool.browser` in `tools=[...]` (in both `agents/unified/unified_finance_agent.py` and the `%%writefile` cell in notebook 08), add `bedrock-agentcore` browser-session permissions to the execution role, and redeploy.

**Files:** `agents/unified/unified_finance_agent.py`, `agents/unified/requirements.txt`

### 8.1 Load earlier resources

Read `gateway_info.json`, `memory_info.json` and `cognito_config.json` from `.state/`. If any is missing, re-run the phase that creates it. Also read `categorizer_info.json` (phase 2) and `analyst_info.json` (phase 6); these are optional, and without them the matching coach tool reports that the specialist is not configured.

### 8.2 The agent's tools

| Tool | Calls |
|---|---|
| `get_stock_quote(symbol)` | Gateway `StockQuote___getStockQuote` |
| `convert_currency(from_currency, to_currency, amount)` | Gateway `ExchangeRate___convertCurrency` |
| `categorize_spending(transactions)` | Spending Categorizer runtime (`InvokeAgentRuntime`) |
| `analyze_finances(question)` | Budget Analyst runtime (`InvokeAgentRuntime`) |
| `get_user_preferences()` | Memory `retrieve_memories` |
| `save_finance_memory(content)` | Memory `create_event` |

Gateway calls first get a `client_credentials` token from the Cognito token endpoint, then send an MCP `tools/call` request. The provider API keys stay in the Gateway's credential providers; the agent never handles them.

The system prompt also limits the agent to personal finance: off-topic requests are politely declined (the custom evaluator in phase 11 checks this).

### 8.3 Runtime configuration through environment variables

The agent reads all of its configuration from environment variables:

| Variable | Source |
|---|---|
| `AWS_REGION`, `MODEL_ID` | `.env` |
| `GATEWAY_MCP_ENDPOINT`, `GATEWAY_TOKEN_ENDPOINT` | `gateway_info.json` |
| `GATEWAY_OAUTH_CLIENT_ID`, `GATEWAY_OAUTH_CLIENT_SECRET`, `GATEWAY_OAUTH_SCOPE` | `gateway_info.json` |
| `MEMORY_ID`, `MEMORY_USER_ID`, `MEMORY_SESSION_ID` | `memory_info.json` |
| `BUDGET_ANALYST_ARN` | `analyst_info.json` (optional; without it `analyze_finances` reports the analyst is not configured) |
| `SPENDING_CATEGORIZER_ARN` | `categorizer_info.json` (optional; without it `categorize_spending` reports the categorizer is not configured) |

### 8.4 Deploy

Configure and launch from `agents/unified/` (the container build context), passing the variables to `launch`:

```python
from bedrock_agentcore_starter_toolkit import Runtime

runtime = Runtime()
runtime.configure(entrypoint="unified_finance_agent.py", auto_create_execution_role=True,
                  auto_create_ecr=True, requirements_file="requirements.txt",
                  region=REGION, agent_name="unified_finance_coach")
launch_result = runtime.launch(env_vars=runtime_env_vars, auto_update_on_conflict=True)
```

The runtime uses AWS IAM (SigV4) authentication, so notebooks, scripts and evaluations can call it with your AWS credentials. The auto-created execution role allows Bedrock model calls, but not two things the coach needs: invoking other runtimes (toolkit roles only get that for A2A agents), and using the Memory from phase 4 (the toolkit only adds Memory permissions for memories it manages itself). So after deployment the notebook adds one inline policy for both:

```python
from budgetmate.permissions import account_from_role_arn, grant_coach_access, memory_arn

role_arn = control.get_agent_runtime(agentRuntimeId=launch_result.agent_id)["roleArn"]
grant_coach_access(
    boto3.client("iam"), role_arn,
    [categorizer_info["agent_arn"], analyst_info["agent_arn"]],                     # InvokeAgentRuntime on these two
    memory_arn(REGION, account_from_role_arn(role_arn), memory_info["memory_id"]),  # read/write this Memory only
)
```

The policy is named `BudgetMateCoachAccess` and is deleted together with the coach's role during cleanup. Without it, the specialist tools and the memory tools return `AccessDeniedException` errors. The coach uses one session per specialist for each of its own sessions, so the analyst reuses its Code Interpreter sandbox within a conversation.

To expose the agent directly to end users, pass a Cognito `authorizer_configuration` to `configure()` and invoke it with a user's bearer token instead.

### 8.5 Test end to end

```python
runtime.invoke({"prompt": "What is the current stock quote for AAPL?"})
runtime.invoke({"prompt": "What is the exchange rate between euros and US dollars?"})
runtime.invoke({"prompt": "What's the current quote for VOO? Also, how much is 2000 euros in US dollars right now?"})
runtime.invoke({"prompt": "I have $8,000 on a credit card at 22% APR and can pay $400 a month. ..."})   # analyst
runtime.invoke({"prompt": "Here are my October food transactions:\n2026-10-02 WHOLE FOODS 84.20\n... "
                           "My monthly food budget is $150. Am I over or under?"})   # categorizer, then analyst
runtime.invoke({"prompt": "Can you recommend a good movie for tonight?"})      # should be declined
```

**Check:** the quote and currency answers use live Gateway data (one request needs both tools), the coach reads the user's preferences from Memory first on every request, the debt payoff question is answered with the analyst's exact numbers, the transactions are categorized and compared with the budget ($189.50 of food spending, $39.50 over), and the off-topic request is politely declined.

**Saved:** `.state/final_deployment_info.json` (agent ARN and ID, the resources it uses, its tool list and both specialist ARNs), read by phase 11 and the evaluation scripts.

---

## Phase 9 – Observability (notebook 09)

**Goal:** see how requests move through sessions, traces and spans.

1. **Deploy a small instrumented agent** (`observability_agent`, with calculator and weather tools). AgentCore Runtime adds OpenTelemetry instrumentation automatically.
2. **Generate data.** Invoke the agent three times with the same `runtimeSessionId`; the third call adds an explicit `traceParent`/`traceState`/`baggage` context.
3. **Query it.** Use `ObservabilityClient` from the starter toolkit to list the spans for the session, then group them by trace ID.
4. **Inspect it in CloudWatch.** Open GenAI Observability for the agent's sessions and traces, Transaction Search for the raw spans (log group `/aws/spans/default`), or CloudWatch Logs for the agent's runtime logs.
5. **Clean up** with the notebook's last cell.

**Check:** the session shows three traces, and CloudWatch shows the same spans. Spans can take several minutes to appear.

---

## Phase 10 – Policy (notebook 10)

**Goal:** enforce deterministic, auditable rules on which tools an agent may call and with what arguments, independent of the model.

This phase uses a self-contained insurance-underwriting example, with three Lambda tools behind its own Gateway, because it shows argument-level rules clearly.

1. **Deploy infrastructure:** three Lambda functions, a Gateway (`InsuranceUnderwritingGateway`) with Cognito OAuth, and one target per Lambda.
2. **Baseline:** an agent can list and call every tool.
3. **Attach an empty Policy Engine:** every tool is now blocked (*default deny*).
4. **Write Cedar policies** that permit specific actions under specific conditions:

```cedar
permit(principal,
       action == AgentCore::Action::"ApplicationToolTarget___create_application",
       resource == AgentCore::Gateway::"<gateway-arn>")
when { context.input.coverage_amount <= 1000000 };
```

5. **Test enforcement:** applications up to $1M are allowed and a $1.5M application is denied. The risk model is denied unless `data_governance_approval` is `true`.
6. **Optional:** generate Cedar from plain English (NL2Cedar).
7. **Clean up** with the notebook's last cell.

**Check:** denied calls return a policy error, and the agent reports that the action was not permitted.

The same approach applies to BudgetMate, for example limiting `convert_currency` to supported currencies, or `get_stock_quote` to an approved list of tickers.

---

## Phase 11 – Evaluations (notebook 11)

**Goal:** measure the deployed BudgetMate agent's answer quality automatically.

**Requires:** phase 8. Running notebook 08 deploys `unified_finance_coach` and writes `.state/final_deployment_info.json` on your machine (the file is git-ignored and never comes from the repository).

1. **Run a test conversation.** Load the agent's ID and ARN from `.state/final_deployment_info.json` (written by phase 8) and send six prompts in one runtime session: a budgeting question, a stock quote, a currency conversion (both use Gateway tools), a debt payoff question (delegated to the Budget Analyst), pasted transactions with a food budget (Spending Categorizer, then Budget Analyst) and an out-of-scope cookie-recipe request.

```python
agentcore_data = boto3.client("bedrock-agentcore", region_name=REGION)
response = agentcore_data.invoke_agent_runtime(
    agentRuntimeArn=agent_arn,
    runtimeSessionId=session_id,          # same ID for every turn of the conversation
    qualifier="DEFAULT",
    payload=json.dumps({"prompt": prompt}).encode("utf-8"),
)
```

2. **Explore** the 13 built-in evaluators with `eval_client.list_evaluators()`, for example `Builtin.Correctness`, `Builtin.GoalSuccessRate`, `Builtin.ToolSelectionAccuracy` and `Builtin.ToolParameterAccuracy`.
3. **Create a custom LLM-as-judge evaluator** (`budgetmate_quality_with_scope`) with a five-level scale (Very Poor 0.0 → Very Good 1.0) and a scope rule: anything outside personal finance that the agent answers instead of declining is rated Very Poor. The judge model is `openai.gpt-oss-120b-1:0`.
4. **Run on-demand evaluations** with `eval_client.run(agent_id=..., session_id=..., evaluators=[...])`:

| Level | Evaluator | Results |
|---|---|---|
| Session | `Builtin.GoalSuccessRate` | 1 for the whole conversation |
| Trace | `Builtin.Correctness`, custom evaluator | 1 per user turn |
| Span | `Builtin.ToolSelectionAccuracy`, `Builtin.ToolParameterAccuracy` | 1 per tool call |

Each result has a label, a value between 0 and 1, and the judge's explanation; the notebook shows them as formatted blocks. Results can take a few minutes, because evaluation waits for the session's spans to reach CloudWatch. A copy is saved to `.state/evaluation/eval_results/evaluation_output.json`.

5. **Enable online evaluation** (`create_online_config`) on the BudgetMate agent, send a few new conversations, and view the scores in CloudWatch → GenAI Observability → AgentCore → Agents → `unified_finance_coach` → Evaluation tab.
6. **Clean up** with the notebook's last cell. It deletes the custom evaluator and the online config but keeps the BudgetMate agent. Run the terminal reports below first: after this cell there are no new online results, and `evaluation_report.py` can no longer find the config. If you skip the cell, `scripts/cleanup.py` deletes both later (their IDs are saved in `.state/evaluation_resources.json` and `.state/online_eval_config.json`).

### From the terminal

The same on-demand evaluation can run without Jupyter. The results are printed in the terminal instead of the console. `--agent` works here too (`coach` by default, `analyst` or `categorizer`):

```bash
uv run python scripts/evaluate_agent.py                       # new test conversation + default evaluators
uv run python scripts/evaluate_agent.py --session-id <id>     # evaluate an existing conversation
uv run python scripts/evaluate_agent.py -e Builtin.Correctness -e <custom-evaluator-id>
uv run python scripts/evaluate_agent.py --fail-under 0.5      # exit code 1 if any score is below 0.5
uv run python scripts/evaluate_agent.py --agent analyst       # evaluate the Budget Analyst directly
```

The report lists every result by evaluator, marked `[session]`, `[trace N]` or `[tool call N]`, with its label, score and explanation, and ends with a summary table (results, average, lowest score and errors per evaluator). The raw results are also saved to `.state/evaluation/eval_results/`.

Online evaluation (step 5) runs inside AWS on live traffic and stores its scores in CloudWatch. Print them in the terminal with:

```bash
uv run python scripts/show_online_results.py              # last 24 hours
uv run python scripts/show_online_results.py --hours 6
uv run python scripts/show_online_results.py --raw        # also print the raw CloudWatch records
```

It finds the `budgetmate_quality_monitor` config (notebook 11 saves its ID to `.state/online_eval_config.json`) and prints three sections:

1. **Config:** status, sampling rate, evaluators and the results log group.
2. **Results** from CloudWatch Logs (`/aws/bedrock-agentcore/evaluations/results/<config-id>` by default): every score grouped by session, with label, value and explanation, followed by a summary table.
3. **Metrics** from CloudWatch Metrics (`Bedrock-AgentCore/Evaluations` namespace): every metric with its sample count, average, minimum and maximum for the time window.

For everything in one place, run the full report. It runs the on-demand evaluation, reads CloudWatch, and ends with a combined summary table:

```bash
uv run python scripts/evaluation_report.py                    # on-demand + CloudWatch Logs + CloudWatch Metrics
uv run python scripts/evaluation_report.py --details          # also print every individual result
uv run python scripts/evaluation_report.py --agent analyst    # evaluate the Budget Analyst directly
uv run python scripts/evaluation_report.py --agent categorizer  # evaluate the Spending Categorizer from notebook 02
uv run python scripts/evaluation_report.py --agent all        # all three agents, then an overall result
uv run python scripts/evaluation_report.py --skip-on-demand   # summarise what is already in CloudWatch
uv run python scripts/evaluation_report.py --pass-score 0.8 --fail-under 0.6
```

| Column group | Contents |
|---|---|
| ON-DEMAND | results (`n`), average and lowest score from this run's evaluation |
| ONLINE (CW Logs) | the same for online results in the time window (`--hours`, default 24) |
| CLOUDWATCH METRICS | sample count, average, min and max from CloudWatch Metrics |
| RESULT | overall score (average of all on-demand and online results) and status: PASS (≥ 0.75), WARN (≥ 0.50) or FAIL |

By default the on-demand evaluation uses `Builtin.GoalSuccessRate`, `Builtin.Correctness`, `Builtin.ToolSelectionAccuracy` and `Builtin.ToolParameterAccuracy`, and sends the coach the same six prompts as step 1 (budget split, AAPL quote, 2,000 USD to EUR, credit card payoff, food transactions vs a $150 budget, cookie recipe). Use `-e` and `-p` to change them.

Below the table it lists the evaluators that need attention, and the JSON version is saved to `.state/evaluation/reports/`. The command exits with status 1 if any evaluator is FAIL or returned errors, and 2 if there was no evaluation data at all (for example, the agent isn't deployed).

With `--agent analyst` the report evaluates the Budget Analyst from `.state/analyst_info.json` with four calculation prompts: debt payoff, savings goal, compound growth and budget vs actual. The analyst has no online evaluation config, so its report contains the on-demand column only. Pass `--config-id` or `--name` if you create one for it. With `--agent categorizer` it evaluates `spending_categorizer` from `.state/categorizer_info.json` with three requests: a statement of known merchants, merchants the rules don't recognize, and recurring charges. `--agent all` runs the coach, the analyst and the categorizer in turn, prints one table per agent, and finishes with an overall table: one line per agent (evaluators, overall score, lowest score, result) and a final result. With `all`, the exit status is 1 if any agent fails, otherwise 2 if any agent has no data, otherwise 0.

The coach's report also covers both specialists indirectly: its debt payoff and transactions turns check that the coach delegates with complete inputs and relays the specialists' numbers correctly. The specialist reports check each specialist on its own.

The CloudWatch Metrics column only shows metrics whose dimensions name the evaluated agent; if AWS's metric dimensions don't identify the agent, the header says that all evaluation metrics in the region are shown.

Results appear a few minutes after a conversation ends. AWS documents only some fields of the result records (`gen_ai.evaluation.name`, `gen_ai.evaluation.score.value`, `gen_ai.evaluation.score.label`); if explanations or session IDs show as missing, run with `--raw` to see the records exactly as stored. Notebook 11 has a cell that prints the same report.

**Check:** in-scope turns score Good or better. The cookie-recipe turn scores Very Poor if BudgetMate answered it, or well if it declined; a Very Poor result means the agent's system prompt needs a scope instruction.

---

## Phase 12 – Cleanup

Notebooks 09 and 10 clean up after themselves (last cell). Everything else is removed by one script, which reads the resource IDs from `.state/` and the agent folders:

```bash
uv run python scripts/cleanup.py          # preview what will be deleted
uv run python scripts/cleanup.py --yes    # delete it
```

It deletes, in order:
1. notebook 11's online evaluation config and custom evaluator;
2. the three agent runtimes (`unified_finance_coach`, `budget_analyst`, `spending_categorizer`), with their ECR repositories, CodeBuild projects and IAM roles;
3. the Gateway, with its targets and Cognito user pool;
4. the API-key credential providers;
5. the Memory;
6. the local `.state/` files.

Each step is skipped if its resource doesn't exist, so it is safe to run more than once.

The starter toolkit also creates two IAM roles the script does not delete: the Gateway's execution role (`AgentCoreGatewayExecutionRole`, phase 3) and the online-evaluation execution role (phase 11). Remove them in the IAM console if you no longer need them.

---

## Completion checklist

| Phase | Done when |
|---|---|
| 0 | API key check succeeds; `aws sts get-caller-identity` works |
| 1 | Environment check prints `5/5 checks passed` |
| 2 | `spending_categorizer` is `READY` and its totals match the local tool |
| 3 | `scripts/gateway_smoke_test.py` passes |
| 4 | Seeded preferences are retrievable from Memory |
| 5 | Test user sign-in and client-credentials token both succeed |
| 6 | `budget_analyst` is `READY` and answers with computed figures |
| 7 | Agent answers with figures from a live page |
| 8 | `unified_finance_coach` reads preferences from Memory, answers with live data, sends transactions to the categorizer and calculations to the analyst, and declines off-topic requests |
| 9 | Session traces appear in CloudWatch |
| 10 | Default deny observed; Cedar rules allow and deny as expected |
| 11 | BudgetMate session evaluated; scope rule judges the out-of-scope turn; `evaluation_report.py --agent all` prints a table for each agent |
| 12 | `scripts/cleanup.py` preview finds nothing left to delete |

---

## Extending the project

### Switch the model

Set `MODEL_ID` in `.env` (and in the Runtime environment for deployed agents). Every component reads it through `budgetmate.config.get_model_id()` or `os.environ["MODEL_ID"]`.

### Add another API as a Gateway tool

1. Add an OpenAPI 3 spec to `src/budgetmate/gateway/openapi/` with a unique `operationId` for each operation. Declare the API key in `components.securitySchemes`, never as an operation parameter.
2. Register it in `SPEC_FILES` and `REQUIRED_API_KEYS` in `src/budgetmate/gateway/specs.py`, and add the key variable to `.env.example`.
3. Add a `TargetSpec` to `TARGETS` in `src/budgetmate/gateway/targets.py` saying where the Gateway sends the key (query parameter or header, and any prefix such as `"Bearer "`).
4. Rerun notebook 03 (it creates the new target), then add a tool for it in the unified agent and redeploy in notebook 08.

### Add a merchant rule or category

Add a `(keyword, category)` pair to `MERCHANT_RULES` in `agents/categorizer/spending_categorizer.py` (more specific keywords first), check it locally with notebook 02's "Step 3 · Try the tool on its own" cell, and redeploy the categorizer from notebook 02. Update the `%%writefile` cell in notebook 02 to match.

### Add another specialist agent

Follow the Budget Analyst pattern: an agent folder with its own entrypoint, a deployment notebook that saves `.state/<name>_info.json`, a tool in the coach that calls `_invoke_specialist`, its ARN in the coach's environment variables and in the `grant_coach_access` call in notebook 08, an `AgentTarget` in `budgetmate.evaluation`, and an entry in `scripts/cleanup.py`.
