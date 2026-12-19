/**
 * 열람 제한의 「볼 수 있는 부서」 — 부서마다 보관 · 구성원 수(2026-12-19 점검).
 *
 * 통폐합으로 멤버를 옮기거나 부서를 보관해도 목록이 이름만 보이면 「볼 수 있는 부서: 구매팀」 이
 * 멀쩡해 보였다. 지키는 것: 목록이 부서마다 보관 · 구성원 수를 보이고 아무에게도 안 맞는 규칙을
 * 경고하는가, 옛 서버(그 칸이 없음)에는 아무것도 덧붙이지 않는가, 창이 부서마다 같은 것을 보이고
 * 선택한 부서가 모두 보관 · 0명이면 말하는가, 창의 구성원 수가 목록과 같은 셈인가(부서 목록의
 * `member_count` 는 시스템 관리자까지 센다 — 2026-12-19 검토).
 */

import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import OntologyRestrictionsPage from '@/modules/ontology/OntologyRestrictionsPage'
import {
  COUNT_TITLE,
  IDLE_CHOICE_NOTE,
  STRANDED_NOTE,
} from '@/modules/ontology/RestrictionWorkspaces'
import { StatusBadge } from '@/shared/components/StatusBadge'

const viewRestrictionsApi = vi.hoisted(() => ({
  list: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  remove: vi.fn(),
}))
vi.mock('@/modules/ontology/viewRestrictions', async (original) => ({
  ...(await original<typeof import('@/modules/ontology/viewRestrictions')>()),
  viewRestrictionsApi,
}))

const workspaceApi = vi.hoisted(() => ({ list: vi.fn() }))
vi.mock('@/modules/workspaces/api', () => ({ workspaceApi }))

const part = {
  slug: 'part',
  label: '부품',
  kind_class: 'reference',
  title_template: '{model}',
  label_prefix: '',
  revision_key: '',
  properties: [
    { key: 'model', label: '모델', data_type: 'text', enum_options: null, unit: '' },
    { key: 'price', label: '단가', data_type: 'number', enum_options: null, unit: '' },
  ],
}

vi.mock('@/modules/ontology/OntologyLayout', () => ({
  useOntology: () => ({ schema: { types: [part] }, reload: vi.fn(), setError: vi.fn() }),
}))

function rule(over: Record<string, unknown> = {}) {
  return {
    id: 'r1',
    type_slug: 'part',
    type_label: '부품',
    kind: 'field',
    kind_label: '칸',
    key: 'price',
    key_label: '단가',
    values: [],
    workspaces: [{ slug: 'buy', name: '구매팀' }],
    note: '',
    applies_to_me: false,
    created_by_label: '관리자',
    created_at: '2026-12-06T01:00:00Z',
    updated_at: '2026-12-06T01:00:00Z',
    ...over,
  }
}

/** 부서 트리가 그리는 「보관」 배지의 모양 — 말과 색은 StatusBadge 가 정한다(AGENTS.md). */
function archivedBadgeClass(): string {
  const drawn = render(<StatusBadge kind="workspace" value="archived" />)
  const found = drawn.container.firstElementChild?.className ?? ''
  drawn.unmount()
  return found
}

function open() {
  render(
    <MemoryRouter>
      <OntologyRestrictionsPage />
    </MemoryRouter>,
  )
}

/** 창이 고를 부서의 지금 — 목록과 같은 셈(시스템 관리자에게만 온다). */
const CHOICES = [
  { slug: 'buy', name: '구매팀', is_active: false, member_count: 0 },
  { slug: 'proc', name: '조달팀', is_active: true, member_count: 9 },
]

