/** 데이터 소스 API — OData 에서 읽어 온톨로지를 채운다. 시스템 관리자만. */

import { jobsApi } from '@/modules/jobs/api'
import type { Job } from '@/modules/jobs/api'
import { api } from '@/shared/api/client'
import type { ImportRow } from '@/modules/objects/api'

export type AuthKind = 'none' | 'basic' | 'bearer' | 'header'
export type SourceKind = 'odata' | 'rest' | 'file' | 'sp_core' | 'ra_reports'
export type RestPaging = 'none' | 'page' | 'offset' | 'cursor'

/** 종류별 설정. REST: 행 자리·쪽 넘김. 파일: 형식·시트. */
export interface SourceOptions {
  rows_path?: string
  paging?: RestPaging
  page_param?: string
  size_param?: string
  offset_param?: string
  cursor_param?: string
  cursor_path?: string
  start_page?: number
  params?: Record<string, string>
  format?: 'csv' | 'xlsx' | 'json'
  sheet?: string
  /**
   * **바깥을 정본으로**(거울) — 바깥에서 비운 칸은 이쪽도 비우고, 뺀 별칭은 뺀다. 끄면(기본)
   * 빈 칸은 「안 건드림」 이다. 형제 코어(`sp_core`)는 이것과 상관없이 늘 거울이다.
   */
  mirror?: boolean
  /**
   * 형제 코어(`sp_core`)에서 **선까지** 받는다 — `/core/<타입>/relations`.
   *
   * 객체만 받으면 받는 쪽은 점만 있고 선이 없다. 끊긴 선은 상대가 `deleted` 로 말해 주고,
   * 무덤의 보관 기간이 지났으면 `reset` 으로 「처음부터 다시 받아라」 고 한다.
   */
  relations?: boolean
  /** RA 보고서(`ra_reports`) — 고른 조직의 slug. 그 하위까지(`include_descendants`, 기본 켬). */
  board?: string
  include_descendants?: boolean
  /** `published`(게시된 것 전부 — 검토 중 · 발행, 기본) · `finalized`(발행 버튼을 클릭한 것만). */
  phase?: 'finalized' | 'published'
  /** 본문까지 받나(기본 켬) — 끄면 색인만. */
  include_text?: boolean
}

export interface MappingColumn {
  /** 바깥 열 이름 — `Name`, `Address/Country` 처럼 안으로 들어간 것도. */
  source: string
  /** `key` · `label` · `description` · `alias` · `properties.<키>`. */
  target: string
  /** 값 대응표 — `{"US": "미국"}`. 표에 없는 값은 오류 행(strict) 또는 그대로. */
  values?: Record<string, unknown>
  values_strict?: boolean
}

/**
 * **한 행이 선 하나**인 원천(BOM · 매핑 표)의 대응.
 *
 * 있으면 이 소스는 **선을 가져온다**(객체가 아니라). 둘을 섞지 않는다 — 한 소스가 객체도
 * 만들고 선도 만들면 계획이 두 겹이 되어 「무엇이 몇 건인가」 를 한 표로 못 읽는다. 원천
 * 하나가 둘 다 담고 있으면 소스를 둘로 만든다(같은 주소 · 다른 대응).
 */
export interface MappingRelations {
  /** 관계 종류 slug. 행마다 다르면 `{"column": "열"}` 로 적는다(화면은 고정만 받는다). */
  relation?: string | { column?: string; value?: string }
  src?: { column?: string }
  dst?: { column?: string }
  evidence_note?: { column?: string; value?: string }
  /** 선에 붙는 속성 — {속성 키: {column}}. */
  properties?: Record<string, { column?: string }>
  /** `add`(기본) · `replace`(온 목록의 출발 객체 · 관계 종류 범위에서 안 온 선을 끊음). */
  mode?: 'add' | 'replace'
}

export interface Mapping {
  /** 바깥 식별자 열 — 다음 동기화가 같은 객체를 다시 찾는 근거. */
  external_key?: string
  columns?: MappingColumn[]
  relations?: MappingRelations
}

