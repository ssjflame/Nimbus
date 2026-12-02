# Skip-intro / credits markers: lookups, manual corrections, prefetch - same requests to both servers
python3 markers_diff.py
# and against the recorded Python answers (compat/goldens), the way it runs once Python is gone
NIMBUS_ORACLE=replay python3 markers_diff.py
