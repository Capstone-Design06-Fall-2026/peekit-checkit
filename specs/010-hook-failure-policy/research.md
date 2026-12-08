# Research: 훅 처리 실패 동작과 상태 DB 스키마 충돌

## R1. Claude Code `mcp_tool` 훅 실패 시 실제 동작 검증

- **환경**: 로컬 Claude Code `2.1.339` (Windows), 격리된 임시 플러그인 + `MCPServer` 기반 테스트 훅(`PreToolUse`, matcher `Write`, `timeout: 2`).
- **기본 설정 (`onFailure` 미지정)**:
  - 정상 `deny` 응답: `Write` 차단됨.
  - 훅 도구 내부 미포착 예외(`RuntimeError`): `Hook PreToolUse:Write error: status code 1` 로그 후 `Write` **통과(fail-open)**.
  - 훅 시간 초과(`time.sleep(10)`): `Hook cancelled` 로그 후 `Write` **통과(fail-open)**.
  - MCP 서버 미연결/즉시 종료(`sys.exit(1)`): `MCP server not connected` 경고 후 `Write` **통과(fail-open)**.
- **`"onFailure": "block"` 지정 시**:
  - 위 세 가지 실패 사례 모두 `Hooks: PreToolUse mcp_tool hook failed/timed out; blocking (onFailure: "block")` -> `Hook denied tool use for Write`로 **차단(fail-closed)**.
  - `claude plugin validate` 검증 통과.
- **결정(1A)**: `hooks/hooks.json`의 `PreToolUse`에만 `"onFailure": "block"`을 적용하고, `host.answer()`에서 `OutsideWorkspace` 외 모든 `Exception`을 포착해 `deny`로 변환한다. 서버가 죽어 있을 때 꺼진 세션도 차단되지만, Claude Code의 훅 오류로 서버 장애가 사용자에게 즉시 드러나는 편이 fail-safe 원칙에 부합한다.

## R2. 상태 DB 스키마 버전 충돌 규칙

- **현황**: `peekit_checkit/runtime/workspace.py`는 `SCHEMA = 6`과 `PRAGMA user_version`을 비교해 `schema > SCHEMA`이면 `ValueError("작업 기록이 더 새 버전의 피킷에서 저장됐습니다.")`를 발생시킨다. `host.answer()`가 이를 일반 `ValueError`로 잡아 `"PeekIt 확인 필요. ..."`만 반환해 사용자가 원인과 복구 방법(세션 재시작)을 알기 어렵다.
- **결정(2A)**:
  - 추가형 변경(`CREATE TABLE IF NOT EXISTS`, 기본값이 있는 `ALTER TABLE ... ADD COLUMN` 등 이전 버전 쿼리가 호환되는 변경)은 `SCHEMA`를 올리지 않는다.
  - 비호환 변경에서만 `SCHEMA`를 올린다.
  - `SchemaVersionError(ValueError)`를 도입해 기존 `ValueError` 호환성(`server.py`의 `@tool` 변환 포함)을 유지하면서 `host.answer()`가 세션 재시작 안내를 분명히 반환하도록 한다.
