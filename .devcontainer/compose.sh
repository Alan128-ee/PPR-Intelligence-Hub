#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname "$0")/.."
if [[ ! -f .local/codespaces/runtime.env ]]; then
  echo 'Сначала выполните bash .devcontainer/start.sh.' >&2
  exit 1
fi
unset PPR_CODESPACES_ORIGIN PPR_CODESPACES_PORT PPR_PORT COMPOSE_FILE COMPOSE_ENV_FILES COMPOSE_PROFILES COMPOSE_PROJECT_NAME
exec docker compose --env-file .local/codespaces/runtime.env -p ppr-codespaces -f compose.yaml -f compose.codespaces.yaml "$@"
