# PeekIt CheckIt

AI 에이전트의 실행 전 검증: 계획에 쓴 외부 정보 가운데 바뀐 것만 다시 확인한다.

## 실행

```sh
uvx --from git+https://github.com/Capstone-Design06-Fall-2026/peekit-checkit peekit-checkit   # MCP 서버 (stdio)
```

## 외부 소스

수정 대상은 작업 폴더 안의 파일만 받는다. 외부 소스는 그 수정의 근거로만 쓴다. `gh`나 MCP 도구로 외부에 직접 쓰는 행동은 검증하지 않는다.

- 근거로 쓸 수 있는 주소: `https://`, `http://`, `github://repos/<owner>/<repo>/...`(gh CLI), `webdav://`, `webdavs://`(.ics 캘린더)
- 에이전트는 외부 소스를 `peekit_read_source`로 읽는다. 피킷은 이때 돌려준 버전을 세션별로 기록한다. 이 도구로 읽지 않은 외부 근거는 작업에 등록할 수 없다.
- 작업의 `metadata.peekit.sources`에는 돌려받은 `uri`를 `path`로 넣는다. 파일을 수정하기 직전에 그 소스를 다시 확인하고, 바뀌었으면 수정을 막는다.

인증 헤더는 사용자 상태 폴더의 `sources.json`에 호스트별로 적는다. Windows는 `%LOCALAPPDATA%\peekit\sources.json`, 그 밖의 OS는 `$XDG_STATE_HOME/peekit/sources.json`(기본값 `~/.local/state/peekit/sources.json`)이다. 값에는 `${이름}` 형식으로 환경변수를 넣을 수 있다.

```json
{"headers": {"api.example.com": {"Authorization": "Bearer ${EXAMPLE_TOKEN}"}}}
```

- 작업 폴더 안의 설정은 읽지 않는다. 받은 프로젝트가 사용자의 토큰을 다른 호스트로 보내게 만들 수 없게 하기 위해서다.
- 헤더는 HTTPS 요청에만 붙이고, 리다이렉트된 주소로는 넘기지 않는다.
- GitHub 소스는 gh CLI의 로그인(`gh auth login` 또는 `GH_TOKEN`)을 그대로 쓴다.

## 구성

- `peekit_checkit/`: 배포되는 패키지. 판정 엔진(`core/`), MCP 서버, Claude Code 플러그인(`.claude-plugin/`, `hooks/`)
- `bench/`: 실험 스크립트. 레포를 클론해서 실행한다. 배포 패키지에는 들어가지 않는다. `bench/everyday/`에서 `uv run python run.py ...`
- `tests/`: `uv run pytest`

변경 내역은 [CHANGELOG.md](CHANGELOG.md)에 있다.
