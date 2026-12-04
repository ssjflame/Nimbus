# Endless "View more": rows page past their own TMDB pages (Rust core only) and the web grid keeps loading
# pip: playwright
python3 -m playwright install --with-deps chromium > /dev/null
python3 endless_test.py
