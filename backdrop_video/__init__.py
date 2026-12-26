"""Backdrop Video: play an online video softly behind your cards while you study."""

import json
import math
import os
import re
import shutil
import sys
import threading
import time
from urllib.parse import parse_qs, quote, quote_plus

from aqt import gui_hooks, mw
from aqt.overview import Overview
from aqt.qt import (QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                    QSlider, Qt, QVBoxLayout)
from aqt.reviewer import Reviewer
from aqt.utils import askUser, tooltip

from . import layer, live, player, seethrough, spotify

layer.blocked_host = lambda host: _is_ad_host(host)
live.converter_home = lambda: getattr(getattr(mw, "pm", None), "base", None)
urlparse = live.urlparse  # never raises on a malformed link (one saved in the queue broke every card page)

PKG = mw.addonManager.addonFromModule(__name__)
mw.addonManager.setWebExports(__name__, r"web/.*")
VIDEO_FILE = re.compile(r"\.(mp4|webm|m4v|mov|ogv)(\?|$)", re.I)
LIVE_MEDIA = re.compile(r"\.(m3u8|mpd)(\?|$)", re.I)
STREAM_SITES = re.compile(r"(^|\.)(youtube\.com|twitch\.tv|kick\.com|bilibili\.com|b23\.tv)$")  # worth offering the helper for
H264_ONLY = re.compile(r"(^|\.)(twitch\.tv|kick\.com|tiktok\.com)$")  # no AV1/VP9 files: straight to the converter
YT_ID = re.compile(r"(?i:youtu\.be/|/embed/|/shorts/|/live/|[?&]v=)([\w-]{11})")
TIKTOK_ID = re.compile(r"tiktok\.com/@[^/]+/video/(\d+)", re.I)

MAX_STREAMS = 4
MAX_SIDE_STREAMS = 3
SIDE_MIN_WIDTH = 18
CARD_SCALE_MIN = 70
CARD_SCALE_MAX = 180
CARD_SCALE_DEFAULT = 100
MAX_FAVORITES = 100
SIDE_BROWSER_HOMES = [
    ("Google (default)", "https://www.google.com/"),
    ("DuckDuckGo", "https://duckduckgo.com/"),
    ("ChatGPT", "https://chatgpt.com/"),
    ("Claude", "https://claude.ai/"),
    ("OpenEvidence", "https://www.openevidence.com/"),
]
OTHER_ADDONS = [
    ("Loadout", "https://ankiweb.net/shared/info/566866599", "Sync add-ons and settings across computers"),
    ("Read Aloud", "https://ankiweb.net/shared/info/1227298382", "Highlight card text and press V to hear it"),
    ("Anki Atlas", "https://ankiweb.net/shared/info/1177080378", "Visual Mastery Grid & 3D Knowledge Map"),
]
DONATE_URL = "https://ko-fi.com/wheresmydong"  # Support link shown in Settings
MINI_CORNERS = ("right", "left", "top-right", "top-left")  # the first two are the bottom ones
DEFAULTS = {"url": "", "urls": [], "muted": [], "on": False, "strength": 30, "plate_opacity": 70,
            "true_transparency": False, "auto_scale": True, "fill_screen": True, "card_scale": CARD_SCALE_DEFAULT,
            "side_by_side": False, "side_position": "right",
            "side_width": 38, "tabs": [50, 50, 1, 0, 0], "side_browser_home": "https://www.google.com/",
            "side_browser_shortcut": "Ctrl+Shift+S",
            "peek_key": "P", "dialog_shortcut": "Ctrl+Shift+B", "volume": 50, "time": 0,
            "paused": False, "picture": True, "panel": False, "quality": "auto", "multi_fps": "auto",
            "suppress_ytdlp_prompt": False, "suppress_converter_prompt": False, "spotify_connected": False, "spotify_client_id": "",
            "show_spotify_button": True, "show_mini_bar": True, "mini_position": "right", "mini_tucked": False,
            "title": "", "recent": [], "favorites": [], "album_pos": {},
            "held": [], "volumes": {}, "speeds": {}, "quick_links": [], "break_minutes": 0, "stay_signed_in": False,
            "convert_links": [],  # YouTube links that play only on YouTube: next time they go straight to the converter
            "end_mode": "upnext", "queue": [], "shuffle": {}, "yt_recent": [],
            # The repeat button (mini player): a list (playlist, album, Spotify) cycles off → all → one like Spotify;
            # a single video cycles off (Settings → When a video ends) → one (loop) → shuffle (a random saved link).
            "repeat": "off",
            # Glass mode: Anki turns see-through (another app's video shows behind the card).
            # glass_bg: how solid Anki's background is over a show playing behind Anki (0 = fully clear).
            "glass_bg": 0,
            # Card size (auto-scale / Card size) also applies with no video or Glass playing.
            "resize_cards": False}
VALID_SPEEDS = (0.5, 0.75, 1.0, 1.25, 1.5, 2.0)
_PEEK_PUNCT = frozenset("`-=[]\\;',./")
PEEK_KEY_CHOICES = [("P (default)", "P"), ("` (Backtick)", "`"), ("O", "O"), ("K", "K"), ("L", "L"),
                    ("F8", "F8"), ("F9", "F9"), ("Off", "")]


def _norm_speed(v) -> float:
    if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
        clamped = max(0.5, min(2.0, float(v)))
        return min(VALID_SPEEDS, key=lambda x: abs(x - clamped))
    return 1.0


def _norm_card_scale(v) -> int:
    if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
        return max(CARD_SCALE_MIN, min(CARD_SCALE_MAX, int(round(v))))
    return CARD_SCALE_DEFAULT


def _norm_peek_key(v) -> str:
    if not isinstance(v, str):
        return "P"
    s = v.strip()
    if s == "":
        return ""
    if len(s) == 1:
        u = s.upper()
        if ("A" <= u <= "Z") or ("0" <= u <= "9") or (s in _PEEK_PUNCT):
            return u
    if re.fullmatch(r"F([1-9]|1[0-2])", s, re.I):
        return s.upper()
    return "P"


def _norm_shortcut(v, default: str = "Ctrl+Shift+B") -> str:
    if not isinstance(v, str):
        return default
    s = v.strip()
    if s == "":
        return ""
    return s if len(s) <= 40 else default


def _norm_side_home(v) -> str:
    if not isinstance(v, str):
        return layer.HOME_URL
    s = v.strip()
    if not s or len(s) > 2000:
        return layer.HOME_URL
    if re.match(r"^https?://", s, re.I):
        return s
    if " " not in s and re.match(r"^[\w-]+(\.[\w-]+)+(:\d+)?(/.*)?$", s):
        return "https://" + s
    return layer.HOME_URL


def _norm_side_pos(v) -> str:
    return "left" if v == "left" else "right"
# When a video ends: YouTube's own next video, the next of your queued and favorite links, or the same video again.
# "upnext" (the default) plays the creator's own end-screen video first: YouTube's autoplay follows your whole watch
# history (a calming video can lead to a lecture), the creator's picks keep the mood. "youtube" is autoplay only.
END_MODES = [("Creator's picks, then YouTube's", "upnext"), ("YouTube's Up next", "youtube"),
             ("My queue && favorites", "saved")]
REPEAT_MODES = ("off", "all", "one", "shuffle")
UP_NEXT_MODES = ("upnext", "youtube")
VALID_END_MODES = {v for _, v in END_MODES}
MAX_QUEUE = 50
# "2160" is stored for Max (it was 4K): the video's own best, never above it.
QUALITIES = [("Auto", "auto"), ("360p", "360"), ("480p", "480"), ("720p", "720"), ("1080p", "1080"), ("1440p", "1440"), ("Max (native)", "2160")]
VALID_QUALITIES = {v for _, v in QUALITIES}
# Frame rate for converted streams ("0" = the source's own rate). Lower saves CPU and battery; the picture is blurred anyway.
FPS_CHOICES = [("Auto", "auto"), ("15", "15"), ("24", "24"), ("30", "30"), ("45", "45"), ("Source", "0")]
VALID_FPS = {v for _, v in FPS_CHOICES}
FPS_HELP = {  # hover text for each choice (same words as the sidebar)
    "auto": "Picks 30–60 fps for you, based on your computer and how many videos are playing",
    "15": "Lowest that still looks like smooth motion. Saves the most CPU and battery; the blur hides the difference",
    "24": "Film rate. Most movies and many online videos are 24, so nothing is dropped",
    "30": "The usual rate for web videos and most live streams (Twitch, YouTube Live)",
    "45": "A middle step for 60 fps streams on slower computers",
    "0": "The stream's own frame rate, no limit (60 fps streams stay 60). Uses the most CPU",
}


def _fps_choice(c: dict) -> str:
    """The saved frame-rate choice as one of VALID_FPS (older configs may hold a number like 60)."""
    raw = str(c.get("multi_fps", "auto")).strip().lower()
    if raw in VALID_FPS:
        return raw
    if raw.isdigit():
        return "0" if int(raw) >= 60 else min((v for v in VALID_FPS if v not in ("auto", "0")), key=lambda v: abs(int(v) - int(raw)))
    return "auto"
_dialog = None
_browse = None
_last_browse_url = "https://www.youtube.com"
_break_mode = False
_break_started = 0.0
_countdown_from = 0.0  # a countdown runs from when its length was picked (or the break began)
_break_from_review = False
_break_timer = None
ADDON_DIR = os.path.dirname(__file__)
_looking = set()  # links whose live stream is being looked up
_declined_urls = set()  # links declined this session (without "Don't show again"), cleared on explicit replay
_retried = {}  # link -> when its stream was last looked up again after it stopped
_not_live = set()  # links a quiet lookup found no stream for, so it isn't repeated every page
_direct_urls = set()  # direct video files (.mp4/.mov) that fell back to mpv -> WebM transcoding
_blocked = {}  # link that won't show inside Anki (YouTube owner's choice, or a site that refuses framing) -> last try
_frame_checked = {}  # page link -> True/False once we know whether its site refuses to be shown inside other apps
_yt_looking = set()  # YouTube links whose direct video files are being looked up
_yt_embed = set()  # YouTube links played by YouTube's own player this session (direct files weren't available)
_offline = False  # waiting for the internet (see check_offline)
_yt_split = set()  # YouTube links the one player failed on: picture and sound in two players instead
_yt_live = set()  # YouTube links that turned out to be live streams (the converter plays those)
_yt_retried = {}  # link -> when its direct files were last looked up again after an error
_list_switched = {}  # list link -> when the user last moved it to another video (the old one's error then is expected)
_list_bad = {}  # list link -> videos in a row that couldn't be loaded (each is skipped; 3 → YouTube's own player)
_upnext_looking = set()  # links whose YouTube "Up next" is being read
_advancing = set()  # links currently looking up their next video in advance()
_sp_looking = set()  # Spotify web links currently resolving track audio/art
_sp_failed = set()  # Spotify web links that failed lookup this session (cleared on replay/reset)
_sp_retried = {}  # Spotify web link -> last error retry timestamp
_play_history = []  # [(url, title)] stack for Previous (‹) on single videos/streams
_spotify_timer = None
_spotify_polling = False
_spotify_last_sig = None
_spotify_last_pos = -1.0
_spotify_last_at = 0.0
_spotify_visual_inflight = set()
_spotify_queue_inflight = False
_spotify_queue_last_at = 0.0
_spotify_last_queue_sig = None
_spotify_queue_dialog = None
_spotify_ducked = False
_spotify_pre_duck_vol = None
_ducked = False  # card audio is playing (the browser player is turned down too)
_yt_recent_seeded = False
NEED_HELPER = "To play it in Anki, download the free yt-dlp helper in Tools → Backdrop Video…"


def _site(url: str) -> str:
    host = (urlparse(url if "://" in url else "https://" + url).hostname or "this site").lower()
    return "YouTube" if host.endswith(("youtube.com", "youtu.be")) else host.removeprefix("www.")


def convert_links(c: dict = None) -> list:
    raw = (c or conf()).get("convert_links")
    return [u for u in raw if isinstance(u, str)][-50:] if isinstance(raw, list) else []


def remember_convert(url: str, keep: bool) -> None:
    links = [u for u in convert_links() if u != url] + ([url] if keep else [])
    save(convert_links=links[-50:])


def blocked_msg(url: str) -> str:
    if _site(url) == "YouTube":
        return "This video only plays on YouTube, and Backdrop couldn't load it another way. Try another link."
    return (f"{_site(url)} doesn't allow being shown inside other apps, and Backdrop couldn't find a video on the "
            "page to play instead. Try the video's own link, or another one.")
_web_focus = ""  # where the keyboard is inside mw.web: "" (the card), "typing" (a text box), "frame" (a backdrop website)
_peek_locked = False  # True while double-tap P has peek toggled on; lets Esc exit without leaking to AnkiWebView
_live_checking = set()  # links whose live status is being looked up
_live_pool = None  # at most 3 lookups at once


_local_cache = None  # settings kept on this computer only (see _local)


def _local_path():
    base = getattr(getattr(mw, "pm", None), "base", None)
    return os.path.join(base, "backdrop_local.json") if isinstance(base, str) and base else None


def _local() -> dict:
    """Settings for this computer only, in Anki's main folder beside (not inside) the add-on and profile folders
    that Loadout copies between computers: Glass mode on/off (a see-through window suits one screen, not every one)."""
    global _local_cache
    if _local_cache is None:
        _local_cache = {}
        path = _local_path()
        if path and os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as fh:
                    got = json.load(fh)
                _local_cache = got if isinstance(got, dict) else {}
            except Exception:
                _local_cache = {}
    return _local_cache


def _local_save(**kv) -> None:
    data = {**_local(), **kv}
    globals()["_local_cache"] = data
    path = _local_path()
    if path:
        try:
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(data, fh)
        except Exception as e:
            print(f"Backdrop: could not save {path}: {e!r}")


def _fits(default, v) -> bool:
    """Whether a saved setting is the same kind of thing as its default (a hand-edited or damaged one may not be)."""
    if isinstance(default, bool):
        return isinstance(v, bool)
    if isinstance(default, (int, float)):
        return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
    return isinstance(v, type(default))


def conf() -> dict:
    # Defaults fill keys missing from an older saved config; keys it no longer uses are dropped, and a value of the
    # wrong kind falls back to its default (multi_fps may be text or a number: _fps_choice reads both).
    saved = mw.addonManager.getConfig(__name__) or {}
    c = {**DEFAULTS, **{k: v for k, v in saved.items()
                        if k in DEFAULTS and (k == "multi_fps" or _fits(DEFAULTS[k], v))}}
    c["recent"] = [r for r in c["recent"] if isinstance(r, dict) and isinstance(r.get("url"), str) and r["url"]]
    if c.get("end_mode") == "repeat":  # the old Settings choice is now the repeat button's "one"
        c["end_mode"] = "upnext"
        if "repeat" not in saved:
            c["repeat"] = "one"
    # Lossless migration from older Saved Folders into flat Favorites (handles Anki's merged config.json where
    # favorites defaults to [] even when meta.json still holds legacy folders).
    if not saved.get("favorites") and isinstance(saved.get("folders"), list):
        migrated, seen = [], set()
        for f in saved.get("folders") or []:
            if not isinstance(f, dict):
                continue
            for it in (f.get("items") or []):
                if not isinstance(it, dict):
                    continue
                u = it.get("url", "").strip() if isinstance(it.get("url"), str) else ""
                if not u or len(u) > 2000 or u in seen:
                    continue
                seen.add(u)
                t = it.get("title", "").strip()[:300] if isinstance(it.get("title"), str) else ""
                migrated.append({"url": u, "title": t})
                if len(migrated) >= MAX_FAVORITES:
                    break
            if len(migrated) >= MAX_FAVORITES:
                break
        c["favorites"] = migrated
    return c


_bg_flag = None  # whether this Anki's run_in_background knows uses_collection
_spotify_pool = None  # Spotify app commands run one at a time, in order (turn down, then back up)


def run_bg(task, done) -> None:
    """Background work that never touches the collection. Anki runs tasks that may touch it one at a time, and
    answering a card is one of them: without this flag a slow video lookup made every answer wait for it."""
    global _bg_flag
    if _bg_flag is None:
        import inspect
        try:
            _bg_flag = "uses_collection" in inspect.signature(mw.taskman.run_in_background).parameters
        except (TypeError, ValueError):
            _bg_flag = False
    if _bg_flag:
        mw.taskman.run_in_background(task, done, uses_collection=False)
    else:
        mw.taskman.run_in_background(task, done)


def run_spotify(task, done=None):
    """run_bg for the Spotify app: in the order asked, so "turn it back up" can't overtake "turn it down"."""
    global _spotify_pool
    if _spotify_pool is None:
        from concurrent.futures import ThreadPoolExecutor
        _spotify_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="backdrop-spotify")
    fut = _spotify_pool.submit(task)
    if done is not None:
        fut.add_done_callback(lambda f: mw.taskman.run_on_main(lambda: done(f)))
    return fut


position = float(conf()["time"])  # seconds into the current video, so it resumes after a reload or restart
_saved_position = position
_positions = {}  # url -> float seconds into each active video slot
_switching = set()  # album links moving to another of their videos
# Which video of each playing album was on, so a restart resumes that video (the saved time belongs to it).
live._album_pos.update({u: i for u, i in (conf()["album_pos"] or {}).items()
                        if isinstance(u, str) and isinstance(i, int) and 0 <= i < 1000})


_quick = (0.0, None)  # (when read, config) for the app-wide key/mouse filter, which runs on every click and key repeat


def quick_conf() -> dict:
    """conf() re-reads two JSON files from disk; the event filter uses this copy (refreshed every 2 s and on save)."""
    global _quick
    at, c = _quick
    if c is None or time.monotonic() - at > 2:
        c = conf()
        _quick = (time.monotonic(), c)
    return c


def save(**changes) -> None:
    global _quick
    c = conf()
    c.update(changes)
    mw.addonManager.writeConfig(__name__, c)
    _quick = (0.0, None)


def _see_through() -> bool:
    """Something shows behind the card: Backdrop's video, or a show in the browser behind Anki (peek works for both)."""
    c = quick_conf()
    return bool(c["on"] or _pl_mode == "behind")


def _glass_bg(c: dict) -> int:
    v = c.get("glass_bg")
    return max(0, min(100, int(v))) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else 0


# ---- Pages with Backdrop (two completely independent layers) ---------------------------------------------------
# 1. Behind Anki (_pl, player.py, Mac): a real browser window right behind a see-through Anki for copy-protected /
#    H.264-only sites that Anki's engine can't play. Shares Backdrop's pause, volume, peek, and Break Zone.
# 2. Side Browser (_pane, layer.py, any OS): an independent web page beside the card for looking things up while
#    studying. Separate power, pause, and volume from Backdrop; works alongside Backdrop video and Behind Anki.
_pl = None  # player.Player: the browser window behind Anki
_pl_mode = None  # "behind" while Behind Anki is active, else None
_pl_behind = None  # the link playing behind Anki (kept in memory only)
_pl_goal = None  # the last address Anki sent Behind Anki to
_pl_rect = None  # where Behind Anki goes: (x, y, w, h) in page pixels (full window, or card half when Side Browser is open)
_pl_offer = None  # a link that won't play inside Anki, offered for "Play behind Anki"
_pl_broken = False  # the browser player failed: it stays off until Anki restarts
_pl_peek = False  # peeking at the show behind Anki: clicks go through Anki to it
_pl_paused = False
_pl_closing = False  # Anki is closing the browser window itself (not the user)
_pl_browser = (0.0, None)  # (when looked up, (name, program) or None)
_pl_place_due = False
_pl_filter = None
_pl_reorder_at = 0.0  # when the show was last put back right behind Anki (at most every 2 s)
_pl_last = None  # the browser process of the window closed last (a new one waits until it has quit)
_pl_away = False  # Behind Anki waits because you left the study screens

_pane = None  # layer.Layer: the independent Side Browser beside the card (stays alive when hidden via edge tab)
_pane_open = False  # whether the Side Browser is currently shown (starts closed on Anki launch)
_pane_rect = None  # where the Side Browser sits: (x, y, w, h) in page pixels
_pane_broken = False  # Side Browser failed: stays off until Anki restarts
_pane_signed_in = None  # stay_signed_in flag when _pane was created


def _player_browser():
    global _pl_browser
    at, found = _pl_browser
    if not at or time.monotonic() - at > 60:
        found = player.find_browser()
        _pl_browser = (time.monotonic(), found)
    return found


def player_available() -> bool:
    """A browser window can play behind Anki (Mac with Chrome, Edge, Brave… installed)."""
    return bool(player.IS_MAC and not _pl_broken and _player_browser())


def _web_link(url) -> bool:
    return isinstance(url, str) and url.startswith(("http://", "https://"))


def _behind_want(c: dict):
    """URL for Behind Anki if active, else None."""
    if getattr(mw, "col", None) is None:
        return None
    if _pl_behind and c.get("on") and c.get("url") == _pl_behind and player_available():
        return _pl_behind
    return None


def _pane_want() -> bool:
    """True while the independent Side Browser should be open on screen."""
    return bool(getattr(mw, "col", None) is not None and _pane_open and not _pane_broken)


def _player_want(c: dict):
    """Back-compat wrapper: ("behind", url) when Behind Anki is active, else (None, None)."""
    url = _behind_want(c)
    return ("behind", url) if url else (None, None)


def _player_state(c: dict) -> dict:
    found = _player_browser() if player.IS_MAC else None
    behind = _behind_want(c) is not None
    info = dict(_pl.info) if (behind and _pl is not None and not _pl.closed) else {"url": "", "title": ""}
    return {"mode": "behind" if behind else None, "available": bool(found and not _pl_broken),
            "browser": found[0] if found else "",
            "title": info.get("title") or "", "url": info.get("url") or "", "paused": _pl_paused,
            "offer": _pl_offer if _pl_offer and c.get("url") == _pl_offer and not behind else None}


def _pane_state(c: dict) -> dict:
    alive = _pane is not None and not _pane.closed
    info = dict(_pane.info) if alive else {"url": "", "title": ""}
    open_now = bool(_pane_open and not _pane_broken)
    return {
        "open": open_now,
        "alive": alive,
        "url": info.get("url") or "",
        "title": info.get("title") or "",
        "home": _norm_side_home(c.get("side_browser_home")),
        "top_inset": _top_inset() if open_now else 0,
        "shortcut": _norm_shortcut(c.get("side_browser_shortcut"), "Ctrl+Shift+S"),
    }


def _player_post(fn, *args) -> None:
    mw.taskman.run_on_main(lambda: fn(*args))


def _player_failed(e, side: bool = False) -> None:
    global _pl_broken, _pane_broken, _pane_open
    if side:
        _pane_broken = True
        _pane_open = False
        print(f"Backdrop: Side Browser failed and is off until Anki restarts: {e!r}")
        _close_pane()
    else:
        _pl_broken = True
        print(f"Backdrop: the browser player failed and is off until Anki restarts: {e!r}")
        _close_browser()
    tooltip("Backdrop couldn't open the Side Browser here." if side else
            "Backdrop couldn't use the browser player on this computer.", period=5000)


def _sync_player() -> None:
    """Sync Behind Anki and the independent Side Browser separately to match current state."""
    global _pl_mode, _pl_away
    c = conf()
    on_screen = mw.state in ("review", "overview")

    # 1. Behind Anki (independent of Side Browser)
    behind_url = _behind_want(c)
    if behind_url:
        _sync_browser(behind_url, on_screen)
        if _pl is not None and not _pl.closed and (not on_screen) != _pl_away:
            _pl_away = not on_screen
            if not _pl_paused:
                _pl.media(pause=_pl_away)
    else:
        if _pl is not None:
            _close_browser()
        _pl_mode = None
        _pl_away = False

    # 2. Side Browser (independent of Backdrop / Behind Anki; hides during Break Zone and off study screens)
    _sync_pane(c, on_screen and not _break_mode)


def _sync_pane(c: dict, can_show: bool) -> None:
    global _pane, _pane_signed_in
    try:
        want = _pane_want()
        if not want:
            if _pane is not None and not _pane.closed:
                _pane.hide()  # instant hide: keeps page alive in memory until × close
            return
        signed_in = bool(c.get("stay_signed_in"))
        if _pane is not None and not _pane.closed and _pane_signed_in is not None and _pane_signed_in != signed_in:
            # Stay signed in changed: rebuild the view on the matching profile at its current address.
            cur_url = _pane.info.get("url") or _norm_side_home(c.get("side_browser_home"))
            _close_pane()
            if not _web_link(cur_url):
                cur_url = _norm_side_home(c.get("side_browser_home"))
        else:
            cur_url = _norm_side_home(c.get("side_browser_home"))
        if _pane is None or _pane.closed:
            if not can_show:
                return  # creates when you're on a study screen
            _pane = layer.new_layer(layer.home_for(mw.web), _browse_profile(), None)
            _pane_signed_in = signed_in
            me = _pane
            _pane.on_event = lambda kind, data, me=me: _on_pane_event(kind, data) if me is _pane else None
            # Only pass peek key so Esc / peek key outside text boxes returns focus to the card (never touch volume/pause).
            _pane.media(peek=_norm_peek_key(c.get("peek_key", "P")))
            _pane.set_mode("side")
            _pane.navigate(cur_url)
            _watch_window()
        else:
            _pane.media(peek=_norm_peek_key(c.get("peek_key", "P")))
        _pane.setVisible(bool(can_show and _pane_rect is not None))
        _place_player()
    except Exception as e:  # noqa: BLE001
        _player_failed(e, side=True)


def _sync_browser(url: str, on_screen: bool) -> None:
    global _pl, _pl_mode, _pl_goal, _pl_paused
    try:
        if _pl is None or _pl.closed:
            if not on_screen:
                return
            if _pl_last is not None and _pl_last.poll() is None:
                # The last browser is still closing: a new one now would hand over to it and quit at once.
                mw.progress.single_shot(400, _sync_player, False)
                return
            if _full_screen_wait():
                mw.progress.single_shot(300, _sync_player, False)
                return
            name, exe = _player_browser()
            _pl = player.Player(exe, player.profile_dir(mw.pm.base), _player_post, None)
            me = _pl
            _pl.on_event = lambda kind, data, me=me: _on_player_event(kind, data) if me is _pl else None
            _pl.peek_key = _norm_peek_key(conf().get("peek_key", "P")) or "P"
            _pl_paused = False
            _pl_mode = "behind"
            _pl.start(url, _player_bounds() or _player_guess())
            _pl_goal = url
            _watch_window()
        elif url != _pl_goal:
            _pl.navigate(url)
            _pl_goal = url
        _pl_mode = "behind"
        seethrough.set_clear(on_screen)
        if on_screen:
            seethrough.reclear()
        _place_player()
    except Exception as e:  # noqa: BLE001 - never leave Anki half see-through
        _player_failed(e)


def _close_browser(wait: bool = False) -> None:
    global _pl, _pl_mode, _pl_goal, _pl_rect, _pl_peek, _pl_closing, _pl_last, _pl_away
    p, _pl = _pl, None
    _pl_mode = _pl_goal = None
    _pl_rect = None
    _pl_peek = False
    _pl_away = False
    if p is not None and p.proc is not None:
        _pl_last = p.proc
    if p is not None and not p.closed:
        _pl_closing = True
        try:
            p.close(wait=wait)
        except Exception:
            pass
    try:
        seethrough.set_clear(False)
    except Exception as e:  # noqa: BLE001
        print(f"Backdrop: could not make the window solid again: {e!r}")


def _close_pane() -> None:
    global _pane, _pane_rect, _pane_signed_in
    p, _pane = _pane, None
    _pane_rect = None
    _pane_signed_in = None
    if p is not None:
        try:
            p.close_layer()
        except Exception:
            pass


def _close_player(wait: bool = False) -> None:
    global _pane_open
    _pane_open = False
    _close_browser(wait=wait)
    _close_pane()


def toggle_side_browser(open_state: bool = None) -> None:
    """Instant hide/show toggle for the independent Side Browser (keeps page alive while hidden)."""
    global _pane_open
    if _pane_broken:
        tooltip("Side Browser stopped working earlier — restart Anki to use it again.", period=4000)
        return
    if mw.state not in ("review", "overview"):
        if open_state is not False:
            tooltip("Open a deck or start studying to use the Side Browser.", period=3500)
        return
    want = (not _pane_open) if open_state is None else bool(open_state)
    if want == _pane_open:
        return
    _pane_open = want
    if not _pane_open and _pane is not None and not _pane.closed:
        _pane.hide()
        if hasattr(getattr(mw, "web", None), "setFocus"):
            mw.web.setFocus()
    refresh()


def close_side_browser() -> None:
    """Close and unload the Side Browser (frees RAM, stops audio, next open starts at Home)."""
    global _pane_open
    _pane_open = False
    _close_pane()
    if hasattr(getattr(mw, "web", None), "setFocus"):
        mw.web.setFocus()
    refresh()


def _page_gone(mode) -> None:
    """Behind Anki or Side Browser went away by itself (window closed, crashed): end only that one."""
    global _pl_behind, _pane_open
    if mode == "behind":
        _pl_behind = None
        save(on=False)
    elif mode == "side":
        _pane_open = False
    refresh()


