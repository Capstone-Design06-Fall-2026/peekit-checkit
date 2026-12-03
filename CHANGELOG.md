# Changelog

## Unreleased

### 추가

- 외부 소스(HTTP(S), GitHub, WebDAV 캘린더)를 파일 수정의 근거로 등록할 수 있다. MCP 도구 `peekit_read_source`로 읽으면 훅이 그 버전을 세션별로 기록하고, `Edit`/`Write` 직전에 다시 확인한다.
- 사용자 상태 폴더의 `sources.json`에 호스트별 인증 헤더를 적을 수 있다. `${이름}`은 환경변수로 바뀐다. 헤더는 HTTPS 요청에만 붙는다.
- 수정 대상(target)에 외부 주소를 넣으면 거부한다. 외부 소스는 근거로만 쓴다.

### 바뀐 점 (호환되지 않음)

- 설치하면 최상위 패키지 `peekit_checkit` 하나만 생긴다. 예전의 `peekit`(`ui/`를 다른 이름으로 올리던 것)과 `checkit`는 없어졌다.
  - `from peekit import ...` → `from peekit_checkit import ...`
  - `from peekit.core.<모듈> import ...` → `from peekit_checkit.core.<모듈> import ...`
  - `from checkit.peekit import PeekIt` → `from peekit_checkit.core.rules import PeekIt`
- 실행 명령 `peekit-server` → `peekit-checkit`. 이제 `uvx peekit-checkit`으로 MCP 서버를 바로 띄울 수 있다.
- 소스 폴더 `ui/` → `peekit_checkit/`. Claude Code 플러그인 경로도 함께 바뀐다.
- `checkit/env.py`는 벤치마크 전용이므로 `bench/everyday/env.py`로 옮겼다. 배포 패키지에는 들어가지 않는다.
- 추가 의존성 `ui`를 없앴다. 기본 의존성과 같아서 설치되는 것이 없었다.
- 개발 환경은 uv로 맞춘다. `pip install -e ".[dev]"` 대신 `uv sync`(또는 `uv run ...`)를 쓴다. 추가 의존성 `dev`는 `[dependency-groups]`로 옮겨서 `peekit-checkit[dev]`로는 설치할 수 없다.
- 벤치마크 스크립트는 `sys.path`에 레포 루트를 넣지 않고 설치된 패키지를 쓴다. `uv run`으로 실행한다.
