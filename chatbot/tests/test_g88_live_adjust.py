"""G88 조절 화면 바로 반영·길게 누르기: 서버 쪽 기록과 순서.

- 걸음마다 사건 하나(전과 같음). 화면이 단계 단추로 보낸 걸음에는 누름 묶음 holdId·차례 holdStep(선택 필드)이 붙고,
  항목 요약의 count는 걸음 수 그대로, 길게 눌러 반복된 걸음 수는 repeatSteps(선택)에 따로 센다.
- 같은 화면(client)의 지난 순번(seq) 이하 요청은 기록하지 않고 409(옛 값이 새 값을 덮어쓰지 않음).
- 이 필드 없이 보낸 요청의 기록 모양은 G88 전과 같다.
- 값 표의 단계 항목에는 화면이 미리보기를 먼저 바꿀 덮어쓰기 키(key)가 화면 설정에 있다.
모든 대사는 합성 시나리오다(AGENTS.md 6).
"""
import json

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from ifs_chatbot.config import load_config
from ifs_chatbot.controller import Runtime
from ifs_chatbot.paths import SCENARIO_DIR, shared
from ifs_chatbot.selection import ui_config
from ifs_chatbot.server import create_app
from ifs_chatbot.simulate import drive

SEL_SCHEMA_05 = Draft202012Validator(json.loads(shared("schemas", "selection.v0.5.json").read_text(encoding="utf-8")))
SCENARIO = "g70_emotion_bridge_plain"


@pytest.fixture(scope="module")
def rt(tmp_path_factory):
    cfg = load_config("experiment").with_overrides(**{
        "llm.backend": "offline", "guard.model_backend": "none", "preview.mode": "none",
        "session.log_dir": str(tmp_path_factory.mktemp("g88_logs"))})
    return Runtime(cfg)


@pytest.fixture(scope="module")
def client(rt):
    return TestClient(create_app(runtime=rt, warmup=False))


def adjusting(rt, sid):
    s = rt.new_session("chatbot", sid, None)
    drive(s, json.loads((SCENARIO_DIR / f"{SCENARIO}.json").read_text(encoding="utf-8")))
    f = s.selection()
    v = f.start()
    if v["stage"] == "selecting":
        v = f.select(v["candidates"][0]["id"])
    assert v["stage"] == "adjusting"
    return s, f, v


def steps_from(rt, item, now, n, up=True):
    vals = rt.candidate_table["adjustItems"]["items"][item]["values"]
    seq = [x for x in vals if (x > now + 1e-9 if up else x < now - 1e-9)]
    seq = seq if up else list(reversed(seq))
    assert len(seq) >= n, (item, now, vals)
    return seq[:n]


def post(tc, sid, **body):
    return tc.post(f"/api/sessions/{sid}/adjust", json=body)


def test_ui_config_gives_override_key_for_step_items(rt):
    ui = ui_config(rt.selection_protocol, rt.candidate_table, {}, True)
    items = rt.candidate_table["adjustItems"]["items"]
    for e in ui["adjustItems"]:
        if e["kind"] == "step":
            assert e["key"] == items[e["id"]]["key"]
        else:
            assert "key" not in e                      # 색·형태·움직임은 서버가 덮어쓰기를 정한다(화면은 응답을 기다림)


