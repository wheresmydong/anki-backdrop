"""Check link parsing without Anki: python3 tests/test_source.py"""
import os, sys, types

for name in ["aqt", "aqt.overview", "aqt.qt", "aqt.reviewer", "aqt.utils"]:
    sys.modules[name] = types.ModuleType(name)
aqt = sys.modules["aqt"]
aqt.gui_hooks = types.SimpleNamespace()
aqt.mw = types.SimpleNamespace(addonManager=types.SimpleNamespace(
    addonFromModule=lambda n: "backdrop_video", setWebExports=lambda *a: None, getConfig=lambda n: None))
aqt.mw.taskman = types.SimpleNamespace(run_in_background=lambda *a, **k: None)  # background work: not run here
sys.modules["aqt.overview"].Overview = sys.modules["aqt.reviewer"].Reviewer = object
sys.modules["aqt.utils"].tooltip = lambda *a, **k: None
sys.modules["aqt.utils"].askUser = lambda *a, **k: False
for n in "QCheckBox QComboBox QDialog QFormLayout QHBoxLayout QLabel QLineEdit QPushButton QSlider Qt QVBoxLayout".split():
    setattr(sys.modules["aqt.qt"], n, object)

pkg_dir = os.path.join(os.path.dirname(__file__), "..", "backdrop_video")
sys.path.insert(0, pkg_dir)
import live
pkg = types.ModuleType("backdrop_video")
pkg.__path__ = [pkg_dir]
pkg.live = live
sys.modules["backdrop_video"] = pkg
sys.modules["backdrop_video.live"] = live
import backdrop_video.spotify as spotify
pkg.spotify = spotify
code = open(os.path.join(os.path.dirname(__file__), "..", "backdrop_video", "__init__.py")).read()
ns = {"__name__": "backdrop_video", "__package__": "backdrop_video", "__file__": "x/__init__.py"}
exec(code.split("class BackdropDialog")[0], ns)
source = ns["source"]

for url, kind in {
    "https://www.youtube.com/watch?v=jfKfPfyJRdk": "youtube",
    "youtu.be/jfKfPfyJRdk?t=30": "youtube",
    "https://www.youtube.com/live/jfKfPfyJRdk": "youtube",
    "https://www.youtube.com/playlist?list=PL123abc": "youtube",
    "https://example.com/rain.mp4": "video",
    "https://vimeo.com/123": "page",
}.items():
    assert source(url, 0)["kind"] == kind, url
assert "list=PL123abc" in source("https://www.youtube.com/playlist?list=PL123abc", 0)["src"]
assert "playlist=" not in source("youtu.be/jfKfPfyJRdk", 0)["src"]  # loop param breaks live streams
assert "&start=42" in source("youtu.be/jfKfPfyJRdk", 42)["src"]
assert source("javascript:alert(1)", 0)["src"].startswith("https://")
assert "<\\/script>" in ns["start_js"]({"src": "</script>"})
assert "autoplay=0" in source("youtu.be/jfKfPfyJRdk", 0, paused=True)["src"]

# Panel messages come from the page, so bad values must be dropped, not saved.
store = {}
aqt.mw.addonManager.getConfig = lambda n: dict(store)
aqt.mw.addonManager.writeConfig = lambda n, c: store.update(c)
aqt.mw.state = "deckBrowser"
ns["apply"]({"strength": 250, "plate_opacity": -10, "true_transparency": True, "volume": "50", "panel": 1, "picture": False, "evil": True, "quality": "720"})
assert store["strength"] == 100 and store["plate_opacity"] == 0 and store["true_transparency"] is True and store["volume"] == 50 and store["panel"] is False and store["quality"] == "720" and "evil" not in store
assert ns["conf"]()["auto_scale"] is True and ns["state"](True)["auto_scale"] is True
ns["apply"]({"auto_scale": False})
assert store["auto_scale"] is False and ns["state"](True)["auto_scale"] is False
ns["apply"]({"auto_scale": "yes"})
assert store["auto_scale"] is False
ns["apply"]({"auto_scale": True})
assert store["auto_scale"] is True
ns["apply"]({"quality": "999", "volume": float("nan"), "true_transparency": "yes", "strength": 42})
assert store["quality"] == "720" and store["strength"] == 42 and store["volume"] == 50 and store["true_transparency"] is True
for i in range(7):
    ns["apply"]({"url": f"youtu.be/aaaaaaaaaa{i}"})
assert len(store["recent"]) == 5 and store["recent"][0]["url"] == "youtu.be/aaaaaaaaaa6" and store["on"]
ns["apply"]({"paused": True})
ns["apply"]({"url": "youtu.be/aaaaaaaaaa3"})  # picking a recent video moves it to the top and plays it
assert store["recent"][0]["url"] == "youtu.be/aaaaaaaaaa3" and len(store["recent"]) == 5 and not store["paused"]
store.update(url="youtu.be/old", title="Old", recent=[])  # a link saved before the recent list existed
ns["apply"]({"url": "youtu.be/aaaaaaaaaa4"})
assert store["recent"] == [{"url": "youtu.be/aaaaaaaaaa4", "title": ""}, {"url": "youtu.be/old", "title": "Old"}], store["recent"]
ns["apply"]({"url": "youtu.be/aaaaaaaaaa3"})
# A found live stream replaces the YouTube embed with the local converted stream.
live._links["youtu.be/aaaaaaaaaa3"] = "id"
live.address = lambda link: "http://127.0.0.1:1/t/0.webm"
st = ns["state"](True)
assert st["kind"] == "video" and st["live"] and st["src"].endswith(".webm"), st
assert live.convert_cmd("v", "a")[-1] == "--audio-file=a"
cmd0 = live.convert_cmd("v", None)
assert "--no-ocopy-metadata" in cmd0 and "--ofopts=live=1,cluster_time_limit=1000,fflags=+flush_packets,max_interleave_delta=500000" in cmd0, cmd0
hdr_cmd = live.convert_cmd("v", None, {"User-Agent": "UA", "Referer": "https://r.example/", "Cookie": "a=1", "Bad": "x\ny"})
assert "--user-agent=UA" in hdr_cmd and "--referrer=https://r.example/" in hdr_cmd
assert "--http-header-fields-append=Cookie: a=1" in hdr_cmd and not any("Bad" in c for c in hdr_cmd)
# Mac mpv has VP8 + Opus; Windows mpv (anki_audio 0.2.3) only AV1 + FFmpeg's own Vorbis.
mac = live.pick_codecs("  --ovc=libvpx           libvpx VP8\n  --ovc=libvpx-vp9  libvpx VP9\n", "  --oac=libopus  libopus\n")
assert "--ovc=libvpx" in mac and "--oac=libopus" in mac and "--oacopts=frame_duration=20" in mac, mac
assert any("lag-in-frames=0" in c and "error-resilient=1" in c for c in mac), mac
win = live.pick_codecs("  --ovc=libaom-av1  libaom AV1\n  --ovc=libx264 x\n", "  --oac=vorbis  Vorbis\n")
assert "--ovc=libaom-av1" in win and "--oac=opus" in win and "--oac=vorbis" not in win, win
# AV1 (Windows) goes out as a streamed MP4: in a streamed WebM mpv stops after one frame. VP8 (Mac) stays WebM.
assert "--of=mp4" in live.container(win) and "delay_moov" in live.container(win)[1], live.container(win)
assert "--of=webm" in live.container(mac) and live.container([])[0] == "--of=webm"
assert "min(ih,720)" in " ".join(live.pick_codecs("  --ovc=libvpx           x\n", "", "720")) and "min(iw,720)" in " ".join(live.pick_codecs("  --ovc=libvpx           x\n", "", "720"))
assert "min(ih,720)" in " ".join(live.pick_codecs("  --ovc=libaom-av1  x\n", "", "720"))
assert "min(ih,2160)" in " ".join(live.pick_codecs("  --ovc=libvpx           x\n", "", "2160"))
assert "fps=30" in " ".join(live.pick_codecs("  --ovc=libvpx           x\n", "", "480", max_fps=30))
assert live.adaptive_fps(1, "--ovc=libvpx ") == 30 and live.adaptive_fps(3, "--ovc=libvpx ") == 30  # measured 2026-12-09
assert live.adaptive_fps(3, "--ovc=libvpx ", multi_fps=60) == 60 and live.adaptive_fps(3, "--ovc=libvpx ", multi_fps=0) == 0
assert "Auto:" in live.effective_note("auto", 1) and "uncapped fps" in live.effective_note("auto", 3, multi_fps=0)
assert live.effective_note("2160", 1) == "Max" and live.effective_note("2160", 1, fps_list=[30]) == "Max, 30 fps"
assert "min(ih,720)" in " ".join(live.pick_codecs("  --ovc=libvpx           x\n", "", "auto"))  # Auto converts at 720p
assert live.effective_note("1080", 2, fps_list=[30, 60]) == "1080p, 30–60 fps"
assert "source fps" not in live.effective_note("2160", 1) and "source fps" not in live.effective_note("auto", 3, multi_fps=0)
ns["on_js_message"]((False, None), 'backdrop:fps:{"url":"youtu.be/aaaaaaaaaa3","fps":60}', None)
assert live.stream_fps("youtu.be/aaaaaaaaaa3") == 60
live.forget("youtu.be/aaaaaaaaaa3")
assert live.stream_fps("youtu.be/aaaaaaaaaa3") is None
assert "--hwdec=auto-safe" in live.convert_cmd("v", None)
assert "--hr-seek=no" in live.convert_cmd("v", None, start=30) and "--hr-seek=no" not in live.convert_cmd("v", None)
assert "threads=4" in " ".join(live.pick_codecs("  --ovc=libvpx           x\n", "", "1440"))
assert "--ovc=libvpx" not in live.pick_codecs("  --ovc=libvpx-vp9  x\n", "") and live.pick_codecs("--ovc=libx264", "") == []
# Channel /live pages and Twitch are worth a stream lookup; ordinary pages are not.
calls = []
orig_go_live = ns["go_live"]
ns["go_live"] = lambda url, quiet=False: calls.append((url, quiet))
os_path_exists = ns["os"].path.exists
ns["os"].path.exists = lambda p: False  # helper not downloaded yet
store.pop("urls", None)  # simulate legacy config with only "url"
store["url"] = "https://www.twitch.tv/somechannel"
assert ns["state"](True)["src"] == "about:blank"  # Twitch refuses framing; blank until the stream is found
ns["try_live"](ns["state"](True))
store["url"] = "https://example.com/"
ns["try_live"](ns["state"](True))
store["url"] = "https://example.com/live.m3u8"
assert ns["state"](True)["src"] == "about:blank"  # raw .m3u8 waits for mpv conversion instead of downloading in iframe
ns["try_live"](ns["state"](True))
ns["os"].path.exists = os_path_exists
assert len(calls) == 2 and calls[0][1] is False and calls[1][0] == "https://example.com/live.m3u8", calls
# Explicit Play/URL paste asks for yt-dlp even on general pages.
store["url"] = "https://vimeo.com/123"
ns["try_live"]({"on": True, "kind": "page", "src": "https://vimeo.com/123"}, prompt_if_missing=True)
assert len(calls) == 3 and calls[2] == ("https://vimeo.com/123", True), calls
# register_direct wires .m3u8/.mp4 directly through mpv without yt-dlp.
live.codecs = lambda q="auto": ["--ovc=libvpx"]
live.shutil.which = lambda c: "/usr/bin/mpv"
assert live.register_direct("https://example.com/live.m3u8", "720") == ""
assert live.ready("https://example.com/live.m3u8") and live.address("https://example.com/live.m3u8").endswith(".webm")
live.forget("https://example.com/live.m3u8")
# A page a quiet lookup found no stream on isn't looked up again on every page.
store["url"] = "https://example.com/"
ns["_not_live"].add(store["url"])
ns["try_live"]({"on": True, "kind": "page", "src": "https://example.com/"})
assert len(calls) == 3, calls
store["chat"] = True  # a key an older version saved
assert "chat" not in ns["conf"]()
# Copied http(s) links are offered in the panel; bare non-video paths and plain text are not.
clip = []
ns["mw"].app = types.SimpleNamespace(clipboard=lambda: types.SimpleNamespace(text=lambda: clip[-1]))
clip.append("https://www.twitch.tv/somechannel")
assert ns["clipboard_link"]() == clip[-1]
clip.append("https://example.com/page")
assert ns["clipboard_link"]() == clip[-1]
clip.append("example.com/page")
assert ns["clipboard_link"]() == ""
clip.append("just plain text")
assert ns["clipboard_link"]() == ""
# Whitespace-only URL doesn't trigger refresh or save.
calls_ref = []
orig_refresh = ns["refresh"]
ns["refresh"] = lambda: calls_ref.append(1)
ns["apply"]({"url": "   "})
assert calls_ref == []
ns["refresh"] = orig_refresh
# Position saves on leaving review/overview and after >=30s advance.
ns["on_js_message"]((False, None), "backdrop:time:45", None)
assert store.get("time") == 45
ns["on_js_message"]((False, None), "backdrop:time:50", None)
assert store.get("time") == 45  # <30s change waits
ns["on_state_will_change"]("deckBrowser", "review")
assert store.get("time") == 50
# download_helper clears yt_dlp.* submodules cleanly.
sys.modules["yt_dlp"] = types.ModuleType("yt_dlp")
sys.modules["yt_dlp.utils"] = types.ModuleType("yt_dlp.utils")
import tempfile, io, zipfile
with tempfile.TemporaryDirectory() as td:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("yt_dlp/__init__.py", "")
    orig_urlopen = live.urllib.request.urlopen
    live.urllib.request.urlopen = lambda *a, **k: io.BytesIO(buf.getvalue())
    try:
        live.download_helper(td)
    finally:
        live.urllib.request.urlopen = orig_urlopen
assert "yt_dlp" not in sys.modules and "yt_dlp.utils" not in sys.modules
# Multi-stream up to 4: add_url, cap at 4, mute per slot, remove_url, and fallback to single.
store.clear()
ns["apply"]({"url": "https://example.com/1.webm"})
assert ns["apply"] or True
for u in ["https://example.com/2.webm", "https://example.com/3.webm", "https://example.com/4.webm", "https://example.com/5.webm"]:
    ns["apply"]({"add_url": u})
st4 = ns["state"](True)
assert len(st4["urls"]) == 4 and len(st4["streams"]) == 4 and st4["urls"][-1] == "https://example.com/4.webm", st4
ns["apply"]({"muted": ["https://example.com/2.webm", "https://not-active.webm"]})
assert ns["state"](True)["muted"] == ["https://example.com/2.webm"]
ns["apply"]({"remove_url": "https://example.com/1.webm"})
st3 = ns["state"](True)
assert st3["urls"] == ["https://example.com/2.webm", "https://example.com/3.webm", "https://example.com/4.webm"] and st3["url"] == "https://example.com/2.webm", st3
# Deleting from recent works (including current url when off), and removing the last active stream clears url/on cleanly.
ns["apply"]({"forget_recent": "https://example.com/1.webm"})
assert all(r["url"] != "https://example.com/1.webm" for r in ns["conf"]()["recent"])
for u in list(st3["urls"]):
    ns["apply"]({"remove_url": u})
assert not ns["conf"]()["on"] and ns["conf"]()["url"] == "" and ns["conf"]()["urls"] == []
ns["apply"]({"url": "https://example.com/off-recent.webm"})
ns["apply"]({"on": False})
ns["apply"]({"forget_recent": "https://example.com/off-recent.webm"})
assert ns["conf"]()["url"] == "" and all(r["url"] != "https://example.com/off-recent.webm" for r in ns["conf"]()["recent"])
# Break Zone stays on the card screen (no page reload, so videos keep playing): the answer buttons hide,
# Pomodoro Bar is paused and resumed directly, and the card's timer restarts when the break ends.
moves, calls = [], []
ns["mw"].state = "review"
ns["mw"].moveToState = lambda s: (moves.append(s), setattr(ns["mw"], "state", s))
bottom_web = types.SimpleNamespace(visible=True, setVisible=lambda v: setattr(bottom_web, "visible", v))
card = types.SimpleNamespace(start_timer=lambda: calls.append("timer"))
ns["mw"].reviewer = types.SimpleNamespace(bottom=types.SimpleNamespace(web=bottom_web), card=card)
ns["refresh"] = lambda *a, **k: None
fake_pb = types.ModuleType("239058710")
fake_pb.__file__ = "/addons21/239058710/__init__.py"
fake_pb._resting = True
fake_pb._completed = False
fake_pb._rest_duration_seconds = lambda: 300
fake_pb._rest_elapsed = lambda: 60
fake_pb._pause_for_review_exit = lambda: calls.append("pomo-pause")
fake_pb._on_state_did_change = lambda new, old: calls.append(f"pomo-{old}->{new}")
sys.modules["239058710"] = fake_pb
try:
    ns["on_js_message"]((False, None), "backdrop:break:1", None)
    binfo = ns["state"](False)["break_info"]
    assert moves == [] and binfo["active"] and binfo["rest_left"] == 240, (moves, binfo)
    assert bottom_web.visible is False and calls == ["pomo-pause"], calls
    ns["on_js_message"]((False, None), "backdrop:break:0", None)
    assert moves == [] and not ns["state"](False)["break_info"]["active"]
    assert bottom_web.visible is True and calls == ["pomo-pause", "timer", "pomo-overview->review"], calls
    # Anki's auto advance is paused for the break (it would answer the hidden card) and comes back after.
    rv = ns["mw"].reviewer
    rv.auto_advance_enabled = True
    rv._clear_auto_advance_timers = lambda: calls.append("aa-clear")
    rv.auto_advance_if_enabled = lambda: calls.append("aa-resume")
    calls.clear()
    ns["on_js_message"]((False, None), "backdrop:break:1", None)
    assert rv.auto_advance_enabled is False and "aa-clear" in calls, calls
    ns["on_js_message"]((False, None), "backdrop:break:0", None)
    assert rv.auto_advance_enabled is True and calls[-3:] == ["aa-resume", "timer", "pomo-overview->review"], calls
    rv.auto_advance_enabled = False
    # Leaving the screen during a break ends it and brings the buttons back.
    ns["on_js_message"]((False, None), "backdrop:break:1", None)
    ns["on_state_will_change"]("deckBrowser", "review")
    assert bottom_web.visible is True and not ns["_break_mode"]
finally:
    sys.modules.pop("239058710", None)
