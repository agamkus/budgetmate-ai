#!/usr/bin/env python3
"""
Budget Analyst (BudgetMate AI specialist agent)
Computes exact answers to personal finance calculations with the AgentCore Code Interpreter:
debt payoff plans, savings projections, compound growth and budget vs actual.
The unified BudgetMate coach calls this agent through its analyze_finances tool.
Configuration comes from environment variables set on the AgentCore Runtime.
"""

import os
from typing import Any, Dict

from bedrock_agentcore.runtime import BedrockAgentCoreApp
from strands import Agent
from strands.models import BedrockModel
from strands_tools.code_interpreter import AgentCoreCodeInterpreter

REGION = os.environ.get("AWS_REGION", "us-east-1")
MODEL_ID = os.environ.get("MODEL_ID", "openai.gpt-oss-120b-1:0")

SYSTEM_PROMPT = """
You are the Budget Analyst, a specialist working for BudgetMate AI, a personal finance coach.
You receive personal finance calculation requests and answer them with exact numbers.

Rules:
- Always compute with the code interpreter (Python). Never estimate figures without running code.
- Use the numbers given in the request. If something essential is missing, choose a reasonable
  value and state it as an assumption.
- Unless told otherwise, compound interest monthly and assume payments at the end of each month.
- Reply in exactly this format:
  Summary: one or two sentences with the key result.
  Results: a short list of the key numbers (money rounded to cents, time in months and years).
  Assumptions: a short list of the assumptions you made.
- Only calculate. Do not recommend specific securities or give individual investment advice.
- Only handle personal finance calculations. If the request is about anything else, reply that it
  is outside what you can calculate.
"""

code_interpreter = AgentCoreCodeInterpreter(region=REGION)

analyst = Agent(
    model=BedrockModel(model_id=MODEL_ID),
    tools=[code_interpreter.code_interpreter],
    system_prompt=SYSTEM_PROMPT,
    callback_handler=None,
)

app = BedrockAgentCoreApp()


@app.entrypoint
def invoke_budget_analyst(payload: Dict[str, Any]) -> str:
    """AgentCore Runtime entrypoint: {"prompt": "<calculation request>"} -> analysis text"""
    question = str(payload.get("prompt", "")).strip()
    if not question:
        return "Please send a calculation request in the 'prompt' field."
    try:
        # str(result) joins every text block and skips reasoning blocks
        return str(analyst(question)).strip()
    except Exception as e:
        return f"Error processing request: {str(e)}"


if __name__ == "__main__":
    app.run()
