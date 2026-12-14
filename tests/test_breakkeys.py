"""During a break on the card screen, Anki's card keys (real Qt shortcuts, like Space and 1) must not act on the
hidden card, Esc ends the break, and Ctrl/Cmd shortcuts keep working. Run with an Anki Python, offscreen:
   QT_QPA_PLATFORM=offscreen <anki-venv>/bin/python tests/test_breakkeys.py .
"""
import sys, types
import PyQt6.QtWebEngineWidgets  # must load before QApplication
from PyQt6.QtWidgets import QApplication, QMainWindow, QMenu, QPushButton
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
app = QApplication(sys.argv)
import aqt, aqt.qt
cfg = {"url": "", "on": True}
class AM:
    addonFromModule = staticmethod(lambda n: "backdrop_video")
    setWebExports = staticmethod(lambda *a: None)
    getConfig = staticmethod(lambda n: dict(cfg))
    writeConfig = staticmethod(lambda n, c: cfg.update(c))
    setConfigAction = staticmethod(lambda *a: None)
win = QMainWindow()
mw = win
mw.addonManager, mw.app, mw.state = AM, app, "review"
mw.form = types.SimpleNamespace(menuTools=QMenu())
mw.web = types.SimpleNamespace(eval=lambda js: None, setPlaybackRequiresGesture=lambda v: None)
aqt.mw = mw
sys.path.insert(0, sys.argv[1])
import backdrop_video as b
b.mw = mw
hits = []
for seq in ("Space", "1", "Ctrl+M"):
    QShortcut(QKeySequence(seq), win, activated=lambda s=seq: hits.append(s))
target = QPushButton("card area", win)
win.setCentralWidget(target)
win.show(); win.activateWindow(); target.setFocus()
for _ in range(20): app.processEvents()
assert app.activeWindow() is win, app.activeWindow()
if b._peek_filter is not None:
    app.removeEventFilter(b._peek_filter)
b._peek_filter = None
b._install_peek_filter()
ended = []
b.exit_break = lambda: ended.append(1)

QTest.keyClick(target, Qt.Key.Key_Space); QTest.keyClick(target, Qt.Key.Key_1)
assert hits == ["Space", "1"], hits  # control: outside a break the shortcuts work

hits.clear()
b._break_mode = True
QTest.keyClick(target, Qt.Key.Key_Space); QTest.keyClick(target, Qt.Key.Key_1)
assert hits == [], hits  # the hidden card can't be answered
QTest.keyClick(target, Qt.Key.Key_M, Qt.KeyboardModifier.ControlModifier)
assert hits == ["Ctrl+M"], hits  # modified shortcuts still work
QTest.keyClick(target, Qt.Key.Key_Escape)
assert ended == [1], ended
b._break_mode = False

# Locked peek (double-tap P): Escape unlocks peek without leaking to Anki/card shortcuts, and P only fires once on focused widget.
evals = []
mw.web = types.SimpleNamespace(eval=lambda js: evals.append(js), setPlaybackRequiresGesture=lambda v: None)
esc_hits = []
QShortcut(QKeySequence("Escape"), win, activated=lambda: esc_hits.append(1))
b.on_js_message((False, None), "backdrop:peek_locked:1", None)
assert b._peek_locked is True
QTest.keyClick(target, Qt.Key.Key_Escape)
assert b._peek_locked is False and esc_hits == [] and evals == ["window.backdrop && backdrop.peek(false)"], (b._peek_locked, esc_hits, evals)
QTest.keyClick(target, Qt.Key.Key_Escape)  # normal Escape still reaches Qt when not peek-locked
assert esc_hits == [1], esc_hits
evals.clear()
QTest.keyClick(target, Qt.Key.Key_P)  # single press+release on non-web focus widget fires peekKey(true) & peekKey(false) once each
assert evals == ["window.backdrop && backdrop.peekKey(true)", "window.backdrop && backdrop.peekKey(false)"], evals

# Custom peek key ("O") and disabled peek key ("").
evals.clear()
b.save(peek_key="O")
QTest.keyClick(target, Qt.Key.Key_P)
assert evals == [], evals
QTest.keyClick(target, Qt.Key.Key_O)
assert evals == ["window.backdrop && backdrop.peekKey(true)", "window.backdrop && backdrop.peekKey(false)"], evals
evals.clear()
b.save(peek_key="")
QTest.keyClick(target, Qt.Key.Key_O)
QTest.keyClick(target, Qt.Key.Key_P)
assert evals == [], evals
b.save(peek_key="P")
print("break keys ok")
