"""G90: [맞는 게 없어요] 뒤 그림 고르기(G75)에서 참여자가 고른 그림이 조용히 버려지지 않게 한다.

보고된 증상(연구 책임자, 실험 세션): 생성된 그림을 골랐는데 기다리라는 문구가 '하나 더 만들고 있어요'로 읽혔고, 대기 화면의
[기다리지 않고 넘어갈게요]를 누르자 고른 그림으로 만들던 물체가 버려져 확정 물체가 생성물이 아니었다. 고친 뒤:
- 그림 고르기 안내 끝에 흐름 한 문장. 고른 그림으로 물체를 만드는 동안(phase mesh) 문구는 mesh_waiting(기다리면 보여 주고, 넘어가면
  그 물체는 쓰지 않는다고 알림). [기다리지 않고 넘어갈게요]는 그대로 둔다(연구 책임자 결정 2026-11-29) — 누르면 기록 skip(phase mesh).
- 실험 설정의 메시 단계 한도는 600초(안전 상한). 생성기가 비정상 종료하면 곧 실패. 화면은 상태 조회가 끊겼을 때만 mesh_stalled.
- 만든 물체는 후보 맨 앞(mesh_ready), 고르면 조절 화면의 현재 물체, [다 고쳤어요] 뒤 selection.json(form.asset·sources)이 그 물체.
  세션 폴더로 복사·sha256 확인이 안 되면 생성물로 확정하지 않음(CP24-2).
- 못 만들면 mesh_unavailable, 만들었지만 화면에 못 그리면 mesh_preview_dropped. 남은 그림으로 돌아가면 mesh_retry_note 그대로.
- 기록 generation.pickConfirm: 고름·메시 결과·그 뒤 단추·후보 결정, final(complete·pickedNotConfirmed·reason). [다 고쳤어요] 전에는
  중간 final(complete false, reason session_stopped).
생성기는 대역(tests/fixtures/fake_gen3d.py), LLM은 쓰지 않거나 오프라인. 모든 대사는 합성이다."""
import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from ifs_chatbot import none_gen as ng
from ifs_chatbot.config import load_config
from ifs_chatbot.controller import Runtime
from ifs_chatbot.paths import WEB_DIR, shared
from ifs_chatbot.selection import PICK_CONFIRM_VERSION, R_PREVIEW_FAILED, ui_config
from ifs_chatbot.server import create_app

sys.path.insert(0, str(Path(__file__).parent))
from test_g73_none_gen import FAKE, T_SHAPE, done_session, sel_json, wait_stage  # noqa: E402
from test_g75_image_pick import calls, fake, pcfg  # noqa: E402,F401

P15 = "selection_protocol.v0.15.json"
V04 = Draft202012Validator(json.loads(shared("schemas", "selection.v0.4.json").read_text(encoding="utf-8")))
V05 = Draft202012Validator(json.loads(shared("schemas", "selection.v0.5.json").read_text(encoding="utf-8")))
NEW = {"mesh_waiting", "mesh_ready", "mesh_unavailable", "mesh_preview_dropped", "mesh_stalled"}
FLOW = "그림을 하나 고르시면 그 그림으로 입체 물체를 만들어 보여 드려요."            # 연구 책임자 결정(2026-11-29)
TEXT = {
    "mesh_waiting": ("고르신 그림으로 입체 물체를 만들고 있어요. 시간이 조금 걸려요. 기다리시면 만든 물체를 보여 드려요. "
                     "[기다리지 않고 넘어갈게요]를 누르면 이 물체는 쓰지 않고 이어서 진행해요."),
    "mesh_ready": "고르신 그림으로 만든 물체를 맨 앞에 더했어요. 가장 가까운 것을 하나 골라 주세요. 맞는 게 없으면 [맞는 게 없어요]를 눌러 주세요.",
    "mesh_unavailable": "고르신 그림으로는 물체를 만들지 못했어요. 이어서 진행할게요.",
    "mesh_preview_dropped": "고르신 그림으로 만든 물체를 화면에 보여 드리지 못했어요. 이어서 진행할게요.",   # CP24-4
    "mesh_stalled": "화면이 멈춘 것 같아요. 실험자에게 알려 주세요.",                                       # CP24-1
}


def gcfg(tmp_path, retry=False, **kw):
    c = pcfg(tmp_path, **kw).with_overrides(**{"selection.protocol": P15})
    return c.with_overrides(**{"gen3d.on_none_mesh_retry": True}) if retry else c


def start(tmp_path, sid, retry=False, **kw):
    rt = Runtime(gcfg(tmp_path, retry=retry, **kw))
    s = done_session(rt, sid, T_SHAPE)
    f = s.selection()
    assert f.start()["stage"] == "selecting"
    return rt, s, f


def to_picking(f):
    f.select("none")
    wait_stage(f)
    assert f.stage == "picking", f.data["generation"]["afterNone"]
    return f.view()


def valid(f, v=V04):
    d = sel_json(f)
    errs = [f"{list(e.path)}: {e.message}" for e in v.iter_errors(d)]
    assert not errs, errs[:3]
    return d


def kinds(f):
    return [e["kind"] for e in f.data["generation"]["pickConfirm"]["events"]]


