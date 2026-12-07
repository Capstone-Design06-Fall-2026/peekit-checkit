// 모델 설정 화면: 피킷 내부 모델의 제공자, 모델, 주소를 고르고 연결을 시험한다.
// 고르는 일만 한다. 읽기와 저장, 모델 목록, 연결 시험은 같은 세션의 피킷 프로세스에 로컬 통로로 맡긴다
// (MCP 도구가 아님: peekit_checkit/runtime/channel.py). 키는 받지 않고, 키 파일 위치만 알려 준다.
// 입력칸이 있어서 원격 화면에서도 말풍선 그림이 아니라 상자로 그린다.

import type { ModelProvider, ModelState, ModelView } from '../types'
import { closeAll, setPanel } from './actions'
import { T } from './copy'
import { errText } from './format'
import { channelFetch } from './relay'
import { getModel, setModel } from './state'
import { GREY, MUTED, RED } from './theme'
import { bubble, m2, press, say } from './widgets'

// ---------- 피킷 프로세스에 묻기 ----------

// CLI 연결 시험은 CLI의 시간 제한(300초)까지 걸릴 수 있다
const WAIT_MS: Record<string, number> = { test: 310000, models: 60000 }

/** POST /panel/<route>. 통로를 못 찾았거나 거절되면 사람이 읽을 말로 실패한다 */
async function modelCall($: any, route: string, body: Record<string, unknown> = {}): Promise<any> {
  let r: { status: number; text: string }
  try {
    r = await channelFetch($, '/panel/' + route, body, WAIT_MS[route] ?? 10000)
  } catch {
    throw new Error(T.model.noServer)
  }
  let out: any
  try {
    out = JSON.parse(r.text)
  } catch {
    out = {}
  }
  if (r.status !== 200) throw new Error(r.status === 403 ? T.model.noServer : String(out.error || T.err.tool))
  return out
}

function current(view: ModelView | null): ModelProvider | undefined {
  return view?.providers.find(p => p.id === view.provider)
}

async function failed($: any, err: unknown): Promise<void> {
  const why = errText(err)
  await setModel($, m => ({ ...m, busy: '', error: why }))
  $.ui.toast(why)
}

async function showView($: any, view: ModelView, more: Partial<ModelState> = {}): Promise<void> {
  await setModel($, m => ({ ...m, ...more, view, error: '' }))
}

async function loadList($: any, provider: string): Promise<void> {
  await setModel($, m => ({ ...m, busy: 'list' }))
  try {
    const out = await modelCall($, 'models', { provider })
    const entry = out.error ? { models: [], error: String(out.error) } : { models: (out.models ?? []).map(String) }
    await setModel($, m => ({ ...m, busy: '', lists: { ...m.lists, [provider]: entry } }))
  } catch (err) {
    await failed($, err)
  }
}

// ---------- 할 일 ----------

export async function openModel($: any): Promise<void> {
  await setPanel($, 'model')
  await setModel($, m => ({ ...m, error: '', test: null }))
  try {
    const view: ModelView = await modelCall($, 'settings')
    await showView($, view)
    if (view.provider) await loadList($, view.provider)
  } catch (err) {
    await failed($, err)
  }
}

export async function chooseProvider($: any, id: string): Promise<void> {
  const m = await getModel($)
  const row = m.view?.providers.find(p => p.id === id)
  if (!row || id === m.view?.provider) return
  if (row.kind === 'cli' && !row.installed) {
    // 설치되지 않은 CLI는 고를 수 없다. 고른 칸은 다시 그릴 때 원래 제공자로 돌아간다
    await setModel($, x => ({ ...x, error: '' }))
    $.ui.toast(T.model.notInstalled(row.label))
    return
  }
  try {
    await showView($, await modelCall($, 'save', { provider: id }), { test: null })
    if (!m.lists[id]) await loadList($, id)
  } catch (err) {
    await failed($, err)
  }
}

export async function chooseModel($: any, name: string): Promise<void> {
  const m = await getModel($)
  if (!m.view || !name.trim()) return
  try {
    await showView($, await modelCall($, 'save', { provider: m.view.provider, model: name.trim() }), {
      test: null,
      rev: m.rev + 1,
    })
  } catch (err) {
    await failed($, err)
  }
}

export async function saveBaseUrl($: any, url: string): Promise<void> {
  const m = await getModel($)
  const provider = m.view?.provider
  if (!provider) return
  try {
    await showView($, await modelCall($, 'save', { provider, base_url: url.trim() }), {
      test: null,
      rev: m.rev + 1,
    })
    await loadList($, provider)
  } catch (err) {
    await failed($, err)
  }
}

