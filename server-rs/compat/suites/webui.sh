# The real web app in headless Chromium against both servers: every page, settings, a title window, a request,
# direct and converted playback with quality changes. Fails on page errors, 5xx answers, playback that stops, or
# anything that only goes wrong on one of the two servers.
# needs: ffmpeg
# pip: playwright
# retry: 1
python3 -m playwright install --with-deps chromium > /dev/null
python3 webui_walk.py python rust
