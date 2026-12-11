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
  keepResult: vi.fn(),
  keptResults: vi.fn(),
  keptResult: vi.fn(),
  pinSavedAnalysis: vi.fn(),
  unpinSavedAnalysis: vi.fn(),
  createAlert: vi.fn(),
}))
vi.mock('@/modules/metrics/api', () => ({ metricsApi }))
vi.mock('@/shared/auth/AuthContext', () => ({
  useAuth: () => ({ user: { is_system_admin: false, memberships: [] } }),
}))

import { analysisOf, SavedAnalyses, savedBadges } from '@/modules/metrics/analysis/SavedAnalyses'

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
    for (const one of Object.values(metricsApi)) one.mockReset()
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
    // 결과가 아직 없으면 저장할 인자도 없다.
    expect(screen.getByRole('button', { name: '분석 저장' })).toBeDisabled()
    // 남의 부서 것은 지울 수 없고, 내 것은 지운다.
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '「A60 대책 효과」 메뉴' }))
    expect(await screen.findByRole('menuitem', { name: '결과 남기기' })).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: '삭제' })).toBeNull()
    await user.keyboard('{Escape}')
    await user.click(screen.getByRole('button', { name: '「내 관리도」 메뉴' }))
    expect(await screen.findByRole('menuitem', { name: '삭제' })).toBeInTheDocument()
    // 안 맞는 분석은 셀 수 없으니 남기지도 못한다.
    expect(screen.getByRole('menuitem', { name: '결과 남기기' })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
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

  it('결과를 남기고, 남긴 수 · 홈 · 내 경보를 줄에 적는다', async () => {
    const row = saved({ recipe: 'control', recipe_label: '관리도', params: { window: '6' } })
    metricsApi.savedAnalyses
      .mockResolvedValueOnce([row])
      .mockResolvedValueOnce([{ ...row, kept: 1 }])
    metricsApi.keepResult.mockResolvedValue({})
    mount(null)
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: '「A60 대책 효과」 메뉴' }))
    // 남긴 것이 없으면 볼 것도 없다. 관리도면 경보를 건다 · 관리자가 아니면 홈에 못 올린다.
    expect(await screen.findByRole('menuitem', { name: '남긴 결과 보기' })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
    expect(screen.getByRole('menuitem', { name: '경보 저장' })).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: /홈 게시/ })).toBeNull()
    await user.click(screen.getByRole('menuitem', { name: '결과 남기기' }))
    await user.type(await screen.findByLabelText('메모'), '11월 대책 회의')
    await user.click(screen.getByRole('button', { name: '남기기' }))
    expect(metricsApi.keepResult).toHaveBeenCalledWith('cases', 's1', '11월 대책 회의')
    expect(await screen.findByText('남긴 결과 1')).toBeInTheDocument()

    expect(savedBadges({ ...row, on_home: true, kept: 2, alerts: 1 })).toEqual([
      '홈 게시',
      '남긴 결과 2',
      '내 경보 1',
    ])
    expect(savedBadges(row)).toEqual([])
  })

  it('부서 관리자는 함께 쓰는 분석을 그 부서 홈에 올린다', async () => {
    const row = saved({ can_pin: true })
    metricsApi.savedAnalyses
      .mockResolvedValueOnce([row])
      .mockResolvedValueOnce([{ ...row, on_home: true }])
    metricsApi.pinSavedAnalysis.mockResolvedValue({ ...row, on_home: true })
    mount(null)
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: '「A60 대책 효과」 메뉴' }))
    await user.click(await screen.findByRole('menuitem', { name: '품질팀 홈 게시' }))
    expect(metricsApi.pinSavedAnalysis).toHaveBeenCalledWith('cases', 's1')
    expect(await screen.findByText('홈 게시')).toBeInTheDocument()
  })
})
