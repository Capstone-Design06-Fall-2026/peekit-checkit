// 검증 서버(MCP)와 주고받기: 연결 퀘스트, 상태 읽기, 도구 호출, 처음으로 되돌리기.

import type { CoreView, QuestStep } from '../types'
import { changeSettings, closeAll, pushStatus, setPanel, setQuest } from './actions'
import { TOOLS, isActive, mismatch, parseStatus, toolText } from './contract'
import { T } from './copy'
import { errText } from './format'
import { mockCall, mockReset } from './mock'
import {
  POLL_MS,
  RETRY_FAST_FOR_MS,
  RETRY_FAST_MS,
  RETRY_SLOW_MS,
  SERVER,
  current,
  getCore,
  getSettings,
  rt,
  setCards,
  setCore,
  setUi,
} from './state'

// 연결 차례. 연결, 처음부터, 연습 화면, 세션 끝마다 올린다. 앞 차례의 연결과 상태 읽기는 늦게 답이 와도 아무것도 바꾸지 않는다
let linkGen = 0

/** 새 차례를 연다: 이전 차례의 연결과 상태 읽기가 기다리는 답을 버리게 한다 */
export function bumpLink(): number {
  return ++linkGen
}

/** 이 차례가 아직 유효한지: 새 차례가 열리지 않았고, 이 모듈이 지금 모듈이다 */
async function still($: any, gen: number): Promise<boolean> {
  if (gen !== linkGen) return false
  if (!(await current($))) return false
  return gen === linkGen
}

export async function callTool($: any, tool: string, args?: Record<string, unknown>): Promise<string> {
  if (rt.mock) return mockCall(tool, args)
  if (!rt.server) throw new Error(T.err.notConnected)
  const result = await $.mcp.call(rt.server, tool, args)
  const text = toolText(result)
  if (result?.isError) throw new Error(text || T.err.tool)
  return text
}

export async function apply($: any, text: string): Promise<void> {
  rt.last = text
  let raw: unknown = null
  try {
    raw = JSON.parse(text)
  } catch {
    raw = null
  }
  const status = parseStatus(raw)
  await setCore($, () => ({ link: 'on', status } as CoreView))
  pushStatus($, await getCore($))
  if (status?.message) $.ui.toast(status.message)
}

/** 상태를 읽어 바뀌었으면 다시 그린다. 화면 상태가 비었으면(/clear) 같은 글이라도 다시 그린다.
 *  서버가 바뀌어 맞지 않는 약속을 주면 상태 읽기를 멈추고 다시 시도하지 않는다 */
export async function refresh($: any): Promise<void> {
  if ((!rt.server && !rt.mock) || rt.polling) return
  const gen = linkGen
  rt.polling = true
  try {
    const text = await callTool($, TOOLS.status)
    if (!(await still($, gen))) return
    const bad = mismatch(text)
    if (bad) {
      await refuse($, bad)
      return
    }
    if (text !== rt.last || (await getCore($)).link !== 'on') await apply($, text)
  } catch (err) {
    if (!(await still($, gen))) return
    rt.last = ''
    await setCore($, () => ({ link: 'error', status: null, error: errText(err) } as CoreView))
    pushStatus($, await getCore($))
    // 서버가 다시 뜨면 저절로 이어지게 상태 읽기를 멈추고 다시 연결해 본다
    if (!rt.mock) {
      rt.poll?.cancel()
      rt.poll = undefined
      await scheduleRetry($)
    }
  } finally {
    rt.polling = false
  }
}

/** 맞지 않는 서버: 상태를 그리지 않고, 상태 읽기와 재시도를 멈추고, 서버를 잊는다 */
async function refuse($: any, reason: string): Promise<void> {
  rt.poll?.cancel()
  rt.poll = undefined
  rt.server = undefined
  rt.last = ''
  cancelRetry()
  await setCore($, () => ({ link: 'error', status: null, error: reason } as CoreView))
  pushStatus($, await getCore($))
}

