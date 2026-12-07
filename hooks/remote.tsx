// 원격 화면(VS Code 창, 데스크톱 앱): 말풍선 그림 한 장과 그 아래 버튼 줄.

import type { CoreView, ModelState, Settings, UiState } from '../types'
import { closeAll, cycleSkin, cycleTint, openMenu, setPanel, toggleLayout } from './actions'
import { bubbleSvg } from './bubble-svg'
import type { SvgRow } from './bubble-svg'
import { TONE, isActive, moodOf } from './contract'
import { T } from './copy'
import { toggleDeskAuto } from './desk'
import { comma, lineOf, usdText } from './format'
import { connect, openPractice, practice, runAction, toggleUse } from './link'
import { menuItems, menuTitle, pressItem } from './menu'
import { rightSide } from './screens'
import { SKINS, skinById } from './skins'
import { TINT_NAMES, svg } from './sprite'
import { BURGUNDY, GREY, RED } from './theme'
import { remoteButton } from './widgets'

type RemoteBtn = { key: string; hotkey: string; label: string; style: string; run: () => unknown }

/** 원격 화면에 그릴 말풍선 줄과 버튼. 목록 메뉴(M1), 하얀 말풍선이 아닌 입력창 디자인, 모델 설정은 null (상자로 그림) */
function remotePanel($: any, ui: UiState, core: CoreView, s: Settings): { rows: SvgRow[]; btns: RemoteBtn[] } | null {
  const close: RemoteBtn = { key: 'close', hotkey: '0', label: T.btn.close, style: 'plain', run: () => closeAll($) }
  // 모델 설정은 입력칸이 있어서 그림이 아니라 상자로 그린다
  if (ui.panel === 'model') return null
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
    const deskOff = ui.deskOff ?? false
    return {
      rows: [
        { k: 'title', text: T.decorate.title },
        { k: 'text', text: `${T.decorate.skin} ${SKINS.indexOf(sk) + 1}/${SKINS.length}  ${sk.name}` },
        { k: 'text', text: `${T.decorate.tint} ${TINT_NAMES[s.tint]}   ${T.decorate.layout} ${s.layout === 'list' ? T.decorate.list : T.decorate.bubble}`, dim: true },
        { k: 'text', text: `${T.decorate.desk} ${deskOff ? T.decorate.off : T.decorate.on}`, dim: true },
      ],
      btns: [
        { key: 'skin-prev', hotkey: '1', label: T.btn.prev, style: 'secondary', run: () => cycleSkin($, -1) },
        { key: 'skin-next', hotkey: '2', label: T.btn.next, style: 'primary', run: () => cycleSkin($, 1) },
        { key: 'tint', hotkey: '3', label: T.btn.tint, style: 'plain', run: () => cycleTint($) },
        { key: 'layout', hotkey: '4', label: T.btn.layout, style: 'plain', run: () => toggleLayout($) },
        ...(core.link !== 'on' || core.status?.practice
          ? [{ key: 'practice', hotkey: '5', label: T.btn.preview, style: 'plain' as const, run: () => openPractice($) }] : []),
        { key: 'desk-auto', hotkey: '6', label: T.btn.deskAuto(deskOff), style: 'plain', run: () => toggleDeskAuto($) },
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
  // 사용 중이 아니면 메뉴가 기본 화면이다
  if (ui.menu || !isActive(core)) {
    if (s.layout === 'list') return null
    const btns = menuItems(core, ui.menu).map((it, i) => ({
      key: it.key, hotkey: it.hotkey, label: it.label, style: i === 0 ? 'primary' : i === 1 ? 'secondary' : 'plain', run: () => pressItem($, it.key),
    }))
    return { rows: [{ k: 'title', text: menuTitle(core) }], btns }
  }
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
export function rightSideRemote(els: any, $: any, ui: UiState, core: CoreView, s: Settings, m: ModelState, withPet = false): any {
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
  const p = remotePanel($, ui, core, s)
  if (!p) {
    // 상자로 그리는 화면(목록 메뉴, 하얀 말풍선이 아닌 입력창 디자인, 모델 설정)은 피킷을 옆에 따로 둔다
    if (!withPet) return rightSide(els, $, ui, core, s, m)
    const g = svg('big', ui.menu ? 'smile' : moodOf(core), { tint: s.tint }, 3)
    return (
      <Box flexDirection="row" alignItems="flex-end" gap={1}>
        <Box flexDirection="column" flexShrink={1}>{rightSide(els, $, ui, core, s, m)}</Box>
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
