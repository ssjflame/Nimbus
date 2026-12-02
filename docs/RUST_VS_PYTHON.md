# Rust vs Python: what the Rust server changes

Measured with `server-rs/bench/compare.py` (workflow **Bench compare (Rust vs Python)**). Both servers run on the **same
GitHub runner, same synthetic library, alternating order each round**; numbers are the median over 5 rounds with the 95th
percentile in brackets. "Python (v0.2.4)" is the last Python-default release; "Python (main)" is today's Python code
(2,000-title rows only). TMDB is a local stand-in with fixed delays, so results don't depend on the internet.

- Linux (4 CPUs, x86-64): run 46814562595 at `bf6d0ae` — server API + browser. Browser rows re-run at `5ea28d1` (run
  46842214376, after the rust-perf4 round); the honest list below uses those where noted.
- macOS 15 (3 CPUs, Apple Silicon): run 46816900140 at `bac1cd3` — browser. The macOS server-API job was still running
  when this was written; re-run the workflow (`only=macos-api`) to add it.
- The owner's Mac, real library: the build loop's read-only shadow run (`tools/shadow_diff.py`).

Re-run any time: Actions → Bench compare → Run workflow (inputs: Python tag, sizes, rounds, `only`).

## In one paragraph

Rust starts about **40× faster** (6 ms vs 230 ms), answers the library **25–60× faster** and stays fast as the library
grows (10,000 titles: 222 ms vs 13 s), searches **2–30× faster**, serves **2–13× more requests a second** with 32
people at once, and sits almost **completely idle** when nobody is using it (2% vs 13% of a core just started; 0.1% vs
39–91% after a busy spell). In the browser, the app opens to its first row **3.5–12× sooner** and starts playing a
file **2–80× sooner** on big libraries; anything ffmpeg does (converting) is about the same, because ffmpeg is the
limit. It also uses less memory at rest (21 vs 59 MB idle; 417 MB vs 1.6 GB after load at 10,000 titles).

## Where Rust is not better (honest list)

| What | Finding | Why / what to do |
|---|---|---|
| ~~Library answer size on the same computer~~ | **Fixed (e4a3a05):** big answers are now gzipped and ETag'd for this computer too | Browser rows at 5ea28d1 (run 46842214376): reload downloads 135 KB vs Python's 2.4 MB at 10,000 titles (17.5× less), 272 KB vs 783 KB at 500. |
| Browser "data downloaded" on the very first open | 1.1–3.3× more on Rust (first visit only; reloads and repeat visits are 3–17× less) | The first visit fetches more pieces in parallel before the first poster (137 vs 87 requests at 500 titles). |
| Very first Home, empty caches | Linux: Rust 242–257 ms vs Python 532–583 ms (Bench server-rs runs 46837264406, 46837546862) | The 1229 ms in the earlier compare run was the bench's polling bug plus a 5-deep listen queue in the TMDB stand-in (now 128; 5ea28d1). macOS reads 599 vs 184 ms but isn't cold for Python: it took 36 s to start on the runner and made 748 TMDB calls first. On macOS the stand-in's per-call time spreads from 117 to 257 ms under ~30 parallel calls, and rows wait for the slowest first-page call before short rows ask for page 2, so the waves stretch (run 46882108434: 32 calls in ~3½ waves, first answer 623 ms). Starting page 2 beside page 1 removes a wave but changes which titles have artwork details cached at answer time, so it breaks byte-for-byte parity with Python; left as is. |
| macOS first library scan | **Fixed (b666ad8):** 2,000 titles 714 ms vs Python 675 ms ("same"; was 1.4 s vs 0.8 s); 150 titles 2.1× faster | The scanner stat()ed every directory entry; it now uses the entry type the directory read returns (d_type), like `os.scandir`. Linux quick bench: 400 titles 4.8× faster. |
| Streaming one whole file over loopback | Linux now same or faster (5.8 vs 5.2 GB/s at 512 MB); macOS 1.7 vs 2.7 GB/s (was 1.1) | Pooled read buffers (22abb65). macOS remains below Python's zero-copy sendfile; irrelevant over a network (0.1–1 GB/s). |
| Memory, peak with 32 viewers at 10,000 titles | was 2.4 GB vs 1.8 GB | Cached answers are now shared, not copied per request (e4a3a05); the re-run (46842214376) will show the new peak. macOS after a 2,000-title library: 310 MB vs Python 317 MB (was 652 MB). |
| CPU under heavy load | 1.4–2× more CPU at 32 viewers | Because it serves 8–13× more requests in that time; per request it's far cheaper. |
| "A fixed evening" wall time | 33.9 s vs 8.4 s | Bench artefact of the same polling bug (Rust used 2× less CPU for it). Re-measure. |
| ~~Browser seek to 0:30, "plays as it is"~~ | **Not a Rust regression:** with the ffmpeg the apps ship, Rust seeks 2.2× faster (320 ms vs Python 697 ms p50; v0.2.5 Rust 414 ms; seek bisect run 46874238000, 500 titles, compare flow, 5 rounds) | The 3× gap came from bench-compare pulling BtbN's moving *master* nightly (Rust 2.7 s vs 1.1 s with that build; with BtbN n8.1.3 every Rust build was 0.3–0.5 s vs Python 0.9 s). bench-compare now uses `tools/ffmpeg.lock`, and the `webui` suite times seeks on both servers and fails if Rust falls behind (6ea9e49). |

