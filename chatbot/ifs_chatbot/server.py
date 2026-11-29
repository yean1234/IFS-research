"""면담 서버 (FastAPI). 웹 데모와 Unity가 같은 API를 쓴다. 명세: shared/api/README.md

실행:  python -m ifs_chatbot.server                    (config/default.toml, http://127.0.0.1:8000)
       python -m ifs_chatbot.server --backend offline  (LLM 없이)
       python -m ifs_chatbot.server --config pilot      (연구 파일럿 설정)
       python -m ifs_chatbot.server --config v4         (실험 프로토타입 흐름: 면담 뒤 후보 선택·조절·사전 측정)

기본은 127.0.0.1에만 연다. 내적 경험 데이터가 연구실 컴퓨터 밖으로 나가지 않게 하려는 것이다.
"""
from __future__ import annotations

import argparse
import html
import logging
import os
import re
import sys
import threading
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import Config, load_config
from . import prereport as prereport_mod
from .controller import SESSION_ID_RE, Runtime, Session, SessionError
from .paths import WEB_DIR
from .postinterview import PostInterviewProtocol, PostInterviewStore
from .selection import SelectionError, SelectionInvalid, SelectionSuperseded, selection_dir, ui_config
from .form_assets import R_PREVIEW_FAILED
from .preview import PreviewAssetError

log = logging.getLogger("ifs_chatbot.server")


_CONDITIONS_FIELDSET = re.compile(r'<fieldset class="conditions">.*?</fieldset>', re.S)


def locked_index_html(rt: Runtime) -> str:
    """면담 조건 고정 시 시작 화면: 조건 선택 묶음을 설정 조건 한 줄로 바꾼다(문구는 프로토콜의 조건 이름 그대로)."""
    page = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    cond = rt.cfg.interview.condition
    label = rt.protocol.condition(cond)["label"]
    line = (f'<p id="condition-locked" class="hint" data-condition="{html.escape(cond)}">'
            f"면담: {html.escape(label)} (설정으로 고정)</p>")
    page, n = _CONDITIONS_FIELDSET.subn(line, page, count=1)
    if n != 1:
        raise RuntimeError("index.html에서 조건 선택 묶음을 찾지 못했습니다(lock_condition).")
    return page


class CreateSession(BaseModel):
    condition: str | None = Field(None, description="static(조건 1) | chatbot(조건 2). 비우면 설정 기본값")
    sessionId: str | None = Field(None, description="가명 ID (예: P07). 비우면 자동 생성")
    participantId: str | None = Field(None, description="가명 참여자 ID. 장면 파일 meta에만 쓴다. 비우면 null")


class Reply(BaseModel):
    text: str = Field(..., max_length=2000)


class Action(BaseModel):
    action: str = Field(..., description="start | skip | continue | stop | confirm | edit | withdraw")
    text: str | None = Field(None, max_length=4000, description="edit일 때 고친 확정 텍스트")


class Event(BaseModel):
    type: str = Field(..., max_length=64, description="예: calibration, distance_summary, feel_toward, containment")
    payload: dict = Field(default_factory=dict)


class PrereportBody(BaseModel):
    attributes: dict = Field(..., description="color·size·form·motion 답. 형식: shared/schemas/prereport.v0.2.json")


class GuardCheck(BaseModel):
    text: str = Field(..., max_length=2000)


class SelectionChoice(BaseModel):
    candidateId: str = Field(..., max_length=64, description="보여 준 후보 id 또는 \"none\"(맞는 것이 없다, G23)")


class ImagePickChoice(BaseModel):
    choice: str = Field(..., max_length=8, description="G75: 보여 준 그림의 자리 번호(\"0\"…) 또는 \"none\"(이 중에는 없어요)")


class WaitStalled(BaseModel):
    reason: str = Field(..., max_length=16, description="G90: poll_failed(상태 조회 연달아 5번 실패) | not_found(404)")
    waitedS: float | None = Field(None, ge=0, le=86400, description="화면이 메시 대기를 시작한 뒤 지난 초")


