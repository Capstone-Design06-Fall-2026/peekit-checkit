# Quickstart: 라이프사이클 정비 확인

## 자동 시험

```sh
uv run pytest -q
claude plugin test .
```

- `tests/test_workspace.py`, `tests/test_external_runtime.py`: 세션 단위 사용하기와 판정 표시(US2)
- `tests/test_channel.py`: 통로의 생존 판단, 통로 파일 지우기와 정리(US7, US8)
- `tests/test_providers.py`: CLI 시간 초과 때 손자 프로세스까지 끝냄(US8)
- `tests/test_desktop_pet.py`: 브리지 폴더, 옛 폴더에서 옮겨 오기, 교체 판단, 중복 알림(US1, US4, US5)
- `tests/peekit.test.tsx`: 화면 있는 세션만 짝, 세션 종료 때 짝 내려놓기, 원자적 쓰기, 연결 재시도, 동시 중계(US3, US5, US6, US7)

## 수동 시험 (Windows)

1. 옛 버전(0.4.0)으로 바탕화면 피킷을 띄우고 옮겨 둔다. 새 버전 플러그인으로 세션을 연다. 10초 안에 새 피킷 하나만 남고 위치가 그대로인지 본다(US1).
2. 피킷을 오른쪽 클릭해 "이번만 닫기"를 고른다. 새 Claude Code 창을 열면 다시 뜨는지 본다. "자동으로 띄우지 않기" 뒤에는 뜨지 않는지 본다(US4).
3. 같은 폴더에서 창 둘을 열고 한쪽만 사용하기를 켠다. 다른 쪽 띠가 꺼진 채인지 본다(US2).
4. `claude -p "hi"`를 돌리는 동안 피킷의 짝이 바뀌지 않는지 `state.json`의 `owner`로 본다(US3).
5. 짝인 창을 닫는다. 다른 창이 1초 안에 넘겨받는지 본다(US3).
