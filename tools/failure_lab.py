"""Run the real download engine against every failure-lab scenario and print a
pass/fail table with the explained reason.  Usage: failure_lab.py PORT"""
import sys, tempfile, threading, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop_downloader_v14"))
import download_engine
from failure_explainer import explain_failure

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8780
B = f"http://127.0.0.1:{PORT}"
# (label, path, source, expected) expected: "ok" or "fail"
CASES = [
 ("direct mp4 (control)", "/direct.mp4", "auto", "ok"),
 ("server ignores Range, no length", "/no_range.mp4", "auto", "ok"),
 ("3 redirects then file", "/redir0", "direct file", "ok"),
 ("redirect loop (must fail fast)", "/redirloop", "direct file", "fail"),
 ("no extension, filename in header", "/download", "direct file", "ok"),
 ("no extension, generic type", "/octet", "direct file", "ok"),
 ("video behind .php", "/getvideo.php", "auto", "ok"),
 ("needs Referer header", "/referer_only.mp4", "auto", "fail"),
 ("blocks python user-agent", "/browser_only.mp4", "auto", "ok"),
 ("HEAD blocked (405)", "/head_blocked.mp4", "auto", "ok"),
 ("expired signed link (403)", "/expiring.mp4?exp=0", "auto", "fail"),
 ("gzip-encoded video", "/gzip.mp4", "auto", "ok"),
 ("connection cut half way", "/truncated.mp4", "auto", "fail"),
 ("200 OK but HTML (removed)", "/soft404.mp4", "auto", "fail"),
 ("401 login required", "/needs_login", "auto", "fail"),
 ("geo-blocked message", "/geo", "auto", "fail"),
 ("page with <video src>", "/page_video_tag", "auto", "ok"),
 ("page with <source> tag", "/page_source_tag", "auto", "ok"),
 ("page with og:video", "/page_og_video", "auto", "ok"),
 ("page with JSON-LD VideoObject", "/page_json_ld", "auto", "ok"),
 ("page with m3u8 inside JavaScript", "/page_hls_in_js", "auto", "ok"),
 ("page with iframe to video page", "/page_iframe", "auto", "ok"),
 ("page with no video", "/page_no_video", "auto", "fail"),
 ("HLS playlist", "/hls/index.m3u8", "auto", "ok"),
 ("HLS master playlist", "/hls/master.m3u8", "auto", "ok"),
 ("HLS fMP4 segments", "/hls_fmp4/index.m3u8", "auto", "ok"),
 ("HLS AES-128 encrypted", "/hls_aes/index.m3u8", "auto", "ok"),
 ("HLS DRM (SAMPLE-AES)", "/hls/drm.m3u8", "auto", "fail"),
 ("HLS live (no end)", "/hls/live.m3u8", "auto", "live"),
 ("DASH manifest", "/dash/manifest.mpd", "auto", "ok"),
]

def run(path, source):
    out = Path(tempfile.mkdtemp(prefix="lab_out_"))
    res = {}
    def go():
        try:
            res["file"] = download_engine.download_url(
                B + path, out, source, "video", "best", "single video",
                threading.Event(), lambda *a: None,
                retry_policy=download_engine.RetryPolicy(attempts=3, base_delay=0.2, max_delay=0.5))
        except BaseException as e:
            res["err"] = f"{type(e).__name__}: {e}"
    t = threading.Thread(target=go, daemon=True); t.start(); t.join(30)
    if t.is_alive(): return "HANG", "still running after 30s"
    files = [f for f in out.rglob('*') if f.is_file() and not f.name.endswith((".part", ".ytdl"))]
    if "err" in res: return "FAIL", res["err"]
    if not files: return "FAIL", "no file written"
    f = max(files, key=lambda p: p.stat().st_size)
    if f.stat().st_size < 1000: return "FAIL", f"tiny file {f.name} ({f.stat().st_size} B)"
    return "OK", f"{f.name} ({f.stat().st_size} B)"

if __name__ == "__main__":
    only = sys.argv[2:] 
    bad = 0
    for label, path, source, expected in CASES:
        if only and not any(o in label for o in only): continue
        t0 = time.time(); status, detail = run(path, source)
        want = {"ok": "OK", "fail": "FAIL", "live": "HANG"}[expected]
        verdict = "as expected" if status == want else "*** UNEXPECTED ***"
        bad += status != want
        why = ""
        if status != "OK": why = " | explained: " + explain_failure(detail)[0]
        print(f"{status:4} {verdict:18} {label:36} {time.time()-t0:4.1f}s  {detail[:150]}{why}", flush=True)
    print("unexpected:", bad)
