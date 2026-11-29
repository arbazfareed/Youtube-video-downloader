"""Local 'failure lab': serves video in many awkward ways so the downloader can be
tested against each one without internet.  Usage: failure_lab_server.py PORT"""
import gzip, http.server, os, re, subprocess, sys, tempfile, time

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8780
ROOT = tempfile.mkdtemp(prefix="lab_")
BASE = f"http://127.0.0.1:{PORT}"

def ff(*args):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], check=True)

def build():
    src = os.path.join(ROOT, "base.mp4")
    ff("-f", "lavfi", "-i", "testsrc=size=320x180:rate=15:duration=6",
       "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
       "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", "-shortest", src)
    for name, extra in (("hls", []), ("hls_fmp4", ["-hls_segment_type", "fmp4"])):
        d = os.path.join(ROOT, name); os.makedirs(d)
        ff("-i", src, "-c", "copy", "-hls_time", "2", "-hls_list_size", "0",
           "-hls_playlist_type", "vod", *extra, os.path.join(d, "index.m3u8"))
    d = os.path.join(ROOT, "hls_aes"); os.makedirs(d)
    open(os.path.join(d, "key.bin"), "wb").write(bytes(range(16)))
    open(os.path.join(d, "key.info"), "w").write("key.bin\n%s\n" % os.path.join(d, "key.bin"))
    ff("-i", src, "-c", "copy", "-hls_time", "2", "-hls_list_size", "0",
       "-hls_key_info_file", os.path.join(d, "key.info"), os.path.join(d, "index.m3u8"))
    d = os.path.join(ROOT, "dash"); os.makedirs(d)
    ff("-i", src, "-c", "copy", "-f", "dash", os.path.join(d, "manifest.mpd"))
    # master playlist pointing at the plain HLS variant
    open(os.path.join(ROOT, "hls", "master.m3u8"), "w").write(
        "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=800000,RESOLUTION=320x180\nindex.m3u8\n")
    # live: no ENDLIST
    live = open(os.path.join(ROOT, "hls", "index.m3u8")).read().replace("#EXT-X-ENDLIST", "").replace("#EXT-X-PLAYLIST-TYPE:VOD", "")
    open(os.path.join(ROOT, "hls", "live.m3u8"), "w").write(live)
    # DRM-looking playlist
    idx = open(os.path.join(ROOT, "hls", "index.m3u8")).read()
    drm = idx.replace("#EXT-X-TARGETDURATION", '#EXT-X-KEY:METHOD=SAMPLE-AES,URI="skd://license",KEYFORMAT="com.apple.streamingkeydelivery"\n#EXT-X-TARGETDURATION', 1)
    open(os.path.join(ROOT, "hls", "drm.m3u8"), "w").write(drm)
build()
DATA = open(os.path.join(ROOT, "base.mp4"), "rb").read()
UA_OK = lambda ua: "python-requests" not in (ua or "") and "Python-urllib" not in (ua or "")

PAGES = {
 "/page_video_tag": '<html><head><title>My clip</title></head><body><video controls src="/files/clip.mp4"></video></body></html>',
 "/page_source_tag": '<html><body><video controls><source src="/files/clip.mp4" type="video/mp4"></video></body></html>',
 "/page_og_video": f'<html><head><meta property="og:video" content="{BASE}/files/clip.mp4"><meta property="og:title" content="OG clip"></head><body>hi</body></html>',
 "/page_hls_in_js": f'<html><body><script>var player={{src:"{BASE}/hls/index.m3u8"}};</script></body></html>',
 "/page_iframe": '<html><body><iframe src="/page_video_tag"></iframe></body></html>',
 "/page_json_ld": f'<html><head><script type="application/ld+json">{{"@type":"VideoObject","name":"LD clip","contentUrl":"{BASE}/files/clip.mp4"}}</script></head></html>',
 "/soft404": "<html><body><h1>Not found</h1></body></html>",
 "/page_no_video": "<html><body><p>Just text.</p></body></html>",
}

