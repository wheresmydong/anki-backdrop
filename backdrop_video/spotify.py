"""Spotify support for Backdrop Video:
1. Native Spotify desktop app mirror (macOS AppleScript: live album art, album colors, playback & ducking).
2. Spotify website links (open.spotify.com): metadata & tracklists from Spotify's public embed (plus signed-in
   Browse DOM capture for private playlists / Liked Songs), full studio audio via yt-dlp + live.py audio relay.
"""

import base64
import hashlib
import http.server
import json
import os
import random
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import parse_qs, quote, urlencode, urlparse

from . import live

APP_URL = "spotify:app"
DOWNLOAD_URL = "https://www.spotify.com/download/"
DEVELOPER_DASHBOARD_URL = "https://developer.spotify.com/dashboard"
OAUTH_REDIRECT_PORT = 43821
OAUTH_REDIRECT_PATH = "/spotify/callback"
OAUTH_REDIRECT_URI = f"http://127.0.0.1:{OAUTH_REDIRECT_PORT}{OAUTH_REDIRECT_PATH}"
OAUTH_SCOPES = "user-read-playback-state user-modify-playback-state"
SPOTIFY_URL_RE = re.compile(
    r"^https?://open\.spotify\.com/(?:intl-[a-z-]+/)?(track|album|playlist|artist)/([A-Za-z0-9]+)",
    re.I,
)
SPOTIFY_LIKED_RE = re.compile(
    r"^https?://open\.spotify\.com/(?:intl-[a-z-]+/)?collection/tracks(?:$|[/?#])",
    re.I,
)
_VALID_CLIENT_ID_RE = re.compile(r"^[0-9a-fA-F]{32}$")
_VALID_URI_RE = re.compile(r"^spotify:(track|episode):[A-Za-z0-9]{10,40}$")
_NEXT_DATA_RE = re.compile(r'<script[^>]+id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>', re.S | re.I)
_BAD_YT_WORDS = ("live", "cover", "remix", "karaoke", "instrumental", "nightcore", "slowed", "reverb", "8d", "1 hour", "loop")
_SEP = "\x1e"

_lock = threading.Lock()
_visual_cache = {}  # track_id -> {"cover": str, "bg": str, "bg_tint": str, "title": str, "artist": str, "duration": float}
_page_snapshots = {}  # norm_url -> {"name": str, "cover": str, "tracks": [...]}
_web_slots = {}  # url -> {"kind", "id", "name", "tracks", "order", "index", "shuffle", "cover", "bg", "bg_tint", "current"}
_app_state = {"running": False, "state": "stopped"}

_api_lock = threading.Lock()
_api_token_cache = None  # {"client_id", "access_token", "refresh_token", "expires_at"} | None
_api_queue_cache = []  # [{"uri", "id", "title"}]
_api_queue_at = 0.0
_api_queue_err = ""  # "", "expired", "premium", "rate_limit", "error"
_api_retry_until = 0.0

BROWSE_SCRAPE_JS = r"""(() => {
  try {
    const clean = (s) => (s || '').replace(/\u00a0/g, ' ').trim();
    const h1 = document.querySelector('h1');
    const name = clean(h1 ? h1.textContent : document.title.replace(/\s*[|\-•]\s*Spotify.*$/i, ''));
    const img = document.querySelector('img[data-testid="entityImage"], main img[src*="scdn.co"], header img[src*="scdn.co"]');
    const cover = img ? (img.currentSrc || img.src || '') : '';
    const tracks = [];
    const seen = new Set();
    for (const row of document.querySelectorAll('[data-testid="tracklist-row"]')) {
      const a = row.querySelector('a[href*="/track/"]');
      if (!a) continue;
      const m = /\/track\/([A-Za-z0-9]+)/.exec(a.getAttribute('href') || '');
      if (!m || seen.has(m[1])) continue;
      seen.add(m[1]);
      const title = clean(a.textContent);
      const artists = Array.from(row.querySelectorAll('a[href*="/artist/"]')).map((x) => clean(x.textContent)).filter(Boolean);
      const artist = Array.from(new Set(artists)).join(', ');
      let duration = 0;
      for (const el of row.querySelectorAll('div, span')) {
        const t = clean(el.textContent);
        const dm = /^(\d+):(\d{2})$/.exec(t);
        if (dm) { duration = parseInt(dm[1], 10) * 60 + parseInt(dm[2], 10); break; }
      }
      const rowImg = row.querySelector('img[src*="scdn.co"]');
      if (title) tracks.push({ id: m[1], title, artist, duration, cover: rowImg ? (rowImg.currentSrc || rowImg.src || '') : '' });
    }
    return tracks.length ? { name, cover, tracks } : null;
  } catch (_) { return null; }
})()"""


def is_spotify_app(url: str) -> bool:
    return (url or "").strip().lower() == APP_URL


def is_spotify(url: str) -> bool:
    s = (url or "").strip()
    return bool(SPOTIFY_URL_RE.match(s) or SPOTIFY_LIKED_RE.match(s))


def parse_spotify_url(url: str) -> tuple:
    """Return (kind, id) for open.spotify.com URLs, ('liked', 'tracks') for Liked Songs, else ('', '')."""
    s = (url or "").strip()
    m = SPOTIFY_URL_RE.match(s)
    if m:
        return m.group(1).lower(), m.group(2)
    if SPOTIFY_LIKED_RE.match(s):
        return "liked", "tracks"
    return "", ""


def _norm_sp_url(url: str) -> str:
    s = (url or "").strip()
    kind, item_id = parse_spotify_url(s)
    if kind == "liked":
        return "https://open.spotify.com/collection/tracks"
    if kind and item_id:
        return f"https://open.spotify.com/{kind}/{item_id}"
    return s.split("?")[0].rstrip("/").lower()


def _clean_text(s: str) -> str:
    return (s or "").replace("\xa0", " ").strip()


def _rgb_css(obj) -> str:
    if not isinstance(obj, dict):
        return ""
    try:
        r = max(0, min(255, int(obj["red"])))
        g = max(0, min(255, int(obj["green"])))
        b = max(0, min(255, int(obj["blue"])))
        return f"rgb({r}, {g}, {b})"
    except (KeyError, TypeError, ValueError):
        return ""