# A countdown break: pick 5/10/15/20/30 minutes (0 = count up); anything else is ignored.
ns["mw"].state = "overview"
ns["apply"]({"break_minutes": 10})
ns["apply"]({"break_minutes": 7})
ns["apply"]({"break_minutes": True})
assert ns["conf"]()["break_minutes"] == 10
ns["_quick"] = (0.0, None)
ns["on_js_message"]((False, None), "backdrop:break:1", None)
bi = ns["state"](False)["break_info"]
assert bi["minutes"] == 10 and bi["left"] == 600, bi
# Picking a length mid-break counts down from that moment, not from when the break began.
ns["_break_started"] -= 180; ns["_countdown_from"] -= 180  # 3 minutes into the break
assert ns["state"](False)["break_info"]["left"] == 420
ns["apply"]({"break_minutes": 5})
ns["_quick"] = (0.0, None)
bi = ns["state"](False)["break_info"]
assert bi["minutes"] == 5 and bi["left"] == 300 and bi["elapsed"] >= 180, bi
ns["apply"]({"break_minutes": 10})
ns["on_js_message"]((False, None), "backdrop:break:0", None)
ns["apply"]({"break_minutes": 0})
generic_pb = types.ModuleType("pb_generic")
generic_pb.__file__ = "/addons21/999999/__init__.py"
generic_pb.is_resting = lambda: True
generic_pb.rest_remaining = lambda: 90
sys.modules["pb_generic"] = generic_pb
try:
    ns["on_js_message"]((False, None), "backdrop:break:1", None)
    assert ns["state"](False)["break_info"]["rest_left"] == 90
    ns["on_js_message"]((False, None), "backdrop:break:0", None)
finally:
    sys.modules.pop("pb_generic", None)
# Incompatible live stream prompt: declining once still asks on a different URL unless "Don't show this again" is saved.
ns["go_live"] = orig_go_live
asked = []
orig_ver = sys.version_info
sys.version_info = (3, 12, 0)
ns["os"].path.exists = lambda p: False
ns["_ask_download_helper"] = lambda *a: (asked.append(1) or False, False)
ns["_later"] = lambda fn: fn()  # the question waits for the screen in Anki; here it runs at once
store["urls"] = [f"https://www.twitch.tv/stream{i}" for i in range(1, 5)]  # only playing links are asked about
try:
    ns["go_live"]("https://www.twitch.tv/stream1")
    ns["go_live"]("https://www.twitch.tv/stream1")  # same URL suppressed this session until replayed
    ns["go_live"]("https://www.twitch.tv/stream2")  # different stream still asks
    assert len(asked) == 2, asked
    ns["_ask_download_helper"] = lambda *a: (asked.append(2) or False, True)  # check "Don't show this again"
    ns["go_live"]("https://www.twitch.tv/stream3")
    ns["go_live"]("https://www.twitch.tv/stream4")  # now globally suppressed
    assert len(asked) == 3 and ns["conf"]()["suppress_ytdlp_prompt"] is True, asked
    # The question never opens while a page is being built, and only one shows at a time.
    store["suppress_ytdlp_prompt"] = False
    ns["_declined_urls"].clear()
    pending, asked2 = [], []
    ns["_later"] = pending.append
    ns["_ask_download_helper"] = lambda why: (asked2.append(why) or True, False)
    ns["go_live"]("https://www.twitch.tv/stream1")
    ns["go_live"]("https://www.twitch.tv/stream2")
    assert len(pending) == 1 and not asked2
    pending[0]()
    assert len(asked2) == 1 and "live streams from twitch.tv" in asked2[0] and "https://www.twitch.tv/stream1" in ns["_looking"], asked2
    ns["_looking"].clear()
finally:
    sys.version_info = orig_ver
    ns["os"].path.exists = os_path_exists
# Flat Favorites: toggle/add (dedupe), title sync, play_urls (cap at 4), remove, lossless migration from legacy folders, and Browse start URL.
store.clear()
ns["apply"]({"toggle_favorite": {"url": "https://example.com/a.webm", "title": "Track A"}})
ns["add_favorite"]("https://example.com/a.webm", "Dup")  # no duplicate
ns["apply"]({"toggle_favorite": {"url": "https://example.com/b.webm", "title": ""}})
favs = ns["state"](True)["favorites"]
assert len(favs) == 2 and favs[0]["url"] == "https://example.com/b.webm" and favs[1]["title"] == "Track A", favs
ns["set_title"]("Track B", "https://example.com/b.webm")
assert ns["state"](True)["favorites"][0]["title"] == "Track B"
ns["apply"]({"play_urls": ["https://example.com/a.webm", "https://example.com/b.webm", "https://example.com/c.webm", "https://example.com/d.webm", "https://example.com/e.webm"]})
st_multi = ns["state"](True)
assert st_multi["on"] and len(st_multi["urls"]) == 4 and st_multi["urls"][0] == "https://example.com/a.webm", st_multi
ns["apply"]({"remove_favorite": "https://example.com/a.webm"})
assert [it["url"] for it in ns["state"](True)["favorites"]] == ["https://example.com/b.webm"]
# Regression: playing a video and closing it with X (remove_url) or turning off NEVER deletes Favorites.
ns["apply"]({"url": "https://example.com/play-then-close.webm"})
ns["apply"]({"remove_url": "https://example.com/play-then-close.webm"})
assert [it["url"] for it in ns["state"](True)["favorites"]] == ["https://example.com/b.webm"]
# Lossless migration from legacy folders config into flat favorites (deduped by URL),
# including Anki's real getConfig() merge where favorites defaults to [] alongside legacy folders!
store.clear()
store["favorites"] = []
store["folders"] = [
    {"name": "Lofi", "items": [{"url": "https://example.com/m1.webm", "title": "M1"}, {"url": "https://example.com/m2.webm", "title": "M2"}]},
    {"name": "Chill", "items": [{"url": "https://example.com/m2.webm", "title": "Dup"}, {"url": "https://example.com/m3.webm", "title": "M3"}]},
]
migrated = ns["conf"]()["favorites"]
assert [it["url"] for it in migrated] == ["https://example.com/m1.webm", "https://example.com/m2.webm", "https://example.com/m3.webm"], migrated
assert migrated[1]["title"] == "M2"
store.clear()
# Browse start URL avoids reopening an already-playing video and falls back to that site's home page.
ns["_last_browse_url"] = "https://www.twitch.tv/lofi_channel"
store.update(on=True, url="https://www.twitch.tv/lofi_channel", urls=["https://www.twitch.tv/lofi_channel"])
assert ns["_browse_start_url"]() == "https://www.twitch.tv/", ns["_browse_start_url"]()
store.update(on=False)
assert ns["_browse_start_url"]() == "https://www.twitch.tv/lofi_channel", ns["_browse_start_url"]()
# Per-slot timestamps persist independently across multi-view videos.
ns["apply"]({"play_urls": ["https://youtu.be/aaaaaaaaaa1", "https://youtu.be/aaaaaaaaaa2"]})
ns["on_js_message"]((False, None), 'backdrop:slot_time:{"url":"https://youtu.be/aaaaaaaaaa1","time":120}', None)
ns["on_js_message"]((False, None), 'backdrop:slot_time:{"url":"https://youtu.be/aaaaaaaaaa2","time":345}', None)
st_times = ns["state"](True)
assert "&start=120" in st_times["streams"][0]["src"] and "&start=345" in st_times["streams"][1]["src"], st_times["streams"]
# Live status: yt-dlp answers and errors -> green/red/none, cached for a few minutes.
import time as _t
assert live.classify({"is_live": True}) == "live"
assert live.classify({"live_status": "was_live"}) == ""  # a recording of a finished broadcast plays like a video
assert live.classify({"live_status": "is_upcoming"}) == "offline"
assert live.classify({"live_status": "not_live", "duration": 300}) == ""
assert live.classify(Exception("ERROR: [twitch:stream] lofi: The channel is not currently live")) == "offline"
assert live.classify(Exception("ERROR: Stream is currently offline")) == "offline"
assert live.classify(Exception("HTTP Error 404: Not Found")) == ""
live._status["https://www.twitch.tv/lofi_channel"] = ("live", _t.time())
live._status["https://example.com/live"] = ("offline", _t.time() - live.LIVE_TTL - 5)  # stale
assert live.cached_status("https://www.twitch.tv/lofi_channel") == "live"
assert live.cached_status("https://example.com/live") is None
store.setdefault("recent", []).insert(0, {"url": "https://www.twitch.tv/lofi_channel", "title": "Lofi", "time": 0})
assert ns["state"](True)["live_status"].get("https://www.twitch.tv/lofi_channel") == "live", ns["state"](True)["live_status"]
# A converted normal video (not live) restarts at the saved time, so it can be skipped/scrubbed like YouTube.
vlink = "https://vimeo.com/123456"
live._links[vlink] = "sidv"
live._meta[vlink] = {"vod": True, "duration": 600}
spec = ns["_stream_spec"](vlink, 42, False)
assert spec["vod"] is True and spec["duration"] == 600 and spec["src"].endswith(".webm?start=42"), spec
assert "?start" not in ns["_stream_spec"](vlink, 0, False)["src"]
live._meta[vlink] = {"vod": False}
assert "vod" not in ns["_stream_spec"](vlink, 42, False)
# The card page reports where the keyboard is, for Hold-P inside websites.
ns["on_js_message"]((False, None), "backdrop:focus:frame", None)
assert ns["_web_focus"] == "frame"
ns["on_js_message"]((False, None), "backdrop:focus:bogus", None)
assert ns["_web_focus"] == ""
# Only web addresses reach mpv; only saved links get live lookups.
for bad in ("file:///etc/passwd", "--script=x.lua", "lavfi://color"):
    try:
        live._store_stream("https://x.example/", bad, None, {}, "auto")
        raise AssertionError(bad)
    except ValueError:
        pass
assert "https://www.twitch.tv/lofi_channel" in ns["_saved_links"](store)
assert "https://evil.example/" not in ns["_saved_links"](store)
# Frame-rate picker: saved choice, older numbers, the converter cap and the status line.
assert ns["_fps_choice"]({"multi_fps": "auto"}) == "auto" and ns["_fps_choice"]({"multi_fps": 24}) == "24"
assert ns["_fps_choice"]({"multi_fps": 60}) == "0" and ns["_fps_choice"]({"multi_fps": 50}) == "45" and ns["_fps_choice"]({"multi_fps": "x"}) == "auto"
assert live.adaptive_fps(1, "", multi_fps="15") == 15 and live.adaptive_fps(1, "", multi_fps="0") == 0
assert live._vf_scale(720, 24) == "--vf=lavfi=[fps=fps=24:round=near:eof_action=pass,scale='if(gte(iw,ih),-2,min(iw,720))':'if(gte(iw,ih),min(ih,720),-2)']", live._vf_scale(720, 24)
assert live.effective_note("720", 1, multi_fps=24) == "720p, up to 24 fps", live.effective_note("720", 1, multi_fps=24)
assert live.effective_note("720", 1, multi_fps=0) == "720p, uncapped fps"
assert live.effective_note("720", 1) == "720p"
store["multi_fps"] = 30
assert ns["state"](True)["fps"] == "30"
store["multi_fps"] = "auto"
# Audit fixes: direct files are keyed by the saved link; status line uses the converter's frame rate; quick config.
live._ensure_mpv = lambda q="auto": "auto"
live.address = lambda link: "http://127.0.0.1:1/t/x.webm"
# A video whose length yt-dlp doesn't give (some album sites, plain .mp4) asks mpv, so the position slider shows.
ran = []
real_run = live.subprocess.run
live.subprocess.run = lambda args, **k: ran.append(args) or types.SimpleNamespace(stdout="BDDUR=598.541\n")
assert live.probe_duration("https://v.example.com/a.mp4", {"Referer": "https://x/", "User-Agent": "UA", "Cookie": "a=1"}) == 598.541
assert "--referrer=https://x/" in ran[0] and "--user-agent=UA" in ran[0] and "--http-header-fields=Cookie: a=1" in ran[0]
assert ran[0][-2:] == ["--", "https://v.example.com/a.mp4"]
live.register_direct("example.com/clip.mp4", video="https://example.com/clip.mp4")
assert live.vod("example.com/clip.mp4") == {"vod": True, "duration": 598.541}
live.subprocess.run = lambda args, **k: types.SimpleNamespace(stdout="")
assert live.probe_duration("https://v.example.com/a.mp4") == 0.0
live.subprocess.run = real_run
# Albums: every video is kept, the panel steps through them (wrapping), and a new lookup keeps the place.
def _ic(link):
    a = live.album(link)
    return {k: a[k] for k in ("index", "count")} if a else {}
items = [("https://v.example.com/%d.mp4" % i, None, {}, 30, 60.0 + i) for i in range(3)]
live._album["alb"] = {"items": items, "q": "auto", "fps_cap": 0}
live._album_pos["alb"] = 0
assert _ic("alb") == {"index": 0, "count": 3}
assert live.album_step("alb", -1) is True and live.album("alb")["index"] == 2
assert live._streams[live._links["alb"]][0] == "https://v.example.com/2.mp4" and live.vod("alb")["duration"] == 62.0
assert live.album_step("alb", 1) and live.album("alb")["index"] == 0
# Shuffle (any album): a new order starting with the video playing now; Skip/Previous follow it; off = own order.
live._album_pos["alb"] = 1
assert live.album_set_shuffle("alb", True) and live._album_order["alb"][0] == 1 and live.album("alb")["shuffle"]
assert live.album("alb")["index"] == 0 and live.album("alb")["item"] == 1
order = live._album_order["alb"]
assert live.album("alb")["next"] == order[1] + 1
assert live.album_step("alb", 1) and live._album_pos["alb"] == order[1] and live.album("alb")["index"] == 1
assert live.album_step("alb", 1) and live._album_pos["alb"] == order[2] and live.album("alb")["index"] == 2
assert live.album_step("alb", 1) and live._album_pos["alb"] == order[0]  # wraps in the shuffled order
assert live.album_step("alb", -1) and live._album_pos["alb"] == order[2]
assert live.album_set_shuffle("alb", False) and live.album("alb")["shuffle"] is False
assert live.album("alb")["index"] == order[2] and live.album("alb")["next"] == (order[2] + 1) % 3 + 1
assert live.album_set_shuffle("none", True) is False
# The corner queue lists what's still to come in play order (titles, else "Video N"); click, drag and × work.
live._album["alb"]["titles"] = ["First", "", "Third"]
live._album_pos["alb"] = 0
assert live.album_upcoming("alb") == [{"index": 0, "title": "Video 2"}, {"index": 1, "title": "Third"}]
assert live.album_move("alb", 1, 0) and [x["title"] for x in live.album_upcoming("alb")] == ["Third", "Video 2"]
assert live.album("alb")["next"] == 3 and live.album("alb")["shuffle"] is False
assert live.album_step("alb", 1) and live._album_pos["alb"] == 2  # Skip follows the new order
assert live.album_step("alb", 1) and live._album_pos["alb"] == 1
live._album_pos["alb"] = 0
assert live.album_remove("alb", 0) and [x["title"] for x in live.album_upcoming("alb")] == ["Video 2"]
assert live.album("alb")["count"] == 2 and live.album_remove("alb", 0) is False  # never empties the album
assert live.album_move("alb", 0, 5) is False and live.album_upcoming("nope") == []
live.forget("alb")
assert "alb" not in live._album_order  # edits last one play-through
assert live.album("alb") == {} and live.album_step("alb", 1) is False and live._album_pos["alb"] == 0  # kept
live._album_pos["alb"] = 0
# find() keeps each album video once (some pages list a video twice).
class _FakeYDL:
    def __init__(self, opts): pass
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def extract_info(self, link, download=False):
        return {"title": "Alb", "entries": [{"url": "file:///etc/passwd", "title": "x"}] + [{"url": "https://v.example.com/" + n, "duration": 9, "title": "Alb (%d)" % i} for i, n in enumerate(["a.mp4", "a.mp4", "b.mp4", "b.mp4?t=9", "c.mp4"])]}
