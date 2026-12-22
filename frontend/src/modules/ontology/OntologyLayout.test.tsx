/**
 * 온톨로지의 두 번째 사이드바 — **비어 있는 자리를 눌러 보고 알게 하지 않는다.** 줄마다 수가 서고,
 * 「정의 제안」 은 사람이 판단할 것이 몇 건인지 말한다(ADR 0125).
 */

import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const ontologyApi = vi.hoisted(() => ({ schema: vi.fn(), openProposals: vi.fn() }))
vi.mock('@/modules/ontology/api', () => ({ ontologyApi }))
vi.mock('@/modules/ontology/OntologyExportButton', () => ({ OntologyExportButton: () => null }))

import OntologyLayout, { useOntology } from '@/modules/ontology/OntologyLayout'
import { ONTOLOGY_SECTIONS } from '@/shared/layout/places'

function Page() {
  const { recountProposals } = useOntology()
  return <button onClick={recountProposals}>철회했다</button>
}

function mount() {
  render(
    <MemoryRouter initialEntries={['/admin/ontology/types']}>
      <Routes>
        <Route path="/admin/ontology" element={<OntologyLayout />}>
          <Route path="*" element={<Page />} />
        </Route>
      </Routes>
    </MemoryRouter>,
  )
}

describe('온톨로지의 두 번째 사이드바', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    ontologyApi.schema.mockResolvedValue({
      groups: [{ slug: 'a' }, { slug: 'b' }],
      types: [{ slug: 'part', core: true }, { slug: 'bolt' }, { slug: 'nut' }],
      interfaces: [],
      relation_types: [],
    })
  })

  it('줄은 자리 목록 그대로 서고, 셀 수 있는 것은 수를 적는다', async () => {
    ontologyApi.openProposals.mockResolvedValue({ open: 0 })
    mount()
    await waitFor(() =>
      expect(screen.getByRole('link', { name: /^타입/ })).toHaveTextContent('타입3'),
    )
    for (const one of ONTOLOGY_SECTIONS) {
      expect(
        screen.getByRole('link', { name: new RegExp(`^${one.label.replace(/[()]/g, '\\$&')}`) }),
      ).toHaveAttribute('href', `/admin/ontology/${one.path}`)
    }
    expect(screen.getByRole('link', { name: /^코어/ })).toHaveTextContent('1')
    // 기다리는 제안이 없으면 0 을 적지 않는다 — 할 일이 아니다.
    expect(screen.getByRole('link', { name: /^정의 제안/ })).toHaveTextContent(/^정의 제안$/)
  })

  it('기다리는 제안의 수를 적고, 처리한 뒤와 줄을 옮길 때 다시 센다', async () => {
    ontologyApi.openProposals.mockResolvedValue({ open: 3 })
    mount()
    const line = screen.getByRole('link', { name: /^정의 제안/ })
    await waitFor(() => expect(line).toHaveTextContent('정의 제안3'))

    ontologyApi.openProposals.mockResolvedValue({ open: 2 })
    await userEvent.click(screen.getByRole('button', { name: '철회했다' }))
    await waitFor(() => expect(line).toHaveTextContent('정의 제안2'))

    // 검토함에서 적용하고 돌아온 사람이 옛 수를 보지 않게.
    ontologyApi.openProposals.mockResolvedValue({ open: 1 })
    await userEvent.click(screen.getByRole('link', { name: /^정의 점검/ }))
    await waitFor(() => expect(line).toHaveTextContent('정의 제안1'))
  })

  it('수를 못 세어도 화면은 선다', async () => {
    ontologyApi.openProposals.mockRejectedValue(new Error('옛 서버'))
    mount()
    await waitFor(() =>
      expect(screen.getByRole('link', { name: /^타입/ })).toHaveTextContent('타입3'),
    )
    expect(screen.queryByText('옛 서버')).toBeNull()
  })
})
