/**
 * 지운 객체 — **잘못 지운 것을 다시 찾아 되살린다**(ADR 0106).
 *
 * 지우기는 행을 없애지 않는데, 지운 것을 볼 자리도 되살릴 길도 없었다. 그래서 잘못 지우면 같은
 * 식별자로 새로 만들어야 했고, 옛 링크 · 문서 · 첨부 · 이력은 지운 쪽에 남아 끊겼다.
 *
 * 줄마다 언제 · 누가 · 어떻게 지웠는지와 되살릴 수 있는지를 적는다. 병합된 것은 되살리지 않고
 * 남은 객체로 보낸다. 되살린 뒤에는 **돌아오지 않은 것**(그사이 다른 객체가 쓰게 된 별칭, 참조를
 * 비우고 삭제했을 때 비운 남의 칸)을 그대로 말한다.
 */

import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { Loader2, RotateCcw } from 'lucide-react'

import { objectApi } from '@/modules/objects/api'
import type { DeletedHow, DeletedObject, DeletedPage, UndeleteResult } from '@/modules/objects/api'
import { ApiError } from '@/shared/api/client'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { Button } from '@/shared/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/shared/components/ui/dialog'
import { Input } from '@/shared/components/ui/input'
import { shownDateTime } from '@/shared/lib/datetime'

/** 한 번에 읽는 줄 수 — 그 뒤는 「더 보기」. */
const PAGE = 50

/** 지운 방법 — 용어집의 말(삭제 · 참조를 비우고 삭제 · 병합). */
const HOW_TEXT: Record<DeletedHow, string> = {
  delete: '삭제',
  detach: '참조를 비우고 삭제',
  merge: '병합',
  undo: '묶음 되돌리기로 삭제',
  source: '원천의 삭제 표식으로 삭제',
  other: '',
}

interface DeletedObjectsDialogProps {
  typeSlug: string
  typeLabel: string
  onClose: () => void
  /** 하나라도 되살렸다 — 목록을 다시 읽는다. */
  onRestored: () => void
}