export async function runTest($: any): Promise<void> {
  await setModel($, m => ({ ...m, busy: 'test', test: null }))
  try {
    const test = await modelCall($, 'test')
    await setModel($, m => ({ ...m, busy: '', test }))
  } catch (err) {
    await failed($, err)
  }
}

// ---------- 그리기 ----------

function testLine(els: any, m: ModelState): any {
  const { Text } = els
  if (m.busy === 'test') return say(els, T.model.testing, { color: MUTED })
  if (!m.test) return null
  if (m.test.ok) return <Text color="#23734a">{T.model.testOk((m.test.ms / 1000).toFixed(1), m.test.model)}</Text>
  return <Text color={RED}>{T.model.testFail(m.test.error ?? '')}</Text>
}

function modelRows(els: any, $: any, m: ModelState, row: ModelProvider): any[] {
  const { Select, Input, Text } = els
  const rows: any[] = []
  const list = m.lists[row.id]
  const names = list?.models ?? []
  const options = (names.includes(row.model) || !row.model ? names : [row.model, ...names]).map(n => ({ value: n }))
  if (options.length) {
    rows.push(
      <Select
        key="model-name"
        label={T.model.model}
        value={row.model || undefined}
        options={options}
        onSelect={(v: string) => press(() => chooseModel($, v))}
      />,
    )
  } else {
    rows.push(say(els, `${T.model.model}: ${row.model || (row.kind === 'cli' ? T.model.cliDefault : T.model.noModel)}`))
  }
  if (m.busy === 'list') rows.push(say(els, T.model.loadingList, { color: MUTED }))
  else if (list?.error) rows.push(<Text color={MUTED}>{T.model.listFailed(list.error)}</Text>)
  rows.push(
    <Input
      key={`model-typed-${m.rev}`}
      label={T.model.typed}
      placeholder={T.model.typedHint}
      submitLabel={T.model.save}
      onSubmit={(v: string) => press(() => chooseModel($, v))}
    />,
  )
  return rows
}

function apiRows(els: any, $: any, m: ModelState, view: ModelView, row: ModelProvider): any[] {
  const { Input, Text } = els
  const rows: any[] = [
    <Input
      key={`model-url-${m.rev}`}
      label={T.model.url}
      value={row.base_url ?? ''}
      placeholder={T.model.urlHint}
      submitLabel={T.model.save}
      onSubmit={(v: string) => press(() => saveBaseUrl($, v))}
    />,
    say(els, `${T.model.key}: ${T.model.keySource(row.key)}`),
  ]
  const name = row.id === 'openai' ? 'OPENAI_API_KEY' : 'ANTHROPIC_API_KEY'
  if (!row.key) rows.push(<Text color={MUTED}>{T.model.keyWhere(view.keys_file, name)}</Text>)
  return rows
}

/** 모델 설정 상자 */
export function modelBox(els: any, $: any, m: ModelState): any {
  const { Box, Select, Text } = els
  const close = m2(els, 'close', '0', T.btn.close, 'secondary', () => closeAll($))
  const rows: any[] = [say(els, T.model.title, { bold: true, size: 'heading' })]
  const view = m.view
  if (!view) {
    rows.push(m.error ? <Text color={RED}>{m.error}</Text> : say(els, T.model.loading, { color: MUTED }))
    rows.push(<Box flexDirection="row">{close}</Box>)
    return bubble(els, rows)
  }
  rows.push(say(els, T.model.intro, { color: GREY }))
  if (view.error) rows.push(<Text color={RED}>{view.error}</Text>)
  if (view.origin === 'env') rows.push(say(els, T.model.fromEnv, { color: MUTED }))
  rows.push(
    <Select
      key="model-provider"
      label={T.model.provider}
      value={view.provider ?? undefined}
      options={view.providers.map(p => ({
        value: p.id,
        label: p.kind === 'cli' && !p.installed ? `${p.label} (${T.model.missing})` : p.label,
      }))}
      onSelect={(v: string) => press(() => chooseProvider($, v))}
    />,
  )
  const row = current(view)
  if (!row) rows.push(<Text color={RED}>{T.model.notChosen}</Text>)
  if (row) {
    rows.push(...modelRows(els, $, m, row))
    if (row.kind === 'api') rows.push(...apiRows(els, $, m, view, row))
    if (row.note) rows.push(say(els, row.note, { color: MUTED }))
  }
  if (m.error) rows.push(<Text color={RED}>{m.error}</Text>)
  const line = testLine(els, m)
  if (line) rows.push(line)
  rows.push(
    <Box flexDirection="row" gap={1}>
      {m2(els, 'model-test', '1', T.btn.test, 'primary', () => runTest($))}
      {close}
    </Box>,
  )
  return bubble(els, rows)
}
