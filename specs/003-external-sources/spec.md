# Feature Specification: 소스 제공자와 외부 근거

**Feature Branch**: `003-external-sources`

**Created**: 2026-12-06

**Status**: Baseline (2026-12-06 구현 기준)

**Input**: 현재 구현 기준 spec. 대상 코드는 `peekit_checkit/core/`(`sources.py`, `evidence.py`, `http_source.py`, `github_source.py`, `webdav_source.py`, `default_registry`)와 `peekit_checkit/runtime/source_config.py`

## 개요

판정 엔진(001)은 소스를 URI로만 안다. 소스 제공자는 URI 스킴마다 Peek(버전만 확인), Read(내용과 버전), Observe
(에이전트가 본 글이 지금 소스와 같은지 확인)를 구현한다. 작업 폴더 파일이 기본이고, 외부 소스(HTTP(S), GitHub,
WebDAV 캘린더)는 파일 수정의 근거로만 쓴다. 외부에 쓰는 행동은 검증하지 않는다(constitution V).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - 작업 폴더 파일을 근거로 쓴다 (Priority: P1)

스킴이 없는 경로와 `file://`은 작업 폴더 파일이다. 버전은 파일 내용의 지문이다.

**Why this priority**: 가장 흔한 근거이자 수정 대상의 기준선이다.

**Independent Test**: `tests/test_sources.py::SourceInterfaceTests::test_registry_dispatches_schemes_and_windows_paths`, `test_protocol_validation`

**Acceptance Scenarios**:

1. **Given** 작업 폴더 안의 상대 경로나 Windows 경로, **When** 정규화하면, **Then** 작업 폴더 기준 경로 하나로 맞춘다.
2. **Given** 작업 폴더 밖의 절대 경로, **When** 정규화하면, **Then** `OutsideWorkspace` 오류다. `..`로 밖으로 나가는 상대 경로나 밖을 가리키는 심볼릭 링크는 `OutsideWorkspace`가 아닌 일반 `ValueError`다.
3. **Given** 없는 파일, **When** Peek, **Then** `missing`이다.

---

### User Story 2 - 외부 소스를 PeekIt으로 읽고 근거로 등록한다 (Priority: P1)

에이전트는 외부 소스를 `peekit_read_source`로 읽는다. PeekIt은 돌려준 버전을 세션별로 기록하고, 에이전트는 돌려받은
`uri`를 `peekit_save_plan`의 sources에 적는다. 수정 직전에 그 소스를 다시 Peek한다.

**Why this priority**: 계획의 근거가 작업 폴더 밖에 있는 경우(공고, 이슈, 일정)가 이 연구의 주요 시나리오다.

**Independent Test**: `tests/test_external_runtime.py::ExternalRuntimeTests::test_changed_external_source_blocks_the_file_edit`, `test_external_source_must_be_read_through_peekit_first`, `test_external_target_is_rejected`

**Acceptance Scenarios**:

1. **Given** `peekit_read_source("https://...")`, **When** 읽으면, **Then** `{uri, version, content_type, content}`를 돌려준다.
2. **Given** 그 소스를 근거로 저장한 계획, **When** 수정 전에 소스가 바뀌면, **Then** 그 소스를 다시 읽어 평가하고, 계획이 쓰는 값이나 조건이 깨졌으면 KEEP이 아닌 판정으로 수정을 거부한다. 계획과 상관없는 부분만 바뀌었으면 KEEP으로 통과한다.
3. **Given** 호스트 세션에서, PeekIt으로 읽지 않은 외부 근거, **When** 계획을 저장하면, **Then** 거부한다. 같은 revision의 대기 계획에 기록된 버전과 지금 버전이 같으면 예외다(002 FR-006).
4. **Given** 외부 주소를 target으로, **When** 저장하면, **Then** 거부한다.

---

### User Story 3 - 버전 정보로 싸게 확인한다 (Priority: P1)

HTTP(S)는 HEAD의 ETag나 Last-Modified, GitHub은 `gh api -i --method HEAD`의 ETag, WebDAV는 PROPFIND Depth 0의
getetag를 버전으로 쓴다. 버전이 같으면 본문을 받지 않는다.

**Why this priority**: 바뀐 것만 다시 읽는다(constitution IV)를 외부 소스에서 지키는 방법이다.

**Independent Test**: `tests/test_sources.py::SourceInterfaceTests::test_workspace_peek_skips_read_when_remote_version_unchanged`, `tests/test_github_source.py::GitHubSourceTests::test_peek_and_read_share_strong_etag`, `tests/test_webdav_source.py::WebDavSourceTests::test_peek_read_and_workspace`

**Acceptance Scenarios**:

