import { expect, mock, test } from 'claude-code/testing'

import { CONTRACT, moodOf, parseStatus } from '../hooks/contract'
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

test('연결 전: 잠든 피킷과 피킷 부르기 버튼', async $ => {
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /저를 누르면 메뉴가 열려요/ }))?.text).toBe('저를 누르면 메뉴가 열려요')
  expect(await ui.find({ type: 'Button', key: 'call' })).toBeTruthy()
  expect(await ui.find({ type: 'Button', key: 'peekit-sprite' })).toBeTruthy()
  await ui.unmount()
})

test('피킷을 누르면 M2 말풍선 메뉴, 큰 버튼은 연결하기와 사용하기', async $ => {
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  await ui.press({ key: 'peekit-sprite' })
  expect((await ui.find({ type: 'Text', text: /피킷을 연결할까요/ }))?.text).toBe('피킷을 연결할까요?')
  const first = await ui.find({ type: 'Button', key: 'connect' })
  expect(first?.props.hotkey).toBe('1')
  // M2: 큰 버튼 두 개는 연결하기와 사용하기
  expect((await ui.find({ type: 'Button', key: 'use' }))?.props.hotkey).toBe('2')
  expect(await ui.find({ type: 'Button', key: 'close' })).toBeTruthy()
  await ui.unmount()
})

test('연결하기: 퀘스트 세 단계가 끝나고, 사용하기로 켬', async ($, on) => {
  const state = { status: { ...STATUS } as any }
  fakeEngine(on, state)
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  await ui.press({ key: 'peekit-sprite' })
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
  await ui.press({ key: 'peekit-sprite' })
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
  await band.press({ key: 'peekit-sprite' })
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

test('좁은 터미널에서는 한 줄짜리 띠', async $ => {
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal', props: { ...BAND.props, maxRows: 5 } })
  expect(await ui.find({ type: 'Button', key: 'peekit-sprite' })).toBeFalsy()
  expect(await ui.find({ type: 'Button', key: 'call' })).toBeTruthy()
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

test('띠가 없는 화면: 패널에 SVG 피킷과 말풍선, 누르면 메뉴', async $ => {
  setBandDrawn(false)
  const pane = await $.ui.mount(VS_PANE)
  expect(await pane.find({ type: 'Svg' })).toBeTruthy()
  expect(await pane.find({ type: 'Raster' })).toBeFalsy()
  expect(await said(pane)).toContain('피킷 부르기를 누르면 메뉴가 열려요')
  await pane.press({ key: 'call' })
  expect(await said(pane)).toContain('피킷을 연결할까요?')
  await pane.unmount()
})

// VS Code 창과 데스크톱 앱은 줄 수가 적게 와도 큰 띠: SVG 피킷 + 말풍선 (한 줄짜리 띠가 아님)
for (const surface of ['vscode', 'desktop'] as const) {
  test(`${surface} 띠: SVG 피킷과 말풍선, 누르면 M2 메뉴`, async $ => {
    const ui = await $.ui.mount({ ...BAND, surface, props: { ...BAND.props, maxRows: 4, bodyColumns: 40 } })
    expect(await ui.find({ type: 'Svg' })).toBeTruthy()
    expect(await said(ui)).toContain('피킷 부르기를 누르면 메뉴가 열려요')
    await ui.press({ key: 'call' })
    expect(await said(ui)).toContain('피킷을 연결할까요?')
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
  expect(await ui.find({ type: 'Button', key: 'call' })).toBeFalsy()
  await ui.unmount()
})

test('실제 서버가 연습을 지원하지 않으면 꾸미기에서 장면 선택을 숨김', async ($, on) => {
  const state = { status: { ...STATUS, practice: false } as any }
  fakeEngine(on, state)
  const ui = await $.ui.mount({ ...BAND, surface: 'vscode' })
  await ui.press({ key: 'call' })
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
  await pane.press({ key: 'call' })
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
  let jobs = [{ id: 'j1', request: { model: 'haiku', system: 's', prompt: 'p', schema: { type: 'object' }, maxTokens: 100 } }]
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
    return { value: { isAnswered: true, text: '{"ok":true}', usage: { input_tokens: 3, output_tokens: 1, cache_read_input_tokens: 0, cache_creation_input_tokens: 0 }, model: 'claude-haiku-5-5', isSchemaApplied: true } as any }
  })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.advance(1000)
  const mine = fetched.filter(f => f.url.startsWith('http://127.0.0.1:4321/'))
  expect(mine.map(f => f.url)).toEqual(['http://127.0.0.1:4321/llm/job', 'http://127.0.0.1:4321/llm/answer'])
  expect(mine[0]?.init?.headers?.Authorization).toBe('Bearer tok')
  expect(asked[0]).toMatchObject({ model: 'haiku', system: 's', prompt: 'p', maxTokens: 100 })
  expect(JSON.parse(mine[1]?.init?.body)).toMatchObject({ id: 'j1', result: { isAnswered: true, text: '{"ok":true}' } })
})