describe('열람 제한의 볼 수 있는 부서', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    // 부서 목록의 구성원 수는 시스템 관리자까지 센다 — 창은 이것을 쓰지 않는다.
    workspaceApi.list.mockResolvedValue([
      { slug: 'buy', name: '구매팀', is_active: false, member_count: 1 },
      { slug: 'proc', name: '조달팀', is_active: true, member_count: 10 },
    ])
  })

  it('목록이 부서마다 보관 · 구성원 수를 보이고 아무에게도 안 맞는 규칙을 경고한다', async () => {
    const badge = archivedBadgeClass()
    viewRestrictionsApi.list.mockResolvedValue({
      items: [
        rule({
          workspaces: [{ slug: 'buy', name: '구매팀', is_active: false, member_count: 0 }],
          stranded: true,
        }),
        rule({
          id: 'r2',
          key: 'model',
          key_label: '모델',
          workspaces: [
            { slug: 'buy', name: '구매팀', is_active: false, member_count: 0 },
            { slug: 'proc', name: '조달팀', is_active: true, member_count: 9 },
          ],
          stranded: false,
        }),
      ],
      total: 2,
    })
    open()
    expect(await screen.findByText(STRANDED_NOTE)).toBeInTheDocument()
    // 경고는 아무에게도 안 맞는 규칙에만 — 받은 부서를 추가한 규칙에는 안 뜬다.
    expect(screen.getAllByText(STRANDED_NOTE)).toHaveLength(1)
    // 보관은 부서 트리와 같은 배지다 — 글자색으로 직접 칠하던 때는 여기서만 경고색이었다.
    const archived = screen.getAllByText('보관')
    expect(archived).toHaveLength(2)
    for (const one of archived) expect(one.className).toBe(badge)
    expect(screen.getAllByText('구성원 0명')).toHaveLength(2)
    expect(screen.getByText('구성원 9명')).toBeInTheDocument()
    // 무엇을 세나 — 부서 화면의 구성원 수와 다를 수 있다.
    expect(screen.getByText('구성원 9명')).toHaveAttribute('title', COUNT_TITLE)
  })

  it('옛 서버(보관 · 구성원 수를 안 보냄)에는 아무것도 덧붙이지 않는다', async () => {
    viewRestrictionsApi.list.mockResolvedValue({ items: [rule()], total: 1 })
    open()
    expect(await screen.findByText('구매팀')).toBeInTheDocument()
    expect(screen.queryByText(/구성원 \d+명|보관/)).not.toBeInTheDocument()
    expect(screen.queryByText(STRANDED_NOTE)).not.toBeInTheDocument()
  })

  it('창이 부서마다 보관 · 구성원 수를 보이고, 선택한 부서가 모두 보관 · 0명이면 말한다', async () => {
    viewRestrictionsApi.list.mockResolvedValue({ items: [], total: 0, workspace_choices: CHOICES })
    open()
    await userEvent.click(await screen.findByRole('button', { name: /규칙 추가/ }))
    const dialog = await screen.findByRole('dialog')
    const archived = await within(dialog).findByLabelText(/구매팀/)
    expect(within(dialog).getByText('보관').className).toBe(archivedBadgeClass())
    expect(within(dialog).getByText('구성원 0명')).toBeInTheDocument()
    expect(within(dialog).getByText('구성원 9명')).toBeInTheDocument()
    expect(within(dialog).queryByText(IDLE_CHOICE_NOTE)).not.toBeInTheDocument()

    await userEvent.click(archived)
    expect(within(dialog).getByText(IDLE_CHOICE_NOTE)).toBeInTheDocument()
    // 지금 구성원이 있는 부서를 함께 선택하면 그 말은 사라진다.
    await userEvent.click(within(dialog).getByLabelText(/조달팀/))
    expect(within(dialog).queryByText(IDLE_CHOICE_NOTE)).not.toBeInTheDocument()
  })

  it('서버가 창의 셈을 안 보내면(옛 서버) 창은 구성원 수를 안 보인다 — 부서 목록의 수로 메우지 않는다', async () => {
    viewRestrictionsApi.list.mockResolvedValue({ items: [], total: 0 })
    open()
    await userEvent.click(await screen.findByRole('button', { name: /규칙 추가/ }))
    const dialog = await screen.findByRole('dialog')
    await within(dialog).findByLabelText(/구매팀/)
    expect(within(dialog).getByText('보관')).toBeInTheDocument()
    expect(within(dialog).queryByText(/구성원 \d+명/)).not.toBeInTheDocument()
  })
})
