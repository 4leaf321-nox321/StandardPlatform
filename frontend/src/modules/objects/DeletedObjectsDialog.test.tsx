/**
 * 지운 객체 창(ADR 0106) — 지운 것을 찾아 되살리고, 돌아오지 않은 것을 말한다.
 *
 * - 줄마다 언제 · 누가 · 어떻게 지웠나를 적고, 병합된 것은 되살리지 않고 남은 객체로 보낸다.
 * - 되살리면 그 줄이 「되살렸습니다」 와 서버의 말(돌려놓지 않은 별칭 등)을 보이고 「열기」 가 선다.
 * - 같은 값의 객체가 그사이 생겼으면(OBJECTS-0166) 그 객체로 가는 링크를 둔다.
 */

import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/shared/api/client'

const objectApi = vi.hoisted(() => ({ deleted: vi.fn(), undelete: vi.fn() }))

vi.mock('@/modules/objects/api', async (original) => {
  const real = await original<typeof import('@/modules/objects/api')>()
  return { ...real, objectApi }
})

import { DeletedNotice } from '@/modules/objects/DeletedNotice'
import { DeletedObjectsDialog } from '@/modules/objects/DeletedObjectsDialog'

function row(id: string, label: string, extra: Record<string, unknown> = {}) {
  return {
    id,
    label,
    key: null,
    deleted_at: '2026-12-01T09:00:00Z',
    deleted_by: '김관리',
    how: 'delete',
    merged_into: null,
    aliases: 0,
    can_undelete: true,
    blocked: null,
    ...extra,
  }
}

function open(onRestored = vi.fn()) {
  render(
    <MemoryRouter>
      <DeletedObjectsDialog
        typeSlug="part"
        typeLabel="부품"
        onClose={() => {}}
        onRestored={onRestored}
      />
    </MemoryRouter>,
  )
  return onRestored
}

function itemOf(label: string): HTMLElement {
  return screen.getByText(label).closest('li') as HTMLElement
}

/** `부품 0` … — 지운 차례(서버 차례) 그대로의 줄들. */
function rows(from: number, count: number) {
  return Array.from({ length: count }, (_, i) => row(`r${from + i}`, `부품 ${from + i}`))
}

/** 답을 손으로 보내는 요청 — 「더 보기」 · 검색의 답이 오는 차례를 시험이 정한다. */
function deferred<T>() {
  let resolve: (value: T) => void = () => {}
  const promise = new Promise<T>((done) => {
    resolve = done
  })
  return { promise, resolve }
}

type DeletedParams = { q?: string; limit?: number; offset?: number }
type DeletedOptions = { signal?: AbortSignal } | undefined

