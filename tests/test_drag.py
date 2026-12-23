"""The edge tabs and the little player, dragged with real mouse events in Anki's own browser engine (no window needed).
QT_QPA_PLATFORM=offscreen PYTHONPATH=<Anki's app_packages> python tests/test_drag.py"""
import json
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.environ.get("QT_QPA_PLATFORM") == "offscreen":  # no window, no graphics chip: with it the engine loses its drawing context and can crash
    os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu --mute-audio")
from PyQt6.QtCore import QEvent, QEventLoop, QPointF, Qt, QTimer
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import QApplication

app = QApplication(sys.argv[:1])
web = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backdrop_video", "web")
CSS, JS = (open(os.path.join(web, f), encoding="utf-8").read() for f in ("backdrop.css", "backdrop.js"))
W, H = 1200, 800
v = QWebEngineView(); v.resize(W, H); v.show()


def wait(ms):
    loop = QEventLoop(); QTimer.singleShot(ms, loop.quit); loop.exec()


def js(code):
    out, loop = [], QEventLoop()
    v.page().runJavaScript(code, lambda r: (out.append(r), loop.quit()))
    QTimer.singleShot(4000, loop.quit); loop.exec()
    return out[0] if out else "no answer"


def mouse(kind, x, y):
    w = v.focusProxy() or v
    p, none, left = QPointF(x, y), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton
    QApplication.sendEvent(w, QMouseEvent(kind, p, w.mapToGlobal(p), none if kind == QEvent.Type.MouseMove else left,
                                          none if kind == QEvent.Type.MouseButtonRelease else left, Qt.KeyboardModifier.NoModifier))


def drag(x0, y0, *stops, hold=140, peek=None):
    """Press, go through the stops, wait a moment, let go. peek: read this while still held."""
    mouse(QEvent.Type.MouseButtonPress, x0, y0); wait(20)
    x, y = x0, y0
    for tx, ty in stops:
        for i in range(1, 9):
            mouse(QEvent.Type.MouseMove, x + (tx - x) * i / 8, y + (ty - y) * i / 8); wait(12)
        x, y = tx, ty
    wait(hold)
    seen = js(peek) if peek else None
    mouse(QEvent.Type.MouseButtonRelease, x, y); wait(1300)
    return seen


START = """backdrop.start(Object.assign({plate:true, lite:false, picture:true, panel:false, auto_scale:false, card_scale:100,
  strength:50, plate_opacity:70, true_transparency:false, volume:50, quality:"auto", paused:false, title:"", recent:[], favorites:[],
  on:true, side_by_side:false, show_mini_bar:true, mini_position:"right", mini_tucked:false, side_width:40, side_position:"right",
  url:"https://example.com/v.webm", urls:[], streams:[{url:"https://example.com/v.webm", kind:"video", src:"", start:50, duration:240}],
  player:{mode:null, available:true}, pane:{open:false, alive:false, url:"", title:"", home:"https://x.org/", top_inset:0, shortcut:""}}, %s)); 1"""


def start(**more):
    js(START % json.dumps({"show_mini_bar": False}))  # so the player starts awake, wherever the last check left it
    js(START % json.dumps(more)); wait(250)


def load():
    loop = QEventLoop(); v.loadFinished.connect(loop.quit)
    v.setHtml(f"<!doctype html><html class='night-mode'><head><style>button{{padding:6px 12px;margin:4px}}{CSS}</style>"
              f"<script>window._g=[];window.pycmd=m=>_g.push(m);</script><script>{JS}</script></head>"
              "<body class='card nightMode'><div id=qa>card</div></body></html>")
    loop.exec(); wait(100)


SENT = "JSON.stringify(_g.splice(0).filter(m=>m.startsWith('backdrop:set:')||m.includes('pane_toggle')).map(m=>JSON.parse(m.slice(m.indexOf('{')))))"
sent = lambda: json.loads(js(SENT))
TABS = "(()=>{const r=[...document.querySelectorAll('.bd-dock .bd-tab')].map(e=>{const b=e.getBoundingClientRect();return [b.left+b.width/2,b.top+b.height/2,b.height]});return JSON.stringify(r)})()"
tabs = lambda: json.loads(js(TABS))
SHAPE = "document.querySelector('.bd-goo path:not(.bd-goo-edge)').getAttribute('d')"
MINI = "(()=>{const b=document.getElementById('bd-mini').getBoundingClientRect();return JSON.stringify([b.left,b.top,b.right,b.bottom])})()"
mini = lambda: json.loads(js(MINI))

load(); start(); sent()

