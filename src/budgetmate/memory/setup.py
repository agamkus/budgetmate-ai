"""AgentCore Memory setup for BudgetMate AI.

Creates (or reuses) a Memory resource with user-preference, semantic and summary
strategies. Run directly with ``python -m budgetmate.memory.setup``.
"""

import logging

from bedrock_agentcore.memory import MemoryClient
from bedrock_agentcore.memory.constants import StrategyType
from botocore.exceptions import ClientError

from budgetmate.config import get_region, save_state

REGION = get_region()
MEMORY_NAME = "BudgetMateMemory"

# Setup logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger("finance-memory")

def create_finance_memory():
    """Create AgentCore Memory resource for finance agent"""

    # Initialize Memory Client
    print("Creating AgentCore Memory for Finance Agent...")
    client = MemoryClient(region_name=REGION)

    # Define memory strategies for personal finance coaching
    strategies = [
        {
            StrategyType.USER_PREFERENCE.value: {
                "name": "FinancePreferences",
                "description": "Captures user financial preferences and behavior",
                "namespaces": ["finance/user/{actorId}/preferences"]
            }
        },
        {
            StrategyType.SEMANTIC.value: {
                "name": "FinanceSemantic",
                "description": "Stores financial facts and goal information",
                "namespaces": ["finance/user/{actorId}/semantic"]
            }
        },
        {
            StrategyType.SUMMARY.value: {
                "name": "FinanceSummary",
                "description": "Maintains conversation summaries for context",
                "namespaces": ["finance/user/{actorId}/summary"]
            }
        }
    ]

    # Create memory resource
    try:
        memory = client.create_memory_and_wait(
            name=MEMORY_NAME,
            strategies=strategies,
            description="Memory for AI Personal Finance Coach agent",
            event_expiry_days=365,  # Keep financial memories for 1 year
        )
        memory_id = memory['id']
        logger.info(f"Created memory: {memory_id}")

        return memory_id, client

    except ClientError as e:
        if e.response['Error']['Code'] == 'ValidationException' and "already exists" in str(e):
            # If memory already exists, retrieve its ID
            memories = client.list_memories()
            memory_id = next((m['id'] for m in memories if m['id'].startswith(MEMORY_NAME)), None)
            logger.info(f"Memory already exists. Using existing memory ID: {memory_id}")
            return memory_id, client
        else:
            raise e

    except Exception as e:
        logger.error(f"ERROR: {e}")
        raise e

def get_namespaces(client: MemoryClient, memory_id: str):
    """Get namespace mapping for memory strategies"""
    strategies = client.get_memory_strategies(memory_id)
    return {i["type"]: i["namespaces"][0] for i in strategies}

def seed_financial_preferences(client: MemoryClient, memory_id: str, user_id: str):
    """Seed initial financial preferences for demonstration"""

    # Sample finance interactions to establish preferences
    finance_interactions = [
        ("I'm pretty risk-averse, I'd rather grow my savings slowly than lose money.", "USER"),
        ("Noted! I'll focus on low-risk vehicles like high-yield savings accounts and CDs for your goals.", "ASSISTANT"),
        ("My top priority right now is building up an emergency fund before anything else.", "USER"),
        ("Perfect! I'll help you prioritize your emergency fund and hold off on riskier goals until it's funded.", "ASSISTANT"),
        ("I bring home about $5000 a month and want to save at least 20% of that.", "USER"),
        ("That's a solid savings rate! I can help you build a budget that sets aside $1000/month toward your goals.", "ASSISTANT"),
        ("I also have some credit card debt I'd like to pay off faster.", "USER"),
        ("Got it! I'll factor debt payoff into your monthly allocation alongside your savings goals.", "ASSISTANT")
    ]

    try:
        client.create_event(
            memory_id=memory_id,
            actor_id=user_id,
            session_id="preference_setup",
            messages=finance_interactions
        )
        print(f"Seeded financial preferences for user: {user_id}")

    except Exception as e:
        print(f"WARNING: Error seeding preferences: {e}")

if __name__ == "__main__":
    # Create memory resource
    memory_id, client = create_finance_memory()

    # Display memory strategies
    print("\nMemory Strategies:")
    strategies = client.get_memory_strategies(memory_id)
    for strategy in strategies:
        print(f"  • {strategy['name']}: {strategy['description']}")

    # Seed sample preferences
    sample_user_id = "finance_user_001"
    seed_financial_preferences(client, memory_id, sample_user_id)

    # Save memory info for notebooks
    memory_info = {
        "memory_id": memory_id,
        "memory_name": MEMORY_NAME,
        "region": REGION,
        "strategies": [s["type"] for s in strategies],
        "user_id": sample_user_id,                 # same keys as notebook 04, read by notebook 08
        "session_id": "finance_session_001",
    }

    path = save_state("memory_info.json", memory_info)
    print(f"\nMemory information saved to {path}")
    print(f"Memory ID: {memory_id}")
    print("Ready for integration with finance agent!")
