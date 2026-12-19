/**
 * 고를 값 다루기가 지키는 것 — **몇 개가 함께 바뀌는지 먼저 말하고, 승격은 계획을 보고 누른다.**
 * 값이 많으면(ONTOLOGY-0125) 같은 내용으로 계획 작업을 세우고, 적용은 그 작업을 적용한다.
 */

import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { ObjectType, PropertyDef } from '@/modules/ontology/api'
import { ApiError } from '@/shared/api/client'

const ontologyApi = vi.hoisted(() => ({
  renameOption: vi.fn(),
  renameOptionJob: vi.fn(),
  renameInterfaceOption: vi.fn(),
  renameInterfaceOptionJob: vi.fn(),
  promoteProperty: vi.fn(),
  promotePropertyJob: vi.fn(),
}))
vi.mock('@/modules/ontology/api', () => ({ ontologyApi }))
const jobsApi = vi.hoisted(() => ({ apply: vi.fn(), waitFor: vi.fn() }))
vi.mock('@/modules/jobs/api', () => ({ jobsApi }))

/** 값이 많다는 답 — 작업으로 가라. */
const TOO_MANY = () =>
  new ApiError(409, { error: { code: 'APP-ONTOLOGY-0125', message: '작업으로' } })

const TYPE = { slug: 'part', label: '부품' } as ObjectType
const PROPERTY = {
  key: 'material',
  label: '재질',
  data_type: 'enum',
  enum_options: ['스틸', '고무'],
} as PropertyDef
const BOOKS = [
  {
    slug: 'material_book',
    label: '재질',
    kind_class: 'reference',
    is_active: true,
    object_count: 2,
  },
] as ObjectType[]

async function mount(interfaceSlug?: string) {
  const { EnumOptionsPanel } = await import('@/modules/ontology/EnumOptionsPanel')
  const onChanged = vi.fn()
  const onPromoted = vi.fn()
  render(
    <MemoryRouter>
      <EnumOptionsPanel
        type={interfaceSlug ? undefined : TYPE}
        interfaceSlug={interfaceSlug}
        property={PROPERTY}
        types={BOOKS}
        onChanged={onChanged}
        onPromoted={onPromoted}
      />
    </MemoryRouter>,
  )
  return { onChanged, onPromoted }
}

async function typeNewName(name: string) {
  await userEvent.click(screen.getAllByRole('button', { name: /이름 변경/ })[0])
  const input = await screen.findByLabelText('새 이름')
  await userEvent.clear(input)
  await userEvent.type(input, name)
}

function renamed(over: Record<string, unknown> = {}) {
  return {
    applied: false,
    from_value: '스틸',
    to_value: '강',
    objects_with_value: 30000,
    errors: [],
    restrictions: 0,
    fingerprint: 'f1',
    ...over,
  }
}

