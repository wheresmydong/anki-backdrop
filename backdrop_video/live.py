"""Live streams: YouTube and Twitch send live video only as H.264, which Anki's browser can't play.
yt-dlp finds the stream, Anki's own mpv converts it (WebM, or MP4 on Windows), and a local server hands it to the backdrop."""

import atexit
import hashlib
import os
import platform
import re
import secrets
import shutil
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
import zipimport
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs
from urllib.parse import urlparse as _urlparse

HELPER_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp"  # official pure-Python build


def urlparse(url):
    """urllib's urlparse, but a malformed link ("http://[x") counts as an empty one instead of an error."""
    try:
        return _urlparse(url)
    except ValueError:
        return _urlparse("")


_codec_help = None  # cached (video_help, audio_help) from mpv
NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0  # no console window flashing on Windows
QUALITY_HEIGHT = {"360": 360, "480": 480, "720": 720, "1080": 1080, "1440": 1440, "2160": 2160}
BITRATE_VPX = {360: "600k", 480: "900k", 720: "1800k", 1080: "3200k", 1440: "5500k", 2160: "8500k"}
BITRATE_AV1 = {360: "600k", 480: "900k", 720: "1500k", 1080: "2500k", 1440: "4200k", 2160: "6500k"}

_lock = threading.Lock()
_dl_lock = threading.Lock()
_server = None
_token = secrets.token_hex(8)  # other local web pages can't guess the stream address
_links = {}  # page link -> stream id; a fresh id per lookup, so a retry reloads the player
_streams = {}  # stream id -> (video url, audio url or None, http headers dict)
_fps = {}  # page link -> detected/effective integer fps
_procs = set()  # running converters; mpv outlives Anki unless stopped
_album = {}  # page link -> {"items": [(video, audio, headers, fps, length)], "q", "fps_cap"} for albums
_album_pos = {}  # page link -> which album video plays (kept when the link is looked up again)
_album_order = {}  # album link -> its videos in play order, when not their own order (shuffled, or you moved some)
_album_shuffled = set()  # album links with shuffle on
_meta = {}  # page link -> {"vod": bool, "duration": float}; vod = a normal video (can seek), not a live stream
STALL_SECONDS = 15  # a converter that sends nothing this long is stuck (see _Handler)
LIVE_TTL, OTHER_TTL, ERR_TTL = 180, 86400, 60  # seconds a live/offline, confirmed non-stream, or transient error answer is kept
_status = {}  # page link -> (status, checked at, ttl); status "live", "offline" or "" (not a stream / unknown)
OFFLINE_ERROR = re.compile(
    r"offline|not (currently )?live|no longer live|isn't live|is not live|has ended|stream (has )?ended|"
    r"will begin|starts in|scheduled|is private|password|not online", re.I)


@atexit.register
def stop_all() -> None:
    with _lock:
        procs = list(_procs)
    for proc in procs:
        try:
            proc.kill()
        except OSError:
            pass


def helper_path(folder: str) -> str:
    return os.path.join(folder, "user_files", "yt-dlp.zip")


def _import_yt_dlp(folder: str):
    path = helper_path(folder)
    with _dl_lock:
        if path not in sys.path:
            sys.path.insert(0, path)
        import yt_dlp
        return yt_dlp


def download_helper(folder: str, if_missing: bool = False) -> None:
    """Fetch yt-dlp once into the add-on's user_files (kept across add-on updates)."""
    path = helper_path(folder)
    with _dl_lock:
        if if_missing and os.path.exists(path):
            return
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with urllib.request.urlopen(HELPER_URL, timeout=60) as r, open(path + ".part", "wb") as f:
            shutil.copyfileobj(r, f)
        if not zipfile.is_zipfile(path + ".part"):  # the connection dropped partway: keep what was there before
            os.remove(path + ".part")
            raise RuntimeError("incomplete download")
        os.replace(path + ".part", path)
        # Clear all cached yt_dlp submodules and zipimport cache so a mid-session update reloads cleanly.
        for mod in [k for k in sys.modules if k == "yt_dlp" or k.startswith("yt_dlp.")]:
            sys.modules.pop(mod, None)
        zipimport._zip_directory_cache.pop(path, None)


BROWSER_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"


def refuses_framing(headers) -> bool:
    """Whether response headers forbid showing the page inside another page (Anki's backdrop is one)."""
    xfo = (headers.get("X-Frame-Options") or "").strip().lower()
    if xfo.startswith(("deny", "sameorigin", "allow-from")):
        return True
    for csp in headers.get_all("Content-Security-Policy") or []:
        for rule in csp.split(";"):
            words = rule.split()
            if words and words[0].lower() == "frame-ancestors" and "*" not in words[1:]:
                return True  # a list of allowed sites never includes Anki's local page
    return False


def frame_refused(url: str) -> bool:
    """Ask the site once (headers only matter) whether it can be shown inside Anki. Unknown counts as allowed."""
    req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA, "Accept": "text/html,*/*"})
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            return refuses_framing(r.headers)
    except urllib.error.HTTPError as e:
        return refuses_framing(e.headers)
    except Exception:  # noqa: BLE001  offline, bad certificate, timeout: let the page try
        return False


# ---- YouTube, played directly ----------------------------------------------------------------------------
# YouTube's own player stops every video after ~43 s inside Anki's browser (it reports ump.spsrejectfailure,
# measured 2026-12-09 on Qt 6.8 / Chrome 122). yt-dlp finds the same video as separate VP9 video and Opus audio
# files, which Anki's browser plays natively (hardware decoding, ~30% of one core even at 4K): no converter.
YT_VIDEO_ID = re.compile(r"(?i:youtu\.be/|/embed/|/shorts/|/live/|[?&]v=)([\w-]{11})")
YT_AUTO_HEIGHT = 1080  # one video on Auto (measured: 720p, 1080p and 4K cost the same; the blur hides the rest)
YT_MULTI_HEIGHT = 720  # Auto with 2+ videos
UP_NEXT_MEMORY = 15
_ytd = {}  # page link -> {"video", "audio", "height", "duration", "vid", "title", "at", "one"?} ("one": see _yt_serve)
YT_REPEATS = 15  # at most this many repeated lookups in 10 minutes, for all videos together
_yt_repeats = []  # when they were
YT_TRIES = 5  # about 1 YouTube answer in 4 has links cut off after a minute (see _yt_link_ok): ask again this often
_yt_lists = {}  # page link -> {"ids", "titles", "order", "pos", "radio", "shuffle"} for YouTube playlists and Mixes
_yt_history = {}  # page link -> recently played video ids, so Up next doesn't bounce between two videos
_yt_recent = []  # rolling global memory of last UP_NEXT_MEMORY watched YouTube IDs (stops A -> B -> A loops)
_up_next = {}  # (video id, creator first?) -> (next video id, title)
_from_creator = set()  # _up_next keys whose pick is one of the creator's end-screen videos (sign-in doesn't matter)
_up_next_fallback = set()  # _up_next keys chosen as least-recently-watched when all candidates were already in skip
_bili_up_next = {}  # (bvid, part) -> (next_url, next_title)
_bili_recent = []  # rolling global memory of last UP_NEXT_MEMORY watched Bilibili BV IDs
_dd = {}  # page link -> {"video", "audio", "aconv", "height", "duration"}: a website's video Anki plays itself
_relays = {}  # relay id -> (file url, http headers): passed through the local server (sites that check headers)
_auds = {}  # audio id -> (file url, http headers): sound only, converted to Opus (Anki's browser has no AAC)
_audio_links = {}  # page link -> audio id for standalone audio streams (e.g. Spotify web tracks)
_no_direct = set()  # links whose direct files failed: the full converter plays them
_yt_cookie = ""  # your YouTube login from Backdrop's Browse window ("Stay signed in"), sent only to youtube.com
_yt_signed_in = False


def set_youtube_login(cookie_header: str, signed_in: bool) -> None:
    """Use this YouTube login (a Cookie header) when reading Up next, so YouTube's suggestions are picked for you."""
    global _yt_cookie, _yt_signed_in
    with _lock:
        if bool(signed_in) != _yt_signed_in:
            _up_next.clear()  # picked for someone else: look again
        _yt_cookie, _yt_signed_in = cookie_header if signed_in else "", bool(signed_in)


def youtube_signed_in() -> bool:
    return _yt_signed_in


def is_youtube(link: str) -> bool:
    host = (urlparse(link if "://" in (link or "") else f"https://{link}").hostname or "").lower()
    return host in ("youtu.be", "youtube.com") or host.endswith((".youtube.com", ".youtube-nocookie.com"))


def youtube_id(link: str) -> str:
    m = YT_VIDEO_ID.search(link or "") if is_youtube(link) else None
    return m.group(1) if m else ""


def youtube_height(quality: str, stream_count: int = 1) -> int:
    """Highest picture height to ask YouTube for. "2160" is Max: the video's own best, never above it."""
    q = str(quality)
    if q == "2160":
        return 4320
    if q in QUALITY_HEIGHT:
        return QUALITY_HEIGHT[q]
    return YT_MULTI_HEIGHT if stream_count >= 2 else YT_AUTO_HEIGHT


def youtube_format(height: int) -> str:
    # VP9 only: Anki's browser has no H.264, and AV1 would be decoded without the GPU.
    # The last "b*" is never played: without it yt-dlp stops at "format not available" before saying a link is live.
    return (f"bv*[vcodec^=vp9][height<={height}]+ba[acodec=opus]/bv*[vcodec^=vp09][height<={height}]+ba[acodec=opus]"
            "/b*")


def reachable(link: str) -> bool:
    """Whether this link's site can be reached at all (False: offline). Slow: network."""
    host = urlparse(link if "://" in (link or "") else f"https://{link}").hostname
    if not host:
        return True
    try:
        socket.create_connection((host, 443), timeout=5).close()
        return True
    except OSError:
        return False


def _yt_link_ok(url: str) -> bool:
    """False when YouTube only serves the first minute of this link: it then refuses a request for the whole file at once
    (measured 2026-12-23: 37 of 37 lookups told apart, ~0.05 s). Whether a link is cut is luck, drawn per lookup."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"Range": "bytes=0-"}), timeout=8):
            return True
    except urllib.error.HTTPError as e:
        return e.code != 403
    except OSError:
        return True  # offline or slow says nothing about the link


def _yt_may_repeat() -> bool:
    """One more repeated lookup? YouTube starts asking "are you a bot?" when there are too many, so they are limited
    however bad its links get (a normal evening needs one now and then)."""
    now = time.time()
    with _lock:
        _yt_repeats[:] = [t for t in _yt_repeats if now - t < 600]
        if len(_yt_repeats) >= YT_REPEATS:
            return False
        _yt_repeats.append(now)
    return True


def _yt_resolve_id(folder: str, vid: str, height: int) -> dict:
    """A video's direct files, asked for again while YouTube hands out links that stop after a minute."""
    for _ in range(YT_TRIES):
        got = _yt_lookup(folder, vid, height)
        if _yt_link_ok(got["audio"]) or not _yt_may_repeat():
            break
    return got  # after YT_TRIES cut ones: its first minute still plays, then the page asks for new links


