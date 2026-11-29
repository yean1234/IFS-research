"""G88 조절 화면 바로 반영·길게 누르기: 실제 stage.js를 헤드리스 Chrome에서 돌린다(서버·LLM 없음, 같은 출처 정적 파일만, 외부 요청 없음).

G81 시험(test_g81_candidate_asset_order.py)과 같은 방식이다. 화면 앞뒤를 흉내 낸다:
- 가짜 Unity 다리: applyOverrides·setFormAsset·capture를 받아 차례를 적는다(실제 빌드처럼 Promise, 응답 kind).
- 가짜 서버(api): 응답을 늦출 수 있고(지연), 정한 값을 거부하거나(422처럼 오류), 다른 값을 돌려줄 수 있다.
확인하는 것: 누르는 순간 미리보기가 바뀜(서버 응답 전), 길게 누르면 반복·범위 끝에서 멈춤, 요청은 한 줄로 순번대로,
같은 누름에는 같은 holdId, 서버가 거부·다른 값이면 서버 값으로 되돌림, 조절할 때 화면 전체·미리보기 자리를 다시 만들지 않음,
[다 했어요]는 남은 조절 기록이 모두 닿은 뒤에 보냄. 값·문장은 합성이다.
"""
import json
import os
import shutil
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
WEB = REPO_ROOT / "chatbot" / "ifs_chatbot" / "web"
SID = "SYN-G88-UI"


