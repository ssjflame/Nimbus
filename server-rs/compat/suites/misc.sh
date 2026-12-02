# Smaller library/admin routes: folders, fanart config, perf, epthumb, config, titles, episodes, tmdb, reveal, upload, autothumb
python3 misc_diff.py
# and against the recorded Python answers (compat/goldens), the way it runs once Python is gone
NIMBUS_ORACLE=replay python3 misc_diff.py