def _extract_colors(entity: dict) -> tuple:
    vi = entity.get("visualIdentity") if isinstance(entity, dict) else None
    if not isinstance(vi, dict):
        return "", ""
    return _rgb_css(vi.get("backgroundBase")), _rgb_css(vi.get("backgroundTintedBase"))


def _pick_largest_image(items) -> str:
    if not isinstance(items, list):
        return ""
    best_url, best_score = "", -1
    for it in items:
        if not isinstance(it, dict):
            continue
        u = (it.get("url") or "").strip()
        if not u:
            continue
        w = it.get("maxWidth") or it.get("width") or 0
        h = it.get("maxHeight") or it.get("height") or 0
        score = int(w or 0) * int(h or 0)
        if score >= best_score:
            best_score = score
            best_url = u
    return best_url


def _extract_cover(entity: dict) -> str:
    if not isinstance(entity, dict):
        return ""
    vi = entity.get("visualIdentity")
    if isinstance(vi, dict):
        u = _pick_largest_image(vi.get("image"))
        if u:
            return u
    ca = entity.get("coverArt")
    if isinstance(ca, dict):
        u = _pick_largest_image(ca.get("sources"))
        if u:
            return u
    return ""


def _extract_artists(entity: dict) -> str:
    artists = entity.get("artists")
    if isinstance(artists, list) and artists:
        names = [_clean_text(a.get("name")) for a in artists if isinstance(a, dict) and a.get("name")]
        if names:
            return ", ".join(names)
    return _clean_text(entity.get("subtitle") or "")


def parse_embed_html(html: str, kind: str = "", item_id: str = "") -> dict:
    """Parse Spotify's embed __NEXT_DATA__ JSON into normalized metadata and tracks."""
    m = _NEXT_DATA_RE.search(html or "")
    if not m:
        return {}
    try:
        data = json.loads(m.group(1))
    except ValueError:
        return {}
    entity = (data.get("props") or {}).get("pageProps", {}).get("state", {}).get("data", {}).get("entity")
    if not isinstance(entity, dict) or not entity:
        return {}
    ent_type = (entity.get("type") or kind or "").lower()
    ent_id = entity.get("id") or item_id
    name = _clean_text(entity.get("name") or entity.get("title") or "")
    cover = _extract_cover(entity)
    bg, bg_tint = _extract_colors(entity)
    tracks = []
    if ent_type == "track" or not entity.get("trackList"):
        if ent_id and name:
            dur = float(entity.get("duration") or 0) / 1000.0
            tracks.append({
                "id": ent_id,
                "title": name,
                "artist": _extract_artists(entity),
                "duration": dur if dur > 0 else 0.0,
                "cover": cover,
                "bg": bg,
                "bg_tint": bg_tint,
            })
    else:
        for row in entity.get("trackList") or []:
            if not isinstance(row, dict):
                continue
            uri = row.get("uri") or ""
            tid = uri.rsplit(":", 1)[-1] if ":track:" in uri else (row.get("uid") or "")
            t_title = _clean_text(row.get("title") or "")
            if not tid or not t_title:
                continue
            dur = float(row.get("duration") or 0) / 1000.0
            tracks.append({
                "id": tid,
                "title": t_title,
                "artist": _clean_text(row.get("subtitle") or ""),
                "duration": dur if dur > 0 else 0.0,
                "cover": cover if ent_type == "album" else "",
                "bg": bg if ent_type == "album" else "",
                "bg_tint": bg_tint if ent_type == "album" else "",
            })
    return {
        "kind": ent_type or kind,
        "id": ent_id,
        "name": name,
        "cover": cover,
        "bg": bg,
        "bg_tint": bg_tint,
        "tracks": tracks,
    }


def _http_get_text(url: str, timeout: int = 10) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": live.BROWSER_UA, "Accept-Language": "en-US,en;q=0.9"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "ignore")


def fetch_embed_entity(kind: str, item_id: str) -> dict:
    if kind not in ("track", "album", "playlist", "artist") or not item_id:
        return {}
    try:
        html = _http_get_text(f"https://open.spotify.com/embed/{kind}/{item_id}", timeout=10)
    except Exception:
        return {}
    return parse_embed_html(html, kind, item_id)


def fetch_track_visual(track_id: str) -> dict:
    """Return cached or freshly fetched cover + album RGB colors for a Spotify track ID."""
    tid = (track_id or "").strip().rsplit(":", 1)[-1]
    if not tid or not re.fullmatch(r"[A-Za-z0-9]+", tid):
        return {}
    with _lock:
        cached = _visual_cache.get(tid)
        if cached:
            return dict(cached)
    out = {}
    ent = fetch_embed_entity("track", tid)
    if ent:
        t0 = (ent.get("tracks") or [{}])[0]
        out = {
            "cover": ent.get("cover") or t0.get("cover") or "",
            "bg": ent.get("bg") or "",
            "bg_tint": ent.get("bg_tint") or "",
            "title": t0.get("title") or ent.get("name") or "",
            "artist": t0.get("artist") or "",
            "duration": float(t0.get("duration") or 0),
        }
    if not out.get("cover"):
        try:
            raw = _http_get_text(f"https://open.spotify.com/oembed?url={quote(f'https://open.spotify.com/track/{tid}', safe='')}", timeout=8)
            oe = json.loads(raw)
            if isinstance(oe, dict) and oe.get("thumbnail_url"):
                out["cover"] = oe["thumbnail_url"]
                out.setdefault("title", _clean_text(oe.get("title") or ""))
        except Exception:
            pass
    if out.get("cover") or out.get("bg"):
        with _lock:
            if len(_visual_cache) > 500:
                _visual_cache.clear()
            _visual_cache[tid] = dict(out)
            if _app_state.get("track_id") == tid:
                if out.get("bg"):
                    _app_state["bg"] = out["bg"]
                if out.get("bg_tint"):
                    _app_state["bg_tint"] = out["bg_tint"]
                if not _app_state.get("cover") and out.get("cover"):
                    _app_state["cover"] = out["cover"]
    return out


