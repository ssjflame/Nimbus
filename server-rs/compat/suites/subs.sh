# Subtitles: timing fixes and removal (/api/subs/syncstatus, offset, delete), then finding them online (search,
# download, auto, POST /api/subs/config, against the fake OpenSubtitles / SubDL) and auto-sync: same requests to both servers
# needs: ffmpeg
python3 subs_diff.py
python3 subs_online_diff.py