if sys.version_info >= (3, 10):  # find() needs the Python Anki ships
    sys.modules["yt_dlp"] = types.SimpleNamespace(YoutubeDL=_FakeYDL)
    live._album_pos.pop("https://alb.example/a", None)
    assert live.find(".", "https://alb.example/a") == "Alb"
    assert _ic("https://alb.example/a") == {"index": 0, "count": 3}, _ic("https://alb.example/a")
    assert [it[0][-5:] for it in live._album["https://alb.example/a"]["items"]] == ["a.mp4", "b.mp4", "c.mp4"]
    live.forget("https://alb.example/a")
    del sys.modules["yt_dlp"]

    # YouTube playlist fallback: flat playlist extraction + lazy per-track extraction, starting at v=, skipping private/broken tracks.
    assert live._yt_playlist_info("https://www.youtube.com/playlist?list=PLabc") == ("PLabc", "")
    assert live._yt_playlist_info("https://www.youtube.com/watch?v=vid2&list=PLabc") == ("PLabc", "vid2")
    assert live._yt_playlist_info("https://music.youtube.com/watch?v=vid1&list=PLm1") == ("PLm1", "vid1")
    assert live._yt_playlist_info("https://youtu.be/dQw4w9WgXcQ?list=PLs1") == ("PLs1", "dQw4w9WgXcQ")
    assert live._yt_playlist_info("https://www.youtube.com/watch?v=vid1") == ("", "")
    assert live._yt_playlist_info("https://example.com/watch?v=1&list=2") == ("", "")

    yt_calls = []
    class _FakeYTPlistYDL:
        def __init__(self, opts): self.opts = opts
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def extract_info(self, link, download=False):
            yt_calls.append((link, self.opts.get("noplaylist"), self.opts.get("extract_flat"), self.opts.get("playlistend")))
            if self.opts.get("extract_flat") == "in_playlist" and not self.opts.get("noplaylist"):
                if "empty" in link:
                    return {"title": "Empty", "entries": []}
                return {
                    "_type": "playlist",
                    "title": "Study Mix",
                    "entries": [
                        {"id": "priv1", "title": "[Private video]", "url": "https://www.youtube.com/watch?v=priv1"},
                        {"id": "vid1", "title": "Track 1", "url": "https://www.youtube.com/watch?v=vid1"},
                        {"id": "vid1", "title": "Track 1 dup", "url": "https://www.youtube.com/watch?v=vid1&t=5"},
                        {"id": "vid2", "title": "Track 2"},
                        {"id": "dead3", "title": "Track 3 (geo)", "url": "https://www.youtube.com/watch?v=dead3"},
                        {"id": "vid4", "title": "Track 4", "url": "https://www.youtube.com/watch?v=vid4"},
                    ],
                }
            if link == "https://vimeo.com/showcase/study":
                return {
                    "_type": "playlist",
                    "title": "Other Site Showcase",
                    "entries": [
                        {"_type": "url", "id": "v10", "ie_key": "Vimeo", "url": "https://vimeo.com/10"},
                        {"_type": "url", "id": "v10", "ie_key": "Vimeo", "url": "https://vimeo.com/10"},
                        {"_type": "url", "id": "v20", "ie_key": "Vimeo", "url": "https://vimeo.com/20"},
                    ],
                }
            if link.startswith("https://vimeo.com/"):
                vid = link.rsplit("/", 1)[-1]
                return {"url": f"https://cdn.example/vimeo-{vid}.webm", "duration": 90, "title": f"Vimeo {vid}"}
            if "dead3" in link:
                raise RuntimeError("Video unavailable")
            vid = link.split("v=", 1)[1].split("&", 1)[0]
            return {"url": f"https://cdn.example/{vid}.webm", "duration": 120, "title": f"Title {vid}"}

    sys.modules["yt_dlp"] = types.SimpleNamespace(YoutubeDL=_FakeYTPlistYDL)
    pl_link = "https://www.youtube.com/watch?v=vid2&list=PLstudy123"
    live._album_pos.pop(pl_link, None)
    pl_title = live.find(".", pl_link)
    assert pl_title == "Study Mix", pl_title
    # Only the requested starting video (vid2 -> index 1 after filtering [Private video] & duplicate vid1) was extracted eagerly.
    assert yt_calls == [
        (pl_link, False, "in_playlist", 200),
        ("https://www.youtube.com/watch?v=vid2", True, None, None),
    ], yt_calls
    assert _ic(pl_link) == {"index": 1, "count": 4}, _ic(pl_link)
    assert live._streams[live._links[pl_link]][0] == "https://cdn.example/vid2.webm"
    # Stepping forward from vid2 hits dead3 (unavailable) -> automatically skips to vid4 (index 3).
    assert live.album_step(pl_link, 1) is True
    assert _ic(pl_link) == {"index": 3, "count": 4}, _ic(pl_link)
    assert live._streams[live._links[pl_link]][0] == "https://cdn.example/vid4.webm"
    # Stepping forward from the last track (vid4) wraps cleanly back to Track 1 (vid1 -> index 0).
    assert live.album_step(pl_link, 1) is True
    assert _ic(pl_link) == {"index": 0, "count": 4}, _ic(pl_link)
    assert live._streams[live._links[pl_link]][0] == "https://cdn.example/vid1.webm"
    live.forget(pl_link)
    # YouTube auto-generated RD Mix caps at 30 instead of inflating with radio repeats.
    yt_calls.clear()
    rd_link = "https://www.youtube.com/watch?v=vid1&list=RDEMmix123"
    live._album_pos.pop(rd_link, None)
    assert live.find(".", rd_link) == "Study Mix"
    assert yt_calls[0] == (rd_link, False, "in_playlist", 30), yt_calls
    live.forget(rd_link)
    # Non-YouTube websites returning flat playlists (Vimeo, Bilibili, SoundCloud, etc.) also resolve lazily across all tracks.
    yt_calls.clear()
    other_pl = "https://vimeo.com/showcase/study"
    live._album_pos.pop(other_pl, None)
    assert live.find(".", other_pl) == "Other Site Showcase"
    assert _ic(other_pl) == {"index": 0, "count": 2}, _ic(other_pl)
    assert live.album_step(other_pl, 1) is True
    assert live._streams[live._links[other_pl]][0] == "https://cdn.example/vimeo-20.webm"
    live.forget(other_pl)
    # Unknown-fps variable-rate stream in Auto mode passes native timestamps (max_fps=0), whereas explicit FPS user choice caps it.
    live._play_item("vfr_live", ("https://stream.example/live.m3u8", None, {}, None, 0), "480", 45, is_live=True, explicit_fps=False)
    assert live._streams[live._links["vfr_live"]][4] == 0, live._streams[live._links["vfr_live"]]
    live._play_item("vfr_live", ("https://stream.example/live.m3u8", None, {}, None, 0), "480", 24, is_live=True, explicit_fps=True)
    assert live._streams[live._links["vfr_live"]][4] == 24, live._streams[live._links["vfr_live"]]
    live.forget("vfr_live")
    # Empty/broken playlist falls back cleanly to single-video noplaylist=True lookup.
    yt_calls.clear()
    empty_link = "https://www.youtube.com/watch?v=vid1&list=PLempty"
    assert live.find(".", empty_link) == "Title vid1"
    assert live.album(empty_link) == {}
    assert yt_calls[-1] == (empty_link, True, None, 200) or yt_calls[-1] == (empty_link, True, None, None), yt_calls
    live.forget(empty_link)
    del sys.modules["yt_dlp"]
assert live._video_key("https://V.example.com/a.mp4?token=1") == live._video_key("https://v.example.com/a.mp4?token=2")
assert live._video_key("https://v.example.com/watch?id=1") != live._video_key("https://v.example.com/watch?id=2")
assert live._video_key("https://v.example.com/AbC.mp4") != live._video_key("https://v.example.com/abc.mp4")  # file names keep case
# Album switches remember which video plays (a restart resumes it), and an ignored switch redraws the panel.
L = ns["live"]
L._album["https://alb.example/z"] = {"items": items, "q": "auto", "fps_cap": 0}
L._album_pos["https://alb.example/z"] = 0
ran_bg, redraws = [], []
ns["mw"].taskman = types.SimpleNamespace(run_in_background=lambda fn, done: ran_bg.append((fn, done)))
real_refresh, real_steps = ns["refresh"], L.album_step
ns["refresh"] = lambda *a, **k: redraws.append(1)
L.album_step = lambda link, step: L._album_pos.__setitem__(link, (L._album_pos[link] + step) % 3) or True
store.update(on=True, url="https://alb.example/z", urls=[], album_pos={"https://gone.example/": 4}, time=300)
ns["switch_album"]("https://alb.example/z", 1)
assert len(ran_bg) == 1
ns["switch_album"]("https://alb.example/z", 1)  # a second press while switching is ignored
assert len(ran_bg) == 1
fn, done = ran_bg[0]
done(types.SimpleNamespace(result=fn))
assert store["album_pos"] == {"https://alb.example/z": 1} and store["time"] == 0 and redraws, store
ns["switch_album"]("https://not-playing.example/", 1)
assert len(ran_bg) == 1 and len(redraws) == 2
ns["refresh"], L.album_step = real_refresh, real_steps
L._album.pop("https://alb.example/z")
assert live._entry_parts({"url": "https://a/b.mp4", "http_headers": {"Referer": "r"}, "duration": 5}) == ("https://a/b.mp4", None, {"Referer": "r"}, None, 5)
assert live.ready("example.com/clip.mp4") and live.vod("example.com/clip.mp4").get("vod") is True
assert live._streams[live._links["example.com/clip.mp4"]][0] == "https://example.com/clip.mp4"
live.forget("example.com/clip.mp4")
store["multi_fps"] = 50
assert ns["_fps_choice"](store) == "45" and "45 fps" in ns["state"](True)["auto_note"], ns["state"](True)["auto_note"]
store["multi_fps"] = "auto"
store["panel"] = True
assert ns["quick_conf"]()["panel"] is True
ns["save"](panel=False)
assert ns["quick_conf"]()["panel"] is False  # saving refreshes the cached copy at once
# Pausing one video: kept only for videos that are playing, cleared when a new set starts.
store.update(on=True, url="youtu.be/aaaaaaaaaa1", urls=["youtu.be/aaaaaaaaaa1", "youtu.be/aaaaaaaaaa2"], held=[], paused=False)
ns["apply"]({"held": ["youtu.be/aaaaaaaaaa2", "youtu.be/elsewhere", 5]})
assert store["held"] == ["youtu.be/aaaaaaaaaa2"], store["held"]
st = ns["state"](True)
assert st["held"] == ["youtu.be/aaaaaaaaaa2"] and "autoplay=0" in st["streams"][1]["src"] and "autoplay=1" in st["streams"][0]["src"]
ns["remove_url"]("youtu.be/aaaaaaaaaa1")
assert store["held"] == ["youtu.be/aaaaaaaaaa2"]
ns["play_url"]("youtu.be/aaaaaaaaaa3")
assert store["held"] == []
# Swap one stream for another in the same spot; the others (and their mute/pause) stay.
store.update(on=True, url="youtu.be/aaaaaaaaaa1", urls=["youtu.be/aaaaaaaaaa1", "youtu.be/aaaaaaaaaa2", "youtu.be/aaaaaaaaaa3"],
             muted=["youtu.be/aaaaaaaaaa3"], held=["youtu.be/aaaaaaaaaa2"], recent=[])
ns["apply"]({"replace": {"old": "youtu.be/aaaaaaaaaa2", "new": "youtu.be/bbbbbbbbbb1"}})
assert store["urls"] == ["youtu.be/aaaaaaaaaa1", "youtu.be/bbbbbbbbbb1", "youtu.be/aaaaaaaaaa3"], store["urls"]
assert store["muted"] == ["youtu.be/aaaaaaaaaa3"] and store["held"] == [] and store["recent"][0]["url"] == "youtu.be/bbbbbbbbbb1"
ns["apply"]({"replace": {"old": "youtu.be/aaaaaaaaaa1", "new": "youtu.be/aaaaaaaaaa3"}})  # already playing: no change
assert store["urls"][0] == "youtu.be/aaaaaaaaaa1"
# Each stream's own volume: only playing links, clamped, remembered per link.
ns["apply"]({"volumes": {"youtu.be/aaaaaaaaaa1": 140, "youtu.be/nope": 20, "youtu.be/aaaaaaaaaa3": "x"}})
assert store["volumes"] == {"youtu.be/aaaaaaaaaa1": 100}, store["volumes"]
ns["apply"]({"volumes": {"youtu.be/aaaaaaaaaa3": 35}})
assert ns["state"](True)["volumes"] == {"youtu.be/aaaaaaaaaa1": 100, "youtu.be/aaaaaaaaaa3": 35}
# Drag to reorder (in a break): only the same set of playing links, in a new order; the screen redraws in that order.
_refreshes = []
_real_refresh, ns["refresh"] = ns["refresh"], lambda *a, **k: _refreshes.append(1)
ns["apply"]({"order": ["youtu.be/aaaaaaaaaa3", "youtu.be/aaaaaaaaaa1", "youtu.be/bbbbbbbbbb1"]})
assert store["urls"] == ["youtu.be/aaaaaaaaaa3", "youtu.be/aaaaaaaaaa1", "youtu.be/bbbbbbbbbb1"] and store["url"] == "youtu.be/aaaaaaaaaa3"
assert _refreshes, "a new order must redraw the screen"
ns["refresh"] = _real_refresh
ns["apply"]({"order": ["youtu.be/evil", "youtu.be/aaaaaaaaaa1", "youtu.be/bbbbbbbbbb1"]})
assert store["urls"][0] == "youtu.be/aaaaaaaaaa3"
ns["apply"]({"order": [1, "youtu.be/aaaaaaaaaa1", ["x"]]})  # junk from the page is ignored, not a crash
assert store["urls"][0] == "youtu.be/aaaaaaaaaa3"
store["volumes"] = ["not", "a", "dict"]  # hand-edited config
assert ns["state"](True)["volumes"] == {}
ns["apply"]({"volumes": {"youtu.be/aaaaaaaaaa3": 20}})
assert store["volumes"] == {"youtu.be/aaaaaaaaaa3": 20}, store["volumes"]
# Rename a favorite link: Favorites, Recent and Now Playing all show the new name.
store.update(favorites=[{"url": "youtu.be/aaaaaaaaaa3", "title": "old"}],
             recent=[{"url": "youtu.be/aaaaaaaaaa3", "title": "old"}])
ns["apply"]({"rename_favorite": {"url": "youtu.be/aaaaaaaaaa3", "title": "  My   stream "}})
assert store["favorites"][0]["title"] == "My stream" and store["recent"][0]["title"] == "My stream" and store["title"] == "My stream"
assert ns["rename_favorite"]("youtu.be/missing", "x") is False and ns["rename_favorite"]("youtu.be/aaaaaaaaaa3", "  ") is False
# Your own quick links: only web addresses with a name, at most 6.
# A YouTube video whose owner allows it only on YouTube goes to the converter instead of giving up,
# once per 10 minutes, and only for a link that is playing (card scripts can send this message too).
tips, conv = [], []
ns["tooltip"] = lambda msg, **k: tips.append(msg)
orig_gl = ns["go_live"]
ns["go_live"] = lambda url, quiet=False: conv.append(url)
store.update(on=True, url="https://www.youtube.com/watch?v=w24FmUsEK9Q", urls=["https://www.youtube.com/watch?v=w24FmUsEK9Q"])
ns["on_js_message"]((False, None), "backdrop:error:150:https://www.youtube.com/watch?v=w24FmUsEK9Q", None)
assert conv == ["https://www.youtube.com/watch?v=w24FmUsEK9Q"] and not tips, (conv, tips)
ns["on_js_message"]((False, None), "backdrop:error:150:https://www.youtube.com/watch?v=w24FmUsEK9Q", None)
assert len(conv) == 1 and len(tips) == 1 and "only plays on YouTube" in tips[0], (conv, tips)  # the converter couldn't: say so, no retry loop
ns["on_js_message"]((False, None), "backdrop:error:101:https://www.youtube.com/watch?v=notPlaying1", None)
assert len(conv) == 1  # not a playing link: no lookup
ns["go_live"] = orig_gl
# Any site that refuses to be shown inside Anki: found from its headers, then played through the helper.
from email.message import Message
def hdrs(**kv):
    m = Message()
    for k, v in kv.items():
        m[k.replace("_", "-")] = v
    return m
assert live.refuses_framing(hdrs(X_Frame_Options="SAMEORIGIN")) and live.refuses_framing(hdrs(X_Frame_Options="deny"))
assert live.refuses_framing(hdrs(Content_Security_Policy="default-src 'self'; frame-ancestors 'self' https://a.com"))
assert not live.refuses_framing(hdrs(Content_Security_Policy="frame-ancestors *; img-src *"))
assert not live.refuses_framing(hdrs(Content_Type="text/html"))
assert ns["_site"]("https://www.example.com/x") == "example.com" and ns["_site"]("youtu.be/abc") == "YouTube"
runs = []
ns["mw"].taskman = types.SimpleNamespace(run_in_background=lambda task, done: runs.append((task, done)))
fake = types.SimpleNamespace(result=lambda: True)
conv.clear(); tips.clear()
ns["go_live"] = lambda url, quiet=False: conv.append(url)
site = "https://streams.example.com/ch1"
store.update(urls=[site], url=site)
ns["check_frame"](site); ns["check_frame"](site)
assert len(runs) == 1  # asked once per link
runs[0][1](fake)
assert conv == [site] and site in ns["_blocked"]  # refused: the helper is used (or offered) instead of a blank page
site2 = "https://streams.example.com/ch2"
store.update(urls=[site2], url=site2)
ns["_not_live"].add(site2)  # the helper already looked and found no video
ns["check_frame"](site2); runs[-1][1](fake)
assert len(conv) == 1 and tips and "streams.example.com doesn't allow" in tips[-1], tips
ns["go_live"] = orig_gl
# A YouTube link that needed the converter goes straight to it next time (no ~2 s failed embed first).
yt = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
ns["os"].path.exists = lambda p: True  # helper downloaded
store.update(convert_links=[yt], urls=[yt], url=yt)
ns["_yt_embed"].add(yt)  # direct files failed for it (else Backdrop plays YouTube's files directly first)
spec = ns["_stream_spec"](yt, 0, False)
assert spec["src"] == "about:blank" and spec.get("convert"), spec
conv.clear()
ns["go_live"] = lambda url, quiet=False: conv.append((url, quiet))
ns["try_live"](ns["state"](True))
assert conv == [(yt, True)], conv
ns["remember_convert"](yt, False)
assert ns["convert_links"]() == [] and not ns["_stream_spec"](yt, 0, False).get("convert")
ns["_yt_embed"].discard(yt)
store["convert_links"] = "junk"
assert ns["convert_links"]() == []
ns["os"].path.exists = os_path_exists
ns["go_live"] = orig_gl
store["quick_links"] = [{"label": "Mine", "url": "https://example.com/x"}, {"label": "Bad", "url": "javascript:alert(1)"},
                        {"label": "", "url": "https://example.com/y"}] + [{"label": f"L{i}", "url": f"https://e{i}.com"} for i in range(9)]
q = ns["quick_links"]()
assert q[0] == {"label": "Mine", "url": "https://example.com/x"} and len(q) == 6 and all(x["url"].startswith("https://") for x in q)
ns["apply"]({"side_by_side": True, "side_width": 99})
assert store["side_by_side"] is True and store["side_width"] == 65, store
# Side-by-side caps at 3 streams: switching on with 4 playing trims the 4th, and add_url stops at 3.
store.update(on=True, side_by_side=False, url="https://a.example/1",
             urls=["https://a.example/1", "https://a.example/2", "https://a.example/3", "https://a.example/4"],
             muted=["https://a.example/4"])
ns["apply"]({"side_by_side": True})
assert store["urls"] == ["https://a.example/1", "https://a.example/2", "https://a.example/3"] and store["muted"] == [], store
assert ns["add_url"]("https://a.example/5") is False
assert ns["play_urls"](["https://b.example/1", "https://b.example/2", "https://b.example/3", "https://b.example/4"]) is True
assert len(store["urls"]) == 3, store["urls"]
# TikTok video links use player/v1 embed as iframe fallback (no X-Frame-Options block).
tt_src = ns["source"]("https://www.tiktok.com/@creator/video/7123456789012345678", 0)
assert tt_src["kind"] == "page" and tt_src["src"] == "https://www.tiktok.com/player/v1/7123456789012345678?autoplay=1&loop=1", tt_src
ns["apply"]({"side_by_side": False, "side_width": 5})
assert store["side_by_side"] is False and store["side_width"] == 18, store
st_side = ns["state"](True)
assert st_side["side_by_side"] is False and st_side["side_width"] == 18, st_side
# Split HLS streams combine into a single local master .m3u8 so video and audio stay in lockstep.
assert live._is_hls("https://edge.example/chunk_0.m3u8")
assert live._is_hls("https://edge.example/chunk_0.m3u8?session=abc#frag")
assert live._is_hls("https://manifest.googlevideo.com/api/manifest/hls_playlist/expire/1/file/index.m3u8")
assert live._is_hls("https://manifest.googlevideo.com/api/manifest/hls_variant/id/1")
assert not live._is_hls("https://cdn.example/video.mp4") and not live._is_hls("https://cdn.example/video.webm")
assert not live._is_hls(None) and not live._is_hls("")
master_txt = live._hls_master("https://edge.example/v.m3u8\r\n", 'https://edge.example/a.m3u8?q="1"\n').decode("utf-8")
assert master_txt.startswith("#EXTM3U\n#EXT-X-VERSION:6\n")
assert '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="aud",NAME="audio",DEFAULT=YES,AUTOSELECT=YES,URI="https://edge.example/a.m3u8?q=%221%22"\n' in master_txt
assert '#EXT-X-STREAM-INF:BANDWIDTH=1000000,AUDIO="aud"\nhttps://edge.example/v.m3u8\n' in master_txt