def remember_page_tracks(url: str, page_data: dict) -> None:
    """Store tracklist captured from a signed-in Browse tab (private playlists / Liked Songs)."""
    if not isinstance(page_data, dict):
        return
    raw_tracks = page_data.get("tracks")
    if not isinstance(raw_tracks, list) or not raw_tracks:
        return
    tracks = []
    for t in raw_tracks[:200]:
        if not isinstance(t, dict) or not t.get("id") or not t.get("title"):
            continue
        tracks.append({
            "id": str(t["id"]),
            "title": _clean_text(str(t["title"])),
            "artist": _clean_text(str(t.get("artist") or "")),
            "duration": float(t.get("duration") or 0),
            "cover": str(t.get("cover") or ""),
            "bg": "",
            "bg_tint": "",
        })
    if not tracks:
        return
    key = _norm_sp_url(url)
    with _lock:
        _page_snapshots[key] = {
            "name": _clean_text(str(page_data.get("name") or "")),
            "cover": str(page_data.get("cover") or ""),
            "tracks": tracks,
        }


def _score_yt_candidate(entry: dict, title: str, artist: str, target_dur: float) -> float:
    """Prefer official Topic / studio audio matching the Spotify track duration."""
    if not isinstance(entry, dict) or not entry.get("id"):
        return -1e9
    score = 0.0
    yt_title = (entry.get("title") or "").lower()
    channel = (entry.get("channel") or entry.get("uploader") or "").lower()
    sp_title_l = (title or "").lower()
    sp_artist_l = (artist or "").lower()
    if channel.endswith(" - topic"):
        score += 40.0
    if "official audio" in yt_title:
        score += 20.0
    elif "official video" in yt_title or "official music video" in yt_title:
        score += 5.0
    if "lyrics" in yt_title:
        score += 4.0
    if sp_artist_l:
        first_artist = sp_artist_l.split(",")[0].strip()
        if first_artist and (first_artist in yt_title or first_artist in channel):
            score += 12.0
    for word in _BAD_YT_WORDS:
        if word in yt_title and word not in sp_title_l:
            score -= 25.0
    cand_dur = float(entry.get("duration") or 0)
    if target_dur > 0 and cand_dur > 0:
        diff = abs(cand_dur - target_dur)
        if diff <= 4:
            score += 18.0
        elif diff <= 12:
            score += 6.0
        else:
            score -= min(60.0, diff * 0.6)
    return score


def resolve_track_audio(addon_dir: str, link: str, track: dict) -> dict:
    """Resolve full audio stream for a Spotify track via yt-dlp (Opus/WebM direct, else mpv audio relay)."""
    yt_dlp = live._import_yt_dlp(addon_dir)
    title = (track.get("title") or "").strip()
    artist = (track.get("artist") or "").strip()
    target_dur = float(track.get("duration") or 0)
    query = f"{artist} - {title}".strip(" -")
    if not query:
        raise RuntimeError("no-track")
    log = live._Silent()
    search_opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": True,
        "noplaylist": True,
        "logger": log,
        "socket_timeout": 15,
    }
    with yt_dlp.YoutubeDL(search_opts) as ydl:
        res = ydl.extract_info(f"ytsearch5:{query}", download=False)
    entries = [e for e in ((res or {}).get("entries") or []) if isinstance(e, dict) and e.get("id")]
    if not entries:
        raise RuntimeError(log.last_error or "no-match")
    entries.sort(key=lambda e: _score_yt_candidate(e, title, artist, target_dur), reverse=True)

    fmt = "bestaudio[acodec=opus][protocol~='^https?$']/bestaudio[ext=webm][protocol~='^https?$']/bestaudio[protocol~='^https?$']/bestaudio"
    audio_opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "format": fmt,
        "logger": log,
        "socket_timeout": 20,
    }
    last_err = None
    for cand in entries[:3]:
        vid = cand["id"]
        try:
            with yt_dlp.YoutubeDL(audio_opts) as ydl:
                info = ydl.extract_info(f"https://www.youtube.com/watch?v={vid}", download=False)
            if not isinstance(info, dict):
                continue
            aurl = info.get("url")
            if not isinstance(aurl, str) or not live.WEB_LINK.match(aurl):
                continue
            acodec = str(info.get("acodec") or "").lower()
            proto = str(info.get("protocol") or "").lower()
            headers = dict(info.get("http_headers") or {})
            dur = float(info.get("duration") or target_dur or 0)
            if (acodec.startswith(live.PLAYABLE_AUDIO) and proto in ("http", "https")
                    and ".m3u8" not in aurl.lower() and not headers.get("Cookie")):
                return {"audio": aurl, "aconv": False, "duration": dur, "vid": vid}
            stream_url = live.register_audio_stream(link, aurl, headers)
            return {"audio": stream_url, "aconv": True, "duration": dur, "vid": vid}
        except Exception as e:
            last_err = e
    raise RuntimeError(str(last_err or "no-audio"))


def _format_track_title(track: dict, fallback: str = "") -> str:
    t = (track.get("title") or "").strip()
    a = (track.get("artist") or "").strip()
    if t and a:
        return f"{t} — {a}"
    return t or fallback or "Spotify"


def _resolve_slot_index(addon_dir: str, url: str, slot: dict) -> dict:
    order = slot["order"]
    tracks = slot["tracks"]
    n = len(order)
    last_err = None
    for _ in range(min(3, n)):
        idx = order[slot["index"] % n]
        tr = tracks[idx]
        try:
            aud = resolve_track_audio(addon_dir, url, tr)
            vis = fetch_track_visual(tr.get("id") or "") if tr.get("id") else {}
            cover = vis.get("cover") or tr.get("cover") or slot.get("cover") or ""
            bg = vis.get("bg") or tr.get("bg") or slot.get("bg") or ""
            bg_tint = vis.get("bg_tint") or tr.get("bg_tint") or slot.get("bg_tint") or ""
            cur = {
                "audio": aud["audio"],
                "aconv": aud["aconv"],
                "duration": aud["duration"] or tr.get("duration") or 0.0,
                "title": _format_track_title(tr, slot.get("name") or ""),
                "cover": cover,
                "bg": bg,
                "bg_tint": bg_tint,
                "track_id": tr.get("id") or "",
            }
            with _lock:
                slot["current"] = cur
                _web_slots[url] = slot
            return cur
        except Exception as e:
            last_err = e
            if n <= 1:
                break
            slot["index"] = (slot["index"] + 1) % n
    raise RuntimeError(str(last_err or "no-audio"))