# ── 문구(0.15.0)·설정 ──────────────────────────────────────────────────────────
def test_protocol_015_draft_phrases():
    a = json.loads(shared("protocol", "selection_protocol.v0.14.json").read_text(encoding="utf-8"))
    b = json.loads(shared("protocol", P15).read_text(encoding="utf-8"))
    assert b["protocolVersion"] == "0.15.0" and b["status"] == "draft"
    assert b["changes"][0]["version"] == "0.15.0" and b["changes"][0]["status"] == "draft" and "G90" in b["changes"][0]["source"]
    assert b["changes"][1:] == a["changes"]
    assert set(b["phrases"]) - set(a["phrases"]) == NEW and set(a["phrases"]) <= set(b["phrases"])
    # 바뀐 것은 그림 고르기 화면 맨 위 안내 둘뿐: 앞 문장은 그대로, 끝에 흐름 한 문장(연구 책임자 결정)
    changed = {k for k in a["phrases"] if b["phrases"][k] != a["phrases"][k]}
    assert changed == {"image_pick_intro", "llm_rewrite_neutral"}
    for k in changed:
        assert b["phrases"][k]["text"] == a["phrases"][k]["text"] + " " + FLOW and b["phrases"][k]["status"] == "draft"
        assert "G90" in b["phrases"][k]["source"] and b["phrases"][k]["note"] == a["phrases"][k]["note"]
    assert b["adjustItemLabels"] == a["adjustItemLabels"] and b["premeasure"] == a["premeasure"]
    for k in NEW:
        p = b["phrases"][k]
        assert p["text"] == TEXT[k] and p["status"] == "draft" and "G90" in p["source"], k
        assert not any(w in p["text"] for w in ("치료", "진단", "내담자", "증상", "상처")), k      # 원칙 8
        assert not any(c.isascii() and c.isalpha() for c in p["text"]), k                         # 영어 없음
        assert not any(w in p["text"] for w in ("사람", "동물", "얼굴")), k                        # 왜 막혔는지 말하지 않음
    assert all("CP24" in b["phrases"][k]["source"] for k in ("mesh_preview_dropped", "mesh_stalled"))
    assert "하나 더" not in b["phrases"]["mesh_waiting"]["text"] and b["phrases"]["mesh_waiting"]["text"].startswith("고르신 그림으로")
    # 대기 문구가 단추 이름을 그대로 부른다(단추 글은 기존 키 그대로)
    assert f"[{b['phrases']['none_gen_skip_button']['text']}]" in b["phrases"]["mesh_waiting"]["text"]
    assert b["phrases"]["none_gen_skip_button"] == a["phrases"]["none_gen_skip_button"]
    assert b["phrases"]["mesh_unavailable"]["text"].startswith("고르신 그림으로는")


def test_experiment_uses_015_600s_and_runtime_serves_phrases(tmp_path):
    e = load_config("experiment")
    assert e.selection.protocol == P15 and e.gen3d.on_none_image_pick and e.gen3d.on_none_mesh_retry
    assert e.gen3d.on_none_mesh_timeout_s == 600.0                                  # G90: 안전 상한으로만(연구 책임자 결정)
    rt = Runtime(e.with_overrides(**{"llm.backend": "offline", "guard.model_backend": "none", "guard.required": False,
                                     "session.log_dir": str(tmp_path / "logs"), "preview.mode": "none"}))
    assert rt.selection_protocol.version == "0.15.0" and rt.none_gen.mesh_timeout_s == 600.0
    assert rt.none_gen.setting()["imagePick"]["meshTimeoutS"] == 600.0
    ph = ui_config(rt.selection_protocol, rt.candidate_table, {}, True)["phrases"]
    assert {k: ph[k] for k in NEW} == TEXT and ph["image_pick_intro"].endswith(FLOW) and ph["llm_rewrite_neutral"].endswith(FLOW)
    for name in ("default", "pilot", "v4", "v4-gen3d", "bridge", "mac8gb", "experiment-g82", "experiment-g85"):
        assert load_config(name).selection.protocol != P15, name                      # 다른 설정은 예전 판 그대로


# ── 고른 그림으로 만드는 동안: 넘어가기는 받고(연구 책임자 결정) 기록으로 가려냄 ─────────────────────
def test_mesh_wait_skip_accepted_and_recorded(tmp_path, fake):
    fake(delay=3.0)
    rt, s, f = start(tmp_path, "SYN-G90-SKIPMESH")
    to_picking(f)
    v = f.pick_image("1")
    an = v["afterNone"]
    assert v["stage"] == "generating" and an["phase"] == "mesh" and an["imagePicked"] is True
    out = js_generating(v, phrases())                                               # 화면: 대기 문구 + 넘어가기 단추
    assert out["texts"][0] == TEXT["mesh_waiting"] and out["buttons"] == ["none-gen-skip"]
    job = f._none_job
    v = f.skip_generation()
    assert v["stage"] == "adjusting" and v["selection"]["none"] is True and v["formAsset"] is None
    assert v["afterNone"]["status"] == "cancelled" and v["afterNone"]["participantSkippedWait"] is True
    assert js_gen_note(v, phrases()) is None                                         # 참여자가 넘어감: 안내 없음
    assert job.wait(30) and job.cancel_ev.is_set()                                  # 만들던 물체는 쓰지 않음(생성기 끔)
    time.sleep(0.3)
    ev = f.data["generation"]["pickConfirm"]["events"]
    assert [e["kind"] for e in ev][:2] == ["image_picked", "skip"] and ev[1]["phase"] == "mesh" and ev[1]["position"] == 1
    assert ev[1]["waitedS"] is not None and ev[1]["waitedS"] >= 0
    assert all(e["kind"] != "mesh_result" or e["next"] is None for e in ev)          # 늦게 온 결과는 화면을 바꾸지 않음
    assert f.stage == "adjusting"
    f.finish()
    d = valid(f)
    fin = d["generation"]["pickConfirm"]["final"]
    assert fin["complete"] is True and fin["pickedNotConfirmed"] is True and fin["reason"] == "skipped_mesh"
    assert d["form"]["asset"] is None and d["sources"]["form.type"] != "generated_chosen"
    assert "skipRefused" not in fin


def test_image_wait_and_picking_still_skippable(tmp_path, fake):
    # 그림을 고르기 전(그림 대기)도 지금처럼 넘어갈 수 있다 — 고른 그림이 없으므로 pickedNotConfirmed는 false
    fake(image="hang")
    rt, s, f = start(tmp_path, "SYN-G90-IMGSKIP")
    v = f.select("none")
    assert v["afterNone"]["phase"] == "image" and v["afterNone"]["imagePicked"] is False
    job = f._none_job
    assert f.skip_generation()["stage"] == "adjusting"
    assert job.wait(30)
    f.finish()
    fin = f.data["generation"]["pickConfirm"]["final"]
    assert fin["imagePicked"] is False and fin["pickedNotConfirmed"] is False and fin["reason"] is None


