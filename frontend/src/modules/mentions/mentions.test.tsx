/**
 * 문서 속 이름(ADR 0122) 화면이 지키는 것.
 *
 * - 문서 아래 「본문에서 찾은 이름」 — 확인 전을 적힌 모양마다 묶고(표기 차이는 한 묶음), 같은
 *   말이 여러 객체에 맞으면 맞는 것을 고르라고 말한다. 「모두 연결」 은 다른 객체가 없는 것만.
 *   정한 것은 접어 두고 「되돌리기」 로 다시 확인 전. 찾을 타입이 없으면 시스템 관리자에게만 안내.
 *   「지금 찾기」 는 작업을 넣고 끝나기를 기다렸다가 다시 읽는다(실패하면 그 까닭을). 기다리는
 *   동안 막는 것은 「지금 찾기」 하나이고, 오래 대기 중이면 워커가 죽었다고 단정하지 않는다. 정하기가
 *   실패해도 다시 읽는다 — 그 사이 지워진 줄로 「모두 연결」 이 계속 막히지 않게. 확인 전이 한
 *   문서의 상한에 닿았으면 서버의 안내를 표시한다.
 * - 객체 상세 — 링크와 연결한 이름(「이름」 표시)을 한 목록에, 확인 전은 따로. 둘 다 없으면 안 선다.
 *   언급한 문서가 한 쪽을 넘으면 쪽을 넘긴다. 정하기가 실패해도 다시 읽는다.
 * - 온톨로지 › 찾기 설정 — 바꾼 타입만 저장하고, 선택한 타입에 찾을 이름이 없으면 저장하지 않는다.
 */