describe('지운 객체 창', () => {
  it('줄마다 지운 때 · 사람 · 방법을 적고, 병합된 것은 되살리지 않고 남은 객체로 보낸다', async () => {
    objectApi.deleted.mockResolvedValue({
      items: [
        row('a', '볼트', { key: 'P-1', aliases: 2 }),
        row('b', 'ACME', {
          how: 'merge',
          merged_into: { id: 'w', label: 'ACME Inc.' },
          can_undelete: false,
          blocked: '병합된 객체입니다 — 남은 객체에 이미 합쳐져 있어 되살리지 않습니다.',
        }),
        row('c', '공급사 X', { how: 'detach' }),
      ],
      total: 3,
    })
    open()
    await screen.findByText('볼트')
    const bolt = itemOf('볼트')
    expect(within(bolt).getByText(/김관리 · 삭제$/)).toBeInTheDocument()
    expect(within(bolt).getByRole('button', { name: '되살리기' })).toBeInTheDocument()

    const acme = itemOf('ACME')
    expect(within(acme).queryByRole('button', { name: '되살리기' })).not.toBeInTheDocument()
    expect(within(acme).getByText(/병합된 객체입니다/)).toBeInTheDocument()
    expect(within(acme).getByRole('link', { name: 'ACME Inc.' })).toHaveAttribute(
      'href',
      '/o/part/w',
    )
    // 참조를 비우고 지운 것은 누르기 전에 무엇이 안 돌아오는지 말한다.
    expect(
      within(itemOf('공급사 X')).getByText(/끊은 관계는 돌아오지 않습니다/),
    ).toBeInTheDocument()
    expect(screen.getByText('3 / 3개')).toBeInTheDocument()
  })

  it('되살리면 그 줄이 결과와 돌려놓지 않은 별칭을 말하고 목록을 다시 읽게 한다', async () => {
    objectApi.deleted.mockResolvedValue({ items: [row('a', '볼트')], total: 1 })
    objectApi.undelete.mockResolvedValue({
      id: 'a',
      type_slug: 'part',
      label: '볼트',
      aliases_restored: 1,
      aliases_skipped: ['BOLT-6'],
      notes: ['별칭 1개는 그사이 다른 객체가 쓰고 있어 돌려놓지 않았습니다.'],
    })
    const onRestored = open()
    await userEvent.click(await screen.findByRole('button', { name: '되살리기' }))
    expect(objectApi.undelete).toHaveBeenCalledWith('part', 'a')
    expect(await screen.findByText(/되살렸습니다 — 별칭 1개를 돌려놓았습니다/)).toBeInTheDocument()
    expect(screen.getByText(/별칭 1개는 그사이 다른 객체가 쓰고/)).toBeInTheDocument()
    expect(screen.getByText('돌려놓지 않은 별칭: BOLT-6')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '열기' })).toHaveAttribute('href', '/o/part/a')
    expect(onRestored).toHaveBeenCalled()
  })

  it('지운 동안 바뀐 정의에 맞추거나 알릴 것을 되살리기 전에 말한다', async () => {
    const merged =
      '「공급사」 칸: 「ACME」 → 「ACME Inc.」 — 가리키던 객체가 그사이 병합되어, 되살리면 남은 객체로 바꿔 적습니다.'
    const wrong =
      '「상태」 칸의 값(완료)이 지금 정의에 맞지 않습니다 — 진행, 종료 중에서 선택하세요. 다른 칸을 수정할 때 이 칸도 함께 수정해야 저장됩니다.'
    objectApi.deleted.mockResolvedValue({
      items: [
        row('a', '볼트', { notes: [merged, wrong] }),
        // 되살릴 수 없는 줄에는 그 까닭만 — 맞출 것은 말하지 않는다.
        row('b', '너트', { can_undelete: false, blocked: '수정할 수 있는 사람만', notes: [wrong] }),
      ],
      total: 2,
    })
    open()
    await screen.findByText('볼트')
    const bolt = itemOf('볼트')
    expect(within(bolt).getByText(merged)).toBeInTheDocument()
    expect(within(bolt).getByText(wrong)).toBeInTheDocument()
    expect(within(itemOf('너트')).queryByText(wrong)).not.toBeInTheDocument()
  })

  it('같은 값의 객체가 그사이 생겼으면 오류와 그 객체로 가는 링크를 둔다', async () => {
    objectApi.deleted.mockResolvedValue({ items: [row('a', '옛 볼트')], total: 1 })
    objectApi.undelete.mockRejectedValue(
      new ApiError(409, {
        error: {
          code: 'APP-OBJECTS-0166',
          message: '그사이 「새 볼트」이(가) 같은 값을 쓰고 있어 되살리지 않았습니다.',
          request_id: 'r1',
          details: { object_id: 'n', type_slug: 'part', what: '식별자 P-1' },
        },
      }),
    )
    open()
    await userEvent.click(await screen.findByRole('button', { name: '되살리기' }))
    expect(await screen.findByText(/같은 값을 쓰고 있어/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '같은 값을 쓰는 객체 열기' })).toHaveAttribute(
      'href',
      '/o/part/n',
    )
  })
})