def _yt_lookup(folder: str, vid: str, height: int) -> dict:
    yt_dlp = _import_yt_dlp(folder)
    log = _Silent()
    opts = {"quiet": True, "no_warnings": True, "noplaylist": True, "format": youtube_format(height), "logger": log,
            "socket_timeout": 20}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"https://www.youtube.com/watch?v={vid}", download=False)
    if not isinstance(info, dict):
        raise RuntimeError(log.last_error or "no-stream")
    if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
        raise RuntimeError("live")  # live streams come only as H.264: the converter plays them
    parts = info.get("requested_formats") or []
    if len(parts) != 2 or not all(isinstance(p, dict) and WEB_LINK.match(p.get("url") or "") for p in parts):
        raise RuntimeError("no-vp9")
    video, audio = parts
    return {"video": video["url"], "audio": audio["url"], "height": int(video.get("height") or 0),
            "vcodec": str(video.get("vcodec") or ""), "want": height, "files": [_yt_file(p) for p in parts],
            "webm": all(p.get("ext") == "webm" for p in parts),
            "duration": float(info.get("duration") or 0), "vid": vid, "title": info.get("title") or "", "at": time.time()}


def _yt_flat_list(folder: str, link: str) -> tuple:
    """(ids, titles) of a YouTube playlist or Mix, in YouTube's order."""
    yt_dlp = _import_yt_dlp(folder)
    pl_id, _ = _yt_playlist_info(link)
    opts = {"quiet": True, "no_warnings": True, "noplaylist": False, "extract_flat": "in_playlist", "ignoreerrors": True,
            "playlistend": 50 if pl_id.startswith("RD") else 200, "logger": _Silent(), "socket_timeout": 20}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(link, download=False)
    ids, titles = [], []
    for e in (info.get("entries") or []) if isinstance(info, dict) else []:
        if not isinstance(e, dict) or e.get("title") in ("[Private video]", "[Deleted video]"):
            continue
        eid = e.get("id") if isinstance(e.get("id"), str) and re.fullmatch(r"[\w-]{11}", e.get("id")) else ""
        if eid and eid not in ids:
            ids.append(eid)
            titles.append(e.get("title") or "")
    return ids, titles


def _shuffled(n: int, first: int = None) -> list:
    import random
    order = list(range(n))
    random.shuffle(order)
    if first is not None and first in order:
        order.remove(first)
        order.insert(0, first)
    return order


def _yt_file(part: dict) -> tuple:
    """What stays the same when YouTube hands out a new link to the same file (its format, size and version)."""
    q = parse_qs(urlparse(part["url"]).query)
    return (str(part.get("format_id")), q.get("clen", [""])[0], q.get("lmt", [""])[0])


def _yt_serve(got: dict) -> None:
    """Local addresses for the picture and sound files, so the page can read both and feed them to one player
    (YouTube doesn't let other pages read its files). Call with _lock held."""
    if not got.get("webm"):
        return
    base = f"http://127.0.0.1:{_server.server_port}/{_token}/relay"
    one = {"vcodec": got["vcodec"]}
    for part in ("video", "audio"):
        rid = "yt" + secrets.token_hex(6)
        _relays[rid] = (got[part], {})
        one[part] = f"{base}/{rid}"
    got["one"] = one


def _yt_drop(link: str) -> None:
    """Forget a link's files. Call with _lock held."""
    _drop_files((_ytd.pop(link, None) or {}).get("one"))


def yt_renew(folder: str, link: str) -> bool:
    """New links to the same files behind the same local addresses, so a playing video never notices. Slow: network."""
    old = yt_direct(link)
    if not old.get("one"):
        return False
    if not _yt_may_repeat():
        raise RuntimeError("too many lookups")  # the page's watchdog takes over (YouTube's own player)
    got = _yt_resolve_id(folder, old["vid"], old["want"])
    with _lock:
        now = _ytd.get(link)
        if not now or now.get("one") != old["one"]:
            return True  # it moved on to another video meanwhile
        if got["files"] != old["files"]:
            return False
        for part in ("video", "audio"):
            _relays[old["one"][part].rsplit("/", 1)[-1]] = (got[part], {})
            now[part] = got[part]
        now["at"] = got["at"]
    return True


def yt_resolve(folder: str, link: str, quality: str = "auto", stream_count: int = 1, shuffle: bool = False,
               start_pos: int = None) -> str:
    """Find the direct VP9 + Opus files for a YouTube link (a playlist plays its current video). Slow: network.
    Returns the title. Raises RuntimeError("live") for live streams, others when YouTube won't give the files."""
    height = youtube_height(quality, stream_count)
    pl_id, vid = _yt_playlist_info(link)
    if pl_id:
        with _lock:
            known = _yt_lists.get(link)
        if not known:
            ids, titles = _yt_flat_list(folder, link)
            if not ids:
                raise RuntimeError("no-stream")
            if shuffle:
                order, pos = _shuffled(len(ids)), 0  # a fresh order, starting anywhere
            else:
                order = list(range(len(ids)))
                pos = ids.index(vid) if vid in ids else (start_pos or 0) % len(ids)
            known = {"ids": ids, "titles": titles, "order": order, "pos": pos, "radio": pl_id.startswith("RD"),
                     "shuffle": bool(shuffle)}
            with _lock:
                _yt_lists[link] = known
        # Skip up to 5 videos that won't play (private, members-only, region-locked).
        last = None
        for _ in range(min(5, len(known["ids"]))):
            with _lock:
                idx = known["order"][known["pos"] % len(known["order"])]
            try:
                got = _yt_resolve_id(folder, known["ids"][idx], height)
                break
            except RuntimeError as e:
                last = e
                if str(e) == "live":
                    raise
                with _lock:
                    known["pos"] = (known["pos"] + 1) % len(known["order"])
        else:
            raise last or RuntimeError("no-stream")
        title = got["title"]
    else:
        vid = vid or youtube_id(link)
        if not vid:
            raise RuntimeError("no-stream")
        got = _yt_resolve_id(folder, vid, height)
        title = got["title"]
    if got.get("webm"):
        _server_port()  # started before taking the lock
    with _lock:
        _yt_drop(link)
        _yt_serve(got)
        _ytd[link] = got
        hist = _yt_history.setdefault(link, [])
        if not hist or hist[-1] != got["vid"]:
            hist.append(got["vid"])
            del hist[:-30]
    note_yt_played(got["vid"])
    return title


def note_yt_played(link_or_id: str) -> None:
    """Remember this YouTube video in rolling memory so Up next won't circle back to it."""
    if not isinstance(link_or_id, str) or not link_or_id.strip():
        return
    vid = link_or_id.strip() if re.fullmatch(r"[\w-]{11}", link_or_id.strip()) else youtube_id(link_or_id)
    if not vid:
        return
    with _lock:
        if vid in _yt_recent:
            _yt_recent.remove(vid)
        _yt_recent.append(vid)
        if len(_yt_recent) > UP_NEXT_MEMORY:
            del _yt_recent[:-UP_NEXT_MEMORY]
        for k in [k for k in _up_next_fallback if _up_next.get(k, ("",))[0] == vid]:
            _up_next_fallback.discard(k)


def yt_recent() -> list:
    with _lock:
        return list(_yt_recent)


def seed_yt_recent(ids) -> None:
    """Seed rolling memory from saved config IDs, keeping any IDs already recorded this session newest."""
    if not isinstance(ids, list):
        return
    valid = [x.strip() for x in ids if isinstance(x, str) and re.fullmatch(r"[\w-]{11}", x.strip())]
    if not valid:
        return
    with _lock:
        merged = []
        for x in valid + list(_yt_recent):
            if x in merged:
                merged.remove(x)
            merged.append(x)
        _yt_recent[:] = merged[-UP_NEXT_MEMORY:]


def yt_direct(link: str) -> dict:
    with _lock:
        d = _ytd.get(link)
    return dict(d) if d else {}


def yt_forget(link: str, keep_list: bool = True) -> None:
    with _lock:
        _yt_drop(link)
        if not keep_list:
            _yt_lists.pop(link, None)


def yt_list(link: str) -> dict:
    """{"index", "count", "next_title", "at_end", "shuffle", "radio"} for a YouTube playlist link; else {}."""
    with _lock:
        a = _yt_lists.get(link)
        if not a:
            return {}
        n = len(a["order"])
        pos = a["pos"] % n
        nxt = a["order"][(pos + 1) % n]
        return {"index": pos, "count": n, "next_title": a["titles"][nxt] if nxt < len(a["titles"]) else "",
                "at_end": pos >= n - 1 and not a["radio"], "shuffle": a["shuffle"], "radio": a["radio"]}


def yt_list_step(link: str, step: int) -> bool:
    """Move a YouTube playlist to the video `step` away in its play order (wrapping). The caller resolves it."""
    with _lock:
        a = _yt_lists.get(link)
        if not a:
            return False
        a["pos"] = (a["pos"] + int(step)) % len(a["order"])
        _yt_drop(link)
    return True


def yt_set_shuffle(link: str, on: bool) -> bool:
    """Shuffle on: the rest of the playlist in a new random order after the current video. Off: YouTube's order."""
    with _lock:
        a = _yt_lists.get(link)
        if not a:
            return False
        cur = a["order"][a["pos"] % len(a["order"])]
        a["order"] = _shuffled(len(a["ids"]), first=cur) if on else list(range(len(a["ids"])))
        a["pos"] = 0 if on else cur
        a["shuffle"] = bool(on)
    return True


def yt_list_upcoming(link: str, limit: int = 40) -> list:
    """Return upcoming videos after the active video in a YouTube playlist."""
    with _lock:
        a = _yt_lists.get(link)
        if not a or not a.get("order"):
            return []
        order = a["order"]
        titles = a.get("titles") or []
        ids = a.get("ids") or []
        n = len(order)
        pos = a["pos"] % n
        out = []
        for rel, idx in enumerate(order[pos + 1: pos + 1 + max(0, int(limit))]):
            t = titles[idx] if idx < len(titles) else ""
            out.append({"index": rel, "title": t or (ids[idx] if idx < len(ids) else "")})
        return out


def yt_list_move(link: str, from_rel: int, to_rel: int) -> bool:
    """Move an upcoming video inside a YouTube playlist queue."""
    with _lock:
        a = _yt_lists.get(link)
        if not a or not a.get("order"):
            return False
        order = a["order"]
        base = (a["pos"] % len(order)) + 1
        up_len = len(order) - base
        if not (0 <= from_rel < up_len and 0 <= to_rel < up_len) or from_rel == to_rel:
            return False
        item = order.pop(base + from_rel)
        order.insert(base + to_rel, item)
        return True


def yt_list_remove(link: str, rel: int) -> bool:
    """Remove an upcoming video from a YouTube playlist queue."""
    with _lock:
        a = _yt_lists.get(link)
        if not a or not a.get("order"):
            return False
        order = a["order"]
        base = (a["pos"] % len(order)) + 1
        pos = base + rel
        if not (base <= pos < len(order)):
            return False
        order.pop(pos)
        return True


def yt_list_jump(link: str, rel: int) -> bool:
    """Jump directly to an upcoming video in a YouTube playlist."""
    with _lock:
        a = _yt_lists.get(link)
        if not a or not a.get("order"):
            return False
        order = a["order"]
        base = (a["pos"] % len(order)) + 1
        pos = base + int(rel)
        if not (base <= pos < len(order)):
            return False
        a["pos"] = pos
        _yt_drop(link)
        return True