class AdjustStep(BaseModel):
    item: str = Field(..., max_length=32, description="form | color | brightness | opacity | size | texture | motion (G10)")
    value: Any = Field(..., description="표의 값(색은 견본 id — 값 표 4.0.0(G79)이면 {\"hueStep\": 0–71, \"saturationStep\": 단계} "
                                        "또는 \"said\"도, 형태·움직임은 이름, 나머지는 정해진 단계의 숫자)")
    # G88(선택): 단계 단추를 한 번 누르는 동안(길게 누르면 반복) 나온 걸음들의 묶음 id와 그 안의 차례(0 = 누른 순간, 1… = 반복).
    # seq·client: 화면이 보낸 순번(한 화면 안에서 1부터 늘어남). 서버는 같은 client의 지난 순번 이하를 받지 않는다(옛 값이 덮어쓰지 않게).
    holdId: str | None = Field(None, max_length=32, pattern=r"^[A-Za-z0-9_-]+$")
    holdStep: int | None = Field(None, ge=0, le=10000)
    seq: int | None = Field(None, ge=1)
    client: str | None = Field(None, max_length=32, pattern=r"^[A-Za-z0-9_-]+$")
    # CP23-7(선택): 이 화면의 조절 입력 방식. 선택 기록 adjustments.inputMode·holdTiming에 한 번 적는다(반복이 없어도)
    inputMode: Literal["press_repeat"] | None = None
    holdDelayMs: int | None = Field(None, ge=0, le=10000)
    holdIntervalMs: int | None = Field(None, ge=1, le=10000)


class AdjustFinish(BaseModel):
    """[다 했어요](선택 본문, G88 CP23-7): 본문 없이 보내면 전과 같다."""
    inputMode: Literal["press_repeat"] | None = None
    holdDelayMs: int | None = Field(None, ge=0, le=10000)
    holdIntervalMs: int | None = Field(None, ge=1, le=10000)


class PreviewReport(BaseModel):
    event: str = Field(..., max_length=16, description="shown(그 단계에서 실제로 그림) | fallback(그 방식으로 그리지 못함) | "
                                                         "asset_failed(G62: 생성 형태 GLB 하나를 그리지 못함, webgl.candidateId)")
    mode: str = Field(..., max_length=8, description="webgl | image | none")
    stage: str | None = Field(None, max_length=16, description="selecting | adjusting")
    reason: str | None = Field(None, max_length=300)
    webgl: dict | None = Field(None, description="renderer·vendor·graphicsDevice·version(문자열), readyMs·warmupMs(숫자)만 적는다")


class PremeasureAnswers(BaseModel):
    responses: dict[str, Any] = Field(..., description="문항 id → 1–7 정수 또는 null(답하지 않음)")


class PostInterviewPart(BaseModel):
    condition: str = Field(..., max_length=16, description="place | view | point_select")
    part: str = Field(..., max_length=16, description="free(PI1–PI5) | after_free(PI6–PI8, free 저장 뒤에만)")
    responses: list[dict[str, Any]] = Field(..., max_length=64,
                                            description="[{id, text | choice | value | word, skipped}] (shared/protocol/post_interview.v0.json)")


