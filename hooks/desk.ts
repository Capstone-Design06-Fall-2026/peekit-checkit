// 바탕화면 피킷과 이야기하기 (브리지 2판: 세션 프로세스마다 피킷 하나).
// Windows 사용자 상태 폴더의 peekit\desktop 폴더(브리지)의 주인별 파일로 바탕화면 피킷(desktop/peekit_pet.pyw)과 이야기한다.
//   lease.<d>.json   0.5초마다 이 모듈이 올리는 박동 {seq, end?}. 주인이 살아 있음을 알린다
//   win.<d>.json     1초마다(바뀌었거나 2초가 지나면) 쓰는 지금 상태 (name, folder 포함)
//   sprites.<d>.json 피킷 그림 (표정별 픽셀 덩어리, 고른 색)
//   pet.<d>.json     바탕화면 피킷이 쓰는 신호 {seq, pid, v, x, y} 또는 끝난 기록 {exit, x, y}
//   request.<d>.json 바탕화면 피킷이 보낸 부탁 {id, action}
//   pet_off.json     모든 세션이 함께 쓰는 자동 띄우기 꺼짐 설정
//   pet.json         이전 설계(0.5.x) 세션이 옛 피킷을 다시 띄우지 못하게 쓰는 표시
// 상태와 전이는 specs/004-claude-code-plugin/state-machine.md의 6절을 따른다. 파일 형식은 specs/005-desktop-pet/contracts/bridge.md.

import type { Live } from '../types'
import { closeAll } from './actions'
import { TOOLS, isActive, moodOf } from './contract'
import { T } from './copy'
import { errText, lineOf } from './format'
import { apply, callTool, connect } from './link'
import { MOODS, runsOf } from './sprite'
import { DESK_MS, claimHandled, current, getCore, getLimits, getSettings, getUi, rt, setLimits, setLive, setUi } from './state'

type LeaseState = 'QUIET' | 'BEATING' | 'ENDED'
type Pos = { x: number; y: number }

let leaseTimer: { cancel(): void } | undefined
let leaseBusy: Promise<void> | undefined
let leaseState: LeaseState = 'QUIET'
let leaseSeq = 0
let leaseSeqLoaded = false

let desk: { cancel(): void } | undefined
// 브리지 폴더. 처음 화면이 붙었을 때 찾는다. 다시 불러온 모듈은 live.bridge로 이어받아 다시 찾지 않는다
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
// 수명 값(live)의 모듈 사본
let deskId = ''
let deskPid = ''
let deskPidStart = ''
let deskDistro = ''
let deskClosed = false
let deskWin = ''
let deskHandled = ''
// 피킷 신호 관찰 (M의 시계로만 잰다)
let petLastSeq: number | null = null
let petSeenAt = 0
let petEverSeen = false
let petLastPos: Pos | null = null
let needRelaunch = false
// 저절로 띄우기: 연달아 띄운 횟수와 마지막 시각, 띄워도 소용없는 환경인지(uv 없음, 지원하지 않는 OS)
let deskLaunches = 0
let deskLaunchAt = 0
let deskBlocked = false
// 이전 설계(0.5.x) 정리: 5초마다 확인, --cleanup은 이 M에서 한 번만
let legacyCleaned = false
let legacyTickAt = 0
// 지금 도는 틱. 틱끼리 겹치지 않게 한다
let deskBusy: Promise<void> | undefined

const GONE = 'gone'
// 읽기 실패(쓰는 중, Windows 공유 위반). 파일 없음(null)과 다르다
const FAIL = 'fail'

export const LEASE_MS = 500
export const DESK_ALIVE_MS = 3000
export const DESK_LAUNCH_MAX = 3
export const DESK_LAUNCH_GAP_MS = 60000
export const DESK_LOOK_AGAIN_MS = 30000
export const DESK_RELEASE_MS = 200
export const LEGACY_MARK_MS = 5000
export const LEGACY_ALIVE_MS = 10000

/** /proc/<pid>/stat에서 시작 값(22번째, 이름 괄호 뒤 20번째)을 읽는다 */
export function parseProcStatStart(stat: string): string {
  const end = stat.lastIndexOf(')')
  if (end < 0) return ''
  const fields = stat.slice(end + 1).trim().split(/\s+/)
  const start = fields[19] ?? ''
  return /^\d+$/.test(start) ? start : ''
}

