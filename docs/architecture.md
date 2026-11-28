# Architecture

## System overview

BudgetMate runs three agents on AgentCore Runtime. The coach is the only one users talk to; it reaches live data through the Gateway, remembers users in Memory, and hands transactions and calculations to its two specialists.

```mermaid
flowchart LR
    user(["User, notebook or script<br/>(AWS SigV4)"])

    subgraph rt["AgentCore Runtime"]
        coach["Coach<br/>unified_finance_coach"]
        cat["Spending Categorizer<br/>spending_categorizer"]
        ana["Budget Analyst<br/>budget_analyst"]
    end

    subgraph gw["AgentCore Gateway: BudgetMateGateway"]
        sq["StockQuote target"]
        fxt["ExchangeRate target"]
        keys["Identity credential providers<br/>(API keys)"]
    end

    mem[("AgentCore Memory<br/>BudgetMateMemory")]
    ci["Code Interpreter"]
    cognito["Amazon Cognito<br/>client-credentials token"]
    bedrock["Amazon Bedrock<br/>openai.gpt-oss-120b-1:0"]
    alpha["Alpha Vantage"]
    er["ExchangeRate-API"]
    cw["CloudWatch<br/>traces, logs, evaluations"]

    user -->|InvokeAgentRuntime| coach
    coach -->|categorize_spending| cat
    coach -->|analyze_finances| ana
    ana -->|runs Python| ci
    coach <-->|"preferences (read / save)"| mem
    coach -.->|get token| cognito
    coach -->|"MCP tools/call"| gw
    keys -.->|adds key| sq
    keys -.->|adds key| fxt
    sq --> alpha
    fxt --> er
    coach & cat & ana -->|model calls| bedrock
    rt -.->|OpenTelemetry| cw
```

