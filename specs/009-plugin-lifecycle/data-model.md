# Data Model: 플러그인 주변 구성 요소의 라이프사이클 정비

## 브리지 폴더 `%LOCALAPPDATA%\peekit\desktop`

| 파일 | 쓰는 쪽 | 바뀐 점 |
|---|---|---|
| `win.<창 ID>.json` | 화면이 붙은 플러그인 모듈마다 하나 | 새 파일. 예전 `state.json`(짝 하나가 쓰던 파일)을 대신한다. `{desk, at, active, link, mode, mood, verdict, line, savings, handled, plugin: {version, script}}`. 끝날 때 지운다 |
| `sprites.json` | 피킷이 고른 짝(`pet.json`의 `owner`) | 한 번에 바뀌도록 쓴다 |
| `request.json` | 바탕화면 피킷 | `owner`(처리할 창 ID, 짝이 없으면 `null`) 추가. 처리되거나 2분이 지나면 피킷이 지운다 |
| `pet.json` | 바탕화면 피킷 | `v`(피킷 버전), `owner`(고른 짝 창 ID) 추가. "이번만 닫기"는 `closed: true`를 붙여 쓴다 |
| `pet_off.json` | 둘 다 | 그대로. "이번만 닫기"는 쓰지 않는다 |
| `replacing.json` | 새 버전 바탕화면 피킷 | 새 파일. `{pid, for, at}`. 옛 피킷은 `for`가 자기 pid인 10초 안의 답을 보고 끝난다 |
| `pet_pos.json` | 바탕화면 피킷 | 그대로 |
| `migrated.json` | 바탕화면 피킷 | 새 파일. 옛 폴더에서 옮겨 온 시각. 있으면 다시 옮기지 않는다 |
| `pet.log` | 바탕화면 피킷 | 그대로 |

`win.*.json`의 `plugin.script`는 바탕화면 피킷이 실행할 수 있는 Windows 경로다. 모양은 [contracts/bridge.md](contracts/bridge.md)가 정한다.

상태와 전이는 [state-machine.md](state-machine.md)가 정한다.

## 세션 상태 (MCP 서버 프로세스마다)

- `Workspace.on: bool`: 사용하기. 처음 `False`. 처음 받은 세션 ID의 표시가 살아 있으면 `True`가 된다.
- `Workspace.current_session: str`: 마지막으로 받은 세션 ID(state-machine.md 2의 `cur`). 바뀌면 판정 표시를 지운다.
- `Workspace.marked: {세션 ID: 표시를 쓴 시각}`: 이 프로세스가 표시를 쓴 세션 ID(`S`). 끄면 이 ID들과 `current_session`의 표시를 지우고 비운다.
- `Workspace.seen: set`: 받은 적이 있는 세션 ID. 표시로 켜지는 것은 처음 받은 ID뿐이다.
- `SessionMarks`: `<사용자 상태 폴더>/sessions/<세션 ID>` 빈 파일. 마지막으로 쓴 지 하루(`MARK_TTL`) 안이면 켜짐. 켜진 동안 1시간(`MARK_REFRESH`)마다 다시 쓴다. 세션 ID는 `[A-Za-z0-9_-]{1,128}`.
- `Workspace.shown: {time, result} | None`: 화면에 보일 판정.
  - 훅의 거부, 메시지 때의 재판정, `peekit_action("check")`가 바꾼다.
  - 그 대상의 수정이 성공하면 `None`.
- `Workspace.settle()`: 판정 표시를 모두 지운다(`shown`을 `None`으로, `settled`를 지금 시각으로). 서버의 초안 판정은 `settled`보다 나중에 나온 것만 보인다. 메시지 때 대기 항목이 없을 때, 확인할 것이 없을 때, 세션 ID가 바뀔 때, 사용하기를 끌 때 부른다.

## UI 상태 (`peekit_status`)

- `modeScope: "session"` 추가. 사용하기가 세션 단위임을 알린다. 플러그인은 `contract`가 1이고 이 값이 `"session"`인 서버와만 연결한다(0.4.0 서버에는 없다).

## 통로 (`channels/<세션 ID>.json`)

- 내용은 그대로 `{port, token}`.
- 쓰기: 시작 세션 ID, 새 세션 ID의 훅, `peekit_status`. 이미 쓴 파일이 사라졌으면 다시 쓴다. Windows 공유 위반은 30ms 간격으로 다섯 번까지 다시 쓴다. 쓰기와 지우기는 잠금 하나로 줄 세운다.
- 지우기: 쓴 프로세스가 끝날 때, 파일의 토큰이 자기 것이면.
- 정리: 서버가 시작할 때, 하루보다 오래되었고 포트가 연결을 거절하면.
- `LocalChannel.taken: {job id: 내준 시각}`. 답을 받거나 요청이 포기하면 지운다.
- `LocalChannel.closing`: 서버가 끝나기 시작함. 켜지면 기다리던 일감 요청은 빈 답, 호출은 오류로 바로 돌아온다.

## 플러그인 세션 상태 (`$.state`, 세션에 묶임)

- `cards`: 도구 줄 판정 카드. 최근 100개.
- `live: {desk, load, since, active, winPath, handled}`(state-machine.md 1.1).
  - `desk`, `since`는 비어 있을 때만 정하고 `load`는 `session.start`마다 바꾼다.
  - `active`는 첫 시작, 메시지 보냄, 패널 버튼 누름에서만 바뀐다.
  - `winPath`는 창 파일을 처음 쓴 위치, `handled`는 마지막으로 처리한 부탁 id다.
- 실행 중 값(`rt`): `retry` 타이머와 시작 시각, `stopped`(세션이 끝났는지), `retired`(다시 불러와 물러났는지). 화면 판단은 틱마다 읽는다.
- 연결 차례(`link.ts`의 `linkGen`): 연결, 처음부터, 연습 화면, 세션 끝마다 올린다. 이전 차례의 답은 버린다.
- 바탕화면 모듈 값: 연달아 띄운 횟수와 마지막 시각(세 번, 60초, 피킷이 살아 있으면 0으로), 띄우기 막힘(uv 없음, 지원하지 않는 OS), 브리지 찾기를 다시 할 시각(실패 뒤 30초), 도는 틱.

## CLI 자식 프로세스 (`providers/cli.py`)

- 실행 중 목록 `_running: {프로세스: 작업 개체 핸들 | None}`: `run_tree`가 띄워 아직 끝나지 않은 프로세스. 잠금 안에서 꺼낸 쪽만 그 트리를 끝내고 핸들을 닫는다.
- Windows 작업 개체: 호출마다 하나 만들어 "닫히면 끝내기"를 걸고 그 CLI를 넣는다. 만들거나 넣지 못하면 `taskkill /T /F`(3초)로 끝낸다.
- `shutdown()`: 새 호출을 막고(`_closing`) 목록의 모든 트리를 끝낸다. 서버의 `main()`이 끝날 때, 종료 신호(SIGTERM, SIGHUP), 인터프리터 종료 때 부른다.
