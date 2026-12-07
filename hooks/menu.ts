// 피킷 메뉴: 지금 상태에 맞는 버튼 목록과, 버튼 이름으로 할 일 고르기.

import type { CoreView } from '../types'
import { closeAll, openPane, setPanel } from './actions'
import { isActive } from './contract'
import { T } from './copy'
import { openDesk } from './desk'
import { connect, openPractice, toggleUse } from './link'
import { openModel } from './model'
import { rt } from './state'

export type Item = { key: string; label: string; hotkey: string }

export function menuTitle(core: CoreView): string {
  if (core.link !== 'on') return T.menuTitle.off
  return isActive(core) ? T.menuTitle.on : T.menuTitle.idle
}

export function menuItems(core: CoreView): Item[] {
  const linked = core.link === 'on'
  const items: { key: string; label: string }[] = []
  // 큰 버튼 두 개. 연결 전에는 연결하기와 사용하기 (사용하기를 먼저 누르면 연결부터 한다)
  if (!linked) {
    items.push({ key: 'connect', label: T.btn.connect })
    items.push({ key: 'use', label: T.btn.use })
  } else {
    items.push({ key: 'use', label: isActive(core) ? T.btn.stop : T.btn.use })
    // 바탕화면 피킷이 이미 떠 있으면 띄우기 버튼은 숨긴다 (꺼 둔 뒤 다시 띄울 때만 보임)
    if (!rt.deskAlive) items.push({ key: 'desk', label: T.btn.desk })
  }
  if (linked) items.push({ key: 'savings', label: T.btn.savings })
  items.push({ key: 'model', label: T.btn.model })
  items.push({ key: 'decorate', label: T.btn.decorate })
  items.push({ key: 'help', label: T.btn.help })
  if (!linked && !rt.deskAlive) items.push({ key: 'desk', label: T.btn.desk })
  const numbered: Item[] = items.map((it, i) => ({ ...it, hotkey: String(i + 1) }))
  numbered.push({ key: 'close', label: T.btn.close, hotkey: '0' })
  return numbered
}

/** 메뉴 버튼 하나를 이름으로 실행 */
export async function pressItem($: any, key: string): Promise<void> {
  if (key === 'connect') await connect($)
  else if (key === 'use') await toggleUse($)
  else if (key === 'pane') await openPane($)
  else if (key === 'model') await openModel($)
  else if (key === 'decorate') await setPanel($, 'decorate')
  else if (key === 'help') await setPanel($, 'help')
  else if (key === 'practice') await openPractice($)
  else if (key === 'savings') await setPanel($, 'savings')
  else if (key === 'desk') {
    await closeAll($)
    $.ui.toast(await openDesk($))
  } else await closeAll($)
}
