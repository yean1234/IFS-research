"""G90: [맞는 게 없어요] 뒤 그림 고르기(G75)에서 참여자가 고른 그림이 조용히 버려지지 않게 한다.

보고된 증상(연구 책임자, 실험 세션): 생성된 그림을 골랐는데 기다리라는 문구가 '하나 더 만들고 있어요'로 읽혔고, 대기 화면의
[기다리지 않고 넘어갈게요]를 누르자 고른 그림으로 만들던 물체가 버려져 확정 물체가 생성물이 아니었다. 고친 뒤:
- 고른 그림으로 물체를 만드는 동안(phase mesh) 문구는 mesh_waiting, 넘어가기 단추 없음, 서버도 넘어가기를 받지 않음(409).
- 만든 물체는 후보 맨 앞(mesh_ready), 고르면 조절 화면의 현재 물체, [다 고쳤어요] 뒤 selection.json(form.asset·sources)이 그 물체.
- 못 만들면 '고르신 그림으로는 물체를 만들지 못했어요'(mesh_unavailable). 남은 그림으로 돌아가면 mesh_retry_note 그대로.
- 기록 generation.pickConfirm: 고름·메시 결과·그 뒤 단추·후보 결정, final.pickedNotConfirmed·reason.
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
from ifs_chatbot.selection import PICK_CONFIRM_VERSION, R_PREVIEW_FAILED, SelectionError, ui_config
from ifs_chatbot.server import create_app

sys.path.insert(0, str(Path(__file__).parent))
from test_g73_none_gen import FAKE, T_SHAPE, done_session, sel_json, wait_stage  # noqa: E402
from test_g75_image_pick import calls, fake, pcfg  # noqa: E402,F401

P15 = "selection_protocol.v0.15.json"
V04 = Draft202012Validator(json.loads(shared("schemas", "selection.v0.4.json").read_text(encoding="utf-8")))
V05 = Draft202012Validator(json.loads(shared("schemas", "selection.v0.5.json").read_text(encoding="utf-8")))
NEW = {"mesh_waiting", "mesh_ready", "mesh_unavailable"}
TEXT = {
    "mesh_waiting": "고르신 그림으로 물체를 만들고 있어요. 시간이 조금 걸리니 잠시만 기다려 주세요.",
    "mesh_ready": "고르신 그림으로 만든 물체를 맨 앞에 더했어요. 가장 가까운 것을 하나 골라 주세요. 맞는 게 없으면 [맞는 게 없어요]를 눌러 주세요.",
    "mesh_unavailable": "고르신 그림으로는 물체를 만들지 못했어요. 이어서 진행할게요.",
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
def test_protocol_015_adds_three_draft_phrases_only():
    a = json.loads(shared("protocol", "selection_protocol.v0.14.json").read_text(encoding="utf-8"))
    b = json.loads(shared("protocol", P15).read_text(encoding="utf-8"))
    assert b["protocolVersion"] == "0.15.0" and b["status"] == "draft"
    assert b["changes"][0]["version"] == "0.15.0" and b["changes"][0]["status"] == "draft" and "G90" in b["changes"][0]["source"]
    assert b["changes"][1:] == a["changes"]
    assert set(b["phrases"]) - set(a["phrases"]) == NEW and set(a["phrases"]) <= set(b["phrases"])
    assert all(b["phrases"][k] == a["phrases"][k] for k in a["phrases"])          # 기존 문구는 글·주석 모두 그대로
    assert b["adjustItemLabels"] == a["adjustItemLabels"] and b["premeasure"] == a["premeasure"]
    for k in NEW:
        p = b["phrases"][k]
        assert p["text"] == TEXT[k] and p["status"] == "draft" and "G90" in p["source"], k
        assert not any(w in p["text"] for w in ("치료", "진단", "내담자", "증상", "상처")), k      # 원칙 8
        assert not any(c.isascii() and c.isalpha() for c in p["text"]), k                         # 영어 없음
        assert not any(w in p["text"] for w in ("사람", "동물", "얼굴")), k                        # 왜 막혔는지 말하지 않음
    assert "하나 더" not in b["phrases"]["mesh_waiting"]["text"] and b["phrases"]["mesh_waiting"]["text"].startswith("고르신 그림으로")
    assert b["phrases"]["mesh_unavailable"]["text"].startswith("고르신 그림으로는")
    # 넘어가기 단추 문구는 바꾸지 않음(그림 대기·고르기 화면에서는 계속 씀)
    assert b["phrases"]["none_gen_skip_button"]["text"] == "기다리지 않고 넘어갈게요"


def test_experiment_uses_015_and_runtime_serves_phrases(tmp_path):
    e = load_config("experiment")
    assert e.selection.protocol == P15 and e.gen3d.on_none_image_pick and e.gen3d.on_none_mesh_retry
    rt = Runtime(e.with_overrides(**{"llm.backend": "offline", "guard.model_backend": "none", "guard.required": False,
                                     "session.log_dir": str(tmp_path / "logs"), "preview.mode": "none"}))
    assert rt.selection_protocol.version == "0.15.0"
    ph = ui_config(rt.selection_protocol, rt.candidate_table, {}, True)["phrases"]
    assert {k: ph[k] for k in NEW} == TEXT
    for name in ("default", "pilot", "v4", "v4-gen3d", "bridge", "mac8gb", "experiment-g82", "experiment-g85"):
        assert load_config(name).selection.protocol != P15, name                      # 다른 설정은 예전 판 그대로


# ── 고른 그림으로 만드는 동안: 넘어가기를 받지 않음 ───────────────────────────────────────
def test_mesh_wait_refuses_skip_and_keeps_making(tmp_path, fake):
    fake(delay=1.5)
    rt, s, f = start(tmp_path, "SYN-G90-WAIT")
    to_picking(f)
    v = f.pick_image("1")
    an = v["afterNone"]
    assert v["stage"] == "generating" and an["phase"] == "mesh" and an["imagePicked"] is True and an["skipAllowed"] is False
    job = f._none_job
    with pytest.raises(SelectionError):
        f.skip_generation()
    assert f.stage == "generating" and not job.cancel_ev.is_set()                  # 만들던 물체를 버리지 않음
    wait_stage(f)
    v = f.view()
    assert v["stage"] == "selecting" and v["candidates"][0].get("afterNone") is True and v["afterNone"]["imagePicked"] is True
    assert kinds(f) == ["image_picked", "skip_refused", "mesh_result"]
    ev = f.data["generation"]["pickConfirm"]["events"]
    assert ev[0]["position"] == 1 and ev[0]["seed"] == 1 and ev[2]["status"] == "ok" and ev[2]["next"] == "selecting"
    assert ev[2]["candidateId"] == v["candidates"][0]["id"]
    assert f.data["generation"]["pickConfirm"]["version"] == PICK_CONFIRM_VERSION
    assert any(e["type"] == "selection:none_gen_skip_refused" for e in s.log.data["events"])


def test_image_wait_and_picking_still_skippable(tmp_path, fake):
    # 그림을 고르기 전(그림 대기·고르기 화면)은 지금처럼 넘어갈 수 있다
    fake(image="hang")
    rt, s, f = start(tmp_path, "SYN-G90-IMGSKIP")
    v = f.select("none")
    assert v["afterNone"]["phase"] == "image" and v["afterNone"]["skipAllowed"] is True and v["afterNone"]["imagePicked"] is False
    job = f._none_job
    assert f.skip_generation()["stage"] == "adjusting"
    assert job.wait(30)
    f.finish()
    fin = f.data["generation"]["pickConfirm"]["final"]
    assert fin["imagePicked"] is False and fin["pickedNotConfirmed"] is False and fin["reason"] is None


def test_api_skip_during_mesh_is_409_then_generated_arrives(tmp_path, fake):
    fake(delay=1.0)
    rt = Runtime(gcfg(tmp_path))
    c = TestClient(create_app(runtime=rt, warmup=False))
    s = done_session(rt, "SYN-G90-API", T_SHAPE)
    c.post(f"/api/sessions/{s.id}/candidates")
    c.post(f"/api/sessions/{s.id}/selection", json={"candidateId": "none"})
    wait_stage(s.selection_flow)
    r = c.post(f"/api/sessions/{s.id}/selection/image-pick", json={"choice": "0"})
    assert r.status_code == 200 and r.json()["afterNone"]["skipAllowed"] is False
    r = c.post(f"/api/sessions/{s.id}/selection/none-gen/skip")
    assert r.status_code == 409 and "SYN-" not in r.json()["detail"] and "\\" not in r.json()["detail"]
    wait_stage(s.selection_flow)
    v = c.get(f"/api/sessions/{s.id}/selection").json()
    assert v["stage"] == "selecting" and v["candidates"][0]["afterNone"] is True
    assert c.get("/api/selection/config").json()["phrases"]["mesh_waiting"] == TEXT["mesh_waiting"]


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
    assert v["afterNone"]["skipAllowed"] is False
    with pytest.raises(SelectionError):
        f.skip_generation()
    wait_stage(f)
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
    assert v["meshRetry"]["text"].startswith("고르신 그림으로는") and v["afterNone"]["skipAllowed"] is True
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
    assert v["stage"] == "generating" and v["afterNone"]["phase"] == "image" and v["afterNone"]["skipAllowed"] is True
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
    assert js_gen_note(v, phrases()) == TEXT["mesh_unavailable"]                   # 전에는 말없이 조절로 감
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
    assert v["stage"] == "generating" and "skipAllowed" not in v["afterNone"]
    assert f.skip_generation()["stage"] == "adjusting"
    f.finish()
    assert "pickConfirm" not in f.data["generation"]


def test_participant_view_has_no_ids_paths_english_in_new_text(tmp_path, fake):
    rt, s, f = start(tmp_path, "SYN-G90-PRIV")
    to_picking(f)
    v = f.pick_image("0")
    shown = js_generating(v, phrases())
    assert shown["texts"] == [TEXT["mesh_waiting"]]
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
    m = re.search(r"\n  function " + name + r"\(v\) \{[\s\S]*?\n  \}\n", JS)
    assert m, name
    return m.group(0)


def js_generating(view, ph):
    return _node(_fn("drawGenerating") + "const parts = drawGenerating(view);"
                 "process.stdout.write(JSON.stringify({texts: parts.flatMap(texts), buttons: parts.flatMap(buttons)}));", view, ph)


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


def test_web_mesh_wait_text_and_no_skip_button():
    mesh = {"stage": "generating", "afterNone": {"phase": "mesh", "imagePicked": True, "skipAllowed": False}}
    out = js_generating(mesh, phrases())
    assert out["texts"] == [TEXT["mesh_waiting"]] and out["buttons"] == []
    old = js_generating(mesh, phrases_014())                                       # 예전 판 문구: 글만 none_gen_waiting, 단추는 여전히 없음
    assert old["texts"] == [phrases_014()["none_gen_waiting"]] and old["buttons"] == []
    img = {"stage": "generating", "afterNone": {"phase": "image", "rewriteOn": True, "imagePicked": False, "skipAllowed": True}}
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
