"""G90 실제 흐름 점검: 그림을 고른 뒤 물체를 만드는 동안의 화면과, 만든 물체를 골라 확정한 기록(합성 대사만).

run-g82-end-to-end/run_g82_e2e.py의 면담·헤드리스 Chrome 도우미를 그대로 쓴다. 실험 설정 사본(로그·생성 산출물 폴더만 저장소 밖 임시
위치, 생성기·미리보기 경로는 절대 경로)으로 서버를 따로 띄운 뒤 돌린다.
  1) HTTP로 면담(합성 문장) → 참여자 화면 [다음으로] → [맞는 게 없어요] → 그림 고르기 → 맨 앞 그림 [이걸로 할게요]
  2) 물체를 만드는 동안: 화면 글·단추(data-fkey)를 적고 찍는다(긴 대기 문구가 줄을 넘치지 않는지 사진으로 본다)
  3) C1: 기다려서 만든 물체가 든 후보 화면의 글을 적고 그 물체 [이걸로 할게요] → 조절 화면(현재 물체가 만든 물체인지) → [다 고쳤어요]
     C2: 대기 화면에서 [기다리지 않고 넘어갈게요] → 조절 화면 → [다 고쳤어요](기록 skip phase mesh·reason skipped_mesh)
  4) selection.json의 form.asset·sources["form.type"]·generation.pickConfirm, 세션 폴더의 GLB sha256을 results.json에
  python run_g90_e2e.py --base http://127.0.0.1:8012 --logs <서버 log_dir> --gen-out <assets_dir> [--out <폴더>] [--tag 1]
외부로 나가는 요청 없음(127.0.0.1만). 외부 패키지: websockets.
"""
import argparse
import asyncio
import base64
import hashlib
import json
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

import websockets

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "run-g82-end-to-end"))
from run_g82_e2e import HELPERS, REPO, api, interview, privacy_check, scrub  # noqa: E402

CASES = [{"id": "C1", "text": "엉킨 실타래 같아요. 가슴 앞에 있어요."},
         {"id": "C2", "text": "엉킨 실타래 같아요. 가슴 앞에 있어요.", "skip": True}]
EXTRA = r"""
window.__g90 = {
  buttons() { return [...document.querySelectorAll("#stage button")].map((b) => ({ fkey: b.dataset.fkey || null, text: b.textContent })); },
  msgs() { return [...document.querySelectorAll("#stage .msg")].map((m) => m.textContent); },
  current() { const v = window.ifsStage._state.view || {}; return { currentAsset: v.currentAsset || null, formAsset: v.formAsset || null,
                afterNone: v.afterNone || null, stage: v.stage }; },
}; true
"""


