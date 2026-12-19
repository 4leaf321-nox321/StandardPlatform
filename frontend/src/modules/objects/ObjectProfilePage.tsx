/**
 * 객체 하나 — **연결된 것이 여기 모인다.**
 *
 * 속성·첨부가 한 화면에 있고, 2단계에서 관계와 관계도가 여기 붙는다.
 */

import { useEffect, useMemo, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { Bell, BellOff, EyeOff, Pencil, Trash2, Waypoints } from 'lucide-react'

import { ObjectActions } from '@/modules/actions/ObjectActions'
import { AttachmentList } from '@/modules/files/AttachmentList'
import { flowHint, flowRefusal } from '@/modules/flows/api'
import type { FlowWarning } from '@/modules/flows/api'
import { FlowWarningsNotice, ObjectFlows } from '@/modules/flows/ObjectFlows'
import { GraphMetricsPanel } from '@/modules/graph/GraphMetricsPanel'
import { GraphPanel } from '@/modules/graph/GraphPanel'
import { ObjectMentions } from '@/modules/mentions/ObjectMentions'
import { AxisProfile } from '@/modules/metrics/AxisProfile'
import { ontologyApi } from '@/modules/ontology/api'
import { isDetached } from '@/modules/ontology/kinds'
import { ObjectYears } from '@/modules/objects/ObjectYears'
import { AliasesPanel } from '@/modules/objects/AliasesPanel'
import { RelatedObjects } from '@/modules/objects/RelatedObjects'
import { SimilarRecords } from '@/modules/objects/SimilarRecords'
import { LogCounts } from '@/modules/objects/LogCounts'
import { RollupPanel } from '@/modules/objects/RollupPanel'
import { ExplodePanel } from '@/modules/objects/ExplodePanel'
import { LineagePanel } from '@/modules/objects/LineagePanel'
import { inLineage } from '@/modules/objects/lineage'
import { UsedInSlides } from '@/modules/slides/UsedInSlides'
import type { PropertyDef, SectionView } from '@/modules/ontology/api'
import { objectApi } from '@/modules/objects/api'
import { refNames, shownName } from '@/modules/objects/names'
import { PropertyFields, groupBySection, propertyText } from '@/modules/objects/PropertyFields'
import type { PropertyValues } from '@/modules/objects/PropertyFields'
import { ObjectDeleteDialog } from '@/modules/objects/ObjectDeleteDialog'
import { DeletedNotice } from '@/modules/objects/DeletedNotice'
import { RuleViolations } from '@/modules/rules/RuleViolations'
import { ObjectHistory } from '@/modules/objects/ObjectHistory'
import { DocumentPanel } from '@/modules/objects/DocumentPanel'
import { isStaleEdit } from '@/modules/objects/staleEdit'
import { ApiError } from '@/shared/api/client'
import { useOptionalAuth } from '@/shared/auth/AuthContext'
import { seesEverything } from '@/shared/auth/roles'
import { EmptyState } from '@/shared/components/EmptyState'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { PageHeader } from '@/shared/components/PageHeader'
import { StatusBadge } from '@/shared/components/StatusBadge'
import { Button } from '@/shared/components/ui/button'
import { Input } from '@/shared/components/ui/input'
import { Label } from '@/shared/components/ui/label'
import { Textarea } from '@/shared/components/ui/textarea'
import { useResource } from '@/shared/hooks/useResource'
import { shownDateTime } from '@/shared/lib/datetime'

/**
 * **객체마다 화면을 새로 세운다.** 같은 주소 틀(`/o/:typeSlug/:objectId`)이라 다른 객체로 건너가도
 * React 는 같은 화면을 다시 쓰고, 그러면 새 응답이 오기 전까지 **앞 객체의 응답 · 편집 상태**가 남는다.
 * 그 사이 아래의 「실제 타입 주소로 옮기기」 가 앞 객체의 타입을 보고 `/o/<앞 타입>/<새 id>` 로 옮겨
 * 404 「객체를 찾을 수 없습니다」 가 났다(기본 모델 → 판매 모델, 2026-10-15). 열쇠가 id 라
 * 인터페이스 주소에서 실제 타입으로 옮길 때(같은 객체)는 다시 세우지 않는다.
 */
export default function ObjectProfilePage() {
  const { objectId = '' } = useParams()
  return <ObjectProfile key={objectId} />
}

function ObjectProfile() {
  const { typeSlug = '', objectId = '' } = useParams()
  const navigate = useNavigate()
  /**
   * 관련 객체 · 롤업 · BOM 전개의 **기준일**(ADR 0039, 빈 글자 = 오늘)과 「지난 · 예정 관계 포함」 —
   * 상세 한 화면이 같은 날을 쓴다(롤업이 다른 날의 트리를 모으면 관련 객체 · 전개와 수가 어긋난다).
   */
  const [asOf, setAsOf] = useState('')
  const [allPeriods, setAllPeriods] = useState(false)
  /**
   * 관계를 고친 횟수 — BOM 전개가 이것으로 다시 센다. 상세 응답(`profile.data`)을 열쇠로 쓰면 기준일을
   * 바꿀 때 전개 자신의 요청 하나에 상세가 다시 읽힌 뒤 또 하나가 나간다 — 큰 BOM 은 그 한 번이 비싸다.
   */
  const [relationsChanged, setRelationsChanged] = useState(0)
  const profile = useResource(
    () =>
      // 고른 것이 없으면 예전과 같은 요청 — 기준일 · 지난 관계는 고른 때만 싣는다.
      asOf || allPeriods
        ? objectApi.profile(typeSlug, objectId, { asOf: asOf || null, allPeriods })
        : objectApi.profile(typeSlug, objectId),
    [typeSlug, objectId, asOf, allPeriods],
  )
  // 관계 종류는 스키마에서 온다 — **어떤 관계를 맺을 수 있는지 화면이 알아야
  // 고를 것을 걸러 줄 수 있다.**
  const schema = useResource(() => ontologyApi.schema(), [])
  const objectType = schema.data?.types.find((one) => one.slug === typeSlug)
  /**
   * 그래프 지표(밤에 센 값)를 묻나 — 모든 부서 · 모든 칸을 보는 사람만(로그인 정보). 그 밖의 사람에게는
   * 서버가 늘 403 이라, 묻던 때는 상세를 열 때마다 요청 하나와 콘솔 오류가 쌓였다(2026-12-19 점검).
   * 로그인 정보가 없는 자리(시험)에서는 묻지 않는다.
   */
  const graphMetrics = seesEverything(useOptionalAuth()?.user)

  const [editing, setEditing] = useState(false)
  const [label, setLabel] = useState('')
  const [description, setDescription] = useState('')
  const [values, setValues] = useState<PropertyValues>({})
  /**
   * 폼에 담은 값이 **어느 때의 것인가**(그때의 `updated_at`) — 저장할 때 함께 보낸다. 폼은 칸 전부를
   * 실어 보내므로, 안 보내면 연 뒤 다른 사람(AI 포함)이 수정한 칸을 연 때의 값으로 되돌린다.
   */
  const [base, setBase] = useState<string | null>(null)
  /** 저장이 「그 사이 다른 사람이 수정했습니다」(OBJECTS-0162)로 거절됐다 — 다시 불러오게 한다. */
  const [stale, setStale] = useState<Error | null>(null)
  const [error, setError] = useState<Error | null>(null)
  const [watchBusy, setWatchBusy] = useState(false)
  const [saving, setSaving] = useState(false)
  const [confirming, setConfirming] = useState(false)
  /** 방금 저장한 수정의 흐름 밖 변경(ADR 0121) — 저장은 됐다. 다음 수정을 열면 지운다. */
  const [flowWarnings, setFlowWarnings] = useState<FlowWarning[]>([])
  /** 막기에 걸린 저장(FLOWS-0001) — 관리자면 사유를 적고 다시 저장한다. */
  const [refusal, setRefusal] = useState<ReturnType<typeof flowRefusal>>(null)
  const [overrideReason, setOverrideReason] = useState('')

  // 매 렌더 새 배열이면 관계도가 글자 하나 칠 때마다 다시 흔들린다 — 정의가 바뀔 때만.
  // **색의 근거는 묶음이다** — 타입 순서로 주면 열셋째부터 전부 회색이다.
  const colorTypes = useMemo(() => schema.data?.types ?? [], [schema.data])
  const colorGroups = useMemo(() => schema.data?.groups ?? [], [schema.data])
  /** 전개 표의 「타입」 칸 — slug 를 사람이 읽는 이름으로. */
  const typeLabels = useMemo(
    () => Object.fromEntries((schema.data?.types ?? []).map((one) => [one.slug, one.label])),
    [schema.data],
  )
  const row = profile.data?.object
  const defs = profile.data?.properties_schema ?? []
  /** 원 표를 비추는 객체 — 속성·첨부·이력·연도가 없고, 고치는 곳은 그 표의 화면이다. */
  const isSystem = objectType?.kind_class === 'system'
  /**
   * 이 객체 **자신의** 둘레(언급 · 이력)를 물어도 되나 — 타입을 아직 모르면 기다린다. 모르는 채로
   * 그리면 원 표 객체(부서)에도 언급 · 이력을 먼저 물어 404 가 났다(타입이 오면 바로 사라진다).
   */
  const ownSide = objectType !== undefined && !isSystem
  /** 허브가 내려준 객체 — 값은 허브에서 고치고, 여기서는 관계로 가리키기만 한다. */
  const managed = Boolean(objectType?.managed_by)
  /**
   * BOM 전개의 트리 관계(ADR 0040) — **관계 트리만.** 참조 칸 트리(`ref:`)는 칸에 수량을 적을 자리가
   * 없어 모든 줄이 1개라, 펼쳐도 트리 화면과 같은 것을 한 번 더 보일 뿐이다.
   */
  const treeRelation = objectType?.list_view?.tree?.relation ?? ''
  const explodeKind =
    treeRelation && !treeRelation.startsWith('ref:') && !isSystem
      ? (schema.data?.relation_types.find((one) => one.slug === treeRelation) ?? null)
      : null

  /**
   * 계보 패널(ADR 0041) — 이 타입이 어느 계보 관계 종류의 끝(원천 · 파생물)에 설 수 있을 때만.
   * 원 표의 객체는 관계의 끝이지만 개정 · 수정 시각을 이 설치가 적지 않는다.
   */
  const lineageApplies =
    !isSystem &&
    inLineage(typeSlug, schema.data?.relation_types ?? [], schema.data?.interfaces ?? [])

  // 편집을 열 때 지금 값을 담는다. **화면 상태를 서버 값과 따로 두면** 저장을
  // 취소했을 때 어느 쪽이 진짜인지 알 수 없다.
  useEffect(() => {
    if (row && editing) {
      setLabel(row.label)
      setDescription(row.description)
      setValues(row.properties as PropertyValues)
      setBase(row.updated_at)
    }
  }, [row, editing])

  // 합쳐져서 지워진 것이면 **이긴 쪽으로 간다** — 옛 링크가 404 로 끝나지 않게.
  const mergedInto =
    profile.error instanceof ApiError && typeof profile.error.details.merged_into === 'string'
      ? profile.error.details.merged_into
      : null
  useEffect(() => {
    if (mergedInto) navigate(`/o/${typeSlug}/${mergedInto}`, { replace: true })
  }, [mergedInto, navigate, typeSlug])

  // slug 가 바뀐 타입(ADR 0093) · 다른 타입으로 옮긴 객체(ADR 0094)의 옛 주소 — 새 주소로 간다.
  const gone = profile.error instanceof ApiError ? profile.error.details : {}
  const newType =
    typeof gone.renamed_to === 'string'
      ? gone.renamed_to
      : typeof gone.moved_to === 'string'
        ? gone.moved_to
        : null
  const newId = typeof gone.object_id === 'string' ? gone.object_id : objectId
  useEffect(() => {
    if (newType) navigate(`/o/${newType}/${newId}`, { replace: true })
  }, [newType, newId, navigate])

  // **인터페이스 주소로 열었으면 객체의 실제 타입으로 간다**(ADR 0006) — 「설비」 를 가리키는
  // 칸에서 누르면 이 주소가 된다. 고치기 · 이력 · 연도는 타입의 길이라 주소가 타입이어야 한다.
  // 응답이 **지금 주소의 객체**일 때만 본다 — 다른 객체의 응답으로 옮기면 그 타입에 이 id 를 붙인
  // 없는 주소가 된다(위 `ObjectProfilePage`).
  const actualType = row?.id === objectId ? row.type_slug : undefined
  useEffect(() => {
    if (actualType && actualType !== typeSlug) {
      navigate(`/o/${actualType}/${objectId}`, { replace: true })
    }
  }, [actualType, navigate, typeSlug, objectId])

  if (profile.error) {
    // 지운 객체의 주소(OBJECTS-0167) — 「없다」 대신 지웠다는 것과 되살리기(ADR 0106).
    const gone = profile.error instanceof ApiError ? profile.error.details : {}
    if (typeof gone.deleted_at === 'string') {
      return (
        <DeletedNotice
          typeSlug={typeSlug}
          objectId={objectId}
          label={typeof gone.label === 'string' ? gone.label : ''}
          deletedAt={gone.deleted_at}
          canUndelete={gone.can_undelete === true}
          onRestored={profile.reload}
        />
      )
    }
    return <ErrorNotice error={profile.error} />
  }
  if (!profile.data || !row) {
    return profile.loading ? null : <EmptyState title="객체를 찾을 수 없습니다" />
  }
  // 실제 타입의 주소로 옮기는 중 — 인터페이스 주소로 아래 패널(이력 · 연도)을 부르지 않는다.
  if (row.type_slug !== typeSlug) return null

  const fileDefs = defs.filter((def) => def.data_type === 'file')
  /** 문서 속성(ADR 0053) — 본문은 따로 담겨 기본 정보에 서지 않고, 아래에 제 칸으로 선다. */
  const documentDefs = defs.filter((def) => def.data_type === 'document')
  const valueDefs = defs.filter((def) => !isDetached(def.data_type))
  /**
   * 상태 흐름이 있는 칸의 안내(ADR 0121) — 저장된 지금 값에서 갈 수 있는 값. 선택지는 숨기지 않는다
   * (경고만이면 흐름 밖도 저장되고, 막기면 관리자가 사유로 넘는다).
   */
  const actionNames = Object.fromEntries(
    (objectType?.actions ?? []).map((one) => [one.key, one.label]),
  )
  const flowHints = Object.fromEntries(
    (objectType?.flows ?? []).map((flow) => {
      const def = valueDefs.find((one) => one.key === flow.property)
      const current = row.properties[flow.property]
      return [flow.property, flowHint(flow, def?.enum_options ?? [], current, actionNames)]
    }),
  )

  async function save() {
    setError(null)
    setStale(null)
    setSaving(true)
    const reason = refusal?.canOverride ? overrideReason.trim() : ''
    try {
      const saved = await objectApi.update(typeSlug, objectId, {
        label,
        description,
        properties: values,
        ...(base ? { base_updated_at: base } : {}),
        ...(reason ? { flow_override_reason: reason } : {}),
      })
      setEditing(false)
      setRefusal(null)
      setOverrideReason('')
      setFlowWarnings(saved.flow_warnings ?? [])
      profile.reload()
    } catch (caught) {
      // 그 사이 누가 수정했다 — 덮지 않았다. 내 입력은 그대로 두고, 다시 불러올지 묻는다.
      const refused = flowRefusal(caught)
      if (isStaleEdit(caught)) setStale(caught)
      else if (refused) setRefusal(refused)
      else setError(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
    } finally {
      setSaving(false)
    }
  }

  /** 지금 값을 다시 읽는다 — 편집 중이면 폼도 그 값(과 그때)으로 다시 채워진다(위 효과). */
  function reloadStale() {
    setStale(null)
    profile.reload()
  }

  return (
    // **넓게 쓴다.** 768px 한 줄이던 때는 1440 화면의 절반이 비었고, 열세 패널이 같은 무게로
    // 내리 쌓여 이력 · 첨부까지 세 화면을 내려가야 했다(2026-11-05). 본문(이 객체의 내용과 관계)과
    // 오른쪽 단(가리키는 기록 · 다른 이름 · 이력 · 첨부)으로 가르고, 관계도는 맨 아래에 전체 폭으로.
    <div className="mx-auto max-w-screen-2xl space-y-6">
      <PageHeader
        title={shownName(row)}
        description={row.key ? `식별자 ${row.key}` : undefined}
        back={{ to: `/o/${typeSlug}`, label: profile.data.type_label }}
        actions={
          <div className="flex gap-2">
            {/* **관계 목록은 한 단계만 보여 준다.** 그 너머는 그래프에서 — 누구나.
                원 표의 객체(부서 등)에서도 출발한다. */}
            <Button asChild size="sm" variant="outline">
              <Link to={`/graph?focus=${row.id}`}>
                <Waypoints className="mr-1 size-4" />
                그래프에서 보기
              </Link>
            </Button>
            {/* **알림 구독.** 「내가 보던 그게 아직 그대로인가」 를 알 방법이 목록을
                다시 여는 것뿐이면, 사람은 안 열고 옛 값을 들고 회의에 들어간다.
                투영 타입에는 행이 없어 지켜볼 것도 없다. */}
            {!isSystem && (
              <Button
                size="sm"
                variant={profile.data.watching ? 'secondary' : 'outline'}
                aria-pressed={profile.data.watching}
                title={
                  profile.data.watching
                    ? '바뀌면 알림이 옵니다 — 내가 수정한 것은 빼고'
                    : '이것이 바뀌면 알림을 받습니다'
                }
                disabled={watchBusy}
                onClick={() => {
                  setWatchBusy(true)
                  setError(null)
                  objectApi
                    .setWatch(typeSlug, row.id, !profile.data?.watching)
                    .then(() => profile.reload())
                    .catch((caught: unknown) =>
                      setError(caught instanceof Error ? caught : new Error('알 수 없는 오류')),
                    )
                    .finally(() => setWatchBusy(false))
                }}
              >
                {profile.data.watching ? (
                  <Bell className="mr-1 size-4" />
                ) : (
                  <BellOff className="mr-1 size-4" />
                )}
                {profile.data.watching ? '지켜보는 중' : '알림 구독'}
                {profile.data.watcher_count > 1 && (
                  <span className="text-muted-foreground ml-1 text-xs">
                    {profile.data.watcher_count}
                  </span>
                )}
              </Button>
            )}
            {profile.data.can_edit && !editing && (
              <Button
                size="sm"
                variant="outline"
                onClick={() => {
                  setFlowWarnings([])
                  setEditing(true)
                }}
              >
                <Pencil className="mr-1 size-4" />
                수정
              </Button>
            )}
            {profile.data.can_edit && (
              <Button size="sm" variant="outline" onClick={() => setConfirming(true)}>
                <Trash2 className="mr-1 size-4" />
                삭제
              </Button>
            )}
          </div>
        }
      />

      {error && <ErrorNotice error={error} />}
      {/* 지금 위반 중인 데이터 규칙(ADR 0120) — 저장하면 다시 확인한다(저장 때 경고). */}
      {!isSystem && <RuleViolations objectId={row.id} version={row.updated_at} />}
      {/* 방금 저장한 수정이 상태 흐름 밖이었다(ADR 0121) — 저장은 됐다. */}
      <FlowWarningsNotice warnings={flowWarnings} />

      <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_22rem] xl:items-start">
        <div className="min-w-0 space-y-6">
          {managed && (
            <p className="text-muted-foreground text-sm">
              {objectType?.managed_by === 'hub' ? '허브' : objectType?.managed_by}가 내려준
              기준정보입니다 — 값은 허브에서 수정한 뒤 받습니다. 이 설치의 관계(산출 문서 · 참여
              등)는 여기서 잇습니다.
            </p>
          )}

          <section className="space-y-3 rounded-md border p-4">
            <div className="flex flex-wrap items-center gap-3 text-sm">
              <StatusBadge kind="object" value={row.status} />
              {!isSystem && (
                <span className="text-muted-foreground">
                  {/* **NULL 은 전역이다.** 빈 칸으로 두면 「부서가 없다」 로 읽힌다. */}
                  {row.owner_workspace_name ?? row.owner_workspace_slug ?? '전역'}
                </span>
              )}
              {!isSystem && (
                <span className="text-muted-foreground">
                  수정한 때 {shownDateTime(row.updated_at)}
                </span>
              )}
            </div>

            {isSystem ? (
              <p className="text-muted-foreground text-sm">
                {row.description || '원 표의 행입니다.'}
              </p>
            ) : editing ? (
              <div className="space-y-4">
                <div className="space-y-1.5">
                  <Label htmlFor="edit-label">이름</Label>
                  <Input
                    id="edit-label"
                    value={label}
                    onChange={(event) => setLabel(event.target.value)}
                  />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="edit-description">설명</Label>
                  <Textarea
                    id="edit-description"
                    rows={2}
                    value={description}
                    onChange={(event) => setDescription(event.target.value)}
                  />
                </div>

                <PropertyFields
                  defs={valueDefs}
                  values={values}
                  onChange={(next) => {
                    setValues(next)
                    setRefusal(null)
                  }}
                  disabled={saving}
                  view={objectType?.form_view}
                  hints={flowHints}
                />

                {refusal && (
                  <div className="border-destructive/40 space-y-2 rounded-md border p-3 text-sm">
                    <p className="text-destructive">{refusal.message}</p>
                    {refusal.canOverride && (
                      <div className="space-y-1.5">
                        <Label htmlFor="flow-override">관리자 사유</Label>
                        <Textarea
                          id="flow-override"
                          rows={2}
                          value={overrideReason}
                          placeholder="흐름 밖으로 저장하는 까닭 — 기록에 남고 데이터 품질에서 보입니다"
                          onChange={(event) => setOverrideReason(event.target.value)}
                        />
                      </div>
                    )}
                  </div>
                )}

                {stale && (
                  <div className="space-y-2">
                    <ErrorNotice error={stale} />
                    <div className="flex flex-wrap items-center justify-end gap-2 text-sm">
                      <span className="text-muted-foreground">
                        다시 불러오면 지금 입력한 값은 사라집니다.
                      </span>
                      <Button size="sm" variant="outline" onClick={reloadStale}>
                        다시 불러오기
                      </Button>
                    </div>
                  </div>
                )}

                <div className="flex justify-end gap-2">
                  <Button
                    variant="outline"
                    onClick={() => {
                      setEditing(false)
                      setStale(null)
                      setRefusal(null)
                      setOverrideReason('')
                    }}
                    disabled={saving}
                  >
                    취소
                  </Button>
                  <Button
                    onClick={save}
                    disabled={
                      saving ||
                      !label.trim() ||
                      Boolean(refusal && (!refusal.canOverride || !overrideReason.trim()))
                    }
                  >
                    {refusal?.canOverride ? '사유와 함께 저장' : '저장'}
                  </Button>
                </div>
              </div>
            ) : (
              <ReadOnlyProperties
                defs={valueDefs}
                values={row.properties}
                refLabels={refNames(row)}
                note={row.description}
                view={objectType?.detail_view}
              />
            )}
            {/* 열람 제한(ADR 0112) — 빈 칸과 「못 보는 칸」 이 같아 보이면 값이 없는 줄로 안다. */}
            {(row.hidden_properties ?? []).length > 0 && (
              <p className="text-muted-foreground mt-4 flex items-start gap-1.5 text-xs">
                <EyeOff className="mt-0.5 size-3.5 shrink-0" />
                <span>
                  볼 수 없는 칸 {row.hidden_properties?.length}개 —{' '}
                  {row.hidden_properties?.join(', ')}. 열람 제한으로 정한 부서만 봅니다.
                </span>
              </p>
            )}
          </section>

          {isSystem && (
            <p className="text-muted-foreground text-sm">
              이 객체는 다른 표(원 표)를 비춥니다. 이름과 내용은 그 표의 화면에서 수정합니다 —
              여기서는 이것을 가리키는 관계만 봅니다.
            </p>
          )}

          {/* 문서 — 백서 · 위키 페이지. 이 객체의 내용이라 본문에, 기본 정보 바로 아래. */}
          {documentDefs.map((def) => (
            <DocumentPanel
              key={def.key}
              typeSlug={typeSlug}
              objectId={objectId}
              def={def}
              onSaved={profile.reload}
            />
          ))}

          {/* **연도를 쓰는 축에서만 나온다.** 없는 것을 있는 척하지 않는다. */}
          {objectType?.temporal_kind === 'yearly' && (
            <ObjectYears typeSlug={typeSlug} objectId={objectId} canEdit={profile.data.can_edit} />
          )}

          {/* 롤업 — 트리와 롤업 정의가 있는 타입에서만. 정의가 없으면 빈 목록이라 안 뜬다. */}
          {objectType?.list_view?.tree?.relation &&
            (objectType.list_view.rollups?.length ?? 0) > 0 && (
              <RollupPanel
                typeSlug={typeSlug}
                objectId={objectId}
                reloadKey={profile.data}
                asOf={asOf}
              />
            )}

          {/* BOM 전개 — 관계 트리가 있는 타입에서만. 접어 두고 펼칠 때 센다(큰 BOM 을 열 때마다 세지
          않게). 기준일은 위 롤업 · 아래 관련 객체와 같은 값이다. */}
          {explodeKind && (
            <ExplodePanel
              typeSlug={typeSlug}
              objectId={objectId}
              relationLabel={explodeKind.label}
              asOf={asOf}
              onAsOf={setAsOf}
              periodic={Boolean(explodeKind.effectivity)}
              typeLabels={typeLabels}
              reloadKey={relationsChanged}
            />
          )}

          {/* 계보 — 계보 관계 종류의 끝에 설 수 있는 타입에서만. 접어 두고 펼칠 때 읽는다. 이 객체를
          수정하면(개정이 바뀌면 아래가 낡음이 된다) · 관계를 수정하면 다시 읽는다. */}
          {lineageApplies && (
            <LineagePanel
              typeSlug={typeSlug}
              objectId={objectId}
              defs={defs}
              reloadKey={`${row.updated_at}|${relationsChanged}`}
              onRepinned={profile.reload}
            />
          )}

          <RelatedObjects
            typeSlug={typeSlug}
            objectId={objectId}
            objectLabel={shownName(row)}
            objectTypeSlug={row.type_slug}
            related={profile.data.related}
            relationTypes={schema.data?.relation_types ?? []}
            canEdit={profile.data.can_link ?? profile.data.can_edit}
            onChanged={() => {
              profile.reload()
              setRelationsChanged((count) => count + 1)
            }}
            asOf={asOf}
            onAsOf={setAsOf}
            allPeriods={allPeriods}
            onAllPeriods={setAllPeriods}
            // 원 표를 비추는 타입(부서 · 계정)은 제안의 끝이 되지 않는다(ADR 0042) — 정의를 받기 전에는
            // 어느 쪽인지 몰라 묻지 않는다(원 표 객체에 물으면 404 가 잠깐 뜬다).
            proposals={Boolean(objectType) && !isSystem}
            foldOwnFields
          />

          {/* 기록 요약 — 이 타입을 기준(축)으로 가진 지표가 있으면(ADR 0022). 없으면 안 그린다. */}
          {!isSystem && <AxisProfile typeSlug={typeSlug} objectId={objectId} />}

          {/* 그래프 지표 — 밤에 센 기대는 수 · 다리 역할 · 무리 · 비슷한 것(ADR 0067). 센 것이 없으면 안 그린다. */}
          {!isSystem && graphMetrics && (
            <GraphMetricsPanel
              objectId={objectId}
              relationLabels={Object.fromEntries(
                (schema.data?.relation_types ?? []).map((one) => [one.slug, one.label]),
              )}
            />
          )}

          {/* 비슷한 기록 — 축 태그(참조 칸)가 있는 기록 타입에서만(ADR 0022). */}
          {objectType?.usage === 'log' && defs.some((one) => one.data_type === 'object_ref') && (
            <SimilarRecords typeSlug={typeSlug} objectId={objectId} />
          )}

          {/* **속성이 둘이면 첨부 목록도 둘이다.** 안 가르면 「도면」 칸에
          「시험성적서」 가 섞여 보이고, 그 목록은 무엇도 말해 주지 못한다. 칸의 첨부는 이 객체의
          내용이라 본문에 선다. */}
          {fileDefs.map((def) => (
            <AttachmentList
              key={def.key}
              ownerTable="objects"
              ownerId={row.id}
              ownerField={def.key}
              title={def.label}
              workspaceSlug={row.owner_workspace_slug}
              canEdit={profile.data?.can_edit ?? false}
              accept={def.accept}
            />
          ))}
        </div>

        {/* 오른쪽 단 — 이 객체 **둘레의** 것. 좁은 화면(xl 아래 — 사이드바 240px 를 빼면 본문이 360px 로 찌그러진다)에서는 본문 아래로 내려간다. */}
        <aside className="min-w-0 space-y-6" aria-label="둘레">
          {/* 행동(ADR 0121 2단계) — 정해 둔 변경 묶음을 미리 보기 뒤에 실행. 없으면 안 선다. */}
          {!isSystem && (
            <ObjectActions objectId={row.id} version={row.updated_at} onDone={profile.reload} />
          )}
          {/* 상태 흐름(ADR 0121) — 지금 값 · 그 값이 된 때 · 갈 수 있는 값. 없으면 안 선다. */}
          {!isSystem && <ObjectFlows objectId={row.id} version={row.updated_at} />}
          <LogCounts objectId={objectId} counts={profile.data.log_counts ?? []} />

          {/* 이 객체를 언급한 문서 — 링크(ADR 0053)와 연결한 이름 · 확인 전(ADR 0122). 없으면
              안 선다. */}
          {ownSide && <ObjectMentions objectId={objectId} reloadKey={profile.data} />}

          {/* 이 객체가 쓰인 장표 — 주제이거나 마지막으로 열었을 때 실렸거나(ADR 0037). 없으면 안 선다. */}
          <UsedInSlides objectId={objectId} />

          {/* 다른 이름 — 원 표의 객체에는 없다(그 표가 이름을 갖는다). */}
          {!isSystem && (
            <AliasesPanel
              typeSlug={typeSlug}
              objectId={objectId}
              aliases={row.aliases ?? []}
              externalIds={row.external_ids ?? {}}
              canEdit={profile.data.can_edit}
              onChanged={profile.reload}
            />
          )}

          {/* 이 값이 어디서 왔나 — 상세가 다시 읽힐 때마다 이력도 다시(관계 변경은 updated_at 을
          안 건드리므로 응답 객체 자체를 키로 쓴다). 원 표의 객체는 이력이 그 표에 있다. */}
          {ownSide && (
            <ObjectHistory
              typeSlug={typeSlug}
              objectId={objectId}
              defs={defs}
              current={{
                key: row.key,
                label: row.label,
                status: row.status,
                properties: row.properties,
                description: row.description,
                valid_from_year: row.valid_from_year,
                valid_to_year: row.valid_to_year,
              }}
              refLabels={refNames(row)}
              canEdit={profile.data.can_edit}
              baseUpdatedAt={row.updated_at}
              onRestored={profile.reload}
              reloadKey={profile.data}
            />
          )}

          {/* 속성으로 정해지지 않은 첨부. 자리를 안 나눠 쓰는 경우다. 원 표의 객체에는 없다. */}
          {!isSystem && (
            <AttachmentList
              ownerTable="objects"
              ownerId={row.id}
              workspaceSlug={row.owner_workspace_slug}
              canEdit={profile.data.can_edit}
              title={fileDefs.length > 0 ? '그 밖의 첨부' : '첨부'}
              // 칸별 첨부는 위의 목록들이 보인다 — 여기서 또 보이면 같은 파일이 두 번 선다. 문서의
              // 그림(ADR 0056)은 그 문서의 「이 문서의 그림」 이 보인다.
              excludeFields={[...fileDefs, ...documentDefs].map((def) => def.key)}
              compact
            />
          )}
        </aside>
      </div>

      {/* 상세를 떠나지 않고 보는 관계도 — 관계가 없으면 안 그린다. 전체 폭이어야 이름이 읽힌다. */}
      <GraphPanel objectId={objectId} types={colorTypes} groups={colorGroups} asOf={asOf} />

      {confirming && (
        <ObjectDeleteDialog
          typeSlug={typeSlug}
          typeLabel={profile.data.type_label}
          object={row}
          onClose={() => setConfirming(false)}
          onDone={(into) => {
            setConfirming(false)
            navigate(into ? `/o/${typeSlug}/${into}` : `/o/${typeSlug}`, { replace: true })
          }}
        />
      )}
    </div>
  )
}

function ReadOnlyProperties({
  defs,
  values,
  refLabels,
  note,
  view,
}: {
  defs: PropertyDef[]
  values: Record<string, unknown>
  refLabels: Record<string, string>
  note: string
  /** **폼과 같은 묶음을 쓴다.** 두 벌로 두면 갈리고, 갈린 것은 한쪽만 고쳐진다. */
  view?: SectionView
}) {
  const groups = groupBySection(defs, view)

  return (
    <div className="space-y-4">
      {note && <p className="text-sm whitespace-pre-wrap">{note}</p>}
      {defs.length === 0 ? (
        <p className="text-muted-foreground text-sm">
          이 타입에는 아직 속성이 없습니다. 온톨로지 관리에서 정의하면 여기에 나타납니다.
        </p>
      ) : (
        groups.map((group) => (
          <div key={group.name || '__none__'} className="space-y-1.5">
            {group.name && (
              <p className="text-muted-foreground text-xs font-medium">{group.name}</p>
            )}
            <dl
              className={
                // 뷰가 열 수를 안 정했으면 폭에 맞춰 편다 — 정했으면(1열 포함) 그대로 따른다.
                group.auto
                  ? 'grid gap-x-8 gap-y-3 sm:grid-cols-2 xl:grid-cols-3'
                  : group.columns === 3
                    ? 'grid gap-x-8 gap-y-3 sm:grid-cols-3'
                    : group.columns === 1
                      ? 'grid gap-y-3'
                      : 'grid gap-x-8 gap-y-3 sm:grid-cols-2'
              }
            >
              {group.defs.map((def) => (
                // 긴 글은 한 줄을 다 쓴다 — 좁은 칸에 갇히면 증상 · 수리 내역이 열 줄로 꺾인다.
                <div key={def.key} className={def.data_type === 'text_long' ? 'col-span-full' : ''}>
                  <dt className="text-muted-foreground text-xs">
                    {def.label}
                    {def.unit && ` (${def.unit})`}
                  </dt>
                  <dd className="text-sm break-words whitespace-pre-wrap">
                    <PropertyValue def={def} value={values[def.key]} refLabels={refLabels} />
                  </dd>
                </div>
              ))}
            </dl>
          </div>
        ))
      )}
    </div>
  )
}

/** 숫자는 세 자리마다 쉼표 — `1250000` 은 백만인지 천만인지 세어야 읽힌다. 숫자 칸은 모두 단위가 있다. */
function numberText(value: unknown): string | null {
  const number = typeof value === 'number' ? value : typeof value === 'string' ? Number(value) : NaN
  if (value === '' || !Number.isFinite(number)) return null
  return number.toLocaleString('ko-KR', { maximumFractionDigits: 20 })
}

/**
 * 읽기 칸의 값 하나 — **참조 칸은 누르면 그 객체로 간다**(인터페이스를 가리키는 칸이면 상세가 실제
 * 타입으로 옮긴다, ADR 0006). 예전에는 글자뿐이라 같은 객체를 아래 「관련 객체」 에서 다시 찾아 눌렀다.
 */
function PropertyValue({
  def,
  value,
  refLabels,
}: {
  def: PropertyDef
  value: unknown
  refLabels: Record<string, string>
}) {
  if (def.data_type === 'url' && typeof value === 'string' && value) {
    return (
      <a className="hover:underline" href={value} target="_blank" rel="noreferrer">
        {value}
      </a>
    )
  }
  if (def.data_type === 'object_ref' && def.ref_type_slug) {
    const ids = (Array.isArray(value) ? value : [value]).filter(
      (one): one is string => typeof one === 'string' && one !== '',
    )
    if (ids.length > 0) {
      return (
        <>
          {ids.map((id, index) => (
            <span key={id}>
              {index > 0 && ', '}
              {refLabels[id] ? (
                <Link
                  // 글자와 똑같아 보이면 누를 수 있는 줄 모른다 — 옅은 밑줄로 말한다.
                  className="decoration-muted-foreground/50 hover:decoration-foreground underline underline-offset-4"
                  to={`/o/${def.ref_type_slug}/${id}`}
                >
                  {refLabels[id]}
                </Link>
              ) : (
                // 못 찾은 객체는 링크를 걸지 않는다 — 누르면 404 다.
                propertyText(def, id, refLabels)
              )}
            </span>
          ))}
        </>
      )
    }
  }
  if (def.data_type === 'number') {
    const items = Array.isArray(value) ? value : [value]
    const texts = items.map(numberText)
    if (items.length > 0 && texts.every((one) => one !== null)) return <>{texts.join(', ')}</>
  }
  return <>{propertyText(def, value, refLabels)}</>
}
