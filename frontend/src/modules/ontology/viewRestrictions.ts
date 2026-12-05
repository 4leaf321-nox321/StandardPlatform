/**
 * 열람 제한(ADR 0112)의 창구 — 타입 전부 · 값이 맞는 객체 · 칸 하나를 정한 부서만 보게 한다.
 *
 * 읽기는 누구나(`applies_to_me` 로 「왜 안 보이지」 를 답한다), 추가 · 수정 · 삭제는 시스템
 * 관리자만이다.
 */

import { api } from '@/shared/api/client'

export type ViewRestrictionKind = 'type' | 'row' | 'field'

export interface ViewRestriction {
  id: string
  type_slug: string
  type_label: string
  kind: ViewRestrictionKind
  kind_label: string
  key: string
  key_label: string
  values: string[]
  /** 지워진 부서는 slug 가 비고 이름이 「(삭제된 부서)」 다. */
  workspaces: { slug: string | null; name: string }[]
  note: string
  /** 이 규칙이 지금 사람에게 걸리나 — 걸리면 그 사람과 그 사람의 AI 에게 가려진다. */
  applies_to_me: boolean
  created_by_label: string | null
  created_at: string
  updated_at: string
}

export interface ViewRestrictionInput {
  type_slug: string
  kind: ViewRestrictionKind
  key?: string
  values?: string[]
  workspaces: string[]
  note?: string
}

export type ViewRestrictionPatch = Partial<
  Pick<ViewRestrictionInput, 'values' | 'workspaces' | 'note'>
>

/** 칸 규칙을 받는 종류 — 값이 객체 안에만 있는 것(백엔드 `MASKABLE` 과 같다). */
export const MASKABLE_KINDS = new Set([
  'text',
  'text_long',
  'number',
  'date',
  'datetime',
  'bool',
  'enum',
  'url',
])

/** 값 규칙이 견주는 종류(백엔드 `ROW_KINDS`). */
export const ROW_KINDS = new Set(['text', 'enum', 'bool'])

export const KIND_LABELS: Record<ViewRestrictionKind, string> = {
  type: '타입 전부',
  row: '값이 맞는 객체',
  field: '칸',
}

export const viewRestrictionsApi = {
  list: (typeSlug?: string) =>
    api.get<{ items: ViewRestriction[]; total: number }>(
      `/ontology/view-restrictions${typeSlug ? `?type_slug=${encodeURIComponent(typeSlug)}` : ''}`,
    ),
  create: (body: ViewRestrictionInput) =>
    api.post<ViewRestriction>('/ontology/view-restrictions', body),
  update: (id: string, body: ViewRestrictionPatch) =>
    api.patch<ViewRestriction>(`/ontology/view-restrictions/${id}`, body),
  remove: (id: string) => api.delete<void>(`/ontology/view-restrictions/${id}`),
}
