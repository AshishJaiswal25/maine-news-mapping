#!/bin/sh
# Check every count the Network tab shows against the database: computes the
# ground truth, then runs the interface's counting code on the API's payload.
# Needs the API running on :8765; set MNEM_AUDIT_API to audit the live site.
set -eu
cd "$(dirname "$0")/.."
truth=$(mktemp)
.venv/bin/python scripts/audit_network_counts.py "$truth"
cd frontend
AUDIT_TRUTH="$truth" npx vitest run src/network/audit.realdata.test.ts --testTimeout=120000
rm -f "$truth"
