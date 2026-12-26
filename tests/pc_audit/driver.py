"""Runs inside the throwaway Anki that run.py opens: presses Backdrop's real buttons and writes PASS/FAIL."""
import json, os, sys, threading, time, traceback
from aqt import gui_hooks, mw
from aqt.qt import QTimer

OUT = os.environ.get("BACKDROP_AUDIT_OUT")
Q = QTimer.singleShot
S = {"i": -1, "t": 0.0, "p": {}, "hist": [], "msgs": [], "gap": 0.0, "beat": 0.0, "t0": 0.0, "fails": 0}
YT = "https://www.youtube.com/watch?v="
K, R, Z = YT + "kMcNRzmU7fQ", YT + "dQw4w9WgXcQ", YT + "jNQXAC9IVRw"
PROBE = """JSON.stringify({v:[...document.querySelectorAll('#bd-layer video')].map(m=>({t:+m.currentTime.toFixed(2),d:Math.round(m.duration||0),h:m.videoHeight,rs:m.readyState,snd:m.webkitAudioDecodedByteCount,muted:m.muted,paused:m.paused,rate:m.playbackRate,one:m.src.startsWith('blob'),drop:m.getVideoPlaybackQuality().droppedVideoFrames+'/'+m.getVideoPlaybackQuality().totalVideoFrames,err:m.error&&m.error.message})),au:(window._made||[]).filter(m=>m.tagName=='AUDIO'&&m.getAttribute('src')).map(m=>({t:+m.currentTime.toFixed(2),snd:m.webkitAudioDecodedByteCount,muted:m.muted,paused:m.paused})),f:[...document.querySelectorAll('#bd-layer iframe')].map(x=>x.src.slice(0,60))})"""
HOOK = "<script>window._made=[];(()=>{const c=document.createElement;document.createElement=function(t,...r){const e=c.call(this,t,...r);if(/^(audio|video)$/i.test(t))_made.push(e);return e}})()</script>"


def log(*x):
    with open(OUT, "a", encoding="utf-8") as f:
        f.write(" ".join(str(y) for y in x) + "\n")


def B(): return sys.modules["112379335"]
def js(c): mw.web.page().runJavaScript(c)
def vs(): return S["p"].get("v", [])
def el(): return time.time() - S["t"]
def seek(t): js(f"document.querySelector('#bd-layer video').currentTime={t}")
def click(act): js(f"document.querySelector('[data-act=\"{act}\"]').click()")
def url(): return (B().active_urls() or [""])[0]
def save(**k): B().save(**k); B().refresh()
def play(*u): B().play_url(u[0]) if len(u) == 1 else B().play_urls(list(u)); B().refresh(ask_live=True)
def pill(q): S["q"] = vs()[0]["t"]; js(f"document.querySelector('[data-quality=\"{q}\"]').click()")


def grows(kind, i, sound):
    h = S["hist"]
    if len(h) < 6: return False
    (t0, a), (t1, b) = h[-5], h[-1]
    x, y = (a.get(kind) or [])[i:i + 1], (b.get(kind) or [])[i:i + 1]
    return bool(x and y) and y[0]["t"] - x[0]["t"] > .4 * (t1 - t0) and not y[0]["paused"] and (
        not sound or (y[0]["snd"] > x[0]["snd"] and not y[0]["muted"]))


def playing(i=0): return grows("v", i, True)
def moving(): return grows("v", 0, False)
def sounding(): return any(grows(k, i, True) for k in ("v", "au") for i in range(6))
def both(): return moving() and sounding()


def at0():
    S["last_at"] = S.get("last_at", 0.0) if at() < 0 else at()
    return S["last_at"]

def flips():
    def one():
        if mw.state == "review":
            r = mw.reviewer
            r._showAnswer() if r.state == "question" else r._answerCard(1)
    for i in range(20): Q(i * 200, one)


def facts():
    from aqt.qt import PYQT_VERSION_STR, QT_VERSION_STR
    from anki.utils import int_version
    lv, t = B().live, time.time()
    port = lv._server_port()
    log(f"   Anki {int_version()}, Qt {QT_VERSION_STR}, local server started in {(time.time() - t) * 1000:.0f} ms ({'ok' if port else 'no'})")
    S["codecs"] = ""

    def look():
        try: S["codecs"] = str(lv.codecs())[:300]
        except Exception as e: S["codecs"] = "none: " + repr(e)[:200]
    threading.Thread(target=look, daemon=True).start()