def test_api_skip_during_mesh_accepted(tmp_path, fake):
    fake(delay=3.0)
    rt = Runtime(gcfg(tmp_path))
    c = TestClient(create_app(runtime=rt, warmup=False))
    s = done_session(rt, "SYN-G90-API", T_SHAPE)
    c.post(f"/api/sessions/{s.id}/candidates")
    c.post(f"/api/sessions/{s.id}/selection", json={"candidateId": "none"})
    wait_stage(s.selection_flow)
    r = c.post(f"/api/sessions/{s.id}/selection/image-pick", json={"choice": "0"})
    assert r.status_code == 200 and r.json()["afterNone"]["phase"] == "mesh" and "skipAllowed" not in r.json()["afterNone"]
    job = s.selection_flow._none_job
    r = c.post(f"/api/sessions/{s.id}/selection/none-gen/skip")
    assert r.status_code == 200 and r.json()["stage"] == "adjusting"
    assert job.wait(30)
    assert c.get("/api/selection/config").json()["phrases"]["mesh_waiting"] == TEXT["mesh_waiting"]
    assert not any(e["type"] == "selection:none_gen_skip_refused" for e in s.log.data["events"])


def test_mesh_wait_without_skip_gives_object(tmp_path, fake):
    # 기다리면 만든 물체가 후보 맨 앞에 나온다
    fake(delay=1.5)
    rt, s, f = start(tmp_path, "SYN-G90-WAIT")
    to_picking(f)
    f.pick_image("1")
    wait_stage(f)
    v = f.view()
    assert v["stage"] == "selecting" and v["candidates"][0].get("afterNone") is True and v["afterNone"]["imagePicked"] is True
    assert js_ready_text(v, phrases()) == TEXT["mesh_ready"]
    ev = f.data["generation"]["pickConfirm"]["events"]
    assert [e["kind"] for e in ev] == ["image_picked", "mesh_result"]
    assert ev[0]["position"] == 1 and ev[0]["seed"] == 1 and ev[1]["status"] == "ok" and ev[1]["next"] == "selecting"
    assert ev[1]["candidateId"] == v["candidates"][0]["id"]
    assert f.data["generation"]["pickConfirm"]["version"] == PICK_CONFIRM_VERSION


# ── 끝에서 끝까지: 만든 물체를 골라 확정하면 기록과 Unity 선택 파일이 그 물체 ───────────────────────
def test_end_to_end_generated_is_current_and_confirmed(tmp_path, fake):
    rt, s, f = start(tmp_path, "SYN-G90-E2E")
    to_picking(f)
    f.pick_image("2")
    wait_stage(f)
    v = f.view()
    gen = v["candidates"][0]
    assert gen["afterNone"] is True and gen["generated"] is True
    v = f.select(gen["id"])
    # 조절 화면의 현재 물체 = 만든 물체(미리보기가 그 GLB를 그림)
    assert v["stage"] == "adjusting" and v["currentAsset"]["glbSha256"] == gen["asset"]["glbSha256"]
    assert v["formAsset"]["candidateId"] == gen["id"] and v["formAsset"]["origin"] == ng.ORIGIN
    ov, asset = f.preview_target("current")
    assert asset is not None and asset["glbSha256"] == gen["asset"]["glbSha256"]
    f.adjust("size", f.item_values("size")[0])                                    # 형태가 아닌 조절은 생성 형태를 버리지 않음
    assert f.view()["currentAsset"]["glbSha256"] == gen["asset"]["glbSha256"]
    f.finish()
    d = valid(f)
    fa = d["form"]["asset"]
    assert fa["candidateId"] == gen["id"] and fa["origin"] == ng.ORIGIN and fa["glbSha256"] == gen["asset"]["glbSha256"]
    glb = f.dir / fa["glb"]
    assert glb.is_file() and hashlib.sha256(glb.read_bytes()).hexdigest() == fa["glbSha256"]     # 러너가 읽는 상대 파일
    assert (f.dir / fa["sidecar"]).is_file()
    assert d["sources"]["form.type"] == "generated_chosen"
    assert d["sourceDetails"]["form.type"]["generatedAsset"]["candidateId"] == gen["id"]
    assert d["selection"]["selectedCandidateId"] == gen["id"] and d["selection"]["none"] is False
    an = d["generation"]["afterNone"]
    assert an["chosen"] is True and an["imagePick"]["pickedPosition"] == 2 and an["seed"] == fa["seed"] == 2
    pc = d["generation"]["pickConfirm"]
    assert [e["kind"] for e in pc["events"]] == ["image_picked", "mesh_result", "candidate_decision"]
    assert pc["events"][2]["decision"] == "generated_chosen"
    fin = pc["final"]
    assert fin["imagePicked"] and fin["meshMade"] == 1 and fin["generatedShown"] and fin["generatedChosen"]
    assert fin["pickedNotConfirmed"] is False and fin["reason"] is None and fin["formTypeSource"] == "generated_chosen"
    assert fin["formAssetId"] == fa["assetId"]
    out = f.final()
    assert Path(out["selectionPath"]).name == "selection.json" and out["selection"]["form"]["asset"]["glb"] == fa["glb"]


def test_end_to_end_experiment_config(tmp_path, fake):
    # 실험 설정 그대로(문구 0.15·G77·G82·G85 켬, 기록 0.5) + 대역 생성기·대역 미리보기 플레이어
    cfg = load_config("experiment").with_overrides(**{
        "llm.backend": "offline", "guard.model_backend": "none", "guard.required": False,
        "session.log_dir": str(tmp_path / "logs"), "preview.mode": "image", "preview.image_player": "fake",
        "gen3d.assets_dir": str(tmp_path / "gen3d-out"), "gen3d.on_none_python": sys.executable,
        "gen3d.on_none_script": str(FAKE), "gen3d.on_none_image_timeout_s": 60.0, "gen3d.on_none_mesh_timeout_s": 60.0})
    rt = Runtime(cfg)
    from test_g79_color_ring import done as done_chatbot              # 실험 설정은 면담 조건이 chatbot으로 고정
    s = done_chatbot(rt, "SYN-G90-EXP", T_SHAPE)
    f = s.selection()
    f.start()
    to_picking(f)
    v = f.pick_image("0")
    assert v["afterNone"]["phase"] == "mesh" and js_generating(v, phrases())["texts"][0] == TEXT["mesh_waiting"]
    wait_stage(f)                                                                   # 기다림(넘어가지 않음)
    v = f.view()
    gid = v["candidates"][0]["id"]
    assert v["stage"] == "selecting" and v["candidates"][0]["afterNone"] is True
    f.select(gid)
    f.finish()
    d = valid(f, V05)
    assert d["formatVersion"] == "ifs-selection/0.5" and d["protocol"]["protocolVersion"] == "0.15.0"
    assert d["sources"]["form.type"] == "generated_chosen" and d["form"]["asset"]["candidateId"] == gid
    assert d["generation"]["pickConfirm"]["final"]["pickedNotConfirmed"] is False


