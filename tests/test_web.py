"""Real Chromium CSS/JS checks for Reviewer & Overview themes. Run with Anki Python offscreen:
   QT_QPA_PLATFORM=offscreen <anki-venv>/bin/python tests/test_web.py
"""
import json
import os
import sys

if os.environ.get("QT_QPA_PLATFORM") == "offscreen":  # no window, no graphics chip: with it the engine loses its drawing context and can crash
    os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu --mute-audio")
import PyQt6.QtWebEngineWidgets  # must load before QApplication
from PyQt6.QtCore import QEventLoop, QTimer
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import QApplication

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CSS = open(os.path.join(ROOT, "backdrop_video", "web", "backdrop.css"), encoding="utf-8").read()
JS = open(os.path.join(ROOT, "backdrop_video", "web", "backdrop.js"), encoding="utf-8").read()

app = QApplication(sys.argv)
view = QWebEngineView()
view.resize(1280, 800)
view.show()
page = view.page()


def run_html(html: str, js_check: str):
    loop = QEventLoop()
    page.loadFinished.connect(lambda _ok: loop.quit())
    page.setHtml(html)
    loop.exec()
    page.loadFinished.disconnect()
    out = []
    page.runJavaScript(js_check, lambda v: (out.append(v), loop.quit()))
    loop.exec()
    return out[0]


# 1. Reviewer with AnKing night-mode card + Onigiri body::before wallpaper + wide viewport check.
reviewer_html = f"""<!doctype html>
<html class="night-mode">
<head>
<style>
body.card.nightMode {{ background-color: #272828 !important; color: #fff; margin: 20px; }}
body::before {{ content: ''; position: fixed; inset: 0; background: red; z-index: 0; }}
.timer {{ margin: 12em auto auto auto; }}
</style>
<style>{CSS}</style>
<script>{JS}</script>
</head>
<body class="card nightMode" style="width:1280px">
<div id="qa">Short card<div class="timer"></div><div id="pop" style="position:fixed;left:10px;top:10px;">P</div></div>
</body>
</html>"""

res = run_html(
    reviewer_html,
    """(() => {
      backdrop.start({on:true, plate:true, lite:false, picture:true, panel:false, auto_scale:false,
        url:"https://example.com/v.webm", kind:"video", src:"", start:0,
        strength:100, volume:50, paused:true, title:"", recent:[]});
      const qa = document.getElementById("qa");
      const qaRect = qa.getBoundingClientRect();
      const popRect = document.getElementById("pop").getBoundingClientRect();
      const before = getComputedStyle(qa, "::before");
      const bodyBefore = getComputedStyle(document.body, "::before");
      const bodyBg = getComputedStyle(document.body).backgroundColor;
      // Check fixed plate width & steady min-height across short/long cards and AnKing 10s "!" timer lines.
      const shortWidth = qaRect.width;
      const shortHeight = qaRect.height;
      document.querySelector("#qa .timer").innerHTML = "<span style='color:#CC5B5B'>!<br/>!<br/>!<br/>!<br/>!<br/>!</span>";
      const afterTimerHeight = qa.getBoundingClientRect().height;
      qa.firstChild.textContent = "A ".repeat(200);
      const longWidth = qa.getBoundingClientRect().width;
      backdrop.start({on:true, plate:true, lite:false, picture:true, panel:false, auto_scale:false,
        url:"https://example.com/v.webm", kind:"video", src:"", start:0,
        strength:100, volume:15, paused:true, title:"", recent:[]});
      const vidVol = document.querySelector("#bd-layer video").volume;
      return {
        bodyBg,
        bodyBeforeContent: bodyBefore.content,
        qaWidth: shortWidth,
        shortHeight,
        afterTimerHeight,
        longWidth,
        beforeBg: before.backgroundColor,
        beforeFilter: before.backdropFilter || before.webkitBackdropFilter || "",
        popLeft: popRect.left,
        vidVol,
      };
    })()""",
)
assert res["bodyBg"] == "rgba(0, 0, 0, 0)", res
assert res["bodyBeforeContent"] == "none", res
assert res["qaWidth"] == 760 and res["longWidth"] == 760, res  # consistent fixed card width, not adaptive
assert res["shortHeight"] >= 300 and res["afterTimerHeight"] == res["shortHeight"], res  # steady height & no 10s jump
assert "39, 40, 40" in res["beforeBg"] and "0.62" in res["beforeBg"], res
assert "blur(" in res["beforeFilter"], res
assert res["popLeft"] == 10, res  # position:fixed inside #qa stays viewport-relative
assert abs(res["vidVol"] - 0.15) < 0.01, res

# 2. Stock Anki Overview gets bd-stock-over plate; Onigiri/Synapse Overview makes wrappers transparent & boxes translucent.
stock_over = run_html(
    f"<!doctype html><html><head><style>{CSS}</style><script>{JS}</script></head>"
    "<body><center><table><tr><td>Deck</td></tr></table></center></body></html>",
    """(() => {
      backdrop.start({on:true, plate:false, lite:false, picture:true, panel:false,
        url:"https://example.com/v.webm", kind:"video", src:"", start:0,
        strength:100, volume:50, paused:true, title:"", recent:[]});
      return document.documentElement.classList.contains("bd-stock-over");
    })()""",
)
assert stock_over is True

synapse_over = run_html(
    f"""<!doctype html><html><head>
    <style>#overview-wrapper {{ background: #111 !important; }} .white-box {{ background: rgb(30, 30, 35); }}</style>
    <style>{CSS} * {{ transition: none !important; }}</style><script>{JS}</script></head>
    <body><div id="overview-wrapper"><div class="white-box">Stats</div></div></body></html>""",
    """(() => {
      backdrop.start({on:true, plate:false, lite:false, picture:true, panel:false,
        url:"https://example.com/v.webm", kind:"video", src:"", start:0,
        strength:100, volume:50, paused:true, title:"", recent:[]});
      return {
        stock: document.documentElement.classList.contains("bd-stock-over"),
        wrapBg: getComputedStyle(document.getElementById("overview-wrapper")).backgroundColor,
        boxBg: getComputedStyle(document.querySelector(".white-box")).backgroundColor,
      };
    })()""",
)
assert synapse_over["stock"] is False, synapse_over
assert synapse_over["wrapBg"] == "rgba(0, 0, 0, 0)", synapse_over
assert "0.62" in synapse_over["boxBg"], synapse_over

# 3. Software rendering (lite:true) disables glass blur, plain P triggers peek, Shift+P does not pause/peek.
lite_res = run_html(
    f"<!doctype html><html><head><style>body {{ background: #fff; }}</style><style>{CSS} * {{ transition: none !important; }}</style><script>{JS}</script></head>"
    "<body><div id='qa'>Light card</div></body></html>",
    """(() => {
      const cmds = [];
      window.pycmd = (m) => cmds.push(m);
      backdrop.start({on:true, plate:true, lite:true, picture:true, panel:false,
        url:"https://example.com/v.webm", kind:"video", src:"", start:0,
        strength:100, volume:50, paused:true, title:"", recent:[]});
      const before = getComputedStyle(document.getElementById("qa"), "::before");
      const filter = before.backdropFilter || before.webkitBackdropFilter || "none";
      const bg = before.backgroundColor;
      document.dispatchEvent(new KeyboardEvent("keydown", {key: "P", shiftKey: true, bubbles: true}));
      const shiftPeek = document.documentElement.classList.contains("bd-peek");
      document.dispatchEvent(new KeyboardEvent("keydown", {key: "p", bubbles: true}));
      const peeking = document.documentElement.classList.contains("bd-peek");
      const peekOp = getComputedStyle(document.body).opacity;  // the whole page clears, backdrop stays
      const peekPtr = getComputedStyle(document.body).pointerEvents;
      document.dispatchEvent(new KeyboardEvent("keyup", {key: "p", bubbles: true}));
      const unpeekOp = getComputedStyle(document.body).opacity;
      return {filter, bg, shiftPeek, cmds, peeking, peekOp, peekPtr, unpeekOp, stillPeeking: document.documentElement.classList.contains("bd-peek")};
    })()""",
)
assert lite_res["filter"] == "none", lite_res
assert "255, 255, 255" in lite_res["bg"], lite_res
assert not lite_res["shiftPeek"] and lite_res["cmds"] == [], lite_res
assert lite_res["peeking"] and not lite_res["stillPeeking"] and lite_res["peekOp"] == "0" and lite_res["peekPtr"] == "none" and lite_res["unpeekOp"] == "1", lite_res

# 4. Sidebar quality pills + seek bar visibility (hidden on live streams, shown for seekable videos).
panel_res = run_html(
    f"<!doctype html><html><head><style>{CSS}</style><script>{JS}</script></head>"
    "<body><div id='qa'>Card</div></body></html>",
    """(() => {
      const cmds = [];
      window.pycmd = (m) => cmds.push(m);
      backdrop.start({on:true, plate:true, lite:false, picture:true, panel:true,
        url:"https://www.twitch.tv/live", kind:"video", src:"", start:0, live:true,
        strength:50, volume:50, quality:"480", paused:true, title:"Live", recent:[]});
      const liveSeekHidden = !document.querySelector("#bd-panel .bd-seek");
      const activeBefore = document.querySelector("#bd-panel .bd-pill.bd-active").dataset.quality;
      document.querySelector("#bd-panel .bd-pill[data-quality='720']").click();
      const activeAfter = document.querySelector("#bd-panel .bd-pill.bd-active").dataset.quality;
      // Switch to a YouTube embed, simulate infoDelivery with duration & currentTime, click title to open full-width seek.
      backdrop.start({on:true, plate:true, lite:false, picture:true, panel:true,
        url:"https://youtu.be/M7lc1UVf-VE", kind:"youtube", src:"https://www.youtube.com/embed/M7lc1UVf-VE?enablejsapi=1",
        start:0, live:false, strength:50, volume:50, quality:"720", paused:true, title:"", recent:[]});
      const iframeWin = document.querySelector("#bd-layer iframe").contentWindow;
      window.dispatchEvent(new MessageEvent("message", {
        source: iframeWin,
        data: JSON.stringify({event: "infoDelivery", info: {duration: 600, currentTime: 125}})
      }));
      document.querySelector("#bd-panel .bd-slot-name").click();
      const vodSeekHidden = !document.querySelector("#bd-panel .bd-seek");
      const seekLabel = document.querySelector("#bd-panel .bd-seek-time").textContent;
      const seekInput = document.querySelector("#bd-panel .bd-seek input");
      seekInput.value = "300";
      seekInput.dispatchEvent(new Event("change", {bubbles: true}));
      const afterSeekLabel = document.querySelector("#bd-panel .bd-seek-time").textContent;
      // If YouTube reports isLive:true later, seek closes and hides even if duration was non-zero.
      window.dispatchEvent(new MessageEvent("message", {
        source: iframeWin,
        data: JSON.stringify({event: "infoDelivery", info: {videoData: {isLive: true}, duration: 14400, currentTime: 500}})
      }));
      const ytLiveSeekHidden = !document.querySelector("#bd-panel .bd-seek");
      return {cmds, liveSeekHidden, activeBefore, activeAfter, vodSeekHidden, seekLabel, afterSeekLabel, ytLiveSeekHidden};
    })()""",
)
assert panel_res["liveSeekHidden"] is True, panel_res
assert panel_res["activeBefore"] == "480" and panel_res["activeAfter"] == "720", panel_res
assert any(c == 'backdrop:set:{"quality":"720"}' for c in panel_res["cmds"]), panel_res
assert panel_res["vodSeekHidden"] is False and panel_res["seekLabel"] == "2:05 / 10:00", panel_res
assert panel_res["afterSeekLabel"] == "5:00 / 10:00", panel_res
assert any(c == "backdrop:time:300" for c in panel_res["cmds"]), panel_res
assert panel_res["ytLiveSeekHidden"] is True, panel_res

# 5. Edge-to-edge fill_screen (cover when on, contain when off/side/multi), page iframes never overscan, and window resize fits 100vw x 100vh.
fit_res = run_html(
    f"<!doctype html><html><head><style>{CSS} * {{ transition: none !important; }}</style><script>{JS}</script></head>"
    "<body><div id='qa'>Card</div></body></html>",
    """(() => {
      // Single video with fill_screen default (true) covers viewport edge-to-edge.
      backdrop.start({on:true, plate:true, lite:false, picture:true, panel:false, auto_scale:false,
        url:"https://example.com/v.webm", kind:"video", src:"", start:0,
        strength:100, volume:50, paused:true, title:"", recent:[]});
      const vRect = document.querySelector("#bd-layer video").getBoundingClientRect();
      const vCs = getComputedStyle(document.querySelector("#bd-layer video"));
      const fillOnClass = document.documentElement.classList.contains("bd-fill");
      const objectFitCover = vCs.objectFit;
      const videoTransform = vCs.transform;
      // Turning fill_screen off restores object-fit: contain.
      backdrop.start({on:true, plate:true, lite:false, picture:true, panel:false, auto_scale:false, fill_screen:false,
        url:"https://example.com/v.webm", kind:"video", src:"", start:0,
        strength:100, volume:50, paused:true, title:"", recent:[]});
      const objectFitContain = getComputedStyle(document.querySelector("#bd-layer video")).objectFit;
      // Side-by-side and multi-video (2+) stay object-fit: contain even when fill_screen is true.
      backdrop.start({on:true, plate:true, lite:false, picture:true, panel:false, auto_scale:false, fill_screen:true, side_by_side:true,
        url:"https://example.com/v.webm", kind:"video", src:"", start:0,
        strength:100, volume:50, paused:true, title:"", recent:[]});
      const objectFitSide = getComputedStyle(document.querySelector("#bd-layer video")).objectFit;
      backdrop.start({on:true, plate:true, lite:false, picture:true, panel:false, auto_scale:false, fill_screen:true, side_by_side:false,
        url:"u1", urls:["u1","u2"], streams:[{url:"u1", kind:"video", src:"", start:0}, {url:"u2", kind:"video", src:"", start:0}],
        strength:100, volume:50, paused:true, title:"", recent:[]});
      const objectFitMulti = getComputedStyle(document.querySelector("#bd-layer video")).objectFit;
      // Single YouTube embed iframe covers a non-16:9 viewport when fill_screen is true, and resets when false.
      backdrop.start({on:true, plate:true, lite:false, picture:true, panel:false, auto_scale:false, fill_screen:true,
        url:"https://youtu.be/M7lc1UVf-VE", kind:"youtube", src:"about:blank", start:0,
        strength:100, volume:50, paused:true, title:"", recent:[]});
      const ytCoverRect = document.querySelector("#bd-layer iframe").getBoundingClientRect();
      backdrop.start({on:true, plate:true, lite:false, picture:true, panel:false, auto_scale:false, fill_screen:false,
        url:"https://youtu.be/M7lc1UVf-VE", kind:"youtube", src:"about:blank", start:0,
        strength:100, volume:50, paused:true, title:"", recent:[]});
      const ytContainRect = document.querySelector("#bd-layer iframe").getBoundingClientRect();
      // Vertical Short/TikTok <video> on a landscape viewport gets bd-no-cover -> object-fit: contain (no harsh crop).
      backdrop.start({on:true, plate:true, lite:false, picture:true, panel:false, auto_scale:false, fill_screen:true,
        url:"https://www.youtube.com/shorts/dQw4w9WgXcQ", kind:"video", src:"", start:0,
        strength:100, volume:50, paused:true, title:"", recent:[]});
      const shortSlot = document.querySelector("#bd-layer .bd-slot");
      const shortNoCover = shortSlot.classList.contains("bd-no-cover");
      const shortObjectFit = getComputedStyle(shortSlot.querySelector("video")).objectFit;
      backdrop.start({on:true, plate:true, lite:false, picture:true, panel:false,
        url:"https://example.com/live", kind:"page", src:"about:blank", start:0,
        strength:30, volume:50, paused:false, title:"", recent:[]});
      const pRect = document.querySelector("#bd-layer iframe").getBoundingClientRect();
      const pageScale = document.documentElement.style.getPropertyValue("--bd-scale");
      return {
        vw: window.innerWidth, vh: window.innerHeight,
        vRect: {w: Math.round(vRect.width), h: Math.round(vRect.height)},
        fillOnClass,
        objectFitCover,
        objectFitContain,
        objectFitSide,
        objectFitMulti,
        ytCover: {w: Math.round(ytCoverRect.width), h: Math.round(ytCoverRect.height), left: Math.round(ytCoverRect.left)},
        ytContain: {w: Math.round(ytContainRect.width), h: Math.round(ytContainRect.height), left: Math.round(ytContainRect.left)},
        shortNoCover,
        shortObjectFit,
        videoTransform,
        clearScale: pageScale,
        pRect: {w: Math.round(pRect.width), h: Math.round(pRect.height)},
      };
    })()""",
)
assert fit_res["vRect"] == {"w": 1280, "h": 800} and fit_res["fillOnClass"] is True, fit_res
assert fit_res["objectFitCover"] == "cover" and fit_res["objectFitContain"] == "contain", fit_res
assert fit_res["objectFitSide"] == "contain" and fit_res["objectFitMulti"] == "contain", fit_res
assert fit_res["ytCover"]["w"] >= 1422 and fit_res["ytCover"]["h"] == 800 and fit_res["ytCover"]["left"] < 0, fit_res
assert fit_res["ytContain"] == {"w": 1280, "h": 800, "left": 0}, fit_res
assert fit_res["shortNoCover"] is True and fit_res["shortObjectFit"] == "contain", fit_res
assert fit_res["pRect"] == {"w": 1280, "h": 800} and fit_res["clearScale"] == "1.000", fit_res

view2 = QWebEngineView()
view2.resize(500, 900)
view2.show()
page2 = view2.page()
loop2 = QEventLoop()
page2.loadFinished.connect(lambda _ok: loop2.quit())
page2.setHtml(f"<!doctype html><html><head><style>{CSS}</style><script>{JS}</script></head><body><div id='qa'>Card</div></body></html>")
loop2.exec()
out_resize = []
page2.runJavaScript(
    """(() => {
      const s = (u) => ({url:u, kind:"video", src:"", start:0, live:false, title:""});
      backdrop.start({on:true, plate:true, lite:false, picture:true, panel:false,
        url:"u1", urls:["u1","u2"], muted:[], streams:[s("u1"), s("u2")], strength:100, volume:50, paused:true, title:"", recent:[]});
      const r1 = document.querySelector("#bd-layer .bd-slot").getBoundingClientRect();
      return {w: Math.round(r1.width), h: Math.round(r1.height)};
    })()""",
    lambda v: (out_resize.append(v), loop2.quit()),
)
loop2.exec()
assert out_resize[0]["w"] == 500 and abs(out_resize[0]["h"] - 450) <= 4, out_resize[0]  # portrait window stacks 2 videos top/bottom evenly!

