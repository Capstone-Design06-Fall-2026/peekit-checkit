// 세션 단위 처리: 시작할 때 준비, /peekit 명령, 검증 서버 도구가 끝난 뒤, 입력창 힌트와 모드 표시.

import type { CoreView } from '../types'
import { autoPane, blinkTick, openMenu, openPane, pushStatus, setPanel, showPane } from './actions'
import { isActive } from './contract'
import { T } from './copy'
import { openDesk, parseProcStatStart, setDeskOwner, startDesk, stopDesk } from './desk'
import { markPractice, pickSettings } from './format'
import { bumpLink, cancelRetry, connect, openPractice, redrawPractice, refresh, resetAll, toggleUse } from './link'
import { openModel } from './model'
import { startRelay, stopRelay } from './relay'
import {
  AUTO_PANE_MS,
  BLINK_MS,
  MAX_CARDS,
  claimLive,
  getCore,
  getSettings,
  restoreLive,
  rt,
  setCards,
  setCore,
  setLive,
  setSettings,
} from './state'

export async function startSession($: any): Promise<void> {
  rt.stopped = false
  const live = await claimLive($)
  // 다른 일을 기다리기 전에 박동을 먼저 건다(다시 불러오기 공백 최소화)
  startDesk($, live)
  if (!live.pid) await captureOwnerPid($)
  await $.command.register({ name: 'peekit', description: T.cmd.desc })
  await loadSettings($)
  rt.tick?.cancel()
  rt.tick = $.clock.every(BLINK_MS, () => {
    void blinkTick($)
  })
  // 세션은 미리 보기(연습) 없이 OFF나 CONNECTING에서 시작한다 (상태 머신 4절 적재 행).
  // 지난 세션의 연습이 모듈 변수에 남아 있으면 연결 전 메뉴에 연습 끝내기가 붙는다
  rt.mock = false
  await setCore($, () => ({ link: 'off', status: null } as CoreView))
  pushStatus($, await getCore($))
  if ((await getSettings($)).onboarded) void connect($, true)
  rt.autoOpen?.cancel()
  rt.autoOpen = $.clock.after(AUTO_PANE_MS, () => {
    void autoPane($)
  })
  startRelay($)
}

async function captureOwnerPid($: any): Promise<void> {
  try {
    const env = (await $.process.hookEnv()) ?? {}
    const pid = typeof env.CLAUDE_PID === 'string' && /^\d+$/.test(env.CLAUDE_PID.trim()) ? env.CLAUDE_PID.trim() : ''
    if (!pid) return
    let pidStart = ''
    let distro = ''
    try {
      const { platform } = await $.session.info()
      if (platform === 'wsl') {
        const stat = await $.fs.read(`/proc/${pid}/stat`)
        pidStart = parseProcStatStart(String(stat ?? ''))
        const fromHook = typeof env.WSL_DISTRO_NAME === 'string' ? env.WSL_DISTRO_NAME.trim() : ''
        distro = fromHook || String((await $.env.get('WSL_DISTRO_NAME')) || '').trim()
      }
    } catch {
      // WSL 정보를 못 읽으면 비워 둔다 (피킷은 박동 만료로 대신)
    }
    setDeskOwner(pid, pidStart, distro)
    await setLive($, { pid, pidStart, distro })
  } catch {
    // 엔진이 CLAUDE_PID를 주지 않으면 비워 둔다
  }
}

async function loadSettings($: any): Promise<void> {
  const saved = await $.store.get('settings')
  if (saved) await setSettings($, s => pickSettings(saved, s))
}

/** /clear, /resume: 같은 모듈이 새 세션 ID로 이어 간다. 세션 상태가 비었으면 수명 값과 설정을 다시 적고,
 *  다음 상태 읽기가 같은 글이라도 다시 그리게 한다. 미리 보기(연습) 중이면 상태 읽기가 돌지 않으므로 연습 화면을 바로 다시 그린다 */
export async function continueSession($: any): Promise<void> {
  rt.last = ''
  try {
    await restoreLive($)
    await loadSettings($)
  } catch {
    // 다시 적지 못해도 다음 상태 읽기가 화면을 다시 그린다
  }
  try {
    await redrawPractice($)
  } catch {
    // 연습 화면을 다시 그리지 못하면 메뉴의 연습 끝내기나 연결로 돌아간다
  }
}

/** 세션이 끝날 때(/clear 제외): 타이머를 모두 멈추고 바탕화면 창 파일을 지운다 */
export async function endSession($: any): Promise<void> {
  rt.stopped = true
  bumpLink()
  rt.tick?.cancel()
  rt.tick = undefined
  rt.poll?.cancel()
  rt.poll = undefined
  rt.autoOpen?.cancel()
  rt.autoOpen = undefined
  cancelRetry()
  stopRelay()
  await stopDesk($)
}

export async function runCommand($: any, args: string): Promise<{ text: string }> {
  const reply = await commandReply($, args.trim())
  // 입력창 위 띠가 안 그려지는 곳(VS Code 창)에서는 같은 화면을 패널로 띄운다
  if (!rt.bandDrawn && reply.text !== T.cmd.usage) await showPane($)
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
  if (a === '켜기' || a === 'on') {
    void toggleUse($, true)
    return { text: T.cmd.on }
  }
  if (a === '끄기' || a === 'off') {
    void toggleUse($, false)
    return { text: T.cmd.off }
  }
  if (a === '사용') {
    void toggleUse($)
    return { text: T.cmd.toggle }
  }
  if (a === '모델' || a === 'model') {
    await openModel($)
    return { text: T.cmd.model }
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

/** 검증 서버 도구가 끝나면 상태를 다시 읽고, 그 도구 줄에 붙일 판정 카드를 기억한다 */
export async function afterCoreTool($: any, toolUseId: string): Promise<void> {
  await refresh($)
  const v = (await getCore($)).status?.verdict
  if (v) await setCards($, m => Object.fromEntries(Object.entries({ ...m, [toolUseId]: { code: v.code, title: v.title } }).slice(-MAX_CARDS)))
}

export async function hintTail($: any): Promise<string | undefined> {
  const core = await getCore($)
  if (!isActive(core)) return undefined
  const v = core.status?.verdict
  return markPractice(v ? `${T.name} ${v.code}` : T.hintTail, core.status?.practice)
}

export async function activeNow($: any): Promise<boolean> {
  return isActive(await getCore($))
}
