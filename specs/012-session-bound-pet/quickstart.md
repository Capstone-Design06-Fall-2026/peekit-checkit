# Quickstart: 세션과 함께 사는 바탕화면 피킷 확인

자동 시험과 Windows·WSL 수동 시험으로 spec의 성공 기준(SC-001~SC-006)을 확인한다. 상태 전이는
[state-machine.md](state-machine.md), 파일 형식은 [contracts/bridge.md](contracts/bridge.md)를 본다.

## 준비

- Windows 11에 uv. WSL 시험은 WSL2 배포판 하나와 그 안의 Claude Code.
- 이 브랜치를 플러그인으로 설치하거나 `claude --plugin-dir <레포>`로 띄운다.
- 브리지 폴더: PowerShell에서 `$b = "$env:LOCALAPPDATA\peekit\desktop"`.
- 떠 있는 피킷 세기: `Get-CimInstance Win32_Process -Filter "Name like 'python%'" | ? CommandLine -match 'peekit_pet' | select ProcessId, CommandLine`

## 0. `CLAUDE_PID` 확인 (구현 전에)

주인 감시는 `CLAUDE_PID`가 Claude Code 프로세스 자체를 가리킨다는 전제에 선다(research F8).

2.1.339에서는 둘 다 확인됐다(2026-12-08). 엔진을 올리면 다시 한다.

- 네이티브 Windows: Claude Code 안의 PowerShell에서 `Get-CimInstance Win32_Process -Filter "ProcessId=$env:CLAUDE_PID"`가 `claude.exe`.
- WSL: Claude Code 안의 셸에서 `ps -o pid,comm,args -p $CLAUDE_PID`가 `claude` 프로세스이고, `/clear` 뒤에도 같은 값.

어긋나면 plan의 위험 표대로 한다.

## 1. 자동 시험

```powershell
uv run pytest tests/test_desktop_pet.py   # 감시 판단, 교체, 이전 피킷, 위치 열쇠, 정리
uv run pytest                             # 전체 (CI와 같음)
claude plugin test .                      # tests/peekit.test.tsx: 박동, 끝 표시, 다시 불러오기, 닫힘, 다시 띄우기, 이전 설계 표시
```

기대: 모두 통과.

## 2. 가짜 주인으로 강제 종료 20번 (SC-001, SC-002의 강제 종료)

가짜 주인으로 피킷을 띄운 뒤 가짜 주인을 강제로 끝내고, 피킷이 끝나는 시간을 20번 잰다.
가짜 주인은 `tests/fake_owner.py`다(tasks에서 만든다). 0.5초마다 `lease.<d>.json`을 쓰고, 시작할 때 피킷을 `--owner <d> --owner-pid <자기 pid>`로 띄운다.
`--no-watch`를 주면 `--owner-pid` 없이 띄워 박동 만료 경로를 잰다.

```powershell
uv run python tests/fake_owner.py --rounds 20 --kill
```

기대: 20번 모두 "피킷 끝남 < 2.0초"(프로세스 감시), `--no-watch`면 "< 5.0초", 끝난 뒤 남은 `peekit_pet` 프로세스 0개.
`--end`로 돌리면(끝 표시) 20번 모두 2.0초 안. `--stall`은 박동을 10초 멈추되 프로세스는 살려 두며, 피킷이 끝나지 않아야 한다(프로세스 감시가 있을 때).
`--end-race`는 박동 쓰기와 끝 표시를 일부러 겹치게 하고, 20번 모두 2.0초 안에 끝나야 한다(끝 표시가 마지막 쓰기).

늦게 뜨는 피킷: `--kill-before-start`는 피킷 실행을 부탁한 직후, Python이 박동을 읽기 전에 가짜 주인을 죽인다.

```powershell
uv run python tests/fake_owner.py --rounds 20 --kill-before-start
```

기대: 20번 모두 피킷 창이 한 번도 보이지 않고(`pet.log`에 `show`가 없음) 3.5초 안에 프로세스가 끝남.

## 3. 끝나는 경로 (SC-001, SC-002)

경로마다 새 세션을 띄워 피킷이 뜬 것을 보고, 끝낸 뒤 스톱워치로 사라지는 시간을 잰다. Windows와 WSL에서 각각 한다.

