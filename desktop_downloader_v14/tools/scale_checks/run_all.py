"""Run every scale check, each in its own process so the memory/handle numbers are not mixed.  Exit code 1 if any fails."""
import subprocess
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
failed = 0
for script in ("big_site.py", "many_sites.py", "stop_and_resume.py"):
    result = subprocess.run([sys.executable, str(here / script), *sys.argv[1:2] * (script != "many_sites.py")], cwd=here)
    failed += result.returncode != 0
print("ALL PASSED" if not failed else f"{failed} CHECK(S) FAILED")
sys.exit(1 if failed else 0)
