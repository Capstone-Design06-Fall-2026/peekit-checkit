// 피킷 UI가 쓰는 값의 모양. 검증 서버(MCP)가 주는 상태는 CONTRACT.md의 약속을 따른다.

export type VerdictCode = 'KEEP' | 'REFRESH' | 'REPLAN' | 'BLOCK'

export type Verdict = {
  code: VerdictCode
  title: string
  line: string
  details: string[]
  at?: string
}

export type CoreAction = {
  id: string
  label: string
  style: 'primary' | 'secondary' | 'plain'
}

export type CoreStatus = {
  contract: number
  // 사용하기의 범위. 세션 단위 서버만 "session"을 준다 (0.4.0 서버에는 없다)
  modeScope?: 'session'
  name: string
  mode: 'off' | 'watching' | 'checking'
  verdict: Verdict | null
  counts: { changed?: number; used?: number }
  // 아낀 토큰: tokens = full(전부 다시 읽기) - peek(피킷 확인), checks번 확인한 합. usd는 달러 환산
  savings: { tokens: number | null; label?: string; full?: number; peek?: number; checks?: number; usd?: number; basis?: string }
  actions: CoreAction[]
  history: { code: VerdictCode; line: string; at?: string }[]
  practice: boolean
  message?: string
}

export type QuestStep = {
  id: string
  label: string
  state: 'todo' | 'doing' | 'done' | 'fail'
  note?: string
}

export type Panel = 'none' | 'quest' | 'decorate' | 'help' | 'practice' | 'savings' | 'model'

export type UiState = {
  // 오른쪽 위 X로 피킷 상자를 숨겼는지 (/peekit 으로 다시 나옴)
  hidden?: boolean
  // 바탕화면 피킷 자동 띄우기를 꺼 두었는지 (pet_off.json을 옮긴 값. 꾸미기 화면이 그린다)
  deskOff?: boolean
  menu: boolean
  panel: Panel
  quest: QuestStep[]
  blink: boolean
}

export type CoreView = {
  link: 'off' | 'connecting' | 'on' | 'error'
  status: CoreStatus | null
  error?: string
}

export type Settings = {
  // 설정 판 번호. 2부터 기본 디자인이 하얀 말풍선
  v?: number
  skin: string
  tint: string
  layout: 'bubble' | 'list'
  onboarded: boolean
}

export type Card = { code: VerdictCode; title: string }

// 모델 설정 화면. 피킷 프로세스가 로컬 통로로 주는 값 (키의 값은 오지 않고 출처만 온다)
export type ModelProvider = {
  id: string
  label: string
  kind: 'session' | 'api' | 'cli'
  model: string
  // CLI 제공자만: PATH에 있는지
  installed?: boolean
  // API 제공자만: 주소(비면 기본 주소)와 키의 출처 (file 사용자 상태 폴더의 .env, env 환경변수)
  base_url?: string
  key?: 'file' | 'env' | null
  note?: string
}

export type ModelView = {
  // 고르기 전에는 null (기본값 없음)
  provider: string | null
  origin: 'file' | 'env' | 'none'
  providers: ModelProvider[]
  // API 키를 적는 파일
  keys_file: string
  error: string | null
}

export type ModelState = {
  view: ModelView | null
  // 제공자별 모델 목록. 못 가져오면 error에 이유
  lists: Record<string, { models: string[]; error?: string }>
  test: { ok: boolean; ms: number; model?: string; error?: string } | null
  // 기다리는 일 (list 목록, test 연결 시험). 없으면 빈 글
  busy: string
  error: string
  // 입력칸을 비우려고 저장할 때마다 올린다 (입력칸 key에 붙음)
  rev: number
}

// 다시 불러오기(모듈을 새로 읽음) 사이에 이어지는 값
export type Live = {
  // 바탕화면 창 ID (영문 소문자와 숫자 8자). 다시 불러와도 같다
  desk: string
  // 지금 적재된 모듈의 ID. 이전 모듈의 남은 일은 이 값이 자기 것이 아니면 멈춘다
  load: string
  // 찾은 브리지 폴더(이 플랫폼의 경로). 빈 값이면 아직 못 찾음
  bridge: string
  // 피킷이 실행할 수 있는 Windows 경로의 피킷 스크립트
  script: string
  // 주인 프로세스 번호($.process.hookEnv()의 CLAUDE_PID)
  pid: string
  // WSL에서 /proc/<pid>/stat의 시작 값. 네이티브 Windows는 빈 글
  pidStart: string
  // WSL 배포판 이름(WSL_DISTRO_NAME). 네이티브 Windows는 빈 글
  distro: string
  // 이 프로세스에서 "이번만 닫기"를 골랐는지
  deskClosed: boolean
  // 처음 쓴 창 파일 위치. 다시 불러온 직후 끝나도 브리지를 찾지 않고 바로 지운다
  winPath: string
  // 마지막으로 처리한 바탕화면 피킷 부탁 id. 다시 불러와도 같은 부탁을 다시 처리하지 않는다
  handled: string
}

declare module 'claude-code' {
  interface PluginState {
    peekit: {
      ui: UiState
      core: CoreView
      settings: Settings
      cards: Record<string, Card>
      // 실제 구독 한도 한 줄 (예: 이번 주 한도 23.5% 사용 중). 한도 정보가 없으면 빈 글
      limits: string
      model: ModelState
      // 이 Claude Code 프로세스의 수명 정보. 다시 불러와도 남는다
      live: Live
    }
  }
}