| # | 경로 | 하는 일 | 기대 |
|---|---|---|---|
| 1 | 정상 종료 | `/exit` | 2초 안 |
| 2 | 터미널 창 닫기 | Windows Terminal 탭 X | 5초 안 |
| 3 | VS Code 창 닫기 | Claude Code 패널 닫기, VS Code 창 닫기 | 5초 안 |
| 4 | 데스크톱 앱 닫기 | 대화 창 닫기 | 5초 안 |
| 5 | 강제 종료 | 작업 관리자에서 `claude` 끝내기, WSL은 `kill -9 <pid>` | 5초 안 |
| 6 | WSL 정지 | PowerShell `wsl --shutdown` | 5초 안 |
| 7 | 플러그인 끄기 | `/plugin`에서 peekit 끄기 | 2초 안 |
| 8 | 화면 떨어짐 | VS Code만 붙은 세션에서 창을 떼고 프로세스는 남김 | 사라짐. 다시 붙이면 뜸 |

끝난 뒤 매번 프로세스를 세어 0인지 본다.

## 4. 살아 있는 경로 (SC-003)

피킷이 뜬 세션에서 아래를 하고 피킷 창이 그대로인지(사라졌다 다시 뜨지 않는지, `pet.log`에 새 `start`가 없는지) 본다.

| # | 사건 | 기대 |
|---|---|---|
| 1 | `/clear`, `/resume`(같은 프로세스) | 그대로, 판정만 지워짐 |
| 2 | `hooks/desk.ts` 저장, `/reload-plugins` | 그대로 |
| 3 | 10분 걸리는 Bash(`sleep 600`) 동안 | 그대로 |
| 4 | `/mcp`에서 peekit 다시 연결 | 그대로, 잠시 꺼진 표정 |
| 5 | 절전 1분 뒤 깨우기, 절전 1시간 넘게 뒤 깨우기 | 그대로(정리가 살아 있는 피킷의 박동 파일을 지우지 않음) |
| 6 | 다른 버전(`version`을 올림)으로 다시 읽기 | 같은 자리에 새 버전 피킷 하나, 깜빡여도 둘로 보이지 않음 |
| 7 | WSL: 피킷의 감시기 `wsl.exe`만 작업 관리자로 끝냄 | 그대로, `pet.log`에 `recheck`와 감시기 다시 띄움 |

2, 6에서는 `pet.log`의 "가장 긴 박동 틈"을 본다(피킷이 끝날 때 남김). 다시 불러오기 20번에서 2.5초를 넘은 적이 있으면
research R2의 설계 결정을 다시 연다.

## 5. 세션마다 하나 (SC-004, SC-005)

1. 작업 폴더가 다른 세션 A(`proj-a`), B(`proj-b`), C(`proj-a`)를 띄운다. 피킷 3개, 이름표 `proj-a`, `proj-b`, `proj-a`.
2. A에서 BLOCK, B에서 KEEP 연습 장면(`/peekit 연습`). 각 피킷이 자기 것만 알린다.
3. A의 피킷에서 "예". A에서만 사용하기가 켜진다.
4. A의 피킷을 왼쪽, C의 피킷을 오른쪽으로 옮긴다. A만 다른 버전으로 다시 읽는다. A의 새 피킷은 왼쪽에, C는 오른쪽에 그대로 있다.
5. C를 닫고 `proj-a`에서 새 세션을 띄운다. 마지막으로 놓은 자리(오른쪽)에 뜬다.
6. 모든 세션을 닫는다. 피킷 0개.

## 6. 닫기 (US4)

1. A의 피킷에서 "이번만 닫기". A만 닫히고, A에서 `/reload-plugins`, `/clear`를 해도 다시 뜨지 않는다. `/peekit 바탕화면`으로 다시 뜬다.
2. B의 피킷에서 "자동으로 띄우지 않기". B만 닫히고 다른 피킷은 남는다. 새 세션에서 저절로 뜨지 않는다. 꾸미기에서 켜면 뜬다.
3. 피킷 프로세스를 작업 관리자로 끝낸다(주인은 남김). 4초 안에 주인이 마지막 자리로 다시 띄운다(뜨는 데 걸리는 시간은 따로).

## 7. 이전 설계에서 넘어오기 (SC-006)

1. 0.5.2 플러그인 세션으로 피킷을 띄운다(이전 설계의 피킷).
2. 이 브랜치의 세션을 띄운다. 5초 안에 0.5.2 피킷이 사라지고 새 피킷 하나가 뜬다. 꺼짐 설정과 위치가 이어진다.
3. 0.5.2 세션은 그대로 두고 1분 기다린다. 0.5.2 피킷이 다시 나타나지 않는다.
4. 꺼짐 설정을 켠 채로 1을 다시 하고 새 버전 세션을 띄운다. 새 피킷은 뜨지 않고, 0.5.2 피킷은 사라진다(`--cleanup`).
