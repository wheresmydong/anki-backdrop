"""The browser player's page script: a site's own full-screen button fills the window instead of taking a screen
of its own (which macOS would put on another desktop, away from Anki). Also inside a frame, and Esc goes back.

Run with Anki's python: QT_QPA_PLATFORM=offscreen PYTHONPATH=<Anki.app>/Contents/Resources/app_packages python3.13 tests/test_fill.py
"""
import importlib.util
import json
import os
import sys

from PyQt6.QtCore import QTimer, QUrl
from PyQt6.QtWebEngineCore import QWebEngineScript
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import QApplication

HERE = os.path.dirname(os.path.abspath(__file__))
src = open(os.path.join(HERE, "..", "backdrop_video", "player.py")).read()
start = src.index('KEY_SCRIPT = """') + len('KEY_SCRIPT = """')
KEY_SCRIPT = src[start:src.index('"""', start)]

app = QApplication(sys.argv)
view = QWebEngineView()
view.resize(800, 600)
script = QWebEngineScript()
script.setSourceCode(KEY_SCRIPT)
script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
script.setRunsOnSubFrames(True)
view.page().scripts().insert(script)

FRAME = "<div id=p style='width:200px;height:100px'>player</div>"
PAGE = f"""<body style="margin:0"><div style="padding:50px"><div id="v" style="width:300px;height:150px;padding:20px">video</div></div>
<iframe id="f" style="width:320px;height:200px" srcdoc="{FRAME}"></iframe></body>"""

TEST = r"""(async () => {
  const out = {}, v = document.getElementById("v"), f = document.getElementById("f");
  let changes = 0;
  document.addEventListener("fullscreenchange", () => changes++);
  await v.requestFullscreen();
  const r = v.getBoundingClientRect();
  out.filled = [document.fullscreenElement === v, document.fullscreen, Math.round(r.width), Math.round(r.height), Math.round(r.left), Math.round(r.top)];
  out.screenSize = [innerWidth, innerHeight];
  document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  out.afterEsc = [document.fullscreenElement, Math.round(v.getBoundingClientRect().width)];
  out.changes = changes;
  // A player inside a frame: the frame fills the page.
  await f.contentDocument.getElementById("p").requestFullscreen();
  await new Promise((res) => setTimeout(res, 300));
  const fr = f.getBoundingClientRect();
  out.frame = [document.fullscreenElement === f, Math.round(fr.width), Math.round(fr.height)];
  await f.contentDocument.exitFullscreen();
  await new Promise((res) => setTimeout(res, 300));
  out.frameAfter = [document.fullscreenElement, Math.round(f.getBoundingClientRect().width)];
  document.title = JSON.stringify(out);
})()"""

result = {}


def run(_ok):
    view.page().runJavaScript(TEST)
    QTimer.singleShot(1500, finish)


def finish():
    result.update(json.loads(view.title()))
    app.quit()


view.loadFinished.connect(run)
view.setHtml(PAGE, QUrl("https://example.com/"))
view.show()
QTimer.singleShot(15000, app.quit)
app.exec()

W, H = result["screenSize"]
assert result["filled"] == [True, True, W, H, 0, 0], result
assert result["afterEsc"] == [None, 340] and result["changes"] == 2, result
assert result["frame"] == [True, W, H], result
assert result["frameAfter"] == [None, 324], result  # its own border back
print("fill ok", flush=True)
os._exit(0)
