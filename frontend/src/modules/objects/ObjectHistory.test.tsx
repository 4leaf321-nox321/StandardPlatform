/**
 * 변경 이력이 지키는 것 — **칸별로 전→후를 말하고, 그 시점 값을 나란히 놓고, 복원은
 * 서버의 말을 창 안에 그대로 띄운다.**
 */

import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { HistoryEntry, HistoryPage } from '@/modules/objects/api'
import type { PropertyDef } from '@/modules/ontology/api'
import { ApiError } from '@/shared/api/client'

const objectApi = vi.hoisted(() => ({
  history: vi.fn(),
  restore: vi.fn(),
  bulkEditUndo: vi.fn(),
}))
vi.mock('@/modules/objects/api', () => ({ objectApi }))

const DEFS = [
  { key: 'weight', label: '무게', data_type: 'number', multi: false, unit: 'kg', decimals: null },
  { key: 'material', label: '재질', data_type: 'enum', multi: false, unit: '' },
] as PropertyDef[]

const ENTRIES: HistoryEntry[] = [
  {
    id: 'e2',
    at: '2026-08-01T10:00:00+09:00',
    actor_label: '박',
    action: 'object.update',
    reason: null,
    kind: 'object',
    changes: {
      'properties.weight': { before: 1.2, after: 0.8 },
      'properties.material': { before: '스틸', after: '알루미늄' },
    },
    relation: null,
    snapshot: {
      key: 'P-1',
      label: '볼트',
      status: 'active',
      properties: { weight: 0.8, material: '알루미늄' },
    },
  },
  {
    id: 'r1',
    at: '2026-06-01T10:00:00+09:00',
    actor_label: '김',
    action: 'object.relation.add',
    reason: null,
    kind: 'relation',
    changes: {},
    relation: { relation: 'supplied_by', outgoing: true, other_id: 'acme', other_label: 'ACME' },
    snapshot: null,
  },
  {
    id: 'e1',
    at: '2026-05-10T10:00:00+09:00',
    actor_label: '이',
    action: 'object.update',
    reason: null,
    kind: 'object',
    changes: { 'properties.weight': { before: 1, after: 1.2 } },
    relation: null,
    snapshot: {
      key: 'P-1',
      label: '볼트',
      status: 'active',
      properties: { weight: 1.2, material: '스틸' },
    },
  },
]

const CURRENT = {
  key: 'P-1',
  label: '볼트',
  status: 'active',
  properties: { weight: 0.8, material: '알루미늄' },
}

/** 서버의 쪽 봉투 — 이력은 쪽으로 온다(2026-12-19 점검 L3). */
function page(items: unknown[], extra: Partial<HistoryPage> = {}): HistoryPage {
  const entries = items as HistoryEntry[]
  const object = entries.filter((one) => one.kind === 'object').length
  return {
    items: entries,
    total: entries.length,
    counts: { object, relation: entries.length - object },
    limit: 50,
    next_before: null,
    ...extra,
  }
}

async function mount(canEdit = true) {
  const { ObjectHistory } = await import('@/modules/objects/ObjectHistory')
  const onRestored = vi.fn()
  render(
    <ObjectHistory
      typeSlug="part"
      objectId="bolt"
      defs={DEFS}
      current={CURRENT}
      refLabels={{}}
      canEdit={canEdit}
      baseUpdatedAt="2026-08-01T10:00:00.123456+09:00"
      onRestored={onRestored}
      reloadKey={1}
    />,
  )
  return onRestored
}

