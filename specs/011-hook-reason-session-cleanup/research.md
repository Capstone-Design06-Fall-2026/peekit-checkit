# Research: 훅 거부 이유 전달과 세션 기록 정리

**Date**: 2026-12-08

## 지시 경계를 유지하면서 엔진 거부 이유 전달 (#23)

- **현황**: `Workspace.begin_write()`는 계획 없는 수정 대상이 읽은 뒤 변경된 경우(`수정하기 전에 현재 파일을 다시 읽어 주세요: {name}`), 다른 세션이 같은 파일을 예약 중인 경우(`다른 세션이 이 파일을 수정 중입니다.`), 수정 요청 ID가 비어 있는 경우(`수정 요청 ID가 없습니다.`)에 모두 일반 `ValueError`를 발생시킨다. 그러나 `host.answer()`는 `JSONDecodeError`나 `UnicodeDecodeError`처럼 파일 내용이나 외부 응답 원문이 섞일 수 있는 `ValueError` 하위 예외가 지시 경계(instruction boundary)를 통과하지 못하도록 모든 일반 `Exception`을 `"PeekIt 확인 필요. " + LOOKUP`으로 대체한다.
- **결정**: `SchemaVersionError(ValueError)`와 같은 패턴으로 전용 예외 `WriteDeniedError(ValueError)`를 `peekit_checkit/runtime/workspace.py`에 도입한다.
  - `begin_write()`의 엔진 고정 거부 사유 3종만 `WriteDeniedError`로 발생시키고, 대상 파일 이름에 제어 문자(`\r`, `\n` 등)가 포함된 경우 공백으로 치환한 한 줄 문자열로 정규화한다.
  - `host.answer()`는 `(SchemaVersionError, WriteDeniedError)`만 `f"PeekIt BLOCK. {err}"`로 전달하고, 그 외 모든 `ValueError`와 `Exception`은 기존처럼 `"PeekIt 확인 필요. " + LOOKUP`으로 차단한다.
  - `WriteDeniedError`는 `ValueError`의 하위 클래스이므로 기존 호출자(`server.py`의 `@tool`, 기존 테스트의 `assertRaises(ValueError)`)와 호환된다.
- **검토한 대안**:
  - 모든 `ValueError` 메시지를 통과시키는 방안: `json.JSONDecodeError`, `UnicodeDecodeError`, 내부 검증 메시지에 파일 내용이나 외부 응답이 포함될 수 있어 지시 경계(spec 004 FR-005)를 위반하므로 기각.

## 하위 호환을 지키는 세션 단위 기록 보관 기한과 정리 (#24)

- **현황**: `workspace.sqlite3`의 `reads(session, path, version)`와 `settings(key, value)`의 `request:<session>` 항목에는 삭제나 만료 경로가 없다. 0.5.1 이전 버전의 SQL은 `INSERT OR REPLACE INTO reads VALUES (?,?,?)`와 `INSERT OR REPLACE INTO settings VALUES (?,?)`처럼 열 목록 없이 위치 기반으로 값을 넣는다.
- **결정**:
  - `SCHEMA = 6`을 상향하지 않고(010 스키마 호환 규칙 준수), 별도 추가 테이블 `session_activity(session TEXT PRIMARY KEY, updated_at REAL NOT NULL)`를 도입한다.
  - 기존 `reads` 테이블(3열)과 `settings` 테이블(2열, `request:<session>`은 JSON 문자열 리스트)의 구조와 값 형식을 그대로 유지하므로, 동시에 실행 중인 0.5.1 세션이 오류 없이 공존한다.
  - 기존 `user_version = 6` DB에서는 `_upgrade()`가 실행되지 않으므로, 쓰기와 정리 시 `sqlite_master`를 확인해 `session_activity` 테이블이 없으면 `CREATE TABLE IF NOT EXISTS`로 생성한다.
  - 보관 기한은 기존 세션 표시(`MARK_TTL`)와 로컬 채널(`STALE`)에 맞춘 `SESSION_TTL = 24 * 60 * 60`(24시간)으로 두고, `add_request`, `observe`, `observe_source`, `record_read` 호출 시 활동 시각을 갱신한다.
  - 정리(`sweep_sessions(now=None, ttl=SESSION_TTL)`)는 아래 순서로 동작한다.
    1. 상태 DB 파일이 아직 없으면 새 DB를 생성하지 않고 즉시 반환한다.
    2. pre-0.5.0 잔재인 `settings`의 `prompt:%` 키를 삭제한다.
    3. `session_activity`에 아직 없는 기존 세션이나 구버전 세션(`reads`, `settings`의 `request:%`)은 `INSERT OR IGNORE`로 `now` 기준 시각을 기록해, 동시 실행 중인 0.5.1 세션의 활성 기록을 즉시 삭제하지 않으면서 24시간 뒤 정리되게 한다.
    4. `updated_at <= now - ttl`인 세션의 `reads`, `settings` (`request:<session>`), `session_activity` 행을 단일 트랜잭션의 순수 SQL로 삭제한다(매개변수 개수 한도 문제 없음).
    5. `plans`, `contracts`, `tasks`, `gaps`, `writes`, `drafts.sqlite3`는 삭제하지 않는다.
  - 실행 시점은 서버 기동 시(`create_server` 초기화, DB 예외 무시)와 장시간 실행 중 세션 쓰기 시 1시간 간격(`SWEEP_INTERVAL = 60 * 60`) 지연 정리 두 경로로 둔다.
- **검토한 대안**:
  - `reads`와 `settings`에 `updated_at` 열을 추가하는 방안: 0.5.1의 `INSERT OR REPLACE INTO reads VALUES (?,?,?)`가 `table reads has 4 columns but 3 values were supplied`로 즉시 실패하므로 기각.
  - `request:<session>`을 메모리로만 이전하는 방안: 같은 세션 도중 MCP 서버 재시작이나 재연결, 하루 안의 `/resume` 시 사용자 요청이 사라지므로 기각.

## 이전 읽기 안내 조건 정비 (#24)

- **현황**: `host.prompt()`는 `work.resume(adapters=(DraftWorkspace(work.root),))`가 비어 있을 때(대기 계획, `gaps`, 근거 미연결 `tasks`, 대기 `contracts`, 지원서 초안 모두 없음) 다른 세션의 읽기 기록(`work.previous_reads(session)`)이 있으면 `"There are prior reads with no registered action. " + LOOKUP`을 추가한다.
- **결정**:
  - `resume()` 결과가 비어 있으면 이어서 할 일이 없는 것이므로, `host.prompt()`의 `else` 분기에서 `previous_reads` 조회와 `"There are prior reads with no registered action."` 문구를 제거한다.
  - 대기 작업이 있으면 기존 `if plans:` 분기가 판정별 개수와 `LOOKUP`을 이미 안내한다.
  - `Workspace.previous_reads(session, now=None, ttl=SESSION_TTL)` 메서드는 만료된 세션(`session_activity.updated_at <= now - ttl`)의 읽기를 제외하도록 보강하고, `peekit_status(include_pending=true)`는 `work.previous_reads(work.current_session)`을 호출해 현재 세션 자신의 읽기와 만료된 세션의 읽기를 모두 제외한다.