async def run(a):
    out = Path(a.out)
    shots = out / "shots"
    shots.mkdir(parents=True, exist_ok=True)
    logs = Path(a.logs)
    roots = [(logs, "<logs>"), (Path(a.gen_out), "<gen3d-out>"), (REPO, "<repo>")]
    prof = tempfile.mkdtemp(prefix="ifs-g90-cdp-")
    W, H = 1280, 1100
    proc = subprocess.Popen([a.chrome, "--headless=new", f"--remote-debugging-port={a.cdp_port}", f"--user-data-dir={prof}",
                             f"--window-size={W},{H}", "--no-first-run", "--no-default-browser-check", "--disable-extensions",
                             "--disable-background-networking", "--disable-component-update", "--disable-sync", "about:blank"])
    results = {"run": {"base": a.base, "tag": a.tag, "startedAt": time.strftime("%Y-%m-%dT%H:%M:%S")}, "cases": {}}
    try:
        targets = None
        for _ in range(400):
            try:
                targets = json.load(urllib.request.urlopen(f"http://127.0.0.1:{a.cdp_port}/json"))
                if any(t.get("type") == "page" for t in targets):
                    break
            except OSError:
                pass
            await asyncio.sleep(0.05)
        page = next(t for t in targets if t.get("type") == "page")
        async with websockets.connect(page["webSocketDebuggerUrl"], max_size=512 * 1024 * 1024) as ws:
            seq, waiting, console = [0], {}, []

            async def reader():
                async for msg in ws:
                    m = json.loads(msg)
                    if "id" in m and m["id"] in waiting:
                        waiting.pop(m["id"]).set_result(m)
                    elif m.get("method") == "Runtime.exceptionThrown":
                        d = m["params"]["exceptionDetails"]
                        console.append(str((d.get("exception") or {}).get("description", d.get("text")))[:300])

            async def call(method, params=None, timeout=900):
                seq[0] += 1
                fut = asyncio.get_running_loop().create_future()
                waiting[seq[0]] = fut
                await ws.send(json.dumps({"id": seq[0], "method": method, "params": params or {}}))
                r = await asyncio.wait_for(fut, timeout)
                if "error" in r:
                    raise RuntimeError(f"{method}: {r['error']}")
                return r["result"]

            async def ev(expr, timeout=900):
                r = await call("Runtime.evaluate", {"expression": expr, "awaitPromise": True, "returnByValue": True}, timeout)
                if "exceptionDetails" in r:
                    d = r["exceptionDetails"]
                    raise RuntimeError((d.get("exception") or {}).get("description") or d.get("text"))
                return r["result"].get("value")

            async def shot(name, r, sid):
                await ev("__g82.scrollTop()")
                await asyncio.sleep(1.0)
                d = await call("Page.captureScreenshot", {"format": "png"})
                (shots / f"{name}.png").write_bytes(base64.b64decode(d["data"]))
                r["privacy"][name] = privacy_check(await ev("__g82.pageText()"), sid, roots)
                return f"shots/{name}.png"

            task = asyncio.create_task(reader())
            await call("Runtime.enable")
            await call("Page.enable")
            await call("Emulation.setDeviceMetricsOverride", {"width": W, "height": H, "deviceScaleFactor": 1, "mobile": False})
            for case in CASES:
                cid, text = case["id"], case["text"]
                sid = f"SYN-G90-{cid}-{a.tag}"
                r = {"id": cid, "text": text, "sessionId": sid, "screens": {}, "privacy": {}, "shots": {}, "timings": {}}
                t0 = time.time()
                try:
                    r["interview"] = interview(a.base, sid, text)
                    await call("Page.navigate", {"url": f"{a.base}/?sid={sid}&view=participant"})
                    await ev("(async()=>{while(!window.ifsStage) await new Promise(r=>setTimeout(r,50)); return true;})()", 60)
                    await asyncio.sleep(1.0)
                    await ev(HELPERS)
                    await ev(EXTRA)
                    st = await ev("__g82.next()")
                    r["screens"]["candidates"] = {"stage": st["stage"], "msgs": await ev("__g90.msgs()")}
                    await ev("__g82.clickNone()")
                    await asyncio.sleep(2.0)
                    if (await ev("__g82.stage()")) == "generating":
                        r["screens"]["imageWait"] = {"msgs": await ev("__g90.msgs()"), "buttons": await ev("__g90.buttons()")}
                        r["shots"]["imageWait"] = await shot(f"{cid}_a_image_wait", r, sid)
                        st = await ev("__g82.waitLeave('generating', 600000)", 700)
                    else:
                        st = await ev("__g82.settle()")
                    if st["stage"] != "picking":
                        raise RuntimeError(f"그림 고르기 화면이 아님: {st['stage']} {st.get('afterNone')}")
                    r["shots"]["picking"] = await shot(f"{cid}_b_picking", r, sid)
                    first = st["imagePick"]["images"][0]["position"]
                    t_pick = time.time()
                    await ev(f"__g82.clickFkey('img:{first}')")
                    await asyncio.sleep(2.0)
                    if (await ev("__g82.stage()")) == "generating":
                        r["screens"]["meshWait"] = {"msgs": await ev("__g90.msgs()"), "buttons": await ev("__g90.buttons()"),
                                                    "afterNone": (await ev("__g90.current()"))["afterNone"]}
                        r["shots"]["meshWait"] = await shot(f"{cid}_c_mesh_wait", r, sid)
                        if case.get("skip"):
                            # 연구 책임자 결정: 단추가 있다 — 누르면 그 물체는 쓰지 않고 조절로
                            await ev("__g82.clickFkey('none-gen-skip')")
                            st = await ev("__g82.waitStage(['adjusting'], 60000)", 90)
                            st = await ev("__g82.settle()")
                            r["screens"]["afterSkip"] = {"stage": st["stage"], "msgs": await ev("__g90.msgs()")}
                            r["shots"]["afterSkip"] = await shot(f"{cid}_d_after_skip_adjusting", r, sid)
                        else:
                            st = await ev("__g82.waitLeave('generating', 600000)", 700)
                    else:
                        st = await ev("__g82.settle()")
                    r["timings"]["pickToNextS"] = round(time.time() - t_pick, 1)
                    gen = [c for c in st["candidates"] if c["afterNone"]]
                    if case.get("skip"):
                        r["result"] = f"skipped_during_mesh:{st['stage']}"
                    elif st["stage"] == "selecting" and gen:
                        r["screens"]["meshReady"] = {"msgs": await ev("__g90.msgs()")}
                        r["shots"]["meshReady"] = await shot(f"{cid}_d_mesh_ready", r, sid)
                        await ev(f"__g82.clickFkey('cand:{gen[0]['id']}')")
                        await ev("__g82.waitStage(['adjusting'], 60000)", 90)
                        await ev("__g82.settle()")
                        cur = await ev("__g90.current()")
                        r["screens"]["adjusting"] = {"msgs": await ev("__g90.msgs()"), "currentAsset": cur["currentAsset"],
                                                     "formAsset": cur["formAsset"], "generatedCandidateId": gen[0]["id"]}
                        r["shots"]["adjusting"] = await shot(f"{cid}_e_adjusting", r, sid)
                        r["result"] = "generated_chosen"
                    else:
                        r["screens"]["afterMesh"] = {"stage": st["stage"], "msgs": await ev("__g90.msgs()")}
                        r["shots"]["afterMesh"] = await shot(f"{cid}_d_after_mesh_{st['stage']}", r, sid)
                        r["result"] = f"mesh_not_shown:{st['stage']}"
                    if (await ev("__g82.stage()")) == "adjusting":
                        await ev("(()=>{const b=document.querySelector('button[data-fkey=\"finish\"]'); if(b) b.click(); return !!b;})()")
                        st = await ev("__g82.waitStage(['premeasure','done'], 30000)", 60)
                        r["endStage"] = st["stage"]
                except Exception as ex:  # noqa: BLE001
                    r["error"] = str(ex)[:800]
                    try:
                        r["shots"]["error"] = await shot(f"{cid}_x_error", r, sid)
                    except Exception:  # noqa: BLE001
                        pass
                r["timings"]["caseTotalS"] = round(time.time() - t0, 1)
                r["console"] = list(console)
                selp = logs / "selection" / sid / "selection.json"
                if selp.exists():
                    sel = json.loads(selp.read_text(encoding="utf-8"))
                    fa = (sel.get("form") or {}).get("asset")
                    glb_ok = None
                    if fa and fa.get("glb"):
                        p = selp.parent / fa["glb"]
                        glb_ok = p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest() == fa["glbSha256"]
                    an = (sel.get("generation") or {}).get("afterNone") or {}
                    r["record"] = scrub({"formatVersion": sel.get("formatVersion"),
                                         "protocolVersion": (sel.get("protocol") or {}).get("protocolVersion"),
                                         "formTypeSource": (sel.get("sources") or {}).get("form.type"),
                                         "formAsset": fa, "glbFileMatches": glb_ok, "selection": sel.get("selection"),
                                         "runnerReady": sel.get("runnerReady"),
                                         "afterNone": {k: an.get(k) for k in ("status", "chosen", "seed", "candidateId",
                                                                              "participantSkippedWait", "promptRoute")},
                                         "imagePick": {k: (an.get("imagePick") or {}).get(k) for k in
                                                       ("outcome", "pickedPosition", "pickedSeed", "seconds")},
                                         "meshSeconds": an.get("seconds"),
                                         "pickConfirm": (sel.get("generation") or {}).get("pickConfirm")}, roots)
                results["cases"][cid] = r
                (out / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
                print(json.dumps({k: r.get(k) for k in ("result", "error", "timings")}, ensure_ascii=False), flush=True)
            task.cancel()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        results["run"]["endedAt"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        (out / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8012")
    ap.add_argument("--logs", required=True)
    ap.add_argument("--gen-out", required=True)
    ap.add_argument("--out", default=str(HERE))
    ap.add_argument("--chrome", default=r"C:\Program Files\Google\Chrome\Application\chrome.exe")
    ap.add_argument("--cdp-port", type=int, default=9352)
    ap.add_argument("--tag", default="1")
    asyncio.run(run(ap.parse_args()))


if __name__ == "__main__":
    main()
