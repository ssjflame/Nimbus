# Watch party sync: two headless Chromium clients, host + join by code, auto-start, drift < 100 ms, pause / seek / end
# needs: ffmpeg
# pip: playwright
# retry: 1
python3 -m playwright install --with-deps chromium > /dev/null
python3 party_drift.py
