# 동작 구조와 레퍼런스

판정 코어, 도구 계약, 에이전트 실행 흐름, 플러그인 훅, MCP 도구 목록과 단독 실행 방법을 정리한다. 기본 설치와 사용법은 [README](../README.md)에 있다.

## 판정 코어

실제 사용(MCP 서버와 플러그인)과 벤치마크가 같은 코어(`peekit_checkit/core/`)를 사용한다. 입력도 동일하다. 사용자의 요청, 에이전트의 계획, 에이전트가 읽은 근거(주소, 버전, 내용), 도구 인터페이스를 코어에 전달한다.

1. **전처리** (`core/preprocess.py`): 내부 LLM(Claude Haiku 5.5, `claude-haiku-5-5`, 환경변수 `ANTHROPIC_API_KEY`)이 계획이 의존하는 선택과 조건, 감시할 입력, 인자의 근거, 예산, 계약을 구조화 출력(structured outputs)으로 작성한다. 엔진은 결과를 읽은 근거와 대조하고, 어긋난 부분이 있으면 문제를 알려 한 번 다시 작성하게 한다. API 키가 없거나 끝내 실패한 계획도 등록되지만 실행 직전 검사에서 `BLOCK`으로 판정된다.
2. **등록** (`core/engine.register`): 규칙이 의존하는 근거의 버전과 기준값을 기록한다.
3. **실행 직전 검사** (`core/engine.check`): 근거의 버전을 비교하고(Peek), 바뀐 근거만 다시 읽어(Check) 판정을 산출한다.

### 비-JSON 텍스트 줄 범위 감시

Markdown이나 코드 같은 비-JSON 텍스트 근거는 줄 범위(`watches`의 `path`에 `L12-L30`)로 감시할 수 있다. 전처리 단계에서 텍스트 근거를 줄 번호와 함께 제시하고, 등록 시점에 계획 당시 원문을 보관한다. 파일이 변경되면 histogram diff(`core/linediff.py`)로 바뀐 구간(hunk)을 계산해, 감시 범위 안의 줄이 변경되었으면 `REPLAN`, 그렇지 않으면 `KEEP`으로 판정한다. 감시 범위 바로 앞이나 뒤에 줄을 추가한 변경은 범위 변경으로 보지 않는다.

### 판정 세부 규칙

- `KEEP`: 계획이 의존하는 조건과 값에 영향을 주는 변화가 없을 때 적용한다.
- `REFRESH`: 계획은 유지할 수 있으나 근거에서 옮겨 적는 값이 바뀌었을 때 적용한다.
- `REPLAN`: 선택한 항목이 조건을 어겼으나 다른 대안이 있을 때, 감시하는 입력(참고 자료 등)이 바뀌었을 때(텍스트 줄 범위 감시는 해당 줄 변경 시), 또는 작성한 글이 줄어든 글자 수 제한을 초과할 때 적용한다.
- `BLOCK`: 조건을 만족하는 대안이 없을 때, 되돌리기 어려운 행동의 도구 계약을 위반했을 때, 근거를 읽을 수 없을 때, 계획을 저장한 뒤 수정 대상 파일이 바뀌었을 때, 또는 계획 전처리에 실패했을 때 적용한다.

여러 조건을 동시에 위반하면 `KEEP`, `REFRESH`, `REPLAN`, `BLOCK` 순으로 가장 강한 판정을 선택한다.

## 도구 계약

도구 계약은 되돌리기 어려운 행동이 실행되는 시점에도 성립해야 하는 조건이다. 에이전트는 `peekit_save_contract`에 행동 대상(`git push` 같은 명령 또는 외부 MCP 도구 이름)과 계약 목록을 전달한다. 피킷은 저장 시점에 각 계약이 가리키는 근거의 버전과 기준값을 기록한다.

| 종류 | 성립 조건 | 예 |
| --- | --- | --- |
| `equals` | `pointer`의 값이 `value`와 일치 | PR이 아직 열려 있음 |
| `unchanged` | `pointer`의 값이 계약 저장 시점과 동일 | 다른 사람이 브랜치 head를 변경하지 않음 |
| `absent` | `pointer` 목록에 `match`와 일치하는 항목 없음 | 동일한 신청 기록이 존재하지 않음 |

- 훅은 `Bash`와 피킷이 아닌 MCP 도구의 호출 직전에, 내부 LLM으로 그 호출이 어떤 행동 대상에 해당하는지 판별하고 해당 계약만 검사한다. 내부 LLM이 판별하지 못하면 대기 중인 계약을 모두 검사한다. 대기 중인 계약이 없으면 내부 LLM을 호출하지 않는다.
- 근거의 버전이 그대로면 계약이 유지된 것으로 보고, 버전이 바뀐 근거만 다시 읽는다.
- 계약을 위반하거나 근거를 읽을 수 없으면 `BLOCK`으로 판정해 호출을 거부한다.
- `task_id`로 연결한 작업(Task)을 완료하면 해당 계약은 더 이상 검사하지 않는다.

## 에이전트 실행 흐름

