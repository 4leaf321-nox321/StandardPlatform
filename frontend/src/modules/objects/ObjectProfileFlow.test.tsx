/**
 * 객체 상세의 수정과 상태 흐름(ADR 0121).
 *
 * - 흐름이 있는 칸 아래에 「지금 값에서 갈 수 있는 값」 을 한 줄로 보인다(선택지는 숨기지 않는다).
 * - 막기에 걸린 저장(FLOWS-0001)은 입력을 그대로 두고 까닭을 보인다. 관리자면 사유를 적어야
 *   「사유와 함께 저장」 할 수 있고, 저장하면 그 사유가 함께 간다.
 * - 저장된 흐름 밖 변경은 상단의 띠로 알린다.
 */

import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/shared/api/client'

const objectApi = vi.hoisted(() => ({
  profile: vi.fn(),
  update: vi.fn(),
  setWatch: vi.fn(),
  // 이력은 쪽으로 온다(`HistoryPage`) — 빈 이력의 첫 쪽.
  history: vi.fn().mockResolvedValue({
    items: [],
    total: 0,
    counts: { object: 0, relation: 0 },
    limit: 50,
    next_before: null,
  }),
  rollup: vi.fn().mockResolvedValue([]),
  years: vi.fn().mockResolvedValue([]),
  relationProposals: vi.fn().mockResolvedValue([]),
}))
const ontologyApi = vi.hoisted(() => ({ schema: vi.fn() }))
vi.mock('@/modules/objects/api', () => ({ objectApi }))
vi.mock('@/modules/ontology/api', () => ({ ontologyApi }))
vi.mock('@/modules/rules/api', () => ({
  ruleApi: { ofObject: vi.fn().mockResolvedValue([]) },
}))
vi.mock('@/modules/flows/api', async (original) => ({
  ...(await original<typeof import('@/modules/flows/api')>()),
  flowApi: { ofObject: vi.fn().mockResolvedValue([]) },
}))
vi.mock('@/modules/actions/api', async (original) => ({
  ...(await original<typeof import('@/modules/actions/api')>()),
  actionApi: {
    ofObject: vi.fn().mockResolvedValue([]),
    objectRuns: vi.fn().mockResolvedValue([]),
  },
}))
// 이 객체를 언급한 문서는 따로 시험한다(`modules/mentions/mentions.test`).
vi.mock('@/modules/mentions/api', async (original) => ({
  ...(await original<typeof import('@/modules/mentions/api')>()),
  mentionApi: {
    ofObject: vi
      .fn()
      .mockResolvedValue({ mentions: [], unconfirmed: [], unconfirmed_total: 0, notes: [] }),
  },
}))
vi.mock('@/modules/metrics/api', () => ({
  metricsApi: { list: vi.fn().mockResolvedValue([]) },
}))

const stage = {
  key: 'stage',
  label: '단계',
  data_type: 'enum',
  enum_options: ['개발', '시험', '양산'],
  unit: '',
  section: '',
  ref_type_slug: null,
  multi: false,
}

const object = {
  id: 'p1',
  type_slug: 'part',
  key: 'P-1',
  label: '볼트',
  description: '',
  properties: { stage: '양산' },
  ref_labels: {},
  status: 'active',
  owner_workspace_slug: null,
  valid_from_year: null,
  valid_to_year: null,
  created_at: '2026-12-01T00:00:00Z',
  updated_at: '2026-12-01T00:00:00Z',
}