import threading as _th, urllib.error as _ue, urllib.request as _ur
hls_v = "https://edge.example/video_480p.m3u8?token=s1"
hls_a = "https://edge.example/audio_128k.m3u8?token=s1"
mp4_v = "https://cdn.example/video.mp4?itag=135"
mp4_a = "https://cdn.example/audio.m4a?itag=140"
live._streams["hlssid"] = (hls_v, hls_a, {}, "auto", 0)
live._streams["mp4sid"] = (mp4_v, mp4_a, {}, "auto", 0)
_orig_popen = live.subprocess.Popen
_orig_codecs = live.codecs
_srv = live.ThreadingHTTPServer(("127.0.0.1", 0), live._Handler)
_th.Thread(target=_srv.serve_forever, daemon=True).start()
try:
    live.codecs = lambda q="auto", max_fps=0: ["--ovc=libvpx"]
    _port = _srv.server_port
    _base = f"http://127.0.0.1:{_port}/{live._token}"
    with _ur.urlopen(f"{_base}/hlssid.m3u8", timeout=5) as _resp:
        assert _resp.status == 200
        assert _resp.headers.get("Content-Type") == "application/vnd.apple.mpegurl"
        assert _resp.read() == live._hls_master(hls_v, hls_a)
    for _bad_url in (f"http://127.0.0.1:{_port}/badtoken/hlssid.m3u8", f"{_base}/mp4sid.m3u8"):
        try:
            _ur.urlopen(_bad_url, timeout=5)
            raise AssertionError(f"Expected 404 for {_bad_url}")
        except _ue.HTTPError as _e:
            assert _e.code == 404, (_bad_url, _e.code)
    _spawned = []
    class _DummyProc:
        def __init__(self, args):
            _spawned.append(list(args))
            self.stdout = io.BytesIO(b"")
        def poll(self): return 0
        def kill(self): pass
        def wait(self, timeout=None): return 0
    live.subprocess.Popen = lambda args, **kw: _DummyProc(args)
    with _ur.urlopen(f"{_base}/hlssid.webm", timeout=5) as _wresp:
        assert _wresp.status == 200
        _wresp.read()
    with _ur.urlopen(f"{_base}/mp4sid.webm", timeout=5) as _wresp2:
        assert _wresp2.status == 200
        _wresp2.read()
    assert len(_spawned) == 2
    assert f"{_base}/hlssid.m3u8" in _spawned[0] and not any(c.startswith("--audio-file=") for c in _spawned[0]), _spawned[0]
    assert mp4_v in _spawned[1] and f"--audio-file={mp4_a}" in _spawned[1], _spawned[1]
finally:
    live.codecs = _orig_codecs
    live.subprocess.Popen = _orig_popen
    live._streams.pop("hlssid", None)
    live._streams.pop("mp4sid", None)
    _srv.shutdown()
    _srv.server_close()

# Live-dot propagation: transient errors cache briefly (ERR_TTL=60s) instead of 24h, check_live handles >20 saved links,
# and backdrop:browse_url opens the exact http(s) URL directly (ignoring non-http schemes).
_orig_imp = live._import_yt_dlp
_orig_exists = live.os.path.exists
_orig_ver2 = sys.version_info
try:
    sys.version_info = (3, 12, 0)
    class _FakeYdl:
        def __init__(self, opts): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def extract_info(self, url, download=False):
            if "timeout" in url:
                raise RuntimeError("HTTP Error 429: Too Many Requests")
            return {"live_status": "not_live"}
    live.os.path.exists = lambda p: True
    live._import_yt_dlp = lambda f: types.SimpleNamespace(YoutubeDL=_FakeYdl)
    live._status.clear()
    assert live.check_status(".", "https://streams.example/timeout") == ""
    assert live._status["https://streams.example/timeout"][2] == live.ERR_TTL
    assert live.check_status(".", "https://streams.example/vod") == ""
    assert live._status["https://streams.example/vod"][2] == live.OTHER_TTL
    # Expired transient error returns None so it gets retried on the next check.
    v, at, ttl = live._status["https://streams.example/timeout"]
    live._status["https://streams.example/timeout"] = (v, at - live.ERR_TTL - 1, ttl)
    assert live.cached_status("https://streams.example/timeout") is None
    assert live.cached_status("https://streams.example/vod") == ""
finally:
    sys.version_info = _orig_ver2
    live._import_yt_dlp = _orig_imp
    live.os.path.exists = _orig_exists
    live._status.clear()

_saved30 = [f"https://streams.example/ch{i}" for i in range(30)]
store.update(favorites=[{"url": u, "title": f"Ch {i}"} for i, u in enumerate(_saved30)], recent=[])
_submitted = []
class _FakePool:
    def submit(self, fn, *args):
        _submitted.append(args[1])
        return types.SimpleNamespace(add_done_callback=lambda cb: None)
_orig_pool = ns["_live_pool"]
_orig_exists2 = ns["os"].path.exists
_orig_ver3 = sys.version_info
try:
    sys.version_info = (3, 12, 0)
    ns["_live_pool"] = _FakePool()
    ns["_live_checking"].clear()
    ns["os"].path.exists = lambda p: True
    ns["on_js_message"]((False, None), "backdrop:livecheck:" + __import__("json").dumps(_saved30), None)
    assert _submitted == _saved30, (len(_submitted), _submitted[:3], _submitted[-3:])
finally:
    sys.version_info = _orig_ver3
    ns["_live_pool"] = _orig_pool
    ns["_live_checking"].clear()
    ns["os"].path.exists = _orig_exists2

_browsed = []
_orig_open_browse = ns.get("open_browse")
try:
    ns["open_browse"] = lambda url=None: _browsed.append(url)
    ns["on_js_message"]((False, None), "backdrop:browse", None)
    ns["on_js_message"]((False, None), "backdrop:browse_url:https://example.com/watch?v=1", None)
    ns["on_js_message"]((False, None), "backdrop:browse_url:youtu.be/abc12345678", None)
    ns["on_js_message"]((False, None), "backdrop:browse_url:javascript:alert(1)", None)
    assert _browsed == [None, "https://example.com/watch?v=1", "https://youtu.be/abc12345678"], _browsed
finally:
    if _orig_open_browse is None:
        ns.pop("open_browse", None)
    else:
        ns["open_browse"] = _orig_open_browse

# ---- 2026-12-09: YouTube played directly, Up next, queue, shuffle, Reset, converter watchdog ----
import json as _json, threading as _th, time as _time, urllib.request as _ur


class _Fut:
    def __init__(self, fn):
        try:
            self.v, self.e = fn(), None
        except Exception as e:  # noqa: BLE001
            self.v, self.e = None, e

    def result(self):
        if self.e:
            raise self.e
        return self.v


_orig_taskman = aqt.mw.taskman
aqt.mw.taskman = types.SimpleNamespace(run_in_background=lambda task, done: done(_Fut(task)))
_evals = []
aqt.mw.web = types.SimpleNamespace(eval=_evals.append)
_orig_exists_yt = ns["os"].path.exists
_orig_ver_yt = sys.version_info
sys.version_info = (3, 12, 0)
ns["os"].path.exists = lambda p: True  # the helper is there
try:
    # Heights: Max asks for the video's own best (never above it), Auto 1080 (720 with 2+ videos).
    assert live.youtube_height("2160") == 4320 and live.youtube_height("auto") == 1080 and live.youtube_height("auto", 2) == 720
    assert live.youtube_height("720") == 720 and "[height<=720]" in live.youtube_format(720) and "vcodec^=vp9" in live.youtube_format(720)
    assert live.youtube_format(720).endswith("/b*")  # a live stream has no VP9: yt-dlp must still answer, so it's seen as live
    assert live.youtube_id("https://www.youtube.com/watch?v=jfKfPfyJRdk&list=PLx") == "jfKfPfyJRdk" and live.youtube_id("https://vimeo.com/1") == ""

    # A YouTube link waits for its direct files (not YouTube's player, which stops after ~1 minute)...
    Y = "https://www.youtube.com/watch?v=jfKfPfyJRdk"
    ns["play_url"](Y)
    spec = ns["state"](True)["streams"][0]
    assert spec["kind"] == "youtube" and spec["src"] == "about:blank" and spec.get("ytwait"), spec
    looked = []
    live.yt_resolve = lambda folder, link, q="auto", n=1, shuffle=False, start_pos=None: (
        looked.append((link, q, n, shuffle)), live._ytd.__setitem__(link, {
            "video": "https://v.googlevideo.com/videoplayback?itag=248", "audio": "https://v.googlevideo.com/videoplayback?itag=251",
            "height": 1080, "duration": 600.0, "vid": "jfKfPfyJRdk", "title": "A video", "at": 0}), "A video")[-1]
    _real_up_next = live.yt_up_next
    live.yt_up_next = lambda link, creator=True: ("NEXTvid0001", "Next one")
    ns["try_live"](ns["state"](True))
    assert looked and looked[0][0] == Y, looked
    spec = ns["state"](True)["streams"][0]
    assert spec["kind"] == "video" and spec["yt"] and spec["audio"].endswith("itag=251") and spec["height"] == 1080, spec
    # ...and without the helper, YouTube's own player is used (it asks for the helper when it stops).
    live._ytd.clear()
    ns["os"].path.exists = lambda p: False
    assert ns["state"](True)["streams"][0]["src"].startswith("https://www.youtube.com/embed/")
    ns["os"].path.exists = lambda p: True

    # Offline is not a failure of the link: nothing is given up, and it loads again by itself once the site answers.
    _find, _real_reach = live.yt_resolve, live.reachable
    def gone(*a, **k): raise OSError("no internet")
    live.yt_resolve, up, later = gone, [False], []
    live.reachable = lambda link: up[0]
    _qt = sys.modules["aqt.qt"]
    _had = getattr(_qt, "QTimer", None)
    _qt.QTimer = type("QTimer", (), {"singleShot": staticmethod(lambda ms, f: later.append(f))})
    live._ytd.clear()
    ns["_offline"] = False  # earlier tests don't run background work
    ns["go_yt"](Y)
    assert Y not in ns["_yt_embed"] and ns["_offline"] and len(later) == 1, (ns["_yt_embed"], later)
    later.pop()()
    assert ns["_offline"] and len(later) == 1  # still gone: looks again
    up[0], live.yt_resolve = True, _find
    later.pop()()
    ns["try_live"](ns["state"](True))
    assert not ns["_offline"] and ns["state"](True)["streams"][0]["kind"] == "video", ns["state"](True)["streams"][0]
    _qt.QTimer = _had
    live.reachable = lambda link: True

    # A failed direct video is looked up once more; failing again within 2 minutes, YouTube's player tries.
    ns["on_js_message"]((False, None), "backdrop:error:ytdirect:" + Y, None)
    assert Y not in ns["_yt_embed"]
    ns["on_js_message"]((False, None), "backdrop:error:ytdirect:" + Y, None)
    assert Y in ns["_yt_embed"] and ns["state"](True)["streams"][0]["src"].startswith("https://www.youtube.com/embed/")
    # YouTube's player then stops after its minute: the direct files are tried again right away, not 10 minutes later.
    ns["_yt_retried"][Y] = ns["time"].time() - 60
    ns["on_js_message"]((False, None), "backdrop:error:ytstall:" + Y, None)
    assert Y not in ns["_yt_embed"]
    ns["_yt_embed"].discard(Y)
    ns["_yt_retried"].clear()
    # A cookie the site hands out with a video goes with its file, and only to that site.
    ck = 'tok="a=b"; Domain=.tiktok.com; Path=/; Secure; Expires=1813633560; other=1; Domain=.evil.com; Path=/'
    h = lambda host: live._file_headers({"url": f"https://{host}/v.mp4", "http_headers": {"Referer": "r"}, "cookies": ck}, {})
    assert h("v19.us.tiktok.com") == {"Referer": "r", "Cookie": "tok=a=b"}, h("v19.us.tiktok.com")
    assert h("nottiktok.com") == {"Referer": "r"} and live._file_headers({"url": "https://a.b/c"}, {}) == {}
    # A new user's first video that can't be embedded needs only the helper, not the converter as well.
    ns["_blocked"][Y] = ns["time"].time()
    assert ns["_plays_direct"](Y)
    ns["_yt_embed"].add(Y)
    assert not ns["_plays_direct"](Y) and not ns["_plays_direct"]("https://www.twitch.tv/x")
    ns["_yt_embed"].discard(Y)
    # Playing it again after "Not Now" asks again (not when the question was switched off for good).
    asked, real_ask, all_there = [], ns["_ask_later"], ns["os"].path.exists
    ns["_ask_later"] = lambda url, quiet: asked.append(url)
    ns["os"].path.exists = lambda p: False
    keep = dict(ns["conf"]())
    ns["play_url"](Y)
    assert asked == [Y], asked
    ns["save"](suppress_ytdlp_prompt=True)
    ns["play_url"](Y)
    assert asked == [Y], asked
    ns["save"](**keep)
    ns["_ask_later"], ns["os"].path.exists = real_ask, all_there
    ns["_blocked"].clear()
    # The local server starts without looking up this computer's network name (~30 s on some networks), and its
    # refusals can be read by the page (only then does it ask for new links).
    import socket, urllib.request, urllib.error
    _fqdn, socket.getfqdn = socket.getfqdn, lambda *a: (_ for _ in ()).throw(AssertionError("slow name lookup"))
    _srv, live._server = live._server, None
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{live._server_port()}/{live._token}/relay/ytnone?bytes=0-9", timeout=5)
        assert False, "should be refused"
    except urllib.error.HTTPError as e:
        assert e.code == 404 and e.headers["Access-Control-Allow-Origin"] == "*", dict(e.headers)
    socket.getfqdn = _fqdn
    # Picture and sound go to one player; if that fails, this link gets the two-player backup.
    live._server_port()
    live._ytd[Y] = {"video": "https://v.googlevideo.com/v?itag=248", "audio": "https://v.googlevideo.com/a?itag=251", "webm": True,
                    "vcodec": "vp9", "want": 1080, "files": [1, 2], "height": 1080, "duration": 600.0, "vid": "jfKfPfyJRdk", "title": "", "at": 0}
    live._yt_serve(live._ytd[Y])
    spec = ns["state"](True)["streams"][0]
    assert spec["one"] and spec["vcodec"] == "vp9" and "/relay/yt" in spec["src"] and "/relay/yt" in spec["audio"], spec
    # New links go behind the same addresses when the file is the same one; another file means loading again.
    _look, _ok = live._yt_lookup, live._yt_link_ok
    fresh = lambda files: {**live._ytd[Y], "one": None, "video": "https://v.googlevideo.com/v2", "audio": "https://v.googlevideo.com/a2", "files": files}
    live._yt_link_ok = lambda u: True
    live._yt_lookup = lambda f, v, h: fresh([1, 2])
    assert live.yt_renew(None, Y) and ns["state"](True)["streams"][0] == spec
    assert live._relays[spec["src"].rsplit("/", 1)[-1]][0].endswith("/v2")
    live._yt_lookup = lambda f, v, h: fresh([1, 3])
    assert not live.yt_renew(None, Y)
    # Links cut off after a minute are asked for again, but not forever.
    tries = []
    live._yt_lookup = lambda f, v, h: tries.append(1) or {"audio": str(len(tries))}
    live._yt_link_ok = lambda u: u == "3"
    assert live._yt_resolve_id(None, "x", 1)["audio"] == "3" and len(tries) == 3
    live._yt_link_ok = lambda u: False
    tries.clear()
    live._yt_resolve_id(None, "x", 1)
    assert len(tries) == live.YT_TRIES
    # However bad YouTube's links get, repeats stop (it would ask "are you a bot?"); a first lookup always happens.
    for _ in range(10):
        live._yt_resolve_id(None, "x", 1)
    tries.clear()
    live._yt_resolve_id(None, "x", 1)
    assert len(tries) == 1 and len(live._yt_repeats) == live.YT_REPEATS, (tries, live._yt_repeats)
    try:
        live.yt_renew(None, Y)
        assert False, "should be too many"
    except RuntimeError:
        pass
    live._yt_repeats.clear()
    live._yt_lookup, live._yt_link_ok = _look, _ok
    ns["on_js_message"]((False, None), "backdrop:error:ytsplit:" + Y, None)
    spec2 = ns["state"](True)["streams"][0]
    assert not spec2.get("one") and spec2["yt"] and spec2["audio"].endswith("itag=251") or spec2["audio"].endswith("/a2"), spec2
    ns["_yt_split"].clear()
    live.yt_forget(Y)
    assert spec["src"].rsplit("/", 1)[-1] not in live._relays  # nothing left behind

    # When a video ends: the queue first (Play next goes to the front), then YouTube's Up next.
    store["queue"] = []
    ns["apply"]({"queue_add": {"url": "https://example.com/a.webm", "title": "A"}})
    ns["apply"]({"queue_add": {"url": "https://example.com/b.webm", "title": "B", "front": True}})
    ns["apply"]({"queue_add": {"url": "https://example.com/a.webm", "title": "A"}})  # no duplicates
    assert [q["url"] for q in store["queue"]] == ["https://example.com/b.webm", "https://example.com/a.webm"], store["queue"]
    assert ns["state"](True)["up_next"]["title"] == "B" and ns["state"](True)["queue_n"] == 2
    ns["on_js_message"]((False, None), "backdrop:ended:" + Y, None)
    assert ns["active_urls"]() == ["https://example.com/b.webm"] and len(store["queue"]) == 1
    store["queue"] = []
    ns["play_url"](Y)
    live.yt_resolve(None, Y)
    store["end_mode"] = "upnext"
    ns["on_js_message"]((False, None), "backdrop:ended:" + Y, None)
    assert ns["active_urls"]() == ["https://www.youtube.com/watch?v=NEXTvid0001"], ns["active_urls"]()
    # Up next picks play without filling Recent (it keeps the links you chose); the title still shows.
    assert all(r["url"] != "https://www.youtube.com/watch?v=NEXTvid0001" for r in store["recent"]), store["recent"]
    assert store["title"] == "Next one", store.get("title")
    # The old Settings "Repeat" becomes the repeat button's "one" (loop).
    store.pop("repeat", None)
    store["end_mode"] = "repeat"
    assert ns["conf"]()["repeat"] == "one" and ns["conf"]()["end_mode"] == "upnext"
    store["end_mode"] = "upnext"
    # Repeat one plays it again; a link from the page that isn't playing does nothing.
    ns["on_js_message"]((False, None), "backdrop:repeat:one", None)
    assert store["repeat"] == "one" and ns["state"](True)["repeat"] == "one" and not ns["state"](True)["repeat_list"]
    ns["on_js_message"]((False, None), "backdrop:repeat:bogus", None)
    assert store["repeat"] == "one"
    aqt.mw.state = "review"
    _evals.clear()
    cur = ns["active_urls"]()[0]
    ns["on_js_message"]((False, None), "backdrop:ended:" + cur, None)
    assert _evals and "backdrop.repeat(" in _evals[-1] and ns["active_urls"]() == [cur]
    _evals.clear()
    ns["on_js_message"]((False, None), "backdrop:ended:https://evil.example/", None)
    assert not _evals and ns["active_urls"]() == [cur]
    aqt.mw.state = "deckBrowser"
    store["repeat"] = "off"
    # My queue & favorites: the next link in Favorites.
    store["end_mode"] = "saved"
    store["favorites"] = [{"url": "https://example.com/1.webm", "title": "One"},
                          {"url": "https://example.com/2.webm", "title": "Two"}]
    ns["play_url"]("https://example.com/1.webm")
    ns["on_js_message"]((False, None), "backdrop:ended:https://example.com/1.webm", None)
    assert ns["active_urls"]() == ["https://example.com/2.webm"]
    # Skip › moves on even in repeat one.
    store["repeat"] = "one"
    ns["on_js_message"]((False, None), "backdrop:skip:https://example.com/2.webm", None)
    assert ns["active_urls"]() == ["https://example.com/1.webm"]
    # Shuffle (single videos): a random other link from Favorites, never the one playing.
    store["repeat"] = "shuffle"
    store["favorites"].append({"url": "https://example.com/3.webm", "title": "Three"})
    assert ns["state"](True)["up_next"]["title"].startswith("A random saved link")
    ns["on_js_message"]((False, None), "backdrop:ended:https://example.com/1.webm", None)
    assert ns["active_urls"]()[0] in ("https://example.com/2.webm", "https://example.com/3.webm"), ns["active_urls"]()
    # "all" means nothing for a single video: it plays as "off" (Settings → When a video ends).
    store["repeat"] = "all"
    assert ns["state"](True)["repeat"] == "off"
    store["repeat"] = "off"
    store["end_mode"] = "upnext"

    # Playlists: their own videos first (shuffle: a new order with the current one first), then Up next.
    P = "https://www.youtube.com/watch?v=aaaaaaaaaa1&list=PLtest"
    live._yt_lists[P] = {"ids": ["aaaaaaaaaa%d" % i for i in range(1, 6)], "titles": ["T%d" % i for i in range(1, 6)],
                         "order": [0, 1, 2, 3, 4], "pos": 0, "radio": False, "shuffle": False}
    ns["play_url"](P)
    live.yt_resolve(None, P)
    st = ns["state"](True)
    assert st["streams"][0]["album"] == {"index": 0, "count": 5} and st["up_next"]["title"] == "T2" and st["up_next"]["shuffle"] is False
    ns["on_js_message"]((False, None), "backdrop:ended:" + P, None)
    assert live.yt_list(P)["index"] == 1 and ns["active_urls"]() == [P]
    ns["apply"]({"shuffle": True})
    assert store["shuffle"] == {"PLtest": True} and live.yt_list(P)["shuffle"] and live._yt_lists[P]["order"][0] == 1
    assert sorted(live._yt_lists[P]["order"]) == [0, 1, 2, 3, 4]
    ns["apply"]({"shuffle": False})
    assert store["shuffle"] == {} and live._yt_lists[P]["order"] == [0, 1, 2, 3, 4] and live.yt_list(P)["index"] == 1
    live._yt_lists[P]["pos"] = 4  # the last video: Up next follows
    live.yt_resolve(None, P)
    assert live.yt_list(P)["at_end"]
    ns["on_js_message"]((False, None), "backdrop:ended:" + P, None)
    assert ns["active_urls"]() == ["https://www.youtube.com/watch?v=NEXTvid0001"]

    # Reset: lookups and converters start over, and the page rebuilds every video.
    stopped = []
    _orig_stop = live.stop_all
    live.stop_all = lambda: stopped.append(1)
    _refs, _stub = [], ns["refresh"]
    ns["refresh"] = lambda *a, **k: _refs.append(k)  # (refresh is stubbed for this whole file; see above)
    ns["on_js_message"]((False, None), "backdrop:reset", None)
    ns["refresh"] = _stub
    assert stopped and _refs == [{"rebuild": True}], _refs
    live.stop_all = _orig_stop