# ── 확정되지 않은 경로: 기록에서 가려냄, 안내 문구 ─────────────────────────────────────────
def test_form_edit_drops_asset_recorded_as_not_confirmed(tmp_path, fake):
    rt, s, f = start(tmp_path, "SYN-G90-FORM")
    to_picking(f)
    f.pick_image("0")
    wait_stage(f)
    f.select(f.view()["candidates"][0]["id"])
    vals = f.item_values("form")
    cur = f.view()["current"]["items"]["form"]
    f.adjust("form", next(x for x in vals if x != cur))                           # 참여자가 형태를 바꿈 → 생성 형태를 쓰지 않음
    f.finish()
    fin = f.data["generation"]["pickConfirm"]["final"]
    assert f.data["form"]["asset"] is None and fin["generatedChosen"] is True
    assert fin["pickedNotConfirmed"] is True and fin["reason"] == "form_edited" and fin["formAssetDropped"]["reason"] == "form_edited"


def test_mesh_gate_retry_then_skip(tmp_path, fake, monkeypatch):
    monkeypatch.setenv("FAKE_GEN3D_MESH_GATE_SEEDS", "0")
    rt, s, f = start(tmp_path, "SYN-G90-RETRY", retry=True)
    to_picking(f)
    f.pick_image("0")
    wait_stage(f)
    v = f.view()
    # 관문에 막혀 남은 그림으로 돌아옴: '고르신 그림으로는 물체를 만들지 못했어요. 남은 그림 가운데 하나를 골라 주세요.'
    assert v["stage"] == "picking" and v["meshRetry"]["text"] == f.protocol.text("mesh_retry_note")
    assert v["meshRetry"]["text"].startswith("고르신 그림으로는")
    ev = f.data["generation"]["pickConfirm"]["events"]
    assert ev[-1]["kind"] == "mesh_result" and ev[-1]["status"] == "blocked" and ev[-1]["next"] == "picking_retry"
    assert ev[-1]["position"] == 0 and ev[-1]["seed"] == 0 and ev[-1]["blockReason"] == "person_like"
    f.skip_generation()                                                            # 고르기 화면의 [넘어갈게요]는 지금처럼
    f.finish()
    fin = f.data["generation"]["pickConfirm"]["final"]
    assert kinds(f) == ["image_picked", "mesh_result", "skip"] and f.data["generation"]["pickConfirm"]["events"][-1]["afterMeshRetry"]
    assert fin["pickedNotConfirmed"] is True and fin["reason"] == "skipped_pick" and fin["meshMade"] == 0
    assert f.data["sources"]["form.type"] != "generated_chosen"


def test_mesh_gate_without_retry_says_chosen_image_failed(tmp_path, fake, monkeypatch):
    monkeypatch.setenv("FAKE_GEN3D_MESH_GATE_SEEDS", "0,1,2")
    rt, s, f = start(tmp_path, "SYN-G90-GATE", retry=True)
    to_picking(f)
    f.pick_image("0")
    wait_stage(f)
    f.pick_image(str(f.view()["imagePick"]["images"][0]["position"]))
    wait_stage(f)
    v = f.view()
    an = v["afterNone"]
    # 조절 화면 안내 = mesh_unavailable(stage.js genNote: imagePicked이고 blocked) — 아래 JS 시험이 같은 값으로 문구를 고름
    assert v["stage"] == "adjusting" and v["selection"]["none"] is True
    assert an["status"] == "blocked" and an["imagePicked"] is True and an["previewDropped"] is False
    assert js_gen_note(v, phrases()) == TEXT["mesh_unavailable"]
    f.finish()
    fin = f.data["generation"]["pickConfirm"]["final"]
    assert fin["picks"] == 2 and fin["pickedNotConfirmed"] is True and fin["reason"] == "mesh_blocked"


def test_mesh_timeout_recorded(tmp_path, fake):
    rt, s, f = start(tmp_path, "SYN-G90-TO", mesh_timeout=3.0)
    to_picking(f)
    fake(mesh="hang")
    f.pick_image("0")
    wait_stage(f, timeout=40)
    v = f.view()
    assert v["stage"] == "adjusting" and v["afterNone"]["status"] == "timeout" and v["afterNone"]["imagePicked"] is True
    assert js_gen_note(v, phrases()) == TEXT["mesh_unavailable"]
    f.finish()
    assert f.data["generation"]["pickConfirm"]["final"]["reason"] == "mesh_timeout"


def test_generated_declined_then_next_round_skip(tmp_path, fake):
    rt, s, f = start(tmp_path, "SYN-G90-DECL")
    to_picking(f)
    f.pick_image("0")
    wait_stage(f)
    v = f.select("none")                                                           # 만든 물체에도 [맞는 게 없어요] → 2회차 그림
    assert v["stage"] == "generating" and v["afterNone"]["phase"] == "image"
    wait_stage(f)
    f.skip_generation()
    f.finish()
    pc = f.data["generation"]["pickConfirm"]
    assert [e["kind"] for e in pc["events"]] == ["image_picked", "mesh_result", "candidate_decision", "skip"]
    assert pc["events"][2]["decision"] == "none"
    assert pc["final"]["pickedNotConfirmed"] is True and pc["final"]["reason"] == "skipped_pick"
    assert pc["final"]["generatedShown"] is True and pc["final"]["generatedChosen"] is False


