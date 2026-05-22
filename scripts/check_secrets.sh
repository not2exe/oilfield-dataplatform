#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    USE_GIT=1
else
    USE_GIT=0
fi

# scan PATTERN in the given glob(s); prints matches, never fails the pipeline itself
scan() {
    local pattern="$1"; shift
    if [ "$USE_GIT" -eq 1 ]; then
        git grep -nIE "$pattern" -- "$@" 2>/dev/null || true
    else
        local globs=()
        for g in "$@"; do globs+=(--include="$g"); done
        grep -rnIE "${globs[@]}" --exclude-dir=.git --exclude-dir=data \
            --exclude-dir=postgres_data --exclude-dir=minio_data --exclude=.env \
            "$pattern" . 2>/dev/null || true
    fi
}

found=0
check() {
    local label="$1" pattern="$2"; shift 2
    local hits
    hits="$(scan "$pattern" "$@")"
    if [ -n "$hits" ]; then
        echo "FAIL: $label"
        echo "$hits"
        found=1
    else
        echo "OK:   $label"
    fi
}

echo "== secret scan =="
check "hardcoded password=" "(password|passwd|pwd)[[:space:]]*=[[:space:]]*['\"][^'\"]+['\"]" '*.py' '*.yml' '*.yaml'
check "hardcoded secret_key=" "secret_key[[:space:]]*=[[:space:]]*['\"][^'\"]+['\"]" '*.py'
check "AWS access key" "AKIA[0-9A-Z]{16}" '*'

if [ "$USE_GIT" -eq 1 ] && git ls-files --error-unmatch .env >/dev/null 2>&1; then
    echo "FAIL: .env is tracked by git"
    found=1
else
    echo "OK:   .env is not tracked"
fi

if [ "$found" -ne 0 ]; then
    echo "Secrets check FAILED."
    exit 1
fi
echo "Secrets check passed."