Solid arrows are calls; dotted arrows are supporting steps (getting a token, adding an API key, sending traces). The sequence diagram under [Request flow](#request-flow) shows the same calls in order for one request.

## Components

| Component | AgentCore service | Where |
|---|---|---|
| Coach agent | Runtime | `agents/unified/unified_finance_agent.py` (notebook 08) |
| Spending Categorizer agent | Runtime | `agents/categorizer/spending_categorizer.py` (notebook 02) |
| Budget Analyst agent | Runtime + Code Interpreter | `agents/analyst/budget_analyst.py` (notebook 06) |
| Finance APIs as tools | Gateway (MCP) | OpenAPI specs in `src/budgetmate/gateway/openapi/` (notebook 03) |
| Inbound auth | Identity + Amazon Cognito | `src/budgetmate/auth/` (notebooks 03, 05) |
| User preferences | Memory | `src/budgetmate/memory/setup.py` (notebook 04) |
| Calculations | Code Interpreter | used by the Budget Analyst through `strands_tools.code_interpreter` (notebook 06) |
| Web research | Browser | `strands_tools.browser` (notebook 07) |
| Tracing | Observability | CloudWatch Transaction Search (notebook 09) |
| Tool authorization | Policy (Cedar) | notebook 10 |
| Quality | Evaluations | notebook 11 |

## Request flow

```mermaid
sequenceDiagram
    participant C as Client
    participant R as Runtime agent
    participant B as Bedrock model
    participant M as Memory
    participant Co as Cognito
    participant G as Gateway
    participant X as External API
    participant SC as Spending Categorizer
    participant A as Budget Analyst
    participant CI as Code Interpreter

    C->>R: invoke(prompt)
    R->>M: get_user_preferences
    M-->>R: saved preferences
    R->>B: reason and choose tools
    R->>Co: client_credentials token request
    Co-->>R: access token
    R->>G: MCP tools/call with Bearer token
    G->>X: REST call with stored API key
    X-->>G: data
    G-->>R: tool result
    opt transactions shared
        R->>SC: categorize_spending (InvokeAgentRuntime)
        SC-->>R: category totals, recurring charges
    end
    opt calculation needed
        R->>A: analyze_finances (InvokeAgentRuntime)
        A->>CI: run Python
        CI-->>A: exact results
        A-->>R: summary, results, assumptions
    end
    R->>B: compose answer
    R->>M: save_finance_memory
    R-->>C: answer
```

1. The Runtime receives `{"prompt": "..."}` and passes it to the Strands agent.
2. The agent reads the user's saved preferences from Memory.
3. For live data it obtains an OAuth access token from Cognito (client-credentials flow) and calls the Gateway's MCP endpoint. The Gateway adds the provider API key from its credential provider and calls the external API defined by the OpenAPI spec.
4. When the user shares transactions it calls `categorize_spending`, which invokes the Spending Categorizer runtime. Its deterministic tool returns category totals, income, transfers and recurring charges.
5. For calculations beyond simple arithmetic it calls `analyze_finances`, which invokes the Budget Analyst runtime. The analyst runs Python in the Code Interpreter and returns a summary, the key numbers and its assumptions. For budget-vs-actual questions the coach passes the categorizer's totals to the analyst.
6. The model composes the answer; important decisions are written back to Memory.

## Multi-agent design

| | Coach (`unified_finance_coach`) | Spending Categorizer (`spending_categorizer`) | Budget Analyst (`budget_analyst`) |
|---|---|---|---|
| Talks to | the user | the coach | the coach |
| Tools | Gateway tools, Memory, `categorize_spending`, `analyze_finances` | `categorize_transactions` (deterministic rules and totals) | Code Interpreter |
| Output | conversational coaching | fixed format: Summary, Categories, Recurring charges, Notes | fixed format: Summary, Results, Assumptions |
| Invoked with | AWS SigV4 (`InvokeAgentRuntime`) | AWS SigV4 from the coach's execution role | AWS SigV4 from the coach's execution role |
| Deployed in | notebook 08 | notebook 02 | notebook 06 |
| Evaluated with | `evaluation_report.py` (on-demand + online) | `evaluation_report.py --agent categorizer` (on-demand) | `evaluation_report.py --agent analyst` (on-demand) |

`--agent all` evaluates all three agents in one run.

The coach invokes the specialists with `bedrock-agentcore:InvokeAgentRuntime`. The execution roles the starter toolkit creates for HTTP agents do not include that permission, and they only include Memory permissions for memories the toolkit manages. So notebook 08 adds one inline policy to the coach's role (`BudgetMateCoachAccess`, from `budgetmate.permissions.grant_coach_access`), limited to the two specialists' ARNs and the BudgetMate Memory. Each coach session uses one session per specialist, so repeated calls in a conversation reuse the same context (and the analyst's sandbox). If a specialist's ARN (`SPENDING_CATEGORIZER_ARN`, `BUDGET_ANALYST_ARN`) is not set, the coach still works and that tool reports the specialist is not configured.

The Spending Categorizer keeps the model away from arithmetic: parsing, categorizing and totals are deterministic code, and the model only chooses categories for merchants the rules don't recognize (by calling the tool again with `extra_rules`).

## Gateway tools

| Target | Spec | Operations | Key sent as | API key variable |
|---|---|---|---|---|
| `StockQuote` | `stockquote.json` | `getStockQuote` | query parameter `apikey` | `ALPHAVANTAGE_API_KEY` |
| `ExchangeRate` | `exchangerate.json` | `getExchangeRates`, `convertCurrency` | header `Authorization: Bearer <key>` | `EXCHANGERATE_API_KEY` |

Targets and their API-key credential providers are created by `budgetmate.gateway.targets` (re-run safe). The specs declare the key only as a security scheme, never as an operation parameter, so it is not a tool input. `budgetmate.gateway.mcp` is a small MCP (JSON-RPC 2.0) client used by the notebooks and `scripts/gateway_smoke_test.py`.

## Configuration

All settings come from environment variables (see `.env.example`) and are resolved in `src/budgetmate/config.py`:

| Setting | Variable | Default |
|---|---|---|
| Region | `AWS_REGION`, then `AWS_DEFAULT_REGION` (the notebooks set both, because boto3 only reads `AWS_DEFAULT_REGION`) | `us-east-1` |
| Model | `MODEL_ID` | `openai.gpt-oss-120b-1:0` |
| State directory | `BUDGETMATE_STATE_DIR` | `.state/` |

The deployed agents read the same variables. Notebook 08 passes the Gateway, Memory and OAuth settings and the two specialists' ARNs (`SPENDING_CATEGORIZER_ARN`, `BUDGET_ANALYST_ARN`) to the unified agent as Runtime environment variables (`Runtime.launch(env_vars=...)`). Notebooks 02 and 06 pass `AWS_REGION` and `MODEL_ID` to the specialists the same way.

## Deployment state

Resource identifiers are written to `.state/` as they are created and read back by later steps:

| File | Written by | Contents |
|---|---|---|
| `categorizer_info.json` | notebook 02 | Spending Categorizer ARN and ECR image |
| `cognito_config.json` | notebook 03 | Cognito user pool, app client and secret |
| `gateway_info.json` | notebook 03 | Gateway ID, MCP URL, token endpoint, OAuth client and tools |
| `memory_info.json` | notebook 04 | Memory ID |
| `analyst_info.json` | notebook 06 | Budget Analyst ARN |
| `final_deployment_info.json` | notebook 08 | unified agent ARN and ID, resources used, tool list, specialist ARNs |
| `online_eval_config.json`, `evaluation_resources.json` | notebook 11 | online evaluation config and custom evaluator IDs |
| `observability/`, `policy/` | notebooks 09, 10 | generated agent code and `observability_config.json` / `policy_config.json` (removed by their cleanup cells) |
| `evaluation/` | notebook 11 and the evaluation scripts | on-demand results (`eval_results/`) and saved reports (`reports/`) |

These files contain account-specific IDs and an OAuth client secret, which is why `.state/` is git-ignored.

## Design notes

- **Agents are self-contained.** Each folder under `agents/` is built into its own container image by AgentCore, so the agents do not import the `budgetmate` package.
- **Idempotent setup.** Cognito configuration is saved and reused, and the Gateway, its targets and credential providers are found by name and updated, so re-running a notebook does not create duplicates.
- **IAM-authenticated runtime.** The unified agent's runtime accepts AWS SigV4 calls, so notebooks, scripts and AgentCore Evaluations can invoke it with AWS credentials. Cognito protects the Gateway. To expose the agent to end users, add a JWT authorizer to the runtime.
- **Answer text.** Agents return `str(result)`, which joins the answer's text blocks and skips the reasoning blocks GPT-OSS models produce.
- **One cleanup command.** `scripts/cleanup.py` deletes every resource recorded in `.state/` and the agent folders.
- **One model setting.** Switching models only needs `MODEL_ID` changed.
