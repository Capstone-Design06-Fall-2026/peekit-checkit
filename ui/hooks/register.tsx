// 피킷 UI. 검증 서버(MCP)가 무엇이든 CONTRACT.md 약속대로 상태만 주면 그린다.
//  - 입력창 위 띠: 피킷 그림 + 말풍선 메뉴(M2, 버튼은 M6 모양) / 사용 중엔 고른 입력창 디자인
//  - 입력창 아래 힌트 줄, 오른쪽 모드 표시, 상태 줄 한 줄
//  - 검증 서버 도구 줄 아래 판정 카드, 옆 패널(큰 피킷과 기록)
//  - 원격 화면(VS Code 창, 데스크톱 앱)은 띠를 늘 크게 그리고 피킷은 SVG로 그린다. 띠가 없는 화면에서는 띠 화면을 패널에 그린다
//  - 연결 실패를 표시하고, 사용자가 미리 보기를 열 때만 연습 데이터를 쓴다
// 엔진 규칙: $는 이 파일 맨 위에 선언한 함수에만 넘긴다.

import { atom, read, update } from 'claude-code'
import type { Register } from 'claude-code'

import type { Card, CoreView, Panel, QuestStep, Settings, UiState } from '../types'
import { CONTRACT, TONE, TOOLS, isActive, isCoreTool, moodOf, parseStatus, toolText } from './contract'
import { T } from './copy'
import { mockCall, mockReset } from './mock'
import { SKINS, animated, skinById } from './skins'
import type { Skin } from './skins'
import type { Kind, Mood } from './sprite'
import { MOODS, TINT_IDS, TINT_NAMES, raster, runsOf, segments, svg } from './sprite'

const SERVER = 'peekit'
const PANE = 'peekit'
const INK = '#3a1810'
const PAPER = '#fffaf3'
const SOFT = '#efe2cf'
const MUTED = '#7a6555'
const RED = '#b3311f'
const POLL_MS = 1500
const BLINK_MS = 650
const AUTO_PANE_MS = 2500
// 하얀 말풍선: 하얀 바탕, 검은 글씨, 버건디 버튼
const WHITE = '#ffffff'
const BLACK = '#1f1f1f'
const BURGUNDY = '#800020'
const GREY = '#6b6b6b'
const DESK_MS = 1000
// 아낀 토큰 막대: 전부 다시 읽기(파랑), 피킷 확인(버건디). 색약 구분과 대비 검사 통과
const FULL_COLOR = '#4a86c8'
const PEEK_COLOR = '#b03050'
// T2 한도 게이지: 피킷이 쓴 만큼(버건디), 아낀 만큼(금색 줄무늬). 색약 구분 검사 통과, 금색은 글자를 바로 붙여 대비를 보충
const GAUGE_USED = '#b03050'
const GAUGE_SAVED = '#d9a514'
// T1 코인 팡: 금화와 아낀 달러 배지
const COIN = '#f2c230'
const COIN_EDGE = '#b8860b'
const BADGE_BG = '#3b2a20'
const BADGE_FG = '#ffe08a'
// 캔버스 Savings 보드 색: 카드 크림, 테두리 갈색, 안쪽 베이지, 쓴 만큼 회갈색, 아낀 만큼 노란 줄무늬
const CARD = '#fffaf3'
const CARD_INK = '#3b2a20'
const T2_USED = '#8f7d6c'
const T2_SAVED = '#f2c230'
const T2_SAVED_LIGHT = '#ffe08a'
const T2_SAVED_TEXT = '#8a6d00'

const uiAtom = atom({ plugin: 'peekit', key: 'ui' } as const, { menu: false, panel: 'none', quest: [], blink: false } as UiState)
const coreAtom = atom({ plugin: 'peekit', key: 'core' } as const, { link: 'off', status: null } as CoreView)
const setAtom = atom(
  { plugin: 'peekit', key: 'settings' } as const,
  { v: 2, skin: 'bubble', tint: 'cream', layout: 'bubble', onboarded: false } as Settings,
)
const cardAtom = atom({ plugin: 'peekit', key: 'cards' } as const, {} as Record<string, Card>)
const limitAtom = atom({ plugin: 'peekit', key: 'limits' } as const, '' as string)

// 모듈 변수는 다시 불러올 때 처음으로 돌아간다. 다시 불러오면 session.start가 다시 연결한다
let server: string | undefined
let poll: { cancel(): void } | undefined
let tick: { cancel(): void } | undefined
let last = ''
let polling = false
// 오프라인 장면 미리 보기를 직접 열었을 때만 사용한다.
let mock = false
// 입력창 위 띠가 그려졌는지. 띠가 없는 화면에서는 같은 화면을 패널에 띄운다
let bandDrawn = false
let autoOpen: { cancel(): void } | undefined

type Tone = { fg?: string; soft: string }
type Item = { key: string; label: string; hotkey: string }

// 버튼은 바로 끝낸다. 할 일을 기다리게 하면 그동안 누른 숫자가 입력창으로 샌다(2.1.322 터미널에서 확인).
// 테스트만 setAwaitPress(true)로 버튼이 할 일을 기다리게 한다.
let awaitPress = false
// 이 창에서 버튼을 눌렀거나 프롬프트를 보냈는지 (바탕화면 피킷은 마지막으로 쓴 창과 짝을 이룬다)
let touched = false

function press(run: () => unknown): unknown {
  touched = true
  const job = Promise.resolve().then(run)
  return awaitPress ? job : undefined
}

export function setAwaitPress(on: boolean): void {
  awaitPress = on
}

// 테스트에서 띠가 없는 화면을 흉내 낼 때 쓴다
export function setBandDrawn(on: boolean): void {
  bandDrawn = on
}


const PAPER_TONE: Tone = { fg: BLACK, soft: SOFT }

// 상태 값은 JSON이어야 하므로 undefined 칸을 지운다
function clean<V>(v: V): V {
  return JSON.parse(JSON.stringify(v)) as V
}

function comma(n: number): string {
  return String(Math.round(n)).replace(/\B(?=(\d{3})+(?!\d))/g, ',')
}

function usdText(usd: number): string {
  return usd < 1 ? usd.toFixed(3) : usd.toFixed(2)
}

function errText(err: unknown): string {
  return err instanceof Error ? err.message : String(err)
}

function pickSettings(raw: unknown, base: Settings): Settings {
  const r = (raw && typeof raw === 'object' ? raw : {}) as Record<string, unknown>
  // 판 2 전에 저장한 설정은 디자인만 새 기본(하얀 말풍선)으로 바꾼다
  const kept = r.v === 2
  return {
    v: 2,
    skin: kept && typeof r.skin === 'string' && SKINS.some(s => s.id === r.skin) ? r.skin : base.skin,
    tint: typeof r.tint === 'string' && TINT_IDS.includes(r.tint) ? r.tint : base.tint,
    layout: r.layout === 'list' ? 'list' : 'bubble',
    onboarded: r.onboarded === true,
  }
}

function lineOf(core: CoreView): string {
  if (core.link === 'connecting') return T.line.connecting
  if (core.link === 'error') return T.line.error
  if (core.link !== 'on' || !core.status) return T.line.sleep
  const s = core.status
  if (s.mode === 'off') return T.line.idle
  if (s.verdict) return s.verdict.line || s.verdict.title
  return s.mode === 'checking' ? T.line.checking : T.line.watching
}

// ---------- 상태 줄 ----------
function pushStatus($: any, core: CoreView): void {
  const s = core.status
  if (core.link === 'connecting') return $.ui.status(T.status.connecting)
  if (core.link === 'error') return $.ui.status(T.status.error)
  if (core.link !== 'on' || !s) return $.ui.status(T.status.off)
  if (s.verdict) {
    const saved = s.savings.tokens ? `  ·  ${T.save.short(comma(s.savings.tokens))}` : ''
    return $.ui.status(`${s.verdict.code}  ${s.verdict.title}${saved}`)
  }
  if (s.mode === 'checking') return $.ui.status(`${T.status.checking}`)
  if (s.mode === 'watching') return $.ui.status(`${T.status.watching}`)
  return $.ui.status(`${T.status.resting}`)
}

// ---------- 검증 서버와 주고받기 ----------
async function callTool($: any, tool: string, args?: Record<string, unknown>): Promise<string> {
  if (mock) return mockCall(tool, args)
  if (!server) throw new Error(T.err.notConnected)
  const result = await $.mcp.call(server, tool, args)
  const text = toolText(result)
  if (result?.isError) throw new Error(text || T.err.tool)
  return text
}

async function apply($: any, text: string): Promise<void> {
  last = text
  let raw: unknown = null
  try {
    raw = JSON.parse(text)
  } catch {
    raw = null
  }
  const status = parseStatus(raw)
  await update($, coreAtom, () => clean({ link: 'on', status } as CoreView))
  pushStatus($, await read($, coreAtom))
  if (status?.message) $.ui.toast(status.message)
}

async function refresh($: any): Promise<void> {
  if ((!server && !mock) || polling) return
  polling = true
  try {
    const text = await callTool($, TOOLS.status)
    if (text !== last) await apply($, text)
  } catch (err) {
    last = ''
    await update($, coreAtom, () => clean({ link: 'error', status: null, error: errText(err) } as CoreView))
    pushStatus($, await read($, coreAtom))
  } finally {
    polling = false
  }
}

async function setUi($: any, fn: (u: UiState) => UiState): Promise<void> {
  await update($, uiAtom, u => clean(fn(u)))
}

async function setPanel($: any, panel: Panel): Promise<void> {
  await setUi($, u => ({ ...u, menu: false, panel, hidden: false }))
}

/** 오른쪽 위 X: 피킷 상자를 숨긴다 */
async function hideBand($: any): Promise<void> {
  await setUi($, u => ({ ...u, menu: false, panel: 'none', hidden: true }))
  $.ui.toast(T.cmd.hidden)
}

async function closeAll($: any): Promise<void> {
  await setUi($, u => ({ ...u, menu: false, panel: 'none' }))
}

async function toggleMenu($: any): Promise<void> {
  await setUi($, u => ({ ...u, menu: !u.menu, panel: 'none' }))
}

async function openMenu($: any): Promise<void> {
  await setUi($, u => ({ ...u, menu: true, panel: 'none', hidden: false }))
}

async function setQuest($: any, id: string, state: QuestStep['state'], note?: string): Promise<void> {
  await setUi($, u => ({
    ...u,
    quest: u.quest.map(q => (q.id === id ? { id: q.id, label: q.label, state, note } : q)),
  }))
}

