/**
 * 정의 · 지표의 검증 표시(ADR 0118) — 타입 목록 · 지표 상세의 제목 곁.
 *
 * AI 가 문서에서 뽑아 적용만 된 정의와 현업이 뜻을 확인한 정의가 구별되지 않으면, 「불량률」 을
 * 품질팀이 확인했는지도, 그 뒤 누가 분모를 바꿨는지도 아무도 모른다. 그래서 확인한 사람 · 때 ·
 * 근거를 남기고, 그 뒤 뜻(이름 · 설명 · 칸 · 정의)이 바뀌면 서버가 저절로 「검증 뒤 바뀜」 으로
 * 낸다.
 *
 * **아무도 검증을 안 쓰는 설치에서는 보이지 않는다** — 검증할 수 없는 사람에게 「미검증」 만
 * 붙으면 소음이다. 검증할 수 있는 사람(시스템 관리자 · 부서 관리자)에게는 늘 단추가 선다.
 *
 * **검증은 화면을 연 때 읽은 뜻의 지문을 함께 보낸다** — 정의를 읽는 사이 누가 뜻을 바꿨으면
 * 서버가 거절한다(CHECKS-0004). 안 그러면 본 적 없는 뜻이 이 사람 이름으로 「검증됨」 이 된다.
 */

import { useState } from 'react'

import { ApiError, api } from '@/shared/api/client'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { StatusBadge } from '@/shared/components/StatusBadge'
import { Button } from '@/shared/components/ui/button'
import { Label } from '@/shared/components/ui/label'
import { Popover, PopoverContent, PopoverTrigger } from '@/shared/components/ui/popover'
import { Textarea } from '@/shared/components/ui/textarea'
import { useResource } from '@/shared/hooks/useResource'
import { shownDate } from '@/shared/lib/datetime'

export interface DefinitionCheckView {
  kind: string
  slug: string
  label: string
  state: 'checked' | 'changed' | 'unchecked'
  checked_by: string
  checked_at: string | null
  note: string
  can_check: boolean
  listed: boolean
  /** 지금 뜻의 지문 — 검증할 때 `expected_fingerprint` 로 그대로 돌려보낸다. */
  fingerprint: string
}

/**
 * 「그 사이 이 정의가 바뀌었습니다」(CHECKS-0004) — 화면을 연 때 읽은 뜻과 지금 뜻이 달라 서버가
 * 검증하지 않았다. 같은 지문으로 다시 보내면 같은 거절이 오고, 이 창의 지문만 새로 받으면 화면에
 * 보이는 정의는 옛것인 채 검증된다 — 그래서 화면을 다시 불러와 바뀐 뜻을 보게 한다.
 */
function isChangedSinceRead(caught: Error | null): boolean {
  return caught instanceof ApiError && caught.status === 409 && caught.code.endsWith('CHECKS-0004')
}

function said(view: DefinitionCheckView): string {
  const who = [view.checked_by, shownDate(view.checked_at)].filter(Boolean).join(' · ')
  const why = view.note ? ` — 근거: ${view.note}` : ''
  if (view.state === 'checked') return `${who} 검증${why}`
  if (view.state === 'changed') {
    return `${who} 검증한 뒤 뜻(이름 · 설명 · 칸 · 정의)이 바뀌었습니다 — 다시 확인해 검증하거나 검증 해제${why}`
  }
  return '아직 아무도 뜻을 확인하지 않았습니다.'
}

export function DefinitionCheckBadge({ kind, slug }: { kind: 'type' | 'metric'; slug: string }) {
  const path = `/definition-checks/${kind}/${encodeURIComponent(slug)}`
  const view = useResource(() => api.get<DefinitionCheckView>(path), [path])
  const [open, setOpen] = useState(false)
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<Error | null>(null)

  const found = view.data
  if (!found || view.stale) return null
  if (!found.can_check && !found.listed) return null

  const badge = <StatusBadge kind="definition_check" value={found.state} className="font-normal" />
  const changedSinceRead = isChangedSinceRead(error)
  if (!found.can_check) {
    return (
      <span title={said(found)} data-testid="definition-check">
        {badge}
      </span>
    )
  }

  async function run(action: () => Promise<unknown>) {
    setBusy(true)
    setError(null)
    try {
      await action()
      setOpen(false)
      view.reload()
    } catch (caught) {
      setError(caught instanceof Error ? caught : new Error(String(caught)))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Popover
      open={open}
      onOpenChange={(next) => {
        setOpen(next)
        if (next) {
          setNote(found.note)
          setError(null)
        }
      }}
    >
      <PopoverTrigger asChild>
        <button
          type="button"
          title={said(found)}
          data-testid="definition-check"
          className="rounded focus-visible:ring-2 focus-visible:outline-none"
        >
          {badge}
        </button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-80 space-y-3 p-3 text-sm font-normal">
        <p className="text-muted-foreground">{said(found)}</p>
        <div className="space-y-1">
          <Label htmlFor={`check-note-${kind}-${slug}`}>근거</Label>
          <Textarea
            id={`check-note-${kind}-${slug}`}
            value={note}
            maxLength={500}
            rows={3}
            placeholder="무엇과 견줘 확인했나 — 문서 이름 · 회의 · 담당 부서"
            onChange={(event) => setNote(event.target.value)}
          />
        </div>
        <ErrorNotice error={error} />
        {changedSinceRead && (
          <div className="flex flex-wrap items-center justify-end gap-2">
            <span className="text-muted-foreground">다시 불러오면 적은 근거는 사라집니다.</span>
            <Button size="sm" variant="outline" onClick={() => window.location.reload()}>
              다시 불러오기
            </Button>
          </div>
        )}
        <div className="flex justify-end gap-2">
          {found.state !== 'unchecked' && (
            <Button
              size="sm"
              variant="outline"
              disabled={busy}
              onClick={() => run(() => api.delete(path))}
            >
              검증 해제
            </Button>
          )}
          <Button
            size="sm"
            disabled={busy || changedSinceRead}
            onClick={() =>
              run(() => api.put(path, { note, expected_fingerprint: found.fingerprint }))
            }
          >
            {found.state === 'unchecked' ? '검증' : '다시 검증'}
          </Button>
        </div>
      </PopoverContent>
    </Popover>
  )
}
