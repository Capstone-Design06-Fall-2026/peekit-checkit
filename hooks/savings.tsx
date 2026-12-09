// 아낀 토큰 그리기 (터미널): 큰 글씨, 금화 배지, 한도 게이지, 절약 현황 화면.

import type { CoreView } from '../types'
import { closeAll } from './actions'
import { T } from './copy'
import { comma, markPractice, usdText } from './format'
import { BADGE_BG, BADGE_FG, BLACK, COIN, GAUGE_SAVED, GAUGE_USED, PAPER_TONE } from './theme'
import type { Tone } from './theme'
import { bubble, m2, say } from './widgets'

/** 아낀 토큰: 큰 글씨 + 막대 두 개(전부 다시 읽기 대 피킷 확인) + 근거 한 줄 */
export function savingsBlock(els: any, st: any, tone: Tone): any[] {
  const sv = st.savings
  const checks = sv.checks ?? 0
  if (!checks || sv.tokens === null) return [say(els, T.save.empty, { dimColor: true }, tone)]
  const rows: any[] = [
    say(els, markPractice(T.save.hero(comma(sv.tokens)), st.practice), { bold: true, size: 'heading' }, tone),
    say(els, T.save.more(comma(sv.tokens), sv.usd !== undefined ? usdText(sv.usd) : ''), {}, tone),
  ]
  const full = sv.full ?? 0
  if (sv.usd !== undefined) rows.splice(0, 0, coinLine(els, usdText(sv.usd)))
  if (full > 0) rows.push(gaugeText(els, sv.peek ?? 0, sv.tokens, tone))
  return rows
}

/** T1 코인 팡 (터미널): 금화 세 개 + 아낀 달러 배지 */
function coinLine(els: any, usd: string): any {
  const { Box, Text } = els
  return (
    <Box flexDirection="row" gap={1}>
      <Text color={COIN}>{'● ● ●'}</Text>
      <Text color={BADGE_FG} backgroundColor={BADGE_BG} bold>{` ${T.save.coin(usd)} `}</Text>
    </Box>
  )
}

/** T2 한도 게이지 (터미널): 한 칸 가득 = 피킷 없이 전부 다시 읽었다면 쓸 토큰 */
function gaugeText(els: any, used: number, saved: number, tone: Tone): any {
  const { Box, Text } = els
  const wide = 32
  const total = used + saved
  const uw = total ? Math.max(1, Math.round((wide * used) / total)) : 0
  const pct = total ? Math.round((saved / total) * 1000) / 10 : 0
  return (
    <Box flexDirection="column">
      {say(els, T.save.gaugeTitle, {}, tone)}
      <Box flexDirection="row">
        <Text color={BLACK}>▕</Text>
        <Text color={GAUGE_USED}>{'█'.repeat(uw)}</Text>
        <Text color={GAUGE_SAVED}>{'▒'.repeat(wide - uw)}</Text>
        <Text color={BLACK}>▏</Text>
      </Box>
      <Box flexDirection="row" gap={2}>
        <Text color={GAUGE_USED}>■</Text>
        {say(els, T.save.gaugeUsed(comma(used)), {}, tone)}
        <Text color={GAUGE_SAVED}>■</Text>
        {say(els, T.save.gaugeSaved(comma(saved), String(pct)), {}, tone)}
      </Box>
      {say(els, T.save.gaugeNote, { dimColor: true }, tone)}
    </Box>
  )
}

/** 절약 현황 화면 (터미널) */
export function savingsBox(els: any, $: any, core: CoreView): any {
  const { Box } = els
  const st = core.status
  const rows: any[] = [say(els, T.save.title, { bold: true, size: 'heading' })]
  const sv = st?.savings
  if (st && sv && sv.checks && sv.tokens !== null) {
    const avg = Math.round(sv.tokens / sv.checks)
    rows.push(say(els, markPractice(T.save.hero(comma(sv.tokens)), st.practice), { bold: true }))
    rows.push(say(els, T.save.more(comma(sv.tokens), sv.usd !== undefined ? usdText(sv.usd) : '')))
    if (sv.usd !== undefined) rows.splice(1, 0, coinLine(els, usdText(sv.usd)))
    if (sv.full) rows.push(gaugeText(els, sv.peek ?? 0, sv.tokens, PAPER_TONE))
    rows.push(say(els, T.save.each(comma(avg)), { dimColor: true }))
    for (const past of st.history.slice(-3).reverse()) rows.push(say(els, T.save.past(past.code, past.line, `+${comma(avg)}`)))
  } else rows.push(say(els, T.save.empty, { dimColor: true }))
  rows.push(<Box flexDirection="row">{m2(els, 'close', '0', T.btn.close, 'secondary', () => closeAll($))}</Box>)
  return bubble(els, rows)
}
