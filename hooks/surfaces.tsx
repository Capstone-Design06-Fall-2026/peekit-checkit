// Claude Code 화면 자리별 그리기: 입력창 위 띠, 옆 패널, 검증 서버 도구 줄의 판정 카드.

import { toggleMenu } from './actions'
import { TONE, isActive, moodOf } from './contract'
import { T } from './copy'
import { comma, lineOf, usdText } from './format'
import { rightSideRemote } from './remote'
import { compactStrip, rightSide } from './screens'
import { skinById } from './skins'
import type { Mood } from './sprite'
import { raster, svg } from './sprite'
import { getCards, getCore, getModel, getSettings, getUi, rt } from './state'
import { closeX, elements, press, spriteKids, tail } from './widgets'

/** 입력창 위 띠 */
export async function band($: any, e: any): Promise<any> {
  const els: any = elements($, e)
  const { Box, Button } = els
  const ui = await getUi($)
  const core = await getCore($)
  const s = await getSettings($)
  const m = await getModel($)
  // 말풍선이 떠 있을 때 꼬리를 단다. 입력창 디자인은 하얀 말풍선일 때만 꼬리가 있다
  const talking = ui.menu || ui.panel !== 'none' || !isActive(core) || skinById(s.skin).bubble === true
  // 메뉴를 열면 피킷이 웃는다
  const mood: Mood = ui.menu ? 'smile' : moodOf(core)
  // 원격 화면(VS Code 창, 데스크톱 앱)은 줄 수를 터미널처럼 재지 않는다. 늘 큰 띠로 그리고 피킷은 SVG로 그린다
  // (SVG는 버튼 안에 못 넣어서 피킷 자체는 누를 수 없고, 말풍선의 피킷 부르기 버튼이 메뉴를 연다)
  if (els.remote && els.Svg) {
    // 말풍선, 꼬리, 피킷을 그림 한 장에 그린다. 띠 폭이 좁아도 피킷이 아래로 밀려나지 않는다
    return (
      <Box flexDirection="row" flexWrap="nowrap" alignItems="flex-start" justifyContent="space-between">
        <Box flexDirection="column" flexShrink={1}>{rightSideRemote(els, $, ui, core, s, m, true)}</Box>
        {closeX(els, $)}
      </Box>
    )
  }
  const roomy = e.props.maxRows >= 9 && (e.props.bodyColumns ?? 120) >= 64
  if (!roomy) {
    const open = ui.menu || ui.panel !== 'none'
    return open ? rightSide(els, $, ui, core, s, m) : compactStrip(els, $, core)
  }
  // 말풍선은 왼쪽, 피킷은 오른쪽, 꼬리가 피킷을 가리킨다
  return (
    <Box flexDirection="row" alignItems="flex-end">
      <Box flexDirection="column" flexShrink={1}>
        {rightSide(els, $, ui, core, s, m)}
      </Box>
      {talking ? tail(els) : null}
      <Box marginLeft={talking ? 1 : 2}>
        <Button key="peekit-sprite" plain label={T.btn.call} onPress={() => press(() => toggleMenu($))}>
          {spriteKids(els, 'mini', mood, s.tint)}
        </Button>
      </Box>
      <Box alignSelf="flex-start" marginLeft={1}>{closeX(els, $)}</Box>
    </Box>
  )
}

