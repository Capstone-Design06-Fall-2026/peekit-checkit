# Data Model: 세션과 함께 사는 바탕화면 피킷

파일 형식과 띄우는 인자는 [contracts/bridge.md](contracts/bridge.md)에, 상태 전이는 [state-machine.md](state-machine.md)에 있다.
여기서는 값의 뜻과 수명, 검증 규칙만 적는다.

## 세션 프로세스의 수명 값 (`Live`, `$.state`)

`types/index.d.ts`의 `Live`를 이렇게 바꾼다. 다시 불러오기와 `/clear`를 거쳐도 같은 값이다(009 1.1).

| 값 | 뜻 | 정하는 때 | 바뀜 |
|---|---|---|---|
| `desk` | 창 ID `d`. 피킷의 주인을 가리킨다 | 비어 있을 때만(프로세스의 첫 `session.start`) | 그대로 |
| `load` | 지금 M의 ID | `session.start`마다 | 그대로 |
| `bridge` | 찾은 브리지 폴더(이 플랫폼의 경로). 빈 값이면 아직 못 찾음 | 처음 찾았을 때 | **새 값**. 다시 불러온 M이 브리지를 다시 찾지 않게 한다 |
| `script` | 피킷이 실행할 수 있는 Windows 경로의 피킷 스크립트, 플러그인 버전 | 브리지를 찾을 때 | **새 값**. 업데이트 뒤 다시 읽으면 새 M이 자기 버전으로 다시 적는다 |
| `pid` | 주인 프로세스 번호(`$.process.hookEnv()`의 `CLAUDE_PID`) | 비어 있을 때만(첫 `session.start`) | **새 값**. 피킷의 프로세스 감시에 넘긴다 |
| `pidStart` | WSL에서 `/proc/<pid>/stat`의 시작 값. 네이티브 Windows는 빈 글 | `pid`와 함께 | **새 값** |
| `distro` | WSL 배포판 이름(`WSL_DISTRO_NAME`). 네이티브 Windows는 빈 글 | `pid`와 함께 | **새 값** |
| `deskClosed` | 이 프로세스에서 "이번만 닫기"를 골랐는지 | 피킷의 닫힌 표시를 본 때 | **새 값**. 사람이 띄우면 거짓 |
| `winPath` | 창 파일 위치 | 창 파일을 처음 쓴 때 | 그대로 |
| `handled` | 마지막으로 처리한 부탁 id | 부탁을 처리한 때 | 그대로 |
| `since` | — | — | **없앤다**. "이번만 닫기"를 시각으로 견주지 않는다 |
| `active` | — | — | **없앤다**. 짝을 고르지 않는다 |

검증:

- `desk`는 영문 소문자와 숫자 8자다. 파일 이름과 mutex 이름에 그대로 쓴다.
- `bridge`가 있고 `script`가 비어 있으면 띄우기만 실패하고 박동은 쓴다.
- `pid`가 비어 있으면(엔진이 주지 않음) 감시 인자 없이 띄운다. 피킷은 박동 만료로 대신한다.
- 0.5.x의 `$.state`를 가진 채 다시 불러와도(업데이트) 없는 값은 기본값으로 읽는다(빈 글, 거짓).

## 박동 (Lease)

| 값 | 뜻 |
|---|---|
| `seq` | 쓸 때마다 커지는 수. 피킷은 바뀌었는지만 본다 |
| `end` | 있고 참이면 주인이 끝났다 |

- 쓰는 쪽: 주인 프로세스의 지금 M 하나. 읽는 쪽: 그 주인의 피킷.
- 0.5초마다 쓴다. 주인 감시가 없으면 3초, 있으면 60초 동안 바뀌지 않을 때 피킷이 끝난다(추정된 끝). `end`나 파일이 연달아 두 번 없음은 확인된 끝이다.
- 피킷이 시작할 때 이미 있던 `seq`는 기준값이다. 그 뒤 바뀌어야 주인이 살아 있다고 본다.

