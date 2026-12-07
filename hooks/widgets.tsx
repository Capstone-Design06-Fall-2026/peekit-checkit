// 그리기 부품: 화면별 부품 표, 버튼 모양, 말풍선, 꼬리, 피킷 글자 그림.

import { hideBand } from './actions'
import { T } from './copy'
import type { Kind, Mood } from './sprite'
import { segments } from './sprite'
import { rt } from './state'
import { BLACK, BURGUNDY, GREY, PAPER_TONE, RED, WHITE } from './theme'
import type { Tone } from './theme'

export function press(run: () => unknown): unknown {
  rt.touched = true
  const job = Promise.resolve().then(run)
  return rt.awaitPress ? job : undefined
}

// 그 화면의 부품 표 + 원격 화면(VS Code 창, 데스크톱 앱)인지
export function elements($: any, e: any): any {
  const k: any = $.ui.resolve(e)
  return { Box: k.Box, Text: k.Text, Button: k.Button, Input: k.Input, Select: k.Select, Svg: k.Svg, Raster: k.Raster, remote: e.surface !== 'terminal' }
}

/** 원격 화면 버튼: 버튼 색은 그 화면이 정한다. 주 버튼과 보조 버튼만 나누고 나머지는 흐리게 */
export function remoteButton(els: any, key: string, hotkey: string, label: string, style: string, run: () => unknown): any {
  const { Button } = els
  const p: Record<string, unknown> = {}
  if (style === 'primary' || style === 'secondary') p.variant = style
  else p.dimColor = true
  return (
    <Button key={key} hotkey={hotkey || undefined} label={label} {...p} onPress={() => press(run)}>
      {label}
    </Button>
  )
}

/** 하얀 말풍선 버튼: 주 버튼은 버건디로 채운 칸, 보조는 버건디 테두리 칸, 나머지는 회색 글자 */
export function m2(els: any, key: string, hotkey: string, label: string, style: string, run: () => unknown): any {
  const { Box, Button, Text } = els
  if (els.remote) return remoteButton(els, key, hotkey, label, style, run)
  if (style === 'primary' || style === 'secondary') {
    const filled = style === 'primary'
    return (
      <Box borderStyle="round" borderColor={BURGUNDY} backgroundColor={filled ? BURGUNDY : WHITE} paddingX={1} minWidth={14}>
        <Button key={key} hotkey={hotkey || undefined} plain label={label} onPress={() => press(run)}>
          <Text color={filled ? WHITE : BURGUNDY} bold>{label}</Text>
        </Button>
      </Box>
    )
  }
  return (
    <Button key={key} hotkey={hotkey || undefined} plain label={label} onPress={() => press(run)}>
      <Text color={GREY}>{label}</Text>
    </Button>
  )
}

/** M6 모양 버튼 (입력창 디자인 안의 버튼): 주 버튼은 빨간 칸, 보조는 대괄호 칸, 나머지는 글자만. 원격 화면은 그 화면의 버튼 */
export function m6(els: any, key: string, hotkey: string, label: string, style: string, run: () => unknown, tone: Tone): any {
  const { Button, Text } = els
  if (els.remote) return remoteButton(els, key, hotkey, label, style, run)
  const fg = tone.fg ? { color: tone.fg } : {}
  let face: any
  if (style === 'primary') {
    face = <Text color="#ffffff" backgroundColor={RED} bold>{` ${label} `}</Text>
  } else if (style === 'secondary') {
    const bg = tone.soft === 'default' ? {} : { backgroundColor: tone.soft }
    face = <Text {...fg} {...bg}>{`[ ${label} ]`}</Text>
  } else {
    face = <Text {...fg}>{label}</Text>
  }
  return (
    <Button key={key} hotkey={hotkey} plain label={label} onPress={() => press(run)}>
      {face}
    </Button>
  )
}

/** 말풍선 꼬리: 오른쪽의 피킷을 가리킨다. 원격 화면은 하얀 세모 그림, 터미널은 말풍선과 같은 흰색 ▶ */
export function tail(els: any): any {
  const { Box, Text } = els
  if (els.remote && els.Svg) {
    const src =
      '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 18 22" width="18" height="22">' +
      `<path d="M0 3 L17 15 L0 19 Z" fill="${WHITE}" stroke="${BLACK}" stroke-width="2" stroke-linejoin="round"/>` +
      `<rect x="0" y="4" width="2" height="14" fill="${WHITE}"/></svg>`
    return (
      <Box marginBottom={2} marginLeft={-1}>
        <els.Svg source={src} alt="말풍선 꼬리" width={18} height={22} />
      </Box>
    )
  }
  return (
    <Box paddingBottom={1}>
      <Text color={WHITE} bold>▶</Text>
    </Box>
  )
}

export function spriteKids(els: any, kind: Kind, mood: Mood, tint: string): any[] {
  const { Text } = els
  const kids: any[] = []
  segments(kind, mood, { tint }).forEach((row, i) => {
    if (i > 0) kids.push('\n')
    for (const seg of row) {
      if (!seg.color && !seg.bg) {
        kids.push(seg.text)
        continue
      }
      const p: Record<string, string> = {}
      if (seg.color) p.color = seg.color
      if (seg.bg) p.backgroundColor = seg.bg
      kids.push(<Text {...p}>{seg.text}</Text>)
    }
  })
  return kids
}

export function say(els: any, text: string, more: Record<string, unknown> = {}, tone: Tone = PAPER_TONE): any {
  const { Text } = els
  const fg = tone.fg ? { color: tone.fg } : {}
  return <Text {...fg} {...more}>{text}</Text>
}

/** 말풍선: 하얀 바탕, 검은 글씨, 둥근 테두리. VS Code 같은 원격 화면에서는 띠 폭을 다 쓰고 안쪽 여백도 넉넉히 */
export function bubble(els: any, rows: any[]): any {
  const { Box } = els
  const p: Record<string, unknown> = { flexDirection: 'column', borderStyle: 'round', borderColor: BLACK, backgroundColor: WHITE, paddingX: 1 }
  if (els.remote) Object.assign(p, { paddingX: 2, paddingY: 1, gap: 1, flexGrow: 1 })
  return <Box {...p}>{rows}</Box>
}

/** 오른쪽 위 X 버튼 (단축키 x) */
export function closeX(els: any, $: any): any {
  const { Button, Text } = els
  if (els.remote) {
    return (
      <Button key="hide" hotkey="x" label={T.btn.hide} dimColor onPress={() => press(() => hideBand($))}>
        ✕
      </Button>
    )
  }
  return (
    <Button key="hide" hotkey="x" plain label={T.btn.hide} onPress={() => press(() => hideBand($))}>
      <Text color={GREY}>✕</Text>
    </Button>
  )
}
