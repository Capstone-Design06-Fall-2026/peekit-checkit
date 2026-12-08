// 피킷 UI가 여러 파일에서 같이 쓰는 상태.
//  - atom: Claude Code가 보관하는 상태($.state). 다시 불러와도 남는다.
//    엔진은 read와 update에 그 파일에서 만든 atom만 받는다. 그래서 다른 파일은 아래 get과 set 함수로만 읽고 쓴다
//  - rt: 이 모듈이 들고 있는 실행 중 값. 다시 불러오면 처음으로 돌아가고, session.start가 다시 연결한다

import { atom, read, update } from 'claude-code'

import type { Card, CoreView, Live, ModelState, Settings, UiState } from '../types'
import { clean } from './format'

export const SERVER = 'peekit'
export const PANE = 'peekit'
export const POLL_MS = 1500
export const BLINK_MS = 650
export const AUTO_PANE_MS = 2500
export const DESK_MS = 1000
// 연결 재시도 간격: 처음 1분은 2초, 그 뒤로는 15초
export const RETRY_FAST_MS = 2000
export const RETRY_SLOW_MS = 15000
export const RETRY_FAST_FOR_MS = 60000
// 도구 줄 판정 카드는 최근 것만 남긴다
export const MAX_CARDS = 100

const uiAtom = atom({ plugin: 'peekit', key: 'ui' } as const, { menu: false, panel: 'none', quest: [], blink: false } as UiState)
const coreAtom = atom({ plugin: 'peekit', key: 'core' } as const, { link: 'off', status: null } as CoreView)
const setAtom = atom(
  { plugin: 'peekit', key: 'settings' } as const,
  { v: 2, skin: 'bubble', tint: 'cream', layout: 'bubble', onboarded: false } as Settings,
)
const cardAtom = atom({ plugin: 'peekit', key: 'cards' } as const, {} as Record<string, Card>)
const liveAtom = atom(
  { plugin: 'peekit', key: 'live' } as const,
  { desk: '', load: '', since: 0, active: 0, winPath: '', handled: '' } as Live,
)
const limitAtom = atom({ plugin: 'peekit', key: 'limits' } as const, '' as string)
const modelAtom = atom(
  { plugin: 'peekit', key: 'model' } as const,
  { view: null, lists: {}, test: null, busy: '', error: '', rev: 0 } as ModelState,
)

// 쓰는 값은 JSON이어야 하므로 모두 clean을 거친다

export async function getUi($: any): Promise<UiState> {
  return read($, uiAtom)
}

export async function setUi($: any, fn: (u: UiState) => UiState): Promise<void> {
  await update($, uiAtom, u => clean(fn(u)))
}

export async function getCore($: any): Promise<CoreView> {
  return read($, coreAtom)
}

export async function setCore($: any, fn: (c: CoreView) => CoreView): Promise<void> {
  await update($, coreAtom, c => clean(fn(c)))
}

export async function getSettings($: any): Promise<Settings> {
  return read($, setAtom)
}

export async function setSettings($: any, fn: (s: Settings) => Settings): Promise<void> {
  await update($, setAtom, s => clean(fn(s)))
}

export async function getCards($: any): Promise<Record<string, Card>> {
  return read($, cardAtom)
}

export async function setCards($: any, fn: (m: Record<string, Card>) => Record<string, Card>): Promise<void> {
  await update($, cardAtom, m => clean(fn(m)))
}

export async function getLimits($: any): Promise<string> {
  return read($, limitAtom)
}

export async function setLimits($: any, line: string): Promise<void> {
  await update($, limitAtom, () => line)
}

export async function getModel($: any): Promise<ModelState> {
  return read($, modelAtom)
}

export async function setModel($: any, fn: (m: ModelState) => ModelState): Promise<void> {
  await update($, modelAtom, m => clean(fn(m)))
}

// 이 모듈을 불러온 한 번의 ID
const loadId = Math.random().toString(36).slice(2, 10)
// 이 모듈이 아는 수명 값. /clear로 세션 상태가 비면 이것으로 다시 적는다
let mine: Live = { desk: '', load: loadId, since: 0, active: 0, winPath: '', handled: '' }

/** 세션을 시작(또는 다시 불러오기)할 때: 이 모듈을 지금 모듈로 적는다.
 *  창 ID, 세션 시작 시각, 최근 사용 시각은 처음 한 번만 정하고, 창 파일 위치와 처리한 부탁은 그대로 둔다 */