/** 작업 폴더 경로의 마지막 이름 */
export function folderName(folder: string): string {
  const trimmed = folder.replace(/[\\/]+$/, '')
  if (!trimmed) return folder ? '/' : ''
  const parts = trimmed.split(/[\\/]/)
  return parts[parts.length - 1] ?? ''
}

/** 주인 프로세스 정보(live.pid 등)를 모듈 사본에 반영한다 */
export function setDeskOwner(pid: string, pidStart: string, distro: string): void {
  deskPid = pid
  deskPidStart = pidStart
  deskDistro = distro
}

/** 세션을 시작할 때(다시 불러올 때도): 박동 타이머와 바탕화면 틱을 바로 건다.
 *  live.bridge가 이미 있고 화면이 있으면 브리지를 다시 찾지 않고 바로 박동을 잇는다 */
export function startDesk($: any, live: Live): void {
  deskId = live.desk || deskId
  deskDir = live.bridge || ''
  deskScript = live.script || ''
  deskVersion = ''
  deskFound = deskDir ? Promise.resolve(deskDir) : undefined
  deskLookAt = 0
  deskPid = live.pid || ''
  deskPidStart = live.pidStart || ''
  deskDistro = live.distro || ''
  deskClosed = live.deskClosed === true
  deskWin = live.winPath || ''
  deskHandled = live.handled || ''
  deskLast = ''
  deskBeat = 0
  deskTint = ''
  limitTick = 0
  petLastSeq = null
  petSeenAt = 0
  petEverSeen = false
  petLastPos = null
  needRelaunch = false
  deskLaunches = 0
  deskLaunchAt = 0
  deskBlocked = false
  legacyCleaned = false
  legacyTickAt = 0
  rt.deskAlive = false

  leaseState = 'QUIET'
  leaseSeq = 0
  leaseSeqLoaded = false
  leaseTimer?.cancel()
  leaseTimer = $.clock.every(LEASE_MS, () => {
    if (!leaseBusy) leaseBusy = leaseTick($).finally(() => (leaseBusy = undefined))
  })
  desk?.cancel()
  desk = $.clock.every(DESK_MS, () => {
    if (!deskBusy) deskBusy = deskTick($).finally(() => (deskBusy = undefined))
  })
  // 다시 불러온 M: 브리지가 이미 있으면 바로 박동을 잇는다(1절 적재 행)
  if (deskDir) {
    leaseBusy = resumeBeating($).finally(() => (leaseBusy = undefined))
  }
}

async function resumeBeating($: any): Promise<void> {
  try {
    if (leaseState !== 'QUIET') return
    if (!(await current($))) return
    if (!(await hasScreen($))) return
    if (leaseState !== 'QUIET' || rt.stopped) return
    leaseState = 'BEATING'
    await writeLeaseBeat($)
  } catch {
    // 다음 박동 타이머가 다시 시도한다
  }
}

function effectiveBridgeDir(): string {
  if (deskDir) return deskDir
  if (deskWin) {
    const idx = deskWin.lastIndexOf('/')
    if (idx > 0) return deskWin.slice(0, idx)
  }
  return ''
}

function leasePath(dir: string): string {
  return `${dir}/lease.${deskId}.json`
}

/** 세션이 끝날 때(/clear, /resume 제외): 박동과 틱을 멈추고 200ms 안에 끝 표시를 쓰고 창·그림 파일을 지운다 */
export async function stopDesk($: any): Promise<void> {
  leaseState = 'ENDED'
  leaseTimer?.cancel()
  leaseTimer = undefined
  desk?.cancel()
  desk = undefined
  const dir = effectiveBridgeDir()
  const jobs: Promise<void>[] = []
  if (dir) {
    jobs.push(writeLeaseEnd($, dir))
    jobs.push($.fs.remove(`${dir}/sprites.${deskId}.json`).catch(() => undefined))
  }
  if (deskWin) jobs.push(removeWin($))
  if (!jobs.length) return
  let timer: { cancel(): void } | undefined
  try {
    await Promise.race([
      Promise.all(jobs).then(() => undefined),
      new Promise<void>(done => (timer = $.clock.after(DESK_RELEASE_MS, done))),
    ])
  } catch {
    // 200ms를 넘기지 않는다
  } finally {
    timer?.cancel()
  }
}

