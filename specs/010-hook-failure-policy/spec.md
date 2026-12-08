# Feature Specification: 훅 처리 실패 시 fail-safe 차단과 상태 DB 스키마 충돌 규칙

**Feature Branch**: `010-hook-failure-policy`

**Created**: 2026-12-08

**Status**: Draft

**Input**: User description: "이슈 #27(#22, #25 통합): 훅 처리가 실패할 때의 동작을 fail-safe로 확정하고(1A: 훅 내부 미포착 예외 전부 차단 + PreToolUse에 onFailure: 'block' 적용), 여러 버전의 세션이 같은 workspace.sqlite3를 공유할 때의 스키마 변경 규칙과 버전 충돌 시 재시작 안내를 정의한다(2A). 기준 spec 002, 004를 함께 고친다."

## 개요

Claude Code의 피킷 훅은 모두 MCP 서버의 `peekit_hook` 도구를 호출하는 `mcp_tool` 훅이다. 기존에는 두 가지 경계 조건이 정해져 있지 않았다.

1. **훅 처리 실패 시 통과 가능성(#22)**: MCP 서버가 아직 시작되지 않았거나 종료되었을 때, 훅이 시간 제한을 넘겼을 때, 또는 훅 처리 함수가 잡지 않는 예외(`subprocess.TimeoutExpired`, `LLMError` 등)가 발생했을 때 Claude Code 기본 설정(fail-open)에 따라 `Edit`, `Write`, `Bash`, 외부 MCP 도구 호출이 검증 없이 통과되었다.
2. **버전 혼재 시 DB 스키마 충돌(#25)**: 플러그인은 PR마다 버전이 올라가고 이미 열린 세션은 재시작 전까지 이전 버전으로 실행되지만, 모든 버전이 사용자 상태 폴더의 같은 `workspace.sqlite3`를 공유한다. 새 버전이 스키마 버전(`SCHEMA`)을 올리면 이전 버전 세션은 일반 오류 문구("PeekIt 확인 필요")만 남긴 채 모든 파일 수정을 거부하게 된다.

이 기능은 실행 직전(`PreToolUse`) 훅의 실패를 빠짐없이 차단하도록 확정하고, 상태 DB의 하위 호환 스키마 변경 원칙과 비호환 스키마 충돌 시의 사용자 안내를 정한다.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - 훅 처리가 어떤 방식으로 실패해도 실행 직전 검사가 통과되지 않는다 (Priority: P1)

피킷이 켜진 세션에서 파일 수정(`Edit`, `Write`)이나 외부 실행(`Bash`, 외부 MCP 도구) 직전 훅이 처리 도중 어떤 예외를 만나더라도 실행은 거부된다. 또한 MCP 서버가 아직 기동되지 않았거나 종료되었거나 응답이 시간 제한을 넘긴 경우에도 Claude Code가 도구 실행을 차단하여, 검증 없이 실행이 통과되는 일을 막고 사용자가 서버 장애를 즉시 인지할 수 있다.

**Why this priority**: constitution III("확신할 수 없으면 멈춘다")과 spec 004 FR-004의 핵심 요구사항을 지키기 위한 최우선 과제다.

**Independent Test**: `host.answer()`에 `subprocess.TimeoutExpired`, `LLMError`, 일반 `RuntimeError` 등 임의의 예외를 주입하는 단위 테스트와, `hooks/hooks.json` 매니페스트 검증(`onFailure: "block"` 포함 및 `claude plugin validate`)으로 독립 검증할 수 있다.

**Acceptance Scenarios**:

1. **Given** 사용하기가 켜진 세션, **When** `PreToolUse` 처리 중 `subprocess.TimeoutExpired`, `LLMError`, `RuntimeError` 등 `OutsideWorkspace`가 아닌 어떤 예외든 발생하면, **Then** 훅은 도구 오류로 빠져나가지 않고 `permissionDecision: "deny"`와 안내 사유를 돌려준다.
2. **Given** 사용하기가 켜진 세션, **When** `UserPromptSubmit`, `PostToolUse`, `PostToolUseFailure` 처리 중 `OutsideWorkspace`가 아닌 예외가 발생하면, **Then** 훅은 도구 오류로 빠져나가지 않고 해당 이벤트의 맥락(`additionalContext`)으로 안내 사유를 돌려준다.
3. **Given** 작업 폴더 밖의 일반 파일, **When** `PreToolUse`에서 `OutsideWorkspace`가 발생하면, **Then** 기존과 같이 빈 출력(`{}`)을 돌려주어 Claude Code의 원래 권한을 따른다.
4. **Given** `hooks/hooks.json`의 `PreToolUse` 훅 설정, **When** MCP 서버가 미연결·종료 상태이거나 훅 실행이 시간 제한을 넘기면, **Then** `onFailure: "block"` 설정에 따라 Claude Code가 도구 실행을 차단한다.
5. **Given** 사용하기가 꺼진 세션이고 MCP 서버가 정상 실행 중, **When** 어떤 `PreToolUse` 이벤트가 발생하면, **Then** 훅은 빈 출력(`{}`)을 돌려주어 실행을 통과시킨다.

---

### User Story 2 - 상태 DB 스키마 변경 시 하위 호환을 유지하고, 비호환 충돌 시 세션 재시작을 안내한다 (Priority: P1)

새 버전 플러그인이 상태 DB(`workspace.sqlite3`)에 테이블이나 기본값이 있는 열을 추가하더라도 이미 열려 있는 이전 버전 세션이 멈추지 않고 계속 동작한다. 불가피하게 이전 버전과 호환되지 않는 구조 변경으로 스키마 버전(`SCHEMA`)이 올라갔을 때만 이전 버전 세션이 fail-safe로 수정을 거부하되, 사용자가 원인을 바로 알고 세션을 재시작할 수 있도록 명확한 안내 문구를 보여 준다.

**Why this priority**: 롤링 릴리스 환경에서 업데이트할 때마다 열려 있던 세션의 모든 파일 수정이 영문 모를 거부로 막히는 문제를 예방하고, 불가피한 충돌 시 복구 경로를 명확히 해야 한다.

**Independent Test**: DB의 `PRAGMA user_version`을 현재 `SCHEMA`보다 높게 설정한 상태에서 `Workspace` 메서드와 `host.answer()`를 호출해 거부 사유와 비차단 이벤트 맥락에 세션 재시작 안내가 포함되는지 단위 테스트로 검증할 수 있다.

**Acceptance Scenarios**:

1. **Given** `workspace.sqlite3`의 `PRAGMA user_version`이 현재 서버의 `SCHEMA`보다 높음, **When** `PreToolUse` 훅이 DB에 접근하면, **Then** 수정을 거부(`permissionDecision: "deny"`)하되 일반 오류 문구 대신 새 버전 피킷으로 인해 작업 기록 형식이 바뀌었으므로 Claude Code 세션을 재시작하라는 안내를 돌려준다.
2. **Given** `workspace.sqlite3`의 `PRAGMA user_version`이 현재 서버의 `SCHEMA`보다 높음, **When** `UserPromptSubmit` 등 비차단 훅 이벤트가 DB에 접근하면, **Then** 같은 세션 재시작 안내를 맥락(`additionalContext`)으로 돌려준다.
3. **Given** `workspace.sqlite3`의 `PRAGMA user_version`이 현재 서버의 `SCHEMA`보다 높음, **When** MCP 도구(`peekit_save_plan`, `peekit_status(include_pending=true)` 등)가 DB에 접근하면, **Then** 세션 재시작 안내가 포함된 오류를 돌려준다.
4. **Given** `workspace.sqlite3`의 `PRAGMA user_version`이 현재 서버의 `SCHEMA`보다 높음, **When** 사용자가 `peekit_set_mode(false)`로 사용하기를 끄면, **Then** DB를 열지 않고 정상적으로 꺼진다(002 US5 AS3 유지).

---

### Edge Cases

- **사용하기가 꺼진 세션에서 MCP 서버가 미기동·장애 상태인 경우**: `PreToolUse`의 `onFailure: "block"`은 Claude Code가 세션의 사용하기 여부를 확인하기 전에 적용되므로, 서버가 연결되지 않은 동안에는 꺼진 세션의 `Edit`, `Write`, `Bash`, 외부 MCP 호출도 차단된다. 사용자는 Claude Code의 훅 오류 메시지를 통해 서버 장애를 인지하고 서버를 복구하거나 플러그인을 비활성화할 수 있다.
- **비차단 훅(`UserPromptSubmit`, `PostToolUse`, `PostToolUseFailure`)의 실패**: 실행 전 차단이 목적이 아니므로 `onFailure: "block"`은 `PreToolUse`에만 적용하고 나머지 이벤트에는 적용하지 않는다.
- **`peekit_hook` 진입 단계 예외**: `host.answer()` 호출 전의 세션 합류(`work.join`)나 통로 알림(`announce`)에서 예기치 않은 예외가 나더라도 `PreToolUse`는 실패 시 거부로 수렴해야 한다.
- **심각한 프로세스 종료 신호**: `KeyboardInterrupt`, `SystemExit` 같은 `BaseException`은 잡지 않고 일반 `Exception`만 잡아 거부로 변환한다.
- **하위 호환 추가형 스키마 변경의 기준**: 새 테이블 추가(`CREATE TABLE IF NOT EXISTS`)나 기본값이 있는 열 추가(`ALTER TABLE ... ADD COLUMN`)처럼 기존 버전의 SELECT/INSERT/UPDATE 쿼리가 깨지지 않는 변경은 `SCHEMA`를 올리지 않는다. 기존 열을 쓰거나 읽는 방식이 바뀌어 이전 버전이 잘못된 판정을 내릴 수 있는 경우에만 `SCHEMA`를 올린다.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: `host.answer()`는 `OutsideWorkspace`를 제외한 모든 `Exception`을 포착해야 하며, `PreToolUse` 이벤트에서는 `permissionDecision: "deny"`로 거부하고 그 외 이벤트에서는 `additionalContext`로 안내를 돌려주어야 한다.
- **FR-002**: `hooks/hooks.json`의 `PreToolUse` `mcp_tool` 훅에는 `"onFailure": "block"`을 설정하여, MCP 서버 미기동·종료·무응답·시간 초과 및 도구 오류 시 Claude Code가 도구 실행을 차단하도록 해야 한다.
- **FR-003**: `UserPromptSubmit`, `PostToolUse`, `PostToolUseFailure` 훅에는 `"onFailure": "block"`을 설정하지 않아야 한다.
- **FR-004**: `peekit_hook` 도구 진입부에서 `host.answer()` 호출 전후의 예기치 않은 오류가 실행을 통과시키지 않도록 보호해야 한다(서버가 `PreToolUse` 거부 응답을 돌려주거나, 오류 시 `onFailure: "block"`으로 차단).
- **FR-005**: 작업 상태 DB(`workspace.sqlite3`)는 스키마 버전(`PRAGMA user_version`)과 호환성 규칙을 구분해 관리해야 한다.
  - 하위 호환(추가형) 변경(새 테이블 추가, 기본값이 있는 새 열 추가 등 이전 버전의 조회·갱신과 충돌하지 않는 변경)은 `SCHEMA` 번호를 올리지 않는다.
  - 비호환(파괴적) 변경(열/테이블 삭제, 의미 변경, 이전 버전이 잘못된 판정을 내릴 수 있는 변경)일 때만 `SCHEMA` 번호를 올린다.
- **FR-006**: `workspace.sqlite3`의 `PRAGMA user_version`이 현재 서버의 `SCHEMA`보다 높으면, 서버는 전용 예외(`SchemaVersionError`, `ValueError` 하위 클래스)를 발생시켜 기존 `ValueError` 호환성을 유지하면서 훅 어댑터가 일반 오류와 구분할 수 있게 해야 한다.
- **FR-007**: `host.answer()`가 스키마 버전 불일치(`SchemaVersionError`)를 포착하면, `PreToolUse` 거부 사유와 비차단 이벤트 맥락에 "더 새 버전의 피킷이 작업 기록을 갱신했습니다. 이 Claude Code 세션을 재시작해 주세요."에 준하는 명확한 재시작 안내를 포함해야 한다.
- **FR-008**: 기준 스펙(`specs/002-mcp-server/spec.md`, `specs/004-claude-code-plugin/spec.md`)을 새 동작과 규칙에 맞게 갱신하고, `specs/004-claude-code-plugin/spec.md`의 "알려진 불일치 — 훅 처리가 잡지 않는 예외" 항목을 해소해야 한다.

### Key Entities

- **SchemaVersionError**: `workspace.sqlite3`의 `PRAGMA user_version`이 현재 서버의 `SCHEMA`보다 높을 때 발생하는 전용 예외(`ValueError` 하위 클래스). 저장된 스키마 버전(`found`)과 현재 서버가 지원하는 스키마 버전(`supported`)을 담는다.
- **PreToolUse 훅 실패 정책**: `hooks/hooks.json`의 `PreToolUse` 항목에 선언되는 `"onFailure": "block"` 설정과, `host.answer()`의 전체 `Exception` 포착 규칙의 조합.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: `PreToolUse` 훅 처리 중 `OutsideWorkspace`가 아닌 어떤 `Exception`이 발생해도 도구 실행이 한 번도 통과하지 않고 `deny` 응답을 반환한다.
- **SC-002**: `hooks/hooks.json`의 `PreToolUse` 훅에 `"onFailure": "block"`이 포함되며, `claude plugin validate` 검증을 오류 없이 통과한다.
- **SC-003**: 상태 DB의 `PRAGMA user_version`이 현재 `SCHEMA`보다 높을 때, `PreToolUse` 거부 사유, 비차단 이벤트 맥락, MCP 도구 오류 모두에 세션 재시작 안내가 포함된다.
- **SC-004**: 기존 및 신규 테스트 스위트(`uv run pytest`)가 외부 API 호출 없이 100% 통과한다.

## Assumptions

- 사용자는 `mcp_tool` 훅의 `"onFailure": "block"`을 지원하는 Claude Code 버전(로컬 `2.1.339`에서 검증 완료)을 사용한다.
- `drafts.sqlite3`는 이미 `CREATE TABLE IF NOT EXISTS`와 `ALTER TABLE ... ADD COLUMN`의 추가형 패턴을 쓰고 `PRAGMA user_version`을 사용하지 않으므로 이번 스키마 충돌 대상에 포함되지 않는다.
- 훅 타임아웃 값 자체의 튜닝이나 거부 이유 세부 문구 개선(이슈 `#28`)은 이번 작업 범위에 포함하지 않는다.
