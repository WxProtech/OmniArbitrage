#!/bin/bash
# Start the API server

cd "$(dirname "$0")/.."

# Activate virtual environment if exists
if [ -d "venv" ]; then
    source venv/bin/activate
fi

# Run API server
python -m omni_arb.main --api-only "$@"
