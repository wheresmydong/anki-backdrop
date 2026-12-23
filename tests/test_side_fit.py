"""The Side Browser fits pages into its narrow panel (2026-12-22). Real browser engine, local pages, no window.
Run: QT_QPA_PLATFORM=offscreen PYTHONPATH=<Anki's app_packages> python3.13 tests/test_side_fit.py"""
import importlib.util
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import QEventLoop, QPoint, QPointF, Qt, QTimer, QUrl
from PyQt6.QtGui import QWheelEvent
from PyQt6.QtWebEngineCore import QWebEngineProfile
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import QApplication, QWidget

app = QApplication(["t", "--no-sandbox"])
spec = importlib.util.spec_from_file_location("layer", os.path.join(os.path.dirname(__file__), "..", "backdrop_video", "layer.py"))
layer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(layer)

asked = []  # (path, method, asked as a phone)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def page(self):
        phone = "Mobile" in self.headers.get("User-Agent", "")
        path = self.path.split("?")[0]
        if path != "/favicon.ico":
            asked.append((path, self.command, phone))
        if self.command == "POST":
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if path == "/out":  # sends you on to another site
            self.send_response(302); self.send_header("Location", f"http://adapts.localhost:{PORT}/fits"); self.send_header("Content-Length", "0"); self.end_headers(); return
        if path == "/paper.pdf":
            b = b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj 2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj 3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\ntrailer<</Root 1 0 R>>"
            self.send_response(200); self.send_header("Content-Type", "application/pdf"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
        wide = {"/fits": "auto", "/adapts": "auto" if phone else "1000px", "/form": "auto" if phone else "1000px",
                "/stubborn": "1000px", "/nearly": "500px"}.get(path, "auto")
        js = "<script>if(navigator.userAgent.includes('Mobile'))document.write('<style>#a{min-width:0!important}</style>')</script>" if path == "/script" else ""
        if path == "/script":
            wide = "1000px"
        extra = {"/table": "<table style='width:900px'><tr><th><div style='width:850px'>dose</div></th></tr></table>",
                 "/refresh": f"<meta http-equiv=refresh content='1;url=http://adapts.localhost:{PORT}/fits'>",
                 "/hop": "<script>setTimeout(() => location.href = '/out', 1000)</script>",
                 "/empty": "<style>body::after{content:'';position:absolute;left:0;top:0;width:900px;height:9px}</style>",
                 "/settles": "<div id=w style='width:900px;height:20px'></div><script>setTimeout(()=>w.remove(),250)</script>"}.get(path, "")
        b = (f"<!doctype html><title>{path}</title><meta name=viewport content='width=device-width'>{js}"
             f"<body style='margin:0'><div id=a style='min-width:{wide};height:3000px'>{extra}hello</div>").encode()
        self.send_response(200); self.send_header("Content-Type", "text/html"); self.send_header("Content-Length", str(len(b)))
        self.end_headers(); self.wfile.write(b)
    do_GET = do_POST = page


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
PORT = srv.server_port


def wait(ms):
    loop = QEventLoop(); QTimer.singleShot(ms, loop.quit); loop.exec()


def js(v, code):
    out, loop = [], QEventLoop()
    v.page().runJavaScript(code, lambda r: (out.append(r), loop.quit()))
    QTimer.singleShot(4000, loop.quit); loop.exec()
    return out[0] if out else None


def wheel(v, dx, dy):
    w = v.focusProxy() or v
    p = QPointF(w.width() / 2, w.height() / 2)
    for _ in range(5):
        QApplication.sendEvent(w, QWheelEvent(p, w.mapToGlobal(p), QPoint(dx, dy), QPoint(dx, dy), Qt.MouseButton.NoButton,
                                              Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))
    wait(500)


def go(host, path, ms=1200):
    asked.clear(); v.navigate(f"http://{host}:{PORT}{path}"); wait(ms)


win = QWidget(); win.resize(1300, 700); win.show()
prof = QWebEngineProfile(win)
v = layer.new_layer(win, prof, None); v.set_mode("side"); v.setGeometry(870, 0, 430, 700); v.show()
state = lambda: js(v, "[document.documentElement.scrollWidth, innerWidth, Math.round(scrollX), !!document.getElementById('bd-fit-lock')]")

assert layer.site_of("en.wikipedia.org") == "wikipedia.org" and layer.site_of("www.bbc.co.uk") == "bbc.co.uk"
assert layer.site_of("localhost") == "localhost" and layer.site_of("127.0.0.1") == "127.0.0.1" and layer.site_of("") == ""
ua = layer.phone_agent("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) QtWebEngine/6.11.2 Chrome/140.0.0.0 Safari/537.36")
assert ua == "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36", ua

# A page that fits is left alone.
go("fits.localhost", "/fits")
assert asked == [("/fits", "GET", False)] and v.zoomFactor() == 1 and state() == [430, 430, 0, False], (asked, state())
# One with a phone page: loaded once as a computer, then as a phone; from then on as a phone straight away.
go("adapts.localhost", "/adapts", 1800)
assert asked == [("/adapts", "GET", False), ("/adapts", "GET", True)] and state() == [430, 430, 0, False], (asked, state())
v.back(); wait(900)
assert v.url().path() == "/fits", v.url()  # Back leaves the site: loading it twice adds no extra step
v.forward(); wait(900)
go("adapts.localhost", "/adapts")
assert asked == [("/adapts", "GET", True)], asked
# A page that asks from its own script gets the same answer.
layer._phone_sites["adapts.localhost"] = 0
go("adapts.localhost", "/script"); layer._phone_sites["adapts.localhost"] = 1000; v._know_phone_sites()
go("adapts.localhost", "/script")
assert state()[:2] == [430, 430], state()
# No phone page: shrunk to 75% at most and locked, not reloaded again and again; it still scrolls down.
layer._phone_sites.pop("stubborn.localhost", None); v._know_phone_sites()
go("stubborn.localhost", "/stubborn", 2500)
assert [a[2] for a in asked] == [False, True] and layer._phone_sites["stubborn.localhost"] == 0, (asked, layer._phone_sites)
assert v.zoomFactor() == 0.75 and state()[3] is True, (v.zoomFactor(), state())
wheel(v, -120, 0); assert state()[2] == 0, state()
wheel(v, 0, -120); assert js(v, "scrollY") > 100
# Nearly fits: shrunk just enough, no lock.
go("stubborn.localhost", "/nearly", 2300)
assert 0.8 < v.zoomFactor() < 0.9 and state()[3] is False and state()[0] <= state()[1] + 8, (v.zoomFactor(), state())
# Only a table sticks out: it scrolls by itself, the text stays full size, nothing is reloaded.
layer._phone_sites.pop("stubborn.localhost", None)
go("stubborn.localhost", "/table", 2300)
assert asked == [("/table", "GET", False)] and v.zoomFactor() == 1 and state() == [430, 430, 0, False], (asked, v.zoomFactor(), state())
assert js(v, "(() => { const t = document.querySelector('table'); return t.scrollWidth > t.clientWidth; })()")
# Only empty space there (as on ChatGPT): locked, full size, not reloaded.
go("stubborn.localhost", "/empty", 2300); wheel(v, -120, 0)
assert asked == [("/empty", "GET", False)] and v.zoomFactor() == 1 and state()[2:] == [0, True], (asked, v.zoomFactor(), state())
# Too wide only while it's still loading: left alone.
go("stubborn.localhost", "/settles", 2300)
assert asked == [("/settles", "GET", False)] and v.zoomFactor() == 1 and not state()[3], (asked, v.zoomFactor(), state())
layer._phone_sites["stubborn.localhost"] = 0
# A wider panel: full size again and unlocked; narrow again: shrunk again.
go("stubborn.localhost", "/stubborn", 2300)
v.setGeometry(200, 0, 1100, 700); wait(900)
assert v.zoomFactor() == 1 and state() == [1100, 1100, 0, False], (v.zoomFactor(), state())
v.setGeometry(870, 0, 430, 700); wait(900)
assert v.zoomFactor() == 0.75 and state()[3] is True, (v.zoomFactor(), state())
# Something you sent (a form) is never loaded a second time.
layer._phone_sites.pop("stubborn.localhost", None); v._know_phone_sites()
go("stubborn.localhost", "/fits"); asked.clear()
js(v, "(() => { const f = document.createElement('form'); f.method = 'post'; f.action = '/form'; document.body.append(f); f.submit(); })()"); wait(2300)
assert asked == [("/form", "POST", False)] and v.zoomFactor() == 0.75, (asked, v.zoomFactor())
# Browse (same logins, another window) keeps its computer pages and normal size.
other = QWebEngineView(win); other.setPage(__import__("PyQt6.QtWebEngineCore", fromlist=["x"]).QWebEnginePage(prof, other)); other.setGeometry(0, 0, 800, 600); other.show()
layer._phone_sites["stubborn.localhost"] = 1000; asked.clear()
other.setUrl(QUrl(f"http://stubborn.localhost:{PORT}/stubborn")); wait(1000)
assert asked == [("/stubborn", "GET", False)] and other.zoomFactor() == 1 and js(other, "innerWidth") == 800, (asked, other.zoomFactor(), js(other, "innerWidth"))
other.close()

# ---- beside AnkiHub's (or AMBOSS's) own side panel ----
# They put the card in a splitter; the panel must not become a column of it.
from PyQt6.QtWidgets import QSplitter, QVBoxLayout
outer = QWidget(); lay = QVBoxLayout(outer); lay.setContentsMargins(0, 0, 0, 0)
split, inner = QSplitter(), QSplitter()
card, hidden, hidden2 = QWidget(), QWidget(), QWidget()
inner.addWidget(card); inner.addWidget(hidden); split.addWidget(inner); split.addWidget(hidden2); lay.addWidget(split)
hidden.hide(); hidden2.hide(); outer.resize(1300, 700); outer.show(); wait(100)
side = layer.new_layer(layer.home_for(card), prof, None); side.set_mode("side"); side.show()
side.setGeometry(870, 0, 430, 680); wait(200)
assert side.parentWidget() is outer and (split.count(), inner.count()) == (2, 2), (side.parentWidget(), split.count(), inner.count())
assert card.width() == 1300 and side.width() == 430, (card.width(), side.width())
hidden.show(); inner.setSizes([800, 500]); wait(100)
assert layer.corner_in(card, outer).x() == 0 and card.width() < 900
side.close()
# The toolbar's buttons keep their size whatever style Anki or a theme gives buttons, down to a narrow panel.
css = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backdrop_video", "web", "backdrop.css")).read()
bar = "".join(f"<button class='bd-pbtn'>{c}</button>" for c in "<>h") + "<input class=bd-paddr>" + "<button class='bd-pbtn'>o</button><button class='bd-pbtn' id=x>x</button>"
tb = QWebEngineView(); tb.resize(230, 200); tb.show()
tb.setHtml(f"<style>button{{padding:6px 12px;margin:4px;min-width:40px}}input{{margin:4px}}{css}</style><div id=bd-pane style='width:230px;left:0'><div class=bd-pbar>{bar}</div></div>"); wait(700)
r = js(tb, "[document.getElementById('x').getBoundingClientRect().right, document.querySelector('.bd-paddr').getBoundingClientRect().width]")
assert r[0] <= 230 and r[1] > 70, r
tb.close()

# ---- pages that move by themselves, pop-ups, PDFs, opening outside ----
from PyQt6.QtCore import QEvent
from PyQt6.QtGui import QMouseEvent
got = []
v.on_event = lambda kind, data: got.append((kind, data)) if kind in ("blocked", "external") else None
layer._phone_sites["stubborn.localhost"] = 0
A, B_ = f"http://stubborn.localhost:{PORT}", f"http://adapts.localhost:{PORT}"
layer._phone_sites["adapts.localhost"] = 0
idle = lambda: setattr(v, "_acted_at", layer.time.monotonic() - 60)


def click(x, y, mods=Qt.KeyboardModifier.NoModifier):
    w = v.focusProxy() or v
    for k, bs in ((QEvent.Type.MouseButtonPress, Qt.MouseButton.LeftButton), (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton)):
        p = QPointF(x, y)
        QApplication.sendEvent(w, QMouseEvent(k, p, w.mapToGlobal(p), Qt.MouseButton.LeftButton, bs, mods))
    wait(900)


# While you're only reading: a jump to another site is stopped and said; inside the site it's fine.
go("stubborn.localhost", "/fits"); idle(); got.clear()
js(v, f"location.href = '{B_}/fits'; 1"); wait(700)
assert v.url().host() == "stubborn.localhost" and [g[1]["why"] for g in got] == ["moved"], (v.url(), got)
js(v, "location.href = '/nearly'; 1"); wait(700)
assert v.url().path() == "/nearly", v.url()
# The same for a timed refresh, and for a jump that goes through the site's own address first.
for path in ("/refresh", "/hop"):
    go("stubborn.localhost", path, 300); idle(); got.clear(); wait(1700)
    assert v.url().host() == "stubborn.localhost" and [g[1]["why"] for g in got] == ["moved"], (path, v.url(), got)
# Right after your click it may (a sign-in does this).
v._acted_at = layer.time.monotonic(); js(v, f"location.href = '{B_}/fits'; 1"); wait(700)
assert v.url().host() == "adapts.localhost", v.url()
# A pop-up you didn't ask for never replaces the page.
go("stubborn.localhost", "/fits"); idle(); got.clear()
js(v, f"window.open('{B_}/fits'); 1"); wait(700)
assert v.url().host() == "stubborn.localhost" and all(g[1]["why"] == "popup" for g in got), (v.url(), got)
# A link for a new tab, clicked by you, opens here; with Cmd/Ctrl it opens in your browser and the page stays.
LINK = f"document.body.innerHTML = \"<a id=l target=_blank href='{B_}/fits' style='position:fixed;left:0;top:0;width:200px;height:100px'>x</a>\"; 1"
js(v, LINK); got.clear(); idle()
click(50, 50, Qt.KeyboardModifier.MetaModifier if sys.platform == "darwin" else Qt.KeyboardModifier.ControlModifier)
assert v.url().host() == "stubborn.localhost" and got == [("external", f"{B_}/fits")], (v.url(), got)
got.clear(); idle(); click(50, 50)
assert v.url().host() == "adapts.localhost" and not got and v.acted(), (v.url(), got)  # a real click counts as yours
# Reached by a click, then Back and Forward: the page still sees the phone's name (the engine forgets it then), and the
# site isn't written off as having no phone page.
layer._phone_sites["adapts.localhost"] = 1000; layer._named_sites.discard("adapts.localhost")
go("stubborn.localhost", "/fits"); js(v, LINK.replace("/fits", "/script").replace("target=_blank", "")); click(50, 50); wait(2600)
fits = lambda: (v.url().path(), v.zoomFactor(), state()[:3], layer._phone_sites["adapts.localhost"])
good = ("/script", 1.0, [430, 430, 0], 1000)
assert fits() == good and "adapts.localhost" in layer._named_sites, fits()
v.history(-1); wait(1500); assert v.url().path() == "/fits", v.url()
asked.clear(); v.history(1); wait(2600)
assert fits() == good and len(asked) <= 2, (fits(), asked)
layer._phone_sites["adapts.localhost"] = 0
# Ad pages and links that open other apps are stopped even after a click.
layer.blocked_host = lambda h: h == "adapts.localhost"
go("stubborn.localhost", "/fits"); got.clear()
js(v, f"location.href = '{B_}/fits'; 1"); wait(500); js(v, "location.href = 'zoommtg://join'; 1"); wait(500)
assert v.url().host() == "stubborn.localhost" and got[0][1]["why"] == "ad" and all(g[0] == "blocked" for g in got), got
layer.blocked_host = lambda h: False
# A page can't trap you in message boxes while you're reading (this would hang the test).
idle(); assert js(v, "alert('call this number'); confirm('sure?')") is False
# A PDF shows here instead of doing nothing.
saved = []
prof.downloadRequested.connect(lambda d: (saved.append(d.url()), d.cancel()))
v.navigate(f"{A}/paper.pdf"); wait(2500)
assert not saved and v.url().path() == "/paper.pdf", saved
# The menu on the page offers your own browser.
v.navigate(f"{A}/fits"); wait(900)
got.clear(); m = v.side_menu(); m.actions()[0].trigger()
assert m.actions()[0].text() == "Open this page in your browser" and got == [("external", f"{A}/fits")], got
c = layer.computer_link
assert c("https://en.m.wikipedia.org/wiki/Heart") == "https://en.wikipedia.org/wiki/Heart" and c("https://m.example.org/a") == "https://m.example.org/a"
# Behind the card (not the Side Browser): never a phone page, never shrunk.
v.set_mode("behind"); go("stubborn.localhost", "/adapts", 1500)
assert asked == [("/adapts", "GET", False)], asked
v.close_layer(); wait(200)
print("side fit ok"); sys.stdout.flush(); os._exit(0)