# 6. Multi-video grids (2 even, 3 = 2 top + 1 full bottom, 4 = 2x2), slot reuse, per-slot mute, peek(true/false), plate opacity slider, and tap-to-close panel.
multi_res = run_html(
    f"<!doctype html><html><head><style>{CSS} * {{ transition: none !important; }}</style><script>{JS}</script></head>"
    "<body><div id='qa'>Card</div></body></html>",
    """(() => {
      const s = (u, kind="video") => ({url:u, kind, src:"", start:0, live:false, title:""});
      backdrop.start({on:true, plate:true, lite:false, picture:true, panel:true,
        url:"u1", urls:["u1"], muted:[], streams:[s("u1")], strength:100, volume:60, quality:"2160", paused:true, title:"", recent:[]});
      const firstNode = document.querySelector("#bd-layer video");
      backdrop.start({on:true, plate:true, lite:false, picture:true, panel:true,
        url:"u1", urls:["u1","u2"], muted:["u2"], streams:[s("u1"), s("u2")], strength:100, volume:60, quality:"2160", paused:true, title:"", recent:[]});
      const reused = document.querySelectorAll("#bd-layer video")[0] === firstNode;
      const g2 = Array.from(document.querySelectorAll("#bd-layer .bd-slot")).map((el) => {
        const r = el.getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)];
      });
      const v1Muted = document.querySelectorAll("#bd-layer video")[0].muted;
      const v2Muted = document.querySelectorAll("#bd-layer video")[1].muted;
      backdrop.start({on:true, plate:true, lite:false, picture:true, panel:true,
        url:"u1", urls:["u1","u2","u3"], muted:[], streams:[s("u1"), s("u2"), s("u3")], strength:50, volume:60, quality:"2160", paused:true, title:"", recent:[]});
      const g3 = Array.from(document.querySelectorAll("#bd-layer .bd-slot")).map((el) => {
        const r = el.getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)];
      });
      backdrop.start({on:true, plate:true, lite:false, picture:true, panel:true,
        url:"u1", urls:["u1","u2","u3","u4"], muted:[], streams:[s("u1"), s("u2"), s("u3"), s("u4")], strength:100, volume:60, quality:"2160", paused:true, title:"", recent:[]});
      const g4 = Array.from(document.querySelectorAll("#bd-layer .bd-slot")).map((el) => {
        const r = el.getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)];
      });
      const slotRows = document.querySelectorAll("#bd-panel .bd-slot-row").length;
      const has4kPill = !!document.querySelector("#bd-panel .bd-pill[data-quality='2160'].bd-active");
      const qaBefore = getComputedStyle(document.getElementById("qa"), "::before");
      const glassBeforePeek = qaBefore.backdropFilter || qaBefore.webkitBackdropFilter || "";
      backdrop.peek(true);
      const peekOn = document.documentElement.classList.contains("bd-peek");
      const peekGlass = getComputedStyle(document.getElementById("qa"), "::before").backdropFilter || getComputedStyle(document.getElementById("qa"), "::before").webkitBackdropFilter || "none";
      const peekBodyOp = getComputedStyle(document.body).opacity;
      backdrop.peek(false);
      const peekOff = !document.documentElement.classList.contains("bd-peek");
      const glassAfterPeek = getComputedStyle(document.getElementById("qa"), "::before").backdropFilter || getComputedStyle(document.getElementById("qa"), "::before").webkitBackdropFilter || "";
      backdrop.start({on:true, plate:true, lite:false, picture:true, panel:true,
        url:"u1", urls:["u1","u2","u3","u4"], muted:[], streams:[s("u1"), s("u2"), s("u3"), s("u4")], strength:50, volume:60, quality:"2160", paused:true, title:"", recent:[]});
      const cardSlider = document.querySelector("#bd-panel input[data-key='plate_opacity']");
      cardSlider.value = "25";
      cardSlider.dispatchEvent(new Event("input", {bubbles: true}));
      const plateAlpha25 = document.documentElement.style.getPropertyValue("--bd-plate-alpha");
      const noglassAt50 = document.documentElement.classList.contains("bd-noglass");
      cardSlider.value = "98";
      cardSlider.dispatchEvent(new Event("input", {bubbles: true}));
      const noglassAt98 = document.documentElement.classList.contains("bd-noglass");
      backdrop.closePanel();
      const panelClosed = !document.documentElement.classList.contains("bd-panel-open");
      document.querySelector("#bd-panel .bd-tab").click();
      const panelReopened = document.documentElement.classList.contains("bd-panel-open");
      document.getElementById("qa").dispatchEvent(new PointerEvent("pointerdown", {bubbles: true}));
      const panelAutoMinimized = !document.documentElement.classList.contains("bd-panel-open");
      backdrop.start({on:true, plate:false, lite:false, picture:true, panel:false,
        url:"u1", urls:["u1"], muted:[], streams:[s("u1")], strength:30, volume:60, quality:"auto",
        auto_note:"Auto: 480p, up to 60 fps", break_info:{active:true, rest_left:125, rest_done:false}, paused:true, title:"",
        recent:[{url:"u1", title:"One"}, {url:"u_old", title:"Old"}]});
      const singleSlotRows = document.querySelectorAll("#bd-panel .bd-slot-row").length;
      const singleHasRemove = !!document.querySelector("#bd-panel [data-act='remove-slot']");
      const hasRecentDelete = !!document.querySelector("#bd-panel [data-act='forget-recent']");
      const breakClass = document.documentElement.classList.contains("bd-break");
      const breakBodyOp = getComputedStyle(document.body).opacity;
      const breakText = document.querySelector("#bd-break-pill .bd-break-text").textContent;
      const hintText = document.querySelector("#bd-panel .bd-hint").textContent;
      const hasBrowseBtn = !!document.querySelector("#bd-panel [data-act='browse']");
      return {reused, g2, v1Muted, v2Muted, g3, g4, slotRows, has4kPill, glassBeforePeek, peekOn, peekGlass, peekBodyOp, peekOff, glassAfterPeek, plateAlpha25, noglassAt50, noglassAt98, panelClosed, panelReopened, panelAutoMinimized, singleSlotRows, singleHasRemove, hasRecentDelete, breakClass, breakBodyOp, breakText, hintText, hasBrowseBtn};
    })()""",
)
assert multi_res["reused"] is True, multi_res
assert multi_res["g2"] == [[640, 800], [640, 800]], multi_res
assert multi_res["v1Muted"] is False and multi_res["v2Muted"] is True, multi_res
assert multi_res["g3"] == [[640, 400], [640, 400], [1280, 400]], multi_res
assert multi_res["g4"] == [[640, 400], [640, 400], [640, 400], [640, 400]], multi_res
assert multi_res["slotRows"] == 4 and multi_res["has4kPill"] is True, multi_res
assert "blur(" in multi_res["glassBeforePeek"] and multi_res["peekGlass"] == "none" and multi_res["peekBodyOp"] == "0" and "blur(" in multi_res["glassAfterPeek"], multi_res
assert multi_res["peekOn"] and multi_res["peekOff"] and multi_res["plateAlpha25"] == "0.25", multi_res
assert multi_res["noglassAt50"] is True and multi_res["noglassAt98"] is True, multi_res
assert multi_res["panelClosed"] and multi_res["panelReopened"] and multi_res["panelAutoMinimized"], multi_res
assert multi_res["singleSlotRows"] == 1 and multi_res["singleHasRemove"] and multi_res["hasRecentDelete"], multi_res
assert multi_res["breakClass"] and multi_res["breakBodyOp"] == "0" and multi_res["breakText"] == "Break · Rest 2:05", multi_res
assert "Auto: 480p, up to 60 fps" in multi_res["hintText"] and multi_res["hasBrowseBtn"], multi_res

# 7. True transparency toggle (reduces glass blur, border, and shadow), Recents X removal, and numeric FPS display.
extra_res = run_html(
    f"<!doctype html><html class='night-mode'><head><style>{CSS} * {{ transition: none !important; }}</style><script>{JS}</script></head>"
    "<body class='nightMode'><div id='qa'>Card</div></body></html>",
    """(() => {
      const cmds = [];
      window.pycmd = (m) => cmds.push(m);
      const s = (u, fps=0) => ({url:u, kind:"video", src:"", start:0, live:true, title:"Stream", fps});
      // Frosted mode (true_transparency: false) at plate_opacity=0 keeps blur & border.
      backdrop.start({on:true, plate:true, lite:false, picture:true, panel:true,
        url:"u1", urls:["u1"], muted:[], streams:[s("u1", 60)], strength:100, plate_opacity:0,
        true_transparency:false, volume:50, quality:"2160", auto_note:"4K", paused:true, title:"One",
        recent:[{url:"u1", title:"One"}, {url:"u_old", title:"Old"}]});
      const qa = document.getElementById("qa");
      const hint60 = document.querySelector("#bd-panel .bd-hint").textContent;
      const frostFilter = getComputedStyle(qa, "::before").backdropFilter || getComputedStyle(qa, "::before").webkitBackdropFilter;
      const frostShadow = getComputedStyle(qa).boxShadow;
      const frostNoGlass = document.documentElement.classList.contains("bd-noglass");
      // Toggle True transparency ON via sidebar checkbox at plate_opacity=0 -> blur, border & shadow vanish.
      const ttBox = document.querySelector("#bd-panel input[data-key='true_transparency']");
      ttBox.click();
      const tt0Filter = getComputedStyle(qa, "::before").backdropFilter || getComputedStyle(qa, "::before").webkitBackdropFilter;
      const tt0Shadow = getComputedStyle(qa).boxShadow;
      const tt0Border = document.documentElement.style.getPropertyValue("--bd-plate-border");
      const tt0NoGlass = document.documentElement.classList.contains("bd-noglass");
      // Slide plate_opacity to 50 with True transparency ON -> partial blur (7px) & partial border/shadow.
      const cardSlider = document.querySelector("#bd-panel input[data-key='plate_opacity']");
      cardSlider.value = "50";
      cardSlider.dispatchEvent(new Event("input", {bubbles: true}));
      const tt50GlassVar = document.documentElement.style.getPropertyValue("--bd-glass-filter");
      const tt50NoGlass = document.documentElement.classList.contains("bd-noglass");
      // Click Recent X -> immediately removed from DOM and sends forget_recent.
      const recentCountBefore = document.querySelectorAll("#bd-panel .bd-recent-row").length;
      document.querySelector("#bd-panel [data-act='forget-recent']").click();
      const recentCountAfter = document.querySelectorAll("#bd-panel .bd-recent-row").length;
      // When off, all recent items (including last url) are shown and deletable.
      backdrop.start({on:false, plate:true, lite:false, picture:true, panel:true,
        url:"u1", urls:[], muted:[], streams:[], strength:100, plate_opacity:0,
        true_transparency:true, volume:50, quality:"auto", auto_note:"Auto: 480p, up to 60 fps", paused:true, title:"One",
        recent:[{url:"u1", title:"One"}, {url:"u2", title:"Two"}]});
      const offRecentCount = document.querySelectorAll("#bd-panel .bd-recent-row").length;
      return {cmds, hint60, frostFilter, frostShadow, frostNoGlass, tt0Filter, tt0Shadow, tt0Border, tt0NoGlass, tt50GlassVar, tt50NoGlass, recentCountBefore, recentCountAfter, offRecentCount};
    })()""",
)
assert "4K, 60 fps" in extra_res["hint60"], extra_res
assert "blur(14px)" in extra_res["frostFilter"] and extra_res["frostShadow"] != "none" and not extra_res["frostNoGlass"], extra_res
assert extra_res["tt0Filter"] == "none" and extra_res["tt0Shadow"] == "none" and extra_res["tt0Border"] == "rgba(255, 255, 255, 0.000)" and extra_res["tt0NoGlass"], extra_res
assert "blur(7px)" in extra_res["tt50GlassVar"] and not extra_res["tt50NoGlass"], extra_res
assert any(c == 'backdrop:set:{"true_transparency":true}' for c in extra_res["cmds"]), extra_res
assert extra_res["recentCountBefore"] == 1 and extra_res["recentCountAfter"] == 0, extra_res
assert any(c == 'backdrop:set:{"forget_recent":"u_old"}' for c in extra_res["cmds"]), extra_res
assert extra_res["offRecentCount"] == 2, extra_res

# 8. Flat Favorites: 1-click star toggle, multi-select up to 4, remove favorite, and Recent + button.
folder_res = run_html(
    f"<!doctype html><html><head><style>{CSS}</style><script>{JS}</script></head>"
    "<body><div id='qa'>Card</div></body></html>",
    """(() => {
      const cmds = [];
      window.pycmd = (m) => cmds.push(m);
      const s = (u, t) => ({url:u, kind:"video", src:"", start:0, live:false, title:t});
      backdrop.start({on:true, plate:true, lite:false, picture:true, panel:true,
        url:"https://e.test/1", urls:["https://e.test/1"], muted:[], streams:[s("https://e.test/1", "Vid 1")],
        strength:50, plate_opacity:70, true_transparency:false, volume:50, quality:"auto", paused:true, title:"Vid 1",
        recent:[{url:"https://e.test/1", title:"Vid 1"}],
        favorites:[
          {url:"https://e.test/2", title:"Vid 2"},
          {url:"https://e.test/3", title:"Vid 3"},
          {url:"https://e.test/4", title:"Vid 4"},
          {url:"https://e.test/5", title:"Vid 5"},
          {url:"https://e.test/6", title:"Vid 6"},
        ]});
      // 1-click star on active stream adds it to Favorites immediately (no folder popup!).
      document.querySelector("#bd-panel .bd-slot-row [data-act='toggle-fav']").click();
      const starSaved = document.querySelector("#bd-panel .bd-slot-row .bd-star").classList.contains("bd-saved");
      const favCountAfterStar = document.querySelectorAll("#bd-panel .bd-fav-body .bd-item").length;
      // Enter Select mode, pick 4 favorites, verify 5th is disabled (cap 4), then Play selected.
      document.querySelector("#bd-panel [data-act='toggle-select']").click();
      document.querySelector("#bd-panel [data-act='toggle-select-item'][data-save-url='https://e.test/1']").click();
      document.querySelector("#bd-panel [data-act='toggle-select-item'][data-save-url='https://e.test/2']").click();
      document.querySelector("#bd-panel [data-act='toggle-select-item'][data-save-url='https://e.test/3']").click();
      document.querySelector("#bd-panel [data-act='toggle-select-item'][data-save-url='https://e.test/4']").click();
      const fifthDisabled = document.querySelector("#bd-panel [data-act='toggle-select-item'][data-save-url='https://e.test/5']").disabled;
      const playSelLabel = document.querySelector("#bd-panel [data-act='play-selected']").textContent;
      document.querySelector("#bd-panel [data-act='play-selected']").click();
      // Remove a favorite directly with ×.
      document.querySelector("#bd-panel [data-act='remove-fav'][data-save-url='https://e.test/6']").click();
      const favCountAfterRem = document.querySelectorAll("#bd-panel .bd-fav-body .bd-item").length;
      // Recent row has a + button to play alongside when another stream is playing.
      backdrop.start({on:true, plate:true, lite:false, picture:true, panel:true,
        url:"https://e.test/1", urls:["https://e.test/1"], muted:[], streams:[s("https://e.test/1", "Vid 1")],
        strength:50, plate_opacity:70, true_transparency:false, volume:50, quality:"auto", paused:true, title:"Vid 1",
        recent:[{url:"https://e.test/1", title:"Vid 1"}, {url:"https://e.test/rec2", title:"Recent 2"}],
        favorites:[{url:"https://e.test/1", title:"Vid 1"}]});
      const recAddBtn = document.querySelector("#bd-panel .bd-recent [data-act='add-saved']");
      const hasRecAdd = !!recAddBtn;
      if (recAddBtn) recAddBtn.click();
      // Closing the last playing stream (on:false) preserves Favorites intact.
      backdrop.start({on:false, plate:true, lite:false, picture:true, panel:true,
        url:"", urls:[], muted:[], streams:[], strength:50, plate_opacity:70, true_transparency:false,
        volume:50, quality:"auto", paused:false, title:"", recent:[{url:"https://e.test/1", title:"Vid 1"}],
        favorites:[{url:"https://e.test/1", title:"Vid 1"}]});
      const favsAfterClose = Array.from(document.querySelectorAll("#bd-panel .bd-fav-body .bd-item")).map((b) => b.textContent);
      return {cmds, starSaved, favCountAfterStar, fifthDisabled, playSelLabel, favCountAfterRem, hasRecAdd, favsAfterClose};
    })()""",
)
assert folder_res["starSaved"] is True and folder_res["favCountAfterStar"] == 6, folder_res
assert folder_res["fifthDisabled"] is True and folder_res["playSelLabel"] == "Play selected (4/4)", folder_res
assert any(c == 'backdrop:set:{"play_urls":["https://e.test/1","https://e.test/2","https://e.test/3","https://e.test/4"]}' for c in folder_res["cmds"]), folder_res
assert folder_res["favCountAfterRem"] == 5 and any(c == 'backdrop:set:{"remove_favorite":"https://e.test/6"}' for c in folder_res["cmds"]), folder_res
assert folder_res["hasRecAdd"] is True and any(c == 'backdrop:set:{"add_url":"https://e.test/rec2"}' for c in folder_res["cmds"]), folder_res
assert folder_res["favsAfterClose"] == ["Vid 1"], folder_res

# 9. Full-stack Python <-> Chromium round-trip audit (real backdrop_video.on_js_message -> refresh -> backdrop.start).
import types as _types
import aqt as _aqt
from PyQt6.QtWidgets import QMainWindow as _QMainWindow, QMenu as _QMenu

_cfg = {}
_win = _QMainWindow()
_mw = _win
class _AM:
    addonFromModule = staticmethod(lambda n: "backdrop_video")
    setWebExports = staticmethod(lambda *a: None)
    getConfig = staticmethod(lambda n: dict(_cfg))
    writeConfig = staticmethod(lambda n, c: (_cfg.clear(), _cfg.update(c)))
    setConfigAction = staticmethod(lambda *a: None)
_mw.addonManager, _mw.app, _mw.state = _AM, app, "review"
_mw.form = _types.SimpleNamespace(menuTools=_QMenu())
_mw.taskman = _types.SimpleNamespace(run_in_background=lambda *a, **k: None)  # background work: not run here
_eval_queue = []
_mw.web = _types.SimpleNamespace(eval=lambda js: _eval_queue.append(js), setPlaybackRequiresGesture=lambda v: None)
_aqt.mw = _mw
sys.path.insert(0, ROOT)
import backdrop_video as _bv
_bv.mw = _mw
_bv.tooltip = lambda *a, **k: None
_bv.try_live = lambda *a, **k: None
_bv.go_live = lambda *a, **k: None

def _rt_exec(js: str):
    out = []
    loop = QEventLoop()
    page.runJavaScript(js, lambda v: (out.append(v), loop.quit()))
    loop.exec()
    return out[0] if out else None

def _rt_flush():
    cmds = _rt_exec("(() => { const c = window._rtCmds.splice(0); return c; })()") or []
    for m in cmds:
        _bv.on_js_message((False, None), m, None)
    while _eval_queue:
        js = _eval_queue.pop(0)
        _rt_exec(js)

run_html(
    f"<!doctype html><html class='night-mode'><head><style>{CSS} * {{ transition: none !important; }}</style><script>{JS}</script></head>"
    "<body class='nightMode'><div id='qa'>Card</div></body></html>",
    "(() => { window._rtCmds = []; window.pycmd = (m) => window._rtCmds.push(m); return true; })()",
)
_rt_exec(_bv.start_js(_bv.state(True)))

# Step A: Open panel, play a video, 1-click star it into Favorites, then close video with X -> Favorites preserved.
_rt_exec("document.querySelector('#bd-panel .bd-tab-backdrop').click();")
_rt_flush()
_rt_exec("(() => { const f = document.querySelector('#bd-panel .bd-link'); f.querySelector('input').value = 'https://e.test/v1.webm'; f.dispatchEvent(new Event('submit', {bubbles:true, cancelable:true})); })()")
_rt_flush()
_rt_exec("document.querySelector('#bd-panel .bd-slot-row [data-act=toggle-fav]').click();")
_rt_flush()
# Now click X on the currently playing video (the exact user-reported scenario!).
_rt_exec("document.querySelector('#bd-panel [data-act=remove-slot]').click();")
_rt_flush()
rt_after_close = _rt_exec("Array.from(document.querySelectorAll('#bd-panel .bd-fav-body .bd-item')).map(b => b.dataset.url)")
assert rt_after_close == ["https://e.test/v1.webm"], (rt_after_close, _cfg.get("favorites"))
assert [it["url"] for it in _cfg["favorites"]] == ["https://e.test/v1.webm"], _cfg["favorites"]

# Step B: Play a 2nd video, then click + on Recent v1 to play alongside -> 2 slots playing, Favorites intact.
_rt_exec("(() => { const f = document.querySelector('#bd-panel .bd-link'); f.querySelector('input').value = 'https://e.test/v2.webm'; f.dispatchEvent(new Event('submit', {bubbles:true, cancelable:true})); })()")
_rt_flush()
_rt_exec("document.querySelector('#bd-panel .bd-recent [data-act=add-saved]').click();")
_rt_flush()
assert len(_cfg["urls"]) == 2 and _rt_exec("document.querySelectorAll('#bd-layer .bd-slot').length") == 2, _cfg
assert [it["url"] for it in _cfg["favorites"]] == ["https://e.test/v1.webm"], _cfg["favorites"]

# Step C: Close both playing videos one by one -> Favorites STILL intact, then delete Recent item with X -> gone from config & DOM.
_rt_exec("document.querySelector('#bd-panel [data-act=remove-slot]').click();")
_rt_flush()
_rt_exec("document.querySelector('#bd-panel [data-act=remove-slot]').click();")
_rt_flush()
assert _cfg["on"] is False and [it["url"] for it in _cfg["favorites"]] == ["https://e.test/v1.webm"], _cfg
_rt_exec("document.querySelector('#bd-panel [data-act=forget-recent]').click();")
_rt_flush()
assert len(_cfg["recent"]) == 1 and _rt_exec("document.querySelectorAll('#bd-panel .bd-recent .bd-recent-row').length") == 1, _cfg

# Step D: Toggle True transparency ON and slide Study card to 0 -> persisted in Python & blur/shadow gone.
_rt_exec("document.querySelector('#bd-panel [data-act=switch-tab][data-tab=controls]').click();")
_rt_exec("document.querySelector('#bd-panel input[data-key=true_transparency]').click();")
_rt_exec("(() => { const r = document.querySelector('#bd-panel input[data-key=plate_opacity]'); r.value='0'; r.dispatchEvent(new Event('input',{bubbles:true})); r.dispatchEvent(new Event('change',{bubbles:true})); })()")
_rt_flush()
assert _cfg["true_transparency"] is True and _cfg["plate_opacity"] == 0, _cfg
assert _rt_exec("document.querySelector('#bd-panel [data-val=plate_opacity]').textContent") == "0%"
assert _rt_exec("document.querySelector('#bd-panel .bd-pane[data-pane=controls]').hidden") is False
assert _rt_exec("document.querySelector('#bd-panel .bd-pane[data-pane=library]').hidden") is True
_rt_exec("document.querySelector('#bd-panel [data-act=switch-tab][data-tab=library]').click();")
assert _rt_exec("document.querySelector('#bd-panel .bd-pane[data-pane=library]').hidden") is False
assert _rt_exec("document.querySelector('#bd-panel .bd-buttons [data-act=break] .bd-act-lbl').textContent") == "Break"

