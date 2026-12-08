# Research: 시연 레거시와 외부 검토 API 제거

Technical Context에 NEEDS CLARIFICATION은 없다. 아래는 구현 방식을 고른 결정이다.

## R1. MCP 서버가 `DraftWorkspace` 없이 받을 것

- **Decision**: `create_server(root: Path, channel=None, *, llm=None, marks=None, session="")`. `llm`이 없으면 `ConfiguredLLM()`을 쓴다.
- **Rationale**: 지금 서버가 `DraftWorkspace`에서 쓰는 것은 `root`, `llm`, 그리고 `resume`/`review`/`list`/`save`(초안 전용)뿐이다. 앞의 둘만 남기면 된다. 시험은 지금처럼 가짜 LLM을 넣을 수 있어야 하므로 `llm`을 키워드 인자로 받는다.
- **Alternatives considered**: `Workspace`가 LLM을 들게 하기. `save_plan`과 계약 대상 판정이 이미 `llm`을 인자로 받으므로 구조를 바꿀 이유가 없어 기각했다.

## R2. 초안 판정 상태와 `history`

- **Decision**: 서버의 `active`, `verdict`, `draft_updated`, `remember()`, `history` 쌓기를 없앤다. `status()`의 보일 판정은 `work.shown`만으로 정한다. `history`는 상태에 빈 목록으로 둔다.
- **Rationale**: 이 상태들은 초안 도구에서만 바뀐다. `work.shown`과 `work.settled`의 순서 비교도 초안 판정과 겨루려고 있던 것이므로, 남는 비교는 `work.shown`이 있는지뿐이다. `history`는 플러그인(`contract.ts`, `surfaces.tsx`, `savings.tsx`)과 `fake_core`가 읽는 약속의 칸이라 빼면 표현 계층이 깨진다.
- **Alternatives considered**: 파일 계획과 계약 판정으로 `history`를 채우기. 새 기능이므로 범위 밖(spec Assumptions).
- **확인할 것**: `workspace.settle()`과 `tick()`은 `host.py`, `workspace.py`의 다른 경로(수정 성공 후 정리, 대기 없음)도 쓴다. `settled` 값은 남기되 서버에서 초안과 비교하던 곳만 없앤다. 주석의 초안 언급은 정리한다.

## R3. `resume(adapters=)`

- **Decision**: `Workspace.resume(adapters=())` 인자는 남기고, 호출하는 쪽(`host.prompt`, 서버의 `peekit_status`, `peekit_action`)이 어댑터를 넘기지 않게 한다.
- **Rationale**: 인자를 지우면 일반 런타임 API가 바뀌어 범위가 커진다. 남겨도 해가 없다. 다만 지금 어댑터를 넘기는 곳이 없어지므로 지우는 편이 더 단순하다면 구현 중에 지워도 된다(동작 불변).
- **Alternatives considered**: 바로 제거. 위 이유로 구현자 판단에 맡긴다.

## R4. 엔진의 `seen`과 `docs`

- **Decision**: `register()`는 `seen`(규칙이 이름 붙이지 않은 읽은 소스의 버전)과 `docs`(계획 시점 소스 내용 전체)를 만들지 않고 기준선에도 넣지 않는다. `check()`는 `review` 인자, `seen` Peek, 변경 diff 만들기를 하지 않는다. 등록 형식 번호(`FORMAT`)는 올리지 않는다.
- **Rationale**: 둘 다 검토에 넘길 diff를 만들려고만 있다. `check()`는 예전 등록의 `base`에서 이 키를 읽지 않으므로 예전 등록도 같은 판정을 받는다. 형식 번호를 올리면 예전 등록이 모두 다시 전처리되어야 해서 이득 없이 비용만 생긴다.
- **확인할 것**: `register()` 안에서 `docs`를 만드는 줄이 다른 규칙 계산을 위한 미리 읽기를 겸하는지. `_Sources.doc()`이 캐시하고 각 규칙이 필요할 때 다시 부르므로 겸하지 않는다고 본다. 시험으로 확인한다.
- **Alternatives considered**: 검토 훅(`review` 인자)만 남기고 BAZE 구현만 지우기. 남는 사용처가 없어 죽은 코드가 되고, 001 FR-013의 "코어는 외부 전용 검토 API에 의존하지 않는다"에 비추어 경로 자체를 둘 이유가 없어 기각했다.

## R5. `diff_lines`와 `flat`

- **Decision**: `review.py`와 함께 지운다.
- **Rationale**: 엔진의 검토 diff 만들기만 쓴다. `linediff.hunks`는 `linediff.touches`가 쓰므로 `linediff.py`는 남는다.

## R6. 벤치

- **Decision**: 방법은 1~5, 제공자는 `anthropic`, `openai`만 받는다. argparse 선택지와 `parse_list` 검사로 그 밖의 값을 실행 전에 거절한다. `agent.PRICES`에서 `qwen3.8-flash`, `glm-5.3-flash`, `gpt-6-luna-decisions`를 뺀다(`gpt-6-luna`는 OpenAI 모델이므로 남긴다). `summarize.py`는 `METHOD_NAMES.get(m, str(m))`처럼 모르는 방법을 번호로 보인다.
- **Rationale**: 006 spec은 이미 다섯 방법을 정의로 적었다. 예전 `runs.jsonl`을 다시 요약할 수 있어야 실험 기록이 깨지지 않는다.
- **Alternatives considered**: 방법 6 기록을 요약에서 거르기. 기록을 숨기는 것보다 번호로 보이는 편이 덜 놀랍다.

## R7. 가짜 게이지

- **Decision**: 원격 화면의 `limit` 줄 종류, 그리기 코드, `pkgold` 패턴, 게이지 글(`t2*`)과 색(`T2_*`, 다른 곳에서 안 쓰면)을 지운다. 바탕화면 피킷은 `draw_gauge`, `gauge_h`, `BAR_USED_PCT`, `BAR_SAVED_PCT`, 게이지 전용 색(`BAR_USED`, `BAR_SAVED`, `BAR_SAVED_LIGHT`, `BAR_SAVED_TEXT`)을 지운다. 이름표가 쓰는 `BAR_INK`, `BAR_LEFT`는 남긴다.
- **Rationale**: 상태 약속에 사용량과 한도 칸이 없어서 실제 값으로 바꿀 수 없다.
- **Alternatives considered**: 플러그인이 따로 읽는 Claude Code의 실제 구독 한도(`limits`, `rateLimits[].percentUsed`)로 사용량 칸을 그리기. 절약량 칸에는 실제 근거가 없고, 실제 한도는 이미 글 한 줄로 보이므로 기각했다.

## R8. 연습 거절 문구

- **Decision**: `'실제 검증 서버에 연결되어 있어 연습을 열 수 없어요'`.
- **Rationale**: 거절 조건(실제 서버 연결 중, 서버가 연습을 지원하지 않음)은 그대로이고 이유만 정확하게 적는다.

## R9. 버전

- **Decision**: 0.6.0 → 0.7.0 (MINOR). MCP 도구가 빠지는 호환되지 않는 변경이다(AGENTS.md).
