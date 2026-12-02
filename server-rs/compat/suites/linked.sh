# Linked devices (linked.py / src/linked.rs): codes and the SPAKE2 handshake, merged library, /linked/ streaming,
# sharing grants, re-keying, hidden titles, accounts. Three servers on loopback: all Rust, then Rust and Python mixed.
cd linked
run() {   # run <kinds> <test>: on failure print the three server logs
  echo "---- $2 with A,B,C = $1 ----"
  if ! NIMBUS_LINK_KINDS="$1" python3 "$2"; then
    for n in A B C; do echo "---- server $n log ----"; tail -n 60 "env/$n/server.log" 2>/dev/null; done
    return 1
  fi
}
fail=0
for t in link_test.py link_test2.py link_test3.py acct_test.py link_clock_test.py; do run RRR "$t" || fail=1; done
run RPR link_clock_test.py || fail=1; run PRP link_clock_test.py || fail=1
for t in link_test.py link_test3.py; do run RPR "$t" || fail=1; run PRP "$t" || fail=1; done
run PRR acct_test.py || fail=1
run RPP acct_test.py || fail=1
exit $fail
