"""Backdrop audit on a real computer (made for the Windows PC; also runs on a Mac). It opens a separate, throwaway Anki
with the packaged add-on, plays videos, presses the real buttons, and writes PASS/FAIL to results-<computer>.txt here.
Your own Anki, decks and settings are never touched and can stay open. Takes about 5 minutes; leave its window alone.

    python run.py            (python 3.9+; needs nothing installed)
"""
import os, pathlib, pickle, platform, random, shutil, sqlite3, subprocess, sys, tempfile, time, zipfile

HERE = pathlib.Path(__file__).resolve().parent
PACKAGE = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parents[1] / "dist" / "backdrop_video-ankiweb.ankiaddon"
WIN = sys.platform == "win32"
env = os.environ


def anki():
    if env.get("BACKDROP_AUDIT_ANKI"):  # a particular Anki, e.g. an unpacked other version
        return env["BACKDROP_AUDIT_ANKI"]
    if WIN:
        spots = [pathlib.Path(env[k]) / p for k, p in (("LOCALAPPDATA", "Programs/Anki/anki.exe"), ("PROGRAMFILES", "Anki/anki.exe"),
                                                       ("LOCALAPPDATA", "Programs/Anki/anki-console.exe")) if k in env]
    else:
        spots = [pathlib.Path("/Applications/Anki.app/Contents/MacOS/Anki")]
    found = next((p for p in spots if p.is_file()), None) or shutil.which("anki")
    return str(found) if found else sys.exit("Anki was not found. Looked in: " + ", ".join(map(str, spots)))


def real_base():
    return pathlib.Path(env["APPDATA"]) / "Anki2" if WIN else pathlib.Path.home() / "Library/Application Support/Anki2"


def main():
    exe = anki()
    out = HERE / f"results-{'windows' if WIN else 'mac'}.txt"
    base = pathlib.Path(tempfile.mkdtemp(prefix="backdrop-audit-"))
    addon, kit = base / "addons21" / "112379335", base / "addons21" / "0_audit"
    (addon / "user_files").mkdir(parents=True)
    kit.mkdir()
    with zipfile.ZipFile(PACKAGE) as z:
        z.extractall(addon)
    helper = real_base() / "addons21" / "112379335" / "user_files" / "yt-dlp.zip"
    if helper.is_file():
        shutil.copy(helper, addon / "user_files")
    if not WIN and (real_base() / "backdrop_converter").is_dir():
        shutil.copytree(real_base() / "backdrop_converter", base / "backdrop_converter")
    shutil.copy(HERE / "driver.py", kit / "__init__.py")
    db = sqlite3.connect(base / "prefs21.db")
    db.execute("create table profiles (name text primary key collate nocase, data blob not null)")
    meta = dict(ver=0, updates=False, created=int(time.time()), id=random.randrange(2**40), lastMsg=0, suppressUpdate=True,
                firstRun=False, defaultLang="en_US", check_for_updates=False, check_for_addon_updates=False)
    prof = dict(mainWindowGeom=None, mainWindowState=None, numBackups=50, lastOptimize=int(time.time()), searchHistory=[],
                syncKey=None, syncMedia=True, autoSync=False, allowHTML=False, importMode=1, lastColour="#00f", stripHTML=True,
                deleteMedia=False)
    for n, d in (("_global", meta), ("Test", prof)):
        db.execute("insert into profiles values (?,?)", (n, pickle.dumps(d, protocol=4)))
    db.commit()
    db.close()
    out.write_text(f"Backdrop audit, {time.strftime('%Y-%m-%d %H:%M')}, {platform.platform()}, {platform.machine()}\n"
                   f"package {PACKAGE.stat().st_size} bytes, video helper {'found' if helper.is_file() else 'MISSING (will be fetched)'}\n",
                   encoding="utf-8")
    print("Opening a separate test Anki. Leave its window alone for about 5 minutes; your own Anki is not touched.")
    p = subprocess.Popen([exe, "-b", str(base), "-p", "Test"],
                         env={**env, "BACKDROP_AUDIT_OUT": str(out), "ANKI_SINGLE_INSTANCE_KEY": "backdrop-audit"})
    end, shown = time.time() + 540 * float(env.get("BACKDROP_AUDIT_SLOW") or 1), 0
    while time.time() < end:
        time.sleep(1)
        text = out.read_text(encoding="utf-8", errors="replace")
        print(text[shown:], end="", flush=True)
        shown = len(text)
        if "\nDONE" in text or "\nSTOPPED" in text:
            break
    else:
        with out.open("a", encoding="utf-8") as f:
            f.write("STOPPED: the test Anki did not finish in 9 minutes\n")
        p.terminate()
    time.sleep(6)  # it closes itself
    shutil.rmtree(base, ignore_errors=True)
    print("\nSaved to", out)


main()
