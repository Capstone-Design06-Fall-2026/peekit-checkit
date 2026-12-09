// 화면 상태 바꾸기: 메뉴와 패널 열고 닫기, 꾸미기 설정, 상태 줄. 검증 서버는 부르지 않는다.

import type { CoreView, Panel, QuestStep, Settings } from '../types'
import { isActive } from './contract'
import { T } from './copy'
import { comma } from './format'
import { SKINS, animated, skinById } from './skins'
import { TINT_IDS } from './sprite'
import { PANE, getCore, getSettings, getUi, rt, setSettings, setUi } from './state'

// ---------- 상태 줄 ----------
export function pushStatus($: any, core: CoreView): void {
  const s = core.status
  if (core.link === 'connecting') return $.ui.status(T.status.connecting)
  if (core.link === 'error') return $.ui.status(T.status.error)
  if (core.link !== 'on' || !s) return $.ui.status(T.status.off)
  // 연습 데이터로 그리는 동안은 실제 감시나 실제 절약으로 읽히지 않게 앞에 연습을 붙인다 (spec 004 FR-012)
  const lead = s.practice ? `${T.practice.tag}  ·  ` : ''
  if (s.verdict) {
    const saved = s.savings.tokens ? `  ·  ${T.save.short(comma(s.savings.tokens))}` : ''
    return $.ui.status(`${lead}${s.verdict.code}  ${s.verdict.title}${saved}`)
  }
  if (s.mode === 'checking') return $.ui.status(`${lead}${T.status.checking}`)
  if (s.mode === 'watching') return $.ui.status(`${lead}${T.status.watching}`)
  return $.ui.status(`${lead}${T.status.resting}`)
}

// ---------- 메뉴와 패널 ----------
export async function setPanel($: any, panel: Panel): Promise<void> {
  await setUi($, u => ({ ...u, menu: false, panel, hidden: false }))
}

/** 오른쪽 위 X: 피킷 상자를 숨긴다 */
export async function hideBand($: any): Promise<void> {
  await setUi($, u => ({ ...u, menu: false, panel: 'none', hidden: true }))
  $.ui.toast(T.cmd.hidden)
}

export async function closeAll($: any): Promise<void> {
  await setUi($, u => ({ ...u, menu: false, panel: 'none' }))
}

export async function toggleMenu($: any): Promise<void> {
  await setUi($, u => ({ ...u, menu: !u.menu, panel: 'none' }))
}

export async function openMenu($: any): Promise<void> {
  await setUi($, u => ({ ...u, menu: true, panel: 'none', hidden: false }))
}

export async function setQuest($: any, id: string, state: QuestStep['state'], note?: string): Promise<void> {
  await setUi($, u => ({
    ...u,
    quest: u.quest.map(q => (q.id === id ? { id: q.id, label: q.label, state, note } : q)),
  }))
}

export async function showPane($: any): Promise<void> {
  await $.ui.open({ id: PANE, title: T.pane.title, focus: true })
}

export async function openPane($: any): Promise<void> {
  await closeAll($)
  await showPane($)
}

// 띠가 그려지지 않는 화면(VS Code 창)에서는 켜자마자 패널을 연다. 터미널은 띠가 먼저 그려져서 열지 않는다
export async function autoPane($: any): Promise<void> {
  rt.autoOpen = undefined
  if (rt.bandDrawn) return
  try {
    await $.ui.open({ id: PANE, title: T.pane.title })
  } catch {
    // 화면이 없는 실행(claude -p)에는 열 곳이 없다
  }
}

// ---------- 꾸미기 ----------
export async function changeSettings($: any, fn: (s: Settings) => Settings): Promise<void> {
  await setSettings($, fn)
  await $.store.set('settings', await getSettings($))
}

export async function cycleSkin($: any, step: number): Promise<void> {
  await changeSettings($, s => {
    const i = SKINS.findIndex(k => k.id === s.skin)
    return { ...s, skin: SKINS[(i + step + SKINS.length) % SKINS.length].id }
  })
}

export async function cycleTint($: any): Promise<void> {
  await changeSettings($, s => ({ ...s, tint: TINT_IDS[(TINT_IDS.indexOf(s.tint) + 1) % TINT_IDS.length] }))
}

export async function toggleLayout($: any): Promise<void> {
  await changeSettings($, s => ({ ...s, layout: s.layout === 'list' ? 'bubble' : 'list' }))
}

// 사용 중 띠만 깜빡인다. 메뉴나 패널이 열려 있으면 다시 그리지 않는다
export async function blinkTick($: any): Promise<void> {
  if (!isActive(await getCore($))) return
  const u = await getUi($)
  if (u.menu || u.panel !== 'none') return
  if (!animated(skinById((await getSettings($)).skin))) return
  await setUi($, x => ({ ...x, blink: !x.blink }))
}
