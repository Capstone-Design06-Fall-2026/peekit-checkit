// 바탕화면 피킷과 이야기하기.
// Windows 사용자 상태 폴더의 peekit\desktop 폴더(브리지)의 파일로 바탕화면 피킷(desktop/peekit_pet.pyw)과 이야기한다.
// 플러그인 버전마다 설치 폴더가 달라도 브리지는 하나다. WSL의 플러그인도 Windows 쪽 같은 폴더를 쓴다.
//   state.json   짝인 창이 1초마다 쓰는 지금 상태 (연결, 지켜보기, 판정, 피킷 표정, 플러그인 버전과 피킷 스크립트)
//   sprites.json 피킷 그림 (표정별 픽셀 덩어리, 고른 색)
//   request.json 바탕화면 피킷이 보낸 부탁 (use 사용하기, stop 그만 쓰기)
//   pet_off.json 사람이 자동 띄우기를 꺼 두었는지 (피킷 창의 자동으로 띄우지 않기, 꾸미기의 자동 띄우기 끄기)
// 사람이 보는 화면(터미널, VS Code 창, 데스크톱 앱)이 붙은 창만 짝이 될 수 있고, 그 가운데 가장 최근에 쓴 창 하나가 짝이다.
// 화면이 모두 떨어지거나 세션이 끝나면 짝을 내려놓는다(at: 0). 파일은 임시 파일에 쓴 뒤 이름을 바꿔 한 번에 바꾼다.
// 상태와 전이는 specs/009-plugin-lifecycle/state-machine.md의 6절을 따른다.

import { closeAll } from './actions'
import { TOOLS, isActive, moodOf } from './contract'
import { T } from './copy'
import { errText, lineOf } from './format'
import { apply, callTool, connect } from './link'
import { MOODS, runsOf } from './sprite'
import type { Live } from '../types'
import { DESK_MS, current, getCore, getLimits, getSettings, getUi, rt, setLimits, setUi } from './state'

let desk: { cancel(): void } | undefined
// 브리지 폴더. 처음 화면이 붙었을 때 한 번 찾는다. 찾지 못하면 빈 값이고 바탕화면 연동만 멈춘다
let deskDir = ''
let deskFound: Promise<string> | undefined
// 바탕화면 피킷이 실행할 수 있는 Windows 경로의 이 버전 피킷 스크립트, 이 플러그인 버전
let deskScript = ''
let deskVersion = ''
let deskLast = ''
let deskBeat = 0
let deskTint = ''
let deskHandled = ''
let deskActive = 0
let limitTick = 0
// 짝 ID. 세션 상태($.state)에 두어 다시 불러와도 같다. 그래서 다시 불러온 직후 끝나도 내려놓을 수 있다
let deskId = Math.random().toString(36).slice(2, 10)
// 이 세션이 시작된 시각. 피킷의 이번만 닫기가 이보다 나중이면 저절로 다시 띄우지 않는다
let deskSince = 0
// 저절로 띄우기: 이 모듈에서 띄운 횟수와 마지막 시각, 띄워도 소용없는 환경인지(uv 없음, 지원하지 않는 OS)
let deskLaunches = 0
let deskLaunchAt = 0
let deskBlocked = false
// 지금 도는 틱. 틱끼리 겹치지 않게 하고, 끝낼 때 기다렸다가 내려놓는다
let deskBusy: Promise<void> | undefined

export const DESK_ALIVE_MS = 6000
export const DESK_TAKEOVER_MS = 5000
export const DESK_LAUNCH_MAX = 3
export const DESK_LAUNCH_GAP_MS = 60000

/** 세션을 시작할 때(다시 불러올 때도) 짝 맞추기를 처음부터 다시 하고 1초마다 상태 파일을 쓴다 */
export function startDesk($: any, live: Live): void {
  deskId = live.desk || deskId
  deskSince = live.since
  deskLast = ''
  deskTint = ''
  desk?.cancel()
  desk = $.clock.every(DESK_MS, () => {
    if (!deskBusy) deskBusy = deskTick($).finally(() => (deskBusy = undefined))
  })
}