async function writeLeaseBeat($: any): Promise<void> {
  if (leaseState !== 'BEATING') return
  if (!(await current($))) return
  const dir = effectiveBridgeDir()
  if (!dir) return
  const path = leasePath(dir)
  if (!leaseSeqLoaded) {
    const prev = await readJson($, path)
    if (prev && prev !== FAIL && typeof prev.seq === 'number' && prev.seq > 0) {
      leaseSeq = Math.max(leaseSeq, Math.floor(prev.seq))
    }
    leaseSeqLoaded = true
  }
  if (leaseState !== 'BEATING' || rt.stopped) {
    if (leaseState === 'ENDED' || rt.stopped) await writeLeaseEnd($, dir)
    return
  }
  const nextSeq = ++leaseSeq
  try {
    await writeAtomic($, path, JSON.stringify({ seq: nextSeq }))
  } catch {
    // 실패하면 다음 박동이 다시 쓴다
    return
  }
  // 이름을 바꾼 직후 ENDED이면 끝 표시를 다시 쓴다(끝 표시가 언제나 마지막 쓰기)
  if (leaseState === 'ENDED' || rt.stopped) {
    await writeLeaseEnd($, dir)
  }
}

async function writeLeaseEnd($: any, dir: string): Promise<void> {
  const path = leasePath(dir)
  const nextSeq = ++leaseSeq
  try {
    await writeAtomic($, path, JSON.stringify({ seq: nextSeq, end: true }))
  } catch {
    await $.fs.remove(path).catch(() => undefined)
  }
}

async function leaseTick($: any): Promise<void> {
  try {
    if (leaseState !== 'BEATING') return
    if (!(await current($))) return
    if (!(await hasScreen($))) {
      await detachScreen($)
      return
    }
    await writeLeaseBeat($)
  } catch {
    // 다음 박동에서 다시 쓴다
  }
}

/** 화면이 모두 떨어졌을 때: 끝 표시를 쓰고 창·그림 파일을 지운 뒤 QUIET로 간다(1절 화면 없음 행) */
async function detachScreen($: any): Promise<void> {
  const wasBeating = leaseState === 'BEATING'
  if (wasBeating) leaseState = 'QUIET'
  const dir = effectiveBridgeDir()
  if (wasBeating && dir) {
    await writeLeaseEnd($, dir)
    await $.fs.remove(`${dir}/sprites.${deskId}.json`).catch(() => undefined)
  }
  if (deskWin && deskLast !== GONE) await removeWin($)
  deskTint = ''
  petLastSeq = null
  petSeenAt = 0
  petEverSeen = false
  needRelaunch = false
  deskLaunches = 0
  rt.deskAlive = false
}

