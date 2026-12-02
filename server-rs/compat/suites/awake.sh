# Who is connected and the stay-awake rule (/api/presence, /api/awake*): the same requests to both servers
python3 awake_diff.py
# and against the recorded Python answers (compat/goldens), the way it runs once Python is gone
NIMBUS_ORACLE=replay python3 awake_diff.py
