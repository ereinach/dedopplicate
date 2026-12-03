#!/bin/sh
# Start the review app backend on http://127.0.0.1:8765 (needs ./run_operator.sh running).
cd "$(dirname "$0")"
[ -f .env.local ] && . ./.env.local
export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}"
exec .venv/bin/uvicorn app.server:api --host 127.0.0.1 --port 8765 "$@"
