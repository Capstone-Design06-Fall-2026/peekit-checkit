// 사용자가 오프라인 장면 미리 보기를 열었을 때 쓰는 연습 데이터.
// 장면 글과 동작은 core/fake_core.py와 같고, 진짜 판정은 하지 않는다.

import { CONTRACT, MODE_SCOPE, TOOLS } from './contract'

type Scene = { code: string; title: string; line: string; details: string[]; changed: number; used: number }

const SCENES: Record<string, Scene> = {
  keep: {
    code: 'KEEP', title: '그대로 해도 돼요', line: '계획에 쓰인 정보가 그대로예요. 이대로 진행할게요.',
    details: ['바뀐 정보 0개', '다시 계획 0번'], changed: 0, used: 0,
  },
  refresh: {
    code: 'REFRESH', title: '값만 새로 읽었어요', line: '바뀐 값 하나만 고쳐서 바로 진행할게요.',
    details: ['바뀐 정보 12개 중 계획에 쓰인 3개 확인', '다시 계획 0번'], changed: 12, used: 3,
  },
  replan: {
    code: 'REPLAN', title: '일부만 다시 짤게요', line: '계획에 쓰인 조건 하나가 바뀌었어요. 그 부분만 다시 짤게요.',
    details: ['바뀐 정보 12개 중 계획에 쓰인 3개 확인', '다시 계획 일부'], changed: 12, used: 3,
  },
  block: {
    code: 'BLOCK', title: '멈췄어요', line: '이대로 실행하면 안 될 것 같아요. 확인해 주실 때까지 기다릴게요.',
    details: ['바뀐 정보 12개 중 계획에 쓰인 3개 확인', '실행 멈춤'], changed: 12, used: 3,
  },
}

const ACTIONS = [{ id: 'check', label: '지금 확인하기', style: 'primary' }]

export const MOCK_NAME = '미리보기용 가짜 데이터'

// 아낀 토큰 (모의 실험 평균, research/travelplanner/change_rules.md):
// 한 번 확인할 때 전부 다시 읽기 평균 5,489 토큰, 피킷 확인 메시지 평균 98 토큰
const FULL_TOKENS = 5489
const PEEK_TOKENS = 98
// 달러 환산: Claude Opus 5.5 입력 단가 $4 / 100만 토큰
const USD_PER_TOKEN = 4 / 1_000_000

type State = {
  mode: 'off' | 'watching' | 'checking'
  verdict: { code: string; title: string; line: string; details: string[] } | null
  counts: { changed?: number; used?: number }
  history: { code: string; line: string }[]
  // 판정이 나온 확인 횟수 (아낀 토큰을 셈)
  checks: number
  message?: string
  // 지금 확인하기: 상태를 두 번 더 읽는 동안 확인 중을 보여 주고 REFRESH로 넘어간다 (fake_core.py의 2초 대신)
  follow?: { scene: string; reads: number }
}

function fresh(): State {
  return { mode: 'off', verdict: null, counts: {}, history: [], checks: 0 }
}

let state: State = fresh()

export function mockReset(): void {
  state = fresh()
}

function scene(name: string): void {
  state.follow = undefined
  if (name === 'clear') {
    state.verdict = null
    state.counts = {}
    if (state.mode === 'checking') state.mode = 'watching'
    return
  }
  if (name === 'checking') {
    state.mode = 'checking'
    state.verdict = null
    state.counts = {}
    return
  }
  const s = SCENES[name]
  if (!s) throw new Error(`모르는 장면: ${name}`)
  state.mode = 'watching'
  state.verdict = { code: s.code, title: s.title, line: s.line, details: [...s.details] }
  state.counts = { changed: s.changed, used: s.used }
  state.history.push({ code: s.code, line: s.title })
  state.checks += 1
}

function action(id: string): void {
  if (id === 'check') {
    scene('checking')
    state.message = '바뀐 것이 있는지 확인할게요'
    state.follow = { scene: 'refresh', reads: 2 }
    return
  }
  throw new Error(`모르는 메뉴: ${id}`)
}

function savings(): Record<string, unknown> {
  const n = state.checks
  const tokens = n * (FULL_TOKENS - PEEK_TOKENS)
  return {
    tokens,
    full: n * FULL_TOKENS,
    peek: n * PEEK_TOKENS,
    checks: n,
    usd: Math.round(tokens * USD_PER_TOKEN * 1e6) / 1e6,
    label: '모의 실험 평균 기준',
    basis: 'Opus 5.5 입력 단가 기준',
  }
}

function view(): Record<string, unknown> {
  const out: Record<string, unknown> = {
    contract: CONTRACT,
    modeScope: MODE_SCOPE,
    name: MOCK_NAME,
    mode: state.mode,
    verdict: state.verdict,
    counts: state.counts,
    savings: savings(),
    actions: state.mode !== 'off' ? ACTIONS : [],
    history: state.history.slice(-8),
    practice: true,
  }
  if (state.message) {
    out.message = state.message
    state.message = undefined
  }
  return out
}

/** 검증 서버 도구를 부른 것처럼 약속 1번 모양의 JSON 글을 돌려준다 */
export function mockCall(tool: string, args: Record<string, unknown> = {}): string {
  if (tool === TOOLS.status) {
    const f = state.follow
    if (f) {
      f.reads -= 1
      if (f.reads <= 0) scene(f.scene)
    }
  } else if (tool === TOOLS.setMode) {
    state.mode = args.on === true ? 'watching' : 'off'
    state.verdict = null
    state.counts = {}
    state.follow = undefined
  } else if (tool === TOOLS.action) {
    action(String(args.id ?? ''))
  } else if (tool === TOOLS.practice) {
    scene(String(args.scene ?? ''))
  } else {
    throw new Error(`모르는 도구: ${tool}`)
  }
  return JSON.stringify(view())
}