finally:
    aqt.mw.taskman = _orig_taskman
    ns["os"].path.exists = _orig_exists_yt
    sys.version_info = _orig_ver_yt

# YouTube's Up next is read from the watch page: its autoplay pick, else a related video not played lately.
_page = ('<script>var ytInitialData = ' + _json.dumps({"contents": {"twoColumnWatchNextResults": {
    "autoplay": {"autoplay": {"sets": [{"autoplayVideo": {"watchEndpoint": {"videoId": "AUTOAUTO001"}}}]}},
    "secondaryResults": {"results": [{"compactVideoRenderer": {"videoId": "AUTOAUTO001", "title": {"simpleText": "Auto pick"}}},
                                     {"compactVideoRenderer": {"videoId": "RELATED0001", "title": {"simpleText": "Related"}}}]}}}})
         + ';</script>')


class _Resp:
    def __init__(self, body): self.body = body.encode()
    def read(self): return self.body
    def __enter__(self): return self
    def __exit__(self, *a): return False


_orig_open = live.urllib.request.urlopen
live.urllib.request.urlopen = lambda req, timeout=0: _Resp(_page)
try:
    assert live._watch_page_next("CURRENTVID1", set()) == ("AUTOAUTO001", "Auto pick")
    assert live._watch_page_next("CURRENTVID1", {"AUTOAUTO001"}) == ("RELATED0001", "Related")  # no ping-pong
    # An autoplay pick with no title on the page gets it from oEmbed.
    _bare = _page.replace('"title": {"simpleText": "Auto pick"}', '"x": 1')
    live.urllib.request.urlopen = lambda req, timeout=0: _Resp(
        '{"title": "From oEmbed"}' if "oembed" in getattr(req, "full_url", str(req)) else _bare)
    assert live._watch_page_next("CURRENTVID1", set()) == ("AUTOAUTO001", "From oEmbed")
    # The creator's end-screen videos come first (channel and playlist cards skipped, recently played ones too);
    # "YouTube's Up next" mode, or a video without cards, uses the autoplay pick.
    _cards = ('<script>var ytInitialPlayerResponse = ' + _json.dumps({"endscreen": {"endscreenRenderer": {"elements": [
        {"endscreenElementRenderer": {"style": "CHANNEL", "title": {"simpleText": "A channel"}}},
        {"endscreenElementRenderer": {"style": "PLAYLIST", "endpoint": {"watchEndpoint": {"videoId": "PLAYLIST001"}}}},
        {"endscreenElementRenderer": {"style": "VIDEO", "endpoint": {"watchEndpoint": {"videoId": "CREATOR0001"}},
                                      "title": {"runs": [{"text": "Calm "}, {"text": "one"}]}}},
        {"endscreenElementRenderer": {"style": "VIDEO", "endpoint": {"watchEndpoint": {"videoId": "CREATOR0002"}},
                                      "title": {"simpleText": "Calm two"}}}]}}}) + ';var x = 1;</script>' + _page)
    live.urllib.request.urlopen = lambda req, timeout=0: _Resp(_cards)
    assert live._watch_page_next("CURRENTVID1", set()) == ("CREATOR0001", "Calm one", True)
    assert live._watch_page_next("CURRENTVID1", {"CREATOR0001"}) == ("CREATOR0002", "Calm two", True)
    assert live._watch_page_next("CURRENTVID1", {"CREATOR0001", "CREATOR0002"}) == ("AUTOAUTO001", "Auto pick")
    assert live._watch_page_next("CURRENTVID1", set(), creator=False) == ("AUTOAUTO001", "Auto pick")
    live._up_next.clear()
    _L = "https://www.youtube.com/watch?v=CURRENTVID1"
    assert _real_up_next(_L) == ("CREATOR0001", "Calm one") and live.up_next_by_creator(_L)
    assert _real_up_next(_L, False) == ("AUTOAUTO001", "Auto pick") and not live.up_next_by_creator(_L, False)
    assert live.cached_up_next(_L) == ("CREATOR0001", "Calm one") and live.cached_up_next(_L, False)[0] == "AUTOAUTO001"
    live._up_next.clear()
finally:
    live.urllib.request.urlopen = _orig_open

# Bilibili: the English site's /en/ links and tracking are cleaned for yt-dlp; the site goes to the converter.
assert live.bilibili_link("https://www.bilibili.com/en/video/BV16WfxYbE81/?spm_id_from=333.337.search-card.all.click") == "https://www.bilibili.com/video/BV16WfxYbE81/"
assert live.bilibili_link("https://www.bilibili.com/video/BV1aB2cD3eF4/?p=3&vd_source=abc") == "https://www.bilibili.com/video/BV1aB2cD3eF4/?p=3"
assert live.bilibili_link("https://b23.tv/abcd") == "https://b23.tv/abcd"
assert live.bilibili_link("https://www.bilibili.com/list/watchlater?bvid=BV16WfxYbE81&oid=1") == "https://www.bilibili.com/video/BV16WfxYbE81/"
assert live.bilibili_link("https://m.bilibili.com/video/BV16WfxYbE81") == "https://www.bilibili.com/video/BV16WfxYbE81/"
assert live.bilibili_link("https://www.bilibili.com/video/av113869213146673") == "https://www.bilibili.com/video/av113869213146673"
assert live.bilibili_link("https://www.youtube.com/watch?v=aaaaaaaaaaa") == "https://www.youtube.com/watch?v=aaaaaaaaaaa"
assert live.is_bilibili("live.bilibili.com/123") and not live.is_bilibili("notbilibili.com")
for _u in ("https://www.bilibili.com/en/video/BV16WfxYbE81/", "https://b23.tv/x", "https://live.bilibili.com/1"):
    assert ns["STREAM_SITES"].search(ns["urlparse"](source(_u, 0)["src"]).hostname), _u
# YouTube login: changing who is signed in forgets Up next picks made for someone else.
live._up_next[("vid00000000", True)] = ("next0000000", "t")
live.set_youtube_login("LOGIN_INFO=x; SAPISID=y", True)
assert live.youtube_signed_in() and not live._up_next and live._yt_cookie.startswith("LOGIN_INFO")
live.set_youtube_login("PREF=x", False)
assert not live.youtube_signed_in() and live._yt_cookie == ""
# Direct play: a website's AV1 file plays in Anki through the local relay, which asks for 2 MB slices (some file
# servers refuse open-ended requests) and still answers the browser's open-ended or bounded requests correctly.
import http.server as _hs, threading as _th2, urllib.request as _ur2
_blob = bytes(range(256)) * 20000  # 5.12 MB
class _Picky(_hs.BaseHTTPRequestHandler):
    def do_GET(self):
        m = re.fullmatch(r"bytes=(\d+)-(\d+)", self.headers.get("Range") or "")
        if not m or self.headers.get("Referer") != "https://site.example/":
            return self.send_error(403)
        a, b = int(m.group(1)), min(int(m.group(2)), len(_blob) - 1)
        self.send_response(206); self.send_header("Content-Range", f"bytes {a}-{b}/{len(_blob)}")
        self.send_header("Content-Length", str(b - a + 1)); self.send_header("Content-Type", "video/mp4"); self.end_headers()
        self.wfile.write(_blob[a:b + 1])
    def log_message(self, *a): pass
import re
_ps = _hs.ThreadingHTTPServer(("127.0.0.1", 0), _Picky); _th2.Thread(target=_ps.serve_forever, daemon=True).start()
live._relays["rtest"] = (f"http://127.0.0.1:{_ps.server_port}/f.mp4", {"Referer": "https://site.example/", "Accept": "x"})
_rb = f"http://127.0.0.1:{live._server_port()}/{live._token}/relay/rtest"
_r = _ur2.urlopen(_ur2.Request(_rb, headers={"Range": "bytes=0-"}), timeout=10)
assert _r.status == 206 and _r.headers["Content-Range"] == f"bytes 0-{len(_blob) - 1}/{len(_blob)}" and _r.read() == _blob
_r = _ur2.urlopen(_ur2.Request(_rb, headers={"Range": "bytes=3000000-3000009"}), timeout=10)
assert _r.status == 206 and _r.read() == _blob[3000000:3000010]
_r = _ur2.urlopen(_rb, timeout=10)
assert _r.status == 200 and int(_r.headers["Content-Length"]) == len(_blob) and _r.read() == _blob
try:
    _ur2.urlopen(f"http://127.0.0.1:{live._server_port()}/{live._token}/relay/nope", timeout=10); raise AssertionError
except Exception as e:
    assert "404" in str(e), e
_ps.shutdown()
# ...and Backdrop plays it as picture + (converted) sound; a failure forgets it, and twice gives up on direct play.
D = "https://www.bilibili.com/video/BV16WfxYbE81/"
live._dd[D] = {"video": "http://127.0.0.1:1/t/relay/x", "audio": "http://127.0.0.1:1/t/audio/y.webm", "aconv": True,
               "height": 720, "duration": 700.0}
_sp = ns["_stream_spec"](D, 42, False)
assert _sp["kind"] == "video" and _sp["yt"] and _sp["aconv"] and _sp["audio"].endswith("y.webm?start=42") and _sp["start"] == 42, _sp
live.direct_forget(D); assert not live.direct(D) and D not in live._no_direct
live._dd[D] = {"video": "v", "audio": "", "aconv": False, "height": 0, "duration": 0.0}
assert not ns["_stream_spec"](D, 0, False).get("yt")  # no sound track: a plain video
live.direct_forget(D, give_up=True); assert D in live._no_direct
try:
    live.direct_find("x", D); raise AssertionError
except RuntimeError as e:
    assert str(e) == "no-direct"
live._no_direct.discard(D)
# A converter that freezes (Twitch ad break) is ended after STALL_SECONDS, so it never lingers.
live.STALL_SECONDS = 2
live._streams["stall"] = ("https://example.com/v", None, {}, "auto", 0)
_orig_cmd = live.convert_cmd
live.convert_cmd = lambda *a, **k: [sys.executable, "-c", "import sys,time;sys.stdout.write('x'*10);sys.stdout.flush();time.sleep(60)"]
live._mpv_cmd_env = lambda: (["mpv"], None)
_srv = live.ThreadingHTTPServer(("127.0.0.1", 0), live._Handler)
_th.Thread(target=_srv.serve_forever, daemon=True).start()
t0 = _time.monotonic()
body = _ur.urlopen(f"http://127.0.0.1:{_srv.server_port}/{live._token}/stall.webm", timeout=20).read()
took = _time.monotonic() - t0
assert body == b"x" * 10 and 1.5 < took < 8, took
assert not live._procs, live._procs  # killed and forgotten
# ...and one whose page went away (the request ended) is killed too, even while it keeps sending.
live.STALL_SECONDS = 30
live.convert_cmd = lambda *a, **k: [sys.executable, "-c", "import sys\nwhile True: sys.stdout.write('y'*65536); sys.stdout.flush()"]
_r = _ur.urlopen(f"http://127.0.0.1:{_srv.server_port}/{live._token}/stall.webm", timeout=20)
_r.read(100000)
_r.close()
for _ in range(50):
    if not live._procs:
        break
    _time.sleep(0.1)
assert not live._procs, live._procs
_srv.shutdown()
live.convert_cmd = _orig_cmd

# Browse safety helpers: block ad/pop-under domains, allow same-site user clicks and known auth hosts only.
assert ns["_is_ad_host"]("ads.doubleclick.net") and ns["_is_ad_host"]("popads.net")
assert not ns["_is_ad_host"]("www.youtube.com") and not ns["_is_ad_host"]("www.bilibili.com")
assert ns["_should_allow_popup"]("https://www.youtube.com/watch?v=1", "https://m.youtube.com/watch?v=2", True)
assert ns["_should_allow_popup"]("https://www.youtube.com/", "https://accounts.google.com/ServiceLogin", True)
assert not ns["_should_allow_popup"]("https://www.youtube.com/", "https://sketchy-ads.example/offer", True)
assert not ns["_should_allow_popup"]("https://www.youtube.com/", "https://www.youtube.com/watch?v=2", False)
assert not ns["_should_allow_popup"]("https://site.example/", "https://popads.net/click", True)
assert ns["_should_allow_popup"]("https://www.google.com/search?q=lofi", "https://www.bilibili.com/video/BV1xx411c7mD", True)
assert not ns["_should_allow_popup"]("https://www.google.com/search?q=lofi", "https://ads.doubleclick.net/aclk", True)
assert not ns["_should_allow_popup"]("https://www.google.com/search?q=lofi", "https://www.bilibili.com/video/BV1xx411c7mD", False)
assert ns["_looks_like_media_url"]("https://cdn.example/live/stream.m3u8?token=abc")
assert not ns["_looks_like_media_url"]("https://cdn.example/seg001.ts")
assert not ns["_looks_like_media_url"]("https://doubleclick.net/ad.mp4")

# Universal HTML sniffer: og:video, <video src>, embedded .m3u8, skipping ads; headers pass through register_direct.
_orig_open_sniff = live.urllib.request.urlopen
_orig_codecs_sniff = live.codecs
_orig_which_sniff = live.shutil.which
_orig_probe_sniff = live.probe_duration
try:
    class _SniffResp:
        def __init__(self, body, ctype="text/html; charset=utf-8"):
            self.body = body.encode("utf-8")
            self.headers = {"Content-Type": ctype}
        def read(self, n=-1): return self.body if n < 0 else self.body[:n]
        def __enter__(self): return self
        def __exit__(self, *a): return False

    live.urllib.request.urlopen = lambda req, timeout=0: _SniffResp(
        '<title>EmbedSkip</title><meta property="og:video" content="https://example.org/embed/123">'
        '<meta property="og:video:type" content="text/html">'
        '<source src="https://cdn.example.org/fallback.mp4">'
    )
    assert live.sniff_page_video("https://example.org/page") == ("https://cdn.example.org/fallback.mp4", "EmbedSkip")
    live.urllib.request.urlopen = lambda req, timeout=0: _SniffResp(
        '<title>Cool &amp; Calm</title><meta property="og:video" content="https://cdn.example.com/v/main.m3u8">'
    )
    assert live.sniff_page_video("https://example.org/watch") == ("https://cdn.example.com/v/main.m3u8", "Cool & Calm")
    live.urllib.request.urlopen = lambda req, timeout=0: _SniffResp(
        '<title>Embedded</title><script>var s="https:\\/\\/doubleclick.net\\/ad.mp4"; var real="https:\\/\\/media.example.org\\/vid.mp4?t=1";</script>'
    )
    assert live.sniff_page_video("https://example.org/embed") == ("https://media.example.org/vid.mp4?t=1", "Embedded")
    live.codecs = lambda q="auto", max_fps=0: ["--ovc=libvpx"]
    live.shutil.which = lambda c: "/usr/bin/mpv"
    live.probe_duration = lambda *a, **k: 0.0
    live.register_direct("https://example.org/embed", "720", video="https://media.example.org/vid.mp4?t=1",
                         headers={"Referer": "https://example.org/embed"})
    _sid = live._links["https://example.org/embed"]
    assert live._streams[_sid][2] == {"Referer": "https://example.org/embed"}
    live.forget("https://example.org/embed")
finally:
    live.urllib.request.urlopen = _orig_open_sniff
    live.codecs = _orig_codecs_sniff
    live.shutil.which = _orig_which_sniff
    live.probe_duration = _orig_probe_sniff

