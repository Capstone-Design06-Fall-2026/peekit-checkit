// 터미널 상자 화면: 메뉴(사용 중이 아닐 때의 기본 화면), 연결 퀘스트, 꾸미기, 도움말, 연습, 사용 중 띠, 좁은 띠. 모델 설정은 model.tsx.
// 원격 화면(VS Code 창, 데스크톱 앱)의 말풍선 그림은 remote.tsx가 그린다.

import type { CoreView, ModelState, Settings, UiState } from '../types'
import { closeAll, cycleSkin, cycleTint, openMenu, toggleLayout, toggleMenu } from './actions'
import { TONE, isActive } from './contract'
import { T } from './copy'
import { toggleDeskAuto } from './desk'
import { lineOf } from './format'
import { connect, openPractice, practice, runAction, toggleUse } from './link'
import { menuItems, menuTitle, pressItem } from './menu'
import { modelBox } from './model'
import type { Item } from './menu'
import { savingsBlock, savingsBox } from './savings'
import { SKINS, skinById } from './skins'
import type { Skin } from './skins'
import { TINT_NAMES } from './sprite'
import { MUTED, RED, SOFT } from './theme'
import type { Tone } from './theme'
import { bubble, m2, m6, press, remoteButton, say } from './widgets'

/** M2 말풍선 메뉴: 큰 버튼 두 개(채운 버튼, 테두리 버튼) + 나머지는 작은 글자 버튼 */
function menuBubble(els: any, $: any, core: CoreView, overlay: boolean): any {
  const { Box } = els
  const items = menuItems(core, overlay)
  const btn = (it: Item, style: string) => m2(els, it.key, it.hotkey, it.label, style, () => pressItem($, it.key))
  const top = items.slice(0, 2).map((it, i) => btn(it, i === 0 ? 'primary' : 'secondary'))
  const rest = items.slice(2).map(it => btn(it, 'plain'))
  return bubble(els, [
    say(els, menuTitle(core), { bold: true, size: 'heading' }),
    <Box flexDirection="row" gap={1}>{top}</Box>,
    <Box flexDirection="row" gap={2} flexWrap="wrap">{rest}</Box>,
  ])
}

/** M1 RPG 명령창 (꾸미기에서 메뉴 모양을 목록으로 바꾸면) */
function menuList(els: any, $: any, core: CoreView, overlay: boolean): any {
  const { Box, Button, Text } = els
  const items = menuItems(core, overlay)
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

function decorateBox(els: any, $: any, s: Settings, core: CoreView, deskOff: boolean): any {
  const { Box } = els
  const sk = skinById(s.skin)
  return bubble(els, [
    say(els, T.decorate.title, { bold: true, size: 'heading' }),
    <Box flexDirection="row" gap={2} alignItems="center">
      {say(els, `${T.decorate.skin} ${SKINS.indexOf(sk) + 1}/${SKINS.length} ${sk.name}`)}
      {skinPreview(els, sk)}
    </Box>,
    say(els, `${T.decorate.tint} ${TINT_NAMES[s.tint]}   ${T.decorate.layout} ${s.layout === 'list' ? T.decorate.list : T.decorate.bubble}`),
    say(els, `${T.decorate.desk} ${deskOff ? T.decorate.off : T.decorate.on}`),
    <Box flexDirection="row" gap={1}>
      {m2(els, 'skin-prev', '1', T.btn.prev, 'secondary', () => cycleSkin($, -1))}
      {m2(els, 'skin-next', '2', T.btn.next, 'primary', () => cycleSkin($, 1))}
    </Box>,
    <Box flexDirection="row" gap={2} flexWrap="wrap">
      {m2(els, 'tint', '3', T.btn.tint, 'plain', () => cycleTint($))}
      {m2(els, 'layout', '4', T.btn.layout, 'plain', () => toggleLayout($))}
      {(core.link !== 'on' || core.status?.practice) && m2(els, 'practice', '5', T.btn.preview, 'plain', () => openPractice($))}
      {m2(els, 'desk-auto', '6', T.btn.deskAuto(deskOff), 'plain', () => toggleDeskAuto($))}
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

/** 좁은 터미널의 한 줄짜리 띠 */
export function compactStrip(els: any, $: any, core: CoreView): any {
  const { Box, Text } = els
  const v = core.status?.verdict
  return (
    <Box flexDirection="row" gap={1}>
      <Text color="#ffffff" backgroundColor={RED} bold>{` ${T.name} `}</Text>
      {v ? <Text color="#ffffff" backgroundColor={TONE[v.code].bg} bold>{` ${v.code} `}</Text> : null}
      <Text wrap="truncate-end">{lineOf(core)}</Text>
      {m6(els, 'menu', '1', T.btn.menu, 'plain', () => toggleMenu($), { soft: 'default' })}
    </Box>
  )
}

/** 지금 열린 화면 하나를 상자로 그린다 */
export function rightSide(els: any, $: any, ui: UiState, core: CoreView, s: Settings, m: ModelState): any {
  if (ui.panel === 'model') return modelBox(els, $, m)
  if (ui.panel === 'quest') return questBox(els, $, ui)
  if (ui.panel === 'decorate') return decorateBox(els, $, s, core, ui.deskOff ?? false)
  if (ui.panel === 'help') return helpBox(els, $)
  if (ui.panel === 'practice') return practiceBox(els, $)
  if (ui.panel === 'savings') return savingsBox(els, $, core)
  // 사용 중이 아니면 메뉴가 기본 화면이다. 사용 중에는 메뉴 버튼을 눌러야 메뉴가 열린다
  if (ui.menu || !isActive(core)) {
    return s.layout === 'list' ? menuList(els, $, core, ui.menu) : menuBubble(els, $, core, ui.menu)
  }
  return skinFrame(els, $, core, s, ui.blink)
}
