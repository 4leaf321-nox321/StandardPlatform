/**
 * 서버 › 포털 연결 › 자동 파이프라인(ADR 0124) 화면이 지키는 것.
 *
 * - 서비스 계정의 상태와 빠진 것을 그대로 표시한다(화면에서 정하지 않는다).
 * - 과제 타입을 바꾸면 그 타입에 딸린 단계 칸 · 대응표 · 입력 칸을 비운다(다른 타입의 칸이
 *   남지 않게). 바꾼 것만 있으면 저장이 열린다.
 * - 대응표는 단계 칸의 값마다 계약 코드를 선택한다 — 「대응 없음」 이면 표에서 뺀다.
 * - 「표준 모양으로 생성」 은 결과 타입이 없을 때만, 과제 타입을 저장한 뒤에만.
 * - 미리 보기는 계약 코드가 없으면 「모름」.
 */

import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { AutopipeSetup } from '@/modules/autopipe/api'
import { AutopipePanel } from '@/modules/autopipe/AutopipePanel'

const autopipeApi = vi.hoisted(() => ({
  setup: vi.fn(),
  save: vi.fn(),
  makeResultType: vi.fn(),
}))
vi.mock('@/modules/autopipe/api', async (original) => ({
  ...(await original<typeof import('@/modules/autopipe/api')>()),
  autopipeApi,
}))

const task = {
  slug: 'task',
  label: '과제',
  key_policy: 'required',
  fields: [
    { key: 'stage', label: '단계', data_type: 'enum', enum_options: ['DV1', '양산'] },
    { key: 'spec', label: '사양', data_type: 'text', enum_options: [] },
  ],
}
const part = { slug: 'part', label: '부품', key_policy: 'optional', fields: [] }

function setup(over: Partial<AutopipeSetup> = {}): AutopipeSetup {
  return {
    service: {
      email: 'autopipe@example.local',
      account_found: true,
      user_id: 'u1',
      display_name: '자동 파이프라인',
      delegation_enabled: false,
      ready: false,
      problems: ['게이트웨이 위임이 꺼져 있습니다 — HEAX_SSO_SECRET 을 정하세요.'],
    },
    setting: {
      project_type: task,
      revision_key: 'stage',
      revision_map: { DV1: 'dv1' },
      input_keys: ['spec'],
      result_type: null,
      relation_slug: '',
      updated_at: null,
      updated_by_name: null,
    },
    problems: ['결과 타입을 정하지 않았습니다.'],
    service_identity: false,
    revision_codes: ['pre', 'dv1', 'dv2', 'mp'],
    types: [task, part],
    relations: [],
    preview: [
      {
        id: 'o1',
        key: 'BT-1',
        label: '배터리',
        status: 'active',
        raw_revision: 'DV1',
        revision: 'dv1',
        current: true,
      },
      {
        id: 'o2',
        key: 'BT-2',
        label: '충전기',
        status: 'active',
        raw_revision: '시험 중',
        revision: null,
        current: false,
      },
    ],
    raw_revision_values: ['DV1', '시험 중'],
    ...over,
  }
}

describe('서버 › 포털 연결 › 자동 파이프라인', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('서비스 계정의 상태 · 빠진 것 · 미리 보기를 표시한다', async () => {
    autopipeApi.setup.mockResolvedValue(setup())
    render(<AutopipePanel />)

    expect(await screen.findByText('autopipe@example.local')).toBeInTheDocument()
    expect(screen.getByText('사용할 수 없음')).toBeInTheDocument()
    expect(screen.getByText(/HEAX_SSO_SECRET 을 정하세요/)).toBeInTheDocument()
    expect(screen.getByText('결과 타입을 정하지 않았습니다.')).toBeInTheDocument()
    expect(screen.getByText('모름')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '저장' })).toBeDisabled()
  })

  it('대응표를 바꿔 저장한다 — 「대응 없음」 은 표에서 뺀다', async () => {
    autopipeApi.setup.mockResolvedValue(setup())
    autopipeApi.save.mockResolvedValue(setup())
    render(<AutopipePanel />)

    await userEvent.selectOptions(await screen.findByLabelText('양산 의 계약 코드'), 'mp')
    await userEvent.selectOptions(screen.getByLabelText('DV1 의 계약 코드'), '')
    await userEvent.click(screen.getByRole('button', { name: '저장' }))

    expect(autopipeApi.save).toHaveBeenCalledWith({
      project_type_slug: 'task',
      revision_key: 'stage',
      revision_map: { 양산: 'mp' },
      input_keys: ['spec'],
      result_type_slug: '',
      relation_slug: '',
    })
  })

  it('과제 타입을 바꾸면 딸린 칸을 비운다', async () => {
    autopipeApi.setup.mockResolvedValue(setup())
    autopipeApi.save.mockResolvedValue(setup())
    render(<AutopipePanel />)

    await userEvent.selectOptions(await screen.findByLabelText('과제 타입'), 'part')
    await userEvent.click(screen.getByRole('button', { name: '저장' }))

    expect(autopipeApi.save).toHaveBeenCalledWith(
      expect.objectContaining({
        project_type_slug: 'part',
        revision_key: '',
        revision_map: {},
        input_keys: [],
      }),
    )
  })

  it('「표준 모양으로 생성」 은 과제 타입을 저장한 뒤 결과 타입이 없을 때만', async () => {
    autopipeApi.setup.mockResolvedValue(setup())
    autopipeApi.makeResultType.mockResolvedValue(
      setup({
        setting: { ...setup().setting, result_type: { ...part, slug: 'auto_result' } },
        problems: [],
      }),
    )
    render(<AutopipePanel />)

    const make = await screen.findByRole('button', { name: '표준 모양으로 생성' })
    await userEvent.click(make)
    expect(autopipeApi.makeResultType).toHaveBeenCalledWith({
      slug: 'auto_result',
      label: '해석 결과',
      relation_slug: 'auto_result_of',
    })
    expect(
      await screen.findByText('엔진이 아직 결과를 적을 수 없습니다.', { exact: false }),
    ).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '표준 모양으로 생성' })).not.toBeInTheDocument()
  })

  it('과제 타입이 저장되지 않았으면 「표준 모양으로 생성」 을 막는다', async () => {
    autopipeApi.setup.mockResolvedValue(
      setup({ setting: { ...setup().setting, project_type: null, revision_key: '' } }),
    )
    render(<AutopipePanel />)

    expect(await screen.findByRole('button', { name: '표준 모양으로 생성' })).toBeDisabled()
  })
})