async function changeSettings($: any, fn: (s: Settings) => Settings): Promise<void> {
  await update($, setAtom, s => clean(fn(s)))
  await $.store.set('settings', await read($, setAtom))
}

function startPolling($: any): void {
  poll?.cancel()
  poll = $.clock.every(POLL_MS, () => {
    void refresh($)
  })
}

/** 연결 퀘스트: 검증 서버 찾기 -> 상태 받아 오기 -> 약속 확인하기 */
async function connect($: any, quiet = false): Promise<boolean> {
  const steps: QuestStep[] = [
    { id: 'find', label: T.quest.find, state: 'doing' },
    { id: 'status', label: T.quest.status, state: 'todo' },
    { id: 'contract', label: T.quest.contract, state: 'todo' },
  ]
  if (!quiet) await setUi($, u => ({ ...u, menu: false, panel: 'quest', quest: steps }))
  await update($, coreAtom, c => clean({ ...c, link: 'connecting' }))
  pushStatus($, await read($, coreAtom))

  let found: any
  try {
    found = await $.mcp.connect(SERVER)
  } catch {
    found = undefined
  }
  mock = false
  if (!found?.isConnected) {
    server = undefined
    poll?.cancel()
    const reason = T.quest.refused(found?.reason)
    await setQuest($, 'find', 'fail', reason)
    await update($, coreAtom, () => clean({ link: 'error', status: null, error: reason } as CoreView))
    pushStatus($, await read($, coreAtom))
    return false
  }
  server = found.server
  await setQuest($, 'find', 'done')
  await setQuest($, 'status', 'doing')

  let text = ''
  try {
    text = await callTool($, TOOLS.status)
  } catch (err) {
    await setQuest($, 'status', 'fail', errText(err))
    await update($, coreAtom, c => clean({ ...c, link: 'error', error: errText(err) }))
    pushStatus($, await read($, coreAtom))
    return false
  }
  await setQuest($, 'status', 'done')
  await apply($, text)

  const got = (await read($, coreAtom)).status?.contract
  const ok = got === CONTRACT
  await setQuest($, 'contract', ok ? 'done' : 'fail', ok ? undefined : T.quest.badContract(got, CONTRACT))
  if (!ok) {
    poll?.cancel()
    server = undefined
    await update($, coreAtom, () => clean({ link: 'error', status: null, error: T.quest.badContract(got, CONTRACT) } as CoreView))
    return false
  }
  startPolling($)
  await changeSettings($, s => ({ ...s, onboarded: true }))
  return ok
}

async function toggleUse($: any): Promise<void> {
  let core = await read($, coreAtom)
  if (core.link !== 'on') {
    if (!(await connect($))) return
    core = await read($, coreAtom)
  }
  try {
    await apply($, await callTool($, TOOLS.setMode, { on: !isActive(core) }))
  } catch (err) {
    $.ui.toast(errText(err))
  }
  await closeAll($)
}

async function runAction($: any, id: string): Promise<void> {
  try {
    await apply($, await callTool($, TOOLS.action, { id }))
  } catch (err) {
    $.ui.toast(errText(err))
  }
}

async function openPractice($: any): Promise<string> {
  const core = await read($, coreAtom)
  if (core.link === 'on' && !core.status?.practice) {
    return '현재 검증 서버는 실제 지원서 자료를 사용해요'
  }
  if (core.link !== 'on') {
    mockReset()
    mock = true
    server = undefined
    await apply($, mockCall(TOOLS.status))
  }
  await setPanel($, 'practice')
  return T.cmd.practice
}

async function practice($: any, scene: string): Promise<void> {
  try {
    await apply($, await callTool($, TOOLS.practice, { scene }))
  } catch (err) {
    $.ui.toast(errText(err))
  }
}

async function showPane($: any): Promise<void> {
  await $.ui.open({ id: PANE, title: T.pane.title, focus: true })
}

async function openPane($: any): Promise<void> {
  await closeAll($)
  await showPane($)
}

// 띠가 그려지지 않는 화면(VS Code 창)에서는 켜자마자 패널을 연다. 터미널은 띠가 먼저 그려져서 열지 않는다
async function autoPane($: any): Promise<void> {
  autoOpen = undefined
  if (bandDrawn) return
  try {
    await $.ui.open({ id: PANE, title: T.pane.title })
  } catch {
    // 화면이 없는 실행(claude -p)에는 열 곳이 없다
  }
}

async function cycleSkin($: any, step: number): Promise<void> {
  await changeSettings($, s => {
    const i = SKINS.findIndex(k => k.id === s.skin)
    return { ...s, skin: SKINS[(i + step + SKINS.length) % SKINS.length].id }
  })
}

async function cycleTint($: any): Promise<void> {
  await changeSettings($, s => ({ ...s, tint: TINT_IDS[(TINT_IDS.indexOf(s.tint) + 1) % TINT_IDS.length] }))
}

async function toggleLayout($: any): Promise<void> {
  await changeSettings($, s => ({ ...s, layout: s.layout === 'list' ? 'bubble' : 'list' }))
}

// 사용 중 띠만 깜빡인다. 메뉴나 패널이 열려 있으면 다시 그리지 않는다
async function blinkTick($: any): Promise<void> {
  if (!isActive(await read($, coreAtom))) return
  const u = await read($, uiAtom)
  if (u.menu || u.panel !== 'none') return
  if (!animated(skinById((await read($, setAtom)).skin))) return
  await setUi($, x => ({ ...x, blink: !x.blink }))
}

/** 메뉴 버튼 하나를 이름으로 실행 */
async function pressItem($: any, key: string): Promise<void> {
  if (key === 'connect') await connect($)
  else if (key === 'use') await toggleUse($)
  else if (key === 'pane') await openPane($)
  else if (key === 'decorate') await setPanel($, 'decorate')
  else if (key === 'help') await setPanel($, 'help')
  else if (key === 'practice') await openPractice($)
  else if (key === 'savings') await setPanel($, 'savings')
  else if (key === 'desk') {
    await closeAll($)
    $.ui.toast(await openDesk($))
  } else await closeAll($)
}

function menuItems(core: CoreView): Item[] {
  const linked = core.link === 'on'
  const items: { key: string; label: string }[] = []
  // 큰 버튼 두 개. 연결 전에는 연결하기와 사용하기 (사용하기를 먼저 누르면 연결부터 한다)
  if (!linked) {
    items.push({ key: 'connect', label: T.btn.connect })
    items.push({ key: 'use', label: T.btn.use })
  } else {
    items.push({ key: 'use', label: isActive(core) ? T.btn.stop : T.btn.use })
    // 바탕화면 피킷이 이미 떠 있으면 띄우기 버튼은 숨긴다 (꺼 둔 뒤 다시 띄울 때만 보임)
    if (!deskAlive) items.push({ key: 'desk', label: T.btn.desk })
  }
  if (linked) items.push({ key: 'savings', label: T.btn.savings })
  items.push({ key: 'decorate', label: T.btn.decorate })
  items.push({ key: 'help', label: T.btn.help })
  if (!linked && !deskAlive) items.push({ key: 'desk', label: T.btn.desk })
  const numbered: Item[] = items.map((it, i) => ({ ...it, hotkey: String(i + 1) }))
  numbered.push({ key: 'close', label: T.btn.close, hotkey: '0' })
  return numbered
}

// ---------- 그리기 부품 ----------
// 그 화면의 부품 표 + 원격 화면(VS Code 창, 데스크톱 앱)인지
function elements($: any, e: any): any {
  const k: any = $.ui.resolve(e)
  return { Box: k.Box, Text: k.Text, Button: k.Button, Svg: k.Svg, Raster: k.Raster, remote: e.surface !== 'terminal' }
}

/** 원격 화면 버튼: 버튼 색은 그 화면이 정한다. 주 버튼과 보조 버튼만 나누고 나머지는 흐리게 */
function remoteButton(els: any, key: string, hotkey: string, label: string, style: string, run: () => unknown): any {
  const { Button } = els
  const p: Record<string, unknown> = {}
  if (style === 'primary' || style === 'secondary') p.variant = style
  else p.dimColor = true
  return (
    <Button key={key} hotkey={hotkey} label={label} {...p} onPress={() => press(run)}>
      {label}
    </Button>
  )
}

/** 하얀 말풍선 버튼: 주 버튼은 버건디로 채운 칸, 보조는 버건디 테두리 칸, 나머지는 회색 글자 */
function m2(els: any, key: string, hotkey: string, label: string, style: string, run: () => unknown): any {
  const { Box, Button, Text } = els
  if (els.remote) return remoteButton(els, key, hotkey, label, style, run)
  if (style === 'primary' || style === 'secondary') {
    const filled = style === 'primary'
    return (
      <Box borderStyle="round" borderColor={BURGUNDY} backgroundColor={filled ? BURGUNDY : WHITE} paddingX={1} minWidth={14}>
        <Button key={key} hotkey={hotkey} plain label={label} onPress={() => press(run)}>
          <Text color={filled ? WHITE : BURGUNDY} bold>{label}</Text>
        </Button>
      </Box>
    )
  }
  return (
    <Button key={key} hotkey={hotkey} plain label={label} onPress={() => press(run)}>
      <Text color={GREY}>{label}</Text>
    </Button>
  )
}

/** 말풍선 꼬리: 오른쪽의 피킷을 가리킨다. 원격 화면은 하얀 세모 그림, 터미널은 말풍선과 같은 흰색 ▶ */
function tail(els: any): any {
  const { Box, Text } = els
  if (els.remote && els.Svg) {
    const src =
      '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 18 22" width="18" height="22">' +
      `<path d="M0 3 L17 15 L0 19 Z" fill="${WHITE}" stroke="${BLACK}" stroke-width="2" stroke-linejoin="round"/>` +
      `<rect x="0" y="4" width="2" height="14" fill="${WHITE}"/></svg>`
    return (
      <Box marginBottom={2} marginLeft={-1}>
        <els.Svg source={src} alt="말풍선 꼬리" width={18} height={22} />
      </Box>
    )
  }
  return (
    <Box paddingBottom={1}>
      <Text color={WHITE} bold>▶</Text>
    </Box>
  )
}

function spriteKids(els: any, kind: Kind, mood: Mood, tint: string): any[] {
  const { Text } = els
  const kids: any[] = []
  segments(kind, mood, { tint }).forEach((row, i) => {
    if (i > 0) kids.push('\n')
    for (const seg of row) {
      if (!seg.color && !seg.bg) {
        kids.push(seg.text)
        continue
      }
      const p: Record<string, string> = {}
      if (seg.color) p.color = seg.color
      if (seg.bg) p.backgroundColor = seg.bg
      kids.push(<Text {...p}>{seg.text}</Text>)
    }
  })
  return kids
}