/** 세션이 끝날 때: 타이머를 멈추고, 도는 틱을 기다린 뒤 짝이면 바로 내려놓아 다른 창이 넘겨받게 한다 */
export async function stopDesk($: any): Promise<void> {
  desk?.cancel()
  desk = undefined
  await deskBusy
  // 화면 없는 세션(claude -p)은 끝날 때도 브리지를 찾지 않는다
  await releaseDesk($, await hasScreen($))
}

/** 사람이 보는 화면이 붙어 있는지. 화면이 없는 실행(claude -p, SDK)과 휴대폰만 붙은 세션은 아니다 */
async function hasScreen($: any): Promise<boolean> {
  try {
    return (await $.session.surfaces()).some((s: string) => s !== 'mobile')
  } catch {
    return false
  }
}

/** 브리지 폴더와 피킷 스크립트 위치를 한 번 찾는다. Windows와 WSL 밖에서는 빈 값이다 */
function findBridge($: any): Promise<string> {
  deskFound ??= lookBridge($)
  return deskFound
}

async function lookBridge($: any): Promise<string> {
  try {
    const { platform } = await $.session.info()
    const script = `${$.plugin.root}/desktop/peekit_pet.pyw`
    if (platform === 'windows') {
      // 엔진 규칙: $.env.get에는 이름을 글자 그대로 쓴다
      const local = String((await $.env.get('LOCALAPPDATA')) || '')
      const profile = String((await $.env.get('USERPROFILE')) || '')
      const base = local || (profile ? `${profile}/AppData/Local` : '')
      deskDir = base ? `${base.split(String.fromCharCode(92)).join('/')}/peekit/desktop` : ''
      deskScript = script.split('/').join(String.fromCharCode(92))
    } else if (platform === 'wsl') {
      const r = await $.process.run(
        ['powershell.exe', '-NoProfile', '-Command', "[Environment]::GetFolderPath('LocalApplicationData')"],
        { timeoutMs: 20000 },
      )
      const win = String(r.stdout ?? '').trim()
      const unix = win ? String((await $.process.run(['wslpath', '-u', win])).stdout ?? '').trim() : ''
      deskDir = unix ? `${unix}/peekit/desktop` : ''
      deskScript = String((await $.process.run(['wslpath', '-w', script])).stdout ?? '').trim()
    }
    deskVersion = String(JSON.parse(await $.fs.read(`${$.plugin.root}/.claude-plugin/plugin.json`)).version ?? '')
  } catch {
    // 찾지 못한 값은 비워 둔다
  }
  return deskDir
}

/** 읽는 쪽이 일부만 쓰인 파일을 보지 않도록 임시 파일에 쓰고 이름을 바꾼다.
 *  바탕화면 피킷이 읽는 중이라 바꾸지 못하면 실패하고, 부른 쪽이 다음 차례에 다시 쓴다 */
async function writeAtomic($: any, path: string, text: string): Promise<void> {
  const tmp = `${path}.${deskId}.tmp`
  await $.fs.write(tmp, text)
  await $.fs.rename(tmp, path)
}

/** 짝이면 내려놓는다: at과 active를 0으로 써서 바탕화면 피킷과 다른 창이 바로 알게 한다.
 *  짝인지는 state.json의 owner로만 본다 (다시 불러와 모듈 변수가 비어도 같은 답이다).
 *  look이 아니면 이미 찾은 브리지만 본다(화면 없는 세션은 브리지를 찾지도 않는다) */
