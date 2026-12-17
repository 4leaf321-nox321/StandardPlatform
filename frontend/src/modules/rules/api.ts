/**
 * 데이터 규칙(ADR 0120) — 「이 조건에 맞는 객체가 있으면 안 된다」 를 저장해 두고 밤마다 센다.
 *
 * 조건은 목록의 조건(`Condition`)과 같은 문법이다 — 맞으면 위반. 위반 수는 **보는 사람의 눈으로**
 * 다시 센 것이라 사람마다 다를 수 있고, 그 사람이 볼 수 없는 칸을 쓰는 규칙은 수가 없다(null).
 */

import type { Condition } from '@/modules/objects/api'
import { api } from '@/shared/api/client'

export type RuleSeverity = 'warning' | 'info'
export type RuleRunState = 'ok' | 'time' | 'broken' | 'error'

export interface RuleObject {
  id: string
  type_slug: string
  label: string
  first_seen_at?: string | null
}

export interface RuleRun {
  started_at: string
  finished_at: string | null
  reason: string
  state: RuleRunState
  total: number | null
  new: number | null
  gone: number | null
  baseline: boolean
  seconds: number | null
  message: string
}

export interface DataRule {
  id: string
  type_slug: string
  type_label: string
  name: string
  basis: string
  severity: RuleSeverity
  conditions: Condition[]
  /** 조건을 사람의 말로 — 「단계 = 양산 · 규격서 = ∅」. */
  summary: string
  workspace_slug: string | null
  workspace_label: string | null
  is_active: boolean
  via: 'screen' | 'mcp' | 'api'
  created_by: string | null
  created_at: string
  updated_at: string
  can_edit: boolean
  watching: boolean
  /** 그 조건을 건 목록 화면 — `/o/<타입>?f.…`. */
  list_url: string
  /** 보는 사람의 눈으로 센 위반 수 — 확인 전이거나 볼 수 없는 칸을 쓰면 null. */
  violations: number | null
  /** 적어 둔 위반(5,000건)을 넘었나 — 넘으면 수는 「그 이상」. */
  over: boolean
  last_run: RuleRun | null
  /** 최근 확인의 위반 수 — 모든 것을 보는 사람에게만. */
  trend: number[]
}

export interface DataRuleDetail extends DataRule {
  objects: RuleObject[]
  runs: RuleRun[]
  hidden_note: string | null
}

export interface DataRuleList {
  rules: DataRule[]
  can_create: boolean
}

export interface DataRuleInput {
  type_slug: string
  name: string
  conditions: Condition[]
  basis: string
  severity: RuleSeverity
  workspace_slug: string | null
}

export interface DataRulePreview {
  type_slug: string
  type_label: string
  name: string
  basis: string
  severity: RuleSeverity
  workspace_slug: string | null
  /** 「전사(모든 객체)」 · 「품질팀 부서가 가진 객체」. */
  scope: string
  conditions: Condition[]
  summary: string
  /** 지금 맞는 객체 수 — 읽기 상한 안에 다 세지 못했으면 null(`notes` 가 말한다). */
  matching: number | null
  sample: RuleObject[]
  total_objects: number | null
  notes: string[]
  list_url: string
}

export interface DataRuleSaved {
  saved: boolean
  rule: DataRule | null
}

export interface ObjectRuleViolation {
  rule_id: string
  name: string
  basis: string
  severity: RuleSeverity
  /** 밤 확인이 처음 본 때 — 그 뒤 지금 값으로만 본 위반이면 비어 있다. */
  first_seen_at: string | null
  /** 지금 값으로 봤나 — 아니면(시간 안에 못 봄) 지난 확인이 적은 것. 시험 자료에는 없을 수 있다. */
  checked_now?: boolean
}

export interface DataRulePatch {
  name?: string
  conditions?: Condition[]
  basis?: string
  severity?: RuleSeverity
  is_active?: boolean
}

export const ruleApi = {
  list: (typeSlug?: string) =>
    api.get<DataRuleList>(
      `/data-rules${typeSlug ? `?type_slug=${encodeURIComponent(typeSlug)}` : ''}`,
    ),
  get: (id: string) => api.get<DataRuleDetail>(`/data-rules/${id}`),
  preview: (body: DataRuleInput) => api.post<DataRulePreview>('/data-rules/preview', body),
  create: (body: DataRuleInput) => api.post<DataRuleSaved>('/data-rules', body),
  update: (id: string, body: DataRulePatch) => api.patch<DataRule>(`/data-rules/${id}`, body),
  remove: (id: string) => api.delete<void>(`/data-rules/${id}`),
  check: (id: string) => api.post<{ status: string }>(`/data-rules/${id}/check`),
  watch: (id: string, on: boolean) =>
    on ? api.put<void>(`/data-rules/${id}/watch`) : api.delete<void>(`/data-rules/${id}/watch`),
  ofObject: (objectId: string) => api.get<ObjectRuleViolation[]>(`/data-rules/objects/${objectId}`),
}

/** 지난 확인을 한 마디로 — 목록 · 상세가 함께 쓴다. */
export function runText(run: RuleRun | null): string {
  if (!run) return '아직 확인 전'
  if (run.state === 'time') return '시간 넘음 — 조건을 좁히세요'
  if (run.state === 'broken') return '깨짐 — 정의가 바뀌어 조건이 맞지 않습니다'
  if (run.state === 'error') return '확인 실패 — 서버 기록 확인'
  if (run.baseline) return '기준선 — 이미 있던 위반은 알리지 않습니다'
  if (run.new) return `새 위반 ${run.new}건`
  return '새 위반 없음'
}
