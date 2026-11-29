// 면담 뒤 데스크톱 단계 — 4 후보 선택 · 5 조절 · 6 사전 측정 (D5, 결정 G10·G13·G22·G23, G31·G34).
// G34: 구별되는 후보가 하나뿐이면 서버가 선택 단계를 건너뛰고 바로 adjusting으로 준다(후보 1개 화면은 없음).
// G31: 조절 항목은 서버가 준 순서(값 표 adjustItems.order, 색이 맨 앞) 그대로 그린다.
// 외부 라이브러리·CDN·글꼴 없음(원칙 5). 문구는 서버가 shared/protocol/selection_protocol.v0.json에서 준 것만 쓴다(모두 초안).
// 미리보기 어댑터: preview.mode = webgl(같은 출처 Unity WebGL 빌드, G12) | image(서버가 Unity 미리보기 플레이어로 그린 PNG, G25)
//                 | none(속성 요약 글). mode는 세션마다 서버가 정한다. webgl이 안 되면 이 화면이 서버에 알리고(POST …/preview/client)
//                 서버가 그 세션을 image(예비 플레이어가 없으면 none)로 내린 뷰를 돌려준다. 실제로 쓴 방식도 같은 곳에 알린다.
"use strict";

(function () {
  const S = { cfg: null, view: null, sid: null, imgSeq: 0, busy: false, answers: {}, reported: new Set(),
              drawnStage: null, focusKey: null, samples: new Map(), lastThumb: {}, thumbGen: 0, formThumbs: null };

  // G88: 조절 화면 바로 반영. 단계 단추(+/−)는 누르는 순간 화면의 값과 미리보기를 먼저 바꾸고(낙관적 갱신), 서버 기록은 뒤에서
  // 한 줄(직렬 큐)로 보낸다. 큐가 비면 마지막 서버 응답을 기준으로 화면·미리보기를 맞춘다(서버가 거부하거나 다른 값이면 서버 값으로).
  // 길게 누르면 HOLD_DELAY_MS 뒤 HOLD_INTERVAL_MS마다 한 걸음씩(포인터·터치·키보드 Enter/Space), 떼거나 범위 끝이면 멈춘다.
  // 걸음마다 서버 사건 하나(전과 같음) + 누름 묶음 holdId·차례 holdStep(선택 필드). 순번 seq·client로 서버가 옛 요청을 거른다.
  // 색·형태·움직임은 서버가 덮어쓰기를 정하므로(고리의 말한 자리 등) 응답을 받은 뒤 바꾸되, 화면 전체가 아니라 조절 칸만 다시 그리고
  // 미리보기(iframe·메시)는 다시 적재하지 않는다. 형태 견본은 조절이 멈춘 뒤(THUMB_IDLE_MS)에만 다시 찍는다.
  const HOLD_DELAY_MS = 400, HOLD_INTERVAL_MS = 160, THUMB_IDLE_MS = 600;
  const token = () => {
    const a = new Uint8Array(6);
    (window.crypto || window.msCrypto).getRandomValues(a);
    return [...a].map((x) => x.toString(36).padStart(2, "0")).join("").slice(0, 10);
  };
  S.adj = { q: [], inflight: false, client: token(), seq: 0, presses: 0, holds: 0, stoppers: new Set(), server: null,
            rebuild: false, closing: false, last: 0, waiters: [], unsynced: false, resyncTry: 0, errored: false, uiSent: false };
  // CP23-7: 이 조절 방식(누르는 순간 + 길게 누르면 반복)을 쓴 세션이라고 서버 기록에 남길 값(adjustments.inputMode·holdTiming)
  const INPUT_MODE = { inputMode: "press_repeat", holdDelayMs: HOLD_DELAY_MS, holdIntervalMs: HOLD_INTERVAL_MS };

  // G44 화면 표현 설정(기록과 무관).
  // 형태 버튼: 낱말·번호 대신 Unity가 그린 견본(지금 상태에서 형태만 바꾼 정지 그림). 글 요약(none)에서는 번호 그대로.
  // 움직임 버튼: 정지 그림으로는 구별되지 않으므로, 버튼에 초점이 가거나 마우스가 머물면(DWELL_MS) 본 미리보기에서 그 움직임을
  //   재생하고 떠나면 되돌린다(WebGL만). 이렇게 본 것은 조절 기록에 남지 않는다(누른 것만 기록) → ⚠ 사람이 정할 것. 끄려면 false.
  //   화살표·물결 같은 기호는 방향·성질을 시스템이 해석해 내미는 것이라 쓰지 않았다(docs/validation/ui/README.md).
  const MOTION_PREVIEW_ON_DWELL = true;
  const DWELL_MS = 350;
  const THUMB_W = 128, THUMB_H = 96;      // 견본 캡처 크기(화면에는 64×48로, 고해상도 화면 대비 2배)
  const reducedMotion = () => !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);

  async function ensureConfig() {
    if (S.cfg) return S.cfg;
    S.cfg = await api("GET", "/api/selection/config");
    return S.cfg;
  }

  function phrase(id) { return (S.cfg && S.cfg.phrases[id]) || ""; }

  // 덮어쓰기 비교용 정규형(키 정렬, 수치는 소수 6자리). Unity가 돌려준 overrides와 요청한 것을 대조한다.
  function canon(ov) {
    const o = ov || {};
    return JSON.stringify(Object.keys(o).sort().map((k) => [k, typeof o[k] === "number" ? Math.round(o[k] * 1e6) / 1e6 : o[k]]));
  }

  // ── 서버에 미리보기 결과 알리기 ─────────────────────────────────────────────
  // shown: 이 단계에서 이 방식으로 실제로 그렸음(단계·방식마다 한 번). fallback: 이 방식으로 그리지 못함 → 서버가 내린 뷰로 다시 그림.
  function reportShown(mode, stage, webgl) {
    const key = `${S.sid}:${stage}:${mode}`;
    if (!S.sid || S.reported.has(key)) return;
    S.reported.add(key);
    api("POST", `/api/sessions/${S.sid}/preview/client`, { event: "shown", mode, stage, webgl: webgl || null })
      .catch((e) => console.warn("[preview] shown 알림 실패", e));
  }

  async function reportFallback(mode, reason) {
    console.warn(`[preview] ${mode} 실패 → 서버에 알림: ${reason}`);
    try {
      S.view = await api("POST", `/api/sessions/${S.sid}/preview/client`,
        { event: "fallback", mode, stage: S.view && S.view.stage, reason: String(reason).slice(0, 300) });
    } catch (e) {
      // 서버에도 못 알리면 이 화면에서만 글 요약으로 그린다(서버 기록은 남지 않음 → 화면에 경고)
      console.error("[preview] fallback 알림 실패", e);
      if (S.view && S.view.preview) S.view.preview = { ...S.view.preview, mode: "none", reason: `${mode} 실패, 서버 알림 실패: ${reason}` };
    }
    draw();
  }

  // G62: 생성 형태 GLB 하나를 그리지 못함(WebGL 전체 실패와 구분)
  class AssetError extends Error {}

  // ── 미리보기 어댑터 ────────────────────────────────────────────────────────
  const Preview = {
    mode() { return (S.view && S.view.preview && S.view.preview.mode) || "none"; },

    // target = 후보 id 또는 "current". summary = 서버가 준 속성 요약(none 모드). overrides = 그 그림의 덮어쓰기.
    // asset(G62) = 생성 형태 후보의 {assetId, glbSha256, glbUrl}: 그 GLB 메시로 그린다(색·재질은 스펙 값). 서버가 none 모드에서는
    // 생성 후보를 내지 않으므로 절차 메시 모습·글 요약으로 생성 후보를 보이는 일은 없다. image는 서버가 GLB로 그린 PNG.
    node(target, summary, overrides, asset) {
      const m = this.mode();
      const stage = S.view.stage;
      if (m === "webgl") return target === "current" ? WebGL.liveSlot(overrides, asset) : WebGL.candidateNode(target, overrides, asset);
      if (m === "image") {
        const img = el("img", { class: "preview-img", alt: "", "data-target": target, "data-mode": "image",
                                src: `/api/sessions/${S.sid}/preview/${target}.png?v=${++S.imgSeq}` });
        const box = el("div", { class: `preview is-loading${target === "current" ? " live-slot-image" : ""}`, "aria-busy": "true" }, img);
        img.addEventListener("load", () => { box.classList.remove("is-loading"); box.removeAttribute("aria-busy"); reportShown("image", stage); });
        img.addEventListener("error", () => refresh(true));   // 플레이어가 죽으면 서버가 이 세션을 none으로 내림 → 다시 그림
        return box;
      }
      reportShown("none", stage);
      return el("div", { class: "preview text", "data-mode": "none" }, el("ul", {}, ...(summary || []).map((s) => el("li", {}, s))));
    },
  };

  // WebGL: Unity WebGL 빌드(window.ifsPreview)를 같은 출처 iframe 하나로 띄운다.
  // - iframe은 세션마다 한 번 만들어 document.body 아래 host에 고정한다. 화면을 다시 그려도(#stage.replaceChildren) 옮기지 않는다
  //   (문서에서 빠졌다 들어온 iframe은 브라우저가 새로 로드해 Unity가 처음부터 다시 시작된다).
  //   후보 화면에서는 화면 밖에 두고, 조절 화면에서는 자리(.live-slot) 위에 겹쳐 놓는다.
  // - 모든 Unity 호출은 큐 하나로 차례로 보낸다(SendMessage 응답을 요청과 짝짓는 템플릿 규칙이 겹친 호출에서 엇갈리지 않게).
  //   덮어쓰기 응답은 Unity가 돌려준 overrides를, 캡처 응답은 요청 id를 대조한다. 어긋나거나 시간을 넘기면 실패로 본다.
  // - 실패하면(WebGL2 없음, Unity 시작 실패·시간 초과, 로드·덮어쓰기·캡처 오류, 컨텍스트 잃음) iframe을 닫고 서버에 알린다
  //   → 서버가 이 세션을 image(없으면 none)로 내리고 기록한다.
  // - 후보 칸은 정지 그림이다(setFrozen(true) 뒤 capture, 값 표 구별 규칙 still_preview_motion의 전제). 조절 화면은 움직임을 재생한다.
  // - 준비 단계에서 형태 값마다 한 번씩 작게 그려 셰이더 컴파일 지연을 후보를 보이기 전에 치른다(서버 previewWarmup).
  const WebGL = {
    sid: null, host: null, frame: null, p: null, started: null, failed: null, asset: "", glbCache: new Map(),
    q: Promise.resolve(), seq: 0, applied: null, frozen: null, caps: new Map(), info: null, slot: null, ro: null,
    thumbCache: new Map(), dbg: { thumbJobs: [] },     // dbg: 검증용(서버로 보내지 않음)

    probe() {
      // 이 브라우저가 WebGL2를 만들 수 있는가. 렌더러 문자열(GPU 이름)은 기록용(참여자 식별 정보 아님)
      try {
        const c = document.createElement("canvas");
        const gl = c.getContext("webgl2");
        if (!gl) return { ok: false, reason: "이 브라우저에서 WebGL2를 쓸 수 없음" };
        const dbg = gl.getExtension("WEBGL_debug_renderer_info");
        const out = { ok: true, version: gl.getParameter(gl.VERSION),
                      renderer: dbg ? gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER),
                      vendor: dbg ? gl.getParameter(dbg.UNMASKED_VENDOR_WEBGL) : gl.getParameter(gl.VENDOR) };
        const lose = gl.getExtension("WEBGL_lose_context");
        if (lose) lose.loseContext();
        return out;
      } catch (e) {
        return { ok: false, reason: `WebGL2 확인 중 오류: ${e}` };
      }
    },

    timeout(promise, ms, what) {
      let t;
      return Promise.race([promise, new Promise((_, j) => { t = setTimeout(() => j(new Error(`${what}: ${ms} ms 안에 응답 없음`)), ms); })])
        .finally(() => clearTimeout(t));
    },

    // 큐: 앞 요청이 끝나야 다음 요청을 보낸다. 실패해도 큐는 이어지고(다음 요청은 failed를 보고 바로 거부), 실패 처리는 한 번만.
    enqueue(what, fn) {
      const run = this.q.then(() => {
        if (this.failed) throw new Error(this.failed);
        return this.timeout(fn(), (S.view.preview.webglRequestTimeoutMs || 15000), what);
      });
      this.q = run.catch(() => {});
      return run.catch((e) => { this.fail(`${what}: ${e && e.message ? e.message : JSON.stringify(e)}`); throw e; });
    },

    start() {
      if (this.sid !== S.sid) this.teardown();
      if (this.started) return this.started;
      this.sid = S.sid;
      const pr = this.probe();
      if (!pr.ok) { this.started = Promise.reject(new Error(pr.reason)); this.started.catch(() => {}); this.fail(pr.reason); return this.started; }
      this.info = { renderer: pr.renderer, vendor: pr.vendor, version: pr.version };
      this.host = el("div", { class: "webgl-host parked", "aria-hidden": "true" });
      this.frame = el("iframe", { class: "preview-frame", src: S.view.preview.webglUrl, title: "물체 미리보기", tabindex: "-1" });
      this.host.append(this.frame);
      document.body.append(this.host);
      const t0 = performance.now();
      const ready = new Promise((resolve, reject) => {
        const poll = () => {
          if (this.failed) { reject(new Error(this.failed)); return; }
          const w = this.frame && this.frame.contentWindow;
          if (w && w.ifsPreview) w.ifsPreview.ready.then(() => resolve(w.ifsPreview), reject);
          else setTimeout(poll, 100);
        };
        poll();
      });
      this.started = (async () => {
        const p = await this.timeout(ready, S.view.preview.webglReadyTimeoutMs || 30000, "Unity 준비");
        this.p = p;
        this.info.readyMs = Math.round(performance.now() - t0);
        this.info.graphicsDevice = (p.unityInfo && p.unityInfo.graphicsDevice) || null;
        const sc = await api("GET", `/api/sessions/${S.sid}/scene`);
        await this.enqueue("spec 로드", async () => {
          const r = await p.load(sc.spec);
          if (!r || r.kind !== "load") throw new Error("spec 로드 응답이 아님");
          this.applied = canon({});
        });
        const w0 = performance.now();
        await this.enqueue("멈춤", () => this.setFrozen(true));
        for (const ov of (S.cfg.previewWarmup || [])) {   // 셰이더 미리 컴파일(화면 밖, 기록 안 함)
          await this.enqueue("준비 그리기", async () => { await this.apply(ov); await this.capture("warmup", 64, 48); });
        }
        this.info.warmupMs = Math.round(performance.now() - w0);
        return p;
      })();
      this.started.catch((e) => this.fail(`준비: ${e && e.message ? e.message : e}`));
      return this.started;
    },

    async apply(ov) {
      const want = canon(ov);
      if (this.applied === want) return;
      this.applied = null;                       // 응답을 확인하기 전까지는 무엇이 얹혔는지 모름
      const r = await this.p.applyOverrides(ov || {});
      if (!r || r.kind !== "overrides") throw new Error("덮어쓰기 응답이 아님");
      const got = canon(r.overrides || {});
      if (got !== want) throw new Error(`덮어쓰기 응답이 요청과 다름(요청 ${want}, 응답 ${got})`);
      this.applied = want;
    },

    // G62: Unity에 생성 형태 GLB를 얹거나(asset) 걷는다(null). Unity가 지금 덮어쓰기로 다시 로드한다(덮어쓰기는 그대로).
    // GLB만 실패하면 AssetError — 부른 쪽이 그 후보를 서버에 알려 빼고, WebGL 전체를 실패로 보지 않는다.
    async setAsset(a) {
      const want = a ? a.glbSha256 : "";
      if (this.asset === want) return;
      this.asset = null;                          // 응답을 확인하기 전까지는 무엇이 얹혔는지 모름
      if (!a) {
        const r = await this.p.setFormAsset(null);
        if (!r || r.kind !== "formAsset") throw new Error("생성 형태 걷기 응답이 아님");
        this.asset = "";
        return;
      }
      let b64 = this.glbCache.get(want);
      if (!b64) {
        const res = await fetch(a.glbUrl, { cache: "no-store" });
        if (!res.ok) throw new AssetError(`GLB를 받지 못함(${res.status})`);
        const bytes = new Uint8Array(await res.arrayBuffer());
        let bin = "";
        for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
        b64 = btoa(bin);
        this.glbCache.set(want, b64);
      }
      let r;
      try {
        r = await this.p.setFormAsset({ assetId: a.assetId, glbSha256: a.glbSha256, glbBase64: b64 });
      } catch (e) {
        this.asset = "";                          // Unity는 실패하면 생성 메시를 걷고 절차 메시로 둔다
        throw new AssetError((e && e.message) || JSON.stringify(e));
      }
      if (!r || r.kind !== "formAsset" || !r.formAsset || r.formAsset.status !== "applied")
        throw new AssetError(`생성 형태 응답이 적용이 아님(${r && r.formAsset && r.formAsset.fallbackReason})`);
      this.asset = want;
    },

    // G62: 생성 형태를 그리지 못했다고 서버에 알린다 → 서버가 그 후보를 빼고(사유 기록) 화면을 다시 그린다
    async assetFailed(target, reason) {
      console.warn(`[preview] 생성 형태 ${target} 실패 → 후보에서 뺌: ${reason}`);
      try {
        S.view = await api("POST", `/api/sessions/${S.sid}/preview/client`,
          { event: "asset_failed", mode: "webgl", stage: S.view && S.view.stage, reason: String(reason).slice(0, 300),
            webgl: { candidateId: target } });
      } catch (e) { console.error("[preview] asset_failed 알림 실패", e); }
      draw();
    },

    async setFrozen(on) {
      if (this.frozen === on) return;
      await this.p.setFrozen(on);
      this.frozen = on;
    },

    async capture(target, w = 320, h = 240) {
      const id = `q${++this.seq}-${target}`;
      const r = await this.p.capture({ id, width: w, height: h, background: "scene" });
      if (!r || r.id !== id || !r.png) throw new Error(`캡처 응답 id가 다름(요청 ${id}, 응답 ${r && r.id})`);
      return "data:image/png;base64," + r.png;
    },

    // 후보 칸: 정지 그림. 같은 후보·덮어쓰기는 다시 찍지 않는다(화면을 다시 그려도 Unity를 부르지 않음).
    candidateNode(target, overrides, asset) {
      const img = el("img", { class: "preview-img", alt: "", "data-target": target, "data-mode": "webgl", "data-overrides": canon(overrides),
                              "data-asset": asset ? asset.glbSha256 : "" });
      // 그림이 오기 전에도 같은 크기의 자리를 차지한다(4:3, 화면이 밀리지 않음)
      const holder = el("div", { class: "preview is-loading", "aria-busy": "true" }, img);
      const loaded = () => { holder.classList.remove("is-loading"); holder.removeAttribute("aria-busy"); };
      const key = `${S.sid}|${target}|${canon(overrides)}|${asset ? asset.glbSha256 : ""}`;
      const stage = S.view.stage;
      const shown = () => {
        if ([...document.querySelectorAll('.cand img[data-mode="webgl"]')].every((x) => x.src))
          reportShown("webgl", stage, this.info);
      };
      if (this.caps.has(key)) { img.src = this.caps.get(key); loaded(); setTimeout(shown, 0); return holder; }
      let assetErr = null;
      this.start().then(() => this.enqueue(`후보 캡처 ${target}`, async () => {
        await this.setFrozen(true);
        // G81 찾은 문제 1: Unity는 GLB를 지금 얹힌 덮어쓰기 위에 씌운다(SetFormAssetJson → Reapply(지금 덮어쓰기)). 생성 후보는 그 후보의
        // 덮어쓰기를 먼저 얹고 GLB를 씌운다 — 직전 후보가 안개({"form.type":"mist"})면 GLB가 mist_form으로 거부돼 후보에서 빠졌다.
        // GLB 없는 후보는 전과 같이 GLB를 먼저 걷고 덮어쓰기를 얹는다.
        if (asset) await this.apply(overrides);
        try { await this.setAsset(asset || null); }
        catch (e) { if (e instanceof AssetError && asset) { assetErr = e.message; return; } throw e; }
        if (!asset) await this.apply(overrides);
        const url = await this.capture(target);
        this.caps.set(key, url);
        img.src = url;
        loaded();
        img.dataset.captureSeq = String(this.seq);
        shown();
      })).then(() => { if (assetErr) this.assetFailed(target, assetErr); })
        .catch(() => {});                         // 실패 처리는 enqueue·start의 fail이 한다(서버에 알리고 다시 그림)
      return holder;
    },

    // 조절 화면: 자리만 만들고, 고정된 iframe을 그 위에 겹쳐 놓는다. 움직임을 재생한다(setFrozen(false)).
    liveSlot(overrides, asset) {
      const slot = el("div", { class: "preview live-slot is-loading", "data-mode": "webgl", "data-overrides": canon(overrides), "aria-busy": "true" });
      const stage = S.view.stage;
      // start()를 먼저 부른다: 이 세션의 첫 시작이면 start()가 teardown()으로 slot을 비우므로 slot은 그 뒤에 정한다.
      // (G44에서 고침. 전에는 조절 화면이 첫 화면일 때 — 후보 단계를 건너뛴 세션(G34)이나 ?sid=로 다시 연 경우 — iframe이
      //  화면 밖에 남아 첫 조절을 누르기 전까지 미리보기 자리가 회색 칸이었다.)
      const started = this.start();
      this.slot = slot;
      let assetErr = null;
      started.then(() => this.enqueue("조절 화면 덮어쓰기", async () => {
        await this.setFrozen(false);
        // G81 찾은 문제 1과 같은 순서 문제: 생성 형태가 있으면 이 화면의 덮어쓰기를 먼저 얹은 뒤 GLB를 씌운다(직전 그림이 안개면 mist_form 거부)
        if (asset) await this.apply(overrides);
        try { await this.setAsset(asset || null); }
        catch (e) { if (e instanceof AssetError && asset) { assetErr = e.message; return; } throw e; }
        await this.apply(overrides);
        slot.dataset.applied = canon(overrides);
        slot.classList.remove("is-loading");
        slot.removeAttribute("aria-busy");
        reportShown("webgl", stage, this.info);
      })).then(() => { if (assetErr) this.assetFailed("current", assetErr); })
        .catch(() => {});
      return slot;
    },

    place() {
      if (!this.host) return;
      const slot = this.slot && this.slot.isConnected ? this.slot : null;
      if (!slot || this.failed) { this.host.className = "webgl-host parked"; this.host.style.cssText = ""; return; }
      const r = slot.getBoundingClientRect();
      this.host.className = "webgl-host live";
      // 창 기준 고정(position: fixed). 미리보기 칸이 스크롤을 따라 붙어 있는(sticky) 동안에는 자리가 그대로이고,
      // 칸이 움직일 때만 scroll 이벤트에서 다시 맞춘다(iframe은 옮기지 않음 — 옮기면 Unity가 다시 시작됨).
      this.host.style.cssText = `left:${r.left}px;top:${r.top}px;width:${r.width}px;height:${r.height}px`;
      if (!this.ro) {
        this.ro = new ResizeObserver(() => this.place());
        window.addEventListener("resize", () => this.place());
        window.addEventListener("scroll", () => this.place(), { passive: true });
      }
      this.ro.disconnect();
      this.ro.observe(slot);
      this.ro.observe(document.body);
    },

    // 조절 화면 견본(G44): 지금 상태에서 한 항목만 바꾼 정지 그림을 작게 찍는다. 보이는 미리보기가 다른 형태로 깜빡이지 않게
    // 한 작업 안에서 멈춤 → 값마다 덮어쓰기·캡처 → 지금 상태로 되돌림 → 다시 움직임을 쉬지 않고 이어 한다. Unity 호출(SendMessage)과
    // 응답(dispatchEvent)이 모두 동기라 그 사이에 브라우저가 화면을 그리지 않는다(검증: dbg.thumbJobs[].framesBetween = 0).
    // 찍은 견본은 덮어쓰기별로 기억해 같은 상태에서는 다시 찍지 않는다(형태만 바꾸면 견본 덮어쓰기가 같아 다시 찍지 않음).
    thumbs(samples, w, h) {
      const want = samples.filter((s) => !this.thumbCache.has(canon(s.overrides)));
      if (!want.length) return Promise.resolve();
      const curNow = () => (S.view && S.view.current && S.view.current.overrides) || {};
      const forState = canon(curNow());
      return this.start().then(() => this.enqueue("견본 그리기", async () => {
        // 그사이 다른 값을 눌러 상태가 바뀌었으면 이 견본은 건너뜀(다음 그리기가 새 상태로 다시 부름 — 조절 응답을 늦추지 않게)
        if (canon(curNow()) !== forState) return;
        // G88: 조절 중(누르고 있음·보낼 요청이 남음)이면 건너뜀. 이 작업은 한 번 시작하면 끝까지 화면을 붙잡으므로(50–75 ms) 조절이
        // 멈춘 뒤 큐가 비었을 때 다시 부른다(reconcileAdjust → fillThumbs)
        if (adjPending()) return;
        const cur = curNow();
        const wasFrozen = this.frozen;
        const win = this.frame && this.frame.contentWindow;
        let frames = 0, rafId = 0;
        const tick = () => { frames++; rafId = win.requestAnimationFrame(tick); };
        if (win) rafId = win.requestAnimationFrame(tick);
        const t0 = performance.now();
        await this.setFrozen(true);
        const curAsset = (S.view && S.view.currentAsset) || null;
        if (curAsset) await this.setAsset(null);  // 형태 견본은 각 형태 값의 모습(절차 메시)이다
        for (const s of want) {
          await this.apply(s.overrides);
          this.thumbCache.set(canon(s.overrides), await this.capture("thumb", w, h));
        }
        await this.apply(cur);
        if (curAsset) await this.setAsset(curAsset).catch(() => {});
        if (wasFrozen === false) await this.setFrozen(false);
        if (win) win.cancelAnimationFrame(rafId);
        this.dbg.thumbJobs.push({ n: want.length, ms: Math.round(performance.now() - t0), framesBetween: frames });
      }));
    },

    // 움직임 버튼에 머무는 동안 본 미리보기에서 그 값을 재생(overrides), 떠나면 지금 상태로(null). 기록하지 않는다.
    preview(overrides) {
      if (!this.p || this.failed || !this.slot || !this.slot.isConnected) return;
      const target = overrides || (S.view && S.view.current && S.view.current.overrides) || {};
      this.enqueue("미리 보기", async () => { await this.setFrozen(false); await this.apply(target); }).catch(() => {});
    },

    // G88: 조절 화면의 지금 값을 바로 얹는다(iframe·Unity는 그대로, 덮어쓰기만). 여러 번 불러도 큐에는 한 작업만 두고 그 작업이
    // 돌 때 가장 마지막 값을 얹는다(길게 눌러 값이 빨리 바뀌어도 밀리지 않음). Unity 호출이 동기라 누른 사건 처리 안에서 끝나고
    // 다음 프레임에 보인다. 생성 메시가 있으면 liveSlot과 같은 순서(덮어쓰기 → GLB → 덮어쓰기, G81)로, 같은 GLB면 다시 읽지 않는다.
    live(overrides, asset) {
      if (!this.started || this.failed) return;
      this.liveWant = { ov: overrides || {}, asset: asset || null };
      if (this.liveQueued) return;
      this.liveQueued = true;
      let assetErr = null;
      this.started.then(() => this.enqueue("조절 미리보기", async () => {
        this.liveQueued = false;
        const { ov, asset: a } = this.liveWant;
        await this.setFrozen(false);
        if (a) await this.apply(ov);
        try { await this.setAsset(a); }
        catch (e) { if (e instanceof AssetError && a) { assetErr = e.message; return; } throw e; }
        await this.apply(ov);
        const slot = this.slot;
        if (slot && slot.isConnected) slot.dataset.overrides = slot.dataset.applied = canon(ov);
      })).then(() => { if (assetErr) this.assetFailed("current", assetErr); })
        .catch(() => { this.liveQueued = false; });
    },

    fail(reason) {
      if (this.failed) return;
      this.failed = reason;
      this.closeFrame();
      reportFallback("webgl", reason);
    },

    closeFrame() {
      if (this.ro) this.ro.disconnect();
      if (this.frame) { try { this.frame.src = "about:blank"; } catch (e) { /* 무시 */ } }
      if (this.host) this.host.remove();
      this.host = this.frame = this.p = null;
    },

    teardown() {
      this.closeFrame();
      this.sid = null; this.started = null; this.failed = null; this.q = Promise.resolve();
      this.applied = null; this.frozen = null; this.caps.clear(); this.thumbCache.clear(); this.info = null; this.slot = null;
      this.asset = ""; this.glbCache.clear(); this.liveQueued = false; this.liveWant = null;
    },
  };

  // ── 서버 호출 ─────────────────────────────────────────────────────────────
  // srcBtn: 누른 단추. 기다리는 동안 대기 표시(.is-pending, 0.2초 뒤에만 보임)와 aria-disabled를 붙이고, 다시 그린 뒤에는
  // 같은 자리(data-fkey)로 초점을 돌려준다(키보드로 +를 여러 번 누를 때 매번 처음부터 Tab하지 않게).
  async function call(method, path, body, srcBtn) {
    if (S.busy) return;
    S.busy = true;
    const box = $("#stage");
    box.setAttribute("aria-busy", "true");
    if (srcBtn) {
      srcBtn.classList.add("is-pending");
      srcBtn.setAttribute("aria-disabled", "true");
      if (srcBtn.dataset.fkey) S.focusKey = srcBtn.dataset.fkey;
    }
    try {
      S.view = await api(method, path, body);
      draw();
    } catch (e) {
      toast(e.message);
      if (srcBtn) { srcBtn.classList.remove("is-pending"); srcBtn.removeAttribute("aria-disabled"); }
      box.classList.remove("choosing");
      await refresh(false);
    } finally {
      S.busy = false;
      box.removeAttribute("aria-busy");
    }
  }

  async function refresh(redraw = true) {
    try {
      S.view = await api("GET", `/api/sessions/${S.sid}/selection`);
      if (redraw) draw();
    } catch (e) { /* 단계가 꺼져 있음 */ }
  }

  // ── G88 조절: 직렬 큐 · 낙관적 갱신 · 서버 값으로 맞추기 ─────────────────────
  // 조절 중인가(누르고 있음, 보낼 요청이 남음, 응답을 기다림). 색·형태·움직임 단추와 견본 그리기는 이때 기다린다(전의 S.busy와 같음).
  function adjPending() { const A = S.adj; return A.holds > 0 || A.inflight || A.q.length > 0; }
  function adjBusy() { return S.busy || adjPending() || S.adj.closing || S.adj.unsynced; }

  // 조절이 ms 동안 없었고 큐가 비었으면 풀림(견본 다시 찍기용)
  function adjustIdle(ms) {
    return new Promise((resolve) => {
      const check = () => {
        const wait = ms - (performance.now() - S.adj.last);
        if (!adjPending() && wait <= 0) resolve();
        else setTimeout(check, Math.max(50, wait));
      };
      check();
    });
  }

  // 큐가 비고 서버 값으로 맞춘 뒤 풀림([다 했어요] 전에)
  function adjustDrained() {
    if (!S.adj.inflight && !S.adj.q.length && !S.adj.server) return Promise.resolve();
    return new Promise((resolve) => S.adj.waiters.push(resolve));
  }

  function enqueueAdjust(item, value, press, step) {
    S.adj.q.push({ item, value, press: press || null, step: !!step });
    S.adj.last = performance.now();
    pumpAdjust();
  }

  // 한 번에 하나씩 보낸다(앞 응답을 받은 뒤 다음 요청). 순번 seq는 이 화면에서 1부터 — 서버가 지난 순번 이하를 거른다.
  async function pumpAdjust() {
    const A = S.adj;
    if (A.inflight) return;
    const job = A.q.shift();
    if (!job) { reconcileAdjust(); return; }
    A.inflight = true;
    const body = { item: job.item, value: job.value, seq: ++A.seq, client: A.client };
    if (job.press) Object.assign(body, job.press);
    if (!A.uiSent) Object.assign(body, INPUT_MODE);
    try {
      A.server = await api("POST", `/api/sessions/${S.sid}/adjust`, body);
      A.uiSent = true;
      if (!job.step) A.rebuild = true;
      if (Preview.mode() === "image") refreshImage();      // 정지 그림은 서버가 그리므로 응답마다 새로 받는다
    } catch (e) {
      // 거부·실패: 남은 요청(앞 값에 기대어 만든 것)은 버리고, 누르고 있던 것도 멈춘 뒤 서버 상태로 되돌린다.
      // 다른 화면이 이어받아 거부된 경우(detail.code adjust_superseded)는 알리지 않고 다시 읽기만 한다(참여자 화면에 새 글자 없음)
      A.q.length = 0;
      stopAllHolds();
      if (!isSuperseded(e)) toast(e.message);
      A.rebuild = true;
      A.errored = true;
      A.server = await resyncOnce();
      if (!A.server) restoreBase();                     // 다시 읽지 못함: 마지막으로 서버가 확인한 값으로 화면·미리보기를 되돌려 둠
    } finally {
      A.inflight = false;
      A.last = performance.now();
    }
    pumpAdjust();
  }

  // 서버가 "다른 화면이 이어받음"으로 거부했는가(app.js api()는 객체 detail을 JSON 글로 던진다)
  function isSuperseded(e) {
    try { const d = JSON.parse(e && e.message); return !!d && d.code === "adjust_superseded"; } catch (_) { return false; }
  }

  // CP23-3: 서버 상태 다시 읽기. 실패하면 "맞추지 못함"으로 두고(조절·[다 했어요]를 받지 않음) 간격을 늘려 가며 다시 읽는다.
  // 참여자 화면에 새 글자는 없다(처음 오류는 위의 toast로 이미 알림).
  async function resyncOnce() {
    const A = S.adj;
    try {
      const v = await api("GET", `/api/sessions/${S.sid}/selection`);
      A.unsynced = false;
      A.resyncTry = 0;
      return v;
    } catch (_) {
      A.unsynced = true;
      const wait = Math.min(5000, 1000 * 2 ** A.resyncTry++);
      setTimeout(resyncLater, wait);
      return null;
    }
  }

  // 마지막으로 서버가 확인한 지금 값(서버 응답으로 맞출 때마다 적어 둠)과 거기로 되돌리기
  function snapBase() {
    const c = S.view && S.view.current;
    S.adj.base = c ? { items: { ...c.items }, overrides: { ...(c.overrides || {}) } } : null;
  }
  function restoreBase() {
    const b = S.adj.base, c = S.view && S.view.current;
    if (!b || !c) return;
    c.items = { ...b.items };
    c.overrides = { ...b.overrides };
    for (const it of S.cfg.adjustItems) if (it.kind === "step") patchStepRow(it.id);
    previewCurrent();
  }

  async function resyncLater() {
    const A = S.adj;
    if (!A.unsynced) return;
    if (A.inflight) { setTimeout(resyncLater, 1000); return; }
    const v = await resyncOnce();
    if (v) { A.server = v; A.rebuild = true; A.errored = true; pumpAdjust(); }
  }

  // 큐가 비었고 누르고 있지 않을 때: 마지막 서버 응답이 기준. 단계 칸만 바뀌었으면 그 자리만 고치고, 색·형태·움직임이나 오류 뒤에는
  // 조절 칸을 다시 그린다(미리보기 자리·iframe은 그대로). 미리보기는 서버 값과 다르면 서버 값으로 되돌린다.
  function reconcileAdjust() {
    const A = S.adj;
    if (A.inflight || A.q.length || A.holds > 0) return;
    const v = A.server;
    A.server = null;
    if (v) {
      if (v.stage !== "adjusting" || !S.view || S.view.stage !== "adjusting") { S.view = v; A.rebuild = false; draw(); }
      else {
        S.view = v;
        snapBase();
        const box = $("#stage");
        if (A.rebuild) { A.rebuild = false; rebuildPanel(box); }
        else for (const it of S.cfg.adjustItems) if (it.kind === "step") patchStepRow(it.id);
        patchNotes(box);
        previewCurrent();
        if (A.errored && Preview.mode() === "image") refreshImage();   // CP23-4: 되돌릴 때 정지 그림도 서버 상태로 다시 받음
        if (S.formThumbs && S.formThumbs.opts.isConnected) fillThumbs(S.formThumbs.item, S.formThumbs.opts, S.formThumbs.imgs);
        if (typeof refreshResearcher === "function") refreshResearcher();
      }
    }
    A.errored = false;
    const ws = A.waiters.splice(0);
    ws.forEach((f) => f());
  }

  // 지금 S.view의 값을 미리보기에(webgl: 덮어쓰기만 얹음, none: 요약 글). image는 서버 응답마다 refreshImage.
  function previewCurrent() {
    const v = S.view;
    const m = Preview.mode();
    if (m === "webgl") WebGL.live(v.current && v.current.overrides, v.currentAsset || null);
    else if (m === "none") {
      const ul = document.querySelector("#stage .adjust-preview .preview.text ul");
      if (ul) ul.replaceChildren(...((v.current && v.current.summary) || []).map((s) => el("li", {}, s)));
    }
  }

  function refreshImage() {
    const img = document.querySelector('#stage .adjust-preview img[data-target="current"]');
    if (img) img.src = `/api/sessions/${S.sid}/preview/current.png?v=${++S.imgSeq}`;
  }

  function stopAllHolds() { [...S.adj.stoppers].forEach((f) => f()); }
  // CP23-1: 창이 초점을 잃거나 문서가 숨으면(탭 전환·창 최소화) 누르기를 멈춤 — 떼는 사건을 받지 못할 수 있으므로
  window.addEventListener("blur", stopAllHolds);
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "hidden") stopAllHolds(); });

  // 단계 한 걸음: 화면의 값·덮어쓰기를 먼저 바꾸고 미리보기에 바로 얹은 뒤 서버에 보낸다. 범위 끝이면 false(보내지 않음).
  function doStep(it, dir, press) {
    const v = S.view;
    if (!v || v.stage !== "adjusting" || !v.current || S.adj.closing || S.busy || S.adj.unsynced) return false;
    if ((v.unavailableItems || {})[it.id]) return false;
    const now = v.current.items[it.id];
    const vals = it.values;
    const nv = dir > 0 ? vals.find((x) => x > now + 1e-9) : [...vals].reverse().find((x) => x < now - 1e-9);
    if (nv === undefined) return false;
    v.current.items = { ...v.current.items, [it.id]: nv };
    if (it.key) v.current.overrides = { ...(v.current.overrides || {}), [it.key]: nv };   // 서버 _validate와 같은 {key: 단계 값}
    patchStepRow(it.id);
    if (it.key) previewCurrent();
    enqueueAdjust(it.id, nv, press, true);
    return true;
  }

  // 단계 칸(눈금·−/+ 꺼짐)을 지금 값으로. 끝에 닿아 꺼진 단추에 초점이 있으면 반대쪽 단추로 옮긴다.
  function patchStepRow(item) {
    const row = document.querySelector(`#stage .adjust-row[data-item="${CSS.escape(item)}"]`);
    const it = S.cfg.adjustItems.find((x) => x.id === item);
    if (!row || !it || !S.view.current) return;
    const st = stepState(it, S.view.current.items[item]);
    const minus = row.querySelector(`[data-fkey="step:${item}:-"]`), plus = row.querySelector(`[data-fkey="step:${item}:+"]`);
    const meter = row.querySelector(".meter");
    if (!minus || !plus || !meter) return;
    const off = !!(S.view.unavailableItems || {})[item];
    const focused = document.activeElement;
    minus.disabled = off || st.lower === undefined;
    plus.disabled = off || st.upper === undefined;
    if (focused === minus && minus.disabled && !plus.disabled) plus.focus({ preventScroll: true });
    if (focused === plus && plus.disabled && !minus.disabled) minus.focus({ preventScroll: true });
    meter.setAttribute("aria-valuenow", String(st.pos));
    meter.setAttribute("aria-valuetext", st.text);
    [...meter.children].forEach((x, k) => { x.className = st.cls(k); });
  }

  // G77 근거 줄: 서버 응답(llmFill.items)과 같게 — 값을 바꾸면 사라지고, 그 값으로 돌아오면 다시 보인다
  function patchNotes(box) {
    const items = (S.view.llmFill && S.view.llmFill.items) || {};
    box.querySelectorAll(".adjust-row").forEach((row) => {
      const id = row.dataset.item;
      const note = row.querySelector(".llm-fill-note");
      const lf = items[id];
      if (lf && !note) row.append(el("small", { class: "llm-fill-note", "data-llm-fill": id }, lf.text));
      else if (lf && note && note.textContent !== lf.text) note.textContent = lf.text;
      else if (!lf && note) note.remove();
    });
  }

  // 색·형태·움직임: 조절 중이면 기다리지 않고 무시(전과 같이 앞 요청이 끝나기 전 누름은 받지 않음), 아니면 큐로 보낸다.
  function sendOther(item, value, btn) {
    if (adjBusy()) return;
    if (btn) {
      btn.classList.add("is-pending");
      btn.setAttribute("aria-disabled", "true");
      if (btn.dataset.fkey) S.focusKey = btn.dataset.fkey;
    }
    enqueueAdjust(item, value, null, false);
  }

  // 조절 칸만 다시 그린다(미리보기 자리와 iframe은 그대로). 초점은 같은 자리(data-fkey)로.
  function rebuildPanel(box) {
    const old = box.querySelector(".adjust-panel");
    if (!old) { draw(); return; }
    const ae = document.activeElement;
    const fkey = S.focusKey || (ae && box.contains(ae) && ae.dataset ? ae.dataset.fkey : null) || null;
    S.focusKey = null;
    old.replaceWith(adjustPanel(S.view));
    if (fkey) restoreFocus(box, fkey);
  }

  // 단계 단추: 누르는 순간 한 걸음, HOLD_DELAY_MS 뒤부터 HOLD_INTERVAL_MS마다 한 걸음. 떼면(포인터·터치 up/cancel, 키 up, 초점 잃음)
  // 또는 범위 끝이면 멈춘다. 한 번 누름의 걸음에는 같은 holdId. 키보드는 Enter/Space(자동 반복 keydown은 쓰지 않고 이 타이머로).
  // 낭독기 등이 보내는 click(detail 0, 포인터·키 사건 없음)은 한 걸음. 포인터 click(detail ≥ 1)은 pointerdown에서 이미 처리함.
  function attachHold(btn, it, dir) {
    let timer = 0, active = false, holdId = null, n = 0, key = null;
    const step = () => { const ok = doStep(it, dir, { holdId, holdStep: n }); if (ok) n++; return ok; };
    const tick = () => {
      if (!active) return;
      // 다른 경로로 화면이 다시 그려져 단추가 빠졌거나 꺼졌으면 멈춤(CP23-1)
      if (!btn.isConnected || btn.disabled || !step()) { stop(); return; }
      timer = setTimeout(tick, HOLD_INTERVAL_MS);
    };
    const stop = () => {
      if (!active) return;
      active = false;
      clearTimeout(timer);
      key = null;
      btn.classList.remove("is-holding");
      S.adj.stoppers.delete(stop);
      S.adj.holds--;
      S.adj.last = performance.now();
      pumpAdjust();                                   // 큐가 비어 있으면 서버 값으로 맞춤
    };
    const start = () => {
      // 단계 걸음은 앞 요청을 기다리지 않는다(화면 값에서 다음 값을 정해 큐 뒤에 붙임). [다 했어요] 처리 중이면 받지 않음
      if (active || btn.disabled || S.busy || S.adj.closing || S.adj.unsynced) return false;
      holdId = `${S.adj.client}-${++S.adj.presses}`;
      n = 0;
      active = true;
      S.adj.holds++;
      S.adj.stoppers.add(stop);
      btn.classList.add("is-holding");
      if (!step()) { stop(); return false; }
      timer = setTimeout(tick, HOLD_DELAY_MS);
      return true;
    };
    btn.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 || !e.isPrimary) return;
      if (!start()) return;
      try { btn.setPointerCapture(e.pointerId); } catch (_) { /* 이미 잡힘 */ }
    });
    btn.addEventListener("pointerup", stop);
    btn.addEventListener("pointercancel", stop);
    // CP23-1: 누른 채 단추 밖으로 나가면 멈춤(포인터를 잡고 있어도 move는 이 단추로 옴). 다시 들어와도 이어 가지 않는다(새로 눌러야 함)
    btn.addEventListener("pointermove", (e) => {
      if (!active || key) return;
      const r = btn.getBoundingClientRect();
      if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) stop();
    });
    btn.addEventListener("lostpointercapture", stop);
    btn.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" && e.key !== " ") return;
      e.preventDefault();                             // 단추의 기본 click(Enter는 keydown, Space는 keyup)을 막고 여기서만 처리
      if (e.repeat || active) return;
      if (start()) key = e.key;
    });
    btn.addEventListener("keyup", (e) => {
      if (e.key !== "Enter" && e.key !== " ") return;
      e.preventDefault();
      if (e.key === key) stop();
    });
    btn.addEventListener("blur", stop);
    btn.addEventListener("contextmenu", (e) => e.preventDefault());
    btn.addEventListener("click", (e) => {
      if (e.detail !== 0) return;                     // 포인터 click — pointerdown에서 처리함
      if (active) return;
      if (start()) stop();                            // 한 걸음만
    });
  }

  // 단계 항목의 지금 자리(눈금·꺼짐·낭독기 값). 말한 값이 단계 사이면 그보다 작은 단계 수 + 0.5 자리.
  function stepState(it, now) {
    const vals = it.values;
    const idx = vals.findIndex((x) => Math.abs(x - now) < 1e-9);
    const below = vals.filter((x) => x < now - 1e-9).length;
    return {
      idx, below,
      lower: [...vals].reverse().find((x) => x < now - 1e-9),
      upper: vals.find((x) => x > now + 1e-9),
      pos: idx >= 0 ? idx + 1 : below + 0.5,
      text: idx >= 0 ? `${idx + 1} / ${vals.length}` : `– / ${vals.length}`,
      cls: (k) => (idx >= 0 ? (k === idx ? "cur" : k < idx ? "on" : "") : (k < below ? "on" : "")),
    };
  }

  // 조절 견본용 덮어쓰기(서버 GET …/adjust/samples/{item}, 기록하지 않음). 지금 상태별로 기억한다.
  async function samplesFor(item) {
    const key = `${S.sid}|${item}|${canon(S.view && S.view.current && S.view.current.overrides)}`;
    if (!S.samples.has(key)) {
      const r = await api("GET", `/api/sessions/${S.sid}/adjust/samples/${item}`);
      S.samples.set(key, r.samples);
    }
    return S.samples.get(key);
  }

  // image 모드 견본: 서버가 예비 플레이어로 그린 PNG(GET …/preview/sample/{item}/{k}.png). 덮어쓰기별로 기억한다.
  const ImageThumbs = {
    cache: new Map(),
    async get(item, k, overrides) {
      const key = `${S.sid}|${canon(overrides)}`;
      if (!this.cache.has(key)) {
        const res = await fetch(`/api/sessions/${S.sid}/preview/sample/${item}/${k}.png`);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        this.cache.set(key, URL.createObjectURL(await res.blob()));
      }
      return this.cache.get(key);
    },
  };

  // ── 그리기 ────────────────────────────────────────────────────────────────
  function banners() {
    const out = [];
    const v = S.view;
    // G87(2026-11-29, 연구 책임자 결정): status draft 안내 띠를 화면에서 뺐다(두 보기 모두).
    // draft 여부는 서버 시작 로그·/api/health·연구자 패널의 런타임 경고와 기록의 draftCount·draftKeys에 그대로 남는다.
    const p = v.preview || {};
    if (p.requested && p.requested !== "none" && p.mode !== p.requested) {
      // 대체 사유는 기술 정보라 연구자 보기에서만(연구자 패널 "미리보기 대체 이유"에도 있음)
      out.push(el("p", { class: "warning preview-fallback researcher-only" },
        `미리보기를 ${p.mode === "image" ? "정지 그림" : "글 요약"}으로 보여 줍니다(${p.reason || "원인 미상"}).`));
    }
    return out;
  }

  // 단계가 바뀌면 그 화면의 첫 안내 글로 초점을 옮긴다(키보드·낭독기 사용자가 새 화면의 처음부터 읽게).
  function intro(text) { return el("p", { class: "msg bot stage-top", tabindex: "-1" }, text); }

  function focusTop(box) {
    const t = box.querySelector(".stage-top");
    if (t) { t.focus({ preventScroll: true }); window.scrollTo(0, 0); }
  }

  function restoreFocus(box, fkey) {
    const sel = (k) => box.querySelector(`[data-fkey="${CSS.escape(k)}"]`);
    let n = sel(fkey);
    if (n && n.disabled && fkey.startsWith("step:")) n = sel(fkey.endsWith(":+") ? fkey.replace(/:\+$/, ":-") : fkey.replace(/:-$/, ":+"));
    if (n && !n.disabled) n.focus({ preventScroll: true });
  }

  function draw() {
    const box = $("#stage");
    const v = S.view;
    if (!v || !v.stage) { box.hidden = true; return; }
    box.hidden = false;
    for (const id of ["#chat", "#composer", "#buttons", "#confirm-box"]) $(id).hidden = true;
    const ae = document.activeElement;
    const fkey = S.focusKey || (ae && box.contains(ae) && ae.dataset ? ae.dataset.fkey : null) || null;
    S.focusKey = null;
    const stageChanged = S.drawnStage !== v.stage;
    S.drawnStage = v.stage;
    box.dataset.stage = v.stage;
    box.dataset.previewMode = (v.preview && v.preview.mode) || "none";
    box.classList.remove("choosing");
    const parts = [...banners()];
    WebGL.slot = null;
    if (v.preview && v.preview.mode !== "webgl" && WebGL.host) WebGL.closeFrame();   // 내려간 뒤에는 iframe을 닫는다
    if (v.stage !== "generating" && S.pollTimer) { clearTimeout(S.pollTimer); S.pollTimer = null; }
    if (v.stage === "selecting") parts.push(...drawSelecting(v));
    else if (v.stage === "generating") parts.push(...drawGenerating(v));   // WebGL은 내려 두기만(parked) — 돌아오면 다시 씀
    else if (v.stage === "picking") parts.push(...drawPicking(v));         // G75: 참고 그림 고르기(WebGL은 내려 둠)
    else if (v.stage === "adjusting") parts.push(...drawAdjusting(v));
    else if (v.stage === "premeasure") { WebGL.teardown(); drawPremeasure(box, parts); progress(); return; }
    else if (v.stage === "done") { WebGL.teardown(); parts.push(el("p", { class: "msg bot closing stage-top done-card", tabindex: "-1" }, v.donePhrase || "")); }
    box.replaceChildren(...parts);
    WebGL.place();
    if (stageChanged) focusTop(box);
    else if (fkey) restoreFocus(box, fkey);
    progress();
    if (typeof refreshResearcher === "function") refreshResearcher();   // 연구자 화면에 단계 요약을 다시 그림
  }

  function progress() { if (typeof updateProgress === "function") updateProgress(); }

  // 후보를 고르면: 고른 칸을 표시하고 나머지는 흐리게, 단추는 대기(중복 제출 방지는 S.busy)
  function choose(id, btn) {
    if (S.busy) return;
    const card = btn.closest(".cand");
    if (card) card.classList.add("chosen");
    btn.setAttribute("aria-pressed", "true");
    $("#stage").classList.add("choosing");
    call("POST", `/api/sessions/${S.sid}/selection`, { candidateId: id }, btn);
  }

  // G73: [맞는 게 없어요] 뒤 생성 대기. 서버가 끝나면(성공 → 다시 후보 화면, 그 밖 → 조절 화면) 단계를 바꾸므로 GET으로 지켜본다.
  // 다시 그리기는 단계가 바뀔 때만(대기 중에는 같은 화면을 그대로 둔다)
  const POLL_MS = 1500;
  // G90(CP24-1, 연구 책임자 결정으로 줄임): 그림을 고른 뒤 물체를 만드는 동안 상태 조회가 연달아 5번 실패하거나 404가 오면
  // 기다림 화면을 멈추고 고정 안내(mesh_stalled — 실험자에게 알려 달라는 말)를 보인다. 시간으로는 끊지 않는다(오래 기다려서라도
  // 원하는 물체를 얻으려는 참여자가 있다 — 서버의 안전 상한은 on_none_mesh_timeout_s). 조회는 계속한다(서버가 다음 단계로 가면
  // 그 화면을 그림). 서버가 살아 있으면 그 사실을 기록한다(…/selection/wait-stalled).
  const MESH_MAX_FAILS = 5;
  function meshWaitTrack(v, nowMs, cur) {
    const an = v && v.afterNone;
    if (!an || v.stage !== "generating" || an.phase !== "mesh") return null;
    const key = `${an.round}|${an.startedAt}`;
    if (cur && cur.key === key) return cur;
    return { key, startMs: nowMs, fails: 0, stalled: null };
  }
  function meshWaitCheck(w, failed, status) {
    if (!w || w.stalled) return w;
    w.fails = failed ? w.fails + 1 : 0;
    w.stalled = status === 404 ? "not_found" : w.fails >= MESH_MAX_FAILS ? "poll_failed" : null;
    return w;
  }
  async function pollGet(path) {
    const res = await fetch(path, { cache: "no-store" });
    const d = await res.json().catch(() => null);
    if (!res.ok || !d) { const e = new Error(`HTTP ${res.status}`); e.status = res.status; throw e; }
    return d;
  }
  function meshStallCheck(failed, status) {
    const w = S.meshWait;
    if (!w || w.stalled) return;
    meshWaitCheck(w, failed, status);
    if (!w.stalled) return;
    fetch(`/api/sessions/${S.sid}/selection/wait-stalled`, { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reason: w.stalled, waitedS: Math.round((Date.now() - w.startMs) / 100) / 10 }) }).catch(() => {});
    draw();
  }

  function pollGenerating() {
    if (S.pollTimer) return;
    S.pollTimer = setTimeout(async () => {
      S.pollTimer = null;
      if (!S.view || S.view.stage !== "generating" || S.busy) { if (S.view && S.view.stage === "generating") pollGenerating(); return; }
      try {
        const nv = await pollGet(`/api/sessions/${S.sid}/selection`);
        if (S.view && S.view.stage === "generating" && !S.busy) {
          S.view = nv;
          if (nv.stage !== "generating") { S.meshWait = null; draw(); }
          else { S.meshWait = meshWaitTrack(nv, Date.now(), S.meshWait); meshStallCheck(false, 200); pollGenerating(); }
        }
      } catch (e) { meshStallCheck(true, e && e.status); pollGenerating(); }
    }, POLL_MS);
  }

  function drawGenerating(v) {
    pollGenerating();
    S.meshWait = meshWaitTrack(v, Date.now(), S.meshWait);
    // G90(CP24-1): 상태 조회가 끊겼으면 기다림 표시 대신 고정 안내만(단추 없음 — 서버에 닿지 않으므로). 문구가 없는 예전 판은 그대로
    if (S.meshWait && S.meshWait.stalled && phrase("mesh_stalled"))
      return [intro(phrase("mesh_stalled")),
              el("p", { class: "warning researcher-only" }, `메시 대기 조회 끊김: ${S.meshWait.stalled}`)];
    // G75: 그림을 그리는 동안(phase image)은 그 문구, 고른 그림으로 물체를 만드는 동안(phase mesh)·G73은 기존 대기 문구
    const imagePhase = !!(v.afterNone && v.afterNone.phase === "image");
    // G90: 그림을 고른 뒤 그 그림으로 물체를 만드는 동안(phase mesh)은 mesh_waiting — 무엇을 만드는지, 기다리면 보여 준다는 것,
    // [기다리지 않고 넘어갈게요]를 누르면 그 물체를 쓰지 않는다는 것을 미리 알린다(연구 책임자 결정: 단추는 그대로 둠).
    // 그 문구가 없는 예전 판(0.14 이하)은 none_gen_waiting
    const meshPhase = !!(v.afterNone && v.afterNone.phase === "mesh");
    // G85: 다시 쓰기를 켰으면 그림 대기 문구는 llm_rewrite_waiting(중립 형태일 수 있어 '말씀하신 모양으로'를 쓰지 않음)
    const waitKey = imagePhase ? ((v.afterNone && v.afterNone.rewriteOn) ? "llm_rewrite_waiting" : "image_pick_waiting")
      : (meshPhase && phrase("mesh_waiting")) ? "mesh_waiting" : "none_gen_waiting";
    return [intro(phrase(waitKey)),
            el("div", { class: "gen-wait", role: "status", "aria-live": "polite" }, el("span", { class: "gen-spinner", "aria-hidden": "true" })),
            el("div", { class: "buttons stage-actions" },
              el("button", { type: "button", class: "pick none-gen-skip", "data-fkey": "none-gen-skip",
                             onclick: (e) => call("POST", `/api/sessions/${S.sid}/selection/none-gen/skip`, undefined, e.currentTarget) },
                phrase("none_gen_skip_button")))];
  }

  // G75: 3D 모델이 참고할 그림 고르기. 관문을 통과한 그림만 서버가 준 순서(seed 순서)로 나란히, 그림마다 [고르기].
  // 그림에는 이름·설명을 붙이지 않는다(번호만). [이 중에는 없어요] → 다음 회차 또는 기존 경로, [넘어갈게요] → 기존 건너뛰기와 같은 경로
  function pickImage(choice, btn) {
    if (S.busy) return;
    const card = btn.closest(".pick-card");
    if (card) card.classList.add("chosen");
    btn.setAttribute("aria-pressed", "true");
    $("#stage").classList.add("choosing");
    call("POST", `/api/sessions/${S.sid}/selection/image-pick`, { choice: String(choice) }, btn);
  }

  function drawPicking(v) {
    const ip = v.imagePick || { images: [] };
    const parts = [];
    // G85: 고른 그림으로 물체를 만들지 못해 남은 그림으로 한 번 돌아왔을 때 맨 위 한 줄(이유는 말하지 않음)
    if (v.meshRetry && v.meshRetry.text) parts.push(el("p", { class: "msg bot", "data-fkey": "mesh-retry" }, v.meshRetry.text));
    // G85: 형태를 말하지 않아 고정 중립 형태로 그린 회차는 image_pick_intro('말씀하신 모양으로') 대신 그 사실을 알리는 안내
    parts.push(v.llmRewriteNeutral && v.llmRewriteNeutral.text
      ? intro(v.llmRewriteNeutral.text)
      : intro(phrase("image_pick_intro")));
    // G85: 다시 쓰기로 그린 회차 — 대상 명사의 근거 낱말(원문 그대로)과 [그 말이 아니에요](G82 줄과 같은 꼴·같은 단추 크기),
    // 덧붙임이 있으면 그 사실 한 줄(무엇을 더했는지는 말하지 않음)
    if (v.llmRewriteBasis && v.llmRewriteBasis.text) {
      parts.push(el("div", { class: "llm-shape-basis" },
        el("p", { class: "msg bot", "data-fkey": "rewrite-basis" }, v.llmRewriteBasis.text),
        el("button", { type: "button", class: "pick shape-basis-wrong", "data-fkey": "img:basis-wrong",
                       onclick: (e) => call("POST", `/api/sessions/${S.sid}/selection/shape-basis/reject`, undefined, e.currentTarget) },
          phrase("llm_shape_basis_wrong_button"))));
      if (v.llmRewriteAdded && v.llmRewriteAdded.text)
        parts.push(el("p", { class: "msg bot", "data-fkey": "rewrite-added" }, v.llmRewriteAdded.text));
    }
    // G82: LLM 형태 이름으로 그린 회차만 — 그림을 그린 근거 낱말(참여자 원문 그대로, 서버가 넣은 글)과 [그 말이 아니에요].
    // 누르면 LLM을 다시 부르지 않고 기존 경로(조절)로 간다. 영어 이름은 화면에 보이지 않는다
    if (v.llmShapeBasis && v.llmShapeBasis.text) {
      // G83-c: 이 줄의 단추는 그림마다 붙은 [이걸로 할게요]와 같은 크기(style.css .llm-shape-basis)
      parts.push(el("div", { class: "llm-shape-basis" },
        el("p", { class: "msg bot", "data-fkey": "shape-basis" }, v.llmShapeBasis.text),
        el("button", { type: "button", class: "pick shape-basis-wrong", "data-fkey": "img:basis-wrong",
                       onclick: (e) => call("POST", `/api/sessions/${S.sid}/selection/shape-basis/reject`, undefined, e.currentTarget) },
          phrase("llm_shape_basis_wrong_button"))));
    }
    const grid = el("ul", { class: `pick-grid n${ip.images.length}` });
    ip.images.forEach((im, i) => {
      grid.append(el("li", { class: "pick-card", "data-pos": String(im.position) },
        el("img", { class: "pick-img", src: im.url, alt: String(i + 1), width: "256", height: "256", draggable: "false" }),
        el("button", { type: "button", class: "pick", "aria-label": `${phrase("choose_button")} ${i + 1}`, "data-fkey": `img:${im.position}`,
                       onclick: (e) => pickImage(im.position, e.currentTarget) }, phrase("choose_button"))));
    });
    parts.push(grid);
    parts.push(el("div", { class: "none-fit-row" },
      el("button", { type: "button", class: "pick none-fit", "data-fkey": "img:none", onclick: (e) => pickImage("none", e.currentTarget) },
        phrase("image_pick_none")),
      el("button", { type: "button", class: "pick none-gen-skip", "data-fkey": "img:skip",
                     onclick: (e) => call("POST", `/api/sessions/${S.sid}/selection/none-gen/skip`, undefined, e.currentTarget) },
        phrase("image_pick_skip_button"))));
    return parts;
  }

  function drawSelecting(v) {
    // G73: [맞는 게 없어요] 뒤 만든 물체를 더했으면 안내 글을 바꾸고 그 칸(맨 앞)을 테두리로 구별한다
    const ready = !!(v.afterNone && v.afterNone.status === "ok" && v.candidates.some((c) => c.afterNone));
    // G90: 고른 그림으로 만든 물체면 mesh_ready('고르신 그림으로 만든 물체를 맨 앞에 더했어요', 예전 판에는 없어 none_gen_ready)
    const readyKey = v.afterNone && v.afterNone.imagePicked && phrase("mesh_ready") ? "mesh_ready" : "none_gen_ready";
    const parts = [intro(phrase("figure_intro")), el("p", { class: "msg bot" }, phrase(ready ? readyKey : "candidates_intro"))];
    const grid = el("ul", { class: `cand-grid n${v.candidates.length}` });
    v.candidates.forEach((c, i) => {
      // G62: [gen3d] default_form_source = generated(또는 auto가 사물 낱말로 판정, G62-i)면 기본 후보(c.default)가 맨 앞에 오고 테두리로 미리 선택해 보인다.
      // 장면에는 참여자가 [고르기]로 확정해야 쓴다(새 문구 없음). 꺼져 있으면 c.default가 없어 지금과 같다
      grid.append(el("li", { class: `cand${c.default ? " is-default" : ""}${c.afterNone ? " is-after-none" : ""}`, "data-id": c.id },
        Preview.node(c.id, c.summary, c.overrides, c.asset),
        el("button", { type: "button", class: "pick", "aria-label": `${phrase("choose_button")} ${i + 1}`, "data-fkey": `cand:${c.id}`,
                       onclick: (e) => choose(c.id, e.currentTarget) }, phrase("choose_button"))));
    });
    parts.push(grid);
    // [맞는 것이 없다]: 후보 단추와 같은 무게(같은 모양·크기), 후보 칸과 떨어진 자리(구분선 아래)
    parts.push(el("div", { class: "none-fit-row" },
      el("button", { type: "button", class: "pick none-fit", "data-fkey": "none", onclick: (e) => choose("none", e.currentTarget) },
        phrase("none_fit"))));
    return parts;
  }

  // 범주 항목(형태·움직임). 화면에 값 이름을 쓰지 않는다. 형태는 견본 그림, 견본이 없으면(글 요약) 번호.
  function categoryOpts(it, v, now, off, lid, send) {
    const extra = (v.adjustExtras || {})[it.id];   // 참여자가 말한 값이 표의 목록에 없으면 목록 끝에 붙여 현재 값으로 보이게 함
    const vals = extra !== undefined && !it.values.includes(extra) ? it.values.concat([extra]) : it.values;
    const mode = Preview.mode();
    const thumbs = it.id === "form" && (mode === "webgl" || mode === "image") && !off;
    const dwell = it.id === "motion" && mode === "webgl" && MOTION_PREVIEW_ON_DWELL && !off && !reducedMotion();
    const opts = el("div", { class: `opts${thumbs ? " thumbs" : ""}`, role: "toolbar", "aria-labelledby": lid });
    const imgs = [];
    const last = S.lastThumb[it.id] || [];
    vals.forEach((val, k) => {
      const active = now === val;
      const b = el("button", { type: "button", class: `opt${active ? " active" : ""}`, "aria-pressed": active ? "true" : "false",
                               "aria-label": `${it.label} ${k + 1}`, "data-fkey": `cat:${it.id}:${k}`, onclick: (e) => send(it.id, val, e.currentTarget) },
                   el("span", { class: "opt-num", "aria-hidden": "true" }, String(k + 1)));
      if (thumbs) {
        // 그림이 올 때까지는 직전 견본(같은 자리)을 보여 주고, 처음이면 빈 회색 칸(번호는 견본이 끝내 없을 때만 보임)
        const img = el("img", { class: "thumb", alt: "", "aria-hidden": "true" });
        b.classList.add("thumb-wait");
        if (last[k]) { img.src = last[k]; b.classList.replace("thumb-wait", "has-thumb"); }
        b.prepend(el("span", { class: "thumb-box", "aria-hidden": "true" }, img));   // 가운데를 키워 보여 줌(모든 값에 같은 배율)
        imgs.push(img);
      }
      if (dwell) attachDwell(b, it.id, k);
      opts.append(b);
    });
    if (thumbs) fillThumbs(it.id, opts, imgs);
    return opts;
  }

  async function fillThumbs(item, opts, imgs) {
    const giveUp = () => imgs.forEach((img) => { const b = img.closest("button"); if (b && !b.classList.contains("has-thumb")) b.classList.replace("thumb-wait", "thumb-failed"); });
    const set = (k, url) => {
      if (!url) return;
      (S.lastThumb[item] = S.lastThumb[item] || [])[k] = url;
      const img = imgs[k];
      if (!img || !img.isConnected) return;
      if (img.src !== url) img.src = url;
      const b = img.closest("button");
      b.classList.remove("thumb-wait", "thumb-failed");
      b.classList.add("has-thumb");
    };
    // G88: 조절하는 동안에는 견본을 다시 찍지 않는다(찍는 동안 화면이 멈춤). 멈춘 뒤 THUMB_IDLE_MS가 지나면 지금 상태로 한 번.
    // 그사이 이 칸이 다시 그려졌거나 더 새 요청이 있으면 이번 것은 그만둔다. 그동안은 직전 견본이 그대로 보인다.
    const gen = ++S.thumbGen;
    if (item === "form") S.formThumbs = { item, opts, imgs };
    await adjustIdle(THUMB_IDLE_MS);
    if (gen !== S.thumbGen || !opts.isConnected) return;
    let samples;
    try { samples = await samplesFor(item); } catch (e) { giveUp(); return; }
    if (gen !== S.thumbGen || !opts.isConnected || adjPending()) return;
    const mode = Preview.mode();
    try {
      if (mode === "webgl") {
        await WebGL.thumbs(samples, THUMB_W, THUMB_H);
        samples.forEach((s, k) => set(k, WebGL.thumbCache.get(canon(s.overrides))));
      } else if (mode === "image") {
        for (let k = 0; k < samples.length; k++) set(k, await ImageThumbs.get(item, k, samples[k].overrides));
      }
    } catch (e) {
      console.warn("[견본] 그리지 못함 → 번호로 표시", e);
    }
    giveUp();
  }

  // 움직임: 머물면 본 미리보기에서 재생, 떠나면 되돌림(WebGL). 누르면 그 값으로 고침(기록됨).
  function attachDwell(b, item, k) {
    let t = 0;
    const slot = () => document.querySelector(".live-slot");
    const startP = () => {
      clearTimeout(t);
      t = setTimeout(async () => {
        let samples;
        try { samples = await samplesFor(item); } catch (e) { return; }
        if (!b.isConnected || adjBusy()) return;
        b.classList.add("is-previewing");
        if (slot()) slot().classList.add("is-previewing");
        WebGL.preview(samples[k].overrides);
      }, DWELL_MS);
    };
    const stopP = () => {
      clearTimeout(t);
      if (!b.classList.contains("is-previewing")) return;
      b.classList.remove("is-previewing");
      if (slot()) slot().classList.remove("is-previewing");
      if (!adjBusy()) WebGL.preview(null);
    };
    b.addEventListener("mouseenter", startP);
    b.addEventListener("focus", startP);
    b.addEventListener("mouseleave", stopP);
    b.addEventListener("blur", stopP);
    b.addEventListener("click", () => { clearTimeout(t); b.classList.remove("is-previewing"); });
  }

  // 견본 묶음(색·형태·움직임)은 Tab 한 번에 들어가고 방향키(←→↑↓, Home·End)로 옮긴다(도구 막대 방식, 초점만 옮기고
  // 고르지 않음 — 고르는 것은 Enter·Space). 색 17개를 Tab으로 하나씩 지나지 않게. 들어갈 때의 자리는 지금 고른 것.
  function roving(group) {
    const items = () => [...group.querySelectorAll("button")].filter((b) => !b.disabled);
    const list0 = items();
    const cur = list0.find((b) => b.getAttribute("aria-pressed") === "true") || list0[0];
    group.querySelectorAll("button").forEach((b) => b.setAttribute("tabindex", b === cur ? "0" : "-1"));
    group.addEventListener("keydown", (e) => {
      const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
      if (step === undefined && e.key !== "Home" && e.key !== "End") return;
      const list = items();
      const i = list.indexOf(document.activeElement);
      if (i < 0) return;
      e.preventDefault();
      const j = e.key === "Home" ? 0 : e.key === "End" ? list.length - 1 : (i + step + list.length) % list.length;
      list.forEach((b) => b.setAttribute("tabindex", b === list[j] ? "0" : "-1"));
      list[j].focus();
    });
    return group;
  }

  // G79: 색상 고리(값 표 4.0.0, 색 항목 kind hue_ring). 72칸(5°) 고리 + 채도 단계 단추 + 무채색 견본. 외부 라이브러리 없이
  // CSS conic-gradient와 pointer events. 끄는 동안에는 화면의 손잡이만 움직이고, 손을 놓거나 키를 누를 때만 adjust를 한 번 보낸다.
  // 낭독기: 고리는 role slider, 값은 "색 k / 72"(adjust_color_ring_value), 채도 단추는 "채도 k / n"(adjust_color_saturation_label).
  // 색 이름·평가하는 말을 만들지 않는다. 말한 색이 있으면 그 자리에 눈금(칸 사이여도 그 자리), 말하지 않았고 고르지도 않았으면
  // 손잡이가 없고 지금 그려지는 회색 견본은 속 빈 테두리(G79-d).
  function fill(t, k, n) { return String(t || "").replace("{k}", String(k)).replace("{n}", String(n)); }
  function hslCss(h, s, l) { return `hsl(${Math.round(h * 36000) / 100}deg ${Math.round(s * 1000) / 10}% ${Math.round(l * 1000) / 10}%)`; }

  function colorRing(it, v, now, lid, send) {
    const R = v.colorRing || {};
    const n = R.hueSteps || (it.ring && it.ring.hueSteps) || 72;
    const step = 360 / n;
    const L = R.lightness != null ? R.lightness : 0.5;
    const cur = now || {};
    // 고리의 자리: 칸 0…n-1, 말한 색상이 칸 사이면 그 자리("said")를 하나 더(색상 순서)
    const stops = [];
    for (let k = 0; k < n; k++) stops.push({ key: k, h: k / n });
    if (R.saidHueStep === "said" && R.saidHue != null) {
      stops.push({ key: "said", h: R.saidHue });
      stops.sort((a, b) => a.h - b.h);
    }
    const hasHue = cur.hueStep !== null && cur.hueStep !== undefined;
    let idx = hasHue ? stops.findIndex((s) => s.key === cur.hueStep) : -1;
    const satNow = cur.saturationStep !== null && cur.saturationStep !== undefined ? cur.s : R.ringSaturation;
    const satKey = cur.saturationStep !== null && cur.saturationStep !== undefined ? cur.saturationStep : undefined;
    const segs = [];
    for (let k = 0; k < n; k++) segs.push(`${hslCss(k / n, satNow, L)} ${k * step}deg ${(k + 1) * step}deg`);
    const posText = (i) => {
      if (i < 0) return { now: null, text: fill(phrase("adjust_color_ring_value"), "–", n) };
      const s = stops[i];
      const k = typeof s.key === "number" ? s.key + 1 : Math.round((s.h * n + 1) * 10) / 10;
      return { now: k, text: fill(phrase("adjust_color_ring_value"), k, n) };
    };
    const hintId = `${lid}-ring-hint`;
    const handle = el("span", { class: "ring-handle", "aria-hidden": "true" });
    const center = el("span", { class: "ring-center", "aria-hidden": "true" });
    const slider = el("div", { class: "hue-ring", role: "slider", tabindex: "0", "aria-labelledby": lid, "aria-describedby": hintId,
                               "aria-valuemin": "1", "aria-valuemax": String(n), "data-fkey": "ring:color",
                               style: `--ring:conic-gradient(from ${-step / 2}deg, ${segs.join(", ")})` },
      el("span", { class: "ring-band", "aria-hidden": "true" }));
    if (R.saidHue != null) slider.append(el("span", { class: "ring-tick", "aria-hidden": "true", style: `--a:${R.saidHue * 360}deg` }));
    slider.append(handle, center);
    const show = (i) => {                               // 손잡이·가운데 색·낭독기 값(화면만, 기록하지 않음)
      const p = posText(i);
      if (p.now === null) slider.removeAttribute("aria-valuenow"); else slider.setAttribute("aria-valuenow", String(p.now));
      slider.setAttribute("aria-valuetext", p.text);
      handle.hidden = i < 0;
      if (i >= 0) {
        const c = hslCss(stops[i].h, satNow, L);
        handle.style.setProperty("--a", `${stops[i].h * 360}deg`);
        handle.style.setProperty("--swatch", c);
        center.style.setProperty("--swatch", c);
        center.classList.add("set");
      } else if (cur.h !== undefined && !R.unspecified) {
        center.style.setProperty("--swatch", hslCss(cur.h, cur.s, cur.l));   // 무채색 견본을 골랐을 때
        center.classList.add("set");
      }
    };
    show(idx);
    const body = (i) => {
      const b = { hueStep: stops[i].key };
      if (satKey !== undefined) b.saturationStep = satKey;
      return b;
    };
    const busy = () => adjBusy() || slider.getAttribute("aria-disabled") === "true";
    // 포인터: 고리 띠 위에서 누르면 시작, 끄는 동안 가장 가까운 자리로 손잡이만, 놓을 때 한 번 보냄
    const nearest = (e) => {
      const r = slider.getBoundingClientRect();
      const dx = e.clientX - (r.left + r.width / 2), dy = e.clientY - (r.top + r.height / 2);
      const a = ((Math.atan2(dx, -dy) * 180 / Math.PI) + 360) % 360;
      let best = 0, bd = 1e9;
      stops.forEach((s, i) => { const d = Math.abs(((a - s.h * 360 + 540) % 360) - 180); if (d < bd) { bd = d; best = i; } });
      return { i: best, rr: Math.hypot(dx, dy) / (r.width / 2) };
    };
    let dragging = false, dragIdx = -1;
    slider.addEventListener("pointerdown", (e) => {
      if (busy()) return;
      const p = nearest(e);
      if (p.rr < 0.55 || p.rr > 1.08) return;         // 가운데 구멍·바깥은 누름으로 보지 않음
      e.preventDefault();
      dragging = true; dragIdx = p.i;
      slider.setPointerCapture(e.pointerId);
      slider.focus({ preventScroll: true });
      show(dragIdx);
    });
    slider.addEventListener("pointermove", (e) => { if (!dragging) return; dragIdx = nearest(e).i; show(dragIdx); });
    const end = (e, commit) => {
      if (!dragging) return;
      dragging = false;
      try { slider.releasePointerCapture(e.pointerId); } catch (_) { /* 이미 풀림 */ }
      // 놓으면 한 번 보냄 — 지금 손잡이 자리를 눌렀다 놓아도(끌지 않았어도) 보낸다(CP18-2: 견본을 다시 누를 때와 같이 기록·횟수가 남음)
      if (commit && dragIdx >= 0) { S.focusKey = "ring:color"; send(it.id, body(dragIdx), null); }
      else show(idx);
    };
    slider.addEventListener("pointerup", (e) => end(e, true));
    slider.addEventListener("pointercancel", (e) => end(e, false));
    // 키보드: ←↓ 한 칸 뒤, →↑ 한 칸 앞, Shift와 함께 6칸, Home 처음 값. 누를 때마다 한 번 보냄
    slider.addEventListener("keydown", (e) => {
      const dir = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1 }[e.key];
      if (dir === undefined && e.key !== "Home") return;
      e.preventDefault();
      if (busy()) return;
      if (e.key === "Home") {
        if (R.home === null || R.home === undefined) return;   // 처음에 고른 색이 없었음(말하지도 채우지도 않음)
        S.focusKey = "ring:color";
        send(it.id, R.home, null);
        return;
      }
      const m = stops.length;
      const j = idx < 0 ? (dir > 0 ? 0 : m - 1) : (((idx + dir * (e.shiftKey ? 6 : 1)) % m) + m) % m;
      S.focusKey = "ring:color";
      send(it.id, body(j), null);
    });
    // 채도 단계 단추(색만 보임). 고리에 고른 색이 없으면 끈다
    const sats = el("div", { class: "chips sat-steps", role: "toolbar", "aria-labelledby": lid });
    (R.saturations || []).forEach((x, k, all) => {
      const active = hasHue && cur.saturationStep === x.step;
      const said = R.saidSaturationStep !== null && R.saidSaturationStep !== undefined && R.saidSaturationStep === x.step;
      const b = el("button", { type: "button", class: `chip sat${active ? " active" : ""}`,
                               style: `--swatch:${hslCss(hasHue ? stops[idx].h : 0, hasHue ? x.s : 0, L)}`,
                               "aria-pressed": active ? "true" : "false",
                               "aria-label": fill(phrase("adjust_color_saturation_label"), k + 1, all.length),
                               "data-fkey": `sat:${x.step}`, onclick: (e) => send(it.id, { saturationStep: x.step }, e.currentTarget) },
                   said ? el("span", { class: "said-dot", "aria-hidden": "true" }) : null);
      if (!hasHue) b.disabled = true;
      sats.append(b);
    });
    // 무채색 견본(+ 무채색 견본에 없는 말한 무채색 하나). 말하지도 고르지도 않았으면 지금 그려지는 회색은 속 빈 테두리
    const chips = el("div", { class: "chips achromatic", role: "toolbar", "aria-labelledby": lid });
    const list = (it.values || []).concat(R.saidSwatch ? [R.saidSwatch] : []);
    list.forEach((sw, k) => {
      const here = !!(now && (sw.id === "said" ? R.atSaid : now.swatch === sw.id));
      const unset = here && R.unspecified;
      const active = here && !unset;
      const b = el("button", { type: "button", class: `chip${active ? " active" : ""}${unset ? " unset" : ""}`,
                               style: `--swatch:${sw.hex}`, "aria-pressed": active ? "true" : "false", "aria-label": `${it.label} ${k + 1}`,
                               "data-swatch": sw.id, "data-fkey": `sw:${sw.id}`, onclick: (e) => send(it.id, sw.id, e.currentTarget) },
                   sw.id === R.saidSwatchId ? el("span", { class: "said-dot", "aria-hidden": "true" }) : null);
      chips.append(b);
    });
    return el("div", { class: "color-ring" }, slider,
              el("div", { class: "ring-side" }, roving(sats), roving(chips)),
              el("small", { class: "ring-hint", id: hintId }, phrase("adjust_color_ring_hint")));
  }

  function drawAdjusting(v) {
    const panel = adjustPanel(v);
    snapBase();
    // G73: 만들지 못함·실패·시간 초과 뒤 none 경로로 왔으면 짧은 안내 한 줄(사유는 연구자 보기). 참여자가 기다리지 않고 넘어갔으면 없음
    // G83-a: 그림 고르기 화면에서 [그 말이 아니에요]를 눌러 왔을 때도 같은 줄(selection_protocol 0.12부터 그 단추 주석이 정한 대로)
    // G90: 그림을 고른 뒤 그 그림으로 만들지 못했으면(메시 관문·실패·시간 초과) 또는 만든 물체를 고르기 기록으로 옮기지 못했으면
    // (CP24-2 복사 실패) mesh_unavailable('고르신 그림으로는 물체를 만들지 못했어요'), 만들었지만 미리보기가 그리지 못해 후보에서
    // 빠졌으면(CP24-4) mesh_preview_dropped('…화면에 보여 드리지 못했어요'). 예전 판에는 없어 none_gen_unavailable. 그림을 고르지 않은
    // G73 경로의 미리보기 탈락은 예전처럼 안내 없음
    const an = v.afterNone;
    const genNote = an && v.selection && v.selection.none && (["blocked", "failed", "timeout"].includes(an.status) || an.basisRejected === true || (an.imagePicked && (an.previewDropped === true || an.assetCopyFailed === true)))
      ? [el("p", { class: "msg bot none-gen-note" },
            an.imagePicked && an.previewDropped === true && phrase("mesh_preview_dropped") ? phrase("mesh_preview_dropped")
              : an.imagePicked && an.basisRejected !== true && phrase("mesh_unavailable") ? phrase("mesh_unavailable") : phrase("none_gen_unavailable")),
         el("p", { class: "warning researcher-only" },
            `생성 ${an.status}: ${an.basisRejected === true ? "basis_rejected" : an.previewDropped === true ? "preview_dropped"
              : an.assetCopyFailed === true ? "asset_copy_failed" : (an.blockReason || an.error || "")}`)] : [];
    return [intro(phrase("figure_intro")), ...genNote, el("p", { class: "msg bot" }, phrase("adjust_intro")),
            el("div", { class: "adjust" },
              el("div", { class: "adjust-preview" }, Preview.node("current", v.current && v.current.summary, v.current && v.current.overrides,
                                                                       v.currentAsset || null)),
              panel),
            el("div", { class: "buttons stage-actions" },
              el("button", { type: "button", class: "primary", "data-fkey": "finish",
                             onclick: (e) => finishAdjust(e.currentTarget) },
                phrase("adjust_finish_button")))];
  }

  // 조절 칸(항목 줄들). 미리보기 자리와 따로 만들어, 색·형태·움직임을 바꾼 뒤에는 이것만 다시 그린다(G88).
  function adjustPanel(v) {
    const cur = (v.current && v.current.items) || {};
    const off = v.unavailableItems || {};
    const panel = el("div", { class: "adjust-panel" });
    const send = (item, value, btn) => sendOther(item, value, btn);
    S.formThumbs = null;
    for (const it of S.cfg.adjustItems) {
      const lid = `adj-label-${it.id}`;
      const row = el("div", { class: `adjust-row${off[it.id] ? " off" : ""}`, "data-item": it.id },
        el("span", { class: "adjust-label", id: lid }, it.label));
      const now = cur[it.id];
      const btns = [];
      if (it.kind === "swatch") {
        // 색 견본: 이름 없이 색만. 고른 것은 색만이 아니라 두꺼운 테두리 + 체크 표시로. 낭독기 이름은 "색 n"(색 이름을 만들지 않음)
        const chips = el("div", { class: "chips", role: "toolbar", "aria-labelledby": lid });
        it.values.forEach((sw, k) => {
          const active = !!(now && now.swatch === sw.id);
          const b = el("button", { type: "button", class: `chip${active ? " active" : ""}`, style: `--swatch:${sw.hex}`,
                                   "aria-pressed": active ? "true" : "false", "aria-label": `${it.label} ${k + 1}`,
                                   "data-swatch": sw.id, "data-fkey": `sw:${sw.id}`, onclick: (e) => send(it.id, sw.id, e.currentTarget) });
          chips.append(b); btns.push(b);
        });
        row.append(roving(chips));
      } else if (it.kind === "hue_ring") {
        const ring = colorRing(it, v, now, lid, send);
        btns.push(...ring.querySelectorAll("button"));
        if (off[it.id]) ring.querySelector(".hue-ring").setAttribute("aria-disabled", "true");
        row.append(ring);
      } else if (it.kind === "category") {
        const opts = categoryOpts(it, v, now, !!off[it.id], lid, send);
        btns.push(...opts.querySelectorAll("button"));
        row.append(off[it.id] ? opts : roving(opts));
      } else {
        // 단계: "n / N" 글 대신 칸 눈금 막대(지금 자리까지 채움, 지금 칸은 진하게) + −/+. 끝에서는 그쪽 단추를 끔.
        // G88: 누르는 순간 바뀌고 누르고 있으면 이어서 바뀐다(attachHold). 값을 바꾸면 이 줄은 다시 만들지 않고 patchStepRow로 고친다.
        const vals = it.values;
        const st = stepState(it, now);
        const minus = el("button", { type: "button", class: "step-btn", "aria-label": `${it.label} −`, "data-fkey": `step:${it.id}:-` }, "−");
        const plus = el("button", { type: "button", class: "step-btn", "aria-label": `${it.label} +`, "data-fkey": `step:${it.id}:+` }, "+");
        attachHold(minus, it, -1);
        attachHold(plus, it, +1);
        minus.disabled = st.lower === undefined;
        plus.disabled = st.upper === undefined;
        btns.push(minus, plus);
        const meter = el("div", { class: "meter", role: "meter", "aria-labelledby": lid, "aria-valuemin": "1", "aria-valuemax": String(vals.length),
                                  "aria-valuenow": String(st.pos), "aria-valuetext": st.text },
          ...vals.map((_, k) => el("i", { class: st.cls(k) })));
        row.append(el("div", { class: "stepper" }, minus, meter, plus));
      }
      if (off[it.id]) {
        // G22: 이 미리보기 방식에서는 바꿔도 화면에 보이지 않는 항목(image = 정지 그림에서 움직임) → 끄고 이유 문구를 붙임
        for (const b of btns) b.disabled = true;
        row.append(el("small", { class: "adjust-off-note" }, phrase("adjust_item_unavailable")));
      }
      // G77: 면담 LLM이 참여자 말(원문 인용)에서 채운 처음 값이면 그 근거를 한 줄로(서버가 인용을 넣은 고정 문구, 값을 바꾸면 사라짐)
      const lf = v.llmFill && v.llmFill.items && v.llmFill.items[it.id];
      if (lf) row.append(el("small", { class: "llm-fill-note", "data-llm-fill": it.id }, lf.text));
      panel.append(row);
    }
    return panel;
  }

  // [다 했어요]: 누르고 있던 것을 멈추고 보낼 조절 기록이 모두 서버에 닿은 뒤에 끝낸다(최종 값 = 서버 값, G88)
  async function finishAdjust(btn) {
    if (S.busy || S.adj.closing || S.adj.unsynced) return;
    S.adj.closing = true;
    btn.classList.add("is-pending");
    btn.setAttribute("aria-disabled", "true");
    try {
      stopAllHolds();
      await adjustDrained();
    } finally { S.adj.closing = false; }
    btn.classList.remove("is-pending");
    btn.removeAttribute("aria-disabled");
    if (S.adj.unsynced) return;                       // CP23-3: 서버 상태를 맞추지 못했으면 끝내지 않음(다시 읽기가 성공한 뒤 다시 누름)
    call("POST", `/api/sessions/${S.sid}/adjust/finish`, { ...INPUT_MODE }, btn);
  }

  // 사전 측정: 문항을 모두 한 화면에(하나씩 넘기지 않음, G44). 척도 점마다 칸 전체가 눌리는 큰 자리(높이 44px 이상),
  // [답하지 않기]는 같은 줄에서 떨어뜨려 둔다. 고르지 않은 문항이 있으면 기존 문구를 제출 단추 위에 띄우고 그 문항을 표시·초점.
  async function drawPremeasure(box, parts) {
    let pm;
    try { pm = await api("GET", `/api/sessions/${S.sid}/premeasure`); } catch (e) { toast(e.message); return; }
    const sc = pm.scale;
    const n = sc.max - sc.min + 1;
    const form = el("form", { class: "premeasure", novalidate: "" });
    form.append(el("p", { class: "msg bot stage-top pm-instruction", tabindex: "-1" }, pm.instruction));
    for (const it of pm.items) {
      const fs = el("fieldset", { class: "pm-item", "data-item": it.id });
      const pts = el("div", { class: "scale-points", style: `--n:${n}` });
      const pick = () => fs.classList.remove("missing");
      for (let k = sc.min; k <= sc.max; k++) {
        const id = `pm-${it.id}-${k}`;
        const input = el("input", { type: "radio", name: it.id, id, value: String(k) });
        if (S.answers[it.id] === k) input.checked = true;
        input.addEventListener("change", () => { S.answers[it.id] = k; pick(); });
        pts.append(el("label", { for: id, class: "pt" }, input, el("span", { class: "pt-num" }, `${k}`),
          el("span", { class: "pt-anchor" }, sc.anchors[String(k)] || "")));
      }
      const skip = el("input", { type: "radio", name: it.id, id: `pm-${it.id}-skip`, value: "" });
      if (S.answers[it.id] === null) skip.checked = true;
      skip.addEventListener("change", () => { S.answers[it.id] = null; pick(); });
      fs.append(el("legend", {}, it.text),
        el("div", { class: "scale" }, pts, el("span", { class: "scale-gap", "aria-hidden": "true" }),
          el("label", { for: `pm-${it.id}-skip`, class: "pt skip" }, skip, el("span", { class: "pt-anchor" }, pm.skipLabel))));
      form.append(fs);
    }
    const err = el("p", { class: "form-error", role: "alert", hidden: "" });
    const submit = el("button", { class: "primary", type: "submit", "data-fkey": "pm-submit" }, phrase("premeasure_submit_button"));
    form.append(err, el("div", { class: "buttons stage-actions" }, submit));
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const missing = pm.items.filter((i) => !(i.id in S.answers));
      form.querySelectorAll(".pm-item").forEach((f) => f.classList.toggle("missing", missing.some((m) => m.id === f.dataset.item)));
      if (missing.length) {
        err.textContent = `아직 고르지 않은 문장이 ${missing.length}개 있어요.`;
        err.hidden = false;
        const first = form.querySelector(`.pm-item[data-item="${CSS.escape(missing[0].id)}"] input`);
        if (first) first.focus();
        return;
      }
      err.hidden = true;
      call("POST", `/api/sessions/${S.sid}/premeasure`, { responses: S.answers }, submit);
    });
    box.replaceChildren(...parts, form);
    focusTop(box);
  }

  // ── app.js에서 부르는 곳 ───────────────────────────────────────────────────
  async function afterRender(v) {
    if (!v.selection) return;                       // 기본 설정: 새 단계 없음
    S.sid = v.sessionId;
    await ensureConfig();
    if (v.selection.stage) {                        // 이미 진행 중(?sid= 로 다시 연 경우)
      if (!S.view) await refresh(true);
      return;
    }
    if (v.selection.available) {
      $("#buttons").prepend(el("button", { class: "primary", "data-fkey": "next",
                                         onclick: (e) => call("POST", `/api/sessions/${S.sid}/candidates`, undefined, e.currentTarget) },
        "다음으로"));
    }
  }

  function researcherNote(tab) {
    if (!S.view || !S.view.stage) return;
    const v = S.view;
    const w = WebGL.info;
    tab.append(el("h3", {}, "후보·조절 단계(연구자용)"),
      kv([["단계", v.stage], ["후보 규칙", v.note], ["축", (v.axes || []).map((a) => `${a.slot}(${a.reason})`).join(", ")],
          ["미리보기", `${v.preview.mode}${v.preview.requested !== v.preview.mode ? ` (요청 ${v.preview.requested})` : ""}`],
          ["미리보기 대체 이유", v.preview.mode !== v.preview.requested ? v.preview.reason : null],
          ["WebGL 렌더러", v.preview.mode === "webgl" && w ? `${w.renderer || "?"} · ${w.graphicsDevice || "?"}` : null],
          ["꺼 둔 조절 항목", Object.keys(v.unavailableItems || {}).length ? JSON.stringify(v.unavailableItems) : null],
          ["선택", v.selection ? (v.selection.skipped ? "구별되는 후보가 하나뿐 → 선택 단계 건너뜀(G34)"
                                 : v.selection.none ? "맞는 것이 없다 → 0번으로 진행"
                                 : `${v.selection.selectedCandidateId} (화면 ${v.selection.displayPosition + 1}번째)`) : null],
          ["맞는 게 없어요 뒤 생성(G73)", v.afterNone ? `${v.afterNone.status}${v.afterNone.blockReason ? ` · ${v.afterNone.blockReason}` : ""}`
            + `${v.afterNone.error ? ` · ${v.afterNone.error}` : ""}${v.afterNone.seconds != null ? ` · ${v.afterNone.seconds}초` : ""}`
            + `${v.afterNone.participantSkippedWait ? " · 기다리지 않고 넘어감" : ""}` : null],
          ["참고 그림 고르기(G75)", v.afterNone && v.afterNone.round != null
            ? `회차 ${v.afterNone.round + 1}/${v.afterNone.rounds} · ${v.afterNone.imagePickStatus}${v.afterNone.phase ? ` · ${v.afterNone.phase}` : ""}`
              + `${v.imagePick ? ` · 보인 그림 ${v.imagePick.images.length}장` : ""}` : null],
          ["조절 횟수", v.adjustCounts ? JSON.stringify(v.adjustCounts) : null],
          ["색 바꿈", v.colorChanged === undefined ? null : (v.colorChanged ? "예" : "아니오")],
          ["finalOverrides", v.finalOverrides ? JSON.stringify(v.finalOverrides) : null],
          ["출처 분포", v.sourceCounts ? JSON.stringify(v.sourceCounts) : null]]));
  }

  // 진행 표시(app.js updateProgress)가 읽는 지금 단계
  function current() { return { stage: S.view ? S.view.stage : null, skipped: !!(S.view && S.view.skipped) }; }

  window.ifsStage = { afterRender, researcherNote, current, _state: S, _webgl: WebGL };
})();
