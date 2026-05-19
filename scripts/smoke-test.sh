#!/usr/bin/env bash
# Smoke-test a deployed Mike instance.
#
# Usage:
#   scripts/smoke-test.sh https://app.example.com [https://api.example.com]
#
# If only one URL is given it's treated as the frontend; the backend URL
# is derived from it by replacing the first label with "api" (so
# "https://app.example.com" → "https://api.example.com").
#
# Checks performed:
#   1. Frontend root  → 2xx/3xx, contains "Mike"
#   2. Frontend /login → 200
#   3. Frontend /signup → 200
#   4. Frontend /contracts → 307 (auth redirect) or 200
#   5. Backend /health → {"ok": true}
#   6. Backend /contracts (without auth) → 401 (proves auth middleware mounted)
#
# Exits 0 on success, 1 on any failure. No third-party deps; uses curl only.

set -uo pipefail

if [ "$#" -lt 1 ]; then
    echo "Usage: $0 <frontend-url> [backend-url]" >&2
    exit 2
fi

FRONTEND="${1%/}"
if [ "$#" -ge 2 ]; then
    BACKEND="${2%/}"
else
    # Replace the first hostname label with "api". Works for app.example.com
    # → api.example.com. Falls back to FRONTEND when the URL has no subdomain.
    BACKEND=$(echo "$FRONTEND" | sed -E 's#^(https?://)[^./]+\.#\1api.#')
fi

echo "Frontend: $FRONTEND"
echo "Backend:  $BACKEND"
echo

pass=0
fail=0

check_status() {
    local label="$1"
    local url="$2"
    local expected_lo="$3"
    local expected_hi="$4"
    local extra_grep="${5:-}"

    local body_file
    body_file=$(mktemp)
    local code
    code=$(curl --silent --show-error --location --max-time 20 \
                -o "$body_file" -w "%{http_code}" "$url" || echo "000")
    if [ "$code" -ge "$expected_lo" ] && [ "$code" -le "$expected_hi" ]; then
        if [ -z "$extra_grep" ] || grep -q -- "$extra_grep" "$body_file"; then
            printf "  ✓ %s  (HTTP %s)\n" "$label" "$code"
            pass=$((pass + 1))
            rm -f "$body_file"
            return 0
        fi
        printf "  ✗ %s  body did not contain %q\n" "$label" "$extra_grep"
    else
        printf "  ✗ %s  HTTP %s (expected %s-%s)\n" "$label" "$code" "$expected_lo" "$expected_hi"
        printf "    %s\n" "$(head -c 200 "$body_file" | tr '\n' ' ')"
    fi
    fail=$((fail + 1))
    rm -f "$body_file"
    return 1
}

echo "Frontend checks:"
check_status "GET /"                  "$FRONTEND/"          200 399 "Mike"
check_status "GET /login"             "$FRONTEND/login"     200 200
check_status "GET /signup"            "$FRONTEND/signup"    200 200
check_status "GET /contracts"         "$FRONTEND/contracts" 200 399

echo
echo "Backend checks:"
check_status "GET /health"            "$BACKEND/health"     200 200 '"ok":true'

# /contracts without auth should be 401; we treat 401 as "good" (proves
# auth is wired) and anything else as failure.
echo -n "  · GET /contracts (no auth, expect 401)... "
status=$(curl --silent -o /dev/null -w "%{http_code}" --max-time 10 \
              "$BACKEND/contracts" || echo "000")
if [ "$status" = "401" ]; then
    echo "✓ (HTTP 401)"
    pass=$((pass + 1))
else
    echo "✗ HTTP $status (expected 401)"
    fail=$((fail + 1))
fi

echo
echo "Result: $pass passed, $fail failed"
if [ "$fail" -gt 0 ]; then
    exit 1
fi
