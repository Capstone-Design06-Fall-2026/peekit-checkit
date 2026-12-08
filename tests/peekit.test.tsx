import { expect, mock, test } from 'claude-code/testing'

import { CONTRACT, moodOf, parseStatus } from '../hooks/contract'
import { startCommand } from '../hooks/desk'
import { setAwaitPress, setBandDrawn } from '../hooks/register'
import { MOODS, raster, size } from '../hooks/sprite'

// 테스트에서는 버튼이 할 일을 끝낼 때까지 기다려서 바로 다음 화면을 확인한다
setAwaitPress(true)

const BAND = {
  plugin: 'peekit',
  component: 'AbovePrompt',
  props: {
    hasSurvey: false,
    isCollapsed: false,
    isWorking: false,
    maxRows: 20,
    bodyColumns: 120,
    scroll: { offset: 0, bodyRows: 20 },
    view: {},
  },
} as const

const STATUS = {
  contract: CONTRACT,
  modeScope: 'session',
  name: '가짜 검증 서버 (연습용)',
  mode: 'off',
  verdict: null,
  counts: {},
  savings: { tokens: null, label: '[실험 결과]' },
  actions: [],
  history: [],
  practice: true,
}

const REPLAN = {
  code: 'REPLAN',
  title: '일부만 다시 짤게요',
  line: '계획에 쓰인 조건 하나가 바뀌었어요. 그 부분만 다시 짤게요.',
  details: ['바뀐 정보 12개 중 계획에 쓰인 3개 확인', '다시 계획 일부'],
}

// 가짜 검증 서버 대신 테스트가 답하는 엔진 호출들
function fakeEngine(on: any, state: { status: any }) {
  on('mcp.connect', () => ({ value: { isConnected: true, server: 'plugin:peekit:peekit' } }))
  on('mcp.call', (_: unknown, e: { tool: string; args?: Record<string, unknown> }) => {
    if (e.tool === 'peekit_set_mode') state.status = { ...state.status, mode: e.args?.on ? 'watching' : 'off' }
    if (e.tool === 'peekit_practice') state.status = { ...state.status, mode: 'watching', verdict: REPLAN }
    return { value: { content: [{ type: 'text', text: JSON.stringify(state.status) }], isError: false } }
  })
  on('store.set', () => ({ value: undefined }))
  on('store.get', () => ({ value: undefined }))
  // 1.5초마다 읽기와 깜빡임 타이머는 테스트에서 돌리지 않는다
  on('clock.every', () => new Promise(() => {}))
  on('clock.after', () => new Promise(() => {}))
}

test('피킷 그림 칸 크기는 표정이 바뀌어도 같음', async () => {
  for (const kind of ['big', 'mini'] as const) {
    const want = size(kind)
    for (const mood of MOODS) {
      const r = raster(kind, mood)
      expect(r.columns).toBe(want.columns)
      expect(r.rows).toBe(want.rows)
      expect(r.cells.length % 4).toBe(0)
    }
  }
  expect(size('big', false)).toEqual({ columns: 24, rows: 10 })
  expect(size('mini', false)).toEqual({ columns: 14, rows: 6 })
})

test('검증 서버 상태 해석: 모르는 값은 버리고 기본값을 채움', async () => {
  expect(parseStatus(null)).toBe(null)
  const s = parseStatus({ contract: 1, mode: 'weird', verdict: { code: 'NOPE' }, actions: [{ id: 'a' }], history: 'x' })
  expect(s?.mode).toBe('off')
  expect(s?.verdict).toBe(null)
  expect(s?.actions).toEqual([])
  expect(s?.history).toEqual([])
  const v = parseStatus({ ...STATUS, mode: 'watching', verdict: REPLAN, context: '공고 원문' })
  expect(Object.keys(v ?? {})).not.toContain('context')
  expect(v?.verdict?.code).toBe('REPLAN')
  expect(moodOf({ link: 'on', status: v })).toBe('replan')
  expect(moodOf({ link: 'off', status: null })).toBe('sleep')
})

test('연결 전: 띠에 바로 M2 말풍선 메뉴, 큰 버튼은 연결하기와 사용하기, 피킷은 그림', async $ => {
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /피킷을 연결할까요/ }))?.text).toBe('피킷을 연결할까요?')
  const first = await ui.find({ type: 'Button', key: 'connect' })
  expect(first?.props.hotkey).toBe('1')
  // M2: 큰 버튼 두 개는 연결하기와 사용하기
  expect((await ui.find({ type: 'Button', key: 'use' }))?.props.hotkey).toBe('2')
  // 메뉴가 기본 화면이라 닫기가 없고, 피킷 그림은 누르는 버튼이 아니다
  expect(await ui.find({ type: 'Button', key: 'close' })).toBeFalsy()
  expect(await ui.find({ type: 'Button', key: 'peekit-sprite' })).toBeFalsy()
  expect(await ui.find({ key: 'peekit-sprite' })).toBeTruthy()
  await ui.unmount()
})

test('사용 중에는 메뉴 버튼으로 메뉴를 열고, 닫기로 사용 중 띠로 돌아옴', async ($, on) => {
  const state = { status: { ...STATUS } as any }
  fakeEngine(on, state)
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  await ui.press({ key: 'connect' })
  await ui.press({ key: 'use' })
  expect(await ui.find({ type: 'Button', key: 'decorate' })).toBeFalsy()
  await ui.press({ key: 'menu' })
  expect((await ui.find({ type: 'Text', text: /사용 중이에요/ }))?.text).toBe('사용 중이에요. 무엇을 할까요?')
  await ui.press({ key: 'close' })
  expect(await ui.find({ type: 'Button', key: 'decorate' })).toBeFalsy()
  expect(await ui.find({ type: 'Text', text: /실행하기 직전에 바뀐 것만 확인할게요/ })).toBeTruthy()
  await ui.unmount()
})