## Not about speed

| | Python | Rust |
|---|---|---|
| Needs Python installed | Yes (macOS ships 3.9.6 with LibreSSL, which caused the scrypt and TLS problems) | No — one 26 MB binary (Linux x86-64) |
| Windows/Linux/Android | Needs a bundled Python runtime | Native binary on each (Android arm64 build checked in CI) |
| Mac download | 57.7 MB | 57.7 MB (both still carry both cores in v0.2.5; python-free branch: 56.2 MB) |
| Memory safety | Interpreter | Compiler-checked; no data races in shared caches |
| Security defaults | — | Stricter before accounts exist (refuses library edits from other devices); guest limits, header deadlines and connection caps on every listener (sec-server audit) |
| Behaviour parity | Reference | 183/183 routes written and verified by CI compat suites, red team (10,000 random member requests) passing |
| Start-up reliability | 230 ms + import time; old helper processes could linger after updates | 6 ms; stale-server replacement covers both cores |

## The owner's Mac, real library (read-only shadow run)

| Run | Matching | Total p50, all checks |
|---|---|---|
| 00:02, Rust release build vs installed Python v0.2.2 | 79/88 | Rust 157 ms, Python 187 ms |
| 05:43, Rust main vs the live Rust v0.2.4 app | 85/88 | main 143 ms, live 176 ms (pages 114 / 147 ms) |

Per page on the real library (Rust release vs Python, middle of 5): library 0.3 ms vs 5.2 ms, home rows 8.4 vs 9.0 ms,
available rows 9.2 vs 12.0 ms. Real-library pages are already fast on both; the gap grows with library size and load.

---

## Linux — server API


**Does not depend on the library size** (500-title library)