# YouTube Up next anti-loop: A -> B -> C never bounces back to A even if B's end-screen points to A or A was cached.
live._yt_recent.clear()
live._yt_history.clear()
live._up_next.clear()
_orig_open_loop = live.urllib.request.urlopen
try:
    def _loop_open(req, timeout=0):
        u = getattr(req, "full_url", str(req))
        if "VID_AAAAAAA" in u:
            body = '<script>var ytInitialPlayerResponse = ' + _json.dumps({"endscreen": {"endscreenRenderer": {"elements": [
                {"endscreenElementRenderer": {"style": "VIDEO", "endpoint": {"watchEndpoint": {"videoId": "VID_BBBBBBB"}}, "title": {"simpleText": "Video B"}}},
            ]}}}) + ';</script><script>var ytInitialData = {};</script>'
        elif "VID_BBBBBBB" in u:
            body = '<script>var ytInitialPlayerResponse = ' + _json.dumps({"endscreen": {"endscreenRenderer": {"elements": [
                {"endscreenElementRenderer": {"style": "VIDEO", "endpoint": {"watchEndpoint": {"videoId": "VID_AAAAAAA"}}, "title": {"simpleText": "Video A"}}},
                {"endscreenElementRenderer": {"style": "VIDEO", "endpoint": {"watchEndpoint": {"videoId": "VID_CCCCCCC"}}, "title": {"simpleText": "Video C"}}},
            ]}}}) + ';</script><script>var ytInitialData = {};</script>'
        else:
            body = '<script>var ytInitialPlayerResponse = {};</script><script>var ytInitialData = {};</script>'
        return _Resp(body)

    live.urllib.request.urlopen = _loop_open
    assert _real_up_next("https://www.youtube.com/watch?v=VID_AAAAAAA") == ("VID_BBBBBBB", "Video B")
    # Even if A were previously cached for B, once A was played, B skips A and picks C!
    live._up_next[("VID_BBBBBBB", True)] = ("VID_AAAAAAA", "Video A")
    assert live.cached_up_next("https://www.youtube.com/watch?v=VID_BBBBBBB") == ("", "")
    assert _real_up_next("https://www.youtube.com/watch?v=VID_BBBBBBB") == ("VID_CCCCCCC", "Video C")
    live._up_next.clear()
    live._yt_recent.clear()
finally:
    live.urllib.request.urlopen = _orig_open_loop

# Bilibili Up next: multi-part (?p=1 -> ?p=2) and related videos with anti-loop memory.
live._bili_up_next.clear()
live._bili_recent.clear()
_orig_open_bili = live.urllib.request.urlopen
try:
    def _bili_open(req, timeout=0):
        u = getattr(req, "full_url", str(req))
        if "pagelist" in u:
            if "BV1Part00001" in u:
                return _Resp(_json.dumps({"data": [{"part": "Intro"}, {"part": "Chapter 2"}]}))
            return _Resp(_json.dumps({"data": [{"part": "Single"}]}))
        if "related" in u:
            return _Resp(_json.dumps({"data": [
                {"bvid": "BV1Prev00000", "title": "Already Watched"},
                {"bvid": "BV1Next00002", "title": "Fresh Related"},
            ]}))
        return _Resp("{}")

    live.urllib.request.urlopen = _bili_open
    assert live.bili_up_next("https://www.bilibili.com/video/BV1Part00001/") == ("https://www.bilibili.com/video/BV1Part00001/?p=2", "P2: Chapter 2")
    live.note_bili_played("https://www.bilibili.com/video/BV1Prev00000/")
    assert live.bili_up_next("https://www.bilibili.com/video/BV1Single001/") == ("https://www.bilibili.com/video/BV1Next00002/", "Fresh Related")
    assert live.cached_bili_up_next("https://www.bilibili.com/video/BV1Single001/") == ("https://www.bilibili.com/video/BV1Next00002/", "Fresh Related")
    # Queue always takes priority over Bilibili/universal Up next in _up_next_info.
    store.clear()
    ns["apply"]({"url": "https://www.bilibili.com/video/BV1Single001/"})
    assert ns["_up_next_info"](ns["conf"](), "https://www.bilibili.com/video/BV1Single001/")["title"] == "Fresh Related"
    ns["apply"]({"queue_add": {"url": "https://example.org/q", "title": "Queued Next"}})
    assert ns["_up_next_info"](ns["conf"](), "https://www.bilibili.com/video/BV1Single001/")["title"] == "Queued Next"
    ns["apply"]({"queue_clear": True})
finally:
    live.urllib.request.urlopen = _orig_open_bili
    live._bili_up_next.clear()
    live._bili_recent.clear()

# Playback speed, customizable keys, and side_position validation, plus legacy empty-config defaults.
store.clear()
_def_c = ns["conf"]()
assert (_def_c["auto_scale"] is True and _def_c["side_position"] == "right" and _def_c["peek_key"] == "P"
        and _def_c["dialog_shortcut"] == "Ctrl+Shift+B" and _def_c["speeds"] == {}), _def_c
live.codecs = lambda q="auto", max_fps=0: ["--ovc=libvpx"]
_c_fast = live.convert_cmd("v", None, speed=1.5)
assert "--vf-add=lavfi=[setpts=PTS/1.50]" in _c_fast and "--af=lavfi=[atempo=1.50]" in _c_fast, _c_fast
_c_norm = live.convert_cmd("v", None, speed=1.0)
assert not any("setpts=" in c or "atempo=" in c for c in _c_norm), _c_norm
assert "--af=lavfi=[atempo=1.25]" in live.audio_cmd("a", speed=1.25)
store.clear()
ns["apply"]({"url": "https://example.com/v1.webm", "speeds": {"https://example.com/v1.webm": 1.5, "https://other": 2.0}})
assert store["speeds"] == {"https://example.com/v1.webm": 1.5}
assert ns["state"](True)["speeds"] == {"https://example.com/v1.webm": 1.5}
ns["apply"]({"peek_key": "o", "side_position": "left", "dialog_shortcut": "Ctrl+Alt+B"})
assert store["peek_key"] == "O" and store["side_position"] == "left" and store["dialog_shortcut"] == "Ctrl+Alt+B"
ns["apply"]({"peek_key": "", "side_position": "bogus"})
assert store["peek_key"] == "" and store["side_position"] == "left"
assert ns["_norm_peek_key"]("badkey!") == "P" and ns["_norm_peek_key"]("`") == "`" and ns["_norm_peek_key"]("f8") == "F8"

# fill_screen and manual card_scale validation & defaults.
store.clear()
_dc2 = ns["conf"]()
assert _dc2["fill_screen"] is True and _dc2["card_scale"] == 100, _dc2
assert ns["state"](True)["fill_screen"] is True and ns["state"](True)["card_scale"] == 100
ns["apply"]({"fill_screen": False, "card_scale": 135})
assert store["fill_screen"] is False and store["card_scale"] == 135
assert ns["state"](True)["fill_screen"] is False and ns["state"](True)["card_scale"] == 135
ns["apply"]({"fill_screen": "no", "card_scale": 10})
assert store["fill_screen"] is False and store["card_scale"] == 70
ns["apply"]({"card_scale": 500})
assert store["card_scale"] == 180
for _bad_cs in (True, float("nan"), float("inf"), "big"):
    ns["apply"]({"card_scale": _bad_cs})
    assert store["card_scale"] == 180, _bad_cs
ns["apply"]({"fill_screen": True, "card_scale": 100})
assert store["fill_screen"] is True and store["card_scale"] == 100

# Audited Up Next edge cases: single-fetch least-recently-watched fallback, malformed JSON, persistent yt_recent,
# multi-slot exclusion, stale advance() guard, rapid double-skip guard, and Bilibili least-recently-watched fallback.
live._yt_recent.clear()
live._yt_history.clear()
live._up_next.clear()
live._up_next_fallback.clear()
live._from_creator.clear()
live.seed_yt_recent(["OLD_VID_001", "MID_VID_002", "NEW_VID_003", "bad!", "MID_VID_002"])
assert live.yt_recent() == ["OLD_VID_001", "NEW_VID_003", "MID_VID_002"], live.yt_recent()

