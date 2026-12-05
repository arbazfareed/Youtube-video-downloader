"""Real-browser check: a page that is an empty JavaScript shell and loads its products from a data call after it opens.
Needs Edge or Chrome installed.  Run: python tools/real_browser_check.py   (exits 1 if the products are not read)."""
import http.server, threading, sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from unittest import mock
import site_scraper, site_render_proxy, site_export
SHELL = b"""<!doctype html><html><head><title>Practice shop</title><script src="/app.js"></script><script src="/b.js"></script><script src="/c.js"></script></head>
<body><div id="root"></div></body></html>"""
APP = b"""fetch('/api/products').then(r=>r.json()).then(items=>{
 const root=document.getElementById('root');
 root.innerHTML='<h1>Products</h1>'+items.map(i=>`<div class="card"><h3>${i.name}</h3><span class="price">$${i.price}</span><p>${i.desc}</p></div>`).join('');
});"""
API = json.dumps([{"name":f"Item {n}","price":n*3+0.99,"desc":"A practice product number %d with some words."%n} for n in range(1,9)]).encode()
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def do_GET(self):
        p=self.path.partition("?")[0]
        table={"/":(SHELL,"text/html"),"/app.js":(APP,"application/javascript"),"/b.js":(b"","application/javascript"),"/c.js":(b"","application/javascript"),"/api/products":(API,"application/json")}
        if p in table: body,ct=table[p]; code=200
        else: body,ct,code=b"",("text/plain"),404
        self.send_response(code); self.send_header("Content-Type",ct); self.send_header("Content-Length",str(len(body))); self.end_headers(); self.wfile.write(body)
srv=http.server.ThreadingHTTPServer(("127.0.0.1",0),H); threading.Thread(target=srv.serve_forever,daemon=True).start()
base=f"http://127.0.0.1:{srv.server_address[1]}/"
print("browser:", site_scraper.find_browser())
with mock.patch.object(site_scraper,"_validate_public_url",side_effect=lambda u:u), mock.patch.object(site_render_proxy,"is_allowed",lambda a,p:True):
    site=site_scraper.scrape(base,follow="none",delay=0,respect_robots=True)
print("pages",len(site.pages),"datasets",[(d.kind,len(d.rows),d.headers) for d in site.datasets])
for p in site.pages: print("notes:",p.notes, "| text:",p.text[:80])
print(site.datasets[0].rows[:2] if site.datasets else "NO DATA")

ok = bool(site.datasets) and len(site.datasets[0].rows) == 8
print("PASS" if ok else "FAIL", "real browser, JavaScript shop page")
sys.exit(0 if ok else 1)
