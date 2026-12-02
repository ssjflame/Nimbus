# API keys for the owner's (and chosen admins') devices (/api/keys, /api/keys/share): the same requests to both servers
python3 keyshare_diff.py
# and against the recorded Python answers (compat/goldens), the way it runs once Python is gone
NIMBUS_ORACLE=replay python3 keyshare_diff.py