/** 창 파일을 지운다 */
async function removeWin($: any): Promise<void> {
  const path = deskWin
  deskLast = GONE
  try {
    await $.fs.remove(path)
  } catch {
    // 못 지워도 1시간 뒤 정리가 지운다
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

async function loadPluginVersion($: any): Promise<string> {
  if (deskVersion) return deskVersion
  try {
    deskVersion = String(JSON.parse(await $.fs.read(`${$.plugin.root}/.claude-plugin/plugin.json`)).version ?? '')
  } catch {
    deskVersion = ''
  }
  return deskVersion
}

/** 브리지 폴더와 피킷 스크립트 위치를 찾는다. live.bridge가 이미 있으면 브리지를 다시 찾지 않는다 */
async function findBridge($: any): Promise<string> {
  if (deskDir) {
    await ensureScriptAndVersion($)
    return deskDir
  }
  if (deskFound && !deskDir && (await $.clock.now()) >= deskLookAt) deskFound = undefined
  deskFound ??= lookBridge($)
  return deskFound
}

async function ensureScriptAndVersion($: any): Promise<void> {
  const ver = await loadPluginVersion($)
  try {
    const { platform } = await $.session.info()
    const script = `${$.plugin.root}/desktop/peekit_pet.pyw`
    if (platform === 'windows') {
      const winScript = script.split('/').join(String.fromCharCode(92))
      if (deskScript !== winScript) {
        deskScript = winScript
        await setLive($, { script: deskScript })
      }
    } else if (platform === 'wsl') {
      // 업데이트로 새 버전 폴더에서 다시 읽었을 때만 wslpath를 다시 부른다
      const versionChanged = Boolean(ver && String($.plugin.root).includes(ver) && deskScript && !deskScript.includes(ver))
      if (!deskScript || versionChanged) {
        const winScript = String((await $.process.run(['wslpath', '-w', script])).stdout ?? '').trim()
        if (winScript && winScript !== deskScript) {
          deskScript = winScript
          await setLive($, { script: deskScript })
        }
      }
    }
  } catch {
    // 스크립트를 못 찾아도 박동은 계속 쓴다
  }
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
    await loadPluginVersion($)
  } catch {
    // 찾지 못한 값은 비워 둔다
  }
  if (deskDir) {
    await setLive($, { bridge: deskDir, script: deskScript })
  } else {
    deskLookAt = (await $.clock.now()) + DESK_LOOK_AGAIN_MS
  }
  return deskDir
}

/** 읽는 쪽이 일부만 쓰인 파일을 보지 않도록 임시 파일에 쓰고 이름을 바꾼다 */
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

async function getCwd($: any): Promise<string> {
  try {
    return String((await $.session.cwd()) ?? '')
  } catch {
    return ''
  }
}

async function deskTick($: any): Promise<void> {
  try {
    if (!(await current($))) return
    if (!(await hasScreen($))) {
      await detachScreen($)
      return
    }
    if (!(await findBridge($))) return
    // QUIET -> BEATING (1절 QUIET 행)
    if (leaseState === 'QUIET') {
      leaseState = 'BEATING'
      await writeLeaseBeat($)
      if (leaseState !== 'BEATING' || rt.stopped) return
    }
    const now = await $.clock.now()
    // 1. pet_off.json과 pet.<d>.json을 읽는다
    const petFile = `${deskDir}/pet.${deskId}.json`
    const pet = await readJson($, petFile)
    const offFile = await readJson($, `${deskDir}/pet_off.json`)
    const readFailed = pet === FAIL || offFile === FAIL
    const off = offFile !== FAIL && offFile?.off === true
    if (offFile !== FAIL && off !== ((await getUi($)).deskOff ?? false)) {
      await setUi($, u => ({ ...u, deskOff: off }))
    }

    // 2. pet.<d>.json을 본다(M의 시계)
    if (pet !== FAIL) {
      if (pet && typeof pet.exit === 'string') {
        const exitKind = pet.exit
        if (typeof pet.x === 'number' && typeof pet.y === 'number') {
          petLastPos = { x: pet.x, y: pet.y }
        }
        if (exitKind === 'closed') {
          deskClosed = true
          await setLive($, { deskClosed: true })
          needRelaunch = false
          petEverSeen = false
          petSeenAt = 0
          rt.deskAlive = false
        } else if (exitKind === 'off') {
          needRelaunch = false
          petEverSeen = false
          petSeenAt = 0
          rt.deskAlive = false
        } else if (exitKind === 'replaced') {
          needRelaunch = false
          petLastSeq = null
        } else if (exitKind === 'owner' || exitKind === 'lease') {
          needRelaunch = true
          petEverSeen = false
          petSeenAt = 0
          rt.deskAlive = false
        }
        await $.fs.remove(petFile).catch(() => undefined)
      } else if (pet && typeof pet.seq === 'number') {
        if (pet.seq !== petLastSeq) {
          petLastSeq = pet.seq
          petSeenAt = now
          petEverSeen = true
          needRelaunch = false
          if (typeof pet.x === 'number' && typeof pet.y === 'number') {
            petLastPos = { x: pet.x, y: pet.y }
          }
        }
      }
      const alive = petSeenAt > 0 && now - petSeenAt < DESK_ALIVE_MS
      if (!alive && petEverSeen && petSeenAt > 0 && now - petSeenAt >= DESK_ALIVE_MS) {
        // 피킷을 본 뒤 3초 동안 seq가 멈춤 -> 사람이 닫지 않았는데 끝남
        needRelaunch = true
        petEverSeen = false
        petSeenAt = 0
      }
      rt.deskAlive = alive
      if (alive) deskLaunches = 0
    }

    // 실제 구독 한도(5시간, 7일 창)를 5초마다 읽는다
    if (limitTick++ % 5 === 0) void readLimits($)

    // 3. 띄우기 판단 (2.1) — 읽기 실패한 틱에서는 하지 않는다
    if (!readFailed) {
      const plan = launchPlan(off, now)
      if (plan) {
        deskLaunches++
        deskLaunchAt = now
        needRelaunch = false
        petEverSeen = false
        petLastSeq = null
        deskTint = ''
        if (leaseState !== 'BEATING') {
          leaseState = 'BEATING'
          await writeLeaseBeat($)
        }
        void launchDesk($, true, plan.pos).then(msg => {
          if (msg === T.cmd.deskNoUv || msg === T.cmd.deskUnsupported) deskBlocked = true
        })
      }
    }

    // 4. 이전 설계 정리 (2.2, 5초마다) — 읽기 실패한 틱에서는 하지 않는다
    if (!readFailed && (legacyTickAt === 0 || now - legacyTickAt >= LEGACY_MARK_MS)) {
      legacyTickAt = now
      await tickLegacyCleanup($, now)
    }

    // 5. 주인별 부탁 처리
    await takeRequest($)

    // 6. 색이 바뀌었으면 sprites.<d>.json을 쓴다
    const s = await getSettings($)
    if (s.tint !== deskTint) {
      await writeAtomic($, `${deskDir}/sprites.${deskId}.json`, spritesJson(s.tint))
      deskTint = s.tint
    }

    // 7. 창 파일 win.<d>.json을 내용이 바뀌었거나 2초가 지났으면 쓴다
    const core = await getCore($)
    const v = core.status?.verdict
    const folder = await getCwd($)
    const body = JSON.stringify({
      desk: deskId,
      name: folderName(folder),
      folder,
      link: core.link,
      mode: core.status?.mode ?? 'off',
      mood: moodOf(core),
      verdict: v ? { code: v.code, title: v.title } : null,
      line: lineOf(core),
      savings: core.status ? { tokens: core.status.savings.tokens, usd: core.status.savings.usd ?? null, checks: core.status.savings.checks ?? 0 } : null,
      // 미리 보기나 가짜 서버의 숫자면 피킷이 절약 문장에 (연습)을 붙인다 (bridge.md 창 상태)
      practice: core.status?.practice === true,
      handled: deskHandled,
      plugin: { version: deskVersion, script: deskScript },
    })
    if (body !== deskLast || now - deskBeat > 2000) {
      if (!(await current($))) return
      const path = `${deskDir}/win.${deskId}.json`
      await writeAtomic($, path, JSON.stringify({ ...JSON.parse(body), at: now }))
      if (rt.stopped || leaseState === 'ENDED') {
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

function launchPlan(off: boolean, now: number): { pos: Pos | null } | null {
  if (off || deskClosed || rt.deskAlive || deskBlocked) return null
  if (deskLaunches >= DESK_LAUNCH_MAX) return null
  if (needRelaunch) return { pos: petLastPos }
  if (deskLaunches === 0) return { pos: null }
  if (now - deskLaunchAt >= DESK_LAUNCH_GAP_MS) return { pos: null }
  return null
}

/** 2.2 이전 설계 정리: 0.5.x 피킷이 떠 있으면 --cleanup 한 번, 아니면 이전 설계 표시를 쓴다 */
async function tickLegacyCleanup($: any, now: number): Promise<void> {
  const legacyPath = `${deskDir}/pet.json`
  const data = await readJson($, legacyPath)
  if (data === FAIL) return
  const oldAlive =
    Boolean(data) &&
    typeof data.at === 'number' &&
    now - data.at < LEGACY_ALIVE_MS &&
    data.closed !== true &&
    data.legacy !== true
  if (oldAlive) {
    if (!legacyCleaned) {
      legacyCleaned = true
      void launchCleanup($)
    }
    return
  }
  await writeAtomic($, legacyPath, JSON.stringify({ closed: true, legacy: true, at: now })).catch(() => undefined)
}

/** 피킷이 이 창에 보낸 부탁(request.<d>.json)을 한 번만 처리한다. 시각으로 거르지 않는다 */
async function takeRequest($: any): Promise<void> {
  const req = await readJson($, `${deskDir}/request.${deskId}.json`)
  if (!req || req === FAIL || typeof req.id !== 'string' || !req.id || req.id === deskHandled) return
  if (!(await claimHandled($, req.id))) return
  deskHandled = req.id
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

/** 브리지를 못 찾았을 때 알릴 말: Windows와 WSL이 아니면 지원하지 않음, 그 밖에는 띄우지 못함 */
async function noBridge($: any): Promise<string> {
  try {
    const { platform } = await $.session.info()
    return platform === 'windows' || platform === 'wsl' ? T.cmd.deskFail : T.cmd.deskUnsupported
  } catch {
    return T.cmd.deskFail
  }
}

/** 사람이 직접 띄우면 꺼짐 설정과 이번만 닫기를 풀고 띄운다. 이미 이 세션의 피킷이 살아 있으면 더 띄우지 않는다 */
export async function openDesk($: any): Promise<string> {
  if (!(await findBridge($))) return noBridge($)
  await writeOff($, false)
  if (deskClosed) {
    deskClosed = false
    await setLive($, { deskClosed: false })
  }
  if (rt.deskAlive) return T.cmd.desk
  if (leaseState !== 'BEATING') {
    leaseState = 'BEATING'
    await writeLeaseBeat($)
  }
  petLastSeq = null
  deskTint = ''
  return launchDesk($, false, null)
}

/** 꾸미기의 자동 띄우기 켜기/끄기 */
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
    if (deskClosed) {
      deskClosed = false
      await setLive($, { deskClosed: false })
    }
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

function ownerArgsFor(platform: string): string[] {
  if (!deskPid) return []
  if (platform === 'windows') return ['--owner-pid', deskPid]
  if (platform === 'wsl' && deskDistro && deskPidStart) return ['--owner-wsl', `${deskDistro}:${deskPid}:${deskPidStart}`]
  return []
}

async function launchDesk($: any, auto: boolean, pos: Pos | null = null): Promise<string> {
  try {
    const { platform } = await $.session.info()
    if (platform !== 'windows' && platform !== 'wsl') return T.cmd.deskUnsupported
    await findBridge($)
    const win = deskScript
    if (!win) return T.cmd.deskFail
    const args: string[] = ['--owner', deskId, ...ownerArgsFor(platform)]
    if (auto) args.push('--auto')
    if (pos) args.push('--pos', `${pos.x},${pos.y}`)
    const r = await $.process.run(['powershell.exe', '-NoProfile', '-Command', startCommand(win, args)], { timeoutMs: 20000 })
    if (r.exitCode === NO_UV) return T.cmd.deskNoUv
    return r.exitCode === 0 ? T.cmd.desk : T.cmd.deskFail
  } catch (err) {
    return `${T.cmd.deskFail} (${errText(err)})`
  }
}

async function launchCleanup($: any): Promise<void> {
  try {
    const { platform } = await $.session.info()
    if (platform !== 'windows' && platform !== 'wsl') return
    await findBridge($)
    if (!deskScript) return
    await $.process.run(['powershell.exe', '-NoProfile', '-Command', startCommand(deskScript, ['--cleanup'])], { timeoutMs: 20000 })
  } catch {
    // 정리 실패는 무시한다
  }
}

function psQuote(arg: string): string {
  const escaped = arg.split("'").join("''")
  return /[\s"]/.test(arg) ? `'"${escaped}"'` : `'${escaped}'`
}

/** PowerShell 한 줄: uvw, 없으면 uv(숨긴 창)로 스크립트를 GUI 스크립트로 띄운다. 둘 다 없으면 NO_UV로 끝난다 */
export function startCommand(win: string, args: string[] = []): string {
  const path = `'"${win.split("'").join("''")}"'`
  const tail = args.length ? `, ${args.map(psQuote).join(', ')}` : ''
  const pick = [
    'if (Get-Command uvw -ErrorAction SilentlyContinue) { Start-Process uvw -ArgumentList $a }',
    'elseif (Get-Command uv -ErrorAction SilentlyContinue) { Start-Process uv -ArgumentList $a -WindowStyle Hidden }',
    `else { exit ${NO_UV} }`,
  ].join(' ')
  return `$a = @('run', '--no-project', '--managed-python', '--gui-script', ${path}${tail}); ${pick}`
}
