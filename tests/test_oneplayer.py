"""YouTube's picture and sound files fed into one player (feedOne in backdrop.js): the picture must never go on without
its sound. Run like test_nap.py. Each case runs in its own hidden, muted browser; name cases to run only those."""
import http.server, json, os, re, subprocess, sys, threading, time
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = "--disable-gpu --mute-audio"
CASES = ("plays", "slow_sound", "refused", "seek", "speed", "pause", "replay", "several", "broken", "dropped", "cut_picture", "view360", "hdr_name", "breaks")
if not sys.argv[1:]:
    from concurrent.futures import ThreadPoolExecutor
    def one(c):
        r = subprocess.run([sys.executable, os.path.abspath(__file__), c], capture_output=True, text=True, timeout=120)
        return c + ": " + (r.stdout.strip() or f"crashed ({r.returncode})")
    with ThreadPoolExecutor(3) as pool:  # more at once overloads the Mac and fails falsely
        bad = [x for x in pool.map(one, CASES) if not x.endswith(": ok")]
    print("\n".join(bad) or "one player ok"); sys.stdout.flush(); os._exit(bool(bad))
from PyQt6.QtCore import QEventLoop, QTimer, QUrl
from PyQt6.QtWebEngineCore import QWebEngineSettings
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import QApplication
HERE = os.path.dirname(os.path.abspath(__file__))
read = lambda *p: open(os.path.join(HERE, *p), "rb").read()
CSS, JS = (read("..", "backdrop_video", "web", f).decode() for f in ("backdrop.css", "backdrop.js"))
HOOK = "window._sent=[];window.pycmd=(c)=>{_sent.push(String(c))};"
PAGE = f"<!doctype html><html class='night-mode'><head><style>{CSS}</style><script>{HOOK}</script><script>{JS}</script></head><body class='card'><div id='qa'>x</div></body></html>".encode()
FILES = {"v": read("media", "picture.webm"), "a": read("media", "sound.webm"), "x": b"not a video" * 9000}
FILES["d"] = FILES["v"][:60000] + b"\0" * 40000 + FILES["v"][100000:]  # damaged part-way
FILES["p"] = FILES["v"].replace(b"\x55\xb0", b"\x76\x70", 1)  # as if from a 360-degree video: a "projection" note the engine refuses
delay, refuse, cut, cutv, asked = [0], [False], [0], [0], []
class H(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(*a): pass
    def do_GET(s):
        name = s.path[1:2]; d = PAGE if s.path == "/page" else FILES.get(name, b"")
        m = re.search(r"bytes=(\d+)-(\d*)", s.path); a = int(m[1]) if m else 0; e = min(int(m[2]) if m and m[2] else len(d), len(d) - 1)
        try:
            if name == "a" and a: asked.append(a); time.sleep(delay[0])
            if name == "a" and a and refuse[0]: s.send_response(403); s.send_header("Access-Control-Allow-Origin", "*"); s.send_header("Content-Length", "0"); s.end_headers(); return
            s.send_response(206 if m else 200); s.send_header("Content-Type", "text/html" if s.path == "/page" else "video/webm")
            s.send_header("Access-Control-Allow-Origin", "*"); s.send_header("Content-Length", str(e - a + 1)); s.end_headers()
            if name == "a" and a and cut[0]: cut[0] -= 1; s.wfile.write(d[a:a + 500]); s.wfile.flush(); s.close_connection = True; return
            if name == "v" and a and cutv[0]: cutv[0] -= 1; s.wfile.write(d[a:a + (e - a) // 2]); s.wfile.flush(); s.close_connection = True; return
            s.wfile.write(d[a:e + 1])
        except OSError: pass
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); srv.daemon_threads = True
U = f"http://127.0.0.1:{srv.server_address[1]}"; F = U.replace("127.0.0.1", "localhost")  # the files come from another address, as in Anki
threading.Thread(target=srv.serve_forever, daemon=True).start()
app = QApplication(sys.argv[:1]); v = QWebEngineView(); v.resize(900, 600); v.show()
v.settings().setAttribute(QWebEngineSettings.WebAttribute.PlaybackRequiresUserGesture, False)
def wait(ms): l = QEventLoop(); QTimer.singleShot(ms, l.quit); l.exec()
def js(c):
    o, l = [], QEventLoop(); v.page().runJavaScript(c, lambda r: (o.append(r), l.quit())); QTimer.singleShot(4000, l.quit); l.exec(); return o[0] if o else None
l = QEventLoop(); v.loadFinished.connect(l.quit); v.load(QUrl(U + "/page")); l.exec()
Y = "https://www.youtube.com/watch?v=aaaaaaaaaa"
def start(at=0, n=1, name="v", codec="vp9", **more):
    streams = [{"kind": "video", "yt": True, "one": True, "vcodec": codec, "url": Y + str(i), "src": f"{F}/{name}{i}", "audio": f"{F}/a{i}",
                "start": at, "duration": 60, "height": 72} for i in range(n)]
    js("backdrop.start(%s);1" % json.dumps({"on": True, "plate": True, "picture": True, "panel": False, "strength": 50, "volume": 60, "paused": False,
       "title": "", "recent": [], "url": Y + "0", "urls": [s["url"] for s in streams], "streams": streams, "show_mini_bar": True, "player": "", "muted": [], **more}))
def now(i=0):
    return json.loads(js("(()=>{const m=document.querySelectorAll('#bd-layer video')[%d];return JSON.stringify(m?[m.currentTime,m.webkitAudioDecodedByteCount,m.paused,m.muted,m.playbackRate]:[0,0,true,true,1])})()" % i))
def until(ok, s=10):
    end = time.time() + s
    while time.time() < end:
        if ok(): return True
        wait(100)
    return False
def playing(i=0, ms=1500, least=0.7):  # the clock moves and new sound is decoded
    a = now(i); wait(ms); z = now(i); return z[0] - a[0] > least * ms / 1000 and z[1] > a[1] and not z[3]
sent = lambda what: [c for c in json.loads(js("JSON.stringify(_sent)")) if what in c]
V = "document.querySelector('#bd-layer video')"
def case(c):
    if c == "broken":
        start(name="x"); assert until(lambda: sent("ytsplit")), "a file it can't read must fall back"; return
    if c == "hdr_name":  # YouTube's own name for HDR must be understood (this file isn't HDR: only that it isn't turned down at once)
        start(name="v", codec="vp9.2"); wait(1500); assert js(f"!!{V}.src.startsWith('blob:')"), "HDR turned down"; return
    if c == "breaks":  # one message each time: load again first, the backup only the second time
        start(20, name="d"); assert until(lambda: sent("backdrop:error")), "says so"; wait(1500)
        assert [m.split(":")[2] for m in sent("backdrop:error")] == ["ytdirect"], sent("backdrop:error")
        start(0, on=False); wait(300); start(20, name="d"); assert until(lambda: len(sent("backdrop:error")) > 1), "says so again"; wait(1500)
        assert [m.split(":")[2] for m in sent("backdrop:error")] == ["ytdirect", "ytsplit"], sent("backdrop:error"); return
    if c == "several":
        start(5, n=3); assert until(lambda: all(now(i)[0] > 5.5 for i in range(3))), "three start"
        assert all(playing(i) for i in range(3)), "three play"; return
    if c == "slow_sound": delay[0] = 3
    if c == "refused": refuse[0] = True
    if c == "dropped": cut[0] = 2
    if c == "cut_picture": cutv[0] = 3
    first = 50 if c == "replay" else 20
    start(first, name="p" if c == "view360" else "v")
    if c in ("slow_sound", "refused"):
        wait(2000); a = now(); assert abs(a[0] - 20) < 0.2, f"the picture ran ahead without sound: {a}"
        if c == "refused":
            assert len(sent("ytrenew")) == 1 and not sent("ytdirect"), sent("error"); refuse[0] = False
    assert until(lambda: now()[0] > first + 0.4, 12), f"starts {now()} {sent('error')}"
    assert playing(), f"plays with sound {now()}"
    if c == "cut_picture":
        cutv[0] = 2; assert all(playing(ms=1200) for _ in range(5)), f"goes on {now()} {sent('error')}"
    if c == "seek":
        for to in (55, 3, 40):
            js(f"{V}.currentTime={to};1"); assert until(lambda: to + 0.3 < now()[0] < to + 5), f"jump to {to}: {now()}"; assert playing(), f"plays after the jump to {to}"
    if c == "speed":
        start(20, speeds={Y + "0": 2}); wait(300); assert now()[4] == 2 and playing(least=1.6), f"double speed {now()}"
    if c == "pause":
        start(20, paused=True); wait(400); a = now(); wait(700); assert now()[2] and now()[0] == a[0], "stays paused"
        start(20); assert until(playing, 5) and now()[0] > a[0], "goes on where it was"
    if c == "replay":
        assert until(lambda: sent("backdrop:ended"), 14) or now()[0] < 20, f"reaches its end {now()} {sent('')[-3:]}"
        js(f"{V}.currentTime=0;{V}.play();1"); assert until(lambda: 0.3 < now()[0] < 9), f"plays again {now()}"; assert playing(), "with sound"
    assert not sent("ytsplit") and not sent("ytdirect"), (sent("error"), js(f"{V}.error&&{V}.error.message"))
try: case(sys.argv[1]); print("ok")
except AssertionError as e: print("FAIL", e)
sys.stdout.flush(); os._exit(0)
