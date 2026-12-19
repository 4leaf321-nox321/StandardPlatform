/**
 * 문서 속 뷰 · 저장한 분석(ADR 0119) — 본문의 `view:` · `analysis:` 줄을 열 때마다 보는 사람의
 * 범위로 지금 그린다. 지난 판에서도 지금 값이라고 밝히고, 못 읽으면 문서는 선 채 까닭을 적는다.
 */

import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const metricsApi = vi.hoisted(() => ({ savedAnalysis: vi.fn(), series: vi.fn() }))
const viewApi = vi.hoisted(() => ({ list: vi.fn() }))
const ontologyApi = vi.hoisted(() => ({ types: vi.fn() }))
/** 뷰 위젯이 그리다 멈춘 때를 흉내 낸다. */
const widget = vi.hoisted(() => ({ broken: false }))
vi.mock('@/modules/metrics/api', () => ({ metricsApi }))
vi.mock('@/modules/objects/api', () => ({ viewApi }))
vi.mock('@/modules/ontology/api', () => ({ ontologyApi }))
vi.mock('@/modules/objects/HomeWidget', () => ({
  HomeWidget: ({ widget: shown }: { widget: { view: { name: string }; type_label: string } }) => {
    if (widget.broken) throw new Error('위젯이 멈췄습니다')
    return (
      <div>
        뷰 위젯 {shown.view.name} · {shown.type_label}
      </div>
    )
  },
}))
vi.mock('@/modules/metrics/analysis/SavedAnalysisBody', () => ({
  default: ({ recipe, params }: { recipe: string; params: Record<string, string> }) => (
    <div>
      분석 {recipe} {JSON.stringify(params)}
    </div>
  ),
}))

import { embedMarker, embedSource } from '@/modules/objects/DocEmbeds'
import { MarkdownView } from '@/modules/objects/MarkdownView'

function show(body: string, past = false) {
  render(
    <MemoryRouter>
      <MarkdownView body={body} photos={[]} past={past} />
    </MemoryRouter>,
  )
}

/** 뷰 · 저장한 분석의 id 는 UUID 다 — 본문의 줄도 그 꼴만 부른다. */
const V1 = '6f1f0c2a-6b1e-4d8e-9a51-0c4f2b7d9e01'
const V8 = '6f1f0c2a-6b1e-4d8e-9a51-0c4f2b7d9e08'
const V9 = '6f1f0c2a-6b1e-4d8e-9a51-0c4f2b7d9e09'
const A1 = '1d2c3b4a-5e6f-4a7b-8c9d-0e1f2a3b4c01'
const A2 = '1d2c3b4a-5e6f-4a7b-8c9d-0e1f2a3b4c02'

const VIEW = {
  id: V1,
  type_slug: 'claim',
  name: '미결 클레임',
  query: { q: '', conditions: [], status: null },
  workspace_slug: 'quality',
}

