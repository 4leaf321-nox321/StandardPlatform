/**
 * 데이터 규칙 화면(ADR 0120)이 지키는 것.
 *
 * - 저장 창은 **미리 보기를 본 뒤에만** 저장한다 — 무엇이든 바꾸면 다시 미리 본다.
 * - 데이터 품질의 구역은 규칙마다 수(볼 수 없으면 —)와 지난 확인을 말하고, 펼치면 위반 객체와
 *   단추를 보인다. 규칙이 없고 만들 수도 없는 사람에게는 자리를 띄우지 않는다.
 * - 객체 상세는 위반 중인 규칙과 근거를 띠로, 없으면 아무것도.
 */

import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { DataRule } from '@/modules/rules/api'

const ruleApi = vi.hoisted(() => ({
  list: vi.fn(),
  get: vi.fn(),
  preview: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  remove: vi.fn(),
  check: vi.fn(),
  watch: vi.fn(),
  ofObject: vi.fn(),
}))
vi.mock('@/modules/rules/api', async (original) => ({
  ...(await original<typeof import('@/modules/rules/api')>()),
  ruleApi,
}))
vi.mock('@/shared/auth/AuthContext', () => ({
  useAuth: () => ({
    user: {
      home_workspace_slug: 'qa',
      is_system_admin: false,
      memberships: [{ slug: 'qa', name: '품질팀', path: '품질팀', role: 'manager' }],
    },
  }),
}))
vi.mock('@/modules/workspaces/OwnerWorkspacePicker', () => ({
  OwnerWorkspacePicker: ({ value }: { value: string | null }) => <span>부서 {value}</span>,
}))

const conditions = [
  { field: 'stage', op: 'eq' as const, value: '양산' },
  { field: 'spec_doc', op: 'empty' as const, value: '' },
]

