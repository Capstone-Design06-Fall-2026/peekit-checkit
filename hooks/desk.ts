// 바탕화면 피킷과 이야기하기.
// Windows 사용자 상태 폴더의 peekit\desktop 폴더(브리지)의 파일로 바탕화면 피킷(desktop/peekit_pet.pyw)과 이야기한다.
// 플러그인 버전마다 설치 폴더가 달라도 브리지는 하나다. WSL의 플러그인도 Windows 쪽 같은 폴더를 쓴다.
//   win.<창 ID>.json 화면이 붙은 창마다 1초마다(바뀌었거나 2초가 지나면) 쓰는 지금 상태. 이 창만 쓴다
//   sprites.json 피킷 그림 (표정별 픽셀 덩어리, 고른 색). 피킷이 고른 짝(pet.json의 owner)만 쓴다
//   pet.json     바탕화면 피킷이 쓰는 떠 있다는 표시와 고른 짝
//   request.json 바탕화면 피킷이 보낸 부탁 (use 사용하기, stop 그만 쓰기)과 처리할 창(owner)
//   pet_off.json 사람이 자동 띄우기를 꺼 두었는지 (피킷 창의 자동으로 띄우지 않기, 꾸미기의 자동 띄우기 끄기)
// 사람이 보는 화면(터미널, VS Code 창, 데스크톱 앱)이 붙은 창만 창 파일을 쓰고, 짝은 바탕화면 피킷이 고른다.
// 화면이 모두 떨어지거나 세션이 끝나면 창 파일을 지운다. 파일은 임시 파일에 쓴 뒤 이름을 바꿔 한 번에 바꾼다.
// 상태와 전이는 specs/009-plugin-lifecycle/state-machine.md의 6절을 따른다.

import { closeAll } from './actions'
import { TOOLS, isActive, moodOf } from './contract'
import { T } from './copy'
import { errText, lineOf } from './format'
import { apply, callTool, connect } from './link'
import { MOODS, runsOf } from './sprite'
import type { Live } from '../types'
import { DESK_MS, claimHandled, current, getCore, getLimits, getSettings, getUi, rt, setLimits, setLive, setUi } from './state'

let desk: { cancel(): void } | undefined
// 브리지 폴더. 처음 화면이 붙었을 때 찾는다. 찾지 못하면 빈 값이고 바탕화면 연동만 멈춘다. 30초 뒤 다시 찾는다
let deskDir = ''
let deskFound: Promise<string> | undefined
let deskLookAt = 0
// 바탕화면 피킷이 실행할 수 있는 Windows 경로의 이 버전 피킷 스크립트, 이 플러그인 버전
let deskScript = ''
let deskVersion = ''
// 마지막으로 쓴 창 파일 내용. GONE이면 창 파일을 지웠다
let deskLast = ''
let deskBeat = 0
let deskTint = ''
let limitTick = 0
// 수명 값(live)의 모듈 사본: 창 ID, 세션 시작 시각, 최근 사용 시각, 창 파일 위치, 처리한 부탁
let deskId = Math.random().toString(36).slice(2, 10)
let deskSince = 0
let deskActive = 0
let deskWin = ''
let deskHandled = ''
// 저절로 띄우기: 이 모듈에서 연달아 띄운 횟수와 마지막 시각, 띄워도 소용없는 환경인지(uv 없음, 지원하지 않는 OS)
let deskLaunches = 0
let deskLaunchAt = 0
let deskBlocked = false
// 지금 도는 틱. 틱끼리 겹치지 않게 한다
let deskBusy: Promise<void> | undefined

const GONE = 'gone'
// 읽기 실패(쓰는 중, Windows 공유 위반). 파일 없음(null)과 다르다
const FAIL = 'fail'

export const DESK_ALIVE_MS = 6000
export const DESK_LAUNCH_MAX = 3
export const DESK_LAUNCH_GAP_MS = 60000
export const DESK_LOOK_AGAIN_MS = 30000
export const DESK_RELEASE_MS = 200
export const DESK_REQUEST_MS = 120000

