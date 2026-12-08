# AGENTS.md

이 레포에서 일하는 코딩 에이전트(Claude Code, Codex, Antigravity 등)를 위한 작업 규칙이다.
원칙의 원문은 [constitution](.specify/memory/constitution.md)이고, 이 파일과 어긋나면 constitution을 따른다.

## 명세 주도 개발

`specs/` 아래 폴더 하나는 기능 하나의 기준 spec이다. 기준 spec은 그 기능의 지금 동작을 적고, 기능이 바뀌면 함께 고쳐 쓴다.
spec이 기준이어야 PR 검토와 다음 작업이 코드가 아닌 의도를 보고 판단할 수 있다.
일의 종류에 따라 spec을 다루는 방법이 다르다.

| 일 | spec | Spec Kit 스킬 |
|---|---|---|
| 새 기능 (어느 기준 spec에도 속하지 않는 동작) | 새 `specs/NNN-이름/`을 만든다. 그 폴더가 그 기능의 기준 spec이 된다 | 아래 순서대로 쓴다 |
| 기존 기능의 변경과 제거 (사용자가 보는 동작, MCP 도구의 입출력, 판정 결과가 바뀌는 일) | 그 기능의 기준 spec을 먼저 고친 뒤 구현한다 | 쓰지 않는다 |
| 동작이 그대로인 일 (오타, 리팩터링, 테스트 추가, 문서 다듬기) | 그대로 둔다. 하다가 spec과 코드가 어긋난 곳을 찾으면 기준 spec을 고친다 | 쓰지 않는다 |

사용자가 "만들어 줘", "고쳐 줘"처럼 구현을 바로 요청해도 같다. 어느 쪽인지 애매하면 시작 전에 묻는다.

### 기존 기능을 바꿀 때

- `speckit-specify`를 부르지 않고 새 `specs/NNN` 폴더도 만들지 않는다. 같은 기능을 두 spec이 말하면 어느 쪽이 기준인지 흐려진다.
- 그 기능의 `spec.md`와, 같은 폴더의 상태 머신(`state-machine.md`)과 계약(`contracts/`)을 고친다. 여러 기능에 걸치면 각 기준 spec을 고친다.
- 기준 spec에는 지금 동작만 적는다. "(NNN에서 바꿈)" 같은 작업 이력은 적지 않는다. 이력은 git과 `CHANGELOG.md`가 맡는다.

### 새 기능을 만들 때

- 기본 실행 순서: `speckit-specify` → `speckit-plan` → `speckit-tasks` → `speckit-implement` → `speckit-converge`
- 필요에 따라 `speckit-clarify`, `speckit-checklist`, `speckit-analyze`를 품질 검증 단계로 실행한다.
- 각 단계는 에이전트가 자동으로 연결하여 수행하며, 사용자의 의사결정이 필요한 경우에만 중단한다.
- 기존 명세와 작업 진행 상태를 확인하여 미완료 단계부터 재개한다.
- 별도의 Spec Kit CLI 워크플로우 엔진이나 외부 에이전트 프로세스를 실행하지 않는다.
- 각 스킬은 원래 동작대로 사용한다. 레포에 남은 예전 산출물의 모양을 근거로 단계를 덧붙이거나 건너뛰지 않는다.
- 구현이 끝나 합칠 때 그 폴더에는 `spec.md`와 지금도 쓰는 약속(`contracts/`, 상태 머신)만 남기고, `plan.md`, `tasks.md`, `research.md` 같은 작업 산출물은 지운다. 남은 폴더는 기준 spec으로서 위 규칙대로 고쳐 쓴다.

| 단계 | 스킬 | 만드는 것 / 역할 |
|---|---|---|
| 1. 무엇을, 왜 | `speckit-specify` | `specs/NNN-이름/spec.md` |
| 2. 설계 | `speckit-plan` | 같은 폴더의 `plan.md` (constitution을 게이트로 확인) |
| 3. 할 일 | `speckit-tasks` | 같은 폴더의 `tasks.md` |
| 4. 구현 | `speckit-implement` | 코드와 테스트 |
| 5. 수렴 | `speckit-converge` | 코드가 spec, plan, tasks에 못 미치면 남은 일을 `tasks.md`에 덧붙이고 보완 |

- 품질 검증 스킬:
  - `speckit-clarify`: spec에 정할 것이 남아 있으면 설계 전에 모호한 부분을 정리한다.
  - `speckit-checklist`: 요구사항과 명세의 완성도를 점검할 체크리스트를 만든다.
  - `speckit-analyze`: tasks를 만든 뒤 구현 전에 spec, plan, tasks가 서로 맞는지 검증한다.
- 에이전트별 호출 표기: Claude Code는 `/`(`/speckit-specify`), Codex는 `$`(`$speckit-specify`)를 쓴다.

## 함께 고칠 것

- 기존 기능을 바꾸면 그 기능의 기준 spec(`specs/` 아래 그 기능의 폴더)도 같은 작업에서 고친다.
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
