# Subtitles: timing fixes and removal (/api/subs/syncstatus, offset, delete), then finding them online (search,
# download, auto, POST /api/subs/config, against the fake OpenSubtitles / SubDL) and auto-sync: same requests to both servers
# needs: ffmpeg
python3 subs_diff.py
python3 subs_online_diff.py
NIMBUS_ORACLE=replay python3 subs_online_diff.py   # against the recorded Python answers (compat/goldens; pinned ffmpeg)
# and against the recorded Python answers (compat/goldens), the way it runs once Python is gone
NIMBUS_ORACLE=replay python3 subs_diff.py