def _end_screen(html: str) -> list:
    """The video cards the creator put at the end of their video, in order: [(video id, title)]."""
    import json
    m = re.search(r"var ytInitialPlayerResponse = (\{.*?\});(?:var |</script>)", html, re.S)
    try:
        pr = json.loads(m.group(1)) if m else {}
    except ValueError:
        return []
    out = []
    for e in ((pr.get("endscreen") or {}).get("endscreenRenderer") or {}).get("elements") or []:
        r = (e or {}).get("endscreenElementRenderer") or {}
        v = ((r.get("endpoint") or {}).get("watchEndpoint") or {}).get("videoId")
        if r.get("style") != "VIDEO" or not isinstance(v, str) or not re.fullmatch(r"[\w-]{11}", v):
            continue  # playlists, channels, links: not a video to play
        t = r.get("title") or {}
        title = t.get("simpleText") or "".join(str(x.get("text", "")) for x in t.get("runs") or [] if isinstance(x, dict))
        out.append((v, str(title)[:200]))
    return out


def _watch_page_next(vid: str, skip: set, creator: bool = True, recent_order: list = None) -> tuple:
    """What plays after a video, read from its watch page. creator: the first of the creator's own end-screen
    videos not played lately (fixed choices that keep the mood), else YouTube's autoplay pick (personal, and it
    can change between page loads), else the first related video not played lately. If every candidate was
    played lately, falls back to the least-recently-watched candidate != vid in the same single fetch.
    Returns (id, title[, True][, fallback]) or ("", "")."""
    with _lock:
        cookie = _yt_cookie or "CONSENT=YES+1"  # signed in: your own Up next, as in your browser
    req = urllib.request.Request(f"https://www.youtube.com/watch?v={vid}",
                                 headers={"User-Agent": BROWSER_UA, "Accept-Language": "en-US,en;q=0.9",
                                          "Cookie": cookie})
    with urllib.request.urlopen(req, timeout=15) as r:
        html = r.read().decode("utf-8", "replace")
    end_picks = [(v, title) for v, title in _end_screen(html) if v != vid] if creator else []
    for v, title in end_picks:
        if v not in skip:
            return v, title or _yt_title(v), True
    m = re.search(r"var ytInitialData = (\{.*?\});</script>", html, re.S)
    data = {}
    if m:
        import json
        try:
            parsed = json.loads(m.group(1))
            if isinstance(parsed, dict):
                data = parsed
        except ValueError:
            data = {}
    two = (data.get("contents") or {}).get("twoColumnWatchNextResults") or {}
    picks = []
    try:
        auto = two["autoplay"]["autoplay"]["sets"][0]["autoplayVideo"]["watchEndpoint"]["videoId"]
        if isinstance(auto, str) and re.fullmatch(r"[\w-]{11}", auto):
            picks.append(auto)
    except (KeyError, IndexError, TypeError):
        pass
    titles = {}

    def text(t):
        if isinstance(t, dict):
            if "simpleText" in t or "content" in t:
                return str(t.get("simpleText") or t.get("content") or "")
            return "".join(str(r.get("text", "")) for r in t.get("runs") or [] if isinstance(r, dict))
        return ""

    def walk(o):  # each related video: its id and the title next to it (never a neighbour's)
        if isinstance(o, dict):
            vid_ = o.get("videoId") or (o.get("contentId") if o.get("contentType") in (None, "LOCKUP_CONTENT_TYPE_VIDEO") else None)
            if isinstance(vid_, str) and re.fullmatch(r"[\w-]{11}", vid_):
                if vid_ not in picks:
                    picks.append(vid_)
                meta = ((o.get("metadata") or {}).get("lockupMetadataViewModel") or {}).get("title")
                title = text(o.get("title")) or text(meta)
                if title:
                    titles.setdefault(vid_, title[:200])
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(two.get("secondaryResults") or {})
    for p in picks:
        if p != vid and p not in skip:
            return p, titles.get(p) or _yt_title(p)
    # Single-fetch fallback: all candidates are in skip — pick the least-recently-watched candidate != vid.
    cands, seen_c = [], set()
    for v, title in end_picks:
        if v not in seen_c:
            seen_c.add(v)
            cands.append((v, title, True))
    for p in picks:
        if p != vid and p not in seen_c:
            seen_c.add(p)
            cands.append((p, titles.get(p) or "", False))
    if cands:
        order = list(recent_order or [])
        cid, title, is_creator = min(cands, key=lambda c: order.index(c[0]) if c[0] in order else -1)
        return (cid, title or _yt_title(cid), True, True) if is_creator else (cid, title or _yt_title(cid), False, True)
    return "", ""


def _yt_title(vid: str) -> str:
    """A video's title from YouTube's oEmbed (the autoplay pick often has none on the watch page)."""
    try:
        req = urllib.request.Request("https://www.youtube.com/oembed?format=json&url=https://www.youtube.com/watch%3Fv%3D" + vid,
                                     headers={"User-Agent": BROWSER_UA})
        with urllib.request.urlopen(req, timeout=10) as r:
            import json
            return str(json.loads(r.read().decode("utf-8", "replace")).get("title") or "")[:200]
    except Exception:
        return ""


def yt_up_next(link: str, creator: bool = True) -> tuple:
    """(video id, title) to play after this link's current video (see _watch_page_next); cached per video.
    Slow: network."""
    with _lock:
        d = _ytd.get(link)
        vid = d["vid"] if d else youtube_id(link)
        if vid:
            if vid in _yt_recent:
                _yt_recent.remove(vid)
            _yt_recent.append(vid)
            if len(_yt_recent) > UP_NEXT_MEMORY:
                del _yt_recent[:-UP_NEXT_MEMORY]
        hit = _up_next.get((vid, creator))
        order = list(_yt_recent)
        skip = set(order) | set(_yt_history.get(link, [])) | ({vid} if vid else set())
        is_fb = (vid, creator) in _up_next_fallback
    if not vid:
        return "", ""
    if hit and (hit[0] not in skip or (is_fb and hit[0] != vid)):
        return hit
    got = _watch_page_next(vid, skip, creator, recent_order=order)
    if got[0]:
        is_creator = len(got) > 2 and bool(got[2])
        is_fallback = len(got) > 3 and bool(got[3])
        with _lock:
            _up_next[(vid, creator)] = got[:2]
            (_from_creator.add if is_creator else _from_creator.discard)((vid, creator))
            (_up_next_fallback.add if is_fallback else _up_next_fallback.discard)((vid, creator))
    return got[:2]


def up_next_by_creator(link: str, creator: bool = True) -> bool:
    with _lock:
        d = _ytd.get(link)
        vid = d["vid"] if d else youtube_id(link)
        return (vid, creator) in _from_creator


def cached_up_next(link: str, creator: bool = True) -> tuple:
    with _lock:
        d = _ytd.get(link)
        vid = d["vid"] if d else youtube_id(link)
        hit = _up_next.get((vid, creator), ("", ""))
        if not hit[0]:
            return ("", "")
        if (vid, creator) in _up_next_fallback:
            return hit if hit[0] != vid else ("", "")
        skip = set(_yt_recent) | set(_yt_history.get(link, [])) | ({vid} if vid else set())
        return ("", "") if hit[0] in skip else hit


def _ensure_mpv(quality: str = "auto") -> str:
    """Check mpv availability and WebM encoder support; return normalized quality."""
    if not shutil.which(mpv()[0]):
        raise RuntimeError("no-mpv")  # Linux builds use the system's mpv
    if not codecs(quality):
        raise RuntimeError("no-encoder")
    return str(quality) if str(quality) in QUALITY_HEIGHT else "auto"


VIDEO_FILE_PATH = re.compile(r"\.(mp4|m4v|webm|mov|mkv|ogv)$", re.I)
WEB_LINK = re.compile(r"^https?://", re.I)


def _store_stream(link: str, video: str, audio, headers: dict, quality: str, max_fps: int = 0, fps=None) -> None:
    # Only web addresses go to mpv: a site can't make it read a local file or pass it an option.
    if not isinstance(video, str) or not WEB_LINK.match(video) or (audio and (not isinstance(audio, str) or not WEB_LINK.match(audio))):
        raise ValueError("not a web video address")
    sid = secrets.token_hex(4)
    with _lock:
        _streams[sid] = (video, audio, headers, quality, max_fps)
        _links[link] = sid
        if isinstance(fps, (int, float)) and fps > 0:
            _fps[link] = int(round(fps))
        else:
            _fps.pop(link, None)
    address(link)  # start the server off the main thread


def set_fps(link: str, fps) -> None:
    if not link or not isinstance(fps, (int, float)) or fps <= 0:
        return
    with _lock:
        _fps[link] = int(round(fps))


def stream_fps(link: str):
    with _lock:
        return _fps.get(link)


def active_fps(urls: list) -> list:
    with _lock:
        return [_fps[u] for u in (urls or []) if u in _fps and _fps[u]]


def _format_fps_list(fps_list) -> str:
    vals = sorted({int(round(f)) for f in (fps_list or []) if isinstance(f, (int, float)) and f > 0})
    if not vals:
        return ""
    if len(vals) == 1:
        return f"{vals[0]} fps"
    return f"{vals[0]}–{vals[-1]} fps"


def adaptive_fps(stream_count: int = 1, video_help: str = "", multi_fps="auto") -> int:
    """The frame-rate cap for converted streams: the chosen one (15-120, or 0 = the source's own), else 30."""
    if isinstance(multi_fps, (int, float)) and not isinstance(multi_fps, bool):
        val = int(multi_fps)
        return 0 if val <= 0 else max(15, min(120, val))
    if isinstance(multi_fps, str) and multi_fps.strip().isdigit():
        val = int(multi_fps.strip())
        return 0 if val <= 0 else max(15, min(120, val))
    # Measured on an M2 (2026-12-09): re-encoding Twitch's 1080p60 took 1.5-2.9 cores and fell behind the live
    # stream; at 30 fps it took ~1.3 cores (encoder + browser) and kept up. The blur hides the difference.
    return 30


def effective_note(quality: str = "auto", stream_count: int = 1, multi_fps="auto", fps_list=None) -> str:
    """Short unobtrusive status showing what resolution and FPS Auto/stream conversion uses."""
    vhelp = (_codec_help or ("", ""))[0]
    heavy = bool(vhelp) and not re.search(r"--ovc=libvpx\s", vhelp)
    fps = adaptive_fps(stream_count, vhelp, multi_fps=multi_fps)
    measured = _format_fps_list(fps_list)
    q = str(quality) if str(quality) in QUALITY_HEIGHT else "auto"
    if q == "auto":
        res = "360p" if (heavy or stream_count >= 2) else "720p"
        fps_txt = measured or ("uncapped fps" if fps == 0 else ("up to 60 fps" if fps >= 60 else f"up to {fps} fps"))
        return f"Auto: {res}, {fps_txt}"
    label = "Max" if q == "2160" else f"{q}p"
    if measured:
        return f"{label}, {measured}"
    chosen = str(multi_fps).strip().lower() != "auto"  # the user picked a frame rate
    if chosen:
        return f"{label}, {'uncapped fps' if fps == 0 or fps >= 60 else f'up to {fps} fps'}"
    if stream_count >= 2 and fps > 0:
        return f"{label}, {'up to 60 fps' if fps >= 60 else f'up to {fps} fps'}"
    return label


