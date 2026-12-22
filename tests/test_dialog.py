"""Settings window smoke test with real Qt. Run with an Anki Python, offscreen:
   QT_QPA_PLATFORM=offscreen <anki-venv>/bin/python tests/test_dialog.py .
"""
import sys, types
import PyQt6.QtWebEngineWidgets  # must load before QApplication
from PyQt6.QtWidgets import QApplication
app = QApplication(sys.argv)
import aqt, aqt.qt
cfg = {"url": "", "on": False, "strength": 30, "volume": 50}
evals = []
class AM:
    addonFromModule = staticmethod(lambda n: "backdrop_video")
    setWebExports = staticmethod(lambda *a: None)
    getConfig = staticmethod(lambda n: dict(cfg))
    writeConfig = staticmethod(lambda n, c: cfg.update(c))
    setConfigAction = staticmethod(lambda *a: None)
from PyQt6.QtWidgets import QMainWindow, QMenu
win = QMainWindow()
mw = win  # the dialog's parent must be a real widget
mw.addonManager, mw.app, mw.state = AM, app, "review"
mw.form = types.SimpleNamespace(menuTools=QMenu())
mw.web = types.SimpleNamespace(eval=evals.append, setPlaybackRequiresGesture=lambda v: None)
aqt.mw = mw
sys.path.insert(0, sys.argv[1])
app.clipboard().setText("https://youtu.be/M7lc1UVf-VE")
import backdrop_video as b
b.mw = mw
b.tooltip = lambda *a, **k: None
from PyQt6.QtCore import QEvent, QObject
from PyQt6.QtWidgets import QDialog


class LooseWindows(QObject):
    """Notes any widget shown as a window of its own while a dialog is being built. In full screen macOS gives even a
    split-second one its own desktop and slides over to it (the 2026-12-22 Browse kick)."""

    def __init__(self):
        super().__init__()
        self.seen = []

    def eventFilter(self, obj, event):  # noqa: N802 - Qt's name
        if event.type() == QEvent.Type.Show and obj.isWidgetType() and obj.isWindow() and not isinstance(obj, QDialog):
            self.seen.append(f"{type(obj).__name__} {obj.property('text')!r}")
        return False


def no_loose_windows(open_it):
    loose = LooseWindows()
    app.installEventFilter(loose)
    open_it()
    app.removeEventFilter(loose)
    assert not loose.seen, f"shown as separate windows: {loose.seen}"