def web_resolve(addon_dir: str, url: str, shuffle: bool = False, start_pos: int = None) -> dict:
    """Resolve a Spotify web link (track/album/playlist/artist/liked) and prepare its current track."""
    kind, item_id = parse_spotify_url(url)
    if not kind:
        raise RuntimeError("not-spotify")
    with _lock:
        existing = _web_slots.get(url)
    if existing and existing.get("tracks"):
        slot = existing
    else:
        ent = {} if kind == "liked" else fetch_embed_entity(kind, item_id)
        tracks = ent.get("tracks") or []
        name = ent.get("name") or ""
        cover = ent.get("cover") or ""
        bg = ent.get("bg") or ""
        bg_tint = ent.get("bg_tint") or ""
        if not tracks:
            with _lock:
                snap = _page_snapshots.get(_norm_sp_url(url))
            if snap and snap.get("tracks"):
                tracks = [dict(t) for t in snap["tracks"]]
                name = name or snap.get("name") or ("Liked Songs" if kind == "liked" else "Spotify")
                cover = cover or snap.get("cover") or ""
        if not tracks:
            raise RuntimeError("empty-spotify")
        n = len(tracks)
        if shuffle and n > 1:
            order = list(range(n))
            random.shuffle(order)
            pos = 0
        else:
            order = list(range(n))
            pos = int(start_pos or 0) % n
        slot = {
            "kind": kind,
            "id": f"{kind}:{item_id}",
            "name": name,
            "tracks": tracks,
            "order": order,
            "index": pos,
            "shuffle": bool(shuffle),
            "cover": cover,
            "bg": bg,
            "bg_tint": bg_tint,
            "current": None,
        }
    return _resolve_slot_index(addon_dir, url, slot)


def web_state(url: str) -> dict:
    with _lock:
        slot = _web_slots.get(url)
        cur = slot.get("current") if slot else None
        return dict(cur) if cur else {}


def web_list(url: str) -> dict:
    with _lock:
        slot = _web_slots.get(url)
        if not slot or not slot.get("tracks"):
            return {}
        order = slot["order"]
        tracks = slot["tracks"]
        n = len(order)
        idx = slot["index"] % n
        nxt = tracks[order[(idx + 1) % n]] if n > 1 else None
        return {
            "index": idx,
            "count": n,
            "at_end": idx >= n - 1,
            "shuffle": bool(slot.get("shuffle")),
            "next_title": _format_track_title(nxt) if nxt else "",
            "id": slot.get("id") or "",
        }


def web_step(addon_dir: str, url: str, step: int) -> dict:
    with _lock:
        slot = _web_slots.get(url)
        if not slot or not slot.get("tracks"):
            return {}
        n = len(slot["order"])
        slot["index"] = (slot["index"] + (1 if step >= 0 else -1)) % n
    return _resolve_slot_index(addon_dir, url, slot)


def web_set_shuffle(url: str, on: bool) -> bool:
    with _lock:
        slot = _web_slots.get(url)
        if not slot or len(slot.get("tracks") or []) <= 1:
            return False
        n = len(slot["tracks"])
        cur_track_idx = slot["order"][slot["index"] % n]
        if on:
            order = list(range(n))
            random.shuffle(order)
            if cur_track_idx in order:
                order.remove(cur_track_idx)
                order.insert(0, cur_track_idx)
            slot["order"] = order
            slot["index"] = 0
        else:
            slot["order"] = list(range(n))
            slot["index"] = cur_track_idx
        slot["shuffle"] = bool(on)
        return True


def web_upcoming(url: str, limit: int = 40) -> list:
    """Return upcoming tracks after the active track in a Spotify web playlist/album."""
    with _lock:
        slot = _web_slots.get(url)
        if not slot or not slot.get("tracks"):
            return []
        order = slot["order"]
        tracks = slot["tracks"]
        n = len(order)
        idx = slot["index"] % n
        out = []
        for rel, order_i in enumerate(order[idx + 1: idx + 1 + max(0, int(limit))]):
            tr = tracks[order_i]
            out.append({"index": rel, "title": _format_track_title(tr)})
        return out


def web_move(url: str, from_rel: int, to_rel: int) -> bool:
    """Move an upcoming track within a Spotify web playlist/album queue."""
    with _lock:
        slot = _web_slots.get(url)
        if not slot or not slot.get("tracks"):
            return False
        order = slot["order"]
        base = (slot["index"] % len(order)) + 1
        up_len = len(order) - base
        if not (0 <= from_rel < up_len and 0 <= to_rel < up_len) or from_rel == to_rel:
            return False
        item = order.pop(base + from_rel)
        order.insert(base + to_rel, item)
        return True


def web_remove(url: str, rel: int) -> bool:
    """Remove an upcoming track from a Spotify web playlist/album queue."""
    with _lock:
        slot = _web_slots.get(url)
        if not slot or not slot.get("tracks"):
            return False
        order = slot["order"]
        base = (slot["index"] % len(order)) + 1
        pos = base + rel
        if not (base <= pos < len(order)):
            return False
        order.pop(pos)
        return True


def web_jump(addon_dir: str, url: str, rel: int) -> dict:
    """Jump directly to an upcoming track in a Spotify web playlist/album."""
    with _lock:
        slot = _web_slots.get(url)
        if not slot or not slot.get("tracks"):
            return {}
        base = (slot["index"] % len(slot["order"])) + 1
        pos = base + int(rel)
        if not (base <= pos < len(slot["order"])):
            return {}
        slot["index"] = pos
    return _resolve_slot_index(addon_dir, url, slot)