1. **Given** 버전 헤더가 그대로, **When** 검사, **Then** 본문을 다시 받지 않는다.
2. **Given** 버전 헤더가 없거나 HEAD를 지원하지 않음(405, 501), **When** Peek, **Then** `versionless`이고 검사할 때마다 본문을 다시 읽는다. 스냅숏 버전은 GET 응답의 ETag나 Last-Modified이고(GitHub과 WebDAV는 ETag만 본다. WebDAV의 Peek은 HEAD 대신 PROPFIND다), 그것도 없으면 본문 지문이다.
3. **Given** 404, 410, **When** Peek, **Then** `missing`이다.
4. **Given** 약한 ETag(`W/`), **When** 버전을 만들면, **Then** `W/`를 떼고 비교한다(압축된 GET이 ETag를 약하게 바꾸는 경우).

---

### User Story 4 - 인증 정보를 안전하게 붙인다 (Priority: P2)

호스트별 인증 헤더는 `sources.json`에 적는다. 위치는 Windows에서 `%LOCALAPPDATA%\peekit\sources.json`, 그 밖에서 `$XDG_STATE_HOME/peekit/sources.json`(기본 `~/.local/state/peekit/sources.json`)이다. 작업 폴더별 상태 폴더가 아니라 그 위의 공통 폴더라 모든 작업 폴더가 함께 쓴다. `${이름}`은 환경변수로 바뀐다. GitHub은 gh CLI의
로그인을 그대로 쓴다.

**Why this priority**: 비공개 근거를 쓰려면 인증이 필요하지만, 받은 프로젝트가 토큰을 빼내게 해서는 안 된다.

**Independent Test**: `tests/test_external_runtime.py::ExternalRuntimeTests::test_headers_come_from_the_user_config_with_environment_values`

**Acceptance Scenarios**:

1. **Given** `{"headers": {"api.example.com": {"Authorization": "Bearer ${EXAMPLE_TOKEN}"}}}`, **When** 그 호스트에 HTTPS로 요청하면, **Then** 환경변수 값으로 바꾼 헤더를 붙인다.
2. **Given** 같은 설정, **When** `http://`로 요청하면, **Then** 헤더를 보내지 않고 오류를 낸다.
3. **Given** 리다이렉트, **When** 따라가면, **Then** 인증 헤더를 넘기지 않는다.
4. **Given** 작업 폴더 안의 설정 파일, **When** 레지스트리를 만들면, **Then** 읽지 않는다.
5. **Given** 설정에 없는 환경변수나 그 호스트 항목의 형식 오류, **When** 그 호스트를 읽으면, **Then** 그 호스트의 소스만 오류다.
6. **Given** `sources.json` 자체가 깨진 JSON이거나 `headers`가 객체가 아님, **When** 어떤 HTTP(S)나 WebDAV 소스를 읽으면, **Then** 호스트와 상관없이 모두 오류다(작업 폴더 파일과 GitHub은 영향 없음).

---

### User Story 5 - 캘린더 일정을 JSON처럼 가리킨다 (Priority: P3)

WebDAV의 `.ics`는 VEVENT를 `{"events": [{"uid", "dtstart", ...}]}` JSON으로 바꿔, `/events/0/dtstart` 같은 포인터로
다른 소스처럼 규칙에 쓸 수 있다.

**Why this priority**: 일정 변경이 계획을 깨는 시나리오(미팅, 여행)를 다루기 위해서다.

**Independent Test**: `tests/test_webdav_source.py::WebDavSourceTests::test_parse_ics`, `test_valarm_ignored_propstat_filtered_and_max_bytes`

**Acceptance Scenarios**:

1. **Given** 접힌 줄과 매개변수가 있는 iCalendar, **When** 읽으면, **Then** 줄을 펴고 매개변수를 버린 소문자 속성 이름으로 모은다.
2. **Given** VALARM 블록, **When** 읽으면, **Then** 일정 속성에 섞지 않는다.

---

### Edge Cases