def test_hold_steps_recorded_one_event_each_with_hold_id(rt, client):
    s, f, v = adjusting(rt, "SYN-G88-HOLD")
    now = v["current"]["items"]["brightness"]
    up = now <= 0.5
    vals = steps_from(rt, "brightness", now, 3, up)
    # 한 번 눌러 길게: 누른 순간 + 반복 두 걸음
    for k, x in enumerate(vals):
        r = post(client, s.id, item="brightness", value=x, holdId="pA-1", holdStep=k, seq=k + 1, client="pA")
        assert r.status_code == 200, r.text
    # 다른 누름(한 번 누름)
    back = vals[-2]
    r = post(client, s.id, item="brightness", value=back, holdId="pA-2", holdStep=0, seq=4, client="pA")
    assert r.status_code == 200
    assert r.json()["current"]["items"]["brightness"] == back
    ev = [e for e in f.data["adjustments"]["events"] if e["item"] == "brightness"]
    assert [e["value"] for e in ev] == vals + [back]
    assert [(e["holdId"], e["holdStep"]) for e in ev] == [("pA-1", 0), ("pA-1", 1), ("pA-1", 2), ("pA-2", 0)]
    summ = f.data["adjustments"]["items"]["brightness"]
    assert summ["count"] == 4 and summ["repeatSteps"] == 2           # 누른 횟수 = 4 − 2 = 2
    assert summ["first"] == now and summ["last"] == back
    # 순번·client는 기록에 남기지 않는다(기록의 뜻은 걸음·누름 묶음)
    assert all("seq" not in e and "client" not in e for e in ev)
    f.finish()
    saved = json.loads((f.dir / "selection.json").read_text(encoding="utf-8"))
    errs = sorted(SEL_SCHEMA_05.iter_errors(saved), key=lambda e: list(e.path))
    assert errs == [], [f"{list(e.path)}: {e.message}" for e in errs[:5]]
    assert saved["finalOverrides"]["material.brightness"] == back      # 최종 값 = 서버 값


def test_stale_sequence_rejected_and_not_recorded(rt, client):
    s, f, v = adjusting(rt, "SYN-G88-SEQ")
    now = v["current"]["items"]["size"]
    up = now <= 0.5
    a, b = steps_from(rt, "size", now, 2, up)
    assert post(client, s.id, item="size", value=a, holdId="pB-1", holdStep=0, seq=1, client="pB").status_code == 200
    assert post(client, s.id, item="size", value=b, holdId="pB-1", holdStep=1, seq=2, client="pB").status_code == 200
    n = len(f.data["adjustments"]["events"])
    # 늦게 도착한 옛 요청(seq 1, 값 a)이 새 값 b를 덮어쓰지 않는다
    r = post(client, s.id, item="size", value=a, holdId="pB-1", holdStep=0, seq=1, client="pB")
    assert r.status_code == 409
    r = post(client, s.id, item="size", value=a, seq=2, client="pB")              # 같은 순번도 거부
    assert r.status_code == 409
    assert len(f.data["adjustments"]["events"]) == n
    assert client.get(f"/api/sessions/{s.id}/selection").json()["current"]["items"]["size"] == b
    # 다른 화면(새로 연 화면)은 1부터 다시 센다
    assert post(client, s.id, item="size", value=a, seq=1, client="pC").status_code == 200
    assert f.data["adjustments"]["items"]["size"]["count"] == 3


def test_without_hold_fields_record_shape_unchanged(rt, client):
    s, f, v = adjusting(rt, "SYN-G88-PLAIN")
    now = v["current"]["items"]["texture"]
    (x,) = steps_from(rt, "texture", now, 1, now <= 0.5)
    assert post(client, s.id, item="texture", value=x).status_code == 200
    assert post(client, s.id, item="color", value="n50").status_code == 200
    ev = f.data["adjustments"]["events"]
    assert set(ev[-2]) == {"i", "item", "value", "previous", "at"}
    assert "holdId" not in ev[-1] and "holdStep" not in ev[-1]
    assert "repeatSteps" not in f.data["adjustments"]["items"]["texture"]
    # holdId 없이 holdStep만 보내면 묶음이 없으므로 기록하지 않는다
    (y,) = steps_from(rt, "texture", x, 1, x <= 0.5)
    assert post(client, s.id, item="texture", value=y, holdStep=3).status_code == 200
    assert "holdStep" not in f.data["adjustments"]["events"][-1]
    assert "repeatSteps" not in f.data["adjustments"]["items"]["texture"]


