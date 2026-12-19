/**
 * 데이터 규칙(ADR 0120) — 「이 조건에 맞는 객체가 있으면 안 된다」 를 저장해 두고 밤마다 센다.
 *
 * 조건은 목록의 조건(`Condition`)과 같은 문법이다 — 맞으면 위반. 위반 수는 **보는 사람의 눈으로**
 * 다시 센 것이라 사람마다 다를 수 있고(지난 확인의 수도 그렇다), 그 사람이 볼 수 없는 칸을 쓰는
 * 규칙은 그 사람에게 없다(목록에 안 나온다).
 */

import type { Condition } from '@/modules/objects/api'
import { api } from '@/shared/api/client'

export type RuleSeverity = 'warning' | 'info'
/** 확인 한 번의 끝 — `skipped` 는 밤 확인의 시간 안에 차례가 오지 않은 것(세지 않았다). */
export type RuleRunState = 'ok' | 'time' | 'broken' | 'error' | 'skipped'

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
  /**
   * 규칙 쪽 기준선(처음 · 조건 수정 · 다시 활성화 · 부서 통폐합)이었나. 5,000건을 넘었다가
   * 내려온 확인은 new · gone 이 null 이고 말(`message`)로 밝힌다.
   */
  baseline: boolean
  seconds: number | null
  /** 끝까지 못 센 까닭이나 끝까지 센 확인의 덧말 — 모든 것을 보지 않는 사람에게는 덧말이 빈다. */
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
  /** 보는 사람의 눈으로 센 위반 수 — 확인 전이거나 그 사람의 눈으로 조건이 서지 않으면 null. */
  violations: number | null
  /** 적어 둔 위반(5,000건)을 넘었나 — 넘으면 수는 「그 이상」. 그것도 보는 사람의 수로 정한다. */
  over: boolean
  /** 지난 확인 — 모든 것을 보지 않는 사람에게는 수가 그 사람의 것이고 풀림(gone)은 null. */
  last_run: RuleRun | null
  /** 최근 확인의 위반 수 — 모든 것을 보는 사람에게만. */
  trend: number[]
}

export interface DataRuleDetail extends DataRule {
  objects: RuleObject[]
  runs: RuleRun[]
  hidden_note: string | null
  /** 이 규칙의 확인이 아직 시작 전으로 기다린다 — 그동안 「지금 확인」 을 더 넣지 않는다. */
  check_queued?: boolean
}

/** 「지금 확인」 의 답 — `already` 면 이미 대기 중인 확인이 있어 새로 추가하지 않았다. */
export interface DataRuleCheck {
  status: string
  already?: boolean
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
  check: (id: string) => api.post<DataRuleCheck>(`/data-rules/${id}/check`),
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
  if (run.state === 'skipped') return '이번 밤 못 돎 — 수는 지난 확인의 것입니다'
  if (run.baseline) return '기준선 — 이미 있던 위반은 알리지 않습니다'
  if (run.new) return `새 위반 ${run.new}건`
  return '새 위반 없음'
}
