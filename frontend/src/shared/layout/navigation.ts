/**
 * 사이드바 메뉴 정의 — **화면 목록의 정본이다.**
 *
 * 메뉴를 컴포넌트에서 분리해 두는 이유: 어떤 화면이 있어야 하는지가 한 곳에
 * 적혀 있어야 라우터·사이드바·권한이 서로 어긋나지 않는다. 시험이 검사한다
 * (`backend/tests/architecture/test_boundaries.py`).
 *
 * ## 도메인을 얹을 때
 *
 * 아래 「도메인」 그룹에 항목을 더한다. 화면이 아직 없으면 `pending: true` 로 두면
 * 라우터가 stub 을 만든다 — **자리는 보이되 눌러 보고 알게 하지 않는다.** 제목·
 * 단계·설명을 라우터에 다시 적지 않는 것이 요점이다.
 */

import {
  Bell,
  Boxes,
  Building2,
  ChartColumn,
  ChartLine,
  DatabaseZap,
  Home,
  Inbox,
  LayoutGrid,
  LayoutTemplate,
  Lightbulb,
  ListChecks,
  Megaphone,
  MessagesSquare,
  PackageOpen,
  Presentation,
  ScrollText,
  ShieldCheck,
  Search,
  Server,
  UserCog,
  Users,
  Waypoints,
  Webhook,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'

import { iconOf } from '@/shared/icons'
import { ONTOLOGY_PLACES, QUALITY_PLACES, SERVER_PLACES } from '@/shared/layout/places'
import type { NavPlace } from '@/shared/layout/places'

/** 소속 부서를 아직 모를 때 쓰는 임시 slug. 설치 스크립트가 만드는 뿌리 부서다. */
export const DEFAULT_WORKSPACE = 'hq'

/**
 * 누구에게 보이는가.
 *
 * **없으면 누르고 나서 403 을 본다.** 눌러야 권한이 없다는 것을 아는 화면은
 * "할 수 있는 일" 을 알려 주지 못한다.
 *
 * 이것은 **표시**일 뿐 권한이 아니다. 권한은 서버가 판정한다 — 사이드바를 고쳐
 * 우회할 수 있으면 그건 애초에 보안이 아니다.
 */
export type NavAudience = 'everyone' | 'manager' | 'system_admin'

export interface NavItem {
  label: string
  icon: LucideIcon
  /** 고정 경로 */
  to?: string
  /** 부서 스코프 경로 */
  resolve?: (slug: string) => string
  /** NavLink 의 end 옵션 (부모 경로가 자식에도 활성화되지 않게) */
  end?: boolean
  /** 기본은 everyone. */
  audience?: NavAudience
  /** 아직 화면이 없다. 사이드바가 「미구현」 표를 단다 — **자리는 보이되 눌러
   *  보고 알게 하지 않는다.** 화면이 생기면 이 표시를 지운다. */
  pending?: boolean
  /** pending 인 것이 로드맵의 어느 단계에서 들어오는가. */
  phase?: string
  /** 한 줄 설명. 개요 화면과 stub 화면이 같은 말을 하도록 여기 한 번만 적는다. */
  summary?: string
  /** 이름 옆의 작은 표 — 기록 타입이면 「기록」(ADR 0011). */
  badge?: string
  /** 달리 부르는 말 — 사이드바에는 안 서고 「메뉴 찾기」 가 이 말로도 찾는다. */
  keywords?: string[]
  /** 화면 안쪽의 자리(탭 · 칸) — 역시 「메뉴 찾기」 만 본다(`places.ts`). */
  places?: NavPlace[]
}

/** 서버가 주는 동적 묶음 (`modules/ontology/api` 의 NavGroupNode 와 짝). */
export interface DynamicGroup {
  slug: string
  label: string
  icon: string
  audience: string
  /** 상위 묶음의 slug — 없으면 맨 위. 평평하게 와서 `mergeDynamic` 이 두 단계로 세운다. */
  parent?: string | null
  /** 서버가 묶음 안에서 **축을 먼저, 기록을 뒤에** 세워 보낸다(`usage`). */
  items: { label: string; icon: string; to: string; slug: string; usage?: string }[]
}

export interface NavGroup {
  /** 없으면 제목 없이 항목만 선다. **한 항목짜리 그룹에는 제목을 안 단다** —
   *  제목은 「여기 여럿이 있다」 는 신호라서, 하나뿐인데 달면 거짓말이 된다. */
  title?: string
  items: NavItem[]
  /** 그룹 전체가 안 보이는 조건. 항목이 하나도 안 보이면 제목도 지운다. */
  audience?: NavAudience
  /**
   * 하위 묶음 — **한 단계까지다**(상위 묶음 › 묶음 › 타입). 타입이 백 개가 되면 묶음이 평평하게
   * 열 개 늘어서고, 그때 「어디에 속한 것인가」 를 화면이 말해 주지 못한다.
   */
  children?: NavGroup[]
  /**
   * 접힘을 기억할 열쇠. 없으면 제목을 쓴다 — 동적 묶음은 **이름이 겹칠 수 있어**(상위가 다른
   * 두 묶음이 같은 이름) slug 를 준다. 겹치면 한쪽을 접을 때 둘이 함께 접힌다.
   */
  foldKey?: string
}

export const NAV_GROUPS: NavGroup[] = [
  {
    // **제목이 없다.** 홈 하나뿐인데 제목을 달면 「여기 더 있다」 로 읽힌다.
    items: [{ label: '홈', icon: Home, resolve: (s) => `/w/${s}`, end: true }],
  },
  {
    // --- 여기가 각 플랫폼이 채우는 자리다 --------------------------------
    //
    // **동선이 곧 순서여야 한다.** 사람이 밟는 차례대로 놓으면 「다음에 어디로」
    // 를 안 묻는다. 이 틀에는 도메인이 없으므로 자리만 하나 두고, 그것이
    // 무엇으로 바뀌어야 하는지 stub 화면이 말한다.
    title: '도메인',
    items: [
      {
        label: '(도메인 화면)',
        icon: LayoutGrid,
        to: '/domain',
        pending: true,
        phase: '이 플랫폼의 1단계',
        summary:
          '이 자리를 지우고 각 플랫폼의 화면을 넣습니다. ' +
          'navigation.ts 가 화면 목록의 정본이라, 여기 적으면 라우터와 사이드바가 함께 따라옵니다.',
      },
    ],
  },
  {
    title: '내 활동',
    items: [
      { label: '알림', icon: Bell, to: '/notifications' },
      // **뒤에서 도는 일이 어디까지 됐나.** 일괄 입력는 올린 순간 작업이 되고, 대화상자를
      // 닫아도 계속된다 — 그 진행과 실패 이유를 볼 자리가 없으면 「대기」 가 영영 대기다.
      { label: '작업', icon: ListChecks, to: '/jobs', keywords: ['진행 상황', '적용 대기'] },
      {
        label: '내 정보',
        icon: UserCog,
        to: '/me',
        keywords: ['액세스 토큰', 'PAT', 'MCP 연결'],
      },
    ],
  },
  {
    // 도메인이 「기준정보」 같은 것을 여기 더하게 되어 있고, 그때 이름을 다시
    // 정하지 않아도 되도록 제목을 단다.
    title: '공통',
    items: [
      // **정의가 있는 설치라면 어디서나 있어야 하는 화면이다.** 타입이 늘수록
      // 「이게 저것과 어떻게 이어지지」 를 물을 자리가 목록만으로는 안 생긴다.
      // **검색은 맨 위다.** 무엇을 찾을 때 그것이 어느 타입인지 아는 경우는 드물고,
      // 그때 사람이 먼저 보는 곳이 여기여야 한다.
      { label: '검색', icon: Search, to: '/search' },
      // **타입이 백 개가 되면 사이드바는 색인이 못 된다** — 240px 에는 검색 · 건수를 둘 자리가
      // 없고, 제목까지 세면 백열 줄이다. 색인은 이 화면이 지고 사이드바는 자주 가는 길만 진다.
      // 묶음에 안 걸린 타입도 여기서만 보인다(사이드바는 걸 자리가 없어 아예 안 그린다).
      { label: '객체 타입 전부', icon: LayoutGrid, to: '/o', end: true },
      { label: '지식 그래프', icon: Waypoints, to: '/graph' },
      // **기록을 미리 세어 둔 값.** 비율 · 추이 · 코호트는 통계가 그때그때 세는 것으로는 안
      // 되고, 세어 둔 값은 계산 시각과 함께 보여야 한다(ADR 0013).
      { label: '지표', icon: ChartLine, to: '/metrics' },
      // **묻기 전에 알린다.** 지표를 기준 값마다 훑어 찾은 변화 · 차이(ADR 0032).
      { label: '눈여겨볼 것', icon: Lightbulb, to: '/insights' },
      // **여러 타입의 기록을 틀 한 장에.** 값은 열 때 센다 — 손으로 옮겨 적은 장표처럼 낡지 않는다
      // (ADR 0037).
      { label: '장표', icon: Presentation, to: '/slides' },
      { label: '공지', icon: Megaphone, to: '/notices' },
      // **누구나 쓰는 자리.** 공지는 운영자가 전하는 말이고, 물음 · 자료는 여기서 나눈다 —
      // 메일 · 메신저가 없는 사내 설치에서는 앱 안밖에 자리가 없다(ADR 0033).
      { label: '게시판', icon: MessagesSquare, to: '/board' },
    ],
  },
  {
    // **사슬이 아닌 둘.** 부서 사람과 그 부서에서 무엇이 바뀌었나.
    title: '내 부서',
    audience: 'manager',
    items: [
      { label: '부서 멤버', icon: Users, resolve: (s) => `/w/${s}/members`, audience: 'manager' },
      {
        // **기록만 쌓이고 볼 자리가 없으면 자산이 아니다.** 여기에는 생성·
        // 수정·삭제가 없다 — 고칠 수 있으면 감사가 아니다.
        //
        // **「관리」 로 옮기지 않는다**(ADR 0125) — 부서 관리자도 자기 부서의 기록을 본다.
        label: '변경 이력',
        icon: ScrollText,
        to: '/audit',
        audience: 'manager',
        keywords: ['감사 기록', '감사 로그', '누가 바꿨나'],
      },
      {
        // **나빠지고 있으면 어딘가에 떠야 한다.** 검증은 넣을 때만 걸리고, 그 뒤에
        // 필수가 생기고 가리키던 것이 지워지고 같은 것이 둘이 된다. 고칠 수 있는
        // 사람(관리자)에게만 — 못 고치는 사람에게 띄우면 못 지우는 숫자가 된다.
        label: '데이터 품질',
        icon: ShieldCheck,
        to: '/quality',
        audience: 'manager',
        keywords: ['중복', '필수값'],
        places: QUALITY_PLACES,
      },
      {
        // **사람이 판단할 일을 한 곳에서, 한꺼번에**(ADR 0027). 별칭 후보 · 검수 대기 별칭 ·
        // 병합 후보 · 지워진 것을 가리키는 칸이 화면마다 흩어져 있으면 홈의 수만 늘고 아무도
        // 끝까지 안 본다. 처리하는 사람(관리자)에게만 — 권한은 줄마다 원래 화면의 것이다.
        label: '검토함',
        icon: Inbox,
        to: '/review',
        audience: 'manager',
        keywords: ['별칭 후보', '병합 후보', '제안된 관계', '정의 제안'],
      },
    ],
  },
  {
    title: '관리',
    audience: 'system_admin',
    items: [
      {
        label: '계정',
        icon: UserCog,
        to: '/admin/accounts',
        audience: 'system_admin',
        keywords: ['가입 승인', '비밀번호 초기화', '시스템 관리자 지정', '토큰 폐기'],
      },
      // **전사 부서 목록이다.** 위 '내 부서' 와 헷갈리지 않게 이름을 가른다 —
      // 이쪽은 부서를 만들고 고치는 자리고, 저쪽은 내 부서의 일이다.
      {
        label: '부서 정보',
        icon: Building2,
        to: '/admin/workspaces',
        audience: 'system_admin',
        keywords: ['조직도', '자료 이동'],
      },
      // **도메인을 정의하는 자리.** 타입을 만들면 위 묶음과 화면이 여기서 생긴다.
      {
        label: '온톨로지',
        icon: Boxes,
        to: '/admin/ontology',
        audience: 'system_admin',
        keywords: ['정의 내보내기', 'RDF', 'OWL'],
        places: ONTOLOGY_PLACES,
      },
      // **조직의 정형 배치.** 틀은 시스템 관리자가, 장표는 누구나(ADR 0037).
      {
        label: '장표 틀',
        icon: LayoutTemplate,
        to: '/admin/slide-templates',
        audience: 'system_admin',
      },
      {
        label: '서버',
        icon: Server,
        to: '/admin/server',
        audience: 'system_admin',
        places: SERVER_PLACES,
      },
      // 바뀐 것을 바깥에 알리는 자리 — 감사 기록에 남는 변경이 곧 이벤트다.
      { label: '웹훅', icon: Webhook, to: '/admin/webhooks', audience: 'system_admin' },
      // 바깥 시스템에서 읽어 채우는 자리 — 웹훅의 반대 방향.
      {
        label: '데이터 소스',
        icon: DatabaseZap,
        to: '/admin/datasources',
        audience: 'system_admin',
        keywords: ['코어 구독', '동기화', 'OData', 'REST'],
      },
      // 데이터만 다른 인스턴스로 옮기는 자리 — 꾸러미 하나로 내보내고, 받는 쪽이 미리 보고 적용한다
      // (ADR 0104). DB 통째(덤프 · 복구)도, 계속 따라가는 길(코어 구독)도 아니다.
      {
        label: '데이터 이관',
        icon: PackageOpen,
        to: '/admin/migration',
        audience: 'system_admin',
        keywords: ['이관 꾸러미'],
      },
      // **이 설치가 그릴 수 있는 그림 전부.** 없으면 도메인을 얹는 사람이 차트
      // 라이브러리를 제 손으로 부르게 되고, 그때부터 축 색과 범례 규칙이 갈린다. 코드 예시가 실린
      // 개발자의 문서라 맨 뒤다 — 운영하는 사람이 날마다 보는 것이 앞선다.
      {
        label: '차트 보기',
        icon: ChartColumn,
        to: '/admin/charts',
        audience: 'system_admin',
      },
    ],
  },
]

/**
 * 서버가 준 동적 묶음(`/api/ontology/nav`)을 정적 메뉴와 합친다.
 *
 * **정적 화면의 정본은 여전히 이 파일이다.** 동적 그룹은 그 아래 합류할 뿐이고,
 * 라우트는 `/o/:typeSlug` 둘로 받으므로 `router.test.tsx` 의 어긋남 검사가
 * 그대로 선다.
 *
 * 동적 묶음이 하나라도 있으면 **「도메인」 자리표시자를 감춘다** — 실제 도메인
 * 화면 옆에 「(도메인 화면)」 stub 이 함께 서면, 그것을 눌러야 하는지 아닌지를
 * 사람이 매번 판단하게 된다.
 */
export function mergeDynamic(groups: NavGroup[], dynamic: DynamicGroup[]): NavGroup[] {
  if (dynamic.length === 0) return groups

  const asGroup = (group: DynamicGroup): NavGroup => ({
    title: group.label,
    foldKey: group.slug,
    audience: (group.audience as NavAudience) ?? 'everyone',
    items: group.items.map((item) => ({
      label: item.label,
      // 아이콘 이름은 데이터에서 온다(타입 정의의 `icon`). **모르는 이름이면 기본으로
      // 떨어진다** — 메뉴가 통째로 안 뜨는 것보다 낫다. 여기서 전부 같은 그림으로
      // 두면 타입이 열둘쯤 될 때 사이드바가 **이름을 한 자씩 읽어야 하는 목록**이
      // 된다. 눈은 모양을 먼저 잡는데, 모양이 하나뿐이면 그 능력이 안 쓰인다.
      icon: iconOf(item.icon),
      to: item.to,
      // 기록은 축과 같은 묶음에 서되 표를 단다 — 이름만 보고는 「찾는 그것」 인지 「쌓이는
      // 건」 인지 안 갈린다.
      badge: item.usage === 'log' ? '기록' : undefined,
    })),
  })

  // **두 단계로 세운다.** 서버는 평평하게 주고 상위 slug 만 붙여 준다.
  //
  // ⚠️ **먼저 전부 만들고 그다음 붙인다.** 한 바퀴로 하면 상위가 목록에서 **뒤에 오는**
  //    경우(순서는 `sort_order`·이름이 정한다 — 상위를 나중에 만들면 흔하다) 그 자식이
  //    상위를 못 찾아 맨 위에 그대로 섰다. 화면에서는 「상위를 정했는데 사이드바가 안
  //    바뀐다」 로 보인다(실측).
  const made = new Map<string, NavGroup>()
  for (const group of dynamic) made.set(group.slug, asGroup(group))
  const converted: NavGroup[] = []
  for (const group of dynamic) {
    const node = made.get(group.slug)
    if (!node) continue
    const up = group.parent ? made.get(group.parent) : undefined
    // 상위가 목록에 없으면(또는 자기 자신이면) 맨 위로 둔다 — 없는 부모를 기다리다 그 묶음이
    // 화면에서 사라지는 것이 가장 나쁘다.
    if (up && up !== node) {
      up.children = [...(up.children ?? []), node]
      continue
    }
    converted.push(node)
  }

  const withoutPlaceholder = groups.filter(
    (group) => !group.items.every((item) => item.pending && item.to === '/domain'),
  )
  // 홈 바로 아래에 세운다 — **동선이 곧 순서여야 한다.**
  return [withoutPlaceholder[0], ...converted, ...withoutPlaceholder.slice(1)]
}

/**
 * 확장의 그룹을 사이드바에 세운다 — **켜면 그 그룹이 열리고, 끄면 닫힌다.**
 *
 * 확장은 자기 그룹을 제 이름으로 낸다(「확장」 이라는 바구니에 넣지 않는다). 그래야 켜는 일이
 * 「기능 한 덩어리가 생기는 일」 로 읽힌다.
 *
 * **제목이 같으면 합친다.** 확장 둘이 같은 제목을 고르거나 공통 화면과 같은 제목을 쓰면 같은
 * 이름의 그룹이 둘 서고, 사람은 어느 쪽에 무엇이 있는지 매번 다시 찾는다.
 */
export function mergeExtensions(groups: NavGroup[], extension: NavGroup[]): NavGroup[] {
  if (extension.length === 0) return groups

  const fresh: NavGroup[] = []
  const out = groups.map((group) => ({ ...group, items: [...group.items] }))
  for (const group of extension) {
    const twin = group.title ? out.find((one) => one.title === group.title) : undefined
    if (twin) twin.items.push(...group.items)
    else fresh.push(group)
  }
  // 홈 바로 아래에 세운다 — 동선이 곧 순서여야 한다.
  return fresh.length === 0 ? out : [out[0], ...fresh, ...out.slice(1)]
}

export function itemHref(item: NavItem, slug: string): string {
  return item.to ?? item.resolve?.(slug) ?? '/'
}

/** 이 사람에게 보이는가. 서버가 최종 판정을 한다 — 여기는 표시일 뿐이다. */
export function canSee(
  audience: NavAudience | undefined,
  viewer: { isSystemAdmin: boolean; isAnyManager: boolean },
): boolean {
  if (audience === 'system_admin') return viewer.isSystemAdmin
  if (audience === 'manager') return viewer.isSystemAdmin || viewer.isAnyManager
  return true
}

/** 볼 수 있는 것만 남긴 메뉴. **빈 그룹은 제목까지 지운다.** */
export function visibleGroups(
  viewer: {
    isSystemAdmin: boolean
    isAnyManager: boolean
  },
  dynamic: DynamicGroup[] = [],
  /** 이 설치가 켠 확장의 그룹(`src/extensions`). 서버가 켠 것만 온다. */
  extension: NavGroup[] = [],
): NavGroup[] {
  const merged = mergeDynamic(NAV_GROUPS, dynamic)
  // 확장은 동적 묶음 뒤, 공통 화면 앞 — 「이 설치만의 것」 이 「어디에나 있는 것」 보다 앞선다.
  const withExtensions = mergeExtensions(merged, extension)
  // **자식에도 같은 규칙을 적용한다** — 안 그러면 안 보여야 할 묶음이 상위 밑에서 그대로 뜬다.
  const prune = (group: NavGroup): NavGroup | null => {
    if (!canSee(group.audience, viewer)) return null
    const items = group.items.filter((item) => canSee(item.audience, viewer))
    const children = (group.children ?? [])
      .map(prune)
      .filter((one): one is NavGroup => one !== null)
    // 제 항목도 없고 아래도 비면 제목만 남는다 — 그 제목은 「여기 있다」 는 거짓말이다.
    if (items.length === 0 && children.length === 0) return null
    return children.length > 0 ? { ...group, items, children } : { ...group, items }
  }
  return withExtensions.map(prune).filter((one): one is NavGroup => one !== null)
}

/** 아직 화면이 없는 항목들. 라우터가 이것으로 stub 경로를 만든다 — **사이드바가
 *  정본이라** 제목·단계·설명을 두 곳에 적지 않는다. */
export function pendingItems(): NavItem[] {
  return NAV_GROUPS.flatMap((group) => group.items).filter((item) => item.pending && item.to)
}
