"""Run a 100-site batch where some sites are broken on purpose, and check each one ends up in the right state.
python many_sites.py [sites]"""
import collections
import sys
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path

import _support as support
import site_batch

COUNT = int(sys.argv[1]) if len(sys.argv) > 1 else 100


def main() -> bool:
    bad = max(1, COUNT // 20)
    kinds = ["ok"] * (COUNT - 3 * bad) + ["error"] * bad + ["blocked"] * bad + ["pdf"] * bad
    sites = [support.local_site(30, kind)[0] for kind in kinds]
    kind_of = dict(zip(sites, kinds))
    out = Path(tempfile.mkdtemp())
    with ExitStack() as stack:
        for patch in support.allow_local():
            stack.enter_context(patch)
        started = time.time()
        results = site_batch.run_batch(sites, out, follow="site", max_pages=30, formats=("xlsx", "json", "md"),
                                       workers=8, gap=0, clean=True, history_db=out / "history.sqlite")
        seconds = time.time() - started
    counts = collections.Counter((kind_of[r.url], r.status) for r in results)
    healthy_failed = [r.url for r in results if kind_of[r.url] == "ok" and r.status != "ok"]
    broken_passed = [r.url for r in results if kind_of[r.url] != "ok" and r.status == "ok"]
    ok = len(results) == COUNT and not healthy_failed and not broken_passed
    return support.report(f"{COUNT}-site batch", ok, seconds=round(seconds, 1), healthy_failed=len(healthy_failed),
                          broken_reported_ok=len(broken_passed), outcomes=dict(counts), **support.usage())


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
