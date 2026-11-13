// 사용하기를 켰을 때 원래 입력창 위 띠에 입히는 디자인. 캔버스 3-2, 3-3 보드의 입력창 변신을
// 터미널이 그릴 수 있는 만큼(테두리 모양과 색, 배경, 이름표, 깜빡임)으로 옮겼다.

export type Skin = {
  id: string
  name: string
  border: string | null
  color: string
  alt?: string
  bg?: string
  fg?: string
  chip: string
  chipFg: string
  chipBg: string
  mark?: string
  markColor?: string
  markBlink?: boolean
  titleBar?: boolean
  // 하얀 말풍선: 꼬리를 달고 버튼을 버건디 M2 모양으로 그린다
  bubble?: boolean
}

export const SKINS: Skin[] = [
  { id: 'bubble', name: '하얀 말풍선', border: 'round', color: '#1f1f1f', bg: '#ffffff', fg: '#1f1f1f', chip: '피킷', chipFg: '#ffffff', chipBg: '#800020', bubble: true },
  { id: 'rpg', name: 'RPG 대화창', border: 'double', color: '#fffaf0', bg: '#262b66', fg: '#fffaf0', chip: '피킷', chipFg: '#262b66', chipBg: '#fffaf0', mark: '▼', markColor: '#fffaf0', markBlink: true },
  { id: 'neon', name: '네온 테두리', border: 'round', color: '#3df5ff', alt: '#ff4fd8', bg: '#14112a', fg: '#e9fdff', chip: 'PEEKIT ON', chipFg: '#14112a', chipBg: '#3df5ff' },
  { id: 'book', name: '책 펼침', border: 'single', color: '#3a1810', bg: '#fffdf6', fg: '#3a1810', chip: '세이브', chipFg: '#ffffff', chipBg: '#b3311f', mark: '▌', markColor: '#e2574c' },
  { id: 'comic', name: '만화 말풍선', border: 'round', color: '#3a1810', bg: '#ffffff', fg: '#3a1810', chip: 'PEEK!', chipFg: '#3a1810', chipBg: '#ffe08a' },
  { id: 'arcade', name: '아케이드', border: 'double', color: '#ff4fd8', alt: '#ffd23f', bg: '#0d0b14', fg: '#ffd23f', chip: 'PLAYER 2  PEEKIT', chipFg: '#0d0b14', chipBg: '#ff4fd8', mark: '1 CREDIT', markColor: '#ff4fd8', markBlink: true },
  { id: 'lcd', name: '휴대용 게임기', border: 'bold', color: '#3f5a1f', bg: '#c4d77a', fg: '#1e2a12', chip: 'PEEKIT', chipFg: '#c4d77a', chipBg: '#3f5a1f' },
  { id: 'crt', name: 'CRT 터미널', border: 'round', color: '#2bd96b', bg: '#06140c', fg: '#7dffad', chip: 'PEEKIT TTY', chipFg: '#06140c', chipBg: '#2bd96b', mark: '_', markColor: '#7dffad', markBlink: true },
  { id: 'window', name: '픽셀 창', border: 'single', color: '#3a1810', bg: '#f3ead8', fg: '#3a1810', chip: 'PEEKIT.EXE', chipFg: '#ffffff', chipBg: '#2f7f86', titleBar: true },
  { id: 'shield', name: '보호막', border: 'round', color: '#2f6fb5', alt: '#7fb2e8', bg: '#f4f9ff', fg: '#1f3f66', chip: '지키는 중', chipFg: '#ffffff', chipBg: '#2f6fb5' },
  { id: 'check', name: '체크 노트', border: 'classic', color: '#3a1810', bg: '#fffef8', fg: '#3a1810', chip: '확인할 정보', chipFg: '#fffef8', chipBg: '#3a1810' },
  { id: 'dot', name: '점 하나', border: null, color: '#e2574c', chip: '', chipFg: '#ffffff', chipBg: '#e2574c', mark: '▖', markColor: '#e2574c' },
]

export function skinById(id: string): Skin {
  return SKINS.find(s => s.id === id) ?? SKINS[0]
}

export function animated(s: Skin): boolean {
  return !!(s.alt || s.markBlink)
}
