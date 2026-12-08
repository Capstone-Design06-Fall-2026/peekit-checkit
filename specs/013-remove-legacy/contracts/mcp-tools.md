# Contract: MCP 서버 `peekit`의 도구와 안내문

## 서버 안내문 (`instructions`)

```text
PeekIt checks a saved plan before its workspace edit runs (save with peekit_save_plan) and tool contracts before irreversible Bash or external MCP actions run (save with peekit_save_contract).
```

"Draft tools are for internship applications." 문장이 빠진다.

## 모델에게 보이는 도구 (6개, 입력과 출력은 그대로)

| 도구 | 설명 |
|---|---|
| `peekit_save_plan` | 다음 파일 수정의 계획 저장 |
| `peekit_read_source` | 외부 소스 읽기와 버전 기록 |
| `peekit_status` | 상태 조회, `include_pending`이면 대기 목록 |
| `peekit_set_mode` | 이 세션의 사용하기 켜고 끄기 |
| `peekit_action` | UI 메뉴 실행(`check`) |
| `peekit_save_contract` | 되돌릴 수 없는 행동의 도구 계약 저장 |

## 훅 전용 도구 (모델에게 보이지 않음, 그대로)

| 도구 | 설명 |
|---|---|
| `peekit_hook` | Claude Code 훅 이벤트 하나에 답함 |

## 빠지는 도구

| 도구 | 예전 역할 |
|---|---|
| `peekit_list_drafts` | 저장한 지원서 초안 목록 |
| `peekit_open_draft` | 초안 열기 |
| `peekit_check` | 초안 근거 확인 |
| `peekit_save_draft` | 초안 답 저장 |

## 바뀌는 동작

- `peekit_set_mode(on=true)`: 초안이 하나뿐일 때 그것을 "지금 보는 공고"로 고르던 동작이 없어진다.
- `peekit_action("check")`: 대기 계획이 없으면 초안을 확인하던 분기 없이 바로 "이 폴더에 저장한 다음 행동이 없어요"를 돌려준다.
- `peekit_status(include_pending=true)`: 초안 대기 항목이 섞이지 않는다.

## 훅 (`peekit_hook`의 답)

- PreToolUse에서 요청과 세션을 채우는 대상: `peekit_save_plan`(요청, 세션), `peekit_save_contract`(세션). `peekit_save_draft`는 없다.
- UserPromptSubmit의 대기 안내에 "For application drafts ..." 문장이 붙지 않는다.
