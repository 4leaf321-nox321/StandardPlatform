/**
 * 행동 화면(ADR 0121 2단계)이 지키는 것.
 *
 * - 객체 상세는 행동이 없으면 자리를 띄우지 않는다. 못 하는 행동은 비활성화하고 까닭을 보인다.
 * - 실행 창은 **미리 본 뒤에만** 실행한다 — 입력을 바꾸면 다시 미리 보기로 돌아간다. 미리 보기는 전
 *   → 후 · 관계 · 알림 받을 사람 수 · 경고를, 실행 뒤에는 그 결과와 저장 뒤 경고를 보인다.
 * - 정의 창은 효과의 종류가 쓰지 않는 칸을 보내지 않고, 서버의 거절을 그대로 보인다.
 * - 정의 › 타입의 구역은 시스템 관리자가 아니면(403) 서지 않는다.
 */

import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { ActionResult, AvailableAction, ObjectAction } from '@/modules/actions/api'
import type { PropertyDef, RelationType } from '@/modules/ontology/api'
import { ApiError } from '@/shared/api/client'

const actionApi = vi.hoisted(() => ({
  list: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  remove: vi.fn(),
  ofObject: vi.fn(),
  preview: vi.fn(),
  run: vi.fn(),
  objectRuns: vi.fn(),
}))
vi.mock('@/modules/actions/api', async (original) => ({
  ...(await original<typeof import('@/modules/actions/api')>()),
  actionApi,
}))
const ruleApi = vi.hoisted(() => ({ list: vi.fn() }))
vi.mock('@/modules/rules/api', async (original) => ({
  ...(await original<typeof import('@/modules/rules/api')>()),
  ruleApi,
}))
vi.mock('@/modules/objects/api', async (original) => ({
  ...(await original<typeof import('@/modules/objects/api')>()),
  objectApi: { fields: vi.fn().mockResolvedValue([]) },
}))

function available(over: Partial<AvailableAction> = {}): AvailableAction {
  return {
    key: 'discontinue',
    label: '단종 처리',
    description: '더 만들지 않는 부품을 정리합니다.',
    run_by: 'editors',
    inputs: [{ key: 'reason', label: '사유', data_type: 'text', required: true }],
    conditions_text: '',
    effects_text: ['단계 = 단종', '메모 = 입력 「사유」'],
    can_run: true,
    why: '',
    ...over,
  }
}

function result(over: Partial<ActionResult> = {}): ActionResult {
  return {
    ran: false,
    run_id: null,
    action_key: 'discontinue',
    action_label: '단종 처리',
    object_id: 'o1',
    object_label: '볼트',
    type_slug: 'part',
    changes: [
      { field: 'properties.stage', label: '단계', before: '양산', after: '단종' },
      { field: 'properties.memo', label: '메모', before: null, after: '수요 없음' },
    ],
    linked: [
      {
        relation: 'replaced_by',
        label: '대체됨',
        direction: 'out',
        other_id: 'o2',
        other_label: '새 볼트',
      },
    ],
    unlinked: [],
    notified: 3,
    notes: [],
    flow_warnings: [],
    rule_warnings: [
      {
        rule_id: 'r1',
        name: '단종 부품은 대체품이 있어야 한다',
        basis: '',
        severity: 'warning',
        summary: '단계 = 단종',
      },
    ],
    rule_warnings_note: '',
    confirm: null,
    message: '미리 보기입니다 — 아무것도 바뀌지 않았습니다.',
    ...over,
  }
}

function definition(over: Partial<ObjectAction> = {}): ObjectAction {
  return {
    id: 'a1',
    type_slug: 'part',
    type_label: '부품',
    key: 'discontinue',
    label: '단종 처리',
    description: '',
    run_by: 'managers',
    conditions: [],
    conditions_text: '단계 = 양산',
    inputs: [],
    effects: [{ kind: 'set', field: 'stage', source: 'const', value: '단종' }],
    effects_text: ['단계 = 단종'],
    check_rules: [],
    is_active: true,
    sort: 0,
    broken: '',
    runs: 4,
    last_run_at: '2026-12-10T00:00:00Z',
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-01T00:00:00Z',
    ...over,
  }
}

const MEMO = {
  key: 'memo',
  label: '메모',
  data_type: 'text',
  multi: false,
  required: false,
  section: '',
  help: '',
  enum_options: null,
  ref_type_slug: null,
} as unknown as PropertyDef

const REPLACED_BY = {
  id: 'r1',
  slug: 'replaced_by',
  label: '대체됨',
  inverse_label: '대체함',
  is_active: true,
} as unknown as RelationType

