/**
 * 삭제 창이 지키는 것 — **걸린 것을 먼저 보여 주고, 고른 대로 보낸다.**
 */

import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { ObjectRow, References } from '@/modules/objects/api'
import { ApiError } from '@/shared/api/client'

const objectApi = vi.hoisted(() => ({
  references: vi.fn(),
  remove: vi.fn(),
  merge: vi.fn(),
  list: vi.fn(),
  detachJob: vi.fn(),
  mergeJob: vi.fn(),
}))
vi.mock('@/modules/objects/api', () => ({ objectApi }))
const jobsApi = vi.hoisted(() => ({ waitFor: vi.fn() }))
vi.mock('@/modules/jobs/api', () => ({ jobsApi }))
/** 보는 사람 — 기본은 시스템 관리자(참조 끊기 · 병합까지 고를 수 있다). */
const ADMIN = { is_system_admin: true, memberships: [] }
const auth = vi.hoisted(() => ({ user: null as unknown }))
vi.mock('@/shared/auth/AuthContext', () => ({ useAuth: () => auth }))

const ACME = { id: 'acme', label: 'ACME', key: null, status: 'active', properties: {} } as ObjectRow

const NONE: References = {
  property_refs: [],
  relations: [],
  hidden_property_refs: 0,
  hidden_relations: 0,
  more_property_refs: 0,
  total: 0,
}
const SOME: References = {
  property_refs: [
    {
      object_id: 'bolt',
      label: '볼트',
      key: 'P-1',
      type_slug: 'part',
      type_label: '부품',
      property_key: 'vendor',
      property_label: '공급사',
    },
  ],
  relations: [
    {
      relation_id: 'r1',
      relation: 'supplied_by',
      outgoing: false,
      other_id: 'nut',
      other_label: '너트',
      other_type_slug: 'part',
    },
  ],
  hidden_property_refs: 2,
  hidden_relations: 0,
  more_property_refs: 0,
  total: 4,
}

async function mount(object: ObjectRow = ACME) {
  const { ObjectDeleteDialog } = await import('@/modules/objects/ObjectDeleteDialog')
  const onDone = vi.fn()
  render(
    <MemoryRouter>
      <ObjectDeleteDialog
        typeSlug="vendor"
        typeLabel="공급사"
        object={object}
        onClose={() => {}}
        onDone={onDone}
      />
    </MemoryRouter>,
  )
  return onDone
}

