// 피킷 UI의 색과 글씨 톤.

export const SOFT = '#efe2cf'
export const MUTED = '#7a6555'
export const RED = '#b3311f'
// 하얀 말풍선: 하얀 바탕, 검은 글씨, 버건디 버튼
export const WHITE = '#ffffff'
export const BLACK = '#1f1f1f'
export const BURGUNDY = '#800020'
export const GREY = '#6b6b6b'
// T2 한도 게이지: 피킷이 쓴 만큼(버건디), 아낀 만큼(금색 줄무늬). 색약 구분 검사 통과, 금색은 글자를 바로 붙여 대비를 보충
export const GAUGE_USED = '#b03050'
export const GAUGE_SAVED = '#d9a514'
// T1 코인 팡: 금화와 아낀 달러 배지
export const COIN = '#f2c230'
export const COIN_EDGE = '#b8860b'
export const BADGE_BG = '#3b2a20'
export const BADGE_FG = '#ffe08a'
// 캔버스 Savings 보드 색: 카드 크림, 테두리 갈색, 안쪽 베이지, 쓴 만큼 회갈색, 아낀 만큼 노란 줄무늬
export const CARD = '#fffaf3'
export const CARD_INK = '#3b2a20'
export const T2_USED = '#8f7d6c'
export const T2_SAVED = '#f2c230'
export const T2_SAVED_LIGHT = '#ffe08a'
export const T2_SAVED_TEXT = '#8a6d00'

// 글씨 색(fg)과 보조 칸 바탕(soft). soft가 'default'면 바탕을 칠하지 않는다
export type Tone = { fg?: string; soft: string }

export const PAPER_TONE: Tone = { fg: BLACK, soft: SOFT }
