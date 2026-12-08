---
description: "Task list for 013-remove-legacy"
---

# Tasks: 시연 레거시와 외부 검토 API 제거

**Input**: Design documents from `specs/013-remove-legacy/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/mcp-tools.md, quickstart.md

**Tests**: spec이 새 시험을 요구하지 않는다. 다만 지우는 코드를 쓰던 기존 시험은 고치거나 지워야 하므로, 그 일은 각 이야기의 구현 작업에 넣었다.

**Organization**: 이야기마다 독립으로 구현하고 확인할 수 있게 나눴다.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: 다른 파일이고 앞선 미완료 작업에 기대지 않아 함께 할 수 있음
- **[Story]**: US1(초안 도구), US2(BAZE 검토), US3(가짜 게이지)

---

## Phase 1: Setup

**Purpose**: 시작 상태 확인

- [X] T001 `uv run pytest`를 돌려 변경 전 기준(통과/실패 목록)을 기록한다 (저장소 루트)

---

## Phase 2: Foundational

없음. 세 이야기는 서로 다른 파일을 고치고 공유 기반이 필요 없다. 단, US1과 US2는 둘 다 `tests/`의 일부와 문서를 고치므로 Polish에서 함께 맞춘다.

---

## Phase 3: User Story 1 - 모델에게 범용 검증 도구만 보인다 (Priority: P1) 🎯 MVP

**Goal**: 초안 도구 4개와 초안 판정 상태, 안내문의 초안 문장, 훅의 초안 연동을 없앤다.

**Independent Test**: `uv run pytest tests/test_workspace.py tests/test_channel.py tests/test_external_runtime.py` 통과, 도구 목록이 [contracts/mcp-tools.md](contracts/mcp-tools.md)의 6개 + `peekit_hook`.

### Implementation for User Story 1

- [X] T002 [US1] `peekit_checkit/runtime/server.py`: `create_server(root: Path, channel=None, *, llm=None, marks=None, session="")`로 바꾸고(`llm` 기본 `ConfiguredLLM()`, research R1), `DraftWorkspace` import와 `main()`의 생성을 바꾼다. 초안 도구 4개(`peekit_list_drafts`, `peekit_open_draft`, `peekit_check`, `peekit_save_draft`), `remember()`, `active`/`verdict`/`draft_updated` 상태, `peekit_set_mode`의 초안 고르기, `peekit_action`의 `elif active` 분기를 지운다. `status()`는 `work.shown`만으로 보일 판정을 정하고 [data-model.md](data-model.md) `CoreStatus.history`를 `[]`, `CoreStatus.verdict`를 `work.shown`에서만 오게 한다(research R2). 서버 `instructions`를 contracts/mcp-tools.md의 문장으로 바꾸고, 모듈 docstring의 초안 언급을 정리한다. `peekit_status`/`peekit_action`의 `work.resume(adapters=(workspace,))`는 어댑터 없이 부른다(research R3).
- [X] T003 [US1] `peekit_checkit/runtime/host.py`: `DraftWorkspace` import, `prompt()`의 어댑터와 `application` 안내 문장, `SAVE_TOOLS`의 `peekit_save_draft`를 지운다. `answer()`가 `peekit_save_plan`에만 요청을 채우는지 확인한다(spec FR-005). 주석의 초안 언급(`a draft's too`)을 정리한다.
- [X] T004 [P] [US1] `peekit_checkit/runtime/workspace.py`: `settled`, `tick`, `settle` 주석의 초안 언급을 정리한다. `resume(adapters=)`를 쓰는 곳이 없어지면 인자를 지울지 판단한다(research R3, 동작 불변).
- [X] T005 [US1] `peekit_checkit/runtime/drafts.py`를 지운다.
- [X] T006 [US1] `tests/test_drafts.py`를 지운다.
- [X] T007 [US1] `tests/test_channel.py`: `Drafts`/`Unsaved` 하위 클래스와 `peekit_check` 호출로 초안 판정을 만드는 시험을, 같은 의도(대화가 바뀌면 보인 판정이 사라짐, 수정 성공이 판정을 지움, 대기 없는 확인이 이전 판정을 지움)를 파일 계획 판정으로 확인하도록 고치거나, 초안에만 해당하는 단언은 지운다. `create_server(root, channel, llm=..., ...)`로 부른다.
- [X] T008 [P] [US1] `tests/test_workspace.py`: `DraftWorkspace` import와 `create_server(DraftWorkspace(...))` 호출을 `create_server(self.root, ...)`로 바꾸고, `peekit_save_draft` 요청 주입 단언(446~447행 근처)을 지운다. 도구 목록 시험이 있으면 기대 목록에서 초안 도구를 뺀다. 216행, 728행 근처 주석의 초안 언급을 정리한다.
- [X] T009 [P] [US1] `tests/test_external_runtime.py`: `create_server(DraftWorkspace(self.root, llm=...))`를 `create_server(self.root, llm=...)`로 바꾼다.
- [X] T010 [P] [US1] `hooks/link.ts`의 연습 거절 문구를 `'실제 검증 서버에 연결되어 있어 연습을 열 수 없어요'`로 바꾼다(research R8, spec FR-007).
- [X] T011 [US1] `uv run pytest tests/test_workspace.py tests/test_channel.py tests/test_external_runtime.py tests/test_contracts.py`로 확인한다.

