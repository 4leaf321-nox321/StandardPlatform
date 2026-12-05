/**
 * AI 호출 예시(ADR 0111) — 저장된 예시와 그 호출 · 요령 · 낡음을 보이고, 「이 질문이면」 은 AI 가
 * 받을 예시와 점수를 그대로 보이며, 삭제는 확인 창을 거친다.
 */

import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { CallExample, CallExamples as Listed } from '@/modules/aiexamples/api'
import { CallExamples } from '@/modules/aiexamples/CallExamples'

const callExamplesApi = vi.hoisted(() => ({
  list: vi.fn(),
  remove: vi.fn(),
  refresh: vi.fn(),
}))
vi.mock('@/modules/aiexamples/api', () => ({ callExamplesApi }))

function example(extra: Partial<CallExample> = {}): CallExample {
  return {
    id: 'e1',
    question: '작년 시장 서비스 접수가 국가별로 몇 건씩이야?',
    calls: [
      {
        tool: 'objects_summary',
        args: { type_slug: 'svc_case', group_by: 'properties.country' },
      },
    ],
    note: '기간은 received_date 로 거른다',
    saved_by_label: '관리자',
    saved_at: '2026-12-06T03:00:00Z',
    created_at: '2026-12-06T03:00:00Z',
    score: null,
    by: null,
    stale: [],
    meaning: true,
    ...extra,
  }
}

function listed(items: CallExample[], extra: Partial<Listed> = {}): Listed {
  return {
    items,
    total: items.length,
    saved: items.length,
    limit: 500,
    how: '전부',
    problem: null,
    ...extra,
  }
}

describe('AI 호출 예시', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('저장된 예시의 호출 · 요령 · 낡음을 보이고, 뜻이 없는 예시가 있으면 다시 계산한다', async () => {
    callExamplesApi.list.mockResolvedValue(
      listed([
        example(),
        example({
          id: 'e2',
          question: '모델마다 접수 몇 건',
          note: '',
          stale: ['타입 old_case 이(가) 없습니다'],
          meaning: false,
        }),
      ]),
    )
    callExamplesApi.refresh.mockResolvedValue({ done: 1, problem: null })
    render(<CallExamples />)

    expect(await screen.findByText('저장된 예시 2개 / 500개까지')).toBeInTheDocument()
    expect(screen.getAllByText(/objects_summary/)).toHaveLength(2)
    expect(screen.getByText('요령: 기간은 received_date 로 거른다')).toBeInTheDocument()
    expect(screen.getByText(/낡음 — 타입 old_case 이\(가\) 없습니다/)).toBeInTheDocument()
    expect(screen.getByText(/뜻으로 찾기 전/)).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: '뜻 다시 계산' }))
    expect(await screen.findByText('예시 1개의 뜻을 다시 계산했습니다.')).toBeInTheDocument()
    expect(callExamplesApi.list).toHaveBeenCalledTimes(2)
  })

  it('「이 질문이면」 은 AI 가 받을 예시와 점수를, 없으면 그렇게 말한다', async () => {
    callExamplesApi.list.mockImplementation(async (q: string) =>
      q === '나라마다 접수'
        ? listed([example({ score: 0.91, by: '뜻' })], { how: '뜻', saved: 3 })
        : q
          ? listed([], { how: '글자', problem: '뜻으로 찾기가 비활성입니다', saved: 3 })
          : listed([example()]),
    )
    render(<CallExamples />)
    await screen.findByText('저장된 예시 1개 / 500개까지')

    await userEvent.type(screen.getByLabelText('이 질문이면'), '나라마다 접수')
    await userEvent.click(screen.getByRole('button', { name: '찾기' }))
    expect(await screen.findByText('AI 가 받을 예시 1개(뜻으로 찾음)')).toBeInTheDocument()
    expect(screen.getByText('뜻 0.91')).toBeInTheDocument()
    expect(callExamplesApi.list).toHaveBeenLastCalledWith('나라마다 접수')

    await userEvent.clear(screen.getByLabelText('이 질문이면'))
    await userEvent.type(screen.getByLabelText('이 질문이면'), '부서별 사용자 수')
    await userEvent.click(screen.getByRole('button', { name: '찾기' }))
    expect(await screen.findByText(/비슷한 예시가 없습니다/)).toBeInTheDocument()
    expect(screen.getByText('뜻으로 찾기가 비활성입니다')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: '전체 보기' }))
    expect(await screen.findByText('저장된 예시 1개 / 500개까지')).toBeInTheDocument()
  })

  it('삭제는 확인 창을 거친다', async () => {
    callExamplesApi.list.mockResolvedValueOnce(listed([example()])).mockResolvedValue(listed([]))
    callExamplesApi.remove.mockResolvedValue(undefined)
    render(<CallExamples />)
    await screen.findByText('저장된 예시 1개 / 500개까지')

    await userEvent.click(screen.getByRole('button', { name: '삭제' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText(/더 이상 AI 에게 가지 않습니다/)).toBeInTheDocument()
    expect(callExamplesApi.remove).not.toHaveBeenCalled()
    await userEvent.click(within(dialog).getByRole('button', { name: '삭제' }))
    await waitFor(() => expect(callExamplesApi.remove).toHaveBeenCalledWith('e1'))
    expect(await screen.findByText('아직 저장된 예시가 없습니다.')).toBeInTheDocument()
  })
})
