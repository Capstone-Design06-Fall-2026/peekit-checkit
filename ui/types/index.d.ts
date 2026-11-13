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
  name: string
  mode: 'off' | 'watching' | 'checking'
  verdict: Verdict | null
  counts: { changed?: number; used?: number }
  // 아낀 토큰: tokens = full(전부 다시 읽기) - peek(피킷 확인), checks번 확인한 합. usd는 달러 환산
  savings: { tokens: number | null; label?: string; full?: number; peek?: number; checks?: number; usd?: number; basis?: string }
  actions: CoreAction[]
  history: { code: VerdictCode; line: string; at?: string }[]
  practice: boolean
  context?: string
  message?: string
}

export type QuestStep = {
  id: string
  label: string
  state: 'todo' | 'doing' | 'done' | 'fail'
  note?: string
}

export type Panel = 'none' | 'quest' | 'decorate' | 'help' | 'practice' | 'savings'

export type UiState = {
  // 오른쪽 위 X로 피킷 상자를 숨겼는지 (/peekit 으로 다시 나옴)
  hidden?: boolean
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

declare module 'claude-code' {
  interface PluginState {
    peekit: {
      ui: UiState
      core: CoreView
      settings: Settings
      cards: Record<string, Card>
      // 실제 구독 한도 한 줄 (예: 이번 주 한도 23.5% 사용 중). 한도 정보가 없으면 빈 글
      limits: string
    }
  }
}
