// 세션 모델 중계: 내부 모델이 'Claude Code 세션 모델'일 때 검증 서버의 부탁을 받아 이 세션의 모델로 답한다.
//  - 검증 서버는 127.0.0.1의 빈 포트에 로컬 통로를 열고, 포트와 토큰을 사용자 상태 폴더의
//    channels/<세션 ID>.json에 적는다 (peekit_checkit/runtime/channel.py)
//  - 여기서는 자기 세션 ID의 파일만 읽고, 일감을 기다렸다가 $.model.complete로 답해 돌려준다
//  - 키를 따로 두지 않는다. 이 세션이 쓰는 계정(구독, API 키, 사내 프록시)이 그대로 답한다

import { current } from './state'

type Timer = { cancel(): void }

const TICK_MS = 1000
// 서버는 일감이 없으면 5초 동안 붙잡아 두었다가 빈 답(204)을 준다
const WAIT_MS = 15000
// 동시에 처리하는 일감 수. 답하는 동안에도 다음 일감을 받아 간다
const MAX_JOBS = 4

type Channel = { base: string; token: string }

let timer: Timer | undefined
let asking = false
let working = 0
let found: Channel | undefined

export function startRelay($: any): void {
  timer?.cancel()
  found = undefined
  timer = $.clock.every(TICK_MS, () => {
    void relayTick($)
  })
}

export function stopRelay(): void {
  timer?.cancel()
  timer = undefined
}

// runtime/state.py의 user_state_home()과 같은 곳. 어느 운영체제인지 묻지 않고 후보를 차례로 본다
// 엔진 규칙: $.env.get에는 이름을 글자 그대로 쓴다
async function stateHomes($: any): Promise<string[]> {
  const out: string[] = []
  const local = String((await $.env.get('LOCALAPPDATA')) || '')
  const profile = String((await $.env.get('USERPROFILE')) || '')
  const xdg = String((await $.env.get('XDG_STATE_HOME')) || '')
  const home = String((await $.env.get('HOME')) || '')
  if (local) out.push(local)
  if (profile) out.push(profile + '/AppData/Local')
  if (xdg) out.push(xdg)
  if (home) out.push(home + '/.local/state')
  return out.map(p => p.replace(/\\/g, '/') + '/peekit')
}

export async function findChannel($: any): Promise<Channel | undefined> {
  const sid = String((await $.session.id()) || '')
  if (!/^[A-Za-z0-9_-]{1,128}$/.test(sid)) return found
  for (const home of await stateHomes($)) {
    const path = home + '/channels/' + sid + '.json'
    try {
      if (!(await $.fs.exists(path))) continue
      const c = JSON.parse(await $.fs.read(path))
      if (Number.isInteger(c.port) && typeof c.token === 'string') {
        found = { base: 'http://127.0.0.1:' + c.port, token: c.token }
        return found
      }
    } catch {
      // 쓰는 중이거나 지워지는 중인 파일. 다음 차례에 다시 본다
    }
  }
  // /clear 뒤에는 새 세션 ID의 파일이 첫 훅 때 생긴다. 그때까지는 찾아 둔 통로를 그대로 쓴다
  return found
}

/** 통로로 요청한다. c를 주면 그 통로로 (받은 일감의 답은 그 일감을 준 통로로 보낸다) */
export async function channelFetch(
  $: any,
  path: string,
  body?: unknown,
  timeoutMs = 10000,
  pinned?: Channel,
): Promise<{ status: number; text: string }> {
  const c = pinned ?? (await findChannel($))
  if (!c) throw new Error('no channel')
  const headers: Record<string, string> = { Authorization: 'Bearer ' + c.token }
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  return await $.http.fetch(c.base + path, {
    method: body === undefined ? 'GET' : 'POST',
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    timeoutMs,
  })
}

// 일감 요청은 한 번에 하나만 보낸다. 받은 일감은 따로 답하고, 바로 다음 일감을 받으러 간다
// 세션이 끝났거나 다시 불러와 새 모듈로 바뀌었으면 더 받지 않는다 (이어서 부르는 일이 타이머 밖에서 돌기 때문).
// 이미 받은 일감은 그래도 끝까지 답한다 (부른 쪽이 시간 제한까지 기다리지 않게)
async function relayTick($: any): Promise<void> {
  if (asking || working >= MAX_JOBS) return
  asking = true
  if (!(await current($))) {
    asking = false
    return
  }
  let job: any
  let c: Channel | undefined
  try {
    c = await findChannel($)
    if (!c || !(await current($))) return
    const r = await channelFetch($, '/llm/job', undefined, WAIT_MS, c)
    if (r.status === 403) found = undefined
    if (r.status !== 200) return
    job = JSON.parse(r.text)
  } catch {
    // 서버가 아직 없거나 끝났다. 다음 차례에 파일부터 다시 찾는다
    found = undefined
    return
  } finally {
    asking = false
  }
  working++
  void answerJob($, c as Channel, job)
  void relayTick($)
}

async function answerJob($: any, c: Channel, job: any): Promise<void> {
  try {
    const q = job.request || {}
    let result: Record<string, unknown>
    try {
      const res = await $.model.complete({
        model: q.model || 'haiku',
        system: q.system,
        prompt: q.prompt,
        schema: q.schema,
        maxTokens: q.maxTokens || 16000,
      })
      result = { ...res }
    } catch (err) {
      result = { isAnswered: false, error: String(err) }
    }
    await channelFetch($, '/llm/answer', { id: job.id, result }, 10000, c)
  } catch {
    // 답을 못 보냈다. 서버 쪽 요청은 시간이 지나면 실패로 끝난다
  } finally {
    working--
  }
}
