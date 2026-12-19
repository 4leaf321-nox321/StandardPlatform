/**
 * 열람 제한(ADR 0112)의 창구 — 타입 전부 · 값이 맞는 객체 · 칸 하나를 정한 부서만 보게 한다.
 *
 * 읽기는 누구나(`applies_to_me` 로 「왜 안 보이지」 를 답한다), 추가 · 수정 · 삭제는 시스템
 * 관리자만이다.
 */

import { api } from '@/shared/api/client'

export type ViewRestrictionKind = 'type' | 'row' | 'field'

/** 볼 수 있는 부서 하나. 지워진 부서는 slug 가 비고 이름이 「(삭제된 부서)」 다. */
export interface ViewRestrictionWorkspace {
  slug: string | null
  name: string
  /** 보관한 부서면 false — 지워진 부서 · 옛 서버면 비었다. */
  is_active?: boolean | null
  /**
   * 구성원 수 — 시스템 관리자에게만 온다(다른 사람 · 옛 서버면 비었다). 시스템 관리자와 삭제된 계정은
   * 세지 않는다(부서 화면의 구성원 수와 다를 수 있다). 0 이면 그 부서로는 아무도 못 본다.
   */
  member_count?: number | null
}

export interface ViewRestriction {
  id: string
  type_slug: string
  type_label: string
  kind: ViewRestrictionKind
  kind_label: string
  key: string
  key_label: string
  values: string[]
  workspaces: ViewRestrictionWorkspace[]
  note: string
  /** 이 규칙이 지금 사람에게 걸리나 — 걸리면 그 사람과 그 사람의 AI 에게 가려진다. */
  applies_to_me: boolean
  /**
   * 볼 수 있는 부서가 모두 보관됐거나 구성원이 없다(지워진 부서 포함) — 통폐합 · 보관 뒤
   * 시스템 관리자 말고는 아무에게도 안 맞거나 없어진 조직에만 남은 규칙. 옛 서버는 안 보낸다.
   */
  stranded?: boolean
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

export interface ViewRestrictionList {
  items: ViewRestriction[]
  total: number
  /**
   * 볼 수 있는 부서로 고를 수 있는 부서 전부와 그 지금 — 시스템 관리자에게만(다른 사람 · 옛 서버면
   * 비었다). 규칙의 부서와 같은 셈이라 창이 목록과 같은 구성원 수를 보인다.
   */
  workspace_choices?: ViewRestrictionWorkspace[] | null
}

export const viewRestrictionsApi = {
  list: (typeSlug?: string) =>
    api.get<ViewRestrictionList>(
      `/ontology/view-restrictions${typeSlug ? `?type_slug=${encodeURIComponent(typeSlug)}` : ''}`,
    ),
  create: (body: ViewRestrictionInput) =>
    api.post<ViewRestriction>('/ontology/view-restrictions', body),
  update: (id: string, body: ViewRestrictionPatch) =>
    api.patch<ViewRestriction>(`/ontology/view-restrictions/${id}`, body),
  remove: (id: string) => api.delete<void>(`/ontology/view-restrictions/${id}`),
}