# ---- the edge tabs ----
(ax, ay, h), (bx, by, _) = tabs()
assert abs((ay + by) / 2 - H / 2) < 1 and abs(by - ay - h) < 1 and ax > W - 40, tabs()   # together, in the middle, as before
mouse(QEvent.Type.MouseButtonPress, bx, by); wait(40); mouse(QEvent.Type.MouseButtonRelease, bx, by); wait(400)
assert sent() == [{"act": "pane_toggle"}], "a click still opens the Side Browser"

# Down with the top tab: it pushes the other along, and they stay together. No click happens.
drag(ax, ay, (ax, ay + 150)); s = sent(); (_, a1, _), (_, b1, _) = tabs()
assert abs(a1 - ay - 150) < 1.5 and abs(b1 - a1 - h) < 1 and len(s) == 1 and s[0]["tabs"][2] == 1, (tabs(), s)

# A small pull stretches the join; let go and it springs back together.
seen = drag(bx, b1, (bx, b1 + 30), peek=SHAPE); s = sent(); (_, a2, _), (_, b2, _) = tabs()
assert seen.count("C") == 2 and seen.count("M") == 1 and abs(b2 - a2 - h) < 1 and s[0]["tabs"][2] == 1, (seen, tabs(), s)

# A longer pull snaps it: two separate tabs, and the one left behind stays where it was.
seen = drag(bx, b2, (bx, b2 + 130), peek=SHAPE); s = sent(); (_, a3, _), (_, b3, _) = tabs()
assert seen.count("M") == 2 and abs(a3 - a2) < 1.5 and abs(b3 - b2 - 130) < 1.5 and s[0]["tabs"][2] == 0, (seen, tabs(), s)
# The empty space between them doesn't catch clicks.
assert js(f"!document.elementFromPoint({W} - 12, {(a3 + b3) / 2}).closest('#bd-panel')") is True
assert js(f"!document.elementFromPoint({W} - 12, {H / 2 - 20}).closest('#bd-panel')") is True

# The place is remembered on the next card, and fits a smaller window.
start(tabs=s[0]["tabs"]); (_, a4, _), (_, b4, _) = tabs()
assert abs(a4 - a3) < 1 and abs(b4 - b3) < 1, tabs()
v.resize(W, 420); wait(400); (_, a5, _), (_, b5, _) = tabs()
assert a5 >= h / 2 and b5 <= 420 - h / 2 and b5 - a5 >= h, tabs()
v.resize(W, H); wait(400); (_, a6, _), (_, b6, _) = tabs()
assert abs(a6 - a3) < 1 and abs(b6 - b3) < 1, tabs()

# Pushed together again they stick, and neither leaves the window however far you go.
drag(ax, a6, (ax, H + 300)); s = sent(); (_, a7, _), (_, b7, _) = tabs()
assert s[0]["tabs"][2] == 1 and abs(b7 - a7 - h) < 1 and b7 + h / 2 <= H, (tabs(), s)
assert js("!document.querySelector('.bd-dragging')") is True
# Odd saved values fall back to the middle.
start(tabs="x"); (_, a8, _), (_, b8, _) = tabs()
assert abs((a8 + b8) / 2 - H / 2) < 1, tabs()

# ---- the little player ----
start(); sent()
grab = lambda: (mini()[0] + 30, mini()[1] + 12)
L, T, R, B = mini()
assert W - R < 20 and H - B < 20, mini()
for (x, y), name in (((200, 700), "left"), ((220, 120), "top-left"), ((950, 100), "top-right"), ((900, 700), "right")):
    drag(*grab(), (x, y)); s = sent(); l, t, r, b = mini()
    assert s == [{"mini_position": name, "mini_tucked": False}], (name, s)
    assert (l < 20 if name.endswith("left") else W - r < 20) and (t < 20 if name.startswith("top") else H - b < 20), (name, mini())
    assert js("document.getElementById('bd-mini').style.transform") == "", "nothing left running or shifted"

# Just past the middle and let go: it goes all the way to that side. Just short of it: back to where it was.
start(); sent()
for past, name in ((-15, "right"), (15, "left")):
    l, t, r, b = mini(); drag(l + 30, t + 12, (l + 30 - ((l + r) / 2 - W / 2) - past, t + 12)); s = sent()
    assert s == [{"mini_position": name, "mini_tucked": False}] and (mini()[0] < 20) == (name == "left"), (past, s, mini())
