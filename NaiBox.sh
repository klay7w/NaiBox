#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

if [[ -x "$ROOT/.venv/bin/python" ]]; then
    PYTHON="$ROOT/.venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
    PYTHON="$(command -v python3)"
else
    echo "未找到 Python 3.10+ 环境，请先参考 docs/development.md 创建 .venv。" >&2
    exit 1
fi

nohup "$PYTHON" "$ROOT/src/control.pyw" "$@" >/dev/null 2>&1 &