def register_direct(link: str, quality: str = "auto", stream_count: int = 1, cap_fps: bool = False, multi_fps="auto",
                    video: str = None, headers: dict = None) -> str:
    """Register a direct stream/video URL (.m3u8, .mpd, H.264 .mp4) for mpv-to-WebM conversion without yt-dlp.
    link is the key the add-on looks it up by (as the user saved it); video is the full address mpv opens."""
    q = _ensure_mpv(quality)
    vhelp = (_codec_help or ("", ""))[0]
    fps_cap = adaptive_fps(stream_count, vhelp, multi_fps=multi_fps) if (cap_fps or q == "auto") else 0
    video = video or link
    hdrs = dict(headers) if headers else {}
    _store_stream(link, video, None, hdrs, q, max_fps=fps_cap)
    # A plain video file can restart at any time; a .m3u8/.mpd manifest may be live, so it can't.
    path = video.split("?", 1)[0].lower()
    is_vod = not path.endswith((".m3u8", ".mpd"))
    with _lock:
        _meta[link] = {"vod": is_vod, "duration": 0.0}  # set with the stream, so a redraw meanwhile sees a normal video
    if is_vod:
        _set_duration(link, probe_duration(video, hdrs))
    return ""


_SNIFF_AD_RE = re.compile(r"(doubleclick|googlesyndication|popads|popcash|propellerads|exoclick|adsterra|taboola|outbrain|"
                          r"preview|thumb|sprite|storyboard|banner|adserver|vast|vpaid)", re.I)


def sniff_page_video(url: str) -> tuple:
    """Universal fallback detector: fetch an ordinary webpage's HTML and look for og:video, <video>/<source>,
    or embedded .m3u8/.mpd/.mp4/.webm stream URLs. Returns (media_url, title) or ('', ''). Slow: network."""
    import html as _html
    from urllib.parse import urljoin
    if not isinstance(url, str) or not WEB_LINK.match(url):
        return "", ""
    req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA, "Accept": "text/html,application/xhtml+xml,*/*;q=0.8"})
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            ctype = (r.headers.get("Content-Type") or "").lower()
            if ctype.startswith("video/") or "mpegurl" in ctype or "dash+xml" in ctype:
                return url, ""
            if "html" not in ctype and "xml" not in ctype and ctype:
                return "", ""
            raw = r.read(524288).decode("utf-8", "replace")
    except Exception:
        return "", ""
    tm = re.search(r"<title[^>]*>(.*?)</title>", raw, re.I | re.S)
    title = _html.unescape(re.sub(r"\s+", " ", tm.group(1)).strip())[:200] if tm else ""
    _media_ext_re = re.compile(r"\.(?:m3u8|mpd|mp4|webm|m4v|mov|flv|ogv)(?:[?#]|$)", re.I)
    _html_embed_re = re.compile(r"(?:/embed/|/player/|\.(?:html?|php|aspx?|jsp)(?:[?#]|$))", re.I)
    _video_mime_pfx = ("video/", "application/x-mpegurl", "application/vnd.apple.mpegurl", "application/dash+xml")
    og_video_type = ""
    og_tags = []
    for m in re.finditer(r"<meta\b[^>]*>", raw, re.I):
        tag = m.group(0)
        pm = re.search(r"""(?:property|name)\s*=\s*["'](og:video:type|og:video(?::secure_url|:url)?|twitter:player:stream)["']""", tag, re.I)
        cm = re.search(r"""content\s*=\s*["']([^"']+)["']""", tag, re.I)
        if not (pm and cm):
            continue
        pname = pm.group(1).lower()
        val = _html.unescape(cm.group(1)).strip()
        if pname == "og:video:type":
            og_video_type = val.lower()
        else:
            og_tags.append((pname, val))
    cands = []
    for pname, val in og_tags:
        if _media_ext_re.search(val):
            cands.append(val)
        elif pname == "twitter:player:stream" and not _html_embed_re.search(val):
            cands.append(val)
        elif og_video_type.startswith(_video_mime_pfx) and not _html_embed_re.search(val):
            cands.append(val)
    for m in re.finditer(r"""<(?:video|source)\b[^>]*\bsrc\s*=\s*["']([^"']+)["']""", raw, re.I):
        cands.append(_html.unescape(m.group(1)))
    unesc = raw.replace(r"\/", "/")
    for m in re.finditer(r"""https?://[^\s"'<>\\)]+?\.(?:m3u8|mpd|mp4|webm)(?:\?[^\s"'<>\\)]*)?""", unesc, re.I):
        cands.append(_html.unescape(m.group(0)))
    for cand in cands:
        full = urljoin(url, cand.strip())
        if WEB_LINK.match(full) and not _SNIFF_AD_RE.search(full):
            return full, title
    return "", ""


def _set_duration(link: str, duration) -> None:
    if isinstance(duration, (int, float)) and duration > 0:
        with _lock:
            if link in _meta:
                _meta[link]["duration"] = float(duration)


def probe_duration(url: str, headers: dict = None) -> float:
    """Length in seconds of a video file, asked from mpv; 0 if it can't tell. For sites whose
    yt-dlp answer has no length (some album sites, plain .mp4 links), so the position slider can show."""
    headers = headers or {}
    cmd, env = _mpv_cmd_env()
    args = cmd + ["--no-config", "--vo=null", "--ao=null", "--frames=1", "--quiet",
                  "--term-playing-msg=BDDUR=${=duration}"]
    if headers.get("User-Agent"):
        args.append(f"--user-agent={headers['User-Agent']}")
    if headers.get("Referer"):
        args.append(f"--referrer={headers['Referer']}")
    other = [f"{k}: {v}" for k, v in headers.items() if k not in ("User-Agent", "Referer")]
    if other:
        args.append("--http-header-fields=" + ",".join(h.replace(",", r"\,") for h in other))
    try:
        out = subprocess.run(args + ["--", url], capture_output=True, text=True, timeout=20, env=env,
                             creationflags=NO_WINDOW).stdout
        m = re.search(r"BDDUR=([\d.]+)", out)
        return float(m.group(1)) if m and float(m.group(1)) > 0 else 0.0
    except Exception:
        return 0.0


def _yt_playlist_info(link: str) -> tuple:
    """(playlist_id, video_id) for YouTube links with a list= query param; else ('', '')."""
    parsed = urlparse(link if "://" in link else f"https://{link}")
    host = (parsed.hostname or "").lower()
    if host != "youtu.be" and host != "youtube.com" and not host.endswith(".youtube.com"):
        return "", ""
    q = parse_qs(parsed.query)
    pl_id = (q.get("list") or [""])[0].strip()
    if not pl_id:
        return "", ""
    vid_id = (q.get("v") or [""])[0].strip()
    if not vid_id and host == "youtu.be":
        seg = parsed.path.strip("/").split("/")[0]
        if re.fullmatch(r"[\w-]{11}", seg):
            vid_id = seg
    return pl_id, vid_id


def _collect_flat_entries(info: dict, titles: list = None) -> tuple:
    """Collect deduplicated playable (urls, ids) from a playlist info dict (and their titles into `titles`)."""
    flat_urls, flat_ids, seen_urls, seen_ids = [], [], set(), set()
    for e in (info.get("entries") or []) if isinstance(info, dict) else []:
        if not isinstance(e, dict):
            continue
        if e.get("title") in ("[Private video]", "[Deleted video]") or e.get("availability") in ("private", "needs_auth"):
            continue
        eid = e.get("id").strip() if isinstance(e.get("id"), str) else ""
        if eid and eid in seen_ids:
            continue
        raw_u = e.get("url")
        entry_url = raw_u if isinstance(raw_u, str) and WEB_LINK.match(raw_u) else (f"https://www.youtube.com/watch?v={eid}" if eid else "")
        key = _video_key(entry_url) if entry_url else ""
        if entry_url and key not in seen_urls:
            seen_urls.add(key)
            if eid:
                seen_ids.add(eid)
            flat_urls.append(entry_url)
            flat_ids.append(eid)
            if titles is not None:
                titles.append(e.get("title") if isinstance(e.get("title"), str) else "")
    return flat_urls, flat_ids


def _is_flat_playlist(info: dict) -> bool:
    """Whether yt-dlp returned flat playlist entries (webpage pointers needing per-track extraction)."""
    entries = (info.get("entries") or []) if isinstance(info, dict) else []
    for e in entries:
        if not isinstance(e, dict):
            continue
        if e.get("_type") in ("url", "url_transparent"):
            return True
        if e.get("ie_key") and not e.get("requested_formats") and not e.get("formats"):
            raw_u = e.get("url") or ""
            if not VIDEO_FILE_PATH.search(raw_u.split("?", 1)[0]):
                return True
    return False


PLAYABLE_VIDEO = r"^(av01|vp0?9|vp8)"  # what Anki's browser decodes itself (checked: AV1 in MP4, VP9/VP8 in WebM)
PLAYABLE_AUDIO = ("opus", "vorbis")
RELAY_SLICE = 2 * 1024 * 1024
YT_SLICE = 10 * 1024 * 1024  # YouTube slows down larger requests; smaller ones hold 4K back


def direct_find(folder: str, link: str, quality: str = "auto", stream_count: int = 1) -> str:
    """Any website's normal video (not a live stream) whose picture Anki's browser plays itself (AV1, VP9): play the
    file directly, nearly free, instead of converting it (a full processor core at 1080p). Only sound that Anki can't
    play (AAC) is converted, which is cheap. Raises when there is no such file; the full converter then plays it.
    Returns the title. Slow: network."""
    if link in _no_direct:
        raise RuntimeError("no-direct")
    yt_dlp = _import_yt_dlp(folder)
    h = QUALITY_HEIGHT.get(str(quality), 360 if stream_count >= 2 else 720)
    p = "[protocol~='^https?$']"  # one plain file (seekable), not HLS/DASH pieces
    v = f"[height<=?{h}][vcodec~='{PLAYABLE_VIDEO}']{p}"
    fmt = f"bv*{v}+ba[acodec=opus]{p}/bv*{v}+ba{p}/b{v}"
    log = _Silent()
    opts = {"quiet": True, "no_warnings": True, "noplaylist": True, "format": fmt, "logger": log, "socket_timeout": 20}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(bilibili_link(link), download=False)
    if not isinstance(info, dict) or info.get("entries") is not None:
        raise RuntimeError("no-direct")  # nothing playable, or an album (the converter handles albums)
    if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
        raise RuntimeError("live")
    parts = [f for f in (info.get("requested_formats") or [info]) if isinstance(f, dict)]
    vf = parts[0]
    af = parts[1] if len(parts) > 1 else (vf if (vf.get("acodec") or "none") != "none" else None)
    vurl, aurl = vf.get("url"), af.get("url") if af else None
    if not isinstance(vurl, str) or not WEB_LINK.match(vurl) or (aurl is not None and not (isinstance(aurl, str) and WEB_LINK.match(aurl))):
        raise RuntimeError("no-direct")
    vhead = _file_headers(vf, info)
    ahead = _file_headers(af, info) if af else vhead
    aconv = bool(aurl) and not str(af.get("acodec") or "").lower().startswith(PLAYABLE_AUDIO)
    rid, aid = secrets.token_hex(6), secrets.token_hex(6)
    port = _server_port()
    base = f"http://127.0.0.1:{port}/{_token}"
    with _lock:
        _relays[rid] = (vurl, vhead)
        if aurl:
            _relays[aid] = (aurl, ahead)
            if aconv:  # mpv reads the sound through the relay too (same slices, same headers)
                _auds[aid] = (f"{base}/relay/{aid}", {})
    dur = info.get("duration")
    with _lock:
        old = _dd.pop(link, None)
        _dd[link] = {"video": f"{base}/relay/{rid}",
                     "audio": (f"{base}/audio/{aid}.webm" if aconv else f"{base}/relay/{aid}") if aurl else "",
                     "aconv": aconv, "height": vf.get("height") or 0,
                     "duration": float(dur) if isinstance(dur, (int, float)) and dur > 0 else 0.0}
        _drop_files(old)
    return info.get("title") or ""


