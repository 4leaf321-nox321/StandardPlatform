/**
 * 품질 화면이 지키는 것 — **종류마다 묶고, 잘린 목록은 잘렸다고 말하고, 줄은 그 객체로 간다.**
 */

import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'

const qualityApi = vi.hoisted(() => ({ report: vi.fn() }))
// 시스템 관리자로 연다 — 그 사람에게만 뜨던 「AI 활용 현황」 이 여기서 빠졌는지도 본다(ADR 0125).
vi.mock('@/shared/auth/AuthContext', () => ({
  useOptionalAuth: () => ({ user: { is_system_admin: true, memberships: [] } }),
}))
const aliasReviewApi = vi.hoisted(() => ({ pending: vi.fn(), review: vi.fn() }))
// 채울 곳 · 별칭 후보는 따로 시험한다(`FillPriorities.test` · `AliasCandidatesDialog.test`).
const fillApi = vi.hoisted(() => ({
  report: vi.fn().mockResolvedValue({ priorities: [], types: [], notes: [] }),
}))
const aliasCandidateApi = vi.hoisted(() => ({
  list: vi.fn().mockResolvedValue({ items: [], total: 0, limit: 5, offset: 0 }),
  attach: vi.fn(),
  decide: vi.fn(),
}))
vi.mock('@/modules/objects/api', () => ({
  qualityApi,
  aliasReviewApi,
  fillApi,
  aliasCandidateApi,
}))
// 데이터 규칙 구역은 따로 시험한다(`modules/rules/rules.test`) — 규칙이 없고 만들 수도 없는 사람.
vi.mock('@/modules/rules/api', () => ({
  ruleApi: { list: vi.fn().mockResolvedValue({ rules: [], can_create: false }) },
  runText: () => '',
}))
// 상태 흐름 구역은 따로 시험한다(`modules/flows/flows.test`) — 흐름이 없는 설치.
vi.mock('@/modules/flows/api', async (original) => ({
  ...(await original<typeof import('@/modules/flows/api')>()),
  flowApi: { quality: vi.fn().mockResolvedValue([]) },
}))

