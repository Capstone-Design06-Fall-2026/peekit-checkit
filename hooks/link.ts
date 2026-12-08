// 검증 서버(MCP)와 주고받기: 연결 퀘스트, 상태 읽기, 도구 호출, 처음으로 되돌리기.

import type { CoreView, QuestStep } from '../types'
import { changeSettings, closeAll, pushStatus, setPanel, setQuest } from './actions'
import { CONTRACT, TOOLS, isActive, parseStatus, toolText } from './contract'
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

export async function refresh($: any): Promise<void> {
  if ((!rt.server && !rt.mock) || rt.polling) return
  rt.polling = true
  try {
    const text = await callTool($, TOOLS.status)
    if (text !== rt.last) await apply($, text)
  } catch (err) {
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

/** 한 번 연결한 적이 있으면 다시 시도한다. 처음 1분은 2초, 그 뒤로는 15초 간격 */
async function scheduleRetry($: any): Promise<void> {
  if (rt.retry || !(await current($)) || !(await getSettings($)).onboarded) return
  const now = await $.clock.now()
  if (!rt.retrySince) rt.retrySince = now
  const wait = now - rt.retrySince < RETRY_FAST_FOR_MS ? RETRY_FAST_MS : RETRY_SLOW_MS
  rt.retry = $.clock.after(wait, async () => {
    rt.retry = undefined
    if (await current($)) void connect($, true, true)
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
 *  again은 재시도 타이머가 부른 것이다. 사람이 누른 연결은 재시도를 멈추고 이 연결을 진행한다 */
export async function connect($: any, quiet = false, again = false): Promise<boolean> {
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
    await setQuest($, 'status', 'fail', errText(err))
    await setCore($, c => ({ ...c, link: 'error', error: errText(err) }))
    pushStatus($, await getCore($))
    await scheduleRetry($)
    return false
  }
  await setQuest($, 'status', 'done')
  await apply($, text)

  const got = (await getCore($)).status?.contract
  const ok = got === CONTRACT
  await setQuest($, 'contract', ok ? 'done' : 'fail', ok ? undefined : T.quest.badContract(got, CONTRACT))
  if (!ok) {
    rt.poll?.cancel()
    rt.server = undefined
    await setCore($, () => ({ link: 'error', status: null, error: T.quest.badContract(got, CONTRACT) } as CoreView))
    return false
  }
  cancelRetry()
  // 연결하는 동안 세션이 끝났거나 다시 불러왔으면 상태 읽기를 시작하지 않는다
  if (await current($)) startPolling($)
  await changeSettings($, s => ({ ...s, onboarded: true }))
  return ok
}

export async function toggleUse($: any): Promise<void> {
  let core = await getCore($)
  if (core.link !== 'on') {
    if (!(await connect($))) return
    core = await getCore($)
  }
  try {
    await apply($, await callTool($, TOOLS.setMode, { on: !isActive(core) }))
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
    return '현재 검증 서버는 실제 지원서 자료를 사용해요'
  }
  if (core.link !== 'on') {
    mockReset()
    rt.mock = true
    rt.server = undefined
    await apply($, mockCall(TOOLS.status))
  }
  await setPanel($, 'practice')
  return T.cmd.practice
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