/** M6 모양 버튼 (입력창 디자인 안의 버튼): 주 버튼은 빨간 칸, 보조는 대괄호 칸, 나머지는 글자만. 원격 화면은 그 화면의 버튼 */
function m6(els: any, key: string, hotkey: string, label: string, style: string, run: () => unknown, tone: Tone): any {
  const { Button, Text } = els
  if (els.remote) return remoteButton(els, key, hotkey, label, style, run)
  const fg = tone.fg ? { color: tone.fg } : {}
  let face: any
  if (style === 'primary') {
    face = <Text color="#ffffff" backgroundColor={RED} bold>{` ${label} `}</Text>
  } else if (style === 'secondary') {
    const bg = tone.soft === 'default' ? {} : { backgroundColor: tone.soft }
    face = <Text {...fg} {...bg}>{`[ ${label} ]`}</Text>
  } else {
    face = <Text {...fg}>{label}</Text>
  }
  return (
    <Button key={key} hotkey={hotkey} plain label={label} onPress={() => press(run)}>
      {face}
    </Button>
  )
}

function say(els: any, text: string, more: Record<string, unknown> = {}, tone: Tone = PAPER_TONE): any {
  const { Text } = els
  const fg = tone.fg ? { color: tone.fg } : {}
  return <Text {...fg} {...more}>{text}</Text>
}

/** 말풍선: 하얀 바탕, 검은 글씨, 둥근 테두리. VS Code 같은 원격 화면에서는 띠 폭을 다 쓰고 안쪽 여백도 넉넉히 */
function bubble(els: any, rows: any[]): any {
  const { Box } = els
  const p: Record<string, unknown> = { flexDirection: 'column', borderStyle: 'round', borderColor: BLACK, backgroundColor: WHITE, paddingX: 1 }
  if (els.remote) Object.assign(p, { paddingX: 2, paddingY: 1, gap: 1, flexGrow: 1 })
  return <Box {...p}>{rows}</Box>
}

/** M2 말풍선 메뉴: 큰 버튼 두 개(채운 버튼, 테두리 버튼) + 나머지는 작은 글자 버튼 */
function menuBubble(els: any, $: any, core: CoreView): any {
  const { Box } = els
  const linked = core.link === 'on'
  const title = !linked ? T.menuTitle.off : isActive(core) ? T.menuTitle.on : T.menuTitle.idle
  const items = menuItems(core)
  const btn = (it: Item, style: string) => m2(els, it.key, it.hotkey, it.label, style, () => pressItem($, it.key))
  const top = items.slice(0, 2).map((it, i) => btn(it, i === 0 ? 'primary' : 'secondary'))
  const rest = items.slice(2).map(it => btn(it, 'plain'))
  return bubble(els, [
    say(els, title, { bold: true, size: 'heading' }),
    <Box flexDirection="row" gap={1}>{top}</Box>,
    <Box flexDirection="row" gap={2} flexWrap="wrap">{rest}</Box>,
  ])
}

/** M1 RPG 명령창 (꾸미기에서 메뉴 모양을 목록으로 바꾸면) */
function menuList(els: any, $: any, core: CoreView): any {
  const { Box, Button, Text } = els
  const items = menuItems(core)
  return (
    <Box flexDirection="column" borderStyle="double" borderColor="#fffaf0" backgroundColor="#262b66" paddingX={1}>
      <Text color="#ffe08a" bold>{T.menuList.title}</Text>
      {items.map((it, i) =>
        els.remote ? (
          remoteButton(els, it.key, it.hotkey, it.label, i === 0 ? 'primary' : 'plain', () => pressItem($, it.key))
        ) : (
          <Button key={it.key} hotkey={it.hotkey} plain label={it.label} onPress={() => press(() => pressItem($, it.key))}>
            <Text color="#fffaf0" bold={i === 0}>{`${i === 0 ? '▸ ' : '  '}${it.label}`}</Text>
          </Button>
        ),
      )}
    </Box>
  )
}

function idleBubble(els: any, $: any, core: CoreView): any {
  const { Box } = els
  return bubble(els, [
    say(els, lineOf(core)),
    <Box flexDirection="row">{m2(els, 'call', '1', T.btn.call, 'secondary', () => toggleMenu($))}</Box>,
  ])
}

function questBox(els: any, $: any, ui: UiState): any {
  const { Box, Text } = els
  const rows: any[] = [say(els, T.quest.title, { bold: true, size: 'heading' })]
  for (const q of ui.quest) {
    const mark = q.state === 'done' ? '✓' : q.state === 'doing' ? '…' : q.state === 'fail' ? '✗' : '-'
    const color = q.state === 'done' ? '#23734a' : q.state === 'fail' ? RED : q.state === 'doing' ? '#a55d0c' : MUTED
    rows.push(
      <Box flexDirection="row" gap={1}>
        <Text color={color} bold>{mark}</Text>
        {say(els, q.label)}
        {q.note ? <Text color={MUTED}>{q.note}</Text> : null}
      </Box>,
    )
  }
  const done = ui.quest.length > 0 && ui.quest.every(q => q.state === 'done')
  const failed = ui.quest.some(q => q.state === 'fail')
  if (done) rows.push(say(els, T.quest.done))
  const btns: any[] = []
  if (done) btns.push(m2(els, 'use', '1', T.btn.use, 'primary', () => toggleUse($)))
  if (failed) btns.push(m2(els, 'retry', '1', T.btn.reconnect, 'primary', () => connect($)))
  if (failed) btns.push(m2(els, 'practice', '2', T.btn.preview, 'plain', () => openPractice($)))
  btns.push(m2(els, 'close', '0', T.btn.close, done || failed ? 'secondary' : 'plain', () => closeAll($)))
  rows.push(<Box flexDirection="row" gap={1}>{btns}</Box>)
  return bubble(els, rows)
}

function skinPreview(els: any, sk: Skin): any {
  const { Box, Text } = els
  if (!sk.border) return <Text color={sk.markColor}>{`${sk.mark ?? ''} ${sk.name}`}</Text>
  const p: Record<string, unknown> = { borderStyle: sk.border, borderColor: sk.color, paddingX: 1 }
  if (sk.bg) p.backgroundColor = sk.bg
  return (
    <Box {...p}>
      <Text color={sk.chipFg} backgroundColor={sk.chipBg} bold>{` ${sk.chip || sk.name} `}</Text>
    </Box>
  )
}

function decorateBox(els: any, $: any, s: Settings, core: CoreView): any {
  const { Box } = els
  const sk = skinById(s.skin)
  return bubble(els, [
    say(els, T.decorate.title, { bold: true, size: 'heading' }),
    <Box flexDirection="row" gap={2} alignItems="center">
      {say(els, `${T.decorate.skin} ${SKINS.indexOf(sk) + 1}/${SKINS.length} ${sk.name}`)}
      {skinPreview(els, sk)}
    </Box>,
    say(els, `${T.decorate.tint} ${TINT_NAMES[s.tint]}   ${T.decorate.layout} ${s.layout === 'list' ? T.decorate.list : T.decorate.bubble}`),
    <Box flexDirection="row" gap={1}>
      {m2(els, 'skin-prev', '1', T.btn.prev, 'secondary', () => cycleSkin($, -1))}
      {m2(els, 'skin-next', '2', T.btn.next, 'primary', () => cycleSkin($, 1))}
    </Box>,
    <Box flexDirection="row" gap={2} flexWrap="wrap">
      {m2(els, 'tint', '3', T.btn.tint, 'plain', () => cycleTint($))}
      {m2(els, 'layout', '4', T.btn.layout, 'plain', () => toggleLayout($))}
      {(core.link !== 'on' || core.status?.practice) && m2(els, 'practice', '5', T.btn.preview, 'plain', () => openPractice($))}
      {m2(els, 'done', '0', T.btn.done, 'plain', () => closeAll($))}
    </Box>,
  ])
}

function helpBox(els: any, $: any): any {
  const { Box } = els
  return bubble(els, [
    say(els, T.help.title, { bold: true, size: 'heading' }),
    ...T.help.lines.map(l => say(els, l)),
    <Box flexDirection="row">{m2(els, 'close', '0', T.btn.close, 'secondary', () => closeAll($))}</Box>,
  ])
}

function practiceBox(els: any, $: any): any {
  const { Box } = els
  const scenes = T.practice.scenes
  // 판정 네 가지는 테두리 버튼, 확인 중과 지우기와 닫기는 작은 글자 버튼
  const big = scenes
    .slice(0, 4)
    .map((p, i) => m2(els, `scene-${p.scene}`, String(i + 1), p.label, 'secondary', () => practice($, p.scene)))
  const small = scenes
    .slice(4)
    .map((p, i) => m2(els, `scene-${p.scene}`, String(i + 5), p.label, 'plain', () => practice($, p.scene)))
  small.push(m2(els, 'close', '0', T.btn.close, 'plain', () => closeAll($)))
  return bubble(els, [
    say(els, T.practice.title, { bold: true, size: 'heading' }),
    say(els, T.practice.note),
    <Box flexDirection="row" gap={1} flexWrap="wrap">{big}</Box>,
    <Box flexDirection="row" gap={2} flexWrap="wrap">{small}</Box>,
  ])
}

/** 아낀 토큰: 큰 글씨 + 막대 두 개(전부 다시 읽기 대 피킷 확인) + 근거 한 줄 */
function savingsBlock(els: any, st: any, tone: Tone): any[] {
  const sv = st.savings
  const checks = sv.checks ?? 0
  if (!checks || sv.tokens === null) return [say(els, T.save.empty, { dimColor: true }, tone)]
  const rows: any[] = [
    say(els, T.save.hero(comma(sv.tokens)), { bold: true, size: 'heading' }, tone),
    say(els, T.save.more(comma(sv.tokens), sv.usd !== undefined ? usdText(sv.usd) : ''), {}, tone),
  ]
  const full = sv.full ?? 0
  if (sv.usd !== undefined) rows.splice(0, 0, coinLine(els, usdText(sv.usd)))
  if (full > 0) rows.push(gaugeText(els, sv.peek ?? 0, sv.tokens, tone))
  return rows
}

