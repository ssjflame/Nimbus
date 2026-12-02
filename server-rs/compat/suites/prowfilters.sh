# Prowlarr filters: the title search and the episode / season / series finder share one filter bar in the web app,
# and every result row from the Rust core carries the parsed release tags (resolution, source, HDR, audio, pack…)
# pip: playwright
python3 -m playwright install --with-deps chromium > /dev/null
python3 prow_filters_ui.py
