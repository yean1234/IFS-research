## CP24 재검토 결과

검토 범위는 `dc28b80..HEAD`이며 HEAD는 `34b7353`입니다. 파일은 수정하지 않았고 시험도 실행하지 않았습니다. 아래 시험 관련 판단은 추가된 코드와 테스트를 읽어 확인한 내용입니다.

1. **메시 대기 중 넘어가기 — 고쳐짐.** 서버는 생성 중에도 skip 요청을 받아 조절 단계로 옮기고, `skip` 사건에 `phase: mesh`를 기록합니다. 확정 전 `final`은 `complete: false`, `pickedNotConfirmed: true`, `reason: session_stopped`로 저장되고, 이후 확정하면 `reason: skipped_mesh`로 기록됩니다. 취소는 프로세스 종료를 요청하며, 늦게 돌아온 결과는 `next: null`인 `mesh_result`로만 덧붙고 후보나 단계를 되돌리지 않습니다. [selection.py:973](<repo>/chatbot/ifs_chatbot/selection.py:973) [selection.py:1617](<repo>/chatbot/ifs_chatbot/selection.py:1617) [none_gen.py:179](<repo>/chatbot/ifs_chatbot/none_gen.py:179)

2. **`mesh_stalled` 표시 — 고쳐짐.** 메시 단계에서 상태 조회가 5번 연속 실패하거나 404를 받으면 멈춤 안내로 바뀝니다. 대기 시간만으로는 표시하지 않습니다. 안내 상태에서는 단추와 회전 표시가 없고 조회는 계속됩니다. 서버에 다시 연결되면 기록을 남길 수 있고, 서버가 계속 응답하지 않으면 화면 안내만 남습니다. 404는 연속 실패를 기다리지 않고 즉시 표시됩니다. [stage.js:532](<repo>/chatbot/ifs_chatbot/web/stage.js:532) [stage.js:552](<repo>/chatbot/ifs_chatbot/web/stage.js:552) [selection.py:1653](<repo>/chatbot/ifs_chatbot/selection.py:1653)

3. **GLB 복사·sha 확인 실패 — 고쳐짐.** 선택한 GLB의 원본과 복사본 sha256을 확인하고, 실패하면 생성 후보를 선택으로 확정하지 않습니다. 선택은 0번 후보를 쓰는 none 경로로 바뀌며 `assetCopyFailed`와 `asset_copy_failed`가 기록됩니다. 저장되는 `form.asset`은 생성 GLB를 가리키지 않아 Unity 선택 파일과 일치합니다. 추가 테스트는 GLB sha 불일치 사례를 다룹니다. [selection.py:841](<repo>/chatbot/ifs_chatbot/selection.py:841) [selection.py:1833](<repo>/chatbot/ifs_chatbot/selection.py:1833) [test_g90_confirm_generated.py:582](<repo>/chatbot/tests/test_g90_confirm_generated.py:582)

4. **중단 세션의 `final` — 일부 고쳐짐.** 저장할 때마다 `complete: false`인 중간 `final`을 갱신하고, 서버 종료 알림도 남깁니다. 이미 `complete: true`인 최종 기록은 `_save()`가 중간값으로 덮어쓰지 않습니다. 다만 기록의 생성과 디스크 저장은 `persist` 설정 및 `pickConfirm`이 생긴 세션에 한정됩니다. 테스트는 서버 종료 및 완료 후 종료 사례를 포함합니다. [selection.py:688](<repo>/chatbot/ifs_chatbot/selection.py:688) [selection.py:1076](<repo>/chatbot/ifs_chatbot/selection.py:1076) [server.py:125](<repo>/chatbot/ifs_chatbot/server.py:125)

5. **미리보기 탈락 안내 — 고쳐짐.** 생성은 됐지만 미리보기에서 탈락한 경우 `previewDropped` 기록을 근거로 `mesh_preview_dropped`를 따로 표시합니다. 일반 생성 실패 안내와 구분됩니다. [stage.js:1003](<repo>/chatbot/ifs_chatbot/web/stage.js:1003) [selection.py:1787](<repo>/chatbot/ifs_chatbot/selection.py:1787)

6. **600초 상한 — 일부 고쳐짐.** 실험 설정은 600초이며, 생성기 프로세스가 비정상 종료하면 종료 코드를 받아 상한을 기다리지 않고 실패 처리합니다. 테스트도 가짜 생성기의 crash 경로를 확인하도록 작성돼 있습니다. 다만 600초는 앞 단계 재적재 대기까지 포함하고, 설정과 코드상 상한을 계산하는 구간에는 큐 대기가 포함됩니다. 다른 세션 면담 모델이 대기 중 내려가 있는 점 외에 새로 생기는 코드상 문제는 확인하지 못했습니다. [experiment.toml:142](<repo>/chatbot/config/experiment.toml:142) [none_gen.py:621](<repo>/chatbot/ifs_chatbot/none_gen.py:621) [test_g90_confirm_generated.py:549](<repo>/chatbot/tests/test_g90_confirm_generated.py:549)

7. **문구와 참여자 화면 — 대부분 고쳐짐.** 프로토콜은 0.15.0이고 새 문구는 모두 `draft`와 출처를 포함합니다. 고른 그림으로 입체 물체를 만든다는 안내, 대기·완료·실패 안내는 요청한 흐름과 맞습니다. 참여자에게 보이는 새 문구에서 영어, 세션 ID, 파일 경로는 확인되지 않았습니다. `mesh_stalled`에는 “화면이 멈춘 것 같아요”라는 단정적인 표현이 있으나, 실패 횟수 또는 404일 때만 보여 사실과 크게 어긋나지는 않습니다. [selection_protocol.v0.15.json:20](<repo>/shared/protocol/selection_protocol.v0.15.json:20) [selection_protocol.v0.15.json:308](<repo>/shared/protocol/selection_protocol.v0.15.json:308)

8. **추가 테스트 — 핵심 경로는 고정함.** skip 및 늦은 결과, 상태 조회 실패, 생성기 crash, 복사 sha 실패, 중단 세션의 final, 미리보기 탈락, 재시도 뒤 skip을 테스트로 다룹니다. 실제 참여자 데이터나 실제 생성 모델 시험은 아니며, 요청에 적힌 합성 생성기 검증 한계가 그대로 적용됩니다. [test_g90_confirm_generated.py:128](<repo>/chatbot/tests/test_g90_confirm_generated.py:128) [test_g90_confirm_generated.py:506](<repo>/chatbot/tests/test_g90_confirm_generated.py:506)

9. **새 문제 — 확인하지 못함.** 지정 범위에서 새로 발견한 재현 가능한 심각도 이슈는 없습니다. 다만 이는 코드 검토 결과이며, 실제 참여자 기록을 열거나 시험을 실행해 검증한 결과는 아닙니다.