/** T1 코인 팡 (터미널): 금화 세 개 + 아낀 달러 배지 */
function coinLine(els: any, usd: string): any {
  const { Box, Text } = els
  return (
    <Box flexDirection="row" gap={1}>
      <Text color={COIN}>{'● ● ●'}</Text>
      <Text color={BADGE_FG} backgroundColor={BADGE_BG} bold>{` ${T.save.coin(usd)} `}</Text>
    </Box>
  )
}

/** T2 한도 게이지 (터미널): 한 칸 가득 = 피킷 없이 전부 다시 읽었다면 쓸 토큰 */
function gaugeText(els: any, used: number, saved: number, tone: Tone): any {
  const { Box, Text } = els
  const wide = 32
  const total = used + saved
  const uw = total ? Math.max(1, Math.round((wide * used) / total)) : 0
  const pct = total ? Math.round((saved / total) * 1000) / 10 : 0
  return (
    <Box flexDirection="column">
      {say(els, T.save.gaugeTitle, {}, tone)}
      <Box flexDirection="row">
        <Text color={BLACK}>▕</Text>
        <Text color={GAUGE_USED}>{'█'.repeat(uw)}</Text>
        <Text color={GAUGE_SAVED}>{'▒'.repeat(wide - uw)}</Text>
        <Text color={BLACK}>▏</Text>
      </Box>
      <Box flexDirection="row" gap={2}>
        <Text color={GAUGE_USED}>■</Text>
        {say(els, T.save.gaugeUsed(comma(used)), {}, tone)}
        <Text color={GAUGE_SAVED}>■</Text>
        {say(els, T.save.gaugeSaved(comma(saved), String(pct)), {}, tone)}
      </Box>
      {say(els, T.save.gaugeNote, { dimColor: true }, tone)}
    </Box>
  )
}

// ---------- 원격 화면 말풍선: SVG 한 장 ----------
// VS Code 창은 상자 간격과 글꼴을 마음대로 못 정해서, 말풍선(꼬리, 글자, 아낀 토큰 막대)은 그림 한 장으로 그리고
// 누르는 버튼만 그 아래에 그 화면의 버튼으로 둔다. 글꼴은 주아체(윈도우에 깔려 있으면), 없으면 맑은 고딕.
type SvgRow =
  | { k: 'chips'; chips: { text: string; bg: string }[]; title?: string }
  | { k: 'title'; text: string }
  | { k: 'text'; text: string; dim?: boolean }
  | { k: 'hero'; text: string; amount?: string }
  | { k: 'check'; mark: string; color: string; text: string; note?: string }
  | { k: 'caption'; text: string }
  | { k: 'limit'; used: number; saved: number }
type RemoteBtn = { key: string; hotkey: string; label: string; style: string; run: () => unknown }

const SVG_FONT = "Jua, 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif"
const BUBBLE_W = 420
const BUBBLE_PAD = 20
// 위아래 여백. VS Code 띠는 12줄(약 220px)보다 높으면 스크롤이 생겨서 좁게 잡는다
const PAD_Y = 14
const TAIL_W = 27
// 픽셀 말풍선 한 칸 크기(px)
const PIXEL = 3
// 말풍선 테두리: 어두운 VS Code 바탕에서도 보이는 연한 회갈색
const BUBBLE_EDGE = '#cfc6ba'

function esc(s: string): string {
  return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
}

/** 글자 폭 어림 (한글 한 자는 글자 크기만큼, 영문과 숫자는 절반쯤) */
function textWidth(s: string, size: number): number {
  let w = 0
  for (const ch of s) {
    const c = ch.codePointAt(0) ?? 0
    // 주아체 실측(Edge로 그려 잼): 한글 한 자 약 0.81em, 띄어쓰기 0.3em. 조금 넉넉하게 잡는다
    w += c >= 0x1100 ? size * 0.86 : ch === ' ' ? size * 0.32 : size * 0.52
  }
  return w
}

function wrapText(s: string, size: number, max: number): string[] {
  const out: string[] = []
  let line = ''
  for (const word of s.split(' ')) {
    const next = line ? `${line} ${word}` : word
    if (line && textWidth(next, size) > max) {
      out.push(line)
      line = word
    } else line = next
  }
  if (line) out.push(line)
  return out
}

function svgText(x: number, y: number, s: string, size: number, fill: string, bold = false): string {
  const w = bold ? ' font-weight="700"' : ''
  return `<text x="${x}" y="${y}" font-family="${SVG_FONT}" font-size="${size}"${w} fill="${fill}">${esc(s)}</text>`
}

/** 말풍선 그림: 픽셀 하얀 말풍선 + 오른쪽 ▶ 꼬리 + 줄들. pet이 있으면 같은 그림 오른쪽에 피킷(coins면 머리 위에 금화).
 * alt에는 글자를 다 담는다 */
function bubbleSvg(rows: SvgRow[], pet?: { mood: Mood; tint: string; coins?: boolean }): { source: string; width: number; height: number; alt: string } {
  const inner = BUBBLE_W - BUBBLE_PAD * 2
  const x0 = BUBBLE_PAD
  const body: string[] = []
  const alt: string[] = []
  let y = PAD_Y - 2
  const lines = (s: string, size: number, step: number, fill: string, bold = false) => {
    for (const ln of wrapText(s, size, inner)) {
      y += step
      body.push(svgText(x0, y, ln, size, fill, bold))
    }
    alt.push(s)
  }
  for (const r of rows) {
    if (r.k === 'chips') {
      let x = x0
      for (const c of r.chips) {
        const w = Math.round(textWidth(c.text, 13) + 18)
        body.push(`<rect x="${x}" y="${y + 4}" width="${w}" height="24" rx="12" fill="${c.bg}"/>`)
        body.push(svgText(x + 9, y + 21, c.text, 13, WHITE))
        alt.push(c.text)
        x += w + 6
      }
      if (r.title) {
        body.push(svgText(x + 4, y + 22, r.title, 17, BLACK, true))
        alt.push(r.title)
      }
      y += 32
    } else if (r.k === 'title') {
      lines(r.text, 18, 26, BLACK, true)
      y += 4
    } else if (r.k === 'text') {
      lines(r.text, 15, 23, r.dim ? GREY : BLACK)
    } else if (r.k === 'hero') {
      // 큰 글씨 + 말풍선 안 오른쪽 끝에 금화와 아낀 달러 배지
      const bw = r.amount ? Math.round(textWidth(r.amount, 16) + 22) : 0
      const room = r.amount ? inner - bw - 38 : inner
      const top = y + 2
      for (const ln of wrapText(r.text, 19, room)) {
        y += 28
        body.push(svgText(x0, y, ln, 19, BLACK, true))
      }
      alt.push(r.text)
      if (r.amount) {
        const bx = x0 + inner - bw
        const by = top + 6
        body.push(pillSvg(bx, by, bw, 28, BADGE_BG))
        body.push(svgTextAt(bx + bw / 2, by + 20, r.amount, 16, BADGE_FG, 'middle', true))
        body.push(coinSvg(bx - 30, by + 3, 22, 0))
        alt.push(r.amount)
      }
      y += 6
    } else if (r.k === 'check') {
      y += 24
      body.push(svgText(x0, y, r.mark, 16, r.color))
      body.push(svgText(x0 + 22, y, r.text, 15, BLACK))
      if (r.note) body.push(svgText(x0 + 30 + textWidth(r.text, 15), y, r.note, 13, GREY))
      alt.push(`${r.mark} ${r.text}${r.note ? ` ${r.note}` : ''}`)
    } else if (r.k === 'caption') {
      y += 2
      lines(r.text, 12, 19, GREY)
    } else if (r.k === 'limit') {
      // 이번 주 한도 게이지 (캔버스 T2 모양): 사용량, 절약량(금색 줄무늬), 잔여량. 칸 길이는 시안 그대로 예시(화면에는 안 적음, min 요청)
      y += 12
      const label = T.save.t2Title
      // 맑은 고딕 굵은 글씨는 주아체보다 넓어서 넉넉하게 잡는다
      const lw = Math.round(textWidth(label, 13) * 1.2) + 12
      const gx = x0 + lw + 3
      const gw = inner - lw - 6
      const gh = 18
      const uw = Math.round((gw * r.used) / 100)
      const sw = Math.round((gw * r.saved) / 100)
      body.push(svgText(x0, y + 14, label, 13, CARD_INK, true))
      body.push(
        `<g shape-rendering="crispEdges"><rect x="${gx}" y="${y}" width="${gw}" height="${gh}" fill="${CARD}"/>` +
          `<rect x="${gx}" y="${y}" width="${uw}" height="${gh}" fill="${T2_USED}"/>` +
          `<rect x="${gx + uw}" y="${y}" width="${sw}" height="${gh}" fill="url(#pkgold)"/>` +
          `${pixBorder(gx - 3, y - 3, gw + 6, gh + 6, 3, CARD_INK)}</g>`,
      )
      y += gh + 17
      // 이름은 그 칸 아래 가운데 (캔버스 T2처럼). 글꼴 폭이 달라도 서로 안 겹친다
      body.push(svgTextAt(gx + uw / 2, y, T.save.t2Used, 12, CARD_INK, 'middle'))
      body.push(svgTextAt(gx + uw + sw / 2, y, T.save.t2Saved, 12, T2_SAVED_TEXT, 'middle', true))
      body.push(svgTextAt(gx + uw + sw + (gw - uw - sw) / 2, y, T.save.t2Left, 12, CARD_INK, 'middle'))
      y += 4
      alt.push(`${T.save.t2Title}: ${T.save.t2Used}, ${T.save.t2Saved}, ${T.save.t2Left}`)
    }
  }
  // 픽셀 말풍선: 칸(PIXEL px)으로 모양을 정하고, 바깥과 닿는 칸은 연한 테두리(어두운 바탕에서도 보임), 안쪽은 하얀 칸.
  // 오른쪽 아래쯤에 ▶ 꼬리(1, 2, 3, 4, 3, 2, 1칸)를 단다
  const P = PIXEL
  const wu = Math.ceil(BUBBLE_W / P)
  const hu = Math.max(20, Math.ceil((y + PAD_Y) / P))
  const tl = 4
  const tc = Math.max(5, hu - 9)
  const inside = (x: number, yy: number): boolean => {
    if (x < 0 || yy < 0 || yy >= hu) return false
    if (x < wu) {
      const notch = (a: number, b: number) => (a === 0 && b < 2) || (a === 1 && b === 0)
      return !(notch(yy, x) || notch(yy, wu - 1 - x) || notch(hu - 1 - yy, x) || notch(hu - 1 - yy, wu - 1 - x))
    }
    const d = Math.abs(yy - tc)
    return d <= 3 && x - wu < tl - d
  }
  const cells: string[] = []
  for (let yy = 0; yy < hu; yy++) {
    let x = 0
    while (x < wu + tl) {
      if (!inside(x, yy)) {
        x++
        continue
      }
      const edge = (cx: number) => !inside(cx - 1, yy) || !inside(cx + 1, yy) || !inside(cx, yy - 1) || !inside(cx, yy + 1)
      const kind = edge(x)
      let n = 1
      while (inside(x + n, yy) && edge(x + n) === kind) n++
      cells.push(`<rect x="${x * P}" y="${yy * P}" width="${n * P}" height="${P}" fill="${kind ? BUBBLE_EDGE : WHITE}"/>`)
      x += n
    }
  }
  let width = (wu + tl) * P
  let height = hu * P
  let petSvg = ''
  if (pet) {
    const sp = spritePart('big', pet.mood, pet.tint, 0, 0, 3)
    const px = width + 10
    // 꼬리가 피킷 몸 가운데를 가리키고, 말풍선이 피킷보다 크면 피킷 발이 말풍선 아래 선에 맞게
    const py = Math.max(pet.coins ? 26 : 0, Math.min(tc * P - 20, height - sp.hgt))
    let coins = ''
    if (pet.coins) {
      const mid = px + (sp.x0 + sp.x1) / 2
      for (let i = 0; i < 3; i++) coins += coinSvg(Math.round(mid - 8 + (i - 1) * 24), py - (i === 1 ? 26 : 20), 16, i * 0.3)
    }
    petSvg = `<g transform="translate(${px} ${py})">${sp.svg}</g>${coins}`
    width = px + sp.w
    height = Math.max(height, py + sp.hgt)
    alt.push(T.pane.alt)
  }
  // 아래 버튼 줄과 띄우는 칸 (VS Code 상자 간격은 한 줄 높이라 너무 넓어서 그림 안에 둔다)
  height += 6
  const source =
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${width} ${height}" width="${width}" height="${height}" shape-rendering="crispEdges">` +
    `<defs><pattern id="pkgold" width="8" height="8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">` +
    `<rect width="4" height="8" fill="${T2_SAVED}"/><rect x="4" width="4" height="8" fill="${T2_SAVED_LIGHT}"/></pattern></defs>` +
    `${cells.join('')}${petSvg}<g shape-rendering="auto">${body.join('')}</g></svg>`
  return { source, width, height, alt: alt.join(' · ') }
}

