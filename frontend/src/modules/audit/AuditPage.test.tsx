/**
 * 변경 이력 — 기록이 십만 줄을 넘어도 **찾을 수 있어야** 한다(ADR 0125).
 *
 * 지키는 것: 조건이 주소에 있고(다른 화면의 링크 · 뒤로 가기), 조건을 바꾸면 첫 쪽부터이고, 일의
 * 이름이 코드가 아니라 말이고, 긴 내용이 「자세히」 에 전 · 후로 펴지고, 꼴이 다른 기록 하나에 화면이
 * 죽지 않는다(홈 게시의 `split: null`, 2026-10-08).
 */

import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const client = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('@/shared/api/client', () => ({ api: client }))

import AuditPage from '@/modules/audit/AuditPage'

function entry(id: string, action: string, changes: Record<string, unknown>, over = {}) {
  return {
    id,
    action,
    action_label: action,
    actor_label: '관리자',
    actor_client: null,
    actor_token: null,
    target_table: 'metric_defs',
    target_id: null,
    target_label: `대상 ${id}`,
    changes,
    reason: null,
    request_id: null,
    created_at: '2026-10-08T09:00:00+09:00',
    hidden_properties: [],
    ...over,
  }
}

const GROUPS = [
  {
    key: 'object',
    label: '객체',
    actions: [
      { action: 'object.create', label: '객체 생성' },
      { action: 'object.update', label: '객체 수정' },
    ],
  },
  {
    key: 'exchange',
    label: '가져오기 · 연동',
    actions: [{ action: 'core.pull', label: '코어 조회' }],
  },
]

let items: ReturnType<typeof entry>[] = []
let total = 0

/** 목록을 부른 주소들 — 묻는 조건이 서버로 그대로 갔는가. */
function asked(): URLSearchParams[] {
  return client.get.mock.calls
    .map(([path]) => String(path))
    .filter((path) => path.startsWith('/audit/entries?'))
    .map((path) => new URLSearchParams(path.split('?')[1]))
}

function Where() {
  const { pathname, search } = useLocation()
  return <output aria-label="지금 주소">{pathname + search}</output>
}

function mount(url = '/audit') {
  render(
    <MemoryRouter initialEntries={[url]}>
      <AuditPage />
      <Where />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  items = [entry('a', 'object.update', {})]
  total = 1
  client.get.mockImplementation(async (path: string) => {
    if (path === '/audit/actions') return GROUPS
    const params = new URLSearchParams(path.split('?')[1])
    return { items, total, limit: 50, offset: Number(params.get('offset')) }
  })
})

