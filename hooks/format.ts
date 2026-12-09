// 화면에 쓰는 값 다듬기와 설정 읽기.

import type { CoreView, Settings } from '../types'
import { T } from './copy'
import { SKINS } from './skins'
import { TINT_IDS } from './sprite'

// 상태 값은 JSON이어야 하므로 undefined 칸을 지운다
export function clean<V>(v: V): V {
  return JSON.parse(JSON.stringify(v)) as V
}

export function comma(n: number): string {
  return String(Math.round(n)).replace(/\B(?=(\d{3})+(?!\d))/g, ',')
}

export function usdText(usd: number): string {
  return usd < 1 ? usd.toFixed(3) : usd.toFixed(2)
}

export function errText(err: unknown): string {
  return err instanceof Error ? err.message : String(err)
}

/** 연습 데이터(미리 보기, 가짜 서버)로 그린 숫자와 힌트 끝에 (연습)을 붙인다.
 *  실제 서버의 상태(practice: false)에는 붙지 않는다 (spec 004 FR-012) */
export function markPractice(text: string, practice: boolean | undefined): string {
  return practice ? `${text} (${T.practice.tag})` : text
}

export function pickSettings(raw: unknown, base: Settings): Settings {
  const r = (raw && typeof raw === 'object' ? raw : {}) as Record<string, unknown>
  // 판 2 전에 저장한 설정은 디자인만 새 기본(하얀 말풍선)으로 바꾼다
  const kept = r.v === 2
  return {
    v: 2,
    skin: kept && typeof r.skin === 'string' && SKINS.some(s => s.id === r.skin) ? r.skin : base.skin,
    tint: typeof r.tint === 'string' && TINT_IDS.includes(r.tint) ? r.tint : base.tint,
    layout: r.layout === 'list' ? 'list' : 'bubble',
    onboarded: r.onboarded === true,
  }
}

/** 피킷 대사 한 줄 */
export function lineOf(core: CoreView): string {
  if (core.link === 'connecting') return T.line.connecting
  if (core.link === 'error') return T.line.error
  if (core.link !== 'on' || !core.status) return T.line.sleep
  const s = core.status
  if (s.mode === 'off') return T.line.idle
  if (s.verdict) return s.verdict.line || s.verdict.title
  return s.mode === 'checking' ? T.line.checking : T.line.watching
}
