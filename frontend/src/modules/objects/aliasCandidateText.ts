/**
 * 별칭 후보 한 줄의 설명 — 사람이 못 찾은 말(몇 번 · 몇 명 · 어느 자리)과 원천이 보낸
 * 코드(어느 원천이 몇 줄로, ADR 0119)를 한 말로. 후보 창과 데이터 품질 화면이 같은 말을 쓴다.
 */
import type { AliasCandidate } from '@/modules/objects/api'

export const VIAS: Record<string, string> = {
  resolve: '이름 풀이',
  search: '통합 검색',
  list: '목록 검색',
  datasource: '데이터 소스',
  bundle: '묶음 입력',
}

/** 「12번 · 3명」 — 사람이 찾은 적이 없으면 빈 글자. */
export function searchedText(one: Pick<AliasCandidate, 'hits' | 'people'>): string {
  return one.hits > 0 ? `${one.hits}번 · ${one.people}명` : ''
}

/** 「원천: 데이터 소스 「MES 생산실적」 12줄」 — 원천이 없으면 빈 글자. 셋까지 적는다. */
export function originsText(one: Pick<AliasCandidate, 'origins'>): string {
  if (one.origins.length === 0) return ''
  const shown = one.origins
    .slice(0, 3)
    .map((origin) => `${origin.label} ${origin.rows.toLocaleString()}줄`)
    .join(' · ')
  const more = one.origins.length > 3 ? ` 외 ${one.origins.length - 3}곳` : ''
  return `원천: ${shown}${more}`
}

/** 사람이 못 찾은 자리 — 「이름 풀이 · 통합 검색」. 원천의 자리는 `originsText` 가 말한다. */
export function searchedVias(one: Pick<AliasCandidate, 'vias'>): string {
  return one.vias
    .filter((via) => via !== 'datasource' && via !== 'bundle')
    .map((via) => VIAS[via] ?? via)
    .join(' · ')
}

/** 후보 한 줄의 짧은 설명 — 범위 · 찾은 횟수 · 원천. */
export function candidateSummary(
  one: Pick<AliasCandidate, 'scope_label' | 'hits' | 'people' | 'origins'>,
): string {
  return [one.scope_label, searchedText(one), originsText(one)].filter(Boolean).join(' · ')
}