def _open_outside(url) -> None:
    """Open a Side Browser page or link in the computer's own browser."""
    at = layer.computer_link(str(url or "").strip())
    if _web_link(at):
        from aqt.qt import QDesktopServices, QUrl
        if QDesktopServices.openUrl(QUrl(at)):
            tooltip("Opened in your browser.", period=2000)
        else:
            tooltip("Couldn't open your browser.", period=3500)


def _on_pane_event(kind: str, data) -> None:
    if _pane is None:
        return
    if kind == "crashed":
        _close_pane()
        tooltip("The Side Browser stopped working and was closed.", period=4000)
        _page_gone("side")
    elif kind == "info" and mw.state in ("review", "overview"):
        mw.web.eval("window.backdrop && backdrop.paneInfo(%s)" % json.dumps(data).replace("</", "<\\/"))
    elif kind == "external":
        _open_outside(data)
    elif kind == "blocked" and isinstance(data, dict):
        host = urlparse(str(data.get("url") or "")).hostname or "another app"
        say = {"moved": f"Stopped this page from sending you to {host}.", "popup": f"Blocked a pop-up from {host}.",
               "ad": f"Blocked an ad page ({host}).", "app": "Blocked a link that opens another app."}.get(data.get("why"))
        if say:
            tooltip(say, period=3500)
    elif kind == "key" and data == "down":
        mw.web.setFocus()  # Esc or P in the page: the keys go back to the card


def _on_player_event(kind: str, data) -> None:
    global _pl_closing
    p = _pl
    if kind == "closed":
        if p is not None and p.closed:  # you closed its window (or it crashed): Behind Anki ends, Side Browser stays
            _close_browser()
            _page_gone("behind")
        _pl_closing = False
        return
    if p is None:
        return
    if kind == "ready":
        p.set_peek_key(_norm_peek_key(conf().get("peek_key", "P")) or "P")
        _player_volume()
        if conf().get("paused"):
            _player_pause(True)  # Backdrop is paused: the show starts paused too
        _place_player()
        # A browser that starts comes to the front by itself: Anki takes the front back (the show stays right behind).
        if mw.state in ("review", "overview"):
            mw.progress.single_shot(300, seethrough.bring_anki_forward, False)
    elif kind == "info":
        _player_volume()
        _player_title(data)
        if mw.state in ("review", "overview"):
            mw.web.eval("window.backdrop && backdrop.playerInfo(%s)" % json.dumps(data).replace("</", "<\\/"))
    elif kind == "key" and _pl_mode == "behind":
        # P in the show: back to Anki (ends a peek, held or locked).
        if data == "down" or _pl_peek:
            _end_player_peek()


def _player_pause(paused: bool) -> None:
    """Pause/resume Behind Anki only (never touches the independent Side Browser)."""
    global _pl_paused
    if _pl is not None and not _pl.closed and bool(paused) != _pl_paused:
        _pl_paused = bool(paused)
        _pl.media(pause=_pl_paused)


def _player_title(info) -> None:
    """A link played behind Anki gets the page's title in Recent (Anki never read the page itself), once, and only
    while the browser still shows that link (not a sign-in page or another page opened inside it)."""
    if _pl_mode != "behind" or not _pl_behind or not isinstance(info, dict):
        return
    title = str(info.get("title") or "").strip()[:300]
    at = str(info.get("url") or "")
    if not title or at.rstrip("/") != _pl_behind.rstrip("/"):  # whole address: some sites route after "#"
        return
    rec = next((r for r in conf().get("recent") or [] if isinstance(r, dict) and r.get("url") == _pl_behind), None)
    if rec is not None and not rec.get("title"):
        set_title(title, _pl_behind)


def _player_vol() -> float:
    vol = conf()["volume"] / 100
    return vol / 4 if _ducked else vol


def _player_volume() -> None:
    """Set Behind Anki volume only (never touches the independent Side Browser)."""
    if _pl is not None and not _pl.closed:
        _pl.media(volume=_player_vol())


def _top_inset() -> float:
    """How far a toolbar floating over the top of the page reaches down it (Onigiri draws Anki's top bar over
    the page), in page pixels: the Side Browser starts below it."""
    try:
        from aqt.qt import QPoint
        tb = getattr(mw, "toolbarWeb", None)
        if tb is None or not tb.isVisible() or tb.height() <= 0:
            return 0
        web_top = mw.web.mapToGlobal(QPoint(0, 0)).y()
        tb_top = tb.mapToGlobal(QPoint(0, 0)).y()
        inset = tb_top + tb.height() - web_top
        if tb_top > web_top + 2 or inset <= 0 or inset > mw.web.height() * 0.3:
            return 0  # the toolbar sits above the page, not over it
        return round(inset / (mw.web.zoomFactor() or 1.0))
    except Exception:
        return 0


def _player_guess() -> dict:
    g = mw.geometry()
    return {"left": g.x(), "top": g.y(), "width": g.width(), "height": g.height()}


def _player_bounds():
    """Behind Anki's place on screen (full page, or the card half when Side Browser is open)."""
    if _pl_rect is None or getattr(mw, "web", None) is None:
        return None
    from aqt.qt import QPoint
    x, y, w, h = _pl_rect
    zf = mw.web.zoomFactor() or 1.0
    o = mw.web.mapToGlobal(QPoint(0, 0))
    left, top, width, height = o.x() + x * zf, o.y() + y * zf, w * zf, h * zf
    top -= player.TITLE_BAR  # its own title bar hides behind Anki's top bar
    height += player.TITLE_BAR
    return {"left": round(left), "top": round(top), "width": round(width), "height": round(height)}


def _pane_geometry():
    """The Side Browser's geometry inside Anki's window (where #bd-pane .bd-phole sits)."""
    if _pane_rect is None or getattr(mw, "web", None) is None:
        return None
    from aqt.qt import QRect
    g = layer.corner_in(mw.web, _pane.parentWidget() or mw)
    x, y, w, h = _pane_rect
    zf = mw.web.zoomFactor() or 1.0
    return QRect(round(g.x() + x * zf), round(g.y() + y * zf), round(w * zf), round(h * zf))


def _place_player() -> None:
    global _pl_place_due
    _pl_place_due = False
    if _pane is not None and not _pane.closed and _pane_open and not _break_mode:
        r = _pane_geometry()
        if r is not None:
            if r != _pane.geometry():
                _pane.setGeometry(r)
            if mw.state in ("review", "overview") and not _pane.isVisible():
                _pane.show()
    if _pl is None or _pl.closed:
        return
    if mw.isMinimized():
        _pl.minimize()
        return
    b = _player_bounds()
    if b:
        _pl.set_bounds(b["left"], b["top"], b["width"], b["height"])


def _place_soon() -> None:
    global _pl_place_due
    if not _pl_place_due:
        _pl_place_due = True
        mw.progress.single_shot(0, _place_player, False)


def _end_player_peek() -> None:
    global _pl_peek, _peek_locked
    _pl_peek = False
    _peek_locked = False
    seethrough.ignore_mouse(False)
    if _peek_filter is not None:
        _peek_filter._peeking = False
    if mw.state in ("review", "overview"):
        mw.web.eval("window.backdrop && backdrop.peek(false)")
    seethrough.bring_anki_forward()


def _on_app_state(st) -> None:
    """Back in Anki: end a peek, and put the show right behind Anki again if another app came between."""
    from aqt.qt import Qt
    if st != Qt.ApplicationState.ApplicationActive or _pl is None or _pl.closed or not seethrough.active():
        return
    global _pl_reorder_at
    if _pl_peek:
        _end_player_peek()
    if time.monotonic() - _pl_reorder_at < 2:
        return
    try:
        if seethrough.covered_between(seethrough.window_order(), seethrough.anki_window_number(), _pl.pid):
            _pl_reorder_at = time.monotonic()
            _pl.bring_front()
            mw.progress.single_shot(200, seethrough.bring_anki_forward, False)
    except Exception:
        pass


_fs_asked_at = 0.0  # when Backdrop last asked Anki to leave full screen for the browser player


def _full_screen_wait() -> bool:
    """macOS gives a full-screen window its own desktop, where nothing can sit behind Anki. So the browser player
    first has Anki fill the screen as a normal window, and opens only once macOS has moved it back to the desktop
    (else the browser lands on another desktop). True while that is still going on."""
    global _fs_asked_at
    if not player.IS_MAC:
        return False
    now = time.monotonic()
    if seethrough.full_screen():
        if now - _fs_asked_at > 8:
            _fs_asked_at = now
            from aqt.qt import Qt
            mw.setWindowState((mw.windowState() & ~Qt.WindowState.WindowFullScreen) | Qt.WindowState.WindowMaximized)
            tooltip("With a show behind Anki, Anki fills the screen instead of going full screen.", period=4000)
        return now - _fs_asked_at < 6  # macOS never let go: open anyway rather than never
    return now - _fs_asked_at < 1.0  # just out: macOS is still settling the window on the desktop


def _watch_window() -> None:
    """Follow Anki's window: moved, resized, full screen, minimized, back from another app."""
    global _pl_filter
    if _pl_filter is not None:
        return
    from aqt.qt import QEvent, QObject

    class _Follow(QObject):
        def eventFilter(self, obj, event):  # noqa: N802 - Qt's name
            if _pl is None and _pane is None:
                return False
            kind = event.type()
            if kind in (QEvent.Type.Move, QEvent.Type.Resize):
                _place_soon()
            elif kind == QEvent.Type.WindowStateChange and obj is mw:
                mw.progress.single_shot(0, lambda: _pl is not None and _full_screen_wait(), False)
                _place_soon()
            return False

    _pl_filter = _Follow(mw)
    mw.installEventFilter(_pl_filter)
    mw.web.installEventFilter(_pl_filter)
    mw.app.applicationStateChanged.connect(_on_app_state)


def _offer_behind(url: str, msg: str) -> None:
    """A link that won't play inside Anki: offer Behind Anki (never hijacks the independent Side Browser)."""
    global _pl_offer
    if player_available():
        _pl_offer = url
        tooltip(msg + " Use <b>Play behind Anki</b> in Backdrop's panel to watch it in your browser instead.",
                period=7000)
        refresh()
    elif player.IS_MAC:
        tooltip(msg + " To watch it behind Anki, install Chrome or Edge (free).", period=7000)
    else:
        tooltip(msg, period=6000)


def play_behind(url: str) -> None:
    """Play a link in the browser behind Anki (leaves the independent Side Browser untouched)."""
    global _pl_behind, _pl_offer
    if not _web_link(url) or not player_available():
        return
    url = url.strip()
    if conf().get("side_by_side"):
        save(side_by_side=False)  # Behind Anki plays behind the card, not docked as a side video
    if conf().get("url") != url or not conf().get("on"):
        play_url(url)
    _pl_behind = url
    _pl_offer = None
    refresh()


def _pane_search_url(query: str) -> str:
    home = _norm_side_home(conf().get("side_browser_home")).lower()
    if "duckduckgo.com" in home:
        return "https://duckduckgo.com/?q=" + quote_plus(query)
    return "https://www.google.com/search?q=" + quote_plus(query)


def _pane_go(text: str) -> None:
    """The address/search bar in the Side Browser: a link opens, anything else searches Google (or DuckDuckGo)."""
    t = (text or "").strip()
    if not t or _pane is None or _pane.closed:
        return
    if re.match(r"^https?://", t, re.I):
        url = t
    elif " " not in t and re.match(r"^[\w-]+(\.[\w-]+)+(:\d+)?(/.*)?$", t):
        url = "https://" + t
    else:
        url = _pane_search_url(t)
    _pane.navigate(url)


def _player_cmd(msg: dict) -> None:
    global _pl_rect, _pane_rect, _pl_peek, _pl_behind
    act = msg.get("act")
    # ---- Independent Side Browser actions ----
    if act == "pane_toggle":
        open_val = msg.get("open")
        toggle_side_browser(open_val if isinstance(open_val, bool) else None)
        return
    if act == "pane_close":
        close_side_browser()
        return
    if act == "pane_resizing":
        if _pane is not None and not _pane.closed:
            layer.set_widget_pass_clicks(_pane, bool(msg.get("on")))
        return
    if act == "pane_rect":
        try:
            r = tuple(float(msg[k]) for k in ("x", "y", "w", "h"))
        except (KeyError, TypeError, ValueError):
            return
        if all(math.isfinite(v) for v in r) and r[2] > 20 and r[3] > 20:
            _pane_rect = r
            _place_soon()
        return
    if act in ("pane_back", "pane_forward", "pane_home", "pane_go", "pane_external"):
        if _pane is None or _pane.closed:
            return
        if act in ("pane_back", "pane_forward"):
            _pane.history(-1 if act == "pane_back" else 1)
        elif act == "pane_home":
            _pane.navigate(_norm_side_home(conf().get("side_browser_home")))
        elif act == "pane_go":
            _pane_go(msg.get("text"))
        elif act == "pane_external":
            _open_outside(_pane.info.get("url") or _norm_side_home(conf().get("side_browser_home")))
        return

    # ---- Behind Anki actions ----
    if act == "rect":
        try:
            r = tuple(float(msg[k]) for k in ("x", "y", "w", "h"))
        except (KeyError, TypeError, ValueError):
            return
        if all(math.isfinite(v) for v in r) and r[2] > 20 and r[3] > 20:
            _pl_rect = r
            seethrough.reclear()  # the page just finished drawing: themes may have painted it solid
            _place_soon()
        return
    if act == "behind" and isinstance(msg.get("url"), str):
        # Only the link Backdrop itself offered (card content shares this page and could send any link).
        if _pl_offer and msg["url"].strip() == _pl_offer:
            play_behind(msg["url"])
        return
    if act == "peek":
        _pl_peek = bool(msg.get("on")) and _pl_mode == "behind" and _pl is not None
        seethrough.ignore_mouse(_pl_peek)
        return
    if _pl is None or _pl.closed:
        return
    if act == "close":
        _pl_behind = None
        apply({"on": False})
    elif act == "pause":
        save(paused=not _pl_paused)
        _player_pause(not _pl_paused)
        refresh()


_signin_profile = None
_otr_profile = None
_det_lock = threading.Lock()
_detected_media = {}  # norm(page_url) -> {"url": media_url, "referer": page_url, "at": monotonic()}

AD_DOMAINS = frozenset({
    "doubleclick.net", "googlesyndication.com", "googleadservices.com", "adservice.google.com",
    "popads.net", "popcash.net", "propellerads.com", "exoclick.com", "juicyads.com", "adsterra.com",
    "highperformanceformat.com", "hilltopads.net", "clickadu.com", "monetag.com", "trafficjunky.com",
    "trafficstars.com", "outbrain.com", "taboola.com", "mgid.com", "revcontent.com", "adnxs.com",
    "criteo.com", "rubiconproject.com", "pubmatic.com", "openx.net", "casalemedia.com",
    "amazon-adsystem.com", "moatads.com", "scorecardresearch.com", "quantserve.com", "hotjar.com",
    "pushwoosh.com", "onesignal.com", "tsyndicate.com", "acscdn.com", "a-ads.com", "ad-maven.com",
    "admaven.com", "onclickalgo.com", "onclickmax.com", "onclkds.com", "pemsrv.com", "realsrv.com",
    "magsrv.com", "dtscout.com", "histats.com", "mc.yandex.ru", "adroll.com", "serving-sys.com",
    "2mdn.net", "zedo.com", "bidswitch.net", "sharethrough.com", "lijit.com", "tapad.com",
    "yieldmo.com", "smartadserver.com", "adform.net", "mediavine.com", "adthrive.com", "ezoic.net",
    "infolinks.com", "chitika.com", "buysellads.com", "carbonads.net",
    # trackers that only watch what you do
    "google-analytics.com", "clarity.ms", "fullstory.com", "mouseflow.com", "luckyorange.com", "crazyegg.com",
    "chartbeat.com", "demdex.net", "krxd.net", "bluekai.com", "bat.bing.com", "analytics.tiktok.com",
})
ALLOWED_AUTH_POPUP_HOSTS = frozenset({
    "accounts.google.com", "login.live.com", "appleid.apple.com", "passport.bilibili.com",
    "passport.twitch.tv", "id.twitch.tv", "github.com", "apple.com", "accounts.spotify.com",
})
_TWO_PART_TLDS = frozenset({"co.uk", "org.uk", "ac.uk", "com.cn", "net.cn", "org.cn", "co.jp", "com.au", "com.br", "co.kr"})
_MEDIA_URL_RE = re.compile(r"\.(m3u8|mpd|mp4|webm|flv)(?:$|[?#&])", re.I)
_MEDIA_SKIP_RE = re.compile(r"(\.(ts|m4s|aac|vtt|jpg|jpeg|png|webp|gif)(?:$|\?)|preview|thumb|sprite|storyboard|adserver|vast|vpaid)", re.I)


def _is_ad_host(host: str) -> bool:
    h = (host or "").strip(".").lower()
    if not h:
        return False
    parts = h.split(".")
    for i in range(len(parts) - 1):
        if ".".join(parts[i:]) in AD_DOMAINS:
            return True
    return False


def _base_domain(url_or_host: str) -> str:
    s = (url_or_host or "").strip()
    if not s:
        return ""
    host = (urlparse(s if "://" in s else "https://" + s).hostname or "").lower().strip(".")
    if not host:
        return ""
    parts = host.split(".")
    if len(parts) <= 2:
        return host
    if ".".join(parts[-2:]) in _TWO_PART_TLDS and len(parts) >= 3:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def _should_allow_popup(current_url: str, target_url: str, user_initiated: bool) -> bool:
    """Allow user-clicked same-site links or known login pop-ups; block surprise or cross-site ad pop-ups."""
    t = (target_url or "").strip()
    if not t.lower().startswith(("http://", "https://")):
        return False
    thost = (urlparse(t).hostname or "").lower()
    if not thost or _is_ad_host(thost) or not user_initiated:
        return False
    if thost in ALLOWED_AUTH_POPUP_HOSTS:
        return True
    cur_base = _base_domain(current_url)
    tgt_base = _base_domain(thost)
    if cur_base in ("google.com", "duckduckgo.com", "bing.com"):
        return True
    return bool(cur_base and cur_base == tgt_base)


def _looks_like_media_url(url: str) -> bool:
    s = (url or "").strip()
    if not s.lower().startswith(("http://", "https://")) or len(s) > 2000:
        return False
    host = (urlparse(s).hostname or "").lower()
    if _is_ad_host(host) or _MEDIA_SKIP_RE.search(s):
        return False
    return bool(_MEDIA_URL_RE.search(s))


def _record_detected_media(page_url: str, media_url: str) -> None:
    if not page_url or not media_url:
        return
    key = _norm_url(page_url)
    if not key.startswith(("http://", "https://")):
        return
    is_manifest = bool(LIVE_MEDIA.search(urlparse(media_url).path))
    with _det_lock:
        cur = _detected_media.get(key)
        if cur and not is_manifest and LIVE_MEDIA.search(urlparse(cur["url"]).path):
            return  # keep manifest over plain fragment/file
        _detected_media[key] = {"url": media_url, "referer": page_url, "at": time.monotonic()}
        if len(_detected_media) > 50:
            oldest = min(_detected_media, key=lambda k: _detected_media[k]["at"])
            _detected_media.pop(oldest, None)


def _signin_dir() -> str:
    # Anki's main folder, beside (not inside) your profile and add-on folders, which Loadout copies between
    # computers; AnkiWeb never sees it either.
    return os.path.join(mw.pm.base, "backdrop_browser")


def _protect_signin_files(path: str) -> None:
    if os.name == "nt":
        return
    try:
        os.chmod(path, 0o700)
        cookies = os.path.join(path, "Cookies")
        if os.path.exists(cookies):
            os.chmod(cookies, 0o600)
    except OSError:
        pass


def _harden_profile(prof) -> None:
    """Attach ad/pop-under blocking, automatic download prevention, and media sniffing to a Browse profile."""
    if prof is None or getattr(prof, "_bd_hardened", False):
        return
    prof._bd_hardened = True
    try:
        from PyQt6.QtWebEngineCore import QWebEngineSettings, QWebEngineUrlRequestInterceptor

        class _SafetyInterceptor(QWebEngineUrlRequestInterceptor):
            def interceptRequest(self, info):
                try:
                    qurl = info.requestUrl()
                    scheme = qurl.scheme().lower()
                    if scheme not in ("http", "https", "data", "blob", "about", "ws", "wss", "chrome-extension"):
                        info.block(True)
                        return
                    host = (qurl.host() or "").lower()
                    if scheme in ("http", "https") and _is_ad_host(host):
                        info.block(True)
                        return
                    if scheme in ("http", "https"):
                        info.setHttpHeader(b"Sec-GPC", b"1")  # "do not sell or share my data"
                    url_s = qurl.toString()
                    first = info.firstPartyUrl().toString()
                    if scheme in ("http", "https") and first.startswith(("http://", "https://")) and _looks_like_media_url(url_s):
                        _record_detected_media(first, url_s)
                except Exception:
                    pass

        interceptor = _SafetyInterceptor(prof)
        prof._bd_interceptor = interceptor
        prof.setUrlRequestInterceptor(interceptor)

        def on_download(item):
            try:
                fname = item.downloadFileName() or "file"
            except Exception:
                fname = "file"
            try:
                item.cancel()
            except Exception:
                pass
            if _pane is not None and not _pane.closed and _pane.isVisible() and _browse is None:
                tooltip(f"Downloads are off here: {fname}. Use ↗ to open the page in your browser.", period=4500)
            if _browse is not None and hasattr(_browse, "_show_blocked"):
                try:
                    _browse._show_blocked(f"Blocked automatic download: {fname}")
                except Exception:
                    pass

        prof.downloadRequested.connect(on_download)
        s = prof.settings()
        WA = QWebEngineSettings.WebAttribute
        for name in ("AllowRunningInsecureContent", "LocalContentCanAccessRemoteUrls", "LocalContentCanAccessFileUrls", "PluginsEnabled"):
            attr = getattr(WA, name, None)
            if attr is not None:
                s.setAttribute(attr, False)
    except Exception:
        pass


def _browse_profile():
    """Always use an isolated, hardened profile for Browse (off-the-record by default, or saved locally when Stay signed in is on)."""
    global _signin_profile, _otr_profile
    try:
        from PyQt6.QtWebEngineCore import QWebEngineProfile
    except Exception:
        return None
    if not conf().get("stay_signed_in"):
        if _otr_profile is None:
            _otr_profile = QWebEngineProfile(mw)
        _harden_profile(_otr_profile)
        return _otr_profile
    path = _signin_dir()
    if _signin_profile is not None and not _signin_profile.persistentStoragePath().startswith(path):
        _signin_profile = None
    if _signin_profile is None:
        os.makedirs(path, exist_ok=True)
        prof = QWebEngineProfile("backdrop-browse", mw)
        prof.setPersistentStoragePath(path)
        prof.setCachePath(os.path.join(path, "cache"))
        # Keep the site's login cookie even when the site meant it for one visit only.
        prof.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
        _signin_profile = prof
    _protect_signin_files(path)
    _harden_profile(_signin_profile)
    return _signin_profile


def forget_logins() -> None:
    """Sign out of every site in the Browse window and delete what it kept."""
    if _signin_profile is not None:
        try:
            _signin_profile.cookieStore().deleteAllCookies()
            _signin_profile.clearHttpCache()
            _signin_profile.clearAllVisitedLinks()
        except Exception:
            pass
    shutil.rmtree(_signin_dir(), ignore_errors=True)
    live.set_youtube_login("", False)
    # The browser engine finishes some writes a moment later, so delete again then (and at every start while it's off).
    from aqt.qt import QTimer
    QTimer.singleShot(3000, lambda: conf().get("stay_signed_in") or shutil.rmtree(_signin_dir(), ignore_errors=True))


_yt_login_at = 0.0  # when the Browse window's YouTube login was last read


def _read_youtube_login() -> tuple:
    """(Cookie header, signed in?) from the Browse window's saved youtube.com cookies ("Stay signed in"), read-only.
    Qt's own cookie store doesn't report cookies saved in earlier sessions, so its file is read directly."""
    import sqlite3
    from urllib.request import pathname2url
    if not conf().get("stay_signed_in"):
        return "", False
    path = os.path.join(_signin_dir(), "Cookies")
    if not os.path.exists(path):
        return "", False
    now = (time.time() + 11644473600) * 1_000_000  # Chromium counts microseconds from 1601
    try:
        con = sqlite3.connect(f"file:{pathname2url(path)}?mode=ro&immutable=1", uri=True, timeout=2)
        try:
            rows = con.execute("SELECT name, value, has_expires, expires_utc FROM cookies "
                               "WHERE host_key = '.youtube.com' OR host_key LIKE '%.youtube.com' OR host_key = 'youtube.com'").fetchall()
        finally:
            con.close()
    except Exception:  # noqa: BLE001  being written, or a different format: try again next time
        return "", False
    jar = {n: v for n, v, has_exp, exp in rows
           if n and v and not re.search(r"[;\s]", n + v) and not (has_exp and exp and exp < now)}  # encrypted ones have no value
    return "; ".join(f"{n}={v}" for n, v in jar.items()), any(n in jar for n in ("LOGIN_INFO", "SAPISID"))


def _check_youtube_login(force: bool = False) -> None:
    """Keep live.py's copy of your YouTube login current (at most once a minute), so YouTube's Up next is picked for
    you, as in your own browser. Only youtube.com cookies, only sent to YouTube."""
    global _yt_login_at
    if not force and time.time() - _yt_login_at < 60:
        return
    _yt_login_at = time.time()
    live.set_youtube_login(*_read_youtube_login())


def youtube_sign_in() -> None:
    """The "(signed out)" note: sign in to YouTube in the Browse window, kept so Up next can use it."""
    global _yt_login_at
    if not conf().get("stay_signed_in"):
        save(stay_signed_in=True)
    _yt_login_at = 0.0  # look again soon after signing in
    open_browse("https://accounts.google.com/ServiceLogin?service=youtube&continue=https%3A%2F%2Fwww.youtube.com%2F")
    tooltip("Sign in to YouTube here once. YouTube's suggestions in Up next will then be picked for you.", period=6000)


def _ensure_yt_recent_seeded() -> None:
    global _yt_recent_seeded
    if _yt_recent_seeded:
        return
    _yt_recent_seeded = True
    try:
        live.seed_yt_recent(conf().get("yt_recent"))
    except Exception:
        pass


def _persist_yt_recent() -> None:
    cur = live.yt_recent()
    try:
        if cur != (conf().get("yt_recent") or []):
            save(yt_recent=cur)
    except Exception:
        pass


def on_profile_did_open() -> None:
    _ensure_yt_recent_seeded()
    if not conf().get("stay_signed_in"):
        shutil.rmtree(_signin_dir(), ignore_errors=True)


MAX_QUICK = 6  # your own quick links in the Browse window


def quick_links() -> list:
    """Your own quick links ({label, url}), checked: the saved config can be edited by hand."""
    out = []
    for q in conf().get("quick_links") or []:
        if (isinstance(q, dict) and isinstance(q.get("url"), str) and q["url"].lower().startswith(("http://", "https://"))
                and isinstance(q.get("label"), str) and q["label"].strip()):
            out.append({"label": q["label"].strip()[:40], "url": q["url"][:2000]})
    return out[:MAX_QUICK]


def source(url: str, start: int, paused: bool = False) -> dict:
    """What to play for a link: a YouTube embed, Spotify (app or web), a plain video file, or the page itself."""
    url = url.strip()
    if spotify.is_spotify_app(url):
        return {"kind": "spotify", "src": "", "app": True}
    if not url.lower().startswith(("http://", "https://")):
        url = "https://" + url  # also defuses javascript: and file: links
    if spotify.is_spotify(url):
        return {"kind": "spotify", "src": ""}
    yt = live.is_youtube(url)  # other sites use ?list= and ?v= too
    playlist = parse_qs(urlparse(url).query).get("list", [""])[0] if yt else ""
    video = YT_ID.search(url) if yt else None
    if video or playlist:
        vid = video.group(1) if video else "videoseries"
        params = f"autoplay={0 if paused else 1}&controls=0&disablekb=1&rel=0&iv_load_policy=3&playsinline=1&enablejsapi=1"
        # YouTube's loop=1&playlist=ID breaks live streams, so single videos are looped by backdrop.js instead.
        if playlist:
            params += f"&loop=1&list={playlist}"
        if start and video:
            params += f"&start={start}"
        return {"kind": "youtube", "src": f"https://www.youtube.com/embed/{vid}?{params}"}
    if VIDEO_FILE.search(urlparse(url).path):
        return {"kind": "video", "src": url, "start": start}
    tt = TIKTOK_ID.search(url)
    if tt:
        # TikTok's main page blocks framing (X-Frame-Options: SAMEORIGIN); player/v1 embeds cleanly as fallback when yt-dlp isn't used.
        return {"kind": "page", "src": f"https://www.tiktok.com/player/v1/{tt.group(1)}?autoplay=1&loop=1"}
    # shortcut: other sites are framed as-is; many refuse framing (blank backdrop), add per-site embeds if users ask
    return {"kind": "page", "src": url}


def max_streams(c: dict = None) -> int:
    """Side-by-side split view caps at 3 streams; Backdrop mode supports up to 4."""
    return MAX_SIDE_STREAMS if (c or conf()).get("side_by_side") else MAX_STREAMS


