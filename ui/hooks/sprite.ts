// 피킷 픽셀 그림. 큰 그림(24x19)은 보내준 캐릭터 시안 G를 칸 단위로 읽어 온 것이고,
// 띠에 쓰는 작은 그림(14x12)은 같은 특징(기운 테두리, V홈 책갈피, 접힌 면, 막대 눈, 발)을 줄여 그린 것.
// 터미널에서는 반칸 문자(▀ ▄)로 위아래 두 픽셀을 한 칸에 칠한다.

export type Mood = 'sleep' | 'idle' | 'watch' | 'keep' | 'refresh' | 'replan' | 'block' | 'smile'
export type Kind = 'big' | 'mini'
export type Cell = { ch: string; fg: string | null; bg: string | null }
export type Seg = { text: string; color: string | null; bg: string | null }

export const MOODS: Mood[] = ['sleep', 'idle', 'watch', 'keep', 'refresh', 'replan', 'block', 'smile']

const INK = '#3a1810'

export const TINTS: Record<string, Record<string, string>> = {
  cream: { w: '#fdf0db', f: '#f4e1c5', e: '#e2ceb4', d: '#cfb799', D: '#dbc5a6' },
  mint: { w: '#dff5e8', f: '#cdebd9', e: '#b9dcc7', d: '#a3cdb4', D: '#b5d9c3' },
  butter: { w: '#fff2c2', f: '#f6e4a8', e: '#e6d08c', d: '#d9bf73', D: '#e5cd86' },
  lavender: { w: '#efe6fb', f: '#e2d6f5', e: '#cfc0ec', d: '#b9a6e0', D: '#c7b6e8' },
  sky: { w: '#e5f0fc', f: '#d4e5f8', e: '#bfd5f0', d: '#a8c2e6', D: '#b8cfee' },
  peach: { w: '#ffe6da', f: '#f8d5c4', e: '#ecc0ab', d: '#e0aa92', D: '#e9baa4' },
}
export const TINT_IDS = Object.keys(TINTS)
export const TINT_NAMES: Record<string, string> = {
  cream: '크림', mint: '민트', butter: '버터', lavender: '라벤더', sky: '하늘', peach: '복숭아',
}

// 판정색 책갈피: 평소엔 베이지, 판정이 나오면 판정 색
const RIBBON: Record<Mood, [string, string]> = {
  sleep: ['#c9bdb0', '#a3978a'],
  idle: ['#c9b8a6', '#a8957f'],
  watch: ['#9b7be0', '#7556c0'],
  keep: ['#4caf6e', '#357f50'],
  refresh: ['#4f86e8', '#3765b8'],
  replan: ['#f0a23a', '#c27b1f'],
  block: ['#d94a3a', '#a8321f'],
  smile: ['#c9b8a6', '#a8957f'],
}

type Patch = [number, number, string[]]
type Form = {
  rows: string[]
  eyes: [number, number][]
  eye: Record<string, [number, number][]>
  fx: Record<string, Patch>
  extras: Partial<Record<Mood, Patch[]>>
}

