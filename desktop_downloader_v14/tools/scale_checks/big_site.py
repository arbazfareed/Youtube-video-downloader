"""Crawl one big site (default 5,000 pages) and check nothing is lost, duplicated or leaked.   python big_site.py [pages]"""
import sys
import time
from contextlib import ExitStack

import _support as support
import site_scraper

PAGES = int(sys.argv[1]) if len(sys.argv) > 1 else 5000


def main() -> bool:
    base, server = support.local_site(PAGES)
    with ExitStack() as stack:
        for patch in support.allow_local():
            stack.enter_context(patch)
        fetcher = site_scraper.Fetcher()
        started = time.time()
        site = site_scraper.scrape(base, follow="site", max_pages=PAGES, fetcher=fetcher, delay=0, use_sitemap=False)
        seconds = time.time() - started
        fetcher.close()
    urls = [page.final_url for page in site.pages]
    ok = len(site.pages) == PAGES and len(set(urls)) == PAGES and not site.failures
    return support.report(f"big site, {PAGES} pages", ok, pages=len(site.pages), unique=len(set(urls)),
                          failed=len(site.failures), seconds=round(seconds, 1), **support.usage())


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
