# ABOUTME(en): Runs the installed panel against the operator's local report runtime and project.
set -eu

: "${SUSTAINABILITY_WORKBENCH_REPO:?Set the path to the Sustainability Workbench checkout}"
: "${SUSTAINABILITY_WORKBENCH_PROJECT:?Set the path to your selected report project}"
runtime="${SUSTAINABILITY_WORKBENCH_PYTHON:-$SUSTAINABILITY_WORKBENCH_REPO/backend/.venv/bin/python}"
test -x "$runtime" && test -d "$SUSTAINABILITY_WORKBENCH_REPO/backend/src/sustainability_desk" || {
  printf '%s\n' 'Set up the local Python runtime as described in the plugin README.' >&2
  exit 1
}

export PYTHONPATH="$SUSTAINABILITY_WORKBENCH_REPO/backend/src"
exec "$runtime" -m sustainability_desk.plugin_integration.mcp_server \
  --assets "$PWD" --project "$SUSTAINABILITY_WORKBENCH_PROJECT"
