# BudgetMate AI

A multi-agent personal finance coach built on **Amazon Bedrock AgentCore** and **Strands Agents**.

BudgetMate AI helps users plan budgets and savings goals. The coach agent remembers each user's financial preferences, pulls live stock quotes and exchange rates through an AgentCore Gateway, and works with two specialist agents: the **Spending Categorizer** organizes bank transactions, and the **Budget Analyst** does exact calculations. All three run on managed AgentCore Runtimes, with tracing, policy enforcement and automated quality evaluations on top.

## Features

- **Budget coaching** – monthly budget allocation and savings-goal planning
- **Live financial data** – stock quotes and currency conversion exposed as MCP tools via AgentCore Gateway
- **Personal memory** – short- and long-term preference memory with AgentCore Memory
- **Secure access** – OAuth 2.0 (client credentials) with Amazon Cognito in front of the Gateway
- **Spending insights** – a specialist Spending Categorizer agent turns pasted bank transactions into category totals and finds recurring charges
- **Exact calculations** – a specialist Budget Analyst agent computes debt payoff plans, savings projections and compound growth with Python in the AgentCore Code Interpreter
- **Web research** – a managed browser for live rate research (notebook 07)
- **Operations** – CloudWatch tracing, Cedar-based tool authorization, and LLM-as-judge evaluations

## Architecture

```mermaid
flowchart TB
    user(["User"]) -->|prompt| agent

    subgraph runtime["AgentCore Runtime"]
        agent["BudgetMate coach<br/>Strands + Bedrock<br/>gpt-oss-120b"]
        categorizer["Spending Categorizer<br/>specialist agent"]
        analyst["Budget Analyst<br/>specialist agent"]
    end

    agent -->|"categorize_spending"| categorizer
    agent -->|"analyze_finances"| analyst
    analyst -->|"Python"| code["Code Interpreter"]
    agent -->|"MCP tools/call"| gateway["AgentCore Gateway"]
    agent -->|"preferences"| memory[("AgentCore Memory")]
    agent -.->|"OAuth token"| cognito["Amazon Cognito"]
    gateway -->|"stock quotes"| alpha["Alpha Vantage"]
    gateway -->|"exchange rates"| fx["ExchangeRate-API"]

    subgraph standalone["Standalone demo (notebook 07)"]
        browser["Browser"]
    end

    subgraph ops["Operations (notebooks 09-11)"]
        direction LR
        obs["Observability"]
        policy["Policy (Cedar)"]
        evals["Evaluations"]
    end

    alpha ~~~ standalone
    fx ~~~ ops
```

