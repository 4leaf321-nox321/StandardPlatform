/**
 * 부서 홈의 저장한 분석(ADR 0119) — **그 인자로 지금 세어 보이고, 관리자는 자리를 옮기거나
 * 내린다.**
 */

import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { HomeAnalysis, HomeWidget } from '@/modules/objects/api'

const metricsApi = vi.hoisted(() => ({
  get: vi.fn(),
  pinSavedAnalysis: vi.fn(),
  unpinSavedAnalysis: vi.fn(),
}))
vi.mock('@/modules/metrics/api', () => ({ metricsApi }))
vi.mock('@/modules/metrics/analysis/RecipeView', () => ({
  RecipeView: (props: {
    recipe: string
    metric: { slug: string }
    read: unknown
    initial: unknown
  }) => (
    <pre data-testid="probe">
      {JSON.stringify({
        recipe: props.recipe,
        metric: props.metric.slug,
        read: props.read,
        initial: props.initial,
      })}
    </pre>
  ),
}))

import { SavedAnalysisHomeWidget } from '@/modules/metrics/SavedAnalysisHomeWidget'

const ANALYSIS: HomeAnalysis = {
  id: 's1',
  metric_slug: 'cases',
  metric_label: '월 인입률',
  name: '팀 관리도',
  description: '대책 회의에서 매달',
  recipe: 'control',
  recipe_label: '관리도',
  params: { window: '6', 'd.base_model': 'A60' },
  link: '/metrics/cases?tab=analysis&recipe=control&window=6',
  home_order: 0,
}

function widget(): HomeWidget & { analysis: HomeAnalysis } {
  return {
    kind: 'analysis',
    analysis: ANALYSIS,
    type_label: '클레임',
    icon: 'chart',
    workspace_slug: 'qa',
    workspace_name: '품질팀',
  }
}

describe('홈의 저장한 분석', () => {
  beforeEach(() => {
    for (const one of Object.values(metricsApi)) one.mockReset()
    metricsApi.get.mockResolvedValue({ slug: 'cases' })
  })

  it('그 인자로 지금 센 보기를 그리고 분석 탭으로 잇는다', async () => {
    render(
      <MemoryRouter>
        <SavedAnalysisHomeWidget widget={widget()} />
      </MemoryRouter>,
    )
    expect(screen.getByRole('link', { name: '팀 관리도' })).toHaveAttribute('href', ANALYSIS.link)
    expect(screen.getByText(/관리도 · 지금 값 — 대책 회의에서 매달/)).toBeInTheDocument()
    const probe = await screen.findByTestId('probe')
    expect(JSON.parse(probe.textContent ?? '{}')).toEqual({
      recipe: 'control',
      metric: 'cases',
      read: { filters: { base_model: 'A60' } },
      initial: { window: '6' },
    })
    // 관리자가 아니면 메뉴가 없다.
    expect(screen.queryByRole('button', { name: '위젯 메뉴' })).toBeNull()
  })

  it('관리자는 앞으로 옮기고 홈에서 내린다', async () => {
    const changed = vi.fn()
    metricsApi.pinSavedAnalysis.mockResolvedValue({})
    metricsApi.unpinSavedAnalysis.mockResolvedValue(undefined)
    render(
      <MemoryRouter>
        <SavedAnalysisHomeWidget
          widget={widget()}
          canEdit
          index={1}
          total={2}
          onChanged={changed}
        />
      </MemoryRouter>,
    )
    await userEvent.click(screen.getByRole('button', { name: '위젯 메뉴' }))
    expect(screen.queryByRole('menuitem', { name: /뒤로/ })).toBeNull()
    await userEvent.click(await screen.findByRole('menuitem', { name: /앞으로/ }))
    expect(metricsApi.pinSavedAnalysis).toHaveBeenCalledWith('cases', 's1', 0)
    await vi.waitFor(() => expect(changed).toHaveBeenCalledTimes(1))
    await userEvent.click(screen.getByRole('button', { name: '위젯 메뉴' }))
    await userEvent.click(await screen.findByRole('menuitem', { name: /홈 게시 해제/ }))
    expect(metricsApi.unpinSavedAnalysis).toHaveBeenCalledWith('cases', 's1')
  })
})