test('연결하기: 퀘스트 세 단계가 끝나고, 사용하기로 켬', async ($, on) => {
  const state = { status: { ...STATUS } as any }
  fakeEngine(on, state)
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  await ui.press({ key: 'connect' })
  expect((await ui.find({ type: 'Text', text: /연결됐어요/ }))?.text).toBe('연결됐어요! 이제 사용하기를 눌러 보세요')
  await ui.press({ key: 'use' })
  expect(state.status.mode).toBe('watching')
  expect(await ui.find({ type: 'Text', text: /실행하기 직전에 바뀐 것만 확인할게요/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /^\s*피킷\s*$/ })).toBeTruthy()
  await ui.unmount()
})

test('판정이 오면 띠에 판정 이름과 피킷 대사', async ($, on) => {
  const state = { status: { ...STATUS } as any }
  fakeEngine(on, state)
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  await ui.press({ key: 'connect' })
  await ui.press({ key: 'use' })
  await ui.press({ key: 'menu' })
  await ui.press({ key: 'decorate' })
  await ui.press({ key: 'practice' })
  await ui.press({ key: 'scene-replan' })
  await ui.press({ key: 'close' })
  expect(await ui.find({ type: 'Text', text: /REPLAN/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /그 부분만 다시 짤게요/ })).toBeTruthy()
  await ui.unmount()
})

test('옆 패널: 큰 피킷 칸 그림, 판정, 지난 판정', async ($, on) => {
  const state = { status: { ...STATUS, history: [{ code: 'KEEP', line: '그대로 해도 돼요' }] } as any }
  fakeEngine(on, state)
  on('ui.open', () => ({ value: { isPlaced: true } }))
  const band = await $.ui.mount({ ...BAND, surface: 'terminal' })
  await band.press({ key: 'connect' })
  await band.press({ key: 'use' })
  await band.press({ key: 'menu' })
  await band.press({ key: 'decorate' })
  await band.press({ key: 'practice' })
  await band.press({ key: 'scene-replan' })
  await band.unmount()
  const pane = await $.ui.mount({
    plugin: 'peekit',
    component: 'Pane',
    requestId: 'peekit',
    surface: 'terminal',
    props: { title: '피킷', isFocused: false, bodyColumns: 60, placement: 'dock', scroll: { offset: 0, bodyRows: 30 }, view: {} },
  })
  expect(await pane.find({ type: 'Raster', key: 'peekit-big' })).toBeTruthy()
  expect(await pane.find({ type: 'Text', text: /일부만 다시 짤게요/ })).toBeTruthy()
  expect(await pane.find({ type: 'Text', text: /지난 판정/ })).toBeTruthy()
  expect(await pane.find({ type: 'Text', text: /절약한 토큰: 아직 없어요/ })).toBeTruthy()
  await pane.unmount()
})

test('좁은 터미널에서는 한 줄짜리 띠, 메뉴 버튼으로 열고 닫기로 돌아옴', async $ => {
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal', props: { ...BAND.props, maxRows: 5 } })
  expect(await ui.find({ key: 'peekit-sprite' })).toBeFalsy()
  expect(await ui.find({ type: 'Button', key: 'connect' })).toBeFalsy()
  await ui.press({ key: 'menu' })
  expect(await ui.find({ type: 'Button', key: 'connect' })).toBeTruthy()
  await ui.press({ key: 'close' })
  expect(await ui.find({ type: 'Button', key: 'connect' })).toBeFalsy()
  expect(await ui.find({ type: 'Button', key: 'menu' })).toBeTruthy()
  await ui.unmount()
})


// 원격 화면(VS Code 창)은 말풍선을 그림 한 장으로 그린다. 글은 그림의 alt에 다 담긴다
async function said(ui: any): Promise<string> {
  return (await ui.findAll({ type: 'Svg' })).map((e: any) => e.props.alt).join(' | ')
}

const VS_PANE = {
  plugin: 'peekit',
  component: 'Pane',
  requestId: 'peekit',
  surface: 'vscode',
  props: { title: '피킷', isFocused: false, bodyColumns: 50, placement: 'inline', scroll: { offset: 0, bodyRows: 40 }, view: {} },
} as const

test('띠가 없는 화면: 패널에 SVG 피킷과 말풍선 메뉴', async $ => {
  setBandDrawn(false)
  const pane = await $.ui.mount(VS_PANE)
  expect(await pane.find({ type: 'Svg' })).toBeTruthy()
  expect(await pane.find({ type: 'Raster' })).toBeFalsy()
  expect(await said(pane)).toContain('피킷을 연결할까요?')
  expect(await pane.find({ type: 'Button', key: 'connect' })).toBeTruthy()
  await pane.unmount()
})

// VS Code 창과 데스크톱 앱은 줄 수가 적게 와도 큰 띠: SVG 피킷 + 말풍선 (한 줄짜리 띠가 아님)
for (const surface of ['vscode', 'desktop'] as const) {
  test(`${surface} 띠: SVG 피킷과 M2 말풍선 메뉴가 바로 보임`, async $ => {
    const ui = await $.ui.mount({ ...BAND, surface, props: { ...BAND.props, maxRows: 4, bodyColumns: 40 } })
    expect(await ui.find({ type: 'Svg' })).toBeTruthy()
    expect(await said(ui)).toContain('피킷을 연결할까요?')
    expect(await ui.find({ type: 'Button', key: 'close' })).toBeFalsy()
    // 원격 화면은 그 화면의 버튼: 주 버튼과 보조 버튼만 나눈다
    expect((await ui.find({ type: 'Button', key: 'connect' }))?.props.variant).toBe('primary')
    expect((await ui.find({ type: 'Button', key: 'use' }))?.props.variant).toBe('secondary')
    await ui.unmount()
  })
}

// 오른쪽 위 X: 누르면 피킷 상자를 숨긴다
test('vscode 띠: 오른쪽 위 X로 피킷 상자를 숨김', async ($, on) => {
  on('ui.toast', () => ({ value: undefined }))
  const ui = await $.ui.mount({ ...BAND, surface: 'vscode' })
  expect(await ui.find({ type: 'Button', key: 'hide' })).toBeTruthy()
  await ui.press({ key: 'hide' })
  expect(await ui.find({ type: 'Svg' })).toBeFalsy()
  expect(await ui.find({ type: 'Button', key: 'connect' })).toBeFalsy()
  await ui.unmount()
})

