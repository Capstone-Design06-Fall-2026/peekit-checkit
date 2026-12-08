// 피킷 UI와 검증 서버 사이 약속. 검증 서버가 무엇이든 이 모양으로 상태를 주면 피킷이 그린다.
// 약속 원문은 CONTRACT.md.

import type { CoreAction, CoreStatus, CoreView, Verdict, VerdictCode } from '../types'
import { T } from './copy'
import type { Mood } from './sprite'

export const CONTRACT = 1
// 사용하기가 세션 단위인 서버만 이 값을 준다 (002 US5). 0.4.0 서버는 같은 약속 번호지만 작업 폴더 단위다
export const MODE_SCOPE = 'session'

export const TOOLS = {
  status: 'peekit_status',
  setMode: 'peekit_set_mode',
  action: 'peekit_action',
  practice: 'peekit_practice',
} as const

export const CODES: VerdictCode[] = ['KEEP', 'REFRESH', 'REPLAN', 'BLOCK']

export const TONE: Record<VerdictCode, { mood: Mood; bg: string; ko: string }> = {
  KEEP: { mood: 'keep', bg: '#23734a', ko: '그대로' },
  REFRESH: { mood: 'refresh', bg: '#2457b0', ko: '값만 새로' },
  REPLAN: { mood: 'replan', bg: '#a55d0c', ko: '일부만 다시' },
  BLOCK: { mood: 'block', bg: '#b3311f', ko: '멈춤' },
}

const str = (v: unknown): string => (typeof v === 'string' ? v : '')
const num = (v: unknown): number | undefined => (typeof v === 'number' && Number.isFinite(v) ? v : undefined)
const isCode = (v: unknown): v is VerdictCode => typeof v === 'string' && (CODES as string[]).includes(v)

/** MCP 도구 결과에서 글자 부분만 이어 붙인다 */
export function toolText(result: unknown): string {
  const content = (result as { content?: unknown })?.content
  if (!Array.isArray(content)) return ''
  return content
    .filter(b => b && typeof b === 'object' && (b as { type?: unknown }).type === 'text')
    .map(b => str((b as { text?: unknown }).text))
    .join('')
}

/** 검증 서버가 준 상태를 피킷 UI가 믿고 쓸 수 있는 모양으로 바꾼다. 모르는 값은 버린다 */
export function parseStatus(raw: unknown): CoreStatus | null {
  if (!raw || typeof raw !== 'object') return null
  const r = raw as Record<string, unknown>
  const mode = r.mode === 'watching' || r.mode === 'checking' ? r.mode : 'off'

  let verdict: Verdict | null = null
  const v = r.verdict as Record<string, unknown> | null | undefined
  if (v && typeof v === 'object' && isCode(v.code)) {
    verdict = {
      code: v.code,
      title: str(v.title) || TONE[v.code].ko,
      line: str(v.line),
      details: Array.isArray(v.details) ? v.details.filter(d => typeof d === 'string').slice(0, 4) : [],
    }
    if (str(v.at)) verdict.at = str(v.at)
  }

  const actions: CoreAction[] = (Array.isArray(r.actions) ? r.actions : [])
    .filter(a => a && typeof a === 'object' && str((a as Record<string, unknown>).id) && str((a as Record<string, unknown>).label))
    .slice(0, 3)
    .map(a => {
      const x = a as Record<string, unknown>
      const style = x.style === 'primary' || x.style === 'secondary' ? x.style : 'plain'
      return { id: str(x.id), label: str(x.label), style }
    })

  const history = (Array.isArray(r.history) ? r.history : [])
    .filter(past => past && typeof past === 'object' && isCode((past as Record<string, unknown>).code))
    .slice(-8)
    .map(past => {
      const x = past as Record<string, unknown>
      const one: { code: VerdictCode; line: string; at?: string } = { code: x.code as VerdictCode, line: str(x.line) }
      if (str(x.at)) one.at = str(x.at)
      return one
    })

  const counts = (r.counts && typeof r.counts === 'object' ? r.counts : {}) as Record<string, unknown>
  const savings = (r.savings && typeof r.savings === 'object' ? r.savings : {}) as Record<string, unknown>
  const status: CoreStatus = {
    contract: num(r.contract) ?? 0,
    name: str(r.name) || '검증 서버',
    mode,
    verdict,
    counts: {},
    savings: { tokens: num(savings.tokens) ?? null },
    actions,
    history,
    practice: r.practice === true,
  }
  if (r.modeScope === MODE_SCOPE) status.modeScope = MODE_SCOPE
  if (num(counts.changed) !== undefined) status.counts.changed = num(counts.changed)
  if (num(counts.used) !== undefined) status.counts.used = num(counts.used)
  if (str(savings.label)) status.savings.label = str(savings.label)
  if (str(savings.basis)) status.savings.basis = str(savings.basis)
  for (const k of ['full', 'peek', 'checks', 'usd'] as const) {
    const n = num(savings[k])
    if (n !== undefined) status.savings[k] = n
  }
  if (str(r.message)) status.message = str(r.message)
  return status
}

/** 서버 상태 글을 믿고 그려도 되는지: 약속 번호가 같고 사용하기가 세션 단위다.
 *  맞지 않으면 왜인지 알리는 말을, 맞으면 빈 글을 돌려준다 */
export function mismatch(text: string): string {
  let raw: any = null
  try {
    raw = JSON.parse(text)
  } catch {
    raw = null
  }
  if (raw?.contract !== CONTRACT) return T.quest.badContract(num(raw?.contract), CONTRACT)
  if (raw?.modeScope !== MODE_SCOPE) return T.quest.oldServer
  return ''
}

export function isActive(core: CoreView): boolean {
  return core.link === 'on' && !!core.status && core.status.mode !== 'off'
}

/** 지금 상태에 맞는 피킷 표정 */
export function moodOf(core: CoreView): Mood {
  if (core.link === 'connecting') return 'watch'
  if (core.link !== 'on' || !core.status) return 'sleep'
  const s = core.status
  if (s.mode === 'off') return 'idle'
  if (s.verdict) return TONE[s.verdict.code].mood
  return 'watch'
}

/** 도구 이름이 검증 서버(peekit) 것인지 */
export function isCoreTool(tool: string): boolean {
  return /^mcp__.*peekit.*__/.test(tool)
}
