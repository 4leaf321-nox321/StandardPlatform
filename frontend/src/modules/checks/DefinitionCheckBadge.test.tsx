/**
 * 정의 · 지표의 검증 표시(ADR 0118) — **검증을 아무도 안 쓰는 설치에서는 아무것도 안 보이고,
 * 검증할 수 있는 사람에게는 늘 단추가 서며, 근거를 함께 남기고 해제할 수 있다.**
 */

import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const client = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn(), delete: vi.fn() }))
vi.mock('@/shared/api/client', () => ({ api: client }))

import type { DefinitionCheckView } from '@/modules/checks/DefinitionCheckBadge'
import { DefinitionCheckBadge } from '@/modules/checks/DefinitionCheckBadge'

function view(extra: Partial<DefinitionCheckView> = {}): DefinitionCheckView {
  return {
    kind: 'metric',
    slug: 'defect-rate',
    label: '불량률',
    state: 'unchecked',
    checked_by: '',
    checked_at: null,
    note: '',
    can_check: false,
    listed: false,
    ...extra,
  }
}

describe('검증 표시', () => {
  beforeEach(() => {
    client.get.mockReset()
    client.put.mockReset()
    client.delete.mockReset()
  })

  it('검증을 안 쓰는 설치에서 검증할 수 없는 사람에게는 아무것도 안 보인다', async () => {
    client.get.mockResolvedValue(view())
    render(<DefinitionCheckBadge kind="metric" slug="defect-rate" />)
    await waitFor(() =>
      expect(client.get).toHaveBeenCalledWith('/definition-checks/metric/defect-rate'),
    )
    expect(screen.queryByTestId('definition-check')).toBeNull()
  })

  it('검증을 쓰는 설치에서는 누구에게나 상태와 확인한 사람 · 근거가 보인다', async () => {
    client.get.mockResolvedValue(
      view({
        state: 'changed',
        checked_by: '품질팀 김',
        checked_at: '2026-12-01T00:00:00Z',
        note: '품질 기준서 3.2',
        listed: true,
      }),
    )
    render(<DefinitionCheckBadge kind="metric" slug="defect-rate" />)
    const badge = await screen.findByTestId('definition-check')
    expect(badge).toHaveTextContent('검증 뒤 바뀜')
    expect(badge.getAttribute('title')).toContain('품질팀 김')
    expect(badge.getAttribute('title')).toContain('근거: 품질 기준서 3.2')
    // 검증할 수 없는 사람에게는 단추가 아니다.
    expect(badge.tagName).toBe('SPAN')
  })

  it('검증할 수 있는 사람은 근거를 적어 검증하고, 다시 받아 온다', async () => {
    client.get
      .mockResolvedValueOnce(view({ can_check: true }))
      .mockResolvedValueOnce(
        view({ can_check: true, listed: true, state: 'checked', note: '회의록 12-08' }),
      )
    client.put.mockResolvedValue({})
    render(<DefinitionCheckBadge kind="type" slug="defect" />)
    const user = userEvent.setup()

    await user.click(await screen.findByTestId('definition-check'))
    expect(screen.queryByRole('button', { name: '검증 해제' })).toBeNull()
    await user.type(screen.getByLabelText('근거'), '회의록 12-08')
    await user.click(screen.getByRole('button', { name: '검증' }))

    expect(client.put).toHaveBeenCalledWith('/definition-checks/type/defect', {
      note: '회의록 12-08',
    })
    await waitFor(() => expect(screen.getByTestId('definition-check')).toHaveTextContent('검증됨'))
  })

  it('검증된 것은 해제할 수 있다', async () => {
    client.get
      .mockResolvedValueOnce(view({ can_check: true, listed: true, state: 'checked' }))
      .mockResolvedValueOnce(view({ can_check: true, listed: false }))
    client.delete.mockResolvedValue(undefined)
    render(<DefinitionCheckBadge kind="metric" slug="defect-rate" />)
    const user = userEvent.setup()

    await user.click(await screen.findByTestId('definition-check'))
    expect(screen.getByRole('button', { name: '다시 검증' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '검증 해제' }))

    expect(client.delete).toHaveBeenCalledWith('/definition-checks/metric/defect-rate')
    await waitFor(() => expect(screen.getByTestId('definition-check')).toHaveTextContent('미검증'))
  })
})
