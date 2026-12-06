/** 전역 검색 API — 한 경로뿐이다. 좁히는 것도 같은 경로가 한다. */

import type { SavedViewQuery } from '@/modules/objects/api'
import { api } from '@/shared/api/client'

export interface SearchTypeCount {
  type_slug: string
  type_label: string
  icon: string
  count: number
  /** `log` 면 기록(ADR 0011) — 섞어 볼 때 줄에 안 섞고 이 수로만 선다. */
  usage?: 'axis' | 'log'
}

export interface SearchHit {
  id: string
  type_slug: string
  type_label: string
  icon: string
  label: string
  /** 보여 줄 이름(앞머리 + 이름, ADR 0088). 찾기는 이름 · 식별자 · 별칭으로. */
  display_label?: string
  key: string | null
  /** label · key · alias — **왜 이게 나왔나.** */
  matched: string
  matched_text: string
  /** 이름 · 식별자 · 별칭이 찾은 말과 **꼭 같다** — 이런 줄이 맨 위에 선다. */
  exact?: boolean
}

/** 뜻이 가까운 것 하나(ADR 0052) — 글자는 안 겹쳐도 뜻이 가까워 걸린 객체. */
export interface SearchMeaning {
  id: string
  type_slug: string
  type_label: string
  icon: string
  label: string
  /** 보여 줄 이름(앞머리 + 이름, ADR 0088). */
  display_label?: string
  key: string | null
  /** 코사인 유사도(0 ~ 1) — 클수록 가깝다. */
  similarity: number
  /** 문서의 절에서 걸렸으면 그 절의 경로(ADR 0054). */
  section?: string
  /** 그 절의 제목 id — 상세 주소 뒤에 `#` 로. */
  anchor?: string
  /** 글이 똑같은 다른 객체의 수 — 하나만 세우고 수로 말한다. */
  same?: number
  /** 리랭커가 질문과 함께 읽고 매긴 관련도(0 ~ 1, ADR 0072) — 리랭크하지 않았으면 null. */
  relevance?: number | null
}

/** 게시판 글 하나(ADR 0033) — 객체가 아니라 사람이 쓴 글이라 따로 선다. */
export interface SearchPost {
  id: string
  title: string
  author_name: string
  created_at: string
  comment_count: number
  /** 본문에서 그 말이 든 자리 앞뒤 — 왜 걸렸나. */
  snippet: string
}

/**
 * 정의 · 지표 · 저장한 뷰 하나(ADR 0114) — 현업 말로 「무엇을 부르는 이름인가」 를 찾는다. 설명 첫
 * 줄의 「다른 이름: A · B」 로도 걸린다.
 */
export interface SearchDefinition {
  kind: 'type' | 'property' | 'relation' | 'metric' | 'view'
  /** 타입 · 관계 종류 · 지표의 slug, 칸의 키, 뷰의 id. */
  slug: string
  label: string
  /** 칸 · 뷰가 속한 타입, 지표의 원천 타입(타입이면 자기). 관계 종류는 빈 글자. */
  type_slug: string
  type_label: string
  /** 어디서 걸렸나 — 이름 · slug · 다른 이름 · 설명에만. */
  matched: 'label' | 'slug' | 'alias' | 'description'
  /** 다른 이름으로 걸렸으면 그 이름. */
  alias: string
  /** 설명의 첫 줄 — 무엇인지 한 줄. */
  description: string
  /** 저장한 뷰면 그 조건 — 그 조건으로 목록을 연다. */
  view_query?: SavedViewQuery | null
}

export interface SearchExcluded {
  slug: string
  label: string
  /** type · interface(구현 타입 전부) · group(사이드바 묶음 — 그 아래 묶음까지). */
  kind: 'type' | 'interface' | 'group'
  /** 그래서 빠진 타입의 수. */
  types: number
}

export interface SearchResult {
  q: string
  /** 쪽을 넘겨 닿는 수 — 섞어 볼 때는 기록 · 부서 · 계정을 뺀 수. */
  total: number
  types: SearchTypeCount[]
  /** 섞어 볼 때 줄에 안 섞은 기록의 수 — 그 타입을 고르면 나온다. */
  records?: number
  /** 부서 · 계정(투영 타입)에서 걸린 수 — 섞어 볼 때 첫 쪽에만 타입마다 다섯까지 얹고, `total` 에는
   *  안 든다(`total` 은 쪽을 넘겨 닿는 수). */
  projected?: number
  items: SearchHit[]
  limit: number
  offset: number
  /** 이 글자 수부터 찾는다. 화면이 「두 글자 이상」 이라고 말할 근거. */
  min_query: number
  /** 제목 · 본문에 그 말이 든 게시판 글, 새 글부터 다섯 — 좁히지 않은 첫 쪽에만. */
  posts?: SearchPost[]
  /** 그 말이 든 글 전부의 수 — 다섯보다 많으면 「게시판에서 모두 보기」. */
  posts_total?: number
  /** 그 말이 든 정의 · 지표 · 저장한 뷰, 꼭 맞는 것부터 열 — 좁히지 않은 첫 쪽에만. */
  definitions?: SearchDefinition[]
  /** 그 말이 든 정의 · 지표 · 뷰 전부의 수. */
  definitions_total?: number
  /** 뺀 타입 · 묶음 — 수 · 줄 · 부서 · 계정 · 뜻이 가까운 것에서 함께 빠졌다. */
  excluded?: SearchExcluded[]
  /** 뜻이 가까운 것 — `meaning` 으로 물은 첫 쪽에만, 글자로 찾은 줄은 뺀다. */
  meaning?: SearchMeaning[]
  /** ready · off(켠 타입이 없거나 끔) · unavailable(모델에 못 닿음) — 안 물었으면 빈 글자. */
  meaning_state?: string
  /** 타입 · 부서로 걸러져 뜻이 가까운 것이 덜 나왔을 수 있다 — 빈 `meaning` 이 「없다」 가 아니다. */
  meaning_narrowed?: boolean
  /**
   * 관련도로 골랐나(ADR 0072) — ready(리랭커가 기준 이상만 냈다 — 빈 `meaning` 은 「관련 있는 것이
   * 없다」) · off(리랭커를 끈 설치) · unavailable(못 불러 거리로만 — 관계없는 것이 섞일 수 있다).
   */
  meaning_rerank?: string
}

export interface SearchFindOptions {
  type?: string | null
  offset?: number
  meaning?: boolean
  /** 뺄 타입 · 인터페이스(구현 타입 전부)의 slug. */
  excludeTypes?: string[]
  /** 뺄 사이드바 묶음의 slug — 그 아래 묶음의 타입까지 빠진다. */
  excludeGroups?: string[]
}

export const searchApi = {
  find: (q: string, options: SearchFindOptions = {}) => {
    const params = new URLSearchParams({ q })
    if (options.type) params.set('type', options.type)
    for (const one of options.excludeTypes ?? []) params.append('exclude_types', one)
    for (const one of options.excludeGroups ?? []) params.append('exclude_groups', one)
    if (options.offset) params.set('offset', String(options.offset))
    // 뜻으로도 — 검색 화면의 첫 쪽만 묻는다(찾을 말을 뜻으로 바꾸는 데 한 번 더 든다).
    if (options.meaning && !options.offset) params.set('meaning', 'true')
    return api.get<SearchResult>(`/search?${params.toString()}`)
  },
}
