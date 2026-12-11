/**
 * 저장한 분석(ADR 0118) — **지금 결과의 화면 주소에서 인자를 읽어 저장하고, 저장한 것은 그
 * 주소로 다시 열며, 지표 정의가 바뀌어 안 맞으면 그 까닭을 숨기지 않는다.**
 */

import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { Metric, SavedAnalysis } from '@/modules/metrics/api'

const metricsApi = vi.hoisted(() => ({
  savedAnalyses: vi.fn(),
  saveAnalysis: vi.fn(),
  removeSavedAnalysis: vi.fn(),
}))
vi.mock('@/modules/metrics/api', () => ({ metricsApi }))
vi.mock('@/shared/auth/AuthContext', () => ({
  useAuth: () => ({ user: { is_system_admin: false, memberships: [] } }),
}))

import { analysisOf, SavedAnalyses } from '@/modules/metrics/analysis/SavedAnalyses'

const METRIC = { slug: 'cases', label: '인입' } as unknown as Metric

function saved(extra: Partial<SavedAnalysis> = {}): SavedAnalysis {
  return {
    id: 's1',
    metric: 'cases',
    name: 'A60 대책 효과',
    description: '대책 회의에서 매달',
    recipe: 'cutin',
    recipe_label: '전후 비교',
    params: { at: '2026-03-01' },
    owner_label: '품질 김',
    mine: false,
    workspace_slug: 'qa',
    workspace_label: '품질팀',
    can_edit: false,
    link: '/metrics/cases?tab=analysis&recipe=cutin&at=2026-03-01',
    link_missing: [],
    problem: null,
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-01T00:00:00Z',
    ...extra,
  }
}

function mount(link: string | null) {
  render(
    <MemoryRouter>
      <SavedAnalyses metric={METRIC} current={{ recipe: 'cutin', label: '전후 비교', link }} />
    </MemoryRouter>,
  )
}

describe('저장한 분석', () => {
  beforeEach(() => {
    metricsApi.savedAnalyses.mockReset()
    metricsApi.saveAnalysis.mockReset()
    metricsApi.removeSavedAnalysis.mockReset()
  })

  it('화면 주소에서 분석과 인자를 읽는다 — 분석 탭의 주소만', () => {
    expect(
      analysisOf('/metrics/cases?tab=analysis&recipe=changes&by=symptom&d.base_model='),
    ).toEqual({ recipe: 'changes', params: { by: 'symptom', 'd.base_model': '' } })
    expect(analysisOf('/metrics/cases?tab=series&split=symptom')).toBeNull()
    expect(analysisOf(null)).toBeNull()
  })

  it('저장한 것을 그 주소로 열고, 안 맞으면 그 까닭을 보인다', async () => {
    metricsApi.savedAnalyses.mockResolvedValue([
      saved(),
      saved({
        id: 's2',
        name: '내 관리도',
        mine: true,
        can_edit: true,
        workspace_slug: null,
        workspace_label: null,
        description: '',
        problem: '이 지표에 없는 기준입니다: base_model',
      }),
    ])
    mount(null)
    const link = await screen.findByRole('link', { name: 'A60 대책 효과' })
    expect(link.getAttribute('href')).toBe('/metrics/cases?tab=analysis&recipe=cutin&at=2026-03-01')
    expect(screen.getByText(/전후 비교 · 품질팀 함께 · 품질 김/)).toBeInTheDocument()
    expect(screen.getByText(/없는 기준입니다: base_model/)).toBeInTheDocument()
    // 남의 부서 것은 지울 수 없고, 내 것은 지운다.
    expect(screen.queryByRole('button', { name: '「A60 대책 효과」 삭제' })).toBeNull()
    expect(screen.getByRole('button', { name: '「내 관리도」 삭제' })).toBeInTheDocument()
    // 결과가 아직 없으면 저장할 인자도 없다.
    expect(screen.getByRole('button', { name: '분석 저장' })).toBeDisabled()
  })

  it('지금 결과의 인자를 이름 붙여 저장하고 목록을 다시 받는다', async () => {
    metricsApi.savedAnalyses.mockResolvedValueOnce([]).mockResolvedValueOnce([saved()])
    metricsApi.saveAnalysis.mockResolvedValue(saved())
    mount('/metrics/cases?tab=analysis&recipe=cutin&at=2026-03-01&d.base_model=A60')
    const user = userEvent.setup()

    await user.click(await screen.findByRole('button', { name: '분석 저장' }))
    const name = screen.getByLabelText('이름')
    expect(name).toHaveValue('인입 · 전후 비교')
    await user.clear(name)
    await user.type(name, 'A60 대책 효과')
    await user.type(screen.getByLabelText('설명'), '대책 회의에서 매달')
    // 부서 관리자가 아니면 내 것으로만.
    expect(screen.getByText(/내 것으로 저장됩니다/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '저장' }))

    expect(metricsApi.saveAnalysis).toHaveBeenCalledWith('cases', {
      name: 'A60 대책 효과',
      description: '대책 회의에서 매달',
      recipe: 'cutin',
      params: { at: '2026-03-01', 'd.base_model': 'A60' },
      workspace_slug: null,
    })
    await waitFor(() => expect(screen.getByRole('link', { name: 'A60 대책 효과' })).toBeVisible())
  })
})
