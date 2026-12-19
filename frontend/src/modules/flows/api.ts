/**
 * 상태 흐름(ADR 0121) — 「이 속성은 이 걸음으로만 바뀐다」.
 *
 * 값 하나를 고르는 선택 속성에 둔다. **경고만**(기본)이면 흐름 밖 수정도 받고 기록 · 답에 남기며,
 * **막기**면 사람 · AI 의 수정은 거절한다(그 객체의 관리자는 화면에서 사유를 적고 넘는다). 되돌리기 ·
 * 파일 가져오기 · 묶음 · 데이터 소스 · 이관 · 병합은 막지 않고 적기만 한다.
 */

import type { FlowStep, TypeFlow } from '@/modules/ontology/api'
import { ApiError, api } from '@/shared/api/client'

export type { FlowStep, TypeFlow }

export type FlowMode = 'warn' | 'block'
export type FlowKind = 'not_in_flow' | 'not_initial' | 'cleared' | 'action_only'

export interface StateFlow {
  /** 미리 보기(아직 저장 안 함)면 null. */
  id: string | null
  type_slug: string
  type_label: string
  property_key: string
  property_label: string
  /** 그 속성의 선택할 값 — 표를 이 차례로 그린다. */
  options: string[]
  mode: FlowMode
  /** 지금 방식이 된 때 — 「경고만으로 둔 뒤 흐름 밖 변경」 을 여기서부터 센다. */
  mode_since: string | null
  steps: FlowStep[]
  initial: string[]
  created_at: string | null
  updated_at: string | null
}

export interface FlowInput {
  type_slug: string
  property_key: string
  steps: FlowStep[]
  initial: string[]
  mode: FlowMode
}

export interface FlowPatch {
  steps?: FlowStep[]
  initial?: string[]
  mode?: FlowMode
}

export interface PathCount {
  path: string
  label: string
  /** 사람 · AI 의 수정 길에서 토큰(AI · 스크립트)이었나. */
  by_token: boolean
  count: number
  /** 막기에서 거절되는 길인가(사람 · AI 의 수정) — 아니면 적기만 한다. */
  blocked: boolean
}

export interface FlowSample {
  object_id: string
  label: string
  before: string | null
  after: string | null
  kind: FlowKind
  kind_label: string
  path: string
  path_label: string
  by_token: boolean
  actor: string
  at: string
}

export interface FlowImpact {
  days: number
  /** 대어 본 변경 수. */
  total: number
  /** 그중 흐름 밖. */
  off: number
  /** 그중 막기에서 거절됐을 것(사람 · AI 의 수정). */
  blocked: number
  paths: PathCount[]
  /** 흐름 밖으로 수정한 토큰의 주인 — 막기로 바꾸면 그 토큰의 수정이 거절된다. */
  tokens: { actor: string; count: number }[]
  samples: FlowSample[]
  complete: boolean
  note: string
}

export interface FlowPreview {
  flow: StateFlow
  /** 지난 90일의 감사 기록(수정만)에 이 흐름을 대어 본 것. */
  impact: FlowImpact
}

/** 흐름을 삭제하면 함께 삭제되는 기록 — 삭제 확인이 그 수를 말한다(ADR 0121 §3). */
export interface FlowDeletePlan {
  /** 변경 기록 전부 — 흐름 안 · 밖(머문 날의 근거). */
  changes: number
  /** 그중 흐름 밖 변경. */
  off: number
}

export interface FlowChange {
  id: number
  object_id: string
  object_label: string
  before: string | null
  after: string | null
  on_flow: boolean
  kind: FlowKind | null
  kind_label: string
  path: string
  path_label: string
  by_token: boolean
  actor: string
  override_reason: string | null
  at: string
}

export interface FlowQuality {
  flow: StateFlow
  /** 최근 30일 — 보는 사람이 볼 수 있는 객체로. */
  changes: number
  off: number
  /** 관리자 사유로 막기를 넘은 수. */
  overrides: number
  paths: PathCount[]
}

export interface FlowStay {
  value: string
  /** 그 값에서 다음 값으로 간 수(최근 1년). */
  finished: number
  median_days: number | null
  /** 지금 그 값인 객체 수. */
  staying: number
}

