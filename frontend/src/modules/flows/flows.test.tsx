/**
 * 상태 흐름 화면(ADR 0121)이 지키는 것.
 *
 * - 새 흐름은 **미리 본 뒤에만** 저장한다 — 칸 · 처음 값 · 방식을 바꾸면 다시 미리 본다.
 * - 있는 흐름을 막기로 바꿀 때는 경고만으로 둔 뒤의 흐름 밖 변경(토큰 포함)을 먼저 보인다. 행동이
 *   붙은 걸음(2단계)은 표를 다시 골라도 그 행동을 잃지 않는다.
 * - 데이터 품질의 구역은 흐름마다 수와 길을, 펼치면 머문 날과 흐름 밖 변경을. 흐름이 없으면 없다.
 * - 객체 상세는 지금 값 · 갈 수 있는 값 · 최근 변경을, 수정 폼은 칸 아래에 갈 수 있는 값을 보인다.
 *   막기에 걸린 저장은 관리자면 사유를 적고 다시 저장한다.
 * - 타입에 행동이 있으면 걸음마다 「그 행동으로만」 을 정하고, 갈 수 있는 값은 행동의 이름으로 말한다.
 */

import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { FlowImpact, FlowQuality, ObjectFlow, StateFlow, TypeFlow } from '@/modules/flows/api'
import type { PropertyDef } from '@/modules/ontology/api'
import { ApiError } from '@/shared/api/client'

const flowApi = vi.hoisted(() => ({
  list: vi.fn(),
  get: vi.fn(),
  preview: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  remove: vi.fn(),
  deletePlan: vi.fn(),
  impact: vi.fn(),
  changes: vi.fn(),
  stays: vi.fn(),
  quality: vi.fn(),
  ofObject: vi.fn(),
}))
vi.mock('@/modules/flows/api', async (original) => ({
  ...(await original<typeof import('@/modules/flows/api')>()),
  flowApi,
}))
const actionApi = vi.hoisted(() => ({ list: vi.fn() }))
vi.mock('@/modules/actions/api', async (original) => ({
  ...(await original<typeof import('@/modules/actions/api')>()),
  actionApi,
}))

const OPTIONS = ['개발', '시험', '양산']

function stageDef(over: Partial<PropertyDef> = {}): PropertyDef {
  return {
    key: 'stage',
    label: '단계',
    data_type: 'enum',
    enum_options: OPTIONS,
    multi: false,
    unit: '',
    section: '',
    ref_type_slug: null,
    ...over,
  } as PropertyDef
}

function flow(over: Partial<StateFlow> = {}): StateFlow {
  return {
    id: 'f1',
    type_slug: 'part',
    type_label: '부품',
    property_key: 'stage',
    property_label: '단계',
    options: OPTIONS,
    mode: 'warn',
    mode_since: '2026-12-01T00:00:00Z',
    steps: [
      { from: '개발', to: '시험' },
      { from: '시험', to: '양산' },
    ],
    initial: ['개발'],
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-01T00:00:00Z',
    ...over,
  }
}

function impact(over: Partial<FlowImpact> = {}): FlowImpact {
  return {
    days: 90,
    total: 12,
    off: 3,
    blocked: 2,
    paths: [
      { path: 'edit', label: '수정', by_token: false, count: 1, blocked: true },
      { path: 'edit', label: '수정', by_token: true, count: 1, blocked: true },
      { path: 'import', label: '파일 가져오기', by_token: false, count: 1, blocked: false },
    ],
    tokens: [{ actor: '야간 스크립트', count: 1 }],
    samples: [
      {
        object_id: 'o1',
        label: '볼트',
        before: '양산',
        after: '개발',
        kind: 'not_in_flow',
        kind_label: '흐름에 없는 걸음',
        path: 'edit',
        path_label: '수정',
        by_token: true,
        actor: '야간 스크립트',
        at: '2026-12-10T00:00:00Z',
      },
    ],
    complete: true,
    note: '',
    ...over,
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  actionApi.list.mockResolvedValue([])
})