/** 캔버스식 픽셀 테두리: 네 변만 칠하고 모서리 칸은 비운다 (box-shadow 네 방향과 같은 모양) */
function pixBorder(x: number, y: number, w: number, hgt: number, b: number, color: string): string {
  return (
    `<rect x="${x + b}" y="${y}" width="${w - 2 * b}" height="${b}" fill="${color}"/>` +
    `<rect x="${x + b}" y="${y + hgt - b}" width="${w - 2 * b}" height="${b}" fill="${color}"/>` +
    `<rect x="${x}" y="${y + b}" width="${b}" height="${hgt - 2 * b}" fill="${color}"/>` +
    `<rect x="${x + w - b}" y="${y + b}" width="${b}" height="${hgt - 2 * b}" fill="${color}"/>`
  )
}

function svgTextAt(x: number, y: number, s: string, size: number, fill: string, anchor: string, bold = false): string {
  const w = bold ? ' font-weight="700"' : ''
  return `<text x="${x}" y="${y}" text-anchor="${anchor}" font-family="${SVG_FONT}" font-size="${size}"${w} fill="${fill}">${esc(s)}</text>`
}

/** 피킷 칸 그림을 SVG 조각으로 (말풍선 그림 안에 넣을 때) */
function spritePart(kind: Kind, mood: Mood, tint: string, x: number, y: number, scale: number): { svg: string; w: number; hgt: number; x0: number; x1: number } {
  const { cols, rows, runs } = runsOf(kind, mood, { tint })
  const svg = runs.map(([cx, cy, n, c]) => `<rect x="${x + cx * scale}" y="${y + cy * scale}" width="${n * scale}" height="${scale}" fill="${c}"/>`).join('')
  // 그림이 실제로 칠해진 가로 범위 (금화를 머리 위 가운데에 놓을 때)
  const x0 = Math.min(...runs.map(r => r[0])) * scale
  const x1 = Math.max(...runs.map(r => r[0] + r[2])) * scale
  return { svg, w: cols * scale, hgt: rows * scale, x0, x1 }
}

/** 픽셀 금화 (팔각형, 진한 금색 테두리, 가운데 세로 홈). delay가 있으면 그 시각부터 통통 튄다 */
function coinSvg(cx: number, cy: number, s: number, delay?: number): string {
  const o = (k: number) => {
    const z = s - 2 * k
    const p = (u: number, v: number) => `${Math.round(cx + k + z * u)},${Math.round(cy + k + z * v)}`
    return [p(0.3, 0), p(0.7, 0), p(1, 0.3), p(1, 0.7), p(0.7, 1), p(0.3, 1), p(0, 0.7), p(0, 0.3)].join(' ')
  }
  const k = Math.max(2, Math.round(s / 7))
  const bw = Math.max(2, Math.round(s / 8))
  const slot = `<rect x="${cx + Math.round((s - bw) / 2)}" y="${cy + Math.round(s * 0.28)}" width="${bw}" height="${Math.round(s * 0.44)}" fill="${COIN_EDGE}"/>`
  const move =
    delay === undefined
      ? ''
      : `<animateTransform attributeName="transform" type="translate" values="0 0;0 -5;0 0" dur="1.2s" begin="${delay}s" repeatCount="indefinite" calcMode="discrete"/>`
  return `<g shape-rendering="crispEdges"><polygon points="${o(0)}" fill="${COIN_EDGE}"/><polygon points="${o(k)}" fill="${COIN}"/>${slot}${move}</g>`
}

/** 모서리 한 칸(3px)을 깎은 픽셀 알약 */
function pillSvg(x: number, y: number, w: number, hgt: number, fill: string): string {
  return (
    `<g shape-rendering="crispEdges"><rect x="${x + 3}" y="${y}" width="${w - 6}" height="${hgt}" fill="${fill}"/>` +
    `<rect x="${x}" y="${y + 3}" width="${w}" height="${hgt - 6}" fill="${fill}"/></g>`
  )
}

/** 원격 화면에 그릴 말풍선 줄과 버튼. 목록 메뉴(M1)나 하얀 말풍선이 아닌 입력창 디자인은 null (상자로 그림) */
function remotePanel($: any, ui: UiState, core: CoreView, s: Settings, limits = ''): { rows: SvgRow[]; btns: RemoteBtn[] } | null {
  const close: RemoteBtn = { key: 'close', hotkey: '0', label: T.btn.close, style: 'plain', run: () => closeAll($) }
  if (ui.panel === 'quest') {
    const rows: SvgRow[] = [{ k: 'title', text: T.quest.title }]
    for (const q of ui.quest) {
      const mark = q.state === 'done' ? '✓' : q.state === 'doing' ? '…' : q.state === 'fail' ? '✗' : '·'
      const color = q.state === 'done' ? '#23734a' : q.state === 'fail' ? RED : q.state === 'doing' ? '#a55d0c' : GREY
      rows.push({ k: 'check', mark, color, text: q.label, note: q.note })
    }
    const done = ui.quest.length > 0 && ui.quest.every(q => q.state === 'done')
    const failed = ui.quest.some(q => q.state === 'fail')
    if (done) rows.push({ k: 'text', text: T.quest.done })
    const btns: RemoteBtn[] = []
    if (done) btns.push({ key: 'use', hotkey: '1', label: T.btn.use, style: 'primary', run: () => toggleUse($) })
    if (failed) btns.push({ key: 'retry', hotkey: '1', label: T.btn.reconnect, style: 'primary', run: () => connect($) })
    if (failed) btns.push({ key: 'practice', hotkey: '2', label: T.btn.preview, style: 'plain', run: () => openPractice($) })
    btns.push({ ...close, style: done || failed ? 'secondary' : 'plain' })
    return { rows, btns }
  }
  if (ui.panel === 'decorate') {
    const sk = skinById(s.skin)
    return {
      rows: [
        { k: 'title', text: T.decorate.title },
        { k: 'text', text: `${T.decorate.skin} ${SKINS.indexOf(sk) + 1}/${SKINS.length}  ${sk.name}` },
        { k: 'text', text: `${T.decorate.tint} ${TINT_NAMES[s.tint]}   ${T.decorate.layout} ${s.layout === 'list' ? T.decorate.list : T.decorate.bubble}`, dim: true },
      ],
      btns: [
        { key: 'skin-prev', hotkey: '1', label: T.btn.prev, style: 'secondary', run: () => cycleSkin($, -1) },
        { key: 'skin-next', hotkey: '2', label: T.btn.next, style: 'primary', run: () => cycleSkin($, 1) },
        { key: 'tint', hotkey: '3', label: T.btn.tint, style: 'plain', run: () => cycleTint($) },
        { key: 'layout', hotkey: '4', label: T.btn.layout, style: 'plain', run: () => toggleLayout($) },
        ...(core.link !== 'on' || core.status?.practice
          ? [{ key: 'practice', hotkey: '5', label: T.btn.preview, style: 'plain' as const, run: () => openPractice($) }] : []),
        { key: 'done', hotkey: '0', label: T.btn.done, style: 'plain', run: () => closeAll($) },
      ],
    }
  }
  if (ui.panel === 'help') {
    return { rows: [{ k: 'title', text: T.help.title }, ...T.help.lines.map(l => ({ k: 'text', text: l }) as SvgRow)], btns: [{ ...close, style: 'secondary' }] }
  }
  // 절약 현황 화면은 savingsRows (금화 배지와 한도 게이지가 든 말풍선 한 장)
  if (ui.panel === 'practice') {
    const btns: RemoteBtn[] = T.practice.scenes.map((p, i) => ({
      key: `scene-${p.scene}`, hotkey: String(i + 1), label: p.label, style: i < 4 ? 'secondary' : 'plain', run: () => practice($, p.scene),
    }))
    btns.push(close)
    return { rows: [{ k: 'title', text: T.practice.title }, { k: 'text', text: T.practice.note, dim: true }], btns }
  }
  if (ui.menu) {
    if (s.layout === 'list') return null
    const linked = core.link === 'on'
    const title = !linked ? T.menuTitle.off : isActive(core) ? T.menuTitle.on : T.menuTitle.idle
    const btns = menuItems(core).map((it, i) => ({
      key: it.key, hotkey: it.hotkey, label: it.label, style: i === 0 ? 'primary' : i === 1 ? 'secondary' : 'plain', run: () => pressItem($, it.key),
    }))
    return { rows: [{ k: 'title', text: title }], btns }
  }
  if (isActive(core)) {
    const sk = skinById(s.skin)
    if (!sk.bubble) return null
    const st = core.status!
    const v = st.verdict
    const chips = [{ text: T.name, bg: BURGUNDY }]
    if (v) chips.push({ text: v.code, bg: TONE[v.code].bg })
    const head = v ? v.title : st.mode === 'checking' ? T.status.checking : T.status.watching
    const rows: SvgRow[] = [{ k: 'chips', chips, title: head }, { k: 'text', text: lineOf(core) }]
    const sv = st.savings
    if (sv.checks && sv.tokens !== null) {
      rows.push({ k: 'hero', text: T.save.hero(comma(sv.tokens)), amount: sv.usd !== undefined ? T.save.coin(usdText(sv.usd)) : undefined })
    } else rows.push({ k: 'text', text: T.save.empty, dim: true })
    const btns: RemoteBtn[] = st.actions.map((a, i) => ({ key: `act-${a.id}`, hotkey: String(i + 1), label: a.label, style: a.style, run: () => runAction($, a.id) }))
    if (sv.checks) btns.push({ key: 'savings', hotkey: String(btns.length + 1), label: T.btn.savings, style: 'plain', run: () => setPanel($, 'savings') })
    btns.push({ key: 'menu', hotkey: String(btns.length + 1), label: T.btn.menu, style: 'plain', run: () => openMenu($) })
    return { rows, btns }
  }
  // 연결 전이나 쉬는 중: 원격 화면은 피킷 그림을 못 누르니 버튼으로 부른다
  return {
    rows: [{ k: 'title', text: core.link === 'on' ? lineOf(core) : T.line.sleepRemote }],
    btns: [{ key: 'call', hotkey: '1', label: T.btn.call, style: 'primary', run: () => toggleMenu($) }],
  }
}

