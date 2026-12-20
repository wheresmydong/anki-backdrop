"""Run a separate test Anki (Mac), next to the user's own Anki and never touching it.

    <Anki.app's python3.13> tests/live_anki.py <base-dir> [--with onigiri,1227298382,566866599] [--no-launch]

- <base-dir> is a throwaway Anki folder (use the session scratchpad). It gets its own profile
  "Test" with 5 neutral cards, English, and every update check off (AnkiWeb's "Update add-ons"
  would otherwise replace the test build).
- Copies backdrop_video/ into <base>/addons21/112379335 (fresh copy each run) plus the test kit,
  and optionally copies other add-ons' code from the user's addons21 (never their user_files).
- Starts Anki.app's own Python + Qt with ANKI_SINGLE_INSTANCE_KEY=bdtest (so it can't talk to
  the user's Anki) and QTWEBENGINE_REMOTE_DEBUGGING=9333 (pages are drivable over CDP).
- The test kit runs <base>/cmd.py inside Anki when it appears (then deletes it) and writes what it
  printed to <base>/out.txt; it records the main window's macOS window number in <base>/win.txt.
"""
import os, shutil, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(os.path.dirname(HERE), "backdrop_video")
APP_PKGS = "/Applications/Anki.app/Contents/Resources/app_packages"
PY = os.path.expanduser("~/.local/share/uv/python/cpython-3.13.5-macos-aarch64-none/bin/python3.13")
USER_ADDONS = os.path.expanduser("~/Library/Application Support/Anki2/addons21")
SKIP = shutil.ignore_patterns("user_files", "__pycache__", "meta.json", "*.log", "backups", "*.before-*")

KIT = r'''
import io, os, contextlib, traceback, ctypes, ctypes.util
from aqt import mw, gui_hooks
from aqt.qt import QTimer
BASE = mw.pm.base

def _win_number():
    try:
        objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library("objc"))
        objc.sel_registerName.restype = ctypes.c_void_p
        f = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(("objc_msgSend", objc))
        g = ctypes.CFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p)(("objc_msgSend", objc))
        w = f(int(mw.winId()), objc.sel_registerName(b"window"))
        return g(w, objc.sel_registerName(b"windowNumber"))
    except Exception:
        return -1

def _poll():
    path = os.path.join(BASE, "cmd.py")
    if not os.path.exists(path):
        return
    code = open(path).read()
    os.remove(path)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            exec(compile(code, "cmd.py", "exec"), {"mw": mw, "__name__": "cmd"})
        except Exception:
            traceback.print_exc(file=buf)
    with open(os.path.join(BASE, "out.txt"), "w") as fh:
        fh.write(buf.getvalue())

def _opened():
    col = mw.col
    if col.note_count() == 0:
        model = col.models.by_name("Basic")
        for i in range(1, 6):
            n = col.new_note(model)
            n["Front"] = f"Test card {i}: what is the capital of country {i}?"
            n["Back"] = f"Answer {i}"
            col.add_note(n, col.decks.id("Default"))
    mw.setGeometry(40, 60, 1000, 700)
    QTimer.singleShot(1500, lambda: open(os.path.join(BASE, "win.txt"), "w").write(str(_win_number())))

from aqt.qt import Qt as _Qt
with open(os.path.join(BASE, "created_at_load.txt"), "w") as _fh:  # was the window already made when add-ons loaded?
    _fh.write(str(mw.testAttribute(_Qt.WidgetAttribute.WA_WState_Created)))
gui_hooks.profile_did_open.append(_opened)
_t = QTimer(mw)
_t.timeout.connect(_poll)
_t.start(400)
'''


def bootstrap(base: str) -> None:
    sys.path.insert(0, APP_PKGS)
    from aqt.profiles import ProfileManager
    if os.path.exists(os.path.join(base, "prefs21.db")):
        return
    os.makedirs(base, exist_ok=True)
    pm = ProfileManager(ProfileManager.get_created_base_folder(base))
    pm.setupMeta()
    pm.meta["defaultLang"] = "en_US"
    pm.meta["firstRun"] = False
    pm.create("Test")
    pm.load("Test")
    pm.set_check_for_addon_updates(False)
    pm.set_update_check(False)
    pm.save()


def install(base: str, extra: list[str]) -> None:
    addons = os.path.join(base, "addons21")
    os.makedirs(addons, exist_ok=True)
    dst = os.path.join(addons, "112379335")
    keep = os.path.join(dst, "meta.json")
    meta = open(keep).read() if os.path.exists(keep) else None
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(SRC, dst, ignore=shutil.ignore_patterns("__pycache__"))
    with open(keep, "w") as fh:  # keeps the test's settings between runs; updates stay off
        fh.write(meta or '{"name": "Backdrop Video (test)", "mod": 0, "update_enabled": false, "disabled": false}')
    kit = os.path.join(addons, "bd_testkit")
    os.makedirs(kit, exist_ok=True)
    with open(os.path.join(kit, "__init__.py"), "w") as fh:
        fh.write(KIT)
    for folder in extra:
        src = os.path.join(USER_ADDONS, folder)
        if os.path.isdir(src) and not os.path.exists(os.path.join(addons, folder)):
            shutil.copytree(src, os.path.join(addons, folder), ignore=SKIP)
            with open(os.path.join(addons, folder, "meta.json"), "w") as fh:
                fh.write('{"mod": 0, "update_enabled": false, "disabled": false}')


def launch(base: str) -> subprocess.Popen:
    env = {**os.environ, "PYTHONPATH": APP_PKGS, "ANKI_SINGLE_INSTANCE_KEY": "bdtest"}
    if not os.environ.get("BD_NO_CDP"):  # BD_NO_CDP=1: no debugging port (sites can treat a debuggable browser as a bot)
        env["QTWEBENGINE_REMOTE_DEBUGGING"] = "9333"
    log = open(os.path.join(base, "anki.log"), "w")
    return subprocess.Popen([PY, "-c", "import aqt; aqt.run()", "-b", base, "-p", "Test"],
                            env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)


if __name__ == "__main__":
    base = os.path.abspath(sys.argv[1])
    extra = []
    if "--with" in sys.argv:
        extra = [x for x in sys.argv[sys.argv.index("--with") + 1].split(",") if x]
    bootstrap(base)
    install(base, extra)
    if "--no-launch" not in sys.argv:
        p = launch(base)
        print("test Anki pid", p.pid)