def _drop_files(entry) -> None:
    for u in ((entry or {}).get("video"), (entry or {}).get("audio")):
        if u:
            key = u.rsplit("/", 1)[-1].split(".")[0]
            _relays.pop(key, None)
            _auds.pop(key, None)


def direct(link: str) -> dict:
    with _lock:
        d = _dd.get(link)
    return dict(d) if d else {}


def direct_forget(link: str, give_up: bool = False) -> None:
    """Its files expired or failed. give_up: they failed twice in a row, so the full converter plays it from now on."""
    with _lock:
        _drop_files(_dd.pop(link, None))
        if give_up:
            _no_direct.add(link)


def is_bilibili(link: str) -> bool:
    host = (urlparse(link if "://" in (link or "") else f"https://{link}").hostname or "").lower()
    return host == "b23.tv" or host == "bilibili.com" or host.endswith(".bilibili.com")


def bilibili_bvid(link: str) -> str:
    if not is_bilibili(link) or "://" not in (link or ""):
        return ""
    u = urlparse(link)
    m = re.search(r"\b(BV[0-9A-Za-z]{10})\b", u.path + "?" + u.query)
    return m.group(1) if m else ""


def bilibili_part(link: str) -> int:
    if not is_bilibili(link) or "://" not in (link or ""):
        return 1
    p = parse_qs(urlparse(link).query).get("p", [""])[0]
    return max(1, int(p)) if p.isdigit() else 1


def note_bili_played(link: str) -> None:
    bvid = bilibili_bvid(link)
    if not bvid:
        return
    with _lock:
        if bvid in _bili_recent:
            _bili_recent.remove(bvid)
        _bili_recent.append(bvid)
        if len(_bili_recent) > UP_NEXT_MEMORY:
            del _bili_recent[:-UP_NEXT_MEMORY]


def cached_bili_up_next(link: str) -> tuple:
    bvid = bilibili_bvid(link)
    if not bvid:
        return "", ""
    part = bilibili_part(link)
    with _lock:
        hit = _bili_up_next.get((bvid, part), ("", ""))
        if not hit[0]:
            return "", ""
        nbv = bilibili_bvid(hit[0])
        if nbv and nbv != bvid and nbv in _bili_recent:
            return "", ""
        return hit


def bili_up_next(link: str) -> tuple:
    """Next video for a Bilibili link: next ?p= part in a multi-part video, else a related video not played lately."""
    import json
    bvid = bilibili_bvid(link)
    if not bvid:
        return "", ""
    part = bilibili_part(link)
    note_bili_played(link)
    with _lock:
        hit = _bili_up_next.get((bvid, part))
        order = list(_bili_recent)
        skip = set(order) | {bvid}
    if hit and (bilibili_bvid(hit[0]) == bvid or bilibili_bvid(hit[0]) not in skip):
        return hit
    headers = {"User-Agent": BROWSER_UA, "Referer": f"https://www.bilibili.com/video/{bvid}/"}
    try:
        req = urllib.request.Request(f"https://api.bilibili.com/x/player/pagelist?bvid={bvid}", headers=headers)
        with urllib.request.urlopen(req, timeout=8) as r:
            pages = json.loads(r.read().decode("utf-8", "replace")).get("data") or []
        if isinstance(pages, list) and len(pages) > part:
            nxt_p = part + 1
            ptitle = str((pages[part] or {}).get("part") or "").strip()
            res = (f"https://www.bilibili.com/video/{bvid}/?p={nxt_p}", (f"P{nxt_p}: {ptitle}" if ptitle else f"Part {nxt_p}")[:200])
            with _lock:
                _bili_up_next[(bvid, part)] = res
            return res
    except Exception:
        pass
    try:
        req = urllib.request.Request(f"https://api.bilibili.com/x/web-interface/archive/related?bvid={bvid}", headers=headers)
        with urllib.request.urlopen(req, timeout=8) as r:
            rel = json.loads(r.read().decode("utf-8", "replace")).get("data") or []
        items = [it for it in (rel if isinstance(rel, list) else []) if isinstance(it, dict) and isinstance(it.get("bvid"), str)]
        pick = next((it for it in items if it["bvid"] not in skip), None)
        if pick is None:
            others = [it for it in items if it["bvid"] != bvid]
            if others:
                pick = min(others, key=lambda it: order.index(it["bvid"]) if it["bvid"] in order else -1)
        if pick:
            res = (f"https://www.bilibili.com/video/{pick['bvid']}/", str(pick.get("title") or "")[:200])
            with _lock:
                _bili_up_next[(bvid, part)] = res
            return res
    except Exception:
        pass
    return "", ""


def bilibili_link(link: str) -> str:
    """The plain video link yt-dlp's Bilibili reader knows, rebuilt from the video's BV id wherever it sits:
    the English site (/en/video/…), watch-later and list pages (?bvid=…), the phone site, tracking bits. The part
    number (?p=2) is kept. Links without a BV id (av numbers, b23.tv, live rooms) and other sites come back unchanged."""
    if not is_bilibili(link) or "://" not in link:
        return link
    u = urlparse(link)
    if u.hostname and u.hostname.lower() == "b23.tv":
        return link
    m = re.search(r"\b(BV[0-9A-Za-z]{10})\b", u.path + "?" + u.query)
    if not m or (u.hostname or "").lower().startswith("live."):
        return link
    part = parse_qs(u.query).get("p", [""])[0]
    return f"https://www.bilibili.com/video/{m.group(1)}/" + (f"?p={part}" if part.isdigit() else "")


def _extract_single_info(folder: str, url: str, q: str, flat_playlist: bool = False) -> dict:
    """Run yt-dlp extraction for a URL (optionally keeping multi-entry websites flat)."""
    yt_dlp = _import_yt_dlp(folder)

    if is_bilibili(url):
        # Auto: 720p (Bilibili's files are small). H.264 first: Macs decode it in hardware, AV1 only on newer chips.
        h = QUALITY_HEIGHT.get(q, 720)
        fmt = (f"bestvideo[height<={h}][vcodec^=avc1]+bestaudio/bestvideo[height<={h}]+bestaudio/"
               f"best[height<={h}]/best")
    else:
        h = QUALITY_HEIGHT.get(q, 480)
        fmt = f"bestvideo[height<={h}]+bestaudio/best[height<={h}]/best"
    log = _Silent()
    opts = {"quiet": True, "no_warnings": True, "noplaylist": True, "format": fmt, "logger": log}
    if flat_playlist:
        opts.update({"extract_flat": "in_playlist", "ignoreerrors": True, "playlistend": 200})
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    if not isinstance(info, dict):
        if log.last_error and OFFLINE_ERROR.search(log.last_error):
            raise RuntimeError(log.last_error)
        raise RuntimeError("no-stream")
    return info


def _extract_lazy_track(folder: str, urls: list, start_idx: int, direction: int, q: str) -> tuple:
    """Resolve one playable playlist track starting at start_idx, skipping up to 5 unavailable items."""
    n = len(urls)
    step = -1 if direction < 0 else 1
    for offset in range(min(5, n)):
        idx = (start_idx + offset * step) % n
        try:
            entry = _extract_single_info(folder, urls[idx], q)
            item = _entry_parts(entry)
            if isinstance(item[0], str) and WEB_LINK.match(item[0]):
                is_live = bool(entry.get("is_live")) or entry.get("live_status") in ("is_live", "is_upcoming")
                return idx, item, is_live, entry.get("title") or ""
        except Exception:  # noqa: BLE001  private/deleted/geo-blocked track: try the next one
            continue
    raise RuntimeError("no-stream")


def _start_lazy_playlist(folder: str, link: str, flat_urls: list, flat_ids: list, start_vid_id: str,
                         flat_info: dict, q: str, fps_cap: int, explicit_fps: bool, titles: list = None) -> str:
    """Register a lazy multi-website/YouTube playlist and start only its active track."""
    with _lock:
        if link in _album_pos:
            start_idx = _album_pos[link] % len(flat_urls)
        elif start_vid_id and start_vid_id in flat_ids:
            start_idx = flat_ids.index(start_vid_id)
        else:
            start_idx = 0
    resolved_idx, item, is_live, track_title = _extract_lazy_track(folder, flat_urls, start_idx, 1, q)
    with _lock:
        _album[link] = {
            "lazy": True, "urls": flat_urls, "folder": folder, "titles": titles or [],
            "q": q, "fps_cap": fps_cap, "explicit_fps": explicit_fps,
        }
        _album_pos[link] = resolved_idx
    _play_item(link, item, q, fps_cap, is_live, explicit_fps=explicit_fps)
    with _lock:
        _status[link] = ("live" if is_live else "", time.time())
    raw_title = (flat_info.get("title") if isinstance(flat_info, dict) else "") or track_title
    return re.sub(r"( \(live\))? \d{4}-\d\d-\d\d \d\d:\d\d$", "", raw_title or "")