/** 절약 현황 말풍선 줄: 큰 글씨 + 금화 배지, 앞으로 더 쓸 수 있는 양, 이번 주 한도 게이지 */
function savingsRows(core: CoreView): { rows: SvgRow[]; ok: boolean } {
  const sv = core.status?.savings
  if (!sv || !sv.checks || sv.tokens === null) return { rows: [{ k: 'title', text: T.save.title }, { k: 'text', text: T.save.empty, dim: true }], ok: false }
  const n = comma(sv.tokens)
  return {
    ok: true,
    rows: [
      { k: 'hero', text: T.save.hero(n), amount: sv.usd !== undefined ? T.save.coin(usdText(sv.usd)) : undefined },
      { k: 'text', text: T.save.more(n, '') },
      // 칸 길이는 캔버스 시안 그대로 예시(사용량 40%, 절약량 22%)
      { k: 'limit', used: 40, saved: 22 },
    ],
  }
}

/** 원격 화면: 말풍선 그림 한 장 + 그 아래 버튼 줄. SVG 크기는 정하지 않아서 창이 좁으면 비율 그대로 줄어든다 */
async function rightSideRemote(els: any, $: any, ui: UiState, core: CoreView, s: Settings, withPet = false): Promise<any> {
  const { Box } = els
  if (ui.panel === 'savings') {
    const sv = savingsRows(core)
    const g = bubbleSvg(sv.rows, withPet ? { mood: 'smile', tint: s.tint, coins: sv.ok } : undefined)
    return (
      <Box flexDirection="column" alignItems="flex-start">
        <els.Svg source={g.source} alt={g.alt} />
        <Box flexDirection="row" paddingLeft={1}>
          {remoteButton(els, 'close', '0', T.btn.close, 'secondary', () => closeAll($))}
        </Box>
      </Box>
    )
  }
  const p = remotePanel($, ui, core, s, await read($, limitAtom))
  if (!p) {
    // 상자로 그리는 화면(목록 메뉴, 하얀 말풍선이 아닌 입력창 디자인)은 피킷을 옆에 따로 둔다
    if (!withPet) return rightSide(els, $, ui, core, s)
    const g = svg('big', ui.menu ? 'smile' : moodOf(core), { tint: s.tint }, 3)
    return (
      <Box flexDirection="row" alignItems="flex-end" gap={1}>
        <Box flexDirection="column" flexShrink={1}>{rightSide(els, $, ui, core, s)}</Box>
        <els.Svg source={g.source} alt={T.pane.alt} width={g.width} height={g.height} />
      </Box>
    )
  }
  const g = bubbleSvg(p.rows, withPet ? { mood: ui.menu ? 'smile' : moodOf(core), tint: s.tint } : undefined)
  return (
    <Box flexDirection="column" alignItems="flex-start">
      <els.Svg source={g.source} alt={g.alt} />
      <Box flexDirection="row" gap={1} flexWrap="wrap" paddingLeft={1}>
        {p.btns.map(b => remoteButton(els, b.key, b.hotkey, b.label, b.style, b.run))}
      </Box>
    </Box>
  )
}

/** 사용 중: 원래 입력창 바로 위에 고른 디자인을 입힌 띠 */
function skinFrame(els: any, $: any, core: CoreView, s: Settings, blink: boolean): any {
  const { Box, Text } = els
  const sk = skinById(s.skin)
  const st = core.status!
  const v = st.verdict
  const tone: Tone = { fg: sk.fg, soft: sk.bg ? SOFT : 'default' }
  const head: any[] = []
  if (sk.titleBar) head.push(<Text color={sk.chipFg} backgroundColor={sk.chipBg} bold>{` ${sk.chip}  _ □ x `}</Text>)
  else if (sk.chip) head.push(<Text color={sk.chipFg} backgroundColor={sk.chipBg} bold>{` ${sk.chip} `}</Text>)
  else if (sk.mark) head.push(<Text color={sk.markColor}>{sk.mark}</Text>)
  if (v) {
    head.push(<Text color="#ffffff" backgroundColor={TONE[v.code].bg} bold>{` ${v.code} `}</Text>)
    head.push(say(els, v.title, { bold: true, size: 'heading' }, tone))
  } else if (st.mode === 'checking') {
    head.push(say(els, T.status.checking, { bold: true, size: 'heading' }, tone))
  }
  const body: any[] = [<Box flexDirection="row" gap={1}>{head}</Box>]
  const markTail = sk.mark && !sk.titleBar && sk.chip ? (sk.markBlink && blink ? ' ' : sk.mark) : ''
  body.push(
    <Box flexDirection="row" gap={1}>
      {say(els, lineOf(core), {}, tone)}
      {markTail ? <Text color={sk.markColor}>{markTail}</Text> : null}
    </Box>,
  )
  body.push(...savingsBlock(els, st, tone))
  const btn = (key: string, hotkey: string, label: string, style: string, run: () => unknown) =>
    sk.bubble ? m2(els, key, hotkey, label, style, run) : m6(els, key, hotkey, label, style, run, tone)
  const btns: any[] = st.actions.map((a, i) => btn(`act-${a.id}`, String(i + 1), a.label, a.style, () => runAction($, a.id)))
  btns.push(btn('menu', String(btns.length + 1), T.btn.menu, 'plain', () => openMenu($)))
  body.push(<Box flexDirection="row" gap={sk.bubble ? 1 : 2} flexWrap="wrap" alignItems="center">{btns}</Box>)

  if (!sk.border) return <Box flexDirection="column">{body}</Box>
  const frame: Record<string, unknown> = {
    flexDirection: 'column',
    borderStyle: sk.border,
    borderColor: sk.alt && blink ? sk.alt : sk.color,
    paddingX: 1,
  }
  if (sk.bg) frame.backgroundColor = sk.bg
  if (els.remote) Object.assign(frame, { paddingX: 2, paddingY: 1, gap: 1, flexGrow: 1 })
  return <Box {...frame}>{body}</Box>
}

function compactStrip(els: any, $: any, core: CoreView): any {
  const { Box, Text } = els
  const v = core.status?.verdict
  return (
    <Box flexDirection="row" gap={1}>
      <Text color="#ffffff" backgroundColor={RED} bold>{` ${T.name} `}</Text>
      {v ? <Text color="#ffffff" backgroundColor={TONE[v.code].bg} bold>{` ${v.code} `}</Text> : null}
      <Text wrap="truncate-end">{lineOf(core)}</Text>
      {m6(els, 'call', '1', T.btn.menu, 'plain', () => toggleMenu($), { soft: 'default' })}
    </Box>
  )
}

/** 절약 현황 화면 (터미널) */
function savingsBox(els: any, $: any, core: CoreView): any {
  const { Box } = els
  const st = core.status
  const rows: any[] = [say(els, T.save.title, { bold: true, size: 'heading' })]
  const sv = st?.savings
  if (st && sv && sv.checks && sv.tokens !== null) {
    const avg = Math.round(sv.tokens / sv.checks)
    rows.push(say(els, T.save.hero(comma(sv.tokens)), { bold: true }))
    rows.push(say(els, T.save.more(comma(sv.tokens), sv.usd !== undefined ? usdText(sv.usd) : '')))
    if (sv.usd !== undefined) rows.splice(1, 0, coinLine(els, usdText(sv.usd)))
    if (sv.full) rows.push(gaugeText(els, sv.peek ?? 0, sv.tokens, PAPER_TONE))
    rows.push(say(els, T.save.each(comma(avg)), { dimColor: true }))
    for (const past of st.history.slice(-3).reverse()) rows.push(say(els, T.save.past(past.code, past.line, `+${comma(avg)}`)))
  } else rows.push(say(els, T.save.empty, { dimColor: true }))
  rows.push(<Box flexDirection="row">{m2(els, 'close', '0', T.btn.close, 'secondary', () => closeAll($))}</Box>)
  return bubble(els, rows)
}

function rightSide(els: any, $: any, ui: UiState, core: CoreView, s: Settings): any {
  if (ui.panel === 'quest') return questBox(els, $, ui)
  if (ui.panel === 'decorate') return decorateBox(els, $, s, core)
  if (ui.panel === 'help') return helpBox(els, $)
  if (ui.panel === 'practice') return practiceBox(els, $)
  if (ui.panel === 'savings') return savingsBox(els, $, core)
  if (ui.menu) return s.layout === 'list' ? menuList(els, $, core) : menuBubble(els, $, core)
  if (isActive(core)) return skinFrame(els, $, core, s, ui.blink)
  return idleBubble(els, $, core)
}

