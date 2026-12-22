/**
 * 타입 목록 — 속성 · 예시가 표 아래에 붙지 않고 **창으로** 뜨고, 데이터 규칙 · 상태 흐름 · 행동이
 * **표에서 보인다**(ADR 0125). 속성 창 맨 아래에만 있던 때는 있는 줄을 몰랐다.
 */

import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

const SECTION = {
  slug: 'section',
  label: '절',
  icon: '',
  kind_class: 'record',
  nav_group_slug: 'docs',
  object_count: 12,
  is_active: true,
  managed_by: '',
  usage: '',
  core: false,
  properties: [{ key: 'section_no', label: '절 번호', data_type: 'text' }],
}
/** 규칙 둘 · 행동 하나가 걸린 타입 — 상태 흐름은 없다. */
const PART = {
  ...SECTION,
  slug: 'part',
  label: '부품',
  nav_group_slug: 'dev_quality',
  properties: [
    { key: 'stage', label: '단계', data_type: 'enum' },
    { key: 'spec', label: '규격서', data_type: 'text' },
  ],
  rules: [{ name: '규격서 없음' }, { name: '단종일 없음' }],
  flows: [],
  actions: [{ key: 'retire' }],
}
const LOOSE = { ...SECTION, slug: 'memo', label: '메모', nav_group_slug: null }

const context = vi.hoisted(() => ({ reload: vi.fn(), setError: vi.fn() }))
vi.mock('@/modules/ontology/OntologyLayout', () => ({
  useOntology: () => ({
    schema: {
      types: [SECTION, PART, LOOSE],
      groups: [
        { slug: 'docs', label: '문서', parent_slug: null },
        { slug: 'base', label: '기준정보', parent_slug: null },
        { slug: 'dev_quality', label: '개발 품질', parent_slug: 'base' },
      ],
      interfaces: [],
      relation_types: [],
    },
    ...context,
  }),
}))
const ontologyApi = vi.hoisted(() => ({ createType: vi.fn() }))
vi.mock('@/modules/ontology/api', () => ({ ontologyApi }))
vi.mock('@/modules/ontology/PropertyEditor', () => ({
  PropertyEditor: () => <p>속성 편집기</p>,
}))
vi.mock('@/modules/ontology/TypeExamples', () => ({
  TypeExamples: () => <p>예시 목록</p>,
}))
vi.mock('@/modules/ontology/TypeEditDialog', () => ({
  TypeEditDialog: () => <p>타입 수정 창</p>,
}))
// 창 안의 셋은 따로 시험한다(`modules/rules` · `flows` · `actions` 의 시험).
vi.mock('@/modules/rules/TypeRules', () => ({ TypeRules: () => <p>규칙 목록</p> }))
vi.mock('@/modules/flows/TypeFlows', () => ({ TypeFlows: () => <p>흐름 목록</p> }))
vi.mock('@/modules/actions/TypeActions', () => ({ TypeActions: () => <p>행동 목록</p> }))

import OntologyTypesPage from '@/modules/ontology/OntologyTypesPage'

const rowOf = (name: RegExp) => within(screen.getByRole('row', { name }))

