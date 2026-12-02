# Library scan: the Rust server against the Python server on the same folders
python3 lib_fixture.py golden
git diff --exit-code -- lib_golden.json lib_manifest.json
python3 lib_diff.py
NIMBUS_ORACLE=replay python3 lib_diff.py   # against the recorded Python answers (compat/goldens)
