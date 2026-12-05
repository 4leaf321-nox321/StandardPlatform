/**
 * 키 · slug 변경 창(ADR 0093) — **계획을 먼저 보이고, 막는 것이 있으면 변경하지 않는다.**
 *
 * 지키는 것: 바뀌는 자리 · 알아 둘 것 · 막는 것을 보이는가, 막는 것이 있으면 변경 단추가 서지
 * 않는가, 공개 타입은 통보 확인을 받는가, 값이 많은 키는 작업으로 계획하고 그 작업을 적용하는가,
 * 적용이 미리 본 계획의 지문을 싣고 「미리 본 뒤 바뀜」(ONTOLOGY-0114)이면 계획을 비우는가, 작업을
 * 기다리는 동안 Esc 로 닫히지 않고 「작업 화면에서 계속 보기」 · 닫힘이 묻기를 멈추는가.
 */

import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { RenameDialog } from '@/modules/ontology/RenameDialog'
import { ApiError } from '@/shared/api/client'

const ontologyApi = vi.hoisted(() => ({
  renameKey: vi.fn(),
  renameKeyJob: vi.fn(),
  renameType: vi.fn(),
  renameWide: vi.fn(),
  renameWideJob: vi.fn(),
}))
vi.mock('@/modules/ontology/api', () => ({ ontologyApi }))
const jobsApi = vi.hoisted(() => ({ apply: vi.fn(), waitFor: vi.fn() }))
vi.mock('@/modules/jobs/api', () => ({ jobsApi }))

function plan(over: Record<string, unknown> = {}) {
  return {
    kind: 'property',
    slug: 'part',
    key: 'w',
    to: 'weight',
    label: '부품 · 무게',
    applied: false,
    objects: 3,
    places: [
      { what: '객체 값', count: 3 },
      { what: '저장된 뷰(조건 · 통계 기준)', count: 1 },
    ],
    warnings: ['바깥에 적힌 것은 바꾸지 않습니다 — 정제 키트의 정의'],
    errors: [],
    core_consumers: [],
    snapshot_id: null,
    ...over,
  }
}

function open(kind: 'property' | 'type' = 'property') {
  const onDone = vi.fn()
  render(
    <RenameDialog
      kind={kind}
      slug="part"
      propertyKey={kind === 'property' ? 'w' : undefined}
      label="부품 · 무게"
      onDone={onDone}
      onClose={vi.fn()}
    />,
  )
  return onDone
}

/** 끝나지 않는 작업 — 받은 `signal` 을 남기고, 끊으면 `AbortError` 로 멈춘다. */
function endlessJob(): { signal: () => AbortSignal | undefined } {
  let seen: AbortSignal | undefined
  jobsApi.waitFor.mockImplementation(
    (_id: string, _tick: unknown, _poll: unknown, _giveUp: unknown, signal?: AbortSignal) => {
      seen = signal
      return new Promise((_resolve, reject) => {
        signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))
      })
    },
  )
  return { signal: () => seen }
}

/** 값이 많은 키라 작업으로 계획한다(ONTOLOGY-0105) — 그 작업을 기다리는 중까지. */
async function planAsJob(onClose = vi.fn()) {
  ontologyApi.renameKey.mockRejectedValueOnce(
    new ApiError(409, { error: { code: 'APP-ONTOLOGY-0105', message: '작업으로' } }),
  )
  ontologyApi.renameKeyJob.mockResolvedValue({ id: 'j1' })
  const job = endlessJob()
  const view = render(
    <MemoryRouter>
      <RenameDialog
        kind="property"
        slug="part"
        propertyKey="w"
        label="부품 · 무게"
        onDone={vi.fn()}
        onClose={onClose}
      />
    </MemoryRouter>,
  )
  await userEvent.type(screen.getByLabelText('새 키'), 'weight')
  await userEvent.click(screen.getByRole('button', { name: '계획 보기' }))
  await waitFor(() => expect(jobsApi.waitFor).toHaveBeenCalled())
  return { job, view, onClose }
}

