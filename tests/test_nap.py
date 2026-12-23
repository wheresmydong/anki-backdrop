"""The little player tucking itself away when left alone. Same setup as test_drag.py, run the same way."""
import os

HERE = os.path.dirname(os.path.abspath(__file__))
exec(compile(open(os.path.join(HERE, "test_drag.py"), encoding="utf-8").read().split("# ---- the edge tabs ----")[0], os.path.join(HERE, "test_drag.py"), "exec"))

# Left alone it naps in the edge, without saving anything, and comes out when the mouse gets near.
def hover(x, y, held=Qt.MouseButton.NoButton):
    w = v.focusProxy() or v; p = QPointF(x, y)
    QApplication.sendEvent(w, QMouseEvent(QEvent.Type.MouseMove, p, w.mapToGlobal(p), Qt.MouseButton.NoButton, held, Qt.KeyboardModifier.NoModifier)); wait(900)
def narrow(): return mini()[2] - mini()[0] < 24
start(); hover(300, 300); sent()
assert not narrow(); wait(6200); assert narrow() and sent() == [], mini()
hover(600, 200); assert narrow(), mini()
l, t, r, b = mini(); hover(l - 20, t + 10, Qt.MouseButton.LeftButton); assert narrow(), 'came out while selecting text'
hover(l - 20, t + 12); assert not narrow() and sent() == [], mini()
wait(5600); assert not narrow(), "napped under the mouse"
hover(300, 300); wait(6200); assert narrow(), mini()
# Its arrow and dragging work from a nap too.
l, t, r, b = mini(); drag(l + 5, t + 20, (60, 60)); s = sent()
assert s == [{"mini_position": "top-left", "mini_tucked": False}] and not narrow(), (s, mini())
# Tucked by you: only its arrow brings it out.
start(mini_tucked=True); sent(); l, t, r, b = mini(); hover(l - 20, t + 10); assert narrow() and sent() == [], mini()
# Settings picks another corner during a nap: it shows itself there. A break: all of it, not just the arrow.
start(); hover(300, 300); wait(5600); assert narrow()
js(START % json.dumps({"break_info": {"active": True, "rest_left": 100, "rest_done": False}})); wait(300); assert not narrow(), "tucked during a break"
js(START % json.dumps({"break_info": {"active": False}})); wait(300); assert narrow(), mini()
js(START % json.dumps({"mini_position": "left"})); wait(1200); assert not narrow() and mini()[0] < 20, mini()
# The list open: no nap.
start(); hover(300, 300); js("document.querySelector('[data-act=mini-queue]').click();1"); wait(6500); assert not narrow(), mini()
print("nap ok", flush=True)
os._exit(0)
