/**
 * 서버 화면 — **상태와 설정을 한 줄로 쌓지 않는다**(ADR 0125). 설정이 상태 아래 쌓이던 때는 「자동
 * 파이프라인」 이 화면 네 장 아래에 있었다.
 */

import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const client = vi.hoisted(() => ({ get: vi.fn(), patch: vi.fn() }))
vi.mock('@/shared/api/client', () => ({ api: client }))
vi.mock('@/extensions', () => ({
  missingExtensions: () => [],
  useEnabledExtensions: () => [],
  useExtensionsReload: () => vi.fn(),
}))
vi.mock('@/modules/jobs/api', () => ({ jobsApi: {} }))
vi.mock('@/modules/server/Performance', () => ({
  Performance: () => <p>느린 요청 표</p>,
  periodOf: () => '24h',
  sortOf: () => 'slow',
}))
vi.mock('@/modules/server/PortalLogin', () => ({ PortalLogin: () => <p>포털 로그인 상태</p> }))
vi.mock('@/modules/autopipe/AutopipePanel', () => ({ AutopipePanel: () => <p>파이프라인 설정</p> }))
vi.mock('@/modules/server/PlatformProfile', () => ({ PlatformProfile: () => <p>자기소개 글</p> }))
vi.mock('@/modules/aiexamples/CallExamples', () => ({ CallExamples: () => <p>호출 예시 목록</p> }))
vi.mock('@/modules/objects/AiUsage', () => ({ AiUsage: () => <p>활용 현황 표</p> }))

import ServerPage from '@/modules/server/ServerPage'

function Where() {
  const { search, hash } = useLocation()
  return <output aria-label="지금 주소">{search + hash}</output>
}

function mount(url: string) {
  render(
    <MemoryRouter initialEntries={[url]}>
      <ServerPage />
      <Where />
    </MemoryRouter>,
  )
}

const selected = () => screen.getByRole('tab', { selected: true }).textContent

describe('서버 화면의 탭', () => {
  const scrolled = vi.fn()
  beforeEach(() => {
    vi.clearAllMocks()
    // 상태 탭의 내용은 여기서 안 본다 — 아직 오지 않은 것으로 둔다.
    client.get.mockReturnValue(new Promise(() => {}))
    Element.prototype.scrollIntoView = scrolled
  })

  it('포털 연결 · AI 활용이 제 탭에 있고, 상태에는 섞이지 않는다', async () => {
    mount('/admin/server')
    expect(selected()).toBe('상태')
    expect(screen.queryByText('파이프라인 설정')).toBeNull()

    await userEvent.click(screen.getByRole('tab', { name: '포털 연결' }))
    expect(screen.getByText('포털 로그인 상태')).toBeInTheDocument()
    expect(screen.getByText('파이프라인 설정')).toBeInTheDocument()
    expect(screen.getByLabelText('지금 주소')).toHaveTextContent('?tab=portal')

    await userEvent.click(screen.getByRole('tab', { name: 'AI 활용' }))
    for (const text of ['자기소개 글', '호출 예시 목록', '활용 현황 표']) {
      expect(screen.getByText(text)).toBeInTheDocument()
    }
  })

  it('「메뉴 찾기」 가 준 주소는 그 탭을 열고 그 칸으로 내려간다', async () => {
    mount('/admin/server?tab=portal#autopipe')
    expect(selected()).toBe('포털 연결')
    await waitFor(() => expect(scrolled).toHaveBeenCalled())
    expect(scrolled.mock.instances[0]).toHaveAttribute('id', 'autopipe')
  })

  it('탭이 빠진 주소 · 모르는 탭도 헛되이 열리지 않는다', () => {
    mount('/admin/server#autopipe')
    expect(selected()).toBe('포털 연결')
  })

  it('모르는 탭은 상태를 연다', () => {
    mount('/admin/server?tab=toString')
    expect(selected()).toBe('상태')
  })

  it('옛 주소(`?tab=examples`)는 옮긴 자리로 보낸다 — 문서와 즐겨찾기에 남아 있다', async () => {
    mount('/admin/server?tab=examples')
    await waitFor(() => expect(selected()).toBe('AI 활용'))
    expect(screen.getByLabelText('지금 주소')).toHaveTextContent('?tab=ai#call-examples')
  })

  it('홈의 「남은 일」 이 여는 느린 요청 탭은 그대로다', () => {
    mount('/admin/server?tab=performance')
    expect(screen.getByText('느린 요청 표')).toBeInTheDocument()
  })
})
