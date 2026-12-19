/**
 * 남긴 결과(ADR 0119) — 저장한 분석을 **그때 센 답 그대로** 남기고 다시 본다.
 *
 * 저장한 분석은 열 때마다 지금 기록으로 다시 센다. 그런데 「11월 대책 회의에서 본 효과는
 * 얼마였나」 는 다시 세면 답할 수 없다 — 그 뒤로 기록이 늘고 정의가 바뀐다. 그래서 사람이
 * 「결과 남기기」 를 누른 때만 서버가 그 인자로 세어 응답을 통째로 남긴다(화면이 본 것을 받아
 * 적지 않는다). 다시 열면 같은 보기가 남긴 응답을 그린다 — 인자 고르기는 꺼 둔다(바꿔도 같은
 * 답이 선다).
 *
 * 남긴 수는 남긴 사람에게 보이던 부서로 센 것이라, 그만큼 보는 사람만 연다. 못 여는 것은 수만
 * 말한다 — 그중 내가 남겼거나 저장한 분석을 수정할 수 있어 삭제할 수 있는 것은 본문 없이 따로
 * 보인다(삭제는 본문을 보이지 않는다 — 상한이 찼을 때 비울 길).
 */

import { useState } from 'react'
import { ArrowLeft, Trash2 } from 'lucide-react'

import type { KeptHidden, KeptResult, Metric, SavedAnalysis } from '@/modules/metrics/api'
import { metricsApi } from '@/modules/metrics/api'
import { KeptResultContext, savedRead } from '@/modules/metrics/analysis/common'
import { RecipeView } from '@/modules/metrics/analysis/RecipeView'
import { ConfirmDialog } from '@/shared/components/ConfirmDialog'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { Button } from '@/shared/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/shared/components/ui/dialog'
import { Label } from '@/shared/components/ui/label'
import { Textarea } from '@/shared/components/ui/textarea'
import { useResource } from '@/shared/hooks/useResource'
import { shownDateTime } from '@/shared/lib/datetime'

interface KeepProps {
  metric: Metric
  saved: SavedAnalysis
  onClose: () => void
  onKept: () => void
}