async function releaseDesk($: any, look = false): Promise<void> {
  try {
    if (!(look ? await findBridge($) : deskFound && (await deskFound))) return
    const old = await readJson($, `${deskDir}/state.json`)
    if (old?.owner === deskId && old.at !== 0) await writeAtomic($, `${deskDir}/state.json`, JSON.stringify({ ...old, at: 0, active: 0 }))
    deskLast = ''
  } catch {
    // 못 쓰면 6초 뒤 바탕화면 피킷이 꺼진 상태로 본다
  }
}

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
  try {
    if (!(await current($))) return
    if (!(await hasScreen($))) {
      await releaseDesk($)
      return
    }
    if (!(await findBridge($))) return
    const now = await $.clock.now()
    const pet = await readJson($, `${deskDir}/pet.json`)
    rt.deskAlive = petAlive(pet, now)
    // 꾸미기 화면이 자동 띄우기 켬/끔을 그릴 수 있게 꺼 둔 표시를 화면 상태에 옮긴다
    const off = (await readJson($, `${deskDir}/pet_off.json`))?.off === true
    if (off !== ((await getUi($)).deskOff ?? false)) await setUi($, u => ({ ...u, deskOff: off }))
    if (rt.touched || !deskActive) {
      deskActive = now
      rt.touched = false
    }
    // 짝 정하기: 상태를 쓰는 창이 없거나(5초 넘게 조용하거나 내려놓음), 나보다 먼저 쓴 창이면 내가 맡는다
    const old = await readJson($, `${deskDir}/state.json`)
    const mine =
      !old ||
      old.owner === deskId ||
      typeof old.at !== 'number' ||
      now - old.at > DESK_TAKEOVER_MS ||
      deskActive > (old.active ?? 0)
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
    // 피킷이 떠 있지 않으면 저절로 띄운다 (6.1절의 조건)
    if (shouldLaunch(pet, off, now)) {
      deskLaunches++
      deskLaunchAt = now
      void launchDesk($).then(msg => {
        if (msg === T.cmd.deskNoUv || msg === T.cmd.deskUnsupported) deskBlocked = true
      })
    }
    const s = await getSettings($)
    if (s.tint !== deskTint) {
      await writeAtomic($, `${deskDir}/sprites.json`, spritesJson(s.tint))
      deskTint = s.tint
    }
    const core = await getCore($)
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
      plugin: { version: deskVersion, script: deskScript },
    })
    if (body !== deskLast || now - deskBeat > 2000) {
      // 그사이 세션이 끝났으면 쓰지 않는다 (끝낼 때 내려놓은 것을 덮지 않게)
      if (!(await current($))) return
      await writeAtomic($, `${deskDir}/state.json`, JSON.stringify({ ...JSON.parse(body), at: now }))
      deskLast = body
      deskBeat = now
    }
  } catch {
    // 바탕화면 피킷이 없어도 확장은 그대로 돈다. 쓰지 못한 파일은 다음 차례에 다시 쓴다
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
    if (line !== (await getLimits($))) await setLimits($, line)
  } catch {
    // 한도를 못 읽어도 그만
  }
}

/** 바탕화면 피킷의 부탁: 사용하기(연결부터) 또는 그만 쓰기 */
async function deskRequest($: any, action: string): Promise<void> {
  if (action === 'use') {
    if ((await getCore($)).link !== 'on' && !(await connect($))) return
    if (!isActive(await getCore($))) await apply($, await callTool($, TOOLS.setMode, { on: true }))
    await closeAll($)
    await setUi($, u => ({ ...u, hidden: false }))
  } else if (action === 'stop') {
    if (isActive(await getCore($))) await apply($, await callTool($, TOOLS.setMode, { on: false }))
  }
}

/** 피킷이 살아 있는지: pet.json 소식이 6초 안이고 닫힌 표시가 없다 */
function petAlive(pet: any, now: number): boolean {
  return !!pet && typeof pet.at === 'number' && now - pet.at < DESK_ALIVE_MS && pet.closed !== true
}

/** 저절로 띄울지: 꺼 두지 않았고, 떠 있지 않고, 이 세션이 시작된 뒤 이번만 닫기를 하지 않았고,
 *  이 모듈에서 띄우기가 막히지 않았고, 세 번보다 적게 띄웠고, 마지막으로 띄운 지 1분이 지났다.
 *  피킷이 비정상으로 끝나도(교체 실패, 강제 종료) 짝인 창이 다시 띄운다 */
function shouldLaunch(pet: any, off: boolean, now: number): boolean {
  if (off || petAlive(pet, now) || deskBlocked) return false
  if (pet?.closed === true && typeof pet.at === 'number' && pet.at >= deskSince) return false
  if (deskLaunches >= DESK_LAUNCH_MAX) return false
  return deskLaunches === 0 || now - deskLaunchAt >= DESK_LAUNCH_GAP_MS
}

/** 브리지를 못 찾았을 때 알릴 말: Windows와 WSL이 아니면 지원하지 않음, 그 밖에는 띄우지 못함 */
async function noBridge($: any): Promise<string> {
  try {
    const { platform } = await $.session.info()
    return platform === 'windows' || platform === 'wsl' ? T.cmd.deskFail : T.cmd.deskUnsupported
  } catch {
    return T.cmd.deskFail
  }
}

