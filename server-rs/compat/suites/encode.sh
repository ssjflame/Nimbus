# Shrink-files queue (/api/encode/*): track rules, defaults, estimates, a lossless tidy job and a 720p x265 job on both servers
# needs: ffmpeg
python3 encode_diff.py
NIMBUS_ORACLE=replay python3 encode_diff.py   # against the recorded Python answers (compat/goldens; pinned ffmpeg)
