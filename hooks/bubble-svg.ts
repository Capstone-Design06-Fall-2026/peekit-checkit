// 원격 화면 말풍선을 SVG 한 장으로 그린다.
// VS Code 창은 상자 간격과 글꼴을 마음대로 못 정해서, 말풍선(꼬리, 글자, 아낀 토큰 막대)은 그림 한 장으로 그리고
// 누르는 버튼만 그 아래에 그 화면의 버튼으로 둔다. 글꼴은 주아체(윈도우에 깔려 있으면), 없으면 맑은 고딕.

import { T } from './copy'
import type { Kind, Mood } from './sprite'
import { runsOf } from './sprite'
import {
  BADGE_BG,
  BADGE_FG,
  BLACK,
  CARD,
  CARD_INK,
  COIN,
  COIN_EDGE,
  GREY,
  T2_SAVED,
  T2_SAVED_LIGHT,
  T2_SAVED_TEXT,
  T2_USED,
  WHITE,
} from './theme'

export type SvgRow =
  | { k: 'chips'; chips: { text: string; bg: string }[]; title?: string }
  | { k: 'title'; text: string }
  | { k: 'text'; text: string; dim?: boolean }
  | { k: 'hero'; text: string; amount?: string }
  | { k: 'check'; mark: string; color: string; text: string; note?: string }
  | { k: 'caption'; text: string }
  | { k: 'limit'; used: number; saved: number }

const SVG_FONT = "Jua, 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif"
const BUBBLE_W = 420
const BUBBLE_PAD = 20
// 위아래 여백. VS Code 띠는 12줄(약 220px)보다 높으면 스크롤이 생겨서 좁게 잡는다
const PAD_Y = 14
// 픽셀 말풍선 한 칸 크기(px)
const PIXEL = 3
// 말풍선 테두리: 어두운 VS Code 바탕에서도 보이는 연한 회갈색
const BUBBLE_EDGE = '#cfc6ba'

function esc(s: string): string {
  return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
}

/** 글자 폭 어림 (한글 한 자는 글자 크기만큼, 영문과 숫자는 절반쯤) */
function textWidth(s: string, size: number): number {
  let w = 0
  for (const ch of s) {
    const c = ch.codePointAt(0) ?? 0
    // 주아체 실측(Edge로 그려 잼): 한글 한 자 약 0.81em, 띄어쓰기 0.3em. 조금 넉넉하게 잡는다
    w += c >= 0x1100 ? size * 0.86 : ch === ' ' ? size * 0.32 : size * 0.52
  }
  return w
}

function wrapText(s: string, size: number, max: number): string[] {
  const out: string[] = []
  let line = ''
  for (const word of s.split(' ')) {
    const next = line ? `${line} ${word}` : word
    if (line && textWidth(next, size) > max) {
      out.push(line)
      line = word
    } else line = next
  }
  if (line) out.push(line)
  return out
}

function svgText(x: number, y: number, s: string, size: number, fill: string, bold = false): string {
  const w = bold ? ' font-weight="700"' : ''
  return `<text x="${x}" y="${y}" font-family="${SVG_FONT}" font-size="${size}"${w} fill="${fill}">${esc(s)}</text>`
}

function svgTextAt(x: number, y: number, s: string, size: number, fill: string, anchor: string, bold = false): string {
  const w = bold ? ' font-weight="700"' : ''
  return `<text x="${x}" y="${y}" text-anchor="${anchor}" font-family="${SVG_FONT}" font-size="${size}"${w} fill="${fill}">${esc(s)}</text>`
}

/** 말풍선 그림: 픽셀 하얀 말풍선 + 오른쪽 ▶ 꼬리 + 줄들. pet이 있으면 같은 그림 오른쪽에 피킷(coins면 머리 위에 금화).
 * alt에는 글자를 다 담는다 */
