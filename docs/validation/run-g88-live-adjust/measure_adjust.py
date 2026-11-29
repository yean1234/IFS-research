"""G88 조절 화면 반응 시간 재기: [+]/[−]·색·형태·움직임 한 번, 빠르게 여러 번, 길게 누르기(마우스·키보드·터치).

테스트 서버(포트 8011, experiment.toml 사본 — 로그 폴더만 저장소 밖)를 띄운 뒤 돌린다. 합성 문장만 쓴다.
  setup  : HTTP로 면담(합성 문장) → 헤드리스 Chrome으로 [다음으로] → 사전 후보 고르기(D) / [맞는 게 없어요] → 그림 → 만든 물체 고르기(G)
           → 조절 화면. 세션 id를 <out>/sessions.json에 적는다.
  measure: 같은 세션을 ?sid=로 다시 열어(새 Chrome 프로필 — 캐시 없음) 조절 화면에 계측을 붙이고 항목마다 누른 뒤 시간을 잰다.
           결과는 <out>/results_<label>.json, 화면은 <out>/shots/<label>_*.png.

시간 정의(모두 브라우저 performance.now 기준, 누른 순간 = pointerdown/keydown/touchstart 사건 시각):
  firstPreviewMs : 누른 뒤 Unity 미리보기에 처음으로 다른 덮어쓰기가 얹히고(applyOverrides 응답) 그 다음 iframe 프레임이 돈 때
  finalPreviewMs : 서버가 확정한 마지막 값(S.view.current.overrides)이 미리보기에 얹히고 다음 프레임이 돈 때
  serverMs       : POST …/adjust 왕복(요청 → 응답 머리)
  quietMs        : 누른 뒤 미리보기 큐·요청이 모두 끝난 때(견본 다시 그리기 포함)
외부 요청 없음(127.0.0.1만). 화면 글에 세션 ID·로컬 경로가 보이는지 privacy에 적는다.

  python measure_adjust.py setup   --base http://127.0.0.1:8011 --out .
  python measure_adjust.py measure --base http://127.0.0.1:8011 --out . --label before
"""
import argparse
import asyncio
import base64
import json
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

import websockets

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
CASES = {
    "D": {"kind": "사전 물체", "text": "회색 공이 하나 있어요."},
    "G": {"kind": "생성 물체", "text": "조약돌이 하나 있어요."},
}

# 진행 도우미(G82 점검 스크립트와 같은 방식)
HELPERS = r"""
window.__g = (() => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const until = async (fn, ms, what) => { const t0 = performance.now();
    for (;;) { let v; try { v = fn(); } catch (e) { v = false; } if (v) return v;
      if (performance.now() - t0 > ms) throw new Error("시간 초과: " + what); await sleep(50); } };
  const S = () => window.ifsStage._state;
  const stage = () => (S().view && S().view.stage) || null;
  const candsReady = () => [...document.querySelectorAll(".cand .preview")].every((p) => {
      const i = p.querySelector("img"); return p.classList.contains("text") || (i && i.src && i.complete && i.naturalWidth > 0); });
  async function settle() {
    await until(() => !S().busy && S().view, 30000, "busy");
    const st = stage();
    if (st === "selecting") await until(candsReady, 120000, "후보 그림");
    if (st === "picking") await until(() => [...document.querySelectorAll(".pick-img")].every((i) => i.complete && i.naturalWidth > 0), 30000, "그림");
    if (st === "adjusting" && S().view.preview.mode === "webgl")
      await until(() => { const s = document.querySelector(".live-slot"); return s && s.dataset.applied === s.dataset.overrides; }, 60000, "live");
    await sleep(800);
    return info();
  }
  function info() {
    const v = S().view || {};
    return { stage: v.stage, previewMode: v.preview && v.preview.mode, previewReason: v.preview && v.preview.reason,
             candidates: (v.candidates || []).map((c) => ({ id: c.id, afterNone: !!c.afterNone, hasAsset: !!c.asset })),
             imagePick: v.imagePick ? { round: v.imagePick.round, images: v.imagePick.images.map((im) => ({ position: im.position })) } : null,
             currentAsset: !!v.currentAsset };
  }
  return {
    stage, info, settle,
    async next() { (await until(() => [...document.querySelectorAll("#buttons button")].find((b) => b.textContent === "다음으로"), 30000, "다음으로")).click();
                   await until(() => stage(), 60000, "stage"); return settle(); },
    clickFkey(k) { const b = document.querySelector(`[data-fkey="${k}"]`); if (!b) return false; b.click(); return true; },
    async waitLeave(st, ms) { await until(() => stage() && stage() !== st && !S().busy, ms, "단계 " + st + " 끝"); return settle(); },
    async waitStage(sts, ms) { await until(() => sts.includes(stage()) && !S().busy, ms, "단계 " + sts.join("/")); return info(); },
    pageText() { return document.body.innerText; },
  };
})(); true
"""

