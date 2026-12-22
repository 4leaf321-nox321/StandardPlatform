/**
 * 부서 멤버 — **「제외」 는 확인한 뒤에만.** 누르자마자 빠지던 때는 줄이 사라질 뿐이라, 잘못 누른
 * 사람은 누구를 뺐는지도 몰랐다(ADR 0125).
 */

import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const workspaceApi = vi.hoisted(() => ({
  members: vi.fn(),
  addMember: vi.fn(),
  setRole: vi.fn(),
  removeMember: vi.fn(),
}))
vi.mock('@/modules/workspaces/api', () => ({ workspaceApi }))
const auth = vi.hoisted(() => ({ user: { is_system_admin: true, memberships: [] } }))
vi.mock('@/shared/auth/AuthContext', () => ({ useAuth: () => auth }))

import MembersPage from '@/modules/workspaces/MembersPage'

const member = (over = {}) => ({
  user_id: 'u1',
  email: 'hong',
  display_name: '홍길동',
  status: 'active',
  role: 'member',
  joined_at: '2026-01-01T00:00:00Z',
  ...over,
})

function mount() {
  render(
    <MemoryRouter initialEntries={['/w/hq/members']}>
      <Routes>
        <Route path="/w/:slug/members" element={<MembersPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('부서 멤버 · 제외', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    workspaceApi.members.mockResolvedValue([member()])
    workspaceApi.removeMember.mockResolvedValue(undefined)
  })

  it('누구를 제외하는지와 무엇을 못 하게 되는지 말하고, 확인하면 제외한다', async () => {
    mount()
    await userEvent.click(await screen.findByRole('button', { name: '제외' }))
    const dialog = screen.getByRole('dialog', { name: /홍길동\(hong\)/ })
    expect(within(dialog).getByText(/기록을 추가할 수 없고/)).toBeInTheDocument()
    expect(within(dialog).getByText(/만든 자료는 그대로/)).toBeInTheDocument()
    expect(workspaceApi.removeMember).not.toHaveBeenCalled()

    await userEvent.click(within(dialog).getByRole('button', { name: '취소' }))
    expect(workspaceApi.removeMember).not.toHaveBeenCalled()

    await userEvent.click(screen.getByRole('button', { name: '제외' }))
    await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: '제외' }))
    await waitFor(() => expect(workspaceApi.removeMember).toHaveBeenCalledWith('hq', 'u1'))
    await waitFor(() => expect(workspaceApi.members).toHaveBeenCalledTimes(2))
  })

  it('관리자면 그 말을 하고, 서버가 막은 까닭은 창 안에 남는다', async () => {
    workspaceApi.members.mockResolvedValue([member({ role: 'manager' })])
    workspaceApi.removeMember.mockRejectedValue(new Error('부서의 마지막 관리자입니다.'))
    mount()
    await userEvent.click(await screen.findByRole('button', { name: '제외' }))
    const dialog = screen.getByRole('dialog')
    expect(within(dialog).getByText(/자료와 멤버를 더 이상 수정할 수 없고/)).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: '제외' }))
    expect(await within(dialog).findByText('부서의 마지막 관리자입니다.')).toBeInTheDocument()
  })
})