def software_rendering() -> bool:
    # Blur roughly doubles CPU use without a GPU (measured 50% -> 100% of a core), so it is skipped there.
    try:
        from aqt.profiles import VideoDriver
        return mw.pm.video_driver() == VideoDriver.Software
    except Exception:
        return False


def active_urls(c: dict = None) -> list:
    c = c or conf()
    cap = max_streams(c)
    raw = [u.strip() for u in (c.get("urls") or []) if isinstance(u, str) and u.strip()]
    out, seen = [], set()
    for u in raw:
        if u not in seen:
            seen.add(u)
            out.append(u)
            if len(out) >= cap:
                break
    if not out and c.get("url"):
        out = [c["url"]]
    return out


def _sanitize_favorites(raw) -> list:
    if not isinstance(raw, list):
        return []
    out, seen_urls = [], set()
    for it in raw:
        if not isinstance(it, dict):
            continue
        u = it.get("url", "").strip() if isinstance(it.get("url"), str) else ""
        if not u or len(u) > 2000 or u in seen_urls:
            continue
        seen_urls.add(u)
        t = it.get("title", "").strip()[:300] if isinstance(it.get("title"), str) else ""
        out.append({"url": u, "title": t})
        if len(out) >= MAX_FAVORITES:
            break
    return out


def _recent_title(c: dict, url: str) -> str:
    if spotify.is_spotify_app(url):
        st = spotify.app_cached_state()
        t, a = st.get("title") or "", st.get("artist") or ""
        return f"{t} — {a}" if (t and a) else (t or "Spotify")
    if url == c.get("url") and c.get("title"):
        return c["title"]
    for r in c.get("recent") or []:
        if r.get("url") == url and r.get("title"):
            return r.get("title", "")
    for it in _sanitize_favorites(c.get("favorites")):
        if it["url"] == url and it["title"]:
            return it["title"]
    return ""


def _remember_recent(c: dict, url: str, title: str = "") -> list:
    if spotify.is_spotify_app(url):
        return list(c.get("recent") or [])
    current = [{"url": c["url"], "title": c["title"]}] if c.get("url") and not spotify.is_spotify_app(c["url"]) else []  # may predate the recent list
    known = [r for r in c.get("recent", []) + current if r.get("url") == url]
    title = title or (known[0].get("title", "") if known else "") or _recent_title(c, url)
    rest, seen = [], {url}
    for r in current + c.get("recent", []):
        if r.get("url") not in seen:
            seen.add(r["url"])
            rest.append(r)
    return ([{"url": url, "title": title}] + rest)[:5]


def is_favorite(url: str, c: dict = None) -> bool:
    u = (url or "").strip() if isinstance(url, str) else ""
    if not u:
        return False
    return any(it["url"] == u for it in _sanitize_favorites((c or conf()).get("favorites")))


def add_favorite(url: str, title: str = "") -> bool:
    url = (url or "").strip() if isinstance(url, str) else ""
    if not url or len(url) > 2000:
        return False
    c = conf()
    favs = _sanitize_favorites(c.get("favorites"))
    title = (title.strip()[:300] if isinstance(title, str) else "") or _recent_title(c, url)
    existing = next((it for it in favs if it["url"] == url), None)
    if existing is not None:
        if title and not existing["title"]:
            existing["title"] = title
            save(favorites=favs)
            return True
        return False
    if len(favs) >= MAX_FAVORITES:
        return False
    favs.insert(0, {"url": url, "title": title})
    save(favorites=favs)
    return True


def remove_favorite(url: str) -> bool:
    url = (url or "").strip() if isinstance(url, str) else ""
    if not url:
        return False
    c = conf()
    favs = _sanitize_favorites(c.get("favorites"))
    kept = [it for it in favs if it["url"] != url]
    if len(kept) == len(favs):
        return False
    save(favorites=kept)
    return True


def toggle_favorite(url: str, title: str = "") -> bool:
    """Toggle a link in Favorites; returns True if now favorited, False if removed."""
    url = (url or "").strip() if isinstance(url, str) else ""
    if not url or len(url) > 2000:
        return False
    if is_favorite(url):
        remove_favorite(url)
        return False
    add_favorite(url, title)
    return True


def rename_favorite(url: str, title: str) -> bool:
    """Give a favorite link your own name; the same link in Recent and Now Playing shows it too."""
    url = (url or "").strip() if isinstance(url, str) else ""
    title = " ".join(title.split())[:120] if isinstance(title, str) else ""
    if not url or not title:
        return False
    c = conf()
    favs = _sanitize_favorites(c.get("favorites"))
    it = next((x for x in favs if x["url"] == url), None)
    if it is None:
        return False
    it["title"] = title
    recent = [{**r, "title": title} if r.get("url") == url else r for r in c.get("recent") or []]
    save(favorites=favs, recent=recent, **({"title": title} if c.get("url") == url else {}))
    return True


def _norm_url(url: str) -> str:
    return (url or "").strip().rstrip("/").lower()


def _browse_start_url(c: dict = None) -> str:
    """Avoid reopening a video that is already playing in the backdrop; open its site home page instead."""
    c = c or conf()
    last = (_last_browse_url or "https://www.youtube.com").strip()
    if not last.lower().startswith(("http://", "https://")):
        return "https://www.youtube.com"
    playing = {_norm_url(u) for u in active_urls(c)} if c.get("on") else set()
    if _norm_url(last) in playing:
        parsed = urlparse(last)
        if parsed.scheme and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}/"
        return "https://www.youtube.com"
    return last


def _stream_spec(url: str, start: int, paused: bool, title: str = "") -> dict:
    spec = {"url": url, "title": title, **source(url, start, paused)}
    if spec["kind"] == "spotify":
        if spec.get("app"):
            st = spotify.app_cached_state()
            t, a = st.get("title") or "", st.get("artist") or ""
            track_title = f"{t} — {a}" if (t and a) else (t or ("Spotify — Open Spotify to play" if not st.get("running") else "Spotify"))
            spec.update(
                cover=st.get("cover") or "",
                bg=st.get("bg") or "",
                bg_tint=st.get("bg_tint") or "",
                title=track_title,
                duration=float(st.get("duration") or 0),
                start=float(st.get("position") or 0),
                playing=bool(st.get("playing")),
                running=bool(st.get("running")),
                shuffling=bool(st.get("shuffling")),
                album={"index": 0, "count": 2, "app": True},
            )
            return spec
        sp = spotify.web_state(url)
        if sp:
            aud = sp["audio"] + (f"?start={int(start)}" if sp.get("aconv") and start >= 1 else "")
            spec.update(
                audio=aud,
                aconv=bool(sp.get("aconv")),
                cover=sp.get("cover") or "",
                bg=sp.get("bg") or "",
                bg_tint=sp.get("bg_tint") or "",
                duration=float(sp.get("duration") or 0),
                start=int(start),
                title=sp.get("title") or title,
            )
            lst = spotify.web_list(url)
            if lst and lst["count"] > 1:
                spec["album"] = {"index": lst["index"], "count": lst["count"]}
        else:
            spec["spwait"] = True
        return spec
    if live.ready(url):
        spec.update(kind="video", src=live.address(url), start=0, live=True)
        clip = live.vod(url)
        if clip:  # a normal video (not live): the converter restarts at the saved time, which also makes seeking work
            spec.update(vod=True, duration=clip.get("duration") or 0, start=int(start))
            if start >= 1:
                spec["src"] += f"?start={int(start)}"
        album = live.album(url)
        if album:  # several videos behind one link (a photo/video album, a multi-video post): the panel can switch
            spec["album"] = album
    elif live.direct(url):
        # A website's own AV1/VP9 file, played by Anki's browser itself; only AAC sound goes through the converter.
        d = live.direct(url)
        spec.update(kind="video", src=d["video"], start=int(start), duration=d["duration"])
        if d["audio"]:
            aud = d["audio"] + (f"?start={int(start)}" if d["aconv"] and start >= 1 else "")
            spec.update(audio=aud, yt=True, aconv=d["aconv"], height=d["height"])
    elif live.yt_direct(url):
        d = live.yt_direct(url)
        spec.update(kind="video", src=d["video"], audio=d["audio"], yt=True, start=int(start), height=d["height"],
                    duration=d["duration"])
        if d.get("one") and url not in _yt_split:  # picture and sound in one player, so they can't come apart
            spec.update(one=True, vcodec=d["one"]["vcodec"], src=d["one"]["video"], audio=d["one"]["audio"])
        lst = live.yt_list(url)
        if lst and lst["count"] > 1:
            spec["album"] = {"index": lst["index"], "count": lst["count"]}
    elif spec["kind"] == "youtube" and url in _yt_live:
        spec.update(src="about:blank", convert=True)  # a live stream: the converter plays it
    elif spec["kind"] == "youtube" and _yt_direct_ok(url):
        spec.update(src="about:blank", ytwait=True)  # YouTube's own player stops after ~1 minute in Anki
    elif spec["kind"] == "page" and (
        STREAM_SITES.search(urlparse(spec["src"]).hostname or "") or LIVE_MEDIA.search(urlparse(spec["src"]).path)
    ):
        spec["src"] = "about:blank"  # framed sites or raw manifests won't play directly; live.py replaces this once ready
    elif spec["kind"] == "youtube" and url in convert_links() and os.path.exists(live.helper_path(ADDON_DIR)):
        spec.update(src="about:blank", convert=True)  # YouTube refused it before: skip the ~2 s failed attempt
    fps = live.stream_fps(url)
    if fps:
        spec["fps"] = fps
    return spec


def _yt_direct_ok(url: str) -> bool:
    return url not in _yt_embed and os.path.exists(live.helper_path(ADDON_DIR)) and sys.version_info >= (3, 10)


def _queue(c: dict = None) -> list:
    raw = (c or conf()).get("queue")
    out = []
    for it in raw if isinstance(raw, list) else []:
        if isinstance(it, dict) and isinstance(it.get("url"), str) and it["url"].strip():
            out.append({"url": it["url"].strip()[:2000], "title": str(it.get("title") or "")[:300]})
    return out[:MAX_QUEUE]


def _end_mode(c: dict = None) -> str:
    m = (c or conf()).get("end_mode")
    return m if m in VALID_END_MODES else "upnext"


def _is_list(url: str) -> bool:
    """A link with several things in a row (Spotify, a playlist, an album): Spotify-style repeat applies."""
    if not url:
        return False
    if spotify.is_spotify_app(url):
        return True
    lst = (spotify.web_list(url) if spotify.is_spotify(url) else None) or live.yt_list(url)
    if lst and lst.get("count", 0) > 1:
        return True
    alb = live.album(url)
    return bool(alb and alb.get("count", 0) > 1)


def _repeat_mode(c: dict, url: str) -> str:
    """The repeat button's state for this link: lists know off/all/one, single videos off/one/shuffle."""
    m = c.get("repeat")
    m = m if m in REPEAT_MODES else "off"
    if _is_list(url):
        return "off" if m == "shuffle" else m
    return "off" if m == "all" else m


def _random_saved(c: dict, url: str) -> dict:
    """Shuffle for a single video: a random link from Favorites (else Recent), not one played lately."""
    import random
    playing = set(active_urls(c))
    lately = {u for u, _ in _play_history[-10:]}
    favs = _sanitize_favorites(c.get("favorites"))
    pools = ([favs] if favs else []) + [[r for r in (c.get("recent") or []) if isinstance(r, dict) and isinstance(r.get("url"), str)]]
    for items in pools:
        fresh = [it for it in items if it["url"] != url and it["url"] not in playing and it["url"] not in lately]
        cands = fresh or [it for it in items if it["url"] != url and it["url"] not in playing]
        if cands:
            it = random.choice(cands)
            return {"url": it["url"], "title": it.get("title") or ""}
    return {}


def _next_saved(c: dict, url: str) -> dict:
    """The link after this one in Favorites (else in Recent), skipping ones already playing."""
    playing = set(active_urls(c))
    favs = _sanitize_favorites(c.get("favorites"))
    lists = ([favs] if favs else []) + [[r for r in (c.get("recent") or []) if isinstance(r, dict) and isinstance(r.get("url"), str)]]
    for items in lists:
        urls = [it["url"] for it in items]
        if url not in urls:
            continue
        i = urls.index(url)
        for step in range(1, len(urls)):
            cand = items[(i + step) % len(urls)]
            if cand["url"] not in playing:
                return {"url": cand["url"], "title": cand.get("title") or ""}
    return {}


def _queue_view(c: dict, primary_url: str) -> dict:
    items = [
        {"source": "queue", "index": i, "title": it["title"] or _site(it["url"]), "url": it["url"]}
        for i, it in enumerate(_queue(c))
    ]
    is_sp_app = spotify.is_spotify_app(primary_url)
    sp_api_conn = spotify.api_is_connected(ADDON_DIR) if is_sp_app else False
    sp_api_err = ""
    if is_sp_app:
        cached = spotify.api_cached_queue()
        sp_api_err = cached.get("error") or ""
        for i, it in enumerate(cached.get("items") or []):
            items.append({
                "source": "spotify_api",
                "index": i,
                "title": it.get("title") or it.get("uri") or "",
                "uri": it.get("uri") or "",
            })
    elif spotify.is_spotify(primary_url):
        for it in spotify.web_upcoming(primary_url):
            items.append({"source": "playlist", "index": it["index"], "title": it["title"]})
    elif live.is_youtube(primary_url) and live.yt_list(primary_url):
        for it in live.yt_list_upcoming(primary_url):
            items.append({"source": "playlist", "index": it["index"], "title": it["title"]})
    else:  # an album or list from any other site
        for it in live.album_upcoming(primary_url):
            items.append({"source": "playlist", "index": it["index"], "title": it["title"]})
    out = {"items": items, "is_spotify_app": is_sp_app}
    if is_sp_app:
        out["spotify_api_connected"] = sp_api_conn
        out["spotify_api_error"] = sp_api_err
    return out


def _up_next_info(c: dict, url: str):
    """What plays after the first video, for the "Up next" line: {"title", "queued", "shuffle", "repeat"} or None."""
    q = _queue(c)
    if spotify.is_spotify_app(url):
        sp_q = spotify.api_cached_queue().get("items") or [] if spotify.api_is_connected(ADDON_DIR) else []
        title = (q[0]["title"] or _site(q[0]["url"])) if q else ((sp_q[0].get("title") or "") if sp_q else "Next track in Spotify")
        return {
            "queued": len(q),
            "shuffle": bool(spotify.app_cached_state().get("shuffling")),
            "title": title,
            "repeat": _repeat_mode(c, url) == "one",
            "spotify_app": True,
        }
    sp_lst = spotify.web_list(url) if spotify.is_spotify(url) else None
    lst = sp_lst or live.yt_list(url)
    alb = live.album(url)
    shuf = (lst["shuffle"] if lst and lst["count"] > 1 else alb.get("shuffle", False) if alb
            else (False if len(q) >= 2 else None))
    rep_mode = _repeat_mode(c, url)
    info = {"queued": len(q), "shuffle": shuf, "title": "", "repeat": rep_mode == "one"}
    mode = _end_mode(c)
    if rep_mode == "one":
        pass  # "Repeats this one"
    elif q:
        info["title"] = q[0]["title"] or _site(q[0]["url"])
    elif lst and lst["count"] > 1 and (not lst["at_end"] or rep_mode == "all"):
        info["title"] = lst["next_title"]
    elif sp_lst and sp_lst["count"] > 1:
        info["title"] = "Stops after this one"  # Spotify: the end of a playlist with repeat off
    elif alb and alb["count"] > 1 and (alb["index"] + 1 < alb["count"] or rep_mode == "all"):
        info["title"] = f"Video {alb['next']} of {alb['count']}"
    elif rep_mode == "shuffle":
        info["title"] = "A random saved link (shuffle)"
    elif mode in UP_NEXT_MODES and live.is_bilibili(url) and live.bilibili_bvid(url):
        nxt_u, nxt_t = live.cached_bili_up_next(url)
        if not nxt_u and (live.ready(url) or live.direct(url)):
            _prefetch_up_next(url)
        if not nxt_u and not (live.ready(url) or live.direct(url)):
            nxt = _next_saved(c, url)
            if not nxt:
                return None if info["shuffle"] is None else {**info, "repeat": True}
            info["title"] = nxt["title"] or _site(nxt["url"])
            return info
        info["title"] = nxt_t or (nxt_u if nxt_u else "")
    elif mode == "saved" or not live.is_youtube(url):
        nxt = _next_saved(c, url)
        if not nxt:
            return None if info["shuffle"] is None else {**info, "repeat": True}
        info["title"] = nxt["title"] or _site(nxt["url"])
    else:
        _check_youtube_login()  # first: a changed login forgets Up next picks made for someone else
        vid, title = live.cached_up_next(url, mode == "upnext")
        if not vid and live.yt_direct(url):
            _prefetch_up_next(url)
        if not vid and not live.yt_direct(url):
            return None
        info["title"] = title or ("YouTube's next video" if vid else "")
        # The quiet "(signed out)" note only when the pick is YouTube's own (personal); a creator's pick is the same for all.
        info["signed_out"] = bool(vid) and not live.youtube_signed_in() and not live.up_next_by_creator(url, mode == "upnext")
    return info


def _prefetch_up_next(url: str) -> None:
    """Read YouTube or Bilibili Up next for the playing video in the background, then redraw the panel line."""
    if url in _upnext_looking:
        return
    _ensure_yt_recent_seeded()
    for active_u in active_urls():
        _note_played(active_u)
    is_bili = live.is_bilibili(url) and bool(live.bilibili_bvid(url))
    if not is_bili:
        _check_youtube_login()
    _upnext_looking.add(url)

    def done(fut):
        _upnext_looking.discard(url)
        try:
            got = fut.result()
        except Exception:
            got = ("", "")
        if got[0] and url in active_urls() and conf()["on"]:
            refresh()

    if is_bili:
        run_bg(lambda: live.bili_up_next(url), done)
    else:
        creator = _end_mode() == "upnext"
        run_bg(lambda: live.yt_up_next(url, creator), done)


def _pomodoro_state() -> dict:
    """Read-only check for Pomodoro Bar (239058710) or any generic Pomodoro/break add-on."""
    for mod in list(sys.modules.values()):
        f = getattr(mod, "__file__", "") or ""
        if "addons21" not in f or mod is sys.modules.get(__name__):
            continue
        # Pomodoro Bar (239058710)
        if hasattr(mod, "_resting") and hasattr(mod, "_rest_elapsed") and hasattr(mod, "_rest_duration_seconds"):
            if getattr(mod, "_resting", False):
                left = max(0, int(mod._rest_duration_seconds() - mod._rest_elapsed()))
                return {"rest_left": left, "rest_done": left <= 0}
            if getattr(mod, "_completed", False):
                return {"rest_done": True}
        # Generic duck-typed Pomodoro/timer add-ons
        resting = getattr(mod, "is_resting", None)
        if callable(resting):
            resting = resting()
        if resting is None:
            resting = getattr(mod, "resting", getattr(mod, "on_break", False))
        if resting:
            for attr in ("rest_remaining", "break_remaining", "remaining_seconds", "seconds_left"):
                val = getattr(mod, attr, None)
                val = val() if callable(val) else val
                if isinstance(val, (int, float)) and math.isfinite(val):
                    left = max(0, int(val))
                    return {"rest_left": left, "rest_done": left <= 0}
            return {}
    return {}


BREAK_MINUTES = (0, 5, 10, 15, 20, 30)  # 0 = count up


def _break_info() -> dict:
    if not _break_mode:
        return {"active": False}
    minutes = quick_conf().get("break_minutes")
    minutes = minutes if minutes in BREAK_MINUTES else 0
    now = time.monotonic()
    info = {"active": True, "elapsed": max(0, int(now - _break_started)), "minutes": minutes}
    if minutes:
        info["left"] = max(0, minutes * 60 - int(now - max(_break_started, _countdown_from)))
    try:
        info.update(_pomodoro_state())
    except Exception:
        pass
    return info


def _pomodoro_bar():
    """Pomodoro Bar (239058710), if installed: told directly about a break, since the card screen stays open."""
    mod = sys.modules.get("239058710")
    return mod if mod is not None and hasattr(mod, "_pause_for_review_exit") and hasattr(mod, "_on_state_did_change") else None


_auto_advance_paused = False


def _review_chrome(break_on: bool) -> None:
    """During a break on the card screen: hide the answer buttons and pause Pomodoro Bar; after it, bring them
    back, restart the card's timer (the break isn't counted as answer time) and resume Pomodoro Bar."""
    bottom = getattr(getattr(mw, "reviewer", None), "bottom", None)
    web = getattr(bottom, "web", None)
    try:
        web.setVisible(not break_on) if web is not None else None
    except Exception:
        pass
    global _auto_advance_paused
    rv = getattr(mw, "reviewer", None)
    try:  # Anki's auto advance would answer the hidden card mid-break
        if break_on and getattr(rv, "auto_advance_enabled", False):
            rv.auto_advance_enabled = False
            rv._clear_auto_advance_timers()
            _auto_advance_paused = True
        elif not break_on and _auto_advance_paused:
            _auto_advance_paused = False
            rv.auto_advance_enabled = True
            rv.auto_advance_if_enabled()
    except Exception:
        _auto_advance_paused = False
    pomo = _pomodoro_bar()
    try:
        if break_on:
            if pomo:
                pomo._pause_for_review_exit()
        else:
            card = getattr(rv, "card", None)
            if card is not None and hasattr(card, "start_timer"):
                card.start_timer()
            if pomo:
                pomo._on_state_did_change("review", "overview")
    except Exception:
        pass


def _stop_break_timer() -> None:
    global _break_timer
    if _break_timer is not None:
        try:
            _break_timer.stop()
            _break_timer.deleteLater()
        except Exception:
            pass
        _break_timer = None


def enter_break() -> None:
    global _break_mode, _break_started, _break_from_review, _break_timer, _countdown_from
    if not conf()["on"] and active_urls():
        save(on=True, paused=False)
    _break_from_review = mw.state == "review"
    _break_mode = True
    _break_started = _countdown_from = time.monotonic()
    _stop_break_timer()
    try:
        from aqt.qt import QTimer
        _break_timer = QTimer(mw)
        _break_timer.setInterval(1000)
        _break_timer.timeout.connect(
            lambda: getattr(mw, "web", None) and mw.web.eval(
                "window.backdrop && backdrop.updateBreak(%s)" % json.dumps(_break_info())
            )
        )
        _break_timer.start()
    except Exception:
        pass
    # The card screen stays open (no page reload, so the videos keep playing); the card and its buttons hide.
    if _break_from_review:
        _review_chrome(True)
    refresh()


def exit_break() -> None:
    global _break_mode, _break_from_review
    was_review = _break_from_review
    _break_mode = False
    _break_from_review = False
    _stop_break_timer()
    if was_review and mw.state == "review":
        _review_chrome(False)
    refresh()


def _norm_tabs(v) -> list:
    """Where the two edge tabs sit: [video %, globe %, 1 if joined, 1 if the video one is on the left, 1 if the globe is],
    measured down the window."""
    if (isinstance(v, list) and len(v) in (3, 5)  # 3: before they could go to the left
            and all(isinstance(n, (int, float)) and not isinstance(n, bool) and math.isfinite(n) for n in v)):
        return [round(max(0.0, min(100.0, float(v[0]))), 2), round(max(0.0, min(100.0, float(v[1]))), 2), 1 if v[2] else 0,
                *((1 if n else 0) for n in (v[3:] or (0, 0)))]
    return list(DEFAULTS["tabs"])


def state(plate: bool) -> dict:
    c = conf()
    urls = active_urls(c)
    s = {k: c[k] for k in ("url", "strength", "plate_opacity", "true_transparency", "auto_scale", "fill_screen",
                           "side_by_side", "side_width", "volume", "paused", "picture", "panel", "quality", "title", "recent")}
    s["card_scale"] = _norm_card_scale(c.get("card_scale", CARD_SCALE_DEFAULT))
    s["tabs"] = _norm_tabs(c.get("tabs"))
    s["side_position"] = _norm_side_pos(c.get("side_position"))
    s["peek_key"] = _norm_peek_key(c.get("peek_key", "P"))
    s["favorites"] = _sanitize_favorites(c.get("favorites"))
    s["urls"] = urls
    s["muted"] = [u for u in (c.get("muted") or []) if isinstance(u, str) and u in urls]
    s["held"] = [u for u in (c.get("held") or []) if isinstance(u, str) and u in urls]  # videos paused on their own
    vols = c.get("volumes") if isinstance(c.get("volumes"), dict) else {}
    s["volumes"] = {u: v for u, v in vols.items() if u in urls and isinstance(v, int) and 0 <= v <= 100}  # each stream's own level
    spds = c.get("speeds") if isinstance(c.get("speeds"), dict) else {}
    s["speeds"] = {u: _norm_speed(v) for u, v in spds.items() if u in urls and isinstance(v, (int, float)) and not isinstance(v, bool)}
    s["break_info"] = _break_info()
    s["fps"] = _fps_choice(c)
    s["live_status"] = {u: st for u in _saved_links(c) if (st := live.cached_status(u))}
    s["peek"] = bool(getattr(globals().get("_peek_filter"), "_peeking", False))
    s["auto_note"] = live.effective_note(
        c["quality"], max(1, len(urls)), multi_fps=_fps_choice(c),
        fps_list=live.active_fps(urls) if c["on"] else None,
    )
    behind_url = _behind_want(c)
    s.update(on=bool(c["on"] and urls and not behind_url), plate=plate, lite=software_rendering(), streams=[])
    s["player"] = _player_state(c)
    s["pane"] = _pane_state(c)
    if behind_url:
        s["picture"] = True  # "Hide picture (keep sound)" belongs to Backdrop's own video
    s["glass_bg"] = _glass_bg(c)
    s["resize_cards"] = bool(c.get("resize_cards"))
    s["end_mode"] = _end_mode(c)
    s["queue_n"] = len(_queue(c))
    s["queue_view"] = _queue_view(c, urls[0]) if s["on"] else {"items": [], "is_spotify_app": False}
    s["up_next"] = _up_next_info(c, urls[0]) if s["on"] else None
    s["repeat"] = _repeat_mode(c, urls[0]) if s["on"] else "off"
    s["repeat_list"] = bool(s["on"] and _is_list(urls[0]))
    s["spotify_connected"] = bool(c.get("spotify_connected")) and spotify.app_installed()
    s["show_spotify_button"] = bool(c.get("show_spotify_button", True))
    s["show_mini_bar"] = bool(c.get("show_mini_bar", True))
    s["mini_position"] = c.get("mini_position") if c.get("mini_position") in MINI_CORNERS else "right"
    s["mini_tucked"] = c.get("mini_tucked") is True
    s["top_inset"] = _top_inset()
    s["spotify_app_available"] = spotify.app_installed()
    if s["on"]:
        streams = [
            _stream_spec(
                u,
                int(_positions.get(u, position if i == 0 else 0)),
                c["paused"] or u in s["held"],
                _recent_title(c, u),
            )
            for i, u in enumerate(urls)
        ]
        s["streams"] = streams
        s.update(kind=streams[0]["kind"], src=streams[0]["src"], start=streams[0].get("start", 0))
        if streams[0].get("live"):
            s["live"] = True
    _sync_spotify_poller(bool(s["on"] and any(spotify.is_spotify_app(u) for u in urls)))
    return s


def start_js(s: dict) -> str:
    # "</" escaped so a link can't close the <script> tag it is written into.
    return "window.backdrop && backdrop.start(%s)" % json.dumps(s).replace("</", "<\\/")


def allow_autoplay() -> None:
    # The reviewer turns autoplay off per card for decks without audio autoplay, which would stop the video starting.
    # shortcut: this also lets <audio autoplay> in card HTML play on such decks; rare, revisit if reported
    if conf()["on"] and hasattr(mw.web, "setPlaybackRequiresGesture"):  # missing before Anki 2.1.50
        mw.web.setPlaybackRequiresGesture(False)


def _web_version(name: str) -> int:
    """The page file's last change: in its address, so an updated add-on never runs on a copy the page engine kept."""
    try:
        return int(os.path.getmtime(os.path.join(ADDON_DIR, "web", name)))
    except OSError:
        return 0


def on_set_content(web_content, context) -> None:
    if context is not None and getattr(context, "web", None) is getattr(mw, "web", None):
        # Every main-screen change: after all add-ons' hooks (themes repaint the page), clear or solid as needed.
        mw.progress.single_shot(0, _sync_player, False)
    if not isinstance(context, (Reviewer, Overview)):
        return
    web_content.css.append(f"/_addons/{PKG}/web/backdrop.css?v={_web_version('backdrop.css')}")
    web_content.js.append(f"/_addons/{PKG}/web/backdrop.js?v={_web_version('backdrop.js')}")
    s = state(isinstance(context, Reviewer))
    web_content.body += f"<script>{start_js(s)}</script>"
    allow_autoplay()
    try_live(s)