# 계측: Unity 다리 호출·fetch·화면 통째 다시 그리기·긴 작업을 시각과 함께 적는다(서버로 보내지 않음)
METER = r"""
window.__m = (() => {
  const S = window.ifsStage._state, W = window.ifsStage._webgl;
  const T = () => performance.now();
  const canon = (ov) => { const o = ov || {}; return JSON.stringify(Object.keys(o).sort().map((k) => [k, typeof o[k] === "number" ? Math.round(o[k] * 1e6) / 1e6 : o[k]])); };
  const log = []; let inflight = 0, lastAct = T();
  const mark = (e) => { log.push(e); lastAct = T(); };
  function wrapBridge() {
    const p = W.p; if (!p || p.__g88) return; p.__g88 = true;
    const win = W.frame.contentWindow;
    for (const name of ["applyOverrides", "setFormAsset", "capture", "setFrozen"]) {
      const f = p[name];
      p[name] = function (arg) {
        const e = { k: name, t0: T(), arg: name === "applyOverrides" ? canon(arg) : name === "setFormAsset" ? (arg ? "glb" : "null")
                    : name === "capture" ? String(arg && arg.id) : String(arg) };
        inflight++;
        return f.call(p, arg).then((r) => { e.t1 = T(); inflight--; mark(e); win.requestAnimationFrame(() => { e.frame = T(); }); return r; },
                                   (err) => { e.t1 = T(); e.err = String((err && err.message) || err); inflight--; mark(e); throw err; });
      };
    }
  }
  const of = window.fetch;
  window.fetch = function (url, opt) {
    const e = { k: "fetch", url: String(url).replace(/\/api\/sessions\/[^/]+/, "/api/sessions/<sid>").replace(/\?.*$/, ""),
                method: (opt && opt.method) || "GET", t0: T(), body: opt && opt.body ? String(opt.body).slice(0, 240) : null };
    inflight++;
    return of.apply(this, arguments).then((r) => { e.t1 = T(); e.status = r.status; inflight--; mark(e); return r; },
                                          (err) => { e.t1 = T(); e.err = String(err); inflight--; mark(e); throw err; });
  };
  for (const type of ["pointerdown", "pointerup", "keydown", "keyup", "touchstart", "touchend", "click"])
    document.addEventListener(type, (e) => { if (e.isTrusted) mark({ k: "input", type, t0: e.timeStamp, repeat: !!e.repeat }); }, true);
  const stage = document.querySelector("#stage");
  new MutationObserver((ms) => { for (const m of ms) if (m.target === stage && m.type === "childList") { mark({ k: "redraw", t0: T() }); break; } })
    .observe(stage, { childList: true });
  const longs = [];
  try { new PerformanceObserver((l) => { for (const x of l.getEntries()) longs.push({ t0: x.startTime, ms: Math.round(x.duration) }); })
          .observe({ type: "longtask", buffered: false }); } catch (e) { /* 없음 */ }
  let cur = null;
  const r1 = (x) => (x == null ? null : Math.round(x));
  return {
    wrapBridge,
    begin(name) {
      wrapBridge();
      cur = { name, i0: log.length, t: T(), applied: W.applied, slot: document.querySelector(".live-slot"),
              counts: JSON.stringify((S.view && S.view.adjustCounts) || {}), items: JSON.stringify((S.view && S.view.current && S.view.current.items) || {}) };
      return true;
    },
    async quiet(ms, limit) {
      const t0 = T();
      for (;;) {
        const pend = S.busy || (S.adj && (S.adj.inflight || S.adj.q.length || S.adj.holds > 0)) || inflight > 0;
        if (!pend && T() - lastAct >= ms) return true;
        if (T() - t0 > (limit || 60000)) return false;
        await new Promise((r) => setTimeout(r, 50));
      }
    },
    result() {
      const L = log.slice(cur.i0);
      const inp = L.find((e) => e.k === "input" && (e.type === "pointerdown" || e.type === "keydown" || e.type === "touchstart"))
               || L.find((e) => e.k === "input");
      const t0 = inp ? inp.t0 : cur.t;
      const finalOv = canon(S.view && S.view.current && S.view.current.overrides);
      const applies = L.filter((e) => e.k === "applyOverrides");
      const first = applies.find((e) => e.arg !== cur.applied);
      const fin = applies.find((e) => e.arg === finalOv);
      const adj = L.filter((e) => e.k === "fetch" && /\/adjust$/.test(e.url) && e.method === "POST");
      const seen = []; for (const a of applies) if (!seen.length || seen[seen.length - 1].arg !== a.arg) seen.push(a);
      return {
        name: cur.name,
        firstPreviewMs: first ? r1((first.frame || first.t1) - t0) : null,
        finalPreviewMs: fin ? r1((fin.frame || fin.t1) - t0) : (finalOv === cur.applied ? 0 : null),
        finalEqualsServer: W.applied === finalOv,
        serverMs: adj.map((e) => r1(e.t1 - e.t0)),
        adjustRequests: adj.length,
        adjustBodies: adj.map((e) => e.body),
        firstRequestAfterInputMs: adj.length ? r1(adj[0].t0 - t0) : null,
        releaseAtMs: (() => { const u = L.find((e) => e.k === "input" && (e.type === "pointerup" || e.type === "keyup" || e.type === "touchend")); return u ? r1(u.t0 - t0) : null; })(),
        firstResponseAtMs: adj.length ? r1(adj[0].t1 - t0) : null,
        firstApplyDoneAtMs: first ? r1(first.t1 - t0) : null,
        samplesFetchAtMs: (() => { const x = L.find((e) => e.k === "fetch" && /\/adjust\/samples\//.test(e.url)); return x ? [r1(x.t0 - t0), r1(x.t1 - t0)] : null; })(),
        unityBusyMs: r1(applies.concat(L.filter((e) => e.k === "capture" || e.k === "setFormAsset" || e.k === "setFrozen")).reduce((a, e) => a + (e.t1 - e.t0), 0)),
        quietMs: r1(T() - t0),
        unityCalls: { applyOverrides: applies.length, capture: L.filter((e) => e.k === "capture").length,
                      setFormAsset: L.filter((e) => e.k === "setFormAsset").length, setFrozen: L.filter((e) => e.k === "setFrozen").length },
        unityApplyMs: applies.map((e) => r1(e.t1 - e.t0)),
        previewSteps: seen.map((a) => ({ atMs: r1((a.frame || a.t1) - t0), ov: a.arg })),
        samplesFetches: L.filter((e) => e.k === "fetch" && /\/adjust\/samples\//.test(e.url)).length,
        fullRedraws: L.filter((e) => e.k === "redraw").length,
        slotReplaced: document.querySelector(".live-slot") !== cur.slot,
        longTasks: longs.filter((x) => x.t0 >= t0 - 5).map((x) => x.ms),
        inputs: L.filter((e) => e.k === "input").map((e) => `${e.type}${e.repeat ? "(r)" : ""}@${r1(e.t0 - t0)}`),
        countsBefore: JSON.parse(cur.counts), countsAfter: (S.view && S.view.adjustCounts) || {},
        itemsBefore: JSON.parse(cur.items), itemsAfter: (S.view && S.view.current && S.view.current.items) || {},
      };
    },
    rect(sel) { const e = document.querySelector(sel); if (!e) return null; e.scrollIntoView({ block: "center" });
                const r = e.getBoundingClientRect(); return { x: r.left + r.width / 2, y: r.top + r.height / 2, disabled: !!e.disabled }; },
    focus(sel) { const e = document.querySelector(sel); if (!e) return false; e.scrollIntoView({ block: "center" }); e.focus(); return document.activeElement === e; },
    items() { return (S.view && S.view.current && S.view.current.items) || {}; },
    cfgItems() { return S.cfg.adjustItems.map((it) => ({ id: it.id, kind: it.kind, values: (it.kind === "step" || it.kind === "category") ? it.values : null })); },
    pageText() { return document.body.innerText; },
  };
})(); true
"""