describe('변경 이력', () => {
  it('꼴이 다른 기록과 null 값도 그린다', async () => {
    items = [
      entry('a', 'metric.home', { on_home: true, split: null, home_order: 2 }),
      entry('b', 'object.update', { label: { before: '가', after: '나' } }),
      entry('c', 'object.years', { years: [2025, 2026] }),
    ]
    total = 3
    mount()
    expect(await screen.findByText('on_home: 예, split: —, home_order: 2')).toBeInTheDocument()
    expect(screen.getByText('이름: 가 → 나')).toBeInTheDocument()
    expect(screen.getByText('years: [2025,2026]')).toBeInTheDocument()
  })

  it('한 일은 이름으로, 코드 · 전 · 후 · 요청 ID 는 「자세히」 에', async () => {
    items = [
      entry(
        'a',
        'object.update',
        {
          properties: {
            before: { severity: '중', model: 'm1' },
            after: { severity: '상', model: 'm1' },
          },
        },
        {
          action_label: '객체 수정',
          reason: '재검토',
          request_id: 'req-77',
          hidden_properties: ['cost'],
        },
      ),
    ]
    mount()
    expect(await screen.findByText('객체 수정')).toBeInTheDocument()
    expect(screen.queryByText('req-77')).toBeNull()

    const more = screen.getByRole('button', { name: '자세히' })
    expect(more).toHaveAttribute('aria-expanded', 'false')
    await userEvent.click(more)
    expect(more).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText('req-77')).toBeInTheDocument()
    expect(screen.getByText('object.update')).toBeInTheDocument()
    // 달라진 칸 하나만 — 그대로인 model 까지 늘어놓으면 무엇이 바뀌었는지 사람이 견줘야 한다.
    const line = screen.getByText('속성 › severity').closest('tr') as HTMLElement
    expect(within(line).getByText('중')).toBeInTheDocument()
    expect(within(line).getByText('상')).toBeInTheDocument()
    expect(screen.queryByText(/속성 › model/)).toBeNull()
    // 가린 칸은 「안 바뀌었다」 가 아니라 「볼 수 없다」 다.
    expect(screen.getByText(/볼 수 없는 칸 1개 — cost/)).toBeInTheDocument()

    await userEvent.click(more)
    expect(screen.queryByText('req-77')).toBeNull()
  })

  it('전 · 후가 없는 기록의 머리글은 「값」 이다 — 새로 추가한 값이 「전」 아래에 놓이면 옛 값으로 읽힌다', async () => {
    items = [entry('a', 'data_rule.create', { severity: 'warning', via: 'screen' })]
    mount()
    await userEvent.click(await screen.findByRole('button', { name: '자세히' }))
    expect(screen.getByRole('columnheader', { name: '값' })).toBeInTheDocument()
    expect(screen.queryByRole('columnheader', { name: '전' })).toBeNull()
    const line = screen.getByText('severity').closest('tr') as HTMLElement
    expect(within(line).getByText('warning')).toBeInTheDocument()
  })

  it('다른 화면의 링크가 싣고 온 조건으로 연다', async () => {
    mount('/audit?action=core.pull')
    await waitFor(() => expect(asked().at(-1)?.get('action')).toBe('core.pull'))
    // 이름이 오면 고르개도 코드가 아니라 그 이름을 보인다.
    expect(await screen.findByRole('combobox', { name: '한 일' })).toHaveTextContent('코어 조회')
  })

  it('그 일의 기록이 아직 없어 고를 것에 없어도 무엇으로 걸렀는지 보인다', async () => {
    items = []
    total = 0
    mount('/audit?action=extension.toggle')
    expect(await screen.findByText('조건에 맞는 기록이 없습니다')).toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: '한 일' })).toHaveTextContent('extension.toggle')
  })

  it('묶음 전부 · 일 하나를 고르고, 해제하면 전체로 돌아온다', async () => {
    mount()
    const picker = await screen.findByRole('combobox', { name: '한 일' })
    await userEvent.click(picker)
    await userEvent.click(await screen.findByRole('button', { name: /객체 전부/ }))
    await waitFor(() => expect(asked().at(-1)?.get('group')).toBe('object'))
    expect(asked().at(-1)?.get('action')).toBeNull()
    expect(screen.getByLabelText('지금 주소')).toHaveTextContent('/audit?group=object')

    await userEvent.click(screen.getByRole('combobox', { name: '한 일' }))
    // 일이 하나뿐인 묶음에는 「전부」 를 두지 않는다 — 그 하나와 같은 말이다.
    expect(screen.queryByRole('button', { name: /가져오기 · 연동 전부/ })).toBeNull()
    await userEvent.click(await screen.findByRole('button', { name: /코어 조회/ }))
    await waitFor(() => expect(asked().at(-1)?.get('action')).toBe('core.pull'))
    expect(asked().at(-1)?.get('group')).toBeNull()

    await userEvent.click(screen.getByRole('button', { name: '조건 해제' }))
    await waitFor(() => expect(screen.getByLabelText('지금 주소')).toHaveTextContent(/^\/audit$/))
    expect(screen.queryByRole('button', { name: '조건 해제' })).toBeNull()
  })

  it('누가 · 기간은 「검색」 에서 함께 걸리고, 보던 쪽이 아니라 첫 쪽부터다', async () => {
    total = 120
    mount('/audit?action=object.update')
    await userEvent.click(await screen.findByRole('button', { name: /다음/ }))
    await waitFor(() => expect(asked().at(-1)?.get('offset')).toBe('50'))

    const before = asked().length
    await userEvent.type(screen.getByLabelText('누가'), ' 구성 ')
    await userEvent.type(screen.getByLabelText('시작 날짜'), '2026-12-01')
    await userEvent.type(screen.getByLabelText('끝 날짜'), '2026-12-19')
    // 글자마다 부르지 않는다 — 14만 줄을 세는 요청이다.
    expect(asked()).toHaveLength(before)

    await userEvent.click(screen.getByRole('button', { name: '검색' }))
    await waitFor(() => expect(asked().length).toBeGreaterThan(before))
    expect(Object.fromEntries(asked().at(-1) ?? [])).toEqual({
      limit: '50',
      offset: '0',
      action: 'object.update',
      actor: '구성',
      since: '2026-12-01',
      until: '2026-12-19',
    })
  })

  it('적다 만 이름은 일을 고를 때 함께 걸린다 — 고르는 순간 사라지지 않는다', async () => {
    mount()
    await userEvent.type(await screen.findByLabelText('누가'), '구성')
    await userEvent.click(screen.getByRole('combobox', { name: '한 일' }))
    await userEvent.click(await screen.findByRole('button', { name: /객체 수정/ }))
    await waitFor(() => expect(asked().at(-1)?.get('actor')).toBe('구성'))
    expect(asked().at(-1)?.get('action')).toBe('object.update')
  })

  it('날짜로 못 읽는 주소는 없는 조건으로 보고, 거꾸로 된 기간은 그렇다고 말한다', async () => {
    items = []
    total = 0
    mount('/audit?since=어제&until=2026-12-01')
    await waitFor(() => expect(asked()).not.toHaveLength(0))
    expect(asked().at(-1)?.get('since')).toBeNull()
    expect(asked().at(-1)?.get('until')).toBe('2026-12-01')
    expect(await screen.findByText(/기간을 넓히거나/)).toBeInTheDocument()

    await userEvent.type(screen.getByLabelText('시작 날짜'), '2026-12-05')
    await userEvent.click(screen.getByRole('button', { name: '검색' }))
    expect(await screen.findByText('시작 날짜가 끝 날짜보다 뒤입니다.')).toBeInTheDocument()
  })
})