**Checkpoint**: 서버와 훅에 초안 경로가 없다.

---

## Phase 4: User Story 2 - 판정 코어와 벤치가 외부 전용 검토 API 없이 돈다 (Priority: P2)

**Goal**: `review.py`와 엔진의 검토 경로, 벤치의 방법 6과 BAZE 제공자를 없앤다.

**Independent Test**: `uv run pytest tests/test_engine.py tests/test_bench.py` 통과, quickstart 4번의 거절 확인.

### Implementation for User Story 2

- [X] T012 [US2] `peekit_checkit/core/engine.py`: `from .review import diff_lines`, `Review` 형, `check()`의 `review` 인자와 `seen` Peek, 변경 diff 만들기, `out["review"]`를 지운다. `register()`에서 [data-model.md](data-model.md) `Registration.base.seen`과 `Registration.base.docs`를 만들지도 기준선에 넣지도 않는다(형식 번호 유지, research R4). 모듈과 `check()` docstring의 reviewer 언급을 지운다. `check()`의 반환은 `_check()` 결과를 그대로 쓴다(data-model `Check 결과`).
- [X] T013 [US2] `peekit_checkit/core/review.py`를 지운다(research R5). `peekit_checkit/core/__init__.py`에 남은 참조가 없는지 확인한다.
- [X] T014 [US2] `tests/test_review.py`를 지운다.
- [X] T015 [P] [US2] `bench/everyday/server.py`: `review` import, `self.decider`와 방법 6 재등록, `t_peekit_check`의 `rv`/`review=`/`rec`를 지우고, `method in (5, 6)`을 `method == 5`로 바꾼다.
- [X] T016 [P] [US2] `bench/everyday/agent.py`: `baze` 제공자, `ChatAgent`, `BAZE_URL`, docstring의 BAZE 설명과 `BAZE_API_KEY`, 단가표의 `qwen3.8-flash`, `glm-5.3-flash`, `gpt-6-luna-decisions`를 지운다(`gpt-6-luna`는 남김, research R6).
- [X] T017 [US2] `bench/everyday/run.py`: docstring의 방법 6, `baze`, `BAZE_API_KEY`, `review` import, 방법 이름표의 6, `method in (5, 6)`, `review_model` 기록, `--provider` 선택지의 `baze`를 지운다. `--methods`에 1~5 밖의 값이 오면 실행 전에 오류로 끝나게 한다(spec FR-010, data-model `벤치 실행 기록`).
- [X] T018 [P] [US2] `bench/everyday/summarize.py`: `METHOD_NAMES`에서 6을 빼고, 모르는 방법 번호는 번호 그대로 보이게 한다(spec FR-011).
- [X] T019 [US2] `uv run pytest tests/test_engine.py tests/test_bench.py tests/test_sources.py tests/test_http_source.py`로 확인하고, quickstart 4번의 두 명령이 실행 전에 오류로 끝나는지 본다.

**Checkpoint**: 코어와 벤치에 BAZE 참조가 없다.

---

## Phase 5: User Story 3 - 절약 화면에 가짜 수치가 없다 (Priority: P3)

**Goal**: 원격 화면과 바탕화면 피킷의 한도 게이지를 없앤다.

**Independent Test**: quickstart 5번 검색 결과 없음, `uv run pytest tests/test_desktop_pet.py` 통과.

### Implementation for User Story 3

