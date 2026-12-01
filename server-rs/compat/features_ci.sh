#!/bin/bash
# Feature tests (parental controls + activity, title requests, avatars) against whichever server NIMBUS_SERVER_BIN
# names (unset = the Python server). Each prints "N passed, M failed"; the script fails if any test failed.
cd "$(dirname "$0")" || exit 1
python3 -c "import PIL" 2>/dev/null || pip install --quiet pillow
rc=0
for t in parental_http.py req_test.py av_test.py prow_test.py backup_test.py libdelete_test.py parental_walk.py; do
  echo "=== $t"
  python3 "$t" > "/tmp/feat_$t.log" 2>&1 || rc=1
  grep -v "^  PASS\|^PASS" "/tmp/feat_$t.log" | tail -n 60
done
exit $rc