describe('상태 흐름 추가 · 수정', () => {
  it('새 흐름은 미리 본 뒤에만 저장하고, 무엇이든 바꾸면 다시 미리 본다', async () => {
    const { FlowEditDialog } = await import('@/modules/flows/FlowEditDialog')
    flowApi.preview.mockResolvedValue({ flow: flow({ id: null }), impact: impact() })
    flowApi.create.mockResolvedValue(flow())
    const onSaved = vi.fn()
    render(
      <MemoryRouter>
        <FlowEditDialog
          typeSlug="part"
          typeLabel="부품"
          candidates={[stageDef()]}
          onClose={() => {}}
          onSaved={onSaved}
        />
      </MemoryRouter>,
    )
    // 같은 값끼리는 걸음이 아니다.
    expect(screen.queryByRole('checkbox', { name: '개발 → 개발' })).not.toBeInTheDocument()
    // 관리자 사유로 넘는 자리는 수정뿐이다(만들기 창에는 사유 칸이 없다).
    expect(screen.getByText(/만들기 · 일괄 수정은 사유로 넘지 않습니다/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('checkbox', { name: '개발 → 시험' }))
    await userEvent.click(screen.getByRole('checkbox', { name: '시험 → 양산' }))
    await userEvent.click(screen.getByRole('checkbox', { name: '개발' }))
    await userEvent.click(screen.getByRole('button', { name: '미리 보기' }))

    expect(await screen.findByText(/지난 90일의 수정 12건 중 흐름 밖 3건/)).toBeInTheDocument()
    expect(screen.getByText(/막기였다면 거절됐을 것 2건/)).toBeInTheDocument()
    expect(screen.getByText(/파일 가져오기 1건\(적기만\)/)).toBeInTheDocument()
    expect(screen.getByText(/야간 스크립트 1건 — 막기로 바꾸면/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '볼트' })).toHaveAttribute('href', '/o/part/o1')
    expect(flowApi.preview).toHaveBeenCalledWith({
      type_slug: 'part',
      property_key: 'stage',
      steps: [
        { from: '개발', to: '시험' },
        { from: '시험', to: '양산' },
      ],
      initial: ['개발'],
      mode: 'warn',
    })
    expect(flowApi.create).not.toHaveBeenCalled()

    // 바꾸면 미리 본 것이 아니다.
    await userEvent.click(screen.getByRole('radio', { name: '막기' }))
    expect(screen.getByRole('button', { name: '미리 보기' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: '미리 보기' }))
    await userEvent.click(await screen.findByRole('button', { name: '저장' }))
    await waitFor(() => expect(onSaved).toHaveBeenCalled())
    expect(flowApi.create).toHaveBeenCalledWith(expect.objectContaining({ mode: 'block' }))
  })

  it('막기로 바꾸기 전에 경고만으로 둔 뒤의 흐름 밖 변경을 보이고, 행동이 붙은 걸음은 그대로 둔다', async () => {
    const { FlowEditDialog } = await import('@/modules/flows/FlowEditDialog')
    flowApi.impact.mockResolvedValue(
      impact({
        total: 40,
        off: 5,
        blocked: 4,
        complete: false,
        note: '최근 40건의 변경까지만 보았습니다.',
      }),
    )
    flowApi.update.mockResolvedValue(flow({ mode: 'block' }))
    const onSaved = vi.fn()
    render(
      <MemoryRouter>
        <FlowEditDialog
          typeSlug="part"
          typeLabel="부품"
          candidates={[stageDef()]}
          flow={flow({
            steps: [
              { from: '개발', to: '시험' },
              { from: '시험', to: '양산', action: 'approve' },
            ],
          })}
          onClose={() => {}}
          onSaved={onSaved}
        />
      </MemoryRouter>,
    )
    expect(screen.getByText('상태 흐름 수정 — 부품 · 단계')).toBeInTheDocument()
    // 있는 흐름은 속성을 바꾸지 않는다.
    expect(screen.queryByLabelText('속성')).not.toBeInTheDocument()
    expect(screen.getByText('행동으로만')).toBeInTheDocument()
    expect(flowApi.impact).not.toHaveBeenCalled()

    await userEvent.click(screen.getByRole('radio', { name: '막기' }))
    expect(await screen.findByText(/부터 변경 40건 중 흐름 밖 5건/)).toBeInTheDocument()
    // 상한까지만 센 수는 그렇다고 말한다 — 온전한 수처럼 보이지 않게.
    expect(screen.getByText('최근 40건의 변경까지만 보았습니다.')).toBeInTheDocument()
    expect(flowApi.impact).toHaveBeenCalledWith('f1')

    await userEvent.click(screen.getByRole('checkbox', { name: '양산 → 개발' }))
    await userEvent.click(screen.getByRole('button', { name: '저장' }))
    await waitFor(() => expect(onSaved).toHaveBeenCalled())
    expect(flowApi.update).toHaveBeenCalledWith('f1', {
      steps: [
        { from: '개발', to: '시험' },
        { from: '시험', to: '양산', action: 'approve' },
        { from: '양산', to: '개발' },
      ],
      initial: ['개발'],
      mode: 'block',
    })
  })

  it('타입에 행동이 있으면 걸음마다 그 행동으로만을 정한다', async () => {
    const { FlowEditDialog } = await import('@/modules/flows/FlowEditDialog')
    actionApi.list.mockResolvedValue([
      { key: 'approve', label: '양산 승인', is_active: true },
      { key: 'retire', label: '단종 처리', is_active: false },
    ])
    flowApi.update.mockResolvedValue(flow())
    const onSaved = vi.fn()
    render(
      <MemoryRouter>
        <FlowEditDialog
          typeSlug="part"
          typeLabel="부품"
          candidates={[stageDef()]}
          flow={flow()}
          onClose={() => {}}
          onSaved={onSaved}
        />
      </MemoryRouter>,
    )
    const pick = await screen.findByRole('combobox', { name: '시험 → 양산 행동' })
    expect(actionApi.list).toHaveBeenCalledWith('part')
    expect(
      within(pick).getByRole('option', { name: '행동 「단종 처리」 로만(비활성)' }),
    ).toBeTruthy()
    await userEvent.selectOptions(pick, 'approve')
    expect(screen.getByText('행동으로만')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: '저장' }))
    await waitFor(() => expect(onSaved).toHaveBeenCalled())
    expect(flowApi.update).toHaveBeenCalledWith('f1', {
      steps: [
        { from: '개발', to: '시험' },
        { from: '시험', to: '양산', action: 'approve' },
      ],
      initial: ['개발'],
      mode: 'warn',
    })
  })

  it('삭제는 한 번 더 묻고, 함께 삭제되는 기록의 수를 말한다', async () => {
    const { FlowEditDialog } = await import('@/modules/flows/FlowEditDialog')
    flowApi.deletePlan.mockResolvedValue({ changes: 320, off: 12 })
    flowApi.remove.mockResolvedValue(undefined)
    const onSaved = vi.fn()
    render(
      <MemoryRouter>
        <FlowEditDialog
          typeSlug="part"
          typeLabel="부품"
          candidates={[stageDef()]}
          flow={flow()}
          onClose={() => {}}
          onSaved={onSaved}
        />
      </MemoryRouter>,
    )
    // 묻기 전에는 세지 않는다.
    expect(flowApi.deletePlan).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: '삭제…' }))
    // ADR 0121 §3 「삭제 확인에 그 수」 — 전에는 수 없이 「그 변경 기록을 삭제합니다」 뿐이었다.
    expect(
      await screen.findByText(
        '이 흐름과 그 변경 기록 320건(흐름 밖 변경 12건 · 머문 날의 근거)을 삭제합니다. 객체의 값은 그대로입니다.',
      ),
    ).toBeInTheDocument()
    expect(flowApi.deletePlan).toHaveBeenCalledWith('f1')
    expect(flowApi.remove).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: '삭제' }))
    await waitFor(() => expect(flowApi.remove).toHaveBeenCalledWith('f1'))
    expect(onSaved).toHaveBeenCalled()
  })

  it('기록 수를 세는 동안은 삭제하지 않고, 못 세면 무엇이 삭제되는지만 말한다', async () => {
    const { FlowEditDialog, deleteMessage } = await import('@/modules/flows/FlowEditDialog')
    let answer: (plan: { changes: number; off: number }) => void = () => {}
    flowApi.deletePlan.mockReturnValue(
      new Promise((resolve) => {
        answer = resolve
      }),
    )
    const { unmount } = render(
      <MemoryRouter>
        <FlowEditDialog
          typeSlug="part"
          typeLabel="부품"
          candidates={[stageDef()]}
          flow={flow()}
          onClose={() => {}}
          onSaved={() => {}}
        />
      </MemoryRouter>,
    )
    await userEvent.click(screen.getByRole('button', { name: '삭제…' }))
    expect(screen.getByRole('button', { name: '삭제' })).toBeDisabled()
    answer({ changes: 0, off: 0 })
    expect(await screen.findByText(/쌓인 변경 기록은 없습니다/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '삭제' })).toBeEnabled()
    unmount()

    flowApi.deletePlan.mockRejectedValue(new Error('기록 수를 세지 못했습니다'))
    render(
      <MemoryRouter>
        <FlowEditDialog
          typeSlug="part"
          typeLabel="부품"
          candidates={[stageDef()]}
          flow={flow()}
          onClose={() => {}}
          onSaved={() => {}}
        />
      </MemoryRouter>,
    )
    await userEvent.click(screen.getByRole('button', { name: '삭제…' }))
    expect(await screen.findByText('기록 수를 세지 못했습니다')).toBeInTheDocument()
    expect(screen.getByText(deleteMessage(null))).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '삭제' })).toBeEnabled()
  })
})