function rule(over: Partial<DataRule> = {}): DataRule {
  return {
    id: 'r1',
    type_slug: 'part',
    type_label: '부품',
    name: '양산인데 규격서 없음',
    basis: '규정 4.2',
    severity: 'warning',
    conditions,
    summary: '단계 = 양산 · 규격서 = ∅',
    workspace_slug: 'qa',
    workspace_label: '품질팀',
    is_active: true,
    via: 'screen',
    created_by: '김품질',
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-01T00:00:00Z',
    can_edit: true,
    watching: true,
    list_url: '/o/part?f.stage.eq=양산',
    violations: 3,
    over: false,
    last_run: {
      started_at: '2026-12-02T05:20:00Z',
      finished_at: '2026-12-02T05:20:01Z',
      reason: 'timer',
      state: 'ok',
      total: 3,
      new: 1,
      gone: 0,
      baseline: false,
      seconds: 0.4,
      message: '',
    },
    trend: [2, 2, 3],
    ...over,
  }
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('데이터 규칙으로 저장', () => {
  it('미리 보기를 본 뒤에만 저장하고, 이름을 바꾸면 다시 미리 본다', async () => {
    const { SaveRuleDialog } = await import('@/modules/rules/SaveRuleDialog')
    ruleApi.preview.mockResolvedValue({
      scope: '품질팀 부서가 가진 객체',
      summary: '단계 = 양산 · 규격서 = ∅',
      matching: 30,
      total_objects: 40,
      sample: [{ id: 'o1', type_slug: 'part', label: '볼트' }],
      notes: ['범위의 절반이 넘게(30/40) 맞습니다 — 조건이 거꾸로가 아닌지 먼저 확인하세요.'],
    })
    ruleApi.create.mockResolvedValue({ saved: true, rule: rule() })
    const onSaved = vi.fn()
    render(
      <MemoryRouter>
        <SaveRuleDialog
          typeSlug="part"
          conditions={conditions}
          droppedQuery="볼트"
          onClose={() => {}}
          onSaved={onSaved}
        />
      </MemoryRouter>,
    )
    expect(screen.getByText(/검색어 「볼트」 는 규칙에 담기지 않습니다/)).toBeInTheDocument()
    // 부서 관리자는 전사 규칙을 선택할 수 없다 — 자기 부서가 기본.
    expect(screen.queryByText('전사 규칙')).not.toBeInTheDocument()
    expect(screen.getByText('부서 qa')).toBeInTheDocument()

    await userEvent.type(screen.getByLabelText('이름'), '양산인데 규격서 없음')
    await userEvent.click(screen.getByRole('button', { name: '미리 보기' }))
    await waitFor(() => expect(screen.getByText(/지금 맞는 객체 30건/)).toBeInTheDocument())
    expect(screen.getByText(/조건이 거꾸로가 아닌지/)).toBeInTheDocument()
    expect(ruleApi.preview).toHaveBeenCalledWith(
      expect.objectContaining({ type_slug: 'part', conditions, workspace_slug: 'qa' }),
    )
    expect(ruleApi.create).not.toHaveBeenCalled()

    // 바꾸면 미리 본 것이 아니다.
    await userEvent.type(screen.getByLabelText('이름'), '!')
    expect(screen.getByRole('button', { name: '미리 보기' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: '미리 보기' }))
    await userEvent.click(await screen.findByRole('button', { name: '저장' }))
    await waitFor(() => expect(onSaved).toHaveBeenCalled())
    expect(ruleApi.create).toHaveBeenCalledWith(
      expect.objectContaining({ name: '양산인데 규격서 없음!', severity: 'warning' }),
    )
  })
})

describe('데이터 품질의 데이터 규칙 구역', () => {
  it('규칙마다 수와 지난 확인을 말하고, 펼치면 위반 객체와 단추', async () => {
    const { DataRulesSection } = await import('@/modules/rules/DataRulesSection')
    ruleApi.list.mockResolvedValue({
      rules: [rule(), rule({ id: 'r2', name: '못 보는 칸', violations: null, last_run: null })],
      can_create: true,
    })
    ruleApi.get.mockResolvedValue({
      ...rule(),
      objects: [
        { id: 'o1', type_slug: 'part', label: '볼트', first_seen_at: '2026-12-02T05:20:00Z' },
      ],
      runs: [],
      hidden_note: null,
    })
    ruleApi.check.mockResolvedValue({ status: 'queued' })
    render(
      <MemoryRouter>
        <DataRulesSection />
      </MemoryRouter>,
    )
    expect(await screen.findByText('양산인데 규격서 없음')).toBeInTheDocument()
    expect(screen.getByText('3건')).toBeInTheDocument()
    expect(screen.getByText('—')).toBeInTheDocument()
    expect(screen.getByText(/새 위반 1건/)).toBeInTheDocument()
    expect(screen.getByText(/아직 확인 전/)).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: /양산인데 규격서 없음/ }))
    expect(await screen.findByRole('link', { name: /볼트/ })).toHaveAttribute('href', '/o/part/o1')
    expect(screen.getByRole('link', { name: '목록에서 보기' })).toHaveAttribute(
      'href',
      '/o/part?f.stage.eq=양산',
    )
    await userEvent.click(screen.getByRole('button', { name: '지금 확인' }))
    await waitFor(() => expect(ruleApi.check).toHaveBeenCalledWith('r1'))
    expect(await screen.findByText(/확인을 시작했습니다/)).toBeInTheDocument()

    // 이름 · 근거 · 심각도만 수정한다 — 조건은 목록에서 새 규칙으로.
    ruleApi.update.mockResolvedValue(rule())
    await userEvent.click(screen.getByRole('button', { name: '수정' }))
    expect(screen.getByText(/조건을 바꾸려면/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('radio', { name: '주의' }))
    await userEvent.click(screen.getByRole('button', { name: '저장' }))
    await waitFor(() =>
      expect(ruleApi.update).toHaveBeenCalledWith('r1', {
        name: '양산인데 규격서 없음',
        basis: '규정 4.2',
        severity: 'info',
      }),
    )
  })

  it('규칙이 없으면 만드는 길을 한 줄로, 만들 수 없는 사람에게는 아무것도', async () => {
    const { DataRulesSection } = await import('@/modules/rules/DataRulesSection')
    ruleApi.list.mockResolvedValue({ rules: [], can_create: true })
    const { unmount } = render(
      <MemoryRouter>
        <DataRulesSection />
      </MemoryRouter>,
    )
    expect(await screen.findByText(/데이터 규칙으로 저장/)).toBeInTheDocument()
    unmount()

    ruleApi.list.mockResolvedValue({ rules: [], can_create: false })
    render(
      <MemoryRouter>
        <DataRulesSection />
      </MemoryRouter>,
    )
    await waitFor(() => expect(ruleApi.list).toHaveBeenCalledTimes(2))
    expect(screen.queryByText('데이터 규칙')).not.toBeInTheDocument()
  })
})