_orig_open_audit = live.urllib.request.urlopen
_orig_tm_audit = aqt.mw.taskman
_prev_yt_up_next_audit = live.yt_up_next
try:
    live.yt_up_next = _real_up_next
    _fetch_calls = []

    def _audit_open(req, timeout=0):
        u = getattr(req, "full_url", str(req))
        _fetch_calls.append(u)
        if "CUR_VID_004" in u:
            # Malformed ytInitialData JSON must not crash; end-screen candidates all already in _yt_recent.
            body = ('<script>var ytInitialPlayerResponse = ' + _json.dumps({"endscreen": {"endscreenRenderer": {"elements": [
                {"endscreenElementRenderer": {"style": "VIDEO", "endpoint": {"watchEndpoint": {"videoId": "NEW_VID_003"}}, "title": {"simpleText": "New"}}},
                {"endscreenElementRenderer": {"style": "VIDEO", "endpoint": {"watchEndpoint": {"videoId": "OLD_VID_001"}}, "title": {"simpleText": "Oldest"}}},
            ]}}}) + ';</script><script>var ytInitialData = {broken json!;</script>')
            return _Resp(body)
        if "SLOT_1_AAAA" in u:
            body = '<script>var ytInitialPlayerResponse = ' + _json.dumps({"endscreen": {"endscreenRenderer": {"elements": [
                {"endscreenElementRenderer": {"style": "VIDEO", "endpoint": {"watchEndpoint": {"videoId": "SLOT_2_BBBB"}}, "title": {"simpleText": "Slot 2"}}},
                {"endscreenElementRenderer": {"style": "VIDEO", "endpoint": {"watchEndpoint": {"videoId": "FRESH_CCCCC"}}, "title": {"simpleText": "Fresh"}}},
            ]}}}) + ';</script><script>var ytInitialData = {};</script>'
            return _Resp(body)
        return _Resp('<script>var ytInitialPlayerResponse = {};</script><script>var ytInitialData = {};</script>')

    live.urllib.request.urlopen = _audit_open
    # All candidates in _yt_recent -> picks least-recently-watched (OLD_VID_001) in ONE fetch (no second fetch).
    assert _real_up_next("https://www.youtube.com/watch?v=CUR_VID_004") == ("OLD_VID_001", "Oldest")
    assert len(_fetch_calls) == 1, _fetch_calls
    assert live.cached_up_next("https://www.youtube.com/watch?v=CUR_VID_004") == ("OLD_VID_001", "Oldest")

    # Persistent yt_recent via _note_played + seed_yt_recent across simulated restart.
    store.clear()
    ns["_yt_recent_seeded"] = False
    live._yt_recent.clear()
    ns["_note_played"]("https://www.youtube.com/watch?v=PERSIST_001")
    ns["_note_played"]("https://www.youtube.com/watch?v=PERSIST_002")
    assert store["yt_recent"] == ["PERSIST_001", "PERSIST_002"], store["yt_recent"]
    live._yt_recent.clear()
    ns["_yt_recent_seeded"] = False
    ns["_ensure_yt_recent_seeded"]()
    assert live.yt_recent() == ["PERSIST_001", "PERSIST_002"], live.yt_recent()

    # Multi-slot exclusion + stale advance() callback & rapid double-skip guard.
    store.clear()
    live._yt_recent.clear()
    live._up_next.clear()
    live._up_next_fallback.clear()
    ns["_advancing"].clear()
    ns["apply"]({"play_urls": ["https://www.youtube.com/watch?v=SLOT_1_AAAA", "https://www.youtube.com/watch?v=SLOT_2_BBBB"]})
    _pending = []
    aqt.mw.taskman = types.SimpleNamespace(run_in_background=lambda task, done: _pending.append((task, done)))
    ns["advance"]("https://www.youtube.com/watch?v=SLOT_1_AAAA", natural=False)
    ns["advance"]("https://www.youtube.com/watch?v=SLOT_1_AAAA", natural=False)  # rapid second click ignored
    assert len(_pending) == 1, _pending
    assert "SLOT_2_BBBB" in live.yt_recent(), live.yt_recent()

    # Simulate turning Backdrop off before the background callback completes -> must NOT re-enable or hijack!
    class _DoneFut:
        def __init__(self, res): self._r = res
        def result(self): return self._r

    ns["apply"]({"on": False})
    _task, _done = _pending[0]
    _res = _task()
    assert _res == ("FRESH_CCCCC", "Fresh"), _res  # skipped active SLOT_2_BBBB
    _done(_DoneFut(_res))
    assert store["on"] is False and "https://www.youtube.com/watch?v=FRESH_CCCCC" not in ns["active_urls"](), store
    assert "https://www.youtube.com/watch?v=SLOT_1_AAAA" not in ns["_advancing"]

    # Bilibili least-recently-watched fallback when all related items are already in _bili_recent.
    live._bili_up_next.clear()
    live._bili_recent.clear()
    live.note_bili_played("https://www.bilibili.com/video/BV1Oldest001/")
    live.note_bili_played("https://www.bilibili.com/video/BV1Newer0002/")
    live.urllib.request.urlopen = lambda req, timeout=0: _Resp(
        _json.dumps({"data": [{"bvid": "BV1Newer0002", "title": "Newer"}, {"bvid": "BV1Oldest001", "title": "Oldest"}]})
        if "related" in getattr(req, "full_url", str(req)) else _Resp("{}")
    )
    assert live.bili_up_next("https://www.bilibili.com/video/BV1Cur000003/") == ("https://www.bilibili.com/video/BV1Oldest001/", "Oldest")

    # ---- Spotify URL parsing, embed __NEXT_DATA__ + RGB colors, candidate scoring, ducking, and install gate ----
    assert ns["source"]("spotify:app", 0) == {"kind": "spotify", "src": "", "app": True}
    assert ns["source"]("https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT", 0)["kind"] == "spotify"
    assert ns["source"]("https://open.spotify.com/intl-es/playlist/37i9dQZF1DXcBWIGoYBM5M", 0)["kind"] == "spotify"
    assert spotify.parse_spotify_url("https://open.spotify.com/album/4aawyAB9vmqN3uQ7FjRGTy?si=1") == ("album", "4aawyAB9vmqN3uQ7FjRGTy")
    assert spotify.parse_spotify_url("https://open.spotify.com/collection/tracks") == ("liked", "tracks")

    # Parse Spotify embed __NEXT_DATA__ for both track and playlist + RGB album colors
    sample_track_html = '<script id="__NEXT_DATA__" type="application/json">' + _json.dumps({
        "props": {"pageProps": {"state": {"data": {"entity": {
            "type": "track", "id": "4cOdK2wGLETKBW3PvgPWqT", "name": "Never Gonna Give You Up",
            "duration": 213560, "artists": [{"name": "Rick Astley"}],
            "visualIdentity": {
                "backgroundBase": {"red": 0, "green": 89, "blue": 119},
                "backgroundTintedBase": {"red": 0, "green": 53, "blue": 81},
                "image": [{"url": "https://i.scdn.co/small", "maxWidth": 64, "maxHeight": 64},
                          {"url": "https://i.scdn.co/big", "maxWidth": 640, "maxHeight": 640}],
            },
        }}}}}
    }) + "</script>"
    parsed_t = spotify.parse_embed_html(sample_track_html, "track", "4cOdK2wGLETKBW3PvgPWqT")
    assert parsed_t["cover"] == "https://i.scdn.co/big", parsed_t
    assert parsed_t["bg"] == "rgb(0, 89, 119)" and parsed_t["bg_tint"] == "rgb(0, 53, 81)", parsed_t
    assert parsed_t["tracks"][0]["artist"] == "Rick Astley" and abs(parsed_t["tracks"][0]["duration"] - 213.56) < 0.01

    sample_pl_html = '<script id="__NEXT_DATA__" type="application/json">' + _json.dumps({
        "props": {"pageProps": {"state": {"data": {"entity": {
            "type": "playlist", "id": "PL1", "name": "Study Mix",
            "coverArt": {"sources": [{"url": "https://i.scdn.co/pl"}]},
            "trackList": [
                {"uri": "spotify:track:T1", "title": "Song One", "subtitle": "Artist\u00a0A", "duration": 180000},
                {"uri": "spotify:track:T2", "title": "Song Two", "subtitle": "Artist\u00a0B", "duration": 200000},
            ],
        }}}}}
    }) + "</script>"
    parsed_pl = spotify.parse_embed_html(sample_pl_html, "playlist", "PL1")
    assert len(parsed_pl["tracks"]) == 2 and parsed_pl["tracks"][0]["artist"] == "Artist A"

    # Candidate scoring prefers Topic studio audio & matching duration over live/remix
    s_topic = spotify._score_yt_candidate({"id": "a", "title": "Song One", "channel": "Artist A - Topic", "duration": 180}, "Song One", "Artist A", 180)
    s_live = spotify._score_yt_candidate({"id": "b", "title": "Song One (Live Remix)", "channel": "Random", "duration": 250}, "Song One", "Artist A", 180)
    assert s_topic > s_live

    # _remember_recent skips spotify:app; show_spotify_button defaults True and toggles cleanly
    store.clear()
    assert ns["conf"]()["show_spotify_button"] is True
    ns["apply"]({"show_spotify_button": False})
    assert store["show_spotify_button"] is False and ns["state"](True)["show_spotify_button"] is False
    ns["apply"]({"show_spotify_button": True})
    ns["play_url"]("spotify:app")
    assert store["url"] == "spotify:app" and store["recent"] == [], store

    # App install gate: when app_installed() is False, handle_spotify_button refuses connection & clears spotify_connected
    orig_app_installed = spotify.app_installed
    orig_app_cmd = spotify.app_cmd
    orig_app_poll = spotify.app_poll
    try:
        store["spotify_connected"] = True
        spotify.app_installed = lambda: False
        ns["handle_spotify_button"]()
        assert store["spotify_connected"] is False, store

        # Ducking saves and restores Spotify app volume without pausing Spotify on Off
        cmds = []
        spotify.app_installed = lambda: True
        spotify.app_cmd = lambda cmd, val=None: (cmds.append((cmd, val)), True)[1]
        with spotify._lock:
            spotify._app_state.clear()
            spotify._app_state.update({"running": True, "state": "playing", "playing": True, "volume": 80})
        aqt.mw.taskman = types.SimpleNamespace(run_in_background=lambda fn, done: done(_DoneFut(fn())))
        _run_sp, ns["run_spotify"] = ns["run_spotify"], lambda fn, done=None: (lambda f: (done(f) if done else None, f)[1])(_DoneFut(fn()))
        ns["play_url"]("spotify:app")
        ns["duck"](True)
        assert ("volume", 20) in cmds and ns["_spotify_ducked"] is True, cmds
        ns["duck"](False)
        assert ("volume", 80) in cmds and ns["_spotify_ducked"] is False, cmds
        ns["duck"](True)
        cmds.clear()
        ns["apply"]({"on": False})
        assert ("volume", 80) in cmds and not any(c[0] == "pause" for c in cmds), cmds

        # app_cached_state merges cached visual colors without flash
        with spotify._lock:
            spotify._visual_cache["TRK_CACHE"] = {"cover": "https://img/c", "bg": "rgb(11, 22, 33)", "bg_tint": "rgb(5, 10, 15)"}
            spotify._app_state.clear()
            spotify._app_state.update({"running": True, "state": "playing", "playing": True, "track_id": "TRK_CACHE", "volume": 60})
        merged = spotify.app_cached_state()
        assert merged["bg"] == "rgb(11, 22, 33)" and merged["cover"] == "https://img/c", merged

        # on_state_will_change to deckBrowser restores ducked Spotify volume without pausing Spotify
        ns["play_url"]("spotify:app")
        ns["duck"](True)
        cmds.clear()
        ns["on_state_will_change"]("deckBrowser", "review")
        assert ("volume", 60) in cmds and not any(c[0] == "pause" for c in cmds), cmds

        # show_mini_bar defaults True and toggles via apply
        assert ns["conf"]()["show_mini_bar"] is True
        ns["apply"]({"show_mini_bar": False})
        assert store["show_mini_bar"] is False and ns["state"](True)["show_mini_bar"] is False
        ns["apply"]({"show_mini_bar": True})

        # _sp_failed prevents repeated go_spotify lookups until re-played or reset
        sp_calls = []
        orig_web_res = spotify.web_resolve
        orig_exists = ns["os"].path.exists
        class _ErrFut:
            def __init__(self, exc): self._e = exc
            def result(self): raise self._e
        def _run_bg(fn, done):
            try:
                done(_DoneFut(fn()))
            except Exception as exc:
                done(_ErrFut(exc))
        try:
            aqt.mw.taskman = types.SimpleNamespace(run_in_background=_run_bg)
            ns["os"].path.exists = lambda _p: True
            spotify.web_resolve = lambda *a, **k: (sp_calls.append(1), (_ for _ in ()).throw(RuntimeError("empty-spotify")))[1]
            bad_sp = "https://open.spotify.com/playlist/PRIVATE123"
            ns["play_url"](bad_sp)
            ns["go_spotify"](bad_sp)
            ns["go_spotify"](bad_sp)  # skipped because in _sp_failed
            assert len(sp_calls) == 1 and bad_sp in ns["_sp_failed"], (sp_calls, ns["_sp_failed"])
            ns["play_url"](bad_sp)  # explicit replay clears _sp_failed
            assert bad_sp not in ns["_sp_failed"]
        finally:
            spotify.web_resolve = orig_web_res
            ns["os"].path.exists = orig_exists
            ns["_sp_failed"].clear()

        # go_prev steps back through _play_history for single videos, and calls switch_album(-1) for playlists
        ns["_play_history"].clear()
        ns["play_url"]("https://www.youtube.com/watch?v=VID_OLD_111")
        ns["_swap_to"]("https://www.youtube.com/watch?v=VID_OLD_111", "https://www.youtube.com/watch?v=VID_NEW_222", "New")
        assert store["url"] == "https://www.youtube.com/watch?v=VID_NEW_222"
        ns["go_prev"]("https://www.youtube.com/watch?v=VID_NEW_222")
        assert store["url"] == "https://www.youtube.com/watch?v=VID_OLD_111", store
        cmds.clear()
        # _activate_spotify_app replaces an active video instead of opening a side-by-side split
        ns["play_url"]("https://www.youtube.com/watch?v=VID_SINGLE_999")
        assert store["urls"] == ["https://www.youtube.com/watch?v=VID_SINGLE_999"], store
        ns["_activate_spotify_app"]()
        assert store["urls"] == ["spotify:app"], store
        ns["set_shuffle"](True)
        assert ("shuffle", True) in cmds, cmds
        ns["go_prev"]("spotify:app")
        assert ("prev", None) in cmds, cmds

        # Mini queue popover: YouTube playlist, Spotify web playlist, and manual Up Next queue reorder/remove/jump
        yt_link = "https://www.youtube.com/watch?v=YT_LIST_0&list=PL_TEST_123"
        with live._lock:
            live._yt_lists[yt_link] = {
                "list_id": "PL_TEST_123",
                "ids": ["A0", "B1", "C2", "D3"],
                "titles": ["Track A", "Track B", "Track C", "Track D"],
                "order": [0, 1, 2, 3],
                "pos": 0,
                "shuffled": False,
            }
        try:
            assert [x["title"] for x in live.yt_list_upcoming(yt_link)] == ["Track B", "Track C", "Track D"]
            assert live.yt_list_move(yt_link, 2, 0) is True
            assert [x["title"] for x in live.yt_list_upcoming(yt_link)] == ["Track D", "Track B", "Track C"]
            assert live.yt_list_remove(yt_link, 1) is True
            assert [x["title"] for x in live.yt_list_upcoming(yt_link)] == ["Track D", "Track C"]
            assert live.yt_list_jump(yt_link, 1) is True
            assert [x["title"] for x in live.yt_list_upcoming(yt_link)] == []
            assert live.yt_list_move(yt_link, 0, 5) is False
        finally:
            with live._lock:
                live._yt_lists.pop(yt_link, None)

        sp_pl = "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M"
        with spotify._lock:
            spotify._web_slots[sp_pl] = {
                "list_id": "37i9dQZF1DXcBWIGoYBM5M",
                "tracks": [
                    {"title": "Song 0", "artist": "Art"},
                    {"title": "Song 1", "artist": "Art"},
                    {"title": "Song 2", "artist": "Art"},
                ],
                "order": [0, 1, 2],
                "index": 0,
                "shuffled": False,
            }
        try:
            assert [x["title"] for x in spotify.web_upcoming(sp_pl)] == ["Song 1 — Art", "Song 2 — Art"]
            assert spotify.web_move(sp_pl, 0, 1) is True
            assert [x["title"] for x in spotify.web_upcoming(sp_pl)] == ["Song 2 — Art", "Song 1 — Art"]
            assert spotify.web_remove(sp_pl, 0) is True
            assert [x["title"] for x in spotify.web_upcoming(sp_pl)] == ["Song 1 — Art"]
        finally:
            with spotify._lock:
                spotify._web_slots.pop(sp_pl, None)

        store["queue"] = [
            {"url": "https://example.com/q1.mp4", "title": "Q1"},
            {"url": "https://example.com/q2.mp4", "title": "Q2"},
            {"url": "https://example.com/q3.mp4", "title": "Q3"},
        ]
        ns["play_url"]("https://www.youtube.com/watch?v=VID_BASE_1")
        ns["apply"]({"queue_move": {"source": "queue", "from": 0, "to": 2}})
        assert [x["title"] for x in store["queue"]] == ["Q2", "Q3", "Q1"], store["queue"]
        ns["apply"]({"queue_remove": {"source": "queue", "index": 1}})
        assert [x["title"] for x in store["queue"]] == ["Q2", "Q1"], store["queue"]
        ns["apply"]({"queue_jump": {"source": "queue", "index": 1}})
        assert store["url"] == "https://example.com/q1.mp4", store
        assert [x["title"] for x in store["queue"]] == ["Q2"], store["queue"]

        # Spotify Web API PKCE + live queue + jump + error/security audit
        assert spotify.validate_client_id("  AbCdEf0123456789aBcDeF0123456789  ") == "abcdef0123456789abcdef0123456789"
        assert spotify.validate_client_id("not-a-valid-id") == ""
        v1, c1 = spotify.api_make_pkce()
        v2, _ = spotify.api_make_pkce()
        assert len(v1) >= 43 and v1 != v2 and "=" not in c1
        auth_url = spotify.api_authorize_url("abcdef0123456789abcdef0123456789", spotify.OAUTH_REDIRECT_URI, c1, "st123")
        assert auth_url.startswith("https://accounts.spotify.com/authorize?")
        assert "127.0.0.1" in auth_url and "localhost" not in auth_url and "code_challenge_method=S256" in auth_url

        # Callback server CSRF rejection + valid code acceptance + /favicon.ico ignore
        import http.client as _hc, urllib.error as urllib_error
        cb_res1 = []
        srv1, uri1, stop1 = spotify.api_start_callback_server("expected_state", cb_res1.append)
        conn1 = _hc.HTTPConnection("127.0.0.1", srv1.server_port, timeout=3)
        conn1.request("GET", "/favicon.ico")
        assert conn1.getresponse().status == 404
        conn1.request("GET", "/spotify/callback?code=abc&state=wrong")
        assert conn1.getresponse().status == 400
        conn1.close()
        stop1()
        assert cb_res1 and cb_res1[0]["error"] == "state_mismatch", cb_res1

        cb_res2 = []
        srv2, uri2, stop2 = spotify.api_start_callback_server("good_state", cb_res2.append)
        conn2 = _hc.HTTPConnection("127.0.0.1", srv2.server_port, timeout=3)
        conn2.request("GET", "/spotify/callback?code=authcode99&state=good_state")
        r2 = conn2.getresponse()
        body2 = r2.read()
        conn2.close()
        stop2()
        assert r2.status == 200 and b"Spotify Queue Connected" in body2
        assert cb_res2 == [{"code": "authcode99"}], cb_res2

        # Token exchange, refresh, queue parsing (tracks/episodes/null/local), 429/401/403, and queue jump
        import tempfile, io, json as _json, stat as _stat
        orig_sp_open = spotify.urllib.request.urlopen
        orig_addon_dir = ns["ADDON_DIR"]
        api_calls = []

        class _FakeResp:
            def __init__(self, status, body_dict, headers=None):
                self.status = status
                self._raw = _json.dumps(body_dict).encode("utf-8") if body_dict is not None else b""
                self.headers = headers or {}
            def read(self): return self._raw
            def __enter__(self): return self
            def __exit__(self, *a): return False

        with tempfile.TemporaryDirectory() as tmp_addon:
            ns["ADDON_DIR"] = tmp_addon
            try:
                api_mode = {"step": 0}
                def fake_sp_open(req, timeout=10):
                    url = req.full_url
                    method = req.get_method()
                    api_calls.append((method, url))
                    if url.endswith("/api/token"):
                        body = req.data.decode("utf-8")
                        if "authorization_code" in body:
                            return _FakeResp(200, {"access_token": "tok_1", "refresh_token": "ref_1", "expires_in": 3600})
                        if api_mode.get("expire_refresh"):
                            raise urllib_error.HTTPError(url, 400, "Bad", {}, io.BytesIO(b'{"error":"invalid_grant"}'))
                        return _FakeResp(200, {"access_token": "tok_refreshed", "expires_in": 3600})
                    if url.endswith("/me/player/queue"):
                        if api_mode.get("q_status") == 429:
                            raise urllib_error.HTTPError(url, 429, "Rate", {"Retry-After": "6"}, io.BytesIO(b"{}"))
                        if api_mode.get("q_status") == 403:
                            raise urllib_error.HTTPError(url, 403, "Premium", {}, io.BytesIO(b'{"error":{"message":"Player command failed: Premium required"}}'))
                        return _FakeResp(200, {
                            "queue": [
                                None,
                                {"is_local": True, "uri": "spotify:local:a:b:1", "name": "Local"},
                                {"uri": "spotify:track:1111111111111111111111", "name": "First Track", "artists": [{"name": "Artist A"}]},
                                {"uri": "spotify:episode:2222222222222222222222", "name": "Pod Ep", "show": {"name": "Med Show"}},
                            ]
                        })
                    if url.endswith("/me/player"):
                        return _FakeResp(200, {"device": {"id": "dev_mac"}, "context": {"uri": "spotify:playlist:37i9dQZF1DXcBWIGoYBM5M"}})
                    if "/me/player/play" in url:
                        payload = _json.loads(req.data.decode("utf-8"))
                        if "context_uri" in payload and api_mode.get("fail_context_play"):
                            raise urllib_error.HTTPError(url, 404, "Not in context", {}, io.BytesIO(b"{}"))
                        api_calls.append(("PLAY_BODY", payload))
                        return _FakeResp(204, None)
                    raise AssertionError("Unexpected URL: " + url)

                spotify.urllib.request.urlopen = fake_sp_open
                ex = spotify.api_exchange_code(tmp_addon, "abcdef0123456789abcdef0123456789", "code1", uri2, v1)
                assert ex["ok"] is True and spotify.api_is_connected(tmp_addon) is True
                if os.name != "nt":
                    mode_bits = os.stat(spotify._auth_path(tmp_addon)).st_mode & 0o777
                    assert mode_bits == 0o600, oct(mode_bits)

                # Refresh preserves existing refresh_token when Spotify omits it
                assert spotify.api_access_token(tmp_addon, force_refresh=True) == "tok_refreshed"
                assert spotify.api_load_auth(tmp_addon)["refresh_token"] == "ref_1"

                # Queue fetch filters local/null, formats tracks & episodes
                q_res = spotify.api_fetch_queue(tmp_addon, force=True)
                assert [x["title"] for x in q_res["items"]] == ["First Track — Artist A", "Pod Ep — Med Show"], q_res
                assert q_res["error"] == ""

                # _queue_view + _up_next_info surface live Spotify queue
                store["queue"] = []
                ns["play_url"]("spotify:app")
                qv = ns["_queue_view"](store, "spotify:app")
                assert qv["is_spotify_app"] is True and qv["spotify_api_connected"] is True
                assert [x["source"] for x in qv["items"]] == ["spotify_api", "spotify_api"]
                up_sp = ns["_up_next_info"](store, "spotify:app")
                assert up_sp["title"] == "First Track — Artist A", up_sp

                # Jump index 0 uses instant AppleScript `next`; index 1 uses context_uri + offset, falling back to `uris`
                cmds.clear()
                assert spotify.api_jump_queue(tmp_addon, 0, q_res["items"][0]["uri"]) is True
                assert ("next", None) in cmds
                api_mode["fail_context_play"] = True
                assert spotify.api_jump_queue(tmp_addon, 1, q_res["items"][1]["uri"]) is True
                assert ("PLAY_BODY", {"uris": ["spotify:episode:2222222222222222222222"]}) in api_calls
                # Reject malformed injection URI cleanly
                assert spotify.api_jump_queue(tmp_addon, 2, 'spotify:track:bad" & do shell script "id') is False

                # 403 -> premium error; 429 -> rate_limit backoff; invalid_grant -> logout + expired
                api_mode["q_status"] = 403
                assert spotify.api_fetch_queue(tmp_addon, force=True)["error"] == "premium"
                api_mode["q_status"] = 429
                assert spotify.api_fetch_queue(tmp_addon, force=True)["error"] == "rate_limit"
                api_mode["expire_refresh"] = True
                assert spotify.api_access_token(tmp_addon, force_refresh=True) == ""
                assert spotify.api_is_connected(tmp_addon) is False and spotify.api_cached_queue()["error"] == "expired"
            finally:
                spotify.api_logout(tmp_addon)
                spotify.urllib.request.urlopen = orig_sp_open
                ns["ADDON_DIR"] = orig_addon_dir
    finally:
        spotify.app_installed = orig_app_installed
        spotify.app_cmd = orig_app_cmd
        spotify.app_poll = orig_app_poll
finally:
    live.urllib.request.urlopen = _orig_open_audit
    aqt.mw.taskman = _orig_tm_audit
    live.yt_up_next = _prev_yt_up_next_audit
    live._yt_recent.clear()
    live._yt_history.clear()
    live._up_next.clear()
    live._up_next_fallback.clear()
    live._from_creator.clear()
    live._bili_up_next.clear()
    live._bili_recent.clear()
    ns["_advancing"].clear()
print("ok")

