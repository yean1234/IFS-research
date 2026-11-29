## CP23 재검토 결과

1. **일부 고쳐짐 — 멈춤 조건**  
   [stage.js:620](<<repo>/chatbot/ifs_chatbot/web/stage.js:620>)는 창 `blur`와 문서 숨김에서 활성 누름을 멈춥니다. [stage.js:736](<<repo>/chatbot/ifs_chatbot/web/stage.js:736>)–[744](<<repo>/chatbot/ifs_chatbot/web/stage.js:744>)는 `pointerup`, `pointercancel`, 캡처 상실, 버튼 영역 이탈을 처리합니다. 타이머도 매 걸음마다 버튼이 연결되어 있고 활성화되어 있는지 확인합니다([stage.js:701](<<repo>/chatbot/ifs_chatbot/web/stage.js:701>)–[705](<<repo>/chatbot/ifs_chatbot/web/stage.js:705>)). 다만 버튼이 비활성화되는 즉시 누름을 멈추는 이벤트 처리는 보이지 않습니다. 같은 버튼이 비활성화되면 다음 타이머 확인 때까지, 최대 한 반복 간격 동안 멈춤이 늦을 수 있습니다.

2. **고쳐짐 — 마지막 client만 유효**  
   [selection.py:1747](<<repo>/chatbot/ifs_chatbot/selection.py:1747>)–[1759](<<repo>/chatbot/ifs_chatbot/selection.py:1759>)에서 퇴역한 client는 `adjust_superseded`로 거부하고, 새 요청의 값 검증을 통과한 뒤에만 유효 client를 넘깁니다. 거부 분기는 사건을 추가하기 전에 종료됩니다. 브라우저는 이 409를 toast 없이 서버 상태를 다시 읽어 화면에 맞춥니다([stage.js:514](<<repo>/chatbot/ifs_chatbot/web/stage.js:514>)–[523](<<repo>/chatbot/ifs_chatbot/web/stage.js:523>)). 한 번 퇴역한 client가 다시 유효해지는 경로는 없습니다([selection.py:1748](<<repo>/chatbot/ifs_chatbot/selection.py:1748>)); 이는 테스트 주석에도 명시된 의도입니다([test_g88_live_adjust.py:186](<<repo>/chatbot/tests/test_g88_live_adjust.py:186>)–[191](<<repo>/chatbot/tests/test_g88_live_adjust.py:191>)). client 없는 요청은 여전히 허용됩니다([selection.py:1737](<<repo>/chatbot/ifs_chatbot/selection.py:1737>)–[1739](<<repo>/chatbot/ifs_chatbot/selection.py:1739>)).

3. **고쳐짐 — 요청과 상태 조회 실패 때 조절·완료 차단**  
   재조회 실패 시 `unsynced`를 켜고 재시도를 예약합니다([stage.js:538](<<repo>/chatbot/ifs_chatbot/web/stage.js:538>)–[549](<<repo>/chatbot/ifs_chatbot/web/stage.js:549>)). 이 상태는 조절 버튼과 완료 동작을 막고([stage.js:472](</D:<repo>/chatbot/ifs_chatbot/web/stage.js:472>), [stage.js:1335](<<repo>/chatbot/ifs_chatbot/web/stage.js:1335>)–[1345](<<repo>/chatbot/ifs_chatbot/web/stage.js:1345>)), 재조회 성공 후에는 서버 응답으로 맞춥니다([stage.js:567](<<repo>/chatbot/ifs_chatbot/web/stage.js:567>)–[573](<<repo>/chatbot/ifs_chatbot/web/stage.js:573>)). 화면은 실패 전에 저장한 서버 기준값으로 되돌립니다([stage.js:554](<<repo>/chatbot/ifs_chatbot/web/stage.js:554>)–[565](<<repo>/chatbot/ifs_chatbot/web/stage.js:565>)).  
   **링크 정정:** 위 두 인용 중 조절 차단 위치는 [stage.js:472](<<repo>/chatbot/ifs_chatbot/web/stage.js:472>)입니다.

4. **고쳐짐 — image 재요청**  
   성공 응답 뒤 그림을 새로 받고([stage.js:510](<<repo>/chatbot/ifs_chatbot/web/stage.js:510>)–[513](<<repo>/chatbot/ifs_chatbot/web/stage.js:513>)), 요청 오류 뒤 서버 상태를 반영할 때도 다시 받습니다([stage.js:589](<<repo>/chatbot/ifs_chatbot/web/stage.js:589>)–[593](<<repo>/chatbot/ifs_chatbot/web/stage.js:593>)). 즉시 반영은 지원하지 않습니다(기존에 알려주신 제한).

5. **고쳐짐 — `touch-action`**  
   [style.css:359](<<repo>/chatbot/ifs_chatbot/web/style.css:359>)에서 `.step-btn`의 값은 `manipulation`입니다.

6. **고쳐짐 — 선택 기록과 옛 세션**  
   기록 코드가 입력 방식을 `adjustments.inputMode`와 `holdTiming`에 한 번만 기록합니다([selection.py:1790](<<repo>/chatbot/ifs_chatbot/selection.py:1790>)–[1799](<<repo>/chatbot/ifs_chatbot/selection.py:1799>)). v0.5 스키마에서도 두 항목은 선택 속성이며, 설명은 옛 세션에 없을 수 있음을 명시합니다([selection.v0.5.json:2983](<<repo>/shared/schemas/selection.v0.5.json:2983>)–[3005](<<repo>/shared/schemas/selection.v0.5.json:3005>)).

7. **일부 고정됨 — 추가 시험**  
   브라우저 시험은 버튼 이탈·창 blur·문서 숨김·pointercancel, 재조회 실패 후 차단 및 복구, `adjust_superseded`의 무알림 재조회 동작을 다룹니다([test_g88_live_adjust_browser.py:385](<<repo>/chatbot/tests/test_g88_live_adjust_browser.py:385>)–[430](<<repo>/chatbot/tests/test_g88_live_adjust_browser.py:430>)). 서버 시험은 client 인계·퇴역 client 거부와 기록 생략, 입력 방식 필드 기록을 다룹니다([test_g88_live_adjust.py:166](<<repo>/chatbot/tests/test_g88_live_adjust.py:166>)–[220](<<repo>/chatbot/tests/test_g88_live_adjust.py:220>)). 요청/재조회 모두 실패하는 시나리오도 있지만, 같은 버튼이 **누름 도중 비활성화되는 경우**를 직접 고정한 시험은 없습니다. 시험은 실행하지 않았습니다.

8. **새 문제**  
   심각도 낮음: 비활성화 즉시 멈춤이 보장되지 않습니다([stage.js:701](<<repo>/chatbot/ifs_chatbot/web/stage.js:701>)–[705](<<repo>/chatbot/ifs_chatbot/web/stage.js:705>)). 재현 입력은 조절 단추를 길게 누른 동안 그 단추를 비활성화하는 상태 변화입니다. 반복 타이머가 다음 확인을 하기 전까지 추가 걸음이 나갈 수 있습니다. 이 외 새 문제는 찾지 못했습니다. 400/160ms 간격, 새로 고침·탭 닫기 때 미전송 걸음 유실, 완료의 client 무검사, 실제 GPU·터치 기기 미확인은 기존에 알려주신 항목입니다.