no_loose_windows(b.open_dialog)
d = b._dialog
# Compact 3-tab Settings dialog: no duplicate sidebar sliders, no Saved Folders / Pre-find Videos clutter.
assert d.tabs.count() == 3
assert [d.tabs.tabText(i).replace("&&", "&") for i in range(3)] == ["Playback", "Side Browser", "Shortcuts & About"]
assert not hasattr(d, "browse_btn") and not hasattr(d, "folder_combo") and not hasattr(d, "folder_list")
assert not hasattr(d, "strength") and not hasattr(d, "plate_opacity") and not hasattr(d, "volume") and not hasattr(d, "quality")
# Tab 1 (Playback): end_mode, peek_key, mini bar + corner, Spotify toggle + queue, yt-dlp helper.
assert d.peek_key.currentData() == "P"
assert d.show_spotify_button.isChecked() is True
d.show_spotify_button.setChecked(False)
assert cfg["show_spotify_button"] is False and any('"show_spotify_button": false' in e for e in evals)
d.show_spotify_button.setChecked(True)
assert cfg["show_spotify_button"] is True
assert d.show_mini_bar.isChecked() is True
assert d.mini_position.currentData() == "right" and d.mini_position.isEnabled() is True
d.mini_position.setCurrentIndex(d.mini_position.findData("left"))
assert cfg["mini_position"] == "left" and any('"mini_position": "left"' in e for e in evals)
d.mini_position.setCurrentIndex(d.mini_position.findData("right"))
assert cfg["mini_position"] == "right"
d.show_mini_bar.setChecked(False)
assert cfg["show_mini_bar"] is False and any('"show_mini_bar": false' in e for e in evals) and d.mini_position.isEnabled() is False
d.show_mini_bar.setChecked(True)
assert cfg["show_mini_bar"] is True and d.mini_position.isEnabled() is True
d.end_mode.setCurrentIndex(d.end_mode.findData("saved"))
assert cfg["end_mode"] == "saved"
d.end_mode.setCurrentIndex(d.end_mode.findData("upnext"))
d.peek_key.setCurrentIndex(d.peek_key.findData("O"))
assert cfg["peek_key"] == "O" and any('"peek_key": "O"' in e for e in evals)
d.peek_key.setCurrentIndex(d.peek_key.findData("P"))
assert cfg["peek_key"] == "P"
# Tab 2 (Side Browser): Home page presets + custom URL, side position, stay_signed_in.
assert d.side_position.currentData() == "right"
assert d.side_home_preset.currentData() == "https://www.google.com/"
assert d.side_home_custom.isHidden() is True
d.side_home_preset.setCurrentIndex(d.side_home_preset.findData("https://chatgpt.com/"))
assert cfg["side_browser_home"] == "https://chatgpt.com/" and d.side_home_custom.isHidden() is True
d.side_home_preset.setCurrentIndex(d.side_home_preset.findData("__custom__"))
assert d.side_home_custom.isHidden() is False
d.side_home_custom.setText("amboss.com")
d._on_side_home_custom()
assert cfg["side_browser_home"] == "https://amboss.com", cfg
d.side_home_preset.setCurrentIndex(d.side_home_preset.findData("https://www.google.com/"))
assert cfg["side_browser_home"] == "https://www.google.com/"
d.side_position.setCurrentIndex(d.side_position.findData("left"))
assert cfg["side_position"] == "left" and any('"side_position": "left"' in e for e in evals)
d.side_position.setCurrentIndex(d.side_position.findData("right"))
assert cfg["side_position"] == "right"
# Footer Turn Off button and Favorites preserved on turn_off.
b.add_favorite("https://youtu.be/M7lc1UVf-VE", "Demo")
cfg.update(on=True, url="https://youtu.be/M7lc1UVf-VE")
d.sync_from_config()
assert d.off.isEnabled() is True
d.turn_off()
assert cfg["on"] is False and d.off.isEnabled() is False
assert any(it["url"] == "https://youtu.be/M7lc1UVf-VE" for it in cfg["favorites"]), cfg
assert d.helper_btn is not None and "yt-dlp" in d.helper_btn.text()
assert d.more_btn is not None and "More Add-ons" in d.more_btn.text()
assert d.donate_btn is not None and "Donate" in d.donate_btn.text()
opened_links = []
_orig_open_link = b._open_link
b._open_link = opened_links.append
d.donate_btn.click()
assert opened_links == ["https://ko-fi.com/wheresmydong"], opened_links
assert [name for name, _, _ in b.OTHER_ADDONS] == ["Loadout", "Read Aloud", "Anki Atlas"]
assert all(u.startswith("https://ankiweb.net/shared/info/") for _, u, _ in b.OTHER_ADDONS)
b._open_link = _orig_open_link
d.close(); app.processEvents()
assert b._dialog is None
_orig_pa = b.player_available
b.player_available = lambda: True  # "Play behind Anki" shows only with a Chrome-type browser installed
no_loose_windows(b.open_browse)
b.player_available = _orig_pa
assert b._browse is not None
br = b._browse
assert br._tabs.count() == 1 and not br._play_btn.isHidden() and br._add_btn.isHidden() and br._replace_btn.isHidden()
br._open_tab("https://www.twitch.tv/test_stream", switch=True)
assert br._tabs.count() == 2
assert br._toggle_favorite() is True
assert any(it["url"] == "https://www.twitch.tv/test_stream" for it in cfg["favorites"]), cfg
assert "Favorited" in br._save_btn.text()
assert br._toggle_favorite() is False
assert all(it["url"] != "https://www.twitch.tv/test_stream" for it in cfg["favorites"]), cfg
br._close_tab(1)
assert br._tabs.count() == 1
br._close_tab(0)
assert br._tabs.count() == 1  # closing the last tab opens a clean fresh tab
# When 1 stream is already playing, Browse switches to safe + Add default and demotes Replace Current.
cfg.update(on=True, url="https://www.twitch.tv/live1", urls=["https://www.twitch.tv/live1"])
br._sync_buttons()
assert br._play_btn.isHidden() and not br._add_btn.isHidden() and br._add_btn.isEnabled() and "(1/4)" in br._add_btn.text() and not br._replace_btn.isHidden()
# When 4/4 streams are playing in Backdrop mode, + Add disables cleanly.
cfg.update(on=True, side_by_side=False, urls=["https://a.example/1", "https://a.example/2", "https://a.example/3", "https://a.example/4"])
br._sync_buttons()
assert not br._add_btn.isEnabled() and "Full (4/4)" in br._add_btn.text()
# In Side-by-side mode, Browse caps at 3/3.
cfg.update(on=True, side_by_side=True, urls=["https://a.example/1", "https://a.example/2", "https://a.example/3"])
br._sync_buttons()
assert not br._add_btn.isEnabled() and "Full (3/3)" in br._add_btn.text()
cfg.update(side_by_side=False)
b._browse.close(); app.processEvents()
assert b._browse is None
# Reopening Browse when last URL is already playing opens that site's homepage instead.
b._last_browse_url = "https://www.twitch.tv/live1"
cfg.update(on=True, url="https://www.twitch.tv/live1", urls=["https://www.twitch.tv/live1"])
b.open_browse()
assert b._browse._tabs.widget(0).url().toString() == "https://www.twitch.tv/"
b._browse.close(); app.processEvents()
assert b._browse is None
# Quick links: no Kick; your own links show with a "+" to add the current page. "Stay signed in" keeps logins in
# Anki's main folder (outside the add-on and profile folders that Loadout copies), and forgetting deletes them.
import os, tempfile, shutil as _sh
from PyQt6.QtWidgets import QPushButton as _QPB, QCheckBox as _QCB
base = tempfile.mkdtemp(prefix="bd-base-")
mw.pm = types.SimpleNamespace(base=base)
cfg.update(quick_links=[{"label": "My Site", "url": "https://example.com/"}], stay_signed_in=False, on=False)
b.open_browse()
texts = [w.text() for w in b._browse.findChildren(_QPB)]
assert "Kick" not in texts and "My Site" in texts and "+" in texts and "YouTube" in texts and "Spotify" in texts, texts
stay = [w for w in b._browse.findChildren(_QCB) if w.text() == "Stay signed in"][0]
otr_prof = b._browse._tabs.widget(0).page().profile()
assert not stay.isChecked() and otr_prof.isOffTheRecord() and getattr(otr_prof, "_bd_hardened", False)
# Safety shield banner: blocked pop-up shows bar + "Allow once", clicking opens a new tab.
b._browse._show_blocked("Blocked pop-up to sketchy.example", allow_url="https://sketchy.example/ok")
assert not b._browse._safety_bar.isHidden() and not b._browse._allow_popup_btn.isHidden()
tabs_before = b._browse._tabs.count()
b._browse._allow_popup_btn.click()
assert b._browse._tabs.count() == tabs_before + 1 and b._browse._safety_bar.isHidden()
b._browse._close_tab(b._browse._tabs.count() - 1)
stay.setChecked(True)  # applies to new tabs (and the page you're on)
b._browse._open_tab("https://example.com/a", switch=True)
prof = b._browse._tabs.currentWidget().page().profile()
assert cfg["stay_signed_in"] is True and not prof.isOffTheRecord() and prof.persistentStoragePath().startswith(base), prof.persistentStoragePath()
assert getattr(prof, "_bd_hardened", False) is True
if os.name != "nt":
    assert (os.stat(os.path.join(base, "backdrop_browser")).st_mode & 0o777) == 0o700