const BIG: Form = {
  rows: [
    '.............ooooooo....',
    '.............orrrrRo....',
    '.....ooooooooorrrroooo..',
    '.....owwwwwwworrrrowwo..',
    '....owwwwwwwworrrrowwoo.',
    '....owwwwwwwworoorowodo.',
    '....owwwwwwwwooeeoowodo.',
    '...owwwwwwwwwwffffwodddo',
    '...owwwwwwwwwwwwwwwodddo',
    '..owwwwwwwwwwwwwwwoddddo',
    '..owwwwwwwwwwwwwwwoddDDo',
    '..owwwwwwwwwwwwwwwoddDDo',
    '.owwwwwwwwwwwwwwwodddDDo',
    '.owwwwwwwwwwwwwwwodddDDo',
    'owwwwwwwwwwwwwwwwodddDDo',
    'owwwwwwwwwwwwwwwoooooooo',
    '.oooowwwwwwwwwwwo.......',
    '....offooooooffoo.......',
    '....oooo....oooo........',
  ],
  eyes: [[6, 9], [11, 9]],
  eye: {
    open: [[0, 0], [0, 1], [0, 2]],
    closed: [[-1, 1], [0, 1], [1, 1]],
    happy: [[0, 0], [-1, 1], [1, 1]],
    up: [[0, -1], [0, 0], [0, 1]],
    wide: [[0, -1], [0, 0], [0, 1], [0, 2]],
    stern: [[-1, 0], [0, 1], [0, 2]],
  },
  fx: {
    lines: [-7, 1, ['.k....', '..k...', '...k..', '......', 'kk....', '..kk..', '......', '.kkk..']],
    spark: [22, -4, ['...yy..', '..yky..', '.yky...', '.yy....', '....yy.', '...yky.', '..yky..', '..yy...']],
    swap: [23, -2, ['...b.', 'bbbbb', '...b.', '.....', '.b...', 'bbbbb', '.b...']],
    ask: [23, -3, ['.aa.', 'a..a', '...a', '..a.', '....', '..a.']],
    bang: [23, -3, ['x.x', 'x.x', 'x.x', '...', 'x.x']],
    z: [22, -4, ['vvv', '..v', '.v.', 'v..', 'vvv']],
    drop: [-2, 4, ['.s', 'ss', 'ss']],
  },
  extras: {
    watch: [[-2, 13, ['..oooooooo', '..owwwwwwo', 'oooggggwwo', 'owowwwwwwo', 'ooogggwwwo', '..owwwwwwo', '..oooooooo']]],
    keep: [
      [-2, 9, ['oo..', 'owo.', 'owwo', '.owo', '..oo']],
      [18, 9, ['..oo', '.owo', 'owwo', 'owo.', 'oo..']],
    ],
  },
}

const MINI: Form = {
  rows: [
    '......ooooo...',
    '......orrRo...',
    '..ooooorrrooo.',
    '..owwwororowo.',
    '.owwwwwoeowodo',
    '.owwwwwwwwwodo',
    'owwwwwwwwwoddo',
    'owwwwwwwwwoddo',
    'owwwwwwwwwoooo',
    '.ooowwwwwwo...',
    '...ofooofo....',
    '...ooo.ooo....',
  ],
  eyes: [[3, 5], [8, 5]],
  eye: {
    open: [[0, 0], [0, 1]],
    closed: [[-1, 1], [0, 1], [1, 1]],
    happy: [[0, 0], [-1, 1], [1, 1]],
    up: [[0, -1], [0, 0]],
    wide: [[0, -1], [0, 0], [0, 1]],
    stern: [[-1, 0], [0, 1]],
  },
  fx: {
    lines: [-5, 0, ['...k.', 'k..k.', '.k...', '.....', 'kk...']],
    spark: [13, -3, ['.y...', '.y..y', '...y.', '.....', '...yy']],
    swap: [13, -2, ['...b.', 'bbbbb', '...b.', '.....', '.b...', 'bbbbb', '.b...']],
    ask: [13, -3, ['.aa.', 'a..a', '...a', '..a.', '....', '..a.']],
    bang: [13, -3, ['x.x', 'x.x', 'x.x', '...', 'x.x']],
    z: [12, -4, ['vvv', '..v', '.v.', 'v..', 'vvv']],
    drop: [-2, 2, ['.s', 'ss']],
  },
  extras: {},
}

const FORMS: Record<Kind, Form> = { big: BIG, mini: MINI }

const MOOD_EYE: Record<Mood, string> = {
  sleep: 'closed', idle: 'open', watch: 'open', keep: 'happy', refresh: 'wide', replan: 'up', block: 'stern', smile: 'happy',
}
const MOOD_FX: Record<Mood, string[]> = {
  sleep: ['z'], idle: [], watch: ['lines'], keep: ['spark'], refresh: ['swap'], replan: ['drop', 'ask'], block: ['bang'], smile: [],
}
const FX_COL: Record<string, string> = {
  k: INK, y: '#f2c230', b: '#4f86e8', a: '#e8962e', x: '#d94a3a', s: '#8fd0f0', v: '#a597c9',
}

export type SpriteOptions = { tint?: string; ribbon?: 'brand' | 'verdict'; fx?: boolean }