export interface DataSource {
  id: string
  slug: string
  name: string
  kind: SourceKind
  base_url: string
  entity_set: string
  options: SourceOptions
  filter: string
  select: string
  auth_kind: AuthKind
  auth_user: string
  has_secret: boolean
  page_size: number
  type_slug: string
  workspace_slug: string | null
  mapping: Mapping
  /**
   * 이 소스가 적재할 때 내보이는 **출처 이름** — 비우면 slug 를 쓴다.
   *
   * 허브가 내려준 정의는 받는 쪽에서 고치는 길을 막는다(타입의 `managed_by`). 적재가 이 이름을
   * 말하고 그것이 같을 때만 통과한다 — **막기만 하면 받기도 막힌다.**
   */
  source_name: string
  deprecate_missing: boolean
  /** `sp_core` 가 지난번에 어디까지 받았나 — 비우면 다음 동기화가 처음부터 받는다. */
  since_mark: string
  /** 선의 시계 — 객체와 따로 움직인다(형제 코어에서 선까지 받을 때). */
  relations_since_mark?: string
  /** 끝점을 아직 못 찾아 기다리는 선 — 다음 동기화가 다시 넣어 본다. */
  relations_waiting?: number
  /** 참조 대기(ADR 0089) — 가리키는 것을 못 찾아 그 칸을 비워 둔 것. 다음 동기화가 다시 찾는다. */
  refs_waiting?: number
  /** RA 보고서: 마지막 전량 대조 — 하루가 지나면 다음 동기화가 전량으로 받아 대조한다. */
  reconciled_at?: string | null
  /** 이 소스를 맞추는 코어 구독(ADR 0085) — 토큰 · 간격 · 칸 대응을 구독이 맞춘다. */
  subscription_id?: string | null
  interval_minutes: number
  is_active: boolean
  last_run_at: string | null
  last_status: 'ok' | 'failed' | null
  /** 받아서 **적용까지 성공한** 마지막 실행이 끝난 때(최종 수집 시각). 비면 아직 한 번도
   *  성공하지 않았다 — 「최종 실행」(`last_run_at`)은 실패해도 옮겨 간다. */
  last_success_at?: string | null
  created_at: string
}

export interface DataSourceWrite {
  slug: string
  name: string
  kind?: SourceKind
  base_url?: string
  entity_set: string
  options?: SourceOptions
  filter?: string
  select?: string
  auth_kind?: AuthKind
  auth_user?: string
  auth_secret?: string
  page_size?: number
  type_slug: string
  workspace_slug?: string | null
  mapping?: Mapping
  /** 비우면 slug 로 돌아간다. 묶음 가져오기의 `source` 와 같은 글자만 받는다. */
  source_name?: string
  deprecate_missing?: boolean
  /** **비우는 것만 보낸다**(`''`) — 처음부터 다시 받는다. 시계를 앞당기면 그 사이 것을 잃는다. */
  since_mark?: string
  interval_minutes?: number
  is_active?: boolean
}

/** 형제 설치의 카탈로그를 읽어 만든 **대응 초안** — 저장은 사람이 한다. */
export interface CoreSuggest {
  system: string
  revision: string
  type_slug: string
  type_label: string
  count: number
  mapping: Mapping
  properties: {
    key: string
    label: string
    data_type: string
    /** 못 이었으면 null 이고 `note` 가 이유를 적는다. */
    target: string | null
    note: string
  }[]
  notes: string[]
}

/** RA 의 조직 하나 — 위에서 아래로(`depth` · `path`). */
export interface RaBoard {
  slug: string
  name: string
  parent_slug: string | null
  depth: number
  path: string
}

export interface RaReportType {
  type_slug: string
  /** 새로 만들었나(아니면 있던 타입에 모자란 칸을 더했나). */
  created: boolean
  changes: string[]
}

export interface Run {
  id: string
  status: 'planned' | 'ok' | 'failed'
  applied: boolean
  actor_label: string
  rows_seen: number
  counts: Record<string, number>
  errors: string[]
  /** 받기가 실패한 종류 — `connect`(연결 오류 · 짧게 다시 시도) · `auth`(인증 거절 — 비밀을
   *  고쳐야 한다) · `source`(주소 · 응답 오류). 대응 · 행 오류는 비어 있다. */
  error_kind?: 'connect' | 'auth' | 'source' | null
  started_at: string
  finished_at: string | null
}