피킷을 켠 뒤 첫 메시지를 보내면 훅이 에이전트에게 사용 규칙을 전달한다. 에이전트는 다음 순서로 동작한다.

1. 수정 대상 파일과 근거를 읽는다. 외부 근거는 `peekit_read_source`로 읽는다.
2. `peekit_save_plan`으로 계획(수정 대상, 짧은 제목, 읽은 근거, 쓸 값)을 저장한다. 피킷은 내부 LLM으로 검증 조건을 생성해 등록한다.
3. `Edit`이나 `Write`를 호출하면 훅이 실행 직전에 판정한다. `KEEP`이면 수정이 진행되고, 그 밖의 판정이면 수정을 거부하고 판정 결과를 알린다.
4. 거부당한 에이전트는 바뀐 근거와 대상 파일을 다시 읽고, `revision` 값을 증가시켜 계획을 다시 저장한 뒤 수정을 재시도한다.
5. 다음 세션에서 사용자가 메시지를 보내면 훅이 대기 중인 수정을 다시 판정해 판정별 개수를 에이전트에게 알린다.

되돌리기 어려운 행동(`git push`, `gh pr create` 같은 `Bash` 명령이나 외부 MCP 도구)은 실행 전에 `peekit_save_contract`로 계약을 저장하며, 훅이 호출 직전에 검사한다.

## 플러그인 훅

모든 훅은 `hooks/hooks.json`에 정의된 `mcp_tool` 훅이며(Claude Code 2.1.118 이상 필요), MCP 서버의 훅 전용 도구 `peekit_hook`을 호출한다. 이벤트마다 인터프리터를 새로 실행하지 않는다.

| 이벤트 | 대상 도구 | 동작 |
| --- | --- | --- |
| `UserPromptSubmit` | 없음 | 사용자 요청 기록, 대기 중인 수정 재판정 후 결과 전달 |
| `PostToolUse` | `Read`, `TaskCreate`, `TaskUpdate`, `Edit`, `Write`, `peekit_read_source` | 세션별 읽은 파일과 근거 버전, 작업 제목, 수정 결과 기록 |
| `PreToolUse` | `Edit`, `Write` | 대상 파일 계획 판정, `KEEP` 외 판정 시 수정 거부 |
| `PreToolUse` | `Bash`, 피킷 외 MCP 도구 | 해당 호출의 도구 계약 검사, 위반 시 실행 거부 |
| `PreToolUse` | `peekit_save_plan`, `peekit_save_draft`, `peekit_save_contract` | 도구 입력에 세션 ID 주입 (계약 저장 제외 두 도구에는 사용자 요청도 주입) |
| `PostToolUseFailure` | `Edit`, `Write` | 실패한 수정의 예약 해제 |

- 계획 없이 수정하더라도 현재 세션에서 읽은 뒤 파일이 변경되었다면 다시 읽도록 안내하며 거부한다.
- 다른 세션이 같은 파일을 수정 중이면 거부한다. 수정 예약은 120초 뒤 만료된다.
- 훅 처리 중 오류가 발생하면 수정을 거부한다.
- 작업 폴더 밖의 파일 수정은 판정하지 않는다.

## MCP 도구

| 도구 | 용도 |
| --- | --- |
| `peekit_save_plan` | 다음 파일 수정 계획 저장 |
| `peekit_save_contract` | 되돌리기 어려운 행동의 도구 계약 저장 |
| `peekit_read_source` | 외부 근거 읽기 및 세션별 버전 기록 |
| `peekit_status` | UI 상태 반환 (`include_pending=true`면 대기 수정과 변경 위치 포함) |
| `peekit_set_mode` | 현재 작업 폴더에서 피킷 켜기 또는 끄기 |
| `peekit_action` | UI 메뉴 동작(작업 근거 확인) 실행 |
| `peekit_list_drafts`, `peekit_open_draft`, `peekit_check`, `peekit_save_draft` | 인턴 지원서 초안 관리 |
| `peekit_hook` | 훅 전용 도구 (`_meta.ui.visibility`가 `["app"]`이라 모델에 비노출) |

인턴 지원서 초안 도구는 작업 폴더의 공고 JSON(`id`, `fields.company`, 문항 `fields.q1`과 글자 수 제한 `fields.q1_max_len`, 본문 `detail`)과 자료 파일을 근거로 초안을 저장하고 확인한다. 초안을 저장할 뿐 지원서를 제출하지는 않는다.

## MCP 서버 단독 실행

```sh
uvx --from git+https://github.com/Capstone-Design06-Fall-2026/peekit-checkit peekit-checkit
```

이 명령은 MCP 서버를 stdio 방식으로 실행한다. 작업 폴더는 `PEEKIT_WORKSPACE`, `CLAUDE_PROJECT_DIR`, 현재 폴더 순으로 결정한다. 사용자 요청을 계획에 기록하는 처리와 `Edit`, `Write`, `Bash`, 외부 MCP 호출 직전 검사는 플러그인 훅이 담당하므로, 서버만 단독 실행하면 이 기능들은 동작하지 않는다.