describe('데이터 품질', () => {
  it('걸린 것이 없으면 이유를 말한다', async () => {
    qualityApi.report.mockResolvedValue({ findings: [], sample_limit: 50 })
    const { default: QualityPage } = await import('@/modules/objects/QualityPage')
    render(
      <MemoryRouter>
        <QualityPage />
      </MemoryRouter>,
    )
    await waitFor(() => expect(screen.getByText('해당 항목이 없습니다')).toBeInTheDocument())
    // 손볼 것이 없는 표라 서버 › AI 활용으로 옮겼다 — 시스템 관리자에게도 여기서는 안 뜬다.
    expect(screen.queryByText('AI 활용 현황')).toBeNull()
  })

  it('종류·타입으로 묶고, 상한을 넘으면 잘렸다고 적고, 줄은 객체로 간다', async () => {
    qualityApi.report.mockResolvedValue({
      sample_limit: 50,
      findings: [
        {
          kind: 'broken_ref',
          kind_label: '지워진 것을 가리키는 칸',
          type_slug: 'part',
          type_label: '부품',
          count: 60,
          hits: [{ id: 'bolt', label: '볼트', key: 'P-1', detail: '공급사 → ACME (지워짐)' }],
        },
        {
          kind: 'duplicate',
          kind_label: '이름이 같은 객체',
          type_slug: 'vendor',
          type_label: '공급사',
          count: 2,
          hits: [
            { id: 'a', label: 'ACME', key: null, detail: '같은 이름 2개' },
            { id: 'b', label: 'acme', key: null, detail: '같은 이름 2개' },
          ],
        },
      ],
    })
    const { default: QualityPage } = await import('@/modules/objects/QualityPage')
    render(
      <MemoryRouter initialEntries={['/quality#duplicate']}>
        <QualityPage />
      </MemoryRouter>,
    )
    await waitFor(() => expect(screen.getByText('지워진 것을 가리키는 칸')).toBeInTheDocument())
    expect(screen.getByText(/60개 · 아래는 1개까지/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /볼트/ })).toHaveAttribute('href', '/o/part/bolt')
    expect(screen.getByText('이름이 같은 객체')).toBeInTheDocument()
    expect(screen.getAllByText('같은 이름 2개')).toHaveLength(2)
  })

  it('검수 대기 별칭은 창에서 한 번에 확인한다', async () => {
    qualityApi.report.mockResolvedValue({
      sample_limit: 50,
      findings: [
        {
          kind: 'alias_pending',
          kind_label: '사람이 아직 안 본 별칭',
          type_slug: 'mode',
          type_label: '고장 모드',
          count: 2,
          hits: [{ id: 'f1', label: '박리', key: 'F-1', detail: '별칭 「박리현상」' }],
        },
      ],
    })
    aliasReviewApi.pending.mockResolvedValue({
      total: 2,
      items: [
        {
          id: 'a1',
          object_id: 'f1',
          object_label: '박리',
          object_key: 'F-1',
          value: '박리현상',
          kind: 'alias',
          source: '고장모드 리스트 v3',
          note: '',
          created_at: '2026-09-29T00:00:00Z',
        },
        {
          id: 'a2',
          object_id: 'f1',
          object_label: '박리',
          object_key: 'F-1',
          value: '코팅 벗김',
          kind: 'alias',
          source: '',
          note: '',
          created_at: '2026-09-29T00:00:00Z',
        },
      ],
    })
    aliasReviewApi.review.mockResolvedValue({ done: 2, refused: [] })
    const { default: QualityPage } = await import('@/modules/objects/QualityPage')
    render(
      <MemoryRouter>
        <QualityPage />
      </MemoryRouter>,
    )
    await waitFor(() => expect(screen.getByText('사람이 아직 안 본 별칭')).toBeInTheDocument())
    await userEvent.click(screen.getByRole('button', { name: '검수' }))
    await waitFor(() => expect(screen.getByText('박리현상')).toBeInTheDocument())
    expect(screen.getByText('고장모드 리스트 v3')).toBeInTheDocument()

    // **한 번에 고른다** — 한 줄씩 누르게 하면 끝까지 보는 사람이 없다.
    await userEvent.click(screen.getByRole('checkbox', { name: '전부 고르기' }))
    await userEvent.click(screen.getByRole('button', { name: /고른 것 확인/ }))
    await waitFor(() =>
      expect(aliasReviewApi.review).toHaveBeenCalledWith('mode', ['a1', 'a2'], 'approve'),
    )
    expect(screen.getByText(/확인 2건/)).toBeInTheDocument()
  })
  it('못 찾은 이름이 있으면 별칭 후보로 표시하고, 못 보는 사람에게는 자리를 안 띄운다', async () => {
    qualityApi.report.mockResolvedValue({ findings: [], sample_limit: 50 })
    aliasCandidateApi.list.mockResolvedValueOnce({
      total: 3,
      limit: 5,
      offset: 0,
      items: [
        {
          id: 'c1',
          text: '앤시스',
          scope: 'vendor',
          scope_label: '공급사',
          scope_kind: 'type',
          hits: 5,
          people: 3,
          vias: ['resolve'],
          source_rows: 0,
          origins: [],
          status: 'pending',
          suggestions: [],
          suggest_note: '',
        },
      ],
    })
    const { default: QualityPage } = await import('@/modules/objects/QualityPage')
    const { unmount } = render(
      <MemoryRouter>
        <QualityPage />
      </MemoryRouter>,
    )
    await waitFor(() => expect(screen.getByText('앤시스')).toBeInTheDocument())
    expect(screen.getByText('공급사 · 5번 · 3명')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '검토' })).toBeInTheDocument()
    unmount()

    const { ApiError } = await import('@/shared/api/client')
    aliasCandidateApi.list.mockRejectedValueOnce(
      new ApiError(403, { error: { code: 'APP-OBJECTS-0111', message: '부서 관리자 이상' } }),
    )
    render(
      <MemoryRouter>
        <QualityPage />
      </MemoryRouter>,
    )
    await waitFor(() => expect(screen.getByText('해당 항목이 없습니다')).toBeInTheDocument())
    expect(screen.queryByText(/부서 관리자 이상/)).not.toBeInTheDocument()
  })
})