export function bubbleSvg(rows: SvgRow[], pet?: { mood: Mood; tint: string; coins?: boolean }): { source: string; width: number; height: number; alt: string } {
  const inner = BUBBLE_W - BUBBLE_PAD * 2
  const x0 = BUBBLE_PAD
  const body: string[] = []
  const alt: string[] = []
  let y = PAD_Y - 2
  const lines = (s: string, size: number, step: number, fill: string, bold = false) => {
    for (const ln of wrapText(s, size, inner)) {
      y += step
      body.push(svgText(x0, y, ln, size, fill, bold))
    }
    alt.push(s)
  }
  for (const r of rows) {
    if (r.k === 'chips') {
      let x = x0
      for (const c of r.chips) {
        const w = Math.round(textWidth(c.text, 13) + 18)
        body.push(`<rect x="${x}" y="${y + 4}" width="${w}" height="24" rx="12" fill="${c.bg}"/>`)
        body.push(svgText(x + 9, y + 21, c.text, 13, WHITE))
        alt.push(c.text)
        x += w + 6
      }
      if (r.title) {
        body.push(svgText(x + 4, y + 22, r.title, 17, BLACK, true))
        alt.push(r.title)
      }
      y += 32
    } else if (r.k === 'title') {
      lines(r.text, 18, 26, BLACK, true)
      y += 4
    } else if (r.k === 'text') {
      lines(r.text, 15, 23, r.dim ? GREY : BLACK)
    } else if (r.k === 'hero') {
      // 큰 글씨 + 말풍선 안 오른쪽 끝에 금화와 아낀 달러 배지
      const bw = r.amount ? Math.round(textWidth(r.amount, 16) + 22) : 0
      const room = r.amount ? inner - bw - 38 : inner
      const top = y + 2
      for (const ln of wrapText(r.text, 19, room)) {
        y += 28
        body.push(svgText(x0, y, ln, 19, BLACK, true))
      }
      alt.push(r.text)
      if (r.amount) {
        const bx = x0 + inner - bw
        const by = top + 6
        body.push(pillSvg(bx, by, bw, 28, BADGE_BG))
        body.push(svgTextAt(bx + bw / 2, by + 20, r.amount, 16, BADGE_FG, 'middle', true))
        body.push(coinSvg(bx - 30, by + 3, 22, 0))
        alt.push(r.amount)
      }
      y += 6
    } else if (r.k === 'check') {
      y += 24
      body.push(svgText(x0, y, r.mark, 16, r.color))
      body.push(svgText(x0 + 22, y, r.text, 15, BLACK))
      if (r.note) body.push(svgText(x0 + 30 + textWidth(r.text, 15), y, r.note, 13, GREY))
      alt.push(`${r.mark} ${r.text}${r.note ? ` ${r.note}` : ''}`)
    } else if (r.k === 'caption') {
      y += 2
      lines(r.text, 12, 19, GREY)
    } else if (r.k === 'limit') {
      // 이번 주 한도 게이지 (캔버스 T2 모양): 사용량, 절약량(금색 줄무늬), 잔여량. 칸 길이는 시안 그대로 예시(화면에는 안 적음, min 요청)
      y += 12
      const label = T.save.t2Title
      // 맑은 고딕 굵은 글씨는 주아체보다 넓어서 넉넉하게 잡는다
      const lw = Math.round(textWidth(label, 13) * 1.2) + 12
      const gx = x0 + lw + 3
      const gw = inner - lw - 6
      const gh = 18
      const uw = Math.round((gw * r.used) / 100)
      const sw = Math.round((gw * r.saved) / 100)
      body.push(svgText(x0, y + 14, label, 13, CARD_INK, true))
      body.push(
        `<g shape-rendering="crispEdges"><rect x="${gx}" y="${y}" width="${gw}" height="${gh}" fill="${CARD}"/>` +
          `<rect x="${gx}" y="${y}" width="${uw}" height="${gh}" fill="${T2_USED}"/>` +
          `<rect x="${gx + uw}" y="${y}" width="${sw}" height="${gh}" fill="url(#pkgold)"/>` +
          `${pixBorder(gx - 3, y - 3, gw + 6, gh + 6, 3, CARD_INK)}</g>`,
      )
      y += gh + 17
      // 이름은 그 칸 아래 가운데 (캔버스 T2처럼). 글꼴 폭이 달라도 서로 안 겹친다
      body.push(svgTextAt(gx + uw / 2, y, T.save.t2Used, 12, CARD_INK, 'middle'))
      body.push(svgTextAt(gx + uw + sw / 2, y, T.save.t2Saved, 12, T2_SAVED_TEXT, 'middle', true))
      body.push(svgTextAt(gx + uw + sw + (gw - uw - sw) / 2, y, T.save.t2Left, 12, CARD_INK, 'middle'))
      y += 4
      alt.push(`${T.save.t2Title}: ${T.save.t2Used}, ${T.save.t2Saved}, ${T.save.t2Left}`)
    }
  }
  // 픽셀 말풍선: 칸(PIXEL px)으로 모양을 정하고, 바깥과 닿는 칸은 연한 테두리(어두운 바탕에서도 보임), 안쪽은 하얀 칸.
  // 오른쪽 아래쯤에 ▶ 꼬리(1, 2, 3, 4, 3, 2, 1칸)를 단다
  const P = PIXEL
  const wu = Math.ceil(BUBBLE_W / P)
  const hu = Math.max(20, Math.ceil((y + PAD_Y) / P))
  const tl = 4
  const tc = Math.max(5, hu - 9)
  const inside = (x: number, yy: number): boolean => {
    if (x < 0 || yy < 0 || yy >= hu) return false
    if (x < wu) {
      const notch = (a: number, b: number) => (a === 0 && b < 2) || (a === 1 && b === 0)
      return !(notch(yy, x) || notch(yy, wu - 1 - x) || notch(hu - 1 - yy, x) || notch(hu - 1 - yy, wu - 1 - x))
    }
    const d = Math.abs(yy - tc)
    return d <= 3 && x - wu < tl - d
  }
  const cells: string[] = []
  for (let yy = 0; yy < hu; yy++) {
    let x = 0
    while (x < wu + tl) {
      if (!inside(x, yy)) {
        x++
        continue
      }
      const edge = (cx: number) => !inside(cx - 1, yy) || !inside(cx + 1, yy) || !inside(cx, yy - 1) || !inside(cx, yy + 1)
      const kind = edge(x)
      let n = 1
      while (inside(x + n, yy) && edge(x + n) === kind) n++
      cells.push(`<rect x="${x * P}" y="${yy * P}" width="${n * P}" height="${P}" fill="${kind ? BUBBLE_EDGE : WHITE}"/>`)
      x += n
    }
  }
  let width = (wu + tl) * P
  let height = hu * P
  let petSvg = ''
  if (pet) {
    const sp = spritePart('big', pet.mood, pet.tint, 0, 0, 3)
    const px = width + 10
    // 꼬리가 피킷 몸 가운데를 가리키고, 말풍선이 피킷보다 크면 피킷 발이 말풍선 아래 선에 맞게
    const py = Math.max(pet.coins ? 26 : 0, Math.min(tc * P - 20, height - sp.hgt))
    let coins = ''
    if (pet.coins) {
      const mid = px + (sp.x0 + sp.x1) / 2
      for (let i = 0; i < 3; i++) coins += coinSvg(Math.round(mid - 8 + (i - 1) * 24), py - (i === 1 ? 26 : 20), 16, i * 0.3)
    }
    petSvg = `<g transform="translate(${px} ${py})">${sp.svg}</g>${coins}`
    width = px + sp.w
    height = Math.max(height, py + sp.hgt)
    alt.push(T.pane.alt)
  }
  // 아래 버튼 줄과 띄우는 칸 (VS Code 상자 간격은 한 줄 높이라 너무 넓어서 그림 안에 둔다)
  height += 6
  const source =
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${width} ${height}" width="${width}" height="${height}" shape-rendering="crispEdges">` +
    `<defs><pattern id="pkgold" width="8" height="8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">` +
    `<rect width="4" height="8" fill="${T2_SAVED}"/><rect x="4" width="4" height="8" fill="${T2_SAVED_LIGHT}"/></pattern></defs>` +
    `${cells.join('')}${petSvg}<g shape-rendering="auto">${body.join('')}</g></svg>`
  return { source, width, height, alt: alt.join(' · ') }
}