| What | Python (v0.2.4) | Python (main) | Rust | Rust vs Python (v0.2.4) | Note |
|---|---|---|---|---|---|
| Memory, idle after start | 59 MB | 59 MB | 21 MB | 2.8× less |  |
| CPU while idle (just started, nobody connected) | 13.5% (14.5%) | 13.0% (13.7%) | 2.4% (2.6%) | 5.7× less | 100% = one core |
| Memory with 20,000 sync keys | 146 MB | 151 MB | 119 MB | 1.2× less |  |
| Very first Home, empty caches, TMDB at 100 ms: first answer | 534 ms (541 ms) | 536 ms (541 ms) | 1229 ms (2259 ms) | 2.3× slower | TMDB-bound |
| Save watch progress | 0.87 ms (2.0 ms) | 0.87 ms (4.5 ms) | 0.45 ms (0.55 ms) | 1.9× faster |  |
| Sync: push 4,000 changes | 148 ms (244 ms) | 157 ms (286 ms) | 45 ms (78 ms) | 3.3× faster |  |
| Sync: push 1 change | 205 ms (278 ms) | 215 ms (302 ms) | 70 ms (91 ms) | 2.9× faster | 20k keys stored |
| Sync: pull all 20,000 keys | 332 ms (501 ms) | 329 ms (646 ms) | 188 ms (279 ms) | 1.8× faster |  |
| Sync: nothing-new pull | 17 ms (34 ms) | 22 ms (42 ms) | 12 ms (16 ms) | 1.5× faster |  |
| Play plan, plays as it is (H.264 MP4) | 36 ms (76 ms) | 35 ms (83 ms) | 6.1 ms (12 ms) | 5.8× faster |  |
| Play plan, repackaged (H.264 MKV) | 36 ms (115 ms) | 34 ms (86 ms) | 6.2 ms (22 ms) | 5.8× faster |  |
| Play plan, converted (10-bit HEVC) | 33 ms (89 ms) | 34 ms (86 ms) | 4.9 ms (15 ms) | 6.6× faster |  |
| Convert: start → first piece of video | 564 ms (655 ms) | 614 ms (663 ms) | 537 ms (586 ms) | same | ffmpeg-bound |
| Convert: seek to 0:30 → first piece | 502 ms (588 ms) | 508 ms (1091 ms) | 518 ms (525 ms) | same | ffmpeg-bound |
| Seek in a file (64 KB at a random place) | 0.51 ms (1.1 ms) | 0.49 ms (2.1 ms) | 0.22 ms (0.81 ms) | 2.3× faster |  |
| 24 seeks at once (4 MB each) | 20 ms (32 ms) | 21 ms (39 ms) | 20 ms (33 ms) | same |  |
| Seek throughput, 24 clients | 4552 MB/s (4609 MB/s) | 4552 MB/s (4631 MB/s) | 4530 MB/s (4634 MB/s) | same | loopback |
| Streaming a whole 128 MB file | 10712 MB/s (14190 MB/s) | 11151 MB/s (13947 MB/s) | 5902 MB/s (7388 MB/s) | 1.8× less | loopback; your network is the limit |
| Sign in with a password | 29 ms (34 ms) | 29 ms (34 ms) | 26 ms (40 ms) | 1.1× faster | password hashing, slow on purpose |
| A fixed evening: CPU seconds | 6.71 | 6.58 | 3.24 | 2.1× less | scan, browse, search, watch 128 MB |
| …the same evening: how long it took | 8.4 s | 8.1 s | 33.9 s | 4.0× slower |  |
| …then 20 s idle: CPU seconds | 6.28 | 7.16 | 0.27 | 23.3× less |  |

**500 titles**

| What | Python (v0.2.4) | Rust | Rust vs Python (v0.2.4) | Note |
|---|---|---|---|---|
| Start-up to first answer | 234 ms (263 ms) | 5.5 ms (5.9 ms) | 42.6× faster |  |
| First library scan | 578 ms (608 ms) | 108 ms (112 ms) | 5.3× faster |  |
| Library answer (cached) | 171 ms (356 ms) | 6.8 ms (8.2 ms) | 25.2× faster |  |
| Library answer: size sent to a browser on this computer | 87 KB | 1859 KB | 21.3× more | Python gzips it; Rust only compresses for other devices |
| Library answer after a few idle seconds | 123 ms (145 ms) | 88 ms (108 ms) | 1.4× faster |  |
| New film on disk → visible in the library | 8982 ms (12021 ms) | 88 ms (108 ms) | 101.8× faster | polled every 50 ms; stops counting at 30 s |
| Home rows (cached) | 54 ms (152 ms) | 11 ms (16 ms) | 4.8× faster |  |
| Title details (cached) | 2.6 ms (8.9 ms) | 0.27 ms (2.3 ms) | 9.7× faster |  |
| Search as you type, per keystroke | 1.4 ms (2.5 ms) | 0.84 ms (4.5 ms) | 1.7× faster | new query each key |
| Grid: 10 pages, first time | 22 ms (23 ms) | 15 ms (17 ms) | 1.5× faster |  |
| Grid: 10 pages, again | 6.9 ms (10 ms) | 3.4 ms (3.5 ms) | 2.1× faster |  |
| 1 viewer: time per request | 32 ms (91 ms) | 12 ms (18 ms) | 2.7× faster | library / rows / details / 1 MB of video in turn |
| 8 viewers: time per request | 69 ms (1394 ms) | 35 ms (97 ms) | 2.0× faster |  |
| 32 viewers: time per request | 333 ms (4795 ms) | 162 ms (362 ms) | 2.1× faster |  |
| 32 viewers: requests a second | 23 /s (25 /s) | 183 /s (188 /s) | 7.9× more |  |
| 32 viewers: CPU used | 116.4% (117.2%) | 228.6% (237.1%) | 2.0× more | 100% = one core |
| CPU in the 10 s after the load stops | 4.5% (5.6%) | 0.0% (0.1%) |  | background work (art, tags) still running |
| Memory after the scan | 98 MB | 96 MB | same |  |
| Memory, peak under 32 viewers | 265 MB | 209 MB | 1.3× less |  |
| Memory after the load | 256 MB | 161 MB | 1.6× less |  |