def web_forget(url: str, keep_list: bool = False) -> None:
    live.forget(url)
    with _lock:
        if not keep_list:
            _web_slots.pop(url, None)
        elif url in _web_slots:
            _web_slots[url]["current"] = None


# ---- Native Spotify Desktop App (macOS AppleScript + cross-platform install detection) ----

def app_installed() -> bool:
    if sys.platform == "darwin":
        return (
            os.path.isdir("/Applications/Spotify.app")
            or os.path.isdir(os.path.expanduser("~/Applications/Spotify.app"))
        )
    if sys.platform == "win32":
        for env in ("APPDATA", "LOCALAPPDATA"):
            base = os.environ.get(env, "")
            if base and os.path.isfile(os.path.join(base, "Spotify", "Spotify.exe")):
                return True
        local = os.environ.get("LOCALAPPDATA", "")
        if local:
            apps = os.path.join(local, "Microsoft", "WindowsApps")
            if os.path.isfile(os.path.join(apps, "Spotify.exe")):
                return True
        return False
    return bool(shutil.which("spotify"))


def app_open() -> bool:
    if not app_installed():
        return False
    if sys.platform == "darwin":
        try:
            subprocess.Popen(["open", "-a", "Spotify"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        except OSError:
            return False
    return False


def _run_osascript(script: str, timeout: int = 4) -> tuple:
    try:
        res = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=live.NO_WINDOW,
        )
        return res.returncode, res.stdout.strip(), res.stderr.strip()
    except Exception as e:
        return -1, "", str(e)


def _normalize_duration(raw_dur: float, pos: float) -> float:
    if raw_dur <= 0:
        return 0.0
    # Spotify.app on macOS historically returns `duration of current track` in milliseconds.
    if raw_dur > 1000 and (pos <= 0 or pos <= (raw_dur / 1000.0) + 5.0):
        return raw_dur / 1000.0
    return raw_dur


def app_poll() -> dict:
    """Poll the local Spotify desktop app without launching it if it is closed."""
    if sys.platform != "darwin" or not app_installed():
        state = {"running": False, "state": "stopped"}
        with _lock:
            _app_state.clear()
            _app_state.update(state)
        return dict(state)

    script = (
        'if application "Spotify" is not running then return "NOT_RUNNING"\n'
        'tell application "Spotify"\n'
        '  set pState to (player state as string)\n'
        '  set pVol to sound volume\n'
        '  set pPos to player position\n'
        '  set pShuf to shuffling\n'
        '  set sep to ASCII character 30\n'
        '  if pState is "stopped" then return "STOPPED" & sep & pVol & sep & pShuf\n'
        '  set curTrack to current track\n'
        '  set tid to id of curTrack\n'
        '  set tname to name of curTrack\n'
        '  set tart to artist of curTrack\n'
        '  set talb to album of curTrack\n'
        '  set tartw to ""\n'
        '  try\n'
        '    set tartw to artwork url of curTrack\n'
        '  end try\n'
        '  set tdur to duration of curTrack\n'
        '  return "OK" & sep & pState & sep & tid & sep & tname & sep & tart & sep & talb & sep & tartw & sep & tdur & sep & pPos & sep & pVol & sep & pShuf\n'
        'end tell'
    )
    rc, out, err = _run_osascript(script)
    if rc != 0:
        denied = "-1743" in err or "not authorized" in err.lower()
        if denied:
            return {"running": False, "state": "stopped", "denied": True}
        return app_cached_state()
    if out == "NOT_RUNNING":
        state = {"running": False, "state": "stopped"}
        with _lock:
            _app_state.clear()
            _app_state.update(state)
        return dict(state)
    parts = out.split(_SEP)
    if parts[0] == "STOPPED":
        vol = int(float(parts[1])) if len(parts) > 1 and parts[1] else 50
        shuf = len(parts) > 2 and parts[2].strip().lower() == "true"
        state = {"running": True, "state": "stopped", "volume": max(0, min(100, vol)), "shuffling": shuf}
        with _lock:
            _app_state.clear()
            _app_state.update(state)
        return dict(state)
    if parts[0] != "OK" or len(parts) < 10:
        return app_cached_state()

    raw_state = parts[1].strip().lower()
    raw_tid = parts[2].strip()
    track_id = raw_tid.rsplit(":", 1)[-1] if ":" in raw_tid else raw_tid
    title = _clean_text(parts[3])
    artist = _clean_text(parts[4])
    album = _clean_text(parts[5])
    cover = parts[6].strip()
    try:
        raw_dur = float(parts[7].replace(",", "."))
    except ValueError:
        raw_dur = 0.0
    try:
        pos = max(0.0, float(parts[8].replace(",", ".")))
    except ValueError:
        pos = 0.0
    try:
        vol = max(0, min(100, int(float(parts[9]))))
    except ValueError:
        vol = 50
    shuffling = len(parts) > 10 and parts[10].strip().lower() == "true"
    duration = _normalize_duration(raw_dur, pos)

    bg, bg_tint = "", ""
    with _lock:
        vis = _visual_cache.get(track_id)
        if vis:
            bg = vis.get("bg") or ""
            bg_tint = vis.get("bg_tint") or ""
            if not cover:
                cover = vis.get("cover") or ""

    state = {
        "running": True,
        "state": raw_state if raw_state in ("playing", "paused", "stopped") else "paused",
        "playing": raw_state == "playing",
        "track_id": track_id,
        "title": title,
        "artist": artist,
        "album": album,
        "cover": cover,
        "duration": duration,
        "position": pos,
        "volume": vol,
        "shuffling": shuffling,
        "bg": bg,
        "bg_tint": bg_tint,
    }
    with _lock:
        _app_state.clear()
        _app_state.update(state)
    return dict(state)


def app_cached_state() -> dict:
    with _lock:
        tid = _app_state.get("track_id") or ""
        if tid and tid in _visual_cache:
            vis = _visual_cache[tid]
            if vis.get("bg") and not _app_state.get("bg"):
                _app_state["bg"] = vis["bg"]
            if vis.get("bg_tint") and not _app_state.get("bg_tint"):
                _app_state["bg_tint"] = vis["bg_tint"]
            if vis.get("cover") and not _app_state.get("cover"):
                _app_state["cover"] = vis["cover"]
        return dict(_app_state)


def app_connect_probe(wait_sec: float = 2.5) -> dict:
    """Wait briefly after app_open() so macOS Spotify finishes starting and triggers Automation permission."""
    deadline = time.monotonic() + max(0.0, float(wait_sec))
    last = {}
    while True:
        last = app_poll()
        if last.get("running") or last.get("denied") or time.monotonic() >= deadline:
            return last
        time.sleep(0.25)


def app_cmd(cmd: str, value=None) -> bool:
    """Send a playback command to the running macOS Spotify desktop app (opens on 'play' if closed)."""
    if sys.platform != "darwin" or not app_installed():
        return False
    action = ""
    if cmd == "play":
        action = "play"
    elif cmd == "pause":
        action = "pause"
    elif cmd == "toggle":
        action = "playpause"
    elif cmd == "next":
        action = "next track"
    elif cmd == "prev":
        action = "previous track"
    elif cmd == "seek" and value is not None:
        try:
            sec = max(0.0, float(value))
        except (TypeError, ValueError):
            return False
        action = f"set player position to {sec:.2f}"
    elif cmd == "volume" and value is not None:
        try:
            vol = max(0, min(100, int(round(float(value)))))
        except (TypeError, ValueError):
            return False
        action = f"set sound volume to {vol}"
    elif cmd == "shuffle":
        action = "set shuffling to " + ("true" if bool(value) else "false")
    elif cmd == "repeat":
        action = "set repeating to " + ("true" if bool(value) else "false")
    elif cmd == "play_uri" and isinstance(value, str) and _VALID_URI_RE.match(value.strip()):
        action = f'play track "{value.strip()}"'
    else:
        return False

    script = (
        'if application "Spotify" is not running then return "NOT_RUNNING"\n'
        'tell application "Spotify"\n'
        f'  {action}\n'
        'end tell\n'
        'return "OK"'
    )
    rc, out, _ = _run_osascript(script)
    if out == "NOT_RUNNING" and cmd == "play":
        return app_open()
    return rc == 0 and out == "OK"


# ---------------------------------------------------------------------------
# Official Spotify Web API (PKCE OAuth + Live Queue + Jump)
# ---------------------------------------------------------------------------

def validate_client_id(cid: str) -> str:
    """Return normalized 32-char hex Spotify Client ID, or '' if invalid."""
    raw = (cid or "").strip() if isinstance(cid, str) else ""
    return raw.lower() if _VALID_CLIENT_ID_RE.match(raw) else ""


def _auth_path(addon_dir: str) -> str:
    return os.path.join(addon_dir or "", "user_files", "spotify_auth.json")


def api_load_auth(addon_dir: str) -> dict:
    """Load saved OAuth tokens from user_files/spotify_auth.json."""
    with _api_lock:
        if isinstance(_api_token_cache, dict) and _api_token_cache.get("client_id"):
            return dict(_api_token_cache)
    path = _auth_path(addon_dir)
    if not addon_dir or not os.path.isfile(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict) or not validate_client_id(data.get("client_id", "")):
            return {}
        with _api_lock:
            globals()["_api_token_cache"] = dict(data)
        return dict(data)
    except Exception:
        return {}


def _api_save_auth(addon_dir: str, data: dict) -> None:
    path = _auth_path(addon_dir)
    if not addon_dir:
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with _api_lock:
        globals()["_api_token_cache"] = dict(data)
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, path)
        except Exception:
            try:
                if os.path.exists(tmp):
                    os.unlink(tmp)
            except OSError:
                pass