describe('변경 이력', () => {
  beforeEach(() => vi.clearAllMocks())

  it('칸별로 전→후를 적고, 관계 기록은 방향과 상대를 적는다', async () => {
    objectApi.history.mockResolvedValue(page(ENTRIES))
    await mount()
    await waitFor(() => expect(screen.getAllByText('고침')).toHaveLength(2))
    expect(screen.getByText(/→ 알루미늄/)).toBeInTheDocument()
    expect(screen.getByText('관계 맺음')).toBeInTheDocument()
    expect(screen.getByText(/→ ACME/)).toBeInTheDocument()
  })

  it('값 기록을 클릭하면 그때와 지금이 나란히 뜨고, 다른 칸 수를 말한다', async () => {
    objectApi.history.mockResolvedValue(page(ENTRIES))
    await mount()
    await userEvent.click(await screen.findByRole('button', { name: /이 .*1\.2/ }))
    expect(await screen.findByText(/지금과 다른 칸 2개/)).toBeInTheDocument()
    // 표: 무게 그때 1.2 / 지금 0.8
    const row = screen.getByRole('cell', { name: '무게' }).closest('tr')!
    expect(row).toHaveTextContent('1.2')
    expect(row).toHaveTextContent('0.8')
  })

  it('복원은 restore 를 부르고, 서버가 막으면 그 말이 창 안에 뜬다', async () => {
    objectApi.history.mockResolvedValue(page(ENTRIES))
    objectApi.restore.mockRejectedValueOnce(
      new ApiError(422, {
        error: {
          code: 'X-OBJECTS-0004',
          message: '가리키는 객체를 찾을 수 없습니다: acme',
          request_id: 'r',
          details: {},
        },
      }),
    )
    const onRestored = await mount()
    await userEvent.click(await screen.findByRole('button', { name: /이 .*1\.2/ }))
    await userEvent.click(await screen.findByRole('button', { name: '이 값으로 복원' }))
    expect(await screen.findByText(/가리키는 객체를 찾을 수 없습니다/)).toBeInTheDocument()
    expect(onRestored).not.toHaveBeenCalled()
    // 창은 닫히지 않았다.
    expect(screen.getByRole('button', { name: '이 값으로 복원' })).toBeInTheDocument()

    objectApi.restore.mockResolvedValueOnce({})
    await userEvent.click(screen.getByRole('button', { name: '이 값으로 복원' }))
    // 「지금」 을 그린 객체의 때를 함께 보낸다 — 그 사이 누가 수정했으면 서버가 덮지 않는다.
    await waitFor(() =>
      expect(objectApi.restore).toHaveBeenLastCalledWith(
        'part',
        'bolt',
        'e1',
        '2026-08-01T10:00:00.123456+09:00',
      ),
    )
    expect(onRestored).toHaveBeenCalled()
  })

  it('그 사이 누가 수정했으면(409) 그 말을 창에 남기고 지금 값을 다시 읽는다', async () => {
    objectApi.history.mockResolvedValue(page(ENTRIES))
    objectApi.restore.mockRejectedValueOnce(
      new ApiError(409, {
        error: {
          code: 'APP-OBJECTS-0162',
          message: '그 사이 다른 사람이 이 객체를 수정했습니다 — 다시 불러온 뒤 수정하세요.',
          details: { updated_at: '2026-08-02T10:00:00+09:00' },
        },
      }),
    )
    const onRestored = await mount()
    await userEvent.click(await screen.findByRole('button', { name: /이 .*1\.2/ }))
    await userEvent.click(await screen.findByRole('button', { name: '이 값으로 복원' }))
    expect(await screen.findByText(/그 사이 다른 사람이 이 객체를 수정했습니다/)).toBeInTheDocument()
    // 상세를 다시 읽어 창의 「지금」 이 새 값이 된다 — 창은 닫지 않는다.
    expect(onRestored).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('button', { name: '이 값으로 복원' })).toBeInTheDocument()
  })

  it('가장 최근 기록은 지금 값과 같아 복원이 안 서고, 고칠 수 없는 사람에겐 단추가 없다', async () => {
    objectApi.history.mockResolvedValue(page(ENTRIES))
    await mount()
    await userEvent.click(await screen.findByRole('button', { name: /박.*0\.8/ }))
    expect(await screen.findByText(/가장 최근 기록이라 지금 값과 같습니다/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '이 값으로 복원' })).toBeDisabled()
  })

  it('고칠 수 없는 사람에게는 복원이 없다', async () => {
    objectApi.history.mockResolvedValue(page(ENTRIES))
    await mount(false)
    await userEvent.click(await screen.findByRole('button', { name: /이 .*1\.2/ }))
    await screen.findByText(/지금과 다른 칸/)
    expect(screen.queryByRole('button', { name: '이 값으로 복원' })).not.toBeInTheDocument()
  })

  it('여럿 골라 수정한 기록이면 함께 바뀐 것을 한 번에 되돌리는 길이 선다', async () => {
    // **한 건만 되돌리면 나머지는 틀린 값으로 남는다.** 틀린 값을 발견하는 자리가 대개
    // 이 이력이라 입구를 여기 둔다.
    objectApi.history.mockResolvedValue(page([
      { ...ENTRIES[2], batch: { id: 'batch-1', field_label: '무게', size: 40 } },
      ...ENTRIES,
    ]))
    objectApi.bulkEditUndo.mockResolvedValue({
      applied: false,
      batch_id: null,
      field: 'properties.weight',
      field_label: '무게',
      counts: { change: 40, unchanged: 0, error: 0 },
      fields: [],
      rows: [],
    })
    await mount()
    const rows = await screen.findAllByTitle('그 시점의 값 보기')
    await userEvent.click(rows[0])
    await userEvent.click(await screen.findByRole('button', { name: /함께 바뀐 40건 복원/ }))
    expect(await screen.findByRole('button', { name: /40건 복원/ })).toBeEnabled()
    expect(objectApi.bulkEditUndo).toHaveBeenCalledWith('part', 'batch-1', false)
  })

  it('설명·연도·소유 부서를 바꾼 기록도 칸 이름과 전→후로 선다', async () => {
    // **「고침」 만 찍히고 무엇이 바뀌었는지 비어 있으면** 누가 설명을 바꿨는지 답할 수 없다.
    objectApi.history.mockResolvedValue(page([
      {
        ...ENTRIES[0],
        id: 'e9',
        changes: {
          description: { before: '처음 메모', after: '수정한 메모' },
          valid_from_year: { before: null, after: 2020 },
          owner_workspace_id: { before: '해석팀', after: '(전역)' },
        },
        snapshot: { ...CURRENT, description: '수정한 메모', valid_from_year: 2020 },
      },
    ]))
    await mount()
    expect(await screen.findByText('설명')).toBeInTheDocument()
    expect(screen.getByText('처음 메모')).toBeInTheDocument()
    expect(screen.getByText('시작 연도')).toBeInTheDocument()
    expect(screen.getByText('소유 부서')).toBeInTheDocument()
    expect(screen.getByText('해석팀')).toBeInTheDocument()
  })
})

