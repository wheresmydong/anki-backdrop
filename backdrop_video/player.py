"""Browser player (Mac): a page plays in a real browser window (Chrome, Edge, Brave, Vivaldi, Opera or
Chromium) that Anki places behind its see-through review screen, or beside the card. Anki's own browser
can't play many sites (no H.264/AAC, no copy-protected video); a real browser plays everything it does.

Anki drives the window over --remote-debugging-pipe: a private pipe only Anki holds, never a network
port, so no other program on the computer can control the browser or read its pages.

Privacy: the browser runs in its own profile in Anki's main folder (beside, never inside, the add-on and
profile folders, so Loadout, AnkiWeb and cloud sync never copy it), readable only by this Mac account.
Sign-ins stay (cookies, which the browser itself encrypts with a key kept in the macOS Keychain);
passwords, autofill, sync and extensions are off, the cache lives in a temporary folder, and history,
sessions, visited links and the like are wiped every time the player closes and before it opens.

Nothing here imports Anki: __init__.py hands in a `post(fn, *args)` that runs fn on Anki's main thread.
"""
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import threading

IS_MAC = sys.platform == "darwin"
# DuckDuckGo: Google shows its "I'm not a robot" check to any browser another program controls (tested).
HOME_URL = "https://duckduckgo.com/"
TITLE_BAR = 32  # the browser window's own title bar above the page (points), measured on Chrome 159

# Chrome-family browsers, best first when the default browser isn't one of them.
BROWSERS = (
    ("com.google.Chrome", "Google Chrome"),
    ("com.microsoft.edgemac", "Microsoft Edge"),
    ("com.brave.Browser", "Brave Browser"),
    ("com.vivaldi.Vivaldi", "Vivaldi"),
    ("com.operasoftware.Opera", "Opera"),
    ("org.chromium.Chromium", "Chromium"),
)
NAMES = {bid: name for bid, name in BROWSERS}

# Profile files that record what was watched or typed; deleted whenever the player is closed or opened.
# Kept: Cookies and site storage (Local Storage, IndexedDB), which hold the sign-ins.
SCRUB = ("History", "History-journal", "Visited Links", "Top Sites", "Top Sites-journal", "Shortcuts",
         "Shortcuts-journal", "Favicons", "Favicons-journal", "Network Action Predictor",
         "Network Action Predictor-journal", "Login Data", "Login Data-journal", "Login Data For Account",
         "Login Data For Account-journal", "Web Data", "Web Data-journal", "Sessions", "Session Storage",
         "Current Session", "Current Tabs", "Last Session", "Last Tabs", "DIPS", "DIPS-journal",
         "Media History", "Media History-journal", "Cache", "Code Cache", "GPUCache", "Service Worker/CacheStorage",
         "Download Service", "History Provider Cache", "Reporting and NEL", "Reporting and NEL-journal")

PREFS = {
    "credentials_enable_service": False,
    "credentials_enable_autosignin": False,
    "profile": {"password_manager_enabled": False, "default_content_setting_values": {"notifications": 2,
                                                                                     "geolocation": 2}},
    "autofill": {"profile_enabled": False, "credit_card_enabled": False},
    "search": {"suggest_enabled": False},
    "translate": {"enabled": False},
    "signin": {"allowed": False},
    "sync": {"requested": False},
    "browser": {"has_seen_welcome_page": True, "check_default_browser": False},
    "download": {"prompt_for_download": True},
    "safebrowsing": {"enabled": True},
    "alternate_error_pages": {"enabled": False},
    "net": {"network_prediction_options": 2},
}

