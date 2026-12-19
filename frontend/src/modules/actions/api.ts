/**
 * 행동(ADR 0121 2단계) — 타입에 정해 둔 변경 묶음(값 지정 · 관계 추가 · 관계 해제 · 알림)을 이름
 * 하나로.
 *
 * 시스템 관리자가 정의 › 타입의 「속성」 창에서 정하고, 객체 상세의 「행동」 에서 실행한다. 실행은
 * **미리 보기 → 실행** — 미리 보기는 실제로 해 보고 전부 되돌린다(아무것도 남지 않는다). 효과 전부가
 * 한 번에 저장되거나 하나도 저장되지 않는다.
 */

import type { FlowWarning } from '@/modules/flows/api'
import type { Condition, RuleWarning } from '@/modules/objects/api'
import type { PropertyDef } from '@/modules/ontology/api'
import { api } from '@/shared/api/client'

export type RunBy = 'editors' | 'members' | 'managers'
export type InputType = 'text' | 'text_long' | 'number' | 'date' | 'bool' | 'enum' | 'object_ref'
export type EffectKind = 'set' | 'link' | 'unlink' | 'notify'
export type SetSource = 'const' | 'input' | 'today' | 'clear'
export type NotifyTo = 'managers' | 'watchers' | 'both'
export type Direction = 'out' | 'in'

export interface ActionInput {
  key: string
  label: string
  data_type: InputType
  required: boolean
  enum_options?: string[]
  ref_type_slug?: string | null
  help?: string
}

/** 효과 하나 — `kind` 가 정한 칸만 쓴다. */
export interface ActionEffect {
  kind: EffectKind
  /** 값 지정 — 속성 키 · `status`. */
  field?: string | null
  source?: SetSource | null
  value?: unknown
  /** 값 지정(입력) · 관계의 상대를 선택하는 입력의 키. */
  input?: string | null
  relation?: string | null
  direction?: Direction
  to?: NotifyTo | null
  via_relation?: string | null
  via_direction?: Direction
  via_property?: string | null
  note?: string
}

export interface ObjectAction {
  id: string
  type_slug: string
  type_label: string
  key: string
  label: string
  description: string
  run_by: RunBy
  conditions: Condition[]
  /** 실행할 수 있을 때를 사람의 말로 — 비면 언제나. */
  conditions_text: string
  inputs: ActionInput[]
  effects: ActionEffect[]
  /** 효과마다 한 줄 — 「단계 = 단종」. */
  effects_text: string[]
  check_rules: { id: string; name: string }[]
  is_active: boolean
  sort: number
  /** 정의가 지금 정의와 맞지 않으면 그 말(실행은 거절된다) — 비면 괜찮다. */
  broken: string
  runs: number
  last_run_at: string | null
  created_at: string
  updated_at: string
}

export interface ActionDraft {
  type_slug: string
  key: string
  label: string
  description: string
  run_by: RunBy
  conditions: Condition[]
  inputs: ActionInput[]
  effects: ActionEffect[]
  check_rule_ids: string[]
  is_active: boolean
  sort?: number
}

export type ActionPatch = Partial<Omit<ActionDraft, 'type_slug' | 'key'>>

/** 객체 하나에서 이 사람에게 보이는 행동. */
export interface AvailableAction {
  key: string
  label: string
  description: string
  run_by: RunBy
  inputs: ActionInput[]
  conditions_text: string
  effects_text: string[]
  can_run: boolean
  /** 못 하면 그 까닭 — 권한 · 정의 · 실행할 수 있을 때. */
  why: string
}

export interface ActionChange {
  field: string
  label: string
  before: unknown
  after: unknown
}

export interface ActionLink {
  relation: string
  /** 방향에 맞는 관계의 말. */
  label: string
  direction: Direction
  /** 상대 객체 — 이 사람이 못 보는 객체면 비었다(입력 없는 관계 해제는 그 선도 해제한다). */
  other_id: string | null
  /** 상대의 이름 — 못 보는 객체면 「(볼 수 없는 객체)」. */
  other_label: string
}