describe('문서 속 뷰 · 저장한 분석', () => {
  beforeEach(() => {
    metricsApi.savedAnalysis.mockReset()
    viewApi.list.mockReset()
    ontologyApi.types.mockReset()
    widget.broken = false
  })

  it('표시를 읽고 복사 표시와 왕복한다 — 다른 갈래는 줄이 아니다', () => {
    const marker = embedMarker('analysis', '대책 [효과]', 'claims_rate', A1)
    expect(marker).toBe(`![대책  효과](analysis:claims_rate/${A1})`)
    const src = /\((.*)\)$/.exec(marker)![1]
    expect(embedSource(src)).toEqual({ kind: 'analysis', owner: 'claims_rate', id: A1 })
    expect(embedSource(`view:claim/${V1}`)).toEqual({ kind: 'view', owner: 'claim', id: V1 })
    // 서버의 id 는 소문자다 — 대문자로 적은 줄도 같은 뷰를 찾는다.
    expect(embedSource(`view:claim/${V1.toUpperCase()}`)).toEqual({
      kind: 'view',
      owner: 'claim',
      id: V1,
    })
    // 꼴이 틀린 줄도 줄이다 — 그림이 「읽을 수 없습니다」 로 선다(owner · id 는 빈 글자).
    expect(embedSource('view:claim')).toEqual({ kind: 'view', owner: '', id: '' })
    expect(embedSource(`view:claim/${V1}/x`)).toEqual({ kind: 'view', owner: '', id: '' })
    expect(embedSource('metric:claims')).toBeNull()
    expect(embedSource('photo:claims')).toBeNull()
  })

  it('뷰 줄은 그 뷰를 홈 위젯 모양으로 지금 그리고, 지난 판이면 지금 값이라고 밝힌다', async () => {
    viewApi.list.mockResolvedValue([VIEW])
    ontologyApi.types.mockResolvedValue([{ slug: 'claim', label: '클레임', icon: 'file' }])
    show(`주간 현황\n\n![이번 주 미결](view:claim/${V1})\n`, true)
    expect(await screen.findByText('뷰 위젯 이번 주 미결 · 클레임')).toBeInTheDocument()
    expect(viewApi.list).toHaveBeenCalledWith('claim')
    expect(screen.getByText('보는 사람의 부서 범위로 센 지금 값')).toBeInTheDocument()
    expect(screen.getByText(/지난 판을 보는 중이지만 이 뷰는 지금 값입니다/)).toBeInTheDocument()
    // 그림이 블록이라 문단(<p>) 안에 두지 않는다.
    expect(screen.getByTestId('view-figure').closest('p')).toBeNull()
  })

  it('못 보는 뷰는 캡션과 까닭을 적고 문서는 선다', async () => {
    viewApi.list.mockResolvedValue([])
    ontologyApi.types.mockResolvedValue([])
    show(`앞 문단\n\n![남의 뷰](view:claim/${V9})\n\n뒤 문단\n\n![](view:claim/${V8})`)
    expect(await screen.findByText(/뷰 「남의 뷰」 를 읽을 수 없습니다/)).toBeInTheDocument()
    expect(screen.getByText('뒤 문단')).toBeInTheDocument()
    // 캡션이 없으면 이름에 맞는 조사로.
    expect(screen.getByText(/^뷰를 읽을 수 없습니다/)).toBeInTheDocument()
  })

  it('분석 줄은 저장한 인자로 지금 세고 「분석 열기」 를 단다', async () => {
    metricsApi.savedAnalysis.mockResolvedValue({
      id: A1,
      name: '대책 효과',
      recipe: 'control',
      recipe_label: '관리도',
      params: { window: '6' },
      link: '/metrics/claims?tab=analysis&recipe=control&window=6',
      problem: null,
    })
    show(`![](analysis:claims/${A1})`)
    expect(await screen.findByText('분석 control {"window":"6"}')).toBeInTheDocument()
    expect(metricsApi.savedAnalysis).toHaveBeenCalledWith('claims', A1)
    expect(screen.getByText('대책 효과')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '분석 열기' })).toHaveAttribute(
      'href',
      '/metrics/claims?tab=analysis&recipe=control&window=6',
    )
    expect(screen.queryByText(/지난 판을 보는 중/)).toBeNull()
  })

  it('정의가 바뀌어 인자가 안 맞으면 세지 않고 까닭을, 못 읽으면 서버의 말을 적는다', async () => {
    metricsApi.savedAnalysis.mockImplementation((_slug: string, id: string) =>
      id === A1
        ? Promise.resolve({
            id: A1,
            name: '옛 분석',
            recipe: 'control',
            recipe_label: '관리도',
            params: {},
            link: '/metrics/claims',
            problem: '기준 「공장」 이 없습니다',
          })
        : Promise.reject(new Error('저장한 분석을 찾을 수 없습니다')),
    )
    show(`![](analysis:claims/${A1})\n\n![내 분석](analysis:claims/${A2})`)
    expect(
      await screen.findByText(/지금 지표 정의로는 이 분석을 그대로 셀 수 없습니다/),
    ).toBeInTheDocument()
    expect(screen.queryByText(/^분석 control/)).toBeNull()
    expect(
      await screen.findByText(
        '저장한 분석 「내 분석」 를 읽을 수 없습니다 — 저장한 분석을 찾을 수 없습니다',
      ),
    ).toBeInTheDocument()
  })
})