assert os.path.isdir(os.path.join(base, "backdrop_browser"))
b._browse.close(); app.processEvents()
cfg.update(stay_signed_in=False)
b.forget_logins()
import time as _t
end = _t.time() + 5
while _t.time() < end: app.processEvents(); _t.sleep(0.05)
assert not os.path.exists(os.path.join(base, "backdrop_browser"))
os.makedirs(os.path.join(base, "backdrop_browser")); b.on_profile_did_open()  # leftovers go at the next start
assert not os.path.exists(os.path.join(base, "backdrop_browser"))
# Replace one stream of several: the page you're on takes that one's place, the others keep playing.
A, B, C = "https://example.com/a1", "https://example.com/b2", "https://example.com/c3"
cfg.update(on=True, url=A, urls=[A, B], muted=[B])
b.open_browse()
b._browse._open_tab(C, switch=True)
b._browse._tabs.currentWidget().setUrl(__import__("PyQt6.QtCore", fromlist=["QUrl"]).QUrl(C))
end = _t.time() + 3
while _t.time() < end and b._browse._tabs.currentWidget().url().toString() != C: app.processEvents(); _t.sleep(0.05)
_real_refresh, b.refresh = b.refresh, (lambda *a, **k: None)  # no live-stream helper in this test
b._browse._pick_replace(A)
b.refresh = _real_refresh
assert cfg["urls"] == [C, B] and cfg["muted"] == [B], (cfg["urls"], cfg["muted"])
b._browse.close(); app.processEvents()
# Direct-to-video Browse opening: opens exact page (not homepage fallback), reuses existing matching tab, adds new tab for another URL.
D1, D2 = "https://example.com/watch1", "https://example.com/watch2"
cfg.update(on=True, url=D1, urls=[D1])
b.open_browse(D1)
assert b._browse._tabs.count() == 1 and b._browse._tabs.currentWidget().url().toString().rstrip("/") == D1, b._browse._tabs.currentWidget().url().toString()
b.open_browse(D1)  # already open in tab 0: switches without duplicating
assert b._browse._tabs.count() == 1
b.open_browse(D2)  # different video: opens a new tab and switches to it
assert b._browse._tabs.count() == 2 and b._browse._tabs.currentWidget().url().toString().rstrip("/") == D2, b._browse._tabs.currentWidget().url().toString()
b._browse.close(); app.processEvents()
# Spotify Live Queue button in Settings + guided setup dialog validation
assert hasattr(d, "spotify_queue_btn") and "Live Queue" in d.spotify_queue_btn.text()
b.open_spotify_queue_setup()
sd = b._spotify_queue_dialog
assert sd is not None and "127.0.0.1:43821/spotify/callback" in sd.uri_edit.text()
sd.copy_uri_btn.click()
assert app.clipboard().text() == "http://127.0.0.1:43821/spotify/callback"
sd.cid_edit.setText("bad")
sd._start_auth()
assert "32-character Client ID" in sd.status_lbl.text() and not sd._auth_in_progress
# End-to-end loopback OAuth callback across Python thread -> main-thread Qt QTimer marshaling
auth_urls = []
ex_calls = []
_orig_open_auth = b._open_link
_orig_exchange = b.spotify.api_exchange_code
_orig_tm_dlg = getattr(mw, "taskman", None)
class _FakeFut:
    def __init__(self, val): self._val = val
    def result(self): return self._val