/** 미리 보기 · 실행의 답 — 같은 모양(미리 보기는 `ran` 이 거짓이고 아무것도 안 남았다). */
export interface ActionResult {
  ran: boolean
  run_id: string | null
  action_key: string
  action_label: string
  object_id: string
  object_label: string
  type_slug: string
  changes: ActionChange[]
  linked: ActionLink[]
  unlinked: ActionLink[]
  notified: number
  notes: string[]
  flow_warnings: FlowWarning[]
  rule_warnings: RuleWarning[]
  rule_warnings_note: string
  confirm: string | null
  message: string
}

export interface ActionRunRecord {
  id: string
  action_key: string
  action_label: string
  object_id: string
  object_label: string
  actor: string
  /** screen(화면) · token(AI · 스크립트). */
  via: 'screen' | 'token'
  inputs: Record<string, unknown>
  result: {
    changes?: { field: string; before: unknown; after: unknown }[]
    linked?: { relation: string; other_label: string }[]
    unlinked?: { relation: string; other_label: string }[]
    notified?: number
  }
  at: string
}

const objectPath = (objectId: string) => `/object-actions/objects/${objectId}`

export const actionApi = {
  list: (typeSlug: string) =>
    api.get<ObjectAction[]>(`/object-actions?type_slug=${encodeURIComponent(typeSlug)}`),
  create: (body: ActionDraft) => api.post<ObjectAction>('/object-actions', body),
  update: (id: string, body: ActionPatch) => api.patch<ObjectAction>(`/object-actions/${id}`, body),
  remove: (id: string) => api.delete<void>(`/object-actions/${id}`),
  ofObject: (objectId: string) => api.get<AvailableAction[]>(objectPath(objectId)),
  preview: (objectId: string, key: string, inputs: Record<string, unknown>) =>
    api.post<ActionResult>(`${objectPath(objectId)}/${encodeURIComponent(key)}/preview`, {
      inputs,
    }),
  run: (objectId: string, key: string, inputs: Record<string, unknown>) =>
    api.post<ActionResult>(`${objectPath(objectId)}/${encodeURIComponent(key)}/run`, { inputs }),
  objectRuns: (objectId: string) => api.get<ActionRunRecord[]>(`${objectPath(objectId)}/runs`),
}

export const RUN_BY_LABELS: Record<RunBy, string> = {
  editors: '수정할 수 있는 사람',
  members: '소유 부서 구성원',
  managers: '소유 부서 관리자 · 시스템 관리자',
}

export const EFFECT_LABELS: Record<EffectKind, string> = {
  set: '값 지정',
  link: '관계 추가',
  unlink: '관계 해제',
  notify: '알림',
}

export const SOURCE_LABELS: Record<SetSource, string> = {
  const: '정한 값',
  input: '입력',
  today: '오늘',
  clear: '빈 값',
}

export const NOTIFY_LABELS: Record<NotifyTo, string> = {
  managers: '소유 부서 관리자',
  watchers: '지켜보는 사람',
  both: '소유 부서 관리자 · 지켜보는 사람',
}

export const INPUT_TYPES: InputType[] = [
  'text',
  'text_long',
  'number',
  'date',
  'bool',
  'enum',
  'object_ref',
]

/** 입력을 속성 정의의 모양으로 — 실행 창이 속성 폼(`PropertyFields`)으로 그린다. */
export function inputDefs(inputs: ActionInput[]): PropertyDef[] {
  return inputs.map((one, index) => ({
    id: `input-${one.key}`,
    owner_kind: 'action',
    owner_id: '',
    key: one.key,
    label: one.label,
    data_type: one.data_type,
    unit: '',
    help: one.help ?? '',
    required: one.required,
    multi: false,
    enum_options: one.data_type === 'enum' ? (one.enum_options ?? []) : null,
    ref_type_slug: one.data_type === 'object_ref' ? (one.ref_type_slug ?? null) : null,
    min_value: null,
    max_value: null,
    decimals: null,
    pattern: null,
    default_value: null,
    unique: false,
    section: '',
    sort_order: index,
  }))
}

/** 답의 값 한 칸을 글로 — 빈 값은 「(비어 있음)」. 참조는 id 그대로다(이름은 상세가 보인다). */
export function shownValue(value: unknown): string {
  if (value === null || value === undefined || value === '') return '(비어 있음)'
  if (Array.isArray(value)) return value.map(shownValue).join(', ')
  if (typeof value === 'boolean') return value ? '예' : '아니오'
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}
