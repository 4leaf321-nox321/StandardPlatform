/**
 * 문서 속 이름(ADR 0122) 화면이 지키는 것.
 *
 * - 문서 아래 「본문에서 찾은 이름」 — 확인 전을 적힌 모양마다 묶고(표기 차이는 한 묶음), 같은
 *   말이 여러 객체에 맞으면 맞는 것을 고르라고 말한다. 「모두 연결」 은 다른 객체가 없는 것만.
 *   정한 것은 접어 두고 「되돌리기」 로 다시 확인 전. 찾을 타입이 없으면 시스템 관리자에게만 안내.
 * - 객체 상세 — 링크와 연결한 이름(「이름」 표시)을 한 목록에, 확인 전은 따로. 둘 다 없으면 안 선다.
 * - 서버 화면 — 바꾼 타입만 저장하고, 선택한 타입에 찾을 이름이 없으면 저장하지 않는다.
 */

import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { DocumentNames as Names, NameLink, TargetsState } from '@/modules/mentions/api'
import { DocumentNames, groupBySurface } from '@/modules/mentions/DocumentNames'
import { MentionTargetsPanel } from '@/modules/mentions/MentionTargetsPanel'
import { ObjectMentions } from '@/modules/mentions/ObjectMentions'

const mentionApi = vi.hoisted(() => ({
  ofObject: vi.fn(),
  ofDocument: vi.fn(),
  scan: vi.fn(),
  decide: vi.fn(),
  targets: vi.fn(),
  saveTargets: vi.fn(),
  scanAll: vi.fn(),
}))
vi.mock('@/modules/mentions/api', async (original) => ({
  ...(await original<typeof import('@/modules/mentions/api')>()),
  mentionApi,
}))
const auth = vi.hoisted(() => ({ user: { is_system_admin: false } }))
vi.mock('@/shared/auth/AuthContext', () => ({ useOptionalAuth: () => auth }))

function ref(id: string, label: string, typeLabel = '부품') {
  return { id, type_slug: 'part', type_label: typeLabel, label, key: label }
}

function row(over: Partial<NameLink> = {}): NameLink {
  return {
    id: 'n1',
    target: ref('p1', 'BT-2041'),
    status: 'open',
    surfaces: ['BT2041'],
    count: 2,
    snippet: '시험 중 BT2041 팽창이 보였다',
    matched: 'key_loose',
    rivals: [],
    decided_by: null,
    decided_at: null,
    can_decide: true,
    ...over,
  }
}

function names(over: Partial<Names> = {}): Names {
  return {
    object_id: 'd1',
    key: 'minutes',
    revision: 3,
    scanned_revision: 3,
    scanned_at: '2026-12-19T01:00:00Z',
    enabled: true,
    can_scan: true,
    rows: [],
    ...over,
  }
}

function showNames() {
  return render(
    <MemoryRouter>
      <DocumentNames objectId="d1" docKey="minutes" revision={3} />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  for (const one of Object.values(mentionApi)) one.mockReset()
  auth.user = { is_system_admin: false }
  mentionApi.decide.mockResolvedValue({ changed: 1 })
})