# Step E: Multi-video per-slot persistent seek & skip (-10s / +10s / scrub bar / close back to star, mute, X).
_rt_exec("document.querySelector('#bd-panel [data-act=switch-tab][data-tab=controls]').click();")
_bv.apply({"play_urls": ["https://youtu.be/aaaaaaaaaa1", "https://youtu.be/aaaaaaaaaa2"]})
_rt_flush()
slot_seek_res = _rt_exec("""(() => {
  // Simulate YouTube duration & currentTime for both slots.
  const iframes = document.querySelectorAll("#bd-layer iframe");
  window.dispatchEvent(new MessageEvent("message", {
    source: iframes[0].contentWindow,
    data: JSON.stringify({event: "infoDelivery", info: {duration: 600, currentTime: 90}})
  }));
  window.dispatchEvent(new MessageEvent("message", {
    source: iframes[1].contentWindow,
    data: JSON.stringify({event: "infoDelivery", info: {duration: 400, currentTime: 100}})
  }));
  const row2 = document.querySelector("#bd-panel .bd-slot-row[data-slot-url='https://youtu.be/aaaaaaaaaa2']");
  const chipBefore = row2.querySelector(".bd-slot-chip").textContent;
  // Click the title area (outside star/mute/X) on video 2 to open persistent seek/skip controls.
  row2.querySelector(".bd-slot-name").click();
  const row2Open = document.querySelector("#bd-panel .bd-slot-row[data-slot-url='https://youtu.be/aaaaaaaaaa2']");
  const isOpen = row2Open.classList.contains("bd-seek-open");
  const hasStarWhileOpen = !!row2Open.querySelector("[data-act='toggle-fav']");
  // Click +10s twice, then -10s once (100 -> 110 -> 120 -> 110).
  row2Open.querySelector("[data-act='skip-slot'][data-delta='10']").click();
  row2Open.querySelector("[data-act='skip-slot'][data-delta='10']").click();
  row2Open.querySelector("[data-act='skip-slot'][data-delta='-10']").click();
  const timeAfterSkips = row2Open.querySelector(".bd-slot-time").textContent;
  // Drag slot 2's scrub slider to 250s.
  const range2 = row2Open.querySelector(".bd-slot-range");
  range2.value = "250";
  range2.dispatchEvent(new Event("input", {bubbles: true}));
  range2.dispatchEvent(new Event("change", {bubbles: true}));
  const timeAfterScrub = row2Open.querySelector(".bd-slot-time").textContent;
  return {chipBefore, isOpen, hasStarWhileOpen, timeAfterSkips, timeAfterScrub};
})()""")
_rt_flush()
assert slot_seek_res["chipBefore"] == "1:40", slot_seek_res
assert slot_seek_res["isOpen"] is True and slot_seek_res["hasStarWhileOpen"] is False, slot_seek_res
assert slot_seek_res["timeAfterSkips"] == "1:50 / 6:40", slot_seek_res
assert slot_seek_res["timeAfterScrub"] == "4:10 / 6:40", slot_seek_res
assert _bv._positions.get("https://youtu.be/aaaaaaaaaa2") == 250.0, _bv._positions
# Verify seek mode stays open persistently across refresh() and closes back to star/mute/X when clicking the return button.
_bv.refresh()
_rt_flush()
still_open = _rt_exec("document.querySelector(\"#bd-panel .bd-slot-row[data-slot-url='https://youtu.be/aaaaaaaaaa2']\").classList.contains('bd-seek-open')")
assert still_open is True
restored_star = _rt_exec("""(() => {
  const row2 = document.querySelector("#bd-panel .bd-slot-row[data-slot-url='https://youtu.be/aaaaaaaaaa2']");
  row2.querySelector(".bd-seek-close").click();
  const row2Closed = document.querySelector("#bd-panel .bd-slot-row[data-slot-url='https://youtu.be/aaaaaaaaaa2']");
  return !row2Closed.classList.contains("bd-seek-open") && !!row2Closed.querySelector("[data-act='toggle-fav']");
})()""")
assert restored_star is True


# 9. Live dots in the panel, Hold-P kept across a rebuild, seek on converted normal videos and on websites (bridge).
run_html(
    f"<!doctype html><html><head><style>{CSS}</style><script>{JS}</script></head><body><div id='qa'>Card</div></body></html>",
    "1",
)
_rt_exec("""window._sent = []; window.pycmd = (m) => window._sent.push(m);
  window._cfg = {on:true, plate:true, lite:false, picture:true, panel:true, url:"https://vimeo.com/1", urls:["https://vimeo.com/1","https://site.example/v"],
    muted:[], strength:100, volume:50, paused:false, title:"",
    streams:[{url:"https://vimeo.com/1", kind:"video", src:"http://127.0.0.1:9/t/a.webm?start=30", start:30, live:true, vod:true, duration:600, title:"Vimeo"},
             {url:"https://site.example/v", kind:"page", src:"about:blank", start:40, live:false, title:"Site"}],
    recent:[{url:"https://www.twitch.tv/a", title:"A"}, {url:"https://streams.example/b", title:"B"}, {url:"https://youtu.be/aaaaaaaaaa1", title:"C"}],
    live_status:{"https://www.twitch.tv/a":"live"}};
  backdrop.start(window._cfg); 1""")
_rt_exec("backdrop.liveStatus({'https://streams.example/b':'offline'}); 1")
dots = _rt_exec("""({live: document.querySelectorAll('.bd-live-dot.bd-is-live').length,
  off: document.querySelectorAll('.bd-live-dot.bd-is-off').length,
  asked: window._sent.filter((m) => m.startsWith('backdrop:livecheck:')).length})""")
assert dots == {"live": 1, "off": 1, "asked": 1}, dots
vod_row = _rt_exec("""!!document.querySelector("#bd-panel .bd-slot-row[data-slot-url='https://vimeo.com/1'] .bd-seekable")""")
assert vod_row is True, "converted normal video should offer time controls"
site_before = _rt_exec("""!!document.querySelector("#bd-panel .bd-slot-row[data-slot-url='https://site.example/v'] .bd-seekable")""")
assert site_before is False, "website without a bridge answer can't seek yet"
# The bridge script inside the website frame answers; the first answer resumes at the saved 40 s.
_rt_exec("""window._got = []; window._bf = document.querySelectorAll('#bd-layer iframe')[0];
  _bf.contentWindow.addEventListener('message', (e) => window._got.push(e.data)); 1""")
_rt_exec("""_bf.contentWindow.eval("parent.postMessage({bdBridge:'status', time:0, duration:300, live:false}, '*')"); 1""")
loop_w = QEventLoop(); QTimer.singleShot(300, loop_w.quit); loop_w.exec()
_rt_exec("""_bf.contentWindow.eval("parent.postMessage({bdBridge:'status', time:41, duration:300, live:false}, '*')"); 1""")
loop_w = QEventLoop(); QTimer.singleShot(300, loop_w.quit); loop_w.exec()
site = _rt_exec("""({seek: !!document.querySelector("#bd-panel .bd-slot-row[data-slot-url='https://site.example/v'] .bd-seekable"),
  resumed: window._got.some((m) => m && m.bdBridge === 'seek' && m.t === 40)})""")
assert site == {"seek": True, "resumed": True}, site
# Hold-P survives a rebuild (new card) while still held.
held = _rt_exec("backdrop.peek(true); backdrop.start(window._cfg); document.documentElement.classList.contains('bd-peek')")
assert held is True, held
assert _rt_exec("backdrop.peek(false); document.documentElement.classList.contains('bd-peek')") is False

# Frame-rate pills: one row, the saved choice is highlighted, a click sends it to Python.
fps_res = _rt_exec("""(() => {
  window._cfg.fps = "30"; backdrop.start(window._cfg); window._sent = [];
  const pills = [...document.querySelectorAll("#bd-panel .bd-pill[data-fps]")];
  const before = pills.filter((p) => p.classList.contains("bd-active")).map((p) => p.dataset.fps);
  const tops = new Set(pills.map((p) => Math.round(p.getBoundingClientRect().top)));
  pills.find((p) => p.dataset.fps === "24").click();
  const after = [...document.querySelectorAll("#bd-panel .bd-pill[data-fps].bd-active")].map((p) => p.dataset.fps);
  return {n: pills.length, before, after, titled: pills.every((p) => p.title.length > 20), rows: tops.size, sent: window._sent.filter((m) => m.startsWith("backdrop:set:"))};
})()""")
assert fps_res["titled"] is True, fps_res
assert fps_res["n"] == 6 and fps_res["before"] == ["30"] and fps_res["after"] == ["24"], fps_res
assert fps_res["sent"] == ['backdrop:set:{"fps":"24"}'], fps_res

# Audit fixes in the panel: Favorites live dots show, Favorites are asked about on open, unknown length hides the slider,
# and a backdrop website that grabs the keyboard hands it back to the card.
audit = _rt_exec("""(() => {
  window._cfg.favorites = [{url: "https://streams.example/x", title: "X"}, {url: "https://streams.example/y", title: "Y"}];
  window._cfg.live_status = {"https://streams.example/x": "live", "https://streams.example/y": "offline"};
  window._cfg.fps = "auto";
  backdrop.start(window._cfg);
  const lib = document.querySelector("#bd-panel [data-tab=library]"); lib && lib.click();
  const favX = document.querySelector("#bd-panel .bd-fav-body .bd-item[data-url='https://streams.example/x']");
  return {favDot: !!(favX && favX.querySelector(".bd-live-dot.bd-is-live"))};
})()""")
assert audit == {"favDot": True}, audit
asked = _rt_exec("""(() => { window._sent = []; document.querySelector("#bd-panel .bd-tab-backdrop").click(); document.querySelector("#bd-panel .bd-tab-backdrop").click();
  const m = window._sent.find((x) => x.startsWith("backdrop:livecheck:")); return m ? JSON.parse(m.slice(19)) : null; })()""")
assert asked and "https://streams.example/y" in asked, asked
noslider = _rt_exec("""(() => {
  const c = Object.assign({}, window._cfg, {streams: [{url:"https://vimeo.com/2", kind:"video", src:"http://127.0.0.1:9/t/b.webm", start:0, live:true, vod:true, duration:0, title:"NoLen"}],
    urls: ["https://vimeo.com/2"], url: "https://vimeo.com/2"});
  backdrop.start(c);
  const ctl = document.querySelector("#bd-panel [data-tab=controls]"); ctl && ctl.click();
  document.querySelector("#bd-panel .bd-slot-row .bd-seekable").click();
  const row = document.querySelector("#bd-panel .bd-slot-row");
  return {open: row.classList.contains("bd-seek-open"), slider: !!row.querySelector(".bd-slot-range"), skips: row.querySelectorAll(".bd-skip-btn").length};
})()""")
assert noslider == {"open": True, "slider": False, "skips": 2}, noslider
# An album (several videos behind one link) gets a "‹ Video 3 of 14 ›" picker; YouTube playlists get it from the player.
album = _rt_exec("""(() => {
  const c = Object.assign({}, window._cfg, {streams: [{url:"https://albums.example/a/x", kind:"video", src:"http://127.0.0.1:9/t/c.webm", start:0, live:true, vod:true, duration:600, title:"Alb", album:{index:2, count:14}}],
    urls: ["https://albums.example/a/x"], url: "https://albums.example/a/x"});
  backdrop.start(c);
  document.querySelector("#bd-panel .bd-slot-row .bd-seekable").click();
  const row = document.querySelector("#bd-panel .bd-slot-row");
  const label = row.querySelector(".bd-album-lbl").textContent;
  const sent = []; const old = window.pycmd; window.pycmd = (m) => sent.push(m);
  row.querySelector("[data-act=album-slot][data-delta='1']").click();
  row.querySelector("[data-act=album-slot][data-delta='1']").click();  // a second click while loading is ignored
  window.pycmd = old;
  const msgs = sent.filter((m) => m.startsWith("backdrop:album:")).map((m) => JSON.parse(m.slice(15)));
  const yc = Object.assign({}, window._cfg, {streams: [{url:"https://www.youtube.com/playlist?list=PL1", kind:"youtube", src:"https://www.youtube.com/embed/videoseries?list=PL1", title:"PL"}],
    urls: ["https://www.youtube.com/playlist?list=PL1"], url: "https://www.youtube.com/playlist?list=PL1"});
  backdrop.start(yc);
  window.dispatchEvent(new MessageEvent("message", {source: document.querySelector("#bd-layer iframe").contentWindow,
    data: JSON.stringify({event: "infoDelivery", info: {duration: 300, currentTime: 5, playlist: ["a","b","c"], playlistIndex: 1}})}));
  document.querySelector("#bd-panel .bd-slot-row .bd-seekable").click();
  const yl = document.querySelector("#bd-panel .bd-album-lbl");
  const ytLabel = yl && yl.textContent;
  // After YouTube moves to another video, that video's time isn't saved (the link reopens at the first).
  window.dispatchEvent(new MessageEvent("message", {source: document.querySelector("#bd-layer iframe").contentWindow,
    data: JSON.stringify({event: "infoDelivery", info: {currentTime: 40, playlist: ["a","b","c"], playlistIndex: 2}})}));
  window._ytSent = []; window._oldPy = window.pycmd; window.pycmd = (m) => window._ytSent.push(m);
  return {label, msgs, loading: row.querySelector(".bd-album-lbl").textContent, yt: ytLabel};
})()""")
assert album == {"label": "Video 3 of 14", "msgs": [{"url": "https://albums.example/a/x", "step": 1}], "loading": "Loading…",
                 "yt": "Video 2 of 3"}, album
loop_r = QEventLoop(); QTimer.singleShot(5600, loop_r.quit); loop_r.exec()  # the page reports times every 5 s
yt_saved = _rt_exec("""(() => { window.pycmd = window._oldPy; return window._ytSent.filter((m) => /^backdrop:(slot_)?time:/.test(m)); })()""")
assert yt_saved == [], yt_saved
# Skipping in a converted video keeps its last frame on screen until the new one shows (no blank flash);
# "pause just this video" (2+ videos) freezes that one on its frame while the other keeps playing.
hold = _rt_exec("""(() => {
  CanvasRenderingContext2D.prototype.drawImage = function () {};  // no real video frames in this test page
  const vid = (n) => ({url: "https://albums.example/v" + n, kind: "video", src: "http://127.0.0.1:9/t/v" + n + ".webm", start: 30, live: true, vod: true, duration: 600, title: "V" + n});
  const c = Object.assign({}, window._cfg, {paused: false, held: [], streams: [vid(1), vid(2)], urls: ["https://albums.example/v1", "https://albums.example/v2"], url: "https://albums.example/v1"});
  backdrop.start(c);
  const vids = [...document.querySelectorAll("#bd-layer video")];
  for (const v of vids) {
    Object.defineProperty(v, "readyState", {get: () => 4, configurable: true});
    Object.defineProperty(v, "videoWidth", {get: () => 640, configurable: true});
    Object.defineProperty(v, "videoHeight", {get: () => 360, configurable: true});
    v.requestVideoFrameCallback = (cb) => { v._frameCb = cb; return 1; };
  }
  const row1 = () => document.querySelector("#bd-panel .bd-slot-row[data-slot-url='https://albums.example/v1']");
  row1().querySelector(".bd-seekable").click();
  row1().querySelector("[data-act='skip-slot'][data-delta='10']").click();
  const slot1 = vids[0].parentElement;
  const stillDuringSkip = !!slot1.querySelector(".bd-still:not([hidden])");
  const newSrc = vids[0].getAttribute("src");
  vids[0]._frameCb && vids[0]._frameCb();
  const stillAfterFrame = !!slot1.querySelector(".bd-still:not([hidden])");
  let ct = 12;
  Object.defineProperty(vids[0], "currentTime", {get: () => ct, set: () => {}, configurable: true});
  vids[0].dispatchEvent(new Event("timeupdate"));  // 40 + 12 = 0:52
  row1().querySelector(".bd-seek-close").click();
  const sent = []; const old = window.pycmd; window.pycmd = (m) => sent.push(m);
  const btn = row1().querySelector("[data-act='hold-slot']");
  const btnTitle = btn && btn.title;
  btn.click();
  window.pycmd = old;
  ct = 0;
  vids[0].dispatchEvent(new Event("timeupdate"));  // fired by the unload: must not reset the time
  const chipAfterPause = row1().querySelector(".bd-slot-chip").textContent;
  const setMsg = sent.map((m) => m.startsWith("backdrop:set:") ? JSON.parse(m.slice(13)) : null).find((m) => m && m.held);
  return {stillDuringSkip, newSrc, stillAfterFrame, btnTitle,
          heldSaved: setMsg && setMsg.held, frozenShown: !!slot1.querySelector(".bd-still:not([hidden])"),
          frozenUnloaded: !vids[0].getAttribute("src"), otherPlaying: !!vids[1].getAttribute("src"),
          playBtn: row1().querySelector("[data-act='hold-slot']").title, chipAfterPause};
})()""")
assert hold == {"stillDuringSkip": True, "newSrc": "http://127.0.0.1:9/t/v1.webm?start=40", "stillAfterFrame": False,
                "btnTitle": "Pause just this video (the others keep playing)", "heldSaved": ["https://albums.example/v1"],
                "frozenShown": True, "frozenUnloaded": True, "otherPlaying": True, "playBtn": "Play this video",
                "chipAfterPause": "0:52"}, hold
one = _rt_exec("""(() => { const c = Object.assign({}, window._cfg, {paused: false, held: [], streams: [{url: "https://albums.example/v1", kind: "video", src: "http://127.0.0.1:9/t/v1.webm", live: true, vod: true, duration: 600, title: "V1"}], urls: ["https://albums.example/v1"], url: "https://albums.example/v1"});
  backdrop.start(c); const b = document.querySelector("#bd-panel [data-act='hold-slot']"); return b && b.title; })()""")
assert one == "Pause", one  # one video still has its own Pause (it's the main Pause)
_rt_exec("""(() => { const c = Object.assign({}, window._cfg); backdrop.start(c);
  window._bf2 = document.querySelectorAll("#bd-layer iframe")[0]; _bf2.focus(); return 1; })()""")
loop_f = QEventLoop(); QTimer.singleShot(200, loop_f.quit); loop_f.exec()
focus_back = _rt_exec("document.activeElement && document.activeElement.tagName")
assert focus_back != "IFRAME", focus_back

# Per-stream volume (2+ streams), swap picker when 4 play, inline rename, and break: countdown, zoom, drag to swap.
feat = _rt_exec("""(() => {
  const vid = (n) => ({url: "https://albums.example/s" + n, kind: "video", src: "http://127.0.0.1:9/t/s" + n + ".webm", start: 0, live: true, vod: false, title: "S" + n});
  const urls = [1, 2, 3, 4].map((n) => "https://albums.example/s" + n);
  const c = Object.assign({}, window._cfg, {on: true, paused: false, held: [], muted: [], volume: 80, volumes: {"https://albums.example/s2": 50},
    streams: [1, 2, 3, 4].map(vid), urls, url: urls[0],
    recent: [{url: "https://other.example/x", title: "Other"}],
    favorites: [{url: "https://other.example/y", title: "Y"}], break_info: {active: false}});
  backdrop.start(c);
  const ctl = document.querySelector("#bd-panel [data-tab=controls]"); ctl && ctl.click();
  const vids = [...document.querySelectorAll("#bd-layer video")];
  const sliders = document.querySelectorAll("#bd-panel .bd-slot-vol").length;
  const vol2 = vids[1].volume;  // 80% x 50%
  const sent = []; const old = window.pycmd; window.pycmd = (m) => sent.push(m);
  // 4 playing: Recent shows a swap button, which asks which stream to replace.
  const lib = document.querySelector("#bd-panel [data-tab=library]"); lib && lib.click();
  const swapBtn = document.querySelector("#bd-panel [data-act='replace-pick'][data-save-url='https://other.example/x']");
  swapBtn.click();
  const ask = (document.querySelector("#bd-panel .bd-replace-ask span") || {}).textContent;
  const replaceBtns = document.querySelectorAll("#bd-panel [data-act='replace-slot']").length;
  document.querySelector("#bd-panel [data-act='replace-slot'][data-slot-url='https://albums.example/s3']").click();
  // Rename a favorite link inline.
  lib && lib.click();
  document.querySelector("#bd-panel [data-act='rename-fav']").click();
  const inp = document.querySelector("#bd-panel .bd-rename-input");
  inp.value = "Renamed";
  inp.dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", bubbles: true}));
  // Break: countdown text, then zoom stream 2 and drag stream 1 onto stream 4.
  backdrop.updateBreak({active: true, elapsed: 70, minutes: 5, left: 230});
  const pillText = document.querySelector("#bd-break-pill .bd-break-text").textContent;
  const lenBtn = document.querySelector("#bd-break-pill .bd-len[data-min='10']");
  lenBtn.dispatchEvent(new MouseEvent("click", {bubbles: true}));
  const picked = document.querySelector("#bd-break-pill .bd-break-text").textContent + "|" +
    [...document.querySelectorAll("#bd-break-pill .bd-len.bd-on")].map((b) => b.dataset.min).join(",") + "|" +
    document.querySelector("#bd-break-pill .bd-break-bar > span").style.width;
  backdrop.updateBreak({active: true, elapsed: 70, minutes: 5, left: 230});
  let hits = document.querySelectorAll("#bd-layer .bd-hit");
  const mid = (el) => { const r = el.getBoundingClientRect(); return {x: r.left + r.width / 2, y: r.top + r.height / 2}; };
  const ptr = (el, type, at) => el.dispatchEvent(new PointerEvent(type, {bubbles: true, button: 0, pointerId: 1, clientX: at.x, clientY: at.y}));
  const tap = (el) => { ptr(el, "pointerdown", mid(el)); ptr(el, "pointerup", mid(el)); };
  tap(hits[1]);
  const showAll = document.querySelector("#bd-break-pill [data-act=show-all]");
  const zoomOk = document.querySelector("#bd-layer").classList.contains("bd-has-zoom") && vids[1].parentElement.classList.contains("bd-zoom") &&
    !vids[1].parentElement.querySelector(".bd-hit") && !vids[1].parentElement.querySelector(".bd-tile-hold") && !showAll.hidden &&
    document.querySelector("#bd-break-pill [data-act=pause-all]").textContent === "Pause";
  const othersStopped = !vids[0].getAttribute("src") && !vids[2].getAttribute("src") && vids[0].muted;
  showAll.click();
  const allBack = showAll.hidden && document.querySelectorAll("#bd-layer .bd-hit").length === 4;
  const unzoomed = allBack && !document.querySelector("#bd-layer").classList.contains("bd-has-zoom") && !!vids[0].getAttribute("src");
  hits = document.querySelectorAll("#bd-layer .bd-hit");
  // Drag stream 1 onto stream 4 with the mouse: the tile under the pointer lights up, letting go swaps them at once.
  ptr(hits[0], "pointerdown", mid(hits[0]));
  ptr(hits[0], "pointermove", mid(hits[3]));
  const lit = [...hits].map((h) => h.classList.contains("bd-drop"));
  const ghost = vids[0].parentElement.classList.contains("bd-lifted") && /scale\\(0\\.42\\)/.test(vids[0].parentElement.style.transform) &&
    getComputedStyle(vids[0].parentElement).pointerEvents === "none";
  ptr(hits[0], "pointerup", mid(hits[3]));
  const posNow = vids.map((v) => v.parentElement.dataset.pos).join(",");
  const litAfter = [...hits].some((h) => h.classList.contains("bd-drop")) || !ghost || !!vids[0].parentElement.style.transform;
  backdrop.updateBreak({active: true, elapsed: 400, minutes: 5, left: 0});
  const overText = document.querySelector("#bd-break-pill .bd-break-text").textContent;
  backdrop.updateBreak({active: false});
  const tilesGone = document.querySelectorAll("#bd-layer .bd-hit").length;
  window.pycmd = old;
  const sets = sent.filter((m) => m.startsWith("backdrop:set:")).map((m) => JSON.parse(m.slice(13)));
  return {sliders, vol2, ask, replaceBtns, swap: sets.find((x) => x.replace), rename: sets.find((x) => x.rename_favorite),
          pillText, picked, len: (sets.find((x) => "break_minutes" in x) || {}).break_minutes, zoomOk, othersStopped, unzoomed,
          lit, litAfter, posNow, order: (sets.find((x) => x.order) || {}).order, overText, tilesGone};
})()""")
assert feat == {"sliders": 4, "vol2": 0.4, "ask": "Replace which stream with “Other”?", "replaceBtns": 4,
                "swap": {"replace": {"old": "https://albums.example/s3", "new": "https://other.example/x"}},
                "rename": {"rename_favorite": {"url": "https://other.example/y", "title": "Renamed"}},
                "pillText": "3:50 left", "picked": "10:00 left|10|100%", "len": 10, "zoomOk": True, "othersStopped": True, "unzoomed": True,
                "lit": [False, False, False, True], "litAfter": False, "posNow": "4,2,3,1",
                "order": ["https://albums.example/s4", "https://albums.example/s2", "https://albums.example/s3", "https://albums.example/s1"],
                "overText": "Break's over", "tilesGone": 0}, feat