export async function claimLive($: any): Promise<Live> {
  const now = await $.clock.now()
  await update($, liveAtom, l => ({
    desk: l?.desk || Math.random().toString(36).slice(2, 10),
    load: loadId,
    since: l?.since || now,
    active: l?.active || now,
    winPath: l?.winPath || '',
    handled: l?.handled || '',
  }))
  mine = await read($, liveAtom)
  return mine
}

/** 수명 값 일부를 바꾼다 (최근 사용 시각, 창 파일 위치, 처리한 부탁) */
export async function setLive($: any, part: Partial<Live>): Promise<void> {
  mine = { ...mine, ...part }
  await update($, liveAtom, l => clean({ ...(l?.load ? l : mine), ...part }))
}

/** 이 모듈이 지금 모듈이고 id를 아직 처리하지 않았을 때만 수명 값에 기록하고 참을 돌려준다.
 *  다시 불러오는 순간 이전 모듈과 새 모듈이 같은 부탁을 두 번 실행하는 것을 막는다 */
export async function claimHandled($: any, id: string): Promise<boolean> {
  if (rt.stopped || rt.retired) return false
  let won = false
  await update($, liveAtom, l => {
    const cur = l?.load ? l : mine
    if (l?.load && l.load !== loadId) {
      rt.retired = true
      won = false
      return l
    }
    if (cur.handled === id) {
      won = false
      return l
    }
    won = true
    return clean({ ...cur, handled: id })
  })
  if (won) mine = { ...mine, handled: id }
  return won
}

/** /clear, /resume 뒤: 세션 상태가 비었으면 이 모듈이 아는 수명 값을 다시 적는다 */
export async function restoreLive($: any): Promise<void> {
  await update($, liveAtom, l => (l?.load ? l : clean(mine)))
}

/** 이 모듈이 아직 일해도 되는지: 세션이 끝나지 않았고, 다시 불러와 새 모듈로 바뀌지 않았다.
 *  다른 모듈의 적재 ID를 한 번 보면 물러나고, 그 뒤로는 상태가 비어도 일하지 않는다.
 *  상태를 읽지 못하면(끝난 모듈) 멈춘다. 상태가 비어 있으면(/clear 뒤) 지금 모듈로 본다 */
export async function current($: any): Promise<boolean> {
  if (rt.stopped || rt.retired) return false
  try {
    const l = await read($, liveAtom)
    if (l?.load && l.load !== loadId) {
      rt.retired = true
      return false
    }
    return true
  } catch {
    return false
  }
}

type Timer = { cancel(): void }

export const rt: {
  // 연결한 검증 서버 이름
  server: string | undefined
  poll: Timer | undefined
  tick: Timer | undefined
  autoOpen: Timer | undefined
  // 연결 재시도 타이머와 실패가 시작된 시각
  retry: Timer | undefined
  retrySince: number
  // 마지막으로 받은 상태 글. 같으면 다시 그리지 않는다
  last: string
  polling: boolean
  // 오프라인 장면 미리 보기를 직접 열었을 때만 쓴다
  mock: boolean
  // 입력창 위 띠가 그려졌는지. 띠가 없는 화면에서는 같은 화면을 패널에 띄운다
  bandDrawn: boolean
  // 버튼은 바로 끝낸다. 할 일을 기다리게 하면 그동안 누른 숫자가 입력창으로 샌다(2.1.322 터미널에서 확인).
  // 테스트만 setAwaitPress(true)로 버튼이 할 일을 기다리게 한다
  awaitPress: boolean
  // 이 창에서 버튼을 눌렀거나 프롬프트를 보냈는지 (바탕화면 피킷은 마지막으로 쓴 창과 짝을 이룬다)
  touched: boolean
  // 바탕화면 피킷이 떠 있는지 (pet.json 소식이 6초 안). 메뉴의 띄우기 버튼을 보일지 정한다
  deskAlive: boolean
  // 세션이 끝났는지 (session.end, /clear와 /resume 제외). 끝난 뒤에는 타이머를 새로 걸지 않는다
  stopped: boolean
  // 다시 불러와 다른 모듈로 바뀐 것을 보았는지. 한 번 물러나면 다시 일하지 않는다
  retired: boolean
} = {
  server: undefined,
  poll: undefined,
  tick: undefined,
  autoOpen: undefined,
  retry: undefined,
  retrySince: 0,
  last: '',
  polling: false,
  mock: false,
  bandDrawn: false,
  awaitPress: false,
  touched: false,
  deskAlive: false,
  stopped: false,
  retired: false,
}

export function setAwaitPress(on: boolean): void {
  rt.awaitPress = on
}

// 테스트에서 띠가 없는 화면을 흉내 낼 때 쓴다
export function setBandDrawn(on: boolean): void {
  rt.bandDrawn = on
}
