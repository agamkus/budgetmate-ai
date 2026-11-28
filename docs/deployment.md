# Deployment

## Prerequisites

- An AWS account with access to Amazon Bedrock AgentCore in your region (default `us-east-1`)
- Model access enabled in the Bedrock console for `openai.gpt-oss-120b-1:0`
- IAM permissions for Bedrock AgentCore, Amazon Cognito, Amazon ECR, AWS CodeBuild, IAM role creation, AWS Lambda (notebook 10), AWS Secrets Manager (API-key credential providers) and Amazon CloudWatch
- Free API keys from [Alpha Vantage](https://www.alphavantage.co/support/#api-key) and [ExchangeRate-API](https://www.exchangerate-api.com/); see [how to get them](implementation-guide.md#02-get-your-api-keys)
- Python 3.10+ and [uv](https://github.com/astral-sh/uv)

## Setup

```bash
scripts/setup.sh                 # install dependencies and create .env
aws login                        # or export AWS_PROFILE=<profile>
uv run jupyter lab notebooks/
```

Jupyter runs inside the project's `.venv`, so the default **Python 3** kernel has every dependency. Run the notebooks in order. The [Implementation Guide](implementation-guide.md) explains what each one does.

The order matters for the agents: deploy the Spending Categorizer (02) and the Budget Analyst (06) before the coach (08), because notebook 08 reads their ARNs from `.state/` and gives the coach permission to call them. Notebook 11 needs the coach from 08.

## Resources created

| Notebook | Resources |
|---|---|
| 02 | Runtime agent `spending_categorizer`, ECR repository, CodeBuild project, execution role |
| 03 | Cognito user pool and app client, Gateway `BudgetMateGateway` with 2 targets, 2 API-key credential providers |
| 04 | Memory `BudgetMateMemory` |
| 05 | Cognito test user (in the notebook 03 user pool) |
| 06 | Runtime agent `budget_analyst`, ECR repository, CodeBuild project, execution role |
| 08 | Runtime agent `unified_finance_coach` (with an inline policy allowing it to invoke `spending_categorizer` and `budget_analyst` and to use `BudgetMateMemory`) |
| 09 | Runtime agent `observability_agent` |
| 10 | Gateway `InsuranceUnderwritingGateway`, Policy Engine, 3 Lambda functions, Cognito user pool |
| 11 | Custom evaluator `budgetmate_quality_with_scope`, online evaluation config `budgetmate_quality_monitor` on `unified_finance_coach`, IAM execution role for online evaluation |

The Code Interpreter and Browser sandboxes (notebooks 06 and 07) are AWS-managed and temporary. The three agent runtimes (`spending_categorizer`, `budget_analyst`, `unified_finance_coach`) stay deployed until cleanup.

| Agent | Deployed in | State file | Called by |
|---|---|---|---|
| `spending_categorizer` | notebook 02 | `.state/categorizer_info.json` | the coach (`categorize_spending`) |
| `budget_analyst` | notebook 06 | `.state/analyst_info.json` | the coach (`analyze_finances`) |
| `unified_finance_coach` | notebook 08 | `.state/final_deployment_info.json` | users, notebook 11 and the evaluation scripts |

## Verify the deployment

```bash
uv run python scripts/check_external_apis.py               # API keys work
uv run python scripts/gateway_smoke_test.py                # Gateway tools work (after notebook 03)
uv run python scripts/evaluation_report.py --agent all     # evaluate all three agents (after notebook 08)
```

`evaluation_report.py` prints one summary table per agent (on-demand scores, plus online scores and CloudWatch metrics for the coach) and an overall result. It exits with 0 when no agent fails (an agent in WARN still passes), 1 when any evaluator fails or returns errors, and 2 when an agent has no evaluation data (for example, it is not deployed). Use `--agent coach`, `analyst` or `categorizer` for a single agent. The [Implementation Guide, phase 11](implementation-guide.md#phase-11--evaluations-notebook-11) explains the columns and options.

## Cleanup

Notebooks 09 and 10 end with a cleanup cell that removes everything they created. Notebook 11's cleanup cell deletes its evaluator and online config; run the evaluation reports first, or skip that cell and let the script delete them. Everything else is removed with one command:

```bash
uv run python scripts/cleanup.py          # preview
uv run python scripts/cleanup.py --yes    # delete
```

It deletes, in order:
1. notebook 11's online evaluation config and custom evaluator;
2. the three agent runtimes (`unified_finance_coach`, `budget_analyst`, `spending_categorizer`), with their ECR repositories, CodeBuild projects and IAM roles;
3. the Gateway, with its targets and Cognito user pool;
4. the API-key credential providers;
5. the Memory;
6. the local `.state/` files.

Each step is skipped if its resource no longer exists. The coach's `BudgetMateCoachAccess` policy is removed with its role. Two IAM roles are not deleted: the Gateway's execution role (`AgentCoreGatewayExecutionRole`, created by the toolkit in notebook 03 and reused by notebook 10) and the online-evaluation execution role from notebook 11. Remove them in the IAM console if you no longer need them.

## Troubleshooting

| Problem | Fix |
|---|---|
| `AccessDeniedException` when invoking the model | Enable model access for `MODEL_ID` in the Bedrock console for your region |
| Credentials not found / expired | Run `aws login` (or refresh your SSO session) and restart the Jupyter kernel |
| `ModuleNotFoundError: budgetmate` | Run `scripts/setup.sh` and start Jupyter with `uv run jupyter lab` |
| Missing API keys in notebook 03 | Set them in `.env`; the notebook reads it with `python-dotenv` |
| Gateway calls return `invalid_grant` | Re-run the Cognito cell in notebook 03; it re-enables the `client_credentials` flow |
| "Gateway exists but trusts a different Cognito client" | `.state/` was deleted while the Gateway still exists. Run `uv run python scripts/cleanup.py --yes`, then rerun notebook 03 |
| Currency tool returns `invalid-key` | Check `EXCHANGERATE_API_KEY` with `scripts/check_external_apis.py`, then rerun notebook 03 to update the credential provider |
| Notebook 05 asks for `COGNITO_TEST_PASSWORD` | Set it in `.env` (8+ characters with upper and lower case, a number and a symbol) and restart the kernel |
| Coach answers "Budget Analyst not configured" | Run notebook 06 (deploys the analyst and writes `.state/analyst_info.json`), then rerun notebook 08 |
| Coach answers "Spending Categorizer not configured" | Run notebook 02 (deploys the categorizer and writes `.state/categorizer_info.json`), then rerun notebook 08 |
| `analyze_finances`, `categorize_spending` or the memory tools return `AccessDeniedException` | Rerun the "Let the coach reach its specialists and Memory" cell in notebook 08; IAM changes can take a minute to apply |
| `evaluation_report.py` shows NO DATA / exits with 2 | The agent is not deployed (its `.state/` file is missing), or the spans have not reached CloudWatch yet; wait a few minutes and rerun |
| Report says "no config found" for online results | Notebook 11's online config was deleted (its cleanup cell) or never created; rerun Part 6 (online evaluation) of notebook 11, or use `--skip-online` |
| Memory retrieval returns nothing | Long-term memories are extracted asynchronously; the notebook polls for up to 3 minutes. Rerun the cell later if needed |
| Notebook can't find earlier resources | `.state/` is local and git-ignored, so a fresh clone starts empty. Check that the matching file exists in `.state/` and re-run the notebook that creates it (see the table in the [Implementation Guide](implementation-guide.md#how-the-phases-pass-resources-to-each-other-state)) |
| An agent is deployed but its `.state/` file is gone (new machine, deleted folder) | Rerun its deploy notebook (`auto_update_on_conflict=True` updates the existing runtime and rewrites the file), or recreate the file by hand: `{"agent_name": ..., "agent_id": ..., "agent_arn": ...}` with the values from the AgentCore console |
