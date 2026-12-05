/**
 * 데이터 소스 목록의 **수집 상태** — 「최종 실행」 만으로는 언제까지 들어왔는지 모른다.
 *
 * 실행은 실패해도 최종 실행 시각이 옮겨 가므로, 사흘째 실패하는 소스도 「방금 돌았다」 로
 * 보였다. 이제 최종 수집 시각(적용까지 성공한 마지막 실행)과 수집 실패 · 수집 지연을 함께
 * 보이고, 펼친 기록은 받기가 실패한 종류와 할 일을 말한다.
 */

import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

const datasourceApi = vi.hoisted(() => ({
  list: vi.fn(),
  coreSubscriptions: vi.fn(async () => []),
  runs: vi.fn(),
  sync: vi.fn(),
}))
const ontologyApi = vi.hoisted(() => ({ schema: vi.fn() }))
const workspaceApi = vi.hoisted(() => ({ list: vi.fn() }))

vi.mock('@/modules/datasources/api', async (original) => {
  const real = await original<typeof import('@/modules/datasources/api')>()
  return { ...real, datasourceApi }
})
vi.mock('@/modules/ontology/api', async (original) => {
  const real = await original<typeof import('@/modules/ontology/api')>()
  return { ...real, ontologyApi }
})
vi.mock('@/modules/workspaces/api', async (original) => {
  const real = await original<typeof import('@/modules/workspaces/api')>()
  return { ...real, workspaceApi }
})

import DataSourcesPage from '@/modules/datasources/DataSourcesPage'

function source(slug: string, name: string, extra: Record<string, unknown> = {}) {
  return {
    id: slug,
    slug,
    name,
    kind: 'odata',
    base_url: 'http://plm.local/odata',
    entity_set: 'Parts',
    options: {},
    filter: '',
    select: '',
    auth_kind: 'none',
    auth_user: '',
    has_secret: false,
    page_size: 500,
    type_slug: 'part',
    workspace_slug: null,
    mapping: { external_key: 'PartNo', columns: [] },
    source_name: '',
    deprecate_missing: false,
    since_mark: '',
    interval_minutes: 0,
    is_active: true,
    last_run_at: null,
    last_status: null,
    last_success_at: null,
    created_at: '2026-10-03T00:00:00Z',
    ...extra,
  }
}

function rowOf(name: string): HTMLElement {
  return screen.getByRole('button', { name }).closest('li') as HTMLElement
}

function minutesAgo(minutes: number): string {
  return new Date(Date.now() - minutes * 60_000).toISOString()
}

function ready(sources: unknown[]) {
  datasourceApi.list.mockResolvedValue(sources)
  ontologyApi.schema.mockResolvedValue({ types: [], relation_types: [], groups: [] })
  workspaceApi.list.mockResolvedValue([])
}

describe('데이터 소스의 수집 상태', () => {
  it('마지막 실행이 실패한 활성 소스는 「수집 실패」 이고, 최종 수집 시각은 성공한 때를 말한다', async () => {
    ready([
      source('plm', 'PLM 부품', {
        last_status: 'failed',
        last_run_at: minutesAgo(5),
        last_success_at: '2026-11-30T09:00:00Z',
      }),
    ])
    render(<DataSourcesPage />)
    await screen.findByRole('button', { name: 'PLM 부품' })
    const row = rowOf('PLM 부품')
    expect(within(row).getByText('수집 실패')).toBeInTheDocument()
    expect(within(row).getByText(/^최종 수집 시각 /)).toBeInTheDocument()
    // 실패면 그것만 말한다 — 지연까지 겹쳐 적지 않는다.
    expect(within(row).queryByText('수집 지연')).not.toBeInTheDocument()
  })

  it('간격의 3배를 넘도록 안 돈 활성 소스는 「수집 지연」 이고, 손으로만 돌리는 소스 · 비활성 소스는 아니다', async () => {
    ready([
      source('late', '늦은 소스', {
        interval_minutes: 60,
        last_status: 'ok',
        last_run_at: minutesAgo(4 * 60),
        last_success_at: minutesAgo(4 * 60),
      }),
      source('fresh', '방금 돈 소스', {
        interval_minutes: 60,
        last_status: 'ok',
        last_run_at: minutesAgo(30),
        last_success_at: minutesAgo(30),
      }),
      source('manual', '손으로 돌리는 소스', {
        interval_minutes: 0,
        last_status: 'ok',
        last_run_at: minutesAgo(10 * 24 * 60),
      }),
      source('off', '꺼 둔 소스', {
        interval_minutes: 60,
        is_active: false,
        last_run_at: minutesAgo(10 * 24 * 60),
      }),
    ])
    render(<DataSourcesPage />)
    await screen.findByRole('button', { name: '늦은 소스' })
    expect(within(rowOf('늦은 소스')).getByText('수집 지연')).toBeInTheDocument()
    expect(within(rowOf('방금 돈 소스')).queryByText('수집 지연')).not.toBeInTheDocument()
    expect(within(rowOf('손으로 돌리는 소스')).queryByText('수집 지연')).not.toBeInTheDocument()
    expect(within(rowOf('꺼 둔 소스')).queryByText('수집 지연')).not.toBeInTheDocument()
    // 한 번도 성공하지 않은 소스는 그렇다고 말한다.
    expect(within(rowOf('꺼 둔 소스')).getByText('아직 수집한 적 없음')).toBeInTheDocument()
  })

  it('펼친 기록은 받기가 실패한 종류와 할 일을 말한다', async () => {
    ready([source('plm', 'PLM 부품', { last_status: 'failed', last_run_at: minutesAgo(5) })])
    datasourceApi.runs.mockResolvedValue([
      {
        id: 'r2',
        status: 'failed',
        applied: false,
        actor_label: '타이머',
        rows_seen: 0,
        counts: {},
        errors: ['401 Unauthorized'],
        error_kind: 'auth',
        started_at: minutesAgo(5),
        finished_at: minutesAgo(5),
      },
      {
        id: 'r1',
        status: 'failed',
        applied: false,
        actor_label: '타이머',
        rows_seen: 0,
        counts: {},
        errors: ['연결 시간 초과'],
        error_kind: 'connect',
        started_at: minutesAgo(65),
        finished_at: minutesAgo(65),
      },
    ])
    render(<DataSourcesPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'PLM 부품' }))
    expect(await screen.findByText(/^인증 거절 — 데이터 소스를 수정해 비밀/)).toBeInTheDocument()
    expect(screen.getByText(/^연결 오류 — 정기 간격보다 짧게/)).toBeInTheDocument()
  })
})
