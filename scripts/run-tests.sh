#!/usr/bin/env bash
# run-tests.sh — full local check: tests + lint + security scans
# Mirrors what CI runs. No local installs needed — everything runs in Docker.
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

# ── Tests ─────────────────────────────────────────────────────────────────────

run_suite "Backend — pytest (329 tests)" \
    docker compose run --rm backend pytest -v --tb=short

run_suite "Language Optimizer — pytest (151 tests)" \
    docker compose \
        -f docker-compose.yml \
        -f docker-compose.test.yml \
        run --rm language-optimizer

# ── Ruff — lint ───────────────────────────────────────────────────────────────

run_suite "Backend — ruff" \
    docker run --rm -v "${REPO_ROOT}:/workspace" python:3.12-slim \
        sh -c "pip install ruff -q && ruff check /workspace/backend/ --config /workspace/ruff.toml"

run_suite "Language Optimizer — ruff" \
    docker run --rm -v "${REPO_ROOT}:/workspace" python:3.12-slim \
        sh -c "pip install ruff -q && ruff check /workspace/services/language-optimizer/ --config /workspace/ruff.toml"

# ── Bandit — Python security scan ─────────────────────────────────────────────

run_suite "Backend — bandit" \
    docker run --rm -v "${REPO_ROOT}:/workspace" python:3.12-slim \
        sh -c "pip install bandit -q && bandit -r /workspace/backend/ -lll --exclude /workspace/backend/tests -q"

run_suite "Language Optimizer — bandit" \
    docker run --rm -v "${REPO_ROOT}:/workspace" python:3.12-slim \
        sh -c "pip install bandit -q && bandit -r /workspace/services/language-optimizer/analyzer /workspace/services/language-optimizer/api -lll -q"

# ── pip-audit — dependency CVE scan ───────────────────────────────────────────
# Runs inside the built service images (Python 3.12) so the right wheel
# versions are used — avoids build failures on the host's Python version.

run_suite "Backend — pip-audit" \
    docker compose run --rm --entrypoint "" backend \
        sh -c "pip install pip-audit -q && pip-audit -r /app/requirements.txt"

run_suite "Language Optimizer — pip-audit" \
    docker compose run --rm --entrypoint "" language-optimizer \
        sh -c "pip install pip-audit -q && pip-audit -r /app/requirements.txt"

# ── Summary ───────────────────────────────────────────────────────────────────
divider
if [ "$fail" -eq 0 ]; then
    echo -e "${GREEN}${BOLD}  All $pass checks passed — 480 tests + lint + security scans${NC}"
else
    echo -e "${RED}${BOLD}  $fail check(s) FAILED:${NC}"
    for s in "${failed_suites[@]}"; do
        echo -e "  ${RED}  • $s${NC}"
    done
    echo -e "${YELLOW}  $pass check(s) passed${NC}"
fi
divider
echo ""

[ "$fail" -eq 0 ]
