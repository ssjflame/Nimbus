# Speed comparison: Rust server vs Python server

`bench.py` starts both servers on the same machine against the same generated library and the TMDB stand-in from
`compat/mock`, sends them the same requests and prints one table (median and 95th percentile).

    cargo build --release          # in server-rs/
    python3 bench/bench.py         # BENCH_QUICK=1 for a short run; ffmpeg on PATH adds the conversion row

In CI: Actions → "Bench server-rs" → Run workflow. The table lands in the job summary; `results.json` is an artifact.
Numbers from a shared CI runner are for comparing the two servers with each other, not for predicting a Mac or a NAS.