def helper():
    b = B()
    if not os.path.exists(b.live.helper_path(b.ADDON_DIR)):
        threading.Thread(target=lambda: b.live.download_helper(b.ADDON_DIR), daemon=True).start()


STEPS = [
    ("add-on loaded, facts", facts, lambda: bool(S["codecs"]), 20),
    ("video helper in place", helper, lambda: os.path.exists(B().live.helper_path(B().ADDON_DIR)), 60),
    ("YouTube plays with sound", lambda: play(K), lambda: playing() and vs()[0]["one"], 25),
    ("jump past the one-minute mark", lambda: seek(600), lambda: vs()[0]["t"] > 601 and playing(), 15),
    ("20 card flips", flips, lambda: el() > 4.5 and playing(), 15),
    ("pause button", lambda: click("mini-pause"), lambda: vs()[0]["paused"], 8),
    ("resume button", lambda: click("mini-pause"), playing, 10),
    ("quality 1080, same place", lambda: pill("1080"), lambda: vs()[0]["h"] == 1080 and -1.5 < vs()[0]["t"] - S["q"] < 12 and playing(), 25),
    ("quality Max (4K), plays 10 s", lambda: pill("2160"), lambda: el() > 14 and vs()[0]["h"] == 2160 and playing(), 35),
    ("speed 1.5x", lambda: save(speeds={K: 1.5}), lambda: vs()[0]["rate"] == 1.5 and playing(), 10),
    ("back to 720", lambda: (save(speeds={}), pill("720")), lambda: vs()[0]["h"] == 720 and playing(), 30),  # 4K would slow every later step
    ("queue, then Next", lambda: (save(speeds={}, quality="720"), B().apply({"queue_add": {"url": Z, "title": "Z"}}), click("mini-next")), lambda: url() == Z and playing(), 25),
    ("repeat one", lambda: (B().set_repeat("one"), seek(16)), lambda: vs()[0]["t"] < 8 and playing(), 15),
    ("Up next after the end", lambda: (B().set_repeat("off"), seek(16.5)), lambda: url() != Z and playing(), 30),
    ("two videos at once", lambda: play(K, R), lambda: len(vs()) == 2 and playing(0) and playing(1), 30),
    ("leave and come back", lambda: (mw.moveToState("deckBrowser"), Q(1500, lambda: mw.moveToState("review"))), lambda: el() > 3 and playing(0) and playing(1), 20),
    ("MP4 file (converter)", lambda: play("https://www.w3schools.com/html/mov_bbb.mp4"), both, 30),
    ("Twitch live (converter)", lambda: play("https://www.twitch.tv/bobross"), lambda: el() > 20 and both(), 60),
    ("TikTok (converter)", lambda: play("https://www.tiktok.com/@scout2015/video/6718335390845095173"), both, 40),
    ("Bilibili", lambda: play("https://www.bilibili.com/video/BV1Js411o76u/"), both, 40),
    ("SoundCloud (sound only)", lambda: play("https://soundcloud.com/forss/flickermood"), sounding, 30),
    ("turn off", lambda: save(on=False), lambda: not vs(), 8),
]


def trace():
    """BACKDROP_AUDIT_TRACE=1: every second, what plays and what Backdrop holds for that link (to see where time goes)."""
    if S["i"] < 0 or S["i"] >= len(STEPS): return
    d = B().live.yt_direct(url()) if url() else {}
    v = [(x["h"], x["t"], x["rs"], "paused" if x["paused"] else "", x["drop"]) for x in vs()]
    f = lambda k: str(d.get(k))[:40]
    log(f"      .{el():4.1f}s {v} link: " + ", ".join(f"{k}={f(k)}" for k in d if k in ("height", "h", "quality", "q", "cut", "renewing", "fps", "error")) + f" {[m[:60] for m in S['msgs'][-2:]]}")

def keep_converter_logs():
    """With the trace on: what the converter was started with, its own log, and how much reached the page."""
    lv, n = B().live, [0]
    real, pipe = lv.convert_cmd, lv._Handler._pipe if hasattr(lv, "_Handler") else None
    def cmd(*a, **k):
        n[0] += 1
        c = [x for x in real(*a, **k) if x not in ("--really-quiet",)] + [f"--log-file={OUT}.mpv{n[0]}.log"]
        log(f"      converter {n[0]} starts: {str(c)[:900]}")
        return c
    lv.convert_cmd = cmd