def find(folder: str, link: str, quality: str = "auto", stream_count: int = 1, cap_fps: bool = False, multi_fps="auto") -> str:
    """Look up the live stream behind a page link (slow: network). Returns its title."""
    if sys.version_info < (3, 10):
        raise RuntimeError("old-python")  # yt-dlp needs Python 3.10+, which Anki 23.10 and later ship
    q = _ensure_mpv(quality)
    yt_dlp = _import_yt_dlp(folder)

    vhelp = (_codec_help or ("", ""))[0]
    explicit_fps = str(multi_fps).strip().lower() != "auto"
    fps_cap = adaptive_fps(stream_count, vhelp, multi_fps=multi_fps) if (cap_fps or q == "auto") else 0
    pl_id, vid_id = _yt_playlist_info(link)
    if pl_id:
        flat_info = None
        try:
            flat_opts = {
                "quiet": True, "no_warnings": True, "noplaylist": False,
                "extract_flat": "in_playlist", "ignoreerrors": True,
                "playlistend": 30 if pl_id.startswith("RD") else 200, "logger": _Silent(),
            }
            with yt_dlp.YoutubeDL(flat_opts) as ydl:
                flat_info = ydl.extract_info(link, download=False)
        except Exception:  # noqa: BLE001
            flat_info = None
        flat_titles = []
        flat_urls, flat_ids = _collect_flat_entries(flat_info, flat_titles)
        if len(flat_urls) > 1:
            return _start_lazy_playlist(folder, link, flat_urls, flat_ids, vid_id, flat_info, q, fps_cap, explicit_fps,
                                        flat_titles)

    info = _extract_single_info(folder, bilibili_link(link), q, flat_playlist=not bool(pl_id))
    if _is_flat_playlist(info):
        flat_titles = []
        flat_urls, flat_ids = _collect_flat_entries(info, flat_titles)
        if len(flat_urls) > 1:
            return _start_lazy_playlist(folder, link, flat_urls, flat_ids, "", info, q, fps_cap, explicit_fps,
                                        flat_titles)
    # An album holds several videos: keep them all so the panel can switch and a finished one moves on.
    # A page can list a video twice (some sites do, through yt-dlp's generic reader): keep each video once.
    seen, seen_ids, entries = set(), set(), []
    for e in info.get("entries") or []:
        if not isinstance(e, dict):
            continue
        eid = e.get("id").strip() if isinstance(e.get("id"), str) else ""
        if eid and eid in seen_ids:
            continue
        v = _entry_parts(e)[0]
        if isinstance(v, str) and WEB_LINK.match(v) and _video_key(v) not in seen:  # skip one bad video, not the album
            seen.add(_video_key(v))
            if eid:
                seen_ids.add(eid)
            entries.append(e)
    entries = entries or [info]
    items = [_entry_parts(e) for e in entries]
    if not items[0][0]:
        raise RuntimeError("no-stream")
    with _lock:
        idx = _album_pos.get(link, 0) % len(items) if len(items) > 1 else 0
        if len(items) > 1:
            _album[link] = {"items": items, "q": q, "fps_cap": fps_cap, "explicit_fps": explicit_fps,
                            "titles": [e.get("title") if isinstance(e.get("title"), str) else "" for e in entries]}
            _album_pos[link] = idx
        else:
            _album.pop(link, None)
    entry = entries[idx]
    is_live = bool(entry.get("is_live")) or entry.get("live_status") in ("is_live", "is_upcoming")
    _play_item(link, items[idx], q, fps_cap, is_live, explicit_fps=explicit_fps)
    with _lock:
        _status[link] = ("live" if is_live else "", time.time())
    if len(items) == 1 or not info.get("title"):
        info = entry  # an album keeps its own title; its videos are often "<album> (1)", "(2)"…
    if info.get("extractor_key", "").startswith("Twitch") and info.get("description"):
        return f"{info.get('uploader') or info['uploader_id']} · {info['description']}"  # Twitch's title is the channel
    # yt-dlp adds the lookup time to live titles ("... 2026-10-26 01:55").
    return re.sub(r"( \(live\))? \d{4}-\d\d-\d\d \d\d:\d\d$", "", info.get("title") or "")


def _video_key(url: str) -> str:
    """Same video file = same key: for a plain file (.mp4, .webm…) the part after "?" is usually a
    per-copy access token, so it's left out; other addresses must match in full."""
    base, _, _query = url.partition("?")
    if not VIDEO_FILE_PATH.search(base):
        return url
    host, _, path = base.split("://", 1)[-1].partition("/")
    return host.lower() + "/" + path  # file names are case-sensitive (often random letters)


def _file_headers(part: dict, entry: dict) -> dict:
    """The headers a site wants with this file. Some (TikTok) also hand out a cookie with the video and refuse the file
    without it; yt-dlp keeps those apart, each with the site it belongs to, and it is sent nowhere else."""
    headers = dict(part.get("http_headers") or entry.get("http_headers") or {})
    host = "." + (urlparse(part.get("url") or "").hostname or "").lower()
    try:
        jar = SimpleCookie(part.get("cookies") or entry.get("cookies") or "")
    except (CookieError, TypeError):
        return headers
    mine = [f"{c.key}={c.value}" for c in jar.values()  # (yt-dlp adds quotes the site doesn't expect: not coded_value)
            if not re.search(r"[;\x00-\x1f]", c.value) and c["domain"] and host.endswith("." + c["domain"].lower().lstrip("."))]
    if mine and not any(k.lower() == "cookie" for k in headers):
        headers["Cookie"] = "; ".join(mine)
    return headers


def _entry_parts(entry: dict) -> tuple:
    """(video, audio, headers, source fps, length) of one yt-dlp answer or album entry."""
    parts = entry.get("requested_formats") or [entry]
    first = parts[0] if isinstance(parts[0], dict) else {}
    video = first.get("url")
    audio = parts[1].get("url") if len(parts) > 1 and isinstance(parts[1], dict) else None
    headers = _file_headers(first, entry)
    return video, audio, headers, first.get("fps") or entry.get("fps"), entry.get("duration")


def _play_item(link: str, item: tuple, q: str, fps_cap: int, is_live: bool = False, explicit_fps: bool = False) -> None:
    video, audio, headers, src_fps, duration = item
    unknown_fps = not isinstance(src_fps, (int, float)) or src_fps <= 0
    if fps_cap and (
        fps_cap >= 60
        or (not explicit_fps and unknown_fps)
        or (not unknown_fps and src_fps <= fps_cap)
    ):
        fps_cap = 0  # source fits under cap (or variable-fps stream in Auto mode): pass native frames without drift
    known_fps = None
    if not unknown_fps:
        known_fps = min(round(src_fps), fps_cap) if fps_cap else round(src_fps)
    with _lock:  # set with the stream, so a redraw meanwhile sees a normal video
        _meta[link] = {"vod": not is_live,
                       "duration": float(duration) if isinstance(duration, (int, float)) and duration > 0 else 0.0}
    _store_stream(link, video, audio, headers, q, max_fps=fps_cap, fps=known_fps)
    if not is_live and not _meta.get(link, {}).get("duration"):
        _set_duration(link, probe_duration(video, headers))  # some sites: yt-dlp gives no length


def _album_order_for(link: str, n: int):
    """The album's play order when it isn't its own (shuffled or edited), else None (call with _lock held)."""
    order = _album_order.get(link)
    return order if order and all(0 <= i < n for i in order) else None


def _album_count(a: dict) -> int:
    return len(a["urls"]) if a.get("lazy") else len(a["items"])


def album(link: str) -> dict:
    """{"index", "count", "next", "shuffle"} when the link is an album of several videos; else {}. With shuffle on,
    "index" is the place in the shuffled order (so "the last one" means the last of that order); "next" is the
    number (1-based) of the video that plays next."""
    with _lock:
        a = _album.get(link)
        if not a:
            return {}
        count = len(a["urls"]) if a.get("lazy") else len(a["items"])
        if count <= 1:
            return {}
        cur = _album_pos.get(link, 0) % count
        order = _album_order_for(link, count)
        if order:
            p = order.index(cur) if cur in order else 0
            return {"index": p, "count": len(order), "next": order[(p + 1) % len(order)] + 1,
                    "shuffle": link in _album_shuffled, "item": cur}
        return {"index": cur, "count": count, "next": (cur + 1) % count + 1, "shuffle": False, "item": cur}


def album_set_shuffle(link: str, on: bool) -> bool:
    """Shuffle an album (a new order that starts with the video playing now) or go back to its own order."""
    with _lock:
        a = _album.get(link)
        if not a:
            return False
        count = len(a["urls"]) if a.get("lazy") else len(a["items"])
        if count <= 1:
            return False
        if on:
            _album_order[link] = _shuffled(count, first=_album_pos.get(link, 0) % count)
            _album_shuffled.add(link)
        else:
            _album_order.pop(link, None)
            _album_shuffled.discard(link)
        return True


def _album_upcoming_slice(link: str):
    """(album, order, place of the next video in it), the order made editable (call with _lock held)."""
    a = _album.get(link)
    if not a or _album_count(a) <= 1:
        return None, None, 0
    n = _album_count(a)
    order = _album_order_for(link, n)
    if order is None:
        order = _album_order[link] = list(range(n))
    cur = _album_pos.get(link, 0) % n
    return a, order, (order.index(cur) if cur in order else 0) + 1


def album_upcoming(link: str, limit: int = 40) -> list:
    """The album's videos still to come, in play order: [{"index": place among them, "title"}]."""
    with _lock:
        a = _album.get(link)
        if not a or _album_count(a) <= 1:
            return []
        n = _album_count(a)
        order = _album_order_for(link, n) or list(range(n))
        cur = _album_pos.get(link, 0) % n
        base = (order.index(cur) if cur in order else 0) + 1
        titles = a.get("titles") or []
        return [{"index": rel, "title": (titles[i] if i < len(titles) else "") or f"Video {i + 1}"}
                for rel, i in enumerate(order[base: base + max(0, int(limit))])]


def album_move(link: str, from_rel: int, to_rel: int) -> bool:
    """Move a video still to come to another place among those to come."""
    with _lock:
        a, order, base = _album_upcoming_slice(link)
        up = len(order) - base if order else 0
        if not (0 <= from_rel < up and 0 <= to_rel < up) or from_rel == to_rel:
            return False
        order.insert(base + to_rel, order.pop(base + from_rel))
        return True


def album_remove(link: str, rel: int) -> bool:
    """Take a video still to come out of this play-through (the album keeps it for next time it's opened)."""
    with _lock:
        a, order, base = _album_upcoming_slice(link)
        if not order or not 0 <= rel < len(order) - base or len(order) <= 2:
            return False
        order.pop(base + rel)
        return True


def album_step(link: str, step: int) -> bool:
    """Switch an album to the video `step` away (wrapping around); slow (asks mpv for the length)."""
    with _lock:
        a = _album.get(link)
        if not a:
            return False
        explicit_fps = bool(a.get("explicit_fps"))
        is_lazy = bool(a.get("lazy"))
        n = len(a["urls"]) if is_lazy else len(a["items"])
        cur = _album_pos.get(link, 0) % n
        order = _album_order_for(link, n)
        if order:  # shuffled or edited: the video `step` away in that order
            target = order[((order.index(cur) if cur in order else 0) + int(step)) % len(order)]
        else:
            target = (cur + int(step)) % n
        if is_lazy:
            urls = list(a["urls"])
            start_idx = target
            folder, q, fps_cap = a["folder"], a["q"], a["fps_cap"]
        else:
            idx = target
            _album_pos[link] = idx
            item, q, fps_cap = a["items"][idx], a["q"], a["fps_cap"]
    if is_lazy:
        resolved_idx, item, is_live, _ = _extract_lazy_track(folder, urls, start_idx, -1 if int(step) < 0 else 1, q)
        with _lock:
            if link in _album:
                _album_pos[link] = resolved_idx
        _play_item(link, item, q, fps_cap, is_live, explicit_fps=explicit_fps)
    else:
        _play_item(link, item, q, fps_cap, explicit_fps=explicit_fps)
    return True


class _Silent:
    """yt-dlp would print to stderr, which Anki replaces with an object yt-dlp can't use; errors still raise."""
    def __init__(self):
        self.last_error = ""
    def debug(self, msg): pass
    info = warning = debug
    def error(self, msg):
        self.last_error = str(msg or "")


