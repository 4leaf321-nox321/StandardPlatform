/**
 * AI 활용 현황이 지키는 것 — **수만 보이고, 시스템 관리자가 아니면 자리를 안 띄운다**(ADR 0115).
 */

import { render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/shared/api/client'

const qualityApi = vi.hoisted(() => ({ aiUsage: vi.fn() }))
vi.mock('@/modules/objects/api', () => ({ qualityApi }))

describe('AI 활용 현황', () => {
  it('통로마다 달마다 만든 수와 사람이 수정한 비율 · 계획의 끝 · 추천대로를 보인다', async () => {
    qualityApi.aiUsage.mockResolvedValue({
      months: ['2026-11', '2026-12'],
      made: [
        { month: '2026-12', channel: 'kit', label: '정제 키트', objects: 1200, relations: 30 },
        { month: '2026-11', channel: 'mcp', label: 'MCP(AI)', objects: 4, relations: 0 },
      ],
      corrected: [{ key: 'kit', label: '정제 키트', made: 200, corrected: 18 }],
      calibration: [{ key: '0.9 이상', label: '0.9 이상', made: 150, corrected: 3 }],
      plans: [
        {
          channel: 'kit',
          label: '정제 키트',
          planned: 5,
          applied: 3,
          cancelled: 1,
          failed: 0,
          waiting: 0,
          abandoned: 1,
          working: 0,
        },
      ],
      review: [
        {
          kind: 'proposed_relation',
          origin: 'mcp',
          label: '제안된 관계 · AI(MCP)',
          decided: 10,
          recommended: 8,
          followed: 6,
        },
      ],
      window: '2026-08-09 ~ 2026-11-07',
      notes: ['사람이 수정한 비율은 최솟값입니다 — …'],
    })
    const { AiUsage } = await import('@/modules/objects/AiUsage')
    render(<AiUsage />)

    await waitFor(() => expect(screen.getByText('AI 활용 현황')).toBeInTheDocument())
    expect(await screen.findByText('1,200 · 30')).toBeInTheDocument()
    expect(screen.getByText('4 · 0')).toBeInTheDocument()
    expect(screen.getByText('9%')).toBeInTheDocument() // 18 / 200
    expect(screen.getByText('2%')).toBeInTheDocument() // 3 / 150
    expect(screen.getByText('(만든 때 2026-08-09 ~ 2026-11-07)')).toBeInTheDocument()
    expect(screen.getByText('제안된 관계 · AI(MCP)')).toBeInTheDocument()
    expect(screen.getByText('6 (75%)')).toBeInTheDocument()
    expect(screen.getByText(/최솟값입니다/)).toBeInTheDocument()
  })

  it('시스템 관리자가 아니면(403) 자리를 안 띄운다 — 오류로 읽히지 않게', async () => {
    qualityApi.aiUsage.mockRejectedValue(
      new ApiError(403, { error: { code: 'AUTH-0003', message: '시스템 관리자만' } }),
    )
    const { AiUsage } = await import('@/modules/objects/AiUsage')
    const { container } = render(<AiUsage />)
    await waitFor(() => expect(qualityApi.aiUsage).toHaveBeenCalled())
    await waitFor(() => expect(container).toBeEmptyDOMElement())
  })
})
