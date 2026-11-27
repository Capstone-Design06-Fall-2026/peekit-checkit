# Changelog

## Unreleased

### 바뀐 점 (호환되지 않음)

- 설치하면 최상위 패키지 `peekit_checkit` 하나만 생긴다. 예전의 `peekit`(`ui/`를 다른 이름으로 올리던 것)과 `checkit`는 없어졌다.
  - `from peekit import ...` → `from peekit_checkit import ...`
  - `from peekit.core.<모듈> import ...` → `from peekit_checkit.core.<모듈> import ...`
  - `from checkit.peekit import PeekIt` → `from peekit_checkit.core.rules import PeekIt`
- 실행 명령 `peekit-server` → `peekit-checkit`. 이제 `uvx peekit-checkit`으로 MCP 서버를 바로 띄울 수 있다.
- 소스 폴더 `ui/` → `peekit_checkit/`. Claude Code 플러그인 경로도 함께 바뀐다.
- `checkit/env.py`는 벤치마크 전용이므로 `bench/everyday/env.py`로 옮겼다. 배포 패키지에는 들어가지 않는다.
