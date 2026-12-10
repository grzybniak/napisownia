#!/usr/bin/env bash
# U16e: smoke test for /import-export page (ie2_ keys, lang substitution)
set -euo pipefail
cd "$(dirname "$0")/.."

# Start server
.venv/bin/python -m napisownia.api --port 8000 &
PID=$!
sleep 2

# Test 1: PL page (default)
curl -s http://127.0.0.1:8000/import-export | grep -q '{{ ie2_' && echo "FAIL: PL page has unfilled ie2_ keys" || echo "OK: PL page no unfilled ie2_ keys"
curl -s http://127.0.0.1:8000/import-export | grep -q 'lang="pl"' && echo "OK: PL page lang=pl" || echo "FAIL: PL page lang != pl"

# Test 2: EN page
curl -s -H 'Accept-Language: en' http://127.0.0.1:8000/import-export | grep -q '{{ ie2_' && echo "FAIL: EN page has unfilled ie2_ keys" || echo "OK: EN page no unfilled ie2_ keys"
curl -s -H 'Accept-Language: en' http://127.0.0.1:8000/import-export | grep -q 'lang="en"' && echo "OK: EN page lang=en" || echo "FAIL: EN page lang != en"

# Test 3: EN strings present
curl -s -H 'Accept-Language: en' http://127.0.0.1:8000/import-export | grep -q 'Operator panel' && echo "OK: EN back button" || echo "FAIL: EN back button"
curl -s -H 'Accept-Language: en' http://127.0.0.1:8000/import-export | grep -q 'Log in' && echo "OK: EN login button" || echo "FAIL: EN login button"

kill $PID 2>/dev/null || true