export interface ObjectFlow {
  flow_id: string
  property_key: string
  property_label: string
  mode: FlowMode
  current: string | null
  /** 지금 값에 들어간 때 — 흐름을 정하기 전부터면 비어 있다. */
  since: string | null
  /** 갈 수 있는 값 — `action` 이 있으면 그 행동으로만(`action_label` 은 그 행동의 이름). */
  nexts: { value: string; action: string | null; action_label?: string | null }[]
  recent: FlowChange[]
  /** 막기에서 사유를 적고 흐름 밖으로 수정할 수 있나(그 객체의 관리자, 화면에서만). */
  can_override: boolean
}

/** 만들기 · 수정의 답에 실리는 흐름 밖 변경 — 저장은 됐고 기록에 남았다. */
export interface FlowWarning {
  property: string
  label: string
  before: string | null
  after: string | null
  kind: FlowKind
  mode: FlowMode
  message: string
}

export const flowApi = {
  list: (typeSlug?: string) =>
    api.get<StateFlow[]>(
      `/state-flows${typeSlug ? `?type_slug=${encodeURIComponent(typeSlug)}` : ''}`,
    ),
  get: (id: string) => api.get<StateFlow>(`/state-flows/${id}`),
  preview: (body: FlowInput) => api.post<FlowPreview>('/state-flows/preview', body),
  create: (body: FlowInput) => api.post<StateFlow>('/state-flows', body),
  update: (id: string, body: FlowPatch) => api.patch<StateFlow>(`/state-flows/${id}`, body),
  remove: (id: string) => api.delete<void>(`/state-flows/${id}`),
  deletePlan: (id: string) => api.get<FlowDeletePlan>(`/state-flows/${id}/delete-plan`),
  impact: (id: string) => api.get<FlowImpact>(`/state-flows/${id}/impact`),
  changes: (id: string) => api.get<FlowChange[]>(`/state-flows/${id}/changes`),
  stays: (id: string) => api.get<FlowStay[]>(`/state-flows/${id}/stays`),
  quality: () => api.get<FlowQuality[]>('/state-flows/quality'),
  ofObject: (objectId: string) => api.get<ObjectFlow[]>(`/state-flows/objects/${objectId}`),
}

export const MODE_LABELS: Record<FlowMode, string> = {
  warn: '경고만',
  block: '막기',
}

/** 지금 값에서 갈 수 있는 값 — 지금 값이 빈 값 · 옛 값이면 처음 값(없으면 아무 값). */
export function nextsOf(flow: TypeFlow, options: string[], current: unknown): FlowStep[] {
  const here = typeof current === 'string' && options.includes(current) ? current : null
  if (here === null) {
    const firsts = flow.initial.length > 0 ? flow.initial : options
    return firsts.map((one) => ({ from: '', to: one }))
  }
  return flow.steps.filter((one) => one.from === here && options.includes(one.to))
}

/** 행동으로만 가는 값 — 「단종(행동 「단종 처리」 로만)」, 이름을 모르면 「단종(행동으로만)」. */
export function actionOnly(value: string, action: string | null | undefined, name?: string | null) {
  if (!action) return value
  return name ? `${value}(행동 「${name}」 로만)` : `${value}(행동으로만)`
}

/** 수정 폼의 칸 아래 한 줄 — 「상태 흐름(막기) — 지금 「시험」 에서 갈 수 있는 값: 양산 · 개발」. */
export function flowHint(
  flow: TypeFlow,
  options: string[],
  current: unknown,
  actionNames?: Record<string, string>,
): string {
  const found = nextsOf(flow, options, current)
  const names = found.map((one) =>
    actionOnly(one.to, one.action, one.action ? actionNames?.[one.action] : null),
  )
  const here =
    typeof current === 'string' && options.includes(current)
      ? `지금 「${current}」 에서 갈 수 있는 값`
      : flow.initial.length > 0
        ? '처음 값'
        : '처음 값(아무 값)'
  const list = names.length > 0 ? names.join(' · ') : '없음(마지막 값)'
  return `상태 흐름(${MODE_LABELS[flow.mode]}) — ${here}: ${list}`
}

/** 저장이 막기로 거절됐나(FLOWS-0001) — 그렇다면 사유로 넘을 수 있는지와 그 변경들. */
export function flowRefusal(
  caught: unknown,
): { canOverride: boolean; changes: FlowWarning[]; message: string } | null {
  if (!(caught instanceof ApiError) || !caught.code.endsWith('FLOWS-0001')) return null
  const changes = Array.isArray(caught.details.changes)
    ? (caught.details.changes as FlowWarning[])
    : []
  return {
    canOverride: caught.details.can_override === true,
    changes,
    message: caught.message,
  }
}
