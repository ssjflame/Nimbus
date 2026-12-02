# Robustness of the Rust server on a broken world: corrupt / cut-off state files, accounts .bak recovery, no ffmpeg,
# unplugged library folders, a read-only data folder and a really full disk (tmpfs) - it must start, answer, never
# panic, never reopen first-run setup and never empty a saved file. Same script as the Python server's own run.
python3 ../../server/tests/test_robustness.py
