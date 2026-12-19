/**
 * 상세의 그래프 지표(밤에 센 값, ADR 0067)는 **모든 부서 · 모든 칸을 보는 사람에게만 묻는다** — 그 밖의
 * 사람에게는 서버가 늘 403 이라, 묻던 때는 상세를 열 때마다 요청 하나와 콘솔 오류가 쌓였다(2026-12-19
 * 점검). 판정은 로그인 정보의 `sees_everything`(`roles.seesEverything`).
 */

import { render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

// 상세 화면은 곁가지(이력 · 롤업 · 연도)도 함께 부른다 — 하나라도 빠지면 그 자식이 터진다.
const objectApi = vi.hoisted(() => ({
  profile: vi.fn(),
  setWatch: vi.fn(),
  history: vi.fn().mockResolvedValue([]),
  rollup: vi.fn().mockResolvedValue([]),
  years: vi.fn().mockResolvedValue([]),
  relationProposals: vi.fn().mockResolvedValue([]),
}))
const ontologyApi = vi.hoisted(() => ({ schema: vi.fn() }))
const graphCalcApi = vi.hoisted(() => ({ object: vi.fn() }))
const auth = vi.hoisted(() => ({ value: null as unknown }))
vi.mock('@/modules/objects/api', () => ({ objectApi }))
vi.mock('@/modules/ontology/api', () => ({ ontologyApi }))
vi.mock('@/modules/graph/calc', async (original) => ({
  ...(await original<typeof import('@/modules/graph/calc')>()),
  graphCalcApi,
}))
vi.mock('@/shared/auth/AuthContext', () => ({
  useAuth: () => auth.value,
  useOptionalAuth: () => auth.value,
}))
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
vi.mock('@/modules/mentions/api', async (original) => ({
  ...(await original<typeof import('@/modules/mentions/api')>()),
  mentionApi: {
    ofObject: vi
      .fn()
      .mockResolvedValue({ mentions: [], unconfirmed: [], unconfirmed_total: 0, notes: [] }),
  },
}))
vi.mock('@/modules/metrics/api', () => ({ metricsApi: { list: vi.fn().mockResolvedValue([]) } }))

const PROFILE = {
  object: {
    id: 'bolt',
    type_slug: 'part',
    key: 'P-1',
    label: '볼트',
    description: '',
    properties: {},
    ref_labels: {},
    status: 'active',
    owner_workspace_slug: null,
    valid_from_year: null,
    valid_to_year: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  },
  type_label: '부품',
  properties_schema: [],
  attachments: [],
  related: [],
  can_edit: true,
  watching: false,
  watcher_count: 0,
}

function signedIn(seesEverything: boolean) {
  return {
    user: {
      is_system_admin: false,
      home_workspace_slug: 'cae',
      memberships: [{ slug: 'cae', name: '해석팀', path: '해석팀', role: 'member' }],
      sees_everything: seesEverything,
    },
  }
}

async function open() {
  const { default: ObjectProfilePage } = await import('@/modules/objects/ObjectProfilePage')
  render(
    <MemoryRouter initialEntries={['/o/part/bolt']}>
      <Routes>
        <Route path="/o/:typeSlug/:objectId" element={<ObjectProfilePage />} />
      </Routes>
    </MemoryRouter>,
  )
  expect(await screen.findByRole('heading', { name: /볼트/ })).toBeInTheDocument()
  // 정의까지 받아 상세가 다 선 뒤를 본다 — 패널은 그 전부터 설 수 있다.
  await waitFor(() => expect(ontologyApi.schema).toHaveBeenCalled())
  await new Promise((resolve) => setTimeout(resolve, 0))
}

describe('객체 상세의 그래프 지표', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    objectApi.profile.mockResolvedValue(PROFILE)
    ontologyApi.schema.mockResolvedValue({ types: [{ slug: 'part', label: '부품' }] })
    graphCalcApi.object.mockResolvedValue({ run: null, scores: [], cluster: null, similar: [] })
  })

  it('열람 제한에 걸리거나 부서로 좁힌 설치의 사람에게는 묻지 않는다 — 늘 403 이다', async () => {
    auth.value = signedIn(false)
    await open()
    expect(graphCalcApi.object).not.toHaveBeenCalled()
  })

  it('모든 것을 보는 사람에게는 묻는다', async () => {
    auth.value = signedIn(true)
    await open()
    await waitFor(() => expect(graphCalcApi.object).toHaveBeenCalledWith('bolt'))
  })
})
