# Picture proxy (/img?u=): allowed hosts, sniffed types, cache, ETag/304, upstream errors - the same requests to both servers
python3 img_diff.py
# and against the recorded Python answers (compat/goldens), the way it runs once Python is gone
NIMBUS_ORACLE=replay python3 img_diff.py