describe('지운 객체 창의 「더 보기」', () => {
  // 부른 기록이 앞 시험에서 이어지지 않게 — 시험마다 서버 노릇을 새로 정한다.
  beforeEach(() => {
    objectApi.deleted.mockReset()
    objectApi.undelete.mockReset()
  })

  it('되살린 줄은 다음 쪽의 시작 자리에서 빼고 센다 — 건너뛰는 줄이 없다', async () => {
    // 서버 노릇 — 지운 차례대로 120건, 되살린 것은 목록에서 빠진다.
    let server = rows(0, 120)
    objectApi.deleted.mockImplementation(async (_slug: string, params: DeletedParams) => {
      const start = params.offset ?? 0
      return { items: server.slice(start, start + (params.limit ?? 50)), total: server.length }
    })
    objectApi.undelete.mockImplementation(async (_slug: string, id: string) => {
      server = server.filter((one) => one.id !== id)
      return {
        id,
        type_slug: 'part',
        label: id,
        aliases_restored: 0,
        aliases_skipped: [],
        notes: [],
      }
    })
    open()
    await screen.findByText('부품 0')
    expect(screen.getByText('50 / 120개')).toBeInTheDocument()
    for (const label of ['부품 0', '부품 1', '부품 2']) {
      await userEvent.click(within(itemOf(label)).getByRole('button', { name: '되살리기' }))
      expect(await within(itemOf(label)).findByText('되살렸습니다')).toBeInTheDocument()
    }
    // 되살린 세 줄은 창에 남지만 지운 객체가 아니다 — 받은 수 · 전체 수에서 함께 빠진다.
    expect(screen.getByText('47 / 117개')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: '더 보기' }))
    expect(await screen.findByText('부품 50')).toBeInTheDocument()
    // 서버 차례의 47번째부터 — 창의 줄 수(50)를 보내면 51~53번째(부품 50~52)를 건너뛰었다.
    expect(objectApi.deleted).toHaveBeenLastCalledWith(
      'part',
      expect.objectContaining({ offset: 47, limit: 50 }),
      expect.anything(),
    )
    expect(screen.getByText('부품 51')).toBeInTheDocument()
    expect(screen.getByText('부품 52')).toBeInTheDocument()
    expect(screen.getByText('97 / 117개')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: '더 보기' }))
    expect(await screen.findByText('부품 119')).toBeInTheDocument()
    expect(screen.getByText('117 / 117개')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '더 보기' })).not.toBeInTheDocument()
    expect(screen.getAllByRole('listitem')).toHaveLength(120)
  })

  it('그사이 누가 더 지워 차례가 밀려도 같은 줄을 두 번 두지 않고, 끝에 닿으면 「더 보기」 를 거둔다', async () => {
    objectApi.deleted.mockImplementation(async (_slug: string, params: DeletedParams) =>
      params.offset
        ? // 맨 앞에 한 건이 새로 지워져 차례가 한 칸 밀렸다 — 받았던 「부품 49」 가 다시 온다.
          { items: rows(49, 11), total: 61 }
        : { items: rows(0, 50), total: 60 },
    )
    open()
    await screen.findByText('부품 0')
    await userEvent.click(screen.getByRole('button', { name: '더 보기' }))
    expect(await screen.findByText('부품 59')).toBeInTheDocument()
    expect(screen.getAllByText('부품 49')).toHaveLength(1)
    expect(screen.getByText('60 / 61개')).toBeInTheDocument()
    // 마지막 쪽이 다 차지 않았다 — 더 받을 것이 없다(눌러도 같은 줄만 다시 온다).
    expect(screen.queryByRole('button', { name: '더 보기' })).not.toBeInTheDocument()
  })

  it('「더 보기」 를 기다리는 사이 검색하면 그 요청을 끊고, 늦게 온 답이 검색 결과를 덮지 않는다', async () => {
    const later = deferred<unknown>()
    let moreSignal: AbortSignal | undefined
    objectApi.deleted.mockImplementation(
      (_slug: string, params: DeletedParams, options: DeletedOptions) => {
        if (params.q) return Promise.resolve({ items: [row('bt', 'BT-2041')], total: 1 })
        if (params.offset) {
          moreSignal = options?.signal
          return later.promise
        }
        return Promise.resolve({ items: rows(0, 50), total: 120 })
      },
    )
    open()
    await screen.findByText('부품 0')
    await userEvent.click(screen.getByRole('button', { name: '더 보기' }))
    await userEvent.type(screen.getByLabelText('지운 객체 검색'), 'BT-2041')
    expect(await screen.findByText('BT-2041')).toBeInTheDocument()
    expect(moreSignal?.aborted).toBe(true)

    // 늦게 온 「더 보기」 의 답(검색 전 목록의 다음 쪽) — 버린다.
    await act(async () => later.resolve({ items: rows(50, 50), total: 120 }))
    expect(screen.queryByText('부품 0')).not.toBeInTheDocument()
    expect(screen.queryByText('부품 50')).not.toBeInTheDocument()
    expect(screen.getByText('1 / 1개')).toBeInTheDocument()
  })

  it('검색이 도는 동안 「더 보기」 의 답이 먼저 와도 불러오는 중 표시를 끄지 않는다', async () => {
    const later = deferred<unknown>()
    const search = deferred<unknown>()
    objectApi.deleted.mockImplementation((_slug: string, params: DeletedParams) => {
      if (params.q) return search.promise
      if (params.offset) return later.promise
      return Promise.resolve({ items: rows(0, 50), total: 120 })
    })
    open()
    await screen.findByText('부품 0')
    await userEvent.click(screen.getByRole('button', { name: '더 보기' }))
    await userEvent.type(screen.getByLabelText('지운 객체 검색'), 'BT-2041')
    await waitFor(() =>
      expect(objectApi.deleted).toHaveBeenCalledWith(
        'part',
        expect.objectContaining({ q: 'BT-2041' }),
      ),
    )

    await act(async () => later.resolve({ items: rows(50, 50), total: 120 }))
    // 검색이 아직 돈다 — 단추는 여전히 기다리고, 버린 답은 목록에 붙지 않는다.
    expect(screen.getByRole('button', { name: '더 보기' })).toBeDisabled()
    expect(screen.queryByText('부품 50')).not.toBeInTheDocument()

    await act(async () => search.resolve({ items: [row('bt', 'BT-2041')], total: 1 }))
    expect(await screen.findByText('BT-2041')).toBeInTheDocument()
    expect(screen.getByText('1 / 1개')).toBeInTheDocument()
  })
})

