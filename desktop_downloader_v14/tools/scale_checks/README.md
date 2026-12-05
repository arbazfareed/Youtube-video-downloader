# Scale checks

Repeatable checks that run the real scraper against local test websites. Nothing here touches the internet.

    python tools/scale_checks/run_all.py          # all three, about a minute
    python tools/scale_checks/big_site.py 5000    # one site with 5,000 pages
    python tools/scale_checks/many_sites.py 100   # a 100-site batch (5 broken, 5 blocked by robots, 5 not web pages)
    python tools/scale_checks/stop_and_resume.py 5000 1600

Each prints one PASS/FAIL line with time, peak memory, threads and open files, and exits with 1 on failure.
They are not part of the normal test run because they take longer than a unit test.
See RESULTS.md for the numbers measured when these were written.

## Real browser check

`python tools/real_browser_check.py` opens a local page that is an empty JavaScript shell and loads its products after it opens, through the real Edge/Chrome, and checks all 8 products are read. Passed on Linux with Chrome (not run on Windows).
