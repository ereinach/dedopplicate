#!/bin/sh
# Start the Avalanche operator (gRPC 7533, browser UI + REST 7535; 7433/7435 are left free for other projects) for the three flows.
# The reviewer agent uses DEDOPPLICATE_LM / DEDOPPLICATE_SUB_LM (see README, "Model access").
cd "$(dirname "$0")"
# Machine-specific settings (model, Codex profile, data folder) go in .env.local, which git ignores.
[ -f .env.local ] && . ./.env.local
export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}"
export GRPC_VERBOSITY="${GRPC_VERBOSITY:-ERROR}"
exec .venv/bin/ava operator --port 7533 --webhook-port 7534 --web-port 7535 --log-level INFO "$@"