describe('정의 › 타입의 상태 흐름', () => {
  it('둔 흐름과 걸음을, 둘 수 있는 선택 속성이 남았으면 추가 단추를', async () => {
    const { TypeFlows } = await import('@/modules/flows/TypeFlows')
    flowApi.list.mockResolvedValue([flow()])
    const properties = [
      stageDef(),
      stageDef({ key: 'grade', label: '등급', enum_options: ['A', 'B'] }),
      stageDef({ key: 'tags', label: '꼬리표', multi: true }),
    ]
    const { unmount } = render(
      <MemoryRouter>
        <TypeFlows typeSlug="part" typeLabel="부품" properties={properties} />
      </MemoryRouter>,
    )
    expect(await screen.findByText('상태 흐름 1개')).toBeInTheDocument()
    expect(screen.getByText(/개발 → 시험 · 시험 → 양산 · 처음 값 개발/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '데이터 품질' })).toHaveAttribute(
      'href',
      '/quality#state-flows',
    )
    expect(flowApi.list).toHaveBeenCalledWith('part')

    // 남은 후보는 「등급」 하나 — 여러 값 고르는 칸과 이미 흐름이 있는 칸은 빠진다.
    await userEvent.click(screen.getByRole('button', { name: '상태 흐름 추가…' }))
    const picker = screen.getByLabelText('속성')
    expect(Array.from(picker.querySelectorAll('option')).map((one) => one.textContent)).toEqual([
      '등급 (grade)',
    ])
    unmount()

    // 원천이 관리하는 타입은 볼 수만 있다 — 흐름도 없으면 추가 단추 없이 그 까닭을 적는다.
    flowApi.list.mockResolvedValue([])
    const managed = render(
      <MemoryRouter>
        <TypeFlows typeSlug="bolt" typeLabel="볼트" properties={properties} readOnly />
      </MemoryRouter>,
    )
    expect(await screen.findByText(/원천이 관리하는 타입이라/)).toBeInTheDocument()
    expect(flowApi.list).toHaveBeenCalledWith('bolt')
    expect(screen.queryByRole('button', { name: '상태 흐름 추가…' })).toBeNull()
    managed.unmount()

    // 둘 수 있는 속성이 없으면 무엇이 있어야 하는지 — 탭이 비어 있으면 고장으로 읽힌다.
    render(
      <MemoryRouter>
        <TypeFlows typeSlug="nut" typeLabel="너트" properties={[]} />
      </MemoryRouter>,
    )
    expect(await screen.findByText(/값 하나를 고르는 「선택」 속성/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '상태 흐름 추가…' })).toBeNull()
  })
})

