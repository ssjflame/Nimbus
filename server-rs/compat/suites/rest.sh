# The last routes no other suite compared: media-info, selfcheck, tidy config/search, tmdb + episodes/tmdb without a key, autothumb, reveal, profile pictures
python3 rest_diff.py
# and against the recorded Python answers (compat/goldens), the way it runs once Python is gone
NIMBUS_ORACLE=replay python3 rest_diff.py
