/**
 * 열람 제한(ADR 0112) — **정한 부서만 보는 것.**
 *
 * 지키는 것: 규칙마다 타입 · 가리는 것 · 볼 수 있는 부서 · 까닭을 보이는가, 추가 창이 종류에 맞는
 * 칸만 고르게 하는가(값 규칙은 글 · 고르기 · 예/아니요, 칸 규칙은 이름에 쓰이는 칸을 못 고름),
 * 고르기 칸의 값은 고르게 하는가(오타 값은 아무것도 안 가린다), 수정은 종류 · 타입 · 칸을 못 바꾸는가,
 * 삭제가 확인을 거치는가, 원 표를 비추는 타입은 빠지는가.
 */

import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import OntologyRestrictionsPage, { nameKeys } from '@/modules/ontology/OntologyRestrictionsPage'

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

function property(key: string, label: string, data_type: string, over = {}) {
  return { key, label, data_type, enum_options: null, unit: '', ...over }
}

const part = {
  slug: 'part',
  label: '부품',
  kind_class: 'reference',
  title_template: '{model}',
  label_prefix: '',
  revision_key: '',
  properties: [
    property('model', '모델', 'text'),
    property('price', '단가', 'number'),
    property('level', '보안등급', 'enum', { enum_options: ['공개', '대외비'] }),
    property('vendor', '공급사', 'object_ref'),
  ],
}
const users = { slug: 'user', label: '사용자', kind_class: 'system', properties: [] }