describe('다시 고정의 기록(ADR 0041)', () => {
  beforeEach(() => vi.clearAllMocks())

  it('동작은 「다시 고정」, 칸은 「고정 개정」 · 「고정 시각」 의 앞뒤로 선다', async () => {
    objectApi.history.mockResolvedValue(page([
      {
        id: 'p1',
        at: '2026-10-30T10:00:00+09:00',
        actor_label: '김',
        action: 'lineage.repin',
        reason: '영향 없음 확인',
        kind: 'relation',
        changes: {},
        relation: {
          relation: 'made_from',
          outgoing: true,
          other_id: 'mesh',
          other_label: '메시 M-12',
          changed: {
            pinned_revision: { before: 'B', after: 'C' },
            pinned_at: { before: null, after: '2026-10-20T09:00:00+09:00' },
          },
        },
        snapshot: null,
      },
    ]))
    await mount()
    expect(await screen.findByText('다시 고정')).toBeInTheDocument()
    expect(screen.getByText('고정 개정').parentElement).toHaveTextContent('고정 개정 B → C')
    const at = screen.getByText('고정 시각').parentElement as HTMLElement
    // 시각은 ISO 글자가 아니라 읽히는 시각으로, 빈 앞값은 「비어 있음」.
    expect(at).toHaveTextContent('비어 있음')
    expect(at).not.toHaveTextContent('2026-10-20T09:00')
    expect(screen.getByText(/→ 메시 M-12/)).toBeInTheDocument()
  })
})

describe('제안된 관계의 기록(ADR 0042)', () => {
  beforeEach(() => vi.clearAllMocks())

  it('제안 · 확정 · 수정은 관계 기록처럼 양 끝과 함께 이름표로 선다', async () => {
    const entry = (id: string, action: string, changed: Record<string, unknown> = {}) => ({
      id,
      at: '2026-10-30T10:00:00+09:00',
      actor_label: '김',
      action,
      reason: null,
      kind: 'relation',
      changes: {},
      relation: {
        relation: 'supplied_by',
        outgoing: true,
        other_id: 'acme',
        other_label: 'ACME',
        changed,
      },
      snapshot: null,
    })
    objectApi.history.mockResolvedValue(page([
      entry('a', 'relation.proposal.accept'),
      entry('u', 'relation.proposal.update', { confidence: { before: 0.6, after: 0.9 } }),
      entry('p', 'relation.propose'),
    ]))
    await mount()
    expect(await screen.findByText('관계 제안')).toBeInTheDocument()
    expect(screen.getByText('제안 확정')).toBeInTheDocument()
    expect(screen.getByText('제안 수정')).toBeInTheDocument()
    expect(screen.getByText('확신도').parentElement).toHaveTextContent('확신도 0.6 → 0.9')
    expect(screen.getAllByText(/→ ACME/).length).toBeGreaterThan(0)
  })
})