describe('타입 목록의 속성 · 객체', () => {
  it('속성을 클릭하면 창이 뜨고, 닫으면 사라진다', async () => {
    render(<OntologyTypesPage />)
    await userEvent.click(rowOf(/^절/).getByRole('button', { name: /속성 1/ }))
    const dialog = await screen.findByRole('dialog', { name: '절 의 속성 · 규칙 · 흐름 · 행동' })
    expect(within(dialog).getByRole('tab', { selected: true })).toHaveTextContent('속성1')
    expect(within(dialog).getByText('속성 편집기')).toBeVisible()
    await userEvent.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('객체 수를 클릭하면 예시가 창으로 뜬다', async () => {
    render(<OntologyTypesPage />)
    await userEvent.click(rowOf(/^절/).getByTitle('이 타입의 예시 객체'))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText(/절 의 예시/)).toBeInTheDocument()
    expect(within(dialog).getByText('예시 목록')).toBeInTheDocument()
  })
})

describe('타입 목록의 규칙 · 흐름 · 행동', () => {
  it('있는 것만 수와 함께 적고, 누르면 그 탭이 열린다', async () => {
    render(<OntologyTypesPage />)
    const row = rowOf(/^부품/)
    expect(row.getByRole('button', { name: '규칙 2' })).toBeInTheDocument()
    expect(row.queryByRole('button', { name: /흐름/ })).toBeNull()
    await userEvent.click(row.getByRole('button', { name: '행동 1' }))

    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByRole('tab', { selected: true })).toHaveTextContent('행동1')
    expect(within(dialog).getByText('행동 목록')).toBeVisible()
    // 행을 누른 것(타입 수정)으로 새지 않는다.
    expect(screen.queryByText('타입 수정 창')).toBeNull()

    // 탭을 옮겨도 다른 탭을 걷지 않는다 — 옮길 때마다 목록을 다시 부르지 않게.
    await userEvent.click(within(dialog).getByRole('tab', { name: /상태 흐름/ }))
    expect(within(dialog).getByText('흐름 목록')).toBeVisible()
    expect(within(dialog).getByText('행동 목록')).not.toBeVisible()
  })

  it('하나도 없는 타입에도 여는 자리가 있다 — 추가하러 들어갈 곳이 그 창이다', async () => {
    render(<OntologyTypesPage />)
    await userEvent.click(rowOf(/^절/).getByRole('button', { name: '없음' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByRole('tab', { selected: true })).toHaveTextContent('데이터 규칙0')
  })
})

describe('타입 목록에서 찾기', () => {
  it('묶음을 이름으로 적는다 — slug 는 사이드바에서 읽던 말이 아니다', () => {
    render(<OntologyTypesPage />)
    const cell = rowOf(/^부품/).getByText('기준정보 › 개발 품질')
    expect(cell).toHaveAttribute('title', 'dev_quality')
    expect(rowOf(/^메모/).getByText('사이드바에 없음')).toBeInTheDocument()
  })

  it('이름 · slug · 묶음으로 찾고, 몇 개 중 몇 개인지 말한다', async () => {
    render(<OntologyTypesPage />)
    expect(screen.getByText('타입 3개')).toBeInTheDocument()
    const box = screen.getByRole('textbox', { name: '타입 검색' })
    const names = () =>
      ['절', '부품', '메모'].filter((one) => screen.queryByRole('row', { name: RegExp(`^${one}`) }))

    await userEvent.type(box, 'PART')
    expect(names()).toEqual(['부품'])
    expect(screen.getByText('타입 3개 중 1개')).toBeInTheDocument()

    await userEvent.clear(box)
    await userEvent.type(box, '문서')
    expect(names()).toEqual(['절'])

    await userEvent.clear(box)
    await userEvent.type(box, '없는 타입')
    expect(screen.getByText(/「없는 타입」 이\(가\) 이름 · slug · 묶음에 든/)).toBeInTheDocument()
  })

  it('새 타입의 묶음도 이름으로 고른다', async () => {
    ontologyApi.createType.mockResolvedValue({})
    render(<OntologyTypesPage />)
    await userEvent.type(screen.getByLabelText('slug'), 'bolt')
    await userEvent.type(screen.getByLabelText('이름'), '볼트')
    await userEvent.click(screen.getByRole('combobox', { name: '사이드바 묶음' }))
    await userEvent.click(await screen.findByRole('option', { name: '기준정보 › 개발 품질' }))
    await userEvent.click(screen.getByRole('button', { name: '타입 생성' }))
    await waitFor(() =>
      expect(ontologyApi.createType).toHaveBeenCalledWith(
        expect.objectContaining({ slug: 'bolt', nav_group_slug: 'dev_quality' }),
      ),
    )
  })
})
