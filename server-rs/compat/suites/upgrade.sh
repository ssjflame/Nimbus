# Upgrade path onto the Rust server: data written by every earlier release (v0.1.4 on, run from git archive with
# Python) must keep its owner, profiles, progress, ratings and lists, and first-run setup must stay closed.
git -C ../.. fetch --quiet --tags --unshallow 2>/dev/null || git -C ../.. fetch --quiet --tags || true
python3 ../../server/tests/test_upgrade.py
