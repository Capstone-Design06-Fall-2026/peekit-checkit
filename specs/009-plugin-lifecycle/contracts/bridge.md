# Contract: 바탕화면 브리지 (1판 — 012 브리지 2판으로 대체됨)

> **대체 안내 (0.6.0)**: 이 문서는 0.5.x 단일 피킷 시기의 브리지 1판 기록이다. 현재 계약은 [specs/012-session-bound-pet/contracts/bridge.md](../../012-session-bound-pet/contracts/bridge.md)(브리지 2판: 주인별 `lease.<d>.json`, `win.<d>.json`, `sprites.<d>.json`, `pet.<d>.json`, `request.<d>.json`, `replacing.<d>.json`, `pos/<열쇠>.json`, 주인별 mutex `PeekItPet.<d>`)을 따른다. 상태와 전이는 [state-machine.md](../state-machine.md) 6, 7절이 정한다.

플러그인(`hooks/desk.ts`)과 바탕화면 피킷(`desktop/peekit_pet.pyw`) 사이의 0.5.x 시절 약속이다.
## 위치

`<Windows 사용자 상태 폴더>\peekit\desktop`. Windows 사용자 상태 폴더는 `LOCALAPPDATA`이고, 없으면 `<홈>\AppData\Local`이다.

## `win.<창 ID>.json` (플러그인 창마다 → 피킷)

화면이 붙은 플러그인 모듈마다 자기 파일 하나만 쓴다. 창 ID는 세션 상태의 `live.desk`라 다시 불러와도 같다.

```json
{
  "desk": "abc123",
  "at": 1796686967710,
  "active": 1796686916675,
  "link": "on",
  "mode": "watching",
  "mood": "block",
  "verdict": {"code": "BLOCK", "title": "작업을 잠시 멈췄어요"},
  "line": "README.md · 기본값 수정",
  "savings": {"tokens": null, "usd": null, "checks": 0},
  "handled": "<마지막으로 처리한 부탁 id>",
  "plugin": {"version": "0.5.0", "script": "C:\Users\me\.claude\plugins\cache\peekit-local\peekit\0.5.0\desktop\peekit_pet.pyw"}
}
```

- 내용이 바뀌거나 2초가 지나면 다시 쓴다. `at`이 0이거나 6초 넘게 지났으면 피킷은 그 창을 없는 것으로 본다.
- `active`는 그 창에서 마지막으로 메시지를 보내거나 패널 버튼을 누른 시각이다(처음에는 세션 시작 시각). 피킷이 짝을 고르는 기준이다.
- 세션이 끝나거나 화면이 모두 떨어지면 플러그인이 지운다. 5분 넘게 바뀌지 않은 파일은 피킷이 지운다.
- `plugin.version`이 피킷 자신의 버전보다 높고 `plugin.script`가 있으면, 짝인 창의 것일 때 피킷은 그 스크립트를 `--replace`로 띄우고 답을 기다린다(아래 `replacing.json`).

## `pet.json` (피킷 → 플러그인)

`{"at": <ms>, "pid": <int>, "v": "<피킷 버전>", "owner": "<짝 창 ID>" | null}`. 2초마다, 그리고 짝이 바뀌면 바로 쓴다.

- `owner`는 피킷이 고른 짝이다. 플러그인은 `owner`가 자기 창 ID일 때만 `sprites.json`을 쓴다.
- "이번만 닫기"는 닫기 직전에 `closed: true`를 붙여 쓴다. 플러그인은 `closed`가 있으면 살아 있지 않은 것으로 보고, 그 `at`이 자기 세션의 시작 시각 이후면 저절로 다시 띄우지 않는다.

## `request.json` (피킷 → 플러그인)

`{"id": "<uuid>", "action": "use" | "stop", "owner": "<창 ID>" | null, "at": <ms>}`.

- 플러그인은 `owner`가 자기 창 ID이고, `id`가 자기가 처리한 것과 다르고, 2분 안일 때만 한 번 처리한다.
- 짝이 없을 때 쓴 부탁은 `owner: null`이다. 피킷은 짝이 처음 생기면 `owner`를 채워 한 번 다시 쓴다.
- 피킷은 `owner` 창 파일의 `handled`가 그 `id`가 되거나 2분이 지나면 이 파일을 지운다.

## `replacing.json` (새 피킷 → 옛 피킷)

`{"pid": <새 피킷 pid>, "for": <옛 피킷 pid>, "at": <ms>}`. `--replace <옛 pid>`로 뜬 새 피킷이 숨긴 창을 만든 뒤, 단일 실행 잠금을 기다리기 전에 쓴다. 옛 피킷은 `for`가 자기 pid이고 `at`이 10초 안인 답을 보면 끝난다. 10초 안에 답이 없으면 그대로 남고 그 버전으로는 다시 시도하지 않는다.

## `sprites.json`, `pet_off.json`, `pet_pos.json`

005와 같다. `sprites.json`은 짝인 창이 쓴다. "이번만 닫기"는 `pet_off.json`을 쓰지 않는다.

## 피킷 실행 인자

`peekit_pet.pyw [--replace <옛 pid>] [--auto]`.

- `--replace`: `replacing.json`으로 답한 뒤 단일 실행 잠금을 최대 10초 기다린다.
- `--auto`: 플러그인이 저절로 띄웠다. 잠금을 얻고 옛 설정을 옮긴 뒤 `pet_off.json`의 `off`가 켜져 있으면 바로 끝난다.
