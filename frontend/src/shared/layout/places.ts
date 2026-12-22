/**
 * 화면 **안쪽**의 자리 — 탭 · 두 번째 사이드바의 줄 · 그 안의 한 칸(ADR 0125).
 *
 * 사이드바에는 화면까지만 선다. 그런데 사람이 찾는 것은 대개 화면 이름이 아니라 그 안의 것이다 —
 * 「자동 파이프라인」 · 「열람 제한」 을 쳐도 「맞는 메뉴가 없습니다」 였다(2026-12-22). 「메뉴 찾기」 는
 * 이 목록까지 뒤진다.
 *
 * **탭 · 줄의 이름은 여기 한 번만 적는다.** 서버 화면과 온톨로지 화면이 이것으로 탭과 줄을 그린다 —
 * 두 벌이면 찾은 이름과 열린 화면의 이름이 갈린다. 주소가 라우터에 있고 `#자리` 가 화면에 실제로
 * 있는지는 시험이 본다(`places.test.ts`).
 */

export interface NavPlace {
  label: string
  /** 주소 전부 — 탭은 `?tab=`, 칸은 `#자리` 까지. */
  to: string
  /** 그 화면의 어디인가 — 「포털 연결」 같은 탭 · 줄의 이름. 탭 · 줄 자체면 없다. */
  under?: string
  /** 달리 부르는 말 — 이 말로 쳐도 찾는다. */
  keywords?: string[]
}

// --- 서버 ---------------------------------------------------------------------

/** 서버 화면의 탭 — 주소의 `?tab=` 과 이름. */
export const SERVER_TABS = {
  status: '상태',
  performance: '느린 요청 · 큰 응답',
  portal: '포털 연결',
  ai: 'AI 활용',
} as const

export type ServerTab = keyof typeof SERVER_TABS

/** 주소의 `?tab=` 이 아는 탭인가. `in` 으로 보면 `toString` 같은 물려받은 이름도 탭이 된다. */
export function isServerTab(raw: string | null | undefined): raw is ServerTab {
  return raw != null && Object.hasOwn(SERVER_TABS, raw)
}

const SERVER = '/admin/server'

function serverTab(tab: ServerTab, keywords: string[]): NavPlace {
  return { label: SERVER_TABS[tab], to: `${SERVER}?tab=${tab}`, keywords }
}

function serverSection(
  tab: ServerTab,
  id: string,
  label: string,
  keywords: string[] = [],
): NavPlace {
  return { label, to: `${SERVER}?tab=${tab}#${id}`, under: SERVER_TABS[tab], keywords }
}

export const SERVER_PLACES: NavPlace[] = [
  serverTab('status', ['버전', '백업', '디스크', '데이터베이스', '리랭커']),
  serverSection('status', 'file-store', '첨부 저장소', ['고아 파일']),
  serverSection('status', 'extensions', '확장 모듈', ['플러그인']),
  serverSection('status', 'stats', '쌓인 것', ['자료 수', '작업 워커']),
  serverTab('performance', ['성능', '끊긴 질문', 'AI 도구마다']),
  serverTab('portal', ['HWAX']),
  serverSection('portal', 'portal-login', 'HWAX 포털 로그인', ['SSO', '게이트웨이 위임']),
  serverSection('portal', 'autopipe', '자동 파이프라인', [
    '해석 결과',
    '서비스 계정',
    '단계 대응표',
  ]),
  serverTab('ai', ['MCP']),
  serverSection('ai', 'platform-profile', '플랫폼 자기소개', ['MCP 안내문']),
  serverSection('ai', 'call-examples', 'AI 호출 예시', ['질문 예시']),
  serverSection('ai', 'ai-usage', 'AI 활용 현황'),
]

/** `#자리` 가 든 탭 — 주소에 탭이 빠져 있어도 그 칸이 보이게. */
export function serverTabOf(hash: string): ServerTab | undefined {
  const found = SERVER_PLACES.find((one) => hash !== '' && one.to.endsWith(hash))
  const tab = found && new URLSearchParams(found.to.split('?')[1]?.split('#')[0]).get('tab')
  return isServerTab(tab) ? tab : undefined
}

// --- 온톨로지 -------------------------------------------------------------------

const ONTOLOGY = '/admin/ontology'

/** 온톨로지 화면의 두 번째 사이드바 — **묶음이 먼저다**(타입은 묶음 안에 들어간다). */
export const ONTOLOGY_SECTIONS = [
  { path: 'groups', label: '사이드바 묶음', keywords: ['메뉴 묶음'] },
  {
    path: 'types',
    label: '타입',
    keywords: ['속성', '데이터 규칙', '상태 흐름', '행동', '객체의 종류'],
  },
  { path: 'interfaces', label: '인터페이스', keywords: ['공통 속성'] },
  { path: 'relations', label: '관계 종류', keywords: ['관계 속성'] },
  {
    path: 'import',
    label: '가져오기·이력',
    keywords: ['정의 가져오기', '정의 이력', '스냅샷', '복원', '초기화'],
  },
  { path: 'core', label: '코어 (외부 공개)', keywords: ['연동 키트', '수신 시스템', '조회 이력'] },
  { path: 'restrictions', label: '열람 제한', keywords: ['볼 수 있는 부서', '가리기'] },
  { path: 'search', label: '찾기 설정', keywords: ['검색 설정'] },
  { path: 'check', label: '정의 점검', keywords: ['안 쓰는 타입', '겹치는 정의'] },
  { path: 'proposals', label: '정의 제안', keywords: ['AI 가 낸 정의'] },
] as const

export type OntologySection = (typeof ONTOLOGY_SECTIONS)[number]['path']

export const ONTOLOGY_PLACES: NavPlace[] = ONTOLOGY_SECTIONS.flatMap((one) => {
  const line: NavPlace = {
    label: one.label,
    to: `${ONTOLOGY}/${one.path}`,
    keywords: [...one.keywords],
  }
  if (one.path !== 'search') return [line]
  return [
    line,
    {
      label: '뜻으로 찾기',
      to: `${ONTOLOGY}/search#semantic`,
      under: one.label,
      keywords: ['임베딩', '대상 타입'],
    },
    {
      label: '문서 속 이름 찾기',
      to: `${ONTOLOGY}/search#mentions`,
      under: one.label,
      keywords: ['찾을 이름'],
    },
  ]
})

// --- 데이터 품질 -----------------------------------------------------------------

export const QUALITY_PLACES: NavPlace[] = [
  { label: '채울 곳', to: '/quality#fill', keywords: ['채움률', '빈 칸'] },
  { label: '데이터 규칙', to: '/quality#data-rules', keywords: ['규칙 위반'] },
  { label: '상태 흐름', to: '/quality#state-flows', keywords: ['흐름 밖 변경', '머문 날'] },
  { label: '못 찾은 이름', to: '/quality#alias_candidates', keywords: ['별칭 후보'] },
]
