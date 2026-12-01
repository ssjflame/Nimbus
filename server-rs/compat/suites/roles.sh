#!/bin/bash
# Role matrix: every route x every kind of caller (owner, admin, members with each grant, signed-out, this computer).
# Runs against whichever server NIMBUS_SERVER_BIN names (unset = the Python server).
cd "$(dirname "$0")/.." || exit 1
python3 roles_matrix.py 2>&1 | grep -v "^  PASS" | tail -n 150
exit "${PIPESTATUS[0]}"