**2,000 titles**

| What | Python (v0.2.4) | Python (main) | Rust | Rust vs Python (v0.2.4) | Note |
|---|---|---|---|---|---|
| Start-up to first answer | 230 ms (247 ms) | 235 ms (247 ms) | 5.7 ms (7.3 ms) | 40.6× faster |  |
| First library scan | 2350 ms (2421 ms) | 2360 ms (2370 ms) | 426 ms (457 ms) | 5.5× faster |  |
| Library answer (cached) | 1563 ms (1982 ms) | 1555 ms (1710 ms) | 32 ms (41 ms) | 48.2× faster |  |
| Library answer: size sent to a browser on this computer | 334 KB | 334 KB | 7493 KB | 22.4× more | Python gzips it; Rust only compresses for other devices |
| Library answer after a few idle seconds | 459 ms (533 ms) | 456 ms (490 ms) | 90 ms (127 ms) | 5.1× faster |  |
| New film on disk → visible in the library | 30000 ms (30000 ms) | 30000 ms (30000 ms) | 420 ms (533 ms) | 71.4× faster | polled every 50 ms; stops counting at 30 s |
| Home rows (cached) | 68 ms (95 ms) | 77 ms (101 ms) | 12 ms (15 ms) | 5.9× faster |  |
| Title details (cached) | 4.1 ms (18 ms) | 4.3 ms (18 ms) | 0.28 ms (2.1 ms) | 14.5× faster |  |
| Search as you type, per keystroke | 2.1 ms (8.0 ms) | 2.3 ms (9.3 ms) | 0.86 ms (1.3 ms) | 2.4× faster | new query each key |
| Grid: 10 pages, first time | 40 ms (60 ms) | 39 ms (60 ms) | 15 ms (16 ms) | 2.7× faster |  |
| Grid: 10 pages, again | 12 ms (17 ms) | 15 ms (19 ms) | 3.5 ms (3.8 ms) | 3.4× faster |  |
| 1 viewer: time per request | 44 ms (541 ms) | 53 ms (561 ms) | 14 ms (92 ms) | 3.2× faster | library / rows / details / 1 MB of video in turn |
| 8 viewers: time per request | 236 ms (5804 ms) | 263 ms (5827 ms) | 86 ms (260 ms) | 2.7× faster |  |
| 32 viewers: time per request | 979 ms (19017 ms) | 1172 ms (18758 ms) | 377 ms (997 ms) | 2.6× faster |  |
| 32 viewers: requests a second | 5 /s (6 /s) | 5 /s (6 /s) | 71 /s (71 /s) | 13.0× more |  |
| 32 viewers: CPU used | 114.2% (114.6%) | 114.4% (115.0%) | 185.9% (187.8%) | 1.6× more | 100% = one core |
| CPU in the 10 s after the load stops | 38.7% (40.9%) | 40.0% (42.5%) | 0.1% (0.2%) | 387.0× less | background work (art, tags) still running |
| Memory after the scan | 128 MB | 120 MB | 140 MB | same |  |
| Memory, peak under 32 viewers | 603 MB | 585 MB | 448 MB | 1.3× less |  |
| Memory after the load | 571 MB | 588 MB | 192 MB | 3.0× less |  |

**10,000 titles**