def _chrome() -> str | None:
    cands = [os.environ.get("IFS_CHROME"), shutil.which("chrome"), shutil.which("google-chrome"), shutil.which("chromium"),
             r"C:\Program Files\Google\Chrome\Application\chrome.exe",
             r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"]
    return next((c for c in cands if c and Path(c).is_file()), None)


CHROME = _chrome()
pytestmark = pytest.mark.skipif(CHROME is None, reason="Chrome 없음(IFS_CHROME으로 지정 가능)")

FAKE_UNITY = r"""<!DOCTYPE html><html><head><meta charset="utf-8"><link rel="icon" href="data:,"></head><body><script>
const P = parent.__ev;
const PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=";
window.ifsPreview = {
  ready: Promise.resolve(), unityInfo: { graphicsDevice: "fake" },
  load() { P.push(["load"]); return Promise.resolve({ kind: "load" }); },
  applyOverrides(ov) { P.push(["apply", JSON.stringify(ov || {})]); return Promise.resolve({ kind: "overrides", overrides: ov || {} }); },
  setFormAsset(a) { P.push(["asset", a ? a.glbSha256 : null]); return Promise.resolve({ kind: "formAsset", formAsset: a ? { status: "applied" } : null }); },
  setFrozen(on) { P.push(["frozen", !!on]); return Promise.resolve(); },
  setAutoRotate() { return Promise.resolve(); },
  capture(o) { P.push(["capture", o.id]); return Promise.resolve({ id: o.id, png: PNG }); },
};
</script></body></html>"""

HARNESS = r"""<!DOCTYPE html><html><head><meta charset="utf-8"><link rel="icon" href="data:,"></head><body>
<div id="chat"></div><div id="composer"></div><div id="buttons"></div><div id="confirm-box"></div>
<div id="stage" hidden></div><div id="toast" hidden></div>
<script>
const $ = (s) => document.querySelector(s);
const el = (tag, attrs = {}, ...children) => {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") n.className = v; else if (k === "text") n.textContent = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v); else n.setAttribute(k, v);
  }
  for (const c of children) if (c != null) n.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return n;
};
const kv = () => el("dl");
window.__ev = [];
window.__toasts = [];
function toast(m) { __toasts.push(String(m)); }
const P = JSON.parse(decodeURIComponent(location.hash.slice(1)));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const STEP = { size: { key: "layout.size", values: [0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8] },
               brightness: { key: "material.brightness", values: [0.0, 0.125, 0.25, 0.375, 0.5, 0.625, 0.75, 0.875, 1.0] } };
const SV = { items: { size: 0.5, brightness: 0.5, form: "blob" }, overrides: {}, counts: {}, failGetLeft: P.failGet || 0, rejected: false };
const ASSET = P.asset ? { assetId: "g-syn-1", glbSha256: "a".repeat(64), glbUrl: "/h/asset.glb" } : null;
const cfg = { phrases: {}, previewWarmup: [], adjustItems: [
  { id: "form", label: "모양", kind: "category", values: ["blob", "shell"] },
  { id: "size", label: "크기", kind: "step", values: STEP.size.values, key: STEP.size.key },
  { id: "brightness", label: "밝기", kind: "step", values: STEP.brightness.values, key: STEP.brightness.key } ] };
function view(stage) {
  return { sessionId: P.sid, stage: stage || "adjusting", candidates: [], selection: {}, unavailableItems: {},
           preview: { mode: "webgl", requested: "webgl", webglUrl: "/fake/index.html", webglRequestTimeoutMs: 5000, webglReadyTimeoutMs: 10000 },
           current: { overrides: { ...SV.overrides }, items: { ...SV.items }, summary: [] }, adjustCounts: { ...SV.counts },
           currentAsset: ASSET };
}
async function api(method, path, body) {
  if (path === "/api/selection/config") return cfg;
  if (path.endsWith("/selection") && method === "GET") {
    if (SV.rejected && SV.failGetLeft > 0) { SV.failGetLeft--; __ev.push(["getfail"]); throw new Error("연결 끊김(합성)"); }
    if (SV.rejected) __ev.push(["get"]);
    return view();
  }
  if (path.endsWith("/scene")) return { spec: { meta: { sessionId: P.sid } } };
  if (path.endsWith("/preview/client")) return view();
  if (path.includes("/adjust/samples/")) return { item: "form", samples: cfg.adjustItems[0].values.map((v) => ({ overrides: { ...SV.overrides, "form.type": v } })) };
  if (path.endsWith("/premeasure")) return { instruction: "", skipLabel: "", items: [], scale: { min: 1, max: 7, anchors: {} } };
  if (path.endsWith("/adjust/finish")) { __ev.push(["finish", JSON.stringify(body || null)]); await sleep(10); return view("premeasure"); }
  if (path.endsWith("/adjust")) {
    __ev.push(["post", JSON.stringify(body)]);
    await sleep(P.delay || 0);
    if (P.superseded) {                                  // 서버 409 detail {code, message}를 app.js api()처럼 JSON 글로 던짐
      SV.rejected = true; __ev.push(["reject", JSON.stringify(body)]);
      throw new Error(JSON.stringify({ code: "adjust_superseded", message: "합성 메시지" })); }
    if (P.rejectAll || (P.reject || []).includes(body.value)) {
      SV.rejected = true; __ev.push(["reject", JSON.stringify(body)]); throw new Error("거부(합성)"); }
    let val = body.value;
    if (P.remap && P.remap[String(val)] !== undefined) val = P.remap[String(val)];      // 서버가 다른 값을 돌려줌
    if (STEP[body.item]) { SV.items[body.item] = val; SV.overrides[STEP[body.item].key] = val; }
    else if (body.item === "form") { SV.items.form = val; SV.overrides["form.type"] = val; }
    SV.counts[body.item] = (SV.counts[body.item] || 0) + 1;
    __ev.push(["resp", JSON.stringify(body)]);
    return view();
  }
  return {};
}
</script>
<script src="/h/stage.js"></script>
<script>
(async () => {
  const S = window.ifsStage._state, W = window.ifsStage._webgl;
  const out = { errors: [], checks: {} };
  // ResizeObserver 알림 미룸(브라우저가 내는 무해한 오류 사건, 미리보기 자리 맞춤 place())은 빼고 센다
  window.addEventListener("error", (e) => { if (!/ResizeObserver loop/.test(String(e.message))) out.errors.push(String(e.message)); });
  const until = async (fn, ms, what) => { const t0 = performance.now();
    for (;;) { let v; try { v = fn(); } catch (e) { v = false; } if (v) return v;
      if (performance.now() - t0 > ms) throw new Error("시간 초과: " + what); await sleep(20); } };
  const idle = () => until(() => !S.adj.inflight && !S.adj.q.length && !S.adj.holds && !S.adj.server, 10000, "조절 큐");
  const btn = (k) => document.querySelector(`[data-fkey="${k}"]`);
  const pd = (b) => b.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, button: 0, isPrimary: true, pointerId: 7, pointerType: "mouse" }));
  const pu = (b) => b.dispatchEvent(new PointerEvent("pointerup", { bubbles: true, button: 0, isPrimary: true, pointerId: 7, pointerType: "mouse" }));
  const kd = (b, key) => b.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true }));
  const ku = (b, key) => b.dispatchEvent(new KeyboardEvent("keyup", { key, bubbles: true, cancelable: true }));
  try {
    await window.ifsStage.afterRender({ sessionId: P.sid, selection: { stage: "adjusting" } });
    await until(() => { const s = document.querySelector(".live-slot"); return s && s.dataset.applied === s.dataset.overrides; }, 10000, "live");
    await sleep(P.settleMs || 700);                    // 첫 견본 그리기까지
    const keep = { adjust: document.querySelector("#stage .adjust"), slot: document.querySelector(".live-slot"),
                   preview: document.querySelector(".adjust-preview"), plus: btn("step:size:+") };
    const mark = __ev.length;
    // 누른 직후: 미리보기에 얹힌 값과 그때까지 온 서버 응답 수(0이면 응답 전에 바뀐 것)
    const afterPress = () => { out.checks.appliedRightAfterPress = W.applied;
                               out.checks.responsesAtPress = __ev.slice(mark).filter((e) => e[0] === "resp").length; };
    const t0 = performance.now();
    if (P.scenario === "hold" || P.scenario === "reject") {
      pd(btn("step:size:+"));
      await sleep(0); afterPress();                     // 스크립트가 보낸 사건은 스크립트가 쉬어야 microtask가 돈다(실제 입력은 사건 처리 직후)
      await sleep(P.holdMs);
      pu(btn("step:size:+"));
    } else if (P.scenario === "keyboard") {
      const b = btn("step:brightness:+"); b.focus();
      kd(b, " "); kd(b, " "); await sleep(0); afterPress();
      await sleep(P.holdMs);
      kd(b, " ");                                       // 자동 반복 keydown(repeat 없음 흉내)도 새 누름으로 보지 않음(이미 누르는 중)
      ku(b, " ");
    } else if (P.scenario === "remap") {
      btn("step:brightness:+").click();                 // 낭독기 click(detail 0) = 한 걸음
      await sleep(0); afterPress();
    } else if (P.scenario === "finish") {
      pd(btn("step:brightness:+")); await sleep(P.holdMs); pu(btn("step:brightness:+"));
      btn("finish").click();
    } else if (["moveout", "blur", "hidden", "cancel"].includes(P.scenario)) {
      const b = btn("step:size:+");
      pd(b); await sleep(100);
      const r = b.getBoundingClientRect();
      if (P.scenario === "moveout") {
        b.dispatchEvent(new PointerEvent("pointermove", { bubbles: true, isPrimary: true, pointerId: 7, clientX: r.right + 60, clientY: r.top + 2 }));
        await sleep(100);                                // 다시 들어와도 이어 가지 않음
        b.dispatchEvent(new PointerEvent("pointermove", { bubbles: true, isPrimary: true, pointerId: 7, clientX: r.left + 3, clientY: r.top + 3 }));
      } else if (P.scenario === "blur") window.dispatchEvent(new Event("blur"));
      else if (P.scenario === "hidden") {
        Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "hidden" });
        document.dispatchEvent(new Event("visibilitychange"));
      } else b.dispatchEvent(new PointerEvent("pointercancel", { bubbles: true, isPrimary: true, pointerId: 7 }));
      await sleep(P.holdMs);                             // 반복이 시작됐을 시간(400 ms + 간격)을 넘김
      pu(b);
    } else if (P.scenario === "touch1") {
      const b = btn("step:size:+");
      b.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, button: 0, isPrimary: true, pointerId: 9, pointerType: "touch" }));
      await sleep(80);
      b.dispatchEvent(new PointerEvent("pointerup", { bubbles: true, button: 0, isPrimary: true, pointerId: 9, pointerType: "touch" }));
      b.dispatchEvent(new MouseEvent("click", { bubbles: true, detail: 1 }));   // 터치 뒤 브라우저가 내는 click
    } else if (P.scenario === "enter1") {
      const b = btn("step:size:+"); b.focus();
      kd(b, "Enter"); await sleep(80); ku(b, "Enter");
    } else if (P.scenario === "at1") {
      btn("step:size:+").click();
    } else if (P.scenario === "unsynced") {
      btn("step:size:+").click();                        // 0.6 → 서버 거부, 다시 읽기도 두 번 실패
      await until(() => __ev.some((e) => e[0] === "getfail"), 5000, "getfail");
      await sleep(50);
      out.checks.unsyncedAfterFail = S.adj.unsynced;
      out.checks.appliedWhileUnsynced = W.applied;
      out.checks.meterWhileUnsynced = document.querySelector('.adjust-row[data-item="size"] .meter').getAttribute("aria-valuetext");
      btn("finish").click();                             // 맞추지 못한 동안 [다 했어요]는 나가지 않음
      btn("step:size:+").click();                        // 조절도 받지 않음
      await sleep(300);
      out.checks.finishWhileUnsynced = __ev.some((e) => e[0] === "finish");
      out.checks.postsWhileUnsynced = __ev.slice(mark).filter((e) => e[0] === "post").length;
      await until(() => !S.adj.unsynced && __ev.some((e) => e[0] === "get"), 8000, "다시 읽기 성공");
      await idle();
      out.checks.unsyncedAtEnd = S.adj.unsynced;
      btn("finish").click();
    } else if (P.scenario === "superseded") {
      btn("step:size:+").click();
    } else if (P.scenario === "assetRapid") {
      const b = btn("step:brightness:+");
      for (let i = 0; i < 4; i++) { pd(b); await sleep(30); pu(b); await sleep(40); }
    } else if (P.scenario === "form") {
      btn("cat:form:1").click();
      await sleep(0); afterPress();
    }
    if (P.scenario !== "finish" && P.scenario !== "unsynced") await idle();
    else await until(() => __ev.some((e) => e[0] === "finish"), 10000, "finish");
    await sleep(P.afterMs || 900);                      // 조절이 멈춘 뒤 견본 다시 그리기까지
    out.checks.ms = Math.round(performance.now() - t0);
    out.checks.sameAdjust = document.querySelector("#stage .adjust") === keep.adjust;
    out.checks.sameSlot = document.querySelector(".live-slot") === keep.slot;
    out.checks.samePreview = document.querySelector(".adjust-preview") === keep.preview;
    out.checks.samePlus = btn("step:size:+") === keep.plus;
    out.checks.plusDisabled = !!(btn("step:size:+") && btn("step:size:+").disabled);
    out.checks.applied = W.applied;
    out.checks.asset = W.asset;
    out.checks.viewItems = S.view && S.view.current && S.view.current.items;
    out.checks.meterSize = (() => { const m = document.querySelector('.adjust-row[data-item="size"] .meter'); return m && m.getAttribute("aria-valuetext"); })();
    out.checks.meterBrightness = (() => { const m = document.querySelector('.adjust-row[data-item="brightness"] .meter'); return m && m.getAttribute("aria-valuetext"); })();
    out.ev = __ev.slice(mark);
  } catch (e) { out.errors.push(String(e && e.stack || e)); out.ev = __ev.slice(); }
  out.toasts = __toasts;
  await fetch("/result", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(out) });
})();
</script></body></html>"""


class _Site:
    def __init__(self):
        self.result, self.got = None, threading.Event()
        site = self
        files = {"/h/index.html": (HARNESS.encode(), "text/html; charset=utf-8"),
                 "/h/stage.js": ((WEB / "stage.js").read_bytes(), "text/javascript; charset=utf-8"),
                 "/fake/index.html": (FAKE_UNITY.encode(), "text/html; charset=utf-8"),
                 "/h/asset.glb": (b"glTF-synthetic", "model/gltf-binary")}

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body=b"", ctype="text/plain"):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                path = self.path.split("?", 1)[0].split("#", 1)[0]
                if path in files:
                    return self._send(200, *files[path])
                self._send(404)

            def do_POST(self):
                data = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if self.path == "/result":
                    site.result = json.loads(data)
                    site.got.set()
                self._send(200, b"{}", "application/json")

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def run(scenario: str, **params) -> dict:
    site = _Site()
    prof = tempfile.mkdtemp(prefix="ifs-g88-ui-")
    p = {"sid": SID, "scenario": scenario, **params}
    url = f"{site.base}/h/index.html#" + json.dumps(p).replace(" ", "")
    proc = subprocess.Popen([CHROME, "--headless=new", f"--user-data-dir={prof}", "--no-first-run", "--no-default-browser-check",
                             "--disable-extensions", "--disable-background-networking", "--disable-component-update",
                             "--disable-sync", "--window-size=1024,900", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        assert site.got.wait(60), "하네스가 결과를 보내지 않음"
        r = site.result
        assert not r["errors"], r["errors"]
        return r
    finally:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
        else:
            proc.kill()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        site.close()
        shutil.rmtree(prof, ignore_errors=True)


def canon(ov: dict) -> str:
    return json.dumps([list(kv) for kv in sorted(ov.items())], separators=(",", ":"), ensure_ascii=False)


def posts(r, kind="post"):
    return [json.loads(e[1]) for e in r["ev"] if e[0] == kind]


def test_hold_repeats_previews_before_response_and_stops_at_end():
    # 서버가 느려도(250 ms) 누르는 순간 미리보기가 바뀌고, 길게 누르면 범위 끝(0.8)까지 이어서, 요청은 한 줄로 순번대로
    r = run("hold", delay=250, holdMs=1500)
    c = r["checks"]
    assert c["appliedRightAfterPress"] == canon({"layout.size": 0.6}) and c["responsesAtPress"] == 0   # 서버 응답(250 ms) 전
    ps = posts(r)
    assert [p["value"] for p in ps] == [0.6, 0.7, 0.8]                           # 0.5 → 끝 0.8에서 멈춤(넘는 요청 없음)
    assert len({p["holdId"] for p in ps}) == 1 and [p["holdStep"] for p in ps] == [0, 1, 2]
    assert [p["seq"] for p in ps] == sorted(p["seq"] for p in ps) and len({p["client"] for p in ps}) == 1
    # 직렬: k번째 응답이 온 뒤에야 k+1번째 요청
    kinds = [e[0] for e in r["ev"] if e[0] in ("post", "resp")]
    assert kinds == ["post", "resp"] * 3
    # 미리보기는 각 값을 그 값의 서버 응답보다 먼저 얹었다
    order = [(e[0], json.loads(e[1]).get("value") if e[0] in ("post", "resp") else e[1]) for e in r["ev"] if e[0] in ("apply", "resp")]
    for v in (0.6, 0.7, 0.8):
        ia = order.index(("apply", json.dumps({"layout.size": v}, separators=(",", ":"))))   # 가짜 다리는 JSON.stringify로 적음
        ir = order.index(("resp", v))
        assert ia < ir, (v, order)
    assert c["applied"] == canon({"layout.size": 0.8}) and c["viewItems"]["size"] == 0.8
    assert c["meterSize"] == "7 / 7" and c["plusDisabled"] is True
    # 화면 전체·미리보기 자리·단계 단추를 다시 만들지 않음
    assert c["sameAdjust"] and c["sameSlot"] and c["samePreview"] and c["samePlus"]
    # 견본은 조절이 멈춘 뒤 한 번만 다시 찍음(누르는 동안 0)
    caps = [i for i, e in enumerate(r["ev"]) if e[0] == "capture"]
    last_resp = max(i for i, e in enumerate(r["ev"]) if e[0] == "resp")
    assert caps and min(caps) > last_resp


def test_server_rejects_mid_hold_rolls_back_to_server_value():
    # 0.7을 서버가 거부 → 남은 요청을 버리고 누름을 멈추고 서버 값(0.6)으로 되돌림
    r = run("reject", delay=120, holdMs=1500, reject=[0.7])
    c = r["checks"]
    ps = posts(r)
    assert [p["value"] for p in ps] == [0.6, 0.7]                                # 0.8은 보내지 않음
    assert c["viewItems"]["size"] == 0.6 and c["applied"] == canon({"layout.size": 0.6})
    assert c["meterSize"] == "5 / 7" and c["plusDisabled"] is False
    assert r["toasts"] == ["거부(합성)"]                                          # 서버 오류 글을 전과 같이 알림(새 문구 없음)
    assert c["samePreview"] and c["sameSlot"]                                    # 조절 칸만 다시 그림, 미리보기 자리는 그대로


def test_server_returns_other_value_wins():
    # 낭독기 click(detail 0) 한 번 = 한 걸음. 서버가 다른 값을 돌려주면 그 값이 화면·미리보기의 최종 값
    r = run("remap", delay=80, remap={"0.625": 0.75})
    c = r["checks"]
    assert c["appliedRightAfterPress"] == canon({"material.brightness": 0.625}) and c["responsesAtPress"] == 0
    assert [p["value"] for p in posts(r)] == [0.625]
    assert c["viewItems"]["brightness"] == 0.75 and c["applied"] == canon({"material.brightness": 0.75})
    assert c["meterBrightness"] == "7 / 9"


def test_keyboard_space_hold_repeats_with_one_hold_id():
    r = run("keyboard", delay=30, holdMs=800)
    ps = posts(r)
    # 400 ms 뒤 160 ms마다: 0, 400, 560, 720 ms → 4걸음(타이머 흔들림 허용 3–5)
    assert 3 <= len(ps) <= 5, ps
    assert len({p["holdId"] for p in ps}) == 1 and [p["holdStep"] for p in ps] == list(range(len(ps)))
    assert [p["value"] for p in ps] == [0.625, 0.75, 0.875, 1.0][:len(ps)]
    assert r["checks"]["sameAdjust"] and r["checks"]["samePreview"]


def test_finish_waits_for_pending_adjust_records():
    r = run("finish", delay=200, holdMs=700)
    kinds = [e[0] for e in r["ev"] if e[0] in ("post", "resp", "finish")]
    assert kinds.count("post") >= 3
    assert kinds[-1] == "finish" and kinds[-2] == "resp"                         # 마지막 조절 응답 뒤에 끝내기


def test_form_click_waits_for_server_and_keeps_preview():
    r = run("form", delay=150)
    c = r["checks"]
    assert c["appliedRightAfterPress"] == canon({})                              # 형태는 서버가 정한 덮어쓰기를 받은 뒤 얹음
    assert c["applied"] == canon({"form.type": "shell"})
    assert c["samePreview"] and c["sameSlot"] and c["sameAdjust"]                # 미리보기 자리 그대로(조절 칸만 다시 그림)
    assert c["samePlus"] is False                                                 # 조절 칸(단추들)은 새로 그렸다


# ── CP23-8 ───────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("scenario", ["moveout", "blur", "hidden", "cancel"])
def test_hold_stops_on_leave_blur_hidden_cancel(scenario):
    """누른 채 단추 밖으로 나감(다시 들어와도 이어 가지 않음)·창 blur·문서 숨김·pointercancel → 그 자리에서 멈춤(한 걸음만)."""
    r = run(scenario, delay=20, holdMs=900)
    ps = posts(r)
    assert [p["value"] for p in ps] == [0.6], (scenario, ps)
    assert r["checks"]["viewItems"]["size"] == 0.6


@pytest.mark.parametrize("scenario", ["touch1", "enter1", "at1"])
def test_single_press_is_exactly_one_step(scenario):
    """터치(뒤따르는 click detail 1 포함)·Enter 짧게·낭독기 click(detail 0) → 정확히 한 걸음."""
    r = run(scenario, delay=20)
    assert [p["value"] for p in posts(r)] == [0.6], scenario
    assert r["checks"]["applied"] == canon({"layout.size": 0.6})


def test_request_and_resync_fail_blocks_finish_until_resynced():
    r = run("unsynced", delay=20, reject=[0.6], failGet=2)
    c = r["checks"]
    assert c["unsyncedAfterFail"] is True
    assert c["appliedWhileUnsynced"] == canon({}) and c["meterWhileUnsynced"] == "4 / 7"   # 마지막 서버 확인 값(0.5)으로 되돌림
    assert c["finishWhileUnsynced"] is False and c["postsWhileUnsynced"] == 1               # 확정·조절 모두 나가지 않음
    assert c["unsyncedAtEnd"] is False
    kinds = [e[0] for e in r["ev"] if e[0] in ("post", "reject", "getfail", "get", "finish")]
    assert kinds == ["post", "reject", "getfail", "getfail", "get", "finish"]
    assert r["toasts"] == ["거부(합성)"]                                                     # 새 글자 없음(처음 오류 한 번)
    fin = [json.loads(e[1]) for e in r["ev"] if e[0] == "finish"][0]
    assert fin == {"inputMode": "press_repeat", "holdDelayMs": 400, "holdIntervalMs": 160}


def test_rejected_as_other_client_rereads_server_state():
    """다른 탭이 이어받아 서버가 이 화면의 요청을 거부(409) → 서버 상태를 다시 읽어 화면·미리보기를 맞춤."""
    r = run("superseded", delay=20, superseded=True)
    kinds = [e[0] for e in r["ev"] if e[0] in ("post", "reject", "get")]
    assert kinds == ["post", "reject", "get"]
    c = r["checks"]
    assert c["viewItems"]["size"] == 0.5 and c["applied"] == canon({}) and c["meterSize"] == "4 / 7"
    assert r["toasts"] == []                                                     # 이 경우 참여자 화면에 알림 없음(조용히 맞춤)


def test_other_rejection_still_toasts():
    """다른 거부(값·순서 오류)는 전처럼 서버 글을 기존 toast로 알린다 — 이어받음 거부만 조용히."""
    r = run("superseded", delay=20, rejectAll=True)
    assert r["toasts"] == ["거부(합성)"] and r["checks"]["viewItems"]["size"] == 0.5


def test_generated_mesh_rapid_steps_keep_g81_order_and_last_server_value():
    """생성 메시가 얹힌 조절 화면에서 빠른 걸음 4번: 걸음 동안 GLB를 다시 얹지 않고 덮어쓰기만, 마지막 값 = 서버 값.
    조절이 멈춘 뒤 견본을 찍고 되돌릴 때는 지금 덮어쓰기를 먼저 얹은 뒤 GLB를 씌운다(G81 순서)."""
    r = run("assetRapid", delay=150, asset=True, afterMs=1200)
    c = r["checks"]
    ps = posts(r)
    assert [p["value"] for p in ps] == [0.625, 0.75, 0.875, 1.0]
    final = {"material.brightness": 1}                                                   # JS는 1.0을 1로 적음
    assert c["applied"] == canon(final) and c["viewItems"]["brightness"] == 1.0 and c["asset"] == "a" * 64
    last_resp = max(i for i, e in enumerate(r["ev"]) if e[0] == "resp")
    assert not [e for e in r["ev"][:last_resp] if e[0] == "asset"]                         # 걸음 동안 GLB 호출 없음
    assets = [i for i, e in enumerate(r["ev"]) if e[0] == "asset"]
    assert assets and r["ev"][assets[-1]] == ["asset", "a" * 64]                             # 끝에 GLB가 다시 얹혀 있음
    prev_apply = [e for e in r["ev"][:assets[-1]] if e[0] == "apply"][-1]
    assert prev_apply[1] == json.dumps(final, separators=(",", ":"))                         # 그 직전 덮어쓰기 = 마지막 서버 값
