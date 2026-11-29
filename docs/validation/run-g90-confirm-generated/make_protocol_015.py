import json
import sys
from pathlib import Path

root = Path(sys.argv[1]) / "shared" / "protocol"
d = json.loads((root / "selection_protocol.v0.14.json").read_text(encoding="utf-8"))
d["protocolVersion"] = "0.15.0"
d["date"] = "2026-11-29"
d["sources"]["decisionG90"] = "docs/decisions.md G90(연구 책임자 보고·결정 2026-11-29 — 생성 그림을 고른 뒤 확정까지)"
SRC = ("G90(연구 책임자 보고 2026-11-29 — 참여자가 [맞는 게 없어요] 뒤 그림을 골랐는데 '하나 더 만들고 있어요'로 읽히는 대기 문구와 "
       "[기다리지 않고 넘어갈게요]가 나와 넘어갔고, 고른 그림으로 만들던 물체가 쓰이지 않음). 자작 초안, IRB·연구팀 검토 전")
SRC_PI = SRC + ". 글은 연구 책임자 결정(2026-11-29) 그대로"
FLOW = "그림을 하나 고르시면 그 그림으로 입체 물체를 만들어 보여 드려요."
change = {
    "version": "0.15.0",
    "date": "2026-11-29",
    "status": "draft",
    "source": SRC_PI + ". Codex CP24 판정 반영",
    "summary": ("[맞는 게 없어요] 뒤 그림 고르기(G75)의 흐름을 알리는 문구. 바꾼 것 둘: image_pick_intro·llm_rewrite_neutral(그림 고르기 "
                "화면 맨 위 안내) 끝에 「" + FLOW + "」를 붙임(앞 문장은 그대로). 더한 것 다섯: mesh_waiting(고른 그림으로 물체를 만드는 "
                "동안 — none_gen_waiting의 '모양을 하나 더 만들고 있어요' 대신, 기다리면 보여 준다는 것과 [기다리지 않고 넘어갈게요]를 누르면 "
                "그 물체를 쓰지 않는다는 것을 알림. 단추 글은 none_gen_skip_button 그대로), mesh_ready(만든 물체를 후보 맨 앞에 더한 뒤 — "
                "none_gen_ready 대신), mesh_unavailable(고른 그림으로 물체를 만들지 못하고 조절로 갈 때 — none_gen_unavailable 대신), "
                "mesh_preview_dropped(만들었지만 화면에 그리지 못해 후보에서 빠졌을 때, Codex CP24-4), mesh_stalled(만드는 동안 상태 조회가 "
                "끊겼을 때 — 실험자에게 알려 달라는 안내, Codex CP24-1). 다른 문구의 글과 주석은 그대로(none_gen_waiting·none_gen_ready·"
                "none_gen_unavailable은 그림 고르기를 끈 G73 경로와 그림을 고르기 전 단계에서 계속 쓴다). 이 판은 실험 설정(experiment.toml)이 쓴다."),
    "reason": ("참여자가 고른 그림이 조용히 버려지지 않게 한다: 고르면 무엇이 일어나는지, 기다리는 동안 무엇을 만드는지와 넘어가면 "
               "어떻게 되는지, 만든 뒤 무엇이 앞에 왔는지, 못 만들었으면 고른 그림으로 못 만들었다는 것을 말한다. 왜 못 만들었는지(사람·"
               "동물처럼 보임 등)·형태 낱말·예시·감정 이름·치료 표현은 넣지 않고, 만든 물체를 고르라고 권하지 않는다(원칙 3·8). 원칙 7에 "
               "따라 판을 올림(0.14.0 → 0.15.0)."),
}
d["changes"].insert(0, change)
for k in ("image_pick_intro", "llm_rewrite_neutral"):
    p = d["phrases"][k]
    p["text"] = p["text"] + " " + FLOW
    p["source"] = p["source"] + ". 0.15.0(G90, 연구 책임자 결정 2026-11-29): 끝에 「" + FLOW + "」를 붙임(앞 문장은 그대로)"