for past, name in ((-15, "left"), (15, "top-left")):
    l, t, r, b = mini(); drag(l + 30, t + 12, (l + 30, t + 12 - ((t + b) / 2 - H / 2) - past)); s = sent()
    assert s == [{"mini_position": name, "mini_tucked": False}] and (mini()[1] < 20) == (name == "top-left"), (past, s, mini())
start(); sent()

# Off the side: tucked, only a small grip shows; the video goes on. A click brings it back to the same corner.
drag(*grab(), (W - 5, 700)); s = sent(); l, t, r, b = mini()
assert s == [{"mini_position": "right", "mini_tucked": True}] and r - l < 24 and abs(r - W) < 1, (s, mini())
start(mini_tucked=True); assert mini()[2] - mini()[0] < 24, mini()     # still tucked on the next card
x, y = (mini()[0] + mini()[2]) / 2, (mini()[1] + mini()[3]) / 2
mouse(QEvent.Type.MouseButtonPress, x, y); wait(40); mouse(QEvent.Type.MouseButtonRelease, x, y); wait(1300)
assert sent() == [{"mini_tucked": False}] and mini()[2] - mini()[0] > 100, mini()
# The arrow on it tucks it away with one click, on whichever side it is, and the arrow on the edge brings it back.
CLICK = "(()=>{const b=document.querySelector('%s').getBoundingClientRect();return JSON.stringify([b.left+b.width/2,b.top+b.height/2,document.querySelector('%s').textContent])})()"
def press(sel):
    x, y, text = json.loads(js(CLICK % (sel, sel)))
    mouse(QEvent.Type.MouseButtonPress, x, y); wait(40); mouse(QEvent.Type.MouseButtonRelease, x, y); wait(1300)
    return text
for corner, away, back in (("right", "›", "‹"), ("top-left", "‹", "›")):
    start(mini_position=corner); sent()
    assert press(".bd-mini-tuck") == away and sent() == [{"mini_tucked": True}] and mini()[2] - mini()[0] < 24, mini()
    assert (mini()[0] < 1 if corner.endswith("left") else W - mini()[2] < 1), mini()
    assert press(".bd-mini-grip") == back and sent() == [{"mini_tucked": False}] and mini()[2] - mini()[0] > 100, mini()
start(); sent()
# Tuck it left, then pull it straight out to the other side.
drag(*grab(), (600, 600), (4, 600)); s = sent()
assert s == [{"mini_position": "left", "mini_tucked": True}] and abs(mini()[0]) < 1, (s, mini())
l, t, r, b = mini(); drag((l + r) / 2, (t + b) / 2, (900, 150)); s = sent()
assert s == [{"mini_position": "top-right", "mini_tucked": False}] and mini()[2] - mini()[0] > 100, (s, mini())
# Its buttons still work, and dragging by a button doesn't press it.
js("document.querySelector('[data-act=mini-pause]').getBoundingClientRect()")
bx, by = json.loads(js("(()=>{const b=document.querySelector('[data-act=mini-pause]').getBoundingClientRect();return JSON.stringify([b.left+b.width/2,b.top+b.height/2])})()"))
js("window._c=0;document.querySelector('[data-act=mini-pause]').addEventListener('click',()=>_c++);1")
drag(bx, by, (300, 650)); assert js("_c") == 0
bx, by = json.loads(js("(()=>{const b=document.querySelector('[data-act=mini-pause]').getBoundingClientRect();return JSON.stringify([b.left+b.width/2,b.top+b.height/2])})()"))
mouse(QEvent.Type.MouseButtonPress, bx, by); wait(40); mouse(QEvent.Type.MouseButtonRelease, bx, by); wait(100)
assert js("_c") == 1
# An edge tab dragged down beside it: it steps aside, and comes back when the tab leaves.
start(); (_, _, _), (tx, ty, _) = tabs(); drag(tx, ty, (tx, 750)); wait(500)
assert mini()[2] <= tabs()[1][0] - 12, (mini(), tabs())
(_, _, _), (tx, ty, _) = tabs(); drag(tx, ty, (tx, 500)); wait(500); assert W - mini()[2] < 20, mini()
# With the Side Browser open it keeps to the card's side, also when tucked.
start(pane={"open": True, "alive": True, "url": "", "title": "", "home": "https://x.org/", "top_inset": 0, "shortcut": ""}); sent()
drag(*grab(), (700, 650)); assert mini()[2] <= W * 0.6, mini()
drag(*grab(), (W * 0.6 + 10, 650)); s = sent()
assert s[-1]["mini_tucked"] is True and abs(mini()[2] - W * 0.6) < 2, (s, mini())
print("drag ok")
sys.stdout.flush(); os._exit(0)
