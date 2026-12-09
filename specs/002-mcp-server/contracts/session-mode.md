# Contract: 세션 단위 사용하기와 판정 표시 (MCP 도구)

002 US5와 FR-008, FR-015의 세부 약속이다.

- `peekit_set_mode(on)`: 이 Claude Code 세션의 사용하기를 켜거나 끈다. 다른 세션과 DB의 기록은 바꾸지 않는다. 설명은 "The user's on/off switch for PeekIt in this session (/peekit on, /peekit off). Do not call it; a model call is denied."이다. 사용자 조작용이다. 피킷 UI가 부르고, 모델이 부르면 PreToolUse 훅이 실행 전에 거부한다(004 US1 9번).
- `peekit_status()`: `mode`는 이 세션의 사용하기다. `modeScope`는 언제나 `"session"`이다(플러그인은 이 값이 없는 서버와 연결하지 않는다). `verdict`는 이 세션의 표시 판정이다. 다른 세션이나 지난 대화(세션 ID가 바뀌기 전)의 판정은 보이지 않는다. 부를 때 지금 세션 ID의 통로 파일이 없으면 다시 쓴다.
- 꺼진 세션: 훅은 빈 출력, `peekit_status`와 `peekit_set_mode` 외의 도구는 "피킷의 사용하기를 먼저 켜 주세요." 오류다.
- 서버 정보의 `version`은 설치된 패키지 버전이다.

## 세션 표시 파일

- 위치: `<사용자 상태 폴더>/sessions/<세션 ID>`. 세션 ID는 `[A-Za-z0-9_-]{1,128}`만 받는다. 빈 파일이다.
- 서버는 시작할 때 `CLAUDE_CODE_SESSION_ID`로, 훅마다 `session_id`로 세션 ID를 받는다([상태 머신](../../004-claude-code-plugin/state-machine.md) 2절).
- 켜진 동안 서버는 받는 세션 ID마다 표시를 쓰고, 훅이 올 때 1시간이 지났으면 다시 쓴다. 켤 때는 지금 세션 ID에 쓴다. 꺼진 동안 지나간 세션 ID에는 나중에 켜져도 쓰지 않는다. 끄면 이 서버가 쓴 표시와 지금 세션 ID의 표시를 지운다.
- 꺼진 서버가 처음 받은 세션 ID의 표시가 하루 안이면 켜진 상태가 되고, 그 ID에만 표시를 쓴다.
- 서버는 시작할 때 하루 넘은 표시를 모두 지운다. 서버가 끝나도 표시는 남긴다.

## 로컬 통로의 생존 판단

`LocalChannel.alive()`는 다음 가운데 하나면 참이다.

- 일감을 기다리는 플러그인 요청이 있다.
- 마지막 일감 요청이 15초 안이다.
- 플러그인이 받아 가서 아직 답하지 않은 일감이 있다.
