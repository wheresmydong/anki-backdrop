"""The edge tabs and the player thrown around: every edge pulls on them. Same setup as test_drag.py, run the same way."""
import os

HERE = os.path.dirname(os.path.abspath(__file__))
exec(compile(open(os.path.join(HERE, "test_drag.py"), encoding="utf-8").read().split("# ---- the edge tabs ----")[0], os.path.join(HERE, "test_drag.py"), "exec"))

(ax, _, h), (bx, _, _) = tabs()
LX = W - bx
LOOK = "JSON.stringify([document.querySelectorAll('.bd-out').length,document.querySelector('.bd-dock').className,(document.querySelector('.bd-goo path:not(.bd-goo-edge)').getAttribute('d').match(/A/g)||[]).length])"
# Thrown: it flies on in that direction and lands further along, on the edge it was thrown at. Held still first: it doesn't.
def fling(x0, y0, x1, y1, x2, y2, ms=8, hold=0):
    """Pull out to (x1, y1), stop, then a quick move to (x2, y2) and let go on the move."""
    mouse(QEvent.Type.MouseButtonPress, x0, y0); wait(20)
    for k in range(1, 7): mouse(QEvent.Type.MouseMove, x0 + (x1 - x0) * k / 6, y0 + (y1 - y0) * k / 6); wait(12)
    wait(150)
    for k in range(1, 7): mouse(QEvent.Type.MouseMove, x1 + (x2 - x1) * k / 6, y1 + (y2 - y1) * k / 6); wait(ms)
    wait(hold); mouse(QEvent.Type.MouseButtonRelease, x2, y2)
    seen = [];
    for k in range(14): wait(25); seen.append(tabs())
    wait(1200); return seen
start(tabs=[20, 80, 0]); sent(); (_, gy, _) = tabs()[1]
fling(bx, gy, bx - 120, gy, bx - 300, gy); s = sent(); assert abs(tabs()[1][0] - LX) < 2 and s[-1]["tabs"][4] == 1, ("thrown left, short of the middle", tabs(), s)
start(tabs=[20, 80, 0]); sent(); fling(bx, gy, bx - 120, gy, bx - 300, gy, hold=200); s = sent(); assert abs(tabs()[1][0] - bx) < 2, ("held still first", tabs(), s)
fling(bx, gy, bx - 80, gy, bx - 80, gy - 110); s = sent(); y1 = tabs()[1][1]; assert y1 < gy - 150 and tabs()[1][0] > W - 40, ("flies on upward", tabs(), s)
# Each edge pulls: a light throw away from it rises in an arc and falls back to the same edge, higher up.
start(tabs=[20, 80, 0]); sent(); (_, gy, _) = tabs()[1]; seen = fling(bx, gy, bx - 90, gy, bx - 140, gy - 50, ms=14); s = sent()
assert min(q[1][0] for q in seen) < bx - 150 and tabs()[1][0] > W - 40 and tabs()[1][1] < gy - 90 and s[-1]["tabs"][4] == 0, ([q[1] for q in seen], tabs())
# The same from the left edge; and a hard throw from there gets all the way across.
start(tabs=[20, 80, 0, 0, 1]); sent(); seen = fling(LX, gy, LX + 90, gy, LX + 140, gy - 50, ms=14); s = sent()
assert max(q[1][0] for q in seen) > LX + 150 and tabs()[1][0] < 40 and tabs()[1][1] < gy - 90, ([q[1] for q in seen], tabs())
gy = tabs()[1][1]; fling(LX, gy, LX + 60, gy, LX + 260, gy, ms=5); s = sent(); assert tabs()[1][0] > W - 40 and s[-1]["tabs"][4] == 0, tabs()
# It ends exactly where it was saved to end, also after bouncing.
now = tabs()[1]; start(tabs=s[-1]["tabs"]); assert abs(tabs()[1][1] - now[1]) < 1, (now, tabs())
# Caught in the air and let go: it falls from there.
start(tabs=[20, 80, 0]); sent(); (_, gy, _) = tabs()[1]
mouse(QEvent.Type.MouseButtonPress, bx, gy); wait(20)
for k in range(1, 9): mouse(QEvent.Type.MouseMove, bx - 45 * k, gy - 30 * k); wait(12)
wait(150); mouse(QEvent.Type.MouseButtonRelease, bx - 360, gy - 240); wait(180); cx, cy, _ = tabs()[1]
assert cx < W - 60, ("still in the air", cx)
mouse(QEvent.Type.MouseButtonPress, cx, cy); wait(300); held = tabs()[1]; assert abs(held[0] - cx) < 25 and "bd-dragging" in json.loads(js(LOOK))[1], (cx, held)
mouse(QEvent.Type.MouseButtonRelease, cx, cy); wait(1500); s = sent()
assert tabs()[1][0] > W - 40 and abs(tabs()[1][1] - held[1]) < 12 and not any("act" in m for m in s), (held, tabs(), s)
# The player: a light throw upward comes back to its corner, a hard one goes to the top; the same sideways.
def toss(dx, dy, ms):
    x, y = json.loads(js("(()=>{const b=document.querySelector('#bd-mini .bd-mini-title').getBoundingClientRect();return JSON.stringify([b.left+30,b.top+b.height/2])})()"))
    mouse(QEvent.Type.MouseButtonPress, x, y); wait(20)
    for k in range(1, 7): mouse(QEvent.Type.MouseMove, x + dx * k / 6, y + dy * k / 6); wait(ms)
    mouse(QEvent.Type.MouseButtonRelease, x + dx, y + dy); wait(1300); return sent()[-1]["mini_position"]
start(); sent(); assert toss(0, -60, 14) == "right"; start(); assert toss(0, -200, 5) == "top-right", mini()
start(); sent(); assert toss(-60, 0, 14) == "right"; start(); assert toss(-240, 0, 5) == "left", mini()

# Thrown hard at the bottom: it bounces and never leaves the window.
start(tabs=[20, 70, 0]); (_, gy, _) = tabs()[1]; seen = fling(bx, gy, bx - 200, gy, bx - 200, gy + 150, ms=4); sent()
assert max(q[1][1] for q in seen) <= H - h / 2 + 1 and tabs()[1][1] <= H - h / 2 and all(-2 <= q[1][0] <= W for q in seen), seen
# Flicked along the edge it slides on; into the other one it bumps and sticks, on the side it came from.
start(tabs=[20, 50, 0]); sent(); fling(bx, 400, bx, 402, bx, 460); s = sent(); assert tabs()[1][1] > 480 and s[-1]["tabs"][2] == 0, (tabs(), s)
start(tabs=[20, 50, 0]); sent(); fling(bx, 400, bx, 398, bx, 260, ms=5); s = sent(); (_, v1, _), (_, g1, _) = tabs(); assert abs(g1 - v1 - h) < 1.5 and s[-1]["tabs"][2] == 1, (tabs(), s)
# A flicked pair stays a pair, inside the window.
start(tabs=[80, 80 + h / H * 100, 1]); sent(); (_, v1, _), _ = tabs(); fling(ax, v1, ax, v1 + 2, ax, v1 + 60, ms=5); s = sent(); (_, v2, _), (_, g2, _) = tabs()
assert abs(g2 - v2 - h) < 1.5 and g2 <= H - h / 2 and s[-1]["tabs"][2] == 1, (tabs(), s)
print("throw ok", flush=True)
os._exit(0)
