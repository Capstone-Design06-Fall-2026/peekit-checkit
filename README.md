# PeekIt CheckIt

AI 에이전트가 파일을 수정하기 직전에, 계획을 세울 때 근거로 삼은 정보가 지금도 같은지 확인하는 Claude Code 플러그인이자 MCP 서버다(이하 피킷). 근거 전체를 다시 읽지 않고 버전이 바뀐 근거만 다시 읽는다. `git push`나 외부 MCP 도구처럼 되돌리기 어려운 행동은 실행 직전에 저장해 둔 도구 계약이 지금도 성립하는지 검사한다.

## 배경

에이전트가 계획을 세운 시점과 실행하는 시점은 다를 수 있다. 사용량 한도로 세션이 종료된 뒤 다음 날 `--resume`으로 이어 하거나, 긴 작업 중간에 다른 일을 먼저 처리하는 경우다. 그 사이 계획이 의존하던 정보(식당 목록, 공고, 일정, 이슈 상태)가 바뀌면 에이전트는 계획 당시의 판단대로 파일을 고친다.

근거를 모두 다시 읽고 다시 계획하면 정확하지만 그만큼 토큰과 시간이 든다. PeekIt CheckIt은 계획이 실제로 의존하는 조건만 등록해 두고, 실행 직전에 두 단계로 확인한다.

- **Peek**: 계획이 의존하는 근거의 버전만 비교한다.
- **Check**: 버전이 바뀐 근거만 다시 읽어 조건을 다시 계산하고 판정을 낸다.

## 판정

아래는 설명용 예시다. 사용자가 "1인 3만 원 이하인 식당을 골라 `회식.md`에 이름과 가격을 적어 줘"라고 요청했다. 에이전트는 식당 목록을 읽고 A식당을 골라 계획을 저장했지만, 파일을 고치기 전에 세션이 종료됐다. 다음 날 이어 할 때 피킷은 `회식.md`를 수정하기 직전에 식당 목록의 버전을 비교하고, 바뀐 경우에만 목록을 다시 읽는다.

| 판정 | 예시 상황 | 일반 규칙 | 에이전트가 할 일 |
| --- | --- | --- | --- |
| KEEP | 식당 목록이 그대로다 | 계획이 의존하는 조건과 값에 영향을 주는 변화가 없다 | 계획대로 수정한다 |
| REFRESH | A식당 가격이 2만 8천 원에서 2만 9천 원으로 올랐다 | 근거에서 옮겨 적는 값이 바뀌었다 | 계획은 두고 바뀐 값만 새로 적는다 |
| REPLAN | A식당이 3만 2천 원이 됐고, 조건을 만족하는 B식당이 있다 | 고른 항목이 조건을 어겼지만 다른 후보가 있다 | 어긋난 선택만 다시 정한다 |
| BLOCK | 조건을 만족하는 식당이 하나도 없다 | 대안이 없거나, 계약을 위반하거나, 근거를 확인할 수 없다 | 수정하지 않고 사용자에게 묻는다 |

- REPLAN은 감시하는 입력(작성한 글이 참고한 자료 등)이 바뀌었을 때와, 작성한 글이 줄어든 글자 수 제한을 넘을 때도 나온다. JSON이 아닌 텍스트 근거를 줄 범위로 감시하면 그 줄이 바뀌었을 때만 REPLAN이다.
- BLOCK은 되돌리기 어려운 행동의 계약(같은 예약이 이미 있으면 안 된다 등)을 위반할 때, 근거를 읽을 수 없을 때, 계획을 저장한 뒤 수정 대상 파일이 바뀌었을 때, 계획의 전처리에 실패했을 때 나온다.
- 여러 조건을 동시에 위반하면 가장 강한 판정을 고른다. 강도는 KEEP < REFRESH < REPLAN < BLOCK 순이다.

## 빠른 시작

### 요구 사항