def on_js_message(handled, message, context):
    global position
    if message.startswith("backdrop:error:"):
        # Format: backdrop:error:<code> or backdrop:error:<code>:<slotUrl>
        parts = message.split(":", 3)
        code = parts[2]
        slot_url = parts[3] if len(parts) > 3 and parts[3] else conf()["url"]
        if slot_url in active_urls():
            check_offline(slot_url)
        if code in ("101", "150", "152", "153"):
            # The owner turned off playing outside YouTube; the converter (as for Twitch) reads it from YouTube itself.
            # Once per 10 minutes, so a link the converter can't play doesn't retry on every card.
            if slot_url in active_urls() and time.time() - _blocked.get(slot_url, 0) > 600:
                _blocked[slot_url] = time.time()
                _not_live.discard(slot_url)
                go_live(slot_url)
            elif not live.ready(slot_url) and slot_url not in _looking:
                if player_available():
                    _offer_behind(slot_url, f"This video only plays on {_site(slot_url)}.")
                elif not os.path.exists(live.helper_path(ADDON_DIR)):
                    tooltip(f"This video only plays on {_site(slot_url)}. " + NEED_HELPER, period=7000)
                else:
                    _offer_behind(slot_url, blocked_msg(slot_url))
        elif code == "live":
            if slot_url:
                go_live(slot_url)
        elif code in ("ytdirect", "video") and live.direct(slot_url):
            # A website's direct file failed or expired: look it up again; twice in 2 minutes, convert it instead.
            if slot_url in active_urls():
                again = time.time() - _yt_retried.get(slot_url, 0) < 120
                _yt_retried[slot_url] = time.time()
                live.direct_forget(slot_url, give_up=again)
                _not_live.discard(slot_url)
                refresh()
                go_live(slot_url, quiet=True)
        elif code == "ytdirect":
            # A directly played YouTube video stopped or failed: its file links expire after ~6 hours, so look them
            # up again (once per 2 minutes); if that keeps failing, YouTube's own player tries.
            if time.time() - _list_switched.get(slot_url, 0) < 10:
                pass  # the video it was playing was just switched away on purpose: not a failure
            elif slot_url in active_urls():
                live.yt_forget(slot_url)
                if time.time() - _yt_retried.get(slot_url, 0) < 120:
                    _yt_embed.add(slot_url)
                _yt_retried[slot_url] = time.time()
                refresh()
        elif code == "ytrenew":
            # YouTube refuses the rest of a file (a cut or expired link): new links while the page plays what it has.
            if slot_url in active_urls():
                renew_yt(slot_url)
        elif code == "ytsplit":
            if slot_url in active_urls() and slot_url not in _yt_split:
                _yt_split.add(slot_url)
                refresh()
        elif code == "ytstall":
            # YouTube's own player stopped (it does after ~1 minute inside Anki): play the video directly instead.
            if slot_url in active_urls():
                if os.path.exists(live.helper_path(ADDON_DIR)):
                    if slot_url in _yt_embed and time.time() - _yt_retried.get(slot_url, 0) > 20:
                        _yt_embed.discard(slot_url)  # direct files failed before: try them again
                        _yt_retried[slot_url] = time.time()
                        refresh()
                elif not conf().get("suppress_ytdlp_prompt") and slot_url not in _declined_urls:
                    _ask_later(slot_url, quiet=False)
                else:
                    tooltip("YouTube stops videos after about a minute inside Anki. " + NEED_HELPER, period=7000)
        elif code == "stream":
            # The stream ended or its address expired (YouTube's last about 6 hours): look it up once more.
            if slot_url:
                live.forget(slot_url)
                # Once per 2 minutes, so a long session survives expiries and Twitch ad breaks, but an ended stream doesn't loop.
                if time.time() - _retried.get(slot_url, 0) > 120:
                    _retried[slot_url] = time.time()
                    go_live(slot_url)
                else:
                    tooltip(f"This video stopped loading. It may have ended, or {_site(slot_url)} may be blocking it. "
                            "Try again later, or another link.", period=7000)
        elif code == "spotify":
            if slot_url in active_urls():
                spotify.web_forget(slot_url, keep_list=True)
                if time.time() - _sp_retried.get(slot_url, 0) > 120:
                    _sp_retried[slot_url] = time.time()
                    refresh()
                    go_spotify(slot_url, prompt_if_missing=False)
                else:
                    tooltip("Couldn't stream this Spotify track right now. Try skipping to the next track.", period=6000)
        elif code == "video":
            # Anki's browser lacks H.264, which most .mp4 files use; fall back once through mpv -> WebM before giving up.
            if slot_url and not live.ready(slot_url) and slot_url not in _not_live:
                _direct_urls.add(slot_url)
                go_live(slot_url, quiet=True, direct=True)
            else:
                tooltip("Anki can't play this video file's format. Try a YouTube link or a .webm file.", period=6000)
        else:
            tooltip("This video couldn't be played. It may be private, removed, or the link may be wrong.", period=6000)
        return True, None
    if message.startswith("backdrop:set:"):
        try:
            apply(json.loads(message.split(":", 2)[2]))
        except (ValueError, TypeError, AttributeError):
            pass
        return True, None
    if message.startswith("backdrop:title:"):
        raw_t = message.split(":", 2)[2]
        try:
            payload = json.loads(raw_t)
            if isinstance(payload, dict) and "title" in payload:
                set_title(str(payload["title"])[:300], payload.get("url"))
                return True, None
        except ValueError:
            pass
        set_title(raw_t[:300])
        return True, None
    if message.startswith("backdrop:fps:"):
        try:
            payload = json.loads(message.split(":", 2)[2])
            if isinstance(payload, dict) and isinstance(payload.get("url"), str):
                fps_val = payload.get("fps")
                if isinstance(fps_val, (int, float)) and not isinstance(fps_val, bool) and math.isfinite(fps_val) and 0 < fps_val <= 240:
                    live.set_fps(payload["url"], fps_val)
        except (ValueError, TypeError):
            pass
        return True, None
    if message.startswith("backdrop:focus:"):
        global _web_focus
        _web_focus = message.split(":", 2)[2] if message.split(":", 2)[2] in ("typing", "frame") else ""
        return True, None
    if message.startswith("backdrop:player:"):
        try:
            msg = json.loads(message[len("backdrop:player:"):])
        except ValueError:
            msg = None
        if isinstance(msg, dict) and isinstance(context, (Reviewer, Overview)):
            _player_cmd(msg)
        return True, None
    if message.startswith("backdrop:peek_locked:"):
        global _peek_locked
        _peek_locked = message.endswith(":1")
        return True, None
    if message.startswith("backdrop:livecheck:"):
        try:
            urls = json.loads(message.split(":", 2)[2])
        except ValueError:
            urls = []
        if isinstance(urls, list):
            check_live([u for u in urls if isinstance(u, str)][:120])
        return True, None
    if message.startswith(("backdrop:ended:", "backdrop:skip:")):
        advance(message.split(":", 2)[2], natural=message.startswith("backdrop:ended:"))
        return True, None
    if message.startswith("backdrop:prev:"):
        go_prev(message.split(":", 2)[2])
        return True, None
    if message.startswith("backdrop:repeat:"):
        set_repeat(message.split(":", 2)[2])
        return True, None
    if message == "backdrop:reset":
        reset_all()
        return True, None
    if message == "backdrop:clip":
        mw.web.eval("window.backdrop && backdrop.offer(%s)" % json.dumps(clipboard_link()))
        return True, None
    if message == "backdrop:browse":
        open_browse()
        return True, None
    if message == "backdrop:yt_signin":
        youtube_sign_in()
        return True, None
    if message == "backdrop:spotify_btn":
        handle_spotify_button()
        return True, None
    if message == "backdrop:spotify_disconnect":
        disconnect_spotify()
        return True, None
    if message == "backdrop:spotify_queue_auth":
        open_spotify_queue_setup()
        return True, None
    if message == "backdrop:spotify_queue_disconnect":
        disconnect_spotify_queue()
        return True, None
    if message == "backdrop:spotify_queue_refresh":
        _fetch_spotify_api_queue(force=True)
        return True, None
    if message.startswith("backdrop:spotify_cmd:"):
        try:
            payload = json.loads(message.split(":", 2)[2])
            if isinstance(payload, dict) and isinstance(payload.get("cmd"), str):
                _handle_spotify_cmd(payload["cmd"], payload.get("val"))
        except (ValueError, TypeError):
            pass
        return True, None
    if message.startswith("backdrop:browse_url:"):
        target = message.split(":", 2)[2].strip()
        if target and "://" not in target and not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", target) and "." in target:
            target = "https://" + target
        if target.lower().startswith(("http://", "https://")) and len(target) <= 2000:
            open_browse(target)
        return True, None
    if message == "backdrop:break:1":
        enter_break()
        return True, None
    if message == "backdrop:break:0":
        exit_break()
        return True, None
    if message.startswith("backdrop:album:"):
        try:
            payload = json.loads(message.split(":", 2)[2])
            step = int(payload.get("step", 0)) if isinstance(payload, dict) else 0
            url = payload.get("url") if isinstance(payload, dict) else None
        except (ValueError, TypeError, AttributeError):
            return True, None
        if isinstance(url, str) and step in (-1, 1):
            switch_album(url, step)
        return True, None
    if message.startswith("backdrop:slot_time:"):
        try:
            payload = json.loads(message.split(":", 2)[2])
            if isinstance(payload, dict) and isinstance(payload.get("url"), str):
                u = payload["url"].strip()
                val = float(payload.get("time", 0))
                if u and math.isfinite(val):
                    _positions[u] = max(0.0, val)
                    if u == conf().get("url"):
                        position = _positions[u]
                        if abs(position - _saved_position) >= 30:
                            save_position()
        except (ValueError, TypeError):
            pass
        return True, None
    if not message.startswith("backdrop:time:"):
        return handled
    try:
        val = float(message.split(":", 2)[2])
        if math.isfinite(val):
            position = max(0.0, val)
            cur_u = conf().get("url")
            if cur_u:
                _positions[cur_u] = position
            if abs(position - _saved_position) >= 30:
                save_position()
    except ValueError:
        pass
    return True, None


def _helper_reason(url: str) -> str:
    if spotify.is_spotify(url):
        return "To play Spotify links inside Anki, Backdrop needs a helper to stream the song audio."
    if source(url, 0)["kind"] == "youtube" and url not in _blocked:
        return ("YouTube stops videos after about a minute inside Anki. Backdrop needs a helper to play them "
                "from start to finish (it plays them directly, with no extra load on your computer).")
    if url in _blocked:
        return f"This video only plays on {_site(url)} itself, so Backdrop needs a helper to show it in Anki."
    if live.is_bilibili(url):
        return f"To play videos from {_site(url)} in Anki, Backdrop needs a helper."
    if STREAM_SITES.search(urlparse(source(url, 0)["src"]).hostname or "") or LIVE_MEDIA.search(url):
        return f"To play live streams from {_site(url)}, Backdrop needs a helper."
    return "To play just the video or live stream from this page (instead of the whole website), Backdrop needs a helper."


