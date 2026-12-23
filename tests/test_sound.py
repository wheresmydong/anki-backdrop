"""Sound on decks whose automatic audio is off. Anki then makes the page wait for a click before any sound, and lifting
that takes effect a moment AFTER a video started in the same breath: it stayed silent for good. Run like test_nap.py."""
import http.server, io, json, os, re, sys, threading, wave
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = "--disable-gpu --mute-audio"
from PyQt6.QtCore import QEventLoop, QTimer, QUrl
from PyQt6.QtWebEngineCore import QWebEngineSettings
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import QApplication
WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backdrop_video", "web")
CSS, JS = (open(os.path.join(WEB, f), encoding="utf-8").read() for f in ("backdrop.css", "backdrop.js"))
# Remembers every player it builds, and which of them were given something to play.
HOOK = """window.pycmd=()=>{};window._all=[];const _c=document.createElement;document.createElement=function(t,...r){
const e=_c.call(this,t,...r);if(/^(audio|video)$/i.test(t))_all.push(e);return e};"""
PAGE = f"<!doctype html><html class='night-mode'><head><style>{CSS}</style><script>{HOOK}</script><script>{JS}</script></head><body class='card nightMode'><div id=qa>card</div></body></html>"
b = io.BytesIO(); w = wave.open(b, "wb"); w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000); w.writeframes(b"\x10\x20\x30\x10" * 8000 * 15); w.close(); WAV = b.getvalue()


class H(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(*a): pass
    def do_GET(s):
        d = PAGE.encode() if s.path == "/page" else WAV
        m = re.match(r"bytes=(\d+)-(\d*)", s.headers.get("Range") or ""); a = int(m[1]) if m else 0; e = int(m[2]) if m and m[2] else len(d) - 1
        try:
            s.send_response(206 if m else 200); s.send_header("Content-Type", "text/html" if s.path == "/page" else "audio/wav")
            s.send_header("Accept-Ranges", "bytes"); s.send_header("Content-Length", str(e - a + 1))
            if m: s.send_header("Content-Range", f"bytes {a}-{e}/{len(d)}")
            s.end_headers(); s.wfile.write(d[a:e + 1])
        except OSError: pass


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); srv.daemon_threads = True
U = f"http://127.0.0.1:{srv.server_address[1]}"; threading.Thread(target=srv.serve_forever, daemon=True).start()
app = QApplication(sys.argv[:1]); v = QWebEngineView(); v.resize(900, 600); v.show()
def wait(ms): l = QEventLoop(); QTimer.singleShot(ms, l.quit); l.exec()
def js(c):
    o, l = [], QEventLoop(); v.page().runJavaScript(c, lambda r: (o.append(r), l.quit())); QTimer.singleShot(4000, l.quit); l.exec(); return o[0] if o else None
def needs_click(on): v.settings().setAttribute(QWebEngineSettings.WebAttribute.PlaybackRequiresUserGesture, on)
def fresh(rule):
    needs_click(rule); l = QEventLoop(); v.loadFinished.connect(l.quit); v.load(QUrl(U + "/page")); l.exec(); v.loadFinished.disconnect(l.quit); wait(200)
YT, SITE, SONG = "https://www.youtube.com/watch?v=aaaaaaaaaaa", "https://example.com/clip.mp4", "https://open.spotify.com/track/abc"
KINDS = {"YouTube": {"kind": "video", "yt": True, "url": YT, "src": U + "/v.wav", "audio": U + "/a.wav"},
         "file": {"kind": "video", "url": SITE, "src": U + "/v.wav"}, "song": {"kind": "spotify", "url": SONG, "audio": U + "/a.wav"}}
def start(spec, **more):
    s = {"on": True, "plate": True, "picture": True, "panel": False, "strength": 50, "volume": 60, "paused": False, "title": "", "recent": [], "favorites": [],
         "url": spec["url"], "urls": [], "streams": [{"start": 0, "duration": 30, "height": 180, **spec}], "show_mini_bar": True, "player": {"mode": None}, "pane": {"open": False}, **more}
    v.page().runJavaScript("backdrop.start(%s);1" % json.dumps(s))
def heard():  # is anything with sound on moving?
    q = "JSON.stringify(_all.filter(e=>e.getAttribute('src')&&!e.muted&&e.volume>0&&!e.paused).map(e=>e.currentTime))"
    a = json.loads(js(q)); wait(500); z = json.loads(js(q)); return bool(a) and len(a) == len(z) and all(y > x + 0.2 for x, y in zip(a, z))
bad = []
for name, spec in KINDS.items():
    fresh(True); needs_click(False); start(spec); wait(1800)            # Backdrop's own order: lift the rule, start at once
    if not heard(): bad.append(name + ": silent when started as the rule lifts")
    fresh(True); start(spec); wait(700); needs_click(False); wait(1500)   # the rule lifts a little later
    if not heard(): bad.append(name + ": silent when the rule lifts later")
    fresh(True); needs_click(False); start(spec, paused=True); wait(900); js("document.querySelector('#bd-mini [data-act=mini-pause]').click();1"); wait(1200)  # Play, without a real click
    if not heard(): bad.append(name + ": silent when resumed")
    fresh(False); start(spec); wait(200); js("window._first=_all.filter(e=>e.getAttribute('src'))"); wait(1200)
    if not heard() or not js("_first.every(e=>e.getAttribute('src'))"): bad.append(name + ": rebuilt for nothing")
    # Anki itself pauses it, then plays the same video again (picked again in Browse, or another one added next to it).
    start(spec, paused=True); wait(500)
    if heard(): bad.append(name + ": keeps playing when Anki pauses it")
    start(spec); wait(700)
    if not heard(): bad.append(name + ": stays stopped when played again")
    start(spec, held=[spec["url"]]); wait(400)
    if heard(): bad.append(name + ": keeps playing when held")
print("sound ok" if not bad else "FAILED\n  " + "\n  ".join(bad), flush=True)
os._exit(bool(bad))
