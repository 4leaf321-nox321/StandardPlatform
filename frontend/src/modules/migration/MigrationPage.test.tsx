/**
 * 데이터 이관 화면(ADR 0104) — 내보내기는 작업을 기다려 셈 · 경고와 다운로드를 보이고, 가져오기는
 * 계획을 읽힌 뒤 없는 부서의 부서 맞춤표를 정해 미리 본 그 지문으로 적용한다. 오류가 있으면
 * 적용하지 않고, 미리 본 계획대로 적용할 수 없으면(409 MIGRATION-0012 · 적용 작업의 0008) 「다시
 * 미리 보기」 를 보인다. 맞춤표는 새 객체에만 쓰이고, 손대지 않은 부서(「맞추지 않음」)는 보내지 않는다.
 */

import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { Job } from '@/modules/jobs/api'
import { ApiError } from '@/shared/api/client'

const migrationApi = vi.hoisted(() => ({
  exportPackage: vi.fn(),
  importPackage: vi.fn(),
  apply: vi.fn(),
}))
vi.mock('@/modules/migration/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/modules/migration/api')>()),
  migrationApi,
}))
const jobsApi = vi.hoisted(() => ({
  waitFor: vi.fn(),
  download: vi.fn(),
  kinds: vi.fn(),
  get: vi.fn(),
}))
vi.mock('@/modules/jobs/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/modules/jobs/api')>()),
  jobsApi,
}))
const ontologyApi = vi.hoisted(() => ({ groups: vi.fn() }))
vi.mock('@/modules/ontology/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/modules/ontology/api')>()),
  ontologyApi,
}))
const workspaceApi = vi.hoisted(() => ({ options: vi.fn() }))
vi.mock('@/modules/workspaces/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/modules/workspaces/api')>()),
  workspaceApi,
}))
// 부서 피커는 포털 · 검색이 있는 컴포넌트다 — 여기서 보는 것은 화면의 흐름이라 고르기만 한다.
vi.mock('@/shared/components/SearchablePicker', () => ({
  SearchablePicker: ({
    ariaLabel,
    options,
    value,
    onChange,
  }: {
    ariaLabel: string
    options: { value: string; label: string }[]
    value: string | null
    onChange: (value: string) => void
  }) => (
    <select
      aria-label={ariaLabel}
      value={value ?? ''}
      onChange={(event) => onChange(event.target.value)}
    >
      {options.map((one) => (
        <option key={one.value} value={one.value}>
          {one.label}
        </option>
      ))}
    </select>
  ),
}))

function job(id: string, kind: string, over: Partial<Job> = {}): Job {
  return {
    id,
    kind,
    kind_label: kind,
    status: 'done',
    params: {},
    progress: { stage: '', done: 0, total: 0 },
    result: null,
    error: null,
    parent_id: null,
    input_file_name: null,
    has_output: false,
    requested_by_name: '관리자',
    workspace_slug: null,
    cancel_requested: false,
    attempts: 1,
    created_at: '2026-12-05T09:00:00+09:00',
    started_at: null,
    finished_at: null,
    ...over,
  }
}

function group(slug: string, label: string, parent_slug: string | null = null) {
  return {
    id: slug,
    slug,
    label,
    parent_slug,
    icon: 'box',
    audience: 'everyone',
    sort_order: 0,
    is_active: true,
  }
}

function plan(over: Record<string, unknown> = {}) {
  return {
    format: 'sp-migration/1',
    source: {
      app_slug: 'paperhub',
      app_name: '논문 허브',
      version: '0.4.111',
      head: '0107',
      exported_at: '2026-12-04T10:00:00+09:00',
    },
    fingerprint: 'fp1',
    counts: {
      objects: { create: 120, update: 3, unchanged: 0 },
      relations: { create: 40, update: 0, unchanged: 0 },
      documents: { create: 7, update: 0, unchanged: 0 },
      attachments: { create: 9, update: 0, unchanged: 0 },
      slide_templates: { create: 1, update: 0, unchanged: 0 },
      slides: { create: 4, update: 0, unchanged: 0 },
    },
    definitions: {
      applied: false,
      changes: [{ kind: 'type', slug: 'paper', action: 'create', fields: [] }],
      warnings: [],
      errors: [],
      snapshot_id: null,
    },
    types: [{ slug: 'paper', label: '논문', create: 120, update: 3, unchanged: 0 }],
    workspaces: [
      { slug: 'hq', name: '본사', objects: 10, target: 'hq' },
      { slug: 'lab', name: '연구실', objects: 80, target: null },
      { slug: 'field', name: '현장팀', objects: 33, target: null },
      { slug: 'annex', name: '별관', objects: 2, target: null },
    ],
    conflicts: [],
    warnings: ['첨부 2개의 파일이 꾸러미에 없습니다'],
    errors: [],
    ...over,
  }
}