export interface SyncResult {
  run: Run
  applied: boolean
  counts: Record<string, number>
  rows: ImportRow[]
  errors: string[]
  truncated: boolean
}

export interface Preview {
  columns: string[]
  rows: Record<string, unknown>[]
  mapped: { external_id: string; row: Record<string, unknown>; error: string | null }[]
  mapping_error: string | null
}

/**
 * 코어 구독(ADR 0085) — 형제 SP 의 코어를 **통째로** 받는 등록. 서버의 `CoreSubscriptionOut` 등과
 * 같은 모양(생성 타입을 안 쓰는 까닭은 `objects/api.ts` 의 `FillPriority`).
 *
 * 확인마다 허브의 정의를 맞추고(저장값을 잃지 않는 변경만 자동 — 나머지는 정의 검토 대기), 공개
 * 타입마다 소스를 두고 칸 대응을 맞추고, 공개가 해제된 타입은 수신 중지한다(받은 자료는 남는다).
 */
export interface CoreSubscriptionRequest {
  base_url: string
  auth_kind: AuthKind
  auth_user?: string
  auth_secret: string
  /** 받는 정의 · 객체의 관리 이름 — 정의 묶음을 받을 때 적은 `source` 와 같게(기본 `hub`). */
  source_name: string
  /** 허브의 사이드바 묶음 — 비우면 공개 타입 전부. */
  groups: string[]
  interval_minutes: number
  /** 거짓이면 무엇을 할지만 본다. */
  apply: boolean
}

export interface CoreHeld {
  /** 그때 허브 정의의 지문 — 적용할 때 돌려보낸다. */
  mark: string
  lines: string[]
}

export interface CoreSubscriptionSource {
  slug: string
  name: string
  type_slug: string
  is_active: boolean
  /** 구독이 수신 중지했나 — 허브가 코어 공개를 해제했거나 범위에서 빠졌다. */
  paused: boolean
  last_status: string | null
  last_success_at: string | null
}

export interface CoreSubscription {
  id: string
  base_url: string
  system: string
  source_name: string
  groups: string[]
  interval_minutes: number
  is_active: boolean
  auth_kind: AuthKind
  auth_user: string
  has_secret: boolean
  checked_at: string | null
  /** `ok` · `held`(정의 검토 대기) · `failed`. 비면 확인 전. */
  last_status: 'ok' | 'held' | 'failed' | null
  last_error: string
  held: CoreHeld | null
  notes: string[]
  sources: CoreSubscriptionSource[]
  created_at: string
}

export interface CoreSubscriptionType {
  type_slug: string
  type_label: string
  /** 정의를 세우고 소스 생성 · 소스 생성 · 있는 소스를 맡음 · 받지 않음(`reason`). */
  action: 'define' | 'create' | 'adopt' | 'skip'
  reason: string
  source_slug: string
  count: number
}

export interface CoreGroupChoice {
  slug: string
  label: string
  parent_slug: string | null
}

export interface CoreSubscriptionPlan {
  system: string
  /** 받을 정의의 관리 이름 — 이 설치의 허브 타입이 허브의 이름으로 관리되면 그 이름. */
  source_name?: string
  applied: boolean
  /** 허브가 정의 창구를 주나 — 아니면 이 설치에 정의가 있는 타입만 받는다. */
  definitions: boolean
  groups: CoreGroupChoice[]
  types: CoreSubscriptionType[]
  /** 자동으로 적용하지 않고 정의 검토 대기로 남길 것. */
  held: string[]
  notes: string[]
  subscription: CoreSubscription | null
  job_id: string | null
}

export interface CoreSubscriptionPatch {
  auth_kind?: AuthKind
  auth_user?: string
  auth_secret?: string
  groups?: string[]
  interval_minutes?: number
  is_active?: boolean
}