def vod(link: str) -> dict:
    """{"vod": True, "duration": seconds or 0} for a converted normal video (it can restart at a time); else {}."""
    with _lock:
        m = _meta.get(link)
    return dict(m) if m and m.get("vod") else {}


def classify(info_or_error) -> str:
    """'live', 'offline' or '' (not a stream, or can't tell) from yt-dlp's answer or its error."""
    if isinstance(info_or_error, BaseException):
        return "offline" if OFFLINE_ERROR.search(str(info_or_error)) else ""
    info = info_or_error if isinstance(info_or_error, dict) else {}
    status = info.get("live_status")
    if info.get("is_live") or status == "is_live":
        return "live"
    if status == "is_upcoming":
        return "offline"  # scheduled, not started ("was_live"/"post_live" are recordings that play normally)
    return ""


def cached_status(link: str):
    """The last answer for a link if it's still fresh, else None."""
    with _lock:
        hit = _status.get(link)
    if not hit:
        return None
    if len(hit) == 3:
        value, at, ttl = hit
    else:
        value, at = hit
        ttl = LIVE_TTL if value else OTHER_TTL
    return value if time.time() - at < ttl else None


def check_status(folder: str, link: str) -> str:
    """Is this link a live stream right now? One light page lookup (no video is fetched); the answer is cached."""
    hit = cached_status(link)
    if hit is not None:
        return hit
    if sys.version_info < (3, 10) or not os.path.exists(helper_path(folder)):
        return ""
    yt_dlp = _import_yt_dlp(folder)

    opts = {"quiet": True, "no_warnings": True, "noplaylist": True, "skip_download": True,
            "logger": _Silent(), "socket_timeout": 15, "extract_flat": "in_playlist"}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            value = classify(ydl.extract_info(link, download=False))
        ttl = LIVE_TTL if value else OTHER_TTL
    except Exception as e:  # noqa: BLE001  offline channels and streams raise
        value = classify(e)
        ttl = LIVE_TTL if value else ERR_TTL  # transient network/rate-limit error: retry soon instead of hiding dots all day
    with _lock:
        _status[link] = (value, time.time(), ttl)
    return value


class _Server(ThreadingHTTPServer):
    def server_bind(self):
        # The standard one also looks up this computer's network name, which takes ~30 s on some networks (nothing uses it).
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def _server_port() -> int:
    global _server
    with _lock:
        if _server is None:
            _server = _Server(("127.0.0.1", 0), _Handler)
            _server.daemon_threads = True
            threading.Thread(target=_server.serve_forever, daemon=True).start()
        return _server.server_port


def address(link: str) -> str:
    port = _server_port()
    with _lock:
        sid = _links[link]
    return f"http://127.0.0.1:{port}/{_token}/{sid}.webm"


def ready(link: str) -> bool:
    with _lock:
        return link in _links


def register_audio_stream(link: str, audio_url: str, headers: dict = None) -> str:
    """Register an audio-only stream for a link and return its local Opus/Vorbis WebM address."""
    aid = secrets.token_hex(6)
    port = _server_port()
    with _lock:
        old_aid = _audio_links.pop(link, None)
        if old_aid:
            _auds.pop(old_aid, None)
        _auds[aid] = (audio_url, dict(headers or {}))
        _audio_links[link] = aid
    return f"http://127.0.0.1:{port}/{_token}/audio/{aid}.webm"


def forget(link: str) -> None:
    with _lock:
        _streams.pop(_links.pop(link, None), None)
        old_aid = _audio_links.pop(link, None)
        if old_aid:
            _auds.pop(old_aid, None)
        _fps.pop(link, None)
        _meta.pop(link, None)
        a = _album.pop(link, None)
        order = _album_order.get(link)
        if order and link not in _album_shuffled:
            _album_order.pop(link, None)  # moves and removals last one play-through
        elif order and a and len(order) != _album_count(a):
            _album_order[link] = _shuffled(_album_count(a))  # shuffle stays on, with every video back


# Anki 26.11 for Mac comes with an mpv that can't write any video Anki's browser plays (anki-audio 0.2.4 dropped VP8,
# VP9, AV1 and Opus). The Anki team's previous build still can: the exact files below, from their page on PyPI.
CONVERTER_VERSION = "0.2.3"
_PYPI = "https://files.pythonhosted.org/packages/"
CONVERTER_FILES = {
    "arm64": (_PYPI + "d6/e7/f4557da402db5bec81ed61b0867dd005630ddd263d20902e951f47d0647a/"
              "anki_audio-0.2.3-cp310-abi3-macosx_12_0_arm64.whl",
              "e821247de5a6e2d7b80a9b139e851dc827ed5596f6f3efbf64bd1e6582722f9d"),
    "x86_64": (_PYPI + "57/23/2252aa30ab048d2e9efa4a6b5602b91f4f855c7e3428dbffa20c726d8bf2/"
               "anki_audio-0.2.3-cp310-abi3-macosx_12_0_x86_64.whl",
               "b2d3b46f4036b15ba3676f5641b0ca617fb9002e9d3ae5bed9a196ac4af3071d"),
}
converter_home = None  # function giving Anki's main folder (set by __init__.py): never copied between computers
_use_converter = False  # Anki's own mpv can't write the video, so the downloaded one does
_conv_lock = threading.Lock()


def _converter_dir() -> str:
    home = converter_home() if converter_home and sys.platform == "darwin" else ""
    if not isinstance(home, str) or not home or platform.machine() not in CONVERTER_FILES:
        return ""
    return os.path.join(home, "backdrop_converter", f"{CONVERTER_VERSION}-{platform.machine()}")


def converter_path() -> str:
    """The downloaded converter, if it is there."""
    path = os.path.join(_converter_dir(), "anki_audio", "mpv") if _converter_dir() else ""
    return path if path and os.path.isfile(path) else ""


def needs_converter() -> bool:
    """This Mac's Anki can't convert video, and the download that can isn't there yet. (Runs mpv the first time.)"""
    return bool(_converter_dir()) and not codecs() and not converter_path()


def download_converter() -> None:
    """Fetch the converter once, check it is exactly the known file, and put it in place whole or not at all."""
    global _codec_help, _use_converter
    with _conv_lock:
        folder = _converter_dir()
        if not folder:
            raise RuntimeError("no-encoder")
        if not converter_path():
            url, sha = CONVERTER_FILES[platform.machine()]
            os.makedirs(os.path.dirname(folder), exist_ok=True)
            tmp = tempfile.mkdtemp(prefix="part-", dir=os.path.dirname(folder))
            try:
                whl, seen = os.path.join(tmp, "converter.whl"), hashlib.sha256()
                with urllib.request.urlopen(url, timeout=60) as r, open(whl, "wb") as f:
                    while chunk := r.read(1 << 18):
                        seen.update(chunk)
                        f.write(chunk)
                if seen.hexdigest() != sha:
                    raise RuntimeError("incomplete download")
                out = os.path.join(tmp, "files")
                with zipfile.ZipFile(whl) as z:
                    z.extractall(out)
                os.chmod(os.path.join(out, "anki_audio", "mpv"), 0o755)
                shutil.rmtree(folder, ignore_errors=True)  # a half-removed older copy
                os.replace(out, folder)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
        _codec_help, _use_converter = None, False  # look again at what can be converted
    if not codecs():
        raise RuntimeError("no-encoder")


def _mpv_cmd_env() -> tuple:
    if _use_converter and converter_path():
        return [converter_path()], None
    try:
        from aqt.sound import _packagedCmd  # Anki's own lookup for its bundled mpv + clean env
        cmd, env = _packagedCmd(["mpv"])
        return cmd, env
    except Exception:
        return ["mpv"], None


def mpv() -> list:
    return _mpv_cmd_env()[0]


def _vf_scale(h: int, max_fps: int = 0) -> str:
    # Cap FPS (15-45 when picked, else adaptive >=30) with near rounding so A/V PTS stays tight.
    # Cap the short edge (height on landscape, width on vertical 9:16) so vertical videos stay crisp and never upscale.
    scale = f"scale='if(gte(iw,ih),-2,min(iw,{h}))':'if(gte(iw,ih),min(ih,{h}),-2)'"
    if max_fps and 0 < max_fps < 60:
        return f"--vf=lavfi=[fps=fps={max_fps}:round=near:eof_action=pass,{scale}]"
    return f"--vf=lavfi=[{scale}]"


def pick_codecs(video_help: str, audio_help: str, quality: str = "auto", max_fps: int = 0) -> list:
    """Formats Anki's browser plays that this mpv can write (see `container`). Anki's Mac mpv has VP8; its Windows mpv only AV1.
    In auto mode, the heavier AV1 encoder defaults to 360p and VP8 to 480p; explicit choices override both."""
    q = str(quality) if str(quality) in QUALITY_HEIGHT else "auto"
    if re.search(r"--ovc=libvpx\s", video_help):
        h = QUALITY_HEIGHT.get(q, 720)
        threads = ",threads=4" if h >= 1080 else ""
        out = [_vf_scale(h, max_fps), "--ovc=libvpx", f"--ovcopts=deadline=realtime,cpu-used=8,lag-in-frames=0,error-resilient=1,g=60{threads},b={BITRATE_VPX[h]}"]
    elif "--ovc=libaom-av1" in video_help:  # measured ~40% of one core at 480p on an M2, so auto uses 360p
        h = QUALITY_HEIGHT.get(q, 360)
        out = [_vf_scale(h, max_fps), "--ovc=libaom-av1", f"--ovcopts=usage=realtime,cpu-used=8,row-mt=1,lag-in-frames=0,b={BITRATE_AV1[h]}"]
    elif "--ovc=libsvtav1" in video_help:
        h = QUALITY_HEIGHT.get(q, 360)
        out = [_vf_scale(h, max_fps), "--ovc=libsvtav1", f"--ovcopts=preset=12,b={BITRATE_AV1[h]}"]
    else:
        return []
    if "--ovc=libvpx" not in out:  # goes in an MP4, where Anki's browser plays Opus but not Vorbis
        return out + (["--oac=libopus"] if "--oac=libopus" in audio_help else ["--oac=opus", "--oacopts=strict=-2,b=128k", "--audio-channels=stereo"])
    # FFmpeg's own Vorbis encoder is marked experimental (strict=-2) and only takes stereo.
    vorbis = ["--oac=vorbis", "--oacopts=strict=-2", "--audio-channels=stereo"]
    return out + (["--oac=libopus", "--oacopts=frame_duration=20"] if "--oac=libopus" in audio_help else vorbis)


def container(codec_args: list) -> list:
    """The wrapper for the converter's output. AV1 can't go into a streamed WebM: mpv gives the muxer the AV1 header too
    late and it stops after the first frame ("Writing packet failed", every Windows Anki, 2026-12-24). An MP4 in
    half-second pieces waits for that header (delay_moov)."""
    if not {"--ovc=libaom-av1", "--ovc=libsvtav1"} & set(codec_args):
        return ["--of=webm", "--ofopts=live=1,cluster_time_limit=1000,fflags=+flush_packets,max_interleave_delta=500000"]
    return ["--of=mp4", "--ofopts=movflags=+frag_keyframe+empty_moov+default_base_moof+delay_moov,frag_duration=500000,"
                        "fflags=+flush_packets,max_interleave_delta=500000"]