async function band($: any, e: any): Promise<any> {
  const els: any = elements($, e)
  const { Box, Button } = els
  const ui = await read($, uiAtom)
  const core = await read($, coreAtom)
  const s = await read($, setAtom)
  // 말풍선이 떠 있을 때 꼬리를 단다. 입력창 디자인은 하얀 말풍선일 때만 꼬리가 있다
  const talking = ui.menu || ui.panel !== 'none' || !isActive(core) || skinById(s.skin).bubble === true
  // 메뉴를 열면 피킷이 웃는다
  const mood: Mood = ui.menu ? 'smile' : moodOf(core)
  // 원격 화면(VS Code 창, 데스크톱 앱)은 줄 수를 터미널처럼 재지 않는다. 늘 큰 띠로 그리고 피킷은 SVG로 그린다
  // (SVG는 버튼 안에 못 넣어서 피킷 자체는 누를 수 없고, 말풍선의 피킷 부르기 버튼이 메뉴를 연다)
  if (els.remote && els.Svg) {
    // 말풍선, 꼬리, 피킷을 그림 한 장에 그린다. 띠 폭이 좁아도 피킷이 아래로 밀려나지 않는다
    return (
      <Box flexDirection="row" flexWrap="nowrap" alignItems="flex-start" justifyContent="space-between">
        <Box flexDirection="column" flexShrink={1}>{await rightSideRemote(els, $, ui, core, s, true)}</Box>
        {closeX(els, $)}
      </Box>
    )
  }
  const roomy = e.props.maxRows >= 9 && (e.props.bodyColumns ?? 120) >= 64
  if (!roomy) {
    const open = ui.menu || ui.panel !== 'none'
    return open ? rightSide(els, $, ui, core, s) : compactStrip(els, $, core)
  }
  // 말풍선은 왼쪽, 피킷은 오른쪽, 꼬리가 피킷을 가리킨다
  return (
    <Box flexDirection="row" alignItems="flex-end">
      <Box flexDirection="column" flexShrink={1}>
        {rightSide(els, $, ui, core, s)}
      </Box>
      {talking ? tail(els) : null}
      <Box marginLeft={talking ? 1 : 2}>
        <Button key="peekit-sprite" plain label={T.btn.call} onPress={() => press(() => toggleMenu($))}>
          {spriteKids(els, 'mini', mood, s.tint)}
        </Button>
      </Box>
      <Box alignSelf="flex-start" marginLeft={1}>{closeX(els, $)}</Box>
    </Box>
  )
}

/** 오른쪽 위 X 버튼 (단축키 x) */
function closeX(els: any, $: any): any {
  const { Button, Text } = els
  if (els.remote) {
    return (
      <Button key="hide" hotkey="x" label={T.btn.hide} dimColor onPress={() => press(() => hideBand($))}>
        ✕
      </Button>
    )
  }
  return (
    <Button key="hide" hotkey="x" plain label={T.btn.hide} onPress={() => press(() => hideBand($))}>
      <Text color={GREY}>✕</Text>
    </Button>
  )
}

async function pane($: any, e: any): Promise<any> {
  const els: any = elements($, e)
  const { Box, Text } = els
  const core = await read($, coreAtom)
  const s = await read($, setAtom)
  const mood = moodOf(core)
  // 띠가 한 번도 안 그려진 화면에서는 띠의 말풍선, 메뉴, 입력창 디자인을 이 패널에 그린다
  const bandless = !bandDrawn
  let art: any
  // 칸 그림(Raster)은 터미널에만, SVG는 원격 화면(데스크톱 앱, VS Code 창, 휴대폰)에만 있다. 부품이 있는지 말고 화면 이름으로 고른다
  if (e.surface === 'terminal') {
    const r = raster('big', mood, { tint: s.tint })
    art = <els.Raster key="peekit-big" columns={r.columns} rows={r.rows} cells={r.cells} />
  } else if (els.Svg) {
    const g = svg('big', mood, { tint: s.tint })
    art = <els.Svg source={g.source} alt={T.pane.alt} width={g.width} height={g.height} />
  } else {
    art = <Text>{spriteKids(els, 'big', mood, s.tint)}</Text>
  }
  const st = core.status
  const v = st?.verdict
  const rows: any[] = []
  if (!bandless) {
    rows.push(<Text bold>{lineOf(core)}</Text>)
    if (v) {
      rows.push(
        <Box flexDirection="row" gap={1}>
          <Text color="#ffffff" backgroundColor={TONE[v.code].bg} bold>{` ${v.code} `}</Text>
          <Text bold>{v.title}</Text>
        </Box>,
      )
      for (const d of v.details) rows.push(<Text>{`- ${d}`}</Text>)
    } else if (st) {
      rows.push(<Text dimColor>{T.pane.none}</Text>)
    }
  }
  if (st) {
    const sv = st.savings
    const saved = sv.checks && sv.tokens !== null
      ? `${comma(sv.tokens)}${sv.usd !== undefined ? ` ($${usdText(sv.usd)})` : ''}`
      : T.save.none
    rows.push(<Text>{`${T.pane.savings}: ${saved}`}</Text>)
    if (st.history.length) {
      rows.push(<Text bold>{T.pane.history}</Text>)
      // 반복 변수 이름을 h로 짓지 않는다. JSX가 전역 h로 요소를 만든다
      for (const past of st.history.slice().reverse().slice(0, 6)) {
        rows.push(
          <Box flexDirection="row" gap={1}>
            <Text color={TONE[past.code].bg} bold>{past.code}</Text>
            <Text dimColor>{past.line}</Text>
          </Box>,
        )
      }
    }
  }
  // 넓으면 그림 왼쪽, 글 오른쪽. 위에 낮게 붙는 패널에서도 글이 스크롤 밖으로 안 밀린다
  const wide = (e.props.bodyColumns ?? 0) >= 60
  if (bandless) {
    const ui = await read($, uiAtom)
    const talking = ui.menu || ui.panel !== 'none' || !isActive(core)
    const top: Record<string, unknown> = { flexDirection: wide ? 'row' : 'column', gap: wide ? 0 : 1 }
    if (wide) top.alignItems = 'flex-end'
    return (
      <Box flexDirection="column" gap={1} paddingX={1}>
        <Box {...top}>
          <Box flexDirection="column" flexShrink={1}>
            {els.remote && els.Svg ? await rightSideRemote(els, $, ui, core, s) : rightSide(els, $, ui, core, s)}
          </Box>
          {wide && talking && !(els.remote && els.Svg) ? tail(els) : null}
          <Box marginLeft={wide ? 1 : 0}>{art}</Box>
        </Box>
        {rows.length ? <Box flexDirection="column">{rows}</Box> : null}
      </Box>
    )
  }
  return (
    <Box flexDirection={wide ? 'row' : 'column'} gap={wide ? 3 : 1} paddingX={1}>
      {art}
      <Box flexDirection="column" flexShrink={1}>
        {rows}
      </Box>
    </Box>
  )
}

async function toolCard($: any, e: any, row: any): Promise<any> {
  const card = (await read($, cardAtom))[e.props.tool_use_id]
  if (!card) return row
  const { Box, Text } = $.ui.resolve(e) as any
  return (
    <Box flexDirection="column">
      {row}
      <Box flexDirection="row" gap={1} paddingLeft={2}>
        <Text color="#ffffff" backgroundColor={TONE[card.code].bg} bold>{` ${card.code} `}</Text>
        <Text>{`${T.name}: ${card.title}`}</Text>
      </Box>
    </Box>
  )
}

// ---------- 바탕화면 피킷 ----------
// 레포 안 .peekit-desktop 폴더의 파일로 바탕화면 피킷(desktop/peekit_pet.pyw)과 이야기한다.
//   state.json   이 창이 1초마다 쓰는 지금 상태 (연결, 지켜보기, 판정, 피킷 표정)
//   sprites.json 피킷 그림 (표정별 픽셀 덩어리, 고른 색)
//   request.json 바탕화면 피킷이 보낸 부탁 (use 사용하기, stop 그만 쓰기)
// 피킷이 켜진 Claude Code 창이 여러 개면 가장 최근에 쓴 창 하나만 짝이 된다.
let desk: { cancel(): void } | undefined
let deskDir = ''
let deskLast = ''
let deskBeat = 0
let deskTint = ''
let deskHandled = ''
let deskActive = 0
// 이 창이 바탕화면 피킷을 저절로 띄워 봤는지 (띠가 그려지는 창에서 한 번)
let deskAuto = false
// 바탕화면 피킷이 떠 있는지 (pet.json 소식이 6초 안). 메뉴의 띄우기 버튼을 보일지 정한다
let deskAlive = false
let limitTick = 0
const deskId = Math.random().toString(36).slice(2, 10)

function spritesJson(tint: string): string {
  const moods: Record<string, unknown> = {}
  for (const mood of MOODS) moods[mood] = runsOf('big', mood, { tint })
  return JSON.stringify({ v: 1, tint, moods })
}

async function readJson($: any, file: string): Promise<any> {
  try {
    return (await $.fs.exists(file)) ? JSON.parse(await $.fs.read(file)) : null
  } catch {
    return null
  }
}