# Pause/Play for each video: its Now Playing row (even when it's the only one), the break bar, and each break tile.
pz = _rt_exec("""(() => { try {
  const vid = (n) => ({url: "https://albums.example/p" + n, kind: "video", src: "http://127.0.0.1:9/t/p" + n + ".webm", start: 0, live: true, vod: false, title: "P" + n});
  const sent = []; const old = window.pycmd; window.pycmd = (m) => sent.push(m);
  const sets = () => sent.filter((m) => m.startsWith("backdrop:set:")).map((m) => JSON.parse(m.slice(13)));
  const base = {on: true, paused: false, held: [], muted: [], volume: 50, break_info: {active: false}};
  // One video: its row has Pause, which is the main Pause.
  backdrop.start(Object.assign({}, window._cfg, base, {streams: [vid(1)], urls: [vid(1).url], url: vid(1).url}));
  const ctl = document.querySelector("#bd-panel [data-tab=controls]"); ctl && ctl.click();
  const row = () => document.querySelector("#bd-panel [data-act=hold-slot]");
  const one = !!row() && row().title === "Pause";
  row().click();
  const v1 = document.querySelector("#bd-layer video");
  const onePaused = !v1.getAttribute("src") && row().title === "Play" &&
    document.querySelector("#bd-panel .bd-buttons [data-act=pause]").title === "Play" && JSON.stringify(sets().pop()) === '{"paused":true}';
  row().click();
  const onePlays = !!v1.getAttribute("src") && row().title === "Pause";
  // Two videos on a break: the bar has Pause, each tile has its own.
  backdrop.start(Object.assign({}, window._cfg, base, {streams: [vid(1), vid(2)], urls: [vid(1).url, vid(2).url], url: vid(1).url}));
  backdrop.updateBreak({active: true, elapsed: 10});
  const vids = [...document.querySelectorAll("#bd-layer video")];
  const tiles = [...document.querySelectorAll("#bd-layer .bd-tile-hold")];
  const bar = document.querySelector("#bd-break-pill [data-act=pause-all]");
  for (const t of tiles) t.style.transition = "none";  // read the opacity it settles at
  const shown = tiles.length === 2 && bar.textContent === "Pause all" && getComputedStyle(tiles[0]).opacity === "1";
  tiles[0].dispatchEvent(new PointerEvent("pointerdown", {bubbles: true, button: 0, pointerId: 1}));
  tiles[0].click();
  const justOne = !vids[0].getAttribute("src") && !!vids[1].getAttribute("src") && !document.querySelector("#bd-layer.bd-has-zoom") &&
    tiles[0].classList.contains("bd-held") && getComputedStyle(tiles[0]).opacity === "1" && JSON.stringify(sets().pop()) === '{"held":["https://albums.example/p1"]}';
  tiles[1].click();  // the last one playing: same as the main Pause
  const allViaTile = !vids[1].getAttribute("src") && bar.textContent === "Play all" && sets().pop().paused === true;
  bar.click();  // Play resumes both
  const barPlays = !!vids[0].getAttribute("src") && !!vids[1].getAttribute("src") && bar.textContent === "Pause all";
  bar.click();
  const barPaused = !vids[0].getAttribute("src") && !vids[1].getAttribute("src") && tiles.every((t) => t.classList.contains("bd-held"));
  tiles[1].click();  // everything paused: play just this one
  const onlySecond = !vids[0].getAttribute("src") && !!vids[1].getAttribute("src") && bar.textContent === "Pause all" &&
    JSON.stringify(sets().pop()) === '{"paused":false,"held":["https://albums.example/p1"]}';
  backdrop.updateBreak({active: false});
  const gone = document.querySelectorAll("#bd-layer .bd-tile-hold").length;
  // One video on a break: no tile buttons (the bar's Pause is that video), and the bar says just "Pause".
  backdrop.start(Object.assign({}, window._cfg, base, {streams: [vid(1)], urls: [vid(1).url], url: vid(1).url}));
  backdrop.updateBreak({active: true, elapsed: 10});
  const lone = document.querySelectorAll("#bd-layer .bd-tile-hold").length === 0 && !document.querySelector("#bd-layer .bd-hit") &&
    document.querySelector("#bd-break-pill [data-act=pause-all]").textContent === "Pause";
  backdrop.updateBreak({active: false});
  window.pycmd = old;
  return {one, onePaused, onePlays, shown, justOne, allViaTile, barPlays, barPaused, onlySecond, gone, lone};
  } catch (e) { return String(e && e.stack || e); } })()""")
assert pz == {"one": True, "onePaused": True, "onePlays": True, "shown": True, "justOne": True, "allViaTile": True,
              "barPlays": True, "barPaused": True, "onlySecond": True, "gone": 0, "lone": True}, pz

# Break, mouse resting: after 1.5 s the tile buttons hide (a paused one stays faint) and the bar shrinks to its timer;
# moving the mouse brings them back. Once the break is over the bar stays full.
_rt_exec("""(() => {
  const vid = (n) => ({url: "https://albums.example/i" + n, kind: "video", src: "http://127.0.0.1:9/t/i" + n + ".webm", start: 0, live: true, vod: false, title: "I" + n});
  backdrop.start(Object.assign({}, window._cfg, {on: true, paused: false, held: ["https://albums.example/i2"], muted: [], volume: 50,
    streams: [vid(1), vid(2)], urls: [vid(1).url, vid(2).url], url: vid(1).url, break_info: {active: false}}));
  backdrop.updateBreak({active: true, elapsed: 10, minutes: 5, left: 290});
  for (const t of document.querySelectorAll("#bd-layer .bd-tile-hold, #bd-break-pill")) t.style.transition = "none";
  return 1; })()""")
loop_i = QEventLoop(); QTimer.singleShot(1800, loop_i.quit); loop_i.exec()
idle = _rt_exec("""(() => {
  const vis = (sel) => getComputedStyle(document.querySelector(sel)).display !== "none";
  const tiles = [...document.querySelectorAll("#bd-layer .bd-tile-hold")].map((t) => getComputedStyle(t).opacity).join(",");
  const r = {idle: document.documentElement.classList.contains("bd-idle"), tiles, timer: vis("#bd-break-pill .bd-break-text"),
    pause: vis("#bd-break-pill [data-act=pause-all]"), back: vis("#bd-break-pill .bd-back"), lens: vis("#bd-break-pill .bd-break-len")};
  document.dispatchEvent(new PointerEvent("pointermove", {bubbles: true, clientX: 5, clientY: 5}));
  r.woke = !document.documentElement.classList.contains("bd-idle") && vis("#bd-break-pill [data-act=pause-all]") &&
    getComputedStyle(document.querySelector("#bd-layer .bd-tile-hold")).opacity === "1";
  return r; })()""")
assert idle == {"idle": True, "tiles": "0,0.6", "timer": True, "pause": False, "back": False, "lens": False, "woke": True}, idle
_rt_exec("backdrop.updateBreak({active: true, elapsed: 400, minutes: 5, left: 0}); 1")
loop_o = QEventLoop(); QTimer.singleShot(1800, loop_o.quit); loop_o.exec()
over = _rt_exec("""(() => [document.documentElement.classList.contains("bd-idle"),
  getComputedStyle(document.querySelector("#bd-break-pill .bd-back")).display !== "none"].join())()""")
assert over == "true,true", over  # resting, but Break's over: Back to Study stays in view
_rt_exec("backdrop.updateBreak({active: false}); 1")
assert _rt_exec("document.documentElement.classList.contains('bd-idle')") is False

# The website script (any site): in the break grid it lifts the site's video above the site's own title and buttons,
# and puts the page back when told to show them (the focused stream). Run here in a same-origin frame made to look
# like a site: video inside a stacked player, with a title bar drawn above it.
_rt_exec("""(() => {
  const f = document.createElement("iframe");
  f.id = "bd-fake-site";
  f.style.cssText = "position:fixed;left:0;top:0;width:400px;height:300px;border:0;z-index:2147483646";
  f.srcdoc = `<body style="margin:0"><div id="player" style="position:relative;z-index:1;width:400px;height:300px;transform:translateZ(0)">
    <div style="position:relative;z-index:10;width:100%;height:100%;overflow:hidden"><video id="v" style="position:absolute;left:20px;top:20px;width:300px;height:200px"></video></div>
    <div id="title" style="position:absolute;z-index:60;left:0;top:0;right:0;height:300px;background:red">Title</div></div></body>`;
  document.body.appendChild(f); return 1; })()""")
loop_s = QEventLoop(); QTimer.singleShot(500, loop_s.quit); loop_s.exec()
_rt_exec("""(() => { const w = document.getElementById("bd-fake-site").contentWindow;
  Object.defineProperty(w.document.getElementById("v"), "readyState", {get: () => 4});
  w.eval(%s); w.postMessage({bdBridge: "chrome", show: false}, "*"); return 1; })()""" % json.dumps(_bv.BRIDGE_JS))
loop_s = QEventLoop(); QTimer.singleShot(200, loop_s.quit); loop_s.exec()
solo = _rt_exec("""(() => { const d = document.getElementById("bd-fake-site").contentDocument;
  const r = [d.elementFromPoint(200, 150).id, d.elementFromPoint(5, 5).id];
  d.defaultView.postMessage({bdBridge: "chrome", show: true}, "*"); return r; })()""")
loop_s = QEventLoop(); QTimer.singleShot(200, loop_s.quit); loop_s.exec()
back = _rt_exec("""(() => { const d = document.getElementById("bd-fake-site").contentDocument;
  const r = [d.elementFromPoint(200, 150).id, !d.querySelector("[data-bd-solo],[data-bd-solo-up]"), !d.getElementById("bd-solo-style"),
    d.getElementById("v").style.width];
  document.getElementById("bd-fake-site").remove(); return r; })()""")
assert solo == ["v", "v"], solo  # only the video shows, filling the frame
assert back == ["title", True, True, "300px"], back  # the site as it was

# Double-tap P toggles peek on (clearing the study card zone completely); single tap P, double-tap P, or Esc exits
# without letting Esc bubble to AnkiWebView (so double-tap P works immediately again without clicking).
dt_res = _rt_exec("""(() => {
  const lockMsgs = [];
  const prevPycmd = window.pycmd;
  window.pycmd = (m) => {
    if (typeof m === "string" && m.startsWith("backdrop:peek_locked:")) lockMsgs.push(m);
    if (prevPycmd) prevPycmd(m);
  };
  let pageEscapes = 0;
  const onDocEsc = (e) => { if (e.key === "Escape") pageEscapes++; };
  document.addEventListener("keydown", onDocEsc);
  const tap = () => {
    document.dispatchEvent(new KeyboardEvent("keydown", {key: "p", code: "KeyP", bubbles: true}));
    document.dispatchEvent(new KeyboardEvent("keyup", {key: "p", code: "KeyP", bubbles: true}));
  };
  document.body.style.transition = "none";
  backdrop.peek(false);
  tap();
  const afterOneTap = document.documentElement.classList.contains("bd-peek");
  tap();
  const lockedOn = document.documentElement.classList.contains("bd-peek");
  const lockedBodyOp = getComputedStyle(document.body).opacity;
  const lockedPtr = getComputedStyle(document.body).pointerEvents;
  // Re-calling start() (e.g., settings update or card swap) keeps locked peek active.
  backdrop.start(window._cfg);
  const keptOnStart = document.documentElement.classList.contains("bd-peek");
  // Single tap P unlocks immediately; a 2nd tap right after does not re-lock.
  tap();
  const afterUnlockTap = document.documentElement.classList.contains("bd-peek");
  tap();
  const afterSecondExitTap = document.documentElement.classList.contains("bd-peek");
  // Lock again via peekKey (Python _PeekFilter path), exit with Escape (swallowed before bubbling), then re-lock immediately.
  backdrop.peek(false);
  backdrop.peekKey(true); backdrop.peekKey(false);
  backdrop.peekKey(true); backdrop.peekKey(false);
  const lockedViaFilter = document.documentElement.classList.contains("bd-peek");
  document.dispatchEvent(new KeyboardEvent("keydown", {key: "Escape", code: "Escape", bubbles: true}));
  const afterEsc = document.documentElement.classList.contains("bd-peek");
  tap(); tap();
  const relockedAfterEsc = document.documentElement.classList.contains("bd-peek");
  backdrop.peek(false);
  // Double-tapping P during Break mode does not lock peek on after leaving Break mode.
  backdrop.updateBreak({active: true, elapsed: 1, minutes: 0, left: 0});
  tap(); tap();
  backdrop.updateBreak({active: false});
  const afterBreakPeek = document.documentElement.classList.contains("bd-peek");
  document.removeEventListener("keydown", onDocEsc);
  window.pycmd = prevPycmd;
  return {afterOneTap, lockedOn, lockedBodyOp, lockedPtr, keptOnStart, afterUnlockTap, afterSecondExitTap,
    lockedViaFilter, afterEsc, relockedAfterEsc, pageEscapes, afterBreakPeek, lockMsgs};
})()""")
assert dt_res == {
    "afterOneTap": False,
    "lockedOn": True,
    "lockedBodyOp": "0",
    "lockedPtr": "none",
    "keptOnStart": True,
    "afterUnlockTap": False,
    "afterSecondExitTap": False,
    "lockedViaFilter": True,
    "afterEsc": False,
    "relockedAfterEsc": True,
    "pageEscapes": 0,
    "afterBreakPeek": False,
    "lockMsgs": [
        "backdrop:peek_locked:1",
        "backdrop:peek_locked:0",
        "backdrop:peek_locked:1",
        "backdrop:peek_locked:0",
        "backdrop:peek_locked:1",
        "backdrop:peek_locked:0",
    ],
}, dt_res

# In Break mode with a single website/YouTube stream, going idle (1.5s) retracts YouTube/site chrome via bdBridge,
# and waking with the mouse restores it immediately alongside the break bar.
_rt_exec("""(() => {
  const yt = {url: "https://youtu.be/idlecheck1", kind: "youtube", src: "about:blank", start: 0, live: false, title: "YT"};
  backdrop.start(Object.assign({}, window._cfg, {on: true, paused: false, held: [], muted: [], volume: 50,
    streams: [yt], urls: [yt.url], url: yt.url, break_info: {active: false}}));
  const fr = document.querySelector("#bd-layer iframe");
  window._chromeMsgs = [];
  fr.contentWindow.postMessage = (m) => { if (m && m.bdBridge === "chrome") window._chromeMsgs.push(m.show); };
  backdrop.updateBreak({active: true, elapsed: 5, minutes: 5, left: 295});
  return 1;
})()""")
loop_yt = QEventLoop(); QTimer.singleShot(1800, loop_yt.quit); loop_yt.exec()
yt_idle = _rt_exec("""(() => {
  const idleAfter = document.documentElement.classList.contains("bd-idle");
  const msgsAfterIdle = window._chromeMsgs.slice();
  document.dispatchEvent(new PointerEvent("pointermove", {bubbles: true, clientX: 9, clientY: 9}));
  const idleOnWake = document.documentElement.classList.contains("bd-idle");
  const msgsAfterWake = window._chromeMsgs.slice();
  backdrop.updateBreak({active: false});
  return {idleAfter, msgsAfterIdle, idleOnWake, msgsAfterWake};
})()""")
assert yt_idle["idleAfter"] is True and yt_idle["idleOnWake"] is False, yt_idle
assert yt_idle["msgsAfterIdle"] and all(m is False for m in yt_idle["msgsAfterIdle"]), yt_idle
assert yt_idle["msgsAfterWake"] == yt_idle["msgsAfterIdle"] + [True], yt_idle

