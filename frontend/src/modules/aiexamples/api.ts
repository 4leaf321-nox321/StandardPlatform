/**
 * 검증된 호출 예시(ADR 0111) — 사람이 맞다고 한 「질문 → MCP 호출」. 비슷한 질문이 오면 MCP 가
 * AI 에게 예시로 돌려준다. 저장은 MCP(`call_example_save`)가 사람의 확인 뒤에 하고, 이 화면은
 * 보고 · 시험해 보고 · 삭제한다(시스템 관리자).
 */

import { api } from '@/shared/api/client'

export interface ExampleCall {
  tool: string
  args: Record<string, unknown>
}

export interface CallExample {
  id: string
  question: string
  calls: ExampleCall[]
  note: string
  saved_by_label: string | null
  saved_at: string
  created_at: string
  /** 비슷한 정도(0 ~ 1) — 찾을 때만. */
  score: number | null
  by: '뜻' | '글자' | null
  /** 인자가 가리키는 타입이 지금 없다 — AI 는 본뜨지 않는다. */
  stale: string[]
  /** 뜻의 자리가 지금 모델의 것으로 있나 — 없으면 글자로만 찾힌다. */
  meaning: boolean
}

export interface CallExamples {
  items: CallExample[]
  total: number
  saved: number
  limit: number
  how: '뜻' | '글자' | '전부'
  problem: string | null
}

export const callExamplesApi = {
  list: (q = '') =>
    api.get<CallExamples>(
      q ? `/call-examples?q=${encodeURIComponent(q)}&limit=5` : '/call-examples',
    ),
  remove: (id: string) => api.delete<void>(`/call-examples/${id}`),
  refresh: () => api.post<{ done: number; problem: string | null }>('/call-examples/refresh', {}),
}
