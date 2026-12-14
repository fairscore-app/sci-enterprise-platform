#!/usr/bin/env bash
# run-tests.sh — run the full test suite (backend + language optimizer).
# Usage: ./scripts/run-tests.sh
# Requires: Docker running, images built (docker compose build).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BOLD='\033[1m'
NC='\033[0m'

pass=0
fail=0
failed_suites=()

divider() {
    echo -e "\n${BOLD}══════════════════════════════════════════════════════${NC}"
}

run_suite() {
    local name="$1"; shift
    divider
    echo -e "${BOLD}  $name${NC}"
    divider
    if "$@"; then
        echo -e "\n${GREEN}✓  $name passed${NC}"
        pass=$((pass + 1))
    else
        echo -e "\n${RED}✗  $name FAILED${NC}"
        fail=$((fail + 1))
        failed_suites+=("$name")
    fi
}

# ── Backend: 329 tests ────────────────────────────────────────────────────────
run_suite "Backend — SCI pipeline + API routes + static data" \
    docker compose run --rm backend pytest -v --tb=short

# ── Language Optimizer: 151 tests ─────────────────────────────────────────────
# Uses docker-compose.test.yml to override the entrypoint (which normally starts
# uvicorn) so pytest runs instead. ENABLE_TIER2=false skips CodeBERT loading.
run_suite "Language Optimizer — rule engine + validator + server routes + queue" \
    docker compose \
        -f docker-compose.yml \
        -f docker-compose.test.yml \
        run --rm language-optimizer

# ── Summary ───────────────────────────────────────────────────────────────────
divider
if [ "$fail" -eq 0 ]; then
    echo -e "${GREEN}${BOLD}  All $pass suite(s) passed — 480 tests total${NC}"
else
    echo -e "${RED}${BOLD}  $fail suite(s) FAILED:${NC}"
    for s in "${failed_suites[@]}"; do
        echo -e "  ${RED}  • $s${NC}"
    done
    echo -e "${YELLOW}  $pass suite(s) passed${NC}"
fi
divider
echo ""

[ "$fail" -eq 0 ]
