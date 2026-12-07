# 개발과 벤치마크

저장소 구성, 로컬 플러그인 개발과 테스트, 벤치마크 실행 방법을 정리한다. 기본 설치와 사용법은 [README](../README.md)에 있다.

## 저장소 구성

```text
peekit_checkit/            배포 패키지 (uvx 설치 범위)
  core/                    전처리, 판정 엔진, 근거 소스 (로컬 파일, HTTP, GitHub, WebDAV)
  providers/               내부 모델 제공자 (Claude Code 세션 모델, Anthropic API, OpenAI 호환 API, Claude, Codex, Antigravity CLI)
  runtime/                 MCP 서버, 플러그인과의 로컬 통로, 작업 상태, 훅 처리, 인턴 지원서 초안
.claude-plugin/            플러그인 매니페스트와 마켓플레이스 정의
hooks/                     훅 정의(hooks.json)와 피킷 UI (진입점 register.tsx, 파일별 역할은 그 머리 주석)
types/                     UI 상태 타입 정의
desktop/                   Windows 바탕화면 피킷 (peekit_pet.pyw, tkinter)
docs/                      상세 사용자 및 개발자 문서
bench/                     벤치마크 실험 스크립트
tests/                     pytest 테스트와 UI 테스트
specs/                     기능별 기준 명세 (SpecKit)
.specify/                  SpecKit 설정, 템플릿, constitution
```

플러그인 파일(`.claude-plugin/`, `hooks/`, `types/`, `desktop/`), `docs/`, `bench/`, `specs/`는 Python 배포 패키지에 포함되지 않는다. 플러그인은 저장소 전체를 마켓플레이스로 등록해 설치하며, 실행 시 `uv run --project <플러그인 폴더> --no-dev peekit-checkit`으로 MCP 서버를 실행한다.

## 로컬 개발과 테스트

```sh
uv sync          # 개발 환경 동기화
uv run pytest    # 테스트 실행 (CI와 동일)
```

클론한 저장소를 플러그인으로 바로 실행하려면 `claude --plugin-dir <레포 경로>`로 Claude Code를 연다.

## 벤치마크

벤치마크는 저장소를 클론해 실행한다. 실행 결과는 각 벤치마크 폴더의 `results/`에 기록되며 커밋하지 않는다.

### `bench/everyday/`: 실측 실험

- API로 실행하는 에이전트(`--provider anthropic|openai|baze`, 추론 강도 `--effort`)가 일상 시나리오(`tasks/*.json`)를 1회차에 계획하고, 2회차에 변경된 환경에서 이어서 실행한다.
- 비교 방법 1부터 5까지: 그대로 이어 하기, 전부 다시 읽기, 확인 지시, 바뀐 것 목록 주기, PeekIt CheckIt의 다섯 방법을 토큰 사용량과 채점 결과로 비교한다.
- 방법 6: PeekIt CheckIt에 검사 단계의 변경 검토(`core/review.py`)를 추가한 방식이다. 근거가 변경되었을 때 decision 모델(`gpt-6-luna-decisions`)이 바뀐 내용을 읽고, 중복 실행이면 `BLOCK`, 전제가 바뀌었으면 `REPLAN`을 추가한다. 판정을 더 강한 단계로 높일 뿐 낮추지 않는다. `--methods 6`으로 지정할 때만 실행되며, 실제 MCP 서버에는 연결되어 있지 않다.
- 실행 명령: `bench/everyday/`에서 `uv run --group bench python run.py ...`로 실행한다. 세부 하위 명령과 옵션은 `bench/everyday/run.py`의 docstring에 정리되어 있다.
- 필요한 환경변수: `ANTHROPIC_API_KEY`(Anthropic 주 에이전트와 피킷 내부 LLM. 벤치의 내부 LLM은 모델 설정과 상관없이 Anthropic API를 쓴다), `OPENAI_API_KEY`(OpenAI 주 에이전트), `BAZE_API_KEY`(BAZE 게이트웨이 주 에이전트와 방법 6의 decision 모델).

### `bench/travelplanner/`: LLM 없는 모의 분석

- TravelPlanner 데이터의 계획에 가격 변동, 중복 예약 같은 데이터 변화를 적용하고, 재확인 범위에 따라 결과가 어떻게 달라지는지 비교한다.
- TravelPlanner 저장소와 데이터가 별도로 필요하다.
