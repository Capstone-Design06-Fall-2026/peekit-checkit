# AGENTS.md

이 레포에서 일하는 코딩 에이전트(Claude Code, Codex, Antigravity 등)를 위한 안내다. 원칙과 개발 흐름의 원문은
[constitution](.specify/memory/constitution.md)이고, 이 파일과 어긋나면 constitution이 우선한다.

## SpecKit 흐름을 따른다

기능을 더하거나 바꾸는 일은 코드보다 spec이 먼저다. 아래 순서를 건너뛰지 않는다.

1. **specify**: `specs/NNN-이름/spec.md`에 무엇을 왜 하는지 적는다.
2. **plan**: 같은 폴더에 설계(`plan.md`)를 적는다. constitution의 원칙을 게이트로 확인한다.
3. **tasks**: 할 일 목록(`tasks.md`)을 만든다.
4. **implement**: tasks를 따라 구현한다.

명령 표기는 에이전트마다 다르다(Claude Code `/speckit-specify`, Codex `$speckit-specify`). 각 명령은 레포에 남은
관례가 아니라 그 명령의 원래 동작대로 쓴다.

- 기존 기능을 바꾸면 그 기능의 기준 spec(`specs/001`~`specs/006`)도 같은 작업에서 고친다.
- 설계와 기능 정의는 `specs/` 아래에만 쓴다. 다른 위치(예: `docs/.../specs`)에 설계 문서를 만들지 않는다.
- 사용자에게 보이는 변경은 `CHANGELOG.md`에 적는다.