export function DeletedObjectsDialog({
  typeSlug,
  typeLabel,
  onClose,
  onRestored,
}: DeletedObjectsDialogProps) {
  const [query, setQuery] = useState('')
  const [page, setPage] = useState<DeletedPage | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<Error | null>(null)
  /** 되살리는 중인 줄 — 줄마다 따로(한 줄을 누르는 동안 다른 줄은 그대로). */
  const [busy, setBusy] = useState<Set<string>>(() => new Set())
  const [done, setDone] = useState<Record<string, UndeleteResult>>({})
  const [errors, setErrors] = useState<Record<string, Error>>({})
  /** 마지막에 받은 쪽이 다 차지 않았다 — 서버 목록의 끝까지 받았다. */
  const [ended, setEnded] = useState(false)
  /**
   * 지금 목록의 차례 — 검색어가 바뀌거나 창을 닫으면 늘어난다. 「더 보기」 는 보낸 때의 차례를
   * 쥐고 있다가, 답이 왔을 때 차례가 바뀌었으면 그 답을 버린다(새 검색 결과를 옛 목록으로 덮지
   * 않게, 새 검색이 도는 동안 불러오는 중 표시를 끄지 않게).
   */
  const generation = useRef(0)
  /** 진행 중인 「더 보기」 — 검색어가 바뀌면 끊는다. */
  const moreRequest = useRef<AbortController | null>(null)

  // 글자를 칠 때마다 묻지 않는다 — 잠깐 멈추면 처음부터 다시 읽는다.
  useEffect(() => {
    let alive = true
    setLoading(true)
    const timer = window.setTimeout(() => {
      objectApi
        .deleted(typeSlug, { q: query.trim() || undefined, limit: PAGE })
        .then((next) => {
          if (!alive) return
          setPage(next)
          setEnded(next.items.length < PAGE)
          setLoadError(null)
        })
        .catch((caught: unknown) => {
          if (alive) setLoadError(caught instanceof Error ? caught : new Error(String(caught)))
        })
        .finally(() => {
          if (alive) setLoading(false)
        })
    }, 250)
    return () => {
      alive = false
      window.clearTimeout(timer)
      generation.current += 1
      moreRequest.current?.abort()
      moreRequest.current = null
    }
  }, [typeSlug, query])

  const items = page?.items ?? []
  /**
   * 서버 목록에서 받은 줄 수 — **되살린 줄은 빼고 센다.** 되살린 줄은 결과를 보이려고 창에 남지만
   * 서버의 지운 객체 목록에서는 빠진다. 창의 줄 수를 다음 쪽의 시작 자리로 보내면 되살린 수만큼
   * 서버 차례가 당겨져 그만큼의 줄을 건너뛰었다(120건 중 3건을 되살리면 51~53번째가 끝내 안
   * 나오고 「117 / 117개」 로 끝났다, 2026-12-19 점검 M1).
   */
  const listed = items.filter((row) => !done[row.id]).length

  async function more() {
    if (!page) return
    const mine = generation.current
    const controller = new AbortController()
    moreRequest.current = controller
    setLoading(true)
    try {
      const next = await objectApi.deleted(
        typeSlug,
        { q: query.trim() || undefined, limit: PAGE, offset: listed },
        { signal: controller.signal },
      )
      if (generation.current !== mine) return
      setPage((before) => {
        if (!before) return before
        // 그사이 누가 더 지웠으면 차례가 밀려 받은 줄이 다시 온다 — 같은 줄을 두 번 두지 않는다.
        const have = new Set(before.items.map((row) => row.id))
        return {
          items: [...before.items, ...next.items.filter((row) => !have.has(row.id))],
          total: next.total,
        }
      })
      setEnded(next.items.length < PAGE)
    } catch (caught) {
      if (generation.current === mine) {
        setLoadError(caught instanceof Error ? caught : new Error(String(caught)))
      }
    } finally {
      if (generation.current === mine) {
        moreRequest.current = null
        setLoading(false)
      }
    }
  }

  async function undelete(row: DeletedObject) {
    setBusy((before) => new Set(before).add(row.id))
    setErrors(({ [row.id]: _gone, ...rest }) => rest)
    try {
      const result = await objectApi.undelete(typeSlug, row.id)
      setDone((before) => ({ ...before, [row.id]: result }))
      // 서버 목록에서 한 줄 빠졌다 — 전체 수도 함께 줄인다(받은 줄 수와 같은 것을 센다). 그사이
      // 검색어가 바뀌어 그 줄이 없는 목록이면 그 목록의 수는 이미 그것을 뺀 것이다.
      setPage((before) =>
        before && before.items.some((one) => one.id === row.id)
          ? { ...before, total: Math.max(0, before.total - 1) }
          : before,
      )
      onRestored()
    } catch (caught) {
      setErrors((before) => ({
        ...before,
        [row.id]: caught instanceof Error ? caught : new Error(String(caught)),
      }))
    } finally {
      setBusy((before) => {
        const next = new Set(before)
        next.delete(row.id)
        return next
      })
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle>지운 객체 — {typeLabel}</DialogTitle>
          <DialogDescription>
            되살리면 값 · 문서 · 첨부 · 관계 · 연도가 그대로 돌아오고, 별칭은 그사이 다른 객체가
            쓰지 않는 것만 돌아옵니다. 병합된 객체는 되살리지 않습니다.
          </DialogDescription>
        </DialogHeader>

        <Input
          value={query}
          placeholder="이름·식별자로 검색"
          aria-label="지운 객체 검색"
          onChange={(event) => setQuery(event.target.value)}
        />

        {loadError && <ErrorNotice error={loadError} />}

        <div className="max-h-[60vh] overflow-y-auto">
          {page && items.length === 0 && !loading && (
            <p className="text-muted-foreground py-6 text-center text-sm">
              {query.trim() ? '검색어에 맞는 지운 객체가 없습니다.' : '지운 객체가 없습니다.'}
            </p>
          )}
          <ul className="divide-y">
            {items.map((row) => (
              <DeletedRow
                key={row.id}
                row={row}
                typeSlug={typeSlug}
                busy={busy.has(row.id)}
                result={done[row.id]}
                error={errors[row.id]}
                onUndelete={() => undelete(row)}
              />
            ))}
          </ul>
        </div>

        <div className="flex items-center justify-between text-sm">
          <span className="text-muted-foreground">{page ? `${listed} / ${page.total}개` : ''}</span>
          {page && !ended && listed < page.total && (
            <Button size="sm" variant="outline" onClick={more} disabled={loading}>
              {loading && <Loader2 className="mr-1 size-4 animate-spin" />}더 보기
            </Button>
          )}
        </div>
      </DialogContent>
    </Dialog>
  )
}

function DeletedRow({
  row,
  typeSlug,
  busy,
  result,
  error,
  onUndelete,
}: {
  row: DeletedObject
  typeSlug: string
  busy: boolean
  result?: UndeleteResult
  error?: Error
  onUndelete: () => void
}) {
  const how = HOW_TEXT[row.how]
  // 같은 식별자 · 유일 값의 객체가 그사이 생겼다(OBJECTS-0166) — 볼 수 있으면 그리로 보낸다.
  const clash =
    error instanceof ApiError && typeof error.details.object_id === 'string'
      ? error.details.object_id
      : null
  return (
    <li className="space-y-1.5 py-2.5">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="truncate font-medium">
            {row.label}
            {row.key && <span className="text-muted-foreground ml-1.5 text-xs">{row.key}</span>}
          </div>
          <div className="text-muted-foreground text-xs">
            {[`삭제한 때 ${shownDateTime(row.deleted_at)}`, row.deleted_by, how]
              .filter(Boolean)
              .join(' · ')}
            {row.merged_into && (
              <>
                {' → '}
                <Link className="underline" to={`/o/${typeSlug}/${row.merged_into.id}`}>
                  {row.merged_into.label}
                </Link>
              </>
            )}
          </div>
        </div>
        {result ? (
          <Button size="sm" variant="outline" asChild>
            <Link to={`/o/${typeSlug}/${row.id}`}>열기</Link>
          </Button>
        ) : row.can_undelete ? (
          <Button size="sm" variant="outline" onClick={onUndelete} disabled={busy}>
            {busy ? (
              <Loader2 className="mr-1 size-4 animate-spin" />
            ) : (
              <RotateCcw className="mr-1 size-4" />
            )}
            되살리기
          </Button>
        ) : null}
      </div>
      {!result && !row.can_undelete && row.blocked && (
        <p className="text-muted-foreground text-xs">{row.blocked}</p>
      )}
      {!result && row.can_undelete && row.how === 'detach' && (
        <p className="text-muted-foreground text-xs">
          참조를 비우고 삭제한 객체입니다 — 되살려도 그때 비운 다른 객체의 칸과 끊은 관계는 돌아오지
          않습니다.
        </p>
      )}
      {/* 지운 동안 바뀐 정의 — 되살리면 맞추거나 알릴 것을 되살리기 전에 말한다. */}
      {!result && row.can_undelete && (row.notes?.length ?? 0) > 0 && (
        <div className="space-y-0.5 text-xs">
          {row.notes?.map((one) => (
            <p key={one} className="text-amber-700 dark:text-amber-400">
              {one}
            </p>
          ))}
        </div>
      )}
      {result && (
        <div className="space-y-0.5 text-xs" role="status">
          <p className="text-emerald-700 dark:text-emerald-400">
            되살렸습니다
            {result.aliases_restored > 0 && ` — 별칭 ${result.aliases_restored}개를 돌려놓았습니다`}
          </p>
          {result.notes.map((one) => (
            <p key={one} className="text-muted-foreground">
              {one}
            </p>
          ))}
          {result.aliases_skipped.length > 0 && (
            <p className="text-muted-foreground">
              돌려놓지 않은 별칭: {result.aliases_skipped.join(', ')}
            </p>
          )}
        </div>
      )}
      {error && (
        <div className="space-y-1">
          <ErrorNotice error={error} />
          {clash && (
            <Link className="text-xs underline" to={`/o/${typeSlug}/${clash}`}>
              같은 값을 쓰는 객체 열기
            </Link>
          )}
        </div>
      )}
    </li>
  )
}