## 창 상태 (Window)

0.5.x의 창 파일에서 `active`를 빼고 `name`, `folder`를 더한다.

| 값 | 뜻 |
|---|---|
| `desk` | 창 ID |
| `name` | 작업 폴더의 마지막 이름. 이름표에 그린다 |
| `folder` | 작업 폴더 전체 경로. 위치 열쇠를 만든다 |
| `link`, `mode`, `mood`, `verdict`, `line`, `savings` | 0.5.x와 같다 |
| `handled` | 처리한 부탁 id |
| `plugin` | `{version, script}`. 피킷이 교체를 판단한다 |
| `at` | 주인 시계의 쓴 시각. 피킷은 수명 판단에 쓰지 않는다(로그용) |

## 피킷 (Pet)

| 값 | 뜻 | 수명 |
|---|---|---|
| 주인 `d` | `--owner`로 받는다 | 바뀌지 않는다 |
| 버전 `v` | 자기 스크립트가 든 플러그인 버전 | 바뀌지 않는다 |
| 상태 | `STARTING`, `HIDDEN`, `RUNNING`, `REPLACING`, `EXIT` | state-machine.md 3절 |
| 감시 값 | `seen`, `last`, `tick`, `missing`, `forgiven` | 감시 스레드만 쓴다(state-machine.md 3.1) |
| 주인 감시 W | 상태 `NONE`, `STARTING_W`, `WATCHING`, `RECHECK`와 Windows 핸들 또는 WSL 감시기 프로세스, 다시 띄운 횟수(3까지) | 새 박동을 본 뒤 시작, 주인을 한 번 확인(`WATCHING`)한 뒤에야 창을 보임, 피킷이 끝날 때 닫음(state-machine.md 3.2) |
| 시도한 버전 | 교체를 시도한 버전들 | 프로세스 동안 |
| 위치 | 창의 x, y | 처음 자리는 `--pos`, 위치 기억, 기본 자리 순. 떠 있는 동안은 자기 창 자리. 사람이 옮겨 놓으면 `pos/<열쇠>.json`에 저장(state-machine.md 3.3) |
| 잠금을 쥔 적 있음 | 주인별 잠금을 얻었는지 | 거짓이면 끝날 때 주인별 파일을 지우지 않는다 |

피킷 신호 `pet.<d>.json`: `{seq, pid, v, x, y}`를 1초마다 쓴다. 끝날 때는 끝난 기록 `{exit, x, y}`로 한 번 바꿔 쓴다.
`exit`는 `closed`, `off`, `replaced`, `owner`, `lease` 가운데 하나다(state-machine.md 3.4). 주인이 읽고 지운다.

## 함께 쓰는 값

| 값 | 뜻 | 쓰는 쪽 |
|---|---|---|
| 꺼짐 설정 `pet_off.json` | `{off, at?}`. 모든 세션의 자동 띄우기 | 피킷(자동으로 띄우지 않기), 플러그인(꾸미기, 사람이 띄움) |
| 위치 기억 `pos/<열쇠>.json` | `{x, y, h}`. 열쇠 = SHA-1(작업 폴더 경로를 소문자로, `\`를 `/`로 바꾼 것) 앞 16자 | 피킷 |
| 이전 설계 위치 `pet_pos.json` | 기본 자리로만 읽는다 | 아무도 쓰지 않는다 |
| 이전 설계 표시 `pet.json` | `{closed: true, legacy: true, at}`. 0.5.x 세션이 저절로 띄우지 않게 한다 | 새 플러그인(state-machine.md 2.2) |

## 없애는 값

`request.json`(주인 없는 부탁), `replacing.json`, `sprites.json`, 피킷의 짝(`owner`), 부탁의 `owner`, `opening` 말풍선과
VS Code 열기 링크, `STALE_MS`로 창을 고르는 판단(`live_windows`, `pick_owner`, `request_next`의 짝 처리).
