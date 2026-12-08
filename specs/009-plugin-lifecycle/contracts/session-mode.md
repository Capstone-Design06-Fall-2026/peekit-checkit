# Contract: 세션 단위 사용하기와 판정 표시 (MCP 도구)

도구 이름과 입력은 바뀌지 않는다. 뜻만 바뀐다.

- `peekit_set_mode(on)`: 이 MCP 서버 프로세스(Claude Code 세션 하나)의 사용하기를 켜거나 끈다. 다른 세션과 DB의 기록은 바꾸지 않는다. 설명은 "Enable or disable PeekIt for this session."이다.
- `peekit_status()`: `mode`는 이 세션의 사용하기다. `verdict`는 이 세션의 표시 판정이거나 초안 판정이다. 다른 세션의 판정은 보이지 않는다.
- 꺼진 세션: 훅은 빈 출력, `peekit_status`와 `peekit_set_mode` 외의 도구는 "피킷의 사용하기를 먼저 켜 주세요." 오류다(002와 같다).
- 서버 정보의 `version`은 설치된 패키지 버전이다.

## 로컬 통로의 생존 판단

`LocalChannel.alive()`는 다음 가운데 하나면 참이다.

- 일감을 기다리는 플러그인 요청이 있다.
- 마지막 일감 요청이 15초 안이다.
- 플러그인이 받아 가서 아직 답하지 않은 일감이 있다.