describe('객체 상세의 위반 띠', () => {
  it('위반 중인 규칙과 근거를, 없으면 아무것도', async () => {
    const { RuleViolations } = await import('@/modules/rules/RuleViolations')
    ruleApi.ofObject.mockResolvedValue([
      {
        rule_id: 'r1',
        name: '양산인데 규격서 없음',
        basis: '규정 4.2',
        severity: 'warning',
        first_seen_at: null,
      },
    ])
    const { unmount } = render(
      <MemoryRouter>
        <RuleViolations objectId="o1" />
      </MemoryRouter>,
    )
    expect(await screen.findByText('양산인데 규격서 없음')).toBeInTheDocument()
    expect(screen.getByText('(근거: 규정 4.2)')).toBeInTheDocument()
    unmount()

    ruleApi.ofObject.mockResolvedValue([])
    const { container } = render(
      <MemoryRouter>
        <RuleViolations objectId="o2" />
      </MemoryRouter>,
    )
    await waitFor(() => expect(ruleApi.ofObject).toHaveBeenCalledWith('o2'))
    expect(container).toBeEmptyDOMElement()
  })

  it('저장하면(수정한 때가 바뀌면) 다시 묻고, 지난 확인으로 갈음한 것은 그렇게 밝힌다', async () => {
    const { RuleViolations } = await import('@/modules/rules/RuleViolations')
    ruleApi.ofObject.mockReset()
    ruleApi.ofObject.mockResolvedValue([
      {
        rule_id: 'r1',
        name: '양산인데 규격서 없음',
        basis: '',
        severity: 'warning',
        first_seen_at: '2026-12-17T05:00:00Z',
        checked_now: false,
      },
    ])
    const { rerender } = render(
      <MemoryRouter>
        <RuleViolations objectId="o1" version="2026-12-18T01:00:00Z" />
      </MemoryRouter>,
    )
    expect(await screen.findByText(/지난 확인 기준/)).toBeInTheDocument()
    expect(ruleApi.ofObject).toHaveBeenCalledTimes(1)

    ruleApi.ofObject.mockResolvedValue([])
    rerender(
      <MemoryRouter>
        <RuleViolations objectId="o1" version="2026-12-18T01:05:00Z" />
      </MemoryRouter>,
    )
    await waitFor(() => expect(ruleApi.ofObject).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(screen.queryByText('양산인데 규격서 없음')).not.toBeInTheDocument())
  })
})

describe('정의 › 타입의 데이터 규칙', () => {
  it('그 타입의 규칙을 수와 함께, 없으면 아무것도', async () => {
    const { TypeRules } = await import('@/modules/rules/TypeRules')
    ruleApi.list.mockResolvedValue({ rules: [rule()], can_create: true })
    const { unmount } = render(
      <MemoryRouter>
        <TypeRules typeSlug="part" />
      </MemoryRouter>,
    )
    expect(await screen.findByText('데이터 규칙 1개')).toBeInTheDocument()
    expect(screen.getByText('위반 3건')).toBeInTheDocument()
    expect(ruleApi.list).toHaveBeenCalledWith('part')
    unmount()

    ruleApi.list.mockResolvedValue({ rules: [], can_create: true })
    const { container } = render(
      <MemoryRouter>
        <TypeRules typeSlug="bolt" />
      </MemoryRouter>,
    )
    await waitFor(() => expect(ruleApi.list).toHaveBeenCalledWith('bolt'))
    expect(container).toBeEmptyDOMElement()
  })
})
