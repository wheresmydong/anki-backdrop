"""The two edge tabs trading places. Same setup as test_drag.py, run the same way."""
import os

HERE = os.path.dirname(os.path.abspath(__file__))
exec(compile(open(os.path.join(HERE, "test_drag.py"), encoding="utf-8").read().split("# ---- the edge tabs ----")[0], os.path.join(HERE, "test_drag.py"), "exec"))

(ax, _, h), (bx, _, _) = tabs()
# Swap: pull one out of the edge until it's a loose ball and let go above its neighbor's middle: it goes right above it.
LOOK = "JSON.stringify([document.querySelectorAll('.bd-out').length,document.querySelector('.bd-dock').className,(document.querySelector('.bd-goo path:not(.bd-goo-edge)').getAttribute('d').match(/A/g)||[]).length])"
start(tabs=[40, 40 + h / H * 100, 1]); (_, u, _), (_, d, _) = tabs()
out = json.loads(drag(bx, d, (bx - 60, d), (bx - 60, u - 8), peek=LOOK)); s = sent(); (_, a9, _), (_, b9, _) = tabs()
assert out[0] == 1 and out[2] == 4 and abs(a9 - u) < 1.5 and abs(b9 - u + h) < 1.5 and len(s) == 1 and s[0]["tabs"][2] == 1 and s[0]["tabs"][1] < s[0]["tabs"][0], (out, tabs(), u, d, s)
look = json.loads(js(LOOK)); assert look[0] == 0 and look[2] == 0, look
start(tabs=s[0]["tabs"]); assert abs(tabs()[1][1] - b9) < 1 and abs(tabs()[0][1] - a9) < 1, "remembered on the next card"
mouse(QEvent.Type.MouseButtonPress, bx, b9); wait(40); mouse(QEvent.Type.MouseButtonRelease, bx, b9); wait(400)
assert sent() == [{"act": "pane_toggle"}], "the globe still opens the Side Browser from its new place"
# Swapped, everything else still works: pushing moves the pair, a long pull along the edge splits it.
drag(ax, a9, (ax, a9 - 60)); s = sent(); (_, p1, _), (_, q1, _) = tabs()
assert abs(p1 - a9 + 60) < 1.5 and abs(p1 - q1 - h) < 1 and s[0]["tabs"][2] == 1, (tabs(), s)
drag(bx, q1, (bx, q1 - 120)); s = sent(); (_, p2, _), (_, q2, _) = tabs()
assert abs(p2 - p1) < 1.5 and abs(q2 - q1 + 120) < 1.5 and s[0]["tabs"][2] == 0, (tabs(), s)
# Let go anywhere else: straight across to the edge at that height, however far out it was. The other one stays.
drag(bx, q2, (bx - 60, q2), (300, 640)); s = sent(); (_, p3, _), (_, q3, _) = tabs()
assert abs(p3 - p2) < 1.5 and abs(q3 - 640) < 1.5 and s[0]["tabs"][2] == 0 and s[0]["tabs"][1] > s[0]["tabs"][0], (tabs(), s)
# Just above or just below the other one's middle decides the side.
for off, want in ((-6, -h), (6, h)):
    start(tabs=[p2 / H * 100, q3 / H * 100, 0]); sent(); drag(bx, q3, (bx - 60, q3), (bx - 60, p2 + off)); s = sent(); (_, p4, _), (_, q4, _) = tabs()
    assert abs(p4 - p2) < 1.5 and abs(q4 - p2 - want) < 1.5 and s[0]["tabs"][2] == 1, (off, tabs(), s)