def api(base, method, path, body=None, timeout=600):
    req = urllib.request.Request(base + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as f:
            return json.load(f)
    except urllib.error.HTTPError as e:
        return {"_httpError": e.code, "_body": e.read().decode("utf-8", "replace")[:2000]}


def wait_models_ready(base, limit_s=300):
    t0 = time.time()
    while time.time() - t0 < limit_s:
        g = (api(base, "GET", "/api/health").get("gen3dOnNone") or {})
        if g.get("modelsReady") and not g.get("generatingFor"):
            return round(time.time() - t0, 1)
        time.sleep(2)
    return None


def interview(base, sid, text):
    wait_models_ready(base)
    v = api(base, "POST", "/api/sessions", {"sessionId": sid})
    if "_httpError" in v:
        return {"error": v}
    api(base, "POST", f"/api/sessions/{sid}/start")
    v = api(base, "POST", f"/api/sessions/{sid}/reply", {"text": text})
    turns = 1
    while v.get("awaiting") not in ("confirm", "none") and turns < 20:
        act = "continue" if v.get("awaiting") == "soft_check" else "skip"
        v = api(base, "POST", f"/api/sessions/{sid}/action", {"action": act})
        turns += 1
    if v.get("awaiting") == "confirm":
        v = api(base, "POST", f"/api/sessions/{sid}/action", {"action": "edit", "text": text})
    return {"turns": turns, "state": v.get("state"), "selectionAvailable": (v.get("selection") or {}).get("available")}


def privacy_check(text, sid):
    hits = [n for n in (sid, "SYN-") if n and n in text]
    if re.search(r"[A-Za-z]:\\|[A-Za-z]:/|/Users/|\\Users\\", text):
        hits.append("<drive path pattern>")
    return sorted(set(hits))


class Browser:
    def __init__(self, port, w=1280, h=1100):
        self.port, self.W, self.H = port, w, h

    async def __aenter__(self):
        self.prof = tempfile.mkdtemp(prefix="ifs-g88-cdp-")
        self.proc = subprocess.Popen([CHROME, "--headless=new", f"--remote-debugging-port={self.port}", f"--user-data-dir={self.prof}",
                                      f"--window-size={self.W},{self.H}", "--no-first-run", "--no-default-browser-check",
                                      "--disable-extensions", "--disable-background-networking", "--disable-component-update",
                                      "--disable-sync", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        targets = None
        for _ in range(400):
            try:
                targets = json.load(urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json"))
                if any(t.get("type") == "page" for t in targets):
                    break
            except OSError:
                pass
            await asyncio.sleep(0.05)
        page = next(t for t in targets if t.get("type") == "page")
        self.ws = await websockets.connect(page["webSocketDebuggerUrl"], max_size=512 * 1024 * 1024)
        self.seq, self.waiting, self.console = 0, {}, []
        self.task = asyncio.create_task(self._reader())
        await self.call("Runtime.enable")
        await self.call("Page.enable")
        await self.call("Emulation.setDeviceMetricsOverride", {"width": self.W, "height": self.H, "deviceScaleFactor": 1, "mobile": False})
        return self

    async def __aexit__(self, *a):
        try:
            await self.ws.close()
        except Exception:
            pass
        self.task.cancel()
        subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/T", "/F"], capture_output=True)
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        shutil.rmtree(self.prof, ignore_errors=True)

    async def _reader(self):
        async for msg in self.ws:
            m = json.loads(msg)
            if "id" in m and m["id"] in self.waiting:
                self.waiting.pop(m["id"]).set_result(m)
            elif m.get("method") == "Runtime.exceptionThrown":
                d = m["params"]["exceptionDetails"]
                self.console.append({"type": "exception", "text": str((d.get("exception") or {}).get("description", d.get("text")))[:400]})
            elif m.get("method") == "Runtime.consoleAPICalled" and m["params"]["type"] in ("error", "warning"):
                p = m["params"]
                self.console.append({"type": p["type"], "text": " ".join(str(x.get("value", x.get("description", ""))) for x in p.get("args", []))[:400]})

    async def call(self, method, params=None, timeout=900):
        self.seq += 1
        fut = asyncio.get_running_loop().create_future()
        self.waiting[self.seq] = fut
        await self.ws.send(json.dumps({"id": self.seq, "method": method, "params": params or {}}))
        r = await asyncio.wait_for(fut, timeout)
        if "error" in r:
            raise RuntimeError(f"{method}: {r['error']}")
        return r["result"]

    async def ev(self, expr, timeout=900):
        r = await self.call("Runtime.evaluate", {"expression": expr, "awaitPromise": True, "returnByValue": True}, timeout)
        if "exceptionDetails" in r:
            d = r["exceptionDetails"]
            raise RuntimeError((d.get("exception") or {}).get("description") or d.get("text"))
        return r["result"].get("value")

    async def shot(self, path):
        await asyncio.sleep(0.3)
        d = await self.call("Page.captureScreenshot", {"format": "png"})
        Path(path).write_bytes(base64.b64decode(d["data"]))

    async def mouse(self, kind, x, y):
        await self.call("Input.dispatchMouseEvent", {"type": kind, "x": x, "y": y, "button": "left", "buttons": 1 if kind == "mousePressed" else 0,
                                                     "clickCount": 1})

    async def key(self, kind, key):
        info = {" ": ("Space", 32, " "), "Enter": ("Enter", 13, "\r"), "ArrowRight": ("ArrowRight", 39, None)}[key]
        p = {"type": kind, "key": key, "code": info[0], "windowsVirtualKeyCode": info[1], "nativeVirtualKeyCode": info[1]}
        if kind == "keyDown" and info[2]:
            p["text"] = info[2]
            p["unmodifiedText"] = info[2]
        if kind == "keyDown" and not info[2]:
            p["type"] = "rawKeyDown"
        await self.call("Input.dispatchKeyEvent", p)

    async def touch(self, kind, x=None, y=None):
        pts = [] if kind == "touchEnd" else [{"x": x, "y": y, "id": 1}]
        await self.call("Input.dispatchTouchEvent", {"type": kind, "touchPoints": pts})


async def setup(a):
    out = Path(a.out)
    (out / "shots").mkdir(parents=True, exist_ok=True)
    sess = {}
    async with Browser(a.cdp_port) as b:
        for cid, case in CASES.items():
            if a.only and cid not in a.only.split(","):
                continue
            sid = f"SYN-G88-{cid}-{a.tag}"
            print("==", cid, sid, flush=True)
            iv = interview(a.base, sid, case["text"])
            if not iv.get("selectionAvailable"):
                raise RuntimeError(f"면담이 끝나지 않음: {iv}")
            await b.call("Page.navigate", {"url": f"{a.base}/?sid={sid}&view=participant"})
            await b.ev("(async()=>{while(!window.ifsStage) await new Promise(r=>setTimeout(r,50)); return true;})()", 60)
            await asyncio.sleep(1.0)
            await b.ev(HELPERS)
            st = await b.ev("__g.next()")
            if st["stage"] != "selecting":
                raise RuntimeError(f"후보 화면이 아님: {st}")
            if cid == "D":
                c0 = st["candidates"][0]["id"]
                await b.ev(f"__g.clickFkey('cand:{c0}')")
            else:
                await b.ev("__g.clickFkey('none')")
                await asyncio.sleep(2.5)
                st = await b.ev("__g.info()")
                if st["stage"] == "generating":
                    st = await b.ev("__g.waitLeave('generating', 600000)", 700)
                if st["stage"] != "picking":
                    raise RuntimeError(f"그림 고르기 화면이 아님: {st}")
                first = st["imagePick"]["images"][0]["position"]
                await b.ev(f"__g.clickFkey('img:{first}')")
                await asyncio.sleep(2.5)
                st = await b.ev("__g.info()")
                if st["stage"] == "generating":
                    st = await b.ev("__g.waitLeave('generating', 600000)", 700)
                gen = [c for c in st["candidates"] if c["afterNone"]]
                if st["stage"] != "selecting" or not gen:
                    raise RuntimeError(f"만든 물체 후보가 없음: {st}")
                await b.ev(f"__g.clickFkey('cand:{gen[0]['id']}')")
            st = await b.ev("__g.waitStage(['adjusting'], 60000)", 90)
            st = await b.ev("__g.settle()")
            print("  ", st, flush=True)
            sess[cid] = {"sessionId": sid, "kind": case["kind"], "text": case["text"], "currentAsset": st["currentAsset"],
                         "previewMode": st["previewMode"]}
    prev = json.loads((out / "sessions.json").read_text(encoding="utf-8")) if (out / "sessions.json").exists() else {}
    prev.update(sess)
    (out / "sessions.json").write_text(json.dumps(prev, ensure_ascii=False, indent=2), encoding="utf-8")


def step_sel(item, items, cfg, prefer="+"):
    """그 항목의 단계 단추(끝이면 반대쪽)."""
    vals = next(c["values"] for c in cfg if c["id"] == item)
    v = items[item]
    up = any(x > v + 1e-9 for x in vals)
    dn = any(x < v - 1e-9 for x in vals)
    d = prefer if (up if prefer == "+" else dn) else ("-" if prefer == "+" else "+")
    return f'[data-fkey="step:{item}:{d}"]'


async def measure(a):
    out = Path(a.out)
    shots = out / "shots"
    shots.mkdir(parents=True, exist_ok=True)
    sess = json.loads((out / "sessions.json").read_text(encoding="utf-8"))
    results = {"label": a.label, "startedAt": time.strftime("%Y-%m-%dT%H:%M:%S"), "cases": {}}
    async with Browser(a.cdp_port) as b:
        for cid, s in sess.items():
            if a.only and cid not in a.only.split(","):
                continue
            sid = s["sessionId"]
            print("==", cid, sid, flush=True)
            b.console.clear()
            r = {"kind": s["kind"], "tests": [], "privacy": {}}
            await b.call("Page.navigate", {"url": f"{a.base}/?sid={sid}&view=participant"})
            await b.ev("(async()=>{while(!window.ifsStage) await new Promise(r=>setTimeout(r,50)); return true;})()", 60)
            await asyncio.sleep(1.0)
            await b.ev(HELPERS)
            t0 = time.time()
            st = await b.ev("__g.settle()", 120)
            r["openToLiveS"] = round(time.time() - t0, 1)
            r["previewMode"], r["currentAsset"] = st["previewMode"], st["currentAsset"]
            if s.get("currentAsset") and not st["currentAsset"]:
                raise RuntimeError(f"{cid}: 만든 물체 메시가 얹혀 있지 않음(형태가 처음 값이 아님)")
            if st["stage"] != "adjusting":
                r["error"] = f"조절 화면이 아님: {st['stage']}"
                results["cases"][cid] = r
                continue
            await b.ev(METER)
            await b.ev("__m.wrapBridge()")
            await b.shot(shots / f"{a.label}_{cid}_0_open.png")
            r["privacy"]["open"] = privacy_check(await b.ev("__m.pageText()"), sid)
            cfg = await b.ev("__m.cfgItems()")

            async def run(name, act, quiet=1500):
                await b.ev("__m.quiet(800, 60000)", 90)
                items = await b.ev("__m.items()")
                await b.ev(f"__m.begin({json.dumps(name)})")
                desc = await act(items)
                ok = await b.ev(f"__m.quiet({quiet}, 60000)", 90)
                res = await b.ev("__m.result()")
                res["action"], res["settled"] = desc, ok
                r["tests"].append(res)
                print(f"   {name}: first {res['firstPreviewMs']} final {res['finalPreviewMs']} server {res['serverMs']} "
                      f"quiet {res['quietMs']} unity {res['unityCalls']} redraws {res['fullRedraws']} slotReplaced {res['slotReplaced']}", flush=True)
                return res

            async def click(sel):
                p = await b.ev(f"__m.rect({json.dumps(sel)})")
                if not p or p["disabled"]:
                    return f"{sel}: 없음/꺼짐"
                await asyncio.sleep(0.25)            # 스크롤 뒤 WebGL 겹침 자리 맞춤
                p = await b.ev(f"__m.rect({json.dumps(sel)})")
                await b.mouse("mousePressed", p["x"], p["y"])
                await asyncio.sleep(0.06)
                await b.mouse("mouseReleased", p["x"], p["y"])
                return f"click {sel}"

            def step_click(item, prefer="+"):
                async def act(items):
                    return await click(step_sel(item, items, cfg, prefer))
                return act

            for item in ("size", "width", "height", "depth", "brightness", "opacity", "texture"):
                if any(c["id"] == item for c in cfg):
                    await run(f"{item} {'−' if item == 'opacity' else '+'}", step_click(item, "-" if item == "opacity" else "+"))

            async def ring_key(items):
                ok = await b.ev('__m.focus(".hue-ring")')
                await b.key("keyDown", "ArrowRight")
                await asyncio.sleep(0.05)
                await b.key("keyUp", "ArrowRight")
                return f"color ring ArrowRight (focus {ok})"
            await run("color ring →", ring_key)

            async def motion(items):
                vals = next(c["values"] for c in cfg if c["id"] == "motion")
                k = next(i for i, v in enumerate(vals) if v != items.get("motion"))
                return await click(f'[data-fkey="cat:motion:{k}"]')
            await run("motion", motion)

            async def rapid(items):
                sel = step_sel("brightness", items, cfg, "+" if items["brightness"] <= 0.5 else "-")
                p = await b.ev(f"__m.rect({json.dumps(sel)})")
                await asyncio.sleep(0.25)
                p = await b.ev(f"__m.rect({json.dumps(sel)})")
                for _ in range(4):
                    await b.mouse("mousePressed", p["x"], p["y"])
                    await asyncio.sleep(0.05)
                    await b.mouse("mouseReleased", p["x"], p["y"])
                    await asyncio.sleep(0.07)
                return f"4 clicks 120 ms apart {sel}"
            await run("brightness 4× quick", rapid, 2000)

            async def hold_mouse(items):
                sel = step_sel("size", items, cfg, "+" if items["size"] <= 0.5 else "-")
                p = await b.ev(f"__m.rect({json.dumps(sel)})")
                await asyncio.sleep(0.25)
                p = await b.ev(f"__m.rect({json.dumps(sel)})")
                await b.mouse("mousePressed", p["x"], p["y"])
                await asyncio.sleep(0.75)
                await b.shot(shots / f"{a.label}_{cid}_1_holding.png")
                await asyncio.sleep(0.75)
                await b.mouse("mouseReleased", p["x"], p["y"])
                return f"mouse hold 1.5 s {sel}"
            await run("size hold (mouse 1.5 s)", hold_mouse, 2000)

            async def hold_key(items):
                sel = step_sel("width", items, cfg, "+" if items["width"] <= 0.7 else "-")
                ok = await b.ev(f"__m.focus({json.dumps(sel)})")
                await b.key("keyDown", " ")
                await asyncio.sleep(1.5)
                await b.key("keyUp", " ")
                return f"Space hold 1.5 s {sel} (focus {ok})"
            await run("width hold (Space 1.5 s)", hold_key, 2000)

            async def hold_enter(items):
                sel = step_sel("height", items, cfg, "+" if items["height"] <= 0.7 else "-")
                ok = await b.ev(f"__m.focus({json.dumps(sel)})")
                await b.key("keyDown", "Enter")
                await asyncio.sleep(1.0)
                await b.key("keyUp", "Enter")
                return f"Enter hold 1.0 s {sel} (focus {ok})"
            await run("height hold (Enter 1.0 s)", hold_enter, 2000)

            async def hold_touch(items):
                sel = step_sel("depth", items, cfg, "+" if items["depth"] <= 0.7 else "-")
                p = await b.ev(f"__m.rect({json.dumps(sel)})")
                await asyncio.sleep(0.25)
                p = await b.ev(f"__m.rect({json.dumps(sel)})")
                await b.call("Emulation.setTouchEmulationEnabled", {"enabled": True, "maxTouchPoints": 1})
                await b.touch("touchStart", p["x"], p["y"])
                await asyncio.sleep(1.2)
                await b.touch("touchEnd")
                await b.call("Emulation.setTouchEmulationEnabled", {"enabled": False})
                return f"touch hold 1.2 s {sel}"
            await run("depth hold (touch 1.2 s)", hold_touch, 2000)

            async def form(items):
                vals = next(c["values"] for c in cfg if c["id"] == "form")
                k = next(i for i, v in enumerate(vals) if v not in (items.get("form"), "mist", "fragments"))
                return await click(f'[data-fkey="cat:form:{k}"]')
            items0 = await b.ev("__m.items()")
            await run("form", form, 2500)

            async def form_back(items):              # 처음 형태로 되돌림(생성 물체면 그 메시가 다시 얹힘 — 다음 실행도 같은 상태에서)
                vals = next(c["values"] for c in cfg if c["id"] == "form")
                return await click(f'[data-fkey="cat:form:{vals.index(items0["form"])}"]')
            await run("form back", form_back, 2500)

            await b.shot(shots / f"{a.label}_{cid}_2_end.png")
            r["privacy"]["end"] = privacy_check(await b.ev("__m.pageText()"), sid)
            r["console"] = list(b.console)
            if a.logs:                                   # 이 점검의 서버 로그(저장소 밖 임시 폴더, 합성 세션)에서 조절 기록 끝부분
                sel = json.loads((Path(a.logs) / "selection" / sid / "selection.json").read_text(encoding="utf-8"))
                adj = sel["adjustments"]
                r["record"] = {"formatVersion": sel.get("formatVersion"),
                               "eventsTail": [{k: e.get(k) for k in ("i", "item", "value", "previous", "holdId", "holdStep") if k in e}
                                              for e in adj["events"][-40:]],
                               "items": adj["items"]}
            results["cases"][cid] = r
    (out / f"results_{a.label}.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["setup", "measure"])
    ap.add_argument("--base", default="http://127.0.0.1:8011")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent))
    ap.add_argument("--label", default="before")
    ap.add_argument("--tag", default="1")
    ap.add_argument("--only", default="")
    ap.add_argument("--cdp-port", type=int, default=9338)
    ap.add_argument("--logs", default="", help="서버 [session] log_dir(저장소 밖 임시 폴더) — 조절 기록 끝부분을 결과에 넣음")
    a = ap.parse_args()
    asyncio.run(setup(a) if a.mode == "setup" else measure(a))


if __name__ == "__main__":
    main()