describe('본문에서 찾은 이름', () => {
  it('표기만 다른 말은 한 묶음이고 같은 말에 맞은 객체가 여럿이면 고르라고 한다', () => {
    const groups = groupBySurface([
      row({ id: 'a', surfaces: ['BT2041'] }),
      row({ id: 'b', surfaces: ['bt-2041'] }),
      row({ id: 'c', surfaces: ['N10'] }),
    ])
    expect(groups.map((one) => one.map((r) => r.id))).toEqual([['a', 'b'], ['c']])
  })

  it('연결 · 아님은 그 줄만 정하고 다시 읽는다', async () => {
    mentionApi.ofDocument.mockResolvedValue(names({ rows: [row()] }))
    showNames()

    expect(await screen.findByText('BT-2041')).toBeInTheDocument()
    expect(screen.getByText('확인 전 1')).toBeInTheDocument()
    expect(screen.getByText(/식별자\(표기 차이\) · 본문에 2번/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: '연결' }))

    expect(mentionApi.decide).toHaveBeenCalledWith([{ id: 'n1', status: 'linked' }])
    await waitFor(() => expect(mentionApi.ofDocument).toHaveBeenCalledTimes(2))
  })

  it('「모두 연결」 은 같은 말에 맞은 다른 객체가 없는 확인 전만 보낸다', async () => {
    mentionApi.ofDocument.mockResolvedValue(
      names({
        rows: [
          row({ id: 'a' }),
          row({ id: 'b', target: ref('p2', 'CX-10'), surfaces: ['CX-10'] }),
          // 「N10」 이 모델과 판매 모델에 — 사람이 문장을 보고 고른다.
          row({
            id: 'c',
            target: ref('m1', 'N10', '모델'),
            surfaces: ['N10'],
            rivals: [ref('s1', 'N10', '판매 모델')],
          }),
          row({
            id: 'd',
            target: ref('s1', 'N10', '판매 모델'),
            surfaces: ['N10'],
            rivals: [ref('m1', 'N10', '모델')],
          }),
          // 정할 수 없는 줄도 뺀다.
          row({ id: 'e', target: ref('p3', 'DX-1'), surfaces: ['DX-1'], can_decide: false }),
        ],
      }),
    )
    showNames()

    expect(await screen.findByText(/같은 말이 객체 2개에 맞습니다/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: '모두 연결 (2)' }))

    expect(mentionApi.decide).toHaveBeenCalledWith([
      { id: 'a', status: 'linked' },
      { id: 'b', status: 'linked' },
    ])
  })

  it('정한 것은 접어 두고 「되돌리기」 는 확인 전으로', async () => {
    mentionApi.ofDocument.mockResolvedValue(
      names({
        rows: [
          row({ status: 'dismissed', decided_by: '김품질', decided_at: '2026-12-18T02:00:00Z' }),
        ],
      }),
    )
    showNames()

    await userEvent.click(await screen.findByRole('button', { name: '정한 것 1' }))
    expect(screen.getByText('아님')).toBeInTheDocument()
    expect(screen.getByText(/김품질/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: '되돌리기' }))

    expect(mentionApi.decide).toHaveBeenCalledWith([{ id: 'n1', status: 'open' }])
  })

  it('찾아 본 판이 지금 판과 다르면 그렇게 말하고, 「지금 찾기」 는 그 문서를 찾는다', async () => {
    mentionApi.ofDocument.mockResolvedValue(names({ scanned_revision: 2 }))
    mentionApi.scan.mockResolvedValue(names())
    showNames()

    expect(
      await screen.findByText(/판 3 은 1분 안에 다시 찾습니다\(찾아 본 판 2\)/),
    ).toBeInTheDocument()
    expect(screen.getByText('찾은 이름이 없습니다.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: '지금 찾기' }))

    expect(mentionApi.scan).toHaveBeenCalledWith('d1', 'minutes')
  })

  it('찾을 타입이 없으면 시스템 관리자에게만 안내한다', async () => {
    mentionApi.ofDocument.mockResolvedValue(names({ enabled: false, can_scan: false }))
    const { container, unmount } = showNames()
    await waitFor(() => expect(mentionApi.ofDocument).toHaveBeenCalled())
    await waitFor(() => expect(container).toBeEmptyDOMElement())
    unmount()

    auth.user = { is_system_admin: true }
    showNames()
    expect(await screen.findByText(/서버 화면의 「문서 속 이름 찾기」/)).toBeInTheDocument()
  })
})

describe('이 객체를 언급한 문서', () => {
  const link = {
    object_id: 'd1',
    type_slug: 'wiki',
    type_label: '위키',
    label: '배터리 팽창 회의록',
    key: 'minutes',
    property_label: '본문',
    via: 'link' as const,
    surfaces: [],
    snippet: '',
    link_id: null,
    status: null,
    can_decide: false,
  }

  it('링크와 연결한 이름을 한 목록에, 확인 전은 따로 보인다', async () => {
    mentionApi.ofObject.mockResolvedValue({
      mentions: [
        link,
        {
          ...link,
          object_id: 'd2',
          label: '시험 보고서',
          via: 'name',
          snippet: 'BT2041 팽창',
          link_id: 'n2',
          status: 'linked',
        },
      ],
      unconfirmed: [
        {
          ...link,
          object_id: 'd3',
          label: '주간 보고',
          via: 'name',
          snippet: 'BT2041 재고',
          link_id: 'n3',
          status: 'open',
          can_decide: true,
        },
      ],
      unconfirmed_total: 4,
      notes: ['확인 전은 앞의 50개만 보입니다 — 나머지는 검토함의 「문서 속 이름」 에서.'],
    })
    render(
      <MemoryRouter>
        <ObjectMentions objectId="p1" />
      </MemoryRouter>,
    )

    const found = await screen.findByRole('region', { name: '이 객체를 언급한 문서' })
    const listed = within(found).getAllByRole('list')[0]
    expect(within(listed).getByText('배터리 팽창 회의록')).toBeInTheDocument()
    expect(within(listed).getByText('시험 보고서')).toBeInTheDocument()
    expect(within(listed).getAllByText('이름')).toHaveLength(1)
    expect(screen.getByText('4')).toBeInTheDocument()
    expect(screen.getByText(/앞의 50개만/)).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: '아님' }))
    expect(mentionApi.decide).toHaveBeenCalledWith([{ id: 'n3', status: 'dismissed' }])
  })

  it('언급도 확인 전도 없으면 안 선다', async () => {
    mentionApi.ofObject.mockResolvedValue({
      mentions: [],
      unconfirmed: [],
      unconfirmed_total: 0,
      notes: [],
    })
    const { container } = render(
      <MemoryRouter>
        <ObjectMentions objectId="p1" />
      </MemoryRouter>,
    )
    await waitFor(() => expect(mentionApi.ofObject).toHaveBeenCalled())
    expect(container).toBeEmptyDOMElement()
  })
})

