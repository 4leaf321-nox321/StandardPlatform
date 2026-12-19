/**
 * 남긴 결과(ADR 0119) — **남긴 응답을 같은 보기로 그리고 서버에 다시 묻지 않으며, 지금 값이
 * 아니라고 밝히고, 못 여는 것은 수만 말한다.**
 */

import { useEffect, useState } from 'react'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { KeptResult, Metric, ReadOptions, SavedAnalysis } from '@/modules/metrics/api'
import { useAnalysisFetch } from '@/modules/metrics/analysis/common'

const metricsApi = vi.hoisted(() => ({
  keptResults: vi.fn(),
  keptResult: vi.fn(),
  removeKeptResult: vi.fn(),
  keepResult: vi.fn(),
  analysis: vi.fn(),
}))
vi.mock('@/modules/metrics/api', () => ({ metricsApi }))

/** 보기 대신 — 보기가 받는 길(`useAnalysisFetch`)로 무엇을 받았는지 적는다. */
function Probe(props: { recipe: string; read: ReadOptions; initial?: Record<string, string> }) {
  const analysis = useAnalysisFetch()
  const [got, setGot] = useState<unknown>(null)
  const key = JSON.stringify(props)
  useEffect(() => {
    void analysis('cases', props.recipe, {}, props.read).then(setGot)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [analysis, key])
  return <pre data-testid="probe">{JSON.stringify({ ...props, got })}</pre>
}
vi.mock('@/modules/metrics/analysis/RecipeView', () => ({ RecipeView: Probe }))

import { KeptResultsDialog, KeepResultDialog } from '@/modules/metrics/analysis/KeptResults'
import { savedRead } from '@/modules/metrics/analysis/common'

const METRIC = { slug: 'cases', label: '인입' } as unknown as Metric
const SAVED = { id: 's1', name: 'A60 대책 효과' } as unknown as SavedAnalysis

function kept(extra: Partial<KeptResult> = {}): KeptResult {
  return {
    id: 'k1',
    saved_id: 's1',
    note: '11월 대책 회의',
    recipe: 'cutin',
    recipe_label: '전후 비교',
    params: { at: '2026-03-01', 'd.base_model': 'A60' },
    created_by_label: '품질 김',
    mine: false,
    can_delete: false,
    created_at: '2026-11-20T01:00:00Z',
    result: null,
    ...extra,
  }
}

describe('남긴 결과', () => {
  beforeEach(() => {
    for (const one of Object.values(metricsApi)) one.mockReset()
  })

  it('저장한 인자를 보기의 읽기와 처음 인자로 나눈다', () => {
    expect(savedRead({ at: '2026-03-01', 'd.base_model': 'A60', 'd.region': '' })).toEqual({
      read: {
        filters: { base_model: 'A60', region: null },
        period_from: undefined,
        period_to: undefined,
      },
      initial: { at: '2026-03-01' },
    })
    expect(savedRead({ period_from: '2026-01-01' }).read.period_from).toBe('2026-01-01')
  })

  it('남긴 응답을 같은 보기로 그리고 서버에 다시 묻지 않는다', async () => {
    metricsApi.keptResults.mockResolvedValue({ items: [kept()], hidden: 2, limit: 100 })
    metricsApi.keptResult.mockResolvedValue(kept({ result: { effect: -0.32 } }))
    render(
      <MemoryRouter>
        <KeptResultsDialog metric={METRIC} saved={SAVED} onClose={() => {}} onChanged={() => {}} />
      </MemoryRouter>,
    )
    expect(await screen.findByText('11월 대책 회의')).toBeInTheDocument()
    expect(screen.getByText(/열 수 없는 결과가 2개/)).toBeInTheDocument()
    // 남의 것은 못 지운다.
    expect(screen.queryByRole('button', { name: /남긴 결과 삭제/ })).toBeNull()

    await userEvent.click(screen.getByRole('button', { name: '열기' }))
    expect(metricsApi.keptResult).toHaveBeenCalledWith('cases', 's1', 'k1')
    expect(await screen.findByText(/지금 값이 아닙니다/)).toBeInTheDocument()
    const probe = await screen.findByTestId('probe')
    await vi.waitFor(() => expect(probe.textContent).toContain('"got":{"effect":-0.32}'))
    expect(probe.textContent).toContain('"initial":{"at":"2026-03-01"}')
    expect(probe.textContent).toContain('"filters":{"base_model":"A60"}')
    expect(metricsApi.analysis).not.toHaveBeenCalled()
    // 인자 고르기는 꺼 둔다 — 바꿔도 같은 답이 선다.
    expect(screen.getByRole('group', { name: '남긴 결과' })).toBeDisabled()
  })

  it('열 수 없어도 내가 삭제할 수 있는 것은 본문 없이 따로 보이고 삭제한다', async () => {
    // 덜 제한된 사람이 남긴 것 · 새 규칙 전에 내가 남긴 것 — 열 수는 없지만 상한이 차면 비울
    // 길이 있어야 한다(열어야만 지울 수 있던 때는 「삭제한 뒤 남기세요」 라면서 길이 없었다).
    metricsApi.keptResults.mockResolvedValue({
      items: [],
      hidden: 3,
      hidden_deletable: [
        {
          id: 'k9',
          created_by_label: '품질 김',
          mine: true,
          note: '규칙 전',
          created_at: '2026-11-20T01:00:00Z',
        },
        {
          id: 'k8',
          created_by_label: '관리자',
          mine: false,
          note: '',
          created_at: '2026-11-19T01:00:00Z',
        },
      ],
      limit: 100,
    })
    metricsApi.removeKeptResult.mockResolvedValue(undefined)
    const changed = vi.fn()
    render(
      <MemoryRouter>
        <KeptResultsDialog metric={METRIC} saved={SAVED} onClose={() => {}} onChanged={changed} />
      </MemoryRouter>,
    )
    expect(await screen.findByText(/열 수 없는 결과가 3개/)).toBeInTheDocument()
    expect(screen.getByText(/2개는 열지 않고 삭제할 수 있습니다/)).toBeInTheDocument()
    const closed = screen.getByRole('list', { name: '열 수 없는 남긴 결과 목록' })
    expect(closed).toHaveTextContent('규칙 전')
    expect(closed).toHaveTextContent('(열 수 없는 결과)')
    expect(screen.queryByRole('button', { name: '열기' })).toBeNull()

    const remove = screen.getAllByRole('button', { name: /남긴 결과 삭제/ })
    expect(remove).toHaveLength(2)
    await userEvent.click(remove[1])
    await userEvent.click(await screen.findByRole('button', { name: '삭제' }))
    expect(metricsApi.removeKeptResult).toHaveBeenCalledWith('cases', 's1', 'k8')
    await vi.waitFor(() => expect(changed).toHaveBeenCalled())
  })

  it('남기기 — 메모와 함께 서버가 세고, 실패하면 그 까닭을 보인다', async () => {
    metricsApi.keepResult.mockRejectedValue(new Error('결과가 너무 커서 남기지 못합니다'))
    const kept = vi.fn()
    render(<KeepResultDialog metric={METRIC} saved={SAVED} onClose={() => {}} onKept={kept} />)
    await userEvent.type(screen.getByLabelText('메모'), ' 12월 회의 ')
    await userEvent.click(screen.getByRole('button', { name: '남기기' }))
    expect(metricsApi.keepResult).toHaveBeenCalledWith('cases', 's1', '12월 회의')
    expect(await screen.findByText(/너무 커서/)).toBeInTheDocument()
    expect(kept).not.toHaveBeenCalled()
  })
})