def at():
    """Backdrop's own idea of the place in the video (a converted video's element starts at 0 after every jump)."""
    for m in reversed(S["msgs"]):
        if m.startswith("slot_time:"):
            try: return float(json.loads(m[10:])["time"])
            except Exception: return -1.0
    return -1.0

def steady(secs, after=10):
    """Playing for that long, and it kept up: played time is at least 85% of real time once `after` seconds have passed
    (60 on Twitch: its opening ad ends in a known stall, which Backdrop restarts after 15 s)."""
    if not vs(): return False
    if el() > after and "from" not in S: S["from"] = (time.time(), vs()[0]["t"])
    if el() < secs + after or "from" not in S: return False
    rate = (vs()[0]["t"] - S["from"][1]) / (time.time() - S["from"][0])
    S["note"] = f"kept up {rate * 100:.0f}%"
    return rate > .85 and both()

CLIP = "https://download.blender.org/durian/trailer/sintel_trailer-720p.mp4"  # really 720p: nothing is ever enlarged
FILM = "https://archive.org/download/BigBuckBunny_124/Content/big_buck_bunny_720p_surround.mp4"  # 10 min, 640x360, needs the converter
MORE = [  # BACKDROP_AUDIT_MORE=1: only the converter, the way people use it
    ("add-on loaded, facts", facts, lambda: bool(S["codecs"]), 20),
    ("video helper in place", helper, lambda: os.path.exists(B().live.helper_path(B().ADDON_DIR)), 60),
    *([("steady tone 60 s", lambda: play(os.environ["BACKDROP_AUDIT_TONE"]), lambda: el() > 62, 70)] if os.environ.get("BACKDROP_AUDIT_TONE") else []),  # listen for gaps
    ("film plays 40 s", lambda: play(FILM), lambda: steady(40), 90),
    ("skip ahead 10 s", lambda: (S.update(was=S.get("last_at", 0)), click("mini-fwd10")), lambda: at() > S["was"] + 9 and both(), 25),
    ("skip back 10 s", lambda: (S.update(was=S.get("last_at", 0)), click("mini-back10")), lambda: -1 < at() < S["was"] and both(), 25),
    ("pause 8 s", lambda: click("mini-pause"), lambda: el() > 8 and vs()[0]["paused"], 12),
    ("resume", lambda: click("mini-pause"), both, 20),
    ("20 card flips", flips, lambda: el() > 4.5 and both(), 20),
    ("speed 1.5x", lambda: save(speeds={FILM: 1.5}), lambda: el() > 6 and both(), 30),
    ("720p clip", lambda: (save(speeds={}), play(CLIP)), lambda: vs()[0]["h"] == 720 and both(), 40),
    ("quality 480", lambda: pill("480"), lambda: el() > 3 and abs(vs()[0]["h"] - 480) < 3 and both(), 30),
    ("quality 360", lambda: pill("360"), lambda: el() > 3 and vs()[0]["h"] == 360 and both(), 30),
    ("leave and come back", lambda: (mw.moveToState("deckBrowser"), Q(1500, lambda: mw.moveToState("review"))), lambda: el() > 4 and both(), 25),
    ("Twitch live, 2.5 min", lambda: play("https://www.twitch.tv/bobross"), lambda: steady(120, 60), 200),
    ("Twitch pause and resume", lambda: (click("mini-pause"), Q(6000, lambda: click("mini-pause"))), lambda: el() > 8 and both(), 30),
    ("film and Twitch at once", lambda: play(FILM, "https://www.twitch.tv/bobross"), lambda: len(vs()) == 2 and playing(0) and playing(1), 50),
    ("turn off", lambda: save(on=False), lambda: not vs(), 8),
]
if os.environ.get("BACKDROP_AUDIT_MORE"): STEPS = MORE
ONLY = [w for w in os.environ.get("BACKDROP_AUDIT_ONLY", "").split("+") if w]  # e.g. "film plays+quality 480"
if ONLY: STEPS = STEPS[:2] + [x for x in STEPS[2:] if any(w in x[0] for w in ONLY)]
if os.environ.get("BACKDROP_AUDIT_FIRST"): STEPS = STEPS[:int(os.environ["BACKDROP_AUDIT_FIRST"])]  # stop early
SLOW = float(os.environ.get("BACKDROP_AUDIT_SLOW") or 1)  # a computer without a graphics chip (a VM) gets this many times longer