function stamp(m: Map<string, string>, pat: string[], x0: number, y0: number, colors: Record<string, string>): void {
  pat.forEach((row, dy) => {
    for (let dx = 0; dx < row.length; dx++) {
      const c = colors[row[dx]]
      if (c) m.set(`${x0 + dx},${y0 + dy}`, c)
    }
  })
}

/** 한 표정의 픽셀 지도: "x,y" -> 색 */
export function pixels(kind: Kind, mood: Mood, opt: SpriteOptions = {}): Map<string, string> {
  const f = FORMS[kind]
  const pal: Record<string, string> = {
    o: INK, r: '#fa896d', R: '#8c422e', g: '#b7a99a', ...(TINTS[opt.tint ?? 'cream'] ?? TINTS.cream),
  }
  if (opt.ribbon === 'verdict') {
    pal.r = RIBBON[mood][0]
    pal.R = RIBBON[mood][1]
  }
  const m = new Map<string, string>()
  f.rows.forEach((row, y) => {
    for (let x = 0; x < row.length; x++) {
      const k = row[x]
      if (k !== '.') m.set(`${x},${y}`, pal[k] ?? INK)
    }
  })
  const fxOn = opt.fx !== false
  if (fxOn) for (const [x0, y0, pat] of f.extras[mood] ?? []) stamp(m, pat, x0, y0, pal)
  const eye = f.eye[MOOD_EYE[mood]] ?? f.eye.open
  f.eyes.forEach(([ex, ey], i) => {
    for (const [dx, dy] of eye) m.set(`${ex + (i === 1 ? -dx : dx)},${ey + dy}`, INK)
  })
  if (fxOn) {
    for (const k of MOOD_FX[mood]) {
      const [x0, y0, pat] = f.fx[k]
      stamp(m, pat, x0, y0, FX_COL)
    }
  }
  return m
}

type Bounds = { x0: number; y0: number; x1: number; y1: number }

function boundsOf(kind: Kind, fx: boolean): Bounds {
  const b: Bounds = { x0: 0, y0: 0, x1: FORMS[kind].rows[0].length - 1, y1: FORMS[kind].rows.length - 1 }
  for (const mood of MOODS) {
    for (const key of pixels(kind, mood, { fx }).keys()) {
      const [x, y] = key.split(',').map(Number)
      b.x0 = Math.min(b.x0, x)
      b.y0 = Math.min(b.y0, y)
      b.x1 = Math.max(b.x1, x)
      b.y1 = Math.max(b.y1, y)
    }
  }
  if ((b.y1 - b.y0 + 1) % 2 === 1) b.y0 -= 1
  return b
}

// 표정이 바뀌어도 그림 칸 크기가 흔들리지 않게, 모든 표정을 다 덮는 틀을 쓴다
const BOUNDS: Record<string, Bounds> = {
  'big:1': boundsOf('big', true),
  'big:0': boundsOf('big', false),
  'mini:1': boundsOf('mini', true),
  'mini:0': boundsOf('mini', false),
}

/** 반칸 문자로 바꾼 칸들. 한 칸 = 위 픽셀(글자색) + 아래 픽셀(배경색) */
export function cells(kind: Kind, mood: Mood, opt: SpriteOptions = {}): Cell[][] {
  const m = pixels(kind, mood, opt)
  const b = BOUNDS[`${kind}:${opt.fx === false ? 0 : 1}`]
  const out: Cell[][] = []
  for (let y = b.y0; y <= b.y1; y += 2) {
    const row: Cell[] = []
    for (let x = b.x0; x <= b.x1; x++) {
      const top = m.get(`${x},${y}`) ?? null
      const bot = m.get(`${x},${y + 1}`) ?? null
      if (!top && !bot) row.push({ ch: ' ', fg: null, bg: null })
      else if (top && !bot) row.push({ ch: '▀', fg: top, bg: null })
      else if (!top && bot) row.push({ ch: '▄', fg: bot, bg: null })
      else if (top === bot) row.push({ ch: '█', fg: top, bg: null })
      else row.push({ ch: '▀', fg: top, bg: bot })
    }
    out.push(row)
  }
  return out
}

