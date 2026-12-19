/**
 * 변경 이력 — **「작년엔 뭐였지」 에 이 화면에서 답한다.**
 *
 * 언제·누가·어느 칸을 무엇에서 무엇으로. 관계가 걸리고 끊긴 것도 같은 줄에 선다.
 * 값 기록을 누르면 **그 시점의 값 전체**가 지금 값과 나란히 뜨고, 고칠 수 있는
 * 사람에게는 「이 값으로 복원」 가 선다 — 저장과 같은 검증을 거치므로, 그때
 * 가리키던 것이 지워졌으면 서버가 막고 이유를 말한다. 그 말은 창 안에 그대로 뜬다.
 *
 * **쪽으로 읽는다** — 공통 부품처럼 많이 이어진 객체는 관계 기록이 수만 건이라, 전부를 한 번에
 * 받으면 열 때마다 수십 MB 다(2026-12-19 점검). 최근 것부터 한 쪽씩 받고, 값 기록 · 관계 기록이
 * 둘 다 있으면 갈래를 골라 따로 넘긴다.
 */

import { useMemo, useState } from 'react'
import { ChevronDown, ChevronRight, History, Layers, Loader2, RotateCcw } from 'lucide-react'

import { objectApi } from '@/modules/objects/api'
import { BulkUndoDialog } from '@/modules/objects/BulkUndoDialog'
import type {
  Evidence,
  HistoryEntry,
  HistoryKind,
  HistoryPage,
  Snapshot,
} from '@/modules/objects/api'
import { hasPeriod, periodText } from '@/modules/objects/periods'
import { isStaleEdit } from '@/modules/objects/staleEdit'
import { propertyText } from '@/modules/objects/PropertyFields'
import type { PropertyDef } from '@/modules/ontology/api'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { Badge } from '@/shared/components/ui/badge'
import { Button } from '@/shared/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/shared/components/ui/dialog'
import { useResource } from '@/shared/hooks/useResource'
import { shownDateTime } from '@/shared/lib/datetime'
import { isDetached } from '@/modules/ontology/kinds'

interface ObjectHistoryProps {
  typeSlug: string
  objectId: string
  defs: PropertyDef[]
  /** 지금 값 — 「그때」 와 나란히 놓는다. */
  current: Snapshot
  refLabels: Record<string, string>
  canEdit: boolean
  /**
   * 「지금」 을 그린 객체의 `updated_at` — 되돌릴 때 함께 보낸다. 그 사이 누가 수정했으면 서버가 덮지
   * 않고 거절한다(OBJECTS-0162).
   */
  baseUpdatedAt?: string
  /** 되돌린 뒤 — 상세를 다시 읽는다. */
  onRestored: () => void
  /** 상세가 다시 읽힐 때마다 바뀌는 값(응답 객체) — 이력도 같이 다시 읽는다. */
  reloadKey: unknown
}

const ACTION_LABEL: Record<string, string> = {
  'object.create': '만듦',
  'object.update': '고침',
  'object.delete': '지움',
  'object.merge': '합침',
  // 행동(ADR 0121 2단계) — 정해 둔 변경 묶음 하나. 사유 칸에 「행동: 이름」 이 선다.
  'object.action': '행동 실행',
  // 지운 객체 되살리기(ADR 0106).
  'object.undelete': '되살림',
  'object.relation.add': '관계 맺음',
  'object.relation.update': '관계 고침',
  'object.relation.remove': '관계 끊음',
  'object.attachment.add': '첨부 추가',
  'object.attachment.remove': '첨부 삭제',
  // 문서 속성(ADR 0053) — 판이 하나 올랐다. 옛 판은 그 문서의 「판 이력」 에서 연다.
  'object.document': '문서 수정',
  // 문서 속 이름(ADR 0122) — 이 객체의 문서에서 찾은 이름을 연결 · 아님으로 정했다.
  // 값은 그대로라 그 시점의 값이 없다. 사유 칸에 「「적힌 말」 → 타입 「이름」: 전 → 후」 가 선다.
  'mention.decide': '문서 속 이름',
  // 계보(ADR 0041) — 원천 관계의 고정을 원천의 지금 값으로 바꾼 기록. 양 끝의 이력에 선다.
  'lineage.repin': '다시 고정',
  // 제안된 관계(ADR 0042) — 관계 기록과 같은 모양(양 끝)으로 양 끝의 이력에 선다. 확정으로 생긴
  // 관계는 「관계 맺음」 이 따로 선다.
  'relation.propose': '관계 제안',
  'relation.proposal.update': '제안 수정',
  'relation.proposal.accept': '제안 확정',
  'relation.proposal.reject': '제안 거절',
  'relation.proposal.reopen': '제안 다시 열기',
  'relation.proposal.withdraw': '제안 철회',
}