test('실제 서버가 연습을 지원하지 않으면 꾸미기에서 장면 선택을 숨김', async ($, on) => {
  const state = { status: { ...STATUS, practice: false } as any }
  fakeEngine(on, state)
  const ui = await $.ui.mount({ ...BAND, surface: 'vscode' })
  await ui.press({ key: 'connect' })
  await ui.press({ key: 'use' })
  await ui.press({ key: 'menu' })
  await ui.press({ key: 'decorate' })
  expect(await ui.find({ type: 'Button', key: 'practice' })).toBeFalsy()
  await ui.unmount()
})

// 맨 끝에 둔다: 사용자가 누른 연습 화면을 확인한다.
test('연결 실패를 표시하고 직접 선택한 경우에만 미리 보기를 엶 (VS Code 창)', async ($, on) => {
  on('mcp.connect', () => ({ value: { isConnected: false, reason: 'failed' } }))
  on('store.set', () => ({ value: undefined }))
  on('store.get', () => ({ value: undefined }))
  on('clock.every', () => new Promise(() => {}))
  on('clock.after', () => new Promise(() => {}))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  setBandDrawn(false)
  const pane = await $.ui.mount(VS_PANE)
  await pane.press({ key: 'connect' })
  expect(await said(pane)).toContain('피킷 서버를 켜지 못했어요')
  expect(await pane.find({ type: 'Button', key: 'use' })).toBeFalsy()
  await pane.press({ key: 'practice' })
  await pane.press({ key: 'scene-replan' })
  await pane.press({ key: 'close' })
  const bubble = await said(pane)
  expect(bubble).toContain('그 부분만 다시 짤게요')
  // 판정 한 번 = 확인 한 번: 전부 다시 읽기 5,489 대 피킷 98 (모의 실험 평균)
  expect(bubble).toContain('5,391 토큰을 절약했어요!')
  expect(bubble).toContain('+$0.022')
  // 근거 줄(모의 실험, 확인 횟수, 단가)은 화면에 그리지 않는다 (min: 실제 제품처럼)
  expect(bubble).not.toContain('모의 실험')
  expect(bubble).not.toContain('단가')
  // 시연용 절약 현황 화면: 메뉴 -> 절약 현황
  await pane.press({ key: 'menu' })
  await pane.press({ key: 'savings' })
  // 금화 배지와 한도 게이지가 말풍선 그림 한 장 안에 들어 있다
  const pics: string[] = (await pane.findAll({ type: 'Svg' })).map((e: any) => e.props.alt)
  const screen = pics.find(a => a.includes('이번 주 한도')) ?? ''
  expect(screen).toContain('5,391 토큰을 절약했어요! · +$0.022')
  expect(screen).toContain('앞으로 5,391 토큰을 더 쓸 수 있어요')
  expect(screen).toContain('이번 주 한도: 사용량, 절약량, 잔여량')
  expect(screen).not.toContain('만큼')
  expect(screen).not.toContain('칸 길이는 예시')
  expect(screen).not.toContain('모의 실험')
  expect(screen).not.toContain('확인 1번')
  await pane.unmount()
})

test('세션 모델 중계: 자기 세션의 통로 파일로 일감을 받아 세션 모델로 답함', async ($, on) => {
  const home = 'C:/Users/me/AppData/Local'
  const files: Record<string, string> = { [home + '/peekit/channels/sess-1.json']: JSON.stringify({ port: 4321, token: 'tok' }) }
  const fetched: { url: string; init?: any }[] = []
  const asked: any[] = []
  let jobs = [
    { id: 'slow', request: { model: 'haiku', system: 's', prompt: 'slow', schema: { type: 'object' }, maxTokens: 100 } },
    { id: 'j1', request: { model: 'haiku', system: 's', prompt: 'p', schema: { type: 'object' }, maxTokens: 100 } },
  ]
  const clock = mock.clock(on)
  mock.env(on, { LOCALAPPDATA: 'C:\\Users\\me\\AppData\\Local' })
  mock.store(on)
  on('ui.status', () => ({ value: undefined }))
  on('command.register', () => ({ value: { command: 'peekit' } }))
  on('session.start', (_: unknown, e: any) => ({ cwd: e.cwd }))
  on('session.id', () => ({ value: 'sess-1' }))
  // 엔진은 경로를 운영체제 방식으로 바꿔서 넘긴다
  const at = (p: string) => files[p.split(String.fromCharCode(92)).join('/')]
  on('fs.exists', (_: unknown, e: any) => ({ value: at(e.path) !== undefined }))
  on('fs.read', (_: unknown, e: any) => ({ value: at(e.path) ?? '' }))
  on('http.fetch', (_: unknown, e: any) => {
    fetched.push(e)
    if (e.url.endsWith('/llm/job')) {
      const job = jobs.shift()
      return { value: job ? { status: 200, ok: true, headers: {}, text: JSON.stringify(job) } : { status: 204, ok: true, headers: {}, text: '' } }
    }
    return { value: { status: 200, ok: true, headers: {}, text: '{"ok":true}' } }
  })
  on('model.complete', (_: unknown, e: any) => {
    asked.push(e)
    // 오래 걸리는 일감이 있어도 다음 일감을 받아 답한다
    if (e.prompt === 'slow') return new Promise(() => {})
    return { value: { isAnswered: true, text: '{"ok":true}', usage: { input_tokens: 3, output_tokens: 1, cache_read_input_tokens: 0, cache_creation_input_tokens: 0 }, model: 'claude-haiku-5-5', isSchemaApplied: true } as any }
  })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.advance(1000)
  const mine = fetched.filter(f => f.url.startsWith('http://127.0.0.1:4321/'))
  expect(mine[0]?.url).toBe('http://127.0.0.1:4321/llm/job')
  expect(mine[0]?.init?.headers?.Authorization).toBe('Bearer tok')
  expect(asked.map(a => a.prompt)).toEqual(['slow', 'p'])
  expect(asked[1]).toMatchObject({ model: 'haiku', system: 's', prompt: 'p', maxTokens: 100 })
  const answers = mine.filter(f => f.url.endsWith('/llm/answer'))
  expect(answers.length).toBe(1)
  expect(JSON.parse(answers[0]?.init?.body)).toMatchObject({ id: 'j1', result: { isAnswered: true, text: '{"ok":true}' } })
})

