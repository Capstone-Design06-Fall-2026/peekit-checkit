# Changelog

## 0.5.4 - 2026-12-09

### 문서·spec 정비

- 헌법(`constitution.md` 0.3.0) 원칙 I을 "외부 라이브러리 없는 순수 코어(`core/`)가 본체, MCP 서버·플러그인·바탕화면 피킷은 연결·표현 레이어"로 재정리하고, 바탕화면 피킷의 OS 범위(Windows·WSL, 네이티브 Linux·macOS는 쉽게 지원되지 않는 한 범위 밖)를 명시했다.
- 기준 spec `001`~`006`과 `009`를 전체 의도 점검 결과에 맞게 정비하고, 현재 코드와 어긋나는 항목을 `알려진 불일치` 및 후속 이슈(#33~#36)로 정리했다.
  - `001`·`003`: 텍스트 줄 범위 diff(`linediff.py`) 기본 fallback + 앞단 JSON 등 구조화 파서 계층화, "낡은 실행 차단" 역할 경계 확정, BAZE API(`review.py`) 의존성 제거 반영(#34).
  - `002`·`004`: 인턴 지원서 초안 레거시 제거 반영(#34), 수정·실행 완료 시 계획·계약 해제, `PowerShell`/`NotebookEdit` 감시 포함, `/peekit 켜기`/`끄기` 명시적 동작 반영(#35).
  - `005`·`009`: 바탕화면 피킷의 단일 실행·세션 분리 전제를 폐기하고 화면이 붙은 세션과 1:1 수명 결합(작업 폴더 이름표, 모든 종료 경로 동반 종료)으로 기준 재정렬(#33).
  - `006`: `everyday` 과제 수 현실화(23개), BAZE 의존성 제거(#34), `travelplanner`를 초반 LLM 없는 보조 실험(보관)으로 범위 명시.

## 0.5.3 - 2026-12-09

### 문서

- `AGENTS.md`의 명세 주도 개발 규칙을 갱신해 기본 Spec Kit 실행 순서(`speckit-specify` → `speckit-plan` → `speckit-tasks` → `speckit-implement` → `speckit-converge`), 품질 검증 스킬(`speckit-clarify`, `speckit-checklist`, `speckit-analyze`), 자동 단계 연결·미완료 단계 재개·외부 워크플로우 엔진 미실행 원칙을 명시했다.

## 0.5.2 - 2026-12-08

### 고침

- 계획 없는 수정에서 읽은 뒤 파일이 바뀌었거나 다른 세션이 같은 파일을 수정 중일 때, 훅이 일반 문구("PeekIt 확인 필요") 대신 엔진이 정한 구체적인 거부 이유(`WriteDeniedError`)를 에이전트에 전달하도록 고쳤다. 파일 내용이나 일반 예외 원문은 계속 지시 경계 밖으로 노출되지 않는다.
- 작업 상태 DB의 세션별 읽기 기록(`reads`)과 사용자 요청 기록(`request:<세션>`)에 24시간 보관 기한(`session_activity` 추가형 테이블, 스키마 6 유지)과 자동 정리(서버 시작 시와 1시간 간격)를 추가해, 세션과 서브에이전트 기록이 계속 쌓이지 않도록 했다. 예전 버전의 `prompt:*` 잔재도 함께 삭제한다.
- 대기 중인 작업(계획, 도구 계약, 근거 미연결 작업, 재등록 필요 대상, 초안)이 없을 때 다른 세션의 읽기 기록 때문에 새 세션마다 "There are prior reads with no registered action" 안내가 포함되던 문제를 없앴다. `peekit_status(include_pending=true)`의 `previous_reads`도 만료된 세션과 현재 세션의 읽기를 제외한다.

## 0.5.1 - 2026-12-08

### 고침

- `PreToolUse` 훅에 `"onFailure": "block"`을 추가해 MCP 서버 미기동·종료·시간 초과 등 호스트 수준 실패 때도 `Edit`, `Write`, `Bash`, 외부 MCP 호출이 검증 없이 통과하지 않도록 했다.
- 훅 처리(`host.answer()` 및 `peekit_hook` 진입부)가 `OutsideWorkspace`를 제외한 모든 `Exception`(`subprocess.TimeoutExpired`, `LLMError` 등 포함)을 포착해 `PreToolUse`에서는 거부하고 그 외 이벤트에서는 맥락으로 알리도록 고쳤다.
- 작업 상태 DB(`workspace.sqlite3`)의 하위 호환 변경에서는 `SCHEMA`를 유지하고 비호환 변경에서만 올리도록 규칙을 정했다. 더 새 버전의 피킷이 스키마를 올려 충돌할 때는 `SchemaVersionError`로 Claude Code 세션 재시작 안내를 분명히 돌려준다.

## 0.5.0 - 2026-12-08

### 바뀐 점 (호환되지 않음)

- "사용하기"가 작업 폴더 단위에서 세션 단위가 되었다. Claude Code 세션마다 꺼진 채 시작하고, `/clear` 뒤에도, 세션 도중 MCP 서버가 다시 떠도 그대로다(사용자 상태 폴더의 `sessions/<세션 ID>` 표시로 이어 감, 하루 지나면 무효). 같은 세션 ID로 `claude --resume`하면 하루 안에는 켜짐이 이어진다. 같은 폴더의 다른 세션에는 영향이 없고, 켜고 끌 때 다른 세션의 수정 예약이나 안내 기록을 지우지 않는다. 예전 버전이 작업 폴더마다 남긴 켜짐 표시(`enabled` 파일)는 켜짐으로 보지 않으므로, 업데이트 뒤 한 번 다시 켜야 한다.
- 화면에 보이는 판정(띠, 상태 줄, 패널, 바탕화면 피킷)은 그 세션의 검사 결과만 보인다. 그 대상의 수정이 성공하거나, 메시지를 보낼 때 대기 항목이 없거나, `/clear`·`/resume`으로 대화가 바뀌거나, 확인할 것이 없을 때 지워지고(초안 판정도 함께), 세션을 넘어 남지 않는다.
- MCP 서버의 상태에 `modeScope: "session"`이 더해졌다. 플러그인은 이 값이 없는 서버(0.4.0 이전)와는 연결하지 않고 연결 오류로 둔다. 세션 단위 사용하기를 모르는 서버와 섞여 엉뚱한 세션이 켜지는 일을 막는다.
- 바탕화면 브리지의 `state.json`(짝 하나가 쓰던 파일)을 창마다의 `win.<창 ID>.json`으로 바꿨다. 짝은 바탕화면 피킷이 가장 최근에 쓴 창으로 고르고 `pet.json`의 `owner`로 알린다. 부탁(`request.json`)에는 처리할 창(`owner`)이 붙는다.
- 바탕화면 피킷과 플러그인이 주고받는 폴더를 플러그인 설치 폴더 안 `.peekit-desktop`에서 Windows 사용자 상태 폴더의 `peekit\desktop`(`%LOCALAPPDATA%\peekit\desktop`)으로 옮겼다. 플러그인 버전이 바뀌어도 같은 폴더를 쓰고, WSL의 플러그인도 같은 Windows 폴더를 쓴다.

### 추가

- 바탕화면 피킷이 처음 뜰 때 예전 폴더의 위치와 꺼짐 설정을 한 번 옮겨 오고, 예전 버전이 띄워 둔 피킷을 끝낸 뒤 대신 남는다.
- 더 새 버전의 플러그인이 짝이 되면 떠 있는 바탕화면 피킷이 그 버전의 스크립트로 스스로 바뀐다. 옛 피킷은 새 피킷이 떴다고 답한 뒤에만 끝나므로, 새 피킷이 뜨지 못하면 옛 피킷이 그대로 남는다. 같거나 낮은 버전으로는 바뀌지 않는다.
- 바탕화면 피킷의 오른쪽 클릭 메뉴에서 "이번만 닫기"와 "자동으로 띄우지 않기"를 따로 고른다. 이번만 닫으면 그때 열려 있던 세션은 다시 띄우지 않고, 그 뒤에 시작한 세션이 다시 띄운다.
- 사람이 닫지 않았는데 바탕화면 피킷이 끝나면(교체 실패, 강제 종료) 화면이 붙은 세션이 다시 띄운다. 띄워도 뜨지 않으면 연달아 1분 간격으로 세 번까지만 시도한다. 저절로 띄운 피킷은 꺼짐 설정이 켜져 있으면 창을 보이지 않고 바로 끝난다.
- 구성 요소마다의 라이프사이클을 상태 머신으로 정리했다(`specs/009-plugin-lifecycle/state-machine.md`).
- 플러그인이 MCP 서버에 연결하지 못하면(업데이트 직후 늦게 뜸, 서버 재시작) 처음 1분은 2초, 그 뒤로는 15초 간격으로 다시 연결한다. 한 번 연결한 적이 있으면 연결 명령을 누르지 않아도 이어진다.

### 고침

- 바탕화면 피킷의 짝과 부탁 처리는 사람이 보는 화면이 붙은 세션만 한다. `claude -p`, SDK, 휴대폰만 붙은 세션이 짝을 가져가지 않고, 화면이 모두 떨어지면 자기 창 파일을 지운다. 플러그인을 다시 불러온 창은 그것만으로 짝을 가져가지 않는다.
- 피킷의 부탁은 피킷이 정한 창에서 한 번만 처리된다. 여러 창이 떠 있거나 짝인 창을 다시 불러와도 같은 부탁을 두 번 처리하지 않는다. 창이 없을 때 누른 예는 VS Code 창이 열린 뒤 처음 생긴 짝이 처리한다.
- 세션이 끝나면(`/clear` 제외) 플러그인이 타이머를 멈추고 1.5초 안에 자기 창 파일을 지운다. 다른 창이 있으면 피킷이 그 창과 짝이 되고, 없으면 꺼진 상태로 보인다. 플러그인을 다시 불러온 직후에도 브리지를 다시 찾지 않고 지우며, 끝나기 전에 시작한 연결이나 중계가 늦게 끝나도 타이머를 다시 걸지 않는다.
- 바탕화면 피킷이 연결이 잠깐 끊겼다 돌아오거나, 짝이 바뀌거나, 두 창 사이를 오갈 때 같은 판정을 다시 알리지 않는다. 대상 줄이 다른 판정은 새 판정으로 알린다. 양쪽 모두 브리지 파일을 임시 파일 뒤 이름 바꾸기로 쓰고, Windows에서 이름 바꾸기가 거절되면 잠시 다시 시도한다. 피킷은 닫기 표시를 쓰지 못하면 닫지 않는다.
- 플러그인이 피킷 파일을 읽다 실패한 것(Windows 공유 위반)을 피킷이 꺼진 것으로 보고 띄우던 문제, 브리지 찾기에 한 번 실패하면 다시 찾지 않던 문제를 고쳤다.
- 플러그인: 먼저 시작한 연결의 늦은 답이 나중 연결, 처음부터, 연습 화면을 덮어쓰지 않는다. 연결 중 서버가 맞지 않는 약속을 주면 연결됨을 잠깐도 보이지 않는다. `/clear` 뒤 화면 상태가 비면 다음 상태 읽기에서 다시 그린다.
- 사용하기: 꺼진 세션에서 켜진 세션으로 `/resume`했을 때 꺼져 있던 세션에 켜짐 표시를 남기던 문제를 고쳤다.
- 로컬 통로 파일을 쓰지 못해도(Windows 공유 위반) 훅이 검사 없이 지나가거나 서버가 뜨지 못하는 일이 없다. 파일이 사라지면 다음 훅이나 상태 읽기 때 다시 쓴다. 서버가 끝날 때 세션 모델 답을 기다리던 호출과 플러그인 요청이 바로 돌아온다.
- Claude Code 세션 모델 중계: 플러그인이 오래 걸리는 일감을 처리하는 동안에도 살아 있는 것으로 보고, 플러그인은 일감을 동시에 4개까지 처리하며 계속 받아 간다. 일감 하나가 15초를 넘으면 다른 요청이 실패하던 문제를 고쳤다.
- 로컬 통로 파일(`channels/<세션 ID>.json`)은 그 파일을 쓴 프로세스만 지운다. 끝난 프로세스가 남긴 하루 넘은 파일은 다음 시작 때 정리한다.
- MCP 서버가 알리는 버전이 패키지 버전과 같다(예전에는 0.3.1로 고정).
- CLI 제공자가 시간 초과로 끝낼 때 Windows에서도 손자 프로세스까지 끝내, 시간 초과 뒤 5초 안에 오류로 돌아온다. MCP 서버가 끝나면 실행 중인 CLI도 끝내고 새 호출을 받지 않으며, Windows에서는 호출마다 작업 개체를 두어 서버가 강제로 끝나도 남지 않는다.
- 도구 줄 판정 카드는 세션 안에서 최근 100개만 남긴다.

## 0.4.0 - 2026-12-08

### 추가

- 롤링 릴리스: PR이 합쳐질 때마다 버전이 올라간다. 설치한 플러그인은 `claude plugin update peekit`으로 최신 버전을 받는다.
- 피킷 띠: 사용 중이 아니면 입력창 위 띠에 메뉴가 바로 보인다. 피킷 부르기를 한 번 더 누르지 않는다. 사용 중에는 메뉴 버튼으로 연다. 터미널 띠의 피킷은 누르는 버튼이 아니라 그림이다.
- 바탕화면 피킷: 사람이 보는 화면(터미널, VS Code 창, 데스크톱 앱)이 붙은 세션이 로드되면 저절로 띄운다. `claude -p`나 휴대폰만 붙은 세션에서는 띄우지 않는다. 꾸미기에서 자동 띄우기를 켜고 끌 수 있고, 끄면 피킷 창의 피킷 끄기와 같은 표시(`pet_off.json`)를 남긴다.
- 바탕화면 피킷을 네이티브 Windows에서도 띄운다. Windows와 WSL 모두 Windows 쪽 uv가 uv 관리 파이썬으로 실행하므로(`uv run --no-project --managed-python --gui-script`) Python 런처(`pyw`)가 필요 없다. `uvw`가 없으면 `uv`를 숨긴 창으로 띄우고, uv가 없으면 그렇다고 알린다. macOS와 Linux에서는 띄우지 않는다.
- 피킷 내부 모델의 제공자와 모델을 고를 수 있다. Claude Code 세션 모델(키 없이 지금 세션의 계정으로 답함), Anthropic API, OpenAI 호환 API(OpenAI, OpenRouter, 사내 프록시), 로그인된 Claude CLI(`claude -p`), Codex CLI(`codex exec`), Antigravity CLI(`agy -p`) 가운데 하나다. 설정은 사용자 상태 폴더의 `llm.json`에 두고 다음 호출부터 반영된다. 설정 파일이 없을 때는 `PEEKIT_LLM_PROVIDER`, `PEEKIT_LLM_MODEL`, `PEEKIT_LLM_BASE_URL`을 읽는다.
- API 키는 사용자 상태 폴더의 `.env`, 같은 이름의 환경변수(`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`) 순으로 찾는다. 작업 폴더의 `.env`는 읽지 않는다.
- 피킷 프로세스가 같은 세션의 플러그인을 위한 로컬 통로(127.0.0.1의 빈 포트, 요청마다 무작위 토큰)를 연다. 포트와 토큰은 사용자 상태 폴더의 `channels/<세션 ID>.json`에 소유자 전용으로 적고 끝날 때 지운다. Claude Code 세션 모델 요청이 이 통로로 오간다.
- 판정 엔진을 코어 하나로 합쳤다(`peekit_checkit/core/`: `preprocess`, `engine`, `spec`, `llm`). 실제 사용과 벤치마크가 같은 입력(요청, 계획, 읽은 소스, 도구 인터페이스)을 같은 코어에 넣는다.
- 전처리: 내부 LLM(사용자가 고른 제공자와 모델)이 계획이 기대는 조건, 인자의 근거, 감시할 입력, 예산, 계약을 구조화 출력으로 만든다. 엔진이 읽은 소스에 맞춰 보고 한 번 고쳐 받으며, 끝내 실패하면 그 계획은 BLOCK된다.
- MCP 도구 `peekit_save_plan`: 파일 수정 전에 계획(수정 대상, 제목, 읽은 소스, 쓸 값)을 저장한다. 플러그인 훅이 사용자의 요청(UserPromptSubmit)을 모아 채운다.
- 값 인자의 근거 소스나 필드가 사라지면 BLOCK한다.
- 외부 소스(HTTP(S), GitHub, WebDAV 캘린더)를 파일 수정의 근거로 등록할 수 있다. MCP 도구 `peekit_read_source`로 읽으면 훅이 그 버전을 세션별로 기록하고, `Edit`/`Write` 직전에 다시 확인한다.
- 사용자 상태 폴더의 `sources.json`에 호스트별 인증 헤더를 적을 수 있다. `${이름}`은 환경변수로 바뀐다. 헤더는 HTTPS 요청에만 붙는다.
- 수정 대상(target)에 외부 주소를 넣으면 거부한다. 외부 소스는 근거로만 쓴다.
- MCP 도구 `peekit_save_contract`: `git push`, `gh pr create` 같은 Bash 명령이나 외부 MCP 도구를 실행하기 전에, 실행 시점에도 성립해야 하는 도구 계약(equals, unchanged, absent)을 저장한다. 플러그인 훅이 Bash와 외부 MCP 호출 직전에 그 호출에 해당하는 계약을 검사하고, 위반하면 실행을 거부한다(BLOCK). 해당 여부는 내부 LLM이 정하고, 정하지 못하면 모든 대기 계약을 검사한다. 계약이 없으면 내부 LLM을 부르지 않는다. 작업 상태 스키마는 6이 되었다.
- JSON이 아닌 텍스트 근거(Markdown, 코드)는 줄 범위로 감시할 수 있다(`watches`의 `path`에 `L12-L30`). 전처리는 이런 소스를 줄 번호와 함께 보여 주고, 등록할 때 계획 시점의 원문을 보관한다. 파일이 바뀌면 histogram diff로 hunk를 구해, 감시하는 줄을 건드리면 REPLAN, 아니면 KEEP이다. 범위 바로 앞뒤에 줄을 넣는 것은 범위를 건드리지 않은 것으로 본다.

### 바뀐 점 (호환되지 않음)

- 내부 모델에 기본 제공자가 없다. 피킷 패널의 모델 설정에서 고르기 전에는 내부 모델 호출이 실패하고 계획은 BLOCK된다. `ANTHROPIC_API_KEY`로 쓰던 사용자도 Anthropic API를 한 번 골라야 한다.
- 손으로 쓴 규칙을 없앴다. `core/rules.py`(`PeekIt`), `core/world.py`, 작업 파일의 규칙(조건, 인자 계산, 예산, 계약), 초안 저장의 고정 규칙이 모두 전처리로 바뀌었다.
- 런타임 모듈을 `peekit_checkit/runtime/`으로 옮겼다(`server`, `workspace`, `drafts`, `host`, `source_config`, `state`). 실행 명령은 `peekit_checkit.runtime.server:main`이다.
- Claude Code 플러그인을 레포 루트로 옮겼다(`.claude-plugin/`, `hooks/`, `types/`, `desktop/`). 배포 패키지에는 플러그인 파일이 들어가지 않는다. 플러그인은 레포를 마켓플레이스로 삼아 설치하고(`claude plugin install peekit --marketplace Capstone-Design06-Fall-2026/peekit-checkit`), MCP 서버는 `uv run --project ${CLAUDE_PLUGIN_ROOT} --no-dev peekit-checkit`으로 뜬다. `PATH`에 uv가 있어야 한다. `runtime/start.py`, 환경변수 `PEEKIT_PYTHON`, `plugin_dir()`는 없어졌다.
- 작업에 `metadata.peekit`을 넣던 방식 대신 `peekit_save_plan`을 쓴다. 예전 형식으로 저장된 대기 작업은 다시 등록하라는 안내와 함께 막힌다(작업 상태 스키마 5).
- 초안 저장(`peekit_save_draft`)에 사용자의 요청(`request`)이 필요하다. 예전 형식의 초안은 다시 저장해야 한다.
- `FileRef`, `SourceRef`, `selected_value`, `value_hash`, `to_source_ref`를 공개 API에서 뺐다.
- `anthropic`과 `openai`가 기본 의존성이 되었다.
- `AnthropicLLM`을 `peekit_checkit.core`에서 `peekit_checkit.providers`로 옮겼다. 코어(`core/llm.py`)에는 내부 LLM 인터페이스(`StructuredLLM`)와 `LLMError`만 남는다.
- 플러그인 훅이 `python3 -I hooks/workspace.py` 명령 대신 MCP 서버의 `peekit_hook` 도구를 부른다(`mcp_tool` 훅, Claude Code 2.1.118 이상). 이벤트마다 인터프리터를 새로 띄우지 않고 `PATH`의 `python3`에도 기대지 않는다. `peekit_hook`은 `_meta.ui.visibility`가 `["app"]`이라 모델에게는 보이지 않는다. `hooks/workspace.py`와 `runtime.host.main`은 없어졌다.
- 벤치마크(`bench/everyday`)는 `claude -p` 대신 이 프로세스가 API로 돌리는 에이전트를 쓴다(Anthropic, OpenAI). 도구 환경도 같은 프로세스 안에서 돈다. 주 에이전트와 PeekIt 내부 LLM의 사용량을 모두 잰다. `validate.py --peekit`는 없어졌다. 벤치 의존성(`openai`)은 의존성 그룹 `bench`에 둔다(`uv run --group bench`).

- 설치하면 최상위 패키지 `peekit_checkit` 하나만 생긴다. 예전의 `peekit`(`ui/`를 다른 이름으로 올리던 것)과 `checkit`는 없어졌다.
  - `from peekit import ...` → `from peekit_checkit import ...`
  - `from peekit.core.<모듈> import ...` → `from peekit_checkit.core.<모듈> import ...`
  - `from checkit.peekit import PeekIt`는 대신할 것이 없다(손으로 쓴 규칙을 없앴다).
- 실행 명령 `peekit-server` → `peekit-checkit`. 이제 `uvx peekit-checkit`으로 MCP 서버를 바로 띄울 수 있다.
- 소스 폴더 `ui/` → `peekit_checkit/`.
- `checkit/env.py`는 벤치마크 전용이므로 `bench/everyday/env.py`로 옮겼다. 배포 패키지에는 들어가지 않는다.
- 추가 의존성 `ui`를 없앴다. 기본 의존성과 같아서 설치되는 것이 없었다.
- 개발 환경은 uv로 맞춘다. `pip install -e ".[dev]"` 대신 `uv sync`(또는 `uv run ...`)를 쓴다. 추가 의존성 `dev`는 `[dependency-groups]`로 옮겨서 `peekit-checkit[dev]`로는 설치할 수 없다.
- 벤치마크 스크립트는 `sys.path`에 레포 루트를 넣지 않고 설치된 패키지를 쓴다. `uv run`으로 실행한다.