def test_other_candidate_chosen_recorded(tmp_path, fake):
    rt, s, f = start(tmp_path, "SYN-G90-OTHER")
    to_picking(f)
    f.pick_image("0")
    wait_stage(f)
    other = f.view()["candidates"][1]["id"]
    f.select(other)
    f.finish()
    pc = f.data["generation"]["pickConfirm"]
    assert pc["events"][-1] == {**pc["events"][-1], "kind": "candidate_decision", "decision": "other_chosen", "candidateId": other}
    assert pc["final"]["reason"] == "other_candidate_chosen"


def test_preview_dropped_generated_has_note_and_record(tmp_path, fake):
    rt, s, f = start(tmp_path, "SYN-G90-DROP")
    to_picking(f)
    f.pick_image("0")
    wait_stage(f)
    gid = f.view()["candidates"][0]["id"]
    assert f.drop_generated(gid, R_PREVIEW_FAILED, "합성 실패", "client:webgl")
    v = f.view()
    assert v["stage"] == "adjusting" and v["afterNone"]["previewDropped"] is True
    assert js_gen_note(v, phrases()) == TEXT["mesh_preview_dropped"]               # 전에는 말없이 조절로 감. 만들긴 했으므로 '못 만듦'이 아님(CP24-4)
    f.finish()
    assert f.data["generation"]["pickConfirm"]["final"]["reason"] == "preview_dropped"


def test_image_pick_off_no_record_and_g73_skip_unchanged(tmp_path, fake):
    # 그림 고르기를 끈 G73 경로: 그림을 고르지 않으므로 대기 중 넘어가기는 그대로, pickConfirm 없음
    from test_g73_none_gen import cfg as g73cfg
    fake(delay=2.0)
    rt = Runtime(g73cfg(tmp_path))
    s = done_session(rt, "SYN-G90-G73", T_SHAPE)
    f = s.selection()
    f.start()
    v = f.select("none")
    assert v["stage"] == "generating" and "imagePicked" not in v["afterNone"]
    assert f.skip_generation()["stage"] == "adjusting"
    f.finish()
    assert "pickConfirm" not in f.data["generation"]


def test_participant_view_has_no_ids_paths_english_in_new_text(tmp_path, fake):
    rt, s, f = start(tmp_path, "SYN-G90-PRIV")
    to_picking(f)
    v = f.pick_image("0")
    shown = js_generating(v, phrases())
    assert shown["texts"] == [TEXT["mesh_waiting"], phrases()["none_gen_skip_button"]]
    assert s.id not in json.dumps(shown, ensure_ascii=False) and str(tmp_path) not in json.dumps(shown, ensure_ascii=False)
    wait_stage(f)


# ── 화면(stage.js): 함수 몸을 그대로 떼어 node로 돌림 ────────────────────────────────────────
def phrases():
    return {k: x["text"] for k, x in json.loads(shared("protocol", P15).read_text(encoding="utf-8"))["phrases"].items()}


def phrases_014():
    return {k: x["text"] for k, x in json.loads(shared("protocol", "selection_protocol.v0.14.json").read_text(encoding="utf-8"))
            ["phrases"].items()}


JS = (WEB_DIR / "stage.js").read_text(encoding="utf-8")
STUB = r"""
const el = (tag, attrs, ...kids) => ({ tag, attrs: attrs || {}, kids: kids.flat() });
const intro = (t) => el("p", { class: "msg bot stage-top" }, t);
const call = () => {}; const pollGenerating = () => {}; const S = { sid: "x" };
const [view, PH] = JSON.parse(require("fs").readFileSync(0, "utf8"));
const phrase = (id) => PH[id] || "";
const texts = (n) => typeof n === "string" ? [n] : (n && n.kids ? n.kids.flatMap(texts) : []);
const buttons = (n) => n && n.kids ? [...(n.tag === "button" ? [n.attrs["data-fkey"]] : []), ...n.kids.flatMap(buttons)] : [];
"""