def _ask_download_helper(why: str, msg: str = "") -> tuple:
    """Prompt to download yt-dlp (or what `msg` says) with a 'Don't show again' checkbox. Returns (accepted, dont_show_again)."""
    msg = msg or (
        f"{why}\n\nThe helper is yt-dlp: free, widely used, 3 MB, downloaded once from github.com/yt-dlp, and it "
        "keeps itself up to date. It also plays Twitch, Kick, YouTube Live and most video sites.\n\n"
        "Download it and play?"
    )
    try:
        from aqt.qt import QCheckBox, QMessageBox
        box = QMessageBox(mw)
        box.setWindowTitle("Backdrop Video")
        box.setText(msg)
        cb = QCheckBox("Don't show this again")
        box.setCheckBox(cb)
        dl_btn = box.addButton("Download and Play", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Not Now", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(dl_btn)
        box.exec()
        return box.clickedButton() is dl_btn, cb.isChecked()
    except Exception:
        return bool(askUser(msg, title="Backdrop Video")), False


_asking = set()  # the link the download question is showing (or about to show) for


def _later(fn) -> None:
    from aqt.qt import QTimer
    QTimer.singleShot(400, fn)


def _plays_direct(url: str) -> bool:
    """A YouTube video the helper alone can play, also one its owner lets nobody embed: only YouTube's player obeys
    that. (Not once the direct files failed too: then the converter tries.)"""
    return source(url, 0)["kind"] == "youtube" and url not in _yt_embed and url not in _yt_live


def _ask_later(url: str, quiet: bool) -> None:
    """Ask about the helper once Anki has drawn the screen (this can come up while a page is being built, which a
    question would freeze half-drawn), and one question at a time."""
    if _asking:
        return
    _asking.add(url)

    def ask():
        _asking.discard(url)
        if url not in active_urls() or live.ready(url) or url in _looking:
            return
        if os.path.exists(live.helper_path(ADDON_DIR)):
            if _plays_direct(url) or spotify.is_spotify(url):
                return refresh()  # downloaded meanwhile: plays directly
            return go_live(url, quiet)  # downloaded meanwhile (from the settings window)
        accepted, dont_show = _ask_download_helper(_helper_reason(url))
        if dont_show:
            save(suppress_ytdlp_prompt=True)
        if not accepted:
            _declined_urls.add(url)
            if not quiet:
                tooltip("No problem. " + NEED_HELPER, period=7000)
            return
        if _plays_direct(url) or spotify.is_spotify(url):
            tooltip("Downloading the helper (3 MB), then starting…", period=6000)

            def got(fut):
                try:
                    fut.result()
                except Exception:
                    tooltip("Couldn't download the helper. Check your internet connection, then play the link again.",
                            period=7000)
                    return
                refresh()  # plays it directly now
            run_bg(lambda: live.download_helper(ADDON_DIR, if_missing=True), got)
            return
        go_live(url, quiet=False, asked=True)

    _later(ask)


_conv_waiting = set()  # links to start once the converter is there
_conv_loading = False
NEED_CONVERTER = "Live streams need one more free download with this version of Anki."


def _ask_converter(url: str, quiet: bool) -> None:
    """Anki 26.11+ for Mac can't convert live streams by itself: offer the Anki team's earlier converter, once."""
    _conv_waiting.add(url)
    if _conv_loading or _asking:
        return
    if conf().get("suppress_converter_prompt") or url in _declined_urls:
        if not quiet:
            _offer_behind(url, NEED_CONVERTER + " Get it in Tools → Backdrop Video… (Live stream helper).")
        return
    _asking.add(url)

    def ask():
        _asking.discard(url)
        if url not in active_urls() or live.ready(url):
            return
        accepted, dont_show = _ask_download_helper("", (
            "To play this in Anki, Backdrop needs one more free download.\n\nAnki 26.11 for Mac can no longer convert live "
            "streams by itself. The Anki team's own earlier audio/video tool can: 26–30 MB, downloaded once from pypi.org "
            "(anki-audio 0.2.3). Videos that already play don't need it.\n\nDownload it and play?"))
        if dont_show:
            save(suppress_converter_prompt=True)
        if accepted:
            get_converter()
            return
        _declined_urls.update(_conv_waiting)
        _conv_waiting.clear()
        _offer_behind(url, "No problem. " + NEED_CONVERTER)

    _later(ask)


def get_converter() -> None:
    """Download the converter, then start the links that were waiting for it."""
    global _conv_loading
    if _conv_loading:
        return
    _conv_loading = True
    tooltip("Downloading the converter (26–30 MB). Your video starts when it's done…", period=8000)

    def got(fut):
        global _conv_loading
        _conv_loading = False
        waiting = list(_conv_waiting)
        _conv_waiting.clear()
        try:
            fut.result()
        except Exception as e:
            print(f"Backdrop: converter download failed: {e!r}")
            tooltip("Couldn't get the converter. Check your internet connection, then play the link again.", period=7000)
            return
        save(suppress_converter_prompt=False)
        for u in waiting:
            _not_live.discard(u)
            if u in active_urls():
                go_live(u, quiet=True)

    run_bg(live.download_converter, got)


def go_live(url: str, quiet: bool = False, direct: bool = False, asked: bool = False) -> None:
    """Live streams and HLS/H.264 URLs convert via mpv (plus yt-dlp when extracting from a webpage). A website's
    normal video is first looked for as a file Anki plays itself (live.direct_find), which costs almost nothing."""
    if url in _looking or live.ready(url) or live.direct(url):
        return
    parsed_src = source(url, 0)["src"]
    with _det_lock:
        det = dict(_detected_media.get(_norm_url(url)) or {})
    det_fresh = det if det and time.monotonic() - det.get("at", 0) < 1800 else None
    use_direct = (direct or (url in _direct_urls) or bool(LIVE_MEDIA.search(urlparse(parsed_src).path))
                  or bool(det_fresh and not STREAM_SITES.search(urlparse(parsed_src).hostname or "")
                          and not os.path.exists(live.helper_path(ADDON_DIR))))
    if not use_direct:
        if sys.version_info < (3, 10):  # yt-dlp needs Anki 23.10+; say so before offering a download that can't work
            if not quiet:
                tooltip("Live streams need Anki 23.10 or newer.", period=6000)
            return
        if not os.path.exists(live.helper_path(ADDON_DIR)):
            if conf().get("suppress_ytdlp_prompt") or url in _declined_urls:
                if not quiet:  # never a silent blank: say what it needs
                    tooltip(("This video only plays on %s. " % _site(url) if url in _blocked else "This stream needs a helper. ")
                            + NEED_HELPER, period=7000)
                return
            if not asked:
                _ask_later(url, quiet)
                return
            quiet = False  # they asked for it: say what happens next, and if it fails
    _looking.add(url)
    raw_quality = conf()["quality"]
    multi_fps = _fps_choice(conf())
    stream_count = max(1, len(active_urls()))
    multi = stream_count >= 2
    quality = "360" if (raw_quality == "auto" and multi) else raw_quality
    cap_fps = True  # converted streams: 30 fps unless a frame rate is picked (see live.adaptive_fps)
    if not quiet:
        if not use_direct and not os.path.exists(live.helper_path(ADDON_DIR)):
            tooltip("Downloading the helper (3 MB), then starting…", period=6000)
        elif url in _blocked:
            tooltip(f"This video only plays on {_site(url)}, so Backdrop is loading it another way…", period=5000)
        else:
            tooltip("Loading the video…" if live.is_bilibili(url) else "Starting the stream…")

    def task():
        if use_direct:
            # Keyed by the link as saved (so ready()/state() find it); mpv gets the full https:// address.
            v_src = det_fresh["url"] if (det_fresh and not LIVE_MEDIA.search(urlparse(parsed_src).path) and not direct and url not in _direct_urls) else parsed_src
            hdrs = {"Referer": det_fresh["referer"]} if v_src != parsed_src and det_fresh else None
            return live.register_direct(
                url, quality, stream_count=stream_count, cap_fps=cap_fps, multi_fps=multi_fps, video=v_src, headers=hdrs
            )
        try:
            live.download_helper(ADDON_DIR, if_missing=True)
        except Exception:
            raise RuntimeError("no-download")
        if source(url, 0)["kind"] != "youtube" and not H264_ONLY.search(urlparse(parsed_src).hostname or ""):
            # YouTube has its own direct path (go_yt); sites with only H.264 (live streams too) skip a lookup.
            try:
                return live.direct_find(ADDON_DIR, url, raw_quality, stream_count=stream_count)
            except Exception:  # noqa: BLE001  no AV1/VP9 file, a live stream, an album: convert it as before
                pass
        try:
            return live.find(ADDON_DIR, url, quality, stream_count=stream_count, cap_fps=cap_fps, multi_fps=multi_fps)
        except Exception as e:
            # Universal fallback: if yt-dlp doesn't know this webpage, use a stream sniffed by Browse or HTML scraping.
            if (not live.is_youtube(url) and str(e) not in ("old-python", "no-mpv", "no-encoder")
                    and live.classify(e) != "offline"):
                if det_fresh:
                    live.register_direct(
                        url, quality, stream_count=stream_count, cap_fps=cap_fps, multi_fps=multi_fps,
                        video=det_fresh["url"], headers={"Referer": det_fresh["referer"]},
                    )
                    return ""
                sniffed_url, sniffed_title = live.sniff_page_video(url)
                if sniffed_url:
                    live.register_direct(
                        url, quality, stream_count=stream_count, cap_fps=cap_fps, multi_fps=multi_fps,
                        video=sniffed_url, headers={"Referer": url},
                    )
                    return sniffed_title
            # Sites change often and yt-dlp keeps up, so a day-old helper is updated once and retried.
            # Never reload yt-dlp mid-session just because a stream/channel is offline.
            if (str(e) in ("old-python", "no-mpv", "no-encoder")
                    or live.classify(e) == "offline"
                    or time.time() - os.path.getmtime(live.helper_path(ADDON_DIR)) < 86400):
                raise
            try:
                live.download_helper(ADDON_DIR)
            except Exception:
                raise RuntimeError("no-download")
            return live.find(ADDON_DIR, url, quality, stream_count=stream_count, cap_fps=cap_fps, multi_fps=multi_fps)

    def done(fut):
        _looking.discard(url)
        global _pl_offer
        try:
            title = fut.result()
        except Exception as e:
            if live.ready(url) or live.direct(url):
                return  # it already plays another way: nothing to report
            _not_live.add(url)  # not looked up again until the link is played again (no repeat tooltips)
            check_offline(url)
            if str(e) == "no-encoder" and url in active_urls() and live.needs_converter():
                _ask_converter(url, quiet)
                return
            if direct:
                tooltip("This video file couldn't be played. Try the page it's on, or a YouTube link.", period=6000)
                return
            if str(e) == "no-download":  # always a download the user asked for (or an update): say why nothing plays
                tooltip("Couldn't download the helper. Check your internet connection, then play the link again.", period=7000)
                return
            if quiet:
                if url in convert_links():  # it plays on YouTube again, or not at all: let YouTube's player try
                    remember_convert(url, False)
                    _not_live.discard(url)
                    refresh()
                elif _frame_checked.get(url):  # the site refuses to be shown in Anki and no video was found: say so
                    _offer_behind(url, blocked_msg(url))
                return
            if str(e) == "no-encoder":
                tooltip("This computer's mpv can't convert live streams for Anki.", period=6000)
            elif str(e) == "no-mpv":
                tooltip("Live streams need mpv. Install it from mpv.io, then try again.", period=6000)
            elif url in _blocked:
                _offer_behind(url, blocked_msg(url))
            elif live.classify(e) != "offline" and _web_link(url) and not LIVE_MEDIA.search(urlparse(url).path):
                # A web page Anki can't play (region lock, sign-in, a site yt-dlp doesn't read): the browser may.
                _offer_behind(url, "This link doesn't play inside Anki.")
            else:
                tooltip("Couldn't start this stream. It may be offline or ended, or the link may be wrong.", period=6000)
            return
        if _pl_offer == url:
            _pl_offer = None  # it plays in Anki after all
        if url in _blocked and source(url, 0)["kind"] == "youtube" and url not in convert_links():
            remember_convert(url, True)
        c = conf()
        if c["on"] and url in active_urls(c):
            if title:
                set_title(title, url)
            refresh()
            if live.is_bilibili(url) and live.bilibili_bvid(url) and _end_mode(c) in UP_NEXT_MODES:
                _prefetch_up_next(url)

    run_bg(task, done)


def check_offline(url: str, gone: bool = False) -> None:
    """Something about this link failed. If that is because the internet is gone (gone: already known), wait for it and
    load again by itself; otherwise a short drop would leave the backdrop blank until Reload is clicked."""
    global _offline
    if _offline or not url or not re.match(r"https?://", url):
        return
    _offline = True

    def look(link, wait, gone):
        def done(fut):
            global _offline
            try:
                there = fut.result()
            except Exception:
                there = True
            c = conf()
            urls = active_urls(c) if c["on"] else []
            if not urls:
                _offline = False
            elif not there:
                if wait == 3:  # said once
                    tooltip("No internet. The video comes back by itself when you're online again.", period=5000)
                nxt = link if link in urls else urls[0]
                from aqt.qt import QTimer
                QTimer.singleShot(wait * 1000, lambda: look(nxt, min(wait + 2, 20), True))
            else:
                _offline = False
                if gone:  # what failed meanwhile says nothing about the links
                    for u in urls:
                        for d in (_retried, _yt_retried, _sp_retried, _blocked):
                            d.pop(u, None)
                        for st in (_not_live, _yt_embed, _yt_split, _sp_failed):
                            st.discard(u)
                    refresh(ask_live=True)

        run_bg(lambda: live.reachable(link), done)

    look(url, 3, gone)


def renew_yt(url: str) -> None:
    if url in _yt_looking:
        return
    _yt_looking.add(url)

    def done(fut):
        _yt_looking.discard(url)
        try:
            same = fut.result()
        except Exception:
            same = True  # offline or refused: the page asks again, and its watchdog reloads a video that stands still
        if not same:
            live.yt_forget(url)  # YouTube changed the file: load the video again, where it was
        if url in active_urls() and not live.yt_direct(url):  # (or its list moved on while this ran)
            refresh()

    run_bg(lambda: live.yt_renew(ADDON_DIR, url), done)


def go_yt(url: str, again: bool = False) -> None:
    """Find a YouTube link's direct VP9 + Opus files in the background, then play them (see live.yt_resolve).
    again: it already plays, but should in another quality."""
    if url in _yt_looking or (live.yt_direct(url) and not again) or not _yt_direct_ok(url):
        return
    _yt_looking.add(url)
    c = conf()
    pl_id, _ = live._yt_playlist_info(url)
    shuffle = bool(pl_id and (c.get("shuffle") or {}).get(pl_id))
    start_pos = (c.get("album_pos") or {}).get(url)
    quality, count = c["quality"], max(1, len(active_urls(c)))

    def done(fut):
        _yt_looking.discard(url)
        try:
            title = fut.result()
        except Exception as e:
            if again and live.yt_direct(url):
                return  # keep playing what works
            if str(e) == "offline":
                return check_offline(url, gone=True)
            lst = live.yt_list(url)
            if str(e) == "live":
                _yt_live.add(url)  # YouTube Live: only H.264, so the converter plays it
            elif lst and lst["count"] > 1 and _list_bad.get(url, 0) < 2:
                # One video of a playlist can't be loaded (private, removed, members-only): skip it, as an album
                # does, rather than handing the whole list to YouTube's player (it ignores position and shuffle).
                _list_bad[url] = _list_bad.get(url, 0) + 1
                live.yt_list_step(url, 1)
            else:
                _yt_embed.add(url)  # members-only, age-locked, no VP9: YouTube's own player tries
            refresh()
            return
        _list_bad.pop(url, None)
        c = conf()
        if c["quality"] != quality and c["on"] and url in active_urls(c):
            go_yt(url, again=True)  # picked yet another quality while this one was looked up
        if c["on"] and url in active_urls(c):
            if title and not live.yt_list(url):
                set_title(title, url)
            _persist_yt_recent()
            refresh()
            if _end_mode(c) in UP_NEXT_MODES:
                _prefetch_up_next(url)

    def look_up():
        try:
            return live.yt_resolve(ADDON_DIR, url, quality, count, shuffle=shuffle, start_pos=start_pos)
        except Exception as e:
            if str(e) != "live" and not live.reachable(url):
                raise RuntimeError("offline")
            raise

    run_bg(look_up, done)


def go_spotify(url: str, prompt_if_missing: bool = False) -> None:
    """Resolve a Spotify web link's metadata, album cover/colors, and audio stream in the background."""
    if url in _sp_looking or url in _sp_failed or spotify.web_state(url):
        return
    if not os.path.exists(live.helper_path(ADDON_DIR)):
        if not conf().get("suppress_ytdlp_prompt") and url not in _declined_urls:
            _ask_later(url, quiet=not prompt_if_missing)
        elif prompt_if_missing:
            tooltip("To play Spotify links in Anki, " + NEED_HELPER, period=7000)
        return
    _sp_looking.add(url)
    c = conf()
    kind, item_id = spotify.parse_spotify_url(url)
    pl_key = f"{kind}:{item_id}" if kind and item_id else ""
    shuffle = bool(pl_key and (c.get("shuffle") or {}).get(pl_key))
    start_pos = (c.get("album_pos") or {}).get(url)

    def done(fut):
        _sp_looking.discard(url)
        try:
            cur = fut.result()
        except Exception as e:
            _sp_failed.add(url)
            check_offline(url)
            if str(e) == "empty-spotify":
                tooltip("Couldn't read tracks from this Spotify link. For private playlists or Liked Songs, open them in Browse while signed in.", period=7000)
            else:
                tooltip("Couldn't play audio for this Spotify link right now.", period=5000)
            return
        c2 = conf()
        if c2["on"] and url in active_urls(c2):
            lst = spotify.web_list(url)
            if cur.get("title") and not (lst and lst["count"] > 1):
                set_title(cur["title"], url)
            refresh()

    run_bg(
        lambda: spotify.web_resolve(ADDON_DIR, url, shuffle=shuffle, start_pos=start_pos), done)


def _push_spotify_state(st: dict) -> None:
    if mw.state not in ("review", "overview") or not getattr(mw, "web", None):
        return
    c = conf()
    if not c.get("on") or not any(spotify.is_spotify_app(u) for u in active_urls(c)):
        return
    t = st.get("title") or ""
    a = st.get("artist") or ""
    track_title = f"{t} — {a}" if (t and a) else (t or ("Spotify — Open Spotify to play" if not st.get("running") else "Spotify"))
    qv = _queue_view(c, spotify.APP_URL)
    up = _up_next_info(c, spotify.APP_URL) or {}
    payload = {
        "url": spotify.APP_URL,
        "cover": st.get("cover") or "",
        "bg": st.get("bg") or "",
        "bg_tint": st.get("bg_tint") or "",
        "title": track_title,
        "duration": float(st.get("duration") or 0),
        "time": float(st.get("position") or 0),
        "playing": bool(st.get("playing")),
        "running": bool(st.get("running")),
        "shuffling": bool(st.get("shuffling")),
        "queue_view": qv,
        "up_next_title": up.get("title") or "",
    }
    mw.web.eval("window.backdrop && backdrop.spotifyState(%s)" % json.dumps(payload).replace("</", "<\\/"))


def _fetch_spotify_api_queue(force: bool = False) -> None:
    global _spotify_queue_inflight, _spotify_queue_last_at, _spotify_last_queue_sig
    if _spotify_queue_inflight or not spotify.api_is_connected(ADDON_DIR):
        return
    c = conf()
    if not c.get("on") or not any(spotify.is_spotify_app(u) for u in active_urls(c)):
        return
    now = time.monotonic()
    if not force and _spotify_queue_last_at > 0 and (now - _spotify_queue_last_at) < 4.0:
        return
    _spotify_queue_inflight = True
    _spotify_queue_last_at = now

    def done(fut):
        global _spotify_queue_inflight, _spotify_last_queue_sig
        _spotify_queue_inflight = False
        try:
            res = fut.result()
        except Exception:
            return
        if not isinstance(res, dict):
            return
        sig = (tuple((it.get("uri"), it.get("title")) for it in (res.get("items") or [])), res.get("error") or "")
        if force or sig != _spotify_last_queue_sig:
            _spotify_last_queue_sig = sig
            _push_spotify_state(spotify.app_cached_state())

    run_bg(lambda f=force: spotify.api_fetch_queue(ADDON_DIR, force=f), done)


def _fetch_spotify_app_visual(track_id: str) -> None:
    if not track_id or track_id in _spotify_visual_inflight:
        return
    _spotify_visual_inflight.add(track_id)

    def done(fut):
        _spotify_visual_inflight.discard(track_id)
        try:
            vis = fut.result()
        except Exception:
            return
        if not vis:
            return
        st = spotify.app_cached_state()
        if st.get("track_id") == track_id:
            if vis.get("bg"):
                st["bg"] = vis["bg"]
            if vis.get("bg_tint"):
                st["bg_tint"] = vis["bg_tint"]
            if not st.get("cover") and vis.get("cover"):
                st["cover"] = vis["cover"]
            _push_spotify_state(st)

    run_bg(lambda: spotify.fetch_track_visual(track_id), done)


def _poll_spotify_once() -> None:
    global _spotify_polling, _spotify_last_sig, _spotify_last_pos, _spotify_last_at
    if _spotify_polling:
        return
    if not conf().get("on") or not any(spotify.is_spotify_app(u) for u in active_urls()):
        _sync_spotify_poller(False)
        return
    _spotify_polling = True

    def done(fut):
        global _spotify_polling, _spotify_last_sig, _spotify_last_pos, _spotify_last_at
        _spotify_polling = False
        try:
            st = fut.result()
        except Exception:
            return
        if not isinstance(st, dict):
            return
        if st.get("denied"):
            _sync_spotify_poller(False)
            tooltip("Allow Anki to control Spotify in System Settings → Privacy & Security → Automation.", period=7000)
            return
        tid = st.get("track_id") or ""
        if st.get("running") and tid and not st.get("bg"):
            _fetch_spotify_app_visual(tid)
        now = time.monotonic()
        pos = float(st.get("position") or 0)
        sig = (bool(st.get("running")), st.get("state"), tid, st.get("cover") or "", st.get("bg") or "", st.get("bg_tint") or "", bool(st.get("shuffling")))
        sig_changed = sig != _spotify_last_sig
        expected = _spotify_last_pos + (now - _spotify_last_at if sig[1] == "playing" else 0.0)
        dur = float(st.get("duration") or 0)
        if (st.get("playing") and dur > 8 and pos >= dur - 2.0 and not _spotify_repeat_by_api
                and _repeat_mode(conf(), "spotify:app") == "one"):
            spotify.app_cmd("seek", 0)  # repeat one with only AppleScript: back to the start just before the end
        if sig_changed or abs(pos - expected) > 2.2:
            _spotify_last_sig = sig
            _spotify_last_pos = pos
            _spotify_last_at = now
            _push_spotify_state(st)
        if st.get("running") and spotify.api_is_connected(ADDON_DIR):
            interval = 12.0 if sig[1] == "playing" else 30.0
            if sig_changed or (now - _spotify_queue_last_at) >= interval:
                _fetch_spotify_api_queue(force=sig_changed)

    run_spotify(spotify.app_poll, done)


_spotify_repeat_by_api = False  # Spotify itself repeats the song (Web API); else the poller does it


def _sync_spotify_poller(want_on: bool) -> None:
    global _spotify_timer
    if not want_on:
        if _spotify_timer is not None:
            try:
                _spotify_timer.stop()
            except Exception:
                pass
        return
    try:
        from aqt.qt import QTimer
    except Exception:
        return
    if _spotify_timer is None:
        try:
            _spotify_timer = QTimer(mw)
            _spotify_timer.setInterval(1500)
            _spotify_timer.timeout.connect(_poll_spotify_once)
        except Exception:
            _spotify_timer = None
            return
    if not _spotify_timer.isActive():
        _spotify_timer.start()
    _poll_spotify_once()


def _restore_spotify_duck(blocking: bool = False) -> None:
    global _spotify_ducked, _spotify_pre_duck_vol
    if not _spotify_ducked or _spotify_pre_duck_vol is None:
        _spotify_ducked = False
        _spotify_pre_duck_vol = None
        return
    vol = _spotify_pre_duck_vol
    _spotify_ducked = False
    _spotify_pre_duck_vol = None
    if blocking:  # Anki is closing: wait for it, after any "turn it down" still on its way
        try:
            run_spotify(lambda: spotify.app_cmd("volume", vol)).result(timeout=6)
        except Exception:
            pass
    else:
        run_spotify(lambda v=vol: spotify.app_cmd("volume", v))


def _handle_spotify_cmd(cmd: str, val=None) -> None:
    if cmd not in ("play", "pause", "toggle", "next", "prev", "seek", "volume", "shuffle", "repeat"):
        return
    if cmd == "repeat":
        # Spotify's own repeat: off / context (the playlist) / track. The Web API knows all three (when connected);
        # the app's AppleScript only on/off, so "one" there is kept by the poller (back to 0:00 near the end).
        state = {"one": "track", "all": "context"}.get(val, "off")

        def work():
            if spotify.api_is_connected(ADDON_DIR) and spotify.api_set_repeat(ADDON_DIR, state):
                return "api"
            spotify.app_cmd("repeat", state != "off")
            return "app"

        def done_rep(fut):
            global _spotify_repeat_by_api
            try:
                _spotify_repeat_by_api = fut.result() == "api"
            except Exception:
                _spotify_repeat_by_api = False

        run_spotify(work, done_rep)
        return

    def done(_fut):
        try:
            from aqt.qt import QTimer
            QTimer.singleShot(250, _poll_spotify_once)
        except Exception:
            pass

    run_spotify(lambda: spotify.app_cmd(cmd, val), done)


def _activate_spotify_app() -> None:
    c = conf()
    cur = active_urls(c) if c["on"] else []
    if cur == [spotify.APP_URL]:
        _poll_spotify_once()
        return
    play_url(spotify.APP_URL)
    refresh()


def handle_spotify_button() -> None:
    """Connect to the native Spotify app (requiring installation first), or open Spotify when connected."""
    if not spotify.app_installed():
        if conf().get("spotify_connected"):
            save(spotify_connected=False)
            refresh()
        try:
            from aqt.qt import QMessageBox
            box = QMessageBox(mw)
            box.setWindowTitle("Spotify App Required")
            box.setText(
                "To connect Spotify to Backdrop Video, download and install the Spotify desktop app first.\n\n"
                "Once it's installed, click the Spotify button again to connect. "
                "(You can also open open.spotify.com inside Browse anytime.)"
            )
            dl_btn = box.addButton("Download Spotify", QMessageBox.ButtonRole.AcceptRole)
            web_btn = box.addButton("Use Spotify Website", QMessageBox.ButtonRole.ActionRole)
            box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(dl_btn)
            box.exec()
            clicked = box.clickedButton()
            if clicked is dl_btn:
                _open_link(spotify.DOWNLOAD_URL)
            elif clicked is web_btn:
                open_browse("https://open.spotify.com")
        except Exception:
            tooltip("Download the Spotify desktop app first to connect Spotify.", period=5000)
        return

    if not conf().get("spotify_connected"):
        try:
            from aqt.qt import QMessageBox
            box = QMessageBox(mw)
            box.setWindowTitle("Connect Spotify")
            box.setText(
                "Connect your Spotify app to show the live album cover and album colors behind your cards, "
                "with playback controls and auto-ducking in the sidebar.\n\n"
                "macOS may ask once for permission to let Anki control Spotify."
            )
            conn_btn = box.addButton("Connect Spotify App", QMessageBox.ButtonRole.AcceptRole)
            web_btn = box.addButton("Use Spotify Website", QMessageBox.ButtonRole.ActionRole)
            box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(conn_btn)
            box.exec()
            clicked = box.clickedButton()
            if clicked is web_btn:
                open_browse("https://open.spotify.com")
                return
            if clicked is not conn_btn:
                return
        except Exception:
            pass
        spotify.app_open()

        def done(fut):
            try:
                st = fut.result()
            except Exception:
                st = {}
            if isinstance(st, dict) and st.get("denied"):
                tooltip("Allow Anki to control Spotify in System Settings → Privacy & Security → Automation.", period=7000)
                return
            save(spotify_connected=True)
            _activate_spotify_app()

        run_spotify(spotify.app_connect_probe, done)
        return

    spotify.app_open()
    _activate_spotify_app()


def disconnect_spotify() -> None:
    save(spotify_connected=False)
    if spotify.APP_URL in active_urls():
        remove_url(spotify.APP_URL)
    _restore_spotify_duck()
    refresh()


def disconnect_spotify_queue() -> None:
    """Sign out of Spotify Web API live queue without disconnecting the desktop app mirror."""
    global _spotify_last_queue_sig, _spotify_queue_last_at
    spotify.api_logout(ADDON_DIR)
    _spotify_last_queue_sig = None
    _spotify_queue_last_at = 0.0
    if _dialog is not None and hasattr(_dialog, "_sync_spotify_queue_btn"):
        try:
            _dialog._sync_spotify_queue_btn()
        except Exception:
            pass
    _push_spotify_state(spotify.app_cached_state())
    refresh()


class SpotifyQueueSetupDialog(QDialog):
    """Guided 1-time PKCE setup to show the live Spotify Desktop App & phone Up Next queue."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Connect Spotify Live Queue")
        self.setMinimumWidth(470)
        self._stop_server = None
        self._timeout_timer = None
        self._poll_cb_timer = None
        self._copy_timer = None
        self._cb_lock = threading.Lock()
        self._pending_cb = None
        self._cb_handler = None
        self._auth_in_progress = False
        self._closed = False

        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        intro = QLabel(
            "Spotify blocks desktop apps from reading your queue automatically, so syncing your live "
            "Up Next queue (from your Mac or phone) takes a quick 2-minute free Spotify setup:"
        )
        intro.setWordWrap(True)
        lay.addWidget(intro)

        step1_row = QHBoxLayout()
        step1_lbl = QLabel("<b>1.</b> Create a free app on the Spotify Developer Dashboard (any name):")
        step1_lbl.setWordWrap(True)
        self.dash_btn = QPushButton("Open Spotify Dashboard ↗")
        self.dash_btn.setAutoDefault(False)
        self.dash_btn.clicked.connect(lambda: _open_link(spotify.DEVELOPER_DASHBOARD_URL))
        step1_row.addWidget(step1_lbl, 1)
        step1_row.addWidget(self.dash_btn)
        lay.addLayout(step1_row)

        step2_lbl = QLabel(
            "<b>2.</b> Under <b>Redirect URIs</b>, paste this exact address, click <b>Add</b>, "
            "tick <b>Web API</b>, and click <b>Save</b>:"
        )
        step2_lbl.setWordWrap(True)
        lay.addWidget(step2_lbl)

        uri_row = QHBoxLayout()
        self.uri_edit = QLineEdit(spotify.OAUTH_REDIRECT_URI)
        self.uri_edit.setReadOnly(True)
        self.copy_uri_btn = QPushButton("Copy Redirect URI")
        self.copy_uri_btn.setAutoDefault(False)
        self.copy_uri_btn.clicked.connect(self._copy_uri)
        uri_row.addWidget(self.uri_edit, 1)
        uri_row.addWidget(self.copy_uri_btn)
        lay.addLayout(uri_row)

        step3_lbl = QLabel("<b>3.</b> Open your app's <b>Settings</b>, copy its <b>Client ID</b>, and paste it below:")
        step3_lbl.setWordWrap(True)
        lay.addWidget(step3_lbl)

        self.cid_edit = QLineEdit((conf().get("spotify_client_id") or "").strip())
        self.cid_edit.setPlaceholderText("32-character Client ID (e.g. a1b2c3d4e5f6...)")
        self.cid_edit.setClearButtonEnabled(True)
        lay.addWidget(self.cid_edit)

        self.status_lbl = QLabel("")
        self.status_lbl.setWordWrap(True)
        lay.addWidget(self.status_lbl)

        btn_row = QHBoxLayout()
        self.signout_btn = QPushButton("Sign Out")
        self.signout_btn.setAutoDefault(False)
        self.signout_btn.clicked.connect(self._sign_out)
        btn_row.addWidget(self.signout_btn)
        btn_row.addStretch()
        self.cancel_btn = QPushButton("Close")
        self.cancel_btn.setAutoDefault(False)
        self.cancel_btn.clicked.connect(self.reject)
        self.signin_btn = QPushButton("Sign in with Spotify")
        self.signin_btn.setDefault(True)
        self.signin_btn.setStyleSheet(
            "QPushButton { background: #1DB954; color: #052e16; font-weight: 700; "
            "padding: 6px 14px; border-radius: 6px; }"
            "QPushButton:disabled { opacity: 0.55; }"
        )
        self.signin_btn.clicked.connect(self._start_auth)
        btn_row.addWidget(self.cancel_btn)
        btn_row.addWidget(self.signin_btn)
        lay.addLayout(btn_row)

        self._sync_status()

    def _sync_status(self) -> None:
        connected = spotify.api_is_connected(ADDON_DIR)
        self.signout_btn.setVisible(connected)
        if connected:
            self.status_lbl.setStyleSheet("color: #16a34a; font-weight: 600;")
            self.status_lbl.setText("✓ Spotify live queue is connected (synced with Spotify Desktop App & phone).")
            self.signin_btn.setText("Reconnect Account")
        else:
            err = spotify.api_cached_queue().get("error") or ""
            if err == "expired":
                self.status_lbl.setStyleSheet("color: #dc2626;")
                self.status_lbl.setText("Session expired — click Sign in with Spotify to reconnect.")
            else:
                self.status_lbl.setStyleSheet("color: gray; font-size: 11px;")
                self.status_lbl.setText("No Client Secret needed. Tokens stay local on your computer only.")
            self.signin_btn.setText("Sign in with Spotify")

    def _copy_uri(self) -> None:
        try:
            mw.app.clipboard().setText(spotify.OAUTH_REDIRECT_URI)
        except Exception:
            pass
        self.copy_uri_btn.setText("Copied ✓")
        try:
            from aqt.qt import QTimer
            if self._copy_timer is not None:
                self._copy_timer.stop()
            self._copy_timer = QTimer(self)
            self._copy_timer.setSingleShot(True)
            self._copy_timer.timeout.connect(lambda: self.copy_uri_btn.setText("Copy Redirect URI"))
            self._copy_timer.start(1800)
        except Exception:
            pass

    def _cleanup_auth(self) -> None:
        self._auth_in_progress = False
        if self._poll_cb_timer is not None:
            try:
                self._poll_cb_timer.stop()
            except Exception:
                pass
            self._poll_cb_timer = None
        with self._cb_lock:
            self._pending_cb = None
            self._cb_handler = None
        if self._timeout_timer is not None:
            try:
                self._timeout_timer.stop()
            except Exception:
                pass
            self._timeout_timer = None
        if self._stop_server is not None:
            try:
                self._stop_server()
            except Exception:
                pass
            self._stop_server = None

    def _consume_cb(self) -> None:
        with self._cb_lock:
            res = self._pending_cb
            handler = self._cb_handler
            if res is None:
                return
            self._pending_cb = None
            self._cb_handler = None
        if self._poll_cb_timer is not None:
            try:
                self._poll_cb_timer.stop()
            except Exception:
                pass
            self._poll_cb_timer = None
        if callable(handler):
            handler(res)

    def _sign_out(self) -> None:
        self._cleanup_auth()
        disconnect_spotify_queue()
        self._sync_status()
        tooltip("Signed out of Spotify live queue.")

    def _start_auth(self) -> None:
        cid = spotify.validate_client_id(self.cid_edit.text())
        if not cid:
            self.status_lbl.setStyleSheet("color: #dc2626;")
            self.status_lbl.setText("Paste your 32-character Client ID from your Spotify app Settings (no spaces, not Client Secret).")
            self.cid_edit.setFocus()
            return
        save(spotify_client_id=cid)
        self._cleanup_auth()
        import secrets as _secrets
        state = _secrets.token_urlsafe(24)
        verifier, challenge = spotify.api_make_pkce()
        self._auth_in_progress = True
        self.signin_btn.setEnabled(False)
        self.status_lbl.setStyleSheet("color: #2563eb;")
        self.status_lbl.setText("Waiting for approval in your browser…")

        def finish_on_ui(res: dict) -> None:
            if self._closed:
                return
            if res.get("error"):
                self._cleanup_auth()
                self.signin_btn.setEnabled(True)
                self.status_lbl.setStyleSheet("color: #dc2626;")
                self.status_lbl.setText(f"Spotify sign-in failed: {res['error']}")
                return
            code = res.get("code") or ""
            self.status_lbl.setStyleSheet("color: #2563eb;")
            self.status_lbl.setText("Finishing sign-in…")

            def done_ex(fut) -> None:
                self._cleanup_auth()
                if self._closed:
                    return
                self.signin_btn.setEnabled(True)
                try:
                    ex = fut.result()
                except Exception as e:
                    ex = {"ok": False, "error": str(e)}
                if not ex.get("ok"):
                    self.status_lbl.setStyleSheet("color: #dc2626;")
                    self.status_lbl.setText(f"Could not finish sign-in: {ex.get('error') or 'unknown error'}")
                    return
                global _spotify_last_queue_sig, _spotify_queue_last_at
                _spotify_last_queue_sig = None
                _spotify_queue_last_at = 0.0
                self._sync_status()
                if _dialog is not None and hasattr(_dialog, "_sync_spotify_queue_btn"):
                    try:
                        _dialog._sync_spotify_queue_btn()
                    except Exception:
                        pass
                _fetch_spotify_api_queue(force=True)
                refresh()
                tooltip("Spotify live queue connected!")
                self.accept()

            run_bg(
                lambda: spotify.api_exchange_code(ADDON_DIR, cid, code, redirect_uri, verifier),
                done_ex,
            )

        with self._cb_lock:
            self._pending_cb = None
            self._cb_handler = finish_on_ui

        def on_cb(res: dict) -> None:
            with self._cb_lock:
                self._pending_cb = res
            tm = getattr(mw, "taskman", None)
            if tm is not None and hasattr(tm, "run_on_main"):
                try:
                    tm.run_on_main(self._consume_cb)
                except Exception:
                    pass

        try:
            _srv, redirect_uri, stop_fn = spotify.api_start_callback_server(state, on_cb)
        except Exception as e:
            self._cleanup_auth()
            self.signin_btn.setEnabled(True)
            self.status_lbl.setStyleSheet("color: #dc2626;")
            self.status_lbl.setText(f"Could not start local sign-in listener: {e}")
            return

        self._stop_server = stop_fn
        try:
            from aqt.qt import QTimer
            self._poll_cb_timer = QTimer(self)
            self._poll_cb_timer.setInterval(150)
            self._poll_cb_timer.timeout.connect(self._consume_cb)
            self._poll_cb_timer.start()

            self._timeout_timer = QTimer(self)
            self._timeout_timer.setSingleShot(True)

            def on_timeout() -> None:
                if self._auth_in_progress:
                    self._cleanup_auth()
                    self.signin_btn.setEnabled(True)
                    self.status_lbl.setStyleSheet("color: #dc2626;")
                    self.status_lbl.setText("Timed out waiting for browser approval. Click Sign in with Spotify to try again.")

            self._timeout_timer.timeout.connect(on_timeout)
            self._timeout_timer.start(180_000)
        except Exception:
            pass
        _open_link(spotify.api_authorize_url(cid, redirect_uri, challenge, state))

    def done(self, result: int) -> None:
        self._closed = True
        self._cleanup_auth()
        if self._copy_timer is not None:
            try:
                self._copy_timer.stop()
            except Exception:
                pass
        global _spotify_queue_dialog
        if _spotify_queue_dialog is self:
            _spotify_queue_dialog = None
        super().done(result)


def open_spotify_queue_setup() -> None:
    global _spotify_queue_dialog
    if _spotify_queue_dialog is not None:
        try:
            seethrough.present_dialog(_spotify_queue_dialog)
            return
        except Exception:
            _spotify_queue_dialog = None
    _spotify_queue_dialog = SpotifyQueueSetupDialog(mw)
    seethrough.present_dialog(_spotify_queue_dialog)


def _record_history(url: str, title: str = "") -> None:
    u = (url or "").strip()
    if not u or spotify.is_spotify_app(u):
        return
    if _play_history and _play_history[-1][0] == u:
        return
    _play_history.append((u, title or ""))
    if len(_play_history) > 30:
        del _play_history[:-30]


def _swap_to(old: str, new: str, title: str = "", remember: bool = True) -> None:
    """Play `new` in `old`'s spot (a video ended or was skipped)."""
    _record_history(old, _recent_title(conf(), old))
    if replace_url(old, new, remember=remember):
        if title:
            set_title(title, new)
        refresh(ask_live=True, only_url=new)
    else:  # the pick is already playing in another spot: play this one again rather than stop
        _js_repeat(old)


def go_prev(url: str) -> None:
    """Step back in a playlist/album/Spotify, or return to the previous single video/song (else restart from 0:00)."""
    c = conf()
    active = active_urls(c)
    if not c["on"] or url not in active:
        return
    if spotify.is_spotify_app(url):
        return _handle_spotify_cmd("prev")
    sp_lst = spotify.web_list(url) if spotify.is_spotify(url) else None
    yt_lst = live.yt_list(url)
    alb = live.album(url)
    if (sp_lst and sp_lst["count"] > 1) or (yt_lst and yt_lst["count"] > 1) or (alb and alb["count"] > 1):
        return switch_album(url, -1)
    active_set = set(active)
    while _play_history:
        prev_u, prev_t = _play_history.pop()
        if prev_u and prev_u != url and prev_u not in active_set:
            if replace_url(url, prev_u, remember=False):
                if prev_t:
                    set_title(prev_t, prev_u)
                refresh(ask_live=True, only_url=prev_u)
                return
    _js_repeat(url)


def advance(url: str, natural: bool = True) -> None:
    """A video ended (natural) or Skip › was clicked: the queue first, then the rest of a playlist, then what
    Settings → When a video ends says (YouTube/Bilibili Up next, the next saved link, or the same video again)."""
    c = conf()
    if not c["on"] or url not in active_urls(c):
        return
    _ensure_yt_recent_seeded()
    for active_u in active_urls(c):
        _note_played(active_u)
    rep_mode = _repeat_mode(c, url)
    if natural and rep_mode == "one":
        return _js_repeat(url)  # repeat one: even a queued link waits (Skip › still moves on)
    q = _queue(c)
    if q:
        save(queue=q[1:])
        nxt = q[0]
        if natural and nxt["url"] == url:
            return _js_repeat(url)  # this same video was queued: play it again (Skip › moves on instead)
        if nxt["url"] in active_urls(c):
            return advance(url, natural)  # it's already on screen in another spot: carry on with what's next
        return _swap_to(url, nxt["url"], nxt["title"])
    mode = _end_mode(c)
    if spotify.is_spotify_app(url):
        return _handle_spotify_cmd("next")
    sp_lst = spotify.web_list(url) if spotify.is_spotify(url) else None
    lst = sp_lst or live.yt_list(url)
    # Repeat "one" only holds a video that ends by itself: Skip › then moves on inside the list, wrapping like "all".
    wrap = rep_mode in ("all", "one")
    if lst and lst["count"] > 1 and (not lst["at_end"] or wrap):
        return switch_album(url, 1)
    if sp_lst and sp_lst["count"] > 1:
        # Like Spotify with repeat off: the last song ends, the playlist goes back to its first song, paused.
        if natural:
            save(held=list(dict.fromkeys([*(c.get("held") or []), url])))
        return switch_album(url, 1)
    alb = live.album(url)
    if alb and alb["count"] > 1 and (alb["index"] + 1 < alb["count"] or wrap):
        return switch_album(url, 1)
    if rep_mode == "shuffle":
        pick = _random_saved(c, url)
        if pick:
            return _swap_to(url, pick["url"], pick["title"])
    if mode in UP_NEXT_MODES and live.is_bilibili(url) and live.bilibili_bvid(url):
        if url in _advancing:
            return
        _advancing.add(url)

        def done_bili(fut):
            _advancing.discard(url)
            c2 = conf()
            if not c2["on"] or url not in active_urls(c2):
                return
            try:
                nxt_u, nxt_t = fut.result()
            except Exception:
                nxt_u, nxt_t = "", ""
            if nxt_u:
                _swap_to(url, nxt_u, nxt_t, remember=False)
            elif natural:
                _js_repeat(url)
            else:
                nxt = _next_saved(c2, url)
                if nxt:
                    _swap_to(url, nxt["url"], nxt["title"])
                else:
                    tooltip("Couldn't find Bilibili's next video.", period=4000)

        run_bg(lambda: live.bili_up_next(url), done_bili)
        return
    if mode in UP_NEXT_MODES and live.is_youtube(url):
        if url in _advancing:
            return
        _advancing.add(url)
        _check_youtube_login()

        def done(fut):
            _advancing.discard(url)
            c2 = conf()
            if not c2["on"] or url not in active_urls(c2):
                return
            try:
                vid, title = fut.result()
            except Exception:
                vid, title = "", ""
            if vid:
                _swap_to(url, f"https://www.youtube.com/watch?v={vid}", title, remember=False)
            elif natural:
                _js_repeat(url)  # no Up next (offline?): play it again rather than stop
            else:
                tooltip("Couldn't find YouTube's next video.", period=4000)
        creator = mode == "upnext"
        run_bg(lambda: live.yt_up_next(url, creator), done)
        return
    nxt = _next_saved(c, url)
    if nxt:
        return _swap_to(url, nxt["url"], nxt["title"])
    if natural:
        _js_repeat(url)


def set_repeat(mode: str) -> None:
    """The repeat button: remember the choice; the Spotify app is told to repeat in its own way."""
    if mode not in REPEAT_MODES:
        return
    save(repeat=mode)
    urls = active_urls()
    if urls and spotify.is_spotify_app(urls[0]):
        _handle_spotify_cmd("repeat", mode)
    refresh()


def _js_repeat(url: str) -> None:
    if mw.state in ("review", "overview"):
        mw.web.eval("window.backdrop && backdrop.repeat(%s)" % json.dumps(url).replace("</", "<\\/"))


def queue_add(url: str, title: str = "", front: bool = False) -> bool:
    url = url.strip() if isinstance(url, str) else ""
    if not url or len(url) > 2000:
        return False
    c = conf()
    q = [it for it in _queue(c) if it["url"] != url]
    item = {"url": url, "title": (title or _recent_title(c, url))[:300]}
    q = ([item] + q) if front else (q + [item])
    save(queue=q[:MAX_QUEUE])
    tooltip("Plays next." if front else f"Added to the queue ({len(q)}).", period=2500)
    return True


def set_shuffle(on: bool) -> None:
    """Shuffle the active playlist, Spotify app, or queued links."""
    urls = active_urls()
    if not urls:
        return
    u0 = urls[0]
    if spotify.is_spotify_app(u0):
        _handle_spotify_cmd("shuffle", bool(on))
        return
    if spotify.is_spotify(u0):
        lst = spotify.web_list(u0)
        pl_id = (lst or {}).get("id") or ""
        if not pl_id:
            return
        c = conf()
        kept = {k: v for k, v in (c.get("shuffle") or {}).items() if isinstance(k, str) and v is True and k != pl_id}
        if on:
            kept[pl_id] = True
        save(shuffle=dict(list(kept.items())[-100:]))
        spotify.web_set_shuffle(u0, on)
        return
    if live.album(u0):  # an album of several videos (any site): shuffle its order
        live.album_set_shuffle(u0, on)
        return
    pl_id, _ = live._yt_playlist_info(u0)
    if not pl_id:
        c = conf()
        q = _queue(c)
        if on and len(q) >= 2:
            import random
            random.shuffle(q)
            save(queue=q)
        return
    c = conf()
    kept = {k: v for k, v in (c.get("shuffle") or {}).items() if isinstance(k, str) and v is True and k != pl_id}
    if on:
        kept[pl_id] = True
    save(shuffle=dict(list(kept.items())[-100:]))
    live.yt_set_shuffle(u0, on)


def reset_all() -> None:
    """The Reset button: every video reloads where it is; converters restart; lookups start fresh."""
    c = conf()
    for u in active_urls(c):
        if live.ready(u):
            live.forget(u)
        live.yt_forget(u)
        if spotify.is_spotify(u):
            spotify.web_forget(u, keep_list=True)
        for d in (_retried, _yt_retried, _sp_retried, _blocked):
            d.pop(u, None)
        for st in (_not_live, _yt_embed, _yt_split, _yt_live, _declined_urls, _looking, _yt_looking, _sp_looking, _sp_failed):
            st.discard(u)
    live.stop_all()
    tooltip("Reloading…", period=2000)
    refresh(rebuild=True)


def switch_album(url: str, step: int) -> None:
    """Play the next (step 1) or previous (-1) video of an album link; a finished one moves on by itself."""
    global position
    if url in _switching:
        return
    if spotify.is_spotify_app(url):
        _handle_spotify_cmd("next" if step > 0 else "prev")
        return
    if spotify.is_spotify(url) and spotify.web_list(url) and url in active_urls():
        _sp_failed.discard(url)
        _switching.add(url)

        def done_sp(fut):
            global position
            _switching.discard(url)
            try:
                fut.result()
            except Exception:
                tooltip("Couldn't switch Spotify track.", period=4000)
                refresh()
                return
            _positions[url] = 0.0
            c = conf()
            if url == c.get("url"):
                position = 0.0
                save_position()
            lst = spotify.web_list(url)
            if lst:
                playing = set(active_urls(c))
                kept = {u: i for u, i in (c["album_pos"] or {}).items() if u in playing}
                save(album_pos={**kept, url: lst.get("index", 0)})
            refresh()

        run_bg(lambda: spotify.web_step(ADDON_DIR, url, step), done_sp)
        return
    if live.yt_list(url) and url in active_urls():
        _list_switched[url] = time.time()
        live.yt_list_step(url, step)
        lst = live.yt_list(url)
        c = conf()
        playing = set(active_urls(c))
        kept = {u: i for u, i in (c["album_pos"] or {}).items() if u in playing}
        save(album_pos={**kept, url: lst.get("index", 0)})
        _positions[url] = 0.0
        if url == c.get("url"):
            position = 0.0
            save_position()
        refresh()  # the slot waits (ytwait) while go_yt finds the new video's files
        return
    if not live.album(url) or url not in active_urls():
        refresh()  # the panel shows "Loading…" until it's redrawn
        return
    _switching.add(url)

    def done(fut):
        global position
        _switching.discard(url)
        try:
            fut.result()
        except Exception:
            tooltip("Couldn't open that video.", period=4000)
            refresh()
            return
        _positions[url] = 0.0
        c = conf()
        if url == c.get("url"):
            position = 0.0
        playing = set(active_urls(c))
        kept = {u: i for u, i in (c["album_pos"] or {}).items() if u in playing}
        save(album_pos={**kept, url: live.album(url).get("item", 0)})  # the video itself, not its shuffled place
        if url == c.get("url"):
            save_position()  # the saved time now belongs to the new video
        refresh()

    run_bg(lambda: live.album_step(url, step), done)


def set_title(title: str, url: str = None) -> None:
    c = conf()
    target = url or c["url"]
    changes = {"recent": [{**r, "title": title} if r.get("url") == target else r for r in c["recent"]]}
    favs = _sanitize_favorites(c.get("favorites"))
    fav_changed = False
    for it in favs:
        if it["url"] == target and it["title"] != title:
            it["title"] = title
            fav_changed = True
    if fav_changed:
        changes["favorites"] = favs
    if target == c["url"]:
        changes["title"] = title
    save(**changes)


def try_live(s: dict, prompt_if_missing: bool = False, only_url: str = None) -> None:
    """Convert .m3u8/.mpd directly or extract video/stream links from web pages with yt-dlp."""
    if not s.get("on"):
        return
    streams = s.get("streams") or ([{"url": conf()["url"], "kind": s.get("kind")}] if conf()["url"] else [])
    for slot in streams:
        url = slot.get("url")
        if not url or (only_url and url != only_url) or url in _not_live:
            continue
        if slot.get("ytwait"):
            go_yt(url)
            continue
        if slot.get("spwait"):
            go_spotify(url, prompt_if_missing=prompt_if_missing)
            continue
        if slot.get("convert"):
            go_live(url, quiet=True)
            continue
        if slot.get("kind") != "page":
            continue
        parsed = urlparse(source(url, 0)["src"])
        if LIVE_MEDIA.search(parsed.path):
            go_live(url, quiet=False)
            continue
        known = STREAM_SITES.search(parsed.hostname or "")
        if known or prompt_if_missing or os.path.exists(live.helper_path(ADDON_DIR)):
            go_live(url, quiet=not known)
        if not known:
            check_frame(url)


def check_frame(url: str) -> None:
    """Find out once, in the background, whether a site refuses to be shown inside Anki (a blank backdrop). If it
    does, its video is loaded through the helper instead, and if that finds nothing the user is told why."""
    if url in _frame_checked:
        return
    _frame_checked[url] = None  # being checked

    def done(fut):
        try:
            refused = bool(fut.result())
        except Exception:
            refused = False
        _frame_checked[url] = refused
        if not refused or url not in active_urls() or live.ready(url) or url in _looking:
            return  # fine as it is, or a lookup is running (it reports its own result)
        _blocked.setdefault(url, time.time())
        if url in _not_live:
            _offer_behind(url, blocked_msg(url))  # the helper already looked and found no video
        else:
            go_live(url)  # without the helper: offers it (or says how to get it)

    run_bg(lambda: live.frame_refused(source(url, 0)["src"]), done)


def _saved_links(c: dict) -> set:
    """Links in Recent and Favorites: the only ones whose live status is looked up."""
    links = {r.get("url") for r in c.get("recent") or [] if isinstance(r, dict)}
    links |= {it["url"] for it in _sanitize_favorites(c.get("favorites"))}
    return {u for u in links if isinstance(u, str)}


def check_live(urls: list) -> None:
    """Look up which saved links are live now (green/red dot in the panel). Only links that could be streams,
    only with the yt-dlp helper installed, at most 3 at once; answers are cached for a few minutes (live.py)."""
    global _live_pool
    if sys.version_info < (3, 10) or not os.path.exists(live.helper_path(ADDON_DIR)):
        return
    saved = _saved_links(conf())  # card scripts can send this message too; only the user's own saved links are checked
    todo, seen = [], set()
    for u in urls:
        if (u in saved and u not in seen and u.startswith(("http://", "https://")) and u not in _live_checking
                and source(u, 0)["kind"] in ("page", "youtube") and not LIVE_MEDIA.search(urlparse(u).path)
                and live.cached_status(u) is None):
            seen.add(u)
            todo.append(u)
            if len(todo) >= 120:
                break
    if not todo:
        return
    if _live_pool is None:
        from concurrent.futures import ThreadPoolExecutor
        _live_pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="backdrop-live")

    def report(url: str, fut) -> None:
        _live_checking.discard(url)
        try:
            status = fut.result()
        except Exception:  # noqa: BLE001
            return
        if status:
            mw.web.eval("window.backdrop && backdrop.liveStatus(%s)" % json.dumps({url: status}))

    for u in todo:
        _live_checking.add(u)
        fut = _live_pool.submit(live.check_status, ADDON_DIR, u)
        fut.add_done_callback(lambda f, u=u: mw.taskman.run_on_main(lambda: report(u, f)))