/** 사람이 다시 켜면 꺼 둔 표시를 지우고 띄운다 */
export async function openDesk($: any): Promise<string> {
  if (!(await findBridge($))) return noBridge($)
  await writeOff($, false)
  return launchDesk($)
}

/** 꾸미기의 자동 띄우기 켜기/끄기. 끄기는 피킷 창의 피킷 끄기와 같은 표시(pet_off.json)를 쓴다.
 *  켜면 꺼 둔 표시를 지우고, 바탕화면 피킷이 안 떠 있으면 바로 띄운다 */
export async function toggleDeskAuto($: any): Promise<void> {
  if (!(await findBridge($))) {
    $.ui.toast(await noBridge($))
    return
  }
  const off = !((await getUi($)).deskOff ?? false)
  if (off) {
    await writeOff($, true)
    $.ui.toast(T.cmd.deskAutoOff)
  } else if (rt.deskAlive) {
    await writeOff($, false)
    $.ui.toast(T.cmd.deskAutoOn)
  } else {
    $.ui.toast(await openDesk($))
  }
  await setUi($, u => ({ ...u, deskOff: off }))
}

async function writeOff($: any, off: boolean): Promise<void> {
  if (!(await findBridge($))) return
  try {
    await writeAtomic($, `${deskDir}/pet_off.json`, JSON.stringify(off ? { off: true, at: await $.clock.now() } : { off: false }))
  } catch {
    // 표시를 못 써도 띄우기는 한다
  }
}

// 윈도우에 uv가 없을 때 PowerShell이 돌려주는 종료 코드
const NO_UV = 3

/** 윈도우 바탕화면에 피킷을 띄운다. Windows와 WSL만 지원한다.
 *  윈도우 쪽 uv가 uv 관리 파이썬(tkinter가 들어 있다)으로 실행한다. WSL에서도 윈도우 쪽 uv를 쓴다.
 *  엔진의 process.run은 끝날 때까지 기다리고 spawn은 모듈과 함께 죽어서, PowerShell Start-Process로 이 세션과 떼어 띄운다.
 *  uvw(콘솔 없는 uv)가 없으면 uv를 숨긴 창으로 띄운다.
 *  프로젝트 환경은 쓰지 않는다(--no-project). WSL에서 플러그인 폴더의 .venv는 Linux MCP 서버의 것이라 윈도우 uv가 건드리면 안 된다.
 *  이미 떠 있으면 피킷 쪽이 알아서 하나만 남긴다 */
async function launchDesk($: any): Promise<string> {
  try {
    const { platform } = await $.session.info()
    if (platform !== 'windows' && platform !== 'wsl') return T.cmd.deskUnsupported
    await findBridge($)
    const win = deskScript
    if (!win) return T.cmd.deskFail
    const r = await $.process.run(['powershell.exe', '-NoProfile', '-Command', startCommand(win)], { timeoutMs: 20000 })
    if (r.exitCode === NO_UV) return T.cmd.deskNoUv
    return r.exitCode === 0 ? T.cmd.desk : T.cmd.deskFail
  } catch (err) {
    return `${T.cmd.deskFail} (${errText(err)})`
  }
}

/** PowerShell 한 줄: uvw, 없으면 uv(숨긴 창)로 스크립트를 GUI 스크립트로 띄운다. 둘 다 없으면 NO_UV로 끝난다 */
export function startCommand(win: string): string {
  // PowerShell 작은따옴표 글 안의 작은따옴표는 두 번 쓴다. 큰따옴표는 Start-Process가 경로의 빈칸을 나누지 않게 한다
  const path = `'"${win.split("'").join("''")}"'`
  // if, elseif, else는 한 문장이라 ;로 끊으면 안 된다
  const pick = [
    'if (Get-Command uvw -ErrorAction SilentlyContinue) { Start-Process uvw -ArgumentList $a }',
    'elseif (Get-Command uv -ErrorAction SilentlyContinue) { Start-Process uv -ArgumentList $a -WindowStyle Hidden }',
    `else { exit ${NO_UV} }`,
  ].join(' ')
  return `$a = @('run', '--no-project', '--managed-python', '--gui-script', ${path}); ${pick}`
}