/** 같은 색이 이어지는 칸을 한 덩어리로 묶은 줄들 (글자 칸으로 그릴 때 쓴다) */
export function segments(kind: Kind, mood: Mood, opt: SpriteOptions = {}): Seg[][] {
  return cells(kind, mood, opt).map(row => {
    const segs: Seg[] = []
    for (const c of row) {
      const last = segs[segs.length - 1]
      if (last && last.color === c.fg && last.bg === c.bg) last.text += c.ch
      else segs.push({ text: c.ch, color: c.fg, bg: c.bg })
    }
    return segs
  })
}

const DEFAULT_COLOR = 0x01000000
const B64 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'

function base64(bytes: Uint8Array): string {
  let s = ''
  for (let i = 0; i < bytes.length; i += 3) {
    const n = (bytes[i] << 16) | ((bytes[i + 1] ?? 0) << 8) | (bytes[i + 2] ?? 0)
    s += B64[(n >>> 18) & 63] + B64[(n >>> 12) & 63]
    s += i + 1 < bytes.length ? B64[(n >>> 6) & 63] : '='
    s += i + 2 < bytes.length ? B64[n & 63] : '='
  }
  return s
}

function put32(b: Uint8Array, o: number, v: number): void {
  b[o] = v & 255
  b[o + 1] = (v >>> 8) & 255
  b[o + 2] = (v >>> 16) & 255
  b[o + 3] = (v >>> 24) & 255
}

/** 터미널 Raster 칸 데이터: [글자, 글자색, 배경색] u32 세 개씩, base64 */
export function raster(kind: Kind, mood: Mood, opt: SpriteOptions = {}): { columns: number; rows: number; cells: string } {
  const grid = cells(kind, mood, opt)
  const rows = grid.length
  const columns = grid[0].length
  const bytes = new Uint8Array(rows * columns * 12)
  let o = 0
  for (const row of grid) {
    for (const c of row) {
      put32(bytes, o, c.ch.codePointAt(0) ?? 32)
      put32(bytes, o + 4, c.fg ? parseInt(c.fg.slice(1), 16) : DEFAULT_COLOR)
      put32(bytes, o + 8, c.bg ? parseInt(c.bg.slice(1), 16) : DEFAULT_COLOR)
      o += 12
    }
  }
  return { columns, rows, cells: base64(bytes) }
}

/** 같은 줄에 이어진 같은 색 칸을 한 덩어리로: [x, y, 길이, 색]. 표정이 바뀌어도 틀 크기는 같다 */
export function runsOf(kind: Kind, mood: Mood, opt: SpriteOptions = {}): { cols: number; rows: number; runs: [number, number, number, string][] } {
  const m = pixels(kind, mood, opt)
  const b = BOUNDS[`${kind}:${opt.fx === false ? 0 : 1}`]
  const runs: [number, number, number, string][] = []
  for (let y = b.y0; y <= b.y1; y++) {
    let x = b.x0
    while (x <= b.x1) {
      const c = m.get(`${x},${y}`)
      if (!c) {
        x++
        continue
      }
      let run = 1
      while (x + run <= b.x1 && m.get(`${x + run},${y}`) === c) run++
      runs.push([x - b.x0, y - b.y0, run, c])
      x += run
    }
  }
  return { cols: b.x1 - b.x0 + 1, rows: b.y1 - b.y0 + 1, runs }
}

/** SVG를 그리는 화면(VS Code 창, 데스크톱 앱)용 픽셀 그림. 같은 줄에 이어진 같은 색은 사각형 하나로 묶는다 */
export function svg(kind: Kind, mood: Mood, opt: SpriteOptions = {}, scale = 6): { source: string; width: number; height: number } {
  const { cols, rows, runs } = runsOf(kind, mood, opt)
  const rects = runs.map(([x, y, n, c]) => `<rect x="${x}" y="${y}" width="${n}" height="1" fill="${c}"/>`)
  const width = cols * scale
  const height = rows * scale
  const source =
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${cols} ${rows}" width="${width}" height="${height}" shape-rendering="crispEdges">` +
    rects.join('') +
    '</svg>'
  return { source, width, height }
}

/** 칸 크기 (가로 칸 수, 세로 줄 수) */
export function size(kind: Kind, fx = true): { columns: number; rows: number } {
  const b = BOUNDS[`${kind}:${fx ? 1 : 0}`]
  return { columns: b.x1 - b.x0 + 1, rows: (b.y1 - b.y0 + 1) / 2 }
}