async function mount() {
  ontologyApi.schema.mockResolvedValue({
    types: [
      {
        slug: 'part',
        label: '부품',
        flows: [
          {
            property: 'stage',
            label: '단계',
            mode: 'block',
            initial: ['개발'],
            steps: [
              { from: '개발', to: '시험' },
              { from: '시험', to: '양산' },
              { from: '양산', to: '시험' },
            ],
          },
        ],
      },
    ],
    groups: [],
    relation_types: [],
    interfaces: [],
  })
  objectApi.profile.mockResolvedValue({
    object,
    type_label: '부품',
    properties_schema: [stage],
    attachments: [],
    related: [],
    can_edit: true,
    watching: false,
    watcher_count: 0,
  })
  const { default: ObjectProfilePage } = await import('@/modules/objects/ObjectProfilePage')
  render(
    <MemoryRouter initialEntries={['/o/part/p1']}>
      <Routes>
        <Route path="/o/:typeSlug/:objectId" element={<ObjectProfilePage />} />
      </Routes>
    </MemoryRouter>,
  )
  await screen.findByRole('heading', { name: /볼트/ })
}

describe('수정과 상태 흐름', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('칸 아래에 갈 수 있는 값을 보이고, 막기에 걸리면 관리자는 사유와 함께 저장한다', async () => {
    await mount()
    await userEvent.click(screen.getByRole('button', { name: '수정' }))
    expect(
      screen.getByText('상태 흐름(막기) — 지금 「양산」 에서 갈 수 있는 값: 시험'),
    ).toBeInTheDocument()

    objectApi.update
      .mockRejectedValueOnce(
        new ApiError(409, {
          error: {
            code: 'APP-FLOWS-0001',
            message: '단계: 양산 → 개발 은 상태 흐름(막기) 밖입니다',
            details: { can_override: true, changes: [] },
          },
        }),
      )
      .mockResolvedValueOnce({
        ...object,
        flow_warnings: [
          {
            property: 'stage',
            label: '단계',
            before: '양산',
            after: '개발',
            kind: 'not_in_flow',
            mode: 'block',
            message: '단계: 양산 → 개발 — 관리자 사유로 저장',
          },
        ],
      })
    await userEvent.click(screen.getByRole('button', { name: '저장' }))
    expect(
      await screen.findByText('단계: 양산 → 개발 은 상태 흐름(막기) 밖입니다'),
    ).toBeInTheDocument()
    // 사유를 적기 전에는 다시 저장하지 못한다.
    const again = screen.getByRole('button', { name: '사유와 함께 저장' })
    expect(again).toBeDisabled()

    await userEvent.type(screen.getByLabelText('관리자 사유'), '고객 반품 — 재시험')
    await userEvent.click(again)
    await waitFor(() => expect(objectApi.update).toHaveBeenCalledTimes(2))
    expect(objectApi.update).toHaveBeenLastCalledWith(
      'part',
      'p1',
      expect.objectContaining({ flow_override_reason: '고객 반품 — 재시험' }),
    )
    // 처음 저장에는 사유가 없었다.
    expect(objectApi.update.mock.calls[0][2]).not.toHaveProperty('flow_override_reason')
    expect(
      await screen.findByText(/관리자 사유로 상태 흐름 밖으로 저장했습니다/),
    ).toBeInTheDocument()
  })

  it('넘을 수 없는 거절은 까닭만 보이고 저장을 막는다', async () => {
    await mount()
    await userEvent.click(screen.getByRole('button', { name: '수정' }))
    objectApi.update.mockRejectedValueOnce(
      new ApiError(409, {
        error: {
          code: 'APP-FLOWS-0001',
          message: '단계: 양산 → 개발 은 상태 흐름(막기) 밖입니다',
          details: { can_override: false, changes: [] },
        },
      }),
    )
    await userEvent.click(screen.getByRole('button', { name: '저장' }))
    expect(
      await screen.findByText('단계: 양산 → 개발 은 상태 흐름(막기) 밖입니다'),
    ).toBeInTheDocument()
    expect(screen.queryByLabelText('관리자 사유')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '저장' })).toBeDisabled()
    // 취소하면 거절도 함께 걷힌다.
    await userEvent.click(screen.getByRole('button', { name: '취소' }))
    expect(screen.queryByText(/상태 흐름\(막기\) 밖입니다/)).not.toBeInTheDocument()
  })
})
