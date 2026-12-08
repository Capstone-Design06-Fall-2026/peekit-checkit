# Contract: 바탕화면 브리지

플러그인(`hooks/desk.ts`)과 바탕화면 피킷(`desktop/peekit_pet.pyw`) 사이의 약속이다. 둘이 주고받는 것은 이 폴더의 파일뿐이다(005 FR-002).

## 위치

`<Windows 사용자 상태 폴더>\peekit\desktop`. Windows 사용자 상태 폴더는 `LOCALAPPDATA`이고, 없으면 `<홈>\AppData\Local`이다.

## `state.json` (플러그인 → 피킷)

```json
{
  "owner": "abc123",
  "active": 1796686916675,
  "at": 1796686967710,
  "link": "on",
  "mode": "watching",
  "savings": {"tokens": null, "usd": null, "checks": 0},
  "mood": "block",
  "verdict": {"code": "BLOCK", "title": "작업을 잠시 멈췄어요"},
  "line": "README.md · 기본값 수정",
  "handled": "<마지막으로 처리한 부탁 id>",
  "plugin": {"version": "0.5.0", "script": "C:\\Users\\me\\.claude\\plugins\\cache\\peekit-local\\peekit\\0.5.0\\desktop\\peekit_pet.pyw"}
}
```

- `at`이 6초 넘게 지났거나 0이면 피킷은 꺼진 상태로 본다.
- 짝을 내려놓을 때 플러그인은 `at: 0`, `active: 0`으로 쓴다.
- `plugin.version`이 피킷 자신의 버전보다 높고 `plugin.script`가 있으면, 피킷은 그 스크립트를 `--replace`로 띄우고 답을 기다린다(아래 `replacing.json`).
- `owner`는 플러그인의 짝 ID다. 세션 상태에 두어 플러그인을 다시 불러와도 같다.

## `pet.json` (피킷 → 플러그인)

`{"at": <ms>, "pid": <int>, "v": "<피킷 버전>"}`. 2초마다 쓴다.

"이번만 닫기"는 닫기 직전에 `{"at": <ms>, "pid": <int>, "v": "<피킷 버전>", "closed": true}`를 쓴다. 플러그인은 `closed`가 있으면 살아 있지 않은 것으로 보고, 그 `at`이 자기 세션의 시작 시각 이후면 저절로 다시 띄우지 않는다(state-machine.md 6.1).

## `replacing.json` (새 피킷 → 옛 피킷)

`{"pid": <새 피킷 pid>, "for": <옛 피킷 pid>, "at": <ms>}`. `--replace <옛 pid>`로 뜬 새 피킷이 단일 실행 잠금을 기다리기 전에 쓴다. 옛 피킷은 `for`가 자기 pid이고 `at`이 10초 안인 답을 보면 끝난다. 10초 안에 답이 없으면 그대로 남고 그 버전으로는 다시 시도하지 않는다.

## `request.json`, `pet_off.json`, `pet_pos.json`

005와 같다. "이번만 닫기"는 `pet_off.json`을 쓰지 않는다.

## 피킷 실행 인자

`peekit_pet.pyw [--replace <옛 pid>]`. `--replace`이면 `replacing.json`으로 답한 뒤 단일 실행 잠금을 최대 10초 기다린다.