describe('데이터 품질의 상태 흐름 구역', () => {
  const row: FlowQuality = {
    flow: flow({ mode: 'block' }),
    changes: 10,
    off: 2,
    overrides: 1,
    paths: [
      { path: 'edit', label: '수정', by_token: false, count: 1, blocked: true },
      { path: 'bulk_edit', label: '일괄 수정', by_token: false, count: 1, blocked: true },
    ],
  }

  it('흐름마다 수와 길을, 펼치면 머문 날과 흐름 밖 변경', async () => {
    const { StateFlowsSection } = await import('@/modules/flows/StateFlowsSection')
    flowApi.quality.mockResolvedValue([row])
    flowApi.stays.mockResolvedValue([
      { value: '개발', finished: 4, median_days: 12.5, staying: 3 },
      { value: '양산', finished: 0, median_days: null, staying: 7 },
    ])
    flowApi.changes.mockResolvedValue([
      {
        id: 1,
        object_id: 'o1',
        object_label: '볼트',
        before: '양산',
        after: '개발',
        on_flow: false,
        kind: 'not_in_flow',
        kind_label: '흐름에 없는 걸음',
        path: 'edit',
        path_label: '수정',
        by_token: false,
        actor: '김관리',
        override_reason: '고객 반품 — 재시험',
        at: '2026-12-10T00:00:00Z',
      },
    ])
    render(
      <MemoryRouter>
        <StateFlowsSection />
      </MemoryRouter>,
    )
    expect(await screen.findByText('부품 · 단계')).toBeInTheDocument()
    expect(screen.getByText('막기')).toBeInTheDocument()
    expect(
      screen.getByText(/변경 10건 · 흐름 밖 2건 · 관리자 사유 1건 — 수정 1 · 일괄 수정 1/),
    ).toBeInTheDocument()
    expect(flowApi.changes).not.toHaveBeenCalled()

    await userEvent.click(screen.getByRole('button', { name: /부품 · 단계/ }))
    expect(await screen.findByRole('link', { name: '볼트' })).toHaveAttribute('href', '/o/part/o1')
    expect(screen.getByText('관리자 사유: 고객 반품 — 재시험')).toBeInTheDocument()
    expect(screen.getByText('12.5일')).toBeInTheDocument()
    // 서버가 센 수를 1분 동안 기억한다 — 그렇다고 말한다.
    expect(screen.getByText(/최대 1분 전에 센 수입니다/)).toBeInTheDocument()
    // 다음 값으로 간 적이 없으면 머문 날을 말하지 않는다.
    expect(screen.getByRole('row', { name: /양산/ })).toHaveTextContent('—')
    expect(flowApi.changes).toHaveBeenCalledWith('f1')
  })

  it('흐름이 없으면 자리를 띄우지 않는다', async () => {
    const { StateFlowsSection } = await import('@/modules/flows/StateFlowsSection')
    flowApi.quality.mockResolvedValue([])
    const { container } = render(
      <MemoryRouter>
        <StateFlowsSection />
      </MemoryRouter>,
    )
    await waitFor(() => expect(flowApi.quality).toHaveBeenCalled())
    expect(container).toBeEmptyDOMElement()
  })
})

