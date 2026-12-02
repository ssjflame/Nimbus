# TMDB catalogue (rows, paging, search, seasons, people, ratings): the same requests to both servers
NIMBUS_ORACLE=replay python3 cat_diff.py   # against the recorded Python answers (compat/goldens)