@pytest.mark.parametrize("body", [
    {"holdId": "bad id!"}, {"holdId": "x" * 33}, {"holdStep": -1}, {"seq": 0}, {"client": "a/b"},
])
def test_invalid_press_fields_rejected(rt, client, body):
    s, f, v = adjusting(rt, f"SYN-G88-BAD-{abs(hash(json.dumps(body))) % 10000}")
    n = len(f.data["adjustments"]["events"])
    now = v["current"]["items"]["size"]
    (x,) = steps_from(rt, "size", now, 1, now <= 0.5)
    r = post(client, s.id, item="size", value=x, **body)
    assert r.status_code == 422
    assert len(f.data["adjustments"]["events"]) == n


def test_out_of_range_step_still_rejected_with_hold(rt, client):
    """범위 끝에서 화면이 멈추지 못하고 한 걸음 더 보내도 서버가 거부한다(값 표 밖) — 기록 없음."""
    s, f, v = adjusting(rt, "SYN-G88-END")
    n = len(f.data["adjustments"]["events"])
    r = post(client, s.id, item="size", value=0.9, holdId="pD-1", holdStep=5, seq=1, client="pD")
    assert r.status_code == 422
    assert len(f.data["adjustments"]["events"]) == n
    # 거부된 요청의 순번은 쓰지 않은 것으로 둔다(같은 순번으로 바른 값을 보내면 받음)
    now = v["current"]["items"]["size"]
    (x,) = steps_from(rt, "size", now, 1, now <= 0.5)
    assert post(client, s.id, item="size", value=x, holdId="pD-1", holdStep=5, seq=1, client="pD").status_code == 200


# ── CP23 ────────────────────────────────────────────────────────────────────
def test_latest_client_takes_over_and_earlier_client_rejected(rt, client):
    """CP23-2: 두 탭·새로 고침 — 마지막으로 받아들인 client만 유효. 앞 client의 요청은 409, 기록 없음."""
    s, f, v = adjusting(rt, "SYN-G88-TABS")
    now = v["current"]["items"]["brightness"]
    up = now <= 0.5
    a, b, c = steps_from(rt, "brightness", now, 3, up)
    assert post(client, s.id, item="brightness", value=a, seq=1, client="tabA").status_code == 200
    # 새 client의 첫 요청이 값 표 밖이면 받아들이지 않았으므로 넘어가지 않는다(tabA가 그대로 유효)
    assert post(client, s.id, item="brightness", value=9.9, seq=1, client="tabB").status_code == 422
    assert post(client, s.id, item="brightness", value=b, seq=2, client="tabA").status_code == 200
    # tabB의 바른 첫 요청 → tabB로 넘어감
    assert post(client, s.id, item="brightness", value=c, seq=1, client="tabB").status_code == 200
    n = len(f.data["adjustments"]["events"])
    r = post(client, s.id, item="brightness", value=a, seq=3, client="tabA")
    assert r.status_code == 409
    det = r.json()["detail"]                                     # 화면이 알림 없이 다시 읽도록 구별되는 code, 글은 기록·연구자용
    assert det["code"] == "adjust_superseded" and "G88" not in det["message"]
    assert len(f.data["adjustments"]["events"]) == n
    view = client.get(f"/api/sessions/{s.id}/selection").json()        # 거부된 탭이 다시 읽는 서버 상태
    assert view["current"]["items"]["brightness"] == c
    # 넘어간 뒤 tabA가 다시 이어받을 수는 없다. tabB와 client 없는 요청은 받는다
    assert post(client, s.id, item="brightness", value=b, seq=4, client="tabA").status_code == 409
    assert post(client, s.id, item="brightness", value=b, seq=2, client="tabB").status_code == 200
    assert post(client, s.id, item="brightness", value=c).status_code == 200
    # 세 번째 화면이 오면 tabB도 물러남
    assert post(client, s.id, item="brightness", value=b, seq=1, client="tabC").status_code == 200
    assert post(client, s.id, item="brightness", value=c, seq=3, client="tabB").status_code == 409
    assert f.data["adjustments"]["items"]["brightness"]["count"] == 6


