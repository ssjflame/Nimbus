# Closing a title window (click outside, ✕, Escape, Back) leaves the page exactly where it was: scroll position, the
# row's position and focus on the card. Chromium and WebKit (the Mac app's window), both servers.
# pip: playwright
# needs: ffmpeg
python3 -m playwright install --with-deps chromium webkit > /dev/null
python3 scroll_keep_test.py python rust