describe('문서 속 이름 찾기(서버 화면)', () => {
  function state(over: Partial<TargetsState> = {}): TargetsState {
    return {
      types: [
        {
          type_id: 't1',
          slug: 'part',
          label: '부품',
          objects: 1200,
          enabled: true,
          names: ['key', 'label', 'alias'],
          open: 12,
          linked: 30,
          dismissed: 4,
        },
        {
          type_id: 't2',
          slug: 'misc',
          label: '기타',
          objects: 8,
          enabled: false,
          names: ['key', 'label', 'alias'],
          open: 0,
          linked: 0,
          dismissed: 0,
        },
      ],
      documents: 340,
      pending: 0,
      running: null,
      last: {
        id: 'j1',
        status: 'done',
        full: true,
        created_at: '2026-12-19T00:00:00Z',
        finished_at: '2026-12-19T00:01:00Z',
        result: { documents: 340, found: 46, left: 0 },
        error: null,
      },
      ...over,
    }
  }

  function showTargets() {
    return render(
      <MemoryRouter>
        <MentionTargetsPanel />
      </MemoryRouter>,
    )
  }

  it('바꾼 타입만 저장한다 — 흔한 말이 이름인 타입은 식별자만', async () => {
    mentionApi.targets.mockResolvedValue(state())
    mentionApi.saveTargets.mockResolvedValue(state())
    showTargets()

    expect(await screen.findByText(/문서 340편 · 찾은 이름 46/)).toBeInTheDocument()
    const save = screen.getByRole('button', { name: '저장' })
    expect(save).toBeDisabled()

    await userEvent.click(screen.getByRole('checkbox', { name: '기타 선택' }))
    await userEvent.click(screen.getByRole('checkbox', { name: '기타 이름' }))
    await userEvent.click(screen.getByRole('checkbox', { name: '기타 별칭' }))
    await userEvent.click(save)

    expect(mentionApi.saveTargets).toHaveBeenCalledWith([
      { type_slug: 'misc', enabled: true, names: ['key'] },
    ])
  })

  it('선택한 타입에 찾을 이름이 하나도 없으면 저장하지 않는다', async () => {
    mentionApi.targets.mockResolvedValue(state())
    showTargets()

    for (const kind of ['식별자', '이름', '별칭'])
      await userEvent.click(await screen.findByRole('checkbox', { name: `부품 ${kind}` }))

    expect(screen.getByText(/찾을 이름\(식별자 · 이름 · 별칭\)을 하나 이상/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '저장' })).toBeDisabled()
  })

  it('「지금 전부 찾기」 는 작업을 넣고 찾는 동안은 단추를 막는다', async () => {
    mentionApi.targets.mockResolvedValueOnce(state()).mockResolvedValue(
      state({
        running: {
          id: 'j2',
          status: 'running',
          full: true,
          created_at: '2026-12-19T02:00:00Z',
          finished_at: null,
          result: null,
          error: null,
        },
      }),
    )
    mentionApi.scanAll.mockResolvedValue({ job: { id: 'j2' }, queued: true })
    showTargets()

    await userEvent.click(await screen.findByRole('button', { name: '지금 전부 찾기' }))

    expect(mentionApi.scanAll).toHaveBeenCalled()
    expect(await screen.findByText(/찾는 중입니다/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '지금 전부 찾기' })).toBeDisabled()
  })
})