PH = {
    "mesh_waiting": {
        "text": ("고르신 그림으로 입체 물체를 만들고 있어요. 시간이 조금 걸려요. 기다리시면 만든 물체를 보여 드려요. "
                 "[기다리지 않고 넘어갈게요]를 누르면 이 물체는 쓰지 않고 이어서 진행해요."),
        "status": "draft",
        "source": SRC_PI,
        "note": ("[gen3d] on_none_image_pick에서 참여자가 그림을 고른 뒤 그 그림으로 물체를 만드는 동안(phase mesh) none_gen_waiting 대신. "
                 "none_gen_waiting('말씀하신 내용으로 모양을 하나 더 만들고 있어요')은 고른 뒤에는 '하나 더 보여 준다'로 읽혔다. 아래 단추는 "
                 "none_gen_skip_button 그대로이고, 누르면 만들던 물체를 쓰지 않고 기존 none 경로(0번 후보로 조절)로 간다(기록 "
                 "generation.pickConfirm 사건 skip, phase mesh). 서버의 안전 상한은 on_none_mesh_timeout_s(실험 설정 600초). "
                 "무엇을 만드는지(형태 낱말)·걸리는 시간 숫자를 말하지 않는다."),
    },
    "mesh_ready": {
        "text": "고르신 그림으로 만든 물체를 맨 앞에 더했어요. 가장 가까운 것을 하나 골라 주세요. 맞는 게 없으면 [맞는 게 없어요]를 눌러 주세요.",
        "status": "draft",
        "source": SRC,
        "note": ("고른 그림으로 만든 물체를 후보 맨 앞에 더한 뒤 후보 화면 맨 위(none_gen_ready 대신). 만든 물체도 참여자가 그 칸의 "
                 "choose_button으로 골라야 장면에 쓴다(원칙 2, G75). 만든 물체를 고르라고 권하지 않는다(원칙 3). 끝 두 문장은 "
                 "none_gen_ready와 같다."),
    },
    "mesh_unavailable": {
        "text": "고르신 그림으로는 물체를 만들지 못했어요. 이어서 진행할게요.",
        "status": "draft",
        "source": SRC,
        "note": ("그림을 고른 뒤 그 그림으로 물체를 쓰지 못하고 조절 화면으로 올 때 조절 화면 맨 위에 한 번(none_gen_unavailable 대신): "
                 "메시가 관문에 막혔고 남은 그림으로 돌아가지 않음(이미 한 번 돌아감·남은 그림 없음·on_none_mesh_retry 끔), 실패, 안전 상한 "
                 "초과, 위기·확인 판정 세션이라 메시로 잇지 않음, 고른 물체를 세션 폴더로 옮기지 못함(CP24-2). 왜 못 만들었는지(사람·동물처럼 "
                 "보임 등)는 말하지 않는다. 사유는 연구자 보기와 기록(generation.afterNone, generation.pickConfirm)에만. 남은 그림으로 "
                 "돌아갈 때는 mesh_retry_note, 만들었지만 화면에 그리지 못했을 때는 mesh_preview_dropped. 참여자가 넘어간 경우는 안내 없음."),
    },
    "mesh_preview_dropped": {
        "text": "고르신 그림으로 만든 물체를 화면에 보여 드리지 못했어요. 이어서 진행할게요.",
        "status": "draft",
        "source": SRC + ". Codex CP24-4 판정(메인 세션 문안)",
        "note": ("고른 그림으로 물체는 만들었지만 미리보기가 그 물체를 그리지 못해 후보에서 빠지고 조절 화면으로 올 때 조절 화면 맨 위에 "
                 "한 번(mesh_unavailable 대신 — '만들지 못했어요'는 이 경우 사실과 다름). 사유는 연구자 보기와 기록"
                 "(generation.afterNone.previewDropped, generation.pickConfirm)에만."),
    },
    "mesh_stalled": {
        "text": "화면이 멈춘 것 같아요. 실험자에게 알려 주세요.",
        "status": "draft",
        "source": SRC + ". Codex CP24-1 판정(메인 세션 문안), 띄우는 조건은 연구 책임자 결정(2026-11-29)으로 줄임",
        "note": ("고른 그림으로 물체를 만드는 동안 화면의 상태 조회가 연달아 5번 실패하거나 404가 오면 그 화면 대신(시간으로는 띄우지 "
                 "않는다 — 오래 기다리려는 참여자가 있다). 단추는 없다(서버에 닿지 않으므로 실험자가 다음을 정함). 화면은 조회를 계속해 "
                 "서버가 다음 단계로 가면 그 화면을 그린다. 서버가 살아 있으면 기록 generation.pickConfirm 사건 wait_stalled와 세션 로그 "
                 "selection:wait_stalled에 남는다."),
    },
}
for k, v in PH.items():
    assert k not in d["phrases"]
    d["phrases"][k] = v
(root / "selection_protocol.v0.15.json").write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print("ok", len(d["phrases"]))
