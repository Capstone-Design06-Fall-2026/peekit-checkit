# Research: 플러그인 주변 구성 요소의 라이프사이클 정비

플러그인 엔진 API는 이 빌드의 `claude-code.d.ts`(plugin-authoring 스킬이 내려 준 타입)에서 확인했다.

## R1. 브리지 폴더 위치

- **Decision**: Windows `%LOCALAPPDATA%\peekit\desktop`. 플러그인은 Windows에서 `$.env.get('LOCALAPPDATA')`로, WSL에서는 `powershell.exe -NoProfile -Command [Environment]::GetFolderPath('LocalApplicationData')`의 답을 `wslpath -u`로 바꿔 얻는다. 바탕화면 피킷은 `os.environ['LOCALAPPDATA']`(없으면 `~/AppData/Local`)를 쓴다.
- **Rationale**: MCP 서버의 사용자 상태 폴더(`runtime/state.py`의 `user_state_home()`)와 같은 뿌리라 constitution V("PeekIt 상태는 작업 폴더 밖의 사용자 상태 폴더")와 맞는다. 버전과 무관하다.
- **Alternatives**: `$.store`(바탕화면 피킷이 읽을 수 없음), 플러그인 캐시 상위 폴더(Claude Code 내부 구조에 기댐).

## R2. 브리지 파일의 원자적 쓰기

- **Decision**: 플러그인은 `$.fs.write(<이름>.tmp)` 뒤 `$.fs.rename(tmp, 이름)`. 바꾸기가 실패하면(Windows에서 상대가 파일을 열고 있음) 이번 차례를 건너뛰고 다음 틱에 다시 쓴다. 바탕화면 피킷은 지금처럼 `os.replace`.
- **Rationale**: `$.fs.write`는 문서상 "a reader can find the file empty or part written". `$.fs.rename`은 "Moves one regular file, in one step".
- **Alternatives**: `ifVersion` 쓰기(다른 프로세스에는 원자적이지 않음).

## R3. 옛 버전 피킷과 새 버전 피킷으로 바꾸기

- **Decision**:
  - 새 피킷은 시작할 때 옛 브리지 폴더(`<자기 설치 폴더의 형제들>/.peekit-desktop`, `<자기 설치 폴더>/.peekit-desktop`)를 훑는다. 그 가운데 `pet.json`이 10초 안에 갱신된 것의 `pid`가 `python.exe`나 `pythonw.exe`이면 `TerminateProcess`로 끝낸다. 이름은 `QueryFullProcessImageNameW`로 확인한다.
  - 같은 훑기에서 가장 최근 `pet_pos.json`, `pet_off.json`을 새 폴더에 없을 때만 복사하고, `migrated.json`을 남겨 다시 하지 않는다.
  - 버전 교체: 플러그인은 `state.json`에 `plugin: {version, script}`을 쓴다(`script`는 Windows 경로, WSL은 `wslpath -w`).
  - 피킷은 자기 버전(`<설치 폴더>/.claude-plugin/plugin.json`)보다 높으면 `sys.executable <script> --replace <자기 pid>`를 콘솔 없이 분리 실행하고 끝난다. 새 피킷은 `--replace`일 때 mutex를 최대 10초 기다린다.
- **Rationale**: 옛 피킷은 끄라는 신호를 읽지 못하므로 새 쪽이 끝내야 한다. 버전을 비교하므로 옛 버전 창이 짝이어도 내려가지 않는다. 피킷은 표준 라이브러리만 쓰므로 같은 Python으로 새 스크립트를 실행할 수 있다.
- **Alternatives**:
  - mutex 이름 바꾸기: 옛 피킷이 잠든 채 남는다.
  - 플러그인이 `Stop-Process`: 플러그인이 옛 폴더 구조와 pid 검증까지 알아야 한다.

## R4. 화면이 붙은 세션 판단과 세션 종료