// 연결 재시도: 한 번 연결한 적이 있으면(onboarded) 서버가 늦게 떠도 저절로 이어진다
function fakeLateServer(on: any, refuse: number, contract = CONTRACT, modeScope: string | null = 'session', connect?: () => unknown) {
  const clock = mock.clock(on)
  mock.store(on, { settings: { v: 2, skin: 'bubble', tint: 'cream', layout: 'bubble', onboarded: true } })
  const seen = { tries: 0 }
  on('mcp.connect', () => {
    seen.tries++
    if (connect) return connect()
    return { value: seen.tries <= refuse ? { isConnected: false, reason: 'pending' } : { isConnected: true, server: 'plugin:peekit:peekit' } }
  })
  const calls: string[] = []
  on('mcp.call', (_: unknown, e: any) => {
    calls.push(e.tool)
    const body = modeScope === null ? { ...STATUS, contract, modeScope: undefined } : { ...STATUS, contract, modeScope }
    return { value: { content: [{ type: 'text', text: JSON.stringify(body) }], isError: false } }
  })
  on('ui.status', () => ({ value: undefined }))
  on('command.register', () => ({ value: { command: 'peekit' } }))
  on('session.start', (_: unknown, e: any) => ({ cwd: e.cwd }))
  on('session.surfaces', () => ({ value: [] }))
  on('session.id', () => ({ value: 'sess-late' }))
  return { clock, seen, calls }
}

test('연결 재시도: 서버가 늦게 떠도 연결 명령 없이 저절로 연결됨', async ($, on) => {
  const d = fakeLateServer(on, 2)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  expect(d.seen.tries).toBe(1)
  await d.clock.advance(2000)
  expect(d.seen.tries).toBe(2)
  await d.clock.advance(2000)
  expect(d.seen.tries).toBe(3)
  expect(await ui.find({ type: 'Button', key: 'use' })).toBeTruthy()
  // 연결된 뒤에는 더 시도하지 않는다
  await d.clock.advance(20000)
  expect(d.seen.tries).toBe(3)
  await ui.unmount()
})

test('연결 재시도: 약속 번호가 다르면 다시 시도하지 않음', async ($, on) => {
  const d = fakeLateServer(on, 0, CONTRACT + 1)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await d.clock.advance(60000)
  expect(d.seen.tries).toBe(1)
})

test('연결: 세션 범위(modeScope)를 말하지 않는 예전 서버는 적용하지 않고 다시 시도하지 않음', async ($, on) => {
  const d = fakeLateServer(on, 0, CONTRACT, null)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await d.clock.advance(60000)
  expect(d.seen.tries).toBe(1)
  // 적용하지 않아 1.5초마다 상태를 읽지도 않는다
  expect(d.calls.length).toBe(1)
})

