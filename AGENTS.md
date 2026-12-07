# AGENTS.md

이 레포에서 일하는 코딩 에이전트(Claude Code, Codex, Antigravity 등)를 위한 작업 규칙이다.
원칙의 원문은 [constitution](.specify/memory/constitution.md)이고, 이 파일과 어긋나면 constitution을 따른다.

## 동작을 바꾸는 일은 spec부터 한다

사용자가 보는 동작, MCP 도구의 입출력, 판정 결과가 바뀌는 일은 코드를 건드리기 전에 SpecKit 흐름을 밟는다.
사용자가 "만들어 줘", "고쳐 줘"처럼 구현을 바로 요청해도 같다.
spec이 기준이어야 PR 검토와 다음 작업이 코드가 아닌 의도를 보고 판단할 수 있다.

동작이 그대로인 일(오타, 리팩터링, 테스트 추가, 문서 다듬기)은 이 흐름 없이 해도 된다.
그 과정에서 spec과 코드가 어긋난 곳을 찾으면 spec을 고친다.

## 순서

| 단계 | Claude Code | 만드는 것 |
|---|---|---|
| 1. 무엇을, 왜 | `/speckit-specify` | `specs/NNN-이름/spec.md` |
| 2. 설계 | `/speckit-plan` | 같은 폴더의 `plan.md` (constitution을 게이트로 확인) |
| 3. 할 일 | `/speckit-tasks` | 같은 폴더의 `tasks.md` |
| 4. 구현 | `/speckit-implement` | 코드와 테스트 |

- spec에 정할 것이 남아 있으면 2단계 전에 `/speckit-clarify`를 쓴다.
- tasks를 만든 뒤 구현 전에 spec, plan, tasks가 서로 맞는지 보려면 `/speckit-analyze`를 쓴다.
- 코드가 spec, plan, tasks에 못 미치면 `/speckit-converge`로 남은 일을 tasks에 덧붙인다.
- Codex는 `/` 대신 `$`를 쓴다(`$speckit-specify`).
- 각 명령은 그 명령의 원래 동작대로 쓴다. 레포에 남은 예전 산출물의 모양을 근거로 단계를 덧붙이거나 건너뛰지 않는다.

## 함께 고칠 것

- 기존 기능을 바꾸면 그 기능의 기준 spec(`specs/001`~`specs/006`)도 같은 작업에서 고친다.
- 사용자에게 보이는 변경은 `CHANGELOG.md`에 적는다.
- 설계와 기능 정의는 `specs/` 아래에만 둔다. 다른 위치(예: `docs/.../specs`)에 설계 문서를 만들지 않는다.

## PR마다 버전을 올린다

이 레포는 롤링 릴리스다. Claude Code는 플러그인의 버전이 바뀌어야 설치된 플러그인을 새로 받으므로, 모든 PR이 버전을 올린다.

- `pyproject.toml`과 `.claude-plugin/plugin.json`의 `version`을 같은 값으로 올리고, `uv lock`으로 `uv.lock`도 맞춘다.
- 1.0.0 전에는 새 기능이나 호환되지 않는 변경이 있으면 MINOR(`0.x.0`), 그 밖(버그 수정, 문서, 리팩터링)은 PATCH(`0.x.y`)를 올린다.
- `CHANGELOG.md`에는 `Unreleased` 대신 그 버전의 제목(`## 0.x.y - 날짜`) 아래에 적는다.
- 다른 PR이 먼저 합쳐져 버전이 겹치면, 합치기 전에 main의 버전보다 높게 다시 올린다.

## 끝내기 전에

- 바뀐 동작이 spec에 적혀 있고, spec과 코드가 서로 같은 말을 하는가
- 기준 spec과 `CHANGELOG.md`를 고쳤는가
- 버전을 올리고 `CHANGELOG.md`의 그 버전 제목 아래에 적었는가
