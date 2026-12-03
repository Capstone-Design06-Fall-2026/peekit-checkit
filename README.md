# PeekIt CheckIt

AI 에이전트의 실행 전 검증: 계획에 쓴 외부 정보 가운데 바뀐 것만 다시 확인한다.

## 실행

```sh
uvx --from git+https://github.com/Capstone-Design06-Fall-2026/peekit-checkit peekit-checkit   # MCP 서버 (stdio)
```

## 구성

- `peekit_checkit/`: 배포되는 패키지. 판정 엔진(`core/`), MCP 서버, Claude Code 플러그인(`.claude-plugin/`, `hooks/`)
- `bench/`: 실험 스크립트. 레포를 클론해서 실행한다. 배포 패키지에는 들어가지 않는다. `bench/everyday/`에서 `uv run python run.py ...`
- `tests/`: `uv run pytest`

변경 내역은 [CHANGELOG.md](CHANGELOG.md)에 있다.
