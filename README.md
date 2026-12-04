# PeekIt CheckIt

AI 에이전트의 실행 전 검증: 계획에 쓴 외부 정보 가운데 바뀐 것만 다시 확인한다.

## 실행

```sh
uvx --from git+https://github.com/Capstone-Design06-Fall-2026/peekit-checkit peekit-checkit   # MCP 서버 (stdio)
claude plugin install peekit --marketplace Capstone-Design06-Fall-2026/peekit-checkit        # Claude Code 플러그인
```

Claude Code 플러그인은 레포 전체다. 플러그인이 MCP 서버를 `uv run --project <플러그인 폴더> --no-dev peekit-checkit`으로 띄우므로 `PATH`에 uv가 있어야 한다. 처음 뜰 때 플러그인 폴더에 가상환경을 만든다. 클론한 레포를 그대로 쓰려면 `claude --plugin-dir <레포 경로>`로 띄운다.

PeekIt은 계획을 저장할 때 내부 LLM(Claude Haiku 5.5, `claude-haiku-5-5`)으로 그 계획이 기대는 조건, 인자의 근거, 예산, 계약을 만든다(전처리). 키는 환경변수 `ANTHROPIC_API_KEY`에서 읽는다. 키가 없거나 전처리에 실패한 계획은 등록되지만 실행 직전 검사에서 BLOCK으로 막힌다.

## 판정의 흐름

실제 사용(MCP 서버와 플러그인)과 벤치마크가 같은 코어(`peekit_checkit/core/`)를 쓴다. 입력은 전처리 전 단계에서 같다: 사용자의 요청, 에이전트의 계획, 에이전트가 읽은 소스(주소, 버전, 내용), 도구 인터페이스.

1. 전처리(`core/preprocess.py`): 내부 LLM이 구조화 출력으로 규칙을 쓴다. 엔진이 읽은 소스에 맞춰 보고, 틀리면 한 번 고쳐 받는다.
2. 등록(`core/engine.register`): 규칙이 기대는 소스의 버전과 값을 묶어 둔다.
3. 실행 직전 검사(`core/engine.check`): 소스의 버전만 보고(Peek) 바뀐 것만 다시 읽어(Check) KEEP, REFRESH, REPLAN, BLOCK을 낸다.

## 외부 소스

수정 대상은 작업 폴더 안의 파일만 받는다. 외부 소스는 그 수정의 근거로만 쓴다. `gh`나 MCP 도구로 외부에 직접 쓰는 행동은 검증하지 않는다.

- 근거로 쓸 수 있는 주소: `https://`, `http://`, `github://repos/<owner>/<repo>/...`(gh CLI), `webdav://`, `webdavs://`(.ics 캘린더)
- 에이전트는 외부 소스를 `peekit_read_source`로 읽는다. 피킷은 이때 돌려준 버전을 세션별로 기록한다. 이 도구로 읽지 않은 외부 근거는 작업에 등록할 수 없다.
- 파일을 수정하기 전에 `peekit_save_plan`으로 계획(수정 대상, 짧은 제목, 읽은 소스, 쓸 값)을 저장한다. 읽은 외부 소스는 돌려받은 `uri`로 적는다. 사용자의 요청은 플러그인 훅이 채운다. `Edit`/`Write` 직전에 그 계획이 기대는 소스를 다시 확인한다.

인증 헤더는 사용자 상태 폴더의 `sources.json`에 호스트별로 적는다. Windows는 `%LOCALAPPDATA%\peekit\sources.json`, 그 밖의 OS는 `$XDG_STATE_HOME/peekit/sources.json`(기본값 `~/.local/state/peekit/sources.json`)이다. 값에는 `${이름}` 형식으로 환경변수를 넣을 수 있다.

```json
{"headers": {"api.example.com": {"Authorization": "Bearer ${EXAMPLE_TOKEN}"}}}
```

- 작업 폴더 안의 설정은 읽지 않는다. 받은 프로젝트가 사용자의 토큰을 다른 호스트로 보내게 만들 수 없게 하기 위해서다.
- 헤더는 HTTPS 요청에만 붙이고, 리다이렉트된 주소로는 넘기지 않는다.
- GitHub 소스는 gh CLI의 로그인(`gh auth login` 또는 `GH_TOKEN`)을 그대로 쓴다.

## 구성

- `peekit_checkit/`: 배포되는 패키지. 코어(`core/`: 전처리, 판정 엔진, 소스), 런타임(`runtime/`: MCP 서버, 작업 상태, 훅 처리)
- `.claude-plugin/`, `hooks/`, `types/`, `desktop/`: Claude Code 플러그인. 훅은 MCP 서버의 숨은 도구 `peekit_hook`을 부르는 `mcp_tool` 훅이다. 배포 패키지에는 들어가지 않는다.
- `bench/`: 실험 스크립트. 레포를 클론해서 실행한다. 배포 패키지에는 들어가지 않는다. `bench/everyday/`에서 `uv run --group bench python run.py ...`(`openai`는 의존성 그룹 `bench`에만 있다). 주 에이전트는 API로 직접 돌린다(`--provider anthropic|openai`). 키는 `ANTHROPIC_API_KEY`(Anthropic 에이전트와 PeekIt 내부 LLM), `OPENAI_API_KEY`(OpenAI 에이전트)
- `tests/`: `uv run pytest`

변경 내역은 [CHANGELOG.md](CHANGELOG.md)에 있다.
