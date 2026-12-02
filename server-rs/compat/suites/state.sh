# Profiles, state, ratings and lists: the same requests to both servers
python3 state_diff.py
NIMBUS_ORACLE=replay python3 state_diff.py   # against the recorded Python answers (compat/goldens)