| What | Python (v0.2.4) | Rust | Rust vs Python (v0.2.4) | Note |
|---|---|---|---|---|
| Start-up to first answer | 234 ms (247 ms) | 5.6 ms (5.7 ms) | 42.1× faster |  |
| First library scan | 29254 ms (31718 ms) | 2173 ms (2185 ms) | 13.5× faster |  |
| Library answer (cached) | 13026 ms (23779 ms) | 222 ms (256 ms) | 58.6× faster |  |
| Library answer: size sent to a browser on this computer | 1648 KB | 37930 KB | 23.0× more | Python gzips it; Rust only compresses for other devices |
| Library answer after a few idle seconds | 2586 ms (3100 ms) | 249 ms (644 ms) | 10.4× faster |  |
| New film on disk → visible in the library | 30000 ms (30000 ms) | 2839 ms (16845 ms) | 10.6× faster | polled every 50 ms; stops counting at 30 s |
| Home rows (cached) | 85 ms (107 ms) | 15 ms (21 ms) | 5.7× faster |  |
| Title details (cached) | 3.7 ms (31 ms) | 0.25 ms (2.2 ms) | 14.8× faster |  |
| Search as you type, per keystroke | 28 ms (39 ms) | 0.88 ms (1.3 ms) | 31.8× faster | new query each key |
| Grid: 10 pages, first time | 148 ms (172 ms) | 17 ms (25 ms) | 8.9× faster |  |
| Grid: 10 pages, again | 78 ms (95 ms) | 3.6 ms (4.0 ms) | 21.8× faster |  |
| 1 viewer: time per request | 74 ms (3162 ms) | 17 ms (508 ms) | 4.5× faster | library / rows / details / 1 MB of video in turn |
| 8 viewers: time per request | 1157 ms (28843 ms) | 300 ms (1626 ms) | 3.9× faster |  |
| 32 viewers: time per request | 2468 ms (79415 ms) | 1227 ms (5743 ms) | 2.0× faster |  |
| 32 viewers: requests a second | 1 /s (1 /s) | 14 /s (14 /s) | 13.0× more |  |
| 32 viewers: CPU used | 112.3% (112.6%) | 153.3% (155.3%) | 1.4× more | 100% = one core |
| CPU in the 10 s after the load stops | 91.2% (92.6%) | 0.1% (0.1%) | 912.0× less | background work (art, tags) still running |
| Memory after the scan | 461 MB | 310 MB | 1.5× less |  |
| Memory, peak under 32 viewers | 1844 MB | 2436 MB | 1.3× more |  |
| Memory after the load | 1572 MB | 417 MB | 3.8× less |  |

Times are the median, with the 95th percentile in brackets, over 5 rounds (order alternated each round).


## Linux — in the browser


**Browser, 500 titles** (TMDB stand-in at 50 ms a call)

| What | Python (v0.2.4) | Rust | Rust vs Python (v0.2.4) | Note |
|---|---|---|---|---|
| First ever open → first row on screen | 2338 ms (2663 ms) | 370 ms (611 ms) | 6.3× faster |  |
| First ever open → first poster | 3576 ms (4119 ms) | 1883 ms (2134 ms) | 1.9× faster |  |
| First ever open: data downloaded | 690 KB | 5012 KB | 7.3× more |  |
| First ever open: requests | 86 | 168 | 2.0× slower |  |
| Open again → first row | 7191 ms (7515 ms) | 360 ms (368 ms) | 20.0× faster |  |
| Open again → first poster | 7983 ms (8400 ms) | 885 ms (975 ms) | 9.0× faster |  |
| Open again: data downloaded | 118 KB | 2221 KB | 18.8× more |  |
| Reload → first row | 2932 ms (3233 ms) | 319 ms (416 ms) | 9.2× faster |  |
| Reload → first poster | 3417 ms (3664 ms) | 710 ms (758 ms) | 4.8× faster |  |
| Reload: data downloaded | 1002 KB | 2286 KB | 2.3× more |  |
| Click a card → title window | 77 ms (86 ms) | 55 ms (65 ms) | 1.4× faster |  |
| Movies link → first card | 66 ms (95 ms) | 51 ms (66 ms) | 1.3× faster |  |
| Play → picture moving, plays as it is | 3465 ms (3772 ms) | 576 ms (625 ms) | 6.0× faster |  |
| Play → picture moving, repackaged | 1390 ms (2135 ms) | 888 ms (1355 ms) | 1.6× faster |  |
| Play → picture moving, converted | 3109 ms (3505 ms) | 2686 ms (3342 ms) | 1.2× faster | ffmpeg-bound |
| Seek to 0:30, plays as it is | 978 ms (5512 ms) | 1465 ms (1874 ms) | 1.5× slower |  |
| Seek to 0:30, repackaged | 1024 ms (1636 ms) | 3118 ms (4558 ms) | 3.0× slower |  |
| Seek to 0:30, converted | 3299 ms (5089 ms) | 2697 ms (3587 ms) | 1.2× faster | ffmpeg-bound |

