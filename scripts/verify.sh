#!/usr/bin/env bash
set -euo pipefail

# Unified local verification script for Nash0984/tax-benefits-policy-system.
# Usage: ./scripts/verify.sh [--fast]

FAST=0
for arg in "$@"; do
  case "$arg" in
    --fast) FAST=1 ;;
    -h|--help) echo "Usage: ./scripts/verify.sh [--fast]"; exit 0 ;;
    *) echo "Unknown option: $arg" >&2; exit 1 ;;
  esac
done

cd "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if command -v uv >/dev/null 2>&1; then
  RUN="uv run"
else
  RUN=""
fi

$RUN ruff check src/ tests/
$RUN mypy src/policy_system
if [[ "$FAST" -eq 0 ]]; then
  $RUN pytest -q
fi
echo "==> tax-benefits-policy-system verification passed."