async function mount(path = '/admin/migration') {
  const { default: MigrationPage } = await import('@/modules/migration/MigrationPage')
  render(
    <MemoryRouter initialEntries={[path]}>
      <MigrationPage />
    </MemoryRouter>,
  )
}

/** 꾸러미를 골라 「미리 보기」 — 계획이 그려질 때까지. */
async function uploadAndPreview(user: ReturnType<typeof userEvent.setup>) {
  await user.upload(
    screen.getByLabelText('이관 꾸러미 파일'),
    new File(['zip'], 'pkg.zip', { type: 'application/zip' }),
  )
  await user.click(screen.getByRole('button', { name: /미리 보기/ }))
  await screen.findByText('적용하면 이렇게 됩니다')
}

beforeEach(() => {
  vi.clearAllMocks()
  ontologyApi.groups.mockResolvedValue([
    group('papers', '논문'),
    group('authors', '저자', 'papers'),
    group('people', '사람'),
  ])
  workspaceApi.options.mockResolvedValue([
    { slug: 'hq', name: '본사', path: '본사', depth: 0 },
    { slug: 'qa', name: '품질팀', path: '본사 › 품질팀', depth: 1 },
  ])
  jobsApi.kinds.mockResolvedValue([
    { name: 'migration_plan', label: '이관 계획', needs_file: true, two_step: true },
  ])
  jobsApi.download.mockResolvedValue(undefined)
})

describe('데이터 이관 — 내보내기', () => {
  it('선택한 묶음 · 함께 담을 것으로 작업을 넣고, 끝나면 셈과 경고를 보이며 다운로드한다', async () => {
    migrationApi.exportPackage.mockResolvedValue(
      job('e1', 'migration_export', { status: 'queued' }),
    )
    jobsApi.waitFor.mockResolvedValue(
      job('e1', 'migration_export', {
        has_output: true,
        result: {
          format: 'sp-migration/1',
          counts: {
            types: 4,
            objects: 1234,
            attachments: 9,
            file_bytes: 3 * 1024 * 1024,
            slide_templates: 2,
            slides: 5,
          },
          warnings: ['문서 1건의 그림 파일이 저장소에 없습니다'],
        },
      }),
    )
    const user = userEvent.setup()
    await mount()

    // 묶음 하나를 해제하고, 지표 정의는 담지 않는다.
    await user.click(await screen.findByRole('checkbox', { name: /사람/ }))
    await user.click(screen.getByRole('checkbox', { name: /지표 정의/ }))
    await user.click(screen.getByRole('button', { name: '내보내기' }))

    expect(migrationApi.exportPackage).toHaveBeenCalledWith({
      files: true,
      extras: ['slides'],
      groups: ['papers'],
    })
    expect(await screen.findByText('꾸러미를 만들었습니다.')).toBeInTheDocument()
    expect(screen.getByText('1,234')).toBeInTheDocument()
    expect(screen.getByText('(파일 3.0MB)')).toBeInTheDocument()
    expect(screen.getByText('장표 틀')).toBeInTheDocument()
    expect(screen.getByText('문서 1건의 그림 파일이 저장소에 없습니다')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: /꾸러미 다운로드/ }))
    expect(jobsApi.download).toHaveBeenCalledWith('e1', '이관-꾸러미.zip')
  })

  it('묶음을 전부 선택하면 groups 를 보내지 않는다(사이드바 묶음이 없는 타입까지)', async () => {
    migrationApi.exportPackage.mockResolvedValue(job('e2', 'migration_export'))
    jobsApi.waitFor.mockResolvedValue(
      job('e2', 'migration_export', { result: { counts: {}, warnings: [] } }),
    )
    const user = userEvent.setup()
    await mount()
    await screen.findByRole('checkbox', { name: /사람/ })
    expect(
      screen.getByText(/전부 선택 \(3개\) — 사이드바 묶음이 없는 타입까지 모든 타입을 담습니다/),
    ).toBeInTheDocument()
    expect(screen.getByText(/투영 타입은 담지 않습니다/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '내보내기' }))
    expect(migrationApi.exportPackage).toHaveBeenCalledWith({
      files: true,
      extras: ['metrics', 'slides'],
    })
  })

  it('선택한 묶음의 아래 묶음은 해제할 수 없고(서버가 함께 담는다), 상위를 해제하면 따로 보낸다', async () => {
    migrationApi.exportPackage.mockResolvedValue(job('e4', 'migration_export'))
    jobsApi.waitFor.mockResolvedValue(
      job('e4', 'migration_export', { result: { counts: {}, warnings: [] } }),
    )
    const user = userEvent.setup()
    await mount()
    const child = await screen.findByRole('checkbox', { name: /저자/ })
    expect(child).toBeChecked()
    expect(child).toBeDisabled()
    expect(screen.getByText('(상위 묶음에 포함)')).toBeInTheDocument()

    await user.click(screen.getByRole('checkbox', { name: /^논문$/ }))
    expect(screen.getByRole('checkbox', { name: /저자/ })).toBeEnabled()
    expect(screen.getByRole('checkbox', { name: /저자/ })).toBeChecked()
    expect(
      screen.getByText(/2 \/ 3개 선택 — 선택한 묶음과 그 아래 묶음의 타입만 담습니다/),
    ).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '내보내기' }))
    expect(migrationApi.exportPackage).toHaveBeenCalledWith({
      files: true,
      extras: ['metrics', 'slides'],
      groups: ['authors', 'people'],
    })
  })

  it('실패한 작업은 그 이유를 보이고 다운로드를 세우지 않는다', async () => {
    migrationApi.exportPackage.mockResolvedValue(job('e3', 'migration_export'))
    jobsApi.waitFor.mockResolvedValue(
      job('e3', 'migration_export', { status: 'failed', error: '저장소를 읽지 못했습니다' }),
    )
    const user = userEvent.setup()
    await mount()
    await screen.findByRole('checkbox', { name: /사람/ })
    await user.click(screen.getByRole('button', { name: '내보내기' }))
    expect(await screen.findByText('저장소를 읽지 못했습니다')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /꾸러미 다운로드/ })).not.toBeInTheDocument()
  })
  it('한 덩어리가 너무 크면(MIGRATION-0015) 그 말과 「묶음을 나눠 내보내세요」 를 보인다', async () => {
    migrationApi.exportPackage.mockResolvedValue(job('e5', 'migration_export'))
    jobsApi.waitFor.mockResolvedValue(
      job('e5', 'migration_export', {
        status: 'failed',
        error:
          '[APP-MIGRATION-0015] 꾸러미의 attachments.jsonl 이(가) 너무 큽니다(70MB — 한 덩어리는 ' +
          '64MB 까지) — 묶음을 나눠 내보내세요(첨부가 많으면 목록이 커집니다).',
      }),
    )
    const user = userEvent.setup()
    await mount()
    await screen.findByRole('checkbox', { name: /사람/ })
    await user.click(screen.getByRole('button', { name: '내보내기' }))
    expect(await screen.findByText(/\[APP-MIGRATION-0015\]/)).toBeInTheDocument()
    expect(screen.getByText(/사이드바 묶음을 나눠 여러 번 내보내세요/)).toBeInTheDocument()
  })
})