- [ ] T020 [P] [US3] `hooks/remote.tsx`: `savingsRows()`에서 `{ k: 'limit', used: 40, saved: 22 }` 줄과 그 주석, 위쪽의 "한도 게이지" 주석을 지운다(research R7, [data-model.md](data-model.md) `CoreStatus.savings`).
- [ ] T021 [US3] `hooks/bubble-svg.ts`: `limit` 줄 종류, 그리기 분기, `pkgold` 패턴, 그것만 쓰는 `T2_*` import를 지운다.
- [ ] T022 [P] [US3] `hooks/copy.ts`의 `t2Title`, `t2Used`, `t2Saved`, `t2Left`와 `hooks/theme.ts`의 `T2_*` 색을 다른 곳에서 쓰지 않으면 지운다(T021 뒤).
- [ ] T023 [P] [US3] `desktop/peekit_pet.pyw`: `BAR_USED_PCT`, `BAR_SAVED_PCT`, `gauge_h`, `draw_gauge`, `draw_bubble`의 게이지 높이와 그리기, 게이지 전용 색(`BAR_USED`, `BAR_SAVED`, `BAR_SAVED_LIGHT`, `BAR_SAVED_TEXT`)을 지운다. 이름표가 쓰는 `BAR_INK`, `BAR_LEFT`는 남기고 주석을 이름표 기준으로 고친다.
- [ ] T024 [US3] `uv run pytest tests/test_desktop_pet.py`로 확인하고, 가능하면 `npx tsc --noEmit -p tsconfig.json`으로 플러그인 형식 검사를 한다(안 되면 검색으로 남은 참조를 확인).

**Checkpoint**: 한도 게이지가 어디에도 그려지지 않는다.

---

## Phase 6: Polish & Cross-Cutting Concerns

- [ ] T025 [P] `specs/001-judgment-engine/spec.md`: 알려진 불일치의 BAZE 항목을 지우고, FR-013의 "(#34)" 꼬리표를 정리한다. reviewer를 적은 곳이 있으면 정리한다.
- [ ] T026 [P] `specs/002-mcp-server/spec.md`: Input의 drafts 언급, US6(초안 도구), 엣지 케이스의 초안 재저장 문장, Key Entities의 `DraftWorkspace`, SC-004의 `tests/test_drafts.py`, Assumptions의 "초안 전처리", 알려진 불일치의 #34 항목을 정리한다. `history`가 늘 비어 있다는 사실은 알려진 불일치에 남긴다(spec Assumptions).
- [ ] T027 [P] `specs/004-claude-code-plugin/spec.md`: US2 Independent Test의 `tests/test_drafts.py` 참조, US의 `peekit_save_draft` 요청 채우기, 알려진 불일치의 #34 항목을 정리한다.
- [ ] T028 [P] `specs/005-desktop-pet/spec.md`: 알려진 불일치의 가짜 게이지 항목을 지우고, 게이지를 말하는 본문(이름표 색 설명 등)을 이름표 기준으로 고친다.
- [ ] T029 [P] `specs/006-bench/spec.md`: 개요의 "BAZE API 의존성(방법 6)은 벤치에서 제거한다(#34)"와 알려진 불일치의 BAZE 항목을 정리한다.
- [ ] T030 [P] `docs/architecture.md`(훅 표의 `peekit_save_draft`, 도구 표의 초안 도구, 초안 도구 설명 문단)와 `docs/development.md`(runtime 설명의 초안, `--provider`의 baze, 방법 6 설명, `BAZE_API_KEY`)를 고친다.
- [ ] T031 `pyproject.toml`과 `.claude-plugin/plugin.json`의 `version`을 0.7.0으로 올리고 `uv lock`으로 `uv.lock`을 맞춘다(research R9).
- [ ] T032 `CHANGELOG.md`에 `## 0.7.0 - 2026-12-09` 아래 세 가지 제거를 적는다.
- [ ] T033 quickstart의 3번, 5번 검색과 `uv run pytest` 전체를 돌려 SC-001~SC-005를 확인한다.

---

## Dependencies & Execution Order

- Setup(T001) → US1, US2, US3는 서로 독립. 우선순위 순서(US1 → US2 → US3)로 한다.
- US1 안: T002 → T003 → T005(drafts.py를 쓰는 곳이 모두 사라진 뒤) → T006~T009 → T011. T004, T010은 아무 때나.
- US2 안: T012 → T013 → T014 → T015~T018 → T019. T013은 bench가 `review`를 더 import하지 않아야 하므로 T015, T017과 같은 묶음으로 끝낸다.
- US3 안: T020 → T021 → T022. T023은 따로.
- Polish는 세 이야기가 끝난 뒤. T031 → T032 → T033.

## Parallel Example

```text
US1: T004(workspace.py), T008(test_workspace.py), T009(test_external_runtime.py), T010(link.ts)
US2: T015(bench server.py), T016(agent.py), T018(summarize.py)
US3: T020(remote.tsx), T023(peekit_pet.pyw)
Polish: T025~T030 (서로 다른 spec과 문서)
```

## Implementation Strategy

- **MVP**: US1. 모델이 보는 도구와 안내문이 가장 큰 사용자 영향이다.
- 이야기마다 커밋을 나누고, PR은 하나로 올린다(#34 하나).
- 각 Checkpoint에서 해당 시험을 돌린다.