**Browser, 2,000 titles** (TMDB stand-in at 50 ms a call)

| What | Python (v0.2.4) | Python (main) | Rust | Rust vs Python (v0.2.4) | Note |
|---|---|---|---|---|---|
| First ever open → first row on screen | 3948 ms (4101 ms) | 3857 ms (3868 ms) | 518 ms (567 ms) | 7.6× faster |  |
| First ever open → first poster | 5574 ms (5937 ms) | 5504 ms (5631 ms) | 2033 ms (2270 ms) | 2.7× faster |  |
| First ever open: data downloaded | 2103 KB | 2124 KB | 10643 KB | 5.1× more |  |
| First ever open: requests | 148 | 153 | 161 | same |  |
| Open again → first row | n/a | 380 ms (393 ms) | 448 ms (472 ms) |  |  |
| Open again → first poster | n/a | 537 ms (616 ms) | 885 ms (1053 ms) |  |  |
| Open again: data downloaded | 24 KB | 11 KB | 7925 KB | 331.1× more |  |
| Reload → first row | 5459 ms (5670 ms) | 626 ms (636 ms) | 566 ms (610 ms) | 9.6× faster |  |
| Reload → first poster | 5776 ms (6263 ms) | 804 ms (913 ms) | 998 ms (1062 ms) | 5.8× faster |  |
| Reload: data downloaded | 374 KB | 12 KB | 7922 KB | 21.2× more |  |
| Click a card → title window | 90 ms (107 ms) | 88 ms (126 ms) | 83 ms (137 ms) | same |  |
| Movies link → first card | 70 ms (70 ms) | 73 ms (106 ms) | 50 ms (68 ms) | 1.4× faster |  |
| Play → picture moving, plays as it is | 13851 ms (14459 ms) | 14749 ms (15062 ms) | 673 ms (788 ms) | 20.6× faster |  |
| Play → picture moving, repackaged | 1956 ms (2173 ms) | 2336 ms (2495 ms) | 1030 ms (1340 ms) | 1.9× faster |  |
| Play → picture moving, converted | 2805 ms (3451 ms) | 3208 ms (3920 ms) | 2814 ms (3128 ms) | same | ffmpeg-bound |
| Seek to 0:30, plays as it is | 1205 ms (4558 ms) | 1215 ms (6822 ms) | 879 ms (2683 ms) | 1.4× faster |  |
| Seek to 0:30, repackaged | 1118 ms (1479 ms) | 1371 ms (2164 ms) | 962 ms (3704 ms) | 1.2× faster |  |
| Seek to 0:30, converted | 2965 ms (4108 ms) | 3814 ms (7303 ms) | 3055 ms (3259 ms) | same | ffmpeg-bound |

**Browser, 10,000 titles** (TMDB stand-in at 50 ms a call)

