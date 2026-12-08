# Data Model: 플러그인 주변 구성 요소의 라이프사이클 정비

## 브리지 폴더 `%LOCALAPPDATA%\peekit\desktop`

| 파일 | 쓰는 쪽 | 바뀐 점 |
|---|---|---|
| `state.json` | 화면이 붙은 짝 세션의 플러그인 | `plugin: {version, script}` 추가. 짝을 내려놓을 때 `at: 0`, `active: 0`으로 다시 쓴다. 한 번에 바뀌도록 쓴다 |
| `sprites.json` | 짝 세션의 플러그인 | 한 번에 바뀌도록 쓴다 |
| `request.json` | 바탕화면 피킷 | 그대로. 화면이 붙은 짝 세션만 처리한다 |
| `pet.json` | 바탕화면 피킷 | `v`(피킷 버전) 추가 |
| `pet_off.json` | 둘 다 | 그대로. "이번만 닫기"는 쓰지 않는다 |
| `pet_pos.json` | 바탕화면 피킷 | 그대로 |
| `migrated.json` | 바탕화면 피킷 | 새 파일. 옛 폴더에서 옮겨 온 시각. 있으면 다시 옮기지 않는다 |
| `pet.log` | 바탕화면 피킷 | 그대로 |

`state.json`의 `plugin.script`는 바탕화면 피킷이 실행할 수 있는 Windows 경로다.

## 세션 상태 (MCP 서버 프로세스 하나, 저장하지 않음)

- `Workspace.on: bool`: 사용하기. 처음 `False`.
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
- 실행 중 값(`rt`): `retry` 타이머와 시작 시각, 화면 판단은 틱마다 읽는다.
