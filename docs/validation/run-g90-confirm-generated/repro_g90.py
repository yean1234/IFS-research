"""G90 재현(합성 문장, 가짜 생성기). 고치기 전 코드에서 경로마다 최종 확정 물체가 무엇이 되는지 본다."""
import json
import os
import sys
import time
from pathlib import Path

WT = Path(sys.argv[1])
OUT = Path(sys.argv[2])
sys.path.insert(0, str(WT / "chatbot" / "tests"))
sys.path.insert(0, str(WT / "chatbot"))
os.chdir(WT / "chatbot")

from ifs_chatbot.controller import Runtime  # noqa: E402
from test_g73_none_gen import T_SHAPE, done_session, wait_stage  # noqa: E402
from test_g75_image_pick import pcfg  # noqa: E402

import tempfile  # noqa: E402

rows = []
PROTO = sys.argv[3] if len(sys.argv) > 3 else "selection_protocol.v0.14.json"


def env(mesh="ok", gate_seeds="", delay="0.3"):
    os.environ.update(FAKE_GEN3D_MODE=mesh, FAKE_GEN3D_IMAGE_MODE="ok", FAKE_GEN3D_DELAY=delay,
                      FAKE_GEN3D_IMAGE_GATE="", FAKE_GEN3D_IMAGE_TAMPER="", FAKE_GEN3D_MESH_GATE_SEEDS=gate_seeds)


def start(sid, retry=True, mesh_timeout=60.0):
    tmp = Path(tempfile.mkdtemp(prefix="g90-"))
    c = pcfg(tmp, mesh_timeout=mesh_timeout).with_overrides(**{"selection.protocol": PROTO,
                                                              "gen3d.on_none_mesh_retry": retry})
    rt = Runtime(c)
    s = done_session(rt, sid, T_SHAPE)
    f = s.selection()
    f.start()
    f.select("none")
    wait_stage(f)
    assert f.stage == "picking", f.stage
    return rt, s, f


def final(f, label, path, button):
    if f.stage == "adjusting":
        f.finish()
    d = f.data
    an = d["generation"]["afterNone"]
    rows.append({"path": path, "button": button, "label": label,
                 "stageAfter": f.stage, "selectionNone": d["selection"]["none"],
                 "formAsset": (d["form"]["asset"] or {}).get("assetId"),
                 "formTypeSource": (d.get("sources") or {}).get("form.type"),
                 "afterNoneStatus": an["status"], "generatorStatus": an.get("generatorStatus"),
                 "imagePickOutcome": an["imagePick"]["outcome"],
                 "participantSkippedWait": an.get("participantSkippedWait"),
                 "pickConfirm": (d["generation"].get("pickConfirm") or {}).get("final")})


# R1: 그림 고름 → 메시 만드는 중(phase mesh) → [기다리지 않고 넘어갈게요]
env(delay="2.0")
rt, s, f = start("SYN-G90-R1")
v = f.pick_image("0")
phase = v["afterNone"]["phase"]
job = f._none_job
try:
    f.skip_generation()
    refused = False
except Exception as e:
    refused = type(e).__name__
job.wait(30)
time.sleep(0.3)
wait_stage(f)
if f.stage == "selecting":
    f.select(f.view()["candidates"][0]["id"])
final(f, f"wait phase={phase}, skipAllowed={v['afterNone'].get('skipAllowed')}, skip refused={refused}", "mesh 대기",
      "기다리지 않고 넘어갈게요")

# R1b: 같은 경로인데 생성기가 실제로 끝까지 성공했는지(늦게 온 결과)
env(delay="1.0")
rt, s, f = start("SYN-G90-R1b")
f.pick_image("0")
job = f._none_job
try:
    f.skip_generation()
except Exception:
    pass
job.wait(30)
time.sleep(0.5)
wait_stage(f)
if f.stage == "selecting":
    f.select(f.view()["candidates"][0]["id"])
final(f, "generator finished after skip", "mesh 대기(생성기는 끝까지)", "기다리지 않고 넘어갈게요")

# R2: 메시 관문 → 남은 그림으로 돌아옴(mesh_retry_note) → [넘어갈게요]
env(gate_seeds="0")
rt, s, f = start("SYN-G90-R2")
f.pick_image("0")
wait_stage(f)
retry_view = f.view()
f.skip_generation()
final(f, f"meshRetry shown={bool(retry_view.get('meshRetry'))}", "메시 관문 → 남은 그림", "넘어갈게요")

# R3: 메시 관문 두 번(돌아간 뒤 또 막힘) → 조절
env(gate_seeds="0,1,2")
rt, s, f = start("SYN-G90-R3")
f.pick_image("0")
wait_stage(f)
f.pick_image("1")
wait_stage(f)
final(f, "adjust note = none_gen_unavailable ('물체를 더 만들지 못했어요')", "메시 관문 두 번", "(없음)")

# R4: 메시 시간 초과
env(mesh="hang")
rt, s, f = start("SYN-G90-R4", mesh_timeout=3.0)
f.pick_image("0")
wait_stage(f, timeout=40)
final(f, "adjust note = none_gen_unavailable", "메시 시간 초과", "(없음)")

# R5: 메시 성공 → 후보 화면 → 만든 물체 [이걸로 할게요] → [다 고쳤어요]
env()
rt, s, f = start("SYN-G90-R5")
f.pick_image("1")
wait_stage(f)
v = f.view()
gen = v["candidates"][0]
f.select(gen["id"])
final(f, f"selecting first afterNone={gen.get('afterNone')}", "메시 성공", "만든 물체 이걸로 할게요")

# R6: 메시 성공 → 후보 화면 → [맞는 게 없어요] → 다음 회차 그림
env()
rt, s, f = start("SYN-G90-R6")
f.pick_image("0")
wait_stage(f)
v = f.select("none")
st = v["stage"]
wait_stage(f)
f.skip_generation()
final(f, f"after none stage={st}", "메시 성공 → 맞는 게 없어요 → 2회차 고르기", "넘어갈게요")

# R7: 메시 성공 → 다른 후보를 고름
env()
rt, s, f = start("SYN-G90-R7")
f.pick_image("0")
wait_stage(f)
v = f.view()
f.select(v["candidates"][1]["id"])
final(f, "procedural chosen", "메시 성공 → 다른 후보", "다른 후보 이걸로 할게요")

OUT.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
for r in rows:
    print(json.dumps(r, ensure_ascii=False))
