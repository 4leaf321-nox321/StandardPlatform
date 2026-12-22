/**
 * 웹훅 — 「보내기를 포기했습니다」 알림의 링크(`?hook=<id>`)가 **그 웹훅을 펼친다**(ADR 0125). 화면이
 * 주소를 안 읽던 때는 알림을 누른 사람이 목록에서 이름으로 다시 찾아야 했다.
 */

import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const webhookApi = vi.hoisted(() => ({
  list: vi.fn(),
  deliveries: vi.fn(),
  test: vi.fn(),
  retry: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  remove: vi.fn(),
}))
vi.mock('@/modules/webhooks/api', () => ({ webhookApi }))
vi.mock('@/modules/ontology/api', () => ({
  ontologyApi: { schema: vi.fn().mockResolvedValue({ types: [] }) },
}))

import WebhooksPage from '@/modules/webhooks/WebhooksPage'

const hook = (id: string, name: string) => ({
  id,
  name,
  url: 'https://hooks.example/a',
  events: ['object.*'],
  type_slugs: null,
  core_types_only: false,
  has_secret: true,
  is_active: true,
  last_status: 'failed',
  last_at: null,
})

function Where() {
  return <output aria-label="지금 주소">{useLocation().search}</output>
}

function mount(url: string) {
  render(
    <MemoryRouter initialEntries={[url]}>
      <WebhooksPage />
      <Where />
    </MemoryRouter>,
  )
}

describe('웹훅 · 알림에서 온 링크', () => {
  const scrolled = vi.fn()
  beforeEach(() => {
    vi.clearAllMocks()
    webhookApi.list.mockResolvedValue([hook('h1', '검사 시스템'), hook('h2', '생산 시스템')])
    webhookApi.deliveries.mockResolvedValue([])
    Element.prototype.scrollIntoView = scrolled
  })

  it('그 웹훅을 펼치고 거기까지 내린다', async () => {
    mount('/admin/webhooks?hook=h2')
    const name = await screen.findByRole('button', { name: '생산 시스템' })
    expect(name).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByRole('button', { name: '검사 시스템' })).toHaveAttribute(
      'aria-expanded',
      'false',
    )
    await waitFor(() => expect(webhookApi.deliveries).toHaveBeenCalledWith('h2'))
    expect(scrolled).toHaveBeenCalledTimes(1)
    expect(scrolled.mock.instances[0]).toHaveAttribute('id', 'hook-h2')
  })

  it('펼친 것이 주소에 남고, 접으면 빠진다 — 누를 때마다 화면이 튀지는 않는다', async () => {
    mount('/admin/webhooks')
    const name = await screen.findByRole('button', { name: '검사 시스템' })
    await userEvent.click(name)
    expect(screen.getByLabelText('지금 주소')).toHaveTextContent('?hook=h1')
    await userEvent.click(name)
    expect(screen.getByLabelText('지금 주소')).toHaveTextContent('')
    expect(scrolled).not.toHaveBeenCalled()
  })

  it('그 사이 지운 웹훅이면 그렇다고 말한다', async () => {
    mount('/admin/webhooks?hook=gone')
    expect(await screen.findByText(/링크가 가리키는 웹훅이 없습니다/)).toBeInTheDocument()
    expect(webhookApi.deliveries).not.toHaveBeenCalled()
  })
})