async function deskTick($: any): Promise<void> {
  if (!deskDir) return
  try {
    const now = await $.clock.now()
    const pet = await readJson($, `${deskDir}/pet.json`)
    deskAlive = !!pet && typeof pet.at === 'number' && now - pet.at < 6000
    if (touched || !deskActive) {
      deskActive = now
      touched = false
    }
    // 짝 정하기: 상태를 쓰는 창이 없거나(5초 넘게 조용), 나보다 먼저 쓴 창이면 내가 맡는다
    const old = await readJson($, `${deskDir}/state.json`)
    const mine =
      !old || old.owner === deskId || typeof old.at !== 'number' || now - old.at > 5000 || deskActive > (old.active ?? 0)
    if (!mine) return
    // 이미 들어준 부탁은 상태 파일에 남아 있다 (다시 불러오거나 다른 창이 맡아도 또 들어주지 않도록)
    if (!deskHandled && typeof old?.handled === 'string') deskHandled = old.handled
    // 바탕화면 피킷이 VS Code 창을 여는 동안 기다릴 수 있게 2분까지 받는다. 그보다 오래된 부탁은 버린다
    const req = await readJson($, `${deskDir}/request.json`)
    if (req && typeof req.id === 'string' && req.id !== deskHandled && typeof req.at === 'number' && now - req.at < 120000) {
      deskHandled = req.id
      await deskRequest($, String(req.action ?? ''))
    }
    // 실제 구독 한도(5시간, 7일 창)를 5초마다 읽는다. 구독이 아니면 비어 있다
    if (limitTick++ % 5 === 0) void readLimits($)
    // 띠가 그려지는 창이면 바탕화면 피킷을 저절로 띄운다 (claude -p처럼 화면이 없는 실행에서는 안 띄움)
    if (bandDrawn && !deskAuto) {
      deskAuto = true
      void autoDesk($)
    }
    const s = await read($, setAtom)
    if (s.tint !== deskTint) {
      await $.fs.write(`${deskDir}/sprites.json`, spritesJson(s.tint))
      deskTint = s.tint
    }
    const core = await read($, coreAtom)
    const v = core.status?.verdict
    const body = JSON.stringify({
      owner: deskId,
      active: deskActive,
      link: core.link,
      mode: core.status?.mode ?? 'off',
      savings: core.status ? { tokens: core.status.savings.tokens, usd: core.status.savings.usd ?? null, checks: core.status.savings.checks ?? 0 } : null,
      mood: moodOf(core),
      verdict: v ? { code: v.code, title: v.title } : null,
      line: lineOf(core),
      handled: deskHandled,
    })
    if (body !== deskLast || now - deskBeat > 2000) {
      await $.fs.write(`${deskDir}/state.json`, JSON.stringify({ ...JSON.parse(body), at: now }))
      deskLast = body
      deskBeat = now
    }
  } catch {
    // 바탕화면 피킷이 없어도 확장은 그대로 돈다
  }
}

/** 실제 구독 한도 한 줄: 7일 창이 있으면 그것, 없으면 5시간 창 */
async function readLimits($: any): Promise<void> {
  try {
    const u = await $.session.usage()
    const w = (u.rateLimits ?? []).find((r: any) => r.kind === 'seven_day') ?? (u.rateLimits ?? []).find((r: any) => r.kind === 'five_hour')
    let line = ''
    if (w && typeof w.percentUsed === 'number') {
      let reset = ''
      if (typeof w.resetsAt === 'string') {
        const m = w.resetsAt.match(/^\d{4}-(\d{2})-(\d{2})T(\d{2}):(\d{2})/)
        if (m) reset = `${Number(m[1])}/${Number(m[2])} ${m[3]}:${m[4]}`
      }
      line = T.save.limit(w.kind, String(w.percentUsed), reset)
    }
    if (line !== (await read($, limitAtom))) await update($, limitAtom, () => line)
  } catch {
    // 한도를 못 읽어도 그만
  }
}

/** 바탕화면 피킷의 부탁: 사용하기(연결부터) 또는 그만 쓰기 */
async function deskRequest($: any, action: string): Promise<void> {
  if (action === 'use') {
    if ((await read($, coreAtom)).link !== 'on' && !(await connect($))) return
    if (!isActive(await read($, coreAtom))) await apply($, await callTool($, TOOLS.setMode, { on: true }))
    await closeAll($)
    await setUi($, u => ({ ...u, hidden: false }))
  } else if (action === 'stop') {
    if (isActive(await read($, coreAtom))) await apply($, await callTool($, TOOLS.setMode, { on: false }))
  }
}

/** 저절로 띄우기: 사람이 바탕화면 피킷을 꺼 두었거나(pet_off.json) 이미 떠 있으면(pet.json이 6초 안) 그냥 둔다 */
async function autoDesk($: any): Promise<void> {
  const off = await readJson($, `${deskDir}/pet_off.json`)
  if (off?.off === true) return
  const pet = await readJson($, `${deskDir}/pet.json`)
  const now = await $.clock.now()
  if (pet && typeof pet.at === 'number' && now - pet.at < 6000) return
  await launchDesk($)
}

/** 사람이 다시 켜면 꺼 둔 표시를 지우고 띄운다 */
async function openDesk($: any): Promise<string> {
  if (deskDir) {
    try {
      await $.fs.write(`${deskDir}/pet_off.json`, JSON.stringify({ off: false }))
    } catch {
      // 표시를 못 써도 띄우기는 한다
    }
  }
  return launchDesk($)
}

/** 윈도우 바탕화면에 피킷을 띄운다 (WSL에서 윈도우 파이썬으로). 이미 떠 있으면 피킷 쪽이 알아서 하나만 남긴다 */
async function launchDesk($: any): Promise<string> {
  try {
    const script = `${$.plugin.root}/desktop/peekit_pet.pyw`
    const win = String((await $.process.run(['wslpath', '-w', script])).stdout ?? '').trim()
    if (!win) return T.cmd.deskFail
    const r = await $.process.run(
      ['powershell.exe', '-NoProfile', '-Command', `Start-Process pyw -ArgumentList '-3','"${win}"'`],
      { timeoutMs: 20000 },
    )
    return r.exitCode === 0 ? T.cmd.desk : T.cmd.deskFail
  } catch (err) {
    return `${T.cmd.deskFail} (${errText(err)})`
  }
}

async function startSession($: any): Promise<void> {
  await $.command.register({ name: 'peekit', description: T.cmd.desc })
  const saved = await $.store.get('settings')
  if (saved) await update($, setAtom, s => clean(pickSettings(saved, s)))
  tick?.cancel()
  tick = $.clock.every(BLINK_MS, () => {
    void blinkTick($)
  })
  await update($, coreAtom, () => clean({ link: 'off', status: null } as CoreView))
  pushStatus($, await read($, coreAtom))
  if ((await read($, setAtom)).onboarded) void connect($, true)
  autoOpen?.cancel()
  autoOpen = $.clock.after(AUTO_PANE_MS, () => {
    void autoPane($)
  })
  deskDir = `${$.plugin.root}/../.peekit-desktop`
  deskLast = ''
  deskTint = ''
  desk?.cancel()
  desk = $.clock.every(DESK_MS, () => {
    void deskTick($)
  })
}

async function runCommand($: any, args: string): Promise<{ text: string }> {
  const reply = await commandReply($, args.trim())
  // 입력창 위 띠가 안 그려지는 곳(VS Code 창)에서는 같은 화면을 패널로 띄운다
  if (!bandDrawn && reply.text !== T.cmd.usage) await showPane($)
  return reply
}

async function commandReply($: any, a: string): Promise<{ text: string }> {
  if (a === '' || a === '메뉴' || a === 'menu') {
    await openMenu($)
    return { text: T.cmd.menu }
  }
  if (a === '패널' || a === 'pane') {
    await openPane($)
    return { text: T.cmd.pane }
  }
  if (a === '연결' || a === 'connect') {
    void connect($)
    return { text: T.cmd.connect }
  }
  if (['켜기', '끄기', '사용', 'on', 'off'].includes(a)) {
    void toggleUse($)
    return { text: T.cmd.toggle }
  }
  if (a === '꾸미기' || a === 'skin') {
    await setPanel($, 'decorate')
    return { text: T.cmd.decorate }
  }
  if (a === '도움말' || a === 'help') {
    await setPanel($, 'help')
    return { text: T.cmd.help }
  }
  if (a === '연습' || a === 'practice') {
    return { text: await openPractice($) }
  }
  if (a === '바탕화면' || a === 'desktop') {
    return { text: await openDesk($) }
  }
  if (a === '처음부터' || a === 'reset') {
    await resetAll($)
    return { text: T.cmd.reset }
  }
  return { text: T.cmd.usage }
}

/** 처음 켠 것처럼: 연결을 끊고 연결 퀘스트를 다시 보게 한다 (고른 디자인과 색은 남김) */
async function resetAll($: any): Promise<void> {
  if (server) {
    try {
      await callTool($, TOOLS.setMode, { on: false })
    } catch {
      // 검증 서버가 이미 꺼져 있어도 처음으로는 돌아간다
    }
  }
  poll?.cancel()
  poll = undefined
  server = undefined
  mock = false
  mockReset()
  last = ''
  await changeSettings($, s => ({ ...s, onboarded: false }))
  await update($, coreAtom, () => clean({ link: 'off', status: null } as CoreView))
  await update($, cardAtom, () => ({}))
  await setUi($, () => ({ menu: false, panel: 'none', quest: [], blink: false }))
  pushStatus($, await read($, coreAtom))
}

async function afterCoreTool($: any, toolUseId: string): Promise<void> {
  await refresh($)
  const v = (await read($, coreAtom)).status?.verdict
  if (v) await update($, cardAtom, m => clean({ ...m, [toolUseId]: { code: v.code, title: v.title } }))
}

async function promptContext($: any): Promise<string | undefined> {
  const core = await read($, coreAtom)
  return isActive(core) ? core.status?.context : undefined
}

async function hintTail($: any): Promise<string | undefined> {
  const core = await read($, coreAtom)
  if (!isActive(core)) return undefined
  const v = core.status?.verdict
  return v ? `${T.name} ${v.code}` : T.hintTail
}

async function activeNow($: any): Promise<boolean> {
  return isActive(await read($, coreAtom))
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    const started = await next(e)
    await startSession($)
    return started
  })

  on('command.run', { command: 'peekit' }, async ($, e) => runCommand($, String(e.args ?? '')))

  // Claude가 검증 서버 도구를 부르면 끝난 뒤 상태를 다시 읽고, 그 도구 줄에 판정 카드를 붙인다
  on('tool.call', async ($, e, next) => {
    const ran = await next(e)
    if (isCoreTool(String(e.tool))) await afterCoreTool($, e.tool_use_id)
    return ran
  })

  // 지켜보는 중이고 검증 서버가 덧붙일 말을 주면 프롬프트에 붙인다
  on('prompt.submit', async ($, e, next) => {
    touched = true
    const ctx = await promptContext($)
    return ctx ? next({ ...e, context: [...(e.context ?? []), ctx] }) : next(e)
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    bandDrawn = true
    if (e.props.hasSurvey || (await read($, uiAtom)).hidden) return next(e)
    return band($, e)
  })

  on('ui.render', { component: 'PromptHint' }, async ($, e, next) => {
    const tail = await hintTail($)
    return tail ? next({ ...e, props: { ...e.props, tail } }) : next(e)
  })

  on('ui.render', { component: 'SessionMode' }, async ($, e, next) =>
    (await activeNow($)) ? next({ ...e, props: { ...e.props, modes: [...e.props.modes, T.mode] } }) : next(e),
  )

  on('ui.render', { component: 'ToolUse' }, async ($, e, next) => {
    if (!isCoreTool(String(e.props.tool))) return next(e)
    return toolCard($, e, await next(e))
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => pane($, e))
}