- **Decision**: 바탕화면 틱마다 `$.session.surfaces()`를 읽어 `mobile`이 아닌 화면이 있을 때만 짝 후보가 된다. 이 값으로 `session.start`의 `surface`와 `session.attach` 기록을 대신한다.
- 화면이 없는데 자기가 짝이면, `state.json`을 `at: 0`으로 다시 써서 짝을 내려놓는다. 다른 창은 다음 틱(1초)에 넘겨받고, 피킷은 꺼진 상태로 본다.
- `session.end`(이유가 `clear`가 아님)에서도 같은 방식으로 짝을 내려놓고 타이머를 멈춘다.
- **Rationale**:
  - `surfaces()`는 "Empty in a plain -p run; never rejects"이다. stream-json으로 다른 프로그램이 띄운 세션도 화면이 없다.
  - `session.end`의 `clear`는 "the process goes on under a new session id, and no session.start fires"라서 `clear`일 때는 아무것도 하지 않는다.
- **Alternatives**: `session.detach`로 집합 관리(다시 불러온 뒤 놓치기 쉬움).

## R5. 같은 판정 다시 알리기

- **Decision**: 피킷은 마지막으로 알린 판정 키(`code:title`)를 연결된 상태에서 읽은 판정일 때만 바꾼다. 연결이 끊긴 동안에는 그대로 둔다. 판정이 지워진(연결된 상태에서 `verdict: null`) 뒤 다시 나온 판정은 새로 나온 것으로 본다.
- **Rationale**: 지금은 끊김(키가 빈 값) 한 번에 기억이 지워진다.

## R6. 세션 단위 사용하기

- **Decision**: `Workspace`의 켜짐을 인스턴스 값으로 둔다(저장하지 않음). MCP 서버는 프로세스마다 `Workspace` 하나를 쓰므로, 이것이 곧 세션 단위다. 서브에이전트, `/clear`, 훅이 모두 같은 프로세스로 온다.
  - `set_enabled`는 DB의 수정 예약, 안내 기록, 표시 판정을 지우지 않는다.
  - `ProjectState`의 작업 폴더 동의 파일(`enabled`)은 읽지도 쓰지도 않는다. 남아 있는 파일은 그대로 두고 무시한다.
- **Rationale**: Claude Code는 세션 하나에 MCP 서버 하나를 띄우고 `/clear`에 다시 띄우지 않는다. 저장하지 않으므로 새 세션은 꺼진 채 시작한다.
- **Alternatives**:
  - DB에 `enabled:<세션 ID>`: `/clear`마다 ID가 바뀌어 꺼지고, 끝난 세션의 행이 남는다.
  - 서버 메모리의 전역 변수: 테스트와 다른 에이전트용 진입점에서 `Workspace`로 다루는 편이 같은 경로를 쓴다.

## R6a. 서버가 다시 떠도 이어지는 사용하기 (상태 머신 정리에서 고침)

- **문제**: R6의 "세션 = 서버 프로세스 하나"는 틀렸다. 다시 연결(`/mcp`)이나 플러그인 다시 읽기는 같은 세션 안에서 서버를 새로 띄운다. 그러면 켜 둔 세션이 아무 알림 없이 꺼지고, 그 사이의 수정은 검사 없이 지나간다.
- **Decision**: 메모리 값은 그대로 두고, 켜진 동안 서버가 받은 세션 ID마다 사용자 상태 폴더의 `sessions/<세션 ID>`에 빈 표시를 남긴다(state-machine.md 2). 꺼진 서버가 처음 받은 세션 ID의 표시가 하루 안이면 켜진 상태가 된다. 끄면 받은 모든 ID의 표시를 지운다.
  - 세션 ID는 시작 환경변수와 훅마다 받으므로, `/clear` 뒤에 서버가 다시 떠도 이어진다(R6 Alternatives의 첫 문제를 `K` 집합으로 푼다).
  - 끝난 세션의 표시는 하루 기준으로 서버 시작 때 지운다(Alternatives의 둘째 문제).
  - 같은 세션 ID로 이어 가는 `claude --resume`은 같은 세션으로 보아 하루 안에는 켜짐을 이어받는다.