# Side-by-side split view: clicking "Side by side" shrinks card body to left pane, pins clear interactive #bd-layer on right,
# hides Backdrop-only sliders, shows #bd-split-handle, and expands back to full 1280px during Peek/Break.
side_res = _rt_exec("""(() => {
  const msgs = [];
  const prevPycmd = window.pycmd;
  window.pycmd = (m) => { if (typeof m === "string" && m.startsWith("backdrop:set:")) msgs.push(JSON.parse(m.slice(13))); if (prevPycmd) prevPycmd(m); };
  const yt = {url: "https://www.tiktok.com/@study/video/1", kind: "page", src: "about:blank", start: 0, live: false, title: "TT"};
  const v = {url: "https://example.com/clip.webm", kind: "video", src: "", start: 0, live: true, vod: true, duration: 120, album: {index: 0, count: 3}, title: "Clip"};
  backdrop.start(Object.assign({}, window._cfg, {on: true, plate: true, lite: false, picture: true, panel: true,
    side_by_side: false, side_width: 40, strength: 30, streams: [yt, v], urls: [yt.url, v.url], url: yt.url, break_info: {active: false}}));
  for (const el of document.querySelectorAll("#bd-layer .bd-slot > *")) el.style.transition = "none";
  const bdOnlyBefore = document.querySelector("#bd-panel .bd-backdrop-only").hidden;
  document.querySelector("#bd-panel input[data-key='side_by_side']").click();
  const sideOn = document.documentElement.classList.contains("bd-side");
  const bdOnlySide = document.querySelector("#bd-panel .bd-backdrop-only").hidden;
  const bodyW = Math.round(document.body.getBoundingClientRect().width);
  const layerRect = document.getElementById("bd-layer").getBoundingClientRect();
  const layerCS = getComputedStyle(document.getElementById("bd-layer"));
  const vidCS = getComputedStyle(document.querySelector("#bd-layer video"));
  const ptr = layerCS.pointerEvents, vidOp = vidCS.opacity, vidFilter = vidCS.filter;
  const handleDisp = getComputedStyle(document.getElementById("bd-split-handle")).display;
  // Side-by-side smart-fits 1 vertical TikTok (taller row) + 1 landscape video (shorter row), both full pane width.
  const slotRects = Array.from(document.querySelectorAll("#bd-layer .bd-slot")).map((el) => {
    const r = el.getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)];
  });
  const nowSideTitle = document.querySelector("#bd-panel .bd-slots-title").textContent;
  // 2 vertical TikToks in Side-by-side sit side-by-side in 2 columns (not squished into 2 short rows).
  const tt2 = {url: "https://www.tiktok.com/@study/video/2", kind: "page", src: "about:blank", start: 0, live: false, title: "TT2"};
  backdrop.start(Object.assign({}, window._cfg, {on: true, plate: true, lite: false, picture: true, panel: true,
    side_by_side: true, side_width: 40, strength: 30, streams: [yt, tt2], urls: [yt.url, tt2.url], url: yt.url, break_info: {active: false}}));
  const twoVertRects = Array.from(document.querySelectorAll("#bd-layer .bd-slot")).map((el) => {
    const r = el.getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)];
  });
  // 3 streams in Side-by-side: 4th stream is capped out, Now Playing shows (3/3), and 2 vertical + 1 landscape pairs verticals side-by-side.
  const extra = {url: "https://example.com/extra.webm", kind: "video", src: "", start: 0, live: false, title: "Extra"};
  backdrop.start(Object.assign({}, window._cfg, {on: true, plate: true, lite: false, picture: true, panel: true,
    side_by_side: true, side_width: 40, strength: 30, streams: [yt, tt2, v, extra], urls: [yt.url, tt2.url, v.url, extra.url], url: yt.url, break_info: {active: false}}));
  const threeSlotCount = document.querySelectorAll("#bd-layer .bd-slot").length;
  const threeTitle = document.querySelector("#bd-panel .bd-slots-title").textContent;
  const mix3Rects = Array.from(document.querySelectorAll("#bd-layer .bd-slot")).map((el) => {
    const r = el.getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)];
  });
  // Restore 2-stream state before Peek & toggle-back checks.
  backdrop.start(Object.assign({}, window._cfg, {on: true, plate: true, lite: false, picture: true, panel: true,
    side_by_side: true, side_width: 40, strength: 30, streams: [yt, v], urls: [yt.url, v.url], url: yt.url, break_info: {active: false}}));
  // Peek expands #bd-layer back to full width (1280px), then returns cleanly to Side-by-side.
  backdrop.peek(true);
  const peekLayerW = Math.round(document.getElementById("bd-layer").getBoundingClientRect().width);
  backdrop.peek(false);
  const backSideW = Math.round(document.getElementById("bd-layer").getBoundingClientRect().width);
  // Switch back to Backdrop mode.
  document.querySelector("#bd-panel input[data-key='side_by_side']").click();
  const sideOff = !document.documentElement.classList.contains("bd-side");
  // Simulate video "ended" near EOF (115s of 120s): must advance album rather than repeating the same track.
  const vidEl = document.querySelector("#bd-layer video");
  const albumMsgs = [];
  window.pycmd = (m) => { if (typeof m === "string" && m.startsWith("backdrop:album:")) albumMsgs.push(m); if (prevPycmd) prevPycmd(m); };
  Object.defineProperty(vidEl, "currentTime", {value: 115, configurable: true});
  vidEl.dispatchEvent(new Event("timeupdate"));
  vidEl.dispatchEvent(new Event("ended"));
  window.pycmd = prevPycmd;
  backdrop.start(Object.assign({}, window._cfg, {on: true, side_by_side: false, streams: [{url:"u1", kind:"video", src:"", start:0, live:false, title:""}], urls:["u1"], url:"u1"}));
  return {msgs, bdOnlyBefore, sideOn, bdOnlySide, bodyW, layerLeft: Math.round(layerRect.left), layerW: Math.round(layerRect.width),
    ptr, vidOp, vidFilter, handleDisp, slotRects, nowSideTitle, twoVertRects, threeSlotCount, threeTitle, mix3Rects,
    peekLayerW, backSideW, sideOff, albumMsgs};
})()""")
assert side_res["bdOnlyBefore"] is False and side_res["sideOn"] is True and side_res["bdOnlySide"] is True, side_res
assert side_res["bodyW"] == 768 and side_res["layerLeft"] == 768 and side_res["layerW"] == 512, side_res
assert side_res["ptr"] == "auto" and side_res["vidOp"] == "1" and side_res["vidFilter"] == "none" and side_res["handleDisp"] == "block", side_res
assert side_res["nowSideTitle"] == "Now Playing (2/3)", side_res
assert side_res["slotRects"][0][0] >= 510 and side_res["slotRects"][1][0] >= 510 and side_res["slotRects"][0][1] > side_res["slotRects"][1][1], side_res
assert len(side_res["twoVertRects"]) == 2 and all(w < 300 and h == 800 for w, h in side_res["twoVertRects"]), side_res
assert side_res["threeSlotCount"] == 3 and side_res["threeTitle"] == "Now Playing (3/3)", side_res
assert side_res["mix3Rects"][0][0] < 300 and side_res["mix3Rects"][1][0] < 300 and side_res["mix3Rects"][2][0] >= 510, side_res
assert side_res["peekLayerW"] == 1280 and side_res["backSideW"] == 512 and side_res["sideOff"] is True, side_res
assert side_res["msgs"] == [{"side_by_side": True}, {"side_by_side": False}], side_res
assert side_res["albumMsgs"] == ['backdrop:album:{"url":"https://example.com/clip.webm","step":1}'], side_res

# Live-dot propagation on folder open (>20 links), direct Browse (↗ on all 4 rows + right-click/Shift+click),
# and unified Now Playing Volume + Mute + Seek/Skip controls (including single live streams).
ux_res = _rt_exec("""(() => {
  const cmds = [];
  const prevPycmd = window.pycmd;
  window.pycmd = (m) => { cmds.push(m); };
  const live1 = {url: "https://streams.example/live1", kind: "video", src: "", start: 0, live: true, vod: false, title: "Live Stream One"};
  const favs30 = Array.from({length: 30}, (_, i) => ({url: "https://streams.example/ch" + i, title: "Channel " + i}));
  // 1. Single live stream: has inline Mute + Volume slider synced with Display & Sound Volume, auto-unmutes when dragged > 0, and has ↗ button.
  backdrop.start(Object.assign({}, window._cfg, {on: true, panel: true, side_by_side: false, volume: 60, muted: [live1.url],
    streams: [live1], urls: [live1.url], url: live1.url, favorites: favs30, recent: [{url: "https://streams.example/rec1", title: "Rec 1"}]}));
  const ctl = document.querySelector("#bd-panel [data-tab=controls]"); ctl && ctl.click();
  const row = document.querySelector("#bd-panel .bd-slot-row");
  const singleHasVol = !!row.querySelector(".bd-slot-vol");
  const singleTitleW = Math.round(row.querySelector(".bd-slot-name").getBoundingClientRect().width);
  const volMutedTxt = row.querySelector(".bd-slot-vol-val").textContent;
  const volSlider = row.querySelector(".bd-slot-vol");
  volSlider.value = "75";
  volSlider.dispatchEvent(new Event("input", {bubbles: true}));
  volSlider.dispatchEvent(new Event("change", {bubbles: true}));
  const mainVolSynced = document.querySelector('#bd-panel input[data-key="volume"]').value;
  const vidVol = Math.round(document.querySelector("#bd-layer video").volume * 100);
  const unmutedAfterDrag = row.querySelector(".bd-slot-vol-val").textContent;
  row.querySelector("[data-act='browse-url']").click();
  // 2. VOD expanded seek drawer keeps -10s / range / +10s on one row AND keeps Mute + Volume visible in the same row.
  const vod1 = {url: "https://vimeo.com/v99", kind: "video", src: "", start: 20, live: true, vod: true, duration: 300, title: "VOD 99"};
  backdrop.start(Object.assign({}, window._cfg, {on: true, panel: true, side_by_side: false, volume: 75, muted: [],
    streams: [vod1, live1, {url: "https://streams.example/s3", kind: "video", src: "", start: 0, live: true, title: "S3"},
              {url: "https://streams.example/s4", kind: "video", src: "", start: 0, live: true, title: "S4"}],
    urls: [vod1.url, live1.url, "https://streams.example/s3", "https://streams.example/s4"], url: vod1.url, favorites: favs30}));
  const openBtns4 = document.querySelectorAll("#bd-panel .bd-slot-row [data-act='browse-url']").length;
  const vodRow = document.querySelector("#bd-panel .bd-slot-row[data-slot-url='https://vimeo.com/v99']");
  vodRow.querySelector(".bd-seekable").click();
  const vodRowOpen = document.querySelector("#bd-panel .bd-slot-row[data-slot-url='https://vimeo.com/v99']");
  const seekCtrlSameRow = !!vodRowOpen.querySelector(".bd-seek-ctrl .bd-slot-range") && vodRowOpen.querySelectorAll(".bd-seek-ctrl .bd-skip-btn").length === 2;
  const volKeptWhileSeek = !!vodRowOpen.querySelector(".bd-slot-vol") && !!vodRowOpen.querySelector("[data-act='mute-slot']");
  // 3. Opening Library tab with 30 favorites sends all 30 prioritized first; Shift+click and right-click send browse_url without playing.
  cmds.length = 0;
  const lib = document.querySelector("#bd-panel [data-tab=library]"); lib && lib.click();
  const liveMsg = cmds.filter((m) => m.startsWith("backdrop:livecheck:")).pop();
  const liveAsked = liveMsg ? JSON.parse(liveMsg.slice(19)) : [];
  cmds.length = 0;
  const item0 = document.querySelector("#bd-panel .bd-fav-body .bd-item");
  item0.dispatchEvent(new MouseEvent("click", {bubbles: true, shiftKey: true}));
  // Right-click: a small menu (Play next / Add to queue / Open in Browse), nothing plays by itself.
  item0.dispatchEvent(new MouseEvent("contextmenu", {bubbles: true, cancelable: true, clientX: 50, clientY: 50}));
  const menuOpts = Array.from(document.querySelectorAll("#bd-panel .bd-menu button")).map((b) => b.textContent);
  const pick = (label) => Array.from(document.querySelectorAll("#bd-panel .bd-menu button")).find((b) => b.textContent === label).click();
  pick("Open in Browse");
  const menuGone = !document.querySelector("#bd-panel .bd-menu");
  item0.dispatchEvent(new MouseEvent("contextmenu", {bubbles: true, cancelable: true, clientX: 50, clientY: 50}));
  pick("Play next");
  item0.dispatchEvent(new MouseEvent("contextmenu", {bubbles: true, cancelable: true, clientX: 50, clientY: 50}));
  pick("Add to queue");
  window.pycmd = prevPycmd;
  return {singleHasVol, singleTitleW, volMutedTxt, mainVolSynced, vidVol, unmutedAfterDrag, openBtns4,
          seekCtrlSameRow, volKeptWhileSeek, liveAskedLen: liveAsked.length, liveFirst: liveAsked[0], liveLast: liveAsked[29],
          browseCmds: cmds, menuOpts, menuGone};
})()""")
assert ux_res["singleHasVol"] is True and ux_res["singleTitleW"] >= 70, ux_res
assert ux_res["volMutedTxt"] == "Muted" and ux_res["mainVolSynced"] == "75" and ux_res["vidVol"] == 75 and ux_res["unmutedAfterDrag"] == "75%", ux_res
assert ux_res["openBtns4"] == 4 and ux_res["seekCtrlSameRow"] is True and ux_res["volKeptWhileSeek"] is True, ux_res
assert ux_res["liveAskedLen"] >= 30 and ux_res["liveFirst"] == "https://streams.example/ch0" and ux_res["liveLast"] == "https://streams.example/ch29", ux_res
assert ux_res["menuOpts"] == ["Play next", "Add to queue", "Open in Browse"] and ux_res["menuGone"], ux_res
q0 = [m for m in ux_res["browseCmds"] if m.startswith("backdrop:set:")]
assert ux_res["browseCmds"][:2] == ["backdrop:browse_url:https://streams.example/ch0", "backdrop:browse_url:https://streams.example/ch0"], ux_res
assert [json.loads(m[13:])["queue_add"]["front"] for m in q0] == [True, False] and all(
    json.loads(m[13:])["queue_add"]["url"] == "https://streams.example/ch0" for m in q0), ux_res


# ---- 2026-12-09: YouTube played directly (video + audio files), Up next, Reset, ended/repeat, watchdog ----
import shutil as _sh, subprocess as _sp, tempfile as _tf, threading as _thr, time as _tm
from http.server import SimpleHTTPRequestHandler as _SH, ThreadingHTTPServer as _TS

def _writes_webm(m):  # Anki 26.11's own mpv for Mac can't; the converter Backdrop downloads can
    return bool(m and os.path.exists(m)) and "--ovc=libvpx " in _sp.run([m, "--no-config", "--ovc=help"], capture_output=True, text=True).stdout


_mpv = next((m for m in (os.environ.get("BACKDROP_TEST_MPV", ""), "/Applications/Anki.app/Contents/Resources/app_packages/anki_audio/mpv",
                         *__import__("glob").glob(os.path.expanduser("~/Library/Application Support/Anki2/backdrop_converter/*/anki_audio/mpv")),
                         _sh.which("mpv") or "") if _writes_webm(m)), "")
if not _mpv:
    print("web ok (direct-video checks skipped: no mpv to make test media)")
    sys.exit(0)
_media = _tf.mkdtemp()
_sp.run([_mpv, "--no-config", "--really-quiet", "av://lavfi:testsrc=size=640x360:rate=30", "--length=12",
         f"--o={_media}/v.webm", "--of=webm", "--ovc=libvpx", "--ovcopts=b=500k,g=30", "--no-audio"], check=True, timeout=60)
_sp.run([_mpv, "--no-config", "--really-quiet", "av://lavfi:sine=frequency=440:sample_rate=48000", "--length=12",
         f"--o={_media}/a.webm", "--of=webm", "--oac=libopus", "--no-video"], check=True, timeout=60)
_requests = []


class _MH(_SH):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=_media, **k)

    def log_message(self, *a):
        pass

    def do_GET(self):
        _requests.append(self.path)
        if self.path.startswith("/stall"):  # sends the first part of the video, then nothing (a frozen stream)
            data = open(os.path.join(_media, "v.webm"), "rb").read()
            self.send_response(200)
            self.send_header("Content-Type", "video/webm")
            self.send_header("Access-Control-Allow-Origin", "*")  # like Anki's own converter
            self.end_headers()
            try:
                self.wfile.write(data[:120000])
                self.wfile.flush()
                _tm.sleep(40)
            except OSError:
                pass
            return
        path = os.path.join(_media, self.path.lstrip("/").split("?")[0])
        if not os.path.isfile(path):
            self.send_error(404)
            return
        data = open(path, "rb").read()
        rng = self.headers.get("Range", "")
        start, end = 0, len(data) - 1
        if rng.startswith("bytes="):  # seeking needs byte ranges, like YouTube's own servers give
            a, _, b = rng[6:].partition("-")
            start, end = int(a or 0), int(b) if b else len(data) - 1
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
        else:
            self.send_response(200)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Type", "video/webm" if path.endswith("v.webm") else "audio/webm")
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        try:
            self.wfile.write(data[start:end + 1])
        except OSError:
            pass


_ms = _TS(("127.0.0.1", 0), _MH)
_ms.daemon_threads = True
_thr.Thread(target=_ms.serve_forever, daemon=True).start()
M = f"http://127.0.0.1:{_ms.server_port}"


def _wait(ms):
    lp = QEventLoop()
    QTimer.singleShot(ms, lp.quit)
    lp.exec()


def _js(code):
    out = []
    lp = QEventLoop()
    page.runJavaScript(code, lambda v: (out.append(v), lp.quit()))
    lp.exec()
    return out[0] if out else None


Y = "https://www.youtube.com/watch?v=jfKfPfyJRdk"
base = {"on": True, "plate": True, "lite": False, "picture": True, "panel": True, "strength": 60, "plate_opacity": 70,
        "true_transparency": False, "side_by_side": False, "side_width": 38, "volume": 40, "paused": False, "quality": "2160",
        "title": "", "recent": [], "folders": [], "urls": [Y], "url": Y, "muted": [], "held": [], "volumes": {},
        "break_info": {}, "fps": "auto", "live_status": {}, "end_mode": "upnext", "queue_n": 0,
        "up_next": {"title": "Next one", "queued": 0, "shuffle": None, "repeat": False}}
direct = {"url": Y, "title": "A video", "kind": "video", "src": M + "/v.webm", "audio": M + "/a.webm", "yt": True,
          "start": 0, "height": 360, "duration": 12}
run_html(f"<!doctype html><html><head><style>{CSS}</style><script>{JS}</script></head><body><div id='qa'>Card</div></body></html>",
         "(() => { window._c = []; window.pycmd = (m) => window._c.push(m); return true; })()")
from PyQt6.QtWebEngineCore import QWebEngineSettings as _WS
page.settings().setAttribute(_WS.WebAttribute.PlaybackRequiresUserGesture, False)  # as Anki's allow_autoplay()
_js("""(() => { const p = HTMLAudioElement.prototype.play; window._auds = [];
  HTMLAudioElement.prototype.play = function () { if (this.getAttribute('src') && !window._auds.includes(this)) window._auds.push(this); return p.call(this); };
  return 1; })()""")
_js("backdrop.start(%s)" % json.dumps({**base, "streams": [direct]}))
_wait(2500)
r = _js("""(() => { const v = document.querySelector("#bd-layer video");
  const btns = Array.from(document.querySelectorAll('#bd-panel .bd-buttons .bd-icon')).map((b) => b.dataset.act);
  const un = document.querySelector('#bd-panel .bd-upnext');
  return {t: v && v.currentTime, muted: v && v.muted, loop: v && v.loop, btns, unHidden: un.hidden, unText: un.textContent,
          shuffleBtn: !!un.querySelector('.bd-shuffle'), badge: document.querySelector('#bd-panel .bd-q-badge').textContent}; })()""")
assert r["t"] > 1 and r["muted"] is True and r["loop"] is False, r  # the picture plays; its sound comes from the audio file
assert r["btns"][:2] == ["pause", "reset"], r  # Reset sits next to Pause
assert not r["unHidden"] and "Up next: Next one" in r["unText"] and "Skip" in r["unText"] and not r["shuffleBtn"], r
assert "Playing 360p" in r["badge"], r
# Skip and Reset ask Python; a playlist shows ⤨, and clicking it asks Python to shuffle.
_js("""(() => { window._c.length = 0; document.querySelector('#bd-panel .bd-skip-next').click();
  document.querySelector('#bd-panel [data-act=reset]').click(); return true; })()""")
assert _js("window._c") == ["backdrop:skip:" + Y, "backdrop:reset"], _js("window._c")
_js("backdrop.start(%s)" % json.dumps({**base, "streams": [direct], "up_next": {"title": "T2", "queued": 0, "shuffle": False, "repeat": False}}))
_js("(() => { window._c.length = 0; document.querySelector('#bd-panel .bd-shuffle').click(); return true; })()")
assert _js("window._c") == ['backdrop:set:{"shuffle":true}'], _js("window._c")
# The audio file plays alongside, at the backdrop volume.
_wait(1500)
r = _js("""(() => { const v = document.querySelector('#bd-layer video'); const s = performance.getEntriesByType('resource')
  .filter((e) => e.name.endsWith('/a.webm')).length; return {t: v.currentTime, audioLoaded: s}; })()""")
assert r["audioLoaded"] >= 1, r
a_ = _js("""(() => { const a = window._auds[0], v = document.querySelector('#bd-layer video');
  return a ? {p: a.paused, gap: Math.abs(a.currentTime - v.currentTime), vol: a.volume, t: a.currentTime} : null; })()""")
assert a_ and not a_["p"] and a_["t"] > 1 and a_["gap"] < 0.5 and abs(a_["vol"] - 0.4) < 0.05, a_  # the sound plays in step
# At the end: Python decides what's next (Up next); in Repeat it plays again right here.
_js("(() => { window._c.length = 0; const v = document.querySelector('#bd-layer video'); v.currentTime = 11.5; return true; })()")
_wait(2500)
assert ("backdrop:ended:" + Y) in _js("window._c"), (_js("window._c"), _js("""(() => { const v = document.querySelector('#bd-layer video');
  return {n: document.querySelectorAll('#bd-layer video').length, t: v.currentTime, d: v.duration, p: v.paused, e: v.ended, rs: v.readyState, src: v.src}; })()"""))
_js("backdrop.start(%s)" % json.dumps({**base, "streams": [direct], "repeat": "one"}))
_js("(() => { window._c.length = 0; const v = document.querySelector('#bd-layer video'); v.currentTime = 11.5; v.play(); return true; })()")
_wait(2500)
r = _js("(() => ({c: window._c.slice(), t: document.querySelector('#bd-layer video').currentTime}))()")
assert not any(m.startswith("backdrop:ended:") for m in r["c"]) and r["t"] < 5, r
# Watchdog: a direct video whose stream freezes is looked up again (no click needed).
stalled = {**direct, "src": M + "/stall-direct.webm"}
_js("backdrop.start(%s)" % json.dumps({**base, "streams": [stalled], "end_mode": "upnext", "rebuild": True}))
_js("window._c.length = 0")
t0 = _tm.monotonic()
while _tm.monotonic() - t0 < 25 and ("backdrop:error:ytdirect:" + Y) not in (_js("window._c") or []):
    _wait(1000)
assert ("backdrop:error:ytdirect:" + Y) in _js("window._c"), (_js("window._c"), _js("""(() => { const v = document.querySelector('#bd-layer video');
  return {n: document.querySelectorAll('#bd-layer video').length, t: v.currentTime, p: v.paused, rs: v.readyState, ns: v.networkState, src: v.src, err: v.error && v.error.message, hidden: document.hidden, auto: v.autoplay, buf: v.buffered.length && v.buffered.end(0)}; })()"""), _requests)
print(f"watchdog: direct video stall caught after {_tm.monotonic() - t0:.0f} s")
# ...and a converted stream that freezes reconnects to the converter (a fresh one starts).
T = "https://www.twitch.tv/neutralchannel"
conv = {"url": T, "title": "Live", "kind": "video", "src": M + "/stall-live.webm", "live": True, "start": 0}
_requests.clear()
_js("backdrop.start(%s)" % json.dumps({**base, "urls": [T], "url": T, "streams": [conv], "up_next": None, "rebuild": True,
                                         "muted": [T]}))  # muted: this test page has no click that would allow sound