# Runs in every page the player opens: P (the peek key) outside a text box goes back to Anki.
KEY_SCRIPT = """(() => {
  if (window.__bdKeys) return; window.__bdKeys = true;
  const typing = (t) => t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName || ""));
  const send = (kind, e) => {
    if (e.metaKey || e.ctrlKey || e.altKey || typing(e.target) || typeof __bdKey !== "function") return;
    if ((e.key || "").toUpperCase() !== (window.__bdPeek || "P")) return;
    try { __bdKey(kind); } catch (_) {}
  };
  addEventListener("keydown", (e) => { if (!e.repeat) send("down", e); }, true);
  addEventListener("keyup", (e) => send("up", e), true);
  // Volume set from Anki also applies to sound that starts or loads later on the page (sites set their own on load).
  const vol = (e) => { if (typeof window.__bdVol === "number" && e.target.volume !== undefined) e.target.volume = window.__bdVol; };
  for (const ev of ["play", "playing", "loadeddata"]) addEventListener(ev, vol, true);
  // A site that sets its own volume (YouTube does, after playback starts) gets Anki's back, unless you just changed
  // it yourself on the page (a click or key in the last 1.5 s).
  let touched = 0;
  for (const ev of ["pointerdown", "keydown", "wheel"]) addEventListener(ev, () => { touched = Date.now(); }, true);
  // Paused from Anki: a video the site starts by itself (autoplay, the next one) waits too; your own click plays it.
  addEventListener("play", (e) => {
    if (window.__bdPaused && Date.now() - touched > 1500) { e.target.__bdHeld = true; e.target.pause(); }
  }, true);
  addEventListener("volumechange", (e) => {
    const v = window.__bdVol, m = e.target;
    if (typeof v === "number" && Date.now() - touched > 1500 && Math.abs(m.volume - v) > 0.01) m.volume = v;
  }, true);
  // A site's own full-screen button fills this window (already right behind Anki, as big as Anki) instead of
  // a screen of its own, which macOS would put on another desktop, away from Anki. (The idea of the open-source
  // "Windowed" extension.) Esc or the site's own button go back.
  const fillCss = document.createElement("style");
  fillCss.textContent = "[data-bd-fill]{position:fixed!important;inset:0!important;width:100%!important;"
    + "height:100%!important;max-width:none!important;max-height:none!important;margin:0!important;border:0!important;"
    + "box-sizing:border-box!important;"
    + "z-index:2147483647!important;background:#000!important;transform:none!important}"
    + "html[data-bd-filling],html[data-bd-filling] body{overflow:hidden!important}";
  let filled = null;
  const announce = (el) => {  // from the element up to the page, as a real full-screen change is
    for (const n of ["fullscreenchange", "webkitfullscreenchange"]) (el.isConnected ? el : document).dispatchEvent(new Event(n, { bubbles: true }));
  };
  const fill = function () {
    const el = this;
    if (filled !== el) {
      if (filled) filled.removeAttribute("data-bd-fill");
      if (!fillCss.isConnected) (document.head || document.documentElement).appendChild(fillCss);
      filled = el;
      el.setAttribute("data-bd-fill", "");
      document.documentElement.setAttribute("data-bd-filling", "");
      if (window !== top) parent.postMessage({ __bdFill: true }, "*");  // the frame around it fills its page too
      announce(el);
    }
    return Promise.resolve();
  };
  const unfill = function () {
    if (filled) {
      const el = filled;
      filled = null;
      el.removeAttribute("data-bd-fill");
      document.documentElement.removeAttribute("data-bd-filling");
      if (window !== top) parent.postMessage({ __bdFill: false }, "*");
      announce(el);
    }
    return Promise.resolve();
  };
  for (const n of ["requestFullscreen", "webkitRequestFullscreen", "webkitRequestFullScreen"]) Element.prototype[n] = fill;
  HTMLVideoElement.prototype.webkitEnterFullscreen = fill;
  for (const n of ["exitFullscreen", "webkitExitFullscreen", "webkitCancelFullScreen"]) Document.prototype[n] = unfill;
  for (const n of ["fullscreenElement", "webkitFullscreenElement", "webkitCurrentFullScreenElement"]) {
    Object.defineProperty(Document.prototype, n, { get: () => filled, configurable: true });
  }
  for (const n of ["fullscreen", "webkitIsFullScreen"]) {
    Object.defineProperty(Document.prototype, n, { get: () => !!filled, configurable: true });
  }
  addEventListener("keydown", (e) => { if (e.key === "Escape" && filled) { e.stopPropagation(); unfill(); } }, true);
  addEventListener("message", (e) => {
    if (!e.data || typeof e.data.__bdFill !== "boolean") return;
    for (const f of document.querySelectorAll("iframe")) {
      if (f.contentWindow === e.source) { if (e.data.__bdFill) fill.call(f); else if (filled === f) unfill(); }
    }
  });
})()"""