- **Alternatives**:
  - 플러그인이 다시 연결할 때 이전 상태를 보고 다시 켜기: 다시 연결까지 2초 넘게 훅이 꺼진 채 지나간다.
  - Claude Code 프로세스 번호를 표시에 적어 `--resume`을 새 세션으로 가르기: 서버의 부모가 uv라 Claude Code 프로세스를 믿을 만하게 찾을 수 없다.

## R7. 세션 단위 판정 표시

- **Decision**: 표시할 판정(`shown`)을 `Workspace` 인스턴스 값으로 옮긴다.
  - 훅의 거부, 메시지 때의 재판정, `peekit_action("check")`가 이 값을 바꾼다.
  - 대상의 수정이 성공하면(`finish_write`) 지운다.
  - 메시지 때 대기 항목이 없으면 지운다.
  - DB의 `last_check` 행은 더 이상 읽지 않는다.
- **Rationale**: 훅과 상태 읽기는 같은 서버 프로세스에서 같은 `Workspace`를 쓴다.

## R8. 연결 재시도

- **Decision**: `connect()`가 서버를 찾지 못하거나 상태 읽기에 실패하면, `onboarded`인 사용자에게 재시도 타이머 하나를 건다(처음 1분 2초, 뒤로 15초). 약속 번호가 다르면 걸지 않는다.
  - 사람이 누른 연결(`quiet=false`)과 처음으로 되돌리기는 타이머를 멈춘다.
  - 연결된 뒤 상태 읽기가 실패하면 끊김을 보이고 같은 재시도로 다시 연결한다.
- **Rationale**: `$.mcp.connect`는 "A listed server that is off, waits on sign-in or failed answers as it stands: this call never dials". 아직 뜨는 중인 서버는 거절로 돌아오므로 다시 물어야 한다.

## R9. 세션 모델 중계의 생존 판단과 동시 처리

- **Decision**:
  - 서버는 내준 일감을 `taken`에 적고, 답이 오거나 요청이 포기하면 지운다. `alive()`는 기다리는 요청, 최근 요청, 내준 일감 가운데 하나라도 있으면 참이다.
  - 플러그인은 일감 요청만 하나씩 보내고(`polling`), 받은 일감은 기다리지 않고 따로 처리한다. 동시에 4개까지 처리한다.
- **Rationale**: 지금은 `$.model.complete` 동안 `busy`라 묻지 않아, 15초가 넘으면 서버가 끊긴 것으로 본다.

## R10. 통로 파일

- **Decision**:
  - `close()`는 파일의 토큰이 자기 토큰일 때만 지운다.
  - 시작할 때 `channels/`에서 하루보다 오래된 파일을 골라 `127.0.0.1:<port>`에 0.2초 연결을 시도하고, 거절되면 지운다.
- **Rationale**: 오래된 것만 보면 며칠 열어 둔 세션의 파일을 지운다. 포트 확인은 로컬이라 싸다.

## R11. 서버 버전

- **Decision**: `importlib.metadata.version("peekit-checkit")`. 패키지 정보가 없으면 `"0"`.

## R12. CLI 제공자 시간 초과

- **Decision**: `subprocess.run` 대신 `Popen`과 `communicate(timeout)`을 쓴다.
  - 시간 초과면 Windows는 `taskkill /T /F /PID`로 프로세스 트리를 끝낸다. POSIX는 `start_new_session=True`로 띄우고 `os.killpg`로 그룹을 끝낸다.
  - 그 뒤 `communicate(timeout=5)`. 그래도 끝나지 않으면 파이프를 닫고 시간 초과 오류를 낸다.
- **Rationale**: Windows의 `subprocess.run`은 자식만 끝내고, 손자가 출력 파이프를 붙잡으면 `communicate`가 끝나지 않는다. npm `.cmd` 래퍼 아래의 node가 그런 경우다.

## R13. 세션 UI 기록

- **Decision**: `$.state`는 세션에 묶여 있어 지난 세션의 카드는 남지 않는다("held by the host for the session"). 한 세션 안에서는 판정 카드를 최근 100개만 유지한다.
