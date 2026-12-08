# Data Model: 플러그인 주변 구성 요소의 라이프사이클 정비

## 브리지 폴더 `%LOCALAPPDATA%\peekit\desktop`

| 파일 | 쓰는 쪽 | 바뀐 점 |
|---|---|---|
| `state.json` | 화면이 붙은 짝 세션의 플러그인 | `plugin: {version, script}` 추가. 짝을 내려놓을 때 `at: 0`, `active: 0`으로 다시 쓴다. 한 번에 바뀌도록 쓴다 |
| `sprites.json` | 짝 세션의 플러그인 | 한 번에 바뀌도록 쓴다 |
| `request.json` | 바탕화면 피킷 | 그대로. 화면이 붙은 짝 세션만 처리한다 |
| `pet.json` | 바탕화면 피킷 | `v`(피킷 버전) 추가. "이번만 닫기"는 `closed: true`를 붙여 쓴다 |
| `pet_off.json` | 둘 다 | 그대로. "이번만 닫기"는 쓰지 않는다 |
| `replacing.json` | 새 버전 바탕화면 피킷 | 새 파일. `{pid, for, at}`. 옛 피킷은 `for`가 자기 pid인 10초 안의 답을 보고 끝난다 |
| `pet_pos.json` | 바탕화면 피킷 | 그대로 |
| `migrated.json` | 바탕화면 피킷 | 새 파일. 옛 폴더에서 옮겨 온 시각. 있으면 다시 옮기지 않는다 |
| `pet.log` | 바탕화면 피킷 | 그대로 |

`state.json`의 `plugin.script`는 바탕화면 피킷이 실행할 수 있는 Windows 경로다.

상태와 전이는 [state-machine.md](state-machine.md)가 정한다.

## 세션 상태 (MCP 서버 프로세스마다)

- `Workspace.on: bool`: 사용하기. 처음 `False`. 받은 세션 ID의 표시가 살아 있으면 `True`가 된다.
- `Workspace.sessions: {세션 ID: 표시를 쓴 시각}`: 이 프로세스가 받은 세션 ID(state-machine.md 2의 `K`).
- `SessionMarks`: `<사용자 상태 폴더>/sessions/<세션 ID>` 빈 파일. 마지막으로 쓴 지 하루(`MARK_TTL`) 안이면 켜짐. 켜진 동안 1시간(`MARK_REFRESH`)마다 다시 쓴다. 세션 ID는 `[A-Za-z0-9_-]{1,128}`.
- `Workspace.shown: {time, result} | None`: 화면에 보일 판정.
  - 훅의 거부, 메시지 때의 재판정, `peekit_action("check")`가 바꾼다.
  - 그 대상의 수정이 성공하거나, 메시지 때 대기 항목이 없으면 `None`.

## 통로 (`channels/<세션 ID>.json`)

- 내용은 그대로 `{port, token}`.
- 지우기: 쓴 프로세스가 끝날 때, 파일의 토큰이 자기 것이면.
- 정리: 서버가 시작할 때, 하루보다 오래되었고 포트가 연결을 거절하면.
- `LocalChannel.taken: {job id: 내준 시각}`. 답을 받거나 요청이 포기하면 지운다.

## 플러그인 세션 상태 (`$.state`, 세션에 묶임)

- `cards`: 도구 줄 판정 카드. 최근 100개.
- `live: {desk, load, since}`: 짝 ID, 지금 모듈의 적재 ID, 세션 시작 시각. `desk`와 `since`는 비어 있을 때만 정하고 `load`는 `session.start`마다 바꾼다(state-machine.md 1.1).
- 실행 중 값(`rt`): `retry` 타이머와 시작 시각, `stopped`(세션이 끝났는지). 화면 판단은 틱마다 읽는다.
- 바탕화면 모듈 값: 띄운 횟수와 마지막 시각(세 번, 60초), 띄우기 막힘(uv 없음, 지원하지 않는 OS), 도는 틱.

## CLI 자식 프로세스 (`providers/cli.py`)

- 실행 중 목록: `run_tree`가 띄워 아직 끝나지 않은 프로세스. `kill_all()`이 모두 끝낸다. 서버의 `main()`이 끝날 때, 종료 신호(SIGTERM, SIGHUP), 인터프리터 종료 때 부른다.
- Windows 작업 개체: 처음 CLI를 띄울 때 하나 만들고 "닫히면 끝내기"를 건다. 모든 CLI 프로세스를 넣는다.