The coach uses the Gateway tools and Memory, and calls two specialist agents running on their own AgentCore Runtimes: the Spending Categorizer for transactions and the Budget Analyst for calculations (the analyst runs Python in the Code Interpreter). The Browser is demonstrated in notebook 07; to add it to the coach, see [Implementation Guide, phase 8](docs/implementation-guide.md#phase-8--unified-agent-notebook-08).

| Agent | Folder | Deployed in | Role | Evaluated with |
|---|---|---|---|---|
| `spending_categorizer` | `agents/categorizer/` | notebook 02 | Specialist: transactions into categories, totals and recurring charges | `evaluation_report.py --agent categorizer` |
| `budget_analyst` | `agents/analyst/` | notebook 06 | Specialist: exact calculations with the Code Interpreter | `evaluation_report.py --agent analyst` |
| `unified_finance_coach` | `agents/unified/` | notebook 08 | The coach users talk to: Gateway tools, Memory, delegates to both specialists | `evaluation_report.py` (on-demand + online) |

See [docs/architecture.md](docs/architecture.md) for the components, request flow and configuration, and [docs/implementation-guide.md](docs/implementation-guide.md) for a step-by-step build of the whole project.

## Repository layout

```
.
├── agents/
│   ├── categorizer/           # Spending Categorizer: transactions into categories and totals
│   ├── analyst/               # Budget Analyst: calculations with the Code Interpreter
│   └── unified/               # Coach: Gateway tools + Memory + both specialists
├── src/budgetmate/            # Shared Python package
│   ├── config.py              # Region, model ID, state-file locations
│   ├── auth/                  # Cognito OAuth config and user sign-in
│   ├── gateway/               # OpenAPI specs, Gateway target setup, MCP client
│   ├── memory/                # AgentCore Memory setup
│   ├── permissions.py         # lets the coach call its specialists and use Memory
│   └── evaluation.py, online_results.py, report.py   # evaluation reporting
├── notebooks/                 # Build and deployment steps, 01–11
├── scripts/                   # Setup, smoke tests, evaluation reports, cleanup
├── docs/                      # Implementation, architecture and deployment guides
├── .state/                    # Generated deployment state (git-ignored)
├── .env.example               # Environment variable template
└── pyproject.toml
```

## Getting started

**Prerequisites:** Python 3.10+, [uv](https://github.com/astral-sh/uv), and an AWS account with Amazon Bedrock AgentCore access and model access to `openai.gpt-oss-120b-1:0`.

```bash
git clone https://github.com/<your-username>/<your-repo>.git
cd <your-repo>
scripts/setup.sh            # installs dependencies and creates .env
```

Edit `.env`. The two API keys are free: sign up at [Alpha Vantage](https://www.alphavantage.co/support/#api-key) and [ExchangeRate-API](https://www.exchangerate-api.com/) (step-by-step in the [Implementation Guide](docs/implementation-guide.md#02-get-your-api-keys)), then check them with `uv run python scripts/check_external_apis.py`.

| Variable | Purpose |
|---|---|
| `AWS_REGION` | Region for all AgentCore resources (default `us-east-1`) |
| `MODEL_ID` | Bedrock model used by the agents (default `openai.gpt-oss-120b-1:0`) |
| `ALPHAVANTAGE_API_KEY`, `EXCHANGERATE_API_KEY` | External APIs behind the Gateway |
| `COGNITO_TEST_USERNAME`, `COGNITO_TEST_PASSWORD` | Test user for Cognito sign-in |

AWS credentials are taken from your usual AWS configuration (`aws login`, `AWS_PROFILE`, or SSO).

Then open the notebooks:

```bash
uv run jupyter lab notebooks/
```

## Notebooks

| # | Notebook | AgentCore capability |
|---|---|---|
| 01 | [Foundation](notebooks/01-foundation.ipynb) | Environment and access checks |
| 02 | [Runtime](notebooks/02-runtime-setup.ipynb) | Build and deploy the Spending Categorizer agent |
| 03 | [Gateway](notebooks/03-gateway-integration.ipynb) | Finance APIs as MCP tools, Cognito OAuth |
| 04 | [Memory](notebooks/04-memory-implementation.ipynb) | User preference memory |
| 05 | [Identity](notebooks/05-identity-oauth.ipynb) | Cognito test user and OAuth flows |
| 06 | [Code Interpreter](notebooks/06-code-interpreter.ipynb) | Sandboxed calculations; deploy the Budget Analyst agent |
| 07 | [Browser](notebooks/07-browser-tools.ipynb) | Live web research |
| 08 | [Final integration](notebooks/08-final-integration.ipynb) | Deploy the coach, connected to both specialists |
| 09 | [Observability](notebooks/09-observability.ipynb) | Sessions, traces and spans in CloudWatch |
| 10 | [Policy](notebooks/10-policy.ipynb) | Cedar policies on Gateway tools |
| 11 | [Evaluations](notebooks/11-evaluations.ipynb) | Quality scoring of the BudgetMate agent |

Run them in order: notebook 08 connects the coach to the agents deployed in 02 and 06, and notebook 11 evaluates the coach. Each notebook saves the IDs of the resources it creates to `.state/` so later notebooks can reuse them. The [Implementation Guide](docs/implementation-guide.md) explains each step in detail; deployment order, created resources and cleanup are in [docs/deployment.md](docs/deployment.md).

## Testing and evaluation

The project is tested against a live deployment: the APIs, the Gateway, and the quality of all three agents through AgentCore Evaluations and CloudWatch metrics.

```bash
uv run python scripts/check_external_apis.py   # call the external APIs directly
uv run python scripts/gateway_smoke_test.py    # call the tools through a deployed Gateway
uv run python scripts/evaluation_report.py     # full evaluation report with one combined summary table
uv run python scripts/evaluation_report.py --agent analyst   # the same report for the Budget Analyst
uv run python scripts/evaluation_report.py --agent categorizer   # ... and for the Spending Categorizer
uv run python scripts/evaluation_report.py --agent all       # all three agents, then an overall result
uv run python scripts/evaluate_agent.py        # on-demand evaluation only
uv run python scripts/show_online_results.py   # online results and metrics from CloudWatch only
```

`evaluation_report.py` runs an on-demand evaluation of a test conversation, reads the online evaluation results (CloudWatch Logs) and metrics (CloudWatch Metrics), and finishes with one summary table: per evaluator, the count, average and lowest score from each source, an overall score and a PASS / WARN / FAIL status. It exits with status 1 if any evaluator fails or returns errors, 2 if there is no data at all, and 0 otherwise (WARN still passes), so it can gate a deployment. Add `--details` to also print every individual result.

The default evaluators are `Builtin.GoalSuccessRate`, `Builtin.Correctness`, `Builtin.ToolSelectionAccuracy` and `Builtin.ToolParameterAccuracy`; notebook 11's online config also includes the custom scope evaluator `budgetmate_quality_with_scope`.

`--agent` picks the agent: `coach` (default), `analyst`, `categorizer` or `all`. Each agent gets its own table and its own test prompts: calculations for the analyst (debt payoff, savings goal, compound growth, budget vs actual), and transaction statements for the categorizer (known merchants, unknown merchants, recurring charges). The analyst and categorizer reports are on-demand only, because the online evaluation config from notebook 11 watches the coach. `--agent all` evaluates all three and ends with an overall table (one line per agent with its PASS / WARN / FAIL status, and a final result such as `All agents PASS` or `No failures - check: <agent>`). The coach's report also covers both specialists indirectly: its debt payoff and transactions questions check that the coach delegates with complete inputs and relays correct numbers.

`evaluate_agent.py` sends a test conversation to the coach from notebook 08 (or to a specialist with `--agent analyst` / `--agent categorizer`), runs AgentCore Evaluations on it and prints each score with the judge's explanation, plus a summary table. Use `--session-id` to evaluate an existing conversation, `-e` to choose evaluators, and `--fail-under 0.5` to make it exit with an error when any score is too low (useful in CI). `show_online_results.py` prints the scores that online evaluation has stored in CloudWatch Logs and CloudWatch Metrics, so you don't need the AWS console.

## Cleanup

Notebooks 09 and 10 delete their own resources in their last cell. Everything else (evaluation config, the three agent runtimes, Gateway, Cognito, credential providers, Memory and `.state/`) is deleted by one script (preview first, then `--yes`):

```bash
uv run python scripts/cleanup.py
uv run python scripts/cleanup.py --yes
```

Run the evaluation reports before cleaning up. See [docs/deployment.md](docs/deployment.md#cleanup) for details.

## Security

- Credentials are read from the environment or `.env`; nothing secret is stored in source.
- The external API keys live in AgentCore Identity credential providers and are added by the Gateway; the agent and the model never see them.
- `.env` and `.state/` (account IDs, ARNs, OAuth client secrets) are git-ignored.
- The deployed agent receives the Gateway's OAuth client secret as a Runtime environment variable. For production, consider storing it in AWS Secrets Manager or an AgentCore Identity OAuth2 credential provider instead.
- Clear notebook outputs before committing.

## License

MIT. See [LICENSE](LICENSE).