mw.taskman = types.SimpleNamespace(
    run_in_background=lambda fn, done=None: done(_FakeFut(fn())) if done else None,
)
b._open_link = auth_urls.append
b.spotify.api_exchange_code = lambda *a: (ex_calls.append(a), {"ok": True})[1]
try:
    sd.cid_edit.setText("abcdef0123456789abcdef0123456789")
    sd._start_auth()
    assert len(auth_urls) == 1 and sd._auth_in_progress
    from urllib.parse import urlparse, parse_qs
    import urllib.request as _ur
    q = parse_qs(urlparse(auth_urls[0]).query)
    cb_uri = q["redirect_uri"][0]
    cb_state = q["state"][0]
    with _ur.urlopen(f"{cb_uri}?code=testcode&state={cb_state}", timeout=3) as resp:
        assert resp.status == 200 and b"Spotify Queue Connected" in resp.read()
    end_cb = _t.time() + 2.5
    while _t.time() < end_cb and b._spotify_queue_dialog is not None:
        app.processEvents()
        _t.sleep(0.02)
    assert ex_calls and ex_calls[0][2] == "testcode", ex_calls
    assert b._spotify_queue_dialog is None
finally:
    b._open_link = _orig_open_auth
    b.spotify.api_exchange_code = _orig_exchange
    if _orig_tm_dlg is None:
        delattr(mw, "taskman")
    else:
        mw.taskman = _orig_tm_dlg
    if b._spotify_queue_dialog is not None:
        b._spotify_queue_dialog.reject(); app.processEvents()
cfg.update(stay_signed_in=False, on=False)
_sh.rmtree(base, ignore_errors=True)
# Glass mode and live sidebar duplicates are gone from Settings; Shortcuts & About has both shortcuts.
assert not hasattr(d, "glass") and not hasattr(d, "glass_bg")
assert not hasattr(d, "true_transparency") and not hasattr(d, "resize_cards") and not hasattr(d, "side_by_side")
assert hasattr(d, "dialog_shortcut") and hasattr(d, "side_browser_shortcut")
assert "glass" not in cfg, cfg
print("dialog ok", aqt.qt.QT_VERSION_STR if hasattr(aqt.qt, "QT_VERSION_STR") else "")