# Pages with Backdrop: Side by side = a page inside Anki (layer.py); Behind Anki = a browser window (player.py, Mac).
import json
import tempfile as _tf
_store = {}
_orig_get, _orig_write = aqt.mw.addonManager.getConfig, getattr(aqt.mw.addonManager, "writeConfig", None)
aqt.mw.addonManager.getConfig = lambda n: dict(_store)
aqt.mw.addonManager.writeConfig = lambda n, c: (_store.clear(), _store.update(c))
aqt.mw.col = object()
_saved_fns = {k: ns[k] for k in ("player_available", "tooltip", "refresh")}
_tips, _refreshes = [], []
ns["player_available"] = lambda: True
ns["tooltip"] = lambda msg, period=0: _tips.append(msg)
ns["refresh"] = lambda *a, **k: _refreshes.append(1)
try:
    assert "glass" not in ns["DEFAULTS"] and ns["DEFAULTS"]["glass_bg"] == 0 and ns["DEFAULTS"]["resize_cards"] is False
    assert "folders" not in ns["DEFAULTS"] and ns["DEFAULTS"]["favorites"] == []
    assert ns["DEFAULTS"]["side_browser_home"] == "https://www.google.com/"
    assert ns["DEFAULTS"]["side_browser_shortcut"] == "Ctrl+Shift+S"
    assert ns["_glass_bg"]({"glass_bg": 250}) == 100 and ns["_glass_bg"]({"glass_bg": "x"}) == 0 and ns["_glass_bg"]({"glass_bg": True}) == 0
    assert ns["_norm_side_home"]("chatgpt.com") == "https://chatgpt.com"
    assert ns["_norm_side_home"]("not a url") == "https://www.google.com/"
    want = ns["_player_want"]
    base = dict(ns["DEFAULTS"])
    # Behind Anki: only the link you chose to play behind, completely independent of Side Browser.
    ns["_pl_behind"] = "https://www.netflix.com/watch/1"
    assert want({**base, "on": True, "url": "https://www.netflix.com/watch/1"}) == ("behind", "https://www.netflix.com/watch/1")
    assert want({**base, "on": False, "url": "https://www.netflix.com/watch/1"}) == (None, None)
    assert want({**base, "on": True, "url": "https://other.example/v"}) == (None, None)
    # Side Browser is completely independent of Backdrop video and Behind Anki (can run alongside both!).
    ns["_pane_open"] = True
    assert ns["_pane_want"]() is True
    assert want({**base, "on": True, "url": "https://www.netflix.com/watch/1"}) == ("behind", "https://www.netflix.com/watch/1")
    # No Chrome-family browser: Side Browser still works (it's inside Anki); Behind Anki doesn't.
    ns["player_available"] = lambda: False
    assert ns["_pane_want"]() is True
    assert want({**base, "on": True, "url": "https://www.netflix.com/watch/1"}) == (None, None)
    ns["_pl_behind"] = None
    ns["_pane_open"] = False
    ns["player_available"] = lambda: True

    # Independent Side Browser lifecycle: toggle hides without destroying, close_side_browser destroys & unloads.
    closed_calls, hide_calls, media_calls = [], [], []
    fake_pane = types.SimpleNamespace(
        navigate=lambda u: None, closed=False,
        hide=lambda: hide_calls.append(1),
        close_layer=lambda: closed_calls.append(1),
        media=lambda **kw: media_calls.append(kw),
        info={"url": "https://www.google.com/search?q=nephron", "title": "nephron - Google"},
    )
    aqt.mw.state = "review"
    ns["_pane"] = fake_pane
    ns["_pane_open"] = True
    # Backdrop pause and volume NEVER touch the independent Side Browser!
    ns["_player_pause"](True)
    ns["_player_volume"]()
    assert media_calls == [], media_calls
    # Edge tab toggle hides without closing (keeps page alive in memory).
    ns["toggle_side_browser"]()
    assert ns["_pane_open"] is False and hide_calls == [1] and closed_calls == [] and ns["_pane"] is fake_pane
    # Reopen via toggle: instant show, same pane object still alive.
    ns["toggle_side_browser"]()
    assert ns["_pane_open"] is True and ns["_pane"] is fake_pane
    # Leaving study screens immediately hides the Side Browser without destroying it (zero flicker over Deck List).
    ns["on_state_will_change"]("deckBrowser", "review")
    assert len(hide_calls) == 2 and ns["_pane"] is fake_pane and ns["_pane_open"] is True
    # Switching side_position clears _pane_rect so it never flashes on the old side.
    ns["_pane_rect"] = (800.0, 34.0, 480.0, 766.0)
    ns["apply"]({"side_position": "left"})
    assert ns["_pane_rect"] is None
    ns["apply"]({"side_position": "right"})
    # × close_side_browser: unloads and destroys the pane cleanly.
    ns["close_side_browser"]()
    assert ns["_pane_open"] is False and closed_calls == [1] and ns["_pane"] is None
    # Toggling on deckBrowser gives a helpful tooltip and stays closed.
    aqt.mw.state = "deckBrowser"
    _tips.clear()
    ns["toggle_side_browser"]()
    assert ns["_pane_open"] is False and "Open a deck" in _tips[-1], _tips
    aqt.mw.state = "review"

    # The Side Browser address bar: links open, search terms use Google (or DuckDuckGo if DDG home is chosen).
    went = []
    ns["_pane"] = types.SimpleNamespace(navigate=went.append, closed=False, info={"url": "", "title": ""})
    _store.update({**base, "side_browser_home": "https://www.google.com/"})
    for text, url in (("loop of henle", "https://www.google.com/search?q=loop+of+henle"),
                      ("uptodate.com", "https://uptodate.com"), ("nih.gov/health/x?y=1", "https://nih.gov/health/x?y=1"),
                      ("https://a.example/p q", "https://a.example/p q"), ("nephron", "https://www.google.com/search?q=nephron"),
                      ("  ", None)):
        went.clear()
        ns["_pane_go"](text)
        assert went == ([url] if url else []), (text, went)
    _store.update({"side_browser_home": "https://duckduckgo.com/"})
    went.clear()
    ns["_pane_go"]("nephron")
    assert went == ["https://duckduckgo.com/?q=nephron"], went
    _store.update({"side_browser_home": "https://www.google.com/"})

    # Where the page wants Behind Anki & Side Browser: separate rects, nonsense sizes ignored.
    placed = []
    _orig_soon, _orig_reclear = ns["_place_soon"], ns["seethrough"].reclear
    ns["_place_soon"] = lambda: placed.append((ns["_pl_rect"], ns["_pane_rect"]))
    ns["seethrough"].reclear = lambda: None
    try:
        ns["_pl_rect"] = ns["_pane_rect"] = None
        ns["_player_cmd"]({"act": "rect", "x": 0, "y": 0, "w": float("nan"), "h": 400})
        ns["_player_cmd"]({"act": "rect", "x": 0, "y": 0, "w": 10, "h": 400})
        ns["_player_cmd"]({"act": "pane_rect", "x": "a", "y": 0, "w": 500, "h": 400})
        assert placed == [] and ns["_pl_rect"] is None and ns["_pane_rect"] is None, placed
        ns["_player_cmd"]({"act": "rect", "x": 0, "y": 0, "w": 800, "h": 800})
        ns["_player_cmd"]({"act": "pane_rect", "x": 800, "y": 34, "w": 480, "h": 766})
        assert ns["_pl_rect"] == (0.0, 0.0, 800.0, 800.0) and ns["_pane_rect"] == (800.0, 34.0, 480.0, 766.0), placed
    finally:
        ns["_place_soon"], ns["seethrough"].reclear = _orig_soon, _orig_reclear
        ns["_pane"] = None
        ns["_pl_mode"] = None
        ns["_pl_rect"] = ns["_pane_rect"] = None
    # A link that won't play inside Anki: offers "Play behind Anki" (never hijacks Side Browser).
    _store.update({**base, "on": True, "url": "https://www.netflix.com/watch/1"})
    ns["_offer_behind"]("https://www.netflix.com/watch/1", "Netflix doesn't allow being shown inside other apps.")
    assert ns["_pl_offer"] == "https://www.netflix.com/watch/1" and _refreshes and "Play behind Anki" in _tips[-1], _tips
    st = ns["_player_state"](ns["conf"]())
    assert st["offer"] == "https://www.netflix.com/watch/1" and st["mode"] is None, st
    ns["_pl_offer"] = None
    ns["player_available"] = lambda: False
    _orig_mac = ns["player"].IS_MAC
    ns["player"].IS_MAC = True
    ns["_offer_behind"]("https://www.netflix.com/watch/1", "Nope.")
    assert "install Chrome or Edge" in _tips[-1] and ns["_pl_offer"] is None, _tips
    ns["player"].IS_MAC = _orig_mac
finally:
    for k, v in _saved_fns.items():
        ns[k] = v
    ns["_pl_behind"] = ns["_pl_offer"] = None
    aqt.mw.addonManager.getConfig = _orig_get
    if _orig_write is None:
        del aqt.mw.addonManager.writeConfig
    else:
        aqt.mw.addonManager.writeConfig = _orig_write
    del aqt.mw.col
    ns["_local_cache"] = None

# player.py on its own: which browser, the private profile, what is wiped.
P = ns["player"]
_orig = (P.IS_MAC, P._app_path, P.default_browser_id)
try:
    P.IS_MAC = True
    have = {"Google Chrome": "/A/chrome", "Microsoft Edge": "/A/edge"}
    P._app_path = lambda name: have.get(name)
    P.default_browser_id = lambda: "com.microsoft.edgemac"
    assert P.find_browser() == ("Microsoft Edge", "/A/edge")  # your default browser, when it is Chrome-family
    P.default_browser_id = lambda: "com.apple.safari"
    assert P.find_browser() == ("Google Chrome", "/A/chrome")  # else the first one installed
    have.clear()
    assert P.find_browser() is None
    P.IS_MAC = False
    have["Google Chrome"] = "/A/chrome"
    assert P.find_browser() is None  # Mac only for now
finally:
    P.IS_MAC, P._app_path, P.default_browser_id = _orig
tmp = _tf.mkdtemp()
prof = P.profile_dir(tmp)
assert os.stat(prof).st_mode & 0o777 == 0o700 and prof == os.path.join(tmp, "backdrop_player")
prefs = json.load(open(os.path.join(prof, "Default", "Preferences")))
assert prefs["credentials_enable_service"] is False and prefs["autofill"]["profile_enabled"] is False
assert os.stat(os.path.join(prof, "Default", "Preferences")).st_mode & 0o777 == 0o600
for name in ("History", "Visited Links", "Login Data", "Cookies"):
    open(os.path.join(prof, "Default", name), "w").close()
os.makedirs(os.path.join(prof, "Default", "Sessions"))
os.makedirs(os.path.join(prof, "Default", "Local Storage"))
P.scrub(prof)
left = sorted(os.listdir(os.path.join(prof, "Default")))
assert left == ["Cookies", "Local Storage", "Preferences"], left  # sign-ins stay, the rest goes
P.forget_all(tmp)
assert not os.path.exists(prof)
assert "__bdKey" in P.KEY_SCRIPT and "INPUT|TEXTAREA" in P.KEY_SCRIPT

# The show must sit right behind Anki: another app's window in between (over the show) means it must come forward.
ST = ns["seethrough"]
me = os.getpid()
show = (900, 40, 540, 800)
assert ST.covered_between([(me, 7, (0, 0, 1440, 900)), (555, 9, show)], 7, 555) is False
assert ST.covered_between([(me, 7, (0, 0, 1440, 900)), (321, 3, (850, 100, 400, 400)), (555, 9, show)], 7, 555) is True
assert ST.covered_between([(me, 7, (0, 0, 1440, 900)), (321, 3, (0, 0, 300, 300)), (555, 9, show)], 7, 555) is False  # not over it
assert ST.covered_between([(me, 7, (0, 0, 1440, 900)), (me, 8, (900, 40, 400, 400)), (555, 9, show)], 7, 555) is False  # Anki's own
assert ST.covered_between([(555, 9, show), (me, 7, (0, 0, 1440, 900))], 7, 555) is True  # in front of Anki: put it back
assert ST.covered_between([(321, 3, show)], 7, 555) is False  # Anki not on screen: nothing to fix
# The page layer's script (every page and frame): P outside a text box goes back to Anki; Anki's volume and pause
# reach other sites' players inside the page too; nothing in it can reach Anki beyond that one key line.
L = ns["layer"]
FS = L.FRAME_SCRIPT
assert "INPUT|TEXTAREA" in FS and 'console.log("__bdkey:" + kind)' in FS and L._KEY == "__bdkey:"
assert "postMessage({ __bdMedia: act }" in FS and "setRunsOnSubFrames(True)" in open(L.__file__).read()
assert "PlaybackRequiresUserGesture, False" in open(L.__file__).read() and "req.accept()" in open(L.__file__).read()
# No two top-level functions share a name in any module (the later one silently replaces the earlier).
import ast as _ast
for _mod in ("__init__.py", "live.py", "layer.py", "player.py", "seethrough.py", "spotify.py"):
    _path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backdrop_video", _mod)
    _names = [n.name for n in _ast.parse(open(_path).read()).body if isinstance(n, (_ast.FunctionDef, _ast.AsyncFunctionDef, _ast.ClassDef))]
    _dupes = sorted({n for n in _names if _names.count(n) > 1})
    assert not _dupes, (_mod, _dupes)
ns["run_spotify"] = _run_sp

# ---- Audit, 2026-12-22 -------------------------------------------------------------------------------------------
# Only YouTube's own links are YouTube: other sites use ?list= and ?v= too.
assert source("https://vimeo.com/1234?list=abc", 0)["kind"] == "page"
assert source("https://example.com/rain.mp4?list=1", 0)["kind"] == "video"
assert source("https://notyoutube.com/watch?v=jfKfPfyJRdk", 0)["kind"] == "page"
assert source("HTTPS://YOUTU.BE/jfKfPfyJRdk", 0)["kind"] == "youtube"
# A malformed link that got saved must not break the card page.
_a, _b, _bad = "https://example.com/a.webm", "https://example.com/b.webm", "http://[bad"
for _msg in ({"queue_add": {"url": _bad}}, {"play_urls": [_a, _bad]}, {"url": _bad}, {"toggle_favorite": {"url": _bad}}):
    store.clear(); store.update(on=True, url=_a, urls=[_a])
    ns["on_js_message"]((False, None), "backdrop:set:" + __import__("json").dumps(_msg), None)
    ns["start_js"](ns["state"](True))
# Saved settings of the wrong kind fall back to their defaults.
for _k, _v in {"recent": None, "volume": "50", "muted": 5, "url": 5, "quick_links": 5, "title": None, "time": "x"}.items():
    store.clear(); store.update(on=True, url=_a, urls=[_a]); store[_k] = _v
    ns["state"](True), ns["_player_vol"](), ns["quick_links"](), ns["set_title"]("t", _a), ns["play_url"](_b)
store.clear(); store.update(recent=["x", {"title": "t"}, {"url": _a, "title": "A"}])
assert ns["conf"]()["recent"] == [{"url": _a, "title": "A"}]
# The end of a video never leaves a stopped picture: queued itself, or the pick is already on screen.
_keep = {k: ns[k] for k in ("_js_repeat", "_swap_to", "_note_played")}
_did = []
ns.update(_js_repeat=lambda u: _did.append(("again", u)), _swap_to=lambda o, n, *a, **k: _did.append(("play", n)), _note_played=lambda u: None)
for _natural, _urls, _q, _want in ((True, [_a], [_a], ("again", _a)), (True, [_a, _b], [_b], ("again", _a)),
                                   (True, [_a], [_b], ("play", _b)), (False, [_a], [_a, _b], ("play", _b))):
    store.clear(); store.update(on=True, url=_a, urls=_urls, queue=[{"url": u, "title": ""} for u in _q]); _did.clear()
    ns["advance"](_a, _natural)
    assert _did == [_want], (_natural, _urls, _q, _did)
ns.update(_keep)
ns["_js_repeat"] = lambda u: _did.append(("again", u))
store.clear(); store.update(on=True, url=_a, urls=[_a, _b]); _did.clear()
ns["_swap_to"](_a, _b)
assert _did == [("again", _a)]
ns.update(_keep)
# Background work never waits in the line that answering a card uses, and Spotify commands keep their order.
_flags = []
def _rib(task, on_done=None, args=None, uses_collection=True): _flags.append(uses_collection)
_tm = aqt.mw.taskman
aqt.mw.taskman = types.SimpleNamespace(run_in_background=_rib, run_on_main=lambda f: f())
ns["_bg_flag"] = None
ns["run_bg"](lambda: None, lambda f: None)
assert _flags == [False]
aqt.mw.taskman = types.SimpleNamespace(run_in_background=lambda task, on_done=None, args=None: _flags.append("old"))
ns["_bg_flag"] = None
ns["run_bg"](lambda: None, lambda f: None)  # Anki before 23.12 has no such flag
assert _flags == [False, "old"]
aqt.mw.taskman, ns["_bg_flag"] = _tm, None
_src = open(os.path.join(pkg_dir, "__init__.py")).read()
assert _src.count("taskman.run_in_background(") == 2, "use run_bg / run_spotify"  # both inside run_bg
_order = []
_futs = [ns["run_spotify"](lambda i=i: (__import__("time").sleep(0.02 if i == 0 else 0), _order.append(i))) for i in range(4)]
[f.result(5) for f in _futs]
assert _order == [0, 1, 2, 3]
# A helper download cut off partway is refused and the old one kept.
import io, tempfile, zipfile
_z = io.BytesIO(); _zf = zipfile.ZipFile(_z, "w"); _zf.writestr("yt_dlp/__init__.py", "x=1\n" * 5000); _zf.close()
_open = live.urllib.request.urlopen
with tempfile.TemporaryDirectory() as _d:
    live.urllib.request.urlopen = lambda *a, **k: io.BytesIO(_z.getvalue())
    live.download_helper(_d)
    live.urllib.request.urlopen = lambda *a, **k: io.BytesIO(_z.getvalue()[:300])
    try:
        live.download_helper(_d); raise SystemExit("a broken download was accepted")
    except RuntimeError:
        pass
    assert open(live.helper_path(_d), "rb").read() == _z.getvalue() and len(os.listdir(os.path.join(_d, "user_files"))) == 1
live.urllib.request.urlopen = _open

# Anki 26.11 for Mac: its mpv writes no video Anki's browser plays, so the Anki team's earlier one is fetched once.
import hashlib
import importlib.util
_spec = importlib.util.spec_from_file_location("live_fresh", os.path.join(pkg_dir, "live.py"))  # untouched by the stubs above
lv = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(lv)
_plat, _mach = sys.platform, lv.platform.machine
_z = io.BytesIO(); _zf = zipfile.ZipFile(_z, "w"); _zf.writestr("anki_audio/mpv", "#!/bin/sh\n"); _zf.writestr("anki_audio/libs/x.dylib", "x"); _zf.close()
def _fake_run(cmd, **k):
    own = "backdrop_converter" in cmd[0]
    return types.SimpleNamespace(stdout=("  --ovc=libvpx           x\n" if own else "  --ovc=mpeg4  x\n") if "--ovc=help" in cmd else ("  --oac=libopus x\n" if own else "  --oac=vorbis x\n"))
with tempfile.TemporaryDirectory() as _d:
    try:
        sys.platform, lv.platform.machine = "darwin", lambda: "arm64"
        lv.subprocess = types.SimpleNamespace(run=_fake_run, SubprocessError=Exception)
        lv.converter_home, lv._codec_help, lv._use_converter = (lambda: _d), None, False
        lv.CONVERTER_FILES = {"arm64": ("https://x.test/w.whl", hashlib.sha256(_z.getvalue()).hexdigest())}
        assert lv.needs_converter() and not lv.codecs()
        lv.urllib.request.urlopen = lambda *a, **k: io.BytesIO(_z.getvalue()[:-9])  # cut off, or not the known file
        try:
            lv.download_converter(); raise SystemExit("a wrong converter was accepted")
        except RuntimeError:
            assert lv.needs_converter() and os.listdir(os.path.join(_d, "backdrop_converter")) == []
        lv.urllib.request.urlopen = lambda *a, **k: io.BytesIO(_z.getvalue())
        lv.download_converter()
        assert not lv.needs_converter() and lv.mpv() == [lv.converter_path()] and os.access(lv.converter_path(), os.X_OK)
        assert "--ovc=libvpx" in lv.codecs() and "--oac=libopus" in lv.codecs()
        os.remove(lv.converter_path())  # removed by hand: Anki's own again, no crash
        assert "backdrop_converter" not in lv.mpv()[0]
        lv._codec_help, lv._use_converter = None, False
        lv.subprocess = types.SimpleNamespace(run=lambda *a, **k: types.SimpleNamespace(stdout="  --ovc=libvpx           x\n"), SubprocessError=Exception)
        assert not lv.needs_converter()  # an Anki that can convert is never asked
        sys.platform = "win32"; lv._codec_help = ("", "")
        assert not lv.needs_converter()  # a Mac-only problem
    finally:
        sys.platform, lv.platform.machine, lv.urllib.request.urlopen = _plat, _mach, _open
# The question comes once, a "no" is kept for that link, and a "yes" starts the waiting link.
_u = "https://www.twitch.tv/lofi"
_keep = {k: ns[k] for k in ("_later", "_ask_download_helper", "_offer_behind", "run_bg", "go_live")}
_need, _dl = live.needs_converter, live.download_converter
_asked, _went = [], []
_answer = [(False, False)]
ns.update(_later=lambda f: f(), _ask_download_helper=lambda *a: (_asked.append(1), _answer[0])[1], _offer_behind=lambda *a: None,
          go_live=lambda u, **k: _went.append(u), run_bg=lambda t, d: (t(), d(types.SimpleNamespace(result=lambda: None))))
live.needs_converter, live.download_converter = (lambda: True), (lambda: None)
store.clear(); store.update(on=True, url=_u, urls=[_u]); ns["_declined_urls"].discard(_u)
ns["_ask_converter"](_u, True); ns["_ask_converter"](_u, True)
assert len(_asked) == 1 and _went == []
ns["_declined_urls"].discard(_u); _answer[0] = (True, False)  # played again on purpose
ns["_ask_converter"](_u, False)
assert len(_asked) == 2 and _went == [_u] and not ns["_conv_waiting"] and not ns["_conv_loading"]
ns.update(_keep); live.needs_converter, live.download_converter = _need, _dl

print("player ok")
