/**
 * 지운 객체 창(ADR 0106) — 지운 것을 찾아 되살리고, 돌아오지 않은 것을 말한다.
 *
 * - 줄마다 언제 · 누가 · 어떻게 지웠나를 적고, 병합된 것은 되살리지 않고 남은 객체로 보낸다.
 * - 되살리면 그 줄이 「되살렸습니다」 와 서버의 말(돌려놓지 않은 별칭 등)을 보이고 「열기」 가 선다.
 * - 같은 값의 객체가 그사이 생겼으면(OBJECTS-0166) 그 객체로 가는 링크를 둔다.
 */

import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'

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