def codecs(quality: str = "auto", max_fps: int = 0) -> list:
    global _codec_help, _use_converter
    if _codec_help is None:
        def help_for(opt, cmd, env):
            try:
                return subprocess.run(cmd + ["--no-config", opt], capture_output=True, text=True, timeout=15,
                                      env=env, creationflags=NO_WINDOW).stdout
            except (OSError, subprocess.SubprocessError):
                return ""

        def read(cmd, env):
            return help_for("--ovc=help", cmd, env), help_for("--oac=help", cmd, env)
        got = read(*_mpv_cmd_env())
        if not pick_codecs(*got) and converter_path():
            own = read([converter_path()], None)
            if pick_codecs(*own):
                got, _use_converter = own, True
        _codec_help = got
    return pick_codecs(_codec_help[0], _codec_help[1], quality, max_fps=max_fps)


def _is_hls(url) -> bool:
    """Whether a media URL points to an HLS playlist (.m3u8 or YouTube HLS manifest)."""
    if not isinstance(url, str):
        return False
    path = url.split("?", 1)[0].split("#", 1)[0].lower()
    return path.endswith(".m3u8") or "/hls_playlist/" in path or "/hls_variant/" in path


def _hls_master(video: str, audio: str) -> bytes:
    """Wrap separate HLS video and audio playlists in one master playlist so mpv's single
    FFmpeg HLS demuxer opens both at the same segment and keeps their timestamps aligned."""
    safe_a = audio.replace("\r", "").replace("\n", "").replace('"', "%22")
    safe_v = video.replace("\r", "").replace("\n", "")
    return (
        "#EXTM3U\n"
        "#EXT-X-VERSION:6\n"
        f'#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="aud",NAME="audio",DEFAULT=YES,AUTOSELECT=YES,URI="{safe_a}"\n'
        '#EXT-X-STREAM-INF:BANDWIDTH=1000000,AUDIO="aud"\n'
        f"{safe_v}\n"
    ).encode("utf-8")


def convert_cmd(video: str, audio, headers: dict = None, quality: str = "auto", max_fps: int = 0, start: float = 0,
                speed: float = 1.0) -> list:
    out = codecs(quality, max_fps=max_fps)
    cmd = mpv() + [
        "--no-config", "--really-quiet", "--no-terminal", "--no-ocopy-metadata", "--hwdec=auto-safe", video, "--o=-",
    ] + container(out) + out
    if start and start > 0:
        cmd.append(f"--start=+{float(start):.1f}")  # a normal video restarted at a time (seeking); live streams ignore it
        cmd.append("--hr-seek=no")  # from the nearest keyframe: ~1 s sooner on every screen change (measured)
    if isinstance(speed, (int, float)) and 0.5 <= float(speed) <= 2.0 and abs(float(speed) - 1.0) > 0.01:
        cmd.append(f"--vf-add=lavfi=[setpts=PTS/{float(speed):.2f}]")
        cmd.append(f"--af=lavfi=[atempo={float(speed):.2f}]")
    cmd += _header_args(headers)
    if audio:
        cmd.append(f"--audio-file={audio}")
    return cmd


def _header_args(headers) -> list:
    out = []
    for k, v in (headers or {}).items():
        if not isinstance(k, str) or not isinstance(v, str) or "\n" in v or "\r" in v:
            continue
        lk = k.lower()
        if lk == "user-agent":
            out.append(f"--user-agent={v}")
        elif lk == "referer":
            out.append(f"--referrer={v}")
        elif lk in ("cookie", "origin", "accept-language"):
            out.append(f"--http-header-fields-append={k}: {v}")
    return out


def audio_cmd(audio: str, headers: dict = None, start: float = 0, speed: float = 1.0) -> list:
    """Sound only, as Opus (Vorbis where mpv has no Opus) in WebM: a few % of one core."""
    codecs("auto")  # reads which encoders this mpv has
    help_a = (_codec_help or ("", ""))[1]
    oac = (["--oac=libopus", "--oacopts=frame_duration=20,b=128k"] if "--oac=libopus" in help_a
           else ["--oac=vorbis", "--oacopts=strict=-2", "--audio-channels=stereo"])
    cmd = mpv() + ["--no-config", "--really-quiet", "--no-terminal", "--no-ocopy-metadata", "--vid=no", audio,
                   "--o=-", "--of=webm", "--ofopts=live=1,cluster_time_limit=1000,fflags=+flush_packets"] + oac
    if start and start > 0:
        cmd.append(f"--start=+{float(start):.1f}")
    if isinstance(speed, (int, float)) and 0.5 <= float(speed) <= 2.0 and abs(float(speed) - 1.0) > 0.01:
        cmd.append(f"--af=lavfi=[atempo={float(speed):.2f}]")
    return cmd + _header_args(headers)


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path, _, query = self.path.partition("?")
        parts = path.strip("/").split("/")
        start = 0.0
        speed = 1.0
        for pair in query.split("&"):
            key, _, value = pair.partition("=")
            if key == "bytes":  # like a Range header, without the permission request a browser may send first for one
                self.headers["Range"] = f"bytes={value}"
            elif key == "start":
                try:
                    start = max(0.0, min(float(value), 864000.0))
                except ValueError:
                    start = 0.0
            elif key == "speed":
                try:
                    speed = max(0.5, min(2.0, float(value)))
                except ValueError:
                    speed = 1.0
        if len(parts) == 3 and parts[0] == _token and parts[1] == "relay":
            return self._relay(parts[2])
        if len(parts) == 3 and parts[0] == _token and parts[1] == "audio":
            with _lock:
                got = _auds.get(os.path.splitext(parts[2])[0])
            if not got:
                return self.send_error(404)
            return self._pipe(audio_cmd(got[0], got[1], start, speed=speed), "audio/webm")
        sid, ext = os.path.splitext(parts[1]) if len(parts) == 2 and parts[0] == _token else ("", "")
        with _lock:
            stream = _streams.get(sid) if ext in (".webm", ".m3u8") else None
        if not stream:
            return self.send_error(404)
        video, audio = stream[:2]
        if ext == ".m3u8":
            if not (_is_hls(video) and _is_hls(audio)):
                return self.send_error(404)
            body = _hls_master(video, audio)
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.apple.mpegurl")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if _is_hls(video) and _is_hls(audio):
            # Serve one local master playlist so mpv opens video and audio inside a single synchronized HLS demuxer.
            video = f"http://127.0.0.1:{self.server.server_port}/{_token}/{sid}.m3u8"
            audio = None
        headers = stream[2] if len(stream) > 2 else None
        quality = stream[3] if len(stream) > 3 else "auto"
        raw_fps = stream[4] if len(stream) > 4 else 0
        max_fps = (30 if raw_fps is True else (0 if raw_fps is False else int(raw_fps)))
        cmd = convert_cmd(video, audio, headers, quality, max_fps=max_fps, start=start, speed=speed)
        return self._pipe(cmd, "video/mp4" if "--of=mp4" in cmd else "video/webm")

    def _refuse(self, code: int):
        """An error the page can read: without this header it only sees "failed", not that a link was refused."""
        self.send_response(code)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _relay(self, rid: str):
        """A website's video file, passed through (with the headers the site wants; seeking works). Fetched in 2 MB
        slices: some file servers (Bilibili's Akamai mirrors) refuse open-ended requests, which browsers and mpv send."""
        with _lock:
            got = _relays.get(rid)
        if not got:
            return self._refuse(404)
        url, headers = got
        h = {k: v for k, v in headers.items() if isinstance(k, str) and isinstance(v, str) and "\n" not in v
             and k.lower() in ("user-agent", "referer", "cookie", "origin", "accept-language")}
        h["Accept-Encoding"] = "identity"
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
        ranged = bool(m and m.group(1))
        pos = int(m.group(1)) if ranged else 0
        size = YT_SLICE if rid.startswith("yt") else RELAY_SLICE
        last = int(m.group(2)) if ranged and m.group(2) else None
        sent_head = False
        try:
            while True:
                stop = pos + size - 1 if last is None else min(last, pos + size - 1)
                try:
                    up = urllib.request.urlopen(urllib.request.Request(url, headers={**h, "Range": f"bytes={pos}-{stop}"}),
                                                timeout=20)
                except urllib.error.HTTPError as e:
                    if not sent_head:
                        self._refuse(e.code if e.code in (403, 404, 410, 416) else 502)
                    return
                except OSError:  # no answer (offline, timeout): say so, so the page can retry or give up
                    if not sent_head:
                        self._refuse(502)
                    return
                with up:
                    cr = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", up.headers.get("Content-Range") or "")
                    if not sent_head:
                        total = int(cr.group(3)) if cr else None
                        end = min(last, total - 1) if (total and last is not None) else ((total - 1) if total else None)
                        if up.status == 200 or not cr:  # the server sent the whole file: pass it through as is
                            self.send_response(200)
                            if up.headers.get("Content-Length"):
                                self.send_header("Content-Length", up.headers["Content-Length"])
                            end = None
                        else:
                            self.send_response(206 if ranged else 200)
                            self.send_header("Content-Length", str(end - pos + 1))
                            if ranged:
                                self.send_header("Content-Range", f"bytes {pos}-{end}/{total}")
                            self.send_header("Accept-Ranges", "bytes")
                        if up.headers.get("Content-Type"):
                            self.send_header("Content-Type", up.headers["Content-Type"])
                        self.send_header("Cache-Control", "no-store")
                        self.send_header("Access-Control-Allow-Origin", "*")
                        self.end_headers()
                        sent_head = True
                        last = end
                    while chunk := up.read(64 * 1024):
                        self.wfile.write(chunk)
                    if last is None or not cr or int(cr.group(2)) >= last:
                        return
                    pos = int(cr.group(2)) + 1
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass  # the page seeked or moved on

    def _pipe(self, cmd: list, ctype: str):
        _, env = _mpv_cmd_env()
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                stdin=subprocess.DEVNULL, env=env, creationflags=NO_WINDOW)
        with _lock:
            _procs.add(proc)
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")  # lets the backdrop keep a still frame between screens
        self.end_headers()
        read = getattr(proc.stdout, "read1", proc.stdout.read)
        last = [time.monotonic(), False]  # [last output, page still reading what was sent (backpressure)]
        done = threading.Event()

        def watchdog():
            # mpv can freeze without exiting: at a Twitch ad break (a format switch) it waits forever for "old
            # audio". No output for STALL_SECONDS ends it, which ends this response; the page then reconnects.
            # (A page that has enough buffered stops reading: that's not a freeze.)
            while not done.wait(2):
                if not last[1] and time.monotonic() - last[0] > STALL_SECONDS and proc.poll() is None:
                    proc.kill()
                    return
        threading.Thread(target=watchdog, daemon=True).start()
        try:
            while chunk := read(64 * 1024):
                last[1] = True
                self.wfile.write(chunk)
                last[0], last[1] = time.monotonic(), False
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass  # the page moved on or reloaded
        finally:
            done.set()
            if proc.poll() is None:
                proc.kill()
            try:
                proc.wait(timeout=5)
            except subprocess.SubprocessError:
                pass
            with _lock:
                _procs.discard(proc)

    def log_message(self, *args):
        pass