/** 한 번 연결한 적이 있으면 다시 시도한다. 처음 1분은 2초, 그 뒤로는 15초 간격.
 *  미리 보기(연습) 중에는 걸지 않는다. 사람이 연습을 끝내거나 연결을 누를 때까지 고른 장면을 바꾸지 않는다(상태 머신 4절 PRACTICE) */
async function scheduleRetry($: any): Promise<void> {
  if (rt.retry || rt.mock) return
  if (!(await current($)) || !(await getSettings($)).onboarded) return
  const now = await $.clock.now()
  // 기다리는 사이 미리 보기가 열렸거나 다른 재시도가 걸렸으면 걸지 않는다
  if (rt.retry || rt.mock) return
  if (!rt.retrySince) rt.retrySince = now
  const wait = now - rt.retrySince < RETRY_FAST_FOR_MS ? RETRY_FAST_MS : RETRY_SLOW_MS
  rt.retry = $.clock.after(wait, async () => {
    rt.retry = undefined
    if (!rt.mock && (await current($))) void connect($, true, true)
  })
}

export function cancelRetry(): void {
  rt.retry?.cancel()
  rt.retry = undefined
  rt.retrySince = 0
}

export function startPolling($: any): void {
  rt.poll?.cancel()
  rt.poll = $.clock.every(POLL_MS, () => {
    void refresh($)
  })
}

/** 연결 퀘스트: 검증 서버 찾기 -> 상태 받아 오기 -> 약속 확인하기.
 *  again은 재시도 타이머가 부른 것이다. 사람이 누른 연결은 재시도를 멈추고 이 연결을 진행한다.
 *  기다리는 동안 새 차례가 열렸거나(다시 연결, 처음부터, 연습 화면, 세션 끝) 다시 불러왔으면 아무것도 바꾸지 않고 끝난다.
 *  약속이 맞지 않으면 상태를 그리지 않아 연결됨이 한 번도 보이지 않는다.
 *  미리 보기(연습) 중에는 재시도가 연결하지 않는다. 사람이 누른 연결은 연습 데이터를 버리고 진행한다 */
export async function connect($: any, quiet = false, again = false): Promise<boolean> {
  if (again && rt.mock) return false
  const gen = bumpLink()
  if (!again) cancelRetry()
  const steps: QuestStep[] = [
    { id: 'find', label: T.quest.find, state: 'doing' },
    { id: 'status', label: T.quest.status, state: 'todo' },
    { id: 'contract', label: T.quest.contract, state: 'todo' },
  ]
  if (!quiet) await setUi($, u => ({ ...u, menu: false, panel: 'quest', quest: steps }))
  // 재시도 중에는 연결 끊김을 그대로 보이고, 이어지면 바로 바꾼다
  if (!again) {
    await setCore($, c => ({ ...c, link: 'connecting' }))
    pushStatus($, await getCore($))
  }

  let found: any
  try {
    found = await $.mcp.connect(SERVER)
  } catch {
    found = undefined
  }
  if (!(await still($, gen))) return false
  rt.mock = false
  if (!found?.isConnected) {
    rt.server = undefined
    rt.poll?.cancel()
    const reason = T.quest.refused(found?.reason)
    await setQuest($, 'find', 'fail', reason)
    await setCore($, () => ({ link: 'error', status: null, error: reason } as CoreView))
    pushStatus($, await getCore($))
    await scheduleRetry($)
    return false
  }
  rt.server = found.server
  await setQuest($, 'find', 'done')
  await setQuest($, 'status', 'doing')

  let text = ''
  try {
    text = await callTool($, TOOLS.status)
  } catch (err) {
    if (!(await still($, gen))) return false
    await setQuest($, 'status', 'fail', errText(err))
    await setCore($, c => ({ ...c, link: 'error', error: errText(err) }))
    pushStatus($, await getCore($))
    await scheduleRetry($)
    return false
  }
  if (!(await still($, gen))) return false
  await setQuest($, 'status', 'done')

  const bad = mismatch(text)
  await setQuest($, 'contract', bad ? 'fail' : 'done', bad || undefined)
  if (!(await still($, gen))) return false
  if (bad) {
    await refuse($, bad)
    return false
  }
  await apply($, text)
  cancelRetry()
  // 연결하는 동안 세션이 끝났거나 다시 불러왔으면 상태 읽기를 시작하지 않는다
  if (!(await still($, gen))) return false
  startPolling($)
  await changeSettings($, s => ({ ...s, onboarded: true }))
  return true
}