- Claude Code 2.1.118 이상 (플러그인 훅이 `mcp_tool` 훅을 쓴다)
- `PATH`에 있는 [uv](https://docs.astral.sh/uv/)
- 환경변수 `ANTHROPIC_API_KEY`: 계획의 전처리에 쓰는 내부 LLM(Claude Haiku 5.5, `claude-haiku-5-5`)의 키
- GitHub 근거를 쓸 때만 로그인한 gh CLI

### 설치

```sh
claude plugin install peekit --marketplace Capstone-Design06-Fall-2026/peekit-checkit
```

플러그인은 MCP 서버를 `uv run --project <플러그인 폴더> --no-dev peekit-checkit`으로 실행한다. 처음 실행할 때 uv가 플러그인 폴더에 가상환경을 만든다. 클론한 레포를 그대로 쓰려면 `claude --plugin-dir <레포 경로>`로 Claude Code를 연다.

### 켜기

Claude Code에서 `/peekit 켜기`를 입력한다. 피킷은 작업 폴더마다 꺼진 상태로 시작하고, 꺼져 있는 동안 훅은 아무 판단도 하지 않는다. `/peekit 끄기`로 다시 끈다.

### 사용 흐름

피킷을 켠 뒤 첫 메시지를 보내면 훅이 에이전트에게 사용 규칙을 전달한다. 사용자는 평소처럼 요청하고, 에이전트는 다음 순서로 작업한다.

1. 수정할 파일과 근거를 읽는다. 외부 근거는 `peekit_read_source`로 읽는다.
2. `peekit_save_plan`으로 계획(수정 대상, 짧은 제목, 읽은 근거, 쓸 값)을 저장한다. 피킷은 내부 LLM으로 계획이 의존하는 조건을 만들어 등록한다.
3. `Edit`이나 `Write`를 호출하면 훅이 실행 직전에 판정한다. KEEP이면 수정이 진행되고, 그 밖의 판정이면 수정을 거부하고 판정을 알려 준다.
4. 거부당한 에이전트는 바뀐 근거와 대상 파일을 다시 읽고, 계획을 `revision`과 함께 다시 저장한 뒤 수정을 다시 시도한다.
5. 다음 세션에서 사용자가 메시지를 보내면 훅이 대기 중인 수정을 다시 판정해 판정별 개수를 에이전트에게 알린다.

되돌리기 어려운 행동(`git push`, `gh pr create` 같은 Bash 명령이나 외부 MCP 도구)을 할 때는 실행 전에 `peekit_save_contract`로 도구 계약을 저장한다. 훅은 그 호출 직전에 계약을 검사하고, 위반하면 실행을 거부한다(BLOCK). 자세한 내용은 [도구 계약](#도구-계약)에 있다.

### `/peekit` 명령

인자 없이 입력하면 메뉴가 열린다. 한국어와 영어 인자를 모두 받는다.

| 인자 | 동작 |
| --- | --- |
| `패널`, `pane` | 큰 피킷과 판정 기록을 보여 주는 옆 패널을 연다 |
| `연결`, `connect` | MCP 서버에 연결한다 |
| `켜기`, `끄기`, `on`, `off` | 이 작업 폴더에서 피킷을 켜거나 끈다 |
| `꾸미기`, `skin` | 입력창 디자인과 피킷 색을 고른다 |
| `도움말`, `help` | 도움말을 연다 |
| `연습`, `practice` | MCP 서버에 연결하기 전에 가짜 데이터로 네 판정 장면을 미리 본다 |
| `바탕화면`, `desktop` | Windows 바탕화면에 피킷을 표시한다 (`desktop/peekit_pet.pyw`, tkinter) |
| `처음부터`, `reset` | 연결을 끊고 처음 켠 상태로 되돌린다. 고른 디자인은 유지된다 |

### MCP 서버만 실행하기

```sh
uvx --from git+https://github.com/Capstone-Design06-Fall-2026/peekit-checkit peekit-checkit
```

이 명령은 MCP 서버를 stdio 방식으로 실행한다. 작업 폴더는 `PEEKIT_WORKSPACE`, `CLAUDE_PROJECT_DIR`, 현재 폴더 순으로 정한다. 사용자의 요청을 계획에 채우는 일과 `Edit`/`Write` 직전의 판정은 플러그인 훅이 맡으므로, 서버만 쓰면 이 두 가지가 동작하지 않는다.

## 동작 구조

### 판정 코어

실제 사용(MCP 서버와 플러그인)과 벤치마크가 같은 코어(`peekit_checkit/core/`)를 쓴다. 입력도 같다: 사용자의 요청, 에이전트의 계획, 에이전트가 읽은 근거(주소, 버전, 내용), 도구 인터페이스.

1. **전처리** (`core/preprocess.py`): 내부 LLM이 계획이 의존하는 선택과 조건, 감시할 입력, 인자의 근거, 예산, 계약을 구조화 출력(structured outputs)으로 작성한다. 엔진은 그 결과를 읽은 근거와 대조하고, 틀린 곳이 있으면 문제를 알려 한 번 다시 작성하게 한다. 키가 없거나 끝내 실패한 계획은 등록되지만 실행 직전 검사에서 BLOCK된다.
2. **등록** (`core/engine.register`): 규칙이 의존하는 근거의 버전과 값을 기록한다.
3. **실행 직전 검사** (`core/engine.check`): 근거의 버전을 비교하고(Peek), 바뀐 것만 다시 읽어(Check) 판정을 낸다.

JSON이 아닌 텍스트 근거(Markdown, 코드)는 줄 범위로 감시할 수 있다(`watches`의 `path`에 `L12-L30`). 전처리는 이런 근거를 줄 번호와 함께 보여 주고, 등록할 때 계획 시점의 원문을 보관한다. 파일이 바뀌면 histogram diff(`core/linediff.py`)로 바뀐 구간(hunk)을 구하고, 감시하는 줄이 바뀌었으면 REPLAN, 아니면 KEEP으로 판정한다. 범위 바로 앞이나 뒤에 줄을 추가한 것은 범위를 바꾼 것으로 보지 않는다.

### 훅

훅은 모두 MCP 서버의 훅 전용 도구 `peekit_hook`을 호출하는 `mcp_tool` 훅이다(`hooks/hooks.json`). 이벤트마다 인터프리터를 새로 실행하지 않는다.

| 이벤트 | 대상 도구 | 하는 일 |
| --- | --- | --- |
| `UserPromptSubmit` | 없음 | 사용자의 요청을 기록하고, 대기 중인 수정을 다시 판정해 결과를 에이전트에게 알린다 |
| `PostToolUse` | `Read`, `TaskCreate`, `TaskUpdate`, `Edit`, `Write`, `peekit_read_source` | 세션이 읽은 파일과 근거의 버전, 작업 제목, 수정 결과를 기록한다 |
| `PreToolUse` | `Edit`, `Write` | 대상 파일의 계획을 판정하고 KEEP이 아니면 수정을 거부한다 |
| `PreToolUse` | `Bash`, 피킷이 아닌 MCP 도구 | 그 호출에 해당하는 도구 계약을 검사하고 위반하면 실행을 거부한다 |
| `PreToolUse` | `peekit_save_plan`, `peekit_save_draft`, `peekit_save_contract` | 세션 ID를 도구 입력에 넣는다. 계약 저장을 뺀 두 도구에는 사용자의 요청도 넣는다 |
| `PostToolUseFailure` | `Edit`, `Write` | 실패한 수정의 예약을 해제한다 |

- 계획 없이 수정해도, 이 세션에서 읽은 뒤 바뀐 파일이면 다시 읽으라며 거부한다.
- 다른 세션이 같은 파일을 수정하는 중이면 거부한다. 수정 예약은 120초 뒤 만료된다.
- 훅 처리 중 오류가 나면 수정을 거부한다.
- 작업 폴더 밖의 파일 수정은 판정하지 않는다.

### MCP 도구

| 도구 | 용도 |
| --- | --- |
| `peekit_save_plan` | 다음 파일 수정의 계획을 저장한다 |
| `peekit_save_contract` | 되돌리기 어려운 행동의 도구 계약을 저장한다 |
| `peekit_read_source` | 외부 근거를 읽고 그 버전을 세션별로 기록한다 |
| `peekit_status` | UI 상태를 반환한다. `include_pending=true`면 대기 중인 수정과 바뀐 위치를 반환한다 |
| `peekit_set_mode` | 피킷을 켜거나 끈다 |
| `peekit_action` | UI 메뉴 동작(작업 근거 확인)을 실행한다 |
| `peekit_list_drafts`, `peekit_open_draft`, `peekit_check`, `peekit_save_draft` | 인턴 지원서 초안을 다룬다 |
| `peekit_hook` | 훅 전용이다. `_meta.ui.visibility`가 `["app"]`이라 모델에게 보이지 않는다 |

인턴 지원서 초안 도구는 작업 폴더의 공고 JSON(`id`, `fields.company`, 문항 `fields.q1`과 글자 수 제한 `fields.q1_max_len`, 본문 `detail`)과 자료 파일을 근거로 초안을 저장하고 확인한다. 초안을 저장할 뿐 지원서를 제출하지 않는다.

## 외부 근거

계획의 수정 대상으로는 작업 폴더 안의 파일만 지정할 수 있다. 외부 소스는 그 수정의 근거로만 쓴다. 수정 대상에 외부 주소를 넣으면 거부한다. 외부에 직접 쓰는 행동(`gh`, `git push`, 외부 MCP 도구)은 계획으로 등록하지 않고 [도구 계약](#도구-계약)으로 검사한다.

| 주소 | 근거 | Peek에서 비교하는 버전 |
| --- | --- | --- |
| `https://`, `http://` | 웹 문서, API 응답 | `HEAD` 응답의 `ETag` 또는 `Last-Modified` |
| `github://repos/<owner>/<repo>/...` | GitHub API 응답 (gh CLI로 호출) | `HEAD` 응답의 `ETag` |
| `webdav://`, `webdavs://` | `.ics` 캘린더 | `PROPFIND` 응답의 `getetag` |

서버가 버전을 알려 주지 않는 근거는 확인할 때마다 내용을 다시 읽는다.

- 에이전트는 외부 근거를 `peekit_read_source`로 읽는다. 피킷은 이때 반환한 버전을 세션별로 기록한다. 이 도구로 읽지 않은 외부 근거는 계획에 등록할 수 없다.
- 계획에는 읽은 외부 근거를 반환받은 `uri`로 적는다.

### 인증

인증 헤더는 사용자 상태 폴더의 `sources.json`에 호스트별로 적는다. 값에는 `${이름}` 형식으로 환경변수를 넣을 수 있다.

```json
{"headers": {"api.example.com": {"Authorization": "Bearer ${EXAMPLE_TOKEN}"}}}
```

- 작업 폴더 안의 설정은 읽지 않는다. 내려받은 프로젝트가 사용자의 토큰을 다른 호스트로 보내게 만들 수 없게 하기 위해서다.
- 헤더는 HTTPS 요청에만 붙이고, 리다이렉트된 주소에는 전달하지 않는다.
- GitHub 근거는 gh CLI의 로그인(`gh auth login` 또는 `GH_TOKEN`)을 그대로 쓴다.

## 도구 계약

도구 계약은 되돌리기 어려운 행동이 실행되는 시점에도 성립해야 하는 조건이다. 에이전트는 `peekit_save_contract`에 행동 대상(`git push` 같은 명령, 또는 외부 MCP 도구 이름)과 계약 목록을 전달한다. 피킷은 저장할 때 각 계약이 가리키는 근거의 버전과 기준값을 기록한다.

| 종류 | 성립 조건 | 예 |
| --- | --- | --- |
| `equals` | `pointer`의 값이 `value`와 같다 | PR이 아직 열려 있다 |
| `unchanged` | `pointer`의 값이 계약을 저장한 때와 같다 | 다른 사람이 브랜치 head를 바꾸지 않았다 |
| `absent` | `pointer`의 목록에 `match`와 일치하는 항목이 없다 | 같은 신청 기록이 이미 있지 않다 |

- 훅은 `Bash`와 피킷이 아닌 MCP 도구의 호출 직전에, 내부 LLM으로 그 호출이 어떤 행동 대상에 해당하는지 고르고 해당 계약만 검사한다. 내부 LLM이 답하지 못하면 대기 중인 계약을 모두 검사한다. 대기 중인 계약이 없으면 내부 LLM을 호출하지 않는다.
- 근거의 버전이 그대로면 계약도 그대로 성립한 것으로 보고, 버전이 바뀐 근거만 다시 읽는다.
- 계약을 위반하거나 근거를 읽을 수 없으면 BLOCK이고, 호출을 거부한다.
- `task_id`로 연결한 작업(Task)을 완료하면 그 계약은 더 이상 검사하지 않는다.

## 저장 위치

피킷의 기록은 작업 폴더 밖의 사용자 상태 폴더에 보관한다.

| OS | 사용자 상태 폴더 |
| --- | --- |
| Windows | `%LOCALAPPDATA%\peekit\` |
| 그 밖의 OS | `$XDG_STATE_HOME/peekit/` (기본값 `~/.local/state/peekit/`) |

- `sources.json`: 외부 근거의 인증 헤더
- `<작업 폴더 경로의 SHA-256>/`: 작업 폴더별 기록. 켜짐 여부(`enabled`), 읽은 버전과 계획(`workspace.sqlite3`)을 보관한다.

상태 폴더가 작업 폴더 안에 있거나 심볼릭 링크면 기록을 읽지도 쓰지도 않는다. 레포를 클론했을 때 그 안의 기록을 그대로 불러오지 않게 하기 위해서다.

## 레포 구성

```text
peekit_checkit/            배포 패키지 (uvx로 설치되는 범위)
  core/                    전처리, 판정 엔진, 근거 소스(로컬 파일, HTTP, GitHub, WebDAV)
  runtime/                 MCP 서버, 작업 상태, 훅 처리, 인턴 지원서 초안
.claude-plugin/            플러그인 매니페스트와 마켓플레이스 정의
hooks/                     훅 정의(hooks.json)와 피킷 UI(register.tsx)
types/                     UI가 쓰는 상태 타입
desktop/                   Windows 바탕화면 피킷 (tkinter)
bench/                     실험 스크립트
tests/                     pytest 테스트와 UI 테스트
specs/                     기능별 기준 spec (SpecKit)
.specify/                  SpecKit 설정, 템플릿, constitution
```

플러그인 파일(`.claude-plugin/`, `hooks/`, `types/`, `desktop/`)과 `bench/`는 배포 패키지에 들어가지 않는다. 플러그인은 레포 전체를 마켓플레이스로 등록해 설치한다.

## 개발

```sh
uv sync          # 개발 환경
uv run pytest    # 테스트 (CI와 같음)
```

### 벤치마크

벤치마크는 레포를 클론해서 실행한다. 실행 기록은 각 폴더의 `results/`에 쓰며 커밋하지 않는다.

**`bench/everyday/`: 실측 실험**

- API로 실행하는 에이전트(`--provider anthropic|openai|baze`, 추론 강도 `--effort`)가 일상 시나리오(`tasks/*.json`)를 1회차에 계획하고, 2회차에 바뀐 환경에서 이어 한다.
- 그대로 이어 하기, 전부 다시 읽기, 확인 지시, 바뀐 것 목록 주기, PeekIt CheckIt의 다섯 방법을 토큰 사용량과 채점 결과로 비교한다.
- 방법 6은 PeekIt CheckIt에 검사 단계의 변경 검토(`core/review.py`)를 더한 것이다. 근거가 바뀌었을 때 값싼 decision 모델이 바뀐 내용을 읽고, 중복 실행이면 BLOCK, 전제가 바뀌었으면 REPLAN을 추가한다. 판정을 올리기만 하고 내리지 않는다. `--methods 6`으로 지정할 때만 실행되며, 실제 사용(MCP 서버)에는 연결되어 있지 않다.
- `openai`가 의존성 그룹 `bench`에만 있으므로 `uv run --group bench python run.py ...`로 실행한다. 명령 목록은 `run.py`의 docstring에 있다.
- 키는 `ANTHROPIC_API_KEY`(Anthropic 에이전트와 피킷 내부 LLM), `OPENAI_API_KEY`(OpenAI 에이전트), `BAZE_API_KEY`(BAZE 게이트웨이 에이전트와 방법 6의 decision 모델)를 쓴다.

**`bench/travelplanner/`: LLM을 쓰지 않는 모의 분석**

- TravelPlanner 데이터의 계획에 가격 변동, 중복 예약 같은 데이터 변화를 적용하고, 다시 확인하는 범위에 따라 결과가 어떻게 달라지는지 비교한다.
- TravelPlanner 레포와 데이터가 따로 필요하다.

변경 내역은 [CHANGELOG.md](CHANGELOG.md)에 있다.
