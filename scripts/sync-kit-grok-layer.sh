#!/usr/bin/env bash
# Dogfood Grok/Cursor на репозитории кита (без .ai/managed/). См. docs/agent-guides/kit-grok-autonomous-loop.md
set -euo pipefail
here=$(cd "$(dirname "$0")/.." && pwd)
exec python3 -m ai_ops_kit.devtools.kit_grok_sync "$here"