def api_logout(addon_dir: str) -> None:
    """Clear stored Spotify Web API tokens and cached live queue."""
    path = _auth_path(addon_dir)
    with _api_lock:
        globals()["_api_token_cache"] = None
        _api_queue_cache.clear()
        globals()["_api_queue_at"] = 0.0
        globals()["_api_queue_err"] = ""
        globals()["_api_retry_until"] = 0.0
        try:
            if path and os.path.isfile(path):
                os.unlink(path)
        except OSError:
            pass


def api_is_connected(addon_dir: str) -> bool:
    """True when valid Web API credentials exist (refresh token or non-expired access token)."""
    auth = api_load_auth(addon_dir)
    if not validate_client_id(auth.get("client_id", "")):
        return False
    if auth.get("refresh_token"):
        return True
    return bool(auth.get("access_token")) and float(auth.get("expires_at") or 0) > time.time() + 10


def api_cached_queue() -> dict:
    with _api_lock:
        return {
            "items": [dict(x) for x in _api_queue_cache],
            "error": _api_queue_err,
            "updated_at": _api_queue_at,
        }


def api_make_pkce() -> tuple:
    """Return (code_verifier, code_challenge) for Spotify OAuth PKCE."""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def api_authorize_url(client_id: str, redirect_uri: str, code_challenge: str, state: str) -> str:
    """Build Spotify OAuth /authorize URL using PKCE and explicit 127.0.0.1 redirect."""
    cid = validate_client_id(client_id)
    params = urlencode({
        "client_id": cid,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "scope": OAUTH_SCOPES,
        "code_challenge_method": "S256",
        "code_challenge": code_challenge,
        "state": state,
    })
    return f"https://accounts.spotify.com/authorize?{params}"