describe('데이터 이관 — 가져오기', () => {
  it('계획을 그리고, 부서 맞춤표(선택한 부서만 — 손대지 않은 부서는 빼고)와 지문을 적용에 싣는다', async () => {
    migrationApi.importPackage.mockResolvedValue(job('p1', 'migration_plan', { status: 'queued' }))
    migrationApi.apply.mockResolvedValue(job('a1', 'migration_apply', { status: 'queued' }))
    jobsApi.waitFor.mockImplementation(async (id: string) =>
      id === 'p1'
        ? job('p1', 'migration_plan', { result: plan() })
        : job('a1', 'migration_apply', {
            result: {
              applied: true,
              counts: {
                definitions: { created: 1, updated: 0, unchanged: 0 },
                objects: { created: 120, updated: 3, unchanged: 0 },
                aliases: { created: 6, updated: 0, unchanged: 0 },
                relations: { created: 40, updated: 0, unchanged: 0 },
                slide_templates: { created: 1, updated: 0, unchanged: 0 },
              },
              workspace_map: { hq: 'hq', lab: 'qa', field: null, annex: null },
              snapshot_id: 'snap-1',
              recompute: { metrics: ['m1', 'm2'], semantic: true, graph_map: false },
              warnings: ['장표 1장의 주제를 찾지 못했습니다'],
            },
          }),
    )
    const user = userEvent.setup()
    await mount()
    await uploadAndPreview(user)

    expect(migrationApi.importPackage).toHaveBeenCalledWith(expect.any(File))
    // 어디서 왔나 · 절마다 · 정의 · 타입마다 · 경고
    expect(screen.getByText('논문 허브')).toBeInTheDocument()
    expect(screen.getByText('0.4.111')).toBeInTheDocument()
    expect(screen.getAllByText('120').length).toBeGreaterThan(0)
    expect(screen.getByText('첨부 2개의 파일이 꾸러미에 없습니다')).toBeInTheDocument()
    expect(screen.getByRole('region', { name: '정의' })).toHaveTextContent('paper')
    expect(screen.getByRole('region', { name: '타입마다' })).toHaveTextContent('논문')
    expect(screen.getByRole('region', { name: '절마다' })).toHaveTextContent('장표 틀')
    // 같은 이름의 부서는 그대로, 없는 부서만 고른다 — 기본은 「맞추지 않음」.
    const spaces = screen.getByRole('region', { name: '부서 맞춤표' })
    expect(within(spaces).getByText('(같은 이름)')).toBeInTheDocument()
    expect(within(spaces).getAllByText('이 설치에 없음')).toHaveLength(3)
    expect(screen.getByLabelText('별관 의 이 설치 부서')).toHaveValue('__keep__')
    // 「전역으로 옮기기」 는 없다 — 맞춤표가 새 객체에만 쓰여 「맞추지 않음」 과 같다.
    expect(screen.queryByRole('option', { name: '전역으로 옮기기' })).not.toBeInTheDocument()
    await user.selectOptions(screen.getByLabelText('연구실 의 이 설치 부서'), 'qa')

    await user.click(screen.getByRole('button', { name: '적용' }))
    const dialog = await screen.findByRole('dialog')
    expect(dialog).toHaveTextContent('연구실 → 품질팀')
    expect(dialog).toHaveTextContent(
      '현장팀 → 맞추지 않음 — 새 객체는 전역, 이미 있는 객체는 그대로',
    )
    expect(dialog).toHaveTextContent('별관 → 맞추지 않음 — 새 객체는 전역, 이미 있는 객체는 그대로')
    // 「고침」 은 합치기 — 무엇이 바뀌고 무엇이 남는지 적는다.
    expect(dialog).toHaveTextContent('「고침」 은 합칩니다')
    expect(dialog).toHaveTextContent('이 설치에만 있는 값 · 관계 · 첨부는 삭제하지 않습니다')
    expect(dialog).toHaveTextContent('이미 있는 객체의 소유 부서는 바뀌지 않습니다')
    expect(dialog).toHaveTextContent('되살리지 않고 건너뜁니다')
    await user.click(within(dialog).getByRole('button', { name: '적용' }))

    // 손대지 않은 현장팀 · 별관은 적지 않는다.
    expect(migrationApi.apply).toHaveBeenCalledWith('p1', {
      workspace_map: { lab: 'qa' },
      fingerprint: 'fp1',
    })
    expect(await screen.findByText('적용했습니다')).toBeInTheDocument()
    expect(screen.getByText('장표 1장의 주제를 찾지 못했습니다')).toBeInTheDocument()
    expect(screen.getByRole('cell', { name: '정의' })).toBeInTheDocument()
    expect(screen.getByRole('cell', { name: '별칭' })).toBeInTheDocument()
    expect(
      screen.getByText(/다시 계산을 예약했습니다 — 지표 2개 · 뜻으로 찾기\./),
    ).toBeInTheDocument()
    expect(screen.getByText(/정의 이력에 남겼습니다/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '적용' })).not.toBeInTheDocument()
  })

  it('오류가 있으면 적용하지 않는다', async () => {
    migrationApi.importPackage.mockResolvedValue(job('p1', 'migration_plan'))
    jobsApi.waitFor.mockResolvedValue(
      job('p1', 'migration_plan', {
        result: plan({
          errors: ['꾸러미의 마이그레이션 머리(0108)가 이 설치(0107)보다 새것입니다'],
          conflicts: [
            { kind: 'object_type', id: 'o-1', message: '같은 번호가 다른 타입(부품)입니다' },
            {
              kind: 'duplicate',
              id: 'o-2',
              message: '꾸러미에 같은 번호의 객체가 둘 이상 있습니다',
            },
          ],
          conflicts_total: 3,
        }),
      }),
    )
    const user = userEvent.setup()
    await mount()
    await uploadAndPreview(user)

    expect(screen.getByText(/마이그레이션 머리\(0108\)/)).toBeInTheDocument()
    expect(screen.getByText('같은 번호가 다른 타입(부품)입니다')).toBeInTheDocument()
    expect(screen.getByText('번호 충돌 3건')).toBeInTheDocument()
    expect(screen.getByRole('cell', { name: '꾸러미 안 번호 중복' })).toBeInTheDocument()
    expect(screen.getByRole('cell', { name: '객체 — 다른 타입' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '적용' })).toBeDisabled()
    expect(migrationApi.apply).not.toHaveBeenCalled()
  })

  it('이 설치에 없는 열람 제한이 있으면 확인 창이 목록을 보이고, 모두에게 보이는 것을 확인해야 적용한다', async () => {
    migrationApi.importPackage.mockResolvedValue(job('p1', 'migration_plan'))
    migrationApi.apply.mockResolvedValue(job('a1', 'migration_apply', { status: 'queued' }))
    jobsApi.waitFor.mockImplementation(async (id: string) =>
      id === 'p1'
        ? job('p1', 'migration_plan', {
            result: plan({
              missing_restrictions: [
                {
                  type: 'review',
                  type_label: '인사 평가',
                  kind: 'type',
                  kind_label: '타입 전부',
                  key: '',
                  key_label: '',
                  values: [],
                  workspaces: ['hr'],
                  note: '개인정보',
                  new_type: true,
                },
                {
                  type: 'paper',
                  type_label: '논문',
                  kind: 'row',
                  kind_label: '값이 맞는 객체',
                  key: 'grade',
                  key_label: '보안등급',
                  values: ['대외비', '극비'],
                  workspaces: [],
                  note: '',
                  new_type: false,
                },
                // 모양이 틀린 줄은 뺀다.
                { type: 'paper', kind: 'secret', key: 'grade' },
              ],
            }),
          })
        : job('a1', 'migration_apply', { result: { applied: true, counts: {}, warnings: [] } }),
    )
    const user = userEvent.setup()
    await mount()
    await uploadAndPreview(user)

    await user.click(screen.getByRole('button', { name: '적용' }))
    let dialog = await screen.findByRole('dialog')
    const gaps = within(dialog).getByLabelText('이 설치에 없는 열람 제한')
    expect(gaps).toHaveTextContent('이 설치에 없는 열람 제한 2개')
    expect(gaps).toHaveTextContent(
      '인사 평가 — 타입 전부 (볼 수 있던 부서: hr) — 이 설치에 아직 없는 타입',
    )
    expect(gaps).toHaveTextContent('논문 — 값이 맞는 객체 보안등급 = 대외비 · 극비')
    expect(within(gaps).getAllByRole('listitem')).toHaveLength(2)
    expect(within(dialog).getByRole('button', { name: '적용' })).toBeDisabled()

    // 확인을 선택했다가 취소하면, 다시 열 때 다시 묻는다.
    const accept = /열람 제한 없이 적용합니다/
    await user.click(within(dialog).getByRole('checkbox', { name: accept }))
    expect(within(dialog).getByRole('button', { name: '적용' })).toBeEnabled()
    await user.click(within(dialog).getByRole('button', { name: '취소' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    await user.click(screen.getByRole('button', { name: '적용' }))
    dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByRole('checkbox', { name: accept })).not.toBeChecked()
    expect(within(dialog).getByRole('button', { name: '적용' })).toBeDisabled()
    expect(migrationApi.apply).not.toHaveBeenCalled()

    await user.click(within(dialog).getByRole('checkbox', { name: accept }))
    await user.click(within(dialog).getByRole('button', { name: '적용' }))
    expect(migrationApi.apply).toHaveBeenCalledWith('p1', {
      workspace_map: {},
      fingerprint: 'fp1',
    })
  })

  it('부서만 다른 값 규칙 둘도 두 줄로 보이고 같은 key 경고를 내지 않는다', async () => {
    // 값 규칙은 같은 칸 · 같은 값으로 부서만 다르게 여럿 둘 수 있다 — 규칙의 칸으로 지은 key 가
    // 겹쳐 React 가 같은 key 경고를 냈고, 다시 그릴 때 줄이 섞일 수 있었다(2026-12-19 재점검).
    const errors = vi.spyOn(console, 'error').mockImplementation(() => {})
    try {
      const gap = (workspaces: string[]) => ({
        type: 'paper',
        type_label: '논문',
        kind: 'row',
        kind_label: '값이 맞는 객체',
        key: 'grade',
        key_label: '보안등급',
        values: ['대외비'],
        workspaces,
        note: '',
        new_type: false,
      })
      migrationApi.importPackage.mockResolvedValue(job('p1', 'migration_plan'))
      jobsApi.waitFor.mockResolvedValue(
        job('p1', 'migration_plan', {
          result: plan({ missing_restrictions: [gap(['hr']), gap(['legal'])] }),
        }),
      )
      const user = userEvent.setup()
      await mount()
      await uploadAndPreview(user)

      await user.click(screen.getByRole('button', { name: '적용' }))
      const dialog = await screen.findByRole('dialog')
      const gaps = within(dialog).getByLabelText('이 설치에 없는 열람 제한')
      const rows = within(gaps).getAllByRole('listitem')
      expect(rows).toHaveLength(2)
      expect(rows[0]).toHaveTextContent('(볼 수 있던 부서: hr)')
      expect(rows[1]).toHaveTextContent('(볼 수 있던 부서: legal)')
      expect(errors.mock.calls.flat().join(' ')).not.toMatch(/same key/)
    } finally {
      errors.mockRestore()
    }
  })

  it('이 설치에 없는 열람 제한이 없으면(옛 계획 포함) 확인 창이 따로 묻지 않는다', async () => {
    migrationApi.importPackage.mockResolvedValue(job('p1', 'migration_plan'))
    jobsApi.waitFor.mockResolvedValue(job('p1', 'migration_plan', { result: plan() }))
    const user = userEvent.setup()
    await mount()
    await uploadAndPreview(user)

    await user.click(screen.getByRole('button', { name: '적용' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).queryByLabelText('이 설치에 없는 열람 제한')).not.toBeInTheDocument()
    expect(within(dialog).queryByRole('checkbox')).not.toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: '적용' })).toBeEnabled()
  })

  it('지문이 다르면(409 MIGRATION-0012) 적용하지 않고 「다시 미리 보기」 로 새 계획을 세운다', async () => {
    migrationApi.importPackage
      .mockResolvedValueOnce(job('p1', 'migration_plan'))
      .mockResolvedValueOnce(job('p2', 'migration_plan'))
    migrationApi.apply.mockRejectedValue(
      new ApiError(409, {
        error: {
          code: 'APP-MIGRATION-0012',
          message: '보낸 지문이 이 계획의 것과 다릅니다 — 계획을 다시 불러와 확인한 뒤 적용하세요.',
        },
      }),
    )
    jobsApi.waitFor.mockImplementation(async (id: string) =>
      job(id, 'migration_plan', { result: plan({ fingerprint: id === 'p1' ? 'fp1' : 'fp2' }) }),
    )
    const user = userEvent.setup()
    await mount()
    await uploadAndPreview(user)

    await user.click(screen.getByRole('button', { name: '적용' }))
    await user.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: '적용' }),
    )

    expect(await screen.findByText(/미리 본 계획대로 적용할 수 없습니다/)).toBeInTheDocument()
    expect(screen.getByText(/보낸 지문이 이 계획의 것과 다릅니다/)).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(screen.getByRole('button', { name: '적용' })).toBeDisabled()

    await user.click(screen.getByRole('button', { name: /다시 미리 보기/ }))
    await waitFor(() => expect(migrationApi.importPackage).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(screen.getByRole('button', { name: '적용' })).toBeEnabled())
    expect(screen.queryByText(/미리 본 계획대로 적용할 수 없습니다/)).not.toBeInTheDocument()

    // 새 계획의 지문으로 적용한다.
    migrationApi.apply.mockResolvedValue(job('a1', 'migration_apply', { status: 'queued' }))
    await user.click(screen.getByRole('button', { name: '적용' }))
    await user.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: '적용' }),
    )
    expect(migrationApi.apply).toHaveBeenLastCalledWith('p2', {
      workspace_map: {},
      fingerprint: 'fp2',
    })
  })

  it('업로드 상한을 넘는 꾸러미는 보내지 않고 서버 명령을 안내한다', async () => {
    jobsApi.kinds.mockResolvedValue([
      {
        name: 'migration_plan',
        label: '이관 계획',
        needs_file: true,
        two_step: true,
        max_file_bytes: 4,
      },
    ])
    const user = userEvent.setup()
    await mount()
    await screen.findByText(/까지 업로드합니다/)
    await user.upload(
      screen.getByLabelText('이관 꾸러미 파일'),
      new File(['0123456789'], 'big.zip', { type: 'application/zip' }),
    )
    await user.click(screen.getByRole('button', { name: /미리 보기/ }))

    expect(await screen.findByText(/업로드 상한을 넘습니다/)).toBeInTheDocument()
    expect(screen.getByText(/scripts\/migration\.py import/)).toBeInTheDocument()
    expect(migrationApi.importPackage).not.toHaveBeenCalled()
  })

  it('서버가 413 으로 거절해도 서버 명령을 안내한다', async () => {
    migrationApi.importPackage.mockRejectedValue(
      new ApiError(413, { error: { code: 'APP-JOBS-0009', message: '파일이 너무 큽니다' } }),
    )
    const user = userEvent.setup()
    await mount()
    await user.upload(
      screen.getByLabelText('이관 꾸러미 파일'),
      new File(['zip'], 'pkg.zip', { type: 'application/zip' }),
    )
    await user.click(screen.getByRole('button', { name: /미리 보기/ }))
    expect(await screen.findByText('파일이 너무 큽니다')).toBeInTheDocument()
    expect(screen.getByText(/scripts\/migration\.py import/)).toBeInTheDocument()
  })

  it('적용 작업이 「그 사이 바뀜」(MIGRATION-0008)으로 실패하면 적용을 잠그고 다시 미리 보게 한다', async () => {
    migrationApi.importPackage.mockResolvedValue(job('p1', 'migration_plan'))
    migrationApi.apply.mockResolvedValue(job('a1', 'migration_apply', { status: 'queued' }))
    jobsApi.waitFor.mockImplementation(async (id: string) =>
      id === 'p1'
        ? job('p1', 'migration_plan', { result: plan() })
        : job('a1', 'migration_apply', {
            status: 'failed',
            error:
              '[APP-MIGRATION-0008] 미리 본 뒤 이 설치의 데이터가 바뀌었습니다 — 적용하지 않았습니다. ' +
              '꾸러미를 다시 업로드해 미리 보세요.',
          }),
    )
    const user = userEvent.setup()
    await mount()
    await uploadAndPreview(user)
    await user.click(screen.getByRole('button', { name: '적용' }))
    await user.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: '적용' }),
    )

    expect(await screen.findByText(/미리 본 계획대로 적용할 수 없습니다/)).toBeInTheDocument()
    expect(screen.getByText(/APP-MIGRATION-0008/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '적용' })).toBeDisabled()
    expect(screen.getByRole('button', { name: /다시 미리 보기/ })).toBeEnabled()
  })

  it('없는 부서(422 MIGRATION-0013)는 확인 창에 그 말을 보이고 창을 닫지 않는다', async () => {
    migrationApi.importPackage.mockResolvedValue(job('p1', 'migration_plan'))
    migrationApi.apply.mockRejectedValue(
      new ApiError(422, {
        error: {
          code: 'APP-MIGRATION-0013',
          message: '부서 맞춤표의 부서가 이 설치에 없습니다: qa',
        },
      }),
    )
    jobsApi.waitFor.mockResolvedValue(job('p1', 'migration_plan', { result: plan() }))
    const user = userEvent.setup()
    await mount()
    await uploadAndPreview(user)
    await user.selectOptions(screen.getByLabelText('연구실 의 이 설치 부서'), 'qa')
    await user.click(screen.getByRole('button', { name: '적용' }))
    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: '적용' }))

    expect(
      await within(dialog).findByText('부서 맞춤표의 부서가 이 설치에 없습니다: qa'),
    ).toBeInTheDocument()
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    expect(screen.queryByText(/미리 본 계획대로 적용할 수 없습니다/)).not.toBeInTheDocument()
  })

  it('꾸러미가 이 설치보다 새 판이면(MIGRATION-0005) 작업의 오류 글과 「먼저 갱신」 을 보인다', async () => {
    migrationApi.importPackage.mockResolvedValue(job('p1', 'migration_plan'))
    jobsApi.waitFor.mockResolvedValue(
      job('p1', 'migration_plan', {
        status: 'failed',
        error:
          '[APP-MIGRATION-0005] 꾸러미를 내보낸 인스턴스(논문 허브 0.4.120)가 이 설치보다 새 판입니다' +
          '(마이그레이션 0110) — 이 설치를 먼저 같은 판 이상으로 갱신한 뒤 다시 가져오세요.',
      }),
    )
    const user = userEvent.setup()
    await mount()
    await user.upload(
      screen.getByLabelText('이관 꾸러미 파일'),
      new File(['zip'], 'pkg.zip', { type: 'application/zip' }),
    )
    await user.click(screen.getByRole('button', { name: /미리 보기/ }))

    expect(
      await screen.findByText(/\[APP-MIGRATION-0005\] 꾸러미를 내보낸 인스턴스/),
    ).toBeInTheDocument()
    expect(screen.getByText(/^이 설치를 먼저 같은 판 이상으로 갱신하세요/)).toBeInTheDocument()
    expect(screen.queryByText(/계획을 세우지 못했습니다/)).not.toBeInTheDocument()
    expect(screen.queryByText('적용하면 이렇게 됩니다')).not.toBeInTheDocument()
  })

  it('깨진 꾸러미(MIGRATION-0001)는 그 오류 글만 — 갱신 안내는 없다', async () => {
    migrationApi.importPackage.mockResolvedValue(job('p1', 'migration_plan'))
    jobsApi.waitFor.mockResolvedValue(
      job('p1', 'migration_plan', {
        status: 'failed',
        error: '[APP-MIGRATION-0001] 이관 꾸러미를 읽을 수 없습니다: manifest.json 이 없습니다',
      }),
    )
    const user = userEvent.setup()
    await mount()
    await user.upload(
      screen.getByLabelText('이관 꾸러미 파일'),
      new File(['zip'], 'pkg.zip', { type: 'application/zip' }),
    )
    await user.click(screen.getByRole('button', { name: /미리 보기/ }))

    expect(await screen.findByText(/manifest\.json 이 없습니다/)).toBeInTheDocument()
    expect(screen.queryByText(/같은 판 이상으로 갱신하세요/)).not.toBeInTheDocument()
  })

  it('꾸러미의 새 객체 둘이 한 부서에 같은 식별자로 가면(MIGRATION-0016) 그 말과 「서로 다른 부서」 를 보인다', async () => {
    migrationApi.importPackage.mockResolvedValue(job('p1', 'migration_plan'))
    migrationApi.apply.mockResolvedValueOnce(job('a1', 'migration_apply', { status: 'queued' }))
    jobsApi.waitFor.mockImplementation(async (id: string) =>
      id === 'p1'
        ? job('p1', 'migration_plan', { result: plan() })
        : job('a1', 'migration_apply', {
            status: 'failed',
            error: '[APP-MIGRATION-0016] 부서 맞춤표대로 넣으면 같은 식별자의 새 객체가 둘이 됩니다: paper P-1',
          }),
    )
    const user = userEvent.setup()
    await mount()
    await uploadAndPreview(user)
    await user.selectOptions(screen.getByLabelText('연구실 의 이 설치 부서'), 'qa')
    await user.click(screen.getByRole('button', { name: '적용' }))
    await user.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: '적용' }),
    )

    expect(await screen.findByText(/\[APP-MIGRATION-0016\]/)).toBeInTheDocument()
    expect(screen.getByText(/서로 다른 부서를 선택한 뒤 다시/)).toBeInTheDocument()
  })

  it('선택한 부서에 같은 식별자가 있으면(MIGRATION-0014) 그 말과 「다른 부서」 를 보이고, 맞춤표를 바꿔 다시 적용한다', async () => {
    migrationApi.importPackage.mockResolvedValue(job('p1', 'migration_plan'))
    migrationApi.apply
      .mockResolvedValueOnce(job('a1', 'migration_apply', { status: 'queued' }))
      .mockResolvedValueOnce(job('a2', 'migration_apply', { status: 'queued' }))
    jobsApi.waitFor.mockImplementation(async (id: string) =>
      id === 'p1'
        ? job('p1', 'migration_plan', { result: plan() })
        : id === 'a1'
          ? job('a1', 'migration_apply', {
              status: 'failed',
              error:
                '[APP-MIGRATION-0014] 부서 맞춤표로 넣을 부서에 같은 식별자의 객체가 이미 있습니다' +
                '(식별자 범위가 부서인 타입) — 다른 부서를 선택하거나 전역으로 두세요: paper P-1 → qa',
            })
          : job('a2', 'migration_apply', {
              result: { counts: { objects: { created: 1, updated: 0, unchanged: 0 } } },
            }),
    )
    const user = userEvent.setup()
    await mount()
    await uploadAndPreview(user)
    await user.selectOptions(screen.getByLabelText('연구실 의 이 설치 부서'), 'qa')
    await user.click(screen.getByRole('button', { name: '적용' }))
    await user.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: '적용' }),
    )

    expect(await screen.findByText(/\[APP-MIGRATION-0014\]/)).toBeInTheDocument()
    expect(screen.getByText(/^부서 맞춤표에서 다른 부서를 선택하거나/)).toBeInTheDocument()
    // 맞춤표를 바꿔 다시 적용할 수 있다 — 계획은 그대로다.
    await user.selectOptions(
      screen.getByLabelText('연구실 의 이 설치 부서'),
      '맞추지 않음 — 새 객체는 전역, 이미 있는 객체는 그대로',
    )
    await waitFor(() => expect(screen.getByRole('button', { name: '적용' })).toBeEnabled())
    await user.click(screen.getByRole('button', { name: '적용' }))
    await user.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: '적용' }),
    )
    expect(migrationApi.apply).toHaveBeenLastCalledWith('p1', {
      workspace_map: {},
      fingerprint: 'fp1',
    })
    expect(await screen.findByText('적용했습니다')).toBeInTheDocument()
    expect(screen.queryByText(/APP-MIGRATION-0014/)).not.toBeInTheDocument()
  })

  it('주소의 ?plan= 으로 떠났던 계획을 다시 읽는다', async () => {
    const planned = job('p9', 'migration_plan', { result: plan() })
    jobsApi.get.mockResolvedValue(planned)
    jobsApi.waitFor.mockResolvedValue(planned)
    await mount('/admin/migration?plan=p9')
    expect(await screen.findByText('적용하면 이렇게 됩니다')).toBeInTheDocument()
    expect(jobsApi.get).toHaveBeenCalledWith('p9')
    expect(screen.getByRole('button', { name: '적용' })).toBeEnabled()
  })
})
