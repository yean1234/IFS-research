# CP24 — G90(생성 그림을 고른 뒤 확정까지) 구현 검토

읽기 전용. 파일을 고치지 않는다. 한국어로 답한다. 시험은 돌리지 않는다.
`chatbot/logs/` 아래와 `unity/Assets/XR/Settings/OpenXRPackageSettings.asset`은 열지 않는다.

## 배경
참여자가 [맞는 게 없어요] 뒤에 생성된 그림을 골랐는데, 그 그림으로 물체를 만드는 동안 화면이 「말씀하신 내용으로 모양을 하나 더 만들고 있어요…」와 [기다리지 않고 넘어갈게요] 단추를 보였다. 참여자가 그 단추를 눌러 만들던 물체가 버려졌고, 확정된 물체는 생성물이 아니었다. 책임자 요구: 참여자가 생성된 물체를 확정할 수 있어야 한다.

고친 것(커밋 `0bed667`, 기준 `dc28b80`. `git diff dc28b80..HEAD`로 본다): 그림을 고른 뒤 물체를 만드는 동안에는 넘어가기 단추를 두지 않고 서버도 409로 거절한다. 새 문구 `mesh_waiting`·`mesh_ready`·`mesh_unavailable`(selection_protocol 0.15.0, draft). 만든 물체는 후보 화면 맨 앞에 오고 참여자가 고르면 `generated_chosen`. 기록 `generation.pickConfirm`(events, final.pickedNotConfirmed, reason).

## 읽을 것
`AGENTS.md`, `docs/design-backbone.md`, `docs/participant-protection.md`, 그리고 diff: `chatbot/ifs_chatbot/selection.py`, `web/stage.js`, `shared/protocol/selection_protocol.v0.15.json`, `chatbot/config/experiment.toml`, `chatbot/tests/test_g90_confirm_generated.py`, `docs/run-experiment.md` 6.1절, `docs/validation/run-g90-confirm-generated/`.

## 찾을 것
1. 버그(재현 입력과 함께). 특히
   - 그림을 고른 뒤에도 만들던 물체가 버려지는 남은 경로: 새로 고침, 두 번 누름, 다른 API 호출(넘어가기 말고 [이 중에는 없어요]·[그 말이 아니에요]·다시 none), 실험자 조작, 서버가 대기 상태를 잃는 경우.
   - 넘어가기 단추가 없는 동안 참여자가 빠져나갈 길이 없는 상태로 굳는 경우: 생성 프로세스가 죽었는데 시간 초과가 걸리지 않음, 180초 뒤에도 화면이 안 바뀜, 폴링 실패. 최악의 대기 시간은 얼마인가.
   - 만든 물체가 후보 맨 앞에 왔는데 참여자가 고른 것과 기록(`generated_chosen`, 형태 자산 id·sha, Unity가 읽는 선택 파일)이 어긋나는 경우. 조절 화면에서 형태 항목을 바꾸면 생성물이 어떻게 되는가.
   - 메시 관문 차단 뒤 남은 그림으로 돌아가기(G85)와 새 흐름이 만나는 곳: 두 번째 고름에서도 넘어가기가 막히는가, 돌아가기는 여전히 세션에 한 번인가.
   - `pickedNotConfirmed`와 `reason`이 모든 끝 경로에서 맞게 채워지는가(중단된 세션 포함).
   - 그림 고르기를 끈 경로(G73)와 다른 설정 파일의 동작이 바뀌었는가.
2. 작업 원칙: 새 문구의 status·출처·판 올림, 사실과 다른 말을 하는 경우(예: 못 만든 이유가 시간 초과인데 다른 뜻으로 읽힘), 치료·유도 표현, 참여자 화면의 영어·세션 ID·경로. 참여자가 그만둘 수 있는 길(participant-protection)이 좁아졌는가.
3. 빠진 시험.

## 이미 알고 있는 것 (다시 지적하지 않는다)
- 실제 참여자 세션 기록은 읽지 않아 원인 경로는 추정이다.
- 관문 차단·시간 초과·미리보기 탈락 경로는 가짜 생성기로만 재현했다.
- 만든 물체는 자동으로 확정되지 않고 후보 화면에서 한 번 더 골라야 한다(원칙 2의 "사용자가 확인한 경우에만"). 이 판단 자체에 이견이 있으면 근거와 함께 적어도 된다.
- 넘어가기 단추를 없앤 것은 G73-b("기다리지 않고 넘어갈 수 있다")를 그림 고르기 경로에서 바꾼 것이다.
- 헤드셋 러너 확인 안 됨.

## 답 형식
발견 사항(심각도, 파일:줄, 재현 입력, 수정 방향) / 문제를 찾지 못한 항목 / 추측은 추측이라고 적는다.