def got(r):
    try:
        S["p"] = json.loads(r)
        S["hist"] = (S["hist"] + [(time.time(), S["p"])])[-12:]
    except Exception:
        S["p"] = {}


def step():
    at0()
    S["i"] += 1
    if S["i"] >= len(STEPS):
        tick.stop()
        log(f"   longest freeze of Anki's window: {S['gap'] * 1000:.0f} ms, in: {S.get('gap_in', '')}\nDONE in {time.time() - S['t0']:.0f} s, {S['fails']} failed")
        return Q(500, mw.unloadProfileAndExit)
    S.update(t=time.time(), msgs=[], hist=[])
    S.pop("from", None); S.pop("note", None)
    try: STEPS[S["i"]][1]()
    except Exception: log("ACTION ERROR", traceback.format_exc()[-500:])


def on_tick():
    mw.web.page().runJavaScript(PROBE, got)
    if S["i"] < 0: return step()
    name, _, ok, limit = STEPS[S["i"]]
    limit *= SLOW
    try: good, why = el() > .6 and bool(ok()), ""
    except Exception as e: good, why = False, repr(e)
    if good or el() > limit:
        S["fails"] += not good
        more = f" [{vs()[0]['h']}p, dropped {vs()[0]['drop']}]" if vs() else ""
        more += " " + S["note"] if S.get("note") else ""
        log(f"{'PASS' if good else 'FAIL'} {el():5.1f}s {name}{more}" + ("" if good else f" | {json.dumps(S['p'])[:500]} {url()[-40:]} {[m[:70] for m in S['msgs']][-5:]} {why}"))
        if S["i"] == 0: log("   converter uses:", S["codecs"])
        step()


def beat():
    now = time.time()
    if S["beat"] and S["i"] > 1 and now - S["beat"] > S["gap"]: S["gap"], S["gap_in"] = now - S["beat"], STEPS[min(S["i"], len(STEPS) - 1)][0]
    S["beat"] = now


def watch():
    """What Anki was doing while its window was frozen for over a second (main thread first, then the other busy threads)."""
    main, seen = threading.main_thread().ident, 0
    while True:
        time.sleep(.4)
        late = time.time() - S["beat"]
        if not S["beat"] or S["i"] < 2 or late < 1 or S["beat"] == seen: continue
        seen, lines = S["beat"], []
        for ident, fr in sys._current_frames().items():
            if ident == threading.get_ident(): continue
            st = [f"{os.path.basename(f.filename)}:{f.lineno} {f.name}" for f in traceback.extract_stack(fr)][-7:]
            if ident == main or not any(w in st[-1] for w in ("wait", "select", "accept", "readinto", "_worker")):
                lines.append(("MAIN " if ident == main else "     ") + " < ".join(reversed(st)))
        log(f"   freeze in: {STEPS[min(S['i'], len(STEPS) - 1)][0]}\n      " + "\n      ".join(sorted(lines, reverse=True)[:5]))

def opened():
    m, c = mw.col.models.by_name("Basic"), mw.col
    for i in range(1, 8):
        n = c.new_note(m)
        n["Front"], n["Back"] = f"Test card {i}", f"Answer {i}"
        c.add_note(n, 1)
    B().save(quality="720", volume=30, on=False, queue=[], repeat="off", end_mode="upnext")
    c.decks.select(1)
    mw.setGeometry(40, 60, 1300, 800)
    mw.moveToState("review")
    S["t0"] = time.time()
    tick.start(250)
    pulse.start(20)


def message(handled, m, ctx):
    if m.startswith("backdrop:"): S["msgs"].append(m[9:])
    return handled


if OUT:
    tick, pulse = QTimer(mw), QTimer(mw)
    threading.Thread(target=watch, daemon=True).start()
    tick.timeout.connect(on_tick)
    pulse.timeout.connect(beat)
    if os.environ.get("BACKDROP_AUDIT_TRACE"):
        tr = QTimer(mw); tr.timeout.connect(trace); tr.start(1000)
        gui_hooks.profile_did_open.append(keep_converter_logs)
    gui_hooks.webview_did_receive_js_message.append(message)
    gui_hooks.webview_will_set_content.append(lambda w, c: setattr(w, "head", HOOK + w.head))
    gui_hooks.profile_did_open.append(lambda: Q(1500, opened))