const FIXED_LABEL: Record<string, string> = {
  key: '식별자',
  label: '이름',
  description: '설명',
  status: '상태',
  valid_from_year: '시작 연도',
  valid_to_year: '끝 연도',
  // 서버가 id 를 이름으로 바꿔 보낸다 — 부서 이름은 바뀌므로 기록은 id 로 남는다.
  owner_workspace_id: '소유 부서',
}

/**
 * 관계 수정 기록에서 보이는 칸 — 유효 기간(ADR 0039)과 근거, 다시 고정(ADR 0041)의 고정 개정 ·
 * 고정 시각, 제안 수정(ADR 0042)의 확신도.
 */
const RELATION_FIELDS = [
  'valid_from',
  'valid_to',
  'evidence_note',
  'pinned_revision',
  'pinned_at',
  'confidence',
] as const
type RelationField = (typeof RELATION_FIELDS)[number]
const RELATION_FIELD_LABEL: Record<RelationField, string> = {
  valid_from: '시작일',
  valid_to: '끝날',
  evidence_note: '근거',
  pinned_revision: '고정 개정',
  pinned_at: '고정 시각',
  // 제안의 수정(ADR 0042) — 더 높은 확신도로 같은 제안이 다시 오면 근거 · 확신도가 바뀐다.
  confidence: '확신도',
}

/** 관계 칸의 값 — 고정 시각은 시각으로 읽히게(저장은 ISO 글자). 빈 값은 「비어 있음」. */
function relationValueText(field: RelationField, value: unknown): string {
  if (value === null || value === undefined || value === '') return '비어 있음'
  if (field === 'pinned_at' && typeof value === 'string') return shownDateTime(value)
  return String(value)
}

/** 처음에 보여 줄 줄 수. 그 위는 「더 보기」. */
const FIRST_PAGE = 10
/** 서버에서 한 번에 받는 줄 수 — 받은 것을 다 보였는데 더 있으면 다음 쪽을 받는다. */
const PAGE = 50

/** 갈래 단추 — 값 기록 · 관계 기록이 둘 다 있을 때만 선다. */
const KIND_LABEL: [HistoryKind, string][] = [
  ['all', '전체'],
  ['object', '값 기록'],
  ['relation', '관계 기록'],
]

/** 첫 쪽 뒤로 이어 받은 줄 — `base` 는 그때의 첫 쪽(다시 읽히면 버린다). */
interface Tail {
  base: HistoryPage
  items: HistoryEntry[]
  next: string | null
}