describe('변경 이력의 원천(ADR 0087)', () => {
  beforeEach(() => vi.clearAllMocks())

  it('묶음으로 넣은 기록은 판 · 원천 실행을 적고 원천의 추적으로 잇는다', async () => {
    objectApi.history.mockResolvedValue(page([
      {
        ...ENTRIES[2],
        id: 'b1',
        action: 'object.create',
        reason: '일괄 가져오기',
        run: {
          id: '0f3c9a2b-1111-2222-3333-444455556666',
          at: '2026-11-18T06:00:00Z',
          source: 'mes',
          label: 'part',
          origin: {
            system: 'datarelay',
            pipeline: 'mes-parts',
            run: '20261118T153000Z',
            url: 'https://relay.example/relay/pipelines/mes-parts',
          },
          trace_url: 'https://relay.example/relay/pipelines/mes-parts?trace_type=part&trace_key=P-1',
        },
      },
      { ...ENTRIES[0], id: 'plain' },
    ]))
    await mount()
    expect(await screen.findByText(/원천 datarelay · mes-parts · 실행 20261118T153000Z/)).toBeInTheDocument()
    expect(screen.getByText(/mes 관리/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '원천에서 추적' })).toHaveAttribute(
      'href',
      'https://relay.example/relay/pipelines/mes-parts?trace_type=part&trace_key=P-1',
    )
    expect(screen.getByRole('link', { name: '실행 보기' })).toHaveAttribute(
      'href',
      'https://relay.example/relay/pipelines/mes-parts',
    )
    // 묶음이 아닌 기록에는 원천 줄이 없다.
    expect(screen.getAllByText(/원천에서 추적|원천 정보 없음/)).toHaveLength(1)
  })

  it('원천을 싣지 않은 묶음은 그렇다고 적고 링크를 두지 않는다', async () => {
    objectApi.history.mockResolvedValue(page([
      {
        ...ENTRIES[2],
        id: 'b2',
        action: 'object.create',
        reason: '일괄 가져오기',
        run: {
          id: '7a7a7a7a-1111-2222-3333-444455556666',
          at: '2026-11-18T06:00:00Z',
          source: '',
          label: '',
          origin: {},
          trace_url: null,
        },
      },
    ]))
    await mount()
    expect(await screen.findByText(/관리 시스템 없음/)).toBeInTheDocument()
    expect(screen.getByText(/원천 정보 없음/)).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: '원천에서 추적' })).toBeNull()
    expect(screen.queryByRole('link', { name: '실행 보기' })).toBeNull()
  })

  it('근거를 실어 온 기록은 원천의 자리와 원문 인용을 적는다', async () => {
    objectApi.history.mockResolvedValue(page([
      {
        ...ENTRIES[2],
        id: 'v1',
        evidence: { file: '비교표.pdf', page: 3, quote: '무게는 1.2kg 이다.' },
      },
      {
        ...ENTRIES[0],
        id: 'v2',
        evidence: { file: '툴목록.xlsx', sheet: 'CFD', row: 12 },
      },
      { ...ENTRIES[1], id: 'v3' },
    ]))
    await mount()
    expect(await screen.findByText('근거: 비교표.pdf · 3쪽')).toBeInTheDocument()
    expect(screen.getByText('무게는 1.2kg 이다.')).toBeInTheDocument()
    expect(screen.getByText('근거: 툴목록.xlsx · 시트 CFD · 12행')).toBeInTheDocument()
    expect(screen.getAllByText(/^근거: /)).toHaveLength(2)
  })
})

