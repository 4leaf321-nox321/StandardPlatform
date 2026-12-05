/**
 * 데이터 소스 목록의 「동기화」 — **단추는 그 소스의 계획이 돌아올 때까지 잠긴다, 소스마다 따로.**
 *
 * 하나의 칸만 들던 때는 B 를 누르는 순간 아직 도는 A 의 단추가 다시 살아나 같은 계획을 두 번
 * 보낼 수 있었고, A 가 끝나면 B 가 도는 중에 B 의 단추가 살아났다.
 */

import { render, screen, waitFor, within } from '@testing-library/react'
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

function source(slug: string, name: string) {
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
    created_at: '2026-10-03T00:00:00Z',
  }
}

function syncButton(name: string): HTMLElement {
  const row = screen.getByRole('button', { name }).closest('li')!
  return within(row).getByRole('button', { name: /동기화/ })
}

describe('데이터 소스 동기화 단추', () => {
  it('B 를 눌러도 도는 A 의 단추는 잠긴 채이고, A 가 끝나도 B 의 단추는 B 가 끝날 때까지 잠긴다', async () => {
    datasourceApi.list.mockResolvedValue([
      source('plm_part', 'PLM 부품'),
      source('erp_part', 'ERP 부품'),
    ])
    ontologyApi.schema.mockResolvedValue({ types: [], relation_types: [], groups: [] })
    workspaceApi.list.mockResolvedValue([])
    // 계획을 손으로 끝낸다 — 둘 다 거절로 끝내 계획 창 없이 목록에 남는다.
    const finish: Record<string, (error: Error) => void> = {}
    datasourceApi.sync.mockImplementation(
      (slug: string) =>
        new Promise((_resolve, reject) => {
          finish[slug] = reject
        }),
    )
    render(<DataSourcesPage />)

    await screen.findByRole('button', { name: 'ERP 부품' })
    await userEvent.click(syncButton('PLM 부품'))
    expect(syncButton('PLM 부품')).toBeDisabled()
    await userEvent.click(syncButton('ERP 부품'))
    expect(syncButton('ERP 부품')).toBeDisabled()
    expect(syncButton('PLM 부품')).toBeDisabled()
    await userEvent.click(syncButton('PLM 부품'))
    expect(datasourceApi.sync).toHaveBeenCalledTimes(2)

    finish.plm_part(new Error('PLM 서버가 응답하지 않습니다'))
    await waitFor(() => expect(syncButton('PLM 부품')).toBeEnabled())
    expect(syncButton('ERP 부품')).toBeDisabled()

    finish.erp_part(new Error('ERP 서버가 응답하지 않습니다'))
    await waitFor(() => expect(syncButton('ERP 부품')).toBeEnabled())
  })
})