class H(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def do_HEAD(self): self.go(True)
    def do_GET(self): self.go(False)

    def send(self, code, body=b"", ctype="application/octet-stream", head=False, extra=()):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in extra: self.send_header(k, v)
        self.end_headers()
        if not head: self.wfile.write(body)

    def video(self, head, ranges=True, ctype="video/mp4", extra=()):
        data, status, s = DATA, 200, 0
        rng = self.headers.get("Range")
        if ranges and rng and (m := re.match(r"bytes=(\d+)-(\d*)", rng)):
            s = int(m.group(1)); e = int(m.group(2)) if m.group(2) else len(data) - 1
            data, status = DATA[s:e + 1], 206
            extra = (*extra, ("Content-Range", f"bytes {s}-{s+len(data)-1}/{len(DATA)}"))
        if ranges: extra = (*extra, ("Accept-Ranges", "bytes"))
        self.send(status, data, ctype, head, extra)

    def go(self, head):
        path, _, query = self.path.partition("?")
        ua, ref = self.headers.get("User-Agent", ""), self.headers.get("Referer", "")
        if path in PAGES:
            return self.send(200, PAGES[path].encode(), "text/html; charset=utf-8", head)
        if path == "/files/clip.mp4" or path == "/direct.mp4":
            return self.video(head)
        if path == "/no_range.mp4":                      # ignores Range, chunked, no length
            if head: return self.send(200, b"", "video/mp4", True)
            self.send_response(200); self.send_header("Content-Type", "video/mp4")
            self.send_header("Transfer-Encoding", "chunked"); self.end_headers()
            for i in range(0, len(DATA), 20000):
                c = DATA[i:i+20000]; self.wfile.write(b"%x\r\n%s\r\n" % (len(c), c))
            self.wfile.write(b"0\r\n\r\n"); return
        if path.startswith("/redir"):
            if path == "/redirloop": return self.send(302, b"", extra=(("Location", "/redirloop"),), head=head)
            n = int(path[6:]) if path[6:].isdigit() else 0
            nxt = f"/redir{n+1}" if n < 3 else "/direct.mp4"
            return self.send(302, b"", extra=(("Location", nxt),), head=head)
        if path == "/download":                          # no extension, name from header
            return self.video(head, extra=(("Content-Disposition", "attachment; filename=\"fallback.mp4\"; filename*=UTF-8''My%20Holiday%20%E2%80%93%20%C3%B1.mp4"),))
        if path == "/octet":                             # no extension, generic type
            return self.video(head, ctype="application/octet-stream")
        if path == "/getvideo.php":
            return self.video(head)
        if path == "/referer_only.mp4":
            return self.video(head) if "127.0.0.1" in ref else self.send(403, b"forbidden", "text/plain", head)
        if path == "/browser_only.mp4":
            return self.video(head) if UA_OK(ua) else self.send(403, b"bot", "text/plain", head)
        if path == "/head_blocked.mp4":
            return self.send(405, b"", "text/plain", True) if head else self.video(False)
        if path == "/expiring.mp4":
            if "exp=0" in query: return self.send(403, b"expired", "text/plain", head)
            return self.video(head)
        if path == "/gzip.mp4":
            return self.send(200, gzip.compress(DATA), "video/mp4", head, (("Content-Encoding", "gzip"),))
        if path == "/truncated.mp4":
            self.send_response(200); self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(len(DATA))); self.end_headers()
            if not head: self.wfile.write(DATA[: len(DATA)//2]); self.close_connection = True
            return
        if path == "/soft404.mp4":
            return self.send(200, b"<html><body>Video removed</body></html>", "text/html", head)
        if path == "/needs_login":
            return self.send(401, b"login", "text/plain", head)
        if path == "/geo":
            return self.send(403, b"This video is not available in your country", "text/plain", head)
        # static trees (HLS / DASH)
        fp = os.path.join(ROOT, path.lstrip("/"))
        if os.path.isfile(fp):
            body = open(fp, "rb").read()
            ctype = {".m3u8": "application/vnd.apple.mpegurl", ".ts": "video/mp2t", ".mpd": "application/dash+xml"}.get(os.path.splitext(fp)[1], "application/octet-stream")
            if path.endswith("/hls_plain_text.m3u8"): ctype = "text/plain"
            return self.send(200, body, ctype, head)
        self.send(404, b"nope", "text/plain", head)

http.server.ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