describe('지운 객체의 주소', () => {
  it('지웠다는 것과 때를 말하고, 되살릴 수 있으면 그 자리에서 되살린다', async () => {
    objectApi.undelete.mockResolvedValue({
      id: 'a',
      type_slug: 'part',
      label: '볼트',
      aliases_restored: 0,
      aliases_skipped: [],
      notes: ['참조를 비우고 삭제한 객체입니다 — 그때 비운 다른 객체의 칸과 끊은 관계는 …'],
    })
    const onRestored = vi.fn()
    render(
      <MemoryRouter>
        <DeletedNotice
          typeSlug="part"
          objectId="a"
          label="볼트"
          deletedAt="2026-12-01T09:00:00Z"
          canUndelete
          onRestored={onRestored}
        />
      </MemoryRouter>,
    )
    expect(screen.getByText('삭제된 객체입니다')).toBeInTheDocument()
    expect(screen.getByText(/^볼트 — 삭제한 때 /)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: '되살리기' }))
    expect(await screen.findByText('되살렸습니다')).toBeInTheDocument()
    expect(screen.getByText(/끊은 관계는/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: '객체 보기' }))
    expect(onRestored).toHaveBeenCalled()
  })

  it('되살릴 수 없는 사람에게는 단추를 세우지 않는다', () => {
    render(
      <MemoryRouter>
        <DeletedNotice
          typeSlug="part"
          objectId="a"
          label="볼트"
          deletedAt="2026-12-01T09:00:00Z"
          canUndelete={false}
          onRestored={() => {}}
        />
      </MemoryRouter>,
    )
    expect(screen.queryByRole('button', { name: '되살리기' })).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: '목록으로' })).toHaveAttribute('href', '/o/part')
  })
})
