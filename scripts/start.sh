#!/bin/bash
# Start OmniArbitrage in dry-run mode

cd "$(dirname "$0")/.."

# Activate virtual environment if exists
if [ -d "venv" ]; then
    source venv/bin/activate
fi

# Run in dry-run mode
python -m omni_arb.main --dry-run "$@"
