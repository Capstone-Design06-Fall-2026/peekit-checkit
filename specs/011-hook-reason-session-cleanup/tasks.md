---

description: "훅 거부 이유 전달과 세션 기록 정리 구현 작업 목록"
---

# Tasks: 훅 거부 이유 전달과 세션 기록 정리

**Input**: Design documents from `/specs/011-hook-reason-session-cleanup/`

**Prerequisites**: `plan.md`, `spec.md`, `research.md`

## Phase 1: User Story 1 - 엔진 거부 이유 전달과 지시 경계 유지 (Priority: P1)

**Goal**: 계획 없는 수정의 대상 변경, 동시 수정 예약 충돌, 수정 요청 ID 누락 거부의 구체적인 엔진 사유를 에이전트에 전달하되, 파일 내용이나 일반 예외 원문은 지시 경계 밖으로 노출되지 않게 한다.

**Independent Test**: `tests/test_workspace.py`에서 `WriteDeniedError` 발생과 하위 호환, `host.answer()`의 구체적 거부 사유 전달, 제어 문자 파일명 정규화, 일반 `ValueError` 원문 차단, 대기 계획 거부 문구 경계 유지를 독립 검증한다.

- [x] T001 [US1] `peekit_checkit/runtime/workspace.py`에 `WriteDeniedError(ValueError)`와 제어 문자 치환 한 줄 파일명 헬퍼를 추가하고 `begin_write()`의 대상 변경 거부, 동시 수정 예약 충돌 거부, `call_id` 누락 거부에서 `WriteDeniedError`를 발생시키도록 수정 (FR-001)
- [x] T002 [US1] `peekit_checkit/runtime/host.py`의 `answer()`에서 `WriteDeniedError`를 `SchemaVersionError`와 함께 포착해 `PeekIt BLOCK. {err}`로 전달하고 그 외 일반 `ValueError`와 `Exception`은 기존 `"PeekIt 확인 필요. " + LOOKUP`으로 유지 (FR-002, FR-003, FR-004)
- [x] T003 [US1] `tests/test_workspace.py`에 US1 단위 테스트 추가: 계획 없는 수정 파일 변경 거부 사유, 동시 수정 충돌 거부 사유(계획 유무 모두), `call_id` 누락 거부 사유, 제어 문자 포함 파일명 정규화, 일반 `ValueError`(민감 원문 포함) 차단 확인 (SC-001)

---

## Phase 2: User Story 2 - 세션 기록 보관 기한, 자동 정리, 이전 읽기 안내 정비 (Priority: P1)

**Goal**: `SCHEMA = 6` 하위 호환을 유지하면서 세션과 서브에이전트의 `reads`와 `request:<session>` 기록을 24시간 보관 기한 뒤 자동 정리하고, 대기 작업이 없을 때 불필요한 이전 읽기 안내가 포함되지 않게 한다.

**Independent Test**: `tests/test_workspace.py`에서 24시간 만료 전후 정리, 활동 시각 갱신, 대기 작업(계획, 계약, 작업, 재등록 대상, 초안) 보존, 0.5.1 스키마 호환과 `prompt:*` 삭제, 대기 작업 없을 때 프롬프트 안내 미출력을 독립 검증한다.

- [x] T004 [US2] `peekit_checkit/runtime/workspace.py`에 `SESSION_TTL`(24시간), `SWEEP_INTERVAL`(1시간), `session_activity` 테이블 생성 및 확인 헬퍼, 세션 활동 시각 갱신(`add_request`, `observe`, `observe_source`, `record_read`), `sweep_sessions()`(주기적 자동 정리 포함), `previous_reads()` 만료 필터 구현 (`SCHEMA = 6` 유지) (FR-005, FR-006, FR-007, FR-009)
- [x] T005 [P] [US2] `peekit_checkit/runtime/host.py`의 `prompt()`에서 대기 작업(`plans`)이 없을 때 `previous_reads` 조회 및 `"There are prior reads with no registered action."` 안내 제거 (FR-008)
- [x] T006 [P] [US2] `peekit_checkit/runtime/server.py`의 `create_server()` 시작 시 DB 예외를 무시한 채 `work.sweep_sessions()`를 호출하고 `peekit_status(include_pending=true)`의 `previous_reads`에 `work.current_session`을 전달하도록 수정 (FR-006, FR-009)
- [x] T007 [US2] `tests/test_workspace.py`에 US2 단위 테스트 추가: 만료된 세션과 서브에이전트의 `reads` 및 `request:*` 삭제, 활성 세션 갱신 유지, 대기 계획, 계약, 작업, gap 보존, 빈 작업 폴더 DB 미생성, 기존 0.5.1 DB(미추적 행과 `prompt:*`) 호환 정리, 대기 작업 없을 때 새 세션 프롬프트에 이전 읽기 안내 미출력 및 `peekit_status(include_pending=true)` 이전 읽기 필터 확인 (SC-002, SC-003, SC-004)

---

## Phase 3: 기준 스펙, 릴리스 버전, 최종 검증

**Purpose**: 기준 spec 동기화, 롤링 릴리스 PATCH 버전 갱신, 전체 테스트 및 플러그인 검증.

- [x] T008 [P] 기준 spec 갱신: `specs/002-mcp-server/spec.md`(US2 거부 오류, 세션 기록 보관 기한과 정리, `session_activity`, `previous_reads`), `specs/004-claude-code-plugin/spec.md`(US1 엔진 거부 사유 전달, US2 프롬프트 안내 조건) (FR-010)
- [x] T009 [P] 버전 `0.5.2`로 갱신(`pyproject.toml`, `.claude-plugin/plugin.json`, `uv lock`) 및 `CHANGELOG.md`의 `## 0.5.2 - 2026-12-08` 항목 작성
- [x] T010 `uv run pytest` 전체 실행 및 `claude plugin validate .` 실행으로 모든 검증 통과 확인 (SC-004)
