/**
 * 타입 하나의 객체 목록 — **화면이 정의에서 나온다.**
 *
 * 경로는 `/o/:typeSlug` 하나뿐이다. 타입이 늘어도 라우트는 안 늘어나므로
 * `navigation.ts` 가 정적 화면의 정본이라는 규칙과 `router.test.tsx` 가 그대로 선다.
 * 인터페이스도 같은 주소로 연다 — 타입과 slug 를 함께 쓰므로(ADR 0006) 스키마를 보고
 * `InterfaceListPage` 로 가른다.
 */

import { Suspense, lazy, useEffect, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import {
  Link,
  useLocation,
  useNavigate,
  useParams,
  useSearchParams,
} from 'react-router-dom'
import {
  ArchiveRestore,
  BarChart3,
  Download,
  FileUp,
  Images,
  Loader2,
  Pencil,
  Plus,
  Trash2,
  X,
} from 'lucide-react'

import { DefinitionCheckBadge } from '@/modules/checks/DefinitionCheckBadge'
import { ontologyApi } from '@/modules/ontology/api'
import type { OntologySchema } from '@/modules/ontology/api'
import { workspaceApi } from '@/modules/workspaces/api'
import type { ObjectType, PropertyDef } from '@/modules/ontology/api'
import { objectApi } from '@/modules/objects/api'
import { refNames, shownName } from '@/modules/objects/names'
import type {
  Condition,
  FileCell,
  ObjectQuery,
  LinkedField,
  ObjectRow,
  SavedView,
} from '@/modules/objects/api'
import { AttachmentCell } from '@/modules/files/AttachmentCell'
import { DEFAULT_SUMMARY, summaryFromParams } from '@/modules/objects/summarySettings'
import type { SummarySettings } from '@/modules/objects/summarySettings'
import { ConditionBar } from '@/modules/objects/ConditionBar'
import { ViewPicker } from '@/modules/objects/ViewPicker'
import { propertyText } from '@/modules/objects/PropertyFields'
import { ObjectCreateDialog } from '@/modules/objects/ObjectCreateDialog'
import { BulkDeleteDialog } from '@/modules/objects/BulkDeleteDialog'
import { BulkEditDialog } from '@/modules/objects/BulkEditDialog'
import { BulkUndoDialog } from '@/modules/objects/BulkUndoDialog'
import { DeletedObjectsDialog } from '@/modules/objects/DeletedObjectsDialog'
import { ObjectImportDialog } from '@/modules/objects/ObjectImportDialog'
import { PhotoImportDialog } from '@/modules/objects/PhotoImportDialog'
import { InterfaceListPage } from '@/modules/objects/InterfaceListPage'
import { ObjectTree } from '@/modules/objects/ObjectTree'
import { AsOfPicker } from '@/modules/objects/AsOfPicker'
import { conditionsFromParams, withConditions } from '@/modules/objects/urlConditions'
import { yearChoices, yearFromParams } from '@/modules/objects/urlYear'
import { ApiError } from '@/shared/api/client'
import { canBeDerived, hasStaleOnly, withStaleOnly } from '@/modules/objects/lineage'
import { useAuth } from '@/shared/auth/AuthContext'
import { canCreateObject, isAnyManager } from '@/shared/auth/roles'
import { EmptyState } from '@/shared/components/EmptyState'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { PageHeader } from '@/shared/components/PageHeader'
import { Pagination } from '@/shared/components/Pagination'
import { StatusBadge } from '@/shared/components/StatusBadge'
import { Button } from '@/shared/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/shared/components/ui/dropdown-menu'
import { Input } from '@/shared/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/shared/components/ui/select'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/shared/components/ui/table'
import { TypeIcon } from '@/shared/components/TypeIcon'
import { useResource } from '@/shared/hooks/useResource'
import type { Resource } from '@/shared/hooks/useResource'
import { shownDateTime } from '@/shared/lib/datetime'

/**
 * 통계는 **누를 때 받는다.**
 *
 * 차트 라이브러리가 이 화면 덩어리에 들어가면, 그림을 한 번도 안 여는 사람까지
 * 목록을 볼 때마다 그만큼을 받는다. 목록은 이 플랫폼에서 가장 자주 여는 화면이라
 * 그 값이 가장 비싸게 매겨진다.
 */
const SummaryPanel = lazy(() =>
  import('@/modules/objects/SummaryPanel').then((mod) => ({ default: mod.SummaryPanel })),
)

/** 「거르지 않음」 을 나타내는 값. **빈 문자열을 쓸 수 없다** — Select 가 빈 값을
 *  「고른 것 없음」 으로 보고 자리표시자로 돌아간다. */
const ALL = '__all__'

const NO_LINKED: LinkedField[] = []

/** `list_view.columns` 를 안 정했을 때의 기본. **빈 화면이 되지는 않는다.** */
const FALLBACK_COLUMNS = ['key', 'label', 'updated_at']

interface Column {
  id: string
  label: string
  /** `files` 는 그 줄의 파일 칸들(목록 응답의 `files[줄 id]`) — 파일 열만 쓴다. */
  render: (row: ObjectRow, files?: Record<string, FileCell>) => ReactNode
}

function buildColumns(type: ObjectType, defs: PropertyDef[]): Column[] {
  const wanted = type.list_view?.columns?.length ? type.list_view.columns : FALLBACK_COLUMNS
  const byKey = new Map(defs.map((def) => [def.key, def]))

  return wanted
    .map((id): Column | null => {
      if (id === 'key') return { id, label: '식별자', render: (row) => row.key ?? '—' }
      if (id === 'label') return { id, label: '이름', render: (row) => shownName(row) }
      if (id === 'status') return { id, label: '상태', render: (row) => row.status }
      if (id === 'updated_at')
        return { id, label: '수정한 때', render: (row) => shownDateTime(row.updated_at) }
      if (id.startsWith('properties.')) {
        const key = id.slice('properties.'.length)
        const def = byKey.get(key)
        // **정의가 없는 열은 조용히 버린다.** 속성을 지운 뒤 list_view 에 이름이
        // 남아 있으면 빈 열이 서는데, 그 빈 열은 「값이 없다」 로 읽힌다.
        if (!def) return null
        if (def.data_type === 'file') {
          // 파일 칸은 값이 아니라 첨부다 — 서버가 쪽마다 한 번에 실어 준 칸(첫 장 · 수)을 그린다.
          // 사진이면 작은 미리보기, 아니면 아이콘 · 이름(2026-10-08).
          return {
            id,
            label: def.label,
            render: (_row, files) => <AttachmentCell cell={files?.[key]} />,
          }
        }
        return {
          id,
          label: def.label,
          // 열람 제한(ADR 0112)으로 못 보는 칸은 빈 칸과 다르게 — 빈 칸은 「값이 없다」 로 읽힌다.
          render: (row) =>
            row.hidden_properties?.includes(key) ? (
              <span className="text-muted-foreground text-xs" title="열람 제한">
                (볼 수 없음)
              </span>
            ) : (
              propertyText(def, row.properties[key], refNames(row))
            ),
        }
      }
      return null
    })
    .filter((column): column is Column => column !== null)
}

/** 속성 하나를 거르는 칸. 고를 것이 정해진 속성은 고르게 한다. */
function PropertyFilter({
  def,
  value,
  onChange,
}: {
  def: PropertyDef
  value: string
  onChange: (next: string) => void
}) {
  return (
    <div className="space-y-1.5">
      <span className="text-muted-foreground block text-xs">{def.label}</span>
      {def.data_type === 'enum' ? (
        <Select value={value || ALL} onValueChange={(next) => onChange(next === ALL ? '' : next)}>
          <SelectTrigger className="h-9 w-36">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>전체</SelectItem>
            {(def.enum_options ?? []).map((option) => (
              <SelectItem key={option} value={option}>
                {option}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      ) : (
        <Input
          value={value}
          className="h-9 w-36"
          onChange={(event) => onChange(event.target.value)}
        />
      )}
    </div>
  )
}

/**
 * `/o/:typeSlug` — 타입이면 타입 목록, 인터페이스면 인터페이스 목록. 스키마는 여기서 한 번 받아
 * 넘긴다(두 번 받으면 한쪽이 옛것을 본다).
 */
export default function ObjectListPage() {
  const { typeSlug = '' } = useParams()
  const schema = useResource(() => ontologyApi.schema(), [])
  const iface = schema.data?.interfaces?.find((one) => one.slug === typeSlug)
  if (schema.data && iface) {
    return (
      <InterfaceListPage
        // 다른 인터페이스로 옮기면 쪽 · 연도 · 통계를 새로 — 같은 화면이 재사용된다.
        key={iface.slug}
        iface={iface}
        interfaces={schema.data.interfaces ?? []}
        types={schema.data.types}
      />
    )
  }
  // 다른 타입으로 옮기면 쪽 · 트리에서 고른 것 · 통계 펼침을 새로 — 같은 화면이 재사용되어,
  // 그대로 두면 A 의 3쪽 · A 의 트리 노드 · A 의 칸으로 B 를 물어 빈 목록 · 409 · 422 가
  // 났다(2026-10-08). 인터페이스 목록과 같다.
  return <TypeListPage key={typeSlug} schema={schema} />
}

function TypeListPage({ schema }: { schema: Resource<OntologySchema> }) {
  const { typeSlug = '' } = useParams()
  const [params, setParams] = useSearchParams()
  const navigate = useNavigate()
  // **주소가 곧 상태다.** 따로 들고 있으면 사이드바에서 다른 타입으로 갈 때(같은 화면이
  // 재사용된다) 옛 조건이 남아 「없는 칸」 으로 422 가 난다. 주소에서 매번 읽는다.
  const query = params.get('q') ?? ''
  const conditions = useMemo(() => conditionsFromParams(params), [params])
  const activeView = params.get('view')
  /**
   * 상태 거르기 — 지표의 「N건 보기」 가 `status=` 로 싣고 온다. 안 읽던 때는 그 조건이 버려져
   * 목록이 셀의 수보다 많았다(2026-10-08). 조건 줄과 같이 주소가 든다.
   */
  const status = params.get('status') || null
  /** 홈의 「위젯 추가」 가 싣고 온 부서 — 「홈 게시」 의 기본 부서다. */
  const homeWorkspace = params.get('home')
  /** 검색어·조건을 바꾸면 주소도 같이 — 그리고 걸려 있던 뷰는 풀린다(손댄 순간 그 뷰가 아니다). */
  const sync = (next: {
    q?: string
    conditions?: Condition[]
    view?: string | null
    status?: string | null
  }) => {
    const q = next.q ?? query
    const list = next.conditions ?? conditions
    const view = next.view === undefined ? null : next.view
    const copy = withConditions(params, { q, conditions: list })
    copy.delete('view')
    if (view) copy.set('view', view)
    if (next.status !== undefined) {
      copy.delete('status')
      if (next.status) copy.set('status', next.status)
    }
    setParams(copy, { replace: true })
  }
  const setQuery = (q: string) => sync({ q })
  const setConditions = (list: Condition[]) => sync({ conditions: list })
  const applyView = (view: SavedView) => {
    sync({
      q: view.query.q,
      conditions: view.query.conditions,
      view: view.id,
      status: view.query.status ?? null,
    })
    // 뷰에 축이 담겨 있으면 그림까지 그대로 연다 — 조건만 돌려주고 축을 다시 고르게
    // 하면, 그 수고 때문에 사람은 뷰를 안 쓰게 된다.
    if (view.summary?.group_by) {
      setSummary({
        groupBy: view.summary.group_by,
        splitBy: view.summary.split_by || '',
        metric: view.summary.metric || 'count',
        metricField: view.summary.metric_field,
        chart: (view.summary.chart as SummarySettings['chart']) || '',
        grain: view.summary.grain || '',
        x: '',
        y: '',
        stacked: Boolean(view.summary.stacked),
        order: view.summary.order || '',
      })
      setGrouping(true)
    }
  }
  const [under, setUnder] = useState<string | null>(null)
  const [deep, setDeep] = useState(true)
  /**
   * **기준일**(ADR 0039, 빈 글자 = 오늘) — 트리 · 하위 포함 · 관계 조건 · 통계가 그날 유효한
   * 관계만 따라간다. 주소의 `as_of` 로도 온다(링크로 그날의 구조를 건넨다).
   */
  const [asOf, setAsOf] = useState(() => params.get('as_of') ?? '')
  /**
   * **올해가 기본이다.** 연도를 쓰는 축에서 전체를 먼저 보여 주면 몇 해치가
   * 섞여 뜨고, 사람은 그것을 지금 쓰는 것으로 읽는다. 「전체 보기」 는 옵트인이다.
   *
   * 주소의 `year=all` 은 그 옵트인을 싣고 온 것이다 — 홈 위젯은 연도 없이 세므로, 눌러 연
   * 목록에 올해가 걸리면 위젯의 수와 목록의 수가 달랐다(2026-10-08). `year=2025` 처럼 해를 실어
   * 오면 그 해다(MCP 답의 화면 주소 — 그 해로 센 수를 같은 화면에서 확인한다).
   */
  const [year, setYear] = useState<number | null>(() => yearFromParams(params))
  const [offset, setOffset] = useState(0)
  const [creating, setCreating] = useState(false)
  /** 통계를 펼쳐 두었나. **기본은 접힘** — 목록을 보러 온 사람에게
   *  막대를 먼저 들이밀면 목록이 한 화면 아래로 밀린다. */
  /** 홈의 「위젯 추가」 가 `?group=1` 로 보낸다 — 도착하자마자 통계가 펼쳐져
   *  있어야, 여기까지 온 사람이 무엇을 하러 왔는지 화면이 이어서 말한다. */
  const [grouping, setGrouping] = useState(params.get('group') === '1')
  /** 통계 설정 — **여기가 들고 있다.** 뷰를 불러오면 그 뷰의 기준으로 열려야 하고,
   *  저장할 때는 지금 축이 함께 담겨야 한다. 패널이 혼자 들면 둘 다 못 한다.
   *  `?group=1` 이면 처음 열 때 주소의 설정(`group_by` · `metric` …)을 기본 위에 덮는다 — MCP 답의
   *  화면 주소가 답과 같은 통계로 연다. 그 뒤로는 주소에 다시 적지 않는다(화면 안의 상태다). */
  const [summary, setSummary] = useState<SummarySettings>(() =>
    params.get('group') === '1' ? summaryFromParams(params) : DEFAULT_SUMMARY,
  )
  /** 통계가 실제로 쓰는 기간 단위 — 날짜 축일 때만 값이 있다(패널이 알린다). 「뷰로 저장」 이
   *  이것을 담는다. 빠뜨리던 때는 월별로 저장한 뷰가 다시 열면 해별이었다(2026-10-08). */
  const [summaryGrain, setSummaryGrain] = useState<string | null>(null)
  // 패널이 실제로 그린 모양 · 차례 — 고르지 않았으면 서버의 규칙으로 정해진 것(ADR 0113).
  const [summaryShape, setSummaryShape] = useState<{ chart: string; order: string } | null>(null)
  const { user } = useAuth()
  /** 일괄 입력 · 사진 일괄 업로드는 **어느 부서든 관리자일 때만** 선다 — 서버가 소유 부서의
   *  관리자만 받아 준다(`resolve_owner_workspace`). 누구에게나 세우면 눌러 보고서야 403 을 안다.
   *  한 건 생성은 기록이면 구성원도 된다(`canCreateObject`, ADR 0036). */
  const canBulk = isAnyManager(user)
  /** 고른 줄 — **쪽을 넘기면 푼다.** 안 보이는 것을 고른 채로 두면 「10건 골랐다」 는
   *  말과 눈에 보이는 것이 어긋나고, 그때 사람은 무엇을 바꾸는지 모른다. */
  const [picked, setPicked] = useState<Set<string>>(new Set())
  const [bulkEditing, setBulkEditing] = useState(false)
  const [bulkDeleting, setBulkDeleting] = useState(false)
  /** 이어진 것 너머의 칸 — 조건 고르개가 자기 칸 아래에 붙인다. */
  const linked = useResource(() => objectApi.fields(typeSlug), [typeSlug])
  const location = useLocation()
  /** 되돌릴 묶음 — 일괄 수정을 적용한 직후 「복원」 로 연다. */
  const [undoBatch, setUndoBatch] = useState<string | null>(null)
  // 소유 부서를 바꿀 때 고를 것 — **내가 관리하는 부서만** 서버가 받아 준다. 목록은
  // 내 소속을 주고, 못 고르는 것은 서버가 행마다 이유를 적는다.
  const myWorkspaces = useResource(() => workspaceApi.list(), [])
  const [importing, setImporting] = useState(false)
  /** 「지운 객체」 창(ADR 0106). */
  const [showDeleted, setShowDeleted] = useState(false)
  /** 사진 일괄 업로드 창 — 파일 속성이 있는 타입에서만 선다. */
  const [importingPhotos, setImportingPhotos] = useState(false)
  /** 내보내기 실패 — 새 탭이 아니라 이 화면에 떠야 한다. 조용히 실패하면 아무 일도 안 일어난 것처럼 보인다. */
  const [exportError, setExportError] = useState<Error | null>(null)
  const [exporting, setExporting] = useState(false)
  /**
   * 내보내기는 **작업**이다 — 워커가 파일을 만드는 동안 여기서 기다린다. 그래서 누른 뒤
   * 잠시 아무 일도 안 일어난 것처럼 보이고, 그때 사람은 한 번 더 누른다(작업이 둘이 된다).
   * 단추를 잠그고 「만드는 중」 을 보여 준다.
   */
  const download = (run: () => Promise<void>) => {
    setExportError(null)
    setExporting(true)
    run()
      .catch((caught: unknown) =>
        setExportError(caught instanceof Error ? caught : new Error('알 수 없는 오류')),
      )
      .finally(() => setExporting(false))
  }

  const foundType = schema.data?.types.find((row) => row.slug === typeSlug)
  // 트리가 정해진 타입들 — 그 타입을 가리키는 칸에 조건 「하위 전체」 가 선다(ADR 0035).
  const treeTypes = useMemo(
    () =>
      new Set(
        (schema.data?.types ?? [])
          .filter((row) => row.list_view?.tree?.relation)
          .map((row) => row.slug),
      ),
    [schema.data],
  )
  /**
   * 「낡은 것만」(ADR 0041) — 이 타입이 계보의 **파생물** 끝에 설 수 있을 때만 선다(낡는 것은
   * 파생물이다). 조건 `f.lineage.eq=stale` 이라 주소 · 저장된 뷰 · 통계 · 내보내기에 같이 간다.
   */
  const staleApplies =
    Boolean(foundType) &&
    foundType?.kind_class !== 'system' &&
    canBeDerived(typeSlug, schema.data?.relation_types ?? [], schema.data?.interfaces ?? [])
  const staleOnly = hasStaleOnly(conditions)
  /** 연도가 뜻을 갖는 축인가. `evergreen` 이면 토글을 안 그린다 — **없는 것을
   *  있는 척하지 않는다.** */
  const yearApplies = Boolean(foundType && foundType.temporal_kind !== 'evergreen')

  // 목록이 달라지면 고른 것을 푼다(쪽 넘김·필터·타입 바꾸기).
  useEffect(() => {
    setPicked(new Set())
  }, [typeSlug, query, JSON.stringify(conditions), status, under, deep, year, offset, asOf])

  const list = useResource(
    () =>
      objectApi.list(typeSlug, {
        q: query || undefined,
        conditions,
        status,
        under,
        deep,
        year: yearApplies ? year : null,
        offset,
        asOf: asOf || null,
      }),
    // conditions 는 배열이라 참조가 매번 바뀐다 — 내용으로 비교한다. `yearApplies` 도 —
    // 정의가 오기 전의 첫 요청은 연도 없이 나가는데, 그것만 보고 멈추면 고르개는 「올해」 인데
    // 목록은 전체 연도였다(2026-10-08).
    [
      typeSlug,
      query,
      JSON.stringify(conditions),
      status,
      under,
      deep,
      year,
      yearApplies,
      offset,
      asOf,
    ],
  )
  // **고른 것 중 지금 쪽에 보이는 것만** 대상이다. 조건 · 검색어 · 쪽을 바꾼 직후 옛 목록이 아직
  // 보이는 사이(`stale`)에 고른 줄은 새 목록에 없는데도 「N건 골랐습니다」 로 남아 일괄 수정 ·
  // 삭제의 대상이 됐다 — 그 사이에는 고르기도 막는다.
  const pageIds = new Set((list.stale ? [] : (list.data?.items ?? [])).map((one) => one.id))
  const chosenIds = [...picked].filter((id) => pageIds.has(id))
  /**
   * 이 타입이 열람 제한의 타입 규칙(ADR 0112)으로 나에게 가려졌나 — 목록 답이 말한다. 그러면 보이는 것은
   * 내 부서가 가진 객체뿐이고, 생성 · 일괄 입력은 서버가 거절한다(OBJECTS-0171). 빈 안내와 「생성」 을
   * 보이던 때는 가려진 사람이 빈 타입으로 읽고 만들려다 403 을 받았다(2026-12-19 점검).
   */
  const restricted = Boolean(list.data?.restricted_types?.includes(typeSlug))

  /** 내보내기 · 통계에 그대로 넘기는 필터 — 쪽(offset)만 뺀다. 파일은 전부다. */
  const exportQuery: ObjectQuery = {
    q: query || undefined,
    conditions,
    status,
    under,
    deep,
    year: yearApplies ? year : null,
    asOf: asOf || null,
  }

  /** 참조 조건의 값을 이름으로 보여 주려고 — 목록에 실린 것들의 ref_labels 를 모은다. */
  const refLabelsOfList = useMemo(() => {
    const out: Record<string, string> = {}
    for (const row of list.data?.items ?? []) Object.assign(out, refNames(row))
    return out
  }, [list.data])

  const type = foundType
  /** 원 표를 비추는 타입 — 행이 없다. 생성·파일·조건·뷰가 없고, 검색만 있다. */
  const isSystem = type?.kind_class === 'system'
  /** 허브가 내려준 타입 — 보고 찾고 가리키지만, 여기서 만들거나 고치지 않는다. */
  const managed = Boolean(type?.managed_by)
  /** 지금 목록이 좁혀져 있나. 빈 목록의 이유가 이것으로 갈린다. */
  const narrowed =
    Boolean(query) ||
    conditions.length > 0 ||
    Boolean(status) ||
    Boolean(under) ||
    Boolean(asOf) ||
    (yearApplies && year !== null)
  /** 트리가 정의된 타입인가. 안 정했으면 왼쪽을 안 그린다. */
  const hasTree = Boolean(type?.list_view?.tree?.relation)
  /**
   * 기준일 고르개를 세우나 — 관계를 따라가는 것이 있을 때만(트리 · 관계 조건 · 「하위 전체」).
   * 관계를 안 따라가는 목록에 세우면 바꿔도 아무것도 안 바뀌고, 그것은 고장으로 읽힌다.
   */
  const followsRelations =
    hasTree ||
    Boolean(asOf) ||
    grouping ||
    conditions.some(
      (one) =>
        one.op === 'under' ||
        one.op === 'above' ||
        one.field.startsWith('out.') ||
        one.field.startsWith('in.'),
    )
  const columns = useMemo(
    () =>
      type
        ? isSystem
          ? buildColumns({ ...type, list_view: { columns: ['key', 'label'] } }, [])
          : buildColumns(type, type.properties)
        : [],
    [type, isSystem],
  )

  if (schema.error) return <ErrorNotice error={schema.error} />
  if (schema.data && !type) {
    // slug 가 바뀐 타입의 옛 주소(ADR 0093) — 서버가 새 slug 를 말한다. 저절로 옮기지 않고
    // 안내한다(그 slug 를 새 타입이 다시 쓰면 같은 주소가 다른 것이 된다 — 즐겨찾기를 고치게).
    // 답을 기다리는 동안 「없는 타입」 을 깜빡이지 않는다.
    const renamedTo =
      linked.error instanceof ApiError && typeof linked.error.details.renamed_to === 'string'
        ? linked.error.details.renamed_to
        : null
    if (renamedTo) {
      return (
        <EmptyState
          title="slug가 바뀐 타입입니다"
          hint={
            <>
              <code>{typeSlug}</code> 은(는) <code>{renamedTo}</code> (으)로 바뀌었습니다 — 즐겨찾기 ·
              공유한 주소를 수정하세요.{' '}
              <Link className="underline" to={`/o/${renamedTo}${location.search}`}>
                새 주소로 열기
              </Link>
            </>
          }
        />
      )
    }
    if (linked.loading) return null
    return (
      <EmptyState
        title="없는 타입입니다"
        hint={
          <>
            <code>{typeSlug}</code> 이라는 타입이 정의돼 있지 않습니다. 온톨로지 관리에서 만들거나
            주소를 확인하세요.
          </>
        }
      />
    )
  }

  return (
    <div className={hasTree ? 'flex min-h-full gap-6' : 'mx-auto max-w-5xl'}>
      {hasTree && type && (
        <ObjectTree
          typeSlug={typeSlug}
          selected={under}
          onSelect={(id) => {
            setUnder(id)
            setOffset(0)
          }}
          reloadKey={list.data?.total ?? 0}
          asOf={asOf}
        />
      )}

      <div className="min-w-0 flex-1">
        <PageHeader
          title={
            type ? (
              <span className="flex items-center gap-2">
                {/* 사이드바에서 누른 그림이 여기에도 선다 — 같은 것을 보고 있다는
                    확인이 없으면, 타입이 여럿일 때 「내가 뭘 열었지」 를 묻게 된다. */}
                <TypeIcon name={type.icon} className="size-5" />
                {type.label}
                {/* 사람이 이 타입의 뜻을 확인했나(ADR 0118) — 검증을 안 쓰는 설치에서는 안 보인다. */}
                {!isSystem && <DefinitionCheckBadge kind="type" slug={type.slug} />}
                {/* 구현한 인터페이스 — 누르면 다른 타입과 함께 보는 목록으로 간다. */}
                {(type.interface_slugs ?? []).map((slug) => (
                  <Link
                    key={slug}
                    to={`/o/${slug}`}
                    title="이 인터페이스를 구현한 타입 전부의 목록"
                    className="text-muted-foreground hover:text-foreground rounded border px-1.5 text-xs font-normal"
                  >
                    {schema.data?.interfaces?.find((one) => one.slug === slug)?.label ?? slug}
                  </Link>
                ))}
              </span>
            ) : (
              '…'
            )
          }
          description={type?.description || undefined}
          actions={
            type &&
            !isSystem && (
              <div className="flex gap-2">
                {/* 내보내기는 **지금 거른 목록 그대로** — 화면과 파일이 같은 것을 말한다. */}
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <Button size="sm" variant="outline" disabled={exporting}>
                      {exporting ? (
                        <Loader2 className="mr-1 size-4 animate-spin" />
                      ) : (
                        <Download className="mr-1 size-4" />
                      )}
                      {exporting ? '만드는 중…' : '내보내기'}
                    </Button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end">
                    <DropdownMenuItem
                      onSelect={() =>
                        download(() => objectApi.export(typeSlug, 'csv', exportQuery))
                      }
                    >
                      객체 CSV (거른 {list.data?.total ?? 0}건)
                    </DropdownMenuItem>
                    <DropdownMenuItem
                      onSelect={() =>
                        download(() => objectApi.export(typeSlug, 'json', exportQuery))
                      }
                    >
                      객체 JSON
                    </DropdownMenuItem>
                    <DropdownMenuItem
                      onSelect={() => download(() => objectApi.exportRelations(typeSlug, 'csv'))}
                    >
                      관계 CSV (이 타입에서 출발하는 것 전부)
                    </DropdownMenuItem>
                  </DropdownMenuContent>
                </DropdownMenu>
                {type.kind_class !== 'system' && (
                  <>
                    <Button
                      size="sm"
                      variant={grouping ? 'secondary' : 'outline'}
                      onClick={() => setGrouping((before) => !before)}
                    >
                      <BarChart3 className="mr-1 size-4" />
                      통계
                    </Button>
                    {!managed && canBulk && (
                      <>
                        {!restricted && (
                          <Button size="sm" variant="outline" onClick={() => setImporting(true)}>
                            <FileUp className="mr-1 size-4" />
                            일괄 입력
                          </Button>
                        )}
                        {/* 사진은 객체를 고치는 일이라 일괄 입력과 같은 자리 · 같은 문턱
                            이다(객체마다의 권한은 계획이 「권한 없음」 으로 가른다). */}
                        {type.properties.some((def) => def.data_type === 'file') && (
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() => setImportingPhotos(true)}
                          >
                            <Images className="mr-1 size-4" />
                            사진 일괄 업로드
                          </Button>
                        )}
                      </>
                    )}
                    {/* 지운 객체 — 되살릴 수 있는 사람(부서 관리자 · 기록을 만든 사람)이 찾는 자리.
                        줄마다 되살릴 수 있나는 서버가 가른다(ADR 0106). */}
                    {!managed && (canBulk || canCreateObject(user, type.usage)) && (
                      <Button size="sm" variant="outline" onClick={() => setShowDeleted(true)}>
                        <ArchiveRestore className="mr-1 size-4" />
                        지운 객체
                      </Button>
                    )}
                    {!managed && !restricted && canCreateObject(user, type.usage) && (
                      <Button size="sm" onClick={() => setCreating(true)}>
                        <Plus className="mr-1 size-4" />
                        생성
                      </Button>
                    )}
                  </>
                )}
              </div>
            )
          }
        />

        <div className="mb-4 flex flex-wrap items-end gap-3">
          <Input
            value={query}
            placeholder="이름·식별자로 검색"
            onChange={(event) => {
              setQuery(event.target.value)
              setOffset(0)
            }}
            className="max-w-xs"
          />

          {/* **필터도 정의에서 나온다.** `list_view.filters` 가 가리키는 속성만
            선다 — 전부 세우면 속성이 스물인 타입에서 그 줄이 화면을 덮는다. */}
          {(type?.list_view?.filters ?? []).map((id) => {
            if (!id.startsWith('properties.')) return null
            const key = id.slice('properties.'.length)
            const def = type?.properties.find((one) => one.key === key)
            if (!def) return null
            // 빠른 필터는 「같음」 조건 하나다 — 아래 조건 줄과 같은 것을 가리킨다.
            // 제외 묶음(`nf<번호>.`)의 조건은 빠른 필터가 아니다 — 건드리면 묶음의 뜻이 바뀐다.
            const quick = conditions.find(
              (one) => !one.exclude && one.field === key && one.op === 'eq',
            )
            return (
              <PropertyFilter
                key={key}
                def={def}
                value={quick?.value ?? ''}
                onChange={(next) => {
                  const rest = conditions.filter(
                    (one) => one.exclude || !(one.field === key && one.op === 'eq'),
                  )
                  // **빈 값은 「거르지 않음」 이다.** 빈 문자열로 걸면 값이 빈
                  // 행만 나오는데, 그것은 아무도 뜻한 적 없는 결과다.
                  setConditions(next ? [...rest, { field: key, op: 'eq', value: next }] : rest)
                  setOffset(0)
                }}
              />
            )
          })}
          {/* **올해 기본 + 전체 보기.** 연도를 쓰는 축에서 전체를 먼저 보여 주면
            몇 해치가 섞여 뜨고, 사람은 그것을 지금 쓰는 것으로 읽는다. */}
          {yearApplies && (
            <div className="flex items-end gap-2 pb-0.5">
              <Select
                value={year === null ? ALL : String(year)}
                onValueChange={(next) => {
                  setYear(next === ALL ? null : Number(next))
                  setOffset(0)
                }}
              >
                <SelectTrigger className="h-9 w-32">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={ALL}>전체 연도</SelectItem>
                  {yearChoices(year).map((one) => (
                    <SelectItem key={one} value={String(one)}>
                      {one}년
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          )}

          {/* **기본은 포함이다.** 끄면 직계만 본다 — 상위 노드를 눌렀을 때 목록이
            비면 그 빈 목록은 「없다」 로 읽힌다. */}
          {under && (
            <label className="text-muted-foreground flex items-center gap-1.5 pb-1.5 text-sm">
              <input
                type="checkbox"
                className="size-4"
                checked={deep}
                onChange={(event) => {
                  setDeep(event.target.checked)
                  setOffset(0)
                }}
              />
              아래 것까지 포함
            </label>
          )}
          {/* 「낡은 것만」 — 원천이 고정 뒤에 바뀐 파생물(바로 · 위에서). 계보는 오늘의 관계로
            판정한다(기준일과 상관없다). */}
          {staleApplies && (
            <label
              className="text-muted-foreground flex items-center gap-1.5 pb-1.5 text-sm"
              title="원천이 고정 뒤에 바뀐 파생물(낡음 · 위에서 낡음)만 표시합니다"
            >
              <input
                type="checkbox"
                className="size-4"
                checked={staleOnly}
                onChange={(event) => {
                  setConditions(withStaleOnly(conditions, event.target.checked))
                  setOffset(0)
                }}
              />
              낡은 것만
            </label>
          )}
          {/* **기준일** — 「하위 포함」 과 관계 조건이 그날 유효한 관계로 펼친다(비우면 오늘). */}
          {followsRelations && !isSystem && (
            <AsOfPicker
              value={asOf}
              onChange={(next) => {
                setAsOf(next)
                setOffset(0)
              }}
              className="pb-0.5"
            />
          )}
        </div>

        {exportError && <ErrorNotice error={exportError} className="mb-4" />}

        {managed && (
          <p className="text-muted-foreground mb-4 text-sm">
            이 목록은 <b>{type?.managed_by === 'hub' ? '허브' : type?.managed_by}</b>가 내려준
            기준정보입니다 — 여기서 만들거나 수정하지 않고, 허브에서 수정한 뒤 받습니다. 이 설치의
            객체는 이것을 속성이나 관계로 가리킬 수 있습니다.
          </p>
        )}

        {isSystem && (
          <p className="text-muted-foreground mb-4 text-sm">
            이 목록은 다른 표(원 표)를 비춥니다 — 여기서 만들거나 수정하지 않고, 그 표의 화면에서
            합니다. 객체는 이것을 속성이나 관계로 가리킬 수 있습니다.
          </p>
        )}

        {/* 가려진 타입인데 내 부서 것이 보이면 — 목록이 전부가 아니라고 말한다(비면 빈 안내가 말한다). */}
        {restricted && (list.data?.items.length ?? 0) > 0 && (
          <p className="text-muted-foreground mb-4 text-sm">
            이 타입은 열람 제한으로 볼 수 있는 부서가 정해져 있습니다 — 여기에는 내 부서가 가진 객체만
            표시하며, 객체를 추가할 수 없습니다.
          </p>
        )}

        {/* 조건 줄 — 칸 안 OR, 칸끼리 AND. 주소에 남고, 뷰로 저장된다. */}
        {type && !isSystem && (
          <div className="mb-4 flex flex-wrap items-center gap-2">
            <ViewPicker
              typeSlug={typeSlug}
              current={{ q: query, conditions, status }}
              // 통계를 펼쳐 둔 채 저장하면 **기준까지 담긴다.** 조건과 기준은 같은
              // 물음의 두 쪽이다 — 「영남 공급사를 등급별로」. 기간 단위도 — 「홈 게시」 와 같게.
              summary={
                grouping
                  ? {
                      group_by: summary.groupBy,
                      split_by: summary.splitBy,
                      metric: summary.metric,
                      metric_field: summary.metricField,
                      chart: summary.chart || summaryShape?.chart || '',
                      stacked: summary.stacked,
                      order: summary.order || summaryShape?.order || '',
                      grain: summaryGrain ?? undefined,
                    }
                  : null
              }
              homeWorkspace={homeWorkspace}
              activeId={activeView}
              onApply={(view) => {
                applyView(view)
                setOffset(0)
              }}
              onClear={() => {
                sync({ q: '', conditions: [], view: null, status: null })
                setOffset(0)
              }}
            />
            {/* 상태 거르기는 고르개가 없다 — 지표의 「N건 보기」 가 싣고 올 때만 선다. 그래서
             **걸려 있다고 보이고 풀 수 있어야 한다** — 안 보이면 목록이 왜 적은지 모른다. */}
            {status && (
              <span className="flex items-center gap-1 rounded-md border px-2 py-1 text-xs">
                상태 <StatusBadge kind="object" value={status} />
                <button
                  type="button"
                  aria-label="상태 거르기 해제"
                  className="text-muted-foreground hover:text-foreground"
                  onClick={() => {
                    sync({ status: null })
                    setOffset(0)
                  }}
                >
                  <X className="size-3.5" />
                </button>
              </span>
            )}
            <ConditionBar
              defs={type.properties}
              conditions={conditions}
              onChange={(next) => {
                setConditions(next)
                setOffset(0)
              }}
              refLabels={refLabelsOfList}
              linked={linked.data ?? NO_LINKED}
              treeTypes={treeTypes}
              selfType={type.slug}
            />
          </div>
        )}

        {grouping && type && !isSystem && (
          <div className="mb-4">
            <Suspense
              fallback={
                <p className="text-muted-foreground rounded-md border p-4 text-sm">
                  통계를 준비하는 중…
                </p>
              }
            >
              <SummaryPanel
                typeSlug={typeSlug}
                query={exportQuery}
                settings={summary}
                onSettings={setSummary}
                homeWorkspace={homeWorkspace}
                onGrain={setSummaryGrain}
                onShape={setSummaryShape}
                onClose={() => setGrouping(false)}
                onPick={(field, key, range, drill) => {
                  // **누른 막대가 곧 필터다.** 여기서 필터 칸으로 돌아가 값을 다시
                  // 치게 하면, 그 한 번이 사람을 엑셀로 돌려보낸다.
                  if (key === null) return
                  if (field === 'status') return
                  if (drill) {
                    // 계층 축 — 서버가 정한 칸 · 연산 그대로(「하위 전체」 또는 「같음」).
                    const rest = conditions.filter(
                      (one) =>
                        one.exclude ||
                        !(one.field === drill.field && (one.op === 'eq' || one.op === 'under')),
                    )
                    setConditions([...rest, { field: drill.field, op: drill.op, value: key }])
                    setOffset(0)
                    return
                  }
                  // 자기 칸은 `properties.<키>` → `<키>`, 이어진 것 너머의 칸은 주소 그대로.
                  const propertyKey = field.startsWith('properties.')
                    ? field.slice('properties.'.length)
                    : field
                  if (range) {
                    // 날짜 칸은 기간의 **범위** 둘로 — 시작일 하나를 `eq` 로 걸면 0건이다.
                    const ranged = ['eq', 'gte', 'gt', 'lt', 'lte']
                    const rest = conditions.filter(
                      (one) =>
                        one.exclude || !(one.field === propertyKey && ranged.includes(one.op)),
                    )
                    // 끝이 열린 기간(9999년의 마지막 기간)은 `gte` 하나가 그 기간 전부다.
                    setConditions([
                      ...rest,
                      { field: propertyKey, op: 'gte', value: range.gte },
                      ...(range.lt
                        ? [{ field: propertyKey, op: 'lt' as const, value: range.lt }]
                        : []),
                    ])
                    setOffset(0)
                    return
                  }
                  const rest = conditions.filter(
                    (one) => one.exclude || !(one.field === propertyKey && one.op === 'eq'),
                  )
                  setConditions([...rest, { field: propertyKey, op: 'eq', value: key }])
                  setOffset(0)
                }}
              />
            </Suspense>
          </div>
        )}

        {/* **고른 것이 있으면 무엇을 할 수 있는지 그 자리에 뜬다.** 위쪽 도구 막대에
            숨겨 두면 고른 사람은 그것을 찾지 못하고, 결국 한 건씩 연다. */}
        {chosenIds.length > 0 && !isSystem && !managed && (
          <div className="bg-muted/50 mb-4 flex flex-wrap items-center gap-3 rounded-md border p-3">
            <span className="text-sm">
              <strong>{chosenIds.length}건</strong> 골랐습니다
            </span>
            <Button size="sm" onClick={() => setBulkEditing(true)}>
              <Pencil className="mr-1 size-4" />
              속성 변경
            </Button>
            <Button size="sm" variant="destructive" onClick={() => setBulkDeleting(true)}>
              <Trash2 className="mr-1 size-4" />
              삭제
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setPicked(new Set())}>
              선택 해제
            </Button>
          </div>
        )}

        {list.error && <ErrorNotice error={list.error} />}

        {list.data && list.data.items.length === 0 ? (
          <EmptyState
            title={
              restricted
                ? '열람 제한으로 볼 수 없는 타입입니다'
                : narrowed
                  ? '필터에 맞는 것이 없습니다'
                  : '아직 아무것도 없습니다'
            }
            hint={
              /* **비어 있는 이유를 말한다.** 데이터가 없는 것인지, 필터가 좁은
               것인지, 권한 때문인지는 해야 할 일이 전혀 다르다. 가려진 타입이면 그것이
               먼저다 — 필터를 줄여도 내 부서 것밖에 안 나온다. */
              restricted
                ? '이 타입은 열람 제한으로 볼 수 있는 부서가 정해져 있습니다 — 객체가 없는 것이 아니라 볼 수 없는 것입니다. 내 부서가 가진 객체만 표시하며, 객체를 추가할 수 없습니다. 열람이 필요하면 열람 제한을 정하는 시스템 관리자에게 요청하세요.'
                : narrowed
                  ? under
                    ? '고른 가지 아래에 맞는 것이 없습니다. 왼쪽에서 「전체 보기」 를 누르거나 필터를 줄여 보세요.'
                    : staleOnly
                      ? '낡은 것이 없습니다 — 원천이 고정 뒤에 바뀐 파생물이 없거나 다른 조건(연도 · 검색어)이 좁습니다. 「낡은 것만」 을 해제하면 다시 표시합니다.'
                      : yearApplies && year !== null
                        ? `${year}년에 해당하는 것이 없습니다. 「전체 연도」 로 바꿔 보세요.`
                        : '찾는 말이나 필터를 줄여 보세요.'
                  : isSystem
                    ? '비추는 원 표가 비어 있습니다.'
                    : '「생성」 로 첫 항목을 넣거나, 다른 부서의 것이라면 그 부서 사람에게 물어보세요.'
            }
            action={
              narrowed ? (
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => {
                    sync({ q: '', conditions: [], view: null, status: null })
                    setUnder(null)
                    setYear(null)
                    setOffset(0)
                  }}
                >
                  필터 삭제
                </Button>
              ) : undefined
            }
          />
        ) : (
          <div className="rounded-md border">
            <Table>
              <TableHeader>
                <TableRow>
                  {/* 선택은 **고칠 수 있는 타입에서만** — 투영 타입은 여기서 안 고친다. */}
                  {!isSystem && (
                    <TableHead className="w-8">
                      <input
                        type="checkbox"
                        aria-label="이 쪽 전부 선택"
                        className="size-4"
                        disabled={list.stale}
                        checked={
                          (list.data?.items.length ?? 0) > 0 &&
                          chosenIds.length === (list.data?.items.length ?? 0)
                        }
                        onChange={(event) =>
                          setPicked(
                            event.target.checked
                              ? new Set((list.data?.items ?? []).map((one) => one.id))
                              : new Set(),
                          )
                        }
                      />
                    </TableHead>
                  )}
                  {columns.map((column) => (
                    <TableHead key={column.id}>{column.label}</TableHead>
                  ))}
                  {!isSystem && <TableHead>부서</TableHead>}
                  <TableHead>상태</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {(list.data?.items ?? []).map((row) => (
                  /* **행 어디를 눌러도 들어간다.** 이름 글자만 링크로 두면 사람은 그
                     좁은 과녁을 매번 겨눠야 하고, 옆 칸을 눌렀을 때 아무 일도 안
                     일어나는 것을 고장으로 읽는다. 링크는 그대로 둔다 — 가운데 클릭으로
                     새 탭을 열고 키보드로 옮겨 다니는 길이 거기 있다. */
                  <TableRow
                    key={row.id}
                    className="hover:bg-muted/50 cursor-pointer"
                    onClick={(event) => {
                      // 안에 있는 링크·단추·체크를 눌렀으면 그쪽이 한다 — 두 번 가지 않는다.
                      if ((event.target as HTMLElement).closest('a,button,input,label')) return
                      // 글자를 끌어 고른 것은 열려는 것이 아니다.
                      if (window.getSelection()?.toString()) return
                      navigate(`/o/${typeSlug}/${row.id}`)
                    }}
                  >
                    {!isSystem && (
                      <TableCell className="w-8">
                        <input
                          type="checkbox"
                          aria-label={`${shownName(row)} 선택`}
                          className="size-4"
                          disabled={list.stale}
                          checked={picked.has(row.id)}
                          onChange={(event) =>
                            setPicked((before) => {
                              const next = new Set(before)
                              if (event.target.checked) next.add(row.id)
                              else next.delete(row.id)
                              return next
                            })
                          }
                        />
                      </TableCell>
                    )}
                    {columns.map((column, index) => (
                      <TableCell key={column.id}>
                        {index === 0 ? (
                          <Link
                            className="font-medium hover:underline"
                            to={`/o/${typeSlug}/${row.id}`}
                          >
                            {column.render(row, list.data?.files?.[row.id])}
                          </Link>
                        ) : (
                          column.render(row, list.data?.files?.[row.id])
                        )}
                      </TableCell>
                    ))}
                    {!isSystem && (
                      <TableCell className="text-muted-foreground">
                        {/* **NULL 은 전역이다.** 빈 칸으로 두면 「부서가 없다」 로 읽힌다. */}
                        {row.owner_workspace_name ?? row.owner_workspace_slug ?? '전역'}
                      </TableCell>
                    )}
                    <TableCell>
                      <span className="flex flex-wrap items-center gap-1">
                        <StatusBadge kind="object" value={row.status} />
                        {/* 계보의 낡음(ADR 0041) — 서버가 낡은 줄만 싣는다. */}
                        {list.data?.lineage?.[row.id] && (
                          <StatusBadge kind="lineage" value={list.data.lineage[row.id]} />
                        )}
                      </span>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        )}

        {list.data && (
          <div className="mt-4">
            <Pagination
              total={list.data.total}
              limit={list.data.limit}
              offset={list.data.offset}
              onChange={setOffset}
            />
          </div>
        )}
      </div>

      {type && bulkEditing && (
        <BulkEditDialog
          typeSlug={typeSlug}
          ids={chosenIds}
          defs={type.properties}
          workspaces={(myWorkspaces.data ?? []).map((one) => ({ slug: one.slug, name: one.name }))}
          onClose={() => setBulkEditing(false)}
          onApplied={() => {
            list.reload()
            setPicked(new Set())
          }}
          onUndo={(batchId) => {
            setBulkEditing(false)
            setUndoBatch(batchId)
          }}
        />
      )}

      {type && bulkDeleting && (
        <BulkDeleteDialog
          typeSlug={typeSlug}
          typeLabel={type.label}
          ids={chosenIds}
          onClose={() => setBulkDeleting(false)}
          onApplied={() => {
            list.reload()
            setPicked(new Set())
          }}
        />
      )}

      {type && showDeleted && (
        <DeletedObjectsDialog
          typeSlug={typeSlug}
          typeLabel={type.label}
          onClose={() => setShowDeleted(false)}
          onRestored={() => list.reload()}
        />
      )}

      {undoBatch && (
        <BulkUndoDialog
          typeSlug={typeSlug}
          batchId={undoBatch}
          onClose={() => setUndoBatch(null)}
          onApplied={() => list.reload()}
        />
      )}

      {type && importing && (
        <ObjectImportDialog
          type={type}
          onClose={() => setImporting(false)}
          onApplied={() => list.reload()}
        />
      )}

      {type && importingPhotos && (
        <PhotoImportDialog
          type={type}
          defs={type.properties}
          onClose={() => setImportingPhotos(false)}
          onApplied={() => list.reload()}
        />
      )}

      {type && creating && (
        <ObjectCreateDialog
          type={type}
          defs={type.properties}
          onClose={() => setCreating(false)}
          onCreated={() => {
            setCreating(false)
            list.reload()
          }}
          onOpen={(id) => navigate(`/o/${typeSlug}/${id}`)}
        />
      )}
    </div>
  )
}