import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { JobStalledError, STUCK_MS } from '@/modules/jobs/api'
import type { Job } from '@/modules/jobs/api'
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
const jobsApi = vi.hoisted(() => ({ waitFor: vi.fn() }))
vi.mock('@/modules/jobs/api', async (original) => ({
  ...(await original<typeof import('@/modules/jobs/api')>()),
  jobsApi,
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
    notes: [],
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
  jobsApi.waitFor.mockReset()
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

  const scanJob = {
    id: 'j9',
    status: 'queued',
    full: false,
    created_at: '2026-12-19T03:00:00Z',
    finished_at: null,
    result: null,
    error: null,
  }

  it('「지금 찾기」 는 작업을 넣고 끝나기를 기다렸다가 다시 읽는다', async () => {
    mentionApi.ofDocument.mockResolvedValue(names())
    mentionApi.scan.mockResolvedValue({ ...names(), job: scanJob })
    let finish: (job: unknown) => void = () => {}
    jobsApi.waitFor.mockReturnValue(
      new Promise((resolve) => {
        finish = resolve
      }),
    )
    showNames()

    await userEvent.click(await screen.findByRole('button', { name: '지금 찾기' }))
    expect(await screen.findByText(/찾는 중입니다/)).toBeInTheDocument()
    expect(jobsApi.waitFor.mock.calls[0][0]).toBe('j9')
    expect(screen.getByRole('button', { name: '지금 찾기' })).toBeDisabled()
    // 끝나기 전에는 다시 읽지 않는다 — 서버는 요청 안에서 찾지 않는다.
    expect(mentionApi.ofDocument).toHaveBeenCalledTimes(1)

    finish({ ...scanJob, status: 'done' })
    await waitFor(() => expect(mentionApi.ofDocument).toHaveBeenCalledTimes(2))
    expect(screen.queryByText(/찾는 중입니다/)).not.toBeInTheDocument()
  })

  it('「지금 찾기」 의 작업이 실패하면 그 까닭을 보인다', async () => {
    mentionApi.ofDocument.mockResolvedValue(names())
    mentionApi.scan.mockResolvedValue({ ...names(), job: scanJob })
    jobsApi.waitFor.mockResolvedValue({
      ...scanJob,
      status: 'failed',
      error: '본문을 읽지 못했습니다',
    })
    showNames()

    await userEvent.click(await screen.findByRole('button', { name: '지금 찾기' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('본문을 읽지 못했습니다')
    // 실패해도 다시 읽는다 — 까닭은 그대로 남는다.
    await waitFor(() => expect(mentionApi.ofDocument).toHaveBeenCalledTimes(2))
    expect(screen.getByRole('alert')).toHaveTextContent('본문을 읽지 못했습니다')
  })

  it('「지금 찾기」 를 기다리는 동안에도 「연결」 · 「아님」 은 정할 수 있다', async () => {
    mentionApi.ofDocument.mockResolvedValue(names({ rows: [row()] }))
    mentionApi.scan.mockResolvedValue({ ...names({ rows: [row()] }), job: scanJob })
    jobsApi.waitFor.mockReturnValue(new Promise(() => {}))
    showNames()

    await userEvent.click(await screen.findByRole('button', { name: '지금 찾기' }))
    expect(await screen.findByText(/찾는 중입니다/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '지금 찾기' })).toBeDisabled()
    // 기다리는 것은 「지금 찾기」 하나 — 전에는 작업이 끝날 때까지(최대 2분) 정하기도 막혔다.
    expect(screen.getByRole('button', { name: '연결' })).toBeEnabled()
    await userEvent.click(screen.getByRole('button', { name: '아님' }))
    expect(mentionApi.decide).toHaveBeenCalledWith([{ id: 'n1', status: 'dismissed' }])
  })

  it('「지금 찾기」 의 작업이 오래 대기 중이면 워커가 죽었다고 단정하지 않는다', async () => {
    mentionApi.ofDocument.mockResolvedValue(names())
    mentionApi.scan.mockResolvedValue({ ...names(), job: scanJob })
    let clock = 1_000_000
    const now = vi.spyOn(Date, 'now').mockImplementation(() => clock)
    jobsApi.waitFor.mockImplementation(
      async (_id: string, onTick?: (job: unknown) => void): Promise<unknown> => {
        // 15초 넘게 대기 — 워커가 다른 긴 작업을 실행하는 중일 수도 있다.
        clock += STUCK_MS + 1
        onTick?.(scanJob)
        return new Promise(() => {})
      },
    )
    try {
      showNames()
      await userEvent.click(await screen.findByRole('button', { name: '지금 찾기' }))
      expect(
        await screen.findByText(
          /찾는 작업이 대기 중입니다 — 작업 워커가 다른 작업을 실행하는 중이거나/,
        ),
      ).toBeInTheDocument()
    } finally {
      now.mockRestore()
    }
  })

  it('「지금 찾기」 가 2분 넘게 대기면 기다리기를 그만두고 오류가 아니라 대기 중이라고 말한다', async () => {
    mentionApi.ofDocument.mockResolvedValue(names())
    mentionApi.scan.mockResolvedValue({ ...names(), job: scanJob })
    jobsApi.waitFor.mockRejectedValue(new JobStalledError(scanJob as unknown as Job))
    showNames()

    await userEvent.click(await screen.findByRole('button', { name: '지금 찾기' }))
    expect(await screen.findByText(/작업은 대기열에 남아 차례가 되면 찾습니다/)).toBeInTheDocument()
    expect(screen.getByText(/작업 워커가 다른 작업을 실행하는 중이거나/)).toBeInTheDocument()
    // 워커가 살아 있고 바쁠 뿐일 수 있다 — 「돌지 않는 것 같습니다」 를 오류로 세우지 않는다.
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.queryByText(/워커가 돌지 않는 것 같습니다/)).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '지금 찾기' })).toBeEnabled()
    await waitFor(() => expect(mentionApi.ofDocument).toHaveBeenCalledTimes(2))
  })

  it('확인 전이 한 문서의 상한에 닿았으면 서버의 안내를 표시한다', async () => {
    const note =
      '「확인 전」 은 한 문서에서 소유 부서 · 타입이 같은 객체마다 처음 나온 이름부터 500개까지입니다 — 정한 뒤 다시 찾으면 다음 이름이 「확인 전」 으로 섭니다.'
    mentionApi.ofDocument.mockResolvedValue(names({ rows: [row()], notes: [note] }))
    showNames()

    expect(await screen.findByText(note)).toBeInTheDocument()
  })

  it('정하기가 실패해도 다시 읽는다 — 그 사이 지워진 줄로 「모두 연결」 이 계속 막히지 않게', async () => {
    const kept = [row({ id: 'a' }), row({ id: 'c', target: ref('p3', 'DX-1'), surfaces: ['DX-1'] })]
    // 문서를 고친 뒤 워커가 다시 찾으며 지운 확인 전 — 화면은 아직 앞 판의 목록이다.
    const gone = row({ id: 'b', target: ref('p2', 'CX-10'), surfaces: ['CX-10'] })
    mentionApi.ofDocument
      .mockResolvedValueOnce(names({ rows: [kept[0], gone, kept[1]] }))
      .mockResolvedValue(names({ rows: kept }))
    mentionApi.decide
      .mockRejectedValueOnce(
        new Error('그 이름을 찾을 수 없습니다 — 본문에서 지워졌거나 문서가 삭제됐습니다.'),
      )
      .mockResolvedValue({ changed: 2 })
    showNames()

    await userEvent.click(await screen.findByRole('button', { name: '모두 연결 (3)' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('그 이름을 찾을 수 없습니다')
    // 다시 읽어 지워진 줄이 빠졌다 — 다시 누르면 남은 줄만 보낸다.
    await userEvent.click(await screen.findByRole('button', { name: '모두 연결 (2)' }))
    expect(mentionApi.decide).toHaveBeenLastCalledWith([
      { id: 'a', status: 'linked' },
      { id: 'c', status: 'linked' },
    ])
  })

  it('찾을 타입이 없으면 시스템 관리자에게만 안내한다', async () => {
    mentionApi.ofDocument.mockResolvedValue(names({ enabled: false, can_scan: false }))
    const { container, unmount } = showNames()
    await waitFor(() => expect(mentionApi.ofDocument).toHaveBeenCalled())
    await waitFor(() => expect(container).toBeEmptyDOMElement())
    unmount()

    auth.user = { is_system_admin: true }
    showNames()
    // 옮긴 자리로 곧바로 간다(ADR 0125) — 「서버 화면」 이라고 하면 이제 거기 없다.
    expect(await screen.findByRole('link', { name: '온톨로지 › 찾기 설정' })).toHaveAttribute(
      'href',
      '/admin/ontology/search#mentions',
    )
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
      mentions_total: 2,
      offset: 0,
      limit: 100,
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
      mentions_total: 0,
      offset: 0,
      limit: 100,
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

  it('언급한 문서가 한 쪽을 넘으면 쪽을 넘긴다 — 수는 전체를 말한다', async () => {
    mentionApi.ofObject.mockResolvedValue({
      mentions: [link],
      mentions_total: 120,
      offset: 0,
      limit: 100,
      unconfirmed: [],
      unconfirmed_total: 0,
      notes: [],
    })
    render(
      <MemoryRouter>
        <ObjectMentions objectId="p1" />
      </MemoryRouter>,
    )

    expect(await screen.findByText('120')).toBeInTheDocument()
    expect(screen.getByText(/120건 중 1–100/)).toBeInTheDocument()
    expect(mentionApi.ofObject).toHaveBeenLastCalledWith('p1', 0)
    await userEvent.click(screen.getByRole('button', { name: /다음/ }))
    await waitFor(() => expect(mentionApi.ofObject).toHaveBeenLastCalledWith('p1', 100))
  })

  it('보던 쪽을 다시 읽는 사이 전체가 줄면 마지막 쪽으로 — 빈 목록에 갇히지 않는다', async () => {
    const page = (offset: number, total: number) => ({
      mentions: offset < total ? [link] : [],
      mentions_total: total,
      offset,
      limit: 100,
      unconfirmed: [],
      unconfirmed_total: 0,
      notes: [],
    })
    mentionApi.ofObject.mockImplementation((_id: string, offset = 0) =>
      Promise.resolve(page(offset, 150)),
    )
    const shown = (reloadKey: number) => (
      <MemoryRouter>
        <ObjectMentions objectId="p1" reloadKey={reloadKey} />
      </MemoryRouter>
    )
    const { rerender } = render(shown(1))
    await userEvent.click(await screen.findByRole('button', { name: /다음/ }))
    expect(await screen.findByText(/150건 중 101–150/)).toBeInTheDocument()

    // 그사이 언급이 80건으로 줄었다 — 2쪽(offset 100)을 다시 읽으면 빈 쪽이 온다.
    mentionApi.ofObject.mockImplementation((_id: string, offset = 0) =>
      Promise.resolve(page(offset, 80)),
    )
    rerender(shown(2))
    await waitFor(() => expect(mentionApi.ofObject).toHaveBeenLastCalledWith('p1', 0))
    expect(await screen.findByText('배터리 팽창 회의록')).toBeInTheDocument()
    expect(screen.getByText('80')).toBeInTheDocument()
  })

  it('정하기가 실패해도 다시 읽는다', async () => {
    mentionApi.ofObject.mockResolvedValue({
      mentions: [],
      mentions_total: 0,
      offset: 0,
      limit: 100,
      unconfirmed: [{ ...link, via: 'name', link_id: 'n3', status: 'open', can_decide: true }],
      unconfirmed_total: 1,
      notes: [],
    })
    mentionApi.decide.mockRejectedValueOnce(new Error('그 이름을 찾을 수 없습니다'))
    render(
      <MemoryRouter>
        <ObjectMentions objectId="p1" />
      </MemoryRouter>,
    )

    await userEvent.click(await screen.findByRole('button', { name: '연결' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('그 이름을 찾을 수 없습니다')
    await waitFor(() => expect(mentionApi.ofObject).toHaveBeenCalledTimes(2))
  })
})

describe('문서 속 이름 찾기(온톨로지 › 찾기 설정)', () => {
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