/** 세션을 시작할 때(다시 불러올 때도) 수명 값을 받아 1초마다 창 파일을 쓴다 */
export function startDesk($: any, live: Live): void {
  deskId = live.desk || deskId
  deskSince = live.since
  deskActive = live.active
  deskWin = live.winPath
  deskHandled = live.handled
  deskLast = ''
  deskTint = ''
  desk?.cancel()
  desk = $.clock.every(DESK_MS, () => {
    if (!deskBusy) deskBusy = deskTick($).finally(() => (deskBusy = undefined))
  })
}

/** 세션이 끝날 때: 타이머를 멈추고, 도는 틱을 기다리지 않고 창 파일을 한 번 지운다(200ms까지).
 *  위치는 수명 값에 있어 다시 불러온 직후에도 브리지를 찾지 않는다. 도는 틱이 나중에 쓰면 그 틱이 지운다 */
export async function stopDesk($: any): Promise<void> {
  desk?.cancel()
  desk = undefined
  if (deskWin) await removeWin($, DESK_RELEASE_MS)
}

/** 창 파일을 지운다. limit을 주면 그만큼만 기다린다 */
async function removeWin($: any, limit = 0): Promise<void> {
  const path = deskWin
  deskLast = GONE
  let timer: { cancel(): void } | undefined
  try {
    const gone = $.fs.remove(path).catch(() => undefined)
    await (limit ? Promise.race([gone, new Promise<void>(done => (timer = $.clock.after(limit, done)))]) : gone)
  } catch {
    // 못 지우면 6초 뒤 피킷이 이 창을 무시하고, 5분 뒤 지운다
  } finally {
    timer?.cancel()
  }
}

/** 사람이 보는 화면이 붙어 있는지. 화면이 없는 실행(claude -p, SDK)과 휴대폰만 붙은 세션은 아니다 */
async function hasScreen($: any): Promise<boolean> {
  try {
    return (await $.session.surfaces()).some((s: string) => s !== 'mobile')
  } catch {
    return false
  }
}

/** 브리지 폴더와 피킷 스크립트 위치를 찾는다. Windows와 WSL 밖에서는 빈 값이다. 못 찾았으면 30초 뒤 다시 찾는다 */
async function findBridge($: any): Promise<string> {
  if (deskFound && !deskDir && (await $.clock.now()) >= deskLookAt) deskFound = undefined
  deskFound ??= lookBridge($)
  return deskFound
}

async function lookBridge($: any): Promise<string> {
  deskLookAt = Number.MAX_SAFE_INTEGER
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
  if (!deskDir) deskLookAt = (await $.clock.now()) + DESK_LOOK_AGAIN_MS
  return deskDir
}

/** 읽는 쪽이 일부만 쓰인 파일을 보지 않도록 임시 파일에 쓰고 이름을 바꾼다.
 *  바탕화면 피킷이 읽는 중이라 바꾸지 못하면 실패하고, 부른 쪽이 다음 차례에 다시 쓴다 */
async function writeAtomic($: any, path: string, text: string): Promise<void> {
  const tmp = `${path}.${deskId}.tmp`
  await $.fs.write(tmp, text)
  await $.fs.rename(tmp, path)
}

function spritesJson(tint: string): string {
  const moods: Record<string, unknown> = {}
  for (const mood of MOODS) moods[mood] = runsOf('big', mood, { tint })
  return JSON.stringify({ v: 1, tint, moods })
}

/** 브리지 파일 읽기: 없으면 null, 읽지 못하면(쓰는 중, Windows 공유 위반, 깨진 글) FAIL, 그 밖에는 내용 */
async function readJson($: any, file: string): Promise<any> {
  try {
    if (!(await $.fs.exists(file))) return null
    return JSON.parse(await $.fs.read(file))
  } catch {
    return FAIL
  }
}

