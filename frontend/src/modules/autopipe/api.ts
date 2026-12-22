/**
 * 자동 파이프라인(ADR 0124) — HWAX 포털의 엔진이 이 설치에서 **바뀐 과제를 받고**, 앞 단계(해석
 * 앱)의 결과를 **「해석 결과」 객체로 적는다**(상태 「확인 전」). 확정 · 반려는 사람이 한다.
 *
 * 이 화면은 시스템 관리자가 서버 › 포털 연결에서 설정하는 자리다 — 과제 타입 · 단계 칸과 대응표 ·
 * 입력 칸 · 결과 타입과 관계. 엔진이 부르는 길(`/autopipe/changes` · `/runs` …)은 화면이 부르지 않는다.
 */

import { api } from '@/shared/api/client'

export interface AutopipeService {
  /** `AUTOPIPE_SERVICE_EMAIL` — 비면 정하지 않았다. */
  email: string
  account_found: boolean
  user_id: string | null
  display_name: string | null
  /** 게이트웨이 위임이 켜져 있나(`HEAX_SSO_SECRET`). */
  delegation_enabled: boolean
  ready: boolean
  problems: string[]
}

export interface AutopipeField {
  key: string
  label: string
  data_type: string
  enum_options: string[]
}

export interface AutopipeType {
  slug: string
  label: string
  key_policy: string
  fields: AutopipeField[]
}

export interface AutopipeSetting {
  project_type: AutopipeType | null
  revision_key: string
  revision_map: Record<string, string>
  input_keys: string[]
  result_type: AutopipeType | null
  relation_slug: string
  updated_at: string | null
  updated_by_name: string | null
}

export interface AutopipeRelation {
  slug: string
  label: string
  src_type_slugs: string[]
  dst_type_slugs: string[]
}

export interface AutopipePreviewRow {
  id: string
  key: string | null
  label: string
  status: string
  raw_revision: unknown
  revision: string | null
  current: boolean
}

export interface AutopipeSetup {
  service: AutopipeService
  setting: AutopipeSetting
  /** 결과를 받기 전에 수정할 것 — 비면 엔진이 결과를 적을 수 있다. */
  problems: string[]
  service_identity: boolean
  revision_codes: string[]
  types: AutopipeType[]
  relations: AutopipeRelation[]
  preview: AutopipePreviewRow[]
  raw_revision_values: string[]
}

export interface AutopipeSettingDraft {
  project_type_slug: string
  revision_key: string
  revision_map: Record<string, string>
  input_keys: string[]
  result_type_slug: string
  relation_slug: string
}

export interface ResultTypeDraft {
  slug: string
  label: string
  relation_slug: string
}

export const autopipeApi = {
  setup: () => api.get<AutopipeSetup>('/autopipe/setup'),
  save: (draft: AutopipeSettingDraft) => api.put<AutopipeSetup>('/autopipe/settings', draft),
  /** 결과 타입 · 관계 · 상태 흐름(확인 전 → 확정 · 반려)을 한 번에 생성한다. */
  makeResultType: (draft: ResultTypeDraft) =>
    api.post<AutopipeSetup>('/autopipe/result-type', draft),
}
