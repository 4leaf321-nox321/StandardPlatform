/**
 * 눈여겨볼 것(ADR 0032) — 플랫폼이 스스로 지표를 훑어 찾은 결론.
 *
 * 읽기는 누구나(그 지표의 셀이 든 부서를 모두 보는 사람에게만 서버가 보인다), 그만 보기 · 끄기 ·
 * 지금 훑기는 시스템 관리자. 알림 받기(ADR 0109)는 결론이 보이는 사람이 자기 것만 켠다.
 */

import { api } from '@/shared/api/client'

export type InsightKind = 'change' | 'worse' | 'high' | 'signal'

export interface Insight {
  id: string
  metric_slug: string
  metric_label: string
  kind: InsightKind
  kind_label: string
  recipe: string
  recipe_label: string
  title: string
  detail: Record<string, unknown>
  /** 세기(|ln 적게 잡은 비|) x 근거(log10(1 + 건수)), 잠정이면 절반 — 줄 세우는 데만. */
  score: number
  first_seen_at: string
  last_seen_at: string
  /** 마지막 훑기에 다시 안 나왔다. */
  past: boolean
  dismissed: boolean
  /**
   * 판정 유보 — 미반영 구간이 있는 훑기에서 새로 선 결론(그 말은 `detail.data_gap`). 결론으로
   * 말하지 않는다 — 목록은 점수와 상관없이 뒤에 둔다(ADR 0059).
   */
  held?: boolean
  /** 그 분석을 그 인자로 연다. */
  link: string
  /** 같은 줄이 선 다른 지표의 이름 — 목록에는 하나만 보인다. */
  also?: string[]
}

export interface Insights {
  items: Insight[]
  total: number
  scanned_at: string | null
}

/** 내가 알림 받는 지표 하나(ADR 0109). */
export interface InsightWatched {
  slug: string
  label: string
  /** 켠 때. */
  since: string
  /** 지금 그 지표의 결론이 보이는가 — 거짓이면 알림이 가지 않는다(켠 것은 남는다). */
  visible: boolean
  /** 훑기가 꺼진 지표 — 훑지 않으니 알림도 없다. */
  insights_off: boolean
  is_active: boolean
}

export interface InsightQuery {
  metric?: string
  kind?: InsightKind
  days?: number
  include_past?: boolean
  include_dismissed?: boolean
  limit?: number
}

function query(params: InsightQuery): string {
  const out = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === false || value === '') continue
    out.set(key, String(value))
  }
  const text = out.toString()
  return text ? `?${text}` : ''
}

export const insightsApi = {
  list: (params: InsightQuery = {}) => api.get<Insights>(`/insights${query(params)}`),
  dismiss: (id: string, dismissed: boolean) =>
    api.put<Insight>(`/insights/${id}/dismissed`, { dismissed }),
  scan: (metric?: string) =>
    api.post<{ queued: number }>('/insights/scan', metric ? { metric } : {}),
  setMetric: (slug: string, off: boolean) =>
    api.put<{ slug: string; off: boolean }>(`/insights/metrics/${slug}`, { off }),
  /** 내가 알림 받는 지표(ADR 0109). */
  watching: () => api.get<InsightWatched[]>('/insights/watching'),
  /** 그 지표에 새 결론이 서면 훑기 한 번에 한 통 — 결론이 보이는 사람만 켠다. */
  setWatch: (slug: string, on: boolean) =>
    api.put<{ slug: string; watching: boolean }>(`/insights/metrics/${slug}/watch`, { on }),
}
