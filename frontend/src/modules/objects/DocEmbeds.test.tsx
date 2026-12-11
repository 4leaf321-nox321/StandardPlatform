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
vi.mock('@/modules/metrics/api', () => ({ metricsApi }))
vi.mock('@/modules/objects/api', () => ({ viewApi }))
vi.mock('@/modules/ontology/api', () => ({ ontologyApi }))
vi.mock('@/modules/objects/HomeWidget', () => ({
  HomeWidget: ({ widget }: { widget: { view: { name: string }; type_label: string } }) => (
    <div>
      뷰 위젯 {widget.view.name} · {widget.type_label}
    </div>
  ),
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

const VIEW = {
  id: 'v1',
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
  })

  it('표시를 읽고 복사 표시와 왕복한다 — 다른 꼴은 줄이 아니다', () => {
    const marker = embedMarker('analysis', '대책 [효과]', 'claims rate', 'a1')
    expect(marker).toBe('![대책  효과](analysis:claims%20rate/a1)')
    const src = /\((.*)\)$/.exec(marker)![1]
    expect(embedSource(src)).toEqual({ kind: 'analysis', owner: 'claims rate', id: 'a1' })
    expect(embedSource('view:claim/v1')).toEqual({ kind: 'view', owner: 'claim', id: 'v1' })
    expect(embedSource('view:claim')).toBeNull()
    expect(embedSource('view:claim/v1/x')).toBeNull()
    expect(embedSource('metric:claims')).toBeNull()
  })

  it('뷰 줄은 그 뷰를 홈 위젯 모양으로 지금 그리고, 지난 판이면 지금 값이라고 밝힌다', async () => {
    viewApi.list.mockResolvedValue([VIEW])
    ontologyApi.types.mockResolvedValue([{ slug: 'claim', label: '클레임', icon: 'file' }])
    show('주간 현황\n\n![이번 주 미결](view:claim/v1)\n', true)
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
    show('앞 문단\n\n![남의 뷰](view:claim/v9)\n\n뒤 문단\n\n![](view:claim/v8)')
    expect(await screen.findByText(/뷰 「남의 뷰」 를 읽을 수 없습니다/)).toBeInTheDocument()
    expect(screen.getByText('뒤 문단')).toBeInTheDocument()
    // 캡션이 없으면 이름에 맞는 조사로.
    expect(screen.getByText(/^뷰를 읽을 수 없습니다/)).toBeInTheDocument()
  })

  it('분석 줄은 저장한 인자로 지금 세고 「분석 열기」 를 단다', async () => {
    metricsApi.savedAnalysis.mockResolvedValue({
      id: 'a1',
      name: '대책 효과',
      recipe: 'control',
      recipe_label: '관리도',
      params: { window: '6' },
      link: '/metrics/claims?tab=analysis&recipe=control&window=6',
      problem: null,
    })
    show('![](analysis:claims/a1)')
    expect(await screen.findByText('분석 control {"window":"6"}')).toBeInTheDocument()
    expect(metricsApi.savedAnalysis).toHaveBeenCalledWith('claims', 'a1')
    expect(screen.getByText('대책 효과')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '분석 열기' })).toHaveAttribute(
      'href',
      '/metrics/claims?tab=analysis&recipe=control&window=6',
    )
    expect(screen.queryByText(/지난 판을 보는 중/)).toBeNull()
  })

  it('정의가 바뀌어 인자가 안 맞으면 세지 않고 까닭을, 못 읽으면 서버의 말을 적는다', async () => {
    metricsApi.savedAnalysis.mockImplementation((_slug: string, id: string) =>
      id === 'a1'
        ? Promise.resolve({
            id: 'a1',
            name: '옛 분석',
            recipe: 'control',
            recipe_label: '관리도',
            params: {},
            link: '/metrics/claims',
            problem: '기준 「공장」 이 없습니다',
          })
        : Promise.reject(new Error('저장한 분석을 찾을 수 없습니다')),
    )
    show('![](analysis:claims/a1)\n\n![내 분석](analysis:claims/a2)')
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