async function deskTick($: any): Promise<void> {
  try {
    if (!(await current($))) return
    if (!(await hasScreen($))) {
      // 화면이 모두 떨어졌다: 쓴 창 파일을 한 번 지운다. 브리지를 새로 찾지는 않는다
      if (deskWin && deskLast !== GONE) await removeWin($)
      return
    }
    if (!(await findBridge($))) return
    const now = await $.clock.now()
    const pet = await readJson($, `${deskDir}/pet.json`)
    const offFile = await readJson($, `${deskDir}/pet_off.json`)
    const petData = pet && pet !== FAIL ? pet : null
    if (pet !== FAIL) rt.deskAlive = petAlive(petData, now)
    // 피킷이 뜬 것을 보면 연달아 띄운 횟수를 다시 센다
    if (rt.deskAlive) deskLaunches = 0
    const off = offFile !== FAIL && offFile?.off === true
    // 꾸미기 화면이 자동 띄우기 켬/끔을 그릴 수 있게 꺼 둔 표시를 화면 상태에 옮긴다 (읽지 못한 틱은 그대로 둔다)
    if (offFile !== FAIL && off !== ((await getUi($)).deskOff ?? false)) await setUi($, u => ({ ...u, deskOff: off }))
    if (rt.touched) {
      deskActive = now
      rt.touched = false
      await setLive($, { active: now })
    }
    // 실제 구독 한도(5시간, 7일 창)를 5초마다 읽는다. 구독이 아니면 비어 있다
    if (limitTick++ % 5 === 0) void readLimits($)
    // 피킷이 떠 있지 않으면 짝인지와 상관없이 저절로 띄운다 (6.1절). 여럿이 띄워도 피킷은 하나만 남는다.
    // 피킷 파일을 읽지 못한 틱에서는 판단하지 않는다 (떠 있는 피킷을 꺼진 것으로 잘못 보지 않게)
    if (pet !== FAIL && offFile !== FAIL && shouldLaunch(petData, off, now)) {
      deskLaunches++
      deskLaunchAt = now
      void launchDesk($, true).then(msg => {
        if (msg === T.cmd.deskNoUv || msg === T.cmd.deskUnsupported) deskBlocked = true
      })
    }
    await takeRequest($, now)
    // 그림은 피킷이 고른 짝만 쓴다. 짝이 바뀌어 다시 맡으면 다시 쓴다
    if (petData?.owner !== deskId) deskTint = ''
    const s = await getSettings($)
    if (petData?.owner === deskId && s.tint !== deskTint) {
      await writeAtomic($, `${deskDir}/sprites.json`, spritesJson(s.tint))
      deskTint = s.tint
    }
    const core = await getCore($)
    const v = core.status?.verdict
    const body = JSON.stringify({
      desk: deskId,
      active: deskActive,
      link: core.link,
      mode: core.status?.mode ?? 'off',
      mood: moodOf(core),
      verdict: v ? { code: v.code, title: v.title } : null,
      line: lineOf(core),
      savings: core.status ? { tokens: core.status.savings.tokens, usd: core.status.savings.usd ?? null, checks: core.status.savings.checks ?? 0 } : null,
      handled: deskHandled,
      plugin: { version: deskVersion, script: deskScript },
    })
    if (body !== deskLast || now - deskBeat > 2000) {
      // 그사이 세션이 끝났거나 다시 불러왔으면 쓰지 않는다
      if (!(await current($))) return
      const path = `${deskDir}/win.${deskId}.json`
      await writeAtomic($, path, JSON.stringify({ ...JSON.parse(body), at: now }))
      // 쓰는 동안 세션이 끝났으면 끝낼 때의 지우기보다 늦게 쓴 것이다. 이 틱이 지운다
      if (rt.stopped) {
        await $.fs.remove(path).catch(() => undefined)
        return
      }
      deskLast = body
      deskBeat = now
      if (deskWin !== path) {
        deskWin = path
        await setLive($, { winPath: path })
      }
    }
  } catch {
    // 바탕화면 피킷이 없어도 확장은 그대로 돈다. 쓰지 못한 파일은 다음 차례에 다시 쓴다
  }
}

/** 피킷이 이 창에 보낸 부탁을 한 번만 처리한다: owner가 이 창이고, 처리한 적 없는 id이고, 2분 안이다.
 *  처리한 id는 수명 값에 두어 다시 불러와도 다시 처리하지 않고, 창 파일의 handled로 피킷에게 알린다 */