/** 속성 폼의 칸 — 이름표 바로 아래의 입력(속성 폼의 이름표는 칸과 id 로 이어져 있지 않다). */
function fieldOf(label: string, root: HTMLElement = document.body): HTMLElement {
  const found = within(root).getByText(label, { selector: 'label' })
  return found.parentElement?.querySelector('input, textarea') as HTMLElement
}

beforeEach(() => {
  vi.clearAllMocks()
  actionApi.objectRuns.mockResolvedValue([])
  ruleApi.list.mockResolvedValue({ rules: [] })
})

describe('객체 상세의 행동', () => {
  it('행동이 없으면 자리를 띄우지 않고, 못 하는 행동은 비활성화하고 까닭을 보인다', async () => {
    const { ObjectActions } = await import('@/modules/actions/ObjectActions')
    actionApi.ofObject.mockResolvedValue([])
    const { container, unmount } = render(<ObjectActions objectId="o1" onDone={() => {}} />)
    await waitFor(() => expect(actionApi.ofObject).toHaveBeenCalledWith('o1'))
    expect(container).toBeEmptyDOMElement()
    unmount()

    actionApi.ofObject.mockResolvedValue([
      available(),
      available({
        key: 'approve',
        label: '양산 승인',
        can_run: false,
        why: '이 행동은 소유 부서 관리자 · 시스템 관리자만 실행합니다.',
      }),
    ])
    render(<ObjectActions objectId="o2" onDone={() => {}} />)
    expect(await screen.findByRole('button', { name: '단종 처리' })).toBeEnabled()
    expect(screen.getByRole('button', { name: '양산 승인' })).toBeDisabled()
    expect(screen.getByText(/양산 승인 — 이 행동은 소유 부서 관리자/)).toBeInTheDocument()
  })

  it('미리 본 뒤에만 실행하고, 입력을 바꾸면 다시 미리 본다', async () => {
    const { ObjectActions } = await import('@/modules/actions/ObjectActions')
    actionApi.ofObject.mockResolvedValue([available()])
    actionApi.preview.mockResolvedValue(result())
    actionApi.run.mockResolvedValue(
      result({
        ran: true,
        run_id: 'run1',
        rule_warnings: [],
        message: '「단종 처리」 를 실행했습니다.',
      }),
    )
    const onDone = vi.fn()
    render(<ObjectActions objectId="o1" onDone={onDone} />)
    await userEvent.click(await screen.findByRole('button', { name: '단종 처리' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('단계 = 단종')).toBeInTheDocument()

    await userEvent.type(fieldOf('사유', dialog), '수요 없음')
    await userEvent.click(within(dialog).getByRole('button', { name: '미리 보기' }))
    expect(actionApi.preview).toHaveBeenCalledWith('o1', 'discontinue', { reason: '수요 없음' })
    expect(await within(dialog).findByText('단계: 양산 → 단종')).toBeInTheDocument()
    expect(within(dialog).getByText('메모: (비어 있음) → 수요 없음')).toBeInTheDocument()
    expect(within(dialog).getByText('관계 추가: 대체됨 — 새 볼트')).toBeInTheDocument()
    expect(within(dialog).getByText('알림: 3명')).toBeInTheDocument()
    expect(within(dialog).getByText(/데이터 규칙 「단종 부품은 대체품이/)).toBeInTheDocument()
    expect(actionApi.run).not.toHaveBeenCalled()

    // 입력을 바꾸면 본 미리 보기가 지금 입력과 다르다 — 다시 미리 본다.
    await userEvent.type(fieldOf('사유', dialog), '!')
    expect(within(dialog).queryByRole('button', { name: '실행' })).not.toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: '미리 보기' }))
    await userEvent.click(await within(dialog).findByRole('button', { name: '실행' }))
    await waitFor(() => expect(onDone).toHaveBeenCalled())
    expect(actionApi.run).toHaveBeenCalledWith('o1', 'discontinue', { reason: '수요 없음!' })
    expect(await screen.findByText('「단종 처리」 를 실행했습니다.')).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('실행이 거절되면 창 안에 그 까닭을 보인다', async () => {
    const { ObjectActions } = await import('@/modules/actions/ObjectActions')
    actionApi.ofObject.mockResolvedValue([available({ inputs: [] })])
    actionApi.preview.mockRejectedValue(
      new ApiError(409, {
        error: {
          code: 'ACTIONS-0007',
          message: '실행하면 데이터 규칙 「단종 부품은 대체품이 있어야 한다」 에 맞지 않습니다.',
        },
      }),
    )
    render(<ObjectActions objectId="o1" onDone={() => {}} />)
    await userEvent.click(await screen.findByRole('button', { name: '단종 처리' }))
    await userEvent.click(screen.getByRole('button', { name: '미리 보기' }))
    expect(await screen.findByText(/에 맞지 않습니다/)).toBeInTheDocument()
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })

  it('못 보는 상대(id 가 빈 줄)가 여럿이어도 줄마다 「(볼 수 없는 객체)」 로 보인다', async () => {
    const { ObjectActions } = await import('@/modules/actions/ObjectActions')
    actionApi.ofObject.mockResolvedValue([available({ inputs: [] })])
    const hidden = {
      relation: 'uses',
      label: '쓴다',
      direction: 'out' as const,
      other_id: null,
      other_label: '(볼 수 없는 객체)',
    }
    actionApi.preview.mockResolvedValue(
      result({
        changes: [],
        linked: [],
        unlinked: [hidden, hidden, { ...hidden, other_id: 'o3', other_label: '내 모델' }],
        rule_warnings: [],
      }),
    )
    const errors = vi.spyOn(console, 'error').mockImplementation(() => {})
    try {
      render(<ObjectActions objectId="o1" onDone={() => {}} />)
      await userEvent.click(await screen.findByRole('button', { name: '단종 처리' }))
      const dialog = await screen.findByRole('dialog')
      await userEvent.click(within(dialog).getByRole('button', { name: '미리 보기' }))
      expect(
        await within(dialog).findAllByText('관계 해제: 쓴다 — (볼 수 없는 객체)'),
      ).toHaveLength(2)
      expect(within(dialog).getByText('관계 해제: 쓴다 — 내 모델')).toBeInTheDocument()
      expect(errors.mock.calls.flat().join(' ')).not.toMatch(/same key/)
    } finally {
      errors.mockRestore()
    }
  })
})

describe('정의 › 타입의 행동', () => {
  it('행동마다 실행할 사람 · 효과 · 조건 · 실행 수를, 깨진 행동은 그 까닭을', async () => {
    const { TypeActions } = await import('@/modules/actions/TypeActions')
    actionApi.list.mockResolvedValue([
      definition(),
      definition({
        id: 'a2',
        key: 'retire',
        label: '폐기',
        run_by: 'editors',
        is_active: false,
        broken: '효과 1: 이 타입에 칸 「stage」 이 없습니다.',
        conditions_text: '',
        runs: 0,
      }),
    ])
    render(
      <TypeActions
        typeSlug="part"
        typeLabel="부품"
        properties={[MEMO]}
        relationTypes={[REPLACED_BY]}
        types={[]}
      />,
    )
    expect(await screen.findByText('행동 2개')).toBeInTheDocument()
    expect(screen.getByText('소유 부서 관리자 · 시스템 관리자')).toBeInTheDocument()
    expect(
      screen.getByText(/단계 = 단종 · 실행할 수 있을 때: 단계 = 양산 · 실행 4번/),
    ).toBeInTheDocument()
    expect(screen.getByText('비활성')).toBeInTheDocument()
    expect(screen.getByText('실행 안 됨')).toBeInTheDocument()
    expect(screen.getByText(/이 타입에 칸 「stage」 이 없습니다/)).toBeInTheDocument()
  })

  it('시스템 관리자가 아니면(403) 오류가 아니라 그렇게 말한다', async () => {
    const { TypeActions } = await import('@/modules/actions/TypeActions')
    actionApi.list.mockRejectedValue(
      new ApiError(403, { error: { code: 'AUTH-0003', message: '시스템 관리자만' } }),
    )
    render(
      <TypeActions
        typeSlug="part"
        typeLabel="부품"
        properties={[]}
        relationTypes={[]}
        types={[]}
      />,
    )
    expect(await screen.findByText('행동의 정의는 시스템 관리자만 봅니다.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '행동 추가…' })).toBeNull()
  })

  it('원천이 관리하는 타입에는 행동을 두지 않는다고 말한다 — 탭이 비어 있지 않게', async () => {
    const { TypeActions } = await import('@/modules/actions/TypeActions')
    actionApi.list.mockResolvedValue([])
    render(
      <TypeActions
        typeSlug="part"
        typeLabel="부품"
        properties={[]}
        relationTypes={[]}
        types={[]}
        readOnly
      />,
    )
    expect(await screen.findByText(/이 타입에는 행동이 없습니다/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '행동 추가…' })).toBeNull()
  })

  it('새 행동 — 효과의 종류가 쓰지 않는 칸은 보내지 않고, 서버의 거절을 보인다', async () => {
    const { ActionEditDialog } = await import('@/modules/actions/ActionEditDialog')
    actionApi.create.mockRejectedValueOnce(
      new ApiError(422, {
        error: {
          code: 'ACTIONS-0003',
          message: '효과 2: 관계 추가는 상대를 선택하는 입력(객체)이 있어야 합니다.',
        },
      }),
    )
    actionApi.create.mockResolvedValueOnce(definition())
    const onSaved = vi.fn()
    render(
      <ActionEditDialog
        typeSlug="part"
        typeLabel="부품"
        properties={[MEMO]}
        relationTypes={[REPLACED_BY]}
        types={[{ slug: 'part', label: '부품', kind_class: 'reference' }]}
        onClose={() => {}}
        onSaved={onSaved}
      />,
    )
    expect(screen.getByText('행동 추가 — 부품')).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('이름'), '단종 처리')
    await userEvent.type(screen.getByLabelText('키'), 'discontinue')
    // 첫 효과는 첫 칸(메모)의 정한 값 — 값은 그 칸의 입력으로 적는다.
    await userEvent.type(fieldOf('메모'), '단종됨')

    await userEvent.click(screen.getByRole('button', { name: '효과 추가' }))
    await userEvent.selectOptions(screen.getByLabelText('효과 2 종류'), 'link')
    await userEvent.click(screen.getByRole('button', { name: '저장' }))
    expect(await screen.findByText(/관계 추가는 상대를 선택하는 입력/)).toBeInTheDocument()
    expect(onSaved).not.toHaveBeenCalled()

    await userEvent.click(screen.getByRole('button', { name: '입력 추가' }))
    await userEvent.type(screen.getByLabelText('입력 1 키'), 'successor')
    await userEvent.type(screen.getByLabelText('입력 1 이름'), '대체 부품')
    await userEvent.selectOptions(screen.getByLabelText('입력 1 종류'), 'object_ref')
    await userEvent.selectOptions(screen.getByLabelText('입력 1 가리키는 타입'), 'part')
    await userEvent.selectOptions(screen.getByLabelText('효과 2 상대'), 'successor')
    await userEvent.click(screen.getByRole('button', { name: '저장' }))
    await waitFor(() => expect(onSaved).toHaveBeenCalled())
    expect(actionApi.create).toHaveBeenLastCalledWith({
      type_slug: 'part',
      key: 'discontinue',
      label: '단종 처리',
      description: '',
      run_by: 'editors',
      conditions: [],
      inputs: [
        {
          key: 'successor',
          label: '대체 부품',
          data_type: 'object_ref',
          required: false,
          ref_type_slug: 'part',
        },
      ],
      effects: [
        { kind: 'set', field: 'memo', source: 'const', value: '단종됨' },
        { kind: 'link', relation: 'replaced_by', direction: 'out', input: 'successor' },
      ],
      check_rule_ids: [],
      is_active: true,
    })
  })
})

describe('보낼 모양', () => {
  it('sentEffect · sentInput — 종류가 쓰지 않는 칸을 떼고, 선택할 값을 다듬는다', async () => {
    const { sentEffect, sentInput, sourcesFor } = await import('@/modules/actions/ActionEditDialog')
    expect(
      sentEffect({ kind: 'set', field: 'due', source: 'today', value: 'x', input: 'y' }),
    ).toEqual({ kind: 'set', field: 'due', source: 'today' })
    expect(
      sentEffect({
        kind: 'notify',
        to: 'both',
        via_relation: '',
        via_property: 'owner',
        note: ' ',
      }),
    ).toEqual({ kind: 'notify', to: 'both', via_property: 'owner' })
    expect(sentEffect({ kind: 'unlink', relation: 'replaced_by', input: null })).toEqual({
      kind: 'unlink',
      relation: 'replaced_by',
      direction: 'out',
    })
    expect(
      sentInput({
        key: ' grade ',
        label: '등급',
        data_type: 'enum',
        required: true,
        enum_options: ['A', ' B', '', 'C '],
      }),
    ).toEqual({
      key: 'grade',
      label: '등급',
      data_type: 'enum',
      required: true,
      enum_options: ['A', 'B', 'C'],
    })
    expect(sourcesFor('status', undefined)).toEqual(['const'])
    expect(sourcesFor('tags', { ...MEMO, multi: true })).toEqual(['clear'])
    expect(sourcesFor('due', { ...MEMO, data_type: 'date', required: true })).toEqual([
      'const',
      'input',
      'today',
    ])
  })

  it('inputDefs · shownValue — 입력을 속성 폼의 칸으로, 값을 글로', async () => {
    const { inputDefs, shownValue } = await import('@/modules/actions/api')
    const [one] = inputDefs([
      {
        key: 'successor',
        label: '대체 부품',
        data_type: 'object_ref',
        required: true,
        ref_type_slug: 'part',
      },
    ])
    expect(one).toMatchObject({
      key: 'successor',
      label: '대체 부품',
      data_type: 'object_ref',
      required: true,
      multi: false,
      ref_type_slug: 'part',
      enum_options: null,
    })
    expect(shownValue(null)).toBe('(비어 있음)')
    expect(shownValue(true)).toBe('예')
    expect(shownValue(['a', 'b'])).toBe('a, b')
    expect(shownValue(3)).toBe('3')
  })
})
