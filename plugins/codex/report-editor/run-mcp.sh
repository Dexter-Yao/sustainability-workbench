# ABOUTME(en): Starts the packaged Python runtime from the installed plugin directory.
set -eu

plugin="$(CDPATH= cd "$(dirname "$0")" && pwd -P)"
python="${SUSTAINABILITY_WORKBENCH_PYTHON:-$(command -v python3.12 || true)}"
if [ -z "$python" ]; then
  printf '%s\n' 'Set SUSTAINABILITY_WORKBENCH_PYTHON to an installed CPython 3.12 executable.' >&2
  exit 1
fi

exec "$python" -I -S -B "$plugin/bootstrap.py" "$@"