_wait(1500)
_js("document.querySelector('#bd-layer video').play().catch(() => {})")  # it played, then froze (like a Twitch ad break)
t0 = _tm.monotonic()
while _tm.monotonic() - t0 < 25 and sum(p.startswith("/stall-live.webm") for p in _requests) < 2:
    _wait(1000)
assert sum(p.startswith("/stall-live.webm") for p in _requests) >= 2, (_requests, _js("window._c"), _js("""(() => { const v = document.querySelector('#bd-layer video');
  return {t: v.currentTime, p: v.paused, rs: v.readyState, err: v.error && v.error.message, buf: v.buffered.length && v.buffered.end(0)}; })()"""))
assert any(p.startswith("/stall-live.webm?r=") for p in _requests), _requests
print(f"watchdog: frozen converter reconnected after {_tm.monotonic() - t0:.0f} s")
_ms.shutdown()
_sh.rmtree(_media, ignore_errors=True)

# 6. Auto-scale review cards (Backdrop + Side-by-side), AnKing #popup-container positioning, and collapsible Advanced sidebar.
view_scale = QWebEngineView()
view_scale.resize(900, 700)
view_scale.show()
page_scale = view_scale.page()
loop_scale = QEventLoop()
page_scale.loadFinished.connect(lambda _ok: loop_scale.quit())
scale_html = f"""<!doctype html><html><head>
<style>
#popup-container {{
  position: absolute; bottom: 30px; right: 10px; width: 480px; height: 340px;
  display: block; background: #fff; border: 1px solid #d0d0d0; z-index: 110;
}}
</style>
<style>{CSS} * {{ transition: none !important; }}</style><script>{JS}</script></head>
<body>
  <div id="qa">
    <div id="card-text">Short card</div>
    <div id="popup-container">Wiki</div>
  </div>
</body></html>"""
page_scale.setHtml(scale_html)
loop_scale.exec()


def _scale_js(code):
    out = []
    lp = QEventLoop()
    page_scale.runJavaScript(code, lambda v: (out.append(v), lp.quit()))
    lp.exec()
    return out[0] if out else None


# 6a. Narrow/medium window (900x700) stays at 1.00x; collapsible Advanced starts collapsed and resets on close.
r_narrow = _scale_js("""(() => {
  window._scmds = [];
  window.pycmd = (m) => window._scmds.push(m);
  backdrop.start({on:true, plate:true, lite:false, picture:true, panel:true, side_by_side:false,
    url:"https://example.com/v.webm", kind:"video", src:"", start:0,
    strength:30, plate_opacity:70, volume:50, paused:true, title:"Vid", recent:[]});
  const advBody = document.querySelector("#bd-panel .bd-adv-body");
  const advBtn = document.querySelector("#bd-panel [data-act=toggle-adv]");
  const slotsCard = document.querySelector("#bd-panel .bd-slots-card");
  const volCard = document.querySelector("#bd-panel .bd-vol-card");
  const initState = {
    advHidden: advBody.hidden,
    advExpanded: advBtn.getAttribute("aria-expanded"),
    slotsVisible: !slotsCard.hidden && slotsCard.offsetHeight > 0,
    volVisible: !volCard.hidden && volCard.offsetHeight > 0,
  };
  advBtn.click();
  const openedState = { advHidden: advBody.hidden, advExpanded: advBtn.getAttribute("aria-expanded") };
  // Close panel via toggle button and reopen -> Advanced resets to collapsed.
  document.querySelector("#bd-panel .bd-head [data-act=toggle]").click();
  document.querySelector("#bd-panel .bd-tab").click();
  const resetState = { advHidden: advBody.hidden, advExpanded: advBtn.getAttribute("aria-expanded") };
  // Close panel cleanly to measure 900x700 card width.
  document.querySelector("#bd-panel .bd-head [data-act=toggle]").click();
  const qa = document.getElementById("qa");
  return {
    initState, openedState, resetState,
    scaled: document.documentElement.classList.contains("bd-scaled"),
    qaWidth: Math.round(qa.getBoundingClientRect().width),
  };
})()""")
assert r_narrow["initState"] == {"advHidden": True, "advExpanded": "false", "slotsVisible": True, "volVisible": True}, r_narrow
assert r_narrow["openedState"] == {"advHidden": False, "advExpanded": "true"}, r_narrow
assert r_narrow["resetState"] == {"advHidden": True, "advExpanded": "false"}, r_narrow
assert r_narrow["scaled"] is False and r_narrow["qaWidth"] == 760, r_narrow

# 6b. Side-by-side at 1280x800 (pane ~794px) stays at 1.00x.
view_scale.resize(1280, 800)
_wait(150)
r_side_mid = _scale_js("""(() => {
  backdrop.start({on:true, plate:true, lite:false, picture:true, panel:false, side_by_side:true, side_width:38,
    url:"https://example.com/v.webm", kind:"video", src:"", start:0,
    strength:30, plate_opacity:70, volume:50, paused:true, title:"Vid", recent:[]});
  return {
    scaled: document.documentElement.classList.contains("bd-scaled"),
    scaleVar: document.documentElement.style.getPropertyValue("--bd-card-scale"),
  };
})()""")
assert r_side_mid["scaled"] is False and r_side_mid["scaleVar"] == "", r_side_mid

# 6c. Large monitor (1920x1080): Backdrop scales up to 1.45x, Side-by-side scales cleanly inside left pane,
#     Overview does NOT scale, and #popup-container stays pinned inside the study viewport without clipping.
view_scale.resize(1920, 1080)
_wait(150)
r_big = _scale_js("""(() => {
  window._scmds = [];
  const _zp = document.createElement("div");
  _zp.style.cssText = "position:fixed;width:100px;height:1px;zoom:2;visibility:hidden;pointer-events:none;";
  document.body.appendChild(_zp);
  const zoomInRect = _zp.getBoundingClientRect().width > 150;
  _zp.remove();
  // 1) Backdrop mode, panel closed, short card.
  backdrop.start({on:true, plate:true, lite:false, picture:true, panel:false, side_by_side:false,
    url:"https://example.com/v.webm", kind:"video", src:"", start:0,
    strength:30, plate_opacity:70, volume:50, paused:true, title:"Vid", recent:[]});
  const qa = document.getElementById("qa");
  const pop = document.getElementById("popup-container");
  const popRectShort = pop.getBoundingClientRect();
  const bdShort = {
    scaled: document.documentElement.classList.contains("bd-scaled"),
    scale: document.documentElement.style.getPropertyValue("--bd-card-scale"),
    qaW: qa.getBoundingClientRect().width,
    qaRight: qa.getBoundingClientRect().right,
    popPos: getComputedStyle(pop).position,
    popW: popRectShort.width,
    popTop: popRectShort.top,
    popLeft: popRectShort.left,
    popRight: popRectShort.right,
    popBottom: popRectShort.bottom,
    iw: window.innerWidth,
    ih: window.innerHeight,
  };
  // Tall card (2000px): popup still stays at viewport bottom-right.
  document.getElementById("card-text").style.height = "2000px";
  const popRectTall = pop.getBoundingClientRect();
  const bdTall = {
    popRight: popRectTall.right,
    popBottom: popRectTall.bottom,
    popW: popRectTall.width,
  };
  document.getElementById("card-text").style.height = "";

  // 2) Backdrop mode with sidebar open: card fits left of sidebar, popup clears sidebar.
  backdrop.start({on:true, plate:true, lite:false, picture:true, panel:true, side_by_side:false,
    url:"https://example.com/v.webm", kind:"video", src:"", start:0,
    strength:30, plate_opacity:70, volume:50, paused:true, title:"Vid", recent:[]});
  const qaPanel = qa.getBoundingClientRect();
  const popPanel = pop.getBoundingClientRect();
  const bdPanel = {
    qaRight: qaPanel.right,
    popRight: popPanel.right,
    iw: window.innerWidth,
  };

  // 3) Toggle auto_scale off via Advanced sidebar checkbox -> returns to 760px and sends command.
  document.querySelector("#bd-panel [data-act=toggle-adv]").click();
  document.querySelector("#bd-panel input[data-key=auto_scale]").click();
  const afterToggleOff = {
    scaled: document.documentElement.classList.contains("bd-scaled"),
    qaW: qa.getBoundingClientRect().width,
    cmds: window._scmds.slice(),
    popRight: pop.getBoundingClientRect().right,
    popBottom: pop.getBoundingClientRect().bottom,
  };

  // 4) Side-by-side at 1920x1080 with auto_scale ON: card scales inside left pane, popup clears video pane.
  backdrop.start({on:true, plate:true, lite:false, picture:true, panel:false, side_by_side:true, side_width:38,
    url:"https://example.com/v.webm", kind:"video", src:"", start:0,
    strength:30, plate_opacity:70, volume:50, paused:true, title:"Vid", recent:[]});
  const qaSide = qa.getBoundingClientRect();
  const popSide = pop.getBoundingClientRect();
  const layerSide = document.getElementById("bd-layer").getBoundingClientRect();
  const sideBig = {
    scaled: document.documentElement.classList.contains("bd-scaled"),
    scale: document.documentElement.style.getPropertyValue("--bd-card-scale"),
    qaRight: qaSide.right,
    popRight: popSide.right,
    popBottom: popSide.bottom,
    popW: popSide.width,
    layerLeft: layerSide.left,
    iw: window.innerWidth,
    ih: window.innerHeight,
  };

  // 5) Overview (plate: false) at 1920x1080 never scales.
  backdrop.start({on:true, plate:false, lite:false, picture:true, panel:false, side_by_side:false,
    url:"https://example.com/v.webm", kind:"video", src:"", start:0,
    strength:30, plate_opacity:70, volume:50, paused:true, title:"Vid", recent:[]});
  const overScaled = document.documentElement.classList.contains("bd-scaled");

  return { zoomInRect, bdShort, bdTall, bdPanel, afterToggleOff, sideBig, overScaled };
})()""")
s_short = r_big["bdShort"]
exp_short = max(1.0, min(1.45, s_short["iw"] / 1200, s_short["ih"] / 740, (s_short["iw"] - 40) / 760))
assert s_short["scaled"] is True and abs(float(s_short["scale"]) - exp_short) <= 0.005, (s_short, exp_short)
_m_short = 1.0 if r_big["zoomInRect"] else float(s_short["scale"])
assert abs(s_short["qaW"] * _m_short - 760 * exp_short) <= 3, s_short
assert s_short["qaRight"] * _m_short <= s_short["iw"] + 2, s_short
assert s_short["popPos"] == "fixed" and s_short["popTop"] >= 0 and s_short["popLeft"] >= 0, r_big
assert abs(s_short["popW"] - 480) <= 3, r_big
assert abs((s_short["iw"] - 10) - s_short["popRight"]) <= 3, r_big
assert abs((s_short["ih"] - 30) - s_short["popBottom"]) <= 3, r_big
assert abs(r_big["bdTall"]["popRight"] - s_short["popRight"]) <= 2 and abs(r_big["bdTall"]["popBottom"] - s_short["popBottom"]) <= 2, r_big
exp_panel = max(1.0, min(1.45, (r_big["bdPanel"]["iw"] - 290) / 1200, s_short["ih"] / 740, (r_big["bdPanel"]["iw"] - 330) / 760))
_m_panel = 1.0 if r_big["zoomInRect"] else exp_panel
assert r_big["bdPanel"]["qaRight"] * _m_panel <= r_big["bdPanel"]["iw"] - 285 and r_big["bdPanel"]["popRight"] <= r_big["bdPanel"]["iw"] - 285, r_big
assert r_big["afterToggleOff"]["scaled"] is False and abs(r_big["afterToggleOff"]["qaW"] - 760) <= 1, r_big
assert 'backdrop:set:{"auto_scale":false}' in r_big["afterToggleOff"]["cmds"], r_big
s_side = r_big["sideBig"]
exp_side = max(1.0, min(1.45, (s_side["iw"] * 0.62) / 860, s_side["ih"] / 740))
assert s_side["scaled"] is True and abs(float(s_side["scale"]) - exp_side) <= 0.005, (s_side, exp_side)
_m_side = 1.0 if r_big["zoomInRect"] else float(s_side["scale"])
assert s_side["qaRight"] * _m_side <= s_side["layerLeft"] + 2, r_big
assert abs((s_side["layerLeft"] - 10) - s_side["popRight"]) <= 3 and s_side["popRight"] < s_side["layerLeft"], r_big
assert abs((s_side["ih"] - 30) - s_side["popBottom"]) <= 3 and abs(s_side["popW"] - 480) <= 3, r_big
assert r_big["overScaled"] is False, r_big

# 7. Left vs Right Side-by-side, Playback Speed inside seek drawer, Custom Peek key, and universal page ended.
r_extra2 = _scale_js("""(() => {
  window._scmds = [];
  window.pycmd = (m) => window._scmds.push(m);
  // 7a. Left Side-by-side: #bd-layer at left=0, body margin-left=sideW, #popup-container stays on right study side.
  backdrop.start({on:true, plate:true, lite:false, picture:true, panel:false, side_by_side:true, side_position:"left", side_width:35,
    url:"https://example.com/v.webm", kind:"video", src:"", start:0, strength:30, plate_opacity:70, volume:50, paused:true, title:"Vid", recent:[]});
  const lRect = document.getElementById("bd-layer").getBoundingClientRect();
  const hRect = document.getElementById("bd-split-handle").getBoundingClientRect();
  const popLeft = document.getElementById("popup-container").getBoundingClientRect();
  const leftCheck = {
    hasCls: document.documentElement.classList.contains("bd-side-left"),
    layerLeft: lRect.left,
    layerRight: lRect.right,
    handleLeft: hRect.left,
    popLeft: popLeft.left,
    popRight: popLeft.right,
    iw: window.innerWidth,
  };

  // 7b. Playback speed pills inside seek drawer + Sidebar "Video left"/"Video right" pills.
  backdrop.start({on:true, plate:true, lite:false, picture:true, panel:true, side_by_side:true, side_position:"left", side_width:35,
    url:"https://example.com/v.webm", kind:"video", src:"", start:0, live:false, strength:30, plate_opacity:70, volume:50, paused:true, title:"Vid", recent:[]});
  document.querySelector("#bd-panel [data-act=toggle-adv]").click();
  document.querySelector("#bd-panel [data-side-pos='right']").click();
  const switchedRight = !document.documentElement.classList.contains("bd-side-left");
  document.querySelector("#bd-panel .bd-slot-name").click();
  const speedBtn = document.querySelector("#bd-panel .bd-speed-pill[data-speed='1.5']");
  speedBtn.click();
  const vidRate = document.querySelector("#bd-layer video").playbackRate;

  // 7c. Custom Peek key ("O") triggers bd-peek while "P" is ignored, and hint displays O; "" disables peek.
  backdrop.start({on:true, plate:true, lite:false, picture:true, panel:true, peek_key:"O",
    url:"https://example.com/v.webm", kind:"video", src:"", start:0, strength:30, plate_opacity:70, volume:50, paused:true, title:"Vid", recent:[]});
  const hintO = document.querySelector("#bd-panel .bd-hint").textContent;
  document.dispatchEvent(new KeyboardEvent("keydown", {key: "p", code: "KeyP", bubbles: true}));
  const pIgnored = !document.documentElement.classList.contains("bd-peek");
  document.dispatchEvent(new KeyboardEvent("keydown", {key: "o", code: "KeyO", bubbles: true}));
  const oPeeked = document.documentElement.classList.contains("bd-peek");
  document.dispatchEvent(new KeyboardEvent("keyup", {key: "o", code: "KeyO", bubbles: true}));

  backdrop.start({on:true, plate:true, lite:false, picture:true, panel:true, peek_key:"", auto_note:"720p",
    url:"https://example.com/v.webm", kind:"video", src:"", start:0, strength:30, plate_opacity:70, volume:50, paused:true, title:"Vid", recent:[]});
  const hintOff = document.querySelector("#bd-panel .bd-hint").textContent;
  document.dispatchEvent(new KeyboardEvent("keydown", {key: "o", code: "KeyO", bubbles: true}));
  const offIgnored = !document.documentElement.classList.contains("bd-peek");

  // 7d. Universal page slot receiving bdBridge:"ended" triggers backdrop:ended:<url>, and syncChrome runs cleanly with YouTube slots + custom peek_key.
  window._scmds.length = 0;
  backdrop.start({on:true, plate:true, lite:false, picture:true, panel:false, peek_key:"O",
    url:"https://youtu.be/bbbbbbbbbb1", kind:"youtube", src:"about:blank", start:0, strength:30, plate_opacity:70, volume:50, paused:false, title:"YT", recent:[]});
  backdrop.start({on:true, plate:true, lite:false, picture:true, panel:false,
    url:"https://example.org/watch", kind:"page", src:"about:blank", start:0, strength:30, plate_opacity:70, volume:50, paused:false, title:"Site", recent:[]});
  const pageWin = document.querySelector("#bd-layer iframe").contentWindow;
  window.dispatchEvent(new MessageEvent("message", { source: pageWin, data: { bdBridge: "ended" } }));
  return { leftCheck, switchedRight, vidRate, cmds: window._scmds.slice(), hintO, pIgnored, oPeeked, hintOff, offIgnored };
})()""")
lc = r_extra2["leftCheck"]
assert lc["hasCls"] is True and abs(lc["layerLeft"]) <= 1, lc
assert abs(lc["layerRight"] - lc["iw"] * 0.35) <= 3 and lc["popLeft"] >= lc["layerRight"] - 2, lc
assert abs((lc["iw"] - 10) - lc["popRight"]) <= 3, lc
assert r_extra2["switchedRight"] is True and abs(r_extra2["vidRate"] - 1.5) < 0.01, r_extra2
assert "Hold / 2× O to peek" in r_extra2["hintO"] and r_extra2["pIgnored"] and r_extra2["oPeeked"], r_extra2
assert "peek" not in r_extra2["hintOff"].lower() and r_extra2["offIgnored"], r_extra2
assert "backdrop:ended:https://example.org/watch" in r_extra2["cmds"], r_extra2

