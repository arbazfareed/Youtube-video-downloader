# Scale check results

Measured on a cloud Linux sandbox (shared CPU, Python 3.12) against local test websites, on the code in this change.
Local sites answer instantly, so these numbers show the app's own cost and leaks, not real-internet speed.

| Check | Result | Time | Peak memory | Threads / open files afterwards |
|---|---|---|---|---|
| One site, 5,000 pages | 5,000 pages, 5,000 unique, 0 failed | 26.8 s | 73 MB | 2 / 5 |
| Stop at ~1,666 pages, then resume (5,000-page site) | 5,000 pages, 5,000 unique, 0 duplicate rows, checkpoint saved then removed | resume 17.8 s | 88 MB | 2 / 5 |
| 100-site batch (85 healthy, 5 server errors, 5 blocked by robots.txt, 5 not web pages) | all 85 healthy sites ok; 5 failed, 5 skipped, 5 failed, as expected; none wrongly "ok" | 309 s* | 69 MB | 101 / 104* |

\* The batch ran while the full test suite was running on the same machine, so the time is pessimistic. The 101 threads and 104 open files are the 100 local test servers the script itself started, not the scraper (the single-site checks end with 2 threads and 5 files).

## Failure behaviour (tests/test_failure_modes.py, 14 tests)

Verified: HTTP 429 waits the Retry-After time then succeeds; Retry-After is capped at 30 s and accepts dates; a 503 that never recovers stops after 3 attempts; a one-off 500 is retried; 404 is not retried; a connection closed without an answer, a refused connection and a connection dropped part-way through a page each end in a clear error without hanging; invalid gzip gives an error; a redirect loop stops; an unresolvable host gives a network error, not a "blocked" message.

## Bugs found and fixed by this work

1. A server that sends a page very slowly (a few bytes at a time) could keep one page download running for hours, because the time check only ran after each 64 KB block. Now the check runs on every packet and a page is skipped after 120 seconds.
2. robots.txt was read completely before its size was limited, and with no time limit. It is now read only up to the size limit (512 KiB) and a site that cannot deliver it within 20 seconds is treated as "do not crawl".
3. Downloaded images/files had no total-time limit; each now stops after 300 seconds.

## Not verified

Real websites, real internet speeds, JavaScript mode under load, and the Windows build under these scale checks (the scripts use Linux-only memory/handle counters).