def test_input_mode_recorded_once_even_without_repeat(rt, client):
    """CP23-7: 이 조절 방식을 쓴 세션이라는 표시. 반복이 없어도(한 걸음만) 붙고, 한 번만 적는다. 스키마 0.5 통과."""
    s, f, v = adjusting(rt, "SYN-G88-MODE")
    now = v["current"]["items"]["size"]
    (x,) = steps_from(rt, "size", now, 1, now <= 0.5)
    r = post(client, s.id, item="size", value=x, holdId="pM-1", holdStep=0, seq=1, client="pM",
             inputMode="press_repeat", holdDelayMs=400, holdIntervalMs=160)
    assert r.status_code == 200
    adj = f.data["adjustments"]
    assert adj["inputMode"] == "press_repeat" and adj["holdTiming"] == {"delayMs": 400, "intervalMs": 160}
    assert "repeatSteps" not in adj["items"]["size"]
    r = client.post(f"/api/sessions/{s.id}/adjust/finish", json={"inputMode": "press_repeat", "holdDelayMs": 999, "holdIntervalMs": 1})
    assert r.status_code == 200 and f.data["adjustments"]["holdTiming"] == {"delayMs": 400, "intervalMs": 160}   # 처음 값 그대로
    saved = json.loads((f.dir / "selection.json").read_text(encoding="utf-8"))
    errs = list(SEL_SCHEMA_05.iter_errors(saved))
    assert errs == [], [e.message for e in errs[:3]]
    assert saved["adjustments"]["inputMode"] == "press_repeat"


def test_input_mode_from_finish_alone_and_absent_without(rt, client):
    s, f, v = adjusting(rt, "SYN-G88-MODE2")                                  # 아무것도 조절하지 않고 [다 했어요]
    r = client.post(f"/api/sessions/{s.id}/adjust/finish", json={"inputMode": "press_repeat", "holdDelayMs": 400, "holdIntervalMs": 160})
    assert r.status_code == 200 and f.data["adjustments"]["inputMode"] == "press_repeat"
    s2, f2, _ = adjusting(rt, "SYN-G88-MODE3")                                # 옛 화면: 본문 없이
    assert client.post(f"/api/sessions/{s2.id}/adjust/finish").status_code == 200
    assert "inputMode" not in f2.data["adjustments"] and "holdTiming" not in f2.data["adjustments"]
    s3, f3, _ = adjusting(rt, "SYN-G88-MODE4")
    assert client.post(f"/api/sessions/{s3.id}/adjust/finish", json={"inputMode": "other"}).status_code == 422
    assert f3.data["adjustments"]["finishedAt"] is None


def test_after_server_restart_session_is_gone_404(rt, client, tmp_path):
    """CP23-2: 서버를 다시 띄우면 세션(조절 중인 상태와 client 기억)은 메모리에만 있어 없다 → 지금처럼 404(기록하지 않음)."""
    s, f, v = adjusting(rt, "SYN-G88-RESTART")
    now = v["current"]["items"]["size"]
    (x,) = steps_from(rt, "size", now, 1, now <= 0.5)
    assert post(client, s.id, item="size", value=x, seq=1, client="pR").status_code == 200
    rt2 = Runtime(rt.cfg)                                                       # 같은 설정·같은 로그 폴더로 새로 띄움
    c2 = TestClient(create_app(runtime=rt2, warmup=False))
    r = post(c2, s.id, item="size", value=x, seq=2, client="pR")
    assert r.status_code == 404
    assert c2.post(f"/api/sessions/{s.id}/adjust/finish").status_code == 404
    assert f.data["adjustments"]["items"]["size"]["count"] == 1