| What | Python (v0.2.4) | Rust | Rust vs Python (v0.2.4) | Note |
|---|---|---|---|---|
| First ever open → first row on screen | n/a | 1089 ms (1418 ms) |  |  |
| First ever open → first poster | n/a | 2657 ms (3067 ms) |  |  |
| First ever open: data downloaded | 462 KB | 39926 KB | 86.4× more |  |
| First ever open: requests | 69 | 161 | 2.3× slower |  |
| Open again → first row | 7510 ms | 637 ms (1320 ms) | 11.8× faster |  |
| Open again → first poster | 9127 ms | 1350 ms (1719 ms) | 6.8× faster |  |
| Open again: data downloaded | 24 KB | 38293 KB | 1599.8× more |  |
| Reload → first row | n/a | 952 ms (1550 ms) |  |  |
| Reload → first poster | n/a | 1371 ms (1999 ms) |  |  |
| Reload: data downloaded | 24 KB | 38293 KB | 1599.8× more |  |
| Click a card → title window | n/a | 196 ms (280 ms) |  |  |
| Movies link → first card | 7923 ms | 79 ms (123 ms) | 100.4× faster |  |
| Play → picture moving, plays as it is | 64676 ms (75711 ms) | 794 ms (863 ms) | 81.4× faster |  |
| Play → picture moving, repackaged | 4450 ms (11125 ms) | 1049 ms (1639 ms) | 4.2× faster |  |
| Play → picture moving, converted | 5954 ms (18205 ms) | 2593 ms (2928 ms) | 2.3× faster | ffmpeg-bound |
| Seek to 0:30, plays as it is | 7556 ms (8193 ms) | 946 ms (4043 ms) | 8.0× faster |  |
| Seek to 0:30, repackaged | 4272 ms (13934 ms) | 757 ms (3949 ms) | 5.6× faster |  |
| Seek to 0:30, converted | 7285 ms (13304 ms) | 2590 ms (3013 ms) | 2.8× faster | ffmpeg-bound |

Times are the median, with the 95th percentile in brackets, over 5 rounds (order alternated each round).


## macOS — in the browser


**Browser, 500 titles** (TMDB stand-in at 50 ms a call)

| What | Python (v0.2.4) | Rust | Rust vs Python (v0.2.4) | Note |
|---|---|---|---|---|
| First ever open → first row on screen | 1733 ms (2431 ms) | 494 ms (671 ms) | 3.5× faster |  |
| First ever open → first poster | 4042 ms (5359 ms) | 1823 ms (1945 ms) | 2.2× faster |  |
| First ever open: data downloaded | 707 KB | 3863 KB | 5.5× more |  |
| First ever open: requests | 106 | 235 | 2.2× slower |  |
| Open again → first row | 3449 ms (3716 ms) | 306 ms (351 ms) | 11.3× faster |  |
| Open again → first poster | 4205 ms (4985 ms) | 786 ms (982 ms) | 5.3× faster |  |
| Open again: data downloaded | 1280 KB | 3429 KB | 2.7× more |  |
| Reload → first row | 1413 ms (2178 ms) | 348 ms (402 ms) | 4.1× faster |  |
| Reload → first poster | 2144 ms (3043 ms) | 513 ms (1450 ms) | 4.2× faster |  |
| Reload: data downloaded | 193 KB | 2286 KB | 11.9× more |  |
| Click a card → title window | 106 ms (197 ms) | 37 ms (97 ms) | 2.8× faster |  |
| Movies link → first card | 102 ms (126 ms) | 33 ms (48 ms) | 3.1× faster |  |
| Play → picture moving, plays as it is | 1659 ms (2726 ms) | 839 ms (1040 ms) | 2.0× faster |  |
| Play → picture moving, repackaged | 1007 ms (1338 ms) | 718 ms (1534 ms) | 1.4× faster |  |
| Play → picture moving, converted | 1871 ms (4325 ms) | 2258 ms (2489 ms) | 1.2× slower | ffmpeg-bound |
| Seek to 0:30, plays as it is | 468 ms (1179 ms) | 395 ms (565 ms) | 1.2× faster |  |
| Seek to 0:30, repackaged | 791 ms (868 ms) | 444 ms (1425 ms) | 1.8× faster |  |
| Seek to 0:30, converted | 3402 ms (10008 ms) | 3089 ms (3345 ms) | 1.1× faster | ffmpeg-bound |

**Browser, 2,000 titles** (TMDB stand-in at 50 ms a call)