describe('문서 속 뷰 · 저장한 분석 — 본문의 줄 하나가 화면을 넘어뜨리지 않는다(2026-12-19 점검 C5)', () => {
  beforeEach(() => {
    metricsApi.savedAnalysis.mockReset()
    viewApi.list.mockReset()
    ontologyApi.types.mockReset()
    widget.broken = false
  })

  it('slug 가 서버의 꼴이 아니거나 id 가 UUID 가 아닌 줄은 부르지 않고 「읽을 수 없습니다」 를 적는다', async () => {
    // 전에는 `%2F` · `%3F` 를 푼 slug 를 경로에 그대로 붙여 `/api/objects/../graph/overview?/views`,
    // 곧 지식 그래프 개요(무거운 셈)를 보는 사람마다 불렀고, 그 답에서 `find` 가 멈춰 화면이 넘어졌다.
    viewApi.list.mockResolvedValue({ nodes: [], edges: [] })
    ontologyApi.types.mockResolvedValue([])
    metricsApi.savedAnalysis.mockResolvedValue({ status: 'ok' })
    show(
      '앞 문단\n\n![개요](view:..%2Fgraph%2Foverview%3F/x)\n\n' +
        `![](analysis:claims/..%2F..%2Fhealth)\n\n![](view:claim)\n\n![](analysis:Claims/${A1})\n\n뒤 문단`,
    )
    expect(
      await screen.findByText(
        '뷰 「개요」 를 읽을 수 없습니다 — 표시는 view:<타입 slug>/<뷰 id> 형식이어야 합니다.',
      ),
    ).toBeInTheDocument()
    expect(
      screen.getAllByText(
        '저장한 분석을 읽을 수 없습니다 — 표시는 analysis:<지표 slug>/<저장한 분석 id> 형식이어야 합니다.',
      ),
    ).toHaveLength(2)
    expect(screen.getByText(/^뷰를 읽을 수 없습니다 — 표시는/)).toBeInTheDocument()
    expect(screen.getByText('앞 문단')).toBeInTheDocument()
    expect(screen.getByText('뒤 문단')).toBeInTheDocument()
    expect(viewApi.list).not.toHaveBeenCalled()
    expect(metricsApi.savedAnalysis).not.toHaveBeenCalled()
    // 읽지 않은 줄에 「지금 값」 이라고 적지 않는다.
    expect(screen.queryByText('보는 사람의 부서 범위로 센 지금 값')).toBeNull()
  })

  it('뷰 목록 · 저장한 분석이 아닌 답은 그리지 않고 까닭을 적는다', async () => {
    viewApi.list.mockResolvedValue({ status: 'ok', version: 'v0.4.124' })
    ontologyApi.types.mockResolvedValue([])
    metricsApi.savedAnalysis.mockResolvedValue({ status: 'ok', version: 'v0.4.124' })
    show(`![이번 주 미결](view:claim/${V1})\n\n![대책](analysis:claims/${A1})\n\n뒤 문단`)
    expect(
      await screen.findByText(
        '뷰 「이번 주 미결」 를 읽을 수 없습니다 — 뷰 목록이 아닌 답을 받았습니다.',
      ),
    ).toBeInTheDocument()
    expect(
      await screen.findByText(
        '저장한 분석 「대책」 를 읽을 수 없습니다 — 저장한 분석이 아닌 답을 받았습니다.',
      ),
    ).toBeInTheDocument()
    expect(screen.getByText('뒤 문단')).toBeInTheDocument()
  })

  it('그리다 멈춘 줄은 그 자리만 까닭을 적고 문서는 선다', async () => {
    widget.broken = true
    const quiet = vi.spyOn(console, 'error').mockImplementation(() => {})
    viewApi.list.mockResolvedValue([VIEW])
    ontologyApi.types.mockResolvedValue([{ slug: 'claim', label: '클레임', icon: 'file' }])
    show(`# 주간 현황\n\n![이번 주 미결](view:claim/${V1})\n\n뒤 문단`)
    expect(
      await screen.findByText('뷰 「이번 주 미결」 를 표시하지 못했습니다 — 위젯이 멈췄습니다'),
    ).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: '주간 현황' })).toBeInTheDocument()
    expect(screen.getByText('뒤 문단')).toBeInTheDocument()
    // 그 줄 자리는 까닭 하나로 바뀐다 — 그리지 못한 것에 「지금 값」 을 달지 않는다.
    expect(screen.queryByText('보는 사람의 부서 범위로 센 지금 값')).toBeNull()
    quiet.mockRestore()
  })
})