# 8. Manual card_scale slider + Reset button (under Advanced when auto_scale is off), plus fill_screen sidebar toggle.
view_scale.resize(900, 700)
_wait(150)
r_manual = _scale_js("""(() => {
  window._scmds = [];
  window.pycmd = (m) => window._scmds.push(m);
  const _zp = document.createElement("div");
  _zp.style.cssText = "position:fixed;width:100px;height:1px;zoom:2;visibility:hidden;pointer-events:none;";
  document.body.appendChild(_zp);
  const zoomInRect = _zp.getBoundingClientRect().width > 150;
  _zp.remove();
  backdrop.start({on:true, plate:true, lite:false, picture:true, panel:true, side_by_side:false, auto_scale:true, fill_screen:true, card_scale:100,
    url:"https://example.com/v.webm", kind:"video", src:"", start:0, strength:30, plate_opacity:70, volume:42, paused:true, title:"Vid", recent:[]});
  document.querySelector("#bd-panel [data-act=toggle-adv]").click();
  const wrap = document.querySelector("#bd-panel .bd-card-size-wrap");
  const rng = document.querySelector("#bd-panel input[data-key=card_scale]");
  const lbl = document.querySelector("#bd-panel [data-val=card_scale]");
  const rst = document.querySelector("#bd-panel [data-act=reset-card-scale]");
  const hiddenWhileAuto = wrap.hidden;

  // Toggle auto_scale OFF -> slider pops up at 100%, Reset disabled, card at normal 100%.
  document.querySelector("#bd-panel input[data-key=auto_scale]").click();
  const afterUncheck = { hidden: wrap.hidden, val: rng.value, lbl: lbl.textContent, rstDisabled: rst.disabled, scaled: document.documentElement.classList.contains("bd-scaled") };

  // Slide up to 145% and down to 80%: updates scale, Reset enabled, volume untouched, #popup-container unscaled.
  rng.value = "145";
  rng.dispatchEvent(new Event("input", {bubbles: true}));
  rng.dispatchEvent(new Event("change", {bubbles: true}));
  const qa = document.getElementById("qa");
  const pop = document.getElementById("popup-container");
  const up145 = {
    scaled: document.documentElement.classList.contains("bd-scaled"),
    scaleVar: document.documentElement.style.getPropertyValue("--bd-card-scale"),
    lbl: lbl.textContent,
    rstDisabled: rst.disabled,
    volText: document.querySelector("#bd-panel [data-val=volume]").textContent,
    popW: Math.round(pop.getBoundingClientRect().width),
    qaOverflow: qa.getBoundingClientRect().right * (zoomInRect ? 1 : 1.45) > window.innerWidth + 2,
  };
  rng.value = "80";
  rng.dispatchEvent(new Event("input", {bubbles: true}));
  rng.dispatchEvent(new Event("change", {bubbles: true}));
  const down80 = {
    scaled: document.documentElement.classList.contains("bd-scaled"),
    scaleVar: document.documentElement.style.getPropertyValue("--bd-card-scale"),
    lbl: lbl.textContent,
    rstDisabled: rst.disabled,
  };
  // Max 180% on 900x700 does not overflow horizontally past available width (900 - 290 sidebar).
  rng.value = "180";
  rng.dispatchEvent(new Event("input", {bubbles: true}));
  const max180Narrow = {
    qaRightScaled: Math.round(qa.getBoundingClientRect().right * (zoomInRect ? 1 : 1.8)),
    availW: window.innerWidth - 290,
  };

  // Click Reset -> snaps back to 100%, disables Reset, removes bd-scaled & --bd-card-scale.
  rst.click();
  document.querySelector("#bd-panel .bd-head [data-act=toggle]").click();
  const qaWidthClosed = Math.round(qa.getBoundingClientRect().width);
  document.querySelector("#bd-panel .bd-tab").click();
  document.querySelector("#bd-panel [data-act=toggle-adv]").click();
  const afterReset = {
    val: rng.value, lbl: lbl.textContent, rstDisabled: rst.disabled,
    scaled: document.documentElement.classList.contains("bd-scaled"),
    scaleVar: document.documentElement.style.getPropertyValue("--bd-card-scale"),
    qaWidth: qaWidthClosed,
  };

  // Toggle fill_screen OFF in Advanced -> bd-fill removed, objectFit contain, sends command.
  document.querySelector("#bd-panel input[data-key=fill_screen]").click();
  const afterFillOff = {
    hasFill: document.documentElement.classList.contains("bd-fill"),
    objectFit: getComputedStyle(document.querySelector("#bd-layer video")).objectFit,
  };

  // Manual scale works in Side-by-side, clears during Peek/Break/Hide, restores after, and never scales Overview.
  backdrop.start({on:true, plate:true, lite:false, picture:true, panel:false, side_by_side:true, auto_scale:false, card_scale:130,
    url:"https://example.com/v.webm", kind:"video", src:"", start:0, strength:30, plate_opacity:70, volume:50, paused:true, title:"Vid", recent:[]});
  const sideScale = document.documentElement.style.getPropertyValue("--bd-card-scale");
  backdrop.peek(true);
  const peekScaled = document.documentElement.classList.contains("bd-scaled");
  backdrop.peek(false);
  const afterPeekScale = document.documentElement.style.getPropertyValue("--bd-card-scale");
  backdrop.start({on:true, plate:false, lite:false, picture:true, panel:false, side_by_side:false, auto_scale:false, card_scale:130,
    url:"https://example.com/v.webm", kind:"video", src:"", start:0, strength:30, plate_opacity:70, volume:50, paused:true, title:"Vid", recent:[]});
  const overManualScaled = document.documentElement.classList.contains("bd-scaled");

  return { hiddenWhileAuto, afterUncheck, up145, down80, max180Narrow, afterReset, afterFillOff, sideScale, peekScaled, afterPeekScale, overManualScaled, cmds: window._scmds.slice() };
})()""")
assert r_manual["hiddenWhileAuto"] is True, r_manual
assert r_manual["afterUncheck"] == {"hidden": False, "val": "100", "lbl": "100%", "rstDisabled": True, "scaled": False}, r_manual
assert r_manual["up145"]["scaled"] is True and r_manual["up145"]["scaleVar"] == "1.450" and r_manual["up145"]["lbl"] == "145%" and not r_manual["up145"]["rstDisabled"], r_manual
assert r_manual["up145"]["volText"] == "42%" and abs(r_manual["up145"]["popW"] - 480) <= 3 and not r_manual["up145"]["qaOverflow"], r_manual
assert r_manual["down80"] == {"scaled": True, "scaleVar": "0.800", "lbl": "80%", "rstDisabled": False}, r_manual
assert r_manual["max180Narrow"]["qaRightScaled"] <= r_manual["max180Narrow"]["availW"] + 2, r_manual
assert r_manual["afterReset"] == {"val": "100", "lbl": "100%", "rstDisabled": True, "scaled": False, "scaleVar": "", "qaWidth": 760}, r_manual
assert r_manual["afterFillOff"] == {"hasFill": False, "objectFit": "contain"}, r_manual
assert r_manual["sideScale"] == "1.300" and r_manual["peekScaled"] is False and r_manual["afterPeekScale"] == "1.300" and r_manual["overManualScaled"] is False, r_manual
assert 'backdrop:set:{"card_scale":145}' in r_manual["cmds"] and 'backdrop:set:{"card_scale":80}' in r_manual["cmds"], r_manual
assert 'backdrop:set:{"card_scale":100}' in r_manual["cmds"] and 'backdrop:set:{"fill_screen":false}' in r_manual["cmds"], r_manual

view_scale.close()

# Spotify slot & sidebar button checks: centered proportional square cover, album colors, clean layer, hide toggle, in-place spotifyState.
view_sp = QWebEngineView()
view_sp.resize(1280, 800)
view_sp.show()
sp_page = view_sp.page()
sp_html = f"""<!doctype html>
<html class="night-mode">
<head><style>{CSS} * {{ transition: none !important; }}</style><script>{JS}</script></head>
<body class="card nightMode"><div id="qa">Card</div></body>
</html>"""

def run_sp(js_code: str):
    loop = QEventLoop()
    sp_page.loadFinished.connect(lambda _ok: loop.quit())
    sp_page.setHtml(sp_html)
    loop.exec()
    sp_page.loadFinished.disconnect()
    out = []
    sp_page.runJavaScript(js_code, lambda v: (out.append(v), loop.quit()))
    loop.exec()
    return out[0]

r_sp = run_sp("""(() => {
  window._spCmds = [];
  window.pycmd = (m) => window._spCmds.push(m);
  const spCmds = () => window._spCmds.filter((m) => m.startsWith("backdrop:spotify_cmd:"));
  backdrop.start({
    on:true, plate:true, lite:false, picture:true, panel:true, fill_screen:true,
    auto_scale:false, strength:100, plate_opacity:70, volume:50, paused:false,
    spotify_connected:false, show_spotify_button:true,
    url:"spotify:app",
    streams:[{
      url:"spotify:app", kind:"spotify", src:"", app:true, start:12, duration:200,
      playing:true, running:true, title:"Track One — Artist A",
      cover:"data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' width='64' height='64'><rect width='64' height='64' fill='red'/></svg>",
      bg:"rgb(180, 40, 60)", bg_tint:"rgb(90, 20, 30)", album:{index:0, count:2, app:true}
    }],
    recent:[]
  });
  const spBtn = document.querySelector("#bd-panel .bd-slots-card .bd-spotify-btn");
  const brBtn = document.querySelector("#bd-panel .bd-slots-card [data-act=browse]");
  const art = document.querySelector("#bd-layer .bd-spotify-art");
  const stage = document.querySelector("#bd-layer .bd-spotify-stage");
  const r = art.getBoundingClientRect();
  const initial = {
    btnVisible: !!spBtn && !spBtn.hidden,
    btnRightOfBrowse: !!spBtn && !!brBtn && spBtn.getBoundingClientRect().left >= brBtn.getBoundingClientRect().right - 1,
    btnSameHeightHead: !!spBtn && !!brBtn && Math.abs(spBtn.getBoundingClientRect().height - brBtn.getBoundingClientRect().height) <= 1,
    btnConnected: spBtn.classList.contains("bd-connected"),
    artW: Math.round(r.width), artH: Math.round(r.height),
    layerText: document.querySelector("#bd-layer").textContent.trim(),
    bgVar: stage.style.getPropertyValue("--bd-sp-bg"),
    cmdsAfterStart: spCmds().length,
  };
  const nextCover = "data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' width='64' height='64'><rect width='64' height='64' fill='blue'/></svg>";
  backdrop.spotifyState({
    url:"spotify:app", cover:nextCover, bg:"rgb(20, 90, 180)", bg_tint:"rgb(10, 45, 90)",
    title:"Track Two — Artist B", duration:240, time:30, playing:true, running:true
  });
  const afterState = {
    sameStage: document.querySelector("#bd-layer .bd-spotify-stage") === stage,
    sameArt: document.querySelector("#bd-layer .bd-spotify-art") === art,
    artSrc: art.getAttribute("src"),
    bgVar: stage.style.getPropertyValue("--bd-sp-bg"),
    rowTitle: document.querySelector("#bd-panel .bd-slot-title-txt")?.textContent || "",
    cmdsAfterPoll: spCmds().length,
  };
  backdrop.start({
    on:true, plate:true, lite:false, picture:true, panel:true, fill_screen:true,
    auto_scale:false, strength:100, plate_opacity:70, volume:50, paused:false,
    spotify_connected:true, show_spotify_button:false,
    url:"spotify:app",
    streams:[{
      url:"spotify:app", kind:"spotify", src:"", app:true, start:0, duration:0,
      playing:false, running:true, title:"Spotify", cover:"", bg:"", bg_tint:""
    }],
    recent:[]
  });
  const hiddenBtns = Array.from(document.querySelectorAll("#bd-panel .bd-spotify-btn")).every((b) => b.hidden && b.classList.contains("bd-connected"));

  // Mini scrubber bar: passive Spotify duration 0 -> 200 & playing=false activates scrubber + sidebar seekable row without echoing commands
  backdrop.start({
    on:true, plate:true, lite:false, picture:true, panel:false, fill_screen:true, show_mini_bar:true,
    auto_scale:false, strength:100, plate_opacity:70, volume:50, paused:false,
    spotify_connected:true, show_spotify_button:true,
    url:"spotify:app",
    streams:[{
      url:"spotify:app", kind:"spotify", src:"", app:true, start:0, duration:0,
      playing:true, running:true, title:"Spotify", cover:"", bg:"", bg_tint:"", album:{index:0, count:2, app:true}
    }],
    recent:[]
  });
  const mini = document.getElementById("bd-mini");
  const spMiniBefore = {
    visible: !!mini && !mini.hidden,
    hasSpClass: mini.classList.contains("bd-mini-sp"),
    rangeHidden: !!mini.querySelector(".bd-mini-range").closest("[hidden]"),
    liveText: mini.querySelector(".bd-mini-live-txt").textContent,
  };
  backdrop.spotifyState({
    url:"spotify:app", cover:nextCover, bg:"rgb(20, 90, 180)", bg_tint:"rgb(10, 45, 90)",
    title:"Track Three — Artist C", duration:200, time:45, playing:false, running:true
  });
  const spMiniAfter = {
    rangeHidden: !!mini.querySelector(".bd-mini-range").closest("[hidden]"),
    rangeMax: mini.querySelector(".bd-mini-range").max,
    rangeVal: mini.querySelector(".bd-mini-range").value,
    sidebarSeekable: !!document.querySelector("#bd-panel .bd-slot-name.bd-seekable"),
    pauseTip: document.querySelector("#bd-panel [data-act=pause]")?.title || "",
    cmdsAfterState: spCmds().length,
  };

  // Mini scrubber bar on general video: title + queue button, pause button, -10/+10/scrub/prev/next, interactive queue popover with drag reorder & sidebar shuffle sync
  window._spCmds = [];
  backdrop.start({
    on:true, plate:true, lite:false, picture:true, panel:false, fill_screen:true, show_mini_bar:true,
    auto_scale:false, strength:100, plate_opacity:70, volume:50, paused:false,
    url:"https://example.com/v.webm",
    streams:[{ url:"https://example.com/v.webm", kind:"video", src:"", start:50, duration:240, title:"Demo Video" }],
    up_next:{ title:"Next Vid", queued:2, shuffle:false, repeat:false },
    queue_view:{
      source:"queue",
      is_spotify_app:false,
      items:[
        { source:"queue", index:0, url:"https://example.com/q1.webm", title:"Queue One" },
        { source:"queue", index:1, url:"https://example.com/q2.webm", title:"Queue Two" }
      ]
    },
    recent:[]
  });
  const vid = document.querySelector("#bd-layer video");
  Object.defineProperty(vid, "duration", { value: 240, configurable: true });
  vid.dispatchEvent(new Event("durationchange"));
  const mRange = mini.querySelector(".bd-mini-range");
  const vidBefore = {
    visible: !mini.hidden,
    hasSpClass: mini.classList.contains("bd-mini-sp"),
    rangeHidden: !!mRange.closest("[hidden]"),
    rangeMax: mRange.max,
    titleText: mini.querySelector(".bd-mini-title")?.textContent || "",
    btnActs: Array.from(mini.querySelectorAll("button")).map((b) => b.dataset.act),
  };
  mini.querySelector("[data-act=mini-fwd10]").click();
  mini.querySelector("[data-act=mini-back10]").click();
  mRange.value = "120";
  mRange.dispatchEvent(new Event("input", {bubbles: true}));
  mRange.dispatchEvent(new Event("change", {bubbles: true}));
  mini.querySelector("[data-act=mini-prev]").click();
  mini.querySelector("[data-act=mini-next]").click();
  mini.querySelector("[data-act=mini-pause]").click();

  // Open queue popover, inspect triple-line handle, drag row 0 over row 1, and click shuffle
  mini.querySelector("[data-act=mini-queue]").click();
  const qPop = document.getElementById("bd-mini-queue");
  const qRows = Array.from(qPop.querySelectorAll(".bd-q-item"));
  const qOpened = {
    visible: !!qPop && !qPop.hidden,
    count: qRows.length,
    hasTripleLineSvg: !!qRows[0] && qRows[0].querySelectorAll(".bd-q-drag svg path").length === 1,
    firstTitle: qRows[0]?.querySelector(".bd-q-title")?.textContent || "",
    sidebarShuffleBtn: !!document.querySelector("#bd-panel .bd-upnext .bd-shuffle"),
    sidebarShuffleActiveBefore: !!document.querySelector("#bd-panel .bd-upnext .bd-shuffle.bd-active"),
  };
  const drag0 = qRows[0].querySelector(".bd-q-drag");
  const box1 = qRows[1].getBoundingClientRect();
  drag0.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, button: 0, pointerId: 1, clientX: box1.left + 8, clientY: qRows[0].getBoundingClientRect().top + 8 }));
  drag0.dispatchEvent(new PointerEvent("pointermove", { bubbles: true, pointerId: 1, clientX: box1.left + 8, clientY: box1.top + box1.height / 2 }));
  drag0.dispatchEvent(new PointerEvent("pointerup", { bubbles: true, pointerId: 1, clientX: box1.left + 8, clientY: box1.top + box1.height / 2 }));
  const qOrderAfterDrag = Array.from(qPop.querySelectorAll(".bd-q-item .bd-q-title")).map((b) => b.textContent);
  document.querySelector("#bd-panel .bd-upnext .bd-shuffle").click();
  const sidebarShuffleActiveAfterClick = !!document.querySelector("#bd-panel .bd-upnext .bd-shuffle.bd-active");
  const vidCmds = window._spCmds.slice();
  mini.querySelector("[data-act=mini-queue]").click();

  // Spotify desktop app shuffle sync via passive spotifyState({shuffling: true})
  backdrop.start({
    on:true, plate:true, lite:false, picture:true, panel:false, fill_screen:true, show_mini_bar:true,
    auto_scale:false, strength:100, plate_opacity:70, volume:50, paused:false,
    spotify_connected:true, show_spotify_button:true,
    url:"spotify:app",
    streams:[{ url:"spotify:app", kind:"spotify", src:"", app:true, playing:true, running:true, title:"Spotify", cover:"", bg:"", bg_tint:"" }],
    up_next:{ title:"Next on Spotify", queued:0, shuffle:false, repeat:false, spotify_app:true },
    queue_view:{ items:[], is_spotify_app:true, spotify_api_connected:false, spotify_api_error:"" },
    recent:[]
  });
  backdrop.spotifyState({ url:"spotify:app", shuffling:true });
  const spAppShuffleSynced = !!document.querySelector("#bd-panel .bd-upnext .bd-shuffle.bd-active");

  // Spotify App queue popover when not API-connected keeps Open Spotify primary and Sync queue (optional) secondary
  window._spCmds = [];
  mini.querySelector("[data-act=mini-queue]").click();
  const spActBtns = Array.from(qPop.querySelectorAll(".bd-q-actions button")).map((b) => b.dataset.act);
  const spOpenBtn = qPop.querySelector('[data-act="spotify"]');
  const spAuthBtn = qPop.querySelector("[data-act=spotify-queue-auth]");
  const spAuthPromptVisible = spActBtns[0] === "spotify" && !!spOpenBtn && /Open Spotify/i.test(spOpenBtn.textContent)
    && !!spAuthBtn && /Sync queue \\(optional\\)/i.test(spAuthBtn.textContent);
  if (spAuthBtn) spAuthBtn.click();
  const spAuthSent = window._spCmds.includes("backdrop:spotify_queue_auth");

  // Passive spotifyState delivers live Spotify Web API queue -> updates count badge, Up next title, numbered rows, and click-to-jump
  window._spCmds = [];
  backdrop.spotifyState({
    url:"spotify:app",
    title:"Current Song — Artist",
    up_next_title:"Live Song 1 — Art",
    queue_view:{
      is_spotify_app:true,
      spotify_api_connected:true,
      spotify_api_error:"",
      items:[
        { source:"spotify_api", index:0, title:"Live Song 1 — Art", uri:"spotify:track:1111111111111111111111" },
        { source:"spotify_api", index:1, title:"Live Song 2 — Art", uri:"spotify:track:2222222222222222222222" }
      ]
    }
  });
  const spQueueSynced = {
    rows: qPop.querySelectorAll('.bd-q-item[data-q-source="spotify_api"]').length,
    nums: Array.from(qPop.querySelectorAll(".bd-q-num")).map((x) => x.textContent),
    hasDragOrDel: qPop.querySelectorAll(".bd-q-drag, .bd-q-del").length,
    upNextTxt: document.querySelector("#bd-panel .bd-upnext-lbl")?.textContent || "",
  };
  const spRow2 = qPop.querySelectorAll('.bd-q-item[data-q-source="spotify_api"] .bd-q-title')[1];
  if (spRow2) spRow2.click();
  const spJumpSent = window._spCmds.slice();
  mini.querySelector("[data-act=mini-queue]").click();
  const spBadgeClosed = mini.querySelector("[data-act=mini-queue]")?.textContent || "";

  backdrop.peek(true);
  const miniOpacityPeek = getComputedStyle(mini).opacity;
  backdrop.peek(false);

  backdrop.start({
    on:true, plate:true, lite:false, picture:false, panel:false, show_mini_bar:true,
    strength:100, plate_opacity:70, volume:50, paused:false,
    url:"https://example.com/v.webm",
    streams:[{ url:"https://example.com/v.webm", kind:"video", src:"", start:50, duration:240 }],
    recent:[]
  });
  const miniAudioOnlyVisible = !mini.hidden && parseFloat(getComputedStyle(mini).opacity) > 0.1;

  backdrop.start({
    on:true, plate:true, lite:false, picture:true, panel:false, side_by_side:true, side_position:"left", show_mini_bar:true,
    strength:100, plate_opacity:70, volume:50, paused:false,
    url:"https://example.com/v.webm",
    streams:[{ url:"https://example.com/v.webm", kind:"video", src:"", start:50, duration:240 }],
    recent:[]
  });
  const miniLeftSide = mini.getBoundingClientRect().left;

  backdrop.start({
    on:true, plate:true, lite:false, picture:true, panel:false, side_by_side:false, show_mini_bar:true, mini_position:"left",
    strength:100, plate_opacity:70, volume:50, paused:false,
    url:"https://example.com/v.webm",
    streams:[{ url:"https://example.com/v.webm", kind:"video", src:"", start:50, duration:240 }],
    recent:[]
  });
  mini.querySelector("[data-act=mini-queue]").click();
  const miniPosLeft = {
    barLeft: mini.getBoundingClientRect().left,
    popLeft: qPop.getBoundingClientRect().left,
    hasClass: mini.classList.contains("bd-mini-left"),
  };
  backdrop.start({
    on:true, plate:true, lite:false, picture:true, panel:false, side_by_side:false, show_mini_bar:true, mini_position:"right",
    strength:100, plate_opacity:70, volume:50, paused:false,
    url:"https://example.com/v.webm",
    streams:[{ url:"https://example.com/v.webm", kind:"video", src:"", start:50, duration:240 }],
    recent:[]
  });
  const miniPosRight = {
    barRight: mini.getBoundingClientRect().right,
    hasClass: mini.classList.contains("bd-mini-left"),
  };

  document.body.classList.add("night_mode");
  backdrop.start({
    on:true, plate:true, lite:false, picture:true, panel:false, side_by_side:false, show_mini_bar:true, mini_position:"right",
    strength:100, plate_opacity:70, volume:50, paused:false,
    url:"https://example.com/v.webm",
    streams:[{ url:"https://example.com/v.webm", kind:"video", src:"", start:50, duration:240 }],
    recent:[]
  });
  const pauseSvgCs = getComputedStyle(mini.querySelector(".bd-mini-pause svg"));
  const miniDarkPauseSvg = { fill: pauseSvgCs.fill, stroke: pauseSvgCs.stroke };
  document.body.classList.remove("night_mode");

  backdrop.start({
    on:true, plate:true, lite:false, picture:true, panel:false, show_mini_bar:false,
    strength:100, plate_opacity:70, volume:50, paused:false,
    url:"https://example.com/v.webm",
    streams:[{ url:"https://example.com/v.webm", kind:"video", src:"", start:50, duration:240 }],
    recent:[]
  });
  const miniDisabledHidden = mini.hidden;

  backdrop.start({
    on:false, plate:true, lite:false, picture:true, panel:true, show_mini_bar:true, show_spotify_button:true,
    strength:100, plate_opacity:70, volume:50, paused:false, url:"", streams:[], recent:[]
  });
  const emptySp = document.querySelector("#bd-panel .bd-empty-actions .bd-spotify-btn");
  const emptyBr = document.querySelector("#bd-panel .bd-empty-actions .bd-primary-btn");
  const btnSameHeightEmpty = !!emptySp && !!emptyBr && Math.abs(emptySp.getBoundingClientRect().height - emptyBr.getBoundingClientRect().height) <= 1;

  return {
    initial, afterState, hiddenBtns, spMiniBefore, spMiniAfter,
    vidBefore, qOpened, qOrderAfterDrag, sidebarShuffleActiveAfterClick, spAppShuffleSynced,
    spAuthPromptVisible, spAuthSent, spQueueSynced, spJumpSent, spBadgeClosed,
    vidCmds, miniOpacityPeek, miniAudioOnlyVisible, miniLeftSide, miniPosLeft, miniPosRight, miniDarkPauseSvg, miniDisabledHidden, btnSameHeightEmpty,
  };
})()""")
assert r_sp["initial"]["btnVisible"] is True and r_sp["initial"]["btnRightOfBrowse"] is True and r_sp["initial"]["btnSameHeightHead"] is True and r_sp["initial"]["btnConnected"] is False, r_sp
assert r_sp["btnSameHeightEmpty"] is True, r_sp
assert abs(r_sp["initial"]["artW"] - r_sp["initial"]["artH"]) <= 2, r_sp
assert 300 < r_sp["initial"]["artW"] < 800, r_sp  # proportional centered square, NOT stretched edge-to-edge (1280)
assert r_sp["initial"]["layerText"] == "" and r_sp["initial"]["bgVar"] == "rgb(180, 40, 60)", r_sp
assert r_sp["initial"]["cmdsAfterStart"] == 0, r_sp  # passive start() never sends volume/playback cmds
assert r_sp["afterState"]["sameStage"] is True and r_sp["afterState"]["sameArt"] is True, r_sp
assert r_sp["afterState"]["bgVar"] == "rgb(20, 90, 180)" and r_sp["afterState"]["rowTitle"] == "Track Two — Artist B", r_sp
assert r_sp["afterState"]["cmdsAfterPoll"] == 0, r_sp
assert r_sp["hiddenBtns"] is True, r_sp
assert r_sp["spMiniBefore"] == {"visible": True, "hasSpClass": True, "rangeHidden": True, "liveText": "Spotify"}, r_sp
assert r_sp["spMiniAfter"]["rangeHidden"] is False and r_sp["spMiniAfter"]["rangeMax"] == "200" and r_sp["spMiniAfter"]["rangeVal"] == "45", r_sp
assert r_sp["spMiniAfter"]["sidebarSeekable"] is True and r_sp["spMiniAfter"]["pauseTip"] == "Play" and r_sp["spMiniAfter"]["cmdsAfterState"] == 0, r_sp
assert r_sp["vidBefore"] == {
    "visible": True, "hasSpClass": False, "rangeHidden": False, "rangeMax": "240",
    "titleText": "Demo Video",
    "btnActs": ["mini-untuck", "mini-queue", "mini-tuck", "mini-shuffle", "mini-prev", "mini-back10", "mini-pause", "mini-fwd10", "mini-next", "mini-repeat"],
}, r_sp
assert r_sp["qOpened"] == {
    "visible": True, "count": 2, "hasTripleLineSvg": True,
    "firstTitle": "Queue One", "sidebarShuffleBtn": True, "sidebarShuffleActiveBefore": False,
}, r_sp
assert r_sp["qOrderAfterDrag"] == ["Queue Two", "Queue One"], r_sp
assert r_sp["sidebarShuffleActiveAfterClick"] is True and r_sp["spAppShuffleSynced"] is True, r_sp
assert r_sp["spAuthPromptVisible"] is True and r_sp["spAuthSent"] is True, r_sp
assert r_sp["spQueueSynced"] == {
    "rows": 2, "nums": ["1", "2"], "hasDragOrDel": 0, "upNextTxt": "Up next: Live Song 1 — Art",
}, r_sp
assert any('"queue_jump":{"source":"spotify_api","index":1,"uri":"spotify:track:2222222222222222222222"}' in c for c in r_sp["spJumpSent"]), r_sp
assert r_sp["spBadgeClosed"] == "▲ 2", r_sp
assert any('"time":120' in c for c in r_sp["vidCmds"]), r_sp
assert any('"queue_move":{"source":"queue","from":0,"to":1}' in c for c in r_sp["vidCmds"]), r_sp
assert any('"shuffle":true' in c for c in r_sp["vidCmds"]), r_sp
# Previous more than 3 s in restarts the video (seek to 0) instead of going back.
assert "backdrop:time:0" in r_sp["vidCmds"] and "backdrop:prev:https://example.com/v.webm" not in r_sp["vidCmds"] and "backdrop:skip:https://example.com/v.webm" in r_sp["vidCmds"], r_sp
assert r_sp["miniOpacityPeek"] == "0" and r_sp["miniAudioOnlyVisible"] is True, r_sp
assert r_sp["miniLeftSide"] < 100 and r_sp["miniDisabledHidden"] is True, r_sp
assert r_sp["miniPosLeft"]["hasClass"] is True and r_sp["miniPosLeft"]["barLeft"] < 100 and r_sp["miniPosLeft"]["popLeft"] < 100, r_sp
assert r_sp["miniPosRight"]["hasClass"] is False and r_sp["miniPosRight"]["barRight"] > 900, r_sp
assert r_sp["miniDarkPauseSvg"] == {"fill": "none", "stroke": "rgb(249, 250, 251)"}, r_sp
view_sp.close()