vi.mock('@/modules/ontology/OntologyLayout', () => ({
  useOntology: () => ({ schema: { types: [part, users] }, reload: vi.fn(), setError: vi.fn() }),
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
    note: '구매 계약 단가',
    applies_to_me: false,
    created_by_label: '관리자',
    created_at: '2026-12-06T01:00:00Z',
    updated_at: '2026-12-06T01:00:00Z',
    ...over,
  }
}

function open() {
  render(
    <MemoryRouter>
      <OntologyRestrictionsPage />
    </MemoryRouter>,
  )
}

describe('열람 제한', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    workspaceApi.list.mockResolvedValue([
      { slug: 'buy', name: '구매팀' },
      { slug: 'sec', name: '보안팀' },
    ])
  })

  it('규칙마다 타입 · 가리는 것 · 볼 수 있는 부서 · 까닭을 보인다', async () => {
    viewRestrictionsApi.list.mockResolvedValue({
      items: [
        rule(),
        rule({
          id: 'r2',
          kind: 'row',
          kind_label: '값이 맞는 객체',
          key: 'level',
          key_label: '보안등급',
          values: ['대외비'],
          workspaces: [{ slug: null, name: '(삭제된 부서)' }],
          note: '',
        }),
      ],
      total: 2,
    })
    open()
    expect(await screen.findByText('칸 「단가」 의 값')).toBeInTheDocument()
    expect(screen.getByText('구매 계약 단가')).toBeInTheDocument()
    expect(screen.getByText('「보안등급」 이(가) 대외비 인 객체')).toBeInTheDocument()
    expect(screen.getByText('(삭제된 부서)')).toBeInTheDocument()
    // 원 표를 비추는 타입은 거르기에도 없다.
    const filter = screen.getByLabelText('타입')
    expect(within(filter).queryByText('사용자')).not.toBeInTheDocument()
  })

  it('칸 규칙은 이름에 쓰이는 칸과 참조 칸을 못 고르고, 고른 부서로 추가한다', async () => {
    viewRestrictionsApi.list.mockResolvedValue({ items: [], total: 0 })
    viewRestrictionsApi.create.mockResolvedValue(rule())
    open()
    expect(await screen.findByText('열람 제한이 없습니다')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /규칙 추가/ }))
    const dialog = await screen.findByRole('dialog')
    await userEvent.selectOptions(within(dialog).getByLabelText('타입'), 'part')
    await userEvent.selectOptions(within(dialog).getByLabelText('가리는 것'), 'field')
    const key = within(dialog).getByLabelText('칸')
    expect(within(key).getByRole('option', { name: /모델.*이름에 쓰이는 칸/ })).toBeDisabled()
    expect(within(key).queryByRole('option', { name: /공급사/ })).not.toBeInTheDocument()
    await userEvent.selectOptions(key, 'price')
    const add = within(dialog).getByRole('button', { name: '추가' })
    expect(add).toBeDisabled()
    await userEvent.click(await within(dialog).findByLabelText(/구매팀/))
    await userEvent.type(within(dialog).getByLabelText('까닭'), '계약 단가')
    await userEvent.click(add)
    await waitFor(() =>
      expect(viewRestrictionsApi.create).toHaveBeenCalledWith({
        type_slug: 'part',
        kind: 'field',
        key: 'price',
        values: [],
        workspaces: ['buy'],
        note: '계약 단가',
      }),
    )
  })

  it('값 규칙은 고르기 칸의 값을 고르게 한다', async () => {
    viewRestrictionsApi.list.mockResolvedValue({ items: [], total: 0 })
    viewRestrictionsApi.create.mockResolvedValue(rule())
    open()
    await userEvent.click(await screen.findByRole('button', { name: /규칙 추가/ }))
    const dialog = await screen.findByRole('dialog')
    await userEvent.selectOptions(within(dialog).getByLabelText('타입'), 'part')
    await userEvent.selectOptions(within(dialog).getByLabelText('가리는 것'), 'row')
    const key = within(dialog).getByLabelText('칸')
    // 숫자 칸은 값 규칙으로 견주지 않는다.
    expect(within(key).queryByRole('option', { name: /단가/ })).not.toBeInTheDocument()
    await userEvent.selectOptions(key, 'level')
    await userEvent.click(within(dialog).getByLabelText('대외비'))
    await userEvent.click(await within(dialog).findByLabelText(/보안팀/))
    await userEvent.click(within(dialog).getByRole('button', { name: '추가' }))
    await waitFor(() =>
      expect(viewRestrictionsApi.create).toHaveBeenCalledWith(
        expect.objectContaining({
          kind: 'row',
          key: 'level',
          values: ['대외비'],
          workspaces: ['sec'],
        }),
      ),
    )
  })

  it('수정은 부서 · 까닭만 바꾸고, 삭제는 확인을 거친다', async () => {
    viewRestrictionsApi.list.mockResolvedValue({ items: [rule()], total: 1 })
    viewRestrictionsApi.update.mockResolvedValue(rule())
    viewRestrictionsApi.remove.mockResolvedValue(undefined)
    open()
    await userEvent.click(await screen.findByRole('button', { name: '수정' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByLabelText('타입')).toBeDisabled()
    expect(within(dialog).getByLabelText('가리는 것')).toBeDisabled()
    expect(within(dialog).getByLabelText('칸')).toBeDisabled()
    await userEvent.click(await within(dialog).findByLabelText(/보안팀/))
    await userEvent.click(within(dialog).getByRole('button', { name: '저장' }))
    await waitFor(() =>
      expect(viewRestrictionsApi.update).toHaveBeenCalledWith('r1', {
        workspaces: ['buy', 'sec'],
        note: '구매 계약 단가',
      }),
    )

    await userEvent.click(screen.getByRole('button', { name: '삭제' }))
    expect(viewRestrictionsApi.remove).not.toHaveBeenCalled()
    const confirm = await screen.findByRole('dialog')
    expect(within(confirm).getByText(/모든 사람에게 다시 보입니다/)).toBeInTheDocument()
    await userEvent.click(within(confirm).getByRole('button', { name: '삭제' }))
    await waitFor(() => expect(viewRestrictionsApi.remove).toHaveBeenCalledWith('r1'))
  })

  it('이름에 쓰이는 칸 — 이름 틀 · 앞머리 · 개정 칸', () => {
    expect(
      nameKeys({
        ...part,
        title_template: '{model} {serial}',
        label_prefix: 'properties.no',
        revision_key: 'rev',
      } as unknown as Parameters<typeof nameKeys>[0]),
    ).toEqual(new Set(['model', 'serial', 'no', 'rev']))
  })
})