def create_app(cfg: Config | None = None, runtime: Runtime | None = None, warmup: bool = True) -> FastAPI:
    rt = runtime or Runtime(cfg or load_config())

    @asynccontextmanager
    async def lifespan(_app):
        yield
        for s in list(getattr(rt, "sessions", {}).values()):
            f = getattr(s, "selection_flow", None)
            if f is not None:
                try:
                    f.note_session_closed("server_shutdown")   # G90(CP24-3): 끝나지 않은 고르기 흐름의 중간 final에 끝난 사유
                except Exception:  # noqa: BLE001 — 종료를 막지 않는다
                    pass
        rt.preview.close()          # 상주 미리보기 플레이어 끄기
        if getattr(rt, "none_gen", None) is not None:
            rt.none_gen.close()     # G73: 돌고 있는 생성 프로세스 끄기

    app = FastAPI(title="IFS 심상화 면담 서버", version="0.1.0", lifespan=lifespan,
                  description="IFS 6F(Find·Focus·Flesh out) 유도 면담 — 고정 문구 + 로컬 LLM clean 질문 + 검증기 + 안전 계층")
    app.state.runtime = rt

    if warmup and rt.backend_ok:
        threading.Thread(target=rt.backend.warmup, daemon=True).start()
    if warmup and getattr(rt, "none_gen", None) is not None:
        threading.Thread(target=rt.none_gen.prewarm, daemon=True).start()   # G73: 규칙 프롬프트(Kiwi·매퍼) 미리 적재

    def get_session(sid: str) -> Session:
        s = rt.sessions.get(sid)
        if s is None:
            raise HTTPException(404, f"세션이 없습니다: {sid}")
        return s

    def run(fn, *args):
        try:
            return fn(*args)
        except SessionError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/api/health")
    def health():
        return rt.info()

    @app.get("/api/protocol")
    def protocol():
        """고정 문구·질문 틀·단계 정보(공용 프로토콜). Unity가 같은 문구를 쓰도록."""
        return rt.protocol.data

    @app.get("/api/sessions")
    def list_sessions():
        return [{"sessionId": s.id, "condition": s.condition, "state": s.state,
                 "createdAt": s.log.data["createdAt"]} for s in rt.sessions.values()]

    @app.post("/api/sessions", status_code=201)
    def create_session(body: CreateSession):
        try:
            s = rt.new_session(body.condition, body.sessionId, body.participantId)
        except (SessionError, ValueError) as exc:
            raise HTTPException(409, str(exc)) from exc
        return s.view()

    @app.get("/api/sessions/{sid}")
    def get_view(sid: str):
        return get_session(sid).view()

    @app.post("/api/sessions/{sid}/start")
    def start(sid: str):
        return run(get_session(sid).start)

    @app.post("/api/sessions/{sid}/reply")
    def reply(sid: str, body: Reply):
        return run(get_session(sid).reply, body.text)

    @app.post("/api/sessions/{sid}/action")
    def action(sid: str, body: Action):
        return run(get_session(sid).act, body.action, body.text)

    @app.get("/api/sessions/{sid}/log")
    def session_log(sid: str):
        """연구자용: 세션 로그 전체(elicit-log/0.1) + 런타임 경고."""
        return get_session(sid).researcher_view()

    @app.get("/api/sessions/{sid}/scene")
    def scene(sid: str):
        """확정 뒤 만든 SceneSpec v2와 저장 경로. Unity의 HTTP 경로 전달(ISceneSpecPathSource)이 쓸 자리."""
        s = get_session(sid)
        if s.scene_spec is None:
            raise HTTPException(409, "아직 장면 기술이 없습니다([이대로 맞아요] 뒤에 생깁니다).")
        return {"sessionId": s.id, "path": (s.log.data.get("sceneSpec") or {}).get("path"), "spec": s.scene_spec}

    @app.post("/api/sessions/{sid}/events", status_code=201)
    def add_event(sid: str, body: Event):
        """Unity 등에서 보내는 이벤트(보정량, 거리 요약, Feel toward 응답 등)를 같은 세션 로그에 묶는다."""
        return run(get_session(sid).add_event, body.type, body.payload)

    @app.get("/api/prereport/task")
    def prereport_task():
        """보기 전 보고 과제의 고정 문구(shared/protocol/prereport_task.v0.3.json). 면담 밖 과제, LLM 없음."""
        return prereport_mod.task_text()

    @app.get("/api/sessions/{sid}/prereport")
    def prereport_status(sid: str):
        """과제를 열 수 있는지·이미 냈는지만 알린다(고른 값은 돌려주지 않는다)."""
        return get_session(sid).prereport_status()

    @app.post("/api/sessions/{sid}/prereport", status_code=201)
    def prereport_submit(sid: str, body: PrereportBody):
        """확정 텍스트 뒤 한 번만 받는다. 확정 전·두 번째 제출은 409, 스키마 위반은 422.
        <log_dir>/<sid>/prereport.json에 쓰고, 장면 JSON에는 넣지 않는다."""
        s = get_session(sid)
        try:
            return s.submit_prereport(body.attributes)
        except SessionError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, {"message": "보기 전 보고 형식이 맞지 않습니다.", "problems": exc.args[0]}) from exc

    @app.post("/api/guard/check")
    def guard_check(body: GuardCheck):
        """VR 단계(Feel toward 등)의 참여자 발화도 같은 L1 안전 검사를 받는다. LLM은 부르지 않는다."""
        v = rt.guard.check_input(body.text)
        return {**v.to_log(), "softCheckPhrase": rt.protocol.phrase("soft_check") if v.level == "soft" else None,
                "crisisPhrase": rt.protocol.phrase("crisis", researcher_contact=rt.cfg.session.researcher_contact)
                if v.level == "crisis" else None}

    # ── 면담 뒤 데스크톱 단계: 4 후보 선택 · 5 조절 · 6 사전 측정 (selection.py, LLM·검증기 호출 없음) ──────
    def sel_run(fn, *args):
        try:
            return fn(*args)
        except SelectionInvalid as exc:
            raise HTTPException(422, str(exc)) from exc
        except SelectionSuperseded as exc:
            # CP23: 화면이 알림 없이 다시 읽기만 하도록 구별되는 code를 준다(글은 기록·연구자용)
            log.info("조절 요청 거부(다른 화면이 이어받음): %s", exc)
            raise HTTPException(409, {"code": exc.code, "message": str(exc)}) from exc
        except (SelectionError, SessionError) as exc:
            raise HTTPException(409, str(exc)) from exc

    def flow(sid: str, create: bool = False):
        s = get_session(sid)
        if not rt.cfg.selection.enabled:
            raise HTTPException(409, "후보 단계가 꺼져 있습니다([selection] enabled = false). 새 흐름은 --config v4.")
        f = sel_run(s.selection, create)
        if f is None:
            raise HTTPException(409, "아직 후보가 없습니다(POST …/candidates 먼저).")
        return f

    @app.get("/api/selection/config")
    def selection_config():
        """후보·조절·사전 측정 화면의 고정 문구(초안 표시 포함), 조절 항목과 값 목록, 미리보기 모드."""
        return ui_config(rt.selection_protocol, rt.candidate_table, rt.preview.info(), rt.cfg.selection.enabled,
                         rt.cfg.selection.participant_draft_banner)

    @app.get("/api/sessions/{sid}/selection")
    def selection_state(sid: str):
        """지금 단계와 후보·조절 상태(화면 다시 그리기용)."""
        s = get_session(sid)
        if not rt.cfg.selection.enabled:
            raise HTTPException(409, "후보 단계가 꺼져 있습니다([selection] enabled = false).")
        f = s.selection(create=False)
        if f is None:
            v = s.view().get("selection") or {}
            return {"sessionId": sid, "stage": None, "available": v.get("available", False), "preview": rt.preview.info(),
                    **{k: rt.selection_protocol.info()[k] for k in ("draftCount", "draftKeys")}}
        return f.view()

    @app.post("/api/sessions/{sid}/candidates")
    def candidates(sid: str):
        """확정 뒤 후보를 만들고 기록한다(같은 세션에서 다시 부르면 같은 후보)."""
        return sel_run(flow(sid, create=True).start)

    @app.post("/api/sessions/{sid}/selection")
    def select(sid: str, body: SelectionChoice):
        return sel_run(flow(sid).select, body.candidateId)

    @app.post("/api/sessions/{sid}/selection/none-gen/skip")
    def none_gen_skip(sid: str):
        """G73: [맞는 게 없어요] 뒤 생성 대기 중 [기다리지 않고 넘어갈게요] — 생성을 끄고 기존 none 경로(0번 후보로 조절).
        생성 대기(stage generating)가 아니면 409. 대기 중에는 GET …/selection을 다시 불러 끝났는지 본다."""
        return sel_run(flow(sid).skip_generation)

    @app.post("/api/sessions/{sid}/selection/wait-stalled")
    def wait_stalled(sid: str, body: WaitStalled):
        """G90(CP24-1): 그림을 고른 뒤 물체를 만드는 동안의 화면이 상태 조회 연속 실패·404로 '실험자에게 알려 주세요' 안내로 바꿨다는 알림.
        단계는 바꾸지 않고 기록(generation.pickConfirm 사건 wait_stalled, 세션 로그 selection:wait_stalled)만 남긴다."""
        return sel_run(flow(sid).note_wait_stalled, body.reason, body.waitedS)

    @app.post("/api/sessions/{sid}/selection/image-pick")
    def image_pick(sid: str, body: ImagePickChoice):
        """G75: 참고 이미지 고르기 화면 — 보여 준 자리 번호("0"…) 또는 "none"([이 중에는 없어요]). 고르기 화면(stage picking)이
        아니면 409. [넘어갈게요]는 …/none-gen/skip(기존 건너뛰기와 같은 경로)."""
        return sel_run(flow(sid).pick_image, body.choice)

    @app.post("/api/sessions/{sid}/selection/shape-basis/reject")
    def shape_basis_reject(sid: str):
        """G82: 그림 고르기 화면의 [그 말이 아니에요] — LLM이 인용한 형태 낱말이 아니라고 함. LLM을 다시 부르지 않고 기존 none 경로
        (0번 후보로 조절). 고르기 화면이 아니거나 그 회차 그림이 LLM 형태 이름으로 그린 것이 아니면 409."""
        return sel_run(flow(sid).reject_shape_basis)

    @app.get("/api/sessions/{sid}/selection/image-pick/{round_}/{position}.png")
    def image_pick_png(sid: str, round_: int, position: int):
        """G75: 고르기 화면의 그림(sha256을 다시 확인). (CP14-1) 그 세션이 지금 고르기 화면이고 지금 회차에 보여 준 그림일 때만.
        그 밖(고른 뒤·다른 회차·숨긴 그림·후보 단계 전·없는 세션)은 404. 세션 소유자 개념은 이 서버에 없다(다른 API와 같음)."""
        s = get_session(sid)
        f = sel_run(s.selection, False) if rt.cfg.selection.enabled else None
        data = sel_run(f.image_png, round_, position) if f is not None else None
        if data is None:
            raise HTTPException(404, "지금 고르기 화면에 보여 준 그림이 아닙니다.")
        return Response(content=data, media_type="image/png", headers={"Cache-Control": "no-store"})

    @app.post("/api/sessions/{sid}/adjust")
    def adjust(sid: str, body: AdjustStep):
        press = {k: getattr(body, k) for k in ("holdId", "holdStep", "seq", "client", "inputMode", "holdDelayMs", "holdIntervalMs")
                 if getattr(body, k) is not None}
        return sel_run(flow(sid).adjust, body.item, body.value, press or None)

    @app.post("/api/sessions/{sid}/adjust/finish")
    def adjust_finish(sid: str, body: AdjustFinish | None = None):
        ui = body.model_dump(exclude_none=True) if body is not None else None
        return sel_run(flow(sid).finish, ui or None)

    @app.get("/api/sessions/{sid}/final")
    def final(sid: str):
        """헤드셋 러너가 읽을 원본 spec(바꾸지 않음) + selection.json(러너 계약: formatVersion·specSha256·finalOverrides·selection·sources).
        runnerReady가 false면(spec 파일이 저장되지 않은 실행 등) 러너에 넘길 수 없고 runnerBlockers에 이유가 있다(G26)."""
        return sel_run(flow(sid).final)

    @app.get("/api/sessions/{sid}/premeasure")
    def premeasure_get(sid: str):
        return sel_run(flow(sid).premeasure_view)

    @app.post("/api/sessions/{sid}/premeasure")
    def premeasure_post(sid: str, body: PremeasureAnswers):
        return sel_run(flow(sid).submit_premeasure, body.responses)

    @app.get("/api/sessions/{sid}/preview/{target}.png")
    def preview_png(sid: str, target: str):
        """image 모드: 후보 id 또는 current(조절 중 지금 상태)의 미리보기 PNG. 플레이어가 실패하면 none으로 바뀌고 503."""
        f = flow(sid)
        overrides, asset = sel_run(f.preview_target, target)
        if f.preview_mode != "image":
            raise HTTPException(409, f"이 세션의 미리보기 방식이 image가 아닙니다(지금 {f.preview_mode}: {f.preview_reason}).")
        if asset is not None:
            # G62: 생성 후보·고른 생성 메시는 그 GLB로 그린다. 그 GLB만 그리지 못하면 후보에서 빼고(사유 기록) 410 — 화면은 다시 그린다
            try:
                data = rt.preview.render(f.spec, overrides, asset)
            except PreviewAssetError as exc:
                f.drop_generated(target, R_PREVIEW_FAILED, str(exc), "server:image")
                raise HTTPException(410, f"생성 형태를 그리지 못해 후보에서 뺐습니다: {exc}") from exc
        else:
            data = rt.preview.render(f.spec, overrides)
        if data is None:
            f.note_preview_fallback()
            raise HTTPException(503, f"미리보기를 그리지 못해 글 요약으로 바꿉니다: {rt.preview.reason}")
        return Response(content=data, media_type="image/png", headers={"Cache-Control": "no-store"})

    @app.get("/api/sessions/{sid}/candidates/{cid}/asset.glb")
    def candidate_asset_glb(sid: str, cid: str):
        """G62: 생성 형태 후보의 GLB(미리보기용, sha256을 다시 확인). [gen3d] enabled가 아니면 409."""
        f = flow(sid)
        if not f.gen3d:
            raise HTTPException(409, "생성 형태 후보가 꺼져 있습니다([gen3d] enabled = false).")
        data = sel_run(f.asset_glb, cid)
        return Response(content=data, media_type="model/gltf-binary", headers={"Cache-Control": "no-store"})

    @app.get("/api/sessions/{sid}/adjust/samples/{item}")
    def adjust_samples(sid: str, item: str):
        """조절 화면 견본(G44): 지금 상태에서 범주 항목 하나만 값마다 바꾼 덮어쓰기. 화면 표현 전용, 기록하지 않음."""
        return {"item": item, "samples": sel_run(flow(sid).adjust_samples, item)}

    @app.get("/api/sessions/{sid}/preview/sample/{item}/{index}.png")
    def preview_sample_png(sid: str, item: str, index: int):
        """image 모드 견본 그림(G44): 지금 상태에서 item만 index번째 값으로 바꾼 PNG. 기록하지 않음(플레이어 실패만 기존대로 내림)."""
        f = flow(sid)
        samples = sel_run(f.adjust_samples, item)
        if not 0 <= index < len(samples):
            raise HTTPException(404, f"견본 번호가 범위 밖입니다: {index}")
        if f.preview_mode != "image":
            raise HTTPException(409, f"이 세션의 미리보기 방식이 image가 아닙니다(지금 {f.preview_mode}: {f.preview_reason}).")
        data = rt.preview.render(f.spec, samples[index]["overrides"])
        if data is None:
            f.note_preview_fallback()
            raise HTTPException(503, f"미리보기를 그리지 못해 글 요약으로 바꿉니다: {rt.preview.reason}")
        return Response(content=data, media_type="image/png", headers={"Cache-Control": "no-store"})

    @app.post("/api/sessions/{sid}/preview/client")
    def preview_client(sid: str, body: PreviewReport):
        """브라우저(stage.js)가 실제로 쓴 미리보기 방식(shown)과 실패(fallback)를 알린다. fallback이면 이 세션만
        webgl → image(예비 플레이어가 있으면) → none(글 요약)으로 내려가고 selection.json·세션 로그에 남는다."""
        f = flow(sid)
        return sel_run(f.client_preview, body.event, body.mode, body.stage, body.reason, body.webgl)

    # ── 사후 면담 기록(G59, 연구자 화면 /?view=postinterview&session=<ID>). LLM 호출 없음. [selection] enabled일 때만 ──────
    pi_store = PostInterviewStore(PostInterviewProtocol(rt.cfg.selection.post_interview), rt.cfg.log_dir, rt.persist_logs)
    app.state.post_interview = pi_store

    def pi_session(sid: str) -> str:
        """메모리에 있는 세션, 또는 같은 세션 폴더에 selection.json이 있는 세션(서버를 다시 띄운 뒤)만 받는다."""
        if not rt.cfg.selection.enabled:
            raise HTTPException(409, "사후 면담 기록은 새 흐름에서만 엽니다([selection] enabled = false). --config v4.")
        if not SESSION_ID_RE.match(sid):
            raise HTTPException(422, "세션 ID는 영문·숫자·_·- 1–40자만 됩니다.")
        if sid not in rt.sessions and not (selection_dir(rt.cfg.log_dir, sid) / "selection.json").is_file():
            raise HTTPException(404, f"세션이 없습니다: {sid}")
        return sid

    @app.get("/api/postinterview/config")
    def post_interview_config():
        """사후 면담 문항·실험자 규칙·조건(모두 draft). 기록 화면이 이것으로 그린다."""
        return pi_store.protocol.ui(rt.cfg.selection.enabled)

    @app.get("/api/sessions/{sid}/postinterview")
    def post_interview_get(sid: str):
        return pi_store.view(pi_session(sid))

    @app.post("/api/sessions/{sid}/postinterview")
    def post_interview_post(sid: str, body: PostInterviewPart):
        return sel_run(pi_store.save, pi_session(sid), body.condition, body.part, body.responses)

    @app.exception_handler(RuntimeError)
    def runtime_error(_request, exc: RuntimeError):
        return JSONResponse(status_code=500, content={"detail": str(exc)})

    if rt.preview.mode == "webgl" and rt.preview.webgl_dir is not None:
        # WebGL 미리보기 빌드를 같은 출처로 내보낸다(외부 CDN 없음). 압축을 끈 빌드라 별도 헤더가 필요 없다.
        app.mount("/preview/webgl", StaticFiles(directory=rt.preview.webgl_dir, html=True), name="preview-webgl")

    if WEB_DIR.exists():
        app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

        @app.get("/")
        def index():
            if not rt.cfg.interview.lock_condition:
                return FileResponse(WEB_DIR / "index.html")
            # [interview] lock_condition: 조건 선택(라디오)을 빼고 설정의 조건을 한 줄로만 보인다. 다른 조건은 서버도 받지 않는다
            return HTMLResponse(locked_index_html(rt))

        @app.get("/prereport")
        def prereport_page():
            """보기 전 보고 과제 화면(?session=<sid>). 확정 전에는 화면이 과제를 열지 않고, 서버도 제출을 막는다."""
            return FileResponse(WEB_DIR / "prereport.html")

    return app