# Behind Anki + Independent Side Browser + 2-button edge dock + simultaneous layouts.
r_gl = run_html(reviewer_html, """(() => {
  window._g = []; window.pycmd = (m) => window._g.push(m);
  const pl = (mode, extra) => Object.assign({mode, available:true, browser:"Google Chrome", title:"", url:"", paused:false, offer:null}, extra || {});
  const pn = (open, extra) => Object.assign({open:!!open, alive:!!open, url:"", title:"", home:"https://www.google.com/", top_inset:0, shortcut:"Ctrl+Shift+S"}, extra || {});
  const base = {plate:true, lite:false, picture:true, panel:false, auto_scale:false, card_scale:100, url:"", urls:[], streams:[],
    strength:50, plate_opacity:70, true_transparency:false, volume:50, quality:"auto", paused:false, title:"", recent:[], favorites:[],
    side_width:40, side_position:"right", player:pl(null), pane:pn(false)};
  const sent = () => window._g.filter((m) => m.startsWith("backdrop:player:")).map((m) => JSON.parse(m.slice(16)));
  backdrop.start({...base, panel:true, player:pl("behind", {title:"Episode 1"}), glass_bg:40});
  const root = document.documentElement, tint = document.getElementById("bd-glass");
  const panel = document.getElementById("bd-panel");
  const out = {
    classes: ["bd-on", "bd-behind", "bd-plate", "bd-browser-open", "bd-side"].filter((c) => root.classList.contains(c)),
    dockTabs: panel.querySelectorAll(".bd-dock .bd-tab").length,
    tint: tint ? getComputedStyle(tint).backgroundColor : null,
    layer: !!document.getElementById("bd-layer"),
    bodyBg: getComputedStyle(document.body).backgroundColor,
    qaBorder: getComputedStyle(document.getElementById("qa")).borderTopStyle,
    behindSliders: Array.from(panel.querySelectorAll(".bd-behind-only input[type=range]")).map((r) => r.dataset.key + "=" + r.value),
    behindOnlyHidden: panel.querySelector(".bd-behind-only").hidden,
    glassLeft: !!panel.querySelector("input[data-key=glass]"),
    clearLabel: panel.querySelector("input[data-key=true_transparency]").nextElementSibling.textContent,
    resizeLabel: panel.querySelector("input[data-key=resize_cards]").nextElementSibling.textContent,
    soloInEmptyBox: !!panel.querySelector(".bd-empty-play input[data-key=resize_cards]"),
    soloInAdvanced: !!panel.querySelector(".bd-adv-body input[data-key=resize_cards]"),
    headLabel: panel.querySelector(".bd-now").textContent,
    rowTitle: (panel.querySelector(".bd-player-row .bd-player-title") || {}).textContent,
    slotsHidden: panel.querySelector(".bd-slots").hidden,
    emptyHidden: panel.querySelector(".bd-empty-play").hidden,
    videoOnlyShown: [".bd-dock-video-check", ".bd-backdrop-only", ".bd-quality"].filter((q) => getComputedStyle(panel.querySelector(q)).display !== "none"),
    rect: sent().filter((m) => m.act === "rect").pop(),
    size: [innerWidth, innerHeight],
  };
  const bgRange = panel.querySelector(".bd-behind-only input[data-key=glass_bg]");
  bgRange.value = "80"; bgRange.dispatchEvent(new Event("input")); bgRange.dispatchEvent(new Event("change"));
  out.tintAfterSlide = getComputedStyle(tint).backgroundColor;
  out.cmdsAfterSlide = window._g.slice();
  document.getElementById("bd-glass").style.transition = "none";
  window._g.length = 0;
  backdrop.peekKey(true);
  out.peekTint = getComputedStyle(document.getElementById("bd-glass")).opacity;
  out.peekClass = root.classList.contains("bd-peek");
  backdrop.peekKey(false);
  out.peekSent = sent().filter((m) => m.act === "peek").map((m) => m.on);
  window._g.length = 0;
  panel.querySelector(".bd-player-row [data-pl=pause]").click();
  panel.querySelector(".bd-player-row [data-pl=close]").click();
  out.rowSent = sent().map((m) => m.act);
  backdrop.start({...base, on:true, player:pl("behind"), url:"https://example.com/v.webm", kind:"video", src:"", start:0});
  out.layerWithBoth = !!document.getElementById("bd-layer");
  backdrop.start({...base, player:pl("behind"), glass_bg:0, true_transparency:true, plate_opacity:10});
  out.clearEdge = root.style.getPropertyValue("--bd-plate-border");

  // Independent Side Browser ALONE (Backdrop OFF): bd-browser-open WITHOUT bd-on, card narrowed, normal theme kept.
  window._g.length = 0;
  backdrop.start({...base, pane:pn(true, {url:"https://www.google.com/", title:"Google"})});
  const pane = document.getElementById("bd-pane");
  const hole = pane && pane.querySelector(".bd-phole");
  const hb = hole && hole.getBoundingClientRect();
  out.side = {
    classes: ["bd-on", "bd-behind", "bd-browser-open", "bd-side"].filter((c) => root.classList.contains(c)),
    addr: pane && pane.querySelector(".bd-paddr").value,
    hole: hb && [Math.round(hb.left), Math.round(hb.top), Math.round(hb.right)],
    paneRect: sent().filter((m) => m.act === "pane_rect").pop(),
    bodyW: Math.round(document.body.getBoundingClientRect().width),
    dockRight: Math.round(innerWidth - panel.getBoundingClientRect().right),
    browserTabActive: panel.querySelector(".bd-tab-browser").classList.contains("bd-active"),
    handle: getComputedStyle(document.getElementById("bd-split-handle")).display,
    layer: !!document.getElementById("bd-layer"),
  };
  window._g.length = 0;
  const addr = pane.querySelector(".bd-paddr");
  addr.value = "loop of henle";
  addr.dispatchEvent(new KeyboardEvent("keydown", {key:"Enter", bubbles:true}));
  pane.querySelector("[data-pact=pane_back]").click();
  pane.querySelector("[data-pact=pane_home]").click();
  pane.querySelector("[data-pact=pane_external]").click();
  pane.querySelector("[data-pact=pane_close]").click();
  panel.querySelector(".bd-tab-browser").click();
  out.paneSent = sent().map((m) => m.act === "pane_go" ? "pane_go:" + m.text : m.act);
  backdrop.paneInfo({url:"https://www.google.com/search?q=loop+of+henle", title:"loop of henle - Google"});
  out.addrAfter = addr.value;

  // Backdrop video + Independent Side Browser SIMULTANEOUSLY:
  // #bd-layer shrinks to card half (W * 0.6), #bd-pane sits on right, mini bar shifts clear of Side Browser,
  // and docked video (side_by_side:true) temporarily yields to Side Browser!
  window._g.length = 0;
  backdrop.start({...base, on:true, side_by_side:true, show_mini_bar:true, mini_position:"right",
    url:"https://example.com/v.webm", urls:["https://example.com/v.webm"],
    streams:[{url:"https://example.com/v.webm", kind:"video", src:"", start:0, live:false, title:"Show"}],
    pane:pn(true, {url:"https://www.google.com/", title:"Google"})});
  const lrBoth = document.getElementById("bd-layer").getBoundingClientRect();
  const miniBoth = document.getElementById("bd-mini").getBoundingClientRect();
  out.bothVideoAndBrowser = {
    on: root.classList.contains("bd-on"),
    browserOpen: root.classList.contains("bd-browser-open"),
    videoDockedYielded: !root.classList.contains("bd-side"),
    layerLeft: Math.round(lrBoth.left),
    layerW: Math.round(lrBoth.width),
    miniRightGap: Math.round(innerWidth - miniBoth.right),
    bdOnlyVisible: !panel.querySelector(".bd-backdrop-only").hidden,
  };
  // Break Zone while both are open: Side Browser hides cleanly and backdrop video expands to full width!
  backdrop.updateBreak({active:true, elapsed:0, minutes:0});
  out.breakWithBrowser = {
    paneDisp: getComputedStyle(document.getElementById("bd-pane")).display,
    layerW: Math.round(document.getElementById("bd-layer").getBoundingClientRect().width),
  };
  backdrop.updateBreak({active:false});

  // Behind Anki + Independent Side Browser SIMULTANEOUSLY:
  // reportRect sends BOTH pane_rect (right 40%) AND behind rect (left card 60%)!
  window._g.length = 0;
  backdrop.start({...base, player:pl("behind", {title:"Episode 2"}), pane:pn(true, {url:"https://www.google.com/"})});
  out.bothBehindAndBrowser = {
    behindRect: sent().filter((m) => m.act === "rect").pop(),
    paneRect: sent().filter((m) => m.act === "pane_rect").pop(),
    glassRight: Math.round(innerWidth - document.getElementById("bd-glass").getBoundingClientRect().right),
  };

  // Side Browser + open Backdrop panel on wide screen: panel at right edge, Side Browser shifts over by 290px.
  backdrop.start({...base, panel:true, pane:pn(true, {url:"https://www.google.com/"})});
  const hb2 = document.querySelector("#bd-pane .bd-phole").getBoundingClientRect();
  out.sidePanelRight = Math.round(innerWidth - hb2.right);

  // A link that won't play inside Anki: offered for the browser behind Anki.
  window._g.length = 0;
  backdrop.start({...base, panel:true, on:true, url:"https://www.netflix.com/watch/1", player:pl(null, {offer:"https://www.netflix.com/watch/1"})});
  out.offerPane = !!document.getElementById("bd-pane");
  const ob = panel.querySelector(".bd-player-row [data-pl=behind]");
  out.offerBtn = ob && ob.textContent;
  if (ob) ob.click();
  out.offerSent = sent();
  // Card window when nothing plays: the plate on a plain desk, solid, sized by Card size.
  backdrop.start({...base, on:false, resize_cards:true, card_scale:150});
  const qa = document.getElementById("qa"), desk = document.getElementById("bd-glass");
  out.alone = {desk: desk ? getComputedStyle(desk).backgroundColor : null, on: root.classList.contains("bd-on"),
    solo: root.classList.contains("bd-solo"), behind: root.classList.contains("bd-behind"),
    resize: root.classList.contains("bd-resize"), scaled: root.classList.contains("bd-scaled"),
    zoom: getComputedStyle(qa).zoom, plateAlpha: root.style.getPropertyValue("--bd-plate-alpha"),
    border: getComputedStyle(qa).borderTopStyle, width: parseFloat(getComputedStyle(qa).width)};
  // A video playing with its picture hidden: no card window, the card is only resized (as before).
  backdrop.start({...base, on:true, picture:false, resize_cards:true, card_scale:150,
    url:"https://example.com/v.webm", kind:"video", src:"", start:0});
  out.nopic = {solo: root.classList.contains("bd-solo"), desk: !!document.getElementById("bd-glass"),
    resize: root.classList.contains("bd-resize"), zoom: getComputedStyle(document.getElementById("qa")).zoom};
  window._g.length = 0;
  backdrop.start({...base, on:false, resize_cards:false, card_scale:150});
  out.videoOnlyAfter = [".bd-dock-video-check", ".bd-backdrop-only", ".bd-quality"].filter((q) => getComputedStyle(panel.querySelector(q)).display !== "none").length;
  out.off = {scaled: root.classList.contains("bd-scaled"), zoom: getComputedStyle(document.getElementById("qa")).zoom,
    solo: root.classList.contains("bd-solo"), desk: !!document.getElementById("bd-glass"), on: root.classList.contains("bd-on"),
    pane: !!document.getElementById("bd-pane"), row: !!panel.querySelector(".bd-player-row"), sent: sent().length};
  return out;
})()""")
W, H = r_gl["size"]
assert r_gl["classes"] == ["bd-on", "bd-behind", "bd-plate"] and r_gl["layer"] is False and r_gl["dockTabs"] == 2, r_gl
assert r_gl["tint"] == "rgba(44, 44, 44, 0.4)" and r_gl["bodyBg"] == "rgba(0, 0, 0, 0)" and r_gl["qaBorder"] == "solid", r_gl
assert r_gl["behindOnlyHidden"] is False and r_gl["behindSliders"] == ["glass_bg=40", "plate_opacity=70"] and r_gl["glassLeft"] is False, r_gl
assert r_gl["clearLabel"] == "Clear card (no blur)" and r_gl["resizeLabel"] == "Card window when nothing plays", r_gl
assert r_gl["soloInEmptyBox"] is True and r_gl["soloInAdvanced"] is False, r_gl
assert r_gl["headLabel"] == "Behind Anki" and r_gl["rowTitle"] == "Episode 1", r_gl
assert r_gl["slotsHidden"] is True and r_gl["emptyHidden"] is True, r_gl
assert r_gl["videoOnlyShown"] == [], r_gl
assert r_gl["rect"] == {"act": "rect", "x": 0, "y": 0, "w": W, "h": H}, r_gl
assert r_gl["tintAfterSlide"] == "rgba(44, 44, 44, 0.8)" and 'backdrop:set:{"glass_bg":80}' in r_gl["cmdsAfterSlide"], r_gl
assert r_gl["peekClass"] is True and r_gl["peekTint"] == "0" and r_gl["peekSent"] == [True, False], r_gl
assert r_gl["rowSent"] == ["pause", "close"], r_gl
assert r_gl["layerWithBoth"] is False, r_gl
assert r_gl["clearEdge"] == "rgba(255, 255, 255, 0.030)", r_gl
sd = r_gl["side"]
assert sd["classes"] == ["bd-browser-open"] and sd["layer"] is False and sd["addr"] == "https://www.google.com/", sd
assert abs(sd["hole"][0] - W * 0.6) <= 2 and sd["hole"][1] == 34 and sd["hole"][2] == W, sd
assert sd["paneRect"] == {"act": "pane_rect", "x": sd["hole"][0], "y": 34, "w": W - sd["hole"][0], "h": H - 34}, sd
assert abs(sd["bodyW"] - W * 0.6) <= 2 and abs(sd["dockRight"] - W * 0.4) <= 2 and sd["browserTabActive"] is True and sd["handle"] == "block", sd
assert r_gl["paneSent"] == ["pane_go:loop of henle", "pane_back", "pane_home", "pane_external", "pane_close", "pane_toggle"], r_gl
assert r_gl["addrAfter"] == "https://www.google.com/search?q=loop+of+henle", r_gl
bb = r_gl["bothVideoAndBrowser"]
assert bb["on"] is True and bb["browserOpen"] is True and bb["videoDockedYielded"] is True and bb["bdOnlyVisible"] is True, bb
assert bb["layerLeft"] == 0 and abs(bb["layerW"] - W * 0.6) <= 2 and bb["miniRightGap"] >= W * 0.4 + 12, bb
assert r_gl["breakWithBrowser"]["paneDisp"] == "none" and r_gl["breakWithBrowser"]["layerW"] == W, r_gl["breakWithBrowser"]
bh = r_gl["bothBehindAndBrowser"]
assert bh["behindRect"]["x"] == 0 and abs(bh["behindRect"]["w"] - W * 0.6) <= 2 and abs(bh["paneRect"]["x"] - W * 0.6) <= 2, bh
assert abs(bh["glassRight"] - W * 0.4) <= 2, bh
assert r_gl["sidePanelRight"] == 290, r_gl
assert r_gl["offerPane"] is False and r_gl["offerBtn"] == "Play behind Anki", r_gl
assert r_gl["offerSent"] == [{"act": "behind", "url": "https://www.netflix.com/watch/1"}], r_gl
assert r_gl["alone"]["width"] <= 760 and {k: v for k, v in r_gl["alone"].items() if k != "width"} == {
    "desk": "rgb(44, 44, 44)", "on": True, "solo": True, "behind": False, "resize": False, "scaled": True, "zoom": "1.5",
    "plateAlpha": "1.00", "border": "solid"}, r_gl
assert r_gl["nopic"] == {"solo": False, "desk": False, "resize": True, "zoom": "1.5"}, r_gl
assert r_gl["off"] == {"scaled": False, "zoom": "1", "solo": False, "desk": False, "on": False, "pane": False, "row": False,
                       "sent": 0}, r_gl
assert r_gl["videoOnlyAfter"] == 3, r_gl

print("web ok", flush=True)
# Leave without PyQt's exit-time cleanup: tearing down a WebEngine page at interpreter exit
# can segfault in sip (cleanup_on_exit) after every check has passed. Test-only; Anki itself is unaffected.
sys.stdout.flush(); sys.stderr.flush()
os._exit(0)