# A pair: pull one out and drop it far away and they're split; at its own old place they're a pair again.
drag(bx, q4, (bx - 60, q4), (500, 120)); s = sent(); (_, p5, _), (_, q5, _) = tabs()
assert abs(p5 - p4) < 1.5 and abs(q5 - 120) < 1.5 and s[0]["tabs"][2] == 0, (tabs(), s)
start(tabs=[p2 / H * 100, (p2 + h) / H * 100, 1]); sent(); drag(bx, p2 + h, (bx - 60, p2 + h), (bx - 70, p2 + h + 4)); s = sent(); (_, p5, _), (_, q5, _) = tabs()
assert abs(p5 - p2) < 1.5 and abs(q5 - p2 - h) < 1.5 and s[0]["tabs"][2] == 1, (tabs(), s)
# Past the bottom of the window: it stays inside.
drag(bx, q5, (bx - 60, q5), (bx - 60, H + 200)); sent(); assert tabs()[1][1] <= H - h / 2, tabs()
# At the very top there's no room above: the pair moves down to make some.
start(tabs=[1, 60, 0]); (_, u, _), (_, d, _) = tabs(); drag(bx, d, (bx - 60, d), (bx - 60, u - 20)); (_, p6, _), (_, q6, _) = tabs()
assert q6 >= h / 2 and abs(p6 - q6 - h) < 1, tabs()
# A small tug isn't enough: it stretches and springs back.
start(tabs=[50, 50, 1]); (_, u, _), (_, d, _) = tabs(); out = json.loads(drag(bx, d, (bx - 24, d), peek=LOOK)); sent()
assert out[0] == 1 and out[2] == 0 and abs(tabs()[0][1] - u) < 1 and abs(tabs()[1][1] - d) < 1, (out, tabs())
# Out and back to the edge without letting go: an ordinary drag again.
drag(bx, d, (bx - 60, d), (bx, d + 150)); s = sent(); assert abs(tabs()[1][1] - d - 150) < 2 and s[0]["tabs"][2] == 0, (tabs(), s)
# The left edge: let go in the left half and it sticks there, at that height. The other one stays on the right.
start(tabs=[40, 40 + h / H * 100, 1]); sent(); (_, u, _), (_, d, _) = tabs(); LX = W - bx
drag(bx, d, (bx - 60, d), (500, 300)); s = sent(); (vx, vy, _), (gx, gy, _) = tabs()
assert abs(gx - LX) < 2 and abs(gy - 300) < 1.5 and abs(vx - ax) < 1 and abs(vy - u) < 1.5 and s[0]["tabs"][2:] == [0, 0, 1], (tabs(), s)
assert js(f"document.elementFromPoint(6, 300).closest('.bd-tab-browser') !== null") is True, "it can be clicked there"
start(tabs=s[0]["tabs"]); assert abs(tabs()[1][0] - LX) < 2 and abs(tabs()[1][1] - 300) < 1, ("remembered", tabs())
mouse(QEvent.Type.MouseButtonPress, gx, 300); wait(40); mouse(QEvent.Type.MouseButtonRelease, gx, 300); wait(400)
assert sent() == [{"act": "pane_toggle"}]
# Along the left edge it moves freely, also past the height of the one on the right.
drag(gx, 300, (gx, vy)); s = sent(); assert abs(tabs()[1][1] - vy) < 1.5 and abs(tabs()[0][1] - vy) < 1.5 and s[0]["tabs"][2] == 0, (tabs(), s)
# The other one joins it there: below its middle, so below it. Stretching and splitting work on that side too.
drag(ax, vy, (ax - 60, vy), (90, vy + 9)); s = sent(); (vx, v1, _), (gx, g1, _) = tabs()
assert abs(vx - LX) < 2 and abs(v1 - g1 - h) < 1.5 and s[0]["tabs"][2:] == [1, 1, 1], (tabs(), s)
seen = drag(vx, v1, (vx, v1 + 30), peek=SHAPE); sent(); assert seen.count("C") == 2 and abs(tabs()[0][1] - v1) < 1.5, seen
drag(vx, v1, (vx, v1 + 130)); s = sent(); assert abs(tabs()[0][1] - v1 - 130) < 1.5 and s[0]["tabs"][2] == 0, (tabs(), s)
# And back to the right.
drag(vx, v1 + 130, (vx + 60, v1 + 130), (W - 200, 600)); s = sent(); assert abs(tabs()[0][0] - ax) < 1.5 and abs(tabs()[0][1] - 600) < 1.5 and s[0]["tabs"][3] == 0, (tabs(), s)
# Side Browser on the left: the tabs keep to its edge, on the card's side.
start(tabs=[30, 60, 0, 1, 1], side_position="left", pane={"open": True, "alive": True, "url": "", "title": "", "home": "https://x.org/", "top_inset": 0, "shortcut": ""}); wait(300)
assert all(abs(q[0] - W * 0.4 - LX) < 3 for q in tabs()), tabs()
# Values saved before the left edge existed still work.
start(tabs=[30, 60, 0]); assert all(q[0] > W - 40 for q in tabs()), tabs()
# The player on the left steps aside for a tab there, and its arrow is always on the inner side.
ARROW = "(()=>{const a=document.querySelector('.bd-mini-tuck').getBoundingClientRect(),b=document.querySelector('#bd-mini .bd-mini-title').getBoundingClientRect();return a.left<b.left})()"
assert js(ARROW) is True, "docked right: arrow on its left"
start(mini_position="left", tabs=[30, 95, 0, 0, 1]); wait(500); assert js(ARROW) is False and mini()[0] > tabs()[1][0] + 10, (mini(), tabs())
start(mini_position="top-left", tabs=[30, 95, 0, 0, 1]); wait(500); assert js(ARROW) is False and mini()[0] < 20, mini()

print("swap ok", flush=True)
os._exit(0)
