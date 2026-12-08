# Implementation Plan: 시연 레거시와 외부 검토 API 제거

**Branch**: `refactor/34-remove-legacy` | **Date**: 2026-12-09 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/013-remove-legacy/spec.md`

## Summary

#34의 세 덩어리를 코드에서 걷어 내고, 기준 spec과 문서를 해소된 상태로 맞춘다.

1. **지원서 초안**: `runtime/drafts.py`를 지운다. MCP 서버는 `DraftWorkspace` 대신 작업 폴더 경로와 내부 LLM을 직접 받는다. 초안 도구 4개, 초안 판정 상태(`active`, `verdict`, `history` 쌓기, `draft_updated`), 서버 안내문과 훅 안내의 초안 문장, 훅의 `peekit_save_draft` 요청 주입을 없앤다.
2. **BAZE 검토**: `core/review.py`를 지운다. `engine.check()`는 `review` 인자를 받지 않고, `register()`는 `base.seen`, `base.docs`를 쓰지 않는다. 벤치는 방법 6과 `baze` 제공자를 없앤다.
3. **가짜 게이지**: 원격 화면의 `limit` 줄(`bubble-svg.ts`의 그리기 포함)과 바탕화면 피킷의 `draw_gauge`를 없앤다.

## Technical Context

**Language/Version**: Python 3.11+ (코어, 런타임, 벤치, 바탕화면 피킷), TypeScript/TSX (Claude Code 플러그인 `hooks/`)

**Primary Dependencies**: `mcp` (서버), 표준 라이브러리(엔진), tkinter(바탕화면 피킷). 이번 작업으로 새 의존성은 없다. `review.py`는 표준 라이브러리 `urllib`만 썼으므로 패키지 의존성도 줄지 않는다.

**Storage**: 사용자 상태 폴더의 SQLite(`workspace.sqlite3`)는 그대로다. 초안 DB(`drafts.sqlite3`)는 더 만들지도 열지도 않는다.

**Testing**: `uv run pytest` (외부 API 없음). 플러그인 TS는 자동 시험이 없으므로 `tsc --noEmit`이 되면 형식 검사, 안 되면 검색으로 남은 참조를 확인한다.

**Target Platform**: Windows, Linux(WSL). 바탕화면 피킷은 Windows와 WSL.

**Project Type**: MCP 서버 + 순수 코어 라이브러리 + Claude Code 플러그인 + 바탕화면 앱 + 벤치 스크립트

**Performance Goals**: 해당 없음. 등록에서 `docs`(계획 시점 소스 내용 전체)가 빠져 저장되는 등록이 작아진다.

**Constraints**: 판정 결과 불변(SC-004). 상태 약속(CoreStatus) 형식 불변. 예전에 저장된 등록과 초안 DB 파일은 그대로 읽히거나 무시된다.

**Scale/Scope**: 지우는 파일 4개(`drafts.py`, `review.py`, `test_drafts.py`, `test_review.py`), 고치는 파일 약 20개.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| 원칙 | 확인 | 결과 |
|---|---|---|
| I. 순수 코어가 본체다 | 외부 HTTP API를 부르던 `review.py`가 코어에서 빠진다. 표현 계층에서 판정 규칙을 새로 만들지 않는다. | 통과 (나아짐) |
| II. 에이전트에 묶이지 않는다 | 도구가 줄기만 하고, 남는 도구의 이름, 설명, 입력은 그대로다. | 통과 |
| III. fail-safe | 검토는 판정을 올리기만 했지만 실제 경로에서는 쓰지 않았다. 규칙 판정과 BLOCK 경로(소스 못 읽음, 전처리 실패, 검사 예외)는 바뀌지 않는다. 엔진 정답 시험으로 보인다. | 통과 |
| IV. 바뀐 것만 다시 읽는다 | `seen` 소스를 Peek하던 일(검토가 있을 때만)이 사라진다. 실제 경로의 Peek 수는 같다. | 통과 |
| V. 수정 대상은 작업 폴더 파일 | 바뀌지 않음. | 통과 |
| VI. 판정 코어는 하나다 | 벤치 방법 5와 실제 사용이 같은 `engine.check()`를 같은 인자로 부른다. 벤치만 쓰던 검토 경로가 사라져 오히려 둘이 같아진다. | 통과 (나아짐) |
| 개발 제약 | 테스트는 외부 API를 부르지 않는다. 문서는 한국어. | 통과 |
| 개발 흐름 | 기준 spec 001·002·004·005·006, `CHANGELOG.md`, 버전 0.7.0을 같은 PR에서 고친다. | 통과 |

위반 없음. Complexity Tracking은 비운다.

**Post-design re-check**: research와 data-model에서 정한 내용(아래)도 위 표를 바꾸지 않는다. 통과.

## Project Structure

### Documentation (this feature)

```text
specs/013-remove-legacy/
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/
│   └── mcp-tools.md      # 남는 MCP 도구와 서버 안내문, 빠지는 도구
├── checklists/
│   └── requirements.md
└── tasks.md              # /speckit-tasks
```

### Source Code (repository root)

```text
peekit_checkit/
├── core/
│   ├── engine.py         # check(review=) 제거, register()의 seen/docs 제거, review import 제거
│   └── review.py         # 삭제
└── runtime/
    ├── drafts.py         # 삭제
    ├── server.py         # create_server(root, channel, *, llm, marks, session), 초안 도구·상태 제거, 안내문
    ├── host.py           # DraftWorkspace adapter, application 안내, save_draft 주입 제거
    └── workspace.py      # resume(adapters=)는 그대로 두되 주석의 초안 언급 정리

hooks/
├── link.ts               # 연습 거절 문구
├── remote.tsx            # 절약 현황의 limit 줄 제거
├── bubble-svg.ts         # 'limit' 줄 종류와 그리기, pkgold 패턴 제거
├── copy.ts               # t2Title/t2Used/t2Saved/t2Left 제거
└── theme.ts              # T2_* 색 제거(다른 곳에서 안 쓰면)

desktop/peekit_pet.pyw    # draw_gauge, gauge_h, BAR_USED_PCT/BAR_SAVED_PCT, 게이지 전용 색 제거

bench/everyday/
├── agent.py              # baze 제공자, ChatAgent, BAZE_URL, BAZE 단가 제거
├── run.py                # 방법 6, review import, --provider baze 제거
├── server.py             # decider, 방법 6 재등록, check(review=) 제거
└── summarize.py          # METHOD_NAMES[6] 제거, 모르는 방법은 번호로

tests/
├── test_drafts.py        # 삭제
├── test_review.py        # 삭제
├── test_channel.py       # 초안 판정 시험을 파일 계획 판정 시험으로
├── test_workspace.py     # create_server 인자, save_draft 주입 단언 제거
└── test_external_runtime.py  # create_server 인자

docs/architecture.md, docs/development.md
specs/001,002,004,005,006/spec.md
CHANGELOG.md, pyproject.toml, .claude-plugin/plugin.json, uv.lock
```

**Structure Decision**: 기존 구조를 그대로 쓰고 파일을 지우거나 줄인다. 새 모듈은 만들지 않는다.

## Complexity Tracking

해당 없음.
