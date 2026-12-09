// 피킷 메뉴: 지금 상태에 맞는 버튼 목록과, 버튼 이름으로 할 일 고르기.

import type { CoreView } from '../types'
import { closeAll, openPane, setPanel } from './actions'
import { isActive } from './contract'
import { T } from './copy'
import { openDesk } from './desk'
import { connect, endPractice, openPractice, toggleUse } from './link'
import { openModel } from './model'
import { rt } from './state'

export type Item = { key: string; label: string; hotkey: string }

export function menuTitle(core: CoreView): string {
  // 연결 중이거나 끊겼으면 그 소식을 메뉴 제목으로 보여 준다 (메뉴가 기본 화면이라 따로 알릴 곳이 없다)
  if (core.link === 'connecting') return T.line.connecting
  if (core.link === 'error') return T.line.error
  if (core.link !== 'on') return T.menuTitle.off
  return isActive(core) ? T.menuTitle.on : T.menuTitle.idle
}

/** 메뉴 버튼 목록. overlay는 메뉴를 따로 연 경우(사용 중 화면의 메뉴 버튼, 좁은 띠, /peekit)로, 그때만 닫기가 붙는다.
 *  사용 중이 아니면 메뉴가 띠의 기본 화면이라 닫을 곳이 없다 */
export function menuItems(core: CoreView, overlay: boolean): Item[] {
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
  // 미리 보기(연습) 데이터로 그리는 동안은 연결 버튼이 없으므로 실제 서버로 돌아가는 길을 단다 (spec 004 US5)
  if (rt.mock) items.push({ key: 'endPractice', label: T.btn.endPractice })
  const numbered: Item[] = items.map((it, i) => ({ ...it, hotkey: String(i + 1) }))
  if (overlay) numbered.push({ key: 'close', label: T.btn.close, hotkey: '0' })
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
  else if (key === 'endPractice') await endPractice($)
  else if (key === 'savings') await setPanel($, 'savings')
  else if (key === 'desk') {
    await closeAll($)
    $.ui.toast(await openDesk($))
  } else await closeAll($)
}
