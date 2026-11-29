# G90 생성 그림을 고른 뒤 확정까지: 재현과 점검 (2026-11-29, 합성 대사만)

연구 책임자 보고: 참여자가 [맞는 게 없어요] 뒤 생성된 그림을 골랐는데 "하나 더 보여 주겠다"는 식의 기다림 문구가 나왔고, [넘어갈게요]를 눌렀더니 확정 물체가 생성물이 아니었다. 참여자 기록은 읽지 않았고, 합성 문장 「엉킨 실타래 같아요. 가슴 앞에 있어요.」(규칙 경로)로 재현했다.

## 원인

- 확인(코드와 재현): 그림을 고르면 서버는 그 그림으로 메시를 만들고(phase `mesh`), 화면은 G73 대기 문구 `none_gen_waiting` 「말씀하신 내용으로 모양을 **하나 더** 만들고 있어요. 잠시만 기다려 주세요.」와 [기다리지 않고 넘어갈게요]를 그대로 보였다. 이 단추를 누르면 `skip_generation`이 생성기를 끄고 0번 후보로 조절에 들어간다. 만들던 메시는 버려진다(`afterNone.status = cancelled`, `generatorStatus = cancelled`, `form.asset = null`, `sources["form.type"] = default`).
- 추정(기록을 보지 않음): 보고된 세션은 이 경로다. 문구가 "하나 더"로 읽혔고, 누른 단추 이름이 「…넘어갈게요」였다는 보고와 맞는다. 메시 관문에 막혀 남은 그림으로 돌아온 화면(`mesh_retry_note`)의 [넘어갈게요]도 결과는 같지만, 그 화면은 기다림 화면이 아니다.

## 경로별 결과 (`repro_g90.py`, 가짜 생성기)

| 경로 | 누른 단추 | 고치기 전 최종 형태 | 고친 뒤 |
|---|---|---|---|
| 그림 고름 → 메시 만드는 중 | [기다리지 않고 넘어갈게요] | 0번 후보(`default`), 메시 버려짐 | 단추 없음, 서버도 409. 메시가 후보 맨 앞 → 고르면 `generated_chosen` |
| 메시 관문 → 남은 그림(`mesh_retry_note`) | [넘어갈게요] | 0번 후보 | 같음(관문에 막힌 물체는 쓰지 않음). `pickConfirm.final.reason = skipped_pick` |
| 메시 관문 두 번 | (없음) | 0번 후보, 「물체를 더 만들지 못했어요」 | 0번 후보, 「고르신 그림으로는 물체를 만들지 못했어요」, `reason = mesh_blocked` |
| 메시 시간 초과 | (없음) | 0번 후보, 「물체를 더 만들지 못했어요」 | 같음, 새 문구, `reason = mesh_timeout` |
| 메시 성공 → 만든 물체 [이걸로 할게요] | | `generated_chosen`, GLB 복사됨 | 같음(끝에서 끝까지 시험으로 고정) |
| 메시 성공 → [맞는 게 없어요] → 2회차 → [넘어갈게요] | | 0번 후보 | 같음, `reason = skipped_pick`, `candidate_decision = none` |
| 메시 성공 → 다른 후보 | | 그 후보 | 같음, `reason = other_candidate_chosen` |
| 메시 성공 → 미리보기가 GLB를 못 그림 | (없음) | 말없이 0번 후보 | 새 문구, `reason = preview_dropped` |

원자료: `repro_before.json`(고치기 전 코드, 문구 0.14), `repro_after.json`(고친 뒤, 0.15).

## 실제 흐름 (`run_g90_e2e.py`, `results.json`, `shots/`)

실험 설정 사본(로그·생성 산출물만 저장소 밖 임시 폴더, 생성기·미리보기 경로는 절대 경로)으로 8012번에 서버를 띄워 한 문장을 돌렸다. 면담 LLM·가드·SDXL·TripoSG·CLIP 관문은 실제 모델, 미리보기는 WebGL이다. 끝난 뒤 8012 서버만 내렸다.

- 그림 대기: 「그림을 그리고 있어요. …」 + [기다리지 않고 넘어갈게요](그대로).
- 그림을 고른 뒤: 「고르신 그림으로 물체를 만들고 있어요. 시간이 조금 걸리니 잠시만 기다려 주세요.」, 단추 없음(`shots/C1_c_mesh_wait.png`). 그 사이 넘어가기 API는 409.
- 67초 뒤 후보 화면: 「고르신 그림으로 만든 물체를 맨 앞에 더했어요. …」. 그 물체를 골라 조절 화면의 현재 물체(`currentAsset`)가 그 GLB였다.
- [다 고쳤어요] 뒤 `selection.json`(0.5, 문구 0.15.0): `sources["form.type"] = generated_chosen`, `form.asset.glb` 파일 sha256 일치, `runnerReady = true`, `pickConfirm.final.pickedNotConfirmed = false`, 사건 `image_picked → skip_refused → mesh_result → candidate_decision`.
- 화면 글에 세션 ID·로컬 경로 없음(5장 모두).
- 한 문장 한 번만 돌렸다. 메시 관문·시간 초과 경로는 실제 모델로 보지 않았다(가짜 생성기 재현만).