describe('쪽으로 읽는 이력(2026-12-19 점검 L3)', () => {
  beforeEach(() => vi.clearAllMocks())

  /** 관계 기록 n 건 — 많이 이어진 객체의 이력처럼. */
  const links = (from: number, count: number) =>
    Array.from({ length: count }, (_, at) => ({
      ...ENTRIES[1],
      id: `r${from + at}`,
      relation: {
        ...ENTRIES[1].relation!,
        other_id: `s${from + at}`,
        other_label: `공급사 ${from + at}`,
      },
    }))
  /** 관계 기록만 `total` 건인 이력의 한 쪽 — 서버가 센 수와 다음 쪽의 커서를 함께. */
  const linked = (items: unknown[], total: number, next: string | null = null) =>
    page(items, { total, counts: { object: 0, relation: total }, next_before: next })

  it('받은 것을 다 보였는데 서버에 더 있으면 다음 쪽을 이어 받고, 다 받으면 단추가 사라진다', async () => {
    // **전부를 한 번에 받지 않는다** — 수만 건이 이어진 객체는 열 때마다 수십 MB 였다.
    objectApi.history.mockResolvedValueOnce(linked(links(1, 12), 20, 'r12'))
    await mount()
    expect(objectApi.history).toHaveBeenCalledWith('part', 'bolt', { kind: 'all', limit: 50 })
    // 머리의 수는 받은 줄 수가 아니라 서버가 센 전체다.
    expect(await screen.findByText('20')).toBeInTheDocument()
    expect(screen.getAllByText(/→ 공급사 \d+/)).toHaveLength(10)
    // 받은 12건을 다 보이기 전에는 서버에 묻지 않는다.
    expect(screen.queryByRole('button', { name: /더 보기 · 남은/ })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /2개 더 보기/ }))
    expect(screen.getAllByText(/→ 공급사 \d+/)).toHaveLength(12)

    objectApi.history.mockResolvedValueOnce(linked(links(13, 8), 20))
    await userEvent.click(screen.getByRole('button', { name: /더 보기 · 남은 8개/ }))
    await waitFor(() => expect(screen.getAllByText(/→ 공급사 \d+/)).toHaveLength(20))
    expect(objectApi.history).toHaveBeenLastCalledWith('part', 'bolt', {
      kind: 'all',
      before: 'r12',
      limit: 50,
    })
    expect(screen.getByText(/→ 공급사 20/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /더 보기/ })).not.toBeInTheDocument()
  })

  it('값 기록 · 관계 기록이 둘 다 있으면 갈래를 골라 따로 받는다', async () => {
    // 관계 기록 수만 건 사이에 값 기록이 묻히지 않게.
    objectApi.history.mockResolvedValue(page(ENTRIES))
    await mount()
    const group = await screen.findByRole('group', { name: '이력 갈래' })
    expect(group).toHaveTextContent('전체3')
    expect(group).toHaveTextContent('값 기록2')
    expect(group).toHaveTextContent('관계 기록1')

    objectApi.history.mockResolvedValue(
      page([ENTRIES[0], ENTRIES[2]], { counts: { object: 2, relation: 1 } }),
    )
    await userEvent.click(screen.getByRole('button', { name: /^값 기록/ }))
    await waitFor(() =>
      expect(objectApi.history).toHaveBeenLastCalledWith('part', 'bolt', {
        kind: 'object',
        limit: 50,
      }),
    )
    await waitFor(() => expect(screen.queryByText('관계 맺음')).not.toBeInTheDocument())
    expect(screen.getAllByText('고침')).toHaveLength(2)
    expect(screen.getByRole('button', { name: /^값 기록/ })).toHaveAttribute('aria-pressed', 'true')
    // 한 갈래만 보는 중에도 단추는 남아 전체로 돌아갈 수 있다.
    expect(screen.getByRole('button', { name: /^전체/ })).toHaveAttribute('aria-pressed', 'false')
  })

  it('한 갈래뿐인 이력에는 갈래 단추가 서지 않는다', async () => {
    objectApi.history.mockResolvedValue(page([ENTRIES[0], ENTRIES[2]]))
    await mount()
    await waitFor(() => expect(screen.getAllByText('고침')).toHaveLength(2))
    expect(screen.queryByRole('group', { name: '이력 갈래' })).not.toBeInTheDocument()
  })

  it('다음 쪽을 받다 실패하면 그 말을 띄우고 받은 줄은 그대로 둔다', async () => {
    objectApi.history.mockResolvedValueOnce(linked(links(1, 3), 5, 'r3'))
    await mount()
    await screen.findByText(/→ 공급사 3/)
    objectApi.history.mockRejectedValueOnce(
      new ApiError(404, {
        error: { code: 'X-OBJECTS-0061', message: '그 기록을 찾을 수 없습니다.', details: {} },
      }),
    )
    await userEvent.click(screen.getByRole('button', { name: /더 보기 · 남은 2개/ }))
    expect(await screen.findByText(/그 기록을 찾을 수 없습니다/)).toBeInTheDocument()
    expect(screen.getAllByText(/→ 공급사 \d+/)).toHaveLength(3)
    // 다시 누를 수 있다.
    expect(screen.getByRole('button', { name: /더 보기 · 남은 2개/ })).toBeEnabled()
  })
})