def _note_played(url: str) -> None:
    _ensure_yt_recent_seeded()
    if live.is_youtube(url):
        live.note_yt_played(url)
        _persist_yt_recent()
    elif live.is_bilibili(url):
        live.note_bili_played(url)


def play_url(url: str) -> None:
    """Start a link as the single active backdrop, remembering it at the top of the recent list."""
    global position, _pl_behind, _pl_offer
    url = url.strip()
    if url != _pl_behind:
        _pl_behind = None  # a new link tries inside Anki first
    if url != _pl_offer:
        _pl_offer = None  # an offer is only for the link it was made for
    _not_live.discard(url)
    _declined_urls.discard(url)
    _sp_failed.discard(url)
    live.forget(url)
    _note_played(url)
    c = conf()
    if c.get("on") and c.get("url") and c["url"] != url:
        _record_history(c["url"], c.get("title") or "")
    for prev in active_urls(c):
        if prev != url:
            live.forget(prev)
            if spotify.is_spotify(prev):
                spotify.web_forget(prev)
            if spotify.is_spotify_app(prev):
                _restore_spotify_duck()
            _positions.pop(prev, None)
    if url != c["url"]:
        position = 0.0
        _positions.pop(url, None)
    recent = _remember_recent(c, url)
    title = _recent_title(c, url) if spotify.is_spotify_app(url) else (recent[0]["title"] if recent else "")
    save(url=url, urls=[url], muted=[], held=[], on=True, paused=False, title=title, recent=recent)
    if url in _blocked and not os.path.exists(live.helper_path(ADDON_DIR)) and not c.get("suppress_ytdlp_prompt"):
        _ask_later(url, quiet=False)  # said "Not Now" before: its refusal is still on screen and won't be sent again


def play_urls(urls: list) -> bool:
    """Start 1–4 links together in multi-view (up to 3 in Side-by-side), remembering them in recent."""
    global position
    c = conf()
    cap = max_streams(c)
    cleaned, seen = [], set()
    for raw in (urls or []):
        if isinstance(raw, str):
            u = raw.strip()
            if u and len(u) <= 2000 and u not in seen:
                seen.add(u)
                cleaned.append(u)
                if len(cleaned) >= cap:
                    break
    if not cleaned:
        return False
    if len(cleaned) == 1:
        play_url(cleaned[0])
        return True
    keep = set(cleaned)
    for prev in active_urls(c):
        if prev not in keep:
            live.forget(prev)
            if spotify.is_spotify(prev):
                spotify.web_forget(prev)
            if spotify.is_spotify_app(prev):
                _restore_spotify_duck()
            _positions.pop(prev, None)
    recent = list(c.get("recent") or [])
    for u in reversed(cleaned):
        _not_live.discard(u)
        _declined_urls.discard(u)
        _sp_failed.discard(u)
        recent = _remember_recent({**c, "recent": recent}, u)
    position = float(_positions.get(cleaned[0], 0.0))
    primary = cleaned[0]
    save(url=primary, urls=cleaned, muted=[], held=[], on=True, paused=False, title=_recent_title({**c, "recent": recent}, primary), recent=recent)
    return True


def add_url(url: str) -> bool:
    """Add a link alongside currently playing backdrops (up to 3 in Side-by-side, 4 in Backdrop)."""
    url = url.strip()
    if not url:
        return False
    c = conf()
    cur = active_urls(c) if c["on"] else []
    if not cur:
        play_url(url)
        return True
    if url in cur or len(cur) >= max_streams(c):
        return False
    _not_live.discard(url)
    _declined_urls.discard(url)
    _sp_failed.discard(url)
    live.forget(url)
    _note_played(url)
    _positions.pop(url, None)
    new_urls = cur + [url]
    muted = [u for u in (c.get("muted") or []) if u != url and u in new_urls]
    held = [u for u in (c.get("held") or []) if u != url and u in new_urls]
    recent = _remember_recent(c, url)
    save(url=new_urls[0], urls=new_urls, muted=muted, held=held, on=True, paused=False, recent=recent)
    return True


def replace_url(old: str, new: str, remember: bool = True) -> bool:
    """Swap one playing stream for another link, in the same spot; the others keep playing. remember=False
    (YouTube's Up next picks) leaves Recent as it is, so it keeps the links you chose."""
    global position
    old = old.strip() if isinstance(old, str) else ""
    new = new.strip() if isinstance(new, str) else ""
    if not new or len(new) > 2000:
        return False
    c = conf()
    cur = active_urls(c) if c["on"] else []
    if old not in cur:
        play_url(new)
        return True
    if new in cur:
        return False
    for u in (old, new):
        live.forget(u)
        if spotify.is_spotify(u):
            spotify.web_forget(u)
        _positions.pop(u, None)
    if spotify.is_spotify_app(old) and not spotify.is_spotify_app(new):
        _restore_spotify_duck()
    _not_live.discard(new)
    _declined_urls.discard(new)
    _sp_failed.discard(new)
    _note_played(new)
    new_urls = [new if u == old else u for u in cur]
    keep = lambda key: [u for u in (c.get(key) or []) if u in new_urls and u != new]
    recent = _remember_recent(c, new) if remember else list(c.get("recent") or [])
    if old == c["url"]:
        position = 0.0
    save(url=new_urls[0], urls=new_urls, muted=keep("muted"), held=keep("held"), on=True, paused=False, recent=recent,
         title=_recent_title({**c, "recent": recent}, new_urls[0]))
    return True


def remove_url(url: str) -> None:
    """Remove one active backdrop slot (or turn off & clear if it was the last one)."""
    global position
    c = conf()
    cur = active_urls(c)
    live.forget(url)
    if spotify.is_spotify(url):
        spotify.web_forget(url)
    if spotify.is_spotify_app(url):
        _restore_spotify_duck()
    _positions.pop(url, None)
    new_urls = [u for u in cur if u != url]
    muted = [u for u in (c.get("muted") or []) if u in new_urls]
    held = [u for u in (c.get("held") or []) if u in new_urls]
    if not new_urls:
        position = 0.0
        _positions.clear()
        save(on=False, url="", urls=[], muted=[], held=[], title="")
        if _break_mode:
            exit_break()
        return
    primary = new_urls[0]
    if primary != c["url"]:
        position = float(_positions.get(primary, 0.0))
    save(url=primary, urls=new_urls, muted=muted, held=held, title=_recent_title(c, primary))


def set_fps(choice: str) -> None:
    """Change the frame rate of converted streams; streams playing now restart with it."""
    if choice not in VALID_FPS:
        return
    c = conf()
    if _fps_choice(c) == choice:
        return
    save(multi_fps=choice if choice == "auto" else int(choice))
    if _dialog is not None:
        idx = _dialog.fps.findData(choice)
        if idx >= 0:
            _dialog.fps.blockSignals(True)
            _dialog.fps.setCurrentIndex(idx)
            _dialog.fps.blockSignals(False)
    _restart_converted(c)


def _restart_converted(c: dict, quality: bool = False) -> None:
    """Converted streams (live, or other sites' videos) restart with the new quality or frame rate. Videos Anki plays
    itself have their own frame rate, but another quality is another file."""
    if not c["on"]:
        refresh()
        return
    to_reload = [u for u in active_urls(c) if live.ready(u)]
    for u in to_reload:
        live.forget(u)
    if quality:
        for u in active_urls(c):
            if live.yt_direct(u):
                go_yt(u, again=True)  # plays on until the new file is found
            elif live.direct(u):
                live.direct_forget(u)
                _not_live.discard(u)
                to_reload.append(u)
    refresh()
    for u in to_reload:
        go_live(u, quiet=True)


def set_quality(quality: str) -> None:
    if quality not in VALID_QUALITIES:
        return
    c = conf()
    if c["quality"] == quality:
        return
    save(quality=quality)
    if _dialog is not None:
        idx = _dialog.quality.findData(quality)
        if idx >= 0:
            _dialog.quality.blockSignals(True)
            _dialog.quality.setCurrentIndex(idx)
            _dialog.quality.blockSignals(False)
    _restart_converted(c, quality=True)


def apply(changes: dict) -> None:
    """Changes sent by the quick-controls panel; the page is untrusted, so each value is checked."""
    global position, _countdown_from
    if not isinstance(changes, dict):
        return
    raw_url = changes.get("url")
    url = raw_url.strip() if isinstance(raw_url, str) and 0 < len(raw_url.strip()) <= 2000 else ""
    if url:
        play_url(url)
    played_multi = False
    raw_multi = changes.get("play_urls")
    if isinstance(raw_multi, list):
        played_multi = play_urls(raw_multi)
    raw_add = changes.get("add_url")
    added_url = raw_add.strip() if isinstance(raw_add, str) and 0 < len(raw_add.strip()) <= 2000 else ""
    if added_url:
        if not add_url(added_url):
            added_url = ""
    swap = changes.get("replace")
    if isinstance(swap, dict) and isinstance(swap.get("old"), str) and isinstance(swap.get("new"), str):
        if replace_url(swap["old"], swap["new"]):
            added_url = swap["new"].strip()  # looked up like an added link
    raw_rem = changes.get("remove_url")
    removed_url = raw_rem.strip() if isinstance(raw_rem, str) and raw_rem.strip() else ""
    if removed_url:
        remove_url(removed_url)
    qa = changes.get("queue_add")
    if isinstance(qa, dict) and isinstance(qa.get("url"), str):
        queue_add(qa["url"], qa.get("title") if isinstance(qa.get("title"), str) else "", qa.get("front") is True)
        refresh()
    if changes.get("queue_clear") is True:
        save(queue=[])
        refresh()
    qm = changes.get("queue_move")
    if (isinstance(qm, dict) and isinstance(qm.get("source"), str)
            and isinstance(qm.get("from"), int) and not isinstance(qm.get("from"), bool)
            and isinstance(qm.get("to"), int) and not isinstance(qm.get("to"), bool)):
        src, f_i, t_i = qm["source"], qm["from"], qm["to"]
        c0 = conf()
        u0 = (active_urls(c0) or [""])[0]
        moved = False
        if src == "queue":
            q = _queue(c0)
            if 0 <= f_i < len(q) and 0 <= t_i < len(q) and f_i != t_i:
                q.insert(t_i, q.pop(f_i))
                save(queue=q)
                moved = True
        elif src == "playlist" and u0:
            if spotify.is_spotify(u0):
                moved = spotify.web_move(u0, f_i, t_i)
            elif live.yt_list(u0):
                moved = live.yt_list_move(u0, f_i, t_i)
            else:
                moved = live.album_move(u0, f_i, t_i)
        if moved:
            refresh()
    qr = changes.get("queue_remove")
    if (isinstance(qr, dict) and isinstance(qr.get("source"), str)
            and isinstance(qr.get("index"), int) and not isinstance(qr.get("index"), bool)):
        src, idx = qr["source"], qr["index"]
        c0 = conf()
        u0 = (active_urls(c0) or [""])[0]
        removed = False
        if src == "queue":
            q = _queue(c0)
            if 0 <= idx < len(q):
                q.pop(idx)
                save(queue=q)
                removed = True
        elif src == "playlist" and u0:
            if spotify.is_spotify(u0):
                removed = spotify.web_remove(u0, idx)
            elif live.yt_list(u0):
                removed = live.yt_list_remove(u0, idx)
            else:
                removed = live.album_remove(u0, idx)
        if removed:
            refresh()
    qj = changes.get("queue_jump")
    if (isinstance(qj, dict) and isinstance(qj.get("source"), str)
            and isinstance(qj.get("index"), int) and not isinstance(qj.get("index"), bool)):
        src, idx = qj["source"], qj["index"]
        c0 = conf()
        u0 = (active_urls(c0) or [""])[0]
        if u0 and src == "queue":
            q = _queue(c0)
            if 0 <= idx < len(q):
                picked = q.pop(idx)
                save(queue=q)
                _swap_to(u0, picked["url"], picked["title"])
        elif u0 and src == "spotify_api" and spotify.is_spotify_app(u0):
            uri = qj.get("uri") if isinstance(qj.get("uri"), str) else ""

            def done_sp_jump(fut) -> None:
                try:
                    ok = fut.result()
                except Exception:
                    ok = False
                if not ok:
                    tooltip("Couldn't jump to that Spotify track.", period=3500)
                    return
                try:
                    from aqt.qt import QTimer
                    QTimer.singleShot(350, lambda: (_poll_spotify_once(), _fetch_spotify_api_queue(force=True)))
                except Exception:
                    pass

            run_bg(lambda i=idx, u=uri: spotify.api_jump_queue(ADDON_DIR, i, u), done_sp_jump)
        elif u0 and src == "playlist":
            if spotify.is_spotify(u0) and spotify.web_list(u0):
                _sp_failed.discard(u0)
                if u0 not in _switching:
                    _switching.add(u0)

                    def done_jump(fut, u=u0):
                        _switching.discard(u)
                        try:
                            fut.result()
                        except Exception:
                            tooltip("Couldn't switch Spotify track.", period=4000)
                        refresh()

                    run_bg(lambda u=u0, i=idx: spotify.web_jump(ADDON_DIR, u, i), done_jump)
            elif live.yt_list(u0):
                if live.yt_list_jump(u0, idx):
                    _positions[u0] = 0.0
                    if u0 == c0.get("url"):
                        position = 0.0
                        save_position()
                    refresh()
            elif live.album(u0) and 0 <= idx < len(live.album_upcoming(u0, limit=10_000)):
                switch_album(u0, idx + 1)  # the video that many places ahead
    if isinstance(changes.get("shuffle"), bool):
        set_shuffle(changes["shuffle"])
        refresh()
    raw_forget = changes.get("forget_recent")
    forgot_recent = raw_forget.strip() if isinstance(raw_forget, str) and raw_forget.strip() else ""
    if forgot_recent:
        c = conf()
        rec = [r for r in (c.get("recent") or []) if (r.get("url") or "").strip() != forgot_recent]
        forget_changes = {"recent": rec}
        if not c.get("on") and (c.get("url") or "").strip() == forgot_recent:
            forget_changes.update(url="", urls=[], title="")
        save(**forget_changes)
    fav_changed = False
    tog_fav = changes.get("toggle_favorite")
    if isinstance(tog_fav, dict):
        u_fav = (tog_fav.get("url") or "").strip() if isinstance(tog_fav.get("url"), str) else ""
        if u_fav:
            toggle_favorite(u_fav, tog_fav.get("title", "") if isinstance(tog_fav.get("title"), str) else "")
            fav_changed = True
    rem_fav = changes.get("remove_favorite")
    if isinstance(rem_fav, str) and rem_fav.strip():
        fav_changed = remove_favorite(rem_fav) or fav_changed
    ren_fav = changes.get("rename_favorite")
    if isinstance(ren_fav, dict):
        fav_changed = rename_favorite(ren_fav.get("url", ""), ren_fav.get("title", "")) or fav_changed
    flags = {k: v for k, v in changes.items()
             if k in ("on", "paused", "picture", "panel", "true_transparency", "auto_scale",
                      "fill_screen", "side_by_side", "show_spotify_button", "show_mini_bar",
                      "resize_cards", "stay_signed_in") and isinstance(v, bool)}
    if flags.get("on"):
        flags["paused"] = False
    if flags.get("on") is False:
        _restore_spotify_duck()
    if "paused" in flags:
        _player_pause(flags["paused"])  # Backdrop's pause also pauses a show in the browser behind Anki
    numbers = {k: max(0, min(100, int(v))) for k, v in changes.items()
               if k in ("strength", "plate_opacity", "volume", "glass_bg") and isinstance(v, (int, float))
               and not isinstance(v, bool) and math.isfinite(v)}
    extra = {}
    cs = changes.get("card_scale")
    if isinstance(cs, (int, float)) and not isinstance(cs, bool) and math.isfinite(cs):
        extra["card_scale"] = _norm_card_scale(cs)
    sw = changes.get("side_width")
    if isinstance(sw, (int, float)) and not isinstance(sw, bool) and math.isfinite(sw):
        extra["side_width"] = max(SIDE_MIN_WIDTH, min(65, int(sw)))
    if "tabs" in changes:
        extra["tabs"] = _norm_tabs(changes["tabs"])
    if flags.get("side_by_side") is True:
        c0 = conf()
        raw_cur = active_urls({**c0, "side_by_side": False})
        if len(raw_cur) > MAX_SIDE_STREAMS:
            kept = raw_cur[:MAX_SIDE_STREAMS]
            for dropped in raw_cur[MAX_SIDE_STREAMS:]:
                live.forget(dropped)
                _positions.pop(dropped, None)
            extra["urls"] = kept
            extra["url"] = kept[0]
            extra["muted"] = [u for u in (c0.get("muted") or []) if u in kept]
            extra["held"] = [u for u in (c0.get("held") or []) if u in kept]
            tooltip(f"Dock video to side supports up to {MAX_SIDE_STREAMS} videos — trimmed the extra stream.", period=4000)
    if isinstance(changes.get("muted"), list):
        active = set(extra.get("urls") or active_urls())
        extra["muted"] = [u for u in changes["muted"] if isinstance(u, str) and u in active][:MAX_STREAMS]
    if isinstance(changes.get("volumes"), dict):
        # Remembered per link (a stream you keep quieter stays quieter); only playing links can be set.
        active = set(active_urls())
        got = {u: max(0, min(100, int(v))) for u, v in changes["volumes"].items()
               if isinstance(u, str) and u in active and isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)}
        if got:
            old = conf().get("volumes") if isinstance(conf().get("volumes"), dict) else {}
            kept = {u: v for u, v in old.items() if u not in got and isinstance(u, str)}
            extra["volumes"] = dict(list({**kept, **got}.items())[-50:])  # the 50 most recently set
    if isinstance(changes.get("speeds"), dict):
        active = set(active_urls())
        got_s = {u: _norm_speed(v) for u, v in changes["speeds"].items()
                 if isinstance(u, str) and u in active and isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)}
        if got_s:
            old_s = conf().get("speeds") if isinstance(conf().get("speeds"), dict) else {}
            kept_s = {u: v for u, v in old_s.items() if u not in got_s and isinstance(u, str)}
            extra["speeds"] = dict(list({**kept_s, **got_s}.items())[-50:])
    if "side_position" in changes and isinstance(changes["side_position"], str) and changes["side_position"] in ("left", "right"):
        if changes["side_position"] != conf().get("side_position"):
            globals()["_pane_rect"] = None  # wait for JS's updated rect on the new side before showing (no flash)
        extra["side_position"] = changes["side_position"]
    if "side_browser_home" in changes and isinstance(changes["side_browser_home"], str):
        extra["side_browser_home"] = _norm_side_home(changes["side_browser_home"])
    if isinstance(changes.get("mini_position"), str) and changes["mini_position"] in MINI_CORNERS:
        extra["mini_position"] = changes["mini_position"]
        extra["mini_tucked"] = False  # picked in Settings: show it there (a drag says so itself, below)
    if isinstance(changes.get("mini_tucked"), bool):
        extra["mini_tucked"] = changes["mini_tucked"]
    if "end_mode" in changes and isinstance(changes["end_mode"], str) and changes["end_mode"] in VALID_END_MODES:
        extra["end_mode"] = changes["end_mode"]
    if "peek_key" in changes and isinstance(changes["peek_key"], str):
        extra["peek_key"] = _norm_peek_key(changes["peek_key"])
    if "dialog_shortcut" in changes and isinstance(changes["dialog_shortcut"], str):
        extra["dialog_shortcut"] = _norm_shortcut(changes["dialog_shortcut"], "Ctrl+Shift+B")
        act = globals().get("action")
        if act is not None and hasattr(act, "setShortcut"):
            try:
                act.setShortcut(extra["dialog_shortcut"])
            except Exception:
                pass
    if "side_browser_shortcut" in changes and isinstance(changes["side_browser_shortcut"], str):
        extra["side_browser_shortcut"] = _norm_shortcut(changes["side_browser_shortcut"], "Ctrl+Shift+S")
        sact = globals().get("side_action")
        if sact is not None and hasattr(sact, "setShortcut"):
            try:
                sact.setShortcut(extra["side_browser_shortcut"])
            except Exception:
                pass
    if changes.get("break_minutes") in BREAK_MINUTES and not isinstance(changes.get("break_minutes"), bool):
        extra["break_minutes"] = changes["break_minutes"]  # kept for the next break too
        _countdown_from = time.monotonic()  # picking a length mid-break starts it from now
    order = changes.get("order")
    if isinstance(order, list):
        cur = active_urls()
        if (all(isinstance(u, str) for u in order) and len(order) == len(cur) and sorted(order) == sorted(cur)
                and order != cur):  # same streams, new order
            c0 = conf()
            extra.update(urls=order, url=order[0], title=_recent_title(c0, order[0]))
            if order[0] != c0["url"]:
                position = float(_positions.get(order[0], 0.0))
    if isinstance(changes.get("held"), list):
        active = set(active_urls())
        extra["held"] = [u for u in changes["held"] if isinstance(u, str) and u in active][:MAX_STREAMS]
    save(**flags, **numbers, **extra)
    if "volume" in numbers:
        _player_volume()
    if _dialog is not None and hasattr(_dialog, "sync_from_config"):
        _dialog.sync_from_config()
    target_new = url or added_url
    if (target_new or played_multi or removed_url or forgot_recent or fav_changed
            or "on" in flags or "side_by_side" in flags or "show_spotify_button" in flags or "show_mini_bar" in flags
            or "resize_cards" in flags or "stay_signed_in" in flags or "glass_bg" in numbers
            or "urls" in extra or "side_position" in extra or "side_browser_home" in extra
            or "side_browser_shortcut" in extra or ("mini_position" in extra and "mini_tucked" not in changes) or "peek_key" in extra
            or "end_mode" in extra):
        refresh(ask_live=bool(target_new or played_multi), only_url=None if played_multi else (target_new or None))
    quality = changes.get("quality")
    if isinstance(quality, str) and quality in VALID_QUALITIES:
        set_quality(quality)
    fps = changes.get("fps")
    if isinstance(fps, str) and fps in VALID_FPS:
        set_fps(fps)