/** 사용하기를 바꾼다. want를 주면 그 상태로 맞추고, 없으면 지금과 반대로 바꾼다 */
export async function toggleUse($: any, want?: boolean): Promise<void> {
  let core = await getCore($)
  if (core.link !== 'on') {
    if (!(await connect($))) return
    core = await getCore($)
  }
  try {
    await apply($, await callTool($, TOOLS.setMode, { on: want ?? !isActive(core) }))
  } catch (err) {
    $.ui.toast(errText(err))
  }
  await closeAll($)
}

export async function runAction($: any, id: string): Promise<void> {
  try {
    await apply($, await callTool($, TOOLS.action, { id }))
  } catch (err) {
    $.ui.toast(errText(err))
  }
}

export async function openPractice($: any): Promise<string> {
  const core = await getCore($)
  if (core.link === 'on' && !core.status?.practice) {
    return '실제 검증 서버에 연결되어 있어 연습을 열 수 없어요'
  }
  if (core.link !== 'on') {
    bumpLink()
    // 미리 보기 전에 걸린 재시도가 2초 뒤 연습 화면을 지우지 않게 멈춘다. 연습을 끝내거나 연결을 누르면 다시 걸린다
    cancelRetry()
    mockReset()
    rt.mock = true
    rt.server = undefined
    await apply($, mockCall(TOOLS.status))
  }
  await setPanel($, 'practice')
  return T.cmd.practice
}

/** /clear, /resume 뒤에 부른다. 미리 보기(연습) 중에는 상태 읽기도 재시도도 돌지 않으므로,
 *  화면 상태가 비었으면 연습 화면을 바로 다시 그린다. 그러지 않으면 연결 전 화면에 멈춘 채 아무것도 다시 시도하지 않는다(상태 머신 4절) */
export async function redrawPractice($: any): Promise<void> {
  if (!rt.mock || (await getCore($)).link === 'on') return
  await apply($, mockCall(TOOLS.status))
}

/** 연습 끝내기: 연습 데이터를 버리고 실제 검증 서버에 처음부터 연결한다. 실패하면 연결 실패를 보이고 재시도도 다시 돈다 */
export async function endPractice($: any): Promise<boolean> {
  rt.mock = false
  mockReset()
  rt.last = ''
  return connect($)
}

export async function practice($: any, scene: string): Promise<void> {
  try {
    await apply($, await callTool($, TOOLS.practice, { scene }))
  } catch (err) {
    $.ui.toast(errText(err))
  }
}

/** 처음 켠 것처럼: 연결을 끊고 연결 퀘스트를 다시 보게 한다 (고른 디자인과 색은 남김) */
export async function resetAll($: any): Promise<void> {
  bumpLink()
  if (rt.server) {
    try {
      await callTool($, TOOLS.setMode, { on: false })
    } catch {
      // 검증 서버가 이미 꺼져 있어도 처음으로는 돌아간다
    }
  }
  cancelRetry()
  rt.poll?.cancel()
  rt.poll = undefined
  rt.server = undefined
  rt.mock = false
  mockReset()
  rt.last = ''
  await changeSettings($, s => ({ ...s, onboarded: false }))
  await setCore($, () => ({ link: 'off', status: null } as CoreView))
  await setCards($, () => ({}))
  await setUi($, () => ({ menu: false, panel: 'none', quest: [], blink: false }))
  pushStatus($, await getCore($))
}
