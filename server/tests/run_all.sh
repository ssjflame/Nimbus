#!/bin/bash
# Server tests that must pass on the interpreter the Mac app really uses (/usr/bin/python3: 3.9 on LibreSSL).
#   ./run_all.sh            run with $QA_PY (default: python3)
#   ./run_all.sh --shim     same, pretending to be a LibreSSL build (no scrypt, no minimum_version)
cd "$(dirname "$0")" || exit 1
PY="${QA_PY:-python3}"; export QA_PY="$PY"
if [ "$1" = "--shim" ]; then export PYTHONPATH="$PWD/libressl_shim${PYTHONPATH:+:$PYTHONPATH}"; fi
"$PY" -c "import ssl,sys,hashlib;print(sys.version.split()[0], '|', ssl.OPENSSL_VERSION, '| scrypt:', hasattr(hashlib,'scrypt'))"
fail=0
run() { echo "=== $*"; "$@" > "/tmp/nimbus-test-$$.log" 2>&1; rc=$?; tail -n 3 "/tmp/nimbus-test-$$.log"
        if [ $rc -ne 0 ] || grep -qE "^ *FAIL|[1-9][0-9]* failed" "/tmp/nimbus-test-$$.log"; then fail=1; echo "!!! FAILED: $*"; grep -nE "FAIL|Traceback|Error" "/tmp/nimbus-test-$$.log" | head -40; fi; }
run "$PY" test_sync_unit.py
run "$PY" test_parental_decide.py
run "$PY" test_portmap_totp.py
run "$PY" test_vpn_unit.py
run "$PY" test_remote.py
run "$PY" test_remote2_http.py
run "$PY" ../../server-rs/compat/ts_guard_test.py   # Tailscale is only looked at: never started, never a browser
run "$PY" test_p2p_gateway.py
run "$PY" test_libdelete.py
run "$PY" test_write_json_race.py
run "$PY" test_intros_unit.py
run "$PY" test_catalog_tv.py
run "$PY" test_awkward_names.py   # Plex/Jellyfin names, release names, double episodes, Windows-1252 subs, odd thumbnails
run "$PY" test_keyshare.py        # who may copy the server's API keys (owner / chosen admins), what the answer holds
run "$PY" test_csp.py   # the web app needs no inline script, so its Content-Security-Policy holds
run "$PY" test_redteam.py   # hostile member: IDOR, escalation, traversal, floods, 10,000 random requests
run "$PY" test_robustness.py   # corrupt / truncated state, no ffmpeg, unplugged drives, read-only data: starts, answers, never reopens setup
run "$PY" test_upgrade.py   # data from every release since v0.1.4 (git archive) still works here; needs the tags
C=../../server-rs/compat
if [ -d "$C" ]; then   # HTTP suites shared with the Rust port; without NIMBUS_SERVER_BIN they drive this Python server
  for t in acct_tests.py sync_http.py sec_tests.py sec_audit_test.py req_test.py parental_http.py av_test.py ${WITH_FFMPEG:+stream_test.py}; do
    [ -f "$C/$t" ] || continue
    if [ "$t" = av_test.py ] && ! "$PY" -c "import PIL" 2>/dev/null; then echo "=== skip av_test.py (no Pillow)"; continue; fi
    cd "$C" && run "$PY" "$t"; cd - > /dev/null
  done
fi
rm -f "/tmp/nimbus-test-$$.log"; exit $fail