def _token_post(params: dict) -> tuple:
    body = urlencode(params).encode("utf-8")
    req = urllib.request.Request(
        "https://accounts.spotify.com/api/token",
        data=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            "User-Agent": live.BROWSER_UA,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        try:
            raw = e.read().decode("utf-8", "replace")
            data = json.loads(raw) if raw else {}
        except Exception:
            data = {}
        return e.code, data
    except Exception as e:
        return 0, {"error": "network_error", "error_description": str(e)}


def api_exchange_code(addon_dir: str, client_id: str, code: str, redirect_uri: str, code_verifier: str) -> dict:
    """Exchange OAuth authorization code for tokens (PKCE, no client_secret)."""
    cid = validate_client_id(client_id)
    if not cid or not code:
        return {"ok": False, "error": "Missing Spotify Client ID or authorization code."}
    status, data = _token_post({
        "client_id": cid,
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "code_verifier": code_verifier,
    })
    if status != 200 or not isinstance(data, dict) or not data.get("access_token"):
        err = data.get("error_description") or data.get("error") or f"HTTP {status}"
        return {"ok": False, "error": str(err)}
    expires_in = max(60, int(data.get("expires_in") or 3600))
    auth = {
        "client_id": cid,
        "access_token": str(data["access_token"]),
        "refresh_token": str(data.get("refresh_token") or ""),
        "expires_at": time.time() + expires_in,
    }
    _api_save_auth(addon_dir, auth)
    with _api_lock:
        globals()["_api_queue_err"] = ""
        globals()["_api_retry_until"] = 0.0
    return {"ok": True}


def api_access_token(addon_dir: str, force_refresh: bool = False) -> str:
    """Return a valid Spotify Web API access token, refreshing automatically when needed."""
    auth = api_load_auth(addon_dir)
    cid = validate_client_id(auth.get("client_id", ""))
    if not cid:
        return ""
    if (not force_refresh) and auth.get("access_token") and float(auth.get("expires_at") or 0) - 60 > time.time():
        return str(auth["access_token"])
    rt = auth.get("refresh_token") or ""
    if not rt:
        return ""
    status, data = _token_post({
        "client_id": cid,
        "grant_type": "refresh_token",
        "refresh_token": rt,
    })
    if status == 200 and isinstance(data, dict) and data.get("access_token"):
        expires_in = max(60, int(data.get("expires_in") or 3600))
        updated = {
            "client_id": cid,
            "access_token": str(data["access_token"]),
            "refresh_token": str(data.get("refresh_token") or rt),
            "expires_at": time.time() + expires_in,
        }
        _api_save_auth(addon_dir, updated)
        return updated["access_token"]
    if status == 400 and isinstance(data, dict) and data.get("error") == "invalid_grant":
        api_logout(addon_dir)
        with _api_lock:
            globals()["_api_queue_err"] = "expired"
    return ""


class _LoopbackServer(http.server.HTTPServer):
    allow_reuse_address = True


def _oauth_html(title: str, body: str, ok: bool) -> bytes:
    accent = "#1DB954" if ok else "#ef4444"
    page = (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<title>{title}</title>"
        "<style>body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;"
        "font-family:-apple-system,Segoe UI,system-ui,sans-serif;background:#121212;color:#f3f4f6;}"
        ".card{max-width:420px;padding:28px 32px;border-radius:16px;background:#1e1e22;"
        "border:1px solid rgba(255,255,255,0.1);box-shadow:0 16px 40px rgba(0,0,0,0.45);text-align:center;}"
        f"h2{{margin:0 0 10px;font-size:19px;color:{accent};}}"
        "p{margin:0;font-size:14px;line-height:1.5;color:#cbd5e1;}</style></head>"
        f"<body><div class='card'><h2>{title}</h2><p>{body}</p></div></body></html>"
    )
    return page.encode("utf-8")


def api_start_callback_server(expected_state: str, on_result) -> tuple:
    """Start local 127.0.0.1 HTTP server for Spotify PKCE callback; returns (server, redirect_uri, stop_fn)."""
    state_lock = threading.Lock()
    state_box = {"done": False, "stopped": False}
    srv_ref = [None]

    def emit(res: dict) -> None:
        with state_lock:
            if state_box["done"]:
                return
            state_box["done"] = True
        try:
            on_result(res)
        finally:
            srv = srv_ref[0]
            if srv is not None:
                threading.Thread(target=lambda: srv.shutdown(), daemon=True).start()

    class CallbackHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, _fmt, *args):
            return

        def do_GET(self):
            parsed = urlparse(self.path)
            if parsed.path != OAUTH_REDIRECT_PATH:
                self.send_response(404)
                self.end_headers()
                return
            qs = parse_qs(parsed.query)
            got_state = (qs.get("state") or [""])[0]
            if not expected_state or got_state != expected_state:
                html = _oauth_html("Spotify Login Rejected", "Security check failed (state mismatch). Please try again from Anki.", False)
                self.send_response(400)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                self.wfile.flush()
                emit({"error": "state_mismatch"})
                return
            if qs.get("error"):
                err = qs["error"][0]
                html = _oauth_html("Spotify Not Connected", f"Spotify returned: {err}. You can close this tab and return to Anki.", False)
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                self.wfile.flush()
                emit({"error": err})
                return
            code = (qs.get("code") or [""])[0]
            if not code:
                html = _oauth_html("Missing Code", "Spotify did not send a login code. Please try again from Anki.", False)
                self.send_response(400)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                self.wfile.flush()
                emit({"error": "missing_code"})
                return
            html = _oauth_html("Spotify Queue Connected", "You can close this browser tab and return to Anki.", True)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)
            self.wfile.flush()
            emit({"code": code})

    try:
        srv = _LoopbackServer(("127.0.0.1", OAUTH_REDIRECT_PORT), CallbackHandler)
    except OSError:
        srv = _LoopbackServer(("127.0.0.1", 0), CallbackHandler)
    srv.timeout = 0.5
    srv_ref[0] = srv
    redirect_uri = f"http://127.0.0.1:{srv.server_port}{OAUTH_REDIRECT_PATH}"

    def stop_fn() -> None:
        with state_lock:
            if state_box["stopped"]:
                return
            state_box["stopped"] = True
        try:
            srv.shutdown()
        except Exception:
            pass
        try:
            srv.server_close()
        except Exception:
            pass

    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True).start()
    return srv, redirect_uri, stop_fn