def refresh(ask_live: bool = False, only_url: str = None, rebuild: bool = False) -> None:
    """Apply settings to the page on screen without reloading it."""
    if _browse is not None and hasattr(_browse, "_sync_buttons"):
        try:
            _browse._sync_buttons()
        except Exception:
            pass
    if _dialog is not None and hasattr(_dialog, "sync_from_config"):
        try:
            _dialog.sync_from_config()
        except Exception:
            pass
    if mw.state in ("review", "overview"):
        allow_autoplay()
        s = state(mw.state == "review")
        if rebuild:
            s["rebuild"] = True
        mw.web.eval(start_js(s))
        try_live(s, prompt_if_missing=ask_live, only_url=only_url)
    _sync_player()


def save_position() -> None:
    global _saved_position
    _saved_position = position
    save(time=int(position))


def on_state_will_change(new_state: str, old_state: str) -> None:
    global _break_mode, _break_from_review, _peek_locked
    if old_state in ("review", "overview"):
        save_position()
        _peek_locked = False
        if getattr(mw, "web", None):
            mw.web.eval("window.backdrop && backdrop.peek(false)")
    if new_state not in ("review", "overview"):
        if _pane is not None and not _pane.closed:
            _pane.hide()  # hide immediately on screen leave (zero 1-frame flicker over Deck List)
        _sync_spotify_poller(False)
        _restore_spotify_duck()
    if _break_mode:  # leaving the screen ends the break
        if _break_from_review:
            _review_chrome(False)
        _break_mode = False
        _break_from_review = False
        _stop_break_timer()


def on_profile_will_close() -> None:
    if _browse is not None:  # its pages must go before the signed-in browser profile does
        try:
            _browse.reject()
        except Exception:
            pass
    _stop_break_timer()
    _close_player(wait=True)  # the browser closes with your profile; its history is wiped before Anki goes
    _sync_spotify_poller(False)
    _restore_spotify_duck(blocking=True)
    save_position()
    live.stop_all()
    global _live_pool
    if _live_pool is not None:  # don't make Anki wait for queued live lookups when it closes
        _live_pool.shutdown(wait=False, cancel_futures=True)
        _live_pool = None
        _live_checking.clear()


def duck(on: bool) -> None:
    """Card audio (sound files, Anki's text-to-speech) is easier to hear with the backdrop turned down meanwhile."""
    global _spotify_ducked, _spotify_pre_duck_vol, _ducked
    _ducked = bool(on)
    _player_volume()
    c = conf()
    if c["on"] and mw.state in ("review", "overview"):
        mw.web.eval("window.backdrop && backdrop.duck(%s)" % ("true" if on else "false"))
    if c["on"] and spotify.APP_URL in active_urls(c):
        if on and not _spotify_ducked:
            st = spotify.app_cached_state()
            vol = st.get("volume")
            if st.get("running") and isinstance(vol, int) and not isinstance(vol, bool):
                _spotify_pre_duck_vol = max(0, min(100, vol))
                _spotify_ducked = True
                target = max(0, round(_spotify_pre_duck_vol / 4))
                run_spotify(lambda v=target: spotify.app_cmd("volume", v))
        elif not on and _spotify_ducked:
            _restore_spotify_duck()


def clipboard_link() -> str:
    """Any copied http(s) link or bare video link, offered so the user doesn't have to paste it."""
    text = mw.app.clipboard().text().strip()
    if re.match(r"^https?://[\w.-]+\.\w{2,}(:\d+)?(/[^\s]*)?$", text, re.I):
        return text
    if not re.match(r"^[\w.-]+\.\w{2,}(:\d+)?/\S*$", text):
        return ""
    parsed = urlparse(source(text, 0)["src"])
    stream_site = STREAM_SITES.search(parsed.hostname or "")
    return text if source(text, 0)["kind"] != "page" or stream_site or LIVE_MEDIA.search(parsed.path) else ""


class BackdropDialog(QDialog):
    """Compact 3-tab settings dialog (set-and-forget preferences; live sliders stay in the study sidebar)."""

    def __init__(self):
        super().__init__(mw)
        from aqt.qt import QTabWidget, QWidget
        self.setWindowTitle("Backdrop Video — Settings")
        self.resize(520, 420)
        self._syncing = False
        c = conf()

        self.tabs = QTabWidget()

        # ---- Tab 1: Playback ----
        play_tab = QWidget()
        play_lay = QVBoxLayout(play_tab)
        play_form = QFormLayout()
        play_form.setSpacing(10)
        play_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        self.end_mode = QComboBox()
        for label, value in END_MODES:
            self.end_mode.addItem(label.replace("&&", "&"), value)
        self.end_mode.setToolTip(
            "What plays when a video ends. Your queue always plays first.\n"
            "Creator's picks keep the same mood; YouTube's Up next follows watch history."
        )
        self.end_mode.currentIndexChanged.connect(lambda _i: self.live(end_mode=self.end_mode.currentData()))

        self.peek_key = QComboBox()
        for label, value in PEEK_KEY_CHOICES:
            self.peek_key.addItem(label, value)
        cur_pk = _norm_peek_key(c.get("peek_key", "P"))
        if self.peek_key.findData(cur_pk) < 0:
            self.peek_key.addItem(cur_pk, cur_pk)
        self.peek_key.setToolTip("Hold (or double-tap) this key while studying to clear the card and peek at the video.")
        self.peek_key.currentIndexChanged.connect(lambda _i: self.live(peek_key=self.peek_key.currentData()))

        self.show_mini_bar = QCheckBox("Show mini scrubber bar")
        self.show_mini_bar.setToolTip("Show the compact bottom-corner scrubber bar and queue popup while studying.")
        self.mini_position = QComboBox()
        self.mini_position.addItem("Bottom right", "right")
        self.mini_position.addItem("Bottom left", "left")
        self.mini_position.addItem("Top right", "top-right")
        self.mini_position.addItem("Top left", "top-left")
        self.mini_position.setToolTip("Corner for the mini scrubber bar. You can also just drag it there, or off the side to tuck it away.")
        self.mini_position.currentIndexChanged.connect(lambda _i: self.live(mini_position=self.mini_position.currentData()))
        self.show_mini_bar.toggled.connect(lambda v: (self.mini_position.setEnabled(bool(v)), self.live(show_mini_bar=bool(v))))
        mini_row = QHBoxLayout()
        mini_row.addWidget(self.show_mini_bar)
        mini_row.addStretch()
        mini_row.addWidget(self.mini_position)

        self.show_spotify_button = QCheckBox("Show Spotify button in sidebar")
        self.show_spotify_button.setToolTip("Show the Spotify quick button in the study sidebar.")
        self.show_spotify_button.toggled.connect(lambda v: self.live(show_spotify_button=bool(v)))
        self.spotify_queue_btn = QPushButton()
        self.spotify_queue_btn.setAutoDefault(False)
        self.spotify_queue_btn.setToolTip("Sync your live Spotify Desktop App & phone Up Next queue into Backdrop Video.")
        self.spotify_queue_btn.clicked.connect(open_spotify_queue_setup)
        sp_box = QWidget()
        sp_col = QVBoxLayout(sp_box)
        sp_col.setContentsMargins(0, 0, 0, 0)
        sp_col.setSpacing(6)
        sp_col.addWidget(self.show_spotify_button)
        sp_col.addWidget(self.spotify_queue_btn)

        has_helper = os.path.exists(live.helper_path(ADDON_DIR))
        self.helper_btn = QPushButton("yt-dlp Installed ✓ (Update)" if has_helper else "Download yt-dlp Helper (~3 MB)")
        self.helper_btn.setAutoDefault(False)
        self.helper_btn.setToolTip("Free helper for Twitch, Kick, YouTube Live, and videos that only play on their own site")
        self.helper_btn.clicked.connect(self.download_helper)
        helper_note = QLabel("Enables Twitch, Kick, Bilibili, YouTube Live, and keeps YouTube playing smoothly.")
        helper_note.setWordWrap(True)
        helper_note.setStyleSheet("color: gray; font-size: 11px;")
        helper_box = QWidget()
        helper_col = QVBoxLayout(helper_box)
        helper_col.setContentsMargins(0, 0, 0, 0)
        helper_col.setSpacing(6)
        helper_col.addWidget(self.helper_btn)
        helper_col.addWidget(helper_note)

        play_form.addRow("When a video ends", self.end_mode)
        play_form.addRow("Peek key", self.peek_key)
        play_form.addRow("Mini player", mini_row)
        play_form.addRow("Spotify", sp_box)
        play_form.addRow("Live stream helper", helper_box)
        play_lay.addLayout(play_form)
        play_lay.addStretch()
        play_tip = QLabel("Tip: adjust blur, card opacity, volume, card size, and quality live in the study sidebar.")
        play_tip.setWordWrap(True)
        play_tip.setStyleSheet("color: gray; font-size: 11px;")
        play_lay.addWidget(play_tip)

        # ---- Tab 2: Side Browser ----
        side_tab = QWidget()
        side_lay = QVBoxLayout(side_tab)
        side_form = QFormLayout()
        side_form.setSpacing(10)

        self.side_home_preset = QComboBox()
        for label, url in SIDE_BROWSER_HOMES:
            self.side_home_preset.addItem(label, url)
        self.side_home_preset.addItem("Custom URL…", "__custom__")
        self.side_home_preset.setToolTip("Page opened when you start a fresh Side Browser.")
        self.side_home_preset.currentIndexChanged.connect(self._on_side_home_preset)

        self.side_home_custom = QLineEdit()
        self.side_home_custom.setPlaceholderText("https://example.com")
        self.side_home_custom.editingFinished.connect(self._on_side_home_custom)
        self.side_home_custom.returnPressed.connect(self._on_side_home_custom)
        home_col = QVBoxLayout()
        home_col.setSpacing(6)
        home_col.addWidget(self.side_home_preset)
        home_col.addWidget(self.side_home_custom)

        self.side_position = QComboBox()
        self.side_position.addItem("Right side (default)", "right")
        self.side_position.addItem("Left side", "left")
        self.side_position.setToolTip("Which side of your cards the Side Browser opens on.")
        self.side_position.currentIndexChanged.connect(lambda _i: self.live(side_position=self.side_position.currentData()))

        self.stay_signed_in = QCheckBox("Stay signed in across Anki restarts")
        self.stay_signed_in.setToolTip(
            "Keep your Google, ChatGPT, and Browse logins locally on this computer (never synced or uploaded)."
        )
        self.stay_signed_in.toggled.connect(self._on_stay_signed_in)

        side_form.addRow("Home page", home_col)
        side_form.addRow("Open on", self.side_position)
        side_form.addRow("Session", self.stay_signed_in)
        side_lay.addLayout(side_form)
        side_lay.addStretch()
        side_tip = QLabel(
            "Click the globe icon on the screen edge (or press its shortcut) to hide or show instantly without "
            "losing your page. Click × in its top bar to close and unload it."
        )
        side_tip.setWordWrap(True)
        side_tip.setStyleSheet("color: gray; font-size: 11px;")
        side_lay.addWidget(side_tip)

        # ---- Tab 3: Shortcuts & About ----
        about_tab = QWidget()
        about_lay = QVBoxLayout(about_tab)
        about_form = QFormLayout()
        about_form.setSpacing(10)

        try:
            from aqt.qt import QKeySequence, QKeySequenceEdit
        except Exception:
            QKeySequence = QKeySequenceEdit = None

        def _make_sc_row(cfg_key: str, default_val: str, tip: str):
            if QKeySequenceEdit is not None:
                ed = QKeySequenceEdit(QKeySequence(_norm_shortcut(c.get(cfg_key), default_val)))
                if hasattr(ed, "setMaximumSequenceLength"):
                    ed.setMaximumSequenceLength(1)
                ed.keySequenceChanged.connect(
                    lambda seq, k=cfg_key: None if self._syncing else apply({k: seq.toString()})
                )
            else:
                ed = QLineEdit(_norm_shortcut(c.get(cfg_key), default_val))
                ed.editingFinished.connect(
                    lambda k=cfg_key, e=ed: None if self._syncing else apply({k: e.text()})
                )
            ed.setToolTip(tip)
            rst = QPushButton("Reset")
            rst.setAutoDefault(False)
            rst.setToolTip(f"Reset to {default_val}")
            rst.clicked.connect(lambda _c=False, k=cfg_key, d=default_val: (apply({k: d}), self.sync_from_config()))
            row = QHBoxLayout()
            row.addWidget(ed, 1)
            row.addWidget(rst)
            return ed, row

        self.dialog_shortcut, sc_row = _make_sc_row(
            "dialog_shortcut", "Ctrl+Shift+B", "Shortcut to open Backdrop Video settings."
        )
        self.side_browser_shortcut, side_sc_row = _make_sc_row(
            "side_browser_shortcut", "Ctrl+Shift+S", "Shortcut to hide or show the Side Browser while studying."
        )

        about_form.addRow("Settings shortcut", sc_row)
        about_form.addRow("Side Browser shortcut", side_sc_row)
        about_lay.addLayout(about_form)

        self.status_hint = QLabel()
        self.status_hint.setWordWrap(True)
        self.status_hint.setStyleSheet("color: gray; font-size: 11px; margin-top: 8px;")
        about_lay.addWidget(self.status_hint)
        about_lay.addStretch()

        self.more_btn = QPushButton("More Add-ons ▾")
        self.more_btn.setAutoDefault(False)
        self.more_btn.setToolTip("See my other Anki add-ons on AnkiWeb")
        self.more_btn.clicked.connect(self._open_more_addons)
        about_btns = QHBoxLayout()
        about_btns.addWidget(self.more_btn)
        self.donate_btn = None
        if DONATE_URL:
            self.donate_btn = QPushButton("Support / Donate")
            self.donate_btn.setAutoDefault(False)
            self.donate_btn.setToolTip("Support development of this add-on")
            self.donate_btn.clicked.connect(lambda: _open_link(DONATE_URL))
            about_btns.addWidget(self.donate_btn)
        about_btns.addStretch()
        about_lay.addLayout(about_btns)

        self.tabs.addTab(play_tab, "Playback")
        self.tabs.addTab(side_tab, "Side Browser")
        self.tabs.addTab(about_tab, "Shortcuts && About")

        # ---- Shared footer ----
        self.off = QPushButton("Turn Off Backdrop")
        self.off.setAutoDefault(False)
        self.off.clicked.connect(self.turn_off)
        close_btn = QPushButton("Close")
        close_btn.setAutoDefault(False)
        close_btn.clicked.connect(self.accept)
        foot = QHBoxLayout()
        foot.addWidget(self.off)
        foot.addStretch()
        foot.addWidget(close_btn)

        root_lay = QVBoxLayout(self)
        root_lay.addWidget(self.tabs, 1)
        root_lay.addLayout(foot)
        self.sync_from_config()

    def _on_side_home_preset(self, _idx: int) -> None:
        if self._syncing:
            return
        val = self.side_home_preset.currentData()
        is_custom = val == "__custom__"
        self.side_home_custom.setVisible(is_custom)
        if not is_custom and isinstance(val, str):
            self.live(side_browser_home=val)
        elif is_custom:
            self.side_home_custom.setFocus()
            self.side_home_custom.selectAll()

    def _on_side_home_custom(self) -> None:
        if self._syncing or self.side_home_preset.currentData() != "__custom__":
            return
        txt = self.side_home_custom.text().strip()
        if txt:
            norm = _norm_side_home(txt)
            self.side_home_custom.setText(norm)
            self.live(side_browser_home=norm)

    def _on_stay_signed_in(self, on: bool) -> None:
        if self._syncing:
            return
        apply({"stay_signed_in": bool(on)})
        if not on and askUser("Also sign out of all sites and delete the saved logins?", parent=self):
            if _pane is not None and not _pane.closed and not _pane_open:
                _close_pane()  # release hidden pane before wiping cookies
            forget_logins()
            refresh()

    def _open_more_addons(self) -> None:
        from aqt.qt import QMenu
        menu = QMenu(self.more_btn)
        for name, url, desc in OTHER_ADDONS:
            act = menu.addAction(f"{name} — {desc}")
            act.triggered.connect(lambda _c=False, u=url: _open_link(u))
        if DONATE_URL:
            menu.addSeparator()
            act = menu.addAction("Support / Donate…")
            act.triggered.connect(lambda _c=False, u=DONATE_URL: _open_link(u))
        menu.exec(self.more_btn.mapToGlobal(self.more_btn.rect().topLeft()))

    def live(self, **change) -> None:
        if self._syncing:
            return
        apply(change)

    def _sync_spotify_queue_btn(self) -> None:
        conn = spotify.api_is_connected(ADDON_DIR)
        self.spotify_queue_btn.setText("Live Queue Connected ✓" if conn else "Connect Live Queue (optional)…")

    def sync_from_config(self) -> None:
        if self._syncing:
            return
        self._syncing = True
        try:
            c = conf()
            for attr, default in (("show_spotify_button", True), ("show_mini_bar", True), ("stay_signed_in", False)):
                cb = getattr(self, attr)
                want = bool(c.get(attr, default))
                if cb.isChecked() != want:
                    cb.blockSignals(True)
                    cb.setChecked(want)
                    cb.blockSignals(False)
            self._sync_spotify_queue_btn()

            e_idx = self.end_mode.findData(_end_mode(c))
            if e_idx >= 0 and self.end_mode.currentIndex() != e_idx:
                self.end_mode.blockSignals(True)
                self.end_mode.setCurrentIndex(e_idx)
                self.end_mode.blockSignals(False)

            sp_idx = self.side_position.findData(_norm_side_pos(c.get("side_position")))
            if sp_idx >= 0 and self.side_position.currentIndex() != sp_idx:
                self.side_position.blockSignals(True)
                self.side_position.setCurrentIndex(sp_idx)
                self.side_position.blockSignals(False)

            home = _norm_side_home(c.get("side_browser_home"))
            h_idx = self.side_home_preset.findData(home)
            self.side_home_preset.blockSignals(True)
            if h_idx >= 0:
                self.side_home_preset.setCurrentIndex(h_idx)
                self.side_home_custom.setVisible(False)
            else:
                c_idx = self.side_home_preset.findData("__custom__")
                self.side_home_preset.setCurrentIndex(max(0, c_idx))
                self.side_home_custom.setVisible(True)
            self.side_home_preset.blockSignals(False)
            if not self.side_home_custom.hasFocus():
                self.side_home_custom.setText(home)

            mp_idx = self.mini_position.findData(c.get("mini_position") if c.get("mini_position") in MINI_CORNERS else "right")
            if mp_idx >= 0 and self.mini_position.currentIndex() != mp_idx:
                self.mini_position.blockSignals(True)
                self.mini_position.setCurrentIndex(mp_idx)
                self.mini_position.blockSignals(False)
            self.mini_position.setEnabled(self.show_mini_bar.isChecked())

            pk = _norm_peek_key(c.get("peek_key", "P"))
            pk_idx = self.peek_key.findData(pk)
            if pk_idx < 0:
                self.peek_key.addItem(pk, pk)
                pk_idx = self.peek_key.findData(pk)
            if pk_idx >= 0 and self.peek_key.currentIndex() != pk_idx:
                self.peek_key.blockSignals(True)
                self.peek_key.setCurrentIndex(pk_idx)
                self.peek_key.blockSignals(False)

            for widget, val in (
                (self.dialog_shortcut, _norm_shortcut(c.get("dialog_shortcut"), "Ctrl+Shift+B")),
                (self.side_browser_shortcut, _norm_shortcut(c.get("side_browser_shortcut"), "Ctrl+Shift+S")),
            ):
                widget.blockSignals(True)
                if hasattr(widget, "setKeySequence"):
                    from aqt.qt import QKeySequence
                    widget.setKeySequence(QKeySequence(val))
                else:
                    widget.setText(val)
                widget.blockSignals(False)

            self.off.setEnabled(bool(c["on"]))
            urls = active_urls(c)
            note = live.effective_note(
                c["quality"], max(1, len(urls)), multi_fps=_fps_choice(c),
                fps_list=live.active_fps(urls) if c["on"] else None,
            )
            peek_note = f" Hold or double-tap {pk} to peek." if pk else ""
            self.status_hint.setText(
                f"Active profile: {note}. Use the right-edge dock while studying for Backdrop & Side Browser.{peek_note}"
            )
        finally:
            self._syncing = False

    def download_helper(self) -> None:
        self.helper_btn.setEnabled(False)
        self.helper_btn.setText("Downloading yt-dlp…")

        def done(fut):
            try:
                fut.result()
            except Exception:
                if _dialog is self:
                    self.helper_btn.setEnabled(True)
                    self.helper_btn.setText("Download yt-dlp Helper (~3 MB)")
                tooltip("Couldn't download yt-dlp right now. Check your internet connection.", period=5000)
                return
            _not_live.clear()
            _declined_urls.clear()
            save(suppress_ytdlp_prompt=False)
            if _dialog is self:
                self.helper_btn.setEnabled(True)
                self.helper_btn.setText("yt-dlp Installed ✓ (Update)")
            if fut.result():  # Anki 26.11+ on a Mac: live streams need the converter too
                get_converter()
            else:
                tooltip("yt-dlp downloaded! Ready for live streams.", period=4000)
            refresh(ask_live=True)

        def work():
            live.download_helper(ADDON_DIR)
            return live.needs_converter()

        run_bg(work, done)

    def accept(self) -> None:
        self._on_side_home_custom()
        super().accept()

    def reject(self) -> None:
        self._on_side_home_custom()
        super().reject()

    def turn_off(self) -> None:
        _restore_spotify_duck()
        save(on=False)
        self.off.setEnabled(False)
        refresh()


def _open_link(url: str) -> None:
    try:
        from aqt.utils import openLink
        openLink(url)
    except Exception:
        try:
            from aqt.qt import QDesktopServices, QUrl
            QDesktopServices.openUrl(QUrl(url))
        except Exception:
            pass


def open_dialog() -> None:
    global _dialog
    if _dialog is None:
        _dialog = BackdropDialog()
        _dialog.finished.connect(lambda _: globals().update(_dialog=None))
    seethrough.present_dialog(_dialog)


