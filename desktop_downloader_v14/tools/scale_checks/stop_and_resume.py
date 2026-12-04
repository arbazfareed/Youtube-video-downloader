"""Stop a big crawl part-way, then resume it from the checkpoint, and check no page is lost or doubled.
python stop_and_resume.py [pages] [stop_after]"""
import collections
import os
import sys
import tempfile
import time
from contextlib import ExitStack

import _support as support
import site_scraper

PAGES = int(sys.argv[1]) if len(sys.argv) > 1 else 5000
STOP_AFTER = int(sys.argv[2]) if len(sys.argv) > 2 else PAGES // 3


def main() -> bool:
    base, server = support.local_site(PAGES)
    checkpoint = os.path.join(tempfile.mkdtemp(), "job.checkpoint")
    seen = [0]
    with ExitStack() as stack:
        for patch in support.allow_local():
            stack.enter_context(patch)
        first = site_scraper.scrape(base, follow="site", max_pages=PAGES, fetcher=site_scraper.Fetcher(), delay=0,
                                    use_sitemap=False, progress=lambda *a, **k: seen.__setitem__(0, seen[0] + 1),
                                    cancelled=lambda: seen[0] > STOP_AFTER, checkpoint_path=checkpoint)
        saved = os.path.exists(checkpoint)
        started = time.time()
        second = site_scraper.scrape(base, follow="site", max_pages=PAGES, fetcher=site_scraper.Fetcher(), delay=0,
                                     use_sitemap=False, checkpoint_path=checkpoint)
        seconds = time.time() - started
    urls = [page.final_url for page in second.pages]
    rows = collections.Counter(tuple(row) for d in second.datasets for row in d.rows)
    duplicates = sum(count - 1 for count in rows.values() if count > 1)
    ok = (saved and len(first.pages) < PAGES and len(urls) == PAGES and len(set(urls)) == PAGES
          and duplicates == 0 and not os.path.exists(checkpoint))
    return support.report(f"stop at ~{STOP_AFTER} then resume, {PAGES} pages", ok, first_run_pages=len(first.pages),
                          checkpoint_saved=saved, final_pages=len(urls), unique=len(set(urls)),
                          duplicate_rows=duplicates, checkpoint_removed=not os.path.exists(checkpoint),
                          resume_seconds=round(seconds, 1), **support.usage())


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