describe('객체 상세의 상태 흐름', () => {
  const one: ObjectFlow = {
    flow_id: 'f1',
    property_key: 'stage',
    property_label: '단계',
    mode: 'warn',
    current: '시험',
    since: '2026-12-05T00:00:00Z',
    nexts: [
      { value: '양산', action: 'approve', action_label: '양산 승인' },
      { value: '개발', action: null },
    ],
    recent: [
      {
        id: 2,
        object_id: 'o1',
        object_label: '볼트',
        before: null,
        after: '시험',
        on_flow: false,
        kind: 'not_initial',
        kind_label: '처음 값 아님',
        path: 'create',
        path_label: '생성',
        by_token: true,
        actor: '연동 토큰',
        override_reason: null,
        at: '2026-12-05T00:00:00Z',
      },
    ],
    can_override: false,
  }

  it('지금 값 · 갈 수 있는 값 · 최근 변경을, 흐름이 없으면 아무것도', async () => {
    const { ObjectFlows } = await import('@/modules/flows/ObjectFlows')
    flowApi.ofObject.mockResolvedValue([one])
    const { unmount } = render(<ObjectFlows objectId="o1" />)
    expect(await screen.findByText('시험')).toBeInTheDocument()
    expect(screen.getByText('경고만')).toBeInTheDocument()
    expect(screen.getByText(/양산\(행동 「양산 승인」 로만\) · 개발/)).toBeInTheDocument()
    expect(screen.getByText(/흐름 밖\(처음 값 아님\)/)).toBeInTheDocument()
    expect(screen.getByText(/생성 · 토큰 · 연동 토큰/)).toBeInTheDocument()
    unmount()

    flowApi.ofObject.mockResolvedValue([{ ...one, current: '양산', nexts: [], recent: [] }])
    const again = render(<ObjectFlows objectId="o2" />)
    expect(await screen.findByText('없음(마지막 값)')).toBeInTheDocument()
    again.unmount()

    flowApi.ofObject.mockResolvedValue([])
    const { container } = render(<ObjectFlows objectId="o3" />)
    await waitFor(() => expect(flowApi.ofObject).toHaveBeenCalledWith('o3'))
    expect(container).toBeEmptyDOMElement()
  })

  it('저장 뒤의 흐름 밖 변경 — 경고만과 관리자 사유를 다르게 말한다', async () => {
    const { FlowWarningsNotice } = await import('@/modules/flows/ObjectFlows')
    const warning = {
      property: 'stage',
      label: '단계',
      before: '양산',
      after: '개발',
      kind: 'not_in_flow' as const,
      mode: 'warn' as const,
      message: '단계: 양산 → 개발 은 상태 흐름에 없는 걸음입니다',
    }
    const { rerender, container } = render(<FlowWarningsNotice warnings={[warning]} />)
    expect(screen.getByText('상태 흐름 밖입니다 — 저장은 됐습니다')).toBeInTheDocument()
    expect(screen.getByText(warning.message)).toBeInTheDocument()

    rerender(<FlowWarningsNotice warnings={[{ ...warning, mode: 'block' }]} />)
    expect(screen.getByText(/관리자 사유로 상태 흐름 밖으로 저장했습니다/)).toBeInTheDocument()

    rerender(<FlowWarningsNotice warnings={[]} />)
    expect(container).toBeEmptyDOMElement()
  })
})

