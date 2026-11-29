# CP23 재검토 — G88 수정 확인

읽기 전용. 파일을 고치지 않는다. 한국어로 답한다. 시험은 돌리지 않는다.
`chatbot/logs/` 아래와 `unity/Assets/XR/Settings/OpenXRPackageSettings.asset`은 열지 않는다.

읽을 것: `docs/codex-reviews/CP23.md`(앞선 지적), 커밋되지 않은 작업 트리의 `chatbot/ifs_chatbot/web/stage.js`·`web/style.css`·`selection.py`·`server.py`, `shared/schemas/selection.v0.5.json`, `chatbot/tests/test_g88_live_adjust.py`·`test_g88_live_adjust_browser.py`, `docs/validation/run-g88-live-adjust/README.md`.

확인할 것(고쳐짐 / 일부 / 안 고쳐짐, 근거 파일:줄):
1. 길게 누르기가 포인터 영역 이탈·창 blur·문서 숨김·pointercancel·단추 비활성에서 멈추는가.
2. 세션에서 마지막으로 조절한 client만 유효한가. 물러난 client의 요청은 409(`adjust_superseded`)로 거부되고 기록되지 않는가. 거부된 화면은 toast 없이 서버 상태를 다시 읽는가. 물러난 client가 다시 유효해지는 길이 있는가(있다면 의도된 것인가).
3. 조절 요청과 상태 다시 읽기가 모두 실패하면 조절·[다 했어요]가 막히고, 다시 읽기가 성공하면 풀리는가. 그 사이 화면은 서버가 마지막으로 확인한 값인가.
4. image 방식에서 거부·오류 뒤 그림을 다시 받는가.
5. `touch-action`이 `manipulation`인가.
6. 선택 기록의 `adjustments.inputMode`·`holdTiming`이 선택 속성이고 옛 세션에는 없는가.
7. 더한 시험이 위 항목을 실제로 고정하는가.
8. 이 수정이 새로 만든 문제(심각도, 파일:줄, 재현 입력). 없으면 없다고 적는다.

이미 알고 있는 것: 반복 간격 400/160 ms는 책임자에게 묻는다, 새로 고침·탭 닫기로 보내지 못한 걸음은 사라진다(서버 값이 기준), [다 했어요]는 client를 따지지 않는다, image 방식의 즉시 반영은 지원하지 않는다, 실제 GPU·터치 기기 미확인.
