/**
 * 문서 속 이름(ADR 0122) — 문서 본문에 **링크 없이 적힌 객체 이름**을 찾아 사람이 연결한다.
 *
 * 시스템 관리자가 온톨로지 › 찾기 설정의 「문서 속 이름 찾기」 에서 축 타입과 찾을 이름(식별자 ·
 * 이름 · 별칭)을 고르면, 작업 워커가 문서를 훑어 「확인 전」 을 적는다(1분 안, 하루 한 번은 전부). 사람이
 * 「연결」 하면 그 객체의 「이 객체를 언급한 문서」 에 서고, 「아님」 이면 다시 묻지 않는다. 본문은
 * 고치지 않는다.
 */

import { api } from '@/shared/api/client'

export type NameStatus = 'open' | 'linked' | 'dismissed'
export type NameKind = 'key' | 'label' | 'alias'

export const STATUS_LABEL: Record<NameStatus, string> = {
  open: '확인 전',
  linked: '연결',
  dismissed: '아님',
}

/** 무엇으로 맞았나. */
export const MATCH_LABEL: Record<string, string> = {
  key: '식별자',
  key_loose: '식별자(표기 차이)',
  label: '이름',
  alias: '별칭',
}

export const NAME_LABEL: Record<NameKind, string> = {
  key: '식별자',
  label: '이름',
  alias: '별칭',
}

export const NAME_KINDS: NameKind[] = ['key', 'label', 'alias']

export interface ObjectRef {
  id: string
  type_slug: string
  type_label: string
  label: string
  key: string | null
}

/** 문서에서 찾은 이름 하나. */
export interface NameLink {
  id: string
  target: ObjectRef
  status: NameStatus
  /** 본문에 적힌 모양 — 다른 것 셋까지, 처음 나온 차례. */
  surfaces: string[]
  count: number
  /** 처음 나온 자리의 문장. */
  snippet: string
  matched: string
  /** 같은 말에 맞은 다른 객체(볼 수 있는 것만). */
  rivals: ObjectRef[]
  decided_by: string | null
  decided_at: string | null
  can_decide: boolean
}

export interface DocumentNames {
  object_id: string
  key: string
  revision: number
  /** 찾아 본 판 — 지금 판과 다르면 1분 안에 다시 찾는다. */
  scanned_revision: number | null
  scanned_at: string | null
  /** 이름을 찾을 타입이 하나라도 있나. */
  enabled: boolean
  can_scan: boolean
  rows: NameLink[]
  /**
   * 목록에 대한 안내 — 보이는 확인 전이 한 문서의 상한(가리킨 객체의 소유 부서 · 타입마다 처음
   * 나온 차례로 500개)에 닿았으면 그 말.
   */
  notes: string[]
}

/** 이 객체를 언급한 문서 하나 — 본문의 링크(`link`)거나 사람이 연결한 이름(`name`). */
export interface Mention {
  object_id: string
  type_slug: string
  type_label: string
  label: string
  key: string
  property_label: string
  via: 'link' | 'name'
  surfaces: string[]
  snippet: string
  link_id: string | null
  status: NameStatus | null
  can_decide: boolean
}

export interface ObjectMentions {
  /** 링크와 연결한 이름 — 최근에 고친 문서부터 한 쪽(`offset` · `limit`). */
  mentions: Mention[]
  /** 언급한 문서의 전체 수 — 한 쪽보다 많으면 쪽을 넘긴다. */
  mentions_total: number
  offset: number
  limit: number
  /** 확인 전 — 최근에 고친 문서부터 50건까지(전체 수는 `unconfirmed_total`). */
  unconfirmed: Mention[]
  unconfirmed_total: number
  notes: string[]
}

export interface TargetState {
  type_id: string
  slug: string
  label: string
  objects: number
  enabled: boolean
  names: NameKind[]
  open: number
  linked: number
  dismissed: number
}

export interface ScanJob {
  id: string
  status: string
  full: boolean
  created_at: string
  finished_at: string | null
  result: Record<string, number | string> | null
  error: string | null
}

/**
 * 「지금 찾기」 의 답 — 지금의 찾은 이름과 그 문서를 찾는 작업. 찾기는 요청 안에서 하지 않는다 —
 * 작업이 끝나면 다시 읽는다. 아직 쓴 적 없는 문서면 작업이 없다.
 */
export interface DocumentScan extends DocumentNames {
  job: ScanJob | null
}

export interface TargetsState {
  types: TargetState[]
  documents: number
  pending: number
  running: ScanJob | null
  last: ScanJob | null
}

export interface TargetDraft {
  type_slug: string
  enabled: boolean
  names: NameKind[]
}

function documentPath(objectId: string, key: string): string {
  return `/mentions/documents/${objectId}/${encodeURIComponent(key)}`
}

export const mentionApi = {
  /** 이 객체를 언급한 문서 — `offset` 부터 한 쪽(서버가 정한 수). */
  ofObject: (objectId: string, offset = 0) =>
    api.get<ObjectMentions>(`/mentions/objects/${objectId}${offset ? `?offset=${offset}` : ''}`),
  ofDocument: (objectId: string, key: string) =>
    api.get<DocumentNames>(documentPath(objectId, key)),
  /** 이 문서를 지금 찾는 작업을 넣는다 — 그 문서를 수정할 수 있는 사람. */
  scan: (objectId: string, key: string) =>
    api.post<DocumentScan>(`${documentPath(objectId, key)}/scan`),
  /** 연결 · 아님 · 되돌리기(open) — 하나라도 안 되면 아무것도 저장하지 않는다. */
  decide: (decisions: { id: string; status: NameStatus }[]) =>
    api.post<{ changed: number }>('/mentions/decide', { decisions }),
  targets: () => api.get<TargetsState>('/mentions/targets'),
  saveTargets: (targets: TargetDraft[]) => api.put<TargetsState>('/mentions/targets', { targets }),
  scanAll: () => api.post<{ job: ScanJob; queued: boolean }>('/mentions/scan'),
}
