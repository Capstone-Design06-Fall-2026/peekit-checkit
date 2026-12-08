# Data Model: 시연 레거시와 외부 검토 API 제거

새 엔티티는 없다. 바뀌는 것은 빠지는 칸뿐이다.

## Registration (001)

| 칸 | 변경 |
|---|---|
| `format`, `plan`, `spec`, `versions`, `warnings`, `invalid` | 그대로 |
| `base.values`, `base.bindings`, `base.total`, `base.watches`, `base.texts`, `base.contracts`, `base.items` | 그대로 |
| `base.seen` | **새 등록에서 빠짐**. 예전 등록에 있으면 무시 |
| `base.docs` | **새 등록에서 빠짐**. 예전 등록에 있으면 무시 |

검증 규칙: 형식 번호를 올리지 않는다. 예전 등록과 새 등록은 같은 계획과 같은 소스 변화에서 같은 판정을 받는다.

## Check 결과 (001)

`review` 칸(검토 기록 또는 오류)은 더 나오지 않는다. 나머지(`verdict`, `findings`, `peeked`, `reread`, 판정별 목록, `new_args`)는 그대로다.

## CoreStatus (004)

형식 그대로. 값만 정해진다.

| 칸 | 값 |
|---|---|
| `verdict` | 이 세션의 `work.shown`(훅 거부, 메시지 때 재판정, 메뉴 확인)에서만 온다 |
| `history` | 늘 `[]` |
| `savings` | `{"tokens": null}` (지금과 같음) |

## 대기 항목 (002 `peekit_status(include_pending=true)`)

`kind`는 `file`(파일 계획)과 계약만 나온다. 초안의 `application`은 더 나오지 않는다.

## 사용자 상태 폴더

`drafts.sqlite3`: 만들지도 열지도 않는다. 있으면 그대로 둔다.

## 벤치 실행 기록 (006 `runs.jsonl`)

새 기록의 `method`는 1~5이고 `review_model` 칸은 더 쓰지 않는다. 예전 기록의 `method: 6`과 `review_model`은 요약에서 그대로 읽힌다.