/** 작업이 끝날 때까지 — 실패면 그 이유로 던진다. */
async function finished(id: string): Promise<Job> {
  const done = await jobsApi.waitFor(id)
  if (done.status !== 'done') {
    throw new Error(
      done.error ?? (done.status === 'cancelled' ? '취소됐습니다.' : '작업이 끝나지 않았습니다.'),
    )
  }
  return done
}

export const datasourceApi = {
  coreSubscriptions: () => api.get<CoreSubscription[]>('/datasources/core-subscriptions'),
  /** 코어 구독 — `apply` 가 거짓이면 허브의 카탈로그 · 정의를 읽고 무엇을 할지만 보인다. */
  coreSubscribe: (body: CoreSubscriptionRequest) =>
    api.post<CoreSubscriptionPlan>('/datasources/core-subscriptions', body),
  coreSubscriptionUpdate: (id: string, body: CoreSubscriptionPatch) =>
    api.patch<CoreSubscription>(`/datasources/core-subscriptions/${id}`, body),
  coreSubscriptionRemove: (id: string) =>
    api.delete<void>(`/datasources/core-subscriptions/${id}`),
  /** 지금 확인 — 정의 · 소스를 맞추고 그 구독의 소스를 끝까지 받는다(작업을 기다린다). */
  coreSubscriptionSync: async (id: string): Promise<Job> =>
    finished((await api.post<Job>(`/datasources/core-subscriptions/${id}/sync`)).id),
  /** 정의 검토 대기를 적용 — 검토한 지문으로(그 사이 허브가 바뀌었으면 거절). */
  coreHeldApply: async (id: string, mark: string): Promise<Job> =>
    finished(
      (await api.post<Job>(`/datasources/core-subscriptions/${id}/held/apply`, { mark })).id,
    ),
  list: () => api.get<DataSource[]>('/datasources'),
  create: (body: DataSourceWrite) => api.post<DataSource>('/datasources', body),
  update: (slug: string, body: Partial<DataSourceWrite>) =>
    api.patch<DataSource>(`/datasources/${slug}`, body),
  remove: (slug: string) => api.delete<void>(`/datasources/${slug}`),
  /**
   * 형제 설치의 `/api/core` 를 읽어 **대응 초안**을 받는다 — 옮겨 적지 않게.
   *
   * 저장은 사람이 한다: 초안을 보고 고친 뒤 저장 단추를 누른다.
   */
  coreSuggest: (slug: string) => api.post<CoreSuggest>(`/datasources/${slug}/core-suggest`),
  /** 앞의 몇 행을 그대로 + 대응한 뒤로. 아무것도 안 바꾼다. */
  preview: (slug: string) => api.post<Preview>(`/datasources/${slug}/preview?limit=5`),
  /**
   * 계획(apply=false) 또는 적용. 한 행이라도 오류면 아무것도 안 넣는다.
   *
   * **작업이 된다** — 바깥 표를 읽는 시간은 그쪽이 정하므로 요청 안에서 기다리지 않는다.
   * 여기서 끝나기를 기다려 옛 모양(`SyncResult`)으로 돌려주고, 실패하면 그 이유로 던진다.
   */
  sync: async (slug: string, apply: boolean): Promise<SyncResult> => {
    const started = await api.post<Job>(
      `/datasources/${slug}/sync?apply=${apply ? 'true' : 'false'}`,
    )
    const done = await jobsApi.waitFor(started.id)
    if (done.status !== 'done' || !done.result) {
      throw new Error(
        done.error ??
          (done.status === 'cancelled' ? '취소됐습니다.' : '동기화가 끝나지 않았습니다.'),
      )
    }
    return done.result as unknown as SyncResult
  },
  runs: (slug: string) => api.get<Run[]>(`/datasources/${slug}/runs`),
  /** RA 의 조직 트리 — **저장된** 주소 · 토큰으로 묻는다. */
  raBoards: (slug: string) => api.get<RaBoard[]>(`/datasources/${slug}/ra-boards`),
  /** 「보고서 기록 타입 만들기」 — 표준 칸과 고른 축의 참조 칸. 있으면 모자란 칸만 더한다. */
  raReportType: (body: { slug: string; label: string; axes: string[] }) =>
    api.post<RaReportType>('/datasources/ra-report-type', body),
}