| What | Python (v0.2.4) | Python (main) | Rust | Rust vs Python (v0.2.4) | Note |
|---|---|---|---|---|---|
| First ever open → first row on screen | 3059 ms (4652 ms) | 3062 ms (3376 ms) | 358 ms (852 ms) | 8.5× faster |  |
| First ever open → first poster | 5335 ms (8144 ms) | 4969 ms (6503 ms) | 2334 ms (2706 ms) | 2.3× faster |  |
| First ever open: data downloaded | 1020 KB | 1035 KB | 10826 KB | 10.6× more |  |
| First ever open: requests | 187 | 177 | 216 | 1.2× slower |  |
| Open again → first row | 5694 ms (7644 ms) | 452 ms (799 ms) | 299 ms (468 ms) | 19.1× faster |  |
| Open again → first poster | 6781 ms (9386 ms) | 2152 ms (3827 ms) | 719 ms (1232 ms) | 9.4× faster |  |
| Open again: data downloaded | 433 KB | 1149 KB | 7987 KB | 18.5× more |  |
| Reload → first row | 6755 ms (8621 ms) | 956 ms (1851 ms) | 377 ms (498 ms) | 17.9× faster |  |
| Reload → first poster | 8477 ms (10278 ms) | 2887 ms (3511 ms) | 752 ms (1248 ms) | 11.3× faster |  |
| Reload: data downloaded | 434 KB | 95 KB | 7928 KB | 18.3× more |  |
| Click a card → title window | 189 ms (339 ms) | 80 ms (247 ms) | 41 ms (65 ms) | 4.6× faster |  |
| Movies link → first card | 93 ms (118 ms) | 135 ms (352 ms) | 43 ms (64 ms) | 2.1× faster |  |
| Play → picture moving, plays as it is | 4441 ms (9671 ms) | 9083 ms (12471 ms) | 736 ms (1256 ms) | 6.0× faster |  |
| Play → picture moving, repackaged | 1012 ms (5299 ms) | 1130 ms (2371 ms) | 651 ms (1105 ms) | 1.6× faster |  |
| Play → picture moving, converted | 1649 ms (6358 ms) | 1702 ms (4999 ms) | 1401 ms (1986 ms) | 1.2× faster | ffmpeg-bound |
| Seek to 0:30, plays as it is | 572 ms (1758 ms) | 1245 ms (1734 ms) | 548 ms (692 ms) | same |  |
| Seek to 0:30, repackaged | 675 ms (2669 ms) | 699 ms (1722 ms) | 456 ms (550 ms) | 1.5× faster |  |
| Seek to 0:30, converted | 3172 ms (5329 ms) | 2990 ms (6555 ms) | 2914 ms (3203 ms) | same | ffmpeg-bound |

**Browser, 10,000 titles** (TMDB stand-in at 50 ms a call)

| What | Python (v0.2.4) | Rust | Rust vs Python (v0.2.4) | Note |
|---|---|---|---|---|
| First ever open → first row on screen | 7829 ms | 643 ms (1732 ms) | 12.2× faster |  |
| First ever open → first poster | 11894 ms | 2245 ms (3922 ms) | 5.3× faster |  |
| First ever open: data downloaded | 2409 KB | 41143 KB | 17.1× more |  |
| First ever open: requests | 75 | 202 | 2.7× slower |  |
| Open again → first row | n/a | 561 ms (1217 ms) |  |  |
| Open again → first poster | n/a | 1311 ms (2286 ms) |  |  |
| Open again: data downloaded | 24 KB | 38296 KB | 1598.5× more |  |
| Reload → first row | n/a | 709 ms (1315 ms) |  |  |
| Reload → first poster | n/a | 1478 ms (2377 ms) |  |  |
| Reload: data downloaded | 24 KB | 38297 KB | 1598.6× more |  |
| Click a card → title window | n/a | 210 ms (433 ms) |  |  |
| Movies link → first card | 3786 ms | 85 ms (152 ms) | 44.6× faster |  |
| Play → picture moving, plays as it is | 50302 ms (51037 ms) | 1078 ms (2072 ms) | 46.6× faster |  |
| Play → picture moving, repackaged | 4291 ms (51200 ms) | 907 ms (3133 ms) | 4.7× faster |  |
| Play → picture moving, converted | 6224 ms (12540 ms) | 1924 ms (4930 ms) | 3.2× faster | ffmpeg-bound |
| Seek to 0:30, plays as it is | 805 ms (885 ms) | 453 ms (1878 ms) | 1.8× faster |  |
| Seek to 0:30, repackaged | 3862 ms (5573 ms) | 775 ms (1200 ms) | 5.0× faster |  |
| Seek to 0:30, converted | 8739 ms (13577 ms) | 3321 ms (4062 ms) | 2.6× faster | ffmpeg-bound |

Times are the median, with the 95th percentile in brackets, over 5 rounds (order alternated each round).