describe('키 · slug 변경', () => {
  beforeEach(() => vi.clearAllMocks())

  it('계획을 보이고 변경하면 새 키를 넘긴다', async () => {
    ontologyApi.renameKey
      .mockResolvedValueOnce(plan())
      .mockResolvedValueOnce(plan({ applied: true, snapshot_id: 's1' }))
    const onDone = open()
    await userEvent.type(screen.getByLabelText('새 키'), 'weight')
    await userEvent.click(screen.getByRole('button', { name: '계획 보기' }))
    expect(ontologyApi.renameKey).toHaveBeenCalledWith('part', 'w', {
      to: 'weight',
      apply: false,
      accept_core: false,
    })
    expect(await screen.findByText('객체 값 3')).toBeInTheDocument()
    expect(screen.getByText(/정제 키트의 정의/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: '키 변경' }))
    await waitFor(() => expect(onDone).toHaveBeenCalledWith('weight'))
  })

  it('막는 것이 있으면 변경 단추가 서지 않는다', async () => {
    ontologyApi.renameKey.mockResolvedValue(
      plan({ errors: ['부품에 이미 키 「weight」 인 속성이 있습니다.'] }),
    )
    open()
    await userEvent.type(screen.getByLabelText('새 키'), 'weight')
    await userEvent.click(screen.getByRole('button', { name: '계획 보기' }))
    expect(await screen.findByText(/이미 키 「weight」/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '키 변경' })).toBeNull()
  })

  it('공개 타입은 통보 확인을 받아야 변경한다 — slug', async () => {
    ontologyApi.renameType
      .mockResolvedValueOnce(plan({ kind: 'type', key: null, core_consumers: ['MatNexus'] }))
      .mockResolvedValueOnce(plan({ kind: 'type', key: null, applied: true, to: 'component' }))
    const onDone = open('type')
    await userEvent.type(screen.getByLabelText('새 slug'), 'component')
    await userEvent.click(screen.getByRole('button', { name: '계획 보기' }))
    expect(await screen.findByText(/MatNexus/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'slug 변경' })).toBeNull()
    await userEvent.click(screen.getByRole('checkbox'))
    await userEvent.click(screen.getByRole('button', { name: 'slug 변경' }))
    expect(ontologyApi.renameType).toHaveBeenLastCalledWith('part', {
      to: 'component',
      apply: true,
      accept_core: true,
    })
    await waitFor(() => expect(onDone).toHaveBeenCalledWith('component'))
  })

  it('관계 종류 slug — 공개면 읽을 토큰이 없어도 통보 확인을 받는다(ADR 0108)', async () => {
    ontologyApi.renameWide
      .mockResolvedValueOnce(plan({ kind: 'relation', key: null, core: true }))
      .mockResolvedValueOnce(plan({ kind: 'relation', key: null, applied: true, to: 'made_of' }))
    const onDone = vi.fn()
    render(
      <RenameDialog kind="relation" slug="rel1" label="구성" onDone={onDone} onClose={vi.fn()} />,
    )
    expect(screen.getByText(/맺은 관계는 그대로 이어집니다/)).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('새 slug'), 'made_of')
    await userEvent.click(screen.getByRole('button', { name: '계획 보기' }))
    expect(ontologyApi.renameWide).toHaveBeenCalledWith('relation', 'rel1', undefined, {
      to: 'made_of',
      apply: false,
      accept_core: false,
    })
    expect(await screen.findByText(/외부에 공개 중입니다/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'slug 변경' })).toBeNull()
    await userEvent.click(screen.getByRole('checkbox'))
    await userEvent.click(screen.getByRole('button', { name: 'slug 변경' }))
    await waitFor(() => expect(onDone).toHaveBeenCalledWith('made_of'))
  })

  it('관계가 많은 관계 속성 키는 그 주소의 작업으로 계획한다', async () => {
    ontologyApi.renameWide.mockRejectedValueOnce(
      new ApiError(409, { error: { code: 'APP-ONTOLOGY-0105', message: '작업으로' } }),
    )
    ontologyApi.renameWideJob.mockResolvedValue({ id: 'j1' })
    jobsApi.waitFor.mockResolvedValueOnce({
      status: 'done',
      result: plan({ kind: 'relation_property', key: 'qty' }),
    })
    render(
      <RenameDialog
        kind="relation_property"
        slug="bom"
        propertyKey="qty"
        label="구성 · 수량"
        onDone={vi.fn()}
        onClose={vi.fn()}
      />,
    )
    await userEvent.type(screen.getByLabelText('새 키'), 'quantity')
    await userEvent.click(screen.getByRole('button', { name: '계획 보기' }))
    await waitFor(() => expect(ontologyApi.renameWideJob).toHaveBeenCalled())
    expect(ontologyApi.renameWideJob.mock.calls[0].slice(0, 3)).toEqual([
      'relation_property',
      'bom',
      'qty',
    ])
    expect(await screen.findByRole('button', { name: '키 변경' })).toBeInTheDocument()
  })

  it('값이 많은 키는 작업으로 계획하고 그 작업을 적용한다', async () => {
    ontologyApi.renameKey
      .mockResolvedValueOnce(plan())
      .mockRejectedValueOnce(
        new ApiError(409, { error: { code: 'APP-ONTOLOGY-0105', message: '작업으로' } }),
      )
    ontologyApi.renameKeyJob.mockResolvedValue({ id: 'j1' })
    jobsApi.apply.mockResolvedValue({ id: 'j2' })
    jobsApi.waitFor
      .mockResolvedValueOnce({ status: 'done', result: plan() })
      .mockResolvedValueOnce({ status: 'done', result: plan({ applied: true }) })
    const onDone = open()
    await userEvent.type(screen.getByLabelText('새 키'), 'weight')
    await userEvent.click(screen.getByRole('button', { name: '계획 보기' }))
    await userEvent.click(await screen.findByRole('button', { name: '키 변경' }))
    await waitFor(() => expect(ontologyApi.renameKeyJob).toHaveBeenCalled())
    expect(ontologyApi.renameKeyJob.mock.calls[0][2].apply).toBe(false)
    await userEvent.click(await screen.findByRole('button', { name: '키 변경' }))
    await waitFor(() => expect(jobsApi.apply).toHaveBeenCalledWith('j1'))
    await waitFor(() => expect(onDone).toHaveBeenCalledWith('weight'))
  })

  it('적용은 미리 본 계획의 지문을 싣는다 — 계획 보기에는 싣지 않는다', async () => {
    ontologyApi.renameKey
      .mockResolvedValueOnce(plan({ fingerprint: 'fp-1' }))
      .mockResolvedValueOnce(plan({ applied: true, fingerprint: 'fp-1' }))
    const onDone = open()
    await userEvent.type(screen.getByLabelText('새 키'), 'weight')
    await userEvent.click(screen.getByRole('button', { name: '계획 보기' }))
    await userEvent.click(await screen.findByRole('button', { name: '키 변경' }))
    await waitFor(() => expect(onDone).toHaveBeenCalledWith('weight'))
    expect(ontologyApi.renameKey.mock.calls[0][2]).not.toHaveProperty('expected_fingerprint')
    expect(ontologyApi.renameKey.mock.calls[1][2]).toEqual({
      to: 'weight',
      apply: true,
      accept_core: false,
      expected_fingerprint: 'fp-1',
    })
  })

  it('미리 본 뒤 바뀌었으면(ONTOLOGY-0114) 그 말을 보이고 계획을 비워 다시 보게 한다', async () => {
    ontologyApi.renameKey
      .mockResolvedValueOnce(plan({ fingerprint: 'fp-1' }))
      .mockRejectedValueOnce(
        new ApiError(409, {
          error: {
            code: 'APP-ONTOLOGY-0114',
            message: '미리 본 뒤 바뀌었습니다 — 다시 미리 보세요.',
          },
        }),
      )
      .mockResolvedValueOnce(plan({ objects: 5, fingerprint: 'fp-2' }))
    const onDone = open()
    await userEvent.type(screen.getByLabelText('새 키'), 'weight')
    await userEvent.click(screen.getByRole('button', { name: '계획 보기' }))
    await userEvent.click(await screen.findByRole('button', { name: '키 변경' }))
    expect(await screen.findByText(/미리 본 뒤 바뀌었습니다/)).toBeInTheDocument()
    // 옛 계획은 비운다 — 「키 변경」 이 아니라 「계획 보기」 가 선다.
    expect(screen.queryByText('객체 값 3')).toBeNull()
    expect(screen.queryByRole('button', { name: '키 변경' })).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: '계획 보기' }))
    await waitFor(() => expect(ontologyApi.renameKey).toHaveBeenCalledTimes(3))
    expect(ontologyApi.renameKey.mock.calls[2][2].apply).toBe(false)
    expect(await screen.findByRole('button', { name: '키 변경' })).toBeInTheDocument()
    expect(onDone).not.toHaveBeenCalled()
  })

  it('작업을 기다리는 동안은 Esc 로 닫히지 않고, 「작업 화면에서 계속 보기」 가 묻기를 멈추고 그 작업으로 간다', async () => {
    const { job, onClose } = await planAsJob()
    await userEvent.keyboard('{Escape}')
    expect(onClose).not.toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: '취소' })).toBeNull()
    const leave = screen.getByRole('link', { name: '작업 화면에서 계속 보기' })
    expect(leave).toHaveAttribute('href', '/jobs?job=j1')
    expect(job.signal()?.aborted).toBe(false)
    await userEvent.click(leave)
    expect(job.signal()?.aborted).toBe(true)
    expect(onClose).toHaveBeenCalled()
    expect(screen.queryByText(/Aborted/)).toBeNull()
  })

  it('창이 닫히면(언마운트) 작업 묻기를 멈춘다', async () => {
    const { job, view } = await planAsJob()
    view.unmount()
    expect(job.signal()?.aborted).toBe(true)
  })
})