export function ObjectHistory({
  typeSlug,
  objectId,
  defs,
  current,
  refLabels,
  canEdit,
  baseUpdatedAt,
  onRestored,
  reloadKey,
}: ObjectHistoryProps) {
  const [kind, setKind] = useState<HistoryKind>('all')
  const history = useResource(
    () => objectApi.history(typeSlug, objectId, { kind, limit: PAGE }),
    [typeSlug, objectId, reloadKey, kind],
  )
  const [expanded, setExpanded] = useState(false)
  const [tail, setTail] = useState<Tail | null>(null)
  const [loadingMore, setLoadingMore] = useState(false)
  const [moreError, setMoreError] = useState<Error | null>(null)
  const [picked, setPicked] = useState<HistoryEntry | null>(null)
  const [undoBatch, setUndoBatch] = useState<string | null>(null)
  const byKey = useMemo(() => new Map(defs.map((def) => [def.key, def])), [defs])

  const labelOf = (field: string): string => {
    if (field.startsWith('properties.')) {
      const key = field.slice('properties.'.length)
      return byKey.get(key)?.label ?? key
    }
    // 붙이고 뗀 첨부 — 자리 없는 것은 `attachments._`(「그 밖의 첨부」).
    if (field.startsWith('attachments.')) {
      const key = field.slice('attachments.'.length)
      return key === '_' ? '그 밖의 첨부' : `${byKey.get(key)?.label ?? key} (첨부)`
    }
    return FIXED_LABEL[field] ?? field
  }
  const textOf = (field: string, value: unknown): string => {
    if (value === null || value === undefined || value === '') return '—'
    if (field.startsWith('properties.')) {
      const def = byKey.get(field.slice('properties.'.length))
      if (def) return propertyText(def, value, refLabels)
    }
    return String(value)
  }

  if (history.error) return <ErrorNotice error={history.error} />
  const first = history.data
  // 이어 받은 줄은 **그 첫 쪽에 붙은 것만** — 상세가 다시 읽혀 첫 쪽이 바뀌면(갈래를 바꿨거나 복원
  // 뒤) 버린다. 그 사이에 온 늦은 응답도 여기서 버려진다.
  const more = tail && tail.base === first ? tail : null
  const entries = first ? [...first.items, ...(more?.items ?? [])] : []
  const nextBefore = more ? more.next : (first?.next_before ?? null)
  const total = first?.total ?? 0
  const counts = first?.counts ?? {}
  const byKind: Record<HistoryKind, number> = {
    all: (counts.object ?? 0) + (counts.relation ?? 0),
    object: counts.object ?? 0,
    relation: counts.relation ?? 0,
  }
  const shown = expanded ? entries : entries.slice(0, FIRST_PAGE)
  // 받은 것을 다 보이고 있는데 서버에 더 있다 — 다음 쪽을 받는다.
  const canLoad = nextBefore !== null && (expanded || entries.length <= FIRST_PAGE)

  async function loadMore() {
    if (!first || nextBefore === null) return
    const base = first
    setLoadingMore(true)
    setMoreError(null)
    try {
      const page = await objectApi.history(typeSlug, objectId, {
        kind,
        before: nextBefore,
        limit: PAGE,
      })
      setTail((was) => ({
        base,
        items: [...(was && was.base === base ? was.items : []), ...page.items],
        next: page.next_before,
      }))
      setExpanded(true)
    } catch (caught) {
      setMoreError(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
    } finally {
      setLoadingMore(false)
    }
  }

  return (
    <section className="space-y-2">
      <h2 className="flex items-center gap-2 text-sm font-medium">
        <History className="size-4" />
        변경 이력
        <span className="text-muted-foreground font-normal tabular-nums">
          {byKind.all.toLocaleString()}
        </span>
      </h2>
      {/* 값 기록 · 관계 기록이 둘 다 있을 때 — 관계가 수만 건인 객체에서 값 기록이 묻히지 않게. */}
      {((byKind.object > 0 && byKind.relation > 0) || kind !== 'all') && (
        <div className="flex flex-wrap gap-1" role="group" aria-label="이력 갈래">
          {KIND_LABEL.map(([value, label]) => (
            <Button
              key={value}
              size="sm"
              variant={kind === value ? 'secondary' : 'ghost'}
              aria-pressed={kind === value}
              onClick={() => {
                setKind(value)
                setExpanded(false)
                setMoreError(null)
              }}
            >
              {label}
              <span className="text-muted-foreground ml-1 tabular-nums">
                {byKind[value].toLocaleString()}
              </span>
            </Button>
          ))}
        </div>
      )}
      {history.loading && entries.length === 0 && (
        <p className="text-muted-foreground text-sm">읽는 중…</p>
      )}
      {!history.loading && entries.length === 0 && (
        <p className="text-muted-foreground text-sm">기록이 없습니다.</p>
      )}
      {shown.length > 0 && (
        <ol className="divide-y rounded-md border text-sm">
          {shown.map((one) => {
            const fields = Object.keys(one.changes)
            // 문서의 판은 값이 아니라 그 시점의 값이 없다 — 옛 판은 문서의 「판 이력」 에서.
            // 문서 속 이름의 판단도 값을 바꾸지 않는다.
            const clickable =
              one.kind === 'object' && !one.document && one.action !== 'mention.decide'
            return (
              <li key={one.id}>
                <button
                  type="button"
                  disabled={!clickable}
                  onClick={() => setPicked(one)}
                  className="hover:bg-muted/60 flex w-full items-start gap-3 px-3 py-2 text-left disabled:cursor-default disabled:hover:bg-transparent"
                  title={clickable ? '그 시점의 값 보기' : undefined}
                >
                  <span className="text-muted-foreground w-32 shrink-0 text-xs tabular-nums">
                    {shownDateTime(one.at)}
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="flex flex-wrap items-center gap-1.5">
                      <Badge variant={one.kind === 'relation' ? 'outline' : 'secondary'}>
                        {ACTION_LABEL[one.action] ?? one.action}
                      </Badge>
                      <span className="text-muted-foreground text-xs">{one.actor_label}</span>
                      {one.reason && (
                        <span className="text-muted-foreground text-xs">· {one.reason}</span>
                      )}
                    </span>
                    {one.document && (
                      <span className="mt-0.5 block text-xs tabular-nums">
                        「
                        {defs.find((def) => def.key === one.document?.key)?.label ??
                          one.document.key}
                        」 판 {one.document.revision} · {(one.document.chars ?? 0).toLocaleString()}
                        자
                        {one.document.via && (
                          <span className="text-amber-800 dark:text-amber-300">
                            {' '}
                            · 토큰 「{one.document.via}」
                          </span>
                        )}
                        {one.document.note && ` · ${one.document.note}`}
                      </span>
                    )}
                    {one.relation && (
                      <span className="mt-0.5 block text-xs">
                        {one.relation.outgoing ? '→' : '←'}{' '}
                        {one.relation.other_label || '(이름 없음)'}{' '}
                        <span className="text-muted-foreground">({one.relation.relation})</span>
                        {/* 유효 기간(ADR 0039) — 기간을 달리한 같은 관계가 여럿일 때 어느 것인지. */}
                        {hasPeriod(one.relation.valid_from, one.relation.valid_to) && (
                          <span className="text-muted-foreground">
                            {' '}
                            · {periodText(one.relation.valid_from, one.relation.valid_to)}
                          </span>
                        )}
                      </span>
                    )}
                    {/* 관계를 수정한 기록 — 기간 · 근거의 앞뒤(속성은 관련 객체에서 본다). */}
                    {one.relation &&
                      RELATION_FIELDS.filter((key) => one.relation?.changed?.[key]).map((key) => (
                        <span key={key} className="mt-0.5 block truncate text-xs">
                          <span className="text-muted-foreground">{RELATION_FIELD_LABEL[key]}</span>{' '}
                          <span className="line-through opacity-60">
                            {relationValueText(key, one.relation?.changed?.[key]?.before)}
                          </span>{' '}
                          → {relationValueText(key, one.relation?.changed?.[key]?.after)}
                        </span>
                      ))}
                    {fields.length > 0 && (
                      <span className="mt-0.5 block space-y-0.5 text-xs">
                        {fields.slice(0, 4).map((field) => (
                          <span key={field} className="block truncate">
                            <span className="text-muted-foreground">{labelOf(field)}</span>{' '}
                            <span className="line-through opacity-60">
                              {textOf(field, one.changes[field].before)}
                            </span>{' '}
                            → {textOf(field, one.changes[field].after)}
                          </span>
                        ))}
                        {fields.length > 4 && (
                          <span className="text-muted-foreground block">
                            … 외 {fields.length - 4}칸
                          </span>
                        )}
                      </span>
                    )}
                  </span>
                  {clickable && (
                    <ChevronRight className="text-muted-foreground mt-1 size-4 shrink-0" />
                  )}
                </button>
                {one.evidence && <EvidenceLine evidence={one.evidence} />}
                {one.run && <RunLine run={one.run} />}
              </li>
            )
          })}
        </ol>
      )}
      {entries.length > FIRST_PAGE && !expanded && (
        <Button size="sm" variant="ghost" onClick={() => setExpanded(true)}>
          <ChevronDown className="mr-1 size-3.5" />
          {entries.length - FIRST_PAGE}개 더 보기
        </Button>
      )}
      {canLoad && (
        <Button
          size="sm"
          variant="ghost"
          disabled={loadingMore || history.loading}
          onClick={() => void loadMore()}
        >
          {loadingMore ? (
            <Loader2 className="mr-1 size-3.5 animate-spin" />
          ) : (
            <ChevronDown className="mr-1 size-3.5" />
          )}
          더 보기 · 남은 {Math.max(total - entries.length, 0).toLocaleString()}개
        </Button>
      )}
      {moreError && <ErrorNotice error={moreError} />}

      {picked?.snapshot && (
        <SnapshotDialog
          entry={picked}
          snapshot={picked.snapshot}
          current={current}
          defs={defs}
          refLabels={refLabels}
          canEdit={canEdit}
          isLatest={entries[0]?.id === picked.id}
          onClose={() => setPicked(null)}
          onUndoBatch={(batchId) => {
            setPicked(null)
            setUndoBatch(batchId)
          }}
          onRestore={async () => {
            try {
              await objectApi.restore(typeSlug, objectId, picked.id, baseUpdatedAt)
            } catch (caught) {
              // 그 사이 누가 수정했다 — 지금 값을 다시 읽어 창의 「지금」 을 새로 하고, 거절의 말은
              // 창에 남긴다(다시 누르면 새로 읽은 때로 보낸다).
              if (isStaleEdit(caught)) onRestored()
              throw caught
            }
            setPicked(null)
            onRestored()
          }}
        />
      )}

      {undoBatch && (
        <BulkUndoDialog
          typeSlug={typeSlug}
          batchId={undoBatch}
          onClose={() => setUndoBatch(null)}
          onApplied={onRestored}
        />
      )}
    </section>
  )
}

interface SnapshotDialogProps {
  entry: HistoryEntry
  snapshot: Snapshot
  current: Snapshot
  defs: PropertyDef[]
  refLabels: Record<string, string>
  canEdit: boolean
  /** 가장 최근 기록 = 지금 값. 되돌릴 것이 없다. */
  isLatest: boolean
  onClose: () => void
  onRestore: () => Promise<void>
  /** 일괄 수정으로 같이 바뀐 기록이면 — 그 묶음을 통째로 되돌린다. */
  onUndoBatch: (batchId: string) => void
}

/** 그때와 지금을 나란히 — 다른 칸만 진하게. */
function SnapshotDialog({
  entry,
  snapshot,
  current,
  defs,
  refLabels,
  canEdit,
  isLatest,
  onClose,
  onRestore,
  onUndoBatch,
}: SnapshotDialogProps) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<Error | null>(null)

  const rows = useMemo(() => {
    const out: { label: string; was: string; now: string; differs: boolean }[] = []
    const year = (value: number | null | undefined) =>
      value === null || value === undefined ? null : String(value)
    const fixed: [string, string | null, string | null][] = [
      ['식별자', snapshot.key, current.key],
      ['이름', snapshot.label, current.label],
      ['설명', snapshot.description || null, current.description || null],
      ['상태', snapshot.status, current.status],
      ['시작 연도', year(snapshot.valid_from_year), year(current.valid_from_year)],
      ['끝 연도', year(snapshot.valid_to_year), year(current.valid_to_year)],
    ]
    for (const [label, then, now] of fixed) {
      out.push({ label, was: then ?? '—', now: now ?? '—', differs: then !== now })
    }
    for (const def of defs) {
      if (isDetached(def.data_type)) continue
      const then = propertyText(def, snapshot.properties[def.key], refLabels)
      const now = propertyText(def, current.properties[def.key], refLabels)
      out.push({ label: def.label, was: then, now, differs: then !== now })
    }
    // 지금은 정의가 없는 칸 — 되돌릴 때 빠진다고 말한다.
    for (const key of Object.keys(snapshot.properties)) {
      if (!defs.some((def) => def.key === key)) {
        out.push({
          label: `${key} (지금은 없는 속성)`,
          was: String(snapshot.properties[key]),
          now: '—',
          differs: true,
        })
      }
    }
    return out
  }, [snapshot, current, defs, refLabels])

  const changed = rows.filter((one) => one.differs).length

  async function run() {
    setBusy(true)
    setError(null)
    try {
      await onRestore()
    } catch (caught) {
      // **창을 닫지 않는다.** 서버가 막은 이유가 여기 떠야 사람이 무엇을 고칠지 안다.
      setError(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>{shownDateTime(entry.at)} 시점의 값</DialogTitle>
          <DialogDescription>
            {entry.actor_label}이(가) {ACTION_LABEL[entry.action] ?? entry.action} 직후의 값입니다.
            {isLatest
              ? ' 가장 최근 기록이라 지금 값과 같습니다.'
              : changed > 0
                ? ` 지금과 다른 칸 ${changed}개.`
                : ' 지금 값과 같습니다.'}
          </DialogDescription>
        </DialogHeader>

        <table className="w-full text-sm">
          <thead className="text-muted-foreground text-xs">
            <tr>
              <th className="py-1 text-left font-normal">칸</th>
              <th className="py-1 text-left font-normal">그때</th>
              <th className="py-1 text-left font-normal">지금</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((one) => (
              <tr
                key={one.label}
                className={`border-t ${one.differs ? 'font-medium' : 'text-muted-foreground'}`}
              >
                <td className="py-1 pr-3 whitespace-nowrap">{one.label}</td>
                <td className="max-w-48 truncate py-1 pr-3" title={one.was}>
                  {one.was}
                </td>
                <td className="max-w-48 truncate py-1" title={one.now}>
                  {one.now}
                </td>
              </tr>
            ))}
          </tbody>
        </table>

        {error && <ErrorNotice error={error} />}

        {/* **한 건만 되돌리면 나머지는 틀린 값으로 남는다.** 여럿 골라 고친 기록이면
            그때 같이 바뀐 것을 한 번에 돌리는 길을 여기 둔다 — 틀린 값을 발견하는
            자리가 대개 이 이력이다. */}
        {canEdit && entry.batch && (
          <div className="bg-muted/50 flex flex-wrap items-center justify-between gap-2 rounded-md px-3 py-2 text-sm">
            <span>
              일괄 수정으로 <strong>{entry.batch.size}건</strong>이 함께 바뀐 기록입니다.
            </span>
            <Button
              size="sm"
              variant="outline"
              onClick={() => onUndoBatch((entry.batch as { id: string }).id)}
            >
              <Layers className="mr-1 size-3.5" />
              함께 바뀐 {entry.batch.size}건 복원
            </Button>
          </div>
        )}

        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={busy}>
            닫기
          </Button>
          {canEdit && (
            <Button
              disabled={busy || isLatest || changed === 0}
              onClick={() => void run()}
              title={
                isLatest || changed === 0 ? '지금 값과 같습니다' : '저장과 같은 검증을 거칩니다'
              }
            >
              {busy ? (
                <Loader2 className="mr-1 size-3.5 animate-spin" />
              ) : (
                <RotateCcw className="mr-1 size-3.5" />
              )}
              이 값으로 복원
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

/**
 * 그 줄의 **근거**(ADR 0110) — 정제 키트가 행마다 실어 온 원천의 자리와 원문 인용. 「이 값은 어디서
 * 왔나」 를 실행 폴더를 뒤지지 않고 여기서 본다.
 */
function EvidenceLine({ evidence }: { evidence: Evidence }) {
  return (
    <div className="text-muted-foreground flex flex-wrap items-baseline gap-x-2 gap-y-0.5 pb-1 pl-[9.5rem] pr-3 text-xs">
      <span>근거: {evidencePlace(evidence)}</span>
      {evidence.quote && <q className="italic">{evidence.quote}</q>}
    </div>
  )
}

/** 「비교표.pdf · 3쪽」 · 「툴목록.xlsx · 시트 CFD · 12행」 — 근거의 자리를 한 줄로. */
function evidencePlace(evidence: Evidence): string {
  const rows = evidence.rows?.length
    ? `${evidence.rows.slice(0, 3).join(', ')}${
        (evidence.rows_total ?? evidence.rows.length) > 3
          ? ` 외 ${(evidence.rows_total ?? evidence.rows.length) - 3}`
          : ''
      }행`
    : ''
  const parts = [
    evidence.file,
    evidence.sheet ? `시트 ${evidence.sheet}` : '',
    evidence.row !== undefined ? `${evidence.row}행` : rows,
    evidence.page !== undefined ? `${evidence.page}쪽` : '',
    evidence.slide !== undefined ? `슬라이드 ${evidence.slide}` : '',
  ].filter(Boolean)
  return parts.length ? parts.join(' · ') : '자리 정보 없음'
}

/**
 * 이 기록을 남긴 **묶음 판과 원천**(ADR 0087) — 어느 시스템의 어느 실행에서 왔나, 그리고 이 객체 하나의
 * 출처를 원천에서 거꾸로 보는 링크. 한 줄 단추 안에는 링크를 둘 수 없어 그 아래에 따로 선다.
 */
function RunLine({ run }: { run: NonNullable<HistoryEntry['run']> }) {
  const origin = run.origin ?? {}
  const parts = [origin.system, origin.pipeline, origin.run ? `실행 ${origin.run}` : ''].filter(Boolean)
  return (
    <div className="text-muted-foreground flex flex-wrap items-center gap-x-2 gap-y-0.5 pb-2 pl-[9.5rem] pr-3 text-xs">
      <span>
        일괄 가져오기 <span className="font-mono">{run.id.slice(0, 8)}</span>
        {run.source ? ` · ${run.source} 관리` : ' · 관리 시스템 없음'}
      </span>
      {parts.length > 0 ? (
        <span>· 원천 {parts.join(' · ')}</span>
      ) : (
        <span>· 원천 정보 없음</span>
      )}
      {run.trace_url && (
        <a className="text-primary underline" href={run.trace_url} target="_blank" rel="noreferrer">
          원천에서 추적
        </a>
      )}
      {origin.url && (
        <a className="text-primary underline" href={origin.url} target="_blank" rel="noreferrer">
          실행 보기
        </a>
      )}
    </div>
  )
}