/** 옆 패널: 큰 피킷과 판정, 지난 판정. 띠가 없는 화면에서는 띠의 화면도 여기에 그린다 */
export async function pane($: any, e: any): Promise<any> {
  const els: any = elements($, e)
  const { Box, Text } = els
  const core = await getCore($)
  const s = await getSettings($)
  const mood = moodOf(core)
  // 띠가 한 번도 안 그려진 화면에서는 띠의 말풍선, 메뉴, 입력창 디자인을 이 패널에 그린다
  const bandless = !rt.bandDrawn
  let art: any
  // 칸 그림(Raster)은 터미널에만, SVG는 원격 화면(데스크톱 앱, VS Code 창, 휴대폰)에만 있다. 부품이 있는지 말고 화면 이름으로 고른다
  if (e.surface === 'terminal') {
    const r = raster('big', mood, { tint: s.tint })
    art = <els.Raster key="peekit-big" columns={r.columns} rows={r.rows} cells={r.cells} />
  } else if (els.Svg) {
    const g = svg('big', mood, { tint: s.tint })
    art = <els.Svg source={g.source} alt={T.pane.alt} width={g.width} height={g.height} />
  } else {
    art = <Text>{spriteKids(els, 'big', mood, s.tint)}</Text>
  }
  const st = core.status
  const v = st?.verdict
  const rows: any[] = []
  if (!bandless) {
    rows.push(<Text bold>{lineOf(core)}</Text>)
    if (v) {
      rows.push(
        <Box flexDirection="row" gap={1}>
          <Text color="#ffffff" backgroundColor={TONE[v.code].bg} bold>{` ${v.code} `}</Text>
          <Text bold>{v.title}</Text>
        </Box>,
      )
      for (const d of v.details) rows.push(<Text>{`- ${d}`}</Text>)
    } else if (st) {
      rows.push(<Text dimColor>{T.pane.none}</Text>)
    }
  }
  if (st) {
    const sv = st.savings
    const saved = sv.checks && sv.tokens !== null
      ? `${comma(sv.tokens)}${sv.usd !== undefined ? ` ($${usdText(sv.usd)})` : ''}`
      : T.save.none
    rows.push(<Text>{`${T.pane.savings}: ${saved}`}</Text>)
    if (st.history.length) {
      rows.push(<Text bold>{T.pane.history}</Text>)
      // 반복 변수 이름을 h로 짓지 않는다. JSX가 전역 h로 요소를 만든다
      for (const past of st.history.slice().reverse().slice(0, 6)) {
        rows.push(
          <Box flexDirection="row" gap={1}>
            <Text color={TONE[past.code].bg} bold>{past.code}</Text>
            <Text dimColor>{past.line}</Text>
          </Box>,
        )
      }
    }
  }
  // 넓으면 그림 왼쪽, 글 오른쪽. 위에 낮게 붙는 패널에서도 글이 스크롤 밖으로 안 밀린다
  const wide = (e.props.bodyColumns ?? 0) >= 60
  if (bandless) {
    const ui = await getUi($)
    const m = await getModel($)
    const talking = ui.menu || ui.panel !== 'none' || !isActive(core)
    const top: Record<string, unknown> = { flexDirection: wide ? 'row' : 'column', gap: wide ? 0 : 1 }
    if (wide) top.alignItems = 'flex-end'
    return (
      <Box flexDirection="column" gap={1} paddingX={1}>
        <Box {...top}>
          <Box flexDirection="column" flexShrink={1}>
            {els.remote && els.Svg ? rightSideRemote(els, $, ui, core, s, m) : rightSide(els, $, ui, core, s, m)}
          </Box>
          {wide && talking && !(els.remote && els.Svg) ? tail(els) : null}
          <Box marginLeft={wide ? 1 : 0}>{art}</Box>
        </Box>
        {rows.length ? <Box flexDirection="column">{rows}</Box> : null}
      </Box>
    )
  }
  return (
    <Box flexDirection={wide ? 'row' : 'column'} gap={wide ? 3 : 1} paddingX={1}>
      {art}
      <Box flexDirection="column" flexShrink={1}>
        {rows}
      </Box>
    </Box>
  )
}

/** 검증 서버 도구 줄 아래 판정 카드 */
export async function toolCard($: any, e: any, row: any): Promise<any> {
  const card = (await getCards($))[e.props.tool_use_id]
  if (!card) return row
  const { Box, Text } = $.ui.resolve(e) as any
  return (
    <Box flexDirection="column">
      {row}
      <Box flexDirection="row" gap={1} paddingLeft={2}>
        <Text color="#ffffff" backgroundColor={TONE[card.code].bg} bold>{` ${card.code} `}</Text>
        <Text>{`${T.name}: ${card.title}`}</Text>
      </Box>
    </Box>
  )
}