/** 캔버스식 픽셀 테두리: 네 변만 칠하고 모서리 칸은 비운다 (box-shadow 네 방향과 같은 모양) */
function pixBorder(x: number, y: number, w: number, hgt: number, b: number, color: string): string {
  return (
    `<rect x="${x + b}" y="${y}" width="${w - 2 * b}" height="${b}" fill="${color}"/>` +
    `<rect x="${x + b}" y="${y + hgt - b}" width="${w - 2 * b}" height="${b}" fill="${color}"/>` +
    `<rect x="${x}" y="${y + b}" width="${b}" height="${hgt - 2 * b}" fill="${color}"/>` +
    `<rect x="${x + w - b}" y="${y + b}" width="${b}" height="${hgt - 2 * b}" fill="${color}"/>`
  )
}

/** 피킷 칸 그림을 SVG 조각으로 (말풍선 그림 안에 넣을 때) */
function spritePart(kind: Kind, mood: Mood, tint: string, x: number, y: number, scale: number): { svg: string; w: number; hgt: number; x0: number; x1: number } {
  const { cols, rows, runs } = runsOf(kind, mood, { tint })
  const svg = runs.map(([cx, cy, n, c]) => `<rect x="${x + cx * scale}" y="${y + cy * scale}" width="${n * scale}" height="${scale}" fill="${c}"/>`).join('')
  // 그림이 실제로 칠해진 가로 범위 (금화를 머리 위 가운데에 놓을 때)
  const x0 = Math.min(...runs.map(r => r[0])) * scale
  const x1 = Math.max(...runs.map(r => r[0] + r[2])) * scale
  return { svg, w: cols * scale, hgt: rows * scale, x0, x1 }
}

