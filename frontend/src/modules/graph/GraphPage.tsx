/**
 * 지식 그래프 — **두 그림, 하나의 규칙: 「전부」 는 없다 — 예외는 정적 그리기 하나다.**
 *
 *   구조   타입이 노드, 관계 종류가 선. 객체가 백만 개여도 노드는 타입 수만큼이다.
 *          선의 굵기가 실제로 걸린 관계 수라서 「어디가 붐비나」 가 여기서 보인다.
 *   탐색   객체 하나에서 출발해 몇 단계를 본다. 서버가 상한(단계·이웃 수·노드 수)을
 *          강제하고, **잘린 자리에는 「+N」 이 붙는다.** 거기서 다시 펼친다.
 *
 * 그림 하나가 모든 것을 담으려 하면 아무것도 안 보인다. 그래서 「전체 보기」 단추가
 * 없다 — 전체는 구조 그림이고, 자세한 것은 탐색 그림에서 한 걸음씩 간다.
 *
 * **정적 그리기(ADR 0045)가 그 예외다.** 「일부만 보여 구조를 모르겠다」 는 물음에는 한 걸음씩이
 * 답이 아니어서, 켜면 씨앗 안의 노드와 선을 자르지 않고 **통째로** 받아 한 번 배치하고(무리 ·
 * 단계) WebGL 로 그린다(`WholeView`). 그 예외를 감당하는 것은 상한의 크기가 아니라 정직함이다 —
 * 상한(노드 20만 · 선 70만)을 넘으면 **자르지 않고 수를 말하고 거절한다**(`WholeRefusal`). 반쯤
 * 그린 그림은 「이게 전부」 로 읽히고, 그것이 이 화면이 처음부터 막아 온 거짓말이다.
 *
 * 탐색 그림은 **여러 번의 응답을 합쳐** 든다(씨앗 + 펼친 것들). 그래서 같은 노드가
 * 두 응답에 있어도 하나로 합치고, 나중 응답의 degree 로 갱신한다.
 *
 * 씨앗은 둘 중 하나다:
 *   focus  객체 하나 — 검색하거나, 타입에서 훑어 고르거나, 상세에서 「그래프에서 보기」
 *   type   한 타입의 인스턴스 전부 — 쪽 단위(서버 상한), 「N개 중 M개」 를 적는다
 */