def _api_request(addon_dir: str, method: str, path: str, body=None, retry_401: bool = True) -> tuple:
    """Call Spotify Web API /v1 endpoint; returns (status_code, json_data, headers_lower)."""
    tok = api_access_token(addon_dir, force_refresh=False)
    if not tok:
        return 401, {}, {}
    payload = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {
        "Authorization": f"Bearer {tok}",
        "Accept": "application/json",
        "User-Agent": live.BROWSER_UA,
    }
    if payload is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"https://api.spotify.com/v1{path}", data=payload, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            raw = resp.read().decode("utf-8", "replace")
            data = json.loads(raw) if raw.strip() else {}
            return resp.status, data if isinstance(data, dict) else {}, hdrs
    except urllib.error.HTTPError as e:
        hdrs = {k.lower(): v for k, v in (e.headers.items() if e.headers else [])}
        try:
            raw = e.read().decode("utf-8", "replace")
            data = json.loads(raw) if raw.strip() else {}
        except Exception:
            data = {}
        if e.code == 401 and retry_401:
            new_tok = api_access_token(addon_dir, force_refresh=True)
            if new_tok:
                return _api_request(addon_dir, method, path, body=body, retry_401=False)
        if e.code == 429:
            try:
                sec = max(5, min(120, int(float(hdrs.get("retry-after") or 15))))
            except (TypeError, ValueError):
                sec = 15
            with _api_lock:
                globals()["_api_retry_until"] = time.monotonic() + sec
        return e.code, data if isinstance(data, dict) else {}, hdrs
    except Exception:
        return 0, {}, {}


def _parse_queue_item(raw: dict):
    """Normalize a Spotify Web API track/episode object to {uri, id, title}, skipping local/null entries."""
    if not isinstance(raw, dict):
        return None
    if raw.get("is_local"):
        return None
    uri = (raw.get("uri") or "").strip()
    if not _VALID_URI_RE.match(uri):
        return None
    title = _clean_text(raw.get("name") or "")
    if not title:
        return None
    by = ""
    artists = raw.get("artists")
    if isinstance(artists, list) and artists:
        names = [_clean_text(a.get("name") or "") for a in artists if isinstance(a, dict) and a.get("name")]
        by = ", ".join(n for n in names if n)
    elif isinstance(raw.get("show"), dict):
        by = _clean_text(raw["show"].get("name") or "")
    return {
        "uri": uri,
        "id": uri.rsplit(":", 1)[-1],
        "title": f"{title} — {by}" if by else title,
    }


def api_fetch_queue(addon_dir: str, force: bool = False) -> dict:
    """Fetch live upcoming Spotify queue (<=20 items) with rate-limit/error handling."""
    if not api_is_connected(addon_dir):
        with _api_lock:
            _api_queue_cache.clear()
            globals()["_api_queue_at"] = 0.0
        return api_cached_queue()
    now = time.monotonic()
    with _api_lock:
        if now < _api_retry_until:
            return api_cached_queue()
        if not force and _api_queue_at > 0 and (now - _api_queue_at) < 3.5:
            return api_cached_queue()

    status, data, _ = _api_request(addon_dir, "GET", "/me/player/queue")
    if status == 200:
        raw_q = data.get("queue") if isinstance(data.get("queue"), list) else []
        items = []
        for entry in raw_q:
            parsed = _parse_queue_item(entry)
            if parsed:
                items.append(parsed)
                if len(items) >= 20:
                    break
        with _api_lock:
            _api_queue_cache[:] = items
            globals()["_api_queue_at"] = time.monotonic()
            globals()["_api_queue_err"] = ""
    elif status == 204:
        with _api_lock:
            _api_queue_cache.clear()
            globals()["_api_queue_at"] = time.monotonic()
            globals()["_api_queue_err"] = ""
    elif status == 401:
        err_now = "expired" if not api_is_connected(addon_dir) else "error"
        with _api_lock:
            globals()["_api_queue_err"] = err_now
    elif status == 403:
        msg = str((data.get("error") or {}).get("message") if isinstance(data.get("error"), dict) else "").lower()
        with _api_lock:
            globals()["_api_queue_err"] = "expired" if "scope" in msg else "premium"
    elif status == 429:
        with _api_lock:
            globals()["_api_queue_err"] = "rate_limit"
    elif status == 0:
        with _api_lock:
            globals()["_api_queue_err"] = "error"
    return api_cached_queue()


def api_set_repeat(addon_dir: str, state: str) -> bool:
    """Spotify's own repeat on the active device: "off", "context" (playlist/album) or "track"."""
    if state not in ("off", "context", "track"):
        return False
    code, _, _ = _api_request(addon_dir, "PUT", f"/me/player/repeat?state={state}")
    return 200 <= code < 300


def api_jump_queue(addon_dir: str, index: int, uri: str = "") -> bool:
    """Jump to an item from Spotify's live Up Next queue."""
    target_uri = (uri or "").strip()
    if not target_uri:
        with _api_lock:
            if 0 <= index < len(_api_queue_cache):
                target_uri = _api_queue_cache[index].get("uri") or ""
    if index == 0:
        if app_cmd("next"):
            return True
    if not _VALID_URI_RE.match(target_uri):
        return False

    if api_is_connected(addon_dir):
        st_code, player, _ = _api_request(addon_dir, "GET", "/me/player")
        qs = ""
        ctx_uri = ""
        if st_code == 200 and isinstance(player, dict):
            dev = player.get("device") if isinstance(player.get("device"), dict) else {}
            if dev.get("id"):
                qs = "?device_id=" + quote(str(dev["id"]), safe="")
            ctx = player.get("context") if isinstance(player.get("context"), dict) else {}
            cu = ctx.get("uri") or ""
            if isinstance(cu, str) and cu.startswith(("spotify:playlist:", "spotify:album:")):
                ctx_uri = cu
        if ctx_uri:
            code, _, _ = _api_request(
                addon_dir, "PUT", f"/me/player/play{qs}",
                body={"context_uri": ctx_uri, "offset": {"uri": target_uri}},
            )
            if 200 <= code < 300:
                return True
        code, _, _ = _api_request(
            addon_dir, "PUT", f"/me/player/play{qs}",
            body={"uris": [target_uri]},
        )
        if 200 <= code < 300:
            return True

    return app_cmd("play_uri", target_uri)