/** 픽셀 금화 (팔각형, 진한 금색 테두리, 가운데 세로 홈). delay가 있으면 그 시각부터 통통 튄다 */
function coinSvg(cx: number, cy: number, s: number, delay?: number): string {
  const o = (k: number) => {
    const z = s - 2 * k
    const p = (u: number, v: number) => `${Math.round(cx + k + z * u)},${Math.round(cy + k + z * v)}`
    return [p(0.3, 0), p(0.7, 0), p(1, 0.3), p(1, 0.7), p(0.7, 1), p(0.3, 1), p(0, 0.7), p(0, 0.3)].join(' ')
  }
  const k = Math.max(2, Math.round(s / 7))
  const bw = Math.max(2, Math.round(s / 8))
  const slot = `<rect x="${cx + Math.round((s - bw) / 2)}" y="${cy + Math.round(s * 0.28)}" width="${bw}" height="${Math.round(s * 0.44)}" fill="${COIN_EDGE}"/>`
  const move =
    delay === undefined
      ? ''
      : `<animateTransform attributeName="transform" type="translate" values="0 0;0 -5;0 0" dur="1.2s" begin="${delay}s" repeatCount="indefinite" calcMode="discrete"/>`
  return `<g shape-rendering="crispEdges"><polygon points="${o(0)}" fill="${COIN_EDGE}"/><polygon points="${o(k)}" fill="${COIN}"/>${slot}${move}</g>`
}

/** 모서리 한 칸(3px)을 깎은 픽셀 알약 */
function pillSvg(x: number, y: number, w: number, hgt: number, fill: string): string {
  return (
    `<g shape-rendering="crispEdges"><rect x="${x + 3}" y="${y}" width="${w - 6}" height="${hgt}" fill="${fill}"/>` +
    `<rect x="${x}" y="${y + 3}" width="${w}" height="${hgt - 6}" fill="${fill}"/></g>`
  )
}