async function takeRequest($: any, now: number): Promise<void> {
  const req = await readJson($, `${deskDir}/request.json`)
  if (!req || req === FAIL || req.owner !== deskId || typeof req.id !== 'string' || req.id === deskHandled) return
  if (typeof req.at !== 'number' || now - req.at >= DESK_REQUEST_MS) return
  if (!(await claimHandled($, req.id))) return
  deskHandled = req.id
  // 연결은 오래 걸릴 수 있다. 기다리지 않아야 창 파일이 계속 갱신되고 handled도 바로 알린다
  void deskRequest($, String(req.action ?? ''))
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
  try {
    if (action === 'use') {
      if ((await getCore($)).link !== 'on' && !(await connect($))) return
      if (!isActive(await getCore($))) await apply($, await callTool($, TOOLS.setMode, { on: true }))
      await closeAll($)
      await setUi($, u => ({ ...u, hidden: false }))
    } else if (action === 'stop') {
      if (isActive(await getCore($))) await apply($, await callTool($, TOOLS.setMode, { on: false }))
    }
  } catch (err) {
    $.ui.toast(errText(err))
  }
}

/** 피킷이 살아 있는지: pet.json 소식이 6초 안이고 닫힌 표시가 없다 */
function petAlive(pet: any, now: number): boolean {
  return !!pet && typeof pet.at === 'number' && now - pet.at < DESK_ALIVE_MS && pet.closed !== true
}

/** 저절로 띄울지: 꺼 두지 않았고, 떠 있지 않고, 이 세션이 시작된 뒤 이번만 닫기를 하지 않았고,
 *  이 모듈에서 띄우기가 막히지 않았고, 연달아 세 번보다 적게 띄웠고, 마지막으로 띄운 지 1분이 지났다.
 *  피킷이 비정상으로 끝나도(교체 실패, 강제 종료) 화면이 붙은 창이 다시 띄운다 */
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
  return launchDesk($, false)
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
 *  이미 떠 있으면 피킷 쪽이 알아서 하나만 남긴다. auto는 저절로 띄운 것이다(--auto: 피킷이 꺼짐 설정을 보고 끝날 수 있다) */
async function launchDesk($: any, auto: boolean): Promise<string> {
  try {
    const { platform } = await $.session.info()
    if (platform !== 'windows' && platform !== 'wsl') return T.cmd.deskUnsupported
    await findBridge($)
    const win = deskScript
    if (!win) return T.cmd.deskFail
    const r = await $.process.run(['powershell.exe', '-NoProfile', '-Command', startCommand(win, auto)], { timeoutMs: 20000 })
    if (r.exitCode === NO_UV) return T.cmd.deskNoUv
    return r.exitCode === 0 ? T.cmd.desk : T.cmd.deskFail
  } catch (err) {
    return `${T.cmd.deskFail} (${errText(err)})`
  }
}

/** PowerShell 한 줄: uvw, 없으면 uv(숨긴 창)로 스크립트를 GUI 스크립트로 띄운다. 둘 다 없으면 NO_UV로 끝난다 */
export function startCommand(win: string, auto = false): string {
  // PowerShell 작은따옴표 글 안의 작은따옴표는 두 번 쓴다. 큰따옴표는 Start-Process가 경로의 빈칸을 나누지 않게 한다
  const path = `'"${win.split("'").join("''")}"'`
  // if, elseif, else는 한 문장이라 ;로 끊으면 안 된다
  const pick = [
    'if (Get-Command uvw -ErrorAction SilentlyContinue) { Start-Process uvw -ArgumentList $a }',
    'elseif (Get-Command uv -ErrorAction SilentlyContinue) { Start-Process uv -ArgumentList $a -WindowStyle Hidden }',
    `else { exit ${NO_UV} }`,
  ].join(' ')
  return `$a = @('run', '--no-project', '--managed-python', '--gui-script', ${path}${auto ? ", '--auto'" : ''}); ${pick}`
}