def _node(body: str, view: dict, ph: dict):
    if shutil.which("node") is None:
        pytest.skip("node 없음")
    r = subprocess.run(["node", "-e", STUB + body], input=json.dumps([view, ph], ensure_ascii=False), capture_output=True,
                       text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def _fn(name: str) -> str:
    m = re.search(r"\n  function " + name + r"\([^)]*\) \{[\s\S]*?\n  \}\n", JS)
    assert m, name
    return m.group(0)


MESH_HELPERS = (re.search(r"\n  const MESH_MAX_FAILS = [^\n]*\n", JS).group(0) + _fn("meshWaitTrack") + _fn("meshWaitCheck"))


def js_generating(view, ph, mesh_wait=None):
    pre = f"S.meshWait = {json.dumps(mesh_wait)};" if mesh_wait is not None else ""
    return _node(MESH_HELPERS + _fn("drawGenerating") + pre + "const parts = drawGenerating(view);"
                 "process.stdout.write(JSON.stringify({texts: parts.flatMap(texts), buttons: parts.flatMap(buttons), "
                 "spinner: JSON.stringify(parts).includes('gen-spinner')}));", view, ph)


def js_gen_note(view, ph):
    m = re.search(r"const an = v\.afterNone;\s*const genNote = [\s\S]*?\] : \[\];", JS)
    assert m
    out = _node("const v = view;" + m.group(0) + "process.stdout.write(JSON.stringify(genNote.length ? texts(genNote[0]) : []));",
                view, ph)
    return out[0] if out else None


def js_ready_text(view, ph):
    m = re.search(r"const ready = !!\(v\.afterNone[^\n]*\n[\s\S]*?const readyKey = [^\n]*\n", JS)
    assert m
    return _node("const v = view;" + m.group(0) + "process.stdout.write(JSON.stringify(phrase(ready ? readyKey : 'candidates_intro')));",
                 view, ph)


def test_web_mesh_wait_text_and_skip_button():
    mesh = {"stage": "generating", "afterNone": {"phase": "mesh", "imagePicked": True}}
    out = js_generating(mesh, phrases())                                            # 연구 책임자 결정: 단추는 그대로 둔다
    assert out["texts"] == [TEXT["mesh_waiting"], phrases()["none_gen_skip_button"]] and out["buttons"] == ["none-gen-skip"]
    old = js_generating(mesh, phrases_014())                                       # 예전 판 문구: 글만 none_gen_waiting
    assert old["texts"][0] == phrases_014()["none_gen_waiting"] and old["buttons"] == ["none-gen-skip"]
    img = {"stage": "generating", "afterNone": {"phase": "image", "rewriteOn": True, "imagePicked": False}}
    out = js_generating(img, phrases())
    assert out["texts"] == [phrases()["llm_rewrite_waiting"], phrases()["none_gen_skip_button"]] and out["buttons"] == ["none-gen-skip"]
    g73 = {"stage": "generating", "afterNone": {"status": "running"}}               # G73(그림 고르기 끔): 그대로
    out = js_generating(g73, phrases())
    assert out["texts"][0] == phrases()["none_gen_waiting"] and out["buttons"] == ["none-gen-skip"]


def test_web_ready_and_unavailable_texts():
    cands = [{"id": "g", "afterNone": True}, {"id": "c0"}]
    picked = {"afterNone": {"status": "ok", "imagePicked": True}, "candidates": cands}
    assert js_ready_text(picked, phrases()) == TEXT["mesh_ready"]
    assert js_ready_text(picked, phrases_014()) == phrases_014()["none_gen_ready"]
    assert js_ready_text({"afterNone": {"status": "ok"}, "candidates": cands}, phrases()) == phrases()["none_gen_ready"]
    sel_none = {"none": True}
    # 그림을 고르기 전에 끝난 경우(그림 모두 관문·[그 말이 아니에요])는 예전 문구
    assert js_gen_note({"afterNone": {"status": "blocked", "imagePicked": False}, "selection": sel_none}, phrases()) \
        == phrases()["none_gen_unavailable"]
    assert js_gen_note({"afterNone": {"status": "declined", "basisRejected": True, "imagePicked": False}, "selection": sel_none},
                       phrases()) == phrases()["none_gen_unavailable"]
    # 참여자가 넘어간 경우(cancelled)·[이 중에는 없어요](declined)는 안내 없음 — 지금과 같음
    assert js_gen_note({"afterNone": {"status": "cancelled", "imagePicked": True}, "selection": sel_none}, phrases()) is None
    assert js_gen_note({"afterNone": {"status": "declined", "imagePicked": False}, "selection": sel_none}, phrases()) is None
    for st in ("blocked", "failed", "timeout"):
        assert js_gen_note({"afterNone": {"status": st, "imagePicked": True}, "selection": sel_none}, phrases()) == TEXT["mesh_unavailable"]
    # CP24-4: 만들었지만 화면에 그리지 못함 / CP24-2: 복사 실패 / G73(그림 안 고름)의 미리보기 탈락은 예전처럼 안내 없음
    ok_none = {"status": "ok", "imagePicked": True}
    assert js_gen_note({"afterNone": {**ok_none, "previewDropped": True}, "selection": sel_none}, phrases()) == TEXT["mesh_preview_dropped"]
    assert js_gen_note({"afterNone": {**ok_none, "assetCopyFailed": True}, "selection": sel_none}, phrases()) == TEXT["mesh_unavailable"]
    assert js_gen_note({"afterNone": {"status": "ok", "previewDropped": True}, "selection": sel_none}, phrases()) is None


# ── Codex CP24 판정 뒤(연구 책임자 결정 2026-11-29로 1번을 줄임) ─────────────────────────────────────
# CP24-1: 대기 화면은 시간으로 끊지 않고 상태 조회 연속 실패·404일 때만 고정 안내 · 생성기 비정상 종료는 곧 회수(서버)
def test_web_mesh_wait_stalls_only_on_poll_failures():
    view = {"stage": "generating", "afterNone": {"phase": "mesh", "round": 0, "startedAt": "t0", "imagePicked": True}}
    body = ("const now = 1000000; const w = meshWaitTrack(view, now, null);"
            "const out = {same: meshWaitTrack(view, now + 5000, w) === w, hasDeadline: 'deadline' in w};"
            "const a = meshWaitTrack(view, now, null); for (let i = 0; i < 1000; i++) meshWaitCheck(a, false, 200); out.longWait = a.stalled;"
            "const b = meshWaitTrack(view, now, null); for (let i = 0; i < 4; i++) meshWaitCheck(b, true, 500); out.four = b.stalled;"
            "meshWaitCheck(b, true, undefined); out.five = b.stalled;"
            "const c = meshWaitTrack(view, now, null); meshWaitCheck(c, true, 500); meshWaitCheck(c, false, 200); out.reset = c.fails;"
            "meshWaitCheck(c, true, 404); out.notFound = c.stalled;"
            "out.otherPhase = meshWaitTrack({stage: 'generating', afterNone: {phase: 'image'}}, now, null);"
            "process.stdout.write(JSON.stringify(out));")
    out = _node(MESH_HELPERS + body, view, phrases())
    assert out == {"same": True, "hasDeadline": False, "longWait": None, "four": None, "five": "poll_failed",
                   "reset": 0, "notFound": "not_found", "otherPhase": None}
    stalled = {"key": "0|t0", "startMs": 0, "fails": 5, "stalled": "poll_failed"}
    out = js_generating(view, phrases(), mesh_wait=stalled)
    assert out["texts"][0] == TEXT["mesh_stalled"] and out["buttons"] == [] and out["spinner"] is False
    out = js_generating(view, phrases(), mesh_wait={**stalled, "fails": 0, "stalled": None})
    assert out["texts"][0] == TEXT["mesh_waiting"] and out["buttons"] == ["none-gen-skip"] and out["spinner"] is True
    js = (WEB_DIR / "stage.js").read_text(encoding="utf-8")
    assert "/selection/wait-stalled" in js and "pollGet(" in js and "MESH_GRACE_S" not in js


def test_api_wait_stalled_is_recorded_and_changes_nothing(tmp_path, fake):
    fake(mesh="hang")
    rt = Runtime(gcfg(tmp_path))
    c = TestClient(create_app(runtime=rt, warmup=False))
    s = done_session(rt, "SYN-G90-STALL", T_SHAPE)
    c.post(f"/api/sessions/{s.id}/candidates")
    c.post(f"/api/sessions/{s.id}/selection", json={"candidateId": "none"})
    wait_stage(s.selection_flow)
    c.post(f"/api/sessions/{s.id}/selection/image-pick", json={"choice": "0"})
    job = s.selection_flow._none_job
    for bad in ("bogus", "deadline"):                                               # 시간 사유는 없앴다
        assert c.post(f"/api/sessions/{s.id}/selection/wait-stalled", json={"reason": bad}).status_code == 422
    r = c.post(f"/api/sessions/{s.id}/selection/wait-stalled", json={"reason": "poll_failed", "waitedS": 211.0})
    assert r.status_code == 200 and r.json()["stage"] == "generating" and not job.cancel_ev.is_set()
    ev = s.selection_flow.data["generation"]["pickConfirm"]["events"]
    assert ev[-1]["kind"] == "wait_stalled" and ev[-1]["reason"] == "poll_failed" and ev[-1]["waitedS"] == 211.0
    assert any(e["type"] == "selection:wait_stalled" for e in s.log.data["events"])
    s.selection_flow.cancel_generation("test_end")
    assert job.wait(30)


def test_mesh_generator_crash_fails_fast_not_at_600s(tmp_path, fake):
    rt, s, f = start(tmp_path, "SYN-G90-CRASH", mesh_timeout=600.0)
    to_picking(f)
    fake(mesh="crash")
    t = time.monotonic()
    f.pick_image("0")
    wait_stage(f, timeout=60)
    an = f.data["generation"]["afterNone"]
    assert f.stage == "adjusting" and an["status"] == "failed" and time.monotonic() - t < 30     # 상한(600초)을 기다리지 않음
    assert js_gen_note(f.view(), phrases()) == TEXT["mesh_unavailable"]


def test_mesh_limit_counts_queue_wait(tmp_path, fake, monkeypatch):
    # 앞 작업의 모델 재적재를 기다린 시간도 한도에 든다: 예약한 때가 한도보다 오래 전이면 생성기를 띄우지 않고 시간 초과
    real = ng.NoneGenJob

    class OldJob(real):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            if self.kind == "mesh":
                self.queued_at -= 100.0
    rt, s, f = start(tmp_path, "SYN-G90-QUEUE", mesh_timeout=30.0)
    to_picking(f)
    monkeypatch.setattr(ng, "NoneGenJob", OldJob)
    n = len(calls(tmp_path))
    f.pick_image("0")
    wait_stage(f, timeout=60)
    an = f.data["generation"]["afterNone"]
    assert an["status"] == "timeout" and "시작 전" in an["error"] and an["timing"]["queuedS"] >= 100
    assert len(calls(tmp_path)) == n                                                # 생성기를 띄우지 않음


# CP24-2: 복사·sha256 확인이 된 때만 생성물로 확정
def test_asset_copy_failure_is_not_confirmed(tmp_path, fake):
    rt, s, f = start(tmp_path, "SYN-G90-COPY")
    to_picking(f)
    f.pick_image("0")
    wait_stage(f)
    gid = f.view()["candidates"][0]["id"]
    Path(f._asset_paths[gid]).write_bytes(b"changed after showing")                 # 보여 준 GLB와 다른 바이트 → sha256 불일치
    v = f.select(gid)
    assert v["stage"] == "adjusting" and v["selection"]["none"] is True and v["selection"]["assetCopyFailed"] is True
    assert v["selection"]["attemptedCandidateId"] == gid and v["formAsset"] is None and v["currentAsset"] is None
    assert v["afterNone"]["assetCopyFailed"] is True and js_gen_note(v, phrases()) == TEXT["mesh_unavailable"]
    f.finish()
    d = valid(f)
    assert d["form"]["asset"] is None and d["sources"]["form.type"] != "generated_chosen"
    assert d["generation"]["assetCopyFailed"]["reason"] == "glb_sha256_mismatch"
    fin = d["generation"]["pickConfirm"]["final"]
    assert fin["complete"] is True and fin["pickedNotConfirmed"] is True and fin["reason"] == "asset_copy_failed"
    assert not list(f.dir.glob("form-asset-*.glb"))
    assert any(e["type"] == "selection:form_asset_copy_failed" for e in s.log.data["events"])


# CP24-3: [다 고쳤어요] 전에 끝난 세션에도 final
def test_unfinished_session_has_incomplete_final(tmp_path, fake):
    fake(mesh="hang")
    rt = Runtime(gcfg(tmp_path))
    app = create_app(runtime=rt, warmup=False)
    with TestClient(app) as c:
        s = done_session(rt, "SYN-G90-STOP", T_SHAPE)
        c.post(f"/api/sessions/{s.id}/candidates")
        c.post(f"/api/sessions/{s.id}/selection", json={"candidateId": "none"})
        wait_stage(s.selection_flow)
        c.post(f"/api/sessions/{s.id}/selection/image-pick", json={"choice": "1"})
        fin = sel_json(s.selection_flow)["generation"]["pickConfirm"]["final"]
        assert fin["complete"] is False and fin["imagePicked"] is True and fin["pickedNotConfirmed"] is True
        assert fin["reason"] == "session_stopped" and fin["state"]["stage"] == "generating" and fin["state"]["meshStatus"] == "running"
        job = s.selection_flow._none_job
    # 서버 종료(lifespan): 끝난 사유를 사건으로 남기고 생성은 끈다
    assert job.wait(30)
    pc = sel_json(s.selection_flow)["generation"]["pickConfirm"]
    kinds_ = [e["kind"] for e in pc["events"]]
    assert "session_closed" in kinds_ and pc["events"][kinds_.index("session_closed")]["reason"] == "server_shutdown"
    assert pc["final"]["complete"] is False and pc["final"]["reason"] == "session_stopped"


def test_finished_session_final_is_complete(tmp_path, fake):
    rt, s, f = start(tmp_path, "SYN-G90-DONE")
    to_picking(f)
    f.pick_image("0")
    wait_stage(f)
    assert sel_json(f)["generation"]["pickConfirm"]["final"]["complete"] is False      # 후보 화면(아직 확정 전)
    f.select(f.view()["candidates"][0]["id"])
    f.finish()
    f.note_session_closed("server_shutdown")                                          # 끝난 뒤의 종료는 아무것도 바꾸지 않음
    pc = sel_json(f)["generation"]["pickConfirm"]
    assert pc["final"]["complete"] is True and "session_closed" not in [e["kind"] for e in pc["events"]]


# CP24-5: 빠진 시험
def test_second_pick_after_mesh_retry_skip_accepted_and_recorded(tmp_path, fake, monkeypatch):
    monkeypatch.setenv("FAKE_GEN3D_MESH_GATE_SEEDS", "0")
    fake(delay=2.0)
    rt = Runtime(gcfg(tmp_path, retry=True))
    c = TestClient(create_app(runtime=rt, warmup=False))
    s = done_session(rt, "SYN-G90-RETRY2", T_SHAPE)
    c.post(f"/api/sessions/{s.id}/candidates")
    c.post(f"/api/sessions/{s.id}/selection", json={"candidateId": "none"})
    wait_stage(s.selection_flow)
    c.post(f"/api/sessions/{s.id}/selection/image-pick", json={"choice": "0"})
    wait_stage(s.selection_flow)
    v = c.get(f"/api/sessions/{s.id}/selection").json()
    assert v["stage"] == "picking" and v["meshRetry"]
    pos = v["imagePick"]["images"][0]["position"]
    v = c.post(f"/api/sessions/{s.id}/selection/image-pick", json={"choice": str(pos)}).json()
    assert v["stage"] == "generating" and v["afterNone"]["phase"] == "mesh"
    assert js_generating(v, phrases())["buttons"] == ["none-gen-skip"]
    job = s.selection_flow._none_job
    r = c.post(f"/api/sessions/{s.id}/selection/none-gen/skip")
    assert r.status_code == 200 and r.json()["stage"] == "adjusting"
    assert job.wait(30)
    c.post(f"/api/sessions/{s.id}/adjust/finish")
    pc = sel_json(s.selection_flow)["generation"]["pickConfirm"]
    kinds_ = [e["kind"] for e in pc["events"]]
    assert kinds_[:4] == ["image_picked", "mesh_result", "image_picked", "skip"]
    assert pc["events"][3]["phase"] == "mesh" and pc["events"][3]["afterMeshRetry"] is True and pc["events"][3]["position"] == pos
    assert pc["final"]["complete"] is True and pc["final"]["pickedNotConfirmed"] is True and pc["final"]["reason"] == "skipped_mesh"


def test_form_changed_then_reverted_keeps_asset(tmp_path, fake):
    rt, s, f = start(tmp_path, "SYN-G90-REVERT")
    to_picking(f)
    f.pick_image("0")
    wait_stage(f)
    gen = f.view()["candidates"][0]
    f.select(gen["id"])
    first = f.view()["current"]["items"]["form"]
    f.adjust("form", next(x for x in f.item_values("form") if x != first))
    assert f.view()["currentAsset"] is None                                         # 바꾼 동안은 그 형태가 보임
    f.adjust("form", first)
    assert f.view()["currentAsset"]["glbSha256"] == gen["asset"]["glbSha256"]      # 되돌리면 만든 물체
    f.finish()
    d = valid(f)
    assert d["form"]["asset"]["glbSha256"] == gen["asset"]["glbSha256"] and d["sources"]["form.type"] == "generated_chosen"
    assert (f.dir / d["form"]["asset"]["glb"]).is_file() and d["generation"]["assetDropped"] is None
    assert d["generation"]["pickConfirm"]["final"]["pickedNotConfirmed"] is False


def test_form_changed_and_kept_drops_asset_in_selection_file(tmp_path, fake):
    rt, s, f = start(tmp_path, "SYN-G90-KEEPCHG")
    to_picking(f)
    f.pick_image("0")
    wait_stage(f)
    f.select(f.view()["candidates"][0]["id"])
    first = f.view()["current"]["items"]["form"]
    f.adjust("form", next(x for x in f.item_values("form") if x != first))
    f.finish()
    d = valid(f)                                                                    # Unity가 읽는 selection.json
    assert d["form"]["asset"] is None and d["sources"]["form.type"] != "generated_chosen"
    assert "edited" in (d["sources"]["form.type"], d["sources"]["form.base"])     # 참여자가 바꾼 형태가 그려짐
    assert d["generation"]["assetDropped"]["reason"] == "form_edited"
    assert d["generation"]["pickConfirm"]["final"]["reason"] == "form_edited"


def test_polling_during_mesh_does_not_cancel(tmp_path, fake):
    fake(delay=2.0)
    rt = Runtime(gcfg(tmp_path))
    c = TestClient(create_app(runtime=rt, warmup=False))
    s = done_session(rt, "SYN-G90-POLL", T_SHAPE)
    c.post(f"/api/sessions/{s.id}/candidates")
    c.post(f"/api/sessions/{s.id}/selection", json={"candidateId": "none"})
    wait_stage(s.selection_flow)
    c.post(f"/api/sessions/{s.id}/selection/image-pick", json={"choice": "0"})
    job = s.selection_flow._none_job
    for _ in range(8):                                                              # 새로 고침·화면 조회
        v = c.get(f"/api/sessions/{s.id}/selection").json()
        assert v["stage"] in ("generating", "selecting")
        c.get("/api/selection/config")
        time.sleep(0.1)
    assert not job.cancel_ev.is_set()
    wait_stage(s.selection_flow)
    v = c.get(f"/api/sessions/{s.id}/selection").json()
    assert v["stage"] == "selecting" and v["candidates"][0]["afterNone"] is True
