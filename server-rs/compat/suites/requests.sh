# Title requests (titlerequests.py / src/titlerequests.rs) across linked
# servers - pick where a request goes, cancel per server or everywhere, statuses coming back, offline catch-up -
# with A,B = Rust/Rust, Rust/Python and Python/Rust.
# (the single-server test runs in the features suite)
cd linked
fail=0
for k in RR RP PR; do
  echo "---- req_link_test.py with A,B = $k ----"
  if ! NIMBUS_LINK_KINDS="${k}R" NIMBUS_LINK_PORT=8661 python3 req_link_test.py; then
    for n in A B; do echo "---- server $n log ----"; tail -n 60 "env/$n/server.log" 2>/dev/null; done
    fail=1
  fi
done
exit $fail