test('연결: 연결된 뒤 서버가 예전 버전으로 바뀌면 상태 읽기를 멈추고 다시 시도하지 않음', async ($, on) => {
  let scope: string | undefined = 'session'
  const clock = mock.clock(on)
  mock.store(on, { settings: { v: 2, skin: 'bubble', tint: 'cream', layout: 'bubble', onboarded: true } })
  let connects = 0
  let calls = 0
  on('mcp.connect', () => {
    connects++
    return { value: { isConnected: true, server: 'plugin:peekit:peekit' } }
  })
  on('mcp.call', () => {
    calls++
    return { value: { content: [{ type: 'text', text: JSON.stringify({ ...STATUS, modeScope: scope }) }], isError: false } }
  })
  on('ui.status', () => ({ value: undefined }))
  on('command.register', () => ({ value: { command: 'peekit' } }))
  on('session.start', (_: unknown, e: any) => ({ cwd: e.cwd }))
  on('session.surfaces', () => ({ value: [] }))
  on('session.id', () => ({ value: 'sess-swap' }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  for (let i = 0; i < 50 && calls < 1; i++) await settle()
  expect(connects).toBe(1)
  expect(calls).toBe(1)
  scope = undefined
  await clock.advance(1500)
  expect(calls).toBe(2)
  await clock.advance(60000)
  expect(connects).toBe(1)
  expect(calls).toBe(2)
})

test('연결: 연결하는 사이 세션이 끝나면 늦게 온 연결을 쓰지 않음', async ($, on) => {
  let release: (v: unknown) => void = () => {}
  const d = fakeLateServer(on, 0, CONTRACT, 'session', () => new Promise(done => (release = done)))
  on('session.end', (_: unknown, e: any) => ({ sessionId: e.sessionId }))
  void $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  for (let i = 0; i < 50 && !d.seen.tries; i++) await settle()
  expect(d.seen.tries).toBe(1)
  await $.session.end({ reason: 'prompt_input_exit', sessionId: 'sess-late', resume: { id: 'sess-late' } } as any)
  release({ value: { isConnected: true, server: 'plugin:peekit:peekit' } })
  await settle()
  await d.clock.advance(10000)
  expect(d.calls.length).toBe(0)
})

test('연결 재시도: 세션이 끝나면 다시 시도하지 않음', async ($, on) => {
  const d = fakeLateServer(on, 100)
  on('session.end', (_: unknown, e: any) => ({ sessionId: e.sessionId }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await d.clock.advance(2000)
  expect(d.seen.tries).toBe(2)
  await $.session.end({ reason: 'prompt_input_exit', sessionId: 'sess-late', resume: { id: 'sess-late' } } as any)
  await d.clock.advance(120000)
  expect(d.seen.tries).toBe(2)
})

// 바탕화면 피킷: 브리지 폴더(<LOCALAPPDATA>/peekit/desktop)의 파일과 띄우기 명령을 테스트가 대신 받는다.
// runs에는 띄우기에 쓰는 명령만 남긴다 (브리지 폴더 찾기는 빼고)
function fakeDesk(on: any, files: Record<string, string>, opts: { surfaces?: string[]; platform?: string; psExit?: number } = {}) {
  const clock = mock.clock(on)
  mock.store(on)
  mock.env(on, { LOCALAPPDATA: 'C:\\Users\\me\\AppData\\Local' })
  const surfaces = opts.surfaces ?? ['terminal']
  const runs: string[][] = []
  const toasts: string[] = []
  const writes: string[] = []
  const removes: string[] = []
  const hold: { rename?: Promise<void>; held?: boolean } = {}
  const at = (p: string) => p.split(String.fromCharCode(92)).join('/').replace(/^.*\/peekit\/desktop\//, '')
  on('ui.status', () => ({ value: undefined }))
  on('ui.toast', (_: unknown, e: any) => {
    toasts.push(String(e.text ?? e))
    return { value: undefined }
  })
  on('command.register', () => ({ value: { command: 'peekit' } }))
  on('session.start', (_: unknown, e: any) => ({ cwd: e.cwd }))
  on('session.end', (_: unknown, e: any) => ({ sessionId: e.sessionId }))
  on('session.surfaces', () => ({ value: [...surfaces] }))
  on('session.info', () => ({ value: { platform: opts.platform ?? 'wsl' } }))
  on('session.id', () => ({ value: 'sess-desk' }))
  on('fs.exists', (_: unknown, e: any) => ({ value: files[at(e.path)] !== undefined }))
  on('fs.read', (_: unknown, e: any) => {
    if (e.path.endsWith('plugin.json')) return { value: JSON.stringify({ version: '9.9.9' }) }
    return { value: files[at(e.path)] ?? '' }
  })
  on('fs.write', (_: unknown, e: any) => {
    files[at(e.path)] = e.text
    writes.push(at(e.path))
    return { value: undefined }
  })
  on('fs.rename', async (_: unknown, e: any) => {
    if (hold.rename && at(e.to).startsWith('win.')) {
      hold.held = true
      await hold.rename
    }
    files[at(e.to)] = files[at(e.from)] ?? ''
    delete files[at(e.from)]
    return { value: undefined }
  })
  on('fs.remove', (_: unknown, e: any) => {
    removes.push(at(e.path))
    delete files[at(e.path)]
    return { value: undefined }
  })
  on('process.run', (_: unknown, e: any) => {
    const argv: string[] = [...e.argv]
    if (argv[0] === 'powershell.exe' && argv.at(-1)?.includes('GetFolderPath')) return { value: { exitCode: 0, stdout: 'C:\\Users\\me\\AppData\\Local\r\n', stderr: '' } }
    if (argv[0] === 'wslpath' && argv[1] === '-u') return { value: { exitCode: 0, stdout: '/mnt/c/Users/me/AppData/Local\n', stderr: '' } }
    runs.push(argv)
    if (argv[0] === 'wslpath') return { value: { exitCode: 0, stdout: '\\\\wsl.localhost\\Ubuntu\\home\\me\\peekit\\desktop\\peekit_pet.pyw\n', stderr: '' } }
    return { value: { exitCode: opts.psExit ?? 0, stdout: '', stderr: '' } }
  })
  // 이 창의 창 파일(win.<창 ID>.json)
  const winKey = () => Object.keys(files).find(k => /^win\.[^.]+\.json$/.test(k))
  const win = () => {
    const k = winKey()
    return k ? JSON.parse(files[k] ?? '{}') : undefined
  }
  return { clock, runs, toasts, surfaces, writes, removes, hold, winKey, win, launches: () => runs.filter(r => r[0] === 'powershell.exe') }
}

// 중간에 멈춘 엔진 호출이 다음 차례로 넘어가게 한다
async function settle(): Promise<void> {
  await new Promise(done => (globalThis as any).setTimeout(done, 5))
}

test('바탕화면 피킷: 터미널 세션이 로드되면 저절로 띄움', async ($, on) => {
  const d = fakeDesk(on, {})
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await d.clock.advance(1000)
  expect(d.runs.length).toBeGreaterThan(0)
})

test('바탕화면 피킷: 화면이 없는 실행(claude -p)은 브리지에 쓰지도 띄우지도 않고, VS Code 창이 붙으면 띄움', async ($, on) => {
  const files: Record<string, string> = {}
  const d = fakeDesk(on, files, { surfaces: [] })
  await $.session.start({ cwd: '/', surface: null, isInteractive: false })
  await d.clock.advance(3000)
  expect(d.runs.length).toBe(0)
  expect(d.writes.length).toBe(0)
  d.surfaces.push('vscode')
  await d.clock.advance(1000)
  expect(d.launches().length).toBeGreaterThan(0)
  expect(d.win()?.desk).toBeTruthy()
})

test('바탕화면 피킷: 휴대폰만 붙은 세션은 창 파일을 쓰지 않음', async ($, on) => {
  const files: Record<string, string> = {}
  const d = fakeDesk(on, files, { surfaces: ['mobile'] })
  await $.session.start({ cwd: '/', surface: 'mobile', isInteractive: true })
  await d.clock.advance(2000)
  expect(d.winKey()).toBe(undefined)
})

test('바탕화면 피킷: 창 파일은 임시 파일 뒤 이름 바꾸기로 쓰고, 플러그인 버전과 피킷 스크립트를 적음', async ($, on) => {
  const files: Record<string, string> = {}
  const d = fakeDesk(on, files, { platform: 'windows' })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await d.clock.advance(1000)
  const key = d.winKey() ?? ''
  expect(key).toBe(`win.${d.win()?.desk}.json`)
  expect(d.writes).not.toContain(key)
  expect(d.writes.some(w => w.startsWith(`${key}.`) && w.endsWith('.tmp'))).toBe(true)
  const w = d.win()
  expect(w.at).toBeGreaterThan(0)
  expect(w.plugin.version).toBe('9.9.9')
  expect(w.plugin.script).toContain('desktop\\peekit_pet.pyw')
  expect(Object.keys(files).filter(k => k.endsWith('.tmp'))).toEqual([])
  // 다른 창의 상태 파일(state.json)은 더 쓰지 않는다
  expect(files['state.json']).toBe(undefined)
})

test('바탕화면 피킷: 화면이 모두 떨어지면 창 파일을 한 번 지우고, 다시 붙으면 다시 씀', async ($, on) => {
  const files: Record<string, string> = {}
  const d = fakeDesk(on, files, { platform: 'windows' })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await d.clock.advance(1000)
  const key = d.winKey()
  expect(key).toBeTruthy()
  d.surfaces.length = 0
  await d.clock.advance(3000)
  expect(d.winKey()).toBe(undefined)
  expect(d.removes.filter(r => r === key).length).toBe(1)
  d.surfaces.push('terminal')
  await d.clock.advance(1000)
  expect(d.winKey()).toBe(key)
})

test('바탕화면 피킷: 세션이 끝나면 창 파일을 지우고, /clear는 그대로', async ($, on) => {
  const files: Record<string, string> = {}
  const d = fakeDesk(on, files, { platform: 'windows' })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await d.clock.advance(1000)
  await $.session.end({ reason: 'clear', sessionId: 'sess-desk', resume: { id: 'sess-desk' } } as any)
  expect(d.winKey()).toBeTruthy()
  await $.session.end({ reason: 'prompt_input_exit', sessionId: 'sess-desk', resume: { id: 'sess-desk' } } as any)
  expect(d.winKey()).toBe(undefined)
  // 타이머도 멈춰서 다시 쓰지 않는다
  await d.clock.advance(3000)
  expect(d.winKey()).toBe(undefined)
})

test('바탕화면 피킷: 다시 불러온 직후 끝나도 창 ID가 같고 창 파일을 지움', async ($, on) => {
  const files: Record<string, string> = {}
  const d = fakeDesk(on, files, { platform: 'wsl' })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await d.clock.advance(1000)
  const key = d.winKey()
  expect(key).toBeTruthy()
  const runs = d.runs.length
  // 다시 불러오기: session.start가 다시 오고 세션 상태는 남는다
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await d.clock.advance(1000)
  expect(d.winKey()).toBe(key)
  await $.session.end({ reason: 'prompt_input_exit', sessionId: 'sess-desk', resume: { id: 'sess-desk' } } as any)
  expect(d.winKey()).toBe(undefined)
  // 끝낼 때 브리지를 새로 찾지 않는다 (wslpath, PowerShell을 부르지 않는다)
  expect(d.runs.length).toBe(runs)
})

test('바탕화면 피킷: 끝낼 때 쓰는 중이던 틱은 쓴 뒤 스스로 창 파일을 지움', async ($, on) => {
  const files: Record<string, string> = {}
  const d = fakeDesk(on, files, { platform: 'windows' })
  let release: () => void = () => {}
  d.hold.rename = new Promise<void>(done => (release = done))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  void d.clock.advance(1000)
  for (let i = 0; i < 50 && !d.hold.held; i++) await settle()
  expect(d.hold.held).toBe(true)
  await $.session.end({ reason: 'prompt_input_exit', sessionId: 'sess-desk', resume: { id: 'sess-desk' } } as any)
  d.hold.rename = undefined
  release()
  await settle()
  expect(d.winKey()).toBe(undefined)
})

test('바탕화면 피킷: 그림은 피킷이 고른 짝만 쓰고, 부탁은 짝에게 온 것만 한 번 처리하고 다시 불러와도 기억함', async ($, on) => {
  const files: Record<string, string> = {}
  const d = fakeDesk(on, files, { platform: 'windows' })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await d.clock.advance(1000)
  const desk = d.win()?.desk
  expect(files['sprites.json']).toBe(undefined)
  const now = () => d.clock.now()
  files['pet.json'] = JSON.stringify({ at: now(), pid: 7, owner: 'other' })
  files['request.json'] = JSON.stringify({ id: 'r0', owner: 'other', action: 'stop', at: now() })
  await d.clock.advance(1000)
  expect(files['sprites.json']).toBe(undefined)
  expect(d.win()?.handled).toBe('')
  files['pet.json'] = JSON.stringify({ at: now(), pid: 7, owner: desk })
  files['request.json'] = JSON.stringify({ id: 'r1', owner: desk, action: 'stop', at: now() })
  await d.clock.advance(1000)
  expect(JSON.parse(files['sprites.json'] ?? '{}').moods).toBeTruthy()
  expect(d.win()?.handled).toBe('r1')
  // 다시 불러와도 처리한 부탁을 기억한다
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  files['pet.json'] = JSON.stringify({ at: now(), pid: 7, owner: desk })
  await d.clock.advance(1000)
  expect(d.win()?.handled).toBe('r1')
  // 2분이 지난 부탁은 처리하지 않는다
  files['request.json'] = JSON.stringify({ id: 'r2', owner: desk, action: 'stop', at: now() - 130000 })
  files['pet.json'] = JSON.stringify({ at: now(), pid: 7, owner: desk })
  await d.clock.advance(1000)
  expect(d.win()?.handled).toBe('r1')
})

test('바탕화면 피킷: 피킷 파일을 읽지 못한 틱에서는 띄우지 않음', async ($, on) => {
  const files: Record<string, string> = { 'pet.json': '{' }
  const d = fakeDesk(on, files, { platform: 'windows' })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await d.clock.advance(3000)
  expect(d.launches().length).toBe(0)
  delete files['pet.json']
  await d.clock.advance(1000)
  expect(d.launches().length).toBe(1)
})

test('바탕화면 피킷: 비정상으로 끝나면 1분 간격으로 세 번까지 다시 띄움', async ($, on) => {
  const files: Record<string, string> = {}
  const d = fakeDesk(on, files, { platform: 'windows' })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await d.clock.advance(1000)
  expect(d.launches().length).toBe(1)
  // 저절로 띄운 것은 --auto를 붙인다
  expect(d.launches()[0]?.at(-1)).toContain("'--auto'")
  // 피킷이 뜨지 않았다(또는 죽었다): 1분 안에는 다시 띄우지 않는다
  await d.clock.advance(30000)
  expect(d.launches().length).toBe(1)
  await d.clock.advance(30000)
  expect(d.launches().length).toBe(2)
  await d.clock.advance(300000)
  expect(d.launches().length).toBe(3)
})

test('바탕화면 피킷: 떠 있는 동안에는 띄우지 않고, 이번만 닫기 뒤에는 이 세션에서 다시 띄우지 않음', async ($, on) => {
  const files: Record<string, string> = {}
  const d = fakeDesk(on, files, { platform: 'windows' })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const beat = async () => {
    files['pet.json'] = JSON.stringify({ at: d.clock.now(), pid: 7 })
  }
  await beat()
  await d.clock.advance(1000)
  expect(d.launches().length).toBe(0)
  await beat()
  files['pet.json'] = JSON.stringify({ at: d.clock.now(), pid: 7, closed: true })
  await d.clock.advance(180000)
  expect(d.launches().length).toBe(0)
})

test('바탕화면 피킷: 이 세션이 시작되기 전에 이번만 닫았으면 띄움', async ($, on) => {
  const files: Record<string, string> = {}
  const d = fakeDesk(on, files, { platform: 'windows' })
  await d.clock.advance(10000)
  files['pet.json'] = JSON.stringify({ at: 1, pid: 7, closed: true })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await d.clock.advance(1000)
  expect(d.launches().length).toBe(1)
})

test('바탕화면 피킷: 꺼 두었으면(pet_off.json) 로드돼도 안 띄움, 꾸미기에서 다시 켜면 띄움', async ($, on) => {
  const files: Record<string, string> = { 'pet_off.json': JSON.stringify({ off: true }) }
  const d = fakeDesk(on, files)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await d.clock.advance(2000)
  expect(d.launches().length).toBe(0)
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  await ui.press({ key: 'decorate' })
  expect(await ui.find({ type: 'Text', text: /바탕화면 자동 띄우기 끔/ })).toBeTruthy()
  await ui.press({ key: 'desk-auto' })
  expect(JSON.parse(files['pet_off.json'] ?? '{}').off).toBe(false)
  expect(d.launches().length).toBeGreaterThan(0)
  // 사람이 켜서 띄운 것은 --auto가 없다
  expect(d.launches()[0]?.at(-1)).not.toContain('--auto')
  expect(await ui.find({ type: 'Text', text: /바탕화면 자동 띄우기 켬/ })).toBeTruthy()
  // 다시 끄면 피킷 창의 피킷 끄기와 같은 표시를 남긴다
  await ui.press({ key: 'desk-auto' })
  expect(JSON.parse(files['pet_off.json'] ?? '{}').off).toBe(true)
  expect(d.toasts.join(' ')).toContain('저절로 뜨지 않아요')
  await ui.unmount()
})

test('바탕화면 피킷 띄우기 명령: 윈도우 쪽 uvw(없으면 숨긴 uv)로, 프로젝트 환경 없이 uv 관리 파이썬', async () => {
  const cmd = startCommand("C:\\Users\\O'Neil\\my plugin\\desktop\\peekit_pet.pyw")
  expect(cmd).toContain("'run', '--no-project', '--managed-python', '--gui-script'")
  // 경로의 작은따옴표는 두 번, 빈칸은 큰따옴표로 감싼다
  expect(cmd).toContain(`'"C:\\Users\\O''Neil\\my plugin\\desktop\\peekit_pet.pyw"'`)
  expect(cmd).toContain('Start-Process uvw -ArgumentList $a')
  expect(cmd).toContain('Start-Process uv -ArgumentList $a -WindowStyle Hidden')
  expect(cmd).toContain('exit 3')
  expect(cmd).not.toContain('--auto')
  expect(startCommand('C:\\p.pyw', true)).toContain(`'"C:\\p.pyw"', '--auto')`)
})

test('바탕화면 피킷: WSL은 경로를 윈도우 경로로 바꿔 윈도우 쪽 uv로 띄움', async ($, on) => {
  const d = fakeDesk(on, {}, { platform: 'wsl' })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await d.clock.advance(1000)
  expect(d.runs[0]?.[0]).toBe('wslpath')
  expect(d.runs[1]?.[0]).toBe('powershell.exe')
  // WSL도 Windows 쪽 사용자 상태 폴더의 같은 브리지를 쓴다
  expect(d.writes.some(w => w.startsWith('win.'))).toBe(true)
  expect(d.runs[1]?.at(-1)).toContain('\\\\wsl.localhost\\Ubuntu\\home\\me\\peekit\\desktop\\peekit_pet.pyw')
})

test('바탕화면 피킷: 네이티브 윈도우는 wslpath 없이 바로 띄우고, uv가 없으면 알려 줌', async ($, on) => {
  const d = fakeDesk(on, { 'pet_off.json': JSON.stringify({ off: true }) }, { platform: 'windows', psExit: 3 })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  await ui.press({ key: 'decorate' })
  await d.clock.advance(1000)
  await ui.press({ key: 'desk-auto' })
  expect(d.runs.map(r => r[0])).toEqual(['powershell.exe'])
  expect(d.runs[0]?.at(-1)).toContain('desktop\\peekit_pet.pyw')
  expect(d.toasts.join(' ')).toContain('Windows에 uv가 있어야 해요')
  await ui.unmount()
})

test('바탕화면 피킷: Windows와 WSL이 아니면 띄우지 않고 알려 줌', async ($, on) => {
  const d = fakeDesk(on, { 'pet_off.json': JSON.stringify({ off: true }) }, { platform: 'macos' })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  await ui.press({ key: 'decorate' })
  await d.clock.advance(1000)
  await ui.press({ key: 'desk-auto' })
  expect(d.runs.length).toBe(0)
  expect(d.toasts.join(' ')).toContain('Windows와 WSL에서만')
  await ui.unmount()
})

// 모델 설정: 피킷 프로세스의 로컬 통로(/panel/*)를 테스트가 대신 답한다 (키의 값은 서버도 돌려주지 않는다)
function fakeModelServer(on: any) {
  const rows: any[] = [
    { id: 'claude-session', label: 'Claude Code 세션 모델', kind: 'session', model: 'haiku', note: '키가 필요 없습니다.' },
    { id: 'anthropic', label: 'Anthropic API', kind: 'api', model: 'claude-haiku-5-5', base_url: '', key: 'env' },
    { id: 'openai', label: 'OpenAI 호환 API', kind: 'api', model: '', base_url: '', key: null },
    { id: 'claude-cli', label: 'Claude CLI', kind: 'cli', model: 'haiku', installed: true },
    { id: 'codex-cli', label: 'Codex CLI', kind: 'cli', model: '', installed: true, note: '토큰을 많이 써요' },
    { id: 'agy-cli', label: 'Antigravity CLI', kind: 'cli', model: '', installed: false },
  ]
  const s = { provider: null as string | null, calls: [] as any[], toasts: [] as string[], auth: [] as string[] }
  const view = () => ({ provider: s.provider, origin: s.provider ? 'file' : 'none', providers: rows, keys_file: 'C:\\state\\peekit\\.env', error: null })
  const reply = (v: unknown) => ({ value: { status: 200, ok: true, headers: {}, text: JSON.stringify(v) } })
  on('session.id', () => ({ value: 'sess-9' }))
  on('env.get', (_: unknown, e: any) => ({ value: e.name === 'LOCALAPPDATA' ? 'C:\\state' : undefined }))
  on('fs.exists', (_: unknown, e: any) => ({ value: /channels[\\/]sess-9\.json$/.test(e.path) }))
  on('fs.read', (_: unknown, e: any) => ({ value: /channels[\\/]sess-9\.json$/.test(e.path) ? '{"port":5555,"token":"t9"}' : '' }))
  on('http.fetch', (_: unknown, e: { url: string; init?: any }) => {
    const route = e.url.replace('http://127.0.0.1:5555/panel/', '')
    const a = e.init?.body ? JSON.parse(e.init.body) : {}
    s.calls.push({ route, args: a })
    s.auth.push(e.init?.headers?.Authorization)
    const row = rows.find(r => r.id === (a.provider ?? s.provider))
    if (route === 'save') {
      s.provider = a.provider
      if (a.model !== undefined) row.model = a.model
      if (a.base_url !== undefined) row.base_url = a.base_url
    }
    if (route === 'models') {
      const lists: Record<string, string[]> = { 'claude-session': ['haiku', 'sonnet', 'opus', 'fable'], anthropic: ['claude-haiku-5-5', 'claude-sonnet-5-5'], 'claude-cli': ['haiku', 'sonnet', 'opus'] }
      return reply(lists[a.provider] ? { provider: a.provider, models: lists[a.provider] } : { provider: a.provider, models: [], error: '키가 없어 모델 목록을 가져올 수 없음' })
    }
    if (route === 'test') return reply({ ok: true, ms: 2300, model: row?.model })
    return reply(view())
  })
  on('ui.toast', (_: unknown, e: { text: string }) => {
    s.toasts.push(e.text)
    return { value: undefined }
  })
  on('store.set', () => ({ value: undefined }))
  on('store.get', () => ({ value: undefined }))
  on('clock.every', () => new Promise(() => {}))
  on('clock.after', () => new Promise(() => {}))
  return s
}

// 입력칸은 저장할 때마다 key가 바뀌어 비워진다. 안내 글(placeholder)로 찾는다
async function inputKey(ui: any, hint: RegExp): Promise<string> {
  const found = (await ui.findAll({ type: 'Input' })).find((e: any) => hint.test(String(e.props.placeholder)))
  if (!found) throw new Error(`입력칸 없음: ${hint}`)
  return found.key
}

for (const surface of ['terminal', 'vscode'] as const) {
  test(`모델 설정 (${surface}): 기본값 없이 제공자와 모델을 직접 고르고, 키는 입력받지 않음`, async ($, on) => {
    const s = fakeModelServer(on)
    const ui = await $.ui.mount({ ...BAND, surface })
    await ui.press({ key: 'model' })
    expect(await ui.find({ type: 'Text', text: /피킷이 계획을 읽을 때 쓰는 모델/ })).toBeTruthy()
    expect((await ui.find({ type: 'Select', key: 'model-provider' }))?.props.value).toBeUndefined()
    expect(await ui.find({ type: 'Text', text: /아직 고르지 않았어요/ })).toBeTruthy()
    expect(s.auth.every(a => a === 'Bearer t9')).toBe(true)

    // 설치되지 않은 CLI는 고를 수 없다
    await ui.select({ key: 'model-provider', value: 'agy-cli' })
    expect(s.provider).toBe(null)
    expect(s.toasts.join(' ')).toContain('설치되지 않아서')

    // 세션 모델을 고르면 별칭 목록이 나오고, 목록에서 모델을 고른다
    await ui.select({ key: 'model-provider', value: 'claude-session' })
    expect(s.provider).toBe('claude-session')
    expect(await ui.find({ type: 'Text', text: /아직 고르지 않았어요/ })).toBeFalsy()
    const names = await ui.find({ type: 'Select', key: 'model-name' })
    expect((names?.props.options as any[]).map(o => o.value)).toEqual(['haiku', 'sonnet', 'opus', 'fable'])
    await ui.select({ key: 'model-name', value: 'sonnet' })
    expect(s.calls.at(-1)).toEqual({ route: 'save', args: { provider: 'claude-session', model: 'sonnet' } })

    // OpenAI 호환 API: 목록이 없으면 이유와 직접 입력, 주소 입력칸, 키는 파일 위치만 안내
    await ui.select({ key: 'model-provider', value: 'openai' })
    expect(await ui.find({ type: 'Text', text: /키가 없어 모델 목록/ })).toBeTruthy()
    expect(await ui.find({ type: 'Text', text: /키: 없음/ })).toBeTruthy()
    expect(await ui.find({ type: 'Text', text: /OPENAI_API_KEY=\.\.\./ })).toBeTruthy()
    await ui.input({ key: await inputKey(ui, /목록에 없는 모델 이름/), text: 'my-model' })
    expect(s.calls.at(-1)).toEqual({ route: 'save', args: { provider: 'openai', model: 'my-model' } })
    await ui.input({ key: await inputKey(ui, /비우면 기본 주소/), text: 'https://proxy.example/v1' })
    expect(s.calls.find(c => c.args?.base_url)?.args).toEqual({ provider: 'openai', base_url: 'https://proxy.example/v1' })
    expect((await ui.findAll({ type: 'Input' })).length).toBe(2)

    await ui.select({ key: 'model-provider', value: 'anthropic' })
    expect(await ui.find({ type: 'Text', text: /키: 환경변수/ })).toBeTruthy()
    await ui.press({ key: 'model-test' })
    expect(await ui.find({ type: 'Text', text: /연결됐어요/ })).toBeTruthy()
    await ui.press({ key: 'close' })
    expect(await ui.find({ type: 'Select', key: 'model-provider' })).toBeFalsy()
    await ui.unmount()
  })
}