- HTTP(S)나 WebDAV 응답이 10 MiB를 넘음: 오류. GitHub 응답에는 크기 상한이 없다.
- WebDAV는 Peek에서 PROPFIND의 `getetag`를, Read에서 GET의 `ETag`(없으면 본문 지문)를 버전으로 쓴다. 둘이 다른 서버에서는 매번 다시 읽는다.
- HEAD와 GET의 버전 헤더가 다름(예: HEAD가 ETag를 빼먹음): 등록 버전은 GET의 첫 버전(ETag 우선)이다. HEAD 버전과 다르면 매번 바뀐 것으로 보고 다시 읽는다. 판정은 맞고 비용만 는다.
- gh CLI가 없거나 실패: 오류. gh가 HTTP 상태와 함께 실패하면 그 응답을 해석한다.
- GitHub 경로에 `..`이나 허용하지 않는 문자: 오류.
- 모르는 스킴: "지원하지 않는 소스 스킴" 오류.
- Observe: 부분 읽기나 내용이 다르면 버전을 기록하지 않는다(`None`). 비교 방식은 제공자마다 다르다. HTTP는 CRLF와 끝 줄바꿈 차이를, GitHub과 WebDAV는 앞뒤 공백 차이를 무시한다. WebDAV는 JSON으로 바꾸기 전의 원본 `.ics`와 비교한다.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: 모든 소스 제공자는 `schemes`, `normalize`, `peek`, `read`, `observe`를 구현해야 하고, `SourceRegistry`가 URI 스킴으로 고른다. 스킴이 없으면 기본 제공자(작업 폴더 파일)다.
- **FR-002**: `peek`은 `ok`(버전 있음), `missing`, `versionless` 가운데 하나를 돌려줘야 한다. `ok`에는 비어 있지 않은 버전이 있어야 한다.
- **FR-003**: `default_registry(root)`는 작업 폴더 파일과 HTTP(S), GitHub, WebDAV 제공자를 담고, 추가 제공자를 받을 수 있어야 한다.
- **FR-004**: 근거로 쓸 수 있는 주소는 `https://`, `http://`, `github://<REST API 경로>`(예: `github://repos/<owner>/<repo>/issues/12`, 경로는 `gh api`에 그대로 넘김), `webdav://`(http), `webdavs://`(https)다.
- **FR-005**: 런타임의 인증 헤더는 공통 상태 폴더의 `sources.json`에서만 읽고, 요청마다 다시 읽으며, HTTPS에만 붙이고 리다이렉트로 넘기지 않아야 한다. 코어 API의 `HttpSource(headers=...)`나 `WebDavCalendarSource(headers=...)`로 직접 넣은 고정 헤더는 이 보호를 거치지 않는다(런타임은 쓰지 않음).
- **FR-006**: 외부 소스는 수정 대상이 될 수 없다(002 FR-003).
- **FR-007**: HTTP(S)와 WebDAV는 응답 크기 상한(기본 10 MiB)과 요청 시간 제한(기본 10초)을, GitHub은 gh 실행 시간 제한(30초)을 둔다.

### Key Entities

- **SourceSnapshot**: 정규화한 URI, 버전, 바이트 내용, content type, 메타데이터.
- **PeekResult**: 상태(`ok`, `missing`, `versionless`), 버전, 설명.
- **SourceRegistry**: 스킴 → 제공자 표와 기본 제공자.
- **sources.json**: `{"headers": {호스트: {헤더: 값}}}`.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Peek 버전이 등록 버전과 같은 외부 소스는 검사에서 본문을 한 번도 받지 않는다(`versionless`는 바뀐 것으로 본다). 단 엔진이 REPLAN 후보를 찾느라 그 소스를 `collection`으로 읽는 경우(001 FR-003)는 예외다.
- **SC-002**: 런타임이 `sources.json`에서 붙인 인증 헤더가 HTTP 평문 요청이나 리다이렉트 대상에 실린 적이 없다(코어 API에 직접 넣은 고정 헤더는 FR-005대로 예외).
- **SC-003**: `tests/test_sources.py`, `test_http_source.py`, `test_github_source.py`, `test_webdav_source.py`, `test_external_runtime.py`가 모두 통과한다.

## Assumptions

- GitHub 근거를 쓰는 사용자는 gh CLI에 로그인되어 있다(`gh auth login` 또는 `GH_TOKEN`).
- 외부 서버는 ETag나 Last-Modified를 대체로 준다. 주지 않으면 매번 본문을 다시 읽어 비용은 늘지만 판정은 안전하며, 재읽기·검토는 내부의 저렴한 모델이 처리한다.

## 알려진 불일치

- **외부는 수정 대상이 아님**: `gh`나 MCP 도구로 외부에 직접 쓰는 행동을 수정 대상(target)으로 받지 않는다. 의도된 범위이며 결함이 아니다. 에이전트가 그 행동에 도구 계약을 저장했으면 실행 직전에 계약만 검사한다(002 US7).
- **gh 시간 초과가 코어에서 BLOCK이 되지 않음 (#36)**: `gh`가 30초를 넘기면 `subprocess.TimeoutExpired`가 나는데, 코어 엔진이 이 예외를 잡지 않는다(001 알려진 불일치; 훅 어댑터는 이 예외를 거부로 바꾼다, 004 FR-004).
- **GitHub 응답 크기 상한 없음 (#36)**: gh의 표준 출력을 전부 받아 그대로 스냅숏에 넣는다(HTTP/WebDAV는 10 MiB 제한).
- **쓰이지 않는 버전 목록 (#36)**: `HttpSource.read()`가 `metadata["versions"]`에 모든 버전 헤더를 남기지만, 엔진은 이것으로 HEAD 버전과 대조하지 않는다. HEAD와 GET의 헤더가 다른 서버에서는 Peek의 이점이 사라진다.
- **Observe의 쓰임 (#36)**: 외부 소스의 `observe`는 제공자마다 비교 규칙이 다르게 구현되어 있지만, 런타임은 외부 소스를 `peekit_read_source`의 결과 버전으로만 기록한다(004의 훅). 일반 Read 도구로 읽은 외부 내용은 근거로 받지 않는다.