describe('수정 폼의 안내와 거절', () => {
  it('flowHint — 지금 값에서 갈 수 있는 값, 빈 값이면 처음 값', async () => {
    const { flowHint } = await import('@/modules/flows/api')
    const typeFlow: TypeFlow = {
      property: 'stage',
      label: '단계',
      mode: 'block',
      initial: ['개발'],
      steps: [
        { from: '개발', to: '시험' },
        { from: '시험', to: '양산', action: 'approve' },
      ],
    }
    expect(flowHint(typeFlow, OPTIONS, '개발')).toBe(
      '상태 흐름(막기) — 지금 「개발」 에서 갈 수 있는 값: 시험',
    )
    expect(flowHint(typeFlow, OPTIONS, '시험')).toBe(
      '상태 흐름(막기) — 지금 「시험」 에서 갈 수 있는 값: 양산(행동으로만)',
    )
    // 스키마에 행동이 실리면 그 이름으로 말한다.
    expect(flowHint(typeFlow, OPTIONS, '시험', { approve: '양산 승인' })).toBe(
      '상태 흐름(막기) — 지금 「시험」 에서 갈 수 있는 값: 양산(행동 「양산 승인」 로만)',
    )
    expect(flowHint(typeFlow, OPTIONS, '양산')).toBe(
      '상태 흐름(막기) — 지금 「양산」 에서 갈 수 있는 값: 없음(마지막 값)',
    )
    // 빈 값 · 선택지에 없는 옛 값은 처음 값으로만 나간다.
    expect(flowHint(typeFlow, OPTIONS, null)).toBe('상태 흐름(막기) — 처음 값: 개발')
    expect(flowHint(typeFlow, OPTIONS, '단종')).toBe('상태 흐름(막기) — 처음 값: 개발')
    expect(flowHint({ ...typeFlow, mode: 'warn', initial: [] }, OPTIONS, null)).toBe(
      '상태 흐름(경고만) — 처음 값(아무 값): 개발 · 시험 · 양산',
    )
  })

  it('flowRefusal — 막기의 거절(FLOWS-0001)만 알아본다', async () => {
    const { flowRefusal } = await import('@/modules/flows/api')
    const refused = new ApiError(409, {
      error: {
        code: 'APP-FLOWS-0001',
        message: '상태 흐름(막기) 밖입니다',
        details: { can_override: true, changes: [{ property: 'stage' }] },
      },
    })
    expect(flowRefusal(refused)).toEqual({
      canOverride: true,
      changes: [{ property: 'stage' }],
      message: '상태 흐름(막기) 밖입니다',
    })
    const other = new ApiError(409, { error: { code: 'APP-OBJECTS-0162', message: '그 사이' } })
    expect(flowRefusal(other)).toBeNull()
    expect(flowRefusal(new Error('x'))).toBeNull()
  })
})
