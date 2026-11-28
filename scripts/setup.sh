#!/usr/bin/env bash
# Set up the BudgetMate AI development environment.
#
#   scripts/setup.sh
#
# Installs the locked dependencies (including the budgetmate package in editable mode)
# and creates .env from .env.example if it does not exist.
set -euo pipefail

cd "$(dirname "$0")/.."
echo "Project root: $(pwd)"

if ! command -v uv >/dev/null 2>&1; then
    echo "ERROR: uv is not installed. Install it with:"
    echo "  curl -LsSf https://astral.sh/uv/install.sh | sh"
    exit 1
fi

echo "Installing dependencies..."
uv sync

if [ ! -f .env ]; then
    cp .env.example .env
    echo "Created .env from .env.example - fill in your values before running the notebooks."
fi

# Warn about API keys that are still unset (in the shell or in .env)
missing=()
for key in ALPHAVANTAGE_API_KEY EXCHANGERATE_API_KEY; do
    value="${!key:-}"
    if [ -z "$value" ]; then
        value="$(grep -E "^${key}=" .env | cut -d= -f2- || true)"
    fi
    if [ -z "$value" ] || [ "$value" = "your-key-here" ]; then
        missing+=("$key")
    fi
done
if [ ${#missing[@]} -gt 0 ]; then
    echo "WARNING: These API keys are not set yet (needed from notebook 03 on): ${missing[*]}"
fi

echo "Setup complete."
echo "  Check the API keys:  uv run python scripts/check_external_apis.py"
echo "  Start the notebooks: uv run jupyter lab notebooks/"
