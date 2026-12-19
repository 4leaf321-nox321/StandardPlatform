/**
 * AI 활용 현황이 지키는 것 — **수만 보이고, 시스템 관리자가 아니면 자리를 안 띄우고, 펼칠 때만
 * 부른다**(ADR 0115 · 2026-12-19 점검 L4).
 */

import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/shared/api/client'

const qualityApi = vi.hoisted(() => ({ aiUsage: vi.fn() }))
vi.mock('@/modules/objects/api', () => ({ qualityApi }))
const auth = vi.hoisted(() => ({ admin: true }))
vi.mock('@/shared/auth/AuthContext', () => ({
  useOptionalAuth: () => ({ user: { is_system_admin: auth.admin, memberships: [] } }),
}))

beforeEach(() => {
  qualityApi.aiUsage.mockReset()
  auth.admin = true
})

async function opened() {
  const { AiUsage } = await import('@/modules/objects/AiUsage')
  const drawn = render(<AiUsage />)
  await userEvent.click(screen.getByRole('button', { name: '펼치기' }))
  return drawn
}

describe('AI 활용 현황', () => {
  it('접힌 채로 시작하고 펼칠 때만 부른다 — 감사 기록을 세는 무거운 요청이다', async () => {
    qualityApi.aiUsage.mockResolvedValue({
      months: ['2026-12'],
      made: [],
      corrected: [],
      calibration: [],
      plans: [],
      review: [],
      window: '2026-08-21 ~ 2026-11-19',
      notes: [],
      counted_at: '2026-12-19T05:03:00Z',
      uncounted: [],
    })
    const { AiUsage } = await import('@/modules/objects/AiUsage')
    render(<AiUsage />)
    expect(screen.getByText('AI 활용 현황')).toBeInTheDocument()
    expect(qualityApi.aiUsage).not.toHaveBeenCalled()

    await userEvent.click(screen.getByRole('button', { name: '펼치기' }))
    expect(await screen.findByText(/에 센 수\)/)).toBeInTheDocument()
    expect(qualityApi.aiUsage).toHaveBeenCalledTimes(1)
    expect(screen.getByText('최근 6개월에 만든 객체 · 관계가 없습니다.')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: '접기' }))
    expect(screen.queryByText(/에 센 수\)/)).not.toBeInTheDocument()
  })

  it('시스템 관리자가 아니면 자리를 안 띄우고 부르지도 않는다', async () => {
    auth.admin = false
    const { AiUsage } = await import('@/modules/objects/AiUsage')
    const { container } = render(<AiUsage />)
    expect(container).toBeEmptyDOMElement()
    expect(qualityApi.aiUsage).not.toHaveBeenCalled()
  })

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
      counted_at: '2026-12-19T05:03:00Z',
      uncounted: [],
    })
    await opened()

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

  it('읽기 상한에 걸려 세지 못한 구역은 「없습니다」 가 아니라 세지 못했다고 말한다', async () => {
    qualityApi.aiUsage.mockResolvedValue({
      months: ['2026-12'],
      made: [],
      corrected: [],
      calibration: [],
      plans: [],
      review: [],
      window: '2026-08-21 ~ 2026-11-19',
      notes: ['감사 기록이 많아 「달마다 만든 객체 · 관계」 를 60초 안에 세지 못했습니다 — …'],
      counted_at: '2026-12-19T05:03:00Z',
      uncounted: ['made', 'corrected'],
    })
    await opened()

    expect(await screen.findAllByText(/읽기 상한 안에 세지 못했습니다/)).toHaveLength(2)
    expect(screen.queryByText('최근 6개월에 만든 객체 · 관계가 없습니다.')).not.toBeInTheDocument()
    expect(
      screen.queryByText('그 기간에 화면 밖에서 만든 객체가 없습니다.'),
    ).not.toBeInTheDocument()
  })

  it('임시 파일 상한에 끊겼을 때 「시간 안에」 라고 하지 않는다 — 까닭은 아래 안내가 말한다', async () => {
    // 정렬 · 해시가 디스크로 넘쳐 임시 파일 상한(507)에 끊긴 설치 — 「제한 시간」 을 읽은
    // 관리자는 시간 상한을 늘려도 계속 비었다(2026-12-19 재점검).
    qualityApi.aiUsage.mockResolvedValue({
      months: ['2026-12'],
      made: [],
      corrected: [],
      calibration: [],
      plans: [],
      review: [],
      window: '2026-08-21 ~ 2026-11-19',
      notes: [
        '감사 기록이 많아 「달마다 만든 객체 · 관계」 를 임시 파일 상한(5GB) 안에 세지 못했습니다 — …',
      ],
      counted_at: '2026-12-19T05:03:00Z',
      uncounted: ['made'],
    })
    await opened()

    expect(await screen.findByText(/읽기 상한 안에 세지 못했습니다/)).toBeInTheDocument()
    expect(screen.queryAllByText(/시간 안에/)).toHaveLength(0)
    expect(screen.getByText(/임시 파일 상한\(5GB\) 안에 세지 못했습니다/)).toBeInTheDocument()
  })

  it('서버가 403 이면(그 사이 시스템 관리자에서 빠짐) 내용을 안 띄운다 — 오류로 읽히지 않게', async () => {
    qualityApi.aiUsage.mockRejectedValue(
      new ApiError(403, { error: { code: 'AUTH-0003', message: '시스템 관리자만' } }),
    )
    await opened()
    await waitFor(() => expect(qualityApi.aiUsage).toHaveBeenCalled())
    await waitFor(() => expect(screen.queryByText('불러오는 중…')).not.toBeInTheDocument())
    expect(screen.queryByText('시스템 관리자만')).not.toBeInTheDocument()
  })
})
