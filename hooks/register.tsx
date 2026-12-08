// 피킷 UI. 검증 서버(MCP)가 무엇이든 CONTRACT.md 약속대로 상태만 주면 그린다.
//  - 입력창 위 띠: 피킷 그림 + 말풍선 메뉴(M2, 버튼은 M6 모양) / 사용 중엔 고른 입력창 디자인
//  - 입력창 아래 힌트 줄, 오른쪽 모드 표시, 상태 줄 한 줄
//  - 검증 서버 도구 줄 아래 판정 카드, 옆 패널(큰 피킷과 기록)
//  - 원격 화면(VS Code 창, 데스크톱 앱)은 띠를 늘 크게 그리고 피킷은 SVG로 그린다. 띠가 없는 화면에서는 띠 화면을 패널에 그린다
//  - 연결 실패를 표시하고, 사용자가 미리 보기를 열 때만 연습 데이터를 쓴다
//
// 이 파일은 Claude Code 이벤트를 각 파일의 함수에 잇기만 한다.
//   state.ts     공용 상태(atom, 실행 중 값)       theme.ts     색과 글씨 톤
//   format.ts    값 다듬기, 설정 읽기, 피킷 대사    actions.ts   메뉴와 패널, 꾸미기, 상태 줄
//   link.ts      검증 서버 연결과 도구 호출         desk.ts      바탕화면 피킷
//   menu.ts      메뉴 버튼 목록과 실행              widgets.tsx  버튼, 말풍선 같은 그리기 부품
//   model.tsx    모델 설정 화면과 할 일
//   screens.tsx  터미널 상자 화면                   savings.tsx  아낀 토큰 그리기
//   bubble-svg.ts, remote.tsx  원격 화면 말풍선 그림 surfaces.tsx 띠, 옆 패널, 판정 카드
//   session.ts   세션 시작, /peekit 명령, 힌트
// 엔진 규칙: $는 함수 선언(function)에만 넘긴다. 다른 파일의 함수는 export function으로 선언해야 $를 받을 수 있다.

import type { Register } from 'claude-code'

import { isCoreTool } from './contract'
import { T } from './copy'
import { activeNow, afterCoreTool, continueSession, endSession, hintTail, runCommand, startSession } from './session'
import { getUi, rt } from './state'
import { band, pane, toolCard } from './surfaces'

// 테스트가 버튼 기다리기와 띠 없는 화면을 흉내 낼 때 쓴다
export { setAwaitPress, setBandDrawn } from './state'

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    const started = await next(e)
    await startSession($)
    return started
  })

  // 세션이 끝나면 타이머를 멈추고 바탕화면 창 파일을 지운다.
  // /clear와 /resume은 같은 프로세스가 새 세션 ID로 이어 가고 session.start가 다시 오지 않으므로 이어 간다
  on('session.end', async ($, e, next) => {
    if (e.reason !== 'clear' && e.reason !== 'resume') await endSession($)
    else await continueSession($)
    return next(e)
  })

  on('command.run', { command: 'peekit' }, async ($, e) => runCommand($, String(e.args ?? '')))

  // Claude가 검증 서버 도구를 부르면 끝난 뒤 상태를 다시 읽고, 그 도구 줄에 판정 카드를 붙인다
  on('tool.call', async ($, e, next) => {
    const ran = await next(e)
    if (isCoreTool(String(e.tool))) await afterCoreTool($, e.tool_use_id)
    return ran
  })

  on('prompt.submit', async (_$, e, next) => {
    rt.touched = true
    return next(e)
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    rt.bandDrawn = true
    if (e.props.hasSurvey || (await getUi($)).hidden) return next(e)
    return band($, e)
  })

  on('ui.render', { component: 'PromptHint' }, async ($, e, next) => {
    const tail = await hintTail($)
    return tail ? next({ ...e, props: { ...e.props, tail } }) : next(e)
  })

  on('ui.render', { component: 'SessionMode' }, async ($, e, next) =>
    (await activeNow($)) ? next({ ...e, props: { ...e.props, modes: [...e.props.modes, T.mode] } }) : next(e),
  )

  on('ui.render', { component: 'ToolUse' }, async ($, e, next) => {
    if (!isCoreTool(String(e.props.tool))) return next(e)
    return toolCard($, e, await next(e))
  })

  // 'peekit'은 state.ts의 PANE과 같은 값이다. 검사 도구(claude plugin validate)가 다른 파일의 상수를 읽지 못해 글자로 쓴다
  on('ui.render', { component: 'Pane', requestId: 'peekit' }, async ($, e) => pane($, e))
}