import { Fragment, lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import {
  Boxes,
  ChevronLeft,
  ChevronRight,
  Crosshair,
  ExternalLink,
  Eye,
  EyeOff,
  Loader2,
  Map as MapIcon,
  Maximize2,
  Minimize2,
  RotateCw,
  Route,
  Search,
  Share2,
  Waypoints,
  X,
} from 'lucide-react'

import { graphApi } from '@/modules/graph/api'
import { edgeTooltip } from '@/modules/graph/edgeText'
import { AsOfPicker } from '@/modules/objects/AsOfPicker'
import { useFillHeight } from '@/modules/graph/useElementSize'
import type { ClumpHint } from '@/modules/graph/WholeView'
import type {
  GraphEdge,
  GraphNode,
  MapHubKey,
  Neighborhood,
  NeighborDirection,
  Overview,
  PathResult,
  SearchHit,
  Subgraph,
  Whole,
} from '@/modules/graph/api'
import { colorScale, groupColorScale, typeColorScale, withAlpha } from '@/modules/graph/colors'
import { GraphCanvas } from '@/modules/graph/GraphCanvas'
import type { CanvasLink, CanvasNode } from '@/modules/graph/GraphCanvas'
import { COMMUNITY_MIN_NODES, useCommunities } from '@/modules/graph/useCommunities'
import { useFullscreen } from '@/modules/graph/useFullscreen'
import { useShortcuts } from '@/modules/graph/useShortcuts'
import { MapExplore } from '@/modules/graph/MapExplore'
import type { MapSelection } from '@/modules/graph/MapView'
import { prepareWhole } from '@/modules/graph/wholeData'
import { WholeRefusal } from '@/modules/graph/WholeRefusal'
import { objectApi } from '@/modules/objects/api'
import { refNames } from '@/modules/objects/names'
import type { LogCount, ObjectRow, RelatedObject } from '@/modules/objects/api'
import { propertyText } from '@/modules/objects/PropertyFields'
import { ontologyApi } from '@/modules/ontology/api'
import { isDetached } from '@/modules/ontology/kinds'
import { ApiError } from '@/shared/api/client'
import { LazyPlot } from '@/shared/charts'
import { isSystemAdmin } from '@/shared/auth/roles'
import { useAuth } from '@/shared/auth/AuthContext'
import { EmptyState } from '@/shared/components/EmptyState'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { PageHeader } from '@/shared/components/PageHeader'
import { Badge } from '@/shared/components/ui/badge'
import { Button } from '@/shared/components/ui/button'
import { Input } from '@/shared/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/shared/components/ui/select'
import { Tabs, TabsList, TabsTrigger } from '@/shared/components/ui/tabs'
import { useResource } from '@/shared/hooks/useResource'
import { shownDateTime } from '@/shared/lib/datetime'

type Mode = 'schema' | 'explore'
/** 정적 그리기의 배치 — 무리(ForceAtlas2) · 단계(동심원). */
type Arrange = 'cluster' | 'rings'

/**
 * 정적 그리기 — 그리기(sigma) · 배치(ForceAtlas2 작업자)가 무거워 **켤 때만** 받는다.
 */
const WholeView = lazy(() => import('@/modules/graph/WholeView'))
type ColorBy = 'type' | 'group' | 'workspace' | 'status' | 'community'

/** 탐색의 씨앗 — 어디서 시작하나. */
export type Seed =
  | { kind: 'focus'; id: string }
  | { kind: 'type'; slugs: string[]; offset: number }
  /** 두 객체 사이의 길 — 주소로는 `?focus=<출발>&to=<도착>`. */
  | { kind: 'path'; from: string; to: string }

/**
 * 고를 수 있는 값들 — **기본은 낮게, 갈 수 있는 데까지는 넉넉히.**
 *
 * 처음 뜨는 그림은 읽히는 크기여야 하고(그래서 기본이 1단계·30개·300노드), 그 다음에
 * 「더」 를 누르는 사람은 자기가 무엇을 하는지 안다 — 거기서 막으면 그 사람은 답을
 * 못 얻는다. 부품 구성처럼 깊은 사슬은 세 단계로는 안 닿는다.
 *
 * 서버가 같은 상한을 다시 강제한다(`graph/routes.py`) — 화면을 고쳐 큰 수를 보내도
 * 서버는 안 죽는다.
 */
const DEPTHS = [1, 2, 3, 4, 5, 6]
const FANOUTS = [10, 30, 100, 300, 500]
/** 넓히는 방향 — 단계마다 그 노드에서 본 방향이다. 방향 없는 관계는 어느 쪽에서도 보인다. */
const DIRECTIONS: { value: NeighborDirection; label: string }[] = [
  { value: 'both', label: '양쪽' },
  { value: 'in', label: '들어오는 선만 (나를 가리키는 것)' },
  { value: 'out', label: '나가는 선만 (내가 가리키는 것)' },
]
/** 그림에 세울 노드 수. 큰 것을 고르면 느려진다는 말을 화면이 함께 한다. */
const NODE_LIMITS = [300, 800, 1500, 3000, 10000, 20000]
/** 타입별 목록의 한 쪽. */
const BROWSE_PAGE = 20
/** 시작점 · 경로 상대 찾기가 묻기 시작하는 글자 수 — 서버(`graph/search`)는 이보다 짧으면 빈
 *  결과를 준다(한 글자는 거의 모든 행이 걸린다). 그때 「맞는 것이 없습니다」 라고 하면 없는 줄 안다. */
const SEARCH_MIN = 2
const FOCUS_RING = '#f59e0b'

/** 탐색 그림이 든 것 — 여러 응답을 합친 결과. */
interface Explored {
  /** 씨앗이 객체였으면 그 id. 타입 전부면 없다. */
  focus: string | null
  nodes: Map<string, GraphNode>
  edges: Map<string, GraphEdge>
  /** 어느 응답이든 하나라도 잘렸으면 참. */
  truncated: boolean
  /** 안내문에 적는 상한. 씨앗 종류에 따라 온 것만 든다. */
  limits: { depth?: number; fanout?: number; node_limit: number }
  /** 타입 전부일 때 — 「N개 중 M개」. `shown` 은 이 쪽에 실린 행 수(확장·숨기기와 무관). */
  page: { total: number; offset: number; limit: number; shown: number } | null
  /** 어느 노드를 펼쳐서 들어왔나(id → 펼친 노드 id). 캔버스가 새 노드를 그 곁에 놓는다. */
  origin: Map<string, string>
  /** 시작점을 가리키는 기록(ADR 0011) — 그림에 안 싣고 수와 목록 고리로 보인다. */
  logCounts: LogCount[]
  /** 길 찾기의 답 — 길을 그렸을 때만. 펼쳐도 남는다(그 그림이 무엇에서 시작했는지). */
  path: PathInfo | null
}

interface PathInfo {
  target: string
  found: boolean
  length: number | null
  count: number
  visited: number
  maxDepth: number
  truncated: boolean
}

function mergeNodes(
  previous: Explored | null,
  fresh: { nodes: GraphNode[]; edges: GraphEdge[]; truncated: boolean },
  from: string | null,
) {
  const nodes = new Map(previous?.nodes ?? [])
  const edges = new Map(previous?.edges ?? [])
  const origin = new Map(previous?.origin ?? [])
  for (const node of fresh.nodes) {
    if (from && !nodes.has(node.id) && node.id !== from) origin.set(node.id, from)
    nodes.set(node.id, node)
  }
  for (const edge of fresh.edges) edges.set(edge.id, edge)
  return { nodes, edges, origin, truncated: Boolean(previous?.truncated) || fresh.truncated }
}

function mergeNeighborhood(previous: Explored | null, fresh: Neighborhood): Explored {
  return {
    ...mergeNodes(previous, fresh, previous ? fresh.focus : null),
    focus: previous ? previous.focus : fresh.focus,
    path: previous?.path ?? null,
    // 확장은 늘 1단계로 부르므로 안내문의 상한은 **첫 응답 것**을 지킨다.
    limits: previous?.limits ?? {
      depth: fresh.depth,
      fanout: fresh.fanout,
      node_limit: fresh.node_limit,
    },
    page: previous?.page ?? null,
    // 펼친 노드의 기록 수는 안 받는다 — 안내줄은 시작점의 것만 말한다.
    logCounts: previous?.logCounts ?? fresh.log_counts ?? [],
  }
}

function fromPath(fresh: PathResult): Explored {
  return {
    ...mergeNodes(null, fresh, null),
    focus: fresh.source,
    limits: { node_limit: fresh.nodes.length },
    page: null,
    logCounts: [],
    path: {
      target: fresh.target,
      found: fresh.found,
      length: fresh.length,
      count: fresh.paths.length,
      visited: fresh.visited,
      maxDepth: fresh.max_depth,
      truncated: fresh.truncated,
    },
  }
}

function fromSubgraph(fresh: Subgraph): Explored {
  return {
    ...mergeNodes(null, fresh, null),
    path: null,
    focus: null,
    limits: { node_limit: fresh.limit },
    page: {
      total: fresh.total,
      offset: fresh.offset,
      limit: fresh.limit,
      shown: fresh.nodes.length,
    },
    logCounts: [],
  }
}

/** 탐색의 조작 상태 — 주소에 남겨 **붙여 넣으면 같은 그림**이 선다(ReportArchive Phase 3). */
interface Controls {
  depth: number
  fanout: number
  /** 그림에 세울 노드 상한. 서버가 여기서 자르고 **잘랐다고 말한다.** */
  nodeLimit: number
  relations: Set<string>
  types: Set<string>
  colorBy: ColorBy
  /** 관계 없는 노드를 숨긴다 — 타입 전부를 그릴 때 잎만 수백 개면 아무것도 안 보인다. */
  hideIsolated: boolean
  /**
   * 기준일(`YYYY-MM-DD`, ADR 0039) — 그날 유효한 관계만 그린다(이웃 · 연결 경로 · 인스턴스
   * 전체). 빈 글자면 오늘. 주소에 남는다 — 「3월 1일의 구성」 을 링크로 건넨다.
   */
  asOf: string
  /** 어느 선으로 넓히나(ADR 0047) — 「이 부품을 쓰는 것」 만 보려면 들어오는 선. */
  direction: NeighborDirection
  /**
   * 정적 그리기(ADR 0045) — 노드마다 자르지 않고 통째로 받아 한 번 배치해 그린다. 주소에 남는다 —
   * 붙여 넣으면 같은 그림.
   */
  whole: boolean
  /** 정적 그리기의 배치. 빈 글자면 씨앗이 정한다(객체 하나 → 단계, 타입 전부 → 무리). */
  layout: '' | Arrange
  /** 전체 지도(ADR 0046) — 서버가 미리 놓아 둔 자리. 켜면 탐색 자리에 지도가 선다. */
  map: boolean
  /** 지도에서 켠 기록 타입 — 비면 전부. */
  mapTypes: Set<string>
  /** 지도가 찾아갈 객체 id(좌표가 아니라 객체 — 판이 바뀌어도 같은 것을 찾는다). */
  at: string
  /** 지도의 확대 수준(0 = 전체, 1 늘 때마다 두 배). */
  zoom: number | null
}

const CONTROL_KEYS = {
  depth: 'd',
  fanout: 'fo',
  nodeLimit: 'n',
  relations: 'rel',
  types: 'ty',
  colorBy: 'color',
  hideIsolated: 'iso',
  asOf: 'as_of',
  direction: 'dir',
  whole: 'whole',
  layout: 'lay',
  map: 'map',
  mapTypes: 'mty',
  at: 'at',
  zoom: 'z',
}

function controlsFromParams(params: URLSearchParams): Controls {
  const csv = (raw: string | null) => new Set((raw ?? '').split(',').filter(Boolean))
  // 0단계는 정적 그리기의 「타입 전부만」 이다 — 비어 있는 것(`Number(null)` = 0)과 가른다.
  const rawDepth = params.get(CONTROL_KEYS.depth)
  const depth = rawDepth === null ? 1 : Number(rawDepth)
  const fanout = Number(params.get(CONTROL_KEYS.fanout))
  const nodeLimit = Number(params.get(CONTROL_KEYS.nodeLimit))
  return {
    depth: depth === 0 || DEPTHS.includes(depth) ? depth : 1,
    fanout: FANOUTS.includes(fanout) ? fanout : 30,
    nodeLimit: NODE_LIMITS.includes(nodeLimit) ? nodeLimit : NODE_LIMITS[0],
    relations: csv(params.get(CONTROL_KEYS.relations)),
    types: csv(params.get(CONTROL_KEYS.types)),
    colorBy:
      (['workspace', 'status', 'community'] as const).find(
        (one) => one === params.get(CONTROL_KEYS.colorBy),
      ) ?? 'type',
    hideIsolated: params.get(CONTROL_KEYS.hideIsolated) === '1',
    asOf: params.get(CONTROL_KEYS.asOf) ?? '',
    direction:
      (['in', 'out'] as const).find((one) => one === params.get(CONTROL_KEYS.direction)) ?? 'both',
    whole: params.get(CONTROL_KEYS.whole) === '1',
    layout:
      (['cluster', 'rings'] as const).find((one) => one === params.get(CONTROL_KEYS.layout)) ?? '',
    map: params.get(CONTROL_KEYS.map) === '1',
    mapTypes: csv(params.get(CONTROL_KEYS.mapTypes)),
    at: params.get(CONTROL_KEYS.at) ?? '',
    zoom: /^\d{1,2}$/.test(params.get(CONTROL_KEYS.zoom) ?? '')
      ? Number(params.get(CONTROL_KEYS.zoom))
      : null,
  }
}

function writeControls(params: URLSearchParams, controls: Controls): void {
  const put = (key: string, value: string, isDefault: boolean) => {
    if (isDefault) params.delete(key)
    else params.set(key, value)
  }
  put(CONTROL_KEYS.depth, String(controls.depth), controls.depth === 1)
  put(CONTROL_KEYS.fanout, String(controls.fanout), controls.fanout === 30)
  put(CONTROL_KEYS.nodeLimit, String(controls.nodeLimit), controls.nodeLimit === NODE_LIMITS[0])
  put(CONTROL_KEYS.relations, [...controls.relations].join(','), controls.relations.size === 0)
  put(CONTROL_KEYS.types, [...controls.types].join(','), controls.types.size === 0)
  put(CONTROL_KEYS.colorBy, controls.colorBy, controls.colorBy === 'type')
  put(CONTROL_KEYS.hideIsolated, '1', !controls.hideIsolated)
  put(CONTROL_KEYS.asOf, controls.asOf, !controls.asOf)
  put(CONTROL_KEYS.direction, controls.direction, controls.direction === 'both')
  put(CONTROL_KEYS.whole, '1', !controls.whole)
  put(CONTROL_KEYS.layout, controls.layout, !controls.layout)
  put(CONTROL_KEYS.map, '1', !controls.map)
  put(
    CONTROL_KEYS.mapTypes,
    [...controls.mapTypes].join(','),
    !controls.map || controls.mapTypes.size === 0,
  )
  put(CONTROL_KEYS.at, controls.at, !controls.map || !controls.at)
  put(CONTROL_KEYS.zoom, String(controls.zoom), !controls.map || controls.zoom === null)
}

function seedFromParams(params: URLSearchParams): Seed | null {
  const focus = params.get('focus')
  const to = params.get('to')
  if (focus && to) return { kind: 'path', from: focus, to }
  if (focus) return { kind: 'focus', id: focus }
  const type = params.get('type')
  if (type) return { kind: 'type', slugs: type.split(',').filter(Boolean), offset: 0 }
  return null
}

/** 화면에 실린 선의 수를 노드마다 센다 — 「+N」 의 N 은 degree 에서 이것을 뺀 것이다. */
function shownDegrees(edges: Iterable<GraphEdge>): Map<string, number> {
  const counts = new Map<string, number>()
  for (const edge of edges) {
    counts.set(edge.src, (counts.get(edge.src) ?? 0) + 1)
    if (edge.dst !== edge.src) counts.set(edge.dst, (counts.get(edge.dst) ?? 0) + 1)
  }
  return counts
}

export default function GraphPage() {
  const { user } = useAuth()
  // 전체화면이 덮을 것 — 그림과 옆 판을 함께.
  const shellRef = useRef<HTMLDivElement>(null)
  const fullscreen = useFullscreen(shellRef)
  // **화면을 딱 채운다.** 넓은 화면(lg)에서는 이 화면이 창 아래까지 차지하고, 옆 판은 각자
  // 한 스크롤, 그림은 남은 높이 전부다 — 페이지 자체는 스크롤되지 않는다. 좁은 화면에서는
  // 옆 판이 아래로 내려가므로 높이를 고정하지 않는다(max-lg 에서 h-auto).
  const shellHeight = useFillHeight(shellRef, { min: 480, gap: 24 })
  const [params, setParams] = useSearchParams()
  // **주소가 곧 상태다.** 씨앗과 조작을 따로 들고 있으면 사이드바에서 같은 화면으로 다시
  // 올 때(재마운트 없음) 옛 그림이 남는다. 쪽(offset)만은 주소에 안 적어 여기 든다.
  // 값이 같으면 같은 객체여야 한다 — 매번 새 객체면 색 기준만 바꿔도 그림을 다시 읽는다.
  const focusParam = params.get('focus')
  const toParam = params.get('to')
  const typeParam = params.get('type')
  const urlSeed = useMemo(
    () =>
      seedFromParams(
        new URLSearchParams({
          ...(focusParam ? { focus: focusParam } : {}),
          ...(toParam ? { to: toParam } : {}),
          ...(typeParam ? { type: typeParam } : {}),
        }),
      ),
    [focusParam, toParam, typeParam],
  )
  const [offset, setOffset] = useState(0)
  const seed = useMemo<Seed | null>(
    () => (urlSeed?.kind === 'type' ? { ...urlSeed, offset } : urlSeed),
    [urlSeed, offset],
  )
  const controlsKey = Object.values(CONTROL_KEYS)
    .map((key) => params.get(key) ?? '')
    .join('\u0000')
  const controls = useMemo(
    () => controlsFromParams(params),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [controlsKey],
  )
  const [mode, setMode] = useState<Mode>(seed || controls.map ? 'explore' : 'schema')
  useEffect(() => {
    if (urlSeed || controls.map) setMode('explore')
  }, [urlSeed, controls.map])

  const setControls = useCallback(
    (patch: Partial<Controls>) => {
      setParams(
        (current) => {
          const query = new URLSearchParams(current)
          writeControls(query, { ...controlsFromParams(current), ...patch })
          return query
        },
        { replace: true },
      )
    },
    [setParams],
  )

  const setSeed = useCallback(
    (next: Seed | null) => {
      setOffset(next?.kind === 'type' ? next.offset : 0)
      setParams(
        (current) => {
          const query = new URLSearchParams(current)
          query.delete('focus')
          query.delete('to')
          query.delete('type')
          if (next?.kind === 'focus') query.set('focus', next.id)
          if (next?.kind === 'path') {
            query.set('focus', next.from)
            query.set('to', next.to)
          }
          if (next?.kind === 'type') query.set('type', next.slugs.join(','))
          return query
        },
        { replace: true },
      )
    },
    [setParams],
  )

  /**
   * 지도를 떠나 씨앗으로 — **주소를 한 번에** 바꾼다(씨앗과 조작을 따로 쓰면 뒤의 것이 앞의 것을
   * 덮는다). 정적 그리기로 가면 `whole=1`.
   */
  const leaveMap = useCallback(
    (next: Seed, patch: Partial<Controls> = {}) => {
      setOffset(0)
      setParams(
        (current) => {
          const query = new URLSearchParams(current)
          writeControls(query, {
            ...controlsFromParams(current),
            map: false,
            at: '',
            zoom: null,
            mapTypes: new Set(),
            ...patch,
          })
          query.delete('focus')
          query.delete('to')
          query.delete('type')
          if (next.kind === 'focus') query.set('focus', next.id)
          if (next.kind === 'path') {
            query.set('focus', next.from)
            query.set('to', next.to)
          }
          if (next.kind === 'type') query.set('type', next.slugs.join(','))
          return query
        },
        { replace: true },
      )
    },
    [setParams],
  )
  /** 「여기서 정적 그리기」 — 그 객체에서 정적 그리기(1단계, `whole=1&focus=id`). */
  const openWhole = useCallback(
    (id: string) => leaveMap({ kind: 'focus', id }, { whole: true }),
    [leaveMap],
  )

  const schema = useResource(() => ontologyApi.schema(), [])
  const overview = useResource(() => graphApi.overview(), [])

  // **색은 묶음이 정한다** — 타입 순서로 주면 열셋째부터 전부 회색이고, 타입이 백 개인
  // 설치에서는 거의 다 회색이다. 색은 「어느 영역의 것인가」 를 말하고 타입은 라벨이 말한다.
  // 구조 그림과 탐색 그림이 **같은 색**을 쓴다.
  const typeColor = useMemo(
    () => typeColorScale(schema.data?.types ?? [], schema.data?.groups ?? []),
    [schema.data],
  )
  /**
   * 타입 → 그 묶음(색과 범례가 쓴다). 묶음이 없으면 없는 것으로 둔다.
   *
   * `key` 는 **묶음의 slug** 다 — 색을 주는 `groupColor` 가 받는 값과 같아야, 범례의 한 줄과
   * 그림의 색이 어긋나지 않는다.
   */
  const groupOfType = useMemo(() => {
    const labels = new Map((schema.data?.groups ?? []).map((one) => [one.slug, one.label] as const))
    const out = new Map<string, { key: string; label: string }>()
    for (const one of schema.data?.types ?? []) {
      const group = one.nav_group_slug
      if (group) out.set(one.slug, { key: group, label: labels.get(group) ?? group })
    }
    return out
  }, [schema.data])
  const groupColor = useMemo(() => groupColorScale(schema.data?.groups ?? []), [schema.data])
  const typeLabel = useMemo(
    () => new Map((schema.data?.types ?? []).map((one) => [one.slug, one.label])),
    [schema.data],
  )

  return (
    /**
     * 전체화면은 **이 화면 전체**다 — 그림만 덮으면 옆의 고르개와 상세 판이 사라져,
     * 여럿을 고르고 하나를 골라 읽는 일이 안 된다. 그래프의 쓸모가 거기 있다.
     *
     * `fixed` 는 브라우저가 전체화면을 거절했을 때의 버팀목이다. 안쪽은 스크롤되게
     * 둔다 — 좁은 화면에서는 옆 판이 아래로 내려간다.
     */
    <div
      ref={shellRef}
      style={fullscreen.active ? undefined : { ['--fill' as string]: `${shellHeight}px` }}
      className={
        fullscreen.active
          ? 'bg-background fixed inset-0 z-50 flex flex-col gap-4 overflow-hidden p-4'
          : 'flex flex-col gap-4 lg:h-(--fill) lg:overflow-hidden'
      }
    >
      <PageHeader
        title="지식 그래프"
        description="정의가 어떻게 이어지는지(구조), 그리고 한 객체 주변에 무엇이 있는지(탐색)."
        actions={
          <Tabs value={mode} onValueChange={(value) => setMode(value as Mode)}>
            <TabsList>
              <TabsTrigger value="schema">구조</TabsTrigger>
              <TabsTrigger value="explore">탐색</TabsTrigger>
            </TabsList>
          </Tabs>
        }
      />

      {schema.error && <ErrorNotice error={schema.error} />}

      {mode === 'schema' ? (
        <SchemaView
          wide={fullscreen.active}
          onToggleWide={fullscreen.toggle}
          overview={overview.data}
          error={overview.error}
          loading={overview.loading}
          typeColor={typeColor}
          canDefine={isSystemAdmin(user)}
          onDrawType={(slug) => {
            setSeed({ kind: 'type', slugs: [slug], offset: 0 })
            setMode('explore')
          }}
        />
      ) : controls.map ? (
        <MapExplore
          types={controls.mapTypes}
          onTypes={(next) => setControls({ mapTypes: next })}
          at={controls.at}
          onAt={(id) => setControls({ at: id })}
          zoom={controls.zoom}
          onZoom={(level) => setControls({ zoom: level })}
          typeColor={typeColor}
          onClose={() => setControls({ map: false, at: '', zoom: null, mapTypes: new Set() })}
          onOpen={(picked) => openWhole(picked.id)}
          detail={(picked: MapSelection, close) => (
            <NodeDetail
              key={picked.id}
              node={{
                id: picked.id,
                label: picked.label,
                key: null,
                type_slug: picked.typeSlug,
                type_label: typeLabel.get(picked.typeSlug) ?? picked.typeSlug,
                status: '',
                owner_workspace_slug: null,
                degree: 0,
                truncated: false,
              }}
              hidden={0}
              isFocus={false}
              loading={false}
              expandable={false}
              hideDegree
              focusLabel="여기서 정적 그리기"
              inGraph={() => true}
              color={typeColor(picked.typeSlug)}
              typeLabel={typeLabel.get(picked.typeSlug) ?? picked.typeSlug}
              onExpand={() => {}}
              onFocus={() => openWhole(picked.id)}
              onPathFind={(target) => leaveMap({ kind: 'path', from: picked.id, to: target })}
              onSelect={(id) => setControls({ at: id })}
              onClose={close}
            />
          )}
          wide={fullscreen.active}
          onToggleWide={fullscreen.toggle}
        />
      ) : (
        <ExploreView
          wide={fullscreen.active}
          onToggleWide={fullscreen.toggle}
          seed={seed}
          onSeed={setSeed}
          controls={controls}
          onControls={setControls}
          typeColor={typeColor}
          typeLabel={typeLabel}
          groupOfType={groupOfType}
          groupColor={groupColor}
          relationTypes={schema.data?.relation_types ?? []}
          types={schema.data?.types ?? []}
        />
      )}
    </div>
  )
}

// --- 구조 ---------------------------------------------------------------------

interface SchemaViewProps {
  /** 전체화면은 이 화면 전체가 맡는다 — 캔버스는 단추만 그린다. */
  wide: boolean
  onToggleWide: () => void
  overview: Overview | null
  error: ApiError | Error | null
  loading: boolean
  typeColor: (slug: string) => string
  canDefine: boolean
  /** 이 타입의 인스턴스 전부를 탐색 그림에 그린다. */
  onDrawType: (slug: string) => void
}

function SchemaView({
  wide,
  onToggleWide,
  overview,
  error,
  loading,
  typeColor,
  canDefine,
  onDrawType,
}: SchemaViewProps) {
  const [selected, setSelected] = useState<string | null>(null)
  const [shape, setShape] = useState<'web' | 'flow'>('web')
  /** 「0건 관계도 보기」 — 기본은 **실제 연결이 1건 이상인 관계만** 그린다. 정의만 있고 아직
   *  아무것도 안 이어진 타입 조합까지 선으로 그리면, 관계 종류가 많은 설치에서 이어진 줄기가
   *  빈 점선에 묻힌다. 켜면 빈 조합까지 점선으로 함께 그린다. */
  const [showEmpty, setShowEmpty] = useState(false)
  /** 그물 · 옆 패널이 그릴 관계. **세는 중이면 전부** — 그때의 0 은 「비어 있음」 이 아니라
   *  「모름」 이라, 빼면 이어진 관계까지 사라진다. */
  const shownEdges = useMemo(() => {
    const all = overview?.edges ?? []
    if (!overview || overview.counting || showEmpty) return all
    return all.filter((one) => one.count > 0)
  }, [overview, showEmpty])
  const emptyEdges =
    overview && !overview.counting ? overview.edges.filter((one) => one.count === 0).length : 0

  /** 사케이로 볼 정의 — 노드는 타입, 선은 **실제로 걸린** 관계의 수.
   *
   * 정의만 있고 아무것도 안 이어진 관계는 여기서 뺀다. 흐름 그림에서 굵기 0 인
   * 선은 없는 것과 같은데, 자리는 차지해서 남은 줄기를 눌러 놓는다.
   *
   * **되돌아오는 선은 못 그린다.** plotly 의 사케이는 순환을 거부한다(그림이
   * 왼쪽에서 오른쪽으로 한 번 흐른다는 전제 위에 서 있다). 그래서 굵은 것부터
   * 넣고 순환을 만드는 것만 뺀다 — 굵은 줄기가 남아야 그림이 말이 된다. 뺀 수는
   * 세어서 화면에 적는다: 조용히 빼면 그림이 「그 관계는 없다」 고 거짓말한다.
   */
  const flow = useMemo(() => {
    const nodes = overview?.nodes ?? []
    const at = new Map(nodes.map((one, index) => [one.slug, index]))
    const source: number[] = []
    const target: number[] = []
    const value: number[] = []
    const label: string[] = []
    const color: string[] = []
    let dropped = 0

    const reaches = (from: number, goal: number): boolean => {
      const seen = new Set<number>([from])
      const queue = [from]
      while (queue.length > 0) {
        const here = queue.shift() as number
        if (here === goal) return true
        source.forEach((one, index) => {
          if (one === here && !seen.has(target[index])) {
            seen.add(target[index])
            queue.push(target[index])
          }
        })
      }
      return false
    }

    const edges = [...(overview?.edges ?? [])]
      .filter((one) => one.count > 0)
      .sort((a, b) => b.count - a.count)
    for (const one of edges) {
      const from = at.get(one.src_type)
      const to = at.get(one.dst_type)
      if (from === undefined || to === undefined) continue
      if (from === to || reaches(to, from)) {
        dropped += 1
        continue
      }
      source.push(from)
      target.push(to)
      value.push(one.count)
      label.push(one.label)
      color.push(withAlpha(typeColor(one.src_type), 0.35))
    }

    return {
      node: {
        label: nodes.map((one) => one.label),
        color: nodes.map((one) => typeColor(one.slug)),
        pad: 14,
        thickness: 14,
        line: { width: 0 },
      },
      links: { source, target, value, label, color },
      dropped,
    }
  }, [overview, typeColor])

  const { nodes, links } = useMemo(() => {
    if (!overview) return { nodes: [] as CanvasNode[], links: [] as CanvasLink[] }
    const maxCount = Math.max(1, ...overview.nodes.map((one) => one.count))
    const maxEdge = Math.max(1, ...shownEdges.map((one) => one.count))
    return {
      nodes: overview.nodes.map((one): CanvasNode => ({
        id: one.slug,
        label: one.label,
        sublabel: `${one.count.toLocaleString()}개`,
        card: [one.label, `${one.count.toLocaleString()}개 · 더블클릭: 인스턴스 전체 표시`],
        color: one.count === 0 ? withAlpha(typeColor(one.slug), 0.35) : typeColor(one.slug),
        // 객체 수에 비례하되 sqrt 로 완만하게 — 1개와 1만 개가 백 배 차이 나면 작은 것이 안 보인다.
        radius: 7 + Math.sqrt(one.count / maxCount) * 12,
        shape: 'square',
      })),
      // 선 굵기를 아직 안 셌으면(`counting`) 0 은 「비어 있음」 이 아니라 「모름」 — 점선으로
      // 그리면 이어진 관계까지 비어 보인다.
      links: shownEdges.map((one): CanvasLink => ({
        id: `${one.relation}:${one.src_type}:${one.dst_type}`,
        source: one.src_type,
        target: one.dst_type,
        label: overview.counting
          ? one.label
          : one.count
            ? `${one.label} · ${one.count.toLocaleString()}`
            : `${one.label} · 비어 있음`,
        directed: one.directed,
        width: one.count ? 1 + (one.count / maxEdge) * 5 : 1,
        dashed: !overview.counting && one.count === 0,
      })),
    }
  }, [overview, shownEdges, typeColor])

  const picked = overview?.nodes.find((one) => one.slug === selected) ?? null
  const pickedEdges = useMemo(
    () => shownEdges.filter((one) => one.src_type === selected || one.dst_type === selected),
    [shownEdges, selected],
  )
  /** 고른 타입의 0건 관계 중 지금 숨긴 것 — 옆 패널이 「N개 숨김」 으로 말한다. */
  const pickedHidden = useMemo(
    () =>
      showEmpty || !overview || overview.counting
        ? 0
        : overview.edges.filter(
            (one) => one.count === 0 && (one.src_type === selected || one.dst_type === selected),
          ).length,
    [overview, selected, showEmpty],
  )

  if (error) return <ErrorNotice error={error} />
  if (!loading && overview && overview.nodes.length === 0) {
    return (
      <EmptyState
        title="정의된 타입이 없습니다"
        hint={
          canDefine
            ? '온톨로지에서 타입과 관계 종류를 먼저 정의하면 여기 구조가 그려집니다.'
            : '시스템 관리자가 온톨로지를 정의하면 여기 구조가 그려집니다.'
        }
        action={
          canDefine ? (
            <Button asChild size="sm" variant="outline">
              <Link to="/admin/ontology/types">
                <Boxes className="mr-1 size-4" />
                온톨로지 열기
              </Link>
            </Button>
          ) : undefined
        }
      />
    )
  }

  return (
    <div className="grid min-h-0 flex-1 gap-4 lg:grid-cols-[1fr_280px]">
      {/* **같은 정의를 두 모양으로 본다.** 그물은 「무엇이 무엇과 이어지나」 를, 흐름은
          「어디서 어디로 얼마나 가나」 를 보여 준다 — 관계가 단계로 이어지는 구조
          (접수 → 검토 → 승인)는 그물에서 잘 안 읽힌다. */}
      {shape === 'flow' ? (
        <div className="relative rounded-md border p-2">
          {/* **나갈 길은 어느 모양에서나 있어야 한다.** 전체화면에서 흐름으로 넘어온
              사람에게 축소 단추가 없으면, 브라우저가 전체화면을 거절한 경우 ESC 도
              안 먹어 갇힌다. */}
          <div className="absolute top-2 left-2 z-10 flex items-center gap-1">
            <Button
              size="sm"
              variant="outline"
              className="bg-background/90 backdrop-blur"
              onClick={() => setShape('web')}
            >
              <Share2 className="mr-1 size-3.5" />
              그물로
            </Button>
            <Button
              size="icon-sm"
              variant="outline"
              className="bg-background/90 backdrop-blur"
              aria-label={wide ? '축소' : '넓게 보기'}
              title={wide ? '축소' : '넓게 보기'}
              onClick={onToggleWide}
            >
              {wide ? <Minimize2 className="size-3.5" /> : <Maximize2 className="size-3.5" />}
            </Button>
          </div>
          {flow.links.source.length === 0 ? (
            <p className="text-muted-foreground py-16 text-center text-sm">
              이어진 관계가 아직 없습니다 — 흐름은 <strong>실제 연결된</strong> 관계가 있어야
              그려집니다. 정의만 있는 관계는 굵기가 없어 그릴 것이 없습니다.
            </p>
          ) : (
            <LazyPlot
              height={520}
              title="타입 사이의 흐름"
              data={[{ type: 'sankey', node: flow.node, link: flow.links }]}
              layout={{ margin: { t: 44, r: 16, b: 16, l: 16 }, showlegend: false }}
            />
          )}
          {flow.dropped > 0 && (
            <p className="text-muted-foreground px-2 pb-1 text-xs">
              되돌아오는 관계 {flow.dropped}개는 흐름에서 뺐습니다 — 흐름 그림은 한 방향으로만
              흐릅니다. 그 관계들은 <strong>그물</strong>에서 보입니다.
            </p>
          )}
        </div>
      ) : (
        <GraphCanvas
          nodes={nodes}
          links={links}
          wide={wide}
          onToggleWide={onToggleWide}
          linkLabels
          selectedId={selected}
          onNodeClick={setSelected}
          onNodeDoubleClick={(slug) => {
            if ((overview?.nodes.find((one) => one.slug === slug)?.count ?? 0) > 0) onDrawType(slug)
          }}
          onBackgroundClick={() => setSelected(null)}
          onEscape={() => setSelected(null)}
          exportName="구조"
          overlay={
            <>
              {/* **그물에서는 단계가 안 읽힌다.** 접수 → 검토 → 승인처럼 한 방향으로
                  이어지는 구조는 흐름에서 한눈에 보인다. 이을 관계가 하나도 없으면
                  단추를 안 낸다 — 눌러서 빈 그림을 보는 일은 없는 편이 낫다. */}
              <div className="absolute top-2 left-2 z-10 flex flex-wrap items-center gap-1">
                {flow.links.source.length > 0 && (
                  <Button
                    size="sm"
                    variant="outline"
                    className="bg-background/90 backdrop-blur"
                    onClick={() => setShape('flow')}
                  >
                    <Waypoints className="mr-1 size-3.5" />
                    흐름으로
                  </Button>
                )}
                {/* 세는 중에는 0 이 「모름」 이라 전부 그린다 — 이 단추는 그때 뜻이 없다. */}
                {overview && !overview.counting && emptyEdges > 0 && (
                  <Button
                    size="sm"
                    variant={showEmpty ? 'secondary' : 'outline'}
                    className="bg-background/90 backdrop-blur"
                    aria-pressed={showEmpty}
                    onClick={() => setShowEmpty((on) => !on)}
                  >
                    {showEmpty ? (
                      <Eye className="mr-1 size-3.5" />
                    ) : (
                      <EyeOff className="mr-1 size-3.5" />
                    )}
                    0건 관계도 보기
                  </Button>
                )}
              </div>
              {loading && (
                <div className="absolute inset-0 flex items-center justify-center">
                  <Loader2 className="text-muted-foreground size-5 animate-spin" />
                </div>
              )}
              {overview && (
                <div className="text-muted-foreground bg-background/80 absolute bottom-2 left-2 rounded px-2 py-1 text-xs">
                  타입 {overview.nodes.length} · 관계 종류{' '}
                  {shownEdges.length === overview.edges.length
                    ? overview.edges.length
                    : `${shownEdges.length}/${overview.edges.length}`}
                  {emptyEdges > 0 && !showEmpty && ` (0건 ${emptyEdges}개 숨김)`} · 객체{' '}
                  {overview.object_count.toLocaleString()} ·{' '}
                  {overview.counting ? (
                    '관계 수는 세는 중입니다 — 잠시 뒤 다시 열면 선 굵기가 보입니다'
                  ) : (
                    <>
                      관계 {overview.edge_count.toLocaleString()}
                      {overview.counted_at && ` (${shownDateTime(overview.counted_at)} 기준)`}
                    </>
                  )}
                </div>
              )}
            </>
          }
        />
      )}
      <aside className="min-h-0 space-y-3 overflow-y-auto text-sm lg:pr-1">
        {picked ? (
          <div className="space-y-3 rounded-md border p-3">
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <span
                    className="inline-block size-3 shrink-0 rounded-sm"
                    style={{ background: typeColor(picked.slug) }}
                  />
                  <span className="font-medium">{picked.label}</span>
                </div>
                <p className="text-muted-foreground mt-0.5 font-mono text-xs">{picked.slug}</p>
              </div>
              <Button size="icon-sm" variant="ghost" onClick={() => setSelected(null)}>
                <X className="size-4" />
              </Button>
            </div>
            <p>
              객체 <strong>{picked.count.toLocaleString()}</strong>개
            </p>
            {pickedHidden > 0 && (
              <p className="text-muted-foreground text-xs">
                0건 관계 {pickedHidden}개는 숨겼습니다 — 「0건 관계도 보기」 를 켜면 보입니다.
              </p>
            )}
            {pickedEdges.length > 0 && (
              <ul className="space-y-1">
                {pickedEdges.map((edge) => (
                  <li
                    key={`${edge.relation}:${edge.src_type}:${edge.dst_type}`}
                    className="text-muted-foreground flex justify-between gap-2"
                  >
                    <span className="truncate">
                      {edge.src_type === picked.slug ? '→' : '←'} {edge.label}{' '}
                      <span className="opacity-70">
                        ({edge.src_type === picked.slug ? edge.dst_type : edge.src_type})
                      </span>
                    </span>
                    <span className="shrink-0 tabular-nums">{edge.count.toLocaleString()}</span>
                  </li>
                ))}
              </ul>
            )}
            <div className="flex flex-wrap gap-2">
              <Button asChild size="sm" variant="outline">
                <Link to={`/o/${picked.slug}`}>
                  <ExternalLink className="mr-1 size-3.5" />
                  목록 보기
                </Link>
              </Button>
              <Button
                size="sm"
                variant="outline"
                disabled={picked.count === 0}
                onClick={() => onDrawType(picked.slug)}
              >
                <Crosshair className="mr-1 size-3.5" />
                인스턴스 전체 표시
              </Button>
            </div>
          </div>
        ) : (
          <div className="text-muted-foreground rounded-md border border-dashed p-3">
            타입을 클릭하면 연결된 관계와 수가 나오고, 그 타입의 인스턴스 전부를 그릴 수 있습니다.
            기본으로는 실제 연결이 1건 이상인 관계만 보입니다 — 「0건 관계도 보기」 를 켜면 정의만
            있고 아직 아무것도 안 이어진 관계가 점선으로 함께 보입니다.
          </div>
        )}
      </aside>
    </div>
  )
}

// --- 탐색 ---------------------------------------------------------------------

interface ExploreViewProps {
  /** 전체화면은 이 화면 전체가 맡는다 — 캔버스는 단추만 그린다. */
  wide: boolean
  onToggleWide: () => void
  seed: Seed | null
  onSeed: (seed: Seed | null) => void
  controls: Controls
  onControls: (patch: Partial<Controls>) => void
  typeColor: (slug: string) => string
  typeLabel: Map<string, string>
  /** 타입 → 그 묶음(색 기준 「묶음별」 과 범례가 쓴다). `key` 는 묶음의 slug 다. */
  groupOfType: Map<string, { key: string; label: string }>
  groupColor: (slug: string | null | undefined) => string
  relationTypes: { slug: string; label: string; is_active: boolean }[]
  types: { slug: string; label: string; is_active: boolean; object_count: number }[]
}

function ExploreView({
  wide,
  onToggleWide,
  seed,
  onSeed,
  controls,
  onControls,
  typeColor,
  typeLabel,
  groupOfType,
  groupColor,
  relationTypes,
  types,
}: ExploreViewProps) {
  const {
    depth,
    fanout,
    nodeLimit,
    relations: relationFilter,
    types: typeFilter,
    colorBy,
    hideIsolated,
    asOf,
    direction,
    whole: wholeWanted,
    layout,
  } = controls
  /** 정적 그리기 — 객체 하나 · 타입 전부에서만(연결 경로는 길 자체가 그림이다). */
  const wholeOn = wholeWanted && seed !== null && seed.kind !== 'path'
  /** 배치 — 타입 전부에는 출발점이 없어 단계를 못 쓴다. 고르지 않았으면 씨앗이 정한다. */
  const arrange: Arrange = seed?.kind === 'type' ? 'cluster' : layout || 'rings'
  const setDepth = (value: number) => onControls({ depth: value })
  const setFanout = (value: number) => onControls({ fanout: value })
  const setNodeLimit = (value: number) => onControls({ nodeLimit: value })
  const setRelationFilter = (value: Set<string>) => onControls({ relations: value })
  const setTypeFilter = (value: Set<string>) => onControls({ types: value })
  const setColorBy = (value: ColorBy) => onControls({ colorBy: value })
  /** 새로고침 — 같은 씨앗을 다시 든다. 다른 화면에서 관계를 이은 뒤 돌아왔을 때. */
  const [reloadTick, setReloadTick] = useState(0)
  /** 목록에서 고른 노드로 찾아가기. nonce 로 같은 노드도 다시. */
  const [centerOn, setCenterOn] = useState<{ id: string; nonce: number } | null>(null)
  const findRef = useRef<HTMLInputElement>(null)
  const [explored, setExplored] = useState<Explored | null>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  /** 방금 확장으로 늘어난 노드 수 — 잠시 뒤 스스로 사라진다(0 이면 안 보인다). */
  const [added, setAdded] = useState(0)
  useEffect(() => {
    if (added === 0) return
    const timer = window.setTimeout(() => setAdded(0), 4000)
    return () => window.clearTimeout(timer)
  }, [added])
  const [error, setError] = useState<ApiError | Error | null>(null)

  const query = useCallback(
    (id: string, depthOverride?: number, signal?: AbortSignal) =>
      graphApi.neighborhood({
        focus: id,
        // 0단계는 정적 그리기의 「타입 전부만」 — 탐색에서는 1단계다.
        depth: Math.max(1, depthOverride ?? depth),
        fanout,
        limit: nodeLimit,
        relations: [...relationFilter],
        types: [...typeFilter],
        asOf: asOf || null,
        direction,
        signal,
      }),
    [depth, fanout, nodeLimit, relationFilter, typeFilter, asOf, direction],
  )

  // 씨앗·상한·필터가 바뀌면 **처음부터 다시** 든다. 펼쳐 둔 것은 버린다 —
  // 필터가 바뀐 뒤에도 옛 노드가 남아 있으면 그 그림은 무엇을 거른 것인지 말할 수 없다.
  // 진행 중인 요청의 세대. 씨앗·필터가 바뀌면 올라가고, 늦게 온 응답은 버린다 —
  // 안 버리면 필터를 바꾼 뒤에 옛 확장 응답이 걸러 낸 노드를 도로 넣는다.
  const generation = useRef(0)
  useEffect(() => {
    generation.current += 1
    // 정적 그리기를 켜면 탐색 그림은 안 받는다 — 아래 효과가 통째 그림을 받는다.
    if (!seed || wholeOn) {
      setExplored(null)
      setLoading(false)
      return
    }
    let cancelled = false
    // 앞 요청은 끊는다 — 서버가 그 질의를 멈춘다(ADR 0048).
    const controller = new AbortController()
    setLoading(true)
    setError(null)
    const request =
      seed.kind === 'focus'
        ? query(seed.id, undefined, controller.signal).then((fresh) =>
            mergeNeighborhood(null, fresh),
          )
        : seed.kind === 'path'
          ? graphApi
              .path({
                source: seed.from,
                target: seed.to,
                relations: [...relationFilter],
                types: [...typeFilter],
                asOf: asOf || null,
              })
              .then(fromPath)
          : graphApi
              .subgraph({
                types: seed.slugs,
                relations: [...relationFilter],
                // 「한 타입 전부」 도 같은 상한을 쓴다 — 화면에서 고른 값이 여기만
                // 안 먹으면 「왜 저기서는 3,000개가 되고 여기서는 안 되지」 가 된다.
                limit: nodeLimit,
                offset: seed.offset,
                asOf: asOf || null,
                signal: controller.signal,
              })
              .then(fromSubgraph)
    request
      .then((fresh) => {
        if (cancelled) return
        setExplored(fresh)
        setSelected(fresh.focus)
      })
      .catch((caught: unknown) => {
        if (!cancelled) setError(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
      controller.abort()
    }
  }, [seed, query, relationFilter, typeFilter, reloadTick, asOf, wholeOn])

  // --- 정적 그리기 — 통째 그림을 받는다(ADR 0045) ---
  const [whole, setWhole] = useState<Whole | null>(null)
  const [wholeLoading, setWholeLoading] = useState(false)
  const [wholeError, setWholeError] = useState<ApiError | Error | null>(null)
  useEffect(() => {
    if (!wholeOn || !seed) {
      setWhole(null)
      setWholeLoading(false)
      return
    }
    let cancelled = false
    // **앞 요청은 끊는다** — 결과만 버리면 서버는 아무도 안 받는 그림을 끝까지 만들고, 단계를 몇 번
    // 바꾸면 그만큼 쌓여 돈다(ADR 0048). 끊으면 서버가 그 질의를 취소한다.
    const controller = new AbortController()
    // 받는 동안 앞 그림을 두지 않는다 — 수만 개가 다른 씨앗의 그림이면 무엇을 보는지 말할 수 없다.
    setWhole(null)
    setWholeLoading(true)
    setWholeError(null)
    graphApi
      .whole({
        focus: seed.kind === 'focus' ? seed.id : undefined,
        types: seed.kind === 'type' ? seed.slugs : undefined,
        depth,
        relations: [...relationFilter],
        neighborTypes: [...typeFilter],
        asOf: asOf || null,
        signal: controller.signal,
      })
      .then((fresh) => {
        if (cancelled) return
        setWhole(fresh)
        setSelected(fresh.focus)
      })
      .catch((caught: unknown) => {
        if (!cancelled) {
          setWholeError(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
        }
      })
      .finally(() => {
        if (!cancelled) setWholeLoading(false)
      })
    return () => {
      cancelled = true
      controller.abort()
    }
  }, [wholeOn, seed, depth, relationFilter, typeFilter, asOf, reloadTick])
  const prepared = useMemo(() => (whole && !whole.over ? prepareWhole(whole) : null), [whole])

  // 「가운데가 뭉친다」 안내(ADR 0045) — 기록 타입 씨앗에 이웃 타입이 여럿이고 무리로 그릴 때. 단추는
  // 이웃을 그 기록 타입의 **허브 칸**(전체 지도와 같은 기준, ADR 0046)이 가리키는 타입 하나로 좁힌다.
  const [hubKeys, setHubKeys] = useState<MapHubKey[] | null>(null)
  const typeSeedKey = seed?.kind === 'type' ? seed.slugs.join(',') : ''
  useEffect(() => {
    if (!wholeOn || !typeSeedKey) return undefined
    let live = true
    graphApi
      .hubKeys()
      .then((rows) => {
        if (live) setHubKeys(rows)
      })
      .catch(() => {
        if (live) setHubKeys([])
      })
    return () => {
      live = false
    }
  }, [wholeOn, typeSeedKey])
  const clumpStore = `sp.graph.clumpHint.${typeSeedKey}`
  const [clumpClosed, setClumpClosed] = useState<string | null>(null)
  useEffect(() => {
    try {
      setClumpClosed(window.localStorage.getItem(clumpStore) ? typeSeedKey : null)
    } catch {
      setClumpClosed(null) // 저장소를 못 쓰면 매번 뜬다 — 닫기는 그 자리에서만
    }
  }, [clumpStore, typeSeedKey])
  const clump = useMemo<ClumpHint | null>(() => {
    if (!typeSeedKey || arrange !== 'cluster' || typeFilter.size === 1) return null
    if (clumpClosed === typeSeedKey) return null
    const record = (hubKeys ?? []).find((one) => typeSeedKey.split(',').includes(one.type_slug))
    if (!record) return null
    const target = record.candidates.find((one) => one.key === record.key) ?? null
    return {
      target: target?.target_label ?? null,
      onNarrow: target ? () => onControls({ types: new Set(target.target_types) }) : null,
      onDismiss: () => {
        setClumpClosed(typeSeedKey)
        try {
          window.localStorage.setItem(clumpStore, '1')
        } catch {
          // 저장소를 못 쓰는 창(사생활 모드) — 이번에만 닫는다
        }
      },
    }
  }, [typeSeedKey, arrange, typeFilter, clumpClosed, hubKeys, onControls, clumpStore])
  const wholeIndexOf = useCallback(
    (id: string | null) => (id && prepared ? (prepared.index.get(id) ?? null) : null),
    [prepared],
  )

  const pickFocus = (id: string | null) => onSeed(id ? { kind: 'focus', id } : null)

  /** 노드에서 한 단계 더 — 이미 든 것에 합친다. */
  const expand = async (id: string) => {
    const mine = generation.current
    setLoading(true)
    setError(null)
    try {
      const fresh = await query(id, 1)
      if (generation.current !== mine) return // 그새 씨앗·필터가 바뀌었다 — 이 응답은 옛것
      setExplored((previous) => {
        if (!previous) return previous
        const merged = mergeNeighborhood(previous, fresh)
        // **몇 개가 늘었는지 말한다.** 새 노드가 화면 밖에 놓이면 사람은 「아무 일도 안
        // 일어났다」 로 읽는다 — 그때 볼 곳(화면 맞춤)까지 함께 적는다.
        setAdded(merged.nodes.size - previous.nodes.size)
        return merged
      })
    } catch (caught: unknown) {
      if (generation.current === mine) {
        setError(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
      }
    } finally {
      if (generation.current === mine) setLoading(false)
    }
  }

  const edgeList = useMemo(() => [...(explored?.edges.values() ?? [])], [explored])
  const shown = useMemo(() => shownDegrees(edgeList), [edgeList])
  const allNodes = useMemo(() => [...(explored?.nodes.values() ?? [])], [explored])
  // 관계 없는 것 숨기기 — 화면에 선이 하나도 안 닿는 노드. 시작점은 늘 남긴다.
  const nodeList = useMemo(
    () =>
      hideIsolated
        ? allNodes.filter((one) => one.id === explored?.focus || (shown.get(one.id) ?? 0) > 0)
        : allNodes,
    [allNodes, hideIsolated, shown, explored?.focus],
  )
  const isolatedCount = allNodes.length - nodeList.length
  const wholeIsolated = useMemo(
    () => (prepared ? prepared.degree.reduce((sum, one) => sum + (one === 0 ? 1 : 0), 0) : 0),
    [prepared],
  )
  const nodeIds = useMemo(() => nodeList.map((one) => one.id), [nodeList])
  const communities = useCommunities(nodeIds, edgeList, colorBy === 'community')
  const [findText, setFindText] = useState('')

  // 그림 안 검색 — 매칭만 또렷. 노드가 200개면 이름을 눈으로 못 찾는다.
  const matchIds = useMemo(() => {
    const needle = findText.trim().toLowerCase()
    if (!needle) return null
    return new Set(
      nodeList
        .filter((one) => `${one.label} ${one.key ?? ''}`.toLowerCase().includes(needle))
        .map((one) => one.id),
    )
  }, [findText, nodeList])

  // 노드 색 — 색 기준별 키와 라벨. 부서·상태는 그림에 있는 값의 순서로 색을 받는다.
  const nodeCategory = useCallback(
    (one: GraphNode): { key: string; label: string } => {
      if (colorBy === 'workspace') {
        return one.owner_workspace_slug
          ? { key: one.owner_workspace_slug, label: one.owner_workspace_slug }
          : { key: '__global__', label: '전역' }
      }
      if (colorBy === 'status') return { key: one.status, label: one.status }
      if (colorBy === 'group') {
        const found = groupOfType.get(one.type_slug)
        return found ?? { key: '__nogroup__', label: '묶음 없음' }
      }
      return { key: one.type_slug, label: one.type_label }
    },
    [colorBy, groupOfType],
  )
  const categoryScale = useMemo(() => {
    if (colorBy === 'type') return typeColor
    // 묶음별이면 묶음이 쥔 색 그대로 — 타입별과 **같은 색**이라야 기준을 바꿔도 같은 그림이다.
    if (colorBy === 'group') return groupColor
    const keys: string[] = []
    for (const one of nodeList) {
      const { key } = nodeCategory(one)
      if (!keys.includes(key)) keys.push(key)
    }
    return colorScale(keys)
  }, [colorBy, typeColor, nodeList, nodeCategory])
  const nodeColorOf = useCallback(
    (one: GraphNode) =>
      communities.ready ? communities.colorOf(one.id) : categoryScale(nodeCategory(one).key),
    [communities, categoryScale, nodeCategory],
  )

  // 선 색 — 관계 종류가 둘 이상일 때만 종류별로. 하나뿐이면 회색이 덜 시끄럽다.
  const relationScale = useMemo(() => {
    const slugs: string[] = []
    for (const one of edgeList) if (!slugs.includes(one.relation)) slugs.push(one.relation)
    return slugs.length > 1 ? colorScale(slugs) : null
  }, [edgeList])

  // 범례 — 그림에 실제로 있는 범주만. 노드 범주는 눌러서 「그것만 또렷」.
  const [legendActive, setLegendActive] = useState<string | null>(null)
  // 색 기준이나 씨앗이 바뀌면 범례의 키가 다른 것이 된다 — 옛 키로 거르면 전부 흐려진다.
  useEffect(() => {
    setLegendActive(null)
  }, [colorBy, seed, communities.ready])
  const legend = useMemo(() => {
    const items: { color: string; label: string; key?: string; line?: boolean }[] = []
    if (!communities.ready) {
      const seen = new Map<string, string>()
      for (const one of nodeList) {
        const { key, label } = nodeCategory(one)
        if (!seen.has(key)) seen.set(key, label)
      }
      for (const [key, label] of seen) items.push({ color: categoryScale(key), label, key })
    }
    if (relationScale) {
      const seen = new Map<string, string>()
      for (const one of edgeList) if (!seen.has(one.relation)) seen.set(one.relation, one.label)
      for (const [slug, label] of seen)
        items.push({ color: relationScale(slug), label, line: true })
    }
    return items
  }, [nodeList, edgeList, communities.ready, nodeCategory, categoryScale, relationScale])
  const legendMatch = useMemo(() => {
    if (!legendActive) return null
    return new Set(
      nodeList.filter((one) => nodeCategory(one).key === legendActive).map((one) => one.id),
    )
  }, [legendActive, nodeList, nodeCategory])

  const { nodes, links } = useMemo(() => {
    const maxDegree = Math.max(1, ...nodeList.map((one) => one.degree))
    const visible = new Set(nodeList.map((one) => one.id))
    return {
      nodes: nodeList.map((one): CanvasNode => {
        const hidden = one.degree - (shown.get(one.id) ?? 0)
        return {
          id: one.id,
          label: one.label,
          sublabel: one.type_label,
          card: [
            one.label,
            `${one.type_label}${one.key ? ` · ${one.key}` : ''}`,
            `관계 ${one.degree}개${hidden > 0 ? ` · 화면에 없는 것 ${hidden}` : ''}`,
            '클릭: 선택 · 더블클릭: 여기를 중심으로',
          ],
          color: nodeColorOf(one),
          radius: 4 + Math.sqrt(one.degree / maxDegree) * 6,
          shape: 'circle',
          ring: one.id === explored?.focus ? FOCUS_RING : null,
          badge: hidden > 0 ? `+${hidden}` : null,
          near: explored?.origin.get(one.id) ?? null,
          hull: communities.ready ? communities.keyOf(one.id) : null,
          hullColor: communities.ready ? communities.colorOf(one.id) : undefined,
        }
      }),
      links: edgeList
        .filter((one) => visible.has(one.src) && visible.has(one.dst))
        .map((one): CanvasLink => ({
          id: one.id,
          source: one.src,
          target: one.dst,
          label: one.label,
          // 유효 기간이 든 선이면 hover 에 기간도(ADR 0039).
          tooltip: edgeTooltip(one),
          directed: one.directed,
          width: 1,
          color: relationScale ? relationScale(one.relation) : undefined,
        })),
    }
  }, [
    nodeList,
    edgeList,
    shown,
    communities,
    nodeColorOf,
    relationScale,
    explored?.focus,
    explored?.origin,
  ])

  // 정적 그리기의 고른 노드 — 열 배열에서 노드 하나를 탐색 그림의 모양으로(상세 판이 같은 것을 쓴다).
  const wholePicked = useMemo<GraphNode | null>(() => {
    const at = wholeIndexOf(selected)
    if (at === null || !prepared || !whole) return null
    const type = whole.types[prepared.type[at]]
    return {
      id: prepared.ids[at],
      label: prepared.labels[at],
      key: null,
      type_slug: type?.slug ?? '',
      type_label: type?.label ?? '',
      status: '',
      owner_workspace_slug: null,
      degree: prepared.degree[at],
      truncated: false,
    }
  }, [selected, prepared, whole, wholeIndexOf])
  /** 시작점 — 정적 그리기면 통째 그림의 씨앗, 아니면 탐색 그림의 씨앗. */
  const startId = wholeOn ? (whole?.focus ?? null) : (explored?.focus ?? null)
  const picked = wholeOn ? wholePicked : selected ? (explored?.nodes.get(selected) ?? null) : null
  // 정적 그리기에는 「화면에 없는 것」 이 없다 — 단계 안의 것은 전부 그려져 있다.
  const pickedHidden = picked && !wholeOn ? picked.degree - (shown.get(picked.id) ?? 0) : 0

  // 정적 그리기의 찾기 — 이름의 일부. 맞는 노드는 그림이 크게 그리고, Enter 로 차례로 찾아간다.
  const wholeMatches = useMemo(() => {
    const needle = findText.trim().toLowerCase()
    if (!needle || !prepared) return null
    const out = new Set<number>()
    prepared.labels.forEach((label, at) => {
      if (label.toLowerCase().includes(needle)) out.add(at)
    })
    return out
  }, [findText, prepared])
  const matchCursor = useRef(0)
  useEffect(() => {
    matchCursor.current = 0
  }, [wholeMatches])
  const wholeFocus = useMemo(() => {
    const at = centerOn ? wholeIndexOf(centerOn.id) : null
    return at === null || !centerOn ? null : { index: at, nonce: centerOn.nonce }
  }, [centerOn, wholeIndexOf])

  /** 목록에서 선택 — 선택하고 카메라도 옮긴다. 캔버스 클릭과 달리 어디 있는지 모르니까. */
  const selectAndGo = useCallback((id: string) => {
    setSelected(id)
    setCenterOn((current) => ({ id, nonce: (current?.nonce ?? 0) + 1 }))
  }, [])

  const hostShortcuts = useMemo(
    () => [
      { keys: 'Enter', what: '고른 노드에서 확장' },
      { keys: 'Shift+Enter', what: '고른 노드를 중심으로' },
      { keys: '/', what: '그림 안에서 검색' },
      { keys: 'R', what: '새로고침' },
    ],
    [],
  )
  useShortcuts(
    useMemo(
      () => ({
        Enter: () => {
          if (!wholeOn && picked && pickedHidden > 0 && !loading) void expand(picked.id)
        },
        'shift+Enter': () => {
          if (picked && picked.id !== explored?.focus) pickFocus(picked.id)
        },
        '/': (event) => {
          event.preventDefault()
          findRef.current?.focus()
        },
        r: () => {
          if (seed) setReloadTick((value) => value + 1)
        },
        R: () => {
          if (seed) setReloadTick((value) => value + 1)
        },
      }),
      // expand·pickFocus 는 매 렌더 새 함수라 그대로 적는다 — 빼면 옛 필터로 펼친다.
      // eslint-disable-next-line react-hooks/exhaustive-deps
      [picked, pickedHidden, loading, explored?.focus, seed, expand, pickFocus, wholeOn],
    ),
    Boolean(seed),
  )

  const toggle = (set: Set<string>, value: string, update: (next: Set<string>) => void) => {
    const next = new Set(set)
    if (next.has(value)) next.delete(value)
    else next.add(value)
    update(next)
  }

  return (
    <div className="grid min-h-0 flex-1 gap-4 lg:grid-cols-[260px_1fr_280px]">
      {/* 왼쪽 — 시작점과 상한. **스크롤은 이 판 하나에** — 안의 목록마다 따로 두면 스크롤
          안의 스크롤이 되어 어디를 굴려야 하는지 모른다. */}
      <aside className="min-h-0 space-y-4 overflow-y-auto text-sm lg:pr-1">
        <SeedPanel
          seed={seed}
          current={explored?.focus ? (explored.nodes.get(explored.focus) ?? null) : null}
          types={types}
          typeLabel={typeLabel}
          onPick={(id) => pickFocus(id)}
          onDrawTypes={(slugs) => onSeed({ kind: 'type', slugs, offset: 0 })}
          onClear={() => onSeed(null)}
        />

        {/* **정적 그리기** — 일부가 아니라 전부를 한 그림에(ADR 0045). 켜면 「노드당 이웃」 ·
            「그림에 세울 노드」 가 뜻을 잃으므로 감추고, 대신 배치를 고른다. */}
        <div className="space-y-2 rounded-md border p-2">
          <label className="flex cursor-pointer items-center gap-2">
            <input
              type="checkbox"
              className="size-3.5"
              checked={wholeWanted}
              disabled={seed?.kind === 'path'}
              onChange={(event) => onControls({ whole: event.target.checked })}
            />
            <span className="font-medium">정적 그리기</span>
          </label>
          {seed?.kind === 'path' ? (
            <p className="text-muted-foreground text-xs">
              연결 경로에는 쓰지 않습니다 — 경로 자체가 그림입니다. 「경로 해제」 뒤에 켭니다.
            </p>
          ) : wholeWanted ? (
            <>
              <p className="text-muted-foreground text-xs">
                노드마다 자르지 않고 {seed?.kind === 'type' ? '선택한 타입 전부에서' : '시작점에서'}{' '}
                단계 안을 <b>통째로</b> 받아 한 번 배치해 그립니다.{' '}
                {whole
                  ? `노드 ${whole.max_nodes.toLocaleString()} · 선 ${whole.max_edges.toLocaleString()}개를`
                  : '상한을'}{' '}
                넘으면 그리지 않고 수를 알려 드립니다.
              </p>
              <div className="space-y-1">
                <span className="text-muted-foreground text-xs">배치</span>
                <div role="radiogroup" aria-label="배치" className="grid grid-cols-2 gap-1">
                  {(
                    [
                      ['cluster', '무리', '이어진 것끼리 모입니다 — 무리가 보입니다'],
                      ['rings', '단계', '시작점을 가운데에 두고 단계마다 동심원으로 놓습니다'],
                    ] as const
                  ).map(([key, label, hint]) => {
                    const off = key === 'rings' && seed?.kind === 'type'
                    const on = arrange === key
                    return (
                      <button
                        key={key}
                        type="button"
                        role="radio"
                        aria-checked={on}
                        disabled={off}
                        title={off ? '타입 전부에는 출발점이 없어 단계 배치를 쓰지 않습니다' : hint}
                        className={`rounded border px-2 py-1 text-xs disabled:cursor-not-allowed disabled:opacity-50 ${
                          on ? 'bg-foreground text-background border-foreground' : 'hover:bg-muted'
                        }`}
                        onClick={() => onControls({ layout: key })}
                      >
                        {label}
                      </button>
                    )
                  })}
                </div>
                {seed?.kind === 'type' && (
                  <p className="text-muted-foreground text-xs">
                    타입 전부에는 출발점이 없어 「단계」 배치를 쓰지 않습니다.
                  </p>
                )}
              </div>
            </>
          ) : (
            <p className="text-muted-foreground text-xs">
              켜면 일부만이 아니라 전부를 한 그림에 그립니다 — 구조를 한눈에 볼 때.
            </p>
          )}
          {/* 씨앗 없이 전체 — 상한을 넘는 규모는 서버가 미리 놓아 둔 지도로 본다(ADR 0046). */}
          {!seed && (
            <div className="space-y-1 border-t pt-2">
              <Button
                size="sm"
                variant="outline"
                className="w-full"
                onClick={() => onControls({ map: true, at: '', zoom: null, mapTypes: new Set() })}
              >
                <MapIcon className="mr-1 size-3.5" />
                전체 지도
              </Button>
              <p className="text-muted-foreground text-xs">
                시작점 없이 전부를 — 서버가 미리 놓아 둔 지도입니다. 멀리서는 밀도, 확대하면 기록
                하나하나가 점으로 보입니다.
              </p>
            </div>
          )}
        </div>

        <div className="grid grid-cols-2 gap-2">
          <label className={wholeOn ? 'col-span-2 space-y-1' : 'space-y-1'}>
            <span className="text-muted-foreground text-xs">단계</span>
            <Select
              value={String(wholeOn ? depth : Math.max(1, depth))}
              onValueChange={(value) => setDepth(Number(value))}
            >
              <SelectTrigger size="sm">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {/* 0단계는 정적 그리기의 「선택한 타입만」 — 탐색의 타입 전부와 같은 그림이다. */}
                {(wholeOn && seed?.kind === 'type' ? [0, ...DEPTHS] : DEPTHS).map((one) => (
                  <SelectItem key={one} value={String(one)}>
                    {one === 0 ? '0단계 (선택한 타입만)' : `${one}단계`}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </label>
          {!wholeOn && (
            <>
              <label className="space-y-1">
                <span className="text-muted-foreground text-xs">노드당 이웃</span>
                <Select value={String(fanout)} onValueChange={(value) => setFanout(Number(value))}>
                  <SelectTrigger size="sm">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {FANOUTS.map((one) => (
                      <SelectItem key={one} value={String(one)}>
                        {one}개까지
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </label>
              <label className="col-span-2 space-y-1">
                <span className="text-muted-foreground text-xs">방향</span>
                <Select
                  value={direction}
                  onValueChange={(value) => onControls({ direction: value as NeighborDirection })}
                >
                  <SelectTrigger size="sm" aria-label="방향">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {DIRECTIONS.map((one) => (
                      <SelectItem key={one.value} value={one.value}>
                        {one.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </label>
              <label className="col-span-2 space-y-1">
                <span className="text-muted-foreground text-xs">그림에 세울 노드</span>
                <Select
                  value={String(nodeLimit)}
                  onValueChange={(value) => setNodeLimit(Number(value))}
                >
                  <SelectTrigger size="sm">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {NODE_LIMITS.map((one) => (
                      <SelectItem key={one} value={String(one)}>
                        {one === NODE_LIMITS[NODE_LIMITS.length - 1]
                          ? `전부 (${one.toLocaleString()}개까지)`
                          : `${one.toLocaleString()}개까지`}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                {/* **많이 고르면 느려진다는 말을 미리 한다.** 느려진 뒤에 알게 되면 사람은
                    그것을 고장으로 읽고, 다음부터 이 화면을 안 연다. */}
                {nodeLimit > NODE_LIMITS[1] && (
                  <span className="text-muted-foreground block text-xs">
                    수천 개를 한 그림에 두면 배치가 느려집니다 — 1만 개가 넘으면 자리 잡는 데 수십
                    초가 걸릴 수 있습니다. 구조를 한눈에 보려면 「정적 그리기」 가 빠릅니다.
                  </span>
                )}
              </label>
            </>
          )}
        </div>

        {/* **기준일** — 그날 유효한 관계만 그린다(ADR 0039, 비우면 오늘). 지난 구성과 지금 구성을
            한 그림에 섞으면 둘 다 아니다. */}
        <AsOfPicker
          id="graph-as-of"
          value={asOf}
          onChange={(next) => onControls({ asOf: next })}
          className="flex-wrap"
        />

        <FilterList
          title="관계 종류"
          options={relationTypes.filter((one) => one.is_active)}
          picked={relationFilter}
          onToggle={(slug) => toggle(relationFilter, slug, setRelationFilter)}
          onClear={() => setRelationFilter(new Set())}
        />
        <FilterList
          title="이웃 타입"
          options={types.filter((one) => one.is_active)}
          picked={typeFilter}
          onToggle={(slug) => toggle(typeFilter, slug, setTypeFilter)}
          onClear={() => setTypeFilter(new Set())}
          swatch={typeColor}
        />

        <label className="hover:bg-muted flex cursor-pointer items-center gap-2 rounded px-1 py-0.5">
          <input
            type="checkbox"
            className="size-3.5"
            checked={hideIsolated}
            onChange={(event) => onControls({ hideIsolated: event.target.checked })}
          />
          <span>
            관계 없는 것 숨기기
            {(wholeOn ? (hideIsolated ? wholeIsolated : 0) : isolatedCount) > 0 && (
              <span className="text-muted-foreground ml-1 text-xs">
                ({(wholeOn ? wholeIsolated : isolatedCount).toLocaleString()}개 숨김)
              </span>
            )}
          </span>
        </label>

        {/* 정적 그리기는 타입 색 하나다 — 노드 20만 개의 부서 · 상태를 함께 실으면 응답이 그만큼 커진다. */}
        {!wholeOn && (
          <label className="space-y-1">
            <span className="text-muted-foreground text-xs">색</span>
            <Select value={colorBy} onValueChange={(value) => setColorBy(value as ColorBy)}>
              <SelectTrigger size="sm">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="type">타입별</SelectItem>
                {/* **타입이 백 개면 타입별 범례는 백 줄이다.** 묶음별로 보면 열 줄로 읽히고,
                  색의 뜻도 그것이다(어느 영역의 것인가). */}
                <SelectItem value="group">묶음별</SelectItem>
                <SelectItem value="workspace">부서별</SelectItem>
                <SelectItem value="status">상태별</SelectItem>
                <SelectItem value="community">
                  무리별
                  {nodeList.length < COMMUNITY_MIN_NODES
                    ? ` (노드 ${COMMUNITY_MIN_NODES}개부터)`
                    : ''}
                </SelectItem>
              </SelectContent>
            </Select>
          </label>
        )}
      </aside>

      {/* 가운데 — 그림. 남은 높이를 전부 쓴다. */}
      <div className="flex min-h-0 flex-col gap-2">
        {wholeOn
          ? wholeError && <ErrorNotice error={wholeError} />
          : error && <ErrorNotice error={error} />}
        {seed && (
          <div className="flex items-center gap-2">
            <div className="relative flex-1">
              <Search className="text-muted-foreground absolute top-2 left-2 size-4" />
              <Input
                ref={findRef}
                value={findText}
                onChange={(event) => setFindText(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === 'Escape') {
                    setFindText('')
                    event.currentTarget.blur()
                  }
                  // 정적 그리기 — Enter 로 맞는 노드를 차례로 찾아간다(20만 개에서 눈으로는 못 찾는다).
                  if (event.key === 'Enter' && wholeOn && prepared && wholeMatches?.size) {
                    const list = [...wholeMatches]
                    const at = list[matchCursor.current % list.length]
                    matchCursor.current += 1
                    selectAndGo(prepared.ids[at])
                  }
                }}
                placeholder={
                  wholeOn
                    ? '이름으로 찾기 (/) — Enter 로 차례로 찾아가기'
                    : '그림 안에서 검색 (/) — 맞는 노드만 또렷하게'
                }
                className="pl-8"
                disabled={wholeOn ? !prepared : nodeList.length < 2}
              />
              {(wholeOn ? wholeMatches : matchIds) && (
                <span className="text-muted-foreground absolute top-2 right-2 text-xs">
                  {(wholeOn ? wholeMatches?.size : matchIds?.size)?.toLocaleString()}개
                </span>
              )}
            </div>
            <Button
              size="icon-sm"
              variant="outline"
              aria-label="새로고침"
              title="같은 씨앗을 다시 읽기 (R)"
              disabled={loading || wholeLoading}
              onClick={() => setReloadTick((value) => value + 1)}
            >
              <RotateCw className={`size-3.5 ${loading ? 'animate-spin' : ''}`} />
            </Button>
          </div>
        )}
        {!seed ? (
          <EmptyState
            title="시작점을 선택하세요"
            hint="왼쪽에서 이름으로 객체를 찾거나, 타입에서 탐색해 선택하거나, 한 타입의 인스턴스를 전부 그립니다. 전부를 한 번에 보려면 왼쪽 「정적 그리기」 칸의 「전체 지도」 — 서버가 미리 놓아 둔 지도입니다. 타입 사이의 모양은 「구조」 에서 봅니다."
          />
        ) : wholeOn ? (
          wholeError ? null : !whole ? (
            <div className="flex min-h-[420px] flex-1 items-center justify-center rounded-md border">
              <p className="text-muted-foreground flex items-center gap-2 text-sm" role="status">
                <Loader2 className="size-4 animate-spin" />
                통째 그림을 불러오는 중 — 노드가 많으면 몇 초 걸립니다
              </p>
            </div>
          ) : whole.over ? (
            <WholeRefusal
              over={whole.over}
              depth={depth}
              seedTypes={whole.seed_types}
              onLessDepth={
                depth > (seed.kind === 'type' ? 0 : 1)
                  ? () => onControls({ depth: depth - 1 })
                  : undefined
              }
              onExclude={(slug) => {
                // 「이웃 타입」 은 고른 것만 싣는 거르기다 — 빼려면 나머지를 고른다.
                const base =
                  typeFilter.size > 0
                    ? [...typeFilter]
                    : types.filter((one) => one.is_active).map((one) => one.slug)
                onControls({ types: new Set(base.filter((one) => one !== slug)) })
              }}
              onOff={() => onControls({ whole: false })}
              onMap={() =>
                onControls({
                  map: true,
                  // 거절된 범위의 타입만 켠다 — 지도가 기록 타입이 아닌 것은 버린다.
                  mapTypes: new Set(whole.over?.types.map((one) => one.slug) ?? []),
                  at: seed.kind === 'focus' ? seed.id : '',
                  zoom: null,
                })
              }
            />
          ) : prepared ? (
            <Suspense
              fallback={
                <div className="flex min-h-[420px] flex-1 items-center justify-center rounded-md border">
                  <Loader2 className="text-muted-foreground size-5 animate-spin" />
                </div>
              }
            >
              <WholeView
                whole={whole}
                prepared={prepared}
                arrange={arrange}
                typeColor={typeColor}
                selected={wholeIndexOf(selected)}
                onSelect={(at) => setSelected(at === null ? null : prepared.ids[at])}
                onOpen={(at) => pickFocus(prepared.ids[at])}
                focusOn={wholeFocus}
                matches={wholeMatches}
                clump={clump}
                hideIsolated={hideIsolated}
                wide={wide}
                onToggleWide={onToggleWide}
              />
            </Suspense>
          ) : null
        ) : (
          <GraphCanvas
            nodes={nodes}
            links={links}
            wide={wide}
            onToggleWide={onToggleWide}
            selectedId={selected}
            matchIds={matchIds ?? legendMatch}
            legend={legend}
            legendActive={legendActive}
            onLegendClick={(key) => setLegendActive((current) => (current === key ? null : key))}
            onNodeClick={setSelected}
            onNodeDoubleClick={(id) => pickFocus(id)}
            onBackgroundClick={() => setSelected(null)}
            onEscape={() => setSelected(null)}
            centerOn={centerOn}
            hostShortcuts={hostShortcuts}
            exportName="탐색"
            overlay={
              <>
                {loading && (
                  <div className="absolute inset-0 flex items-center justify-center">
                    <Loader2 className="text-muted-foreground size-5 animate-spin" />
                  </div>
                )}
                {/* **확장 결과를 그림 위에 말한다.** 새 노드가 화면 밖에 놓이면 「아무 일도
                    안 일어났다」 로 읽힌다 — 늘어난 수와 볼 방법을 함께 적는다. 옆 판이 아니라
                    여기 얹는 이유: 판의 높이가 바뀌면 캔버스가 크기를 다시 재고, 그때 배치는
                    그대로인데 **배율과 위치가 흔들린다.** */}
                {added > 0 && !loading && (
                  <div className="absolute inset-x-0 top-3 flex justify-center">
                    <p className="rounded-md border border-emerald-500/40 bg-emerald-500/10 px-2 py-1 text-xs shadow-sm">
                      <b>{added}개</b> 추가됨(초록 링). 안 보이면 <b>「화면 맞춤」</b>(<kbd>F</kbd>)
                    </p>
                  </div>
                )}
                {explored?.path && seed?.kind === 'path' && !loading && (
                  <PathNotice
                    path={explored.path}
                    filtered={relationFilter.size + typeFilter.size > 0}
                    onClear={() => onSeed({ kind: 'focus', id: seed.from })}
                  />
                )}
                {explored && nodeList.length === 1 && !loading && (
                  <div className="text-muted-foreground absolute inset-x-0 top-3 text-center text-xs">
                    연결된 관계가 없습니다
                    {relationFilter.size + typeFilter.size > 0 ? ' — 필터를 넓혀 보세요.' : '.'}
                  </div>
                )}
                {explored && (
                  <div className="text-muted-foreground bg-background/80 absolute bottom-2 left-2 flex items-center gap-2 rounded px-2 py-1 text-xs">
                    <span>
                      {explored.page
                        ? `${explored.page.total.toLocaleString()}개 중 ${explored.page.offset + 1}–${(
                            explored.page.offset + explored.page.shown
                          ).toLocaleString()} · 노드 ${nodeList.length}`
                        : `노드 ${nodeList.length}`}
                      {' · '}관계 {edgeList.length}
                      {communities.ready ? ` · 무리 ${communities.count}` : ''}
                    </span>
                    {explored.page &&
                      explored.page.total > explored.page.limit &&
                      seed?.kind === 'type' && (
                        <span className="flex items-center gap-0.5">
                          <Button
                            size="icon-xs"
                            variant="ghost"
                            aria-label="앞 쪽"
                            disabled={loading || explored.page.offset === 0}
                            onClick={() =>
                              onSeed({
                                ...seed,
                                offset: Math.max(0, explored.page!.offset - explored.page!.limit),
                              })
                            }
                          >
                            <ChevronLeft className="size-3.5" />
                          </Button>
                          <Button
                            size="icon-xs"
                            variant="ghost"
                            aria-label="다음 쪽"
                            disabled={
                              loading ||
                              explored.page.offset + explored.page.limit >= explored.page.total
                            }
                            onClick={() =>
                              onSeed({
                                ...seed,
                                offset: explored.page!.offset + explored.page!.limit,
                              })
                            }
                          >
                            <ChevronRight className="size-3.5" />
                          </Button>
                        </span>
                      )}
                    {explored.truncated && (
                      <span className="text-amber-600 dark:text-amber-400">
                        · 일부만 실었습니다 — 「+N」 이 붙은 노드에서 더 펼칩니다
                      </span>
                    )}
                    {/* 기록은 그림에 안 싣는다 — 인기 모델은 10만 건이 가리킨다. 수와 목록 고리로. */}
                    {explored.focus &&
                      explored.logCounts.map((one) => (
                        <Link
                          key={`${one.type_slug}.${one.key}`}
                          to={`/o/${one.type_slug}?${new URLSearchParams({
                            [`f.${one.key}.eq`]: explored.focus ?? '',
                          })}`}
                          className="underline-offset-2 hover:underline"
                        >
                          · 가리키는 기록 {one.type_label} {one.count.toLocaleString()}건
                        </Link>
                      ))}
                  </div>
                )}
              </>
            }
          />
        )}
      </div>

      {/* 오른쪽 — 고른 노드 */}
      <aside className="min-h-0 overflow-y-auto text-sm lg:pr-1">
        {picked ? (
          <NodeDetail
            // 노드마다 새로 — 다시 쓰면 B 의 이름 아래 A 의 속성 · 관계가 응답이 올 때까지(오류면 계속) 남는다.
            key={picked.id}
            node={picked}
            hidden={pickedHidden}
            isFocus={picked.id === startId}
            loading={loading}
            expandable={!wholeOn}
            inGraph={(id) =>
              wholeOn ? Boolean(prepared?.index.has(id)) : Boolean(explored?.nodes.has(id))
            }
            color={typeColor(picked.type_slug)}
            typeLabel={typeLabel.get(picked.type_slug) ?? picked.type_label}
            onExpand={() => {
              setAdded(0)
              void expand(picked.id)
            }}
            onFocus={() => pickFocus(picked.id)}
            onPathTo={
              startId && picked.id !== startId
                ? () => onSeed({ kind: 'path', from: startId, to: picked.id })
                : undefined
            }
            onPathFind={(target) => onSeed({ kind: 'path', from: picked.id, to: target })}
            onSelect={selectAndGo}
            onClose={() => setSelected(null)}
          />
        ) : wholeOn ? (
          <div className="text-muted-foreground rounded-md border border-dashed p-3">
            노드를 클릭하면 상세가 나옵니다. 더블클릭은 「여기를 중심으로」. 정적 그리기에는 「+N」
            이 없습니다 — 단계 안의 것은 전부 그려져 있습니다. 범례의 타입을 클릭하면 그 타입만 크게
            보입니다.
          </div>
        ) : (
          <div className="text-muted-foreground rounded-md border border-dashed p-3">
            노드를 클릭하면 상세와 「여기서 확장」 가 나옵니다. 더블클릭은 「여기를 중심으로」. 주황
            링이 시작점, 「+N」 은 화면에 안 실린 관계의 수입니다.
          </div>
        )}
        {wholeOn && whole && !whole.over && (
          <p className="text-muted-foreground mt-3 text-xs">
            노드마다 자르지 않았습니다 — 노드 {whole.max_nodes.toLocaleString()} · 선{' '}
            {whole.max_edges.toLocaleString()}개를 넘으면 그리지 않고 수를 알립니다. 상한은 서버가
            정합니다.
          </p>
        )}
        {explored?.path && (
          <p className="text-muted-foreground mt-3 text-xs">
            연결 경로는 노드마다 자르지 않고 탐색합니다 — {explored.path.maxDepth}단계까지, 들른
            노드 수와 노드당 관계 수에만 상한이 있습니다. 기록을 거치는 경로는 탐색하지 않습니다.
          </p>
        )}
        {explored && !explored.path && (
          <p className="text-muted-foreground mt-3 text-xs">
            {explored.limits.depth !== undefined
              ? `한 번에 ${explored.limits.depth}단계 · 노드당 이웃 ${explored.limits.fanout}개 · `
              : '한 쪽에 '}
            노드 {explored.limits.node_limit}개까지. 상한은 서버가 정합니다.
          </p>
        )}
      </aside>
    </div>
  )
}

// --- 고른 노드 -----------------------------------------------------------------

/** 길 찾기의 답을 그림 위에 — **못 찾은 것과 찾다가 멈춘 것을 가른다.** */
function PathNotice({
  path,
  filtered,
  onClear,
}: {
  path: PathInfo
  filtered: boolean
  onClear: () => void
}) {
  return (
    <div className="bg-background/90 absolute inset-x-0 top-3 mx-auto flex w-fit max-w-[90%] items-center gap-2 rounded border px-3 py-1.5 text-xs shadow-sm">
      <Route className="size-3.5 shrink-0" />
      {path.found ? (
        <span>
          가장 짧은 연결 경로 <b>{path.length}단계</b>
          {path.count > 1 ? ` · ${path.count}개` : ''}
        </span>
      ) : path.truncated ? (
        <span className="text-amber-600 dark:text-amber-400">
          탐색 중 상한에 도달했습니다 — 경로가 없다는 뜻이 아닙니다. 관계 · 타입 필터로 범위를 좁혀
          다시 탐색하세요.
        </span>
      ) : (
        <span>
          {path.maxDepth}단계 안에 연결 경로가 없습니다
          {filtered ? ' — 관계 · 타입 필터를 넓혀 보세요.' : '.'}
        </span>
      )}
      {path.found && path.truncated && (
        <span className="text-amber-600 dark:text-amber-400">
          · 상한에 도달해 더 짧은 경로를 놓쳤을 수 있습니다
        </span>
      )}
      <Button size="xs" variant="ghost" onClick={onClear}>
        경로 해제
      </Button>
    </div>
  )
}

/** 길의 상대를 고른다 — 이름 · 식별자로 찾고 누르면 그 사이의 길을 그린다. */
function PathFinder({ exclude, onPick }: { exclude: string; onPick: (id: string) => void }) {
  const [text, setText] = useState('')
  const [hits, setHits] = useState<SearchHit[]>([])
  const [error, setError] = useState<Error | null>(null)
  useEffect(() => {
    const wanted = text.trim()
    if (wanted.length < SEARCH_MIN) {
      setHits([])
      return
    }
    let cancelled = false
    const timer = window.setTimeout(() => {
      graphApi
        .search(wanted)
        .then((found) => {
          if (!cancelled) setHits(found.filter((one) => one.id !== exclude).slice(0, 8))
        })
        .catch((caught: unknown) => {
          if (!cancelled) setError(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
        })
    }, 250)
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [text, exclude])
  return (
    <div className="space-y-1.5 rounded-md border border-dashed p-2">
      <Input
        autoFocus
        value={text}
        onChange={(event) => setText(event.target.value)}
        placeholder="상대 객체 — 이름 · 식별자로 검색"
        aria-label="연결 경로의 상대 검색"
        className="h-8 text-xs"
      />
      {text.trim() && text.trim().length < SEARCH_MIN && (
        <p className="text-muted-foreground text-xs">{SEARCH_MIN}글자 이상 입력하면 검색합니다.</p>
      )}
      {error && <ErrorNotice error={error} />}
      {hits.length > 0 && (
        <ul className="space-y-0.5">
          {hits.map((one) => (
            <li key={one.id}>
              <button
                type="button"
                className="hover:bg-muted w-full truncate rounded px-1.5 py-1 text-left text-xs"
                onClick={() => onPick(one.id)}
              >
                {one.label}
                <span className="text-muted-foreground">
                  {' '}
                  · {one.type_label}
                  {one.key ? ` · ${one.key}` : ''}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

interface NodeDetailProps {
  node: GraphNode
  /** 화면에 안 실린 관계의 수. */
  hidden: number
  isFocus: boolean
  loading: boolean
  /** 「여기서 확장」 이 뜻이 있나 — 정적 그리기는 이미 전부라 없다. */
  expandable?: boolean
  inGraph: (id: string) => boolean
  color: string
  typeLabel: string
  onExpand: () => void
  onFocus: () => void
  /** 시작점에서 이 노드까지의 길 — 시작점이 따로 있을 때만. */
  onPathTo?: () => void
  /** 이 노드에서 고른 객체까지의 길. */
  onPathFind: (target: string) => void
  onSelect: (id: string) => void
  onClose: () => void
  /** 「여기를 중심으로」 단추의 말 — 지도에서는 「여기서 정적 그리기」. */
  focusLabel?: string
  /** 선 수 줄을 감춘다 — 지도에는 「그림 안의 선」 이 없다. */
  hideDegree?: boolean
}

/** 상세에서 보여 줄 속성 수 — 전부는 상세 화면이 있다. */
const DETAIL_PROPERTIES = 6

/**
 * 고른 노드의 요약 — **그래프를 떠나지 않고 「이게 뭐지」 에 답한다.**
 *
 * 속성 몇 개와 관계를 종류별로 묶어 보여 준다. 관계 목록의 한 줄은 그림에 있으면
 * 그 노드를 고르고(선택), 없으면 「확장」 로 안내한다 — 목록과 그림이 같은 것을
 * 가리켜야 사람이 둘을 오가며 읽는다.
 */
function NodeDetail({
  node,
  hidden,
  isFocus,
  loading,
  expandable = true,
  inGraph,
  color,
  typeLabel,
  onExpand,
  onFocus,
  onPathTo,
  onPathFind,
  onSelect,
  onClose,
  focusLabel = '여기를 중심으로',
  hideDegree = false,
}: NodeDetailProps) {
  const [finding, setFinding] = useState(false)
  const profile = useResource(
    () => objectApi.profile(node.type_slug, node.id),
    [node.type_slug, node.id],
  )

  const properties = useMemo(() => {
    const data = profile.data
    if (!data) return []
    return data.properties_schema
      .filter((def) => !isDetached(def.data_type))
      .map((def) => ({
        key: def.key,
        label: def.label,
        text: propertyText(def, data.object.properties[def.key], refNames(data.object)),
      }))
      .filter((one) => one.text !== '—')
      .slice(0, DETAIL_PROPERTIES)
  }, [profile.data])

  // 관계 — 종류(방향에 맞는 말)별로 묶고, 방향을 함께 적는다. 「속함」 과 「포함」 이
  // 같은 관계의 두 얼굴이라는 것을 말로 보여 주는 자리다.
  const related = useMemo(() => {
    const groups = new Map<string, { label: string; outgoing: boolean; rows: RelatedObject[] }>()
    for (const one of profile.data?.related ?? []) {
      const key = `${one.outgoing ? 'out' : 'in'}:${one.label}`
      if (!groups.has(key)) groups.set(key, { label: one.label, outgoing: one.outgoing, rows: [] })
      groups.get(key)!.rows.push(one)
    }
    return [...groups.values()]
  }, [profile.data])

  return (
    <div className="space-y-3 rounded-md border p-3">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <span
              className="inline-block size-3 shrink-0 rounded-full"
              style={{ background: color }}
            />
            <span className="truncate font-medium">
              {node.label || profile.data?.object.label || '…'}
            </span>
          </div>
          <p className="text-muted-foreground mt-0.5 text-xs">
            {typeLabel}
            {node.key ? ` · ${node.key}` : ''}
          </p>
        </div>
        <Button size="icon-sm" variant="ghost" onClick={onClose} aria-label="닫기">
          <X className="size-4" />
        </Button>
      </div>

      <div className="flex flex-wrap gap-2">
        {expandable && (
          <Button
            size="sm"
            variant={hidden > 0 ? 'default' : 'outline'}
            disabled={loading || hidden === 0}
            onClick={onExpand}
          >
            여기서 확장{hidden > 0 ? ` (+${hidden})` : ''}
          </Button>
        )}
        <Button size="sm" variant="outline" disabled={isFocus} onClick={onFocus}>
          <Crosshair className="mr-1 size-3.5" />
          {focusLabel}
        </Button>
        <Button asChild size="sm" variant="outline">
          <Link to={`/o/${node.type_slug}/${node.id}`}>
            <ExternalLink className="mr-1 size-3.5" />
            상세 보기
          </Link>
        </Button>
        {onPathTo && (
          <Button size="sm" variant="outline" disabled={loading} onClick={onPathTo}>
            <Route className="mr-1 size-3.5" />
            시작점부터 연결 경로
          </Button>
        )}
        <Button
          size="sm"
          variant={finding ? 'secondary' : 'outline'}
          onClick={() => setFinding((on) => !on)}
        >
          <Route className="mr-1 size-3.5" />
          연결 경로
        </Button>
      </div>
      {finding && <PathFinder exclude={node.id} onPick={onPathFind} />}

      {profile.error && <ErrorNotice error={profile.error} />}
      {profile.data?.object.description && (
        <p className="text-muted-foreground line-clamp-3 text-xs">
          {profile.data.object.description}
        </p>
      )}
      {properties.length > 0 && (
        <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
          {properties.map((one) => (
            <Fragment key={one.key}>
              <dt className="text-muted-foreground whitespace-nowrap">{one.label}</dt>
              <dd className="truncate" title={one.text}>
                {one.text}
              </dd>
            </Fragment>
          ))}
        </dl>
      )}

      <div className="space-y-1.5">
        <p className={hideDegree ? 'hidden' : 'text-muted-foreground text-xs'}>
          {expandable ? `관계 ${node.degree}개` : `그림 안의 선 ${node.degree.toLocaleString()}개`}
          {hidden > 0 && (
            <>
              {' '}
              · <Badge variant="secondary">화면에 없는 것 {hidden}</Badge>
            </>
          )}
        </p>
        {related.map(({ label, outgoing, rows }) => (
          <div key={`${outgoing}:${label}`}>
            <p className="text-xs font-medium">
              {label} <span className="text-muted-foreground font-normal">{rows.length}</span>
              <span className="text-muted-foreground ml-1 text-[10px] font-normal">
                {outgoing ? '(이 객체 → 대상)' : '(대상 → 이 객체)'}
              </span>
            </p>
            <ul className="mt-0.5 space-y-0.5">
              {rows.map((one) => {
                const here = inGraph(one.object_id)
                return (
                  <li key={one.relation_id}>
                    <button
                      type="button"
                      className="hover:bg-muted flex w-full items-baseline justify-between gap-2 rounded px-1.5 py-0.5 text-left text-xs disabled:cursor-default disabled:opacity-60"
                      title={
                        here
                          ? one.evidence_note || '그림에서 선택'
                          : expandable
                            ? '그림에 없습니다 — 「여기서 확장」 로 불러옵니다'
                            : '그림에 없습니다 — 단계 · 필터 밖입니다'
                      }
                      disabled={!here}
                      onClick={() => onSelect(one.object_id)}
                    >
                      <span className="truncate">{one.object_label}</span>
                      <span className="text-muted-foreground shrink-0">
                        {one.object_type_label}
                        {!here && ' · 화면 밖'}
                      </span>
                    </button>
                  </li>
                )
              })}
            </ul>
          </div>
        ))}
      </div>
    </div>
  )
}

// --- 부품 -----------------------------------------------------------------------

interface SeedPanelProps {
  seed: Seed | null
  current: GraphNode | null
  types: { slug: string; label: string; is_active: boolean; object_count: number }[]
  typeLabel: Map<string, string>
  onPick: (id: string) => void
  onDrawTypes: (slugs: string[]) => void
  onClear: () => void
}

/**
 * 씨앗 선택 — **세 길.**
 *
 *   치는 것    이름의 일부를 알 때(타입을 가리지 않는다)
 *   훑는 것    무엇이 있는지 모를 때 — 타입을 고르고 쪽 단위로 본다
 *   전부       고른 타입(들)을 통째로 — 「N개 중 M개」 를 적는다
 *
 * 검색만 있으면 뭘 쳐야 할지 모르는 사람이 막힌다. 그래서 훑는 길이 함께 선다.
 * 타입 칩은 **여러 개** 고를 수 있다 — 타입별 목록은 고른 타입 중 하나를 보여 주고(처음엔
 * 마지막에 고른 것, 고른 타입이 둘 이상이면 그 사이를 오간다), 「전체 표시」 는 고른 것
 * 전부를 한 그림에 그린다.
 */
function SeedPanel({
  seed,
  current,
  types,
  typeLabel,
  onPick,
  onDrawTypes,
  onClear,
}: SeedPanelProps) {
  const [text, setText] = useState('')
  const [hits, setHits] = useState<SearchHit[]>([])
  const [searching, setSearching] = useState(false)
  const [pickedTypes, setPickedTypes] = useState<string[]>([])
  // 훑는 타입 — 고른 것 중 하나. 고른 목록이 바뀌면 마지막에 고른 것으로 옮겨 가되, 이미 보던
  // 타입이 아직 고른 채면 그대로 둔다(칩 하나 더 눌렀다고 보던 목록이 바뀌면 안 된다).
  const [browsePick, setBrowsePick] = useState('')
  const browseType = pickedTypes.includes(browsePick)
    ? browsePick
    : (pickedTypes[pickedTypes.length - 1] ?? '')
  const [browseOffset, setBrowseOffset] = useState(0)
  const [rows, setRows] = useState<{ items: ObjectRow[]; total: number } | null>(null)
  const [browsing, setBrowsing] = useState(false)

  useEffect(() => {
    const needle = text.trim()
    if (needle.length < SEARCH_MIN) {
      setHits([])
      setSearching(false)
      return
    }
    let cancelled = false
    setSearching(true)
    const timer = window.setTimeout(() => {
      graphApi
        .search(needle)
        .then((found) => {
          if (!cancelled) setHits(found)
        })
        .catch(() => {
          if (!cancelled) setHits([])
        })
        .finally(() => {
          if (!cancelled) setSearching(false)
        })
    }, 250)
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [text])

  // 목록 — 타입의 목록 API 를 그대로 쓴다. 상한과 쪽은 그쪽 규칙이다.
  useEffect(() => {
    if (!browseType) {
      setRows(null)
      return
    }
    let cancelled = false
    setBrowsing(true)
    objectApi
      .list(browseType, { limit: BROWSE_PAGE, offset: browseOffset })
      .then((page) => {
        if (!cancelled) setRows({ items: page.items, total: page.total })
      })
      .catch(() => {
        if (!cancelled) setRows({ items: [], total: 0 })
      })
      .finally(() => {
        if (!cancelled) setBrowsing(false)
      })
    return () => {
      cancelled = true
    }
  }, [browseType, browseOffset])

  const browsed = types.find((one) => one.slug === browseType) ?? null
  const pickedRows = pickedTypes
    .map((slug) => types.find((one) => one.slug === slug))
    .filter((one): one is (typeof types)[number] => one !== undefined)
  const pickedCount = pickedRows.reduce((sum, one) => sum + one.object_count, 0)
  const seedType =
    seed?.kind === 'type' ? seed.slugs.map((slug) => typeLabel.get(slug) ?? slug).join(' · ') : null

  return (
    <div className="space-y-3">
      <span className="text-muted-foreground text-xs">시작점</span>
      {(current || seedType) && (
        <div className="flex items-center justify-between gap-2 rounded-md border px-2 py-1.5">
          <span className="truncate">
            {current ? (
              <>
                <span className="font-medium">{current.label}</span>
                <span className="text-muted-foreground ml-1 text-xs">{current.type_label}</span>
              </>
            ) : (
              <>
                <span className="font-medium">{seedType}</span>
                <span className="text-muted-foreground ml-1 text-xs">전부</span>
              </>
            )}
          </span>
          <Button size="icon-xs" variant="ghost" onClick={onClear} aria-label="시작점 삭제">
            <X className="size-3.5" />
          </Button>
        </div>
      )}

      <div className="relative">
        <Search className="text-muted-foreground absolute top-2 left-2 size-4" />
        <Input
          value={text}
          onChange={(event) => setText(event.target.value)}
          placeholder="이름·식별자로 검색"
          className="pl-8"
        />
        {searching && (
          <Loader2 className="text-muted-foreground absolute top-2 right-2 size-4 animate-spin" />
        )}
      </div>
      {text.trim() && text.trim().length < SEARCH_MIN && (
        <p className="text-muted-foreground text-xs">{SEARCH_MIN}글자 이상 입력하면 검색합니다.</p>
      )}
      {text.trim().length >= SEARCH_MIN && !searching && hits.length === 0 && (
        <p className="text-muted-foreground text-xs">맞는 것이 없습니다.</p>
      )}
      {hits.length > 0 && (
        <ul className="space-y-0.5 rounded-md border p-1">
          {hits.map((hit) => (
            <li key={hit.id}>
              <button
                type="button"
                className="hover:bg-muted flex w-full items-baseline justify-between gap-2 rounded px-2 py-1 text-left"
                onClick={() => {
                  onPick(hit.id)
                  setText('')
                  setHits([])
                }}
              >
                <span className="truncate">{hit.label}</span>
                <span className="text-muted-foreground shrink-0 text-xs">{hit.type_label}</span>
              </button>
            </li>
          ))}
        </ul>
      )}

      <div className="space-y-1.5">
        <span className="text-muted-foreground text-xs">타입별 목록</span>
        {/* 드롭다운이 아니라 칩이다 — **무엇이 있는지가 열기 전에 보여야** 목록다. */}
        <ul className="flex flex-wrap gap-1">
          {types
            .filter((one) => one.is_active)
            .map((one) => {
              const on = pickedTypes.includes(one.slug)
              return (
                <li key={one.slug}>
                  <button
                    type="button"
                    aria-pressed={on}
                    className={`rounded-full border px-2 py-0.5 text-xs ${
                      on ? 'bg-foreground text-background border-foreground' : 'hover:bg-muted'
                    }`}
                    onClick={() => {
                      setPickedTypes(
                        on
                          ? pickedTypes.filter((slug) => slug !== one.slug)
                          : [...pickedTypes, one.slug],
                      )
                      if (!on) setBrowsePick(one.slug)
                      setBrowseOffset(0)
                    }}
                  >
                    {one.label}{' '}
                    <span className={on ? 'opacity-70' : 'text-muted-foreground'}>
                      {one.object_count.toLocaleString()}
                    </span>
                  </button>
                </li>
              )
            })}
        </ul>
        {pickedRows.length > 0 && (
          <Button
            size="sm"
            variant="outline"
            className="w-full"
            disabled={pickedCount === 0}
            onClick={() => onDrawTypes(pickedRows.map((one) => one.slug))}
          >
            <Crosshair className="mr-1 size-3.5" />
            {pickedRows.length === 1
              ? `${pickedRows[0].label} 전체 표시`
              : `고른 ${pickedRows.length}개 타입 전체 표시`}{' '}
            ({pickedCount.toLocaleString()})
          </Button>
        )}
        {browsed && rows && (
          <>
            {pickedRows.length > 1 && (
              // 고른 타입이 둘 이상이면 어느 것을 훑을지 고른다 — 마지막에 고른 것에 묶이면
              // 앞서 고른 타입은 훑을 길이 없다.
              <div className="flex flex-wrap items-center gap-1 text-xs" role="tablist">
                <span className="text-muted-foreground">목록:</span>
                {pickedRows.map((one) => (
                  <button
                    key={one.slug}
                    type="button"
                    role="tab"
                    aria-selected={one.slug === browseType}
                    className={`rounded px-1.5 py-0.5 ${
                      one.slug === browseType ? 'bg-muted font-medium' : 'hover:bg-muted/60'
                    }`}
                    onClick={() => {
                      setBrowsePick(one.slug)
                      setBrowseOffset(0)
                    }}
                  >
                    {one.label}
                  </button>
                ))}
              </div>
            )}
            {rows.items.length === 0 ? (
              <p className="text-muted-foreground text-xs">
                {browsing ? '읽는 중…' : '보이는 객체가 없습니다.'}
              </p>
            ) : (
              <ul className="space-y-0.5 rounded-md border p-1">
                {rows.items.map((row) => (
                  <li key={row.id}>
                    <button
                      type="button"
                      className={`hover:bg-muted flex w-full items-baseline justify-between gap-2 rounded px-2 py-1 text-left ${
                        current?.id === row.id ? 'bg-muted font-medium' : ''
                      }`}
                      onClick={() => onPick(row.id)}
                    >
                      <span className="truncate">{row.label}</span>
                      {row.key && (
                        <span className="text-muted-foreground shrink-0 font-mono text-xs">
                          {row.key}
                        </span>
                      )}
                    </button>
                  </li>
                ))}
              </ul>
            )}
            {rows.total > BROWSE_PAGE && (
              <div className="text-muted-foreground flex items-center justify-between text-xs">
                <span>
                  {rows.total.toLocaleString()}개 중 {browseOffset + 1}–
                  {Math.min(browseOffset + BROWSE_PAGE, rows.total).toLocaleString()}
                </span>
                <span className="flex gap-0.5">
                  <Button
                    size="icon-xs"
                    variant="ghost"
                    aria-label="앞 쪽"
                    disabled={browsing || browseOffset === 0}
                    onClick={() => setBrowseOffset(Math.max(0, browseOffset - BROWSE_PAGE))}
                  >
                    <ChevronLeft className="size-3.5" />
                  </Button>
                  <Button
                    size="icon-xs"
                    variant="ghost"
                    aria-label="다음 쪽"
                    disabled={browsing || browseOffset + BROWSE_PAGE >= rows.total}
                    onClick={() => setBrowseOffset(browseOffset + BROWSE_PAGE)}
                  >
                    <ChevronRight className="size-3.5" />
                  </Button>
                </span>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  )
}

interface FilterListProps {
  title: string
  options: { slug: string; label: string }[]
  picked: Set<string>
  onToggle: (slug: string) => void
  onClear: () => void
  swatch?: (slug: string) => string
}

/** 필터 — **아무것도 안 고르면 전부다.** 고른 것이 있으면 그것만. */
function FilterList({ title, options, picked, onToggle, onClear, swatch }: FilterListProps) {
  if (options.length === 0) return null
  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between">
        <span className="text-muted-foreground text-xs">
          {title}
          {picked.size > 0 ? ` · ${picked.size}개만` : ' · 전부'}
        </span>
        {picked.size > 0 && (
          <button
            type="button"
            className="text-muted-foreground text-xs underline"
            onClick={onClear}
          >
            전부
          </button>
        )}
      </div>
      <ul className="space-y-0.5">
        {options.map((one) => (
          <li key={one.slug}>
            <label className="hover:bg-muted flex cursor-pointer items-center gap-2 rounded px-1 py-0.5">
              <input
                type="checkbox"
                checked={picked.has(one.slug)}
                onChange={() => onToggle(one.slug)}
                className="size-3.5"
              />
              {swatch && (
                <span
                  className="inline-block size-2.5 shrink-0 rounded-full"
                  style={{ background: swatch(one.slug) }}
                />
              )}
              <span className="truncate">{one.label}</span>
            </label>
          </li>
        ))}
      </ul>
    </div>
  )
}
