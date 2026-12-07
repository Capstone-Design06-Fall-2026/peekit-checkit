// 바탕화면 피킷과 이야기하기.
// 레포 안 .peekit-desktop 폴더의 파일로 바탕화면 피킷(desktop/peekit_pet.pyw)과 이야기한다.
//   state.json   이 창이 1초마다 쓰는 지금 상태 (연결, 지켜보기, 판정, 피킷 표정)
//   sprites.json 피킷 그림 (표정별 픽셀 덩어리, 고른 색)
//   request.json 바탕화면 피킷이 보낸 부탁 (use 사용하기, stop 그만 쓰기)
//   pet_off.json 사람이 꺼 두었는지 (피킷 창의 피킷 끄기, 꾸미기의 자동 띄우기 끄기). 꺼 두면 저절로 띄우지 않는다
// 피킷이 켜진 Claude Code 창이 여러 개면 가장 최근에 쓴 창 하나만 짝이 된다.

import { closeAll } from './actions'
import { TOOLS, isActive, moodOf } from './contract'
import { T } from './copy'
import { errText, lineOf } from './format'
import { apply, callTool, connect } from './link'
import { MOODS, runsOf } from './sprite'
import { DESK_MS, getCore, getLimits, getSettings, getUi, rt, setLimits, setUi } from './state'

let desk: { cancel(): void } | undefined
let deskDir = ''
let deskLast = ''
let deskBeat = 0
let deskTint = ''
let deskHandled = ''
let deskActive = 0
// 이 창이 바탕화면 피킷을 저절로 띄워 봤는지 (로드된 뒤 한 번)
let deskAuto = false
// 사람이 보는 화면(터미널, VS Code 창, 데스크톱 앱)이 붙었는지. claude -p나 휴대폰만 붙은 세션은 띄우지 않는다
let deskScreen = false
let limitTick = 0
const deskId = Math.random().toString(36).slice(2, 10)

/** 세션을 시작할 때 짝 맞추기를 처음부터 다시 하고 1초마다 상태 파일을 쓴다. surface는 세션이 시작할 때 그리는 곳 */
export function startDesk($: any, surface: string | null | undefined): void {
  deskDir = `${$.plugin.root}/.peekit-desktop`
  deskLast = ''
  deskTint = ''
  markScreen(surface)
  void readScreens($)
  desk?.cancel()
  desk = $.clock.every(DESK_MS, () => {
    void deskTick($)
  })
}

/** 화면이 붙으면 기억한다. 터미널은 세션이 시작할 때, VS Code 창과 데스크톱 앱은 session.attach로 온다 */
export function markScreen(surface: string | null | undefined): void {
  if (surface && surface !== 'mobile') deskScreen = true
}

// 다시 불러오면 attach가 다시 오지 않으니, 이미 붙어 있는 화면을 읽는다
async function readScreens($: any): Promise<void> {
  try {
    for (const s of await $.session.surfaces()) markScreen(s)
  } catch {
    // 못 읽으면 attach를 기다린다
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
  if (!deskDir) return
  try {
    const now = await $.clock.now()
    const pet = await readJson($, `${deskDir}/pet.json`)
    rt.deskAlive = !!pet && typeof pet.at === 'number' && now - pet.at < 6000
    // 꾸미기 화면이 자동 띄우기 켬/끔을 그릴 수 있게 꺼 둔 표시를 화면 상태에 옮긴다
    const off = (await readJson($, `${deskDir}/pet_off.json`))?.off === true
    if (off !== ((await getUi($)).deskOff ?? false)) await setUi($, u => ({ ...u, deskOff: off }))
    if (rt.touched || !deskActive) {
      deskActive = now
      rt.touched = false
    }
    // 짝 정하기: 상태를 쓰는 창이 없거나(5초 넘게 조용), 나보다 먼저 쓴 창이면 내가 맡는다
    const old = await readJson($, `${deskDir}/state.json`)
    const mine =
      !old || old.owner === deskId || typeof old.at !== 'number' || now - old.at > 5000 || deskActive > (old.active ?? 0)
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
    // 로드되면 바탕화면 피킷을 저절로 띄운다 (claude -p처럼 화면이 없는 실행에서는 안 띄움)
    if (deskScreen && !deskAuto) {
      deskAuto = true
      void autoDesk($)
    }
    const s = await getSettings($)
    if (s.tint !== deskTint) {
      await $.fs.write(`${deskDir}/sprites.json`, spritesJson(s.tint))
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
    })
    if (body !== deskLast || now - deskBeat > 2000) {
      await $.fs.write(`${deskDir}/state.json`, JSON.stringify({ ...JSON.parse(body), at: now }))
      deskLast = body
      deskBeat = now
    }
  } catch {
    // 바탕화면 피킷이 없어도 확장은 그대로 돈다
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

/** 저절로 띄우기: 사람이 바탕화면 피킷을 꺼 두었거나(pet_off.json) 이미 떠 있으면(pet.json이 6초 안) 그냥 둔다 */
async function autoDesk($: any): Promise<void> {
  const off = await readJson($, `${deskDir}/pet_off.json`)
  if (off?.off === true) return
  const pet = await readJson($, `${deskDir}/pet.json`)
  const now = await $.clock.now()
  if (pet && typeof pet.at === 'number' && now - pet.at < 6000) return
  await launchDesk($)
}

/** 사람이 다시 켜면 꺼 둔 표시를 지우고 띄운다 */
export async function openDesk($: any): Promise<string> {
  await writeOff($, false)
  return launchDesk($)
}

/** 꾸미기의 자동 띄우기 켜기/끄기. 끄기는 피킷 창의 피킷 끄기와 같은 표시(pet_off.json)를 쓴다.
 *  켜면 꺼 둔 표시를 지우고, 바탕화면 피킷이 안 떠 있으면 바로 띄운다 */
export async function toggleDeskAuto($: any): Promise<void> {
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
  if (!deskDir) return
  try {
    await $.fs.write(`${deskDir}/pet_off.json`, JSON.stringify(off ? { off: true, at: await $.clock.now() } : { off: false }))
  } catch {
    // 표시를 못 써도 띄우기는 한다
  }
}

/** 윈도우 바탕화면에 피킷을 띄운다 (WSL에서 윈도우 파이썬으로). 이미 떠 있으면 피킷 쪽이 알아서 하나만 남긴다 */
async function launchDesk($: any): Promise<string> {
  try {
    const script = `${$.plugin.root}/desktop/peekit_pet.pyw`
    const win = String((await $.process.run(['wslpath', '-w', script])).stdout ?? '').trim()
    if (!win) return T.cmd.deskFail
    const r = await $.process.run(
      ['powershell.exe', '-NoProfile', '-Command', `Start-Process pyw -ArgumentList '-3','"${win}"'`],
      { timeoutMs: 20000 },
    )
    return r.exitCode === 0 ? T.cmd.desk : T.cmd.deskFail
  } catch (err) {
    return `${T.cmd.deskFail} (${errText(err)})`
  }
}