def build_config(args: argparse.Namespace) -> Config:
    cfg = load_config(args.config)
    return cfg.with_overrides(**{
        "llm.backend": args.backend, "llm.model": args.model, "interview.condition": args.condition,
        "guard.model_backend": "none" if args.no_guard_model else None,
        "session.researcher_contact": args.researcher_contact,
    })


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m ifs_chatbot.server", description="IFS 심상화 면담 서버")
    ap.add_argument("--config", default=os.environ.get("IFS_CHATBOT_CONFIG"),
                    help="config 이름(default|pilot|v4) 또는 .toml 경로. v4 = 실험 프로토타입 흐름(매퍼 v2, 면담 뒤 "
                         "후보 선택·조절·사전 측정 단계, 미리보기 webgl → image → 글 요약). 예: --config v4 --backend offline --condition static")
    ap.add_argument("--backend", choices=["ollama", "offline"], help="LLM 백엔드 덮어쓰기")
    ap.add_argument("--model", help="Ollama 모델 덮어쓰기 (예: gemma4:31b)")
    ap.add_argument("--condition", choices=["chatbot", "static"], help="기본 조건")
    ap.add_argument("--no-guard-model", action="store_true", help="가드 모델 없이 키워드 사전만")
    ap.add_argument("--researcher-contact", help="위기 안내에 넣을 연구자 연락처")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    import uvicorn

    cfg = build_config(args)
    rt = Runtime(cfg)
    for w in rt.warnings:
        log.warning(w)
    log.info("모델: %s (%s) / 가드: %s", rt.backend.info().get("name"), "ok" if rt.backend_ok else "사용 불가",
             rt.guard.info().get("name"))
    if args.host not in ("127.0.0.1", "localhost"):
        log.warning("127.0.0.1이 아닌 주소(%s)로 엽니다. 같은 네트워크의 다른 기기가 접속할 수 있습니다.", args.host)
    log.info("웹 데모: http://%s:%d", args.host, args.port)
    uvicorn.run(create_app(runtime=rt), host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