MEDIA_JS = """(() => {
  const ms = Array.from(document.querySelectorAll("video, audio"));
  for (const f of document.querySelectorAll("iframe")) {
    try { ms.push(...f.contentDocument.querySelectorAll("video, audio")); } catch (_) {}
  }
  const act = %s;
  if (typeof act.volume === "number") { window.__bdVol = act.volume; for (const m of ms) m.volume = act.volume; }
  if (typeof act.pause === "boolean") window.__bdPaused = act.pause;
  // Anki resumes only what it paused: a video you paused yourself on the page stays paused.
  if (act.pause === true) for (const m of ms) { if (!m.paused) { m.__bdHeld = true; m.pause(); } }
  if (act.pause === false) for (const m of ms) if (m.__bdHeld) { m.__bdHeld = false; if (m.paused) m.play().catch(() => {}); }
  return { media: ms.length, paused: ms.length ? ms.every((m) => m.paused) : null };
})()"""


def _app_path(name: str):
    for root in ("/Applications", os.path.expanduser("~/Applications")):
        exe = os.path.join(root, name + ".app", "Contents", "MacOS", name)
        if os.path.isfile(exe) and os.access(exe, os.X_OK):
            return exe
    return None


def default_browser_id() -> str:
    """The bundle id of the browser that opens web links, or "" if it can't be read."""
    path = os.path.expanduser("~/Library/Preferences/com.apple.LaunchServices/com.apple.launchservices.secure.plist")
    try:
        with open(path, "rb") as f:
            data = plistlib.load(f)
    except Exception:
        return ""
    for h in data.get("LSHandlers") or []:
        if isinstance(h, dict) and h.get("LSHandlerURLScheme") in ("https", "http"):
            bid = h.get("LSHandlerRoleAll")
            if isinstance(bid, str):
                return bid.lower()
    return ""


def find_browser():
    """(name, program path) of the browser to use: the default browser if it is Chrome-family,
    otherwise the first one installed. None if there is none (or this isn't a Mac)."""
    if not IS_MAC:
        return None
    want = default_browser_id()
    order = sorted(BROWSERS, key=lambda b: b[0].lower() != want)
    for _bid, name in order:
        exe = _app_path(name)
        if exe:
            return name, exe
    return None


def profile_dir(base: str) -> str:
    """The player's own browser profile, made private to this account, with the privacy settings in place."""
    path = os.path.join(base, "backdrop_player")
    os.makedirs(path, exist_ok=True)
    os.chmod(path, 0o700)
    prefs = os.path.join(path, "Default", "Preferences")
    if not os.path.exists(prefs):
        os.makedirs(os.path.dirname(prefs), exist_ok=True)
        os.chmod(os.path.dirname(prefs), 0o700)
        with open(prefs, "w") as f:
            json.dump(PREFS, f)
        os.chmod(prefs, 0o600)
    return path


def scrub(path: str) -> None:
    """Delete what the browser recorded about what was watched (not the sign-ins). Only while it is closed."""
    prof = os.path.join(path, "Default")
    for name in SCRUB:
        p = os.path.join(prof, name)
        try:
            if os.path.isdir(p) and not os.path.islink(p):
                shutil.rmtree(p, ignore_errors=True)
            elif os.path.lexists(p):
                os.remove(p)
        except OSError:
            pass


def forget_all(base: str) -> None:
    """Remove the player's profile entirely (signs out of every site)."""
    shutil.rmtree(os.path.join(base, "backdrop_player"), ignore_errors=True)


