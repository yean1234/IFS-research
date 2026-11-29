# CP24 재검토 — G90 수정 확인

읽기 전용. 파일을 고치지 않는다. 한국어로 답한다. 시험은 돌리지 않는다.
`chatbot/logs/` 아래와 `unity/Assets/XR/Settings/OpenXRPackageSettings.asset`은 열지 않는다.

`git diff dc28b80..HEAD`(커밋 0bed667, 34b7353)를 본다. 주로 `chatbot/ifs_chatbot/selection.py`, `server.py`, `none_gen.py`, `web/stage.js`, `shared/protocol/selection_protocol.v0.15.json`, `chatbot/config/experiment.toml`, `chatbot/tests/test_g90_confirm_generated.py`, `docs/run-experiment.md`.

## 앞선 검토 뒤 바뀐 전제 (연구 책임자 결정, 2026-11-29)
- 그림을 고른 뒤 물체를 만드는 기다림 화면의 [기다리지 않고 넘어갈게요] 단추를 **되살린다**(오래 기다릴지 넘어갈지는 참여자가 정함). 서버의 409 거절은 없앤다.
- 180초에서 끊지 않는다. `on_none_mesh_timeout_s`는 600(끝없는 대기를 막는 안전 상한).
- 흐름을 알리는 문구를 넣는다(그림을 고르면 그 그림으로 입체 물체를 만든다, 넘어가면 그 물체는 쓰지 않는다).

## 확인할 것 (고쳐짐 / 일부 / 안 고쳐짐, 근거 파일:줄)
1. 메시 대기 중 넘어가기가 받아들여지고 `pickConfirm`에 `skip`(phase mesh)과 `final.pickedNotConfirmed=true`·`reason=skipped_mesh`가 남는가. 넘어간 뒤 늦게 온 메시 결과가 상태나 기록을 뒤집지 않는가(생성 프로세스는 정리되는가).
2. 상태 조회가 연달아 실패하거나 404일 때만 `mesh_stalled`가 뜨는가. 그 뒤 화면은 어떤 상태인가.
3. 생성 GLB 복사·sha 확인이 실패하면 생성물로 확정되지 않고 기록(`asset_copy_failed`)과 Unity 선택 파일이 서로 맞는가.
4. 중단된 세션에도 `pickConfirm.final`(`complete:false`)이 남는가. 저장할 때마다 다시 적는 방식이 확정된 `final`을 덮어쓰지 않는가.
5. 미리보기 탈락이 `mesh_preview_dropped`로 따로 안내되는가.
6. 600초 상한: 생성 프로세스 비정상 종료가 상한을 기다리지 않고 회수되는가. 상한을 올려 새로 생긴 문제(다른 세션의 면담 모델이 그동안 내려가 있는 것 말고)가 있는가.
7. 새 문구(0.15.0)의 status·출처, 사실과 다른 말, 유도·치료 표현, 참여자 화면의 영어·세션 ID·경로.
8. 더한 시험이 위를 실제로 고정하는가.
9. 이 수정이 새로 만든 문제(심각도, 파일:줄, 재현 입력). 없으면 없다고 적는다.

이미 알고 있는 것: 실제 참여자 기록은 읽지 않았다, 관문 차단·실패·상한 초과·미리보기 탈락·복사 실패·조회 끊김은 가짜 생성기로만 확인, 만든 물체는 후보 화면에서 한 번 더 골라야 확정, 메시 단계가 길어지면 그동안 다른 세션의 새 면담을 받지 않음(CP13), 화면 폭 1280px만 확인.