/** 「결과 남기기」 — 메모 한 줄을 받아 서버가 지금 센다. */
export function KeepResultDialog({ metric, saved, onClose, onKept }: KeepProps) {
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<Error | null>(null)

  async function keep() {
    setBusy(true)
    setError(null)
    try {
      await metricsApi.keepResult(metric.slug, saved.id, note.trim())
      onKept()
    } catch (caught) {
      setError(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>결과 남기기</DialogTitle>
          <DialogDescription>
            「{saved.name}」 을 지금 내가 보는 범위로 세어 그 답을 그대로 남깁니다. 뒤에 기록이
            늘거나 지표 정의가 바뀌어도 남긴 수는 바뀌지 않습니다. 나만큼 보는 사람만 열 수
            있습니다.
          </DialogDescription>
        </DialogHeader>
        <form
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault()
            void keep()
          }}
        >
          <div className="space-y-1">
            <Label htmlFor="kept-note">메모</Label>
            <Textarea
              id="kept-note"
              autoFocus
              value={note}
              maxLength={1000}
              rows={2}
              placeholder="무엇에 쓴 답인가 — 「11월 대책 회의」 처럼"
              onChange={(event) => setNote(event.target.value)}
            />
          </div>
          <ErrorNotice error={error} />
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>
              취소
            </Button>
            <Button type="submit" disabled={busy}>
              {busy ? '세는 중…' : '남기기'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

interface ListProps {
  metric: Metric
  saved: SavedAnalysis
  onClose: () => void
  /** 지웠을 때 — 목록의 「남긴 결과 N」 을 다시 읽게. */
  onChanged: () => void
}

/** 남긴 결과 목록 — 하나를 열면 같은 보기가 남긴 응답을 그린다. */
export function KeptResultsDialog({ metric, saved, onClose, onChanged }: ListProps) {
  const listed = useResource(
    () => metricsApi.keptResults(metric.slug, saved.id),
    [metric.slug, saved.id],
  )
  const [opened, setOpened] = useState<KeptResult | null>(null)
  const [opening, setOpening] = useState(false)
  const [error, setError] = useState<Error | null>(null)
  const [removing, setRemoving] = useState<KeptResult | KeptHidden | null>(null)
  const items = listed.data?.items ?? []
  const hidden = listed.data?.hidden ?? 0
  const deletable = listed.data?.hidden_deletable ?? []

  async function open(one: KeptResult) {
    setOpening(true)
    setError(null)
    try {
      setOpened(await metricsApi.keptResult(metric.slug, saved.id, one.id))
    } catch (caught) {
      setError(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
    } finally {
      setOpening(false)
    }
  }

  return (
    <Dialog open onOpenChange={(next) => !next && onClose()}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-5xl">
        <DialogHeader>
          <DialogTitle>남긴 결과 — {saved.name}</DialogTitle>
          <DialogDescription>
            그때 센 답 그대로입니다 — 지금 값은 저장한 분석을 열어 봅니다.
          </DialogDescription>
        </DialogHeader>
        <ErrorNotice error={listed.error ?? error} />
        {opened ? (
          <KeptView metric={metric} kept={opened} onBack={() => setOpened(null)} />
        ) : (
          <div className="space-y-2">
            {listed.loading && !listed.data ? (
              <p className="text-muted-foreground text-sm">불러오는 중…</p>
            ) : items.length === 0 ? (
              <p className="text-muted-foreground text-sm">
                {hidden > 0
                  ? '내가 열 수 있는 남긴 결과가 없습니다.'
                  : '아직 남긴 결과가 없습니다. 목록의 메뉴에서 「결과 남기기」 를 선택합니다.'}
              </p>
            ) : (
              <ul className="divide-y text-sm" aria-label="남긴 결과 목록">
                {items.map((one) => (
                  <li key={one.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2">
                    <span className="tabular-nums">{shownDateTime(one.created_at)}</span>
                    <span className="text-muted-foreground text-xs">
                      {one.mine ? '나' : one.created_by_label || '(삭제된 사용자)'}
                    </span>
                    <span className="min-w-0 flex-1 break-words">{one.note}</span>
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={opening}
                      onClick={() => void open(one)}
                    >
                      열기
                    </Button>
                    {one.can_delete && (
                      <Button
                        size="icon"
                        variant="ghost"
                        className="size-7"
                        aria-label={`${shownDateTime(one.created_at)} 에 남긴 결과 삭제`}
                        onClick={() => setRemoving(one)}
                      >
                        <Trash2 className="size-4" aria-hidden />
                      </Button>
                    )}
                  </li>
                ))}
              </ul>
            )}
            {hidden > 0 && (
              <p className="text-muted-foreground text-xs">
                남긴 사람만큼 보지 못해(보던 부서를 다 보지 못하거나 열람 제한이 더 걸려) 열 수 없는
                결과가 {hidden}개 더 있습니다.
                {deletable.length > 0 &&
                  ` 그중 내가 남겼거나 이 저장한 분석을 수정할 수 있는 ${deletable.length}개는 열지 않고 삭제할 수 있습니다.`}
              </p>
            )}
            {deletable.length > 0 && (
              <ul
                className="text-muted-foreground divide-y text-sm"
                aria-label="열 수 없는 남긴 결과 목록"
              >
                {deletable.map((one) => (
                  <li key={one.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2">
                    <span className="tabular-nums">{shownDateTime(one.created_at)}</span>
                    <span className="text-xs">
                      {one.mine ? '나' : one.created_by_label || '(삭제된 사용자)'}
                    </span>
                    <span className="min-w-0 flex-1 break-words">
                      {one.note || '(열 수 없는 결과)'}
                    </span>
                    <Button
                      size="icon"
                      variant="ghost"
                      className="size-7"
                      aria-label={`${shownDateTime(one.created_at)} 에 남긴 결과 삭제`}
                      onClick={() => setRemoving(one)}
                    >
                      <Trash2 className="size-4" aria-hidden />
                    </Button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
        <ConfirmDialog
          open={removing !== null}
          title="남긴 결과 삭제"
          description={`${removing ? shownDateTime(removing.created_at) : ''} 에 남긴 결과를 삭제합니다. 저장한 분석과 기록은 그대로입니다.`}
          confirmLabel="삭제"
          destructive
          onConfirm={async () => {
            if (removing) await metricsApi.removeKeptResult(metric.slug, saved.id, removing.id)
            listed.reload()
            onChanged()
          }}
          onClose={() => setRemoving(null)}
        />
      </DialogContent>
    </Dialog>
  )
}

/** 남긴 응답을 같은 보기로 — 인자 고르기는 끈다(바꿔도 같은 답이 선다). */
function KeptView({
  metric,
  kept,
  onBack,
}: {
  metric: Metric
  kept: KeptResult
  onBack: () => void
}) {
  const { read, initial } = savedRead(kept.params)
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" variant="ghost" onClick={onBack}>
          <ArrowLeft className="mr-1 size-4" aria-hidden />
          목록
        </Button>
        <p className="text-sm">
          <span className="font-medium">{shownDateTime(kept.created_at)}</span>
          {' 에 '}
          {kept.mine ? '내가' : `${kept.created_by_label || '(삭제된 사용자)'} 님이`} 남긴 「
          {kept.recipe_label}」{kept.note && ` — ${kept.note}`}
        </p>
      </div>
      <p className="rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-200">
        지금 값이 아닙니다 — 그때 센 답 그대로입니다. 인자를 바꾸려면 저장한 분석을 엽니다.
      </p>
      <KeptResultContext.Provider value={kept.result}>
        <fieldset
          disabled
          aria-label="남긴 결과"
          className="min-w-0 [&_button]:pointer-events-none [&_input]:pointer-events-none"
        >
          <RecipeView recipe={kept.recipe} metric={metric} read={read} initial={initial} />
        </fieldset>
      </KeptResultContext.Provider>
    </div>
  )
}
