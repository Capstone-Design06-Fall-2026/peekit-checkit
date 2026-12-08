# 외부 근거와 저장 위치

외부 근거의 주소 체계, 호스트별 인증 헤더 설정, 로컬 상태 저장 위치와 보안 정책을 설명한다. 기본 설치와 사용법은 [README](../README.md)에 있다.

## 외부 근거

계획의 수정 대상으로는 작업 폴더 안의 파일만 지정할 수 있다. 외부 주소는 수정의 근거로만 사용하며, 수정 대상에 외부 주소를 넣으면 거부한다. 외부에 직접 쓰는 행동(`gh`, `git push`, 외부 MCP 도구)은 파일 수정 계획이 아니라 [도구 계약](./architecture.md#도구-계약)으로 검사한다.

| 주소 | 근거 | Peek 비교 버전 |
| --- | --- | --- |
| `https://`, `http://` | 웹 문서, API 응답 | `HEAD` 응답의 `ETag` 또는 `Last-Modified` |
| `github://repos/<owner>/<repo>/...` | GitHub API 응답 (`gh` CLI 호출) | `HEAD` 응답의 `ETag` |
| `webdav://`, `webdavs://` | `.ics` 캘린더 | `PROPFIND` 응답의 `getetag` |

- 서버가 버전 헤더를 반환하지 않는 근거는 확인할 때마다 내용을 다시 읽는다.
- 에이전트는 외부 근거를 `peekit_read_source`로 읽어야 하며, 피킷은 이때 반환한 버전을 세션별로 기록한다. 이 도구로 읽지 않은 외부 근거는 계획에 등록할 수 없다.
- 계획에는 읽은 외부 근거를 도구에서 반환받은 `uri` 그대로 적는다.

## 외부 근거 인증

인증 헤더는 사용자 상태 폴더의 `sources.json`에 호스트별로 적는다. 값에는 `${이름}` 형식으로 환경변수를 넣을 수 있다.

```json
{"headers": {"api.example.com": {"Authorization": "Bearer ${EXAMPLE_TOKEN}"}}}
```

- 작업 폴더 안의 설정 파일은 읽지 않는다. 복제한 저장소가 사용자의 토큰을 다른 호스트로 전송하도록 유도하는 경로를 차단하기 위해서다.
- 인증 헤더는 HTTPS 요청에만 포함하며, 리다이렉트된 주소로는 전달하지 않는다.
- GitHub 근거는 `gh` CLI의 로그인 상태(`gh auth login` 또는 `GH_TOKEN`)를 그대로 사용한다.

## 상태 저장 위치

피킷의 기록은 작업 폴더 밖의 사용자 상태 폴더에 보관한다.

| OS | 사용자 상태 폴더 |
| --- | --- |
| Windows | `%LOCALAPPDATA%\peekit\` |
| 그 밖의 OS | `$XDG_STATE_HOME/peekit/` (기본값 `~/.local/state/peekit/`) |

- `sources.json`: 외부 근거 인증 헤더 설정
- `llm.json`: 내부 모델의 제공자와 제공자별 모델, 주소
- `.env`: 내부 모델의 API 키(`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`). 사용자가 직접 적고 피킷은 읽기만 한다. 없으면 같은 이름의 환경변수를 쓴다
- `channels/<세션 ID>.json`: 같은 세션의 플러그인이 피킷 프로세스에 연결할 포트와 토큰 (소유자만 읽을 수 있음, 쓴 프로세스가 끝나면 지우고 하루 넘게 남은 것은 다음 시작 때 정리)
- `sessions/<세션 ID>`: 사용하기가 켜진 Claude Code 세션의 빈 표시 파일. 세션 도중 피킷 프로세스가 다시 떠도 켜짐을 이어 가려고 둔다. 끄면 지우고, 마지막으로 쓴 지 하루가 지나면 무효이며 다음 시작 때 정리한다
- `<작업 폴더 경로의 SHA-256>/`: 작업 폴더별 읽은 버전과 계획(`workspace.sqlite3`) 보관. 사용하기는 세션마다 켜며 작업 폴더에는 저장하지 않는다. 예전 버전이 남긴 `enabled` 파일은 무시한다
- `desktop/` (Windows): 플러그인과 바탕화면 피킷이 주고받는 브리지 폴더(세션별 `lease.<창 ID>.json`, `win.<창 ID>.json`, `pet.<창 ID>.json`, `request.<창 ID>.json`, `sprites.<창 ID>.json`, 작업 폴더별 위치 `pos/<열쇠>.json`, 공통 `pet_off.json` 등)

상태 폴더가 작업 폴더 안에 있거나 심볼릭 링크이면 기록을 읽지도 쓰지도 않는다. 클론한 저장소에 포함된 상태를 그대로 읽어 들이지 않기 위해서다.