describe('선택할 값 다루기', () => {
  beforeEach(() => vi.clearAllMocks())

  it('이름 변경 — 몇 개가 함께 바뀌는지 본 뒤에 바꾼다', async () => {
    ontologyApi.renameOption
      .mockResolvedValueOnce({
        applied: false,
        from_value: '스틸',
        to_value: '강',
        objects_with_value: 7,
        errors: [],
      })
      .mockResolvedValueOnce({
        applied: true,
        from_value: '스틸',
        to_value: '강',
        objects_with_value: 7,
        errors: [],
      })
    const { onChanged } = await mount()
    await userEvent.click(screen.getAllByRole('button', { name: /이름 변경/ })[0])
    const input = await screen.findByLabelText('새 이름')
    await userEvent.clear(input)
    await userEvent.type(input, '강')
    await userEvent.click(screen.getByRole('button', { name: /몇 개가 바뀌는지 보기/ }))
    expect(await screen.findByText(/저장된 값 7개/)).toBeInTheDocument()
    expect(ontologyApi.renameOption).toHaveBeenCalledWith('part', 'material', {
      from: '스틸',
      to: '강',
      apply: false,
    })
    await userEvent.click(screen.getByRole('button', { name: /바꾸기 — 저장값 7개 포함/ }))
    await waitFor(() =>
      expect(ontologyApi.renameOption).toHaveBeenLastCalledWith('part', 'material', {
        from: '스틸',
        to: '강',
        apply: true,
      }),
    )
    // 바뀐 것을 부모에게 알리고, 이 판의 목록도 바로 새 이름이다 — 옛 정의로 「저장」 을 눌러
    // 되돌리는 구멍을 막는다.
    expect(onChanged).toHaveBeenCalledWith({ from: '스틸', to: '강' })
    expect(await screen.findByText('강')).toBeInTheDocument()
    expect(screen.queryByText('스틸')).not.toBeInTheDocument()
  })

  it('이름 변경 — 함께 바뀌는 열람 제한 규칙이 있으면 그 수를 말한다', async () => {
    ontologyApi.renameOption.mockResolvedValueOnce({
      applied: false,
      from_value: '스틸',
      to_value: '강',
      objects_with_value: 7,
      errors: [],
      restrictions: 2,
    })
    await mount()
    await userEvent.click(screen.getAllByRole('button', { name: /이름 변경/ })[0])
    const input = await screen.findByLabelText('새 이름')
    await userEvent.clear(input)
    await userEvent.type(input, '강')
    await userEvent.click(screen.getByRole('button', { name: /몇 개가 바뀌는지 보기/ }))
    expect(await screen.findByText(/열람 제한 규칙 2개/)).toBeInTheDocument()
  })

  it('승격 — 계획(값마다 새로/재사용, 옮길 수)을 보고 누른다', async () => {
    const plan = {
      applied: false,
      target_slug: 'material_book',
      target_label: '재질',
      target_new: false,
      options: [
        { value: '스틸', action: 'reuse', object_id: 'x', objects_with_value: 7 },
        { value: '고무', action: 'create', object_id: null, objects_with_value: 2 },
      ],
      errors: [],
      warnings: [],
      snapshot_id: null,
    }
    ontologyApi.promoteProperty
      .mockResolvedValueOnce(plan)
      .mockResolvedValueOnce({ ...plan, applied: true, snapshot_id: 's' })
    const { onPromoted } = await mount()
    await userEvent.click(screen.getByRole('button', { name: /코드표로 승격/ }))
    await userEvent.click(await screen.findByRole('button', { name: '계획 보기' }))
    expect(await screen.findByText('있는 것에 붙임')).toBeInTheDocument()
    expect(screen.getByText('새로 만듦')).toBeInTheDocument()
    expect(ontologyApi.promoteProperty).toHaveBeenCalledWith('part', 'material', {
      target_type_slug: 'material_book',
      apply: false,
    })
    await userEvent.click(screen.getByRole('button', { name: /승격 — 저장값 9개 옮김/ }))
    await waitFor(() => expect(onPromoted).toHaveBeenCalled())
  })

  it('계획에 오류가 있으면 승격 단추가 안 선다', async () => {
    ontologyApi.promoteProperty.mockResolvedValue({
      applied: false,
      target_slug: 'material_book',
      target_label: '재질',
      target_new: false,
      options: [],
      errors: ['선택할 값에 없는 저장값이 있습니다: 청동'],
      warnings: [],
      snapshot_id: null,
    })
    await mount()
    await userEvent.click(screen.getByRole('button', { name: /코드표로 승격/ }))
    await userEvent.click(await screen.findByRole('button', { name: '계획 보기' }))
    expect(await screen.findByText(/청동/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /승격 —/ })).not.toBeInTheDocument()
  })

  it('값이 많은 이름 변경은 작업으로 계획하고 그 작업을 적용한다', async () => {
    ontologyApi.renameOption.mockRejectedValueOnce(TOO_MANY())
    ontologyApi.renameOptionJob.mockResolvedValue({ id: 'j1' })
    jobsApi.apply.mockResolvedValue({ id: 'j2' })
    jobsApi.waitFor
      .mockResolvedValueOnce({ status: 'done', result: renamed() })
      .mockResolvedValueOnce({ status: 'done', result: renamed({ applied: true }) })
    const { onChanged } = await mount()
    await typeNewName('강')
    await userEvent.click(screen.getByRole('button', { name: /몇 개가 바뀌는지 보기/ }))
    // 계획은 작업으로 — 늘 계획부터(`apply=false`).
    await waitFor(() =>
      expect(ontologyApi.renameOptionJob).toHaveBeenCalledWith('part', 'material', {
        from: '스틸',
        to: '강',
        apply: false,
      }),
    )
    expect(await screen.findByText(/저장된 값 30000개/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /바꾸기 — 저장값 30000개 포함/ }))
    // 적용은 그 계획 작업을 적용한다 — 요청 안에서 다시 바꾸지 않는다.
    await waitFor(() => expect(jobsApi.apply).toHaveBeenCalledWith('j1'))
    expect(ontologyApi.renameOption).toHaveBeenCalledTimes(1)
    await waitFor(() => expect(onChanged).toHaveBeenCalledWith({ from: '스틸', to: '강' }))
  })

  it('공통 속성의 값이 많은 이름 변경은 인터페이스 주소의 작업으로 계획한다', async () => {
    ontologyApi.renameInterfaceOption.mockRejectedValueOnce(TOO_MANY())
    ontologyApi.renameInterfaceOptionJob.mockResolvedValue({ id: 'j1' })
    jobsApi.waitFor.mockResolvedValueOnce({ status: 'done', result: renamed() })
    await mount('site')
    await typeNewName('강')
    await userEvent.click(screen.getByRole('button', { name: /몇 개가 바뀌는지 보기/ }))
    await waitFor(() =>
      expect(ontologyApi.renameInterfaceOptionJob).toHaveBeenCalledWith('site', 'material', {
        from: '스틸',
        to: '강',
        apply: false,
      }),
    )
    expect(
      await screen.findByRole('button', { name: /바꾸기 — 저장값 30000개 포함/ }),
    ).toBeInTheDocument()
  })

  it('작업의 적용이 멈추면 계획을 비워 다시 보게 한다', async () => {
    ontologyApi.renameOption.mockRejectedValueOnce(TOO_MANY())
    ontologyApi.renameOptionJob.mockResolvedValue({ id: 'j1' })
    jobsApi.apply.mockResolvedValue({ id: 'j2' })
    jobsApi.waitFor
      .mockResolvedValueOnce({ status: 'done', result: renamed() })
      .mockResolvedValueOnce({ status: 'failed', error: '미리 본 것과 달라졌습니다' })
    const { onChanged } = await mount()
    await typeNewName('강')
    await userEvent.click(screen.getByRole('button', { name: /몇 개가 바뀌는지 보기/ }))
    await userEvent.click(
      await screen.findByRole('button', { name: /바꾸기 — 저장값 30000개 포함/ }),
    )
    expect(await screen.findByText(/미리 본 것과 달라졌습니다/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /몇 개가 바뀌는지 보기/ })).toBeInTheDocument()
    expect(onChanged).not.toHaveBeenCalled()
  })

  it('옮길 값이 많은 승격은 작업으로 계획하고 그 작업을 적용한다', async () => {
    const plan = {
      applied: false,
      target_slug: 'material_book',
      target_label: '재질',
      target_new: false,
      options: [{ value: '스틸', action: 'reuse', object_id: 'x', objects_with_value: 25000 }],
      errors: [],
      warnings: [],
      snapshot_id: null,
      fingerprint: 'f2',
    }
    ontologyApi.promoteProperty.mockRejectedValueOnce(TOO_MANY())
    ontologyApi.promotePropertyJob.mockResolvedValue({ id: 'p1' })
    jobsApi.apply.mockResolvedValue({ id: 'p2' })
    jobsApi.waitFor.mockResolvedValueOnce({ status: 'done', result: plan }).mockResolvedValueOnce({
      status: 'done',
      result: { ...plan, applied: true, snapshot_id: 's' },
    })
    const { onPromoted } = await mount()
    await userEvent.click(screen.getByRole('button', { name: /코드표로 승격/ }))
    await userEvent.click(await screen.findByRole('button', { name: '계획 보기' }))
    await waitFor(() =>
      expect(ontologyApi.promotePropertyJob).toHaveBeenCalledWith('part', 'material', {
        target_type_slug: 'material_book',
        apply: false,
      }),
    )
    await userEvent.click(await screen.findByRole('button', { name: /승격 — 저장값 25000개 옮김/ }))
    await waitFor(() => expect(jobsApi.apply).toHaveBeenCalledWith('p1'))
    await waitFor(() => expect(onPromoted).toHaveBeenCalled())
    expect(ontologyApi.promoteProperty).toHaveBeenCalledTimes(1)
  })
})