def open_browse(url: str = None) -> None:
    """Built-in tabbed browser pop-up with smart search, 1-click Favorite, and safe + Add / Replace buttons."""
    global _browse, _last_browse_url
    target = url.strip() if isinstance(url, str) and url.strip().lower().startswith(("http://", "https://")) and len(url.strip()) <= 2000 else ""
    if _browse is not None:
        if target and hasattr(_browse, "_tabs") and hasattr(_browse, "_open_tab"):
            norm = _norm_url(target)
            tabs = _browse._tabs
            matched = -1
            for i in range(tabs.count()):
                w = tabs.widget(i)
                if w is not None and _norm_url(w.url().toString()) == norm:
                    matched = i
                    break
            if matched >= 0:
                tabs.setCurrentIndex(matched)
            else:
                _browse._open_tab(target, switch=True)
        if hasattr(_browse, "_sync_buttons"):
            _browse._sync_buttons()
        seethrough.present_dialog(
            _browse,
            on_sheet=_browse._close_btn.setVisible if hasattr(_browse, "_close_btn") else None,
        )
        return
    try:
        from aqt.qt import QInputDialog, QMenu, QTabWidget, QToolButton, QUrl
        from PyQt6.QtWebEngineCore import QWebEnginePage
        from PyQt6.QtWebEngineWidgets import QWebEngineView
    except Exception:
        tooltip("Built-in browser isn't available in this Qt build.", period=4000)
        return

    dlg = QDialog(mw)
    dlg.setWindowTitle("Backdrop Video — Find a Video or Stream")
    if seethrough.IS_MAC and seethrough.full_screen() and mw is not None:
        dlg.resize(min(980, max(640, mw.width() - 60)), min(680, max(440, mw.height() - 80)))
    else:
        dlg.resize(980, 680)

    from aqt.qt import QWidget as _QW
    safety_bar = _QW(dlg)
    safety_bar.setVisible(False)
    safety_bar.setStyleSheet("QWidget { background: rgba(245, 158, 11, 0.16); border: 1px solid rgba(245, 158, 11, 0.45); border-radius: 6px; padding: 2px 6px; }")
    safety_lay = QHBoxLayout(safety_bar)
    safety_lay.setContentsMargins(6, 3, 6, 3)
    safety_lbl = QLabel()
    safety_lbl.setStyleSheet("border: 0; background: transparent;")
    allow_popup_btn = QPushButton("Allow once")
    allow_popup_btn.setAutoDefault(False)
    allow_popup_btn.setVisible(False)
    dismiss_safety_btn = QPushButton("×")
    dismiss_safety_btn.setAutoDefault(False)
    dismiss_safety_btn.setFixedWidth(24)
    dismiss_safety_btn.setStyleSheet("border: 0; background: transparent; font-weight: 700;")
    safety_lay.addWidget(safety_lbl, 1)
    safety_lay.addWidget(allow_popup_btn)
    safety_lay.addWidget(dismiss_safety_btn)
    _pending_popup = [""]

    def show_blocked(msg: str, allow_url: str = "") -> None:
        _pending_popup[0] = allow_url if isinstance(allow_url, str) and allow_url.lower().startswith(("http://", "https://")) else ""
        safety_lbl.setText(msg)
        allow_popup_btn.setVisible(bool(_pending_popup[0]))
        safety_bar.setVisible(True)

    dismiss_safety_btn.clicked.connect(lambda: safety_bar.setVisible(False))

    def _allow_once() -> None:
        u = _pending_popup[0]
        _pending_popup[0] = ""
        safety_bar.setVisible(False)
        if u:
            open_tab(u, switch=True)

    allow_popup_btn.clicked.connect(_allow_once)

    tabs = QTabWidget(dlg)
    tabs.setTabsClosable(True)
    tabs.setMovable(True)
    tabs.setDocumentMode(True)

    def current_view():
        w = tabs.currentWidget()
        return w if isinstance(w, QWebEngineView) else None

    def _silence_view(v) -> None:
        if v is None:
            return
        try:
            v.page().runJavaScript("document.querySelectorAll('video,audio').forEach(m=>{try{m.pause();m.muted=true;}catch(e){}})")
        except Exception:
            pass

    def _tab_label(title: str, url: str = "") -> str:
        t = (title or "").strip()
        if not t and url:
            t = urlparse(url).hostname or url
        t = t or "New Tab"
        return (t[:22] + "…") if len(t) > 23 else t

    class _BrowsePage(QWebEnginePage):
        def acceptNavigationRequest(self, url, nav_type, is_main_frame):
            if is_main_frame:
                scheme = url.scheme().lower()
                if scheme not in ("http", "https", "about", "blob"):
                    show_blocked(f"Blocked navigation to unsupported link ({scheme})")
                    return False
                host = (url.host() or "").lower()
                if scheme in ("http", "https") and _is_ad_host(host):
                    show_blocked(f"Blocked navigation to {host}")
                    return False
            return super().acceptNavigationRequest(url, nav_type, is_main_frame)

    class _BrowseView(QWebEngineView):
        def __init__(self, parent=None):
            super().__init__(parent)
            prof = _browse_profile()
            page = _BrowsePage(prof, self) if prof is not None else _BrowsePage(self)
            self.setPage(page)
            try:
                page.featurePermissionRequested.connect(
                    lambda origin, feat: page.setFeaturePermission(
                        origin, feat, QWebEnginePage.PermissionPolicy.PermissionDeniedByUser
                    )
                )
            except Exception:
                pass
            if hasattr(page, "newWindowRequested"):
                def on_new_window(req, view_ref=self):
                    try:
                        req_url = req.requestedUrl().toString()
                        cur_url = view_ref.url().toString()
                        user_init = bool(req.isUserInitiated())
                        if _should_allow_popup(cur_url, req_url, user_init):
                            bg = req.destination() == QWebEnginePage.WebWindowType.WebBrowserBackgroundTab
                            nv = open_tab(None, switch=not bg)
                            req.openIn(nv.page())
                        else:
                            host = urlparse(req_url).hostname or req_url
                            if req_url.lower().startswith(("http://", "https://")):
                                show_blocked(f"Blocked pop-up to {host}", allow_url=req_url)
                            else:
                                show_blocked(f"Blocked pop-up ({urlparse(req_url).scheme or 'link'})")
                    except Exception:
                        pass

                page.newWindowRequested.connect(on_new_window)

        def createWindow(self, win_type):
            # Fallback only on older Qt without newWindowRequested.
            if hasattr(self.page(), "newWindowRequested"):
                return None
            if win_type == QWebEnginePage.WebWindowType.WebBrowserBackgroundTab:
                return open_tab(None, switch=False)
            if win_type == QWebEnginePage.WebWindowType.WebBrowserTab:
                return open_tab(None, switch=True)
            return None

    def open_tab(initial_url: str = None, switch: bool = True):
        v = _BrowseView(tabs)
        idx = tabs.addTab(v, _tab_label("", initial_url or ""))

        def on_url(u, view_ref=v):
            global _last_browse_url
            s = u.toString()
            if current_view() is view_ref:
                addr.setText(s)
            if s.startswith(("http://", "https://")):
                _last_browse_url = s
            ti = tabs.indexOf(view_ref)
            if ti >= 0 and not view_ref.title().strip():
                tabs.setTabText(ti, _tab_label("", s))
                tabs.setTabToolTip(ti, s)
            if view_ref is current_view():
                sync_buttons()

        def on_title(t, view_ref=v):
            ti = tabs.indexOf(view_ref)
            if ti >= 0:
                u = view_ref.url().toString()
                tabs.setTabText(ti, _tab_label(t, u))
                tabs.setTabToolTip(ti, f"{t}\n{u}" if u else t)

        v.urlChanged.connect(on_url)
        v.titleChanged.connect(on_title)
        if switch:
            tabs.setCurrentIndex(idx)
        if initial_url:
            v.setUrl(QUrl(initial_url))
            if switch:
                addr.setText(initial_url)
        return v

    def _new_tab_url() -> str:
        v = current_view()
        if v is not None:
            s = v.url().toString().strip()
            if s.startswith(("http://", "https://")):
                p = urlparse(s)
                if p.scheme and p.netloc:
                    return f"{p.scheme}://{p.netloc}/"
        return _browse_start_url()

    def close_tab(idx: int) -> None:
        v = tabs.widget(idx)
        if v is not None:
            _silence_view(v)
            try:
                v.setUrl(QUrl("about:blank"))
                v.deleteLater()
            except Exception:
                pass
        tabs.removeTab(idx)
        if tabs.count() == 0:
            open_tab(_browse_start_url(), switch=True)

    new_tab_b = QToolButton(tabs)
    new_tab_b.setText("+")
    new_tab_b.setToolTip("Open a new tab")
    new_tab_b.clicked.connect(lambda: open_tab(_new_tab_url(), switch=True))
    tabs.setCornerWidget(new_tab_b, Qt.Corner.TopRightCorner)
    tabs.tabCloseRequested.connect(close_tab)

    sites_bar = QHBoxLayout()
    sites_bar.addWidget(QLabel("Quick jump:"))
    quick_box = QHBoxLayout()
    sites_bar.addLayout(quick_box)

    def jump(u: str) -> None:
        safety_bar.setVisible(False)
        if current_view():
            current_view().setUrl(QUrl(u))

    def edit_quick(i: int, action: str) -> None:
        links = quick_links()
        if not 0 <= i < len(links):
            return
        if action == "remove":
            del links[i]
        else:
            name, ok = QInputDialog.getText(dlg, "Rename Quick Link", "Name:", text=links[i]["label"])
            if not ok or not name.strip():
                return
            links[i]["label"] = name.strip()[:40]
        save(quick_links=links)
        build_quick()

    def add_quick() -> None:
        v = current_view()
        u = v.url().toString() if v else ""
        if not u.lower().startswith(("http://", "https://")):
            tooltip("Open a website first, then add it as a quick link.", period=4000)
            return
        guess = (v.title() or urlparse(u).hostname or "Site").strip()[:40]
        name, ok = QInputDialog.getText(dlg, "Add Quick Link", f"Name for {urlparse(u).hostname}:", text=guess)
        if not ok or not name.strip():
            return
        links = [q for q in quick_links() if q["url"] != u] + [{"label": name.strip()[:40], "url": u}]
        save(quick_links=links[-MAX_QUICK:])
        build_quick()

    def build_quick() -> None:
        while quick_box.count():
            w = quick_box.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        for label, site_url in (("YouTube", "https://www.youtube.com"), ("Twitch", "https://www.twitch.tv"),
                                ("Spotify", "https://open.spotify.com"), ("Google", "https://www.google.com")):
            btn = QPushButton(label)
            btn.setAutoDefault(False)
            btn.clicked.connect(lambda _c=False, u=site_url: jump(u))
            quick_box.addWidget(btn)
        for i, q in enumerate(quick_links()):
            btn = QPushButton(q["label"])
            btn.setAutoDefault(False)
            btn.setToolTip(q["url"] + "\nRight-click to rename or remove")
            btn.clicked.connect(lambda _c=False, u=q["url"]: jump(u))
            btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

            def menu(pos, i=i, b=btn):
                m = QMenu(b)
                m.addAction("Rename…", lambda: edit_quick(i, "rename"))
                m.addAction("Remove", lambda: edit_quick(i, "remove"))
                m.exec(b.mapToGlobal(pos))
            btn.customContextMenuRequested.connect(menu)
            quick_box.addWidget(btn)
        if len(quick_links()) < MAX_QUICK:
            plus = QPushButton("+")
            plus.setFixedWidth(28)
            plus.setAutoDefault(False)
            plus.setToolTip("Add the page you're on as a quick link")
            plus.clicked.connect(add_quick)
            quick_box.addWidget(plus)

    build_quick()
    sites_bar.addStretch()
    stay_cb = QCheckBox("Stay signed in")
    stay_cb.setChecked(bool(conf().get("stay_signed_in")))
    stay_cb.setToolTip(
        "Keep your logins in this window after Anki closes.\n"
        "Kept only on this computer, in Anki's folder (not synced, never uploaded).\n"
        "Passwords aren't saved, only each site's 'keep me logged in' cookie.\n"
        "Anyone who uses your computer account could use these logins.")

    def on_stay(on: bool) -> None:
        save(stay_signed_in=bool(on))
        if not on and askUser("Also sign out of all sites and delete the saved logins?", parent=dlg):
            if _pane is not None and not _pane.closed and not _pane_open:
                _close_pane()
            forget_logins()
        v = current_view()
        u = v.url().toString() if v else ""
        if u.startswith(("http://", "https://")):  # reopen this page so the change applies right away
            old = tabs.currentIndex()
            open_tab(u, switch=True)
            close_tab(old)
        refresh()
        tooltip("You'll stay signed in to sites you log in to here." if on else "Logins in this window are forgotten when Anki closes.", period=4000)

    stay_cb.toggled.connect(on_stay)
    sites_bar.addWidget(stay_cb)
    nt_top = QPushButton("+ New Tab")
    nt_top.setAutoDefault(False)
    nt_top.clicked.connect(lambda: open_tab(_new_tab_url(), switch=True))
    sites_bar.addWidget(nt_top)

    bar = QHBoxLayout()
    back_b = QPushButton("←")
    fwd_b = QPushButton("→")
    rel_b = QPushButton("↻")
    for b in (back_b, fwd_b, rel_b):
        b.setFixedWidth(32)
        b.setAutoDefault(False)
    addr = QLineEdit()
    addr.setPlaceholderText("Search current site or paste a URL, then press Enter")
    go_b = QPushButton("Go")
    go_b.setAutoDefault(False)
    bar.addWidget(back_b)
    bar.addWidget(fwd_b)
    bar.addWidget(rel_b)
    bar.addWidget(addr, 1)
    bar.addWidget(go_b)

    status_lbl = QLabel()
    replace_b = QPushButton("Replace Current")
    replace_b.setAutoDefault(False)
    replace_b.setToolTip("Swap one playing stream for this page (or replace them all)")
    save_b = QPushButton("★ Favorite")
    save_b.setAutoDefault(False)
    save_b.setToolTip("Add or remove this page in Favorites")
    add_b = QPushButton()
    add_b.setAutoDefault(False)
    add_b.setStyleSheet("QPushButton { background: #3b82f6; color: #ffffff; font-weight: 600; padding: 5px 12px; border-radius: 6px; }"
                        "QPushButton:disabled { background: #6b7280; color: #e5e7eb; }")
    play_b = QPushButton("Play This Page")
    play_b.setAutoDefault(False)
    play_b.setDefault(False)
    play_b.setStyleSheet("QPushButton { background: #3b82f6; color: #ffffff; font-weight: 600; padding: 5px 12px; border-radius: 6px; }")

    # Made inside dlg: shown without a parent it is a window of its own for a moment, and in full screen macOS
    # gives that its own desktop and slides over to it and back.
    behind_b = QPushButton("Play behind Anki", dlg)
    behind_b.setAutoDefault(False)
    behind_b.setToolTip("Play this page in your browser, right behind Anki's see-through card screen.\n"
                        "For sites that won't play inside Anki (Netflix, Disney+, some music videos).")
    behind_b.setVisible(player_available())

    close_b = QPushButton("Close")
    close_b.setAutoDefault(False)
    close_b.setToolTip("Close (Esc)")
    close_b.clicked.connect(dlg.reject)
    close_b.setVisible(False)

    bottom_bar = QHBoxLayout()
    bottom_bar.addWidget(status_lbl)
    bottom_bar.addStretch()
    bottom_bar.addWidget(behind_b)
    bottom_bar.addWidget(replace_b)
    bottom_bar.addWidget(save_b)
    bottom_bar.addWidget(add_b)
    bottom_bar.addWidget(play_b)
    bottom_bar.addWidget(close_b)

    def sync_buttons() -> None:
        c = conf()
        cap = max_streams(c)
        n = len(active_urls(c)) if c["on"] else 0
        if n == 0:
            status_lbl.setText("Nothing playing yet")
            replace_b.setVisible(False)
            add_b.setVisible(False)
            play_b.setVisible(True)
        else:
            status_lbl.setText(f"Playing {n}/{cap} stream" + ("" if n == 1 else "s"))
            replace_b.setVisible(True)
            play_b.setVisible(False)
            add_b.setVisible(True)
            if n >= cap:
                add_b.setEnabled(False)
                add_b.setText(f"Multi-View Full ({cap}/{cap})")
            else:
                add_b.setEnabled(True)
                add_b.setText(f"+ Add to Backdrop ({n}/{cap})")
        cur_u, _ = _current_page_info()
        faved = bool(cur_u and is_favorite(cur_u, c))
        save_b.setText("★ Favorited" if faved else "☆ Favorite")

    lay = QVBoxLayout(dlg)
    lay.addLayout(sites_bar)
    lay.addLayout(bar)
    lay.addWidget(safety_bar)
    lay.addWidget(tabs, 1)
    lay.addLayout(bottom_bar)

    def go():
        v = current_view()
        txt = addr.text().strip()
        if not v or not txt:
            return
        safety_bar.setVisible(False)
        if txt.lower().startswith(("http://", "https://")):
            url = txt
        elif " " not in txt and "." in txt:
            url = "https://" + txt
        else:
            host = (v.url().host() or "").lower()
            q = quote_plus(txt)
            if "youtube.com" in host or "youtu.be" in host:
                url = f"https://www.youtube.com/results?search_query={q}"
            elif "twitch.tv" in host:
                url = f"https://www.twitch.tv/search?term={q}"
            elif "tiktok.com" in host:
                url = f"https://www.tiktok.com/search?q={q}"
            elif "kick.com" in host:
                url = f"https://kick.com/search?query={q}"
            elif "spotify.com" in host:
                url = f"https://open.spotify.com/search/{quote(txt)}"
            else:
                url = f"https://www.google.com/search?q={q}"
        v.setUrl(QUrl(url))

    def _current_page_info() -> tuple:
        v = current_view()
        if v is None:
            return "", ""
        url = v.url().toString().strip()
        if not url or not url.lower().startswith(("http://", "https://")):
            return "", ""
        return url, (v.title() or "").strip()

    def toggle_current_favorite() -> bool:
        url, title = _current_page_info()
        if not url:
            tooltip("Open a video or stream page first.", period=3000)
            return False
        now_fav = toggle_favorite(url, title)
        sync_buttons()
        refresh()
        tooltip("Added to Favorites ★" if now_fav else "Removed from Favorites", period=2500)
        return now_fav

    def _with_spotify_scrape(v, url: str, finish) -> None:
        if spotify.is_spotify(url):
            try:
                v.page().runJavaScript(
                    spotify.BROWSE_SCRAPE_JS,
                    lambda data: (spotify.remember_page_tracks(url, data), finish()),
                )
                return
            except Exception:
                pass
        finish()

    def pick(replace: bool):
        v = current_view()
        url, _ = _current_page_info()
        if not v or not url:
            return
        _silence_view(v)

        def finish():
            cap = max_streams(conf())
            if replace:
                play_url(url)
                refresh(ask_live=True)
                sync_buttons()
                if tabs.count() <= 1:
                    dlg.accept()
                else:
                    tooltip("Now playing this page in backdrop.", period=3000)
            elif add_url(url):
                refresh(ask_live=True, only_url=url)
                sync_buttons()
                tooltip(f"Added to backdrop ({len(active_urls())}/{cap})", period=3000)
            else:
                tooltip(f"Already playing {cap} videos (or this link is already active).", period=4000)

        _with_spotify_scrape(v, url, finish)

    def on_tab_changed(_idx: int) -> None:
        v = current_view()
        addr.setText(v.url().toString() if v is not None else "")
        sync_buttons()

    tabs.currentChanged.connect(on_tab_changed)
    back_b.clicked.connect(lambda: current_view() and current_view().back())
    fwd_b.clicked.connect(lambda: current_view() and current_view().forward())
    rel_b.clicked.connect(lambda: current_view() and current_view().reload())
    addr.returnPressed.connect(go)
    go_b.clicked.connect(go)
    play_b.clicked.connect(lambda: pick(True))

    def play_behind_page() -> None:
        v = current_view()
        url, _ = _current_page_info()
        if not v or not url:
            tooltip("Open the show's page first.", period=3000)
            return
        _silence_view(v)
        play_behind(url)
        dlg.accept()

    behind_b.clicked.connect(play_behind_page)
    def replace_menu() -> None:
        c = conf()
        cur = active_urls(c) if c["on"] else []
        if len(cur) < 2:
            pick(True)
            return
        m = QMenu(replace_b)
        for u in cur:
            name = _recent_title(c, u) or (urlparse(u).hostname or u)
            m.addAction(f"Replace “{name[:50]}”", lambda u=u: pick_replace(u))
        m.addSeparator()
        m.addAction("Replace all (play only this page)", lambda: pick(True))
        m.exec(replace_b.mapToGlobal(replace_b.rect().topLeft()))

    def pick_replace(old: str) -> None:
        v = current_view()
        url, _ = _current_page_info()
        if not v or not url:
            return
        _silence_view(v)

        def finish():
            if replace_url(old, url):
                refresh(ask_live=True, only_url=url)
                sync_buttons()
                tooltip("Swapped in this page; the other streams keep playing.", period=3000)
            else:
                tooltip("This page is already playing.", period=3000)

        _with_spotify_scrape(v, url, finish)

    replace_b.clicked.connect(replace_menu)
    add_b.clicked.connect(lambda: pick(False))
    save_b.clicked.connect(toggle_current_favorite)

    def cleanup(_res):
        global _browse, _last_browse_url
        v_cur = current_view()
        if v_cur is not None:
            s = v_cur.url().toString().strip()
            if s.startswith(("http://", "https://")):
                _last_browse_url = s
        _browse = None
        for i in range(tabs.count() - 1, -1, -1):
            w = tabs.widget(i)
            _silence_view(w)
            try:
                w.setUrl(QUrl("about:blank"))
                w.deleteLater()
            except Exception:
                pass

    dlg.finished.connect(cleanup)
    dlg._tabs = tabs
    dlg._open_tab = open_tab
    dlg._close_tab = close_tab
    dlg._sync_buttons = sync_buttons
    dlg._save_btn = save_b
    dlg._add_btn = add_b
    dlg._replace_btn = replace_b
    dlg._pick_replace = pick_replace
    dlg._play_btn = play_b
    dlg._close_btn = close_b
    dlg._toggle_favorite = toggle_current_favorite
    dlg._safety_bar = safety_bar
    dlg._allow_popup_btn = allow_popup_btn
    dlg._show_blocked = show_blocked
    open_tab(target or _browse_start_url(), switch=True)
    sync_buttons()
    _browse = dlg
    seethrough.present_dialog(dlg, on_sheet=dlg._close_btn.setVisible)


BRIDGE_JS = r"""
(function () {
  if (window.top === window || window.__bdBridge) return;
  window.__bdBridge = true;
  // The largest playing-size <video> on this website frame.
  const pick = () => {
    let best = null, area = 0;
    for (const v of document.querySelectorAll("video")) {
      const r = v.getBoundingClientRect(), a = r.width * r.height;
      if (a > area && v.readyState > 0) { best = v; area = a; }
    }
    return best;
  };
  // Break grid with 2+ videos: show only the video, on top of the website's own title, buttons and pause screens
  // (any site). It is lifted out of the page with a style the site can't override; the page is put back as it was
  // when the video is focused, so its own controls work there. A frame without a video lifts its largest frame,
  // where the video is.
  const MARK = "data-bd-solo", UP = "data-bd-solo-up";
  const css = `[${MARK}]{position:fixed!important;inset:0!important;top:0!important;left:0!important;width:100vw!important;
    height:100vh!important;max-width:none!important;max-height:none!important;margin:0!important;transform:none!important;
    z-index:2147483647!important;object-fit:contain!important;background:#000!important;visibility:visible!important;opacity:1!important}
    [${UP}]{z-index:2147483647!important;transform:none!important;filter:none!important;contain:none!important;
    will-change:auto!important;opacity:1!important;visibility:visible!important}`;
  const largestFrame = () => {
    let best = null, area = 0;
    for (const f of document.querySelectorAll("iframe")) {
      const r = f.getBoundingClientRect(), a = r.width * r.height;
      if (a > area) { best = f; area = a; }
    }
    return area > 2000 ? best : null;
  };
  const unmark = () => {
    for (const el of document.querySelectorAll(`[${MARK}],[${UP}]`)) { el.removeAttribute(MARK); el.removeAttribute(UP); }
  };
  const solo = (on) => {
    const st = document.getElementById("bd-solo-style");
    if (!on) { unmark(); if (st) st.remove(); return; }
    const el = pick() || largestFrame();
    if (!el) return;  // not loaded yet: the page asks again every second
    if (!el.hasAttribute(MARK)) {
      unmark();
      el.setAttribute(MARK, "");
      for (let a = el.parentElement; a && a !== document.documentElement; a = a.parentElement) a.setAttribute(UP, "");
    }
    if (!st) {
      const s = document.createElement("style");
      s.id = "bd-solo-style";
      s.textContent = css;
      (document.head || document.documentElement).appendChild(s);
    }
  };
  let peekK = "P";
  const hooked = new WeakSet();
  const hookVideo = (v) => {
    if (!v || hooked.has(v)) return;
    hooked.add(v);
    v.addEventListener("ended", () => {
      if (v === pick()) try { window.top.postMessage({ bdBridge: "ended" }, "*"); } catch (_) {}
    });
  };
  window.addEventListener("message", (e) => {
    const m = e.data;
    if (!m || typeof m !== "object" || typeof m.bdBridge !== "string" || m.bdBridge === "status" || m.bdBridge === "ended") return;
    for (const f of document.querySelectorAll("iframe")) {
      try { f.contentWindow && f.contentWindow.postMessage(m, "*"); } catch (_) {}
    }
    if (m.bdBridge === "config") {
      if (typeof m.peekKey === "string") peekK = m.peekKey;
      return;
    }
    if (m.bdBridge === "chrome") return solo(!m.show);
    const v = pick();
    if (!v) return;
    hookVideo(v);
    if (m.bdBridge === "seek" && isFinite(m.t) && isFinite(v.duration)) {
      v.currentTime = Math.max(0, Math.min(v.duration - 1, m.t));
    }
    if (m.bdBridge === "pause") v.pause();  // the website keeps showing that frame
    if (m.bdBridge === "volume" && isFinite(m.v)) { v.volume = Math.max(0, Math.min(1, m.v)); v.muted = m.v === 0; }
    if (m.bdBridge === "rate" && isFinite(m.r)) { v.playbackRate = Math.max(0.5, Math.min(2.0, m.r)); }
    if (m.bdBridge === "play") v.play().catch(() => {});
    try {
      window.top.postMessage({ bdBridge: "status", time: v.currentTime || 0,
        duration: isFinite(v.duration) ? v.duration : 0, live: v.duration === Infinity }, "*");
    } catch (_) {}
  });
  // Hold the configured peek key while this website has focus: pass it up to the card page (unless typing).
  const isPeekKey = (e) => {
    if (!peekK) return false;
    if (peekK === "`") return e.code === "Backquote" || e.key === "`";
    if (/^[A-Z]$/.test(peekK)) return e.code === "Key" + peekK || (e.key || "").toUpperCase() === peekK;
    if (/^[0-9]$/.test(peekK)) return e.code === "Digit" + peekK || e.key === peekK;
    return (e.key || "").toUpperCase() === peekK.toUpperCase() || e.code === peekK;
  };
  const typing = () => { const a = document.activeElement; return !!(a && a.closest && a.closest("input, textarea, select, [contenteditable]")); };
  const peekKey = (on) => (e) => {
    if (!isPeekKey(e) || typing() || (on && (e.repeat || e.shiftKey || e.ctrlKey || e.metaKey || e.altKey))) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    try { window.top.postMessage({ bdBridge: "peek", on: on }, "*"); } catch (_) {}
  };
  window.addEventListener("keydown", peekKey(true), true);
  window.addEventListener("keyup", peekKey(false), true);
  // Mouse or key activity over this website: tell the card page, which tucks break controls and site chrome away when idle.
  let lastMove = 0;
  const ping = (throttle) => () => {
    const now = Date.now();
    if (throttle && now - lastMove < 300) return;
    lastMove = now;
    try { window.top.postMessage({ bdBridge: "activity" }, "*"); } catch (_) {}
  };
  window.addEventListener("pointermove", ping(true), { capture: true, passive: true });
  window.addEventListener("pointerdown", ping(false), { capture: true, passive: true });
  window.addEventListener("keydown", ping(false), { capture: true, passive: true });
})();
"""


def _install_bridge() -> None:
    """Let the panel see and change the time of a video on any website shown as a backdrop (not only YouTube)."""
    web = getattr(mw, "web", None)
    if web is None or getattr(web, "_backdrop_bridge", False):
        return
    try:
        from aqt.qt import QWebEngineScript
        script = QWebEngineScript()
        script.setName("backdrop-bridge")
        script.setSourceCode(BRIDGE_JS)
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentReady)
        script.setWorldId(QWebEngineScript.ScriptWorldId.ApplicationWorld)
        script.setRunsOnSubFrames(True)
        web.page().scripts().insert(script)
        web._backdrop_bridge = True
    except Exception as e:  # noqa: BLE001  older Qt: seeking on websites just stays off
        print("Backdrop: website time bridge unavailable:", e)


_peek_filter = None


def _install_peek_filter() -> None:
    """Catch Hold-P even when focus sits on Anki's bottom answer bar or main window instead of mw.web."""
    global _peek_filter
    if _peek_filter is not None or not hasattr(mw.app, "installEventFilter"):
        return
    try:
        from aqt.qt import QEvent, QObject, QPlainTextEdit, QTextEdit
    except Exception:
        return

    class _PeekFilter(QObject):
        def __init__(self):
            super().__init__(mw)
            self._peeking = False

        @staticmethod
        def _in_widget(obj, target) -> bool:
            cur = obj
            while cur is not None:
                if cur is target:
                    return True
                # Some widgets store an attribute named `parent` (e.g. a Browser
                # instance), shadowing QObject.parent(); call Qt's method directly.
                try:
                    cur = QObject.parent(cur) if isinstance(cur, QObject) else None
                except Exception:
                    return False
            return False

        def eventFilter(self, obj, event):
            global _peek_locked
            t = event.type()
            if t == QEvent.Type.MouseButtonPress and mw.state in ("review", "overview") and quick_conf()["panel"]:
                bottom = getattr(mw, "bottomWeb", None)
                if bottom is not None and self._in_widget(obj, bottom):
                    apply({"panel": False})
                    mw.web.eval("window.backdrop && backdrop.closePanel()")
                return False
            if t == QEvent.Type.WindowDeactivate and self._peeking:
                self._peeking = False
                mw.web.eval("window.backdrop && backdrop.peekKey(false)")
                return False
            if t not in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
                return False
            fw = mw.app.focusWidget()
            if fw is not None and obj is not fw:
                return False  # process propagated key events once, on the focused widget
            if (t in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress) and _break_mode and mw.state == "review"
                    and not self._is_peek_key(event)):
                # A break on the card screen: Space, 1–4 and the other card keys (Anki's shortcuts, hence
                # ShortcutOverride) mustn't act on the hidden card. Esc ends the break; Ctrl/Cmd/Alt shortcuts still work.
                mods = event.modifiers() & ~(Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.KeypadModifier)
                typing = isinstance(fw, (QLineEdit, QTextEdit, QPlainTextEdit, QComboBox)) or (
                    self._in_widget(fw, mw.web) and _web_focus == "typing")
                if not mods and mw.app.activeWindow() is mw and not typing:
                    if t == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape and not event.isAutoRepeat():
                        exit_break()
                    event.accept()
                    return True
            if (t in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress)
                    and event.key() == Qt.Key.Key_Escape and _peek_locked
                    and mw.state in ("review", "overview") and _see_through() and mw.app.activeWindow() is mw):
                typing = isinstance(fw, (QLineEdit, QTextEdit, QPlainTextEdit, QComboBox)) or (
                    self._in_widget(fw, mw.web) and _web_focus == "typing")
                if not typing:
                    if t == QEvent.Type.KeyPress and not event.isAutoRepeat():
                        _peek_locked = False
                        mw.web.eval("window.backdrop && backdrop.peek(false)")
                    event.accept()
                    return True
            if t not in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease) or not self._is_peek_key(event):
                return False
            if _pane is not None and fw is not None and self._in_widget(fw, _pane):
                return False  # the page beside the card has the keys (typing there must reach it)
            in_web = self._in_widget(fw, mw.web)
            # Focus inside a backdrop website: the key would go to that site, so Python handles P and keeps it from the site.
            swallow = in_web and _web_focus == "frame" and mw.state in ("review", "overview") and quick_conf()["on"]
            if event.isAutoRepeat():
                return swallow
            if t == QEvent.Type.KeyRelease:
                if self._peeking:
                    self._peeking = False
                    mw.web.eval("window.backdrop && backdrop.peekKey(false)")
                return swallow
            if event.modifiers() not in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.KeypadModifier):
                return False
            if mw.state not in ("review", "overview") or not _see_through() or mw.app.activeWindow() is not mw:
                return False
            if isinstance(fw, (QLineEdit, QTextEdit, QPlainTextEdit, QComboBox)):
                return False
            if in_web and _web_focus != "frame":
                return False  # the card page itself handles P (and knows when a text box is focused)
            self._peeking = True
            mw.web.eval("window.backdrop && backdrop.peekKey(true)")
            return swallow

        @staticmethod
        def _is_peek_key(event) -> bool:
            pk = _norm_peek_key(quick_conf().get("peek_key", "P"))
            if not pk:
                return False
            if pk == "P":
                if event.key() == Qt.Key.Key_P:
                    return True
                try:  # other keyboard layouts: the physical P key
                    native = event.nativeVirtualKey()
                except Exception:  # noqa: BLE001
                    return False
                return (sys.platform == "darwin" and native == 35) or (sys.platform == "win32" and native == 0x50)
            punct_map = {
                "`": Qt.Key.Key_QuoteLeft, "-": Qt.Key.Key_Minus, "=": Qt.Key.Key_Equal,
                "[": Qt.Key.Key_BracketLeft, "]": Qt.Key.Key_BracketRight, "\\": Qt.Key.Key_Backslash,
                ";": Qt.Key.Key_Semicolon, "'": Qt.Key.Key_Apostrophe, ",": Qt.Key.Key_Comma,
                ".": Qt.Key.Key_Period, "/": Qt.Key.Key_Slash,
            }
            qt_k = punct_map.get(pk) or getattr(Qt.Key, f"Key_{pk}", None)
            if qt_k is not None and event.key() == qt_k:
                return True
            try:
                return (event.text() or "").strip().upper() == pk
            except Exception:
                return False

    _peek_filter = _PeekFilter()
    mw.app.installEventFilter(_peek_filter)


_install_peek_filter()
_install_bridge()
gui_hooks.main_window_did_init.append(_install_bridge)
action = mw.form.menuTools.addAction("Backdrop Video…")
action.setShortcut(_norm_shortcut(conf().get("dialog_shortcut"), "Ctrl+Shift+B") or "")
action.triggered.connect(open_dialog)
side_action = None
try:
    from aqt.qt import QAction
    side_action = QAction("Toggle Side Browser", mw)
    side_action.setShortcut(_norm_shortcut(conf().get("side_browser_shortcut"), "Ctrl+Shift+S") or "")
    side_action.triggered.connect(lambda _c=False: toggle_side_browser())
    if hasattr(mw, "addAction"):
        mw.addAction(side_action)
except Exception:
    side_action = None
mw.addonManager.setConfigAction(__name__, open_dialog)
gui_hooks.webview_will_set_content.append(on_set_content)
gui_hooks.reviewer_did_show_question.append(lambda _card: allow_autoplay())
gui_hooks.webview_did_receive_js_message.append(on_js_message)
gui_hooks.state_will_change.append(on_state_will_change)
gui_hooks.profile_will_close.append(on_profile_will_close)
gui_hooks.profile_did_open.append(on_profile_did_open)
if hasattr(gui_hooks, "theme_did_change"):
    gui_hooks.theme_did_change.append(lambda: mw.progress.single_shot(0, seethrough.reclear, False))
if hasattr(mw, "app") and hasattr(mw.app, "aboutToQuit"):
    mw.app.aboutToQuit.connect(live.stop_all)
gui_hooks.av_player_will_play.append(lambda _tag: duck(True))
gui_hooks.av_player_did_end_playing.append(lambda _player: duck(False))