describe('삭제 창', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    auth.user = ADMIN
    // 병합 후보 — 창이 열리면 늘 찾는다. **값 없는 가짜로 두면** `undefined.then` 이 되어,
    // 시험은 다 통과하는데 처리 안 된 오류 하나가 실행 전체를 실패로 만든다(v0.1.1 릴리스).
    objectApi.list.mockResolvedValue({ items: [], total: 0, limit: 50, offset: 0 })
  })

  it('걸린 것이 없으면 바로 지운다', async () => {
    objectApi.references.mockResolvedValue(NONE)
    objectApi.remove.mockResolvedValue(undefined)
    const onDone = await mount()
    // **병합 후보는 열리자마자 200ms 뒤에 찾는다**(`useObjectOptions`). 시험이 그보다 빨리
    // 끝나면 가짜 목록이 한 번도 안 불리고, 느린 CI 에서만 불려 터진다 — 그 자리를 여기서
    // 늘 밟게 한다.
    await new Promise((resolve) => setTimeout(resolve, 300))
    await waitFor(() =>
      expect(screen.getByText('이 객체를 가리키는 것이 없습니다.')).toBeInTheDocument(),
    )
    expect(screen.queryByRole('radio')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: '삭제' }))
    await waitFor(() => expect(objectApi.remove).toHaveBeenCalledWith('vendor', 'acme', 'block'))
    expect(onDone).toHaveBeenCalledWith(null)
  })

  it('걸린 것이 있으면 세어 보여 주고, 볼 수 없는 것도 수로 말하고, 선택 전엔 못 지운다', async () => {
    objectApi.references.mockResolvedValue(SOME)
    await mount()
    await waitFor(() => expect(screen.getByText(/이 객체를 가리키는 것 4개/)).toBeInTheDocument())
    expect(screen.getByText(/속성 참조 3 · 관계 1/)).toBeInTheDocument()
    expect(screen.getByText(/볼 수 없는 부서의 것 2/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '볼트' })).toHaveAttribute('href', '/o/part/bolt')
    // 「그대로 두기」 가 기본이고, 그 상태에서는 삭제 단추가 안 선다.
    expect(screen.getByRole('radio', { name: /그대로 두기/ })).toBeChecked()
    expect(screen.getByRole('button', { name: '삭제' })).toBeDisabled()
  })

  it('기록을 만든 멤버에게는 참조 끊기 · 병합을 내밀지 않는다 — 부서 관리자의 일이다', async () => {
    // ADR 0036 — 멤버도 자기가 만든 기록의 삭제 단추는 보인다. 걸린 것이 있을 때 두 길을 내밀면
    // 누르고서야 403 을 본다(2026-10-24 점검).
    auth.user = {
      is_system_admin: false,
      memberships: [
        { slug: 'team', role: 'member', name: '팀', path: '팀', workspace_id: 't', depth: 0 },
      ],
    }
    objectApi.references.mockResolvedValue(SOME)
    await mount({ ...ACME, owner_workspace_slug: 'team' } as ObjectRow)
    await waitFor(() => expect(screen.getByText(/이 객체를 가리키는 것 4개/)).toBeInTheDocument())
    expect(screen.getAllByRole('radio')).toHaveLength(1)
    expect(screen.getByText(/부서 관리자가 합니다/)).toBeInTheDocument()
  })

  it('인기 객체는 목록이 앞의 일부만 와도 수는 서버가 센 대로 말한다', async () => {
    // 10만 건이 가리키는 개발모델 — 목록은 한 줄만 왔고 나머지는 수로 온다(ADR 0010).
    objectApi.references.mockResolvedValue({
      ...SOME,
      relations: [],
      hidden_property_refs: 0,
      more_property_refs: 99_999,
      total: 100_000,
    })
    await mount()
    await waitFor(() =>
      expect(screen.getByText(/이 객체를 가리키는 것 100000개/)).toBeInTheDocument(),
    )
    expect(screen.getByText(/… 외 99999개/)).toBeInTheDocument()
  })

  it('「참조 해제 후 삭제」 는 detach 로 보낸다', async () => {
    objectApi.references.mockResolvedValue(SOME)
    objectApi.remove.mockResolvedValue(undefined)
    const onDone = await mount()
    await userEvent.click(
      await screen.findByRole('radio', { name: /참조를 비우고 관계를 해제한 뒤 삭제/ }),
    )
    await userEvent.click(screen.getByRole('button', { name: '참조 해제 후 삭제' }))
    await waitFor(() => expect(objectApi.remove).toHaveBeenCalledWith('vendor', 'acme', 'detach'))
    expect(onDone).toHaveBeenCalledWith(null)
  })

  it('「병합」 는 이긴 쪽을 선택한 뒤에만 서고, 합친 곳으로 간다', async () => {
    objectApi.references.mockResolvedValue(SOME)
    objectApi.list.mockResolvedValue({
      items: [
        { id: 'acme', label: 'ACME', key: null, status: 'active', properties: {} },
        { id: 'other', label: 'OTHER', key: 'V-2', status: 'active', properties: {} },
      ],
      total: 2,
      limit: 200,
      offset: 0,
    })
    objectApi.merge.mockResolvedValue({
      into: 'other',
      property_refs: 1,
      relations_moved: 1,
      relations_dropped: 0,
    })
    const onDone = await mount()
    await userEvent.click(await screen.findByRole('radio', { name: /다른 공급사에 병합 후 삭제/ }))
    const apply = await screen.findByRole('button', { name: '병합 후 삭제' })
    expect(apply).toBeDisabled()
    await userEvent.click(await screen.findByRole('combobox'))
    const option = await screen.findByRole('button', { name: /OTHER/ })
    // 자기 자신은 후보에 없다.
    expect(screen.queryByRole('button', { name: /^ACME/ })).not.toBeInTheDocument()
    await userEvent.click(option)
    await userEvent.click(screen.getByRole('button', { name: '병합 후 삭제' }))
    await waitFor(() => expect(objectApi.merge).toHaveBeenCalledWith('vendor', 'acme', 'other'))
    expect(onDone).toHaveBeenCalledWith('other')
  })

  it('병합에서 채우지 않은 칸이 있으면 바로 가지 않고 그 칸을 보인 뒤 이긴 쪽을 연다', async () => {
    // 부서를 넘는 병합 — 이긴 쪽 부서에 같은 유일 값이 있어 그 칸은 채우지 않았다(2026-12-19
    // 점검). 바로 이긴 쪽으로 가면 그 사실이 어디에도 안 남는다.
    objectApi.references.mockResolvedValue(SOME)
    objectApi.list.mockResolvedValue({
      items: [{ id: 'other', label: 'OTHER', key: 'V-2', status: 'active', properties: {} }],
      total: 1,
      limit: 200,
      offset: 0,
    })
    objectApi.merge.mockResolvedValue({
      into: 'other',
      property_refs: 1,
      relations_moved: 1,
      relations_dropped: 0,
      unfilled: [
        { key: 'serial', label: '시리얼', reason: '이긴 쪽의 부서에 같은 값이 이미 있습니다' },
      ],
    })
    const onDone = await mount()
    await userEvent.click(await screen.findByRole('radio', { name: /다른 공급사에 병합 후 삭제/ }))
    await userEvent.click(await screen.findByRole('combobox'))
    await userEvent.click(await screen.findByRole('button', { name: /OTHER/ }))
    await userEvent.click(screen.getByRole('button', { name: '병합 후 삭제' }))
    expect(await screen.findByText(/채우지 않은 칸이 있습니다/)).toBeInTheDocument()
    expect(
      screen.getByText(/「시리얼」 — 이긴 쪽의 부서에 같은 값이 이미 있습니다/),
    ).toBeInTheDocument()
    expect(onDone).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: '이긴 쪽 열기' }))
    expect(onDone).toHaveBeenCalledWith('other')
  })

  it('가리키는 기록이 많으면 서버가 말하는 대로 작업으로 지우고 끝까지 기다린다', async () => {
    objectApi.references.mockResolvedValue(SOME)
    objectApi.remove.mockRejectedValue(
      new ApiError(409, { error: { code: 'APP-OBJECTS-0096', message: '작업으로 돌립니다' } }),
    )
    objectApi.detachJob.mockResolvedValue({ id: 'j1' })
    jobsApi.waitFor.mockResolvedValue({ id: 'j1', status: 'done', error: null })
    const onDone = await mount()
    await userEvent.click(
      await screen.findByRole('radio', { name: /참조를 비우고 관계를 해제한 뒤 삭제/ }),
    )
    await userEvent.click(screen.getByRole('button', { name: '참조 해제 후 삭제' }))
    await waitFor(() => expect(onDone).toHaveBeenCalledWith(null))
    expect(objectApi.detachJob).toHaveBeenCalledWith('vendor', 'acme')
    expect(jobsApi.waitFor).toHaveBeenCalledWith('j1')
  })
})