class Player:
    """One browser window under Anki's control. Every call returns at once; answers and events come back
    through post() on Anki's main thread. on_event(kind, data) gets:
      "ready" {}            the page is attached and can be controlled
      "info" {url, title}   the page changed
      "key" "down"|"up"     the peek key in the page
      "closed" {}           the window or the browser went away (closed by the user, or crashed)"""

    def __init__(self, exe: str, profile: str, post, on_event):
        self.exe, self.profile, self.post, self.on_event = exe, profile, post, on_event
        self.proc = None
        self._w = None
        self._r = None
        self._id = 0
        self._wait = {}
        self._lock = threading.Lock()
        self.target = None
        self.session = None
        self.window = None
        self.ready = False
        self.closed = False
        self._cache = None
        self._queued = []  # page commands sent before the page was attached
        self.info = {"url": "", "title": ""}
        self.peek_key = "P"
        self.volume = None  # the last volume Anki set (0–1), set again after each page load
        self.paused = False  # paused from Anki (kept across page loads)
        self._first_url = None

    # -- launching -------------------------------------------------------------------------------------
    def start(self, url: str, bounds: dict) -> None:
        scrub(self.profile)
        self._first_url = url
        self._cache = tempfile.mkdtemp(prefix="bd-player-cache-")
        to_r, to_w = os.pipe()
        from_r, from_w = os.pipe()
        args = [self.exe, f"--user-data-dir={self.profile}", f"--disk-cache-dir={self._cache}",
                "--remote-debugging-pipe", "--no-first-run", "--no-default-browser-check", "--disable-sync",
                "--disable-extensions", "--disable-component-extensions-with-background-pages",
                "--disable-background-networking", "--disable-breakpad", "--disable-crash-reporter",
                "--metrics-recording-only", "--autoplay-policy=no-user-gesture-required", "--hide-crash-restore-bubble",
                # Anki only places this window; without these two the browser tells every page (and its background
                # workers) it is "controlled by automation", and players such as YouTube stop after ~40 s with
                # "Something went wrong" (tested). --test-type hides the warning bar the first one would show.
                "--disable-blink-features=AutomationControlled", "--test-type",
                f"--window-position={int(bounds['left'])},{int(bounds['top'])}",
                f"--window-size={max(200, int(bounds['width']))},{max(150, int(bounds['height']))}",
                # A plain black placeholder (app windows ignore about:blank); the page itself opens once Anki has
                # set the browser up (see _attached).
                "--app=data:text/html,<title>Backdrop</title><body style='background:%23000'>"]
        # The browser reads commands on fd 3 and writes on fd 4; a shell puts the pipe ends there.
        sh = f'exec "$@" 3<&{to_r} 4>&{from_w}'
        self.proc = subprocess.Popen(["/bin/sh", "-c", sh, "sh", *args], pass_fds=(to_r, from_w),
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, start_new_session=True)
        os.close(to_r)
        os.close(from_w)
        self._w, self._r = to_w, from_r
        threading.Thread(target=self._read, name="backdrop-player", daemon=True).start()
        self.call("Target.setDiscoverTargets", {"discover": True})
        self.call("Target.getTargets", cb=self._found_targets)

    def _found_targets(self, res) -> None:
        if self.target or not res:
            return
        pages = [t for t in res.get("targetInfos") or [] if t.get("type") == "page"]
        if pages:
            self._attach(pages[0])

    def _attach(self, info: dict) -> None:
        self.target = info["targetId"]
        self.info = {"url": info.get("url", ""), "title": info.get("title", "")}
        self.call("Browser.getWindowForTarget", {"targetId": self.target}, cb=self._got_window)
        self.call("Target.attachToTarget", {"targetId": self.target, "flatten": True}, cb=self._attached)

    def _got_window(self, res) -> None:
        if res:
            self.window = res.get("windowId")

    def _attached(self, res) -> None:
        if not res:
            return
        self.session = res.get("sessionId")
        s = self.session
        # The launch switches already keep pages from seeing "controlled by automation"; this covers the page too
        # in case a browser ignores one of them.
        self.call("Emulation.setAutomationOverride", {"enabled": False}, session=s)
        # Not Runtime.enable: sites can detect it (YouTube then refuses to play). The hook is added again after each
        # page load instead, since a site that loads in a fresh process loses it.
        self.call("Runtime.addBinding", {"name": "__bdKey"}, session=s)
        self.call("Page.enable", session=s)
        self.call("Page.addScriptToEvaluateOnNewDocument", {"source": KEY_SCRIPT}, session=s)
        self.call("Runtime.evaluate", {"expression": KEY_SCRIPT}, session=s)
        if self._first_url:
            self.call("Page.navigate", {"url": self._first_url}, session=s)
            self._first_url = None
        self.ready = True
        queued, self._queued = self._queued, []
        for method, params, cb in queued:
            self.call(method, params, session=s, cb=cb)
        self.post(self.on_event, "ready", {})

    # -- the pipe ----------------------------------------------------------------------------------------
    def _rebind(self) -> None:
        if self.ready and self.session:
            self.call("Runtime.addBinding", {"name": "__bdKey"}, session=self.session)
            self.call("Runtime.evaluate", {"expression": "window.__bdPeek=%s" % json.dumps(self.peek_key)},
                      session=self.session)
            if self.volume is not None or self.paused:
                self.media(volume=self.volume, pause=True if self.paused else None)
            # The browser reports a page's title as it starts loading; many sites set the real one later.
            self.call("Runtime.evaluate", {"expression": "[location.href, document.title]", "returnByValue": True},
                      session=self.session, cb=self._got_title)

    def _got_title(self, r) -> None:
        v = ((r or {}).get("result") or {}).get("value")
        if isinstance(v, list) and len(v) == 2 and v[1]:
            self._changed({"url": str(v[0]), "title": str(v[1])})

    def call(self, method: str, params: dict = None, session: str = None, cb=None) -> None:
        if self.closed or self._w is None:
            return
        with self._lock:
            self._id += 1
            i = self._id
            if cb is not None:
                self._wait[i] = cb
        msg = {"id": i, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        try:
            os.write(self._w, json.dumps(msg).encode() + b"\0")
        except OSError:
            self._gone()

    def page_call(self, method: str, params: dict = None, cb=None) -> None:
        """A command for the page itself; held until the page is attached."""
        if self.ready and self.session:
            self.call(method, params, session=self.session, cb=cb)
        else:
            self._queued.append((method, params, cb))

    def _read(self) -> None:
        buf = b""
        fd = self._r
        while True:
            try:
                chunk = os.read(fd, 1 << 16)
            except OSError:
                chunk = b""
            if not chunk:
                break
            buf += chunk
            while b"\0" in buf:
                raw, buf = buf.split(b"\0", 1)
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                self._dispatch(msg)
        self.post(self._gone)

    def _dispatch(self, msg: dict) -> None:
        if "id" in msg:
            with self._lock:
                cb = self._wait.pop(msg["id"], None)
            if cb is not None:
                self.post(cb, msg.get("result") if "error" not in msg else None)
            return
        method, p = msg.get("method"), msg.get("params") or {}
        if method == "Target.targetCreated" and not self.target and (p.get("targetInfo") or {}).get("type") == "page":
            self.post(self._attach, p["targetInfo"])
        elif method == "Target.targetInfoChanged":
            info = p.get("targetInfo") or {}
            if info.get("targetId") == self.target:
                self.post(self._changed, info)
        elif method == "Target.targetDestroyed" and p.get("targetId") == self.target:
            self.post(self._gone)
        elif method in ("Page.frameNavigated", "Page.loadEventFired") and msg.get("sessionId") == self.session:
            if method == "Page.loadEventFired" or not (p.get("frame") or {}).get("parentId"):
                self.post(self._rebind)
        elif method == "Runtime.bindingCalled" and p.get("name") == "__bdKey":
            self.post(self.on_event, "key", "up" if p.get("payload") == "up" else "down")

    def _changed(self, info: dict) -> None:
        new = {"url": info.get("url", ""), "title": info.get("title", "")}
        bare = new["title"].lower()
        if (new["url"] == self.info.get("url") and self.info.get("title")
                and (not bare or bare in new["url"].lower())):
            new["title"] = self.info["title"]  # keep a real title over the bare address the browser reports first
        if new != self.info:
            self.info = new
            self.on_event("info", dict(new))

    def _gone(self) -> None:
        if self.closed:
            return
        self.closed = True
        self.ready = False
        for fd in (self._w, self._r):
            try:
                if fd is not None:
                    os.close(fd)
            except OSError:
                pass
        self._w = self._r = None
        threading.Thread(target=self._cleanup, name="backdrop-player-cleanup", daemon=True).start()
        self.on_event("closed", {})

    def _cleanup(self) -> None:
        """After the browser has quit: wipe history and the cache. Runs off the main thread."""
        try:
            if self.proc is not None:
                self.proc.wait(timeout=15)
        except Exception:
            try:
                self.proc.kill()
                self.proc.wait(timeout=5)
            except Exception:
                return  # still running: leave its files alone; the next start scrubs them
        scrub(self.profile)
        if self._cache:
            shutil.rmtree(self._cache, ignore_errors=True)

    # -- what Anki asks of it --------------------------------------------------------------------------------
    def set_bounds(self, left: int, top: int, width: int, height: int) -> None:
        if self.window is None:
            return
        self.call("Browser.setWindowBounds", {"windowId": self.window, "bounds": {"windowState": "normal"}})
        self.call("Browser.setWindowBounds", {"windowId": self.window, "bounds": {
            "left": int(left), "top": int(top), "width": max(200, int(width)), "height": max(150, int(height))}})

    def minimize(self) -> None:
        if self.window is not None:
            self.call("Browser.setWindowBounds", {"windowId": self.window, "bounds": {"windowState": "minimized"}})

    def navigate(self, url: str) -> None:
        self.page_call("Page.navigate", {"url": url})

    def history(self, step: int) -> None:
        self.page_call("Runtime.evaluate", {"expression": "history.go(%d)" % (-1 if step < 0 else 1)})

    def media(self, volume=None, pause=None, cb=None) -> None:
        act = {}
        if volume is not None:
            act["volume"] = self.volume = max(0.0, min(1.0, float(volume)))
        if pause is not None:
            act["pause"] = self.paused = bool(pause)
        self.page_call("Runtime.evaluate", {"expression": MEDIA_JS % json.dumps(act), "returnByValue": True},
                       cb=(lambda r: cb((r or {}).get("result", {}).get("value"))) if cb else None)

    def set_peek_key(self, key: str) -> None:
        self.peek_key = (key or "P").upper()
        self.page_call("Runtime.evaluate", {"expression": "window.__bdPeek=%s" % json.dumps(self.peek_key)})

    def bring_front(self) -> None:
        """Bring the browser window in front (it becomes the active app)."""
        if self.target:
            self.call("Target.activateTarget", {"targetId": self.target})

    def click(self, x: float, y: float) -> None:
        """A click at a point of the page, for a click Anki caught over the browser's area."""
        for kind in ("mouseMoved", "mousePressed", "mouseReleased"):
            p = {"type": kind, "x": float(x), "y": float(y)}
            if kind != "mouseMoved":
                p.update(button="left", clickCount=1)
            self.page_call("Input.dispatchMouseEvent", p)

    def close(self, wait: bool = False) -> None:
        """Close the browser. wait=True (Anki is closing): wait for it to quit, up to 5 s, and wipe its history
        and cache before returning, since a background clean-up could be cut off when Anki exits."""
        if self.closed:
            return
        self.call("Browser.close")
        proc = self.proc
        if wait and proc is not None:
            try:
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.terminate()
                    proc.wait(timeout=2)
                except Exception:
                    return  # still running: the next start scrubs it
            scrub(self.profile)
            if self._cache:
                shutil.rmtree(self._cache, ignore_errors=True)
            return

        def kill_later():
            try:
                proc.wait(timeout=6)
            except Exception:
                try:
                    proc.terminate()
                except Exception:
                    pass
        if proc is not None:
            threading.Thread(target=kill_later, daemon=True).start()

    @property
    def pid(self):
        return self.proc.pid if self.proc is not None